"""
schematic_source.py - eine Schnittstelle für alle Schaltplan-Quellen.

Netzmodell, ExBD, Blockdiagramm, Report-Abgleich und Runner fragen den Schaltplan
nur hierüber: Blätter, Wurzelblatt, L1 je Blatt, Blocksymbole auf dem Wurzelblatt.

Welcher Importer liest, sagt das CAD-SYSTEM des Projekts (`CAD_TYPES`, in project.cix
`inputs.cad_type` — Schaltplan, Layout und Library eines Projekts stammen aus einem
System) zusammen mit der Endung innerhalb dieses Systems (`format_for`). Die Endung
allein reicht nicht, denn `.sch` benutzen mehrere CAD-Systeme. Formate (`TYPES`):

    pulsonix   Pulsonix nativ   (.sch: pulsonix_sch.py + build_l1_pulsonix.py)
    edif       EDIF-Export aus Pulsonix (.edf/.edif/.edn: edif.py + build_l1_edif.py)
    altium     Altium-Projekt   (.PrjPCB: altium_prj.py + altium_schdoc.py + build_l1_altium.py)
    kicad      KiCad-Projekt    (.kicad_pro: kicad_prj.py + kicad_sch.py + build_l1_kicad.py)

Ein Altium-Schaltplan ist ein PROJEKT aus mehreren .SchDoc; `inputs.schematic` nennt
die .PrjPCB, `dependent_files` die Blätter dazu (für den Build-Stempel). Ein einzelnes
.SchDoc ohne Projekt geht auch (Ein-Blatt-Projekt, ohne Varianten/Kanäle). Ebenso
KiCad: `inputs.schematic` nennt die .kicad_pro (oder das Wurzelblatt .kicad_sch),
`dependent_files` die Unterblätter.

`load_project` meldet das Format der Projektdatei mit `declare_type` an; jeder spätere
`open_source(pfad)` desselben Laufs liest dann mit diesem Importer. Nur ein Einzelaufruf
ohne Projekt (CLI zum Debuggen) leitet das Format aus der Endung ab (`type_from_ext`).

Geparst wird je Datei EINMAL (Cache über Pfad + mtime); mehrere Stufen eines Laufs
teilen sich den Baum.

Koordinaten der Blocksymbole (Anker, Rahmen) kommen in EDIF-Einheiten (0,254 µm),
y nach oben - in beiden Quellen gleich.
"""
from __future__ import annotations

import os

import altium_prj
import build_l1_altium
import build_l1_edif
import build_l1_kicad
import build_l1_pulsonix
import edif
import kicad_prj
import pulsonix_sch

# CAD-Systeme: Wert von project.cix `inputs.cad_type` -> Anzeigename.
CAD_TYPES = {"pulsonix": "Pulsonix", "altium": "Altium", "kicad": "KiCad"}

# Schaltplan-Formate: `cad` = das System, `ext` = Endungen innerhalb dieses Systems.
# `original=True`: das CAD-Original trägt Bestückung (Variante) und alle Attribute
# selbst - kein Attribut-Report nötig (der gehört zum EDIF-Export).
TYPES = {
    "pulsonix": {"label": "Pulsonix", "cad": "pulsonix", "original": True, "ext": (".sch",),
                 "filter": "Pulsonix-Schaltplan (*.sch)"},
    "edif": {"label": "EDIF 2.0.0", "cad": "pulsonix", "ready": True,
             "ext": (".edf", ".edif", ".edn"), "filter": "EDIF (*.edf *.edif *.edn)"},
    "altium": {"label": "Altium", "cad": "altium", "original": True,
               "ext": (".prjpcb", ".schdoc"),
               "filter": "Altium-Projekt (*.PrjPCB);;Altium-Blatt (*.SchDoc)"},
    "kicad": {"label": "KiCad", "cad": "kicad", "original": True,
              "ext": (".kicad_pro", ".kicad_sch"),
              "filter": "KiCad-Projekt (*.kicad_pro);;KiCad-Schaltplan (*.kicad_sch)"},
}
_DECLARED: dict = {}                                   # abs. Pfad -> deklariertes Format


def _ext(path) -> str:
    return os.path.splitext(str(path or ""))[1].lower()


def format_for(cad_type: str, path: str) -> str:
    """Schaltplan-Format eines Projekts: das System aus `inputs.cad_type`, darin die
    Endung (Pulsonix: `.sch` nativ, `.edf` EDIF-Export). Ohne passende Endung das
    native Format des Systems."""
    if cad_type not in CAD_TYPES:
        raise ValueError(f"unbekanntes CAD-System: {cad_type!r} "
                         f"(möglich: {', '.join(CAD_TYPES)})")
    for kind, spec in TYPES.items():
        if spec["cad"] == cad_type and _ext(path) in spec["ext"]:
            return kind
    return cad_type


def schematic_filter(cad_type: str) -> str:
    """Dateifilter des Schaltplan-Dialogs für ein CAD-System."""
    parts = [t["filter"] for t in TYPES.values() if t["cad"] == cad_type]
    return ";;".join(parts + ["Alle Dateien (*)"])


def type_from_ext(path: str) -> str:
    """Format aus der Endung — NUR für Einzelaufrufe ohne Projekt (CLI). `.sch` gilt
    dabei als Pulsonix; im Projekt entscheidet `inputs.cad_type`."""
    for kind, spec in TYPES.items():
        if _ext(path) in spec["ext"]:
            return kind
    raise ValueError(f"Schaltplan-Format unbekannt (Endung): {path}")


def declare_type(path: str, kind: str):
    """Format einer Schaltplan-Datei für diesen Lauf festlegen (aus der Projektdatei)."""
    if kind not in TYPES:
        raise ValueError(f"unbekanntes Schaltplan-Format: {kind!r} "
                         f"(möglich: {', '.join(TYPES)})")
    _DECLARED[os.path.abspath(path)] = kind


# Import-Optionen je Projekt (project.cix Block `import:`, Projekt-Konfiguration der
# App). Sie verändern das ERZEUGTE L1 und stehen darum im Build-Stempel (Neu-Import).
#   zero_ohm_short  bestückte 0-Ω-Widerstände durch eine Leitung ersetzen, die beiden
#                   Netze vereinen (replace_zero_ohm; unbestückte und solche mit
#                   Ex-Attribut bleiben). Selten echte Konfig-0R (z.B. an der MCU) ->
#                   dann "exbd" oder "off".
#   merge_net_ties  NetTies (Sternpunkte) zu einem Netz vereinen und das Symbol durch
#                   eine Leitung ersetzen. Aus: der NetTie bleibt Bauteil kind NETTIE,
#                   die Netznamen bleiben getrennt — das ExBD zeigt die Trennstelle.
ZERO_OHM_MODES = {
    "l1": "überall (L1, Checker, Zeichnung, ExBD)",
    "exbd": "nur im Ex-Blockdiagramm",
    "off": "nie (0 Ω bleibt Bauteil)",
}
IMPORT_DEFAULTS = {"zero_ohm_short": "l1", "merge_net_ties": False}
_OPTIONS: dict = {}                                    # abs. Pfad -> Import-Optionen


def import_options(cfg=None) -> dict:
    """Block `import:` der Projektdatei -> vollständige Optionen (Standardwerte für
    Fehlendes). Unbekannte Werte -> ValueError (Tippfehler nicht still übergehen)."""
    cfg = cfg or {}
    out = dict(IMPORT_DEFAULTS)
    zo = cfg.get("zero_ohm_short")
    if zo is not None:
        if zo not in ZERO_OHM_MODES:
            raise ValueError(f"import.zero_ohm_short {zo!r} ist unbekannt "
                             f"(möglich: {', '.join(ZERO_OHM_MODES)})")
        out["zero_ohm_short"] = zo
    nt = cfg.get("merge_net_ties")
    if nt is not None:
        if not isinstance(nt, bool):
            raise ValueError(f"import.merge_net_ties {nt!r} ist kein true/false")
        out["merge_net_ties"] = nt
    return out


def declare_options(path: str, opts: dict):
    """Import-Optionen einer Schaltplan-Datei für diesen Lauf festlegen (Projektdatei)."""
    _OPTIONS[os.path.abspath(path)] = import_options(opts)


def options_of(path: str) -> dict:
    """Deklarierte Import-Optionen, sonst (Einzelaufruf ohne Projekt) die Standardwerte."""
    return _OPTIONS.get(os.path.abspath(path)) or dict(IMPORT_DEFAULTS)


def zero_ohm_mode(path: str) -> str:
    """'l1' | 'exbd' | 'off' — wo bestückte 0 Ω als Leitung ersetzt werden."""
    return options_of(path)["zero_ohm_short"]


def type_of(path: str) -> str:
    """Deklarierter Typ, sonst (Einzelaufruf) der Typ aus der Endung."""
    return _DECLARED.get(os.path.abspath(path)) or type_from_ext(path)


def document_info(path: str) -> dict:
    """Dokument-Eigenschaften des Schaltplans (Titel, Autor, Speicherdatum) als
    Vorbelegung der Projektdaten; {} für Typen, die keine liefern."""
    if not path or not os.path.isfile(path):
        return {}
    if type_of(path) == "pulsonix":
        try:
            return pulsonix_sch.document_info(path)
        except Exception:
            return {}
    return {}


class _Source:
    """Gemeinsames aller Quellen: `sheet` baut das L1 eines Blatts (`_build`) und trägt
    die Seitennummer ein — die Position in `page_names` (1 = erstes Blatt, leere
    Dokumentationsblätter mitgezählt). So nummeriert auch der Druck/PDF-Export, solange
    er alle Blätter in Dokumentreihenfolge ausgibt (Pulsonix: CPageList)."""

    def sheet(self, page, conv=None):
        l1 = self._build(page, conv)
        l1["page"] = self.page_names().index(page) + 1
        return l1


class EdifSource(_Source):
    kind = "edif"

    def __init__(self, path):
        self.path = path
        self.tree = edif.parse_file(path)
        self._pages = {edif.name_of(p): p for p in edif.find_all(self.tree, "page")}

    def page_names(self):
        return list(self._pages)

    def top_page_names(self):
        return build_l1_edif.top_page_names(self.tree)

    def _top_page(self):
        cand = [self._pages[n] for n in self.top_page_names() if n in self._pages]
        return max(cand, key=lambda pg: len(edif.find_all(pg, "instance"))) if cand else None

    def top_page_name(self):
        top = self._top_page()
        return next((nm for nm, pg in self._pages.items() if pg is top), None)

    def _build(self, page, conv=None):
        return build_l1_edif.build(self.path, page, conv, tree=self.tree,
                                   merge_net_ties=options_of(self.path)["merge_net_ties"])

    def _top_instances(self, pages):
        for nm in pages:
            for inst in edif.kids(self._pages.get(nm) or [], "instance"):
                d = edif.kid(inst, "designator")
                sd = edif.kid(d, "stringDisplay") if d else None
                des = str(sd[1]) if sd and len(sd) > 1 else None
                if des:
                    yield des, inst

    def block_cells(self):
        """Block-Kürzel auf dem Wurzelblatt -> Klartextname der Funktions-Cell."""
        display = build_l1_edif.cell_display_names(self.tree)
        out = {}
        for des, inst in self._top_instances(self.top_page_names()):
            vr = edif.kid(inst, "viewRef")
            cr = edif.kid(vr, "cellRef") if vr else None
            cell = str(cr[1]) if cr and len(cr) > 1 else None
            if cell:
                tok = cell.lstrip("&")
                out[des] = display.get(tok.upper(), tok)
        return out

    def top_block_symbols(self):
        """Block-Kürzel -> (Cell-Name, bbox) der Blocksymbole (bbox evtl. None)."""
        cells = build_l1_edif.build_symbols(self.tree)
        sheets = build_l1_edif.sheet_cells(self.tree)
        out = {}
        top = self.top_page_name()
        for des, inst in self._top_instances([top] if top else []):
            cr = edif.find_all(inst, "cellRef")
            sym = cells.get(str(cr[0][1]), {}) if cr else {}
            ref = str(cr[0][1]).lstrip("&").upper() if cr else ""
            if ref in sheets:
                out[des] = (sym.get("part") or des, sym.get("bbox"))
        return out

    def top_anchors(self):
        """Block-Kürzel -> Ursprung der Instanz auf dem Wurzelblatt."""
        out = {}
        top = self.top_page_name()
        for des, inst in self._top_instances([top] if top else []):
            tr = edif.kid(inst, "transform")
            org = edif.first_pt(edif.kid(tr, "origin")) if tr and edif.kid(tr, "origin") else None
            if org:
                out[des] = org
        return out

    def component_refdes(self):
        """Alle RefDes mit Bauteil (für den Abgleich mit dem Attribut-Report)."""
        out = set()
        for pg in self._pages.values():
            for inst in edif.kids(pg, "instance"):
                d = edif.kid(inst, "designator")
                sd = edif.kid(d, "stringDisplay") if d else None
                r = str(sd[1]) if sd and len(sd) > 1 else (str(d[1]) if d and len(d) > 1 else None)
                if r:
                    out.add(r)
        return out


class PulsonixSource(_Source):
    kind = "pulsonix"

    def __init__(self, path):
        self.path = path
        self.doc = pulsonix_sch.load(path)

    def page_names(self):
        return build_l1_pulsonix.page_names(self.doc)

    def top_page_names(self):
        return build_l1_pulsonix.top_page_names(self.doc)

    def _top_page(self):
        tops = [p for p in self.doc.pages() if not p.get("block")]
        if not tops:
            return None
        n = lambda p: sum(1 for b in self.doc.of_class("BlockInstance") if b.get("page") == p["_i"])
        return max(tops, key=n)

    def top_page_name(self):
        top = self._top_page()
        return self.doc.page_name(top) if top else None

    def _build(self, page, conv=None):
        return build_l1_pulsonix.build(self.path, page, conv, doc=self.doc,
                                       merge_net_ties=options_of(self.path)["merge_net_ties"])

    def _top_blocks(self):
        top = self._top_page()
        return [b for b in self.doc.of_class("BlockInstance")
                if top and b.get("page") == top["_i"]]

    def block_cells(self):
        return {b["name"]: (b.get("design") or {}).get("name") or b["name"]
                for b in self._top_blocks()}

    def top_block_symbols(self):
        out = {}
        for b in self._top_blocks():
            pts = [build_l1_pulsonix.edif_xy(p["x"], p["y"])
                   for s in ((b.get("shapes") or {}).get("items") or []) for p in s["pts"]]
            bb = ([min(p[0] for p in pts), min(p[1] for p in pts),
                   max(p[0] for p in pts), max(p[1] for p in pts)] if pts else None)
            out[b["name"]] = ((b.get("design") or {}).get("name") or b["name"], bb)
        return out

    def top_anchors(self):
        return {b["name"]: build_l1_pulsonix.edif_xy(b["x"], b["y"]) for b in self._top_blocks()}

    def component_refdes(self):
        out = {c["refdes"] for c in self.doc.of_class("Component")}
        out.update(b["name"] for b in self.doc.of_class("BlockInstance"))
        return out


class AltiumSource(_Source):
    kind = "altium"

    def __init__(self, path):
        self.path = path
        self.prj = altium_prj.load(path)

    def page_names(self):
        return build_l1_altium.page_names(self.prj)

    def top_page_names(self):
        return build_l1_altium.top_page_names(self.prj)

    def top_page_name(self):
        return self.prj.root.page

    def _build(self, page, conv=None):
        return build_l1_altium.build(self.path, page, conv, prj=self.prj)

    def block_cells(self):
        return {i.block: i.doc.name for i in self.prj.root.children}

    def _edif(self, x, y):                             # Altium-Einheit -> EDIF-Einheit
        e = build_l1_altium.EDIF_PER_UNIT
        return round(x * e), round(y * e)

    def top_block_symbols(self):
        out = {}
        for ch in self.prj.root.children:
            x0, y0, x1, y1 = ch.symbol["box"]
            out[ch.block] = (ch.doc.name, [*self._edif(x0, y0), *self._edif(x1, y1)])
        return out

    def top_anchors(self):
        return {ch.block: self._edif(ch.symbol["box"][0], ch.symbol["box"][3])
                for ch in self.prj.root.children}

    def component_refdes(self):
        out = set()
        for inst in self.prj.instances:
            out.update(self.prj.comp_refdes(inst, c) for c in inst.doc.components)
            out.update(ch.block for ch in inst.children)
        return out


class KicadSource(_Source):
    kind = "kicad"

    def __init__(self, path):
        self.path = path
        self.prj = kicad_prj.load(path)

    def page_names(self):
        return build_l1_kicad.page_names(self.prj)

    def top_page_names(self):
        return build_l1_kicad.top_page_names(self.prj)

    def top_page_name(self):
        return self.prj.root.page_name

    def _build(self, page, conv=None):
        return build_l1_kicad.build(self.path, page, conv, prj=self.prj)

    def block_cells(self):
        return {ch.name: ch.sheet.name for ch in self.prj.root.children}

    @staticmethod
    def _edif(x, y):                                   # mm -> EDIF-Einheit (0,01 mil)
        e = build_l1_kicad.EDIF_PER_MM
        return round(x * e), round(y * e)

    def top_block_symbols(self):
        out = {}
        for ch in self.prj.root.children:
            (x, y), (w, h) = ch.sheet_node["pos"], ch.sheet_node["size"]
            out[ch.name] = (ch.sheet.name, [*self._edif(x, y), *self._edif(x + w, y + h)])
        return out

    def top_anchors(self):
        return {ch.name: self._edif(*ch.sheet_node["pos"]) for ch in self.prj.root.children}

    def component_refdes(self):
        out = {c["refdes"] for c in self.prj.components()}
        out.update(ch.name for ch in self.prj.root.children)
        return out


def dependent_files(path):
    """Weitere Dateien, aus denen der Schaltplan besteht (Altium: die .SchDoc des
    Projekts) - für den Build-Stempel. Leer bei Ein-Datei-Formaten."""
    kind = type_of(path)
    if kind == "altium" and not altium_prj.is_single_sheet(path):
        return altium_prj.sheet_files(path)
    if kind == "kicad":
        return kicad_prj.sheet_files(path)
    return []


_CACHE: dict = {}


_SOURCES = {"pulsonix": PulsonixSource, "edif": EdifSource, "altium": AltiumSource,
            "kicad": KicadSource}


def open_source(path):
    """Schaltplan-Quelle öffnen (gecacht über Pfad + Typ + mtime + Größe, bei Altium
    auch der Blätter)."""
    key = os.path.abspath(path)
    kind = type_of(path)
    if kind not in _SOURCES:
        raise ValueError(f"Import für {TYPES[kind]['label']} ist noch nicht verfügbar.")
    st = os.stat(key)
    stamp = (kind, st.st_mtime, st.st_size,
             tuple((f, os.stat(f).st_mtime, os.stat(f).st_size)
                   for f in dependent_files(path) if os.path.isfile(f)))
    hit = _CACHE.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    src = _SOURCES[kind](path)
    _CACHE.clear()                                     # nur die zuletzt benutzte Datei halten
    _CACHE[key] = (stamp, src)
    return src
