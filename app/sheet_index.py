"""
sheet_index.py - Blätter eines Projekts und wo was liegt (ohne Qt).

Die App zeigt die Renderings `<xaminer>/renderings/*.svg`; zu jedem gehört das L1
`import_L1/<blatt>_L1.json`. `SheetIndex` kennt die Blattliste und baut einmal (lazy)
die Nachschlagetabellen, die jeder Sprung braucht:

  block_map     Block-Präfix ("B2")          -> Blatt
  flag_index    Fähnchenname                 -> [(Blatt, pos_grid), …]
  sheet_label   Blatt                        -> lesbares Label ("B2:Page1")
  refdes_index  RefDes                       -> (Blatt, Mittelpunkt)
  refdes_bbox   RefDes                       -> Grid-Bbox
  pin_index     (RefDes, Pin)                -> (Blatt, Pin-Rasterpunkt)
  cad_names     RefDes                       -> Name des Bauteils im CAD (= im Layout)
  cad_symbols   CAD-Name                     -> [(RefDes, Blatt, Bbox), …] nur CAD-Blätter

Zum Layout (Bestückungsplan) liegt `import_L1/<Projekt>_layout.json`; `layout` liefert
das Modell; gezeichnet wird es erst in der App.

`locate(finding)` beantwortet „wohin springt ein Befund?“ als reine Funktion — das
Hauptfenster führt den Sprung nur noch aus.

Blatt = Dateiname des Renderings ("Board_B2_Page1.svg"), wie überall in der App.
"""
import os
import glob

import ioutil
from refsort import refdes_key
from wire_graph import WireGraph
from project_file import IMPORT_L1, RENDERINGS   # Ordner im xaminer/

# Generierte Sichten (Blockdiagramm, ExBD) sind keine CAD-Blätter
VIEW_SUFFIXES = ("_blockdiagram.svg", "_ExBD_2d.svg")
LAYOUT_SUFFIX = "_layout.json"
CLICKABLE_FLAG_KINDS = ("signal", "power")   # GND bleibt passiv: es steckt an jedem Bauteil
TP_HIT_R = 2.5                               # halbe Klickbox-Kante um einen Testpunkt (Grid)


def bus_flags(l1):
    """Klickbare Fähnchen eines Blatts: Signal-Referenzen / Off-Page-Konnektoren und
    Versorgungssymbole (VDD …). Ein Klick zeigt die Netz-Eigenschaften, ein Doppelklick
    springt zum gleichnamigen Symbol auf einem anderen Blatt. GND-Symbole bleiben
    passiv — sie hängen an fast jedem Bauteil und würden das Blatt nur zupflastern.
    Fällt auf net_flags zurück (ohne kind -> alle), falls signal_refs fehlen."""
    srs = l1.get("signal_refs")
    if srs is not None:
        for sr in srs:
            if sr.get("kind", "signal") in CLICKABLE_FLAG_KINDS:
                yield sr
        return
    for sr in l1.get("net_flags") or []:
        yield sr


def cad_name(comp):
    """Name, unter dem das CAD (und damit das Layout) das Bauteil eines Symbols führt:
    ohne Gatter (C21-a -> C21) und vor dem Zusammenfassen von Einzel-Pins zu einem
    Stecker (X3.3 -> X5)."""
    return comp.get("refdes_base_cad") or comp.get("refdes_base") or comp.get("refdes")


def flag_attachments(l1, pos, limit=3):
    """Welche Bauteile hängen an GENAU diesem Fähnchen? Folgt der gezeichneten Leitung
    ab der Fähnchenspitze (`wire_graph`: Endpunkt an Endpunkt oder T-Stoß; Kreuzungen
    ohne Stoß verbinden nicht) und sammelt die Pins und Testpunkte, die sie berührt —
    die nächstgelegenen (Weg entlang der Leitung) zuerst. Unterscheidet zwei
    gleichnamige Fähnchen auf einem Blatt, wo die Netzliste nur „dasselbe Netz" sagt.
    Rückgabe: [RefDes, …] (max. `limit`)."""
    hits = WireGraph(l1).reach(pos)
    return sorted(hits, key=lambda r: (hits[r], refdes_key(r)))[:limit]


class Jump:
    """Ziel eines Sprungs: Blatt, Zoom (Punkt ODER Bbox), rote Markierung, zu wählendes
    Bauteil und der Text für die Statuszeile."""
    __slots__ = ("sheet", "zoom", "bbox", "mark", "select", "msg")

    def __init__(self, sheet, zoom=None, bbox=None, mark=None, select=None, msg=""):
        self.sheet, self.zoom, self.bbox = sheet, zoom, bbox
        self.mark, self.select, self.msg = mark, select, msg


class SheetIndex:
    def __init__(self, proj_dir):
        self.proj_dir = proj_dir
        self.reload()

    def reload(self):
        """Blattliste frisch von der Platte; der Index wird beim nächsten Zugriff neu gebaut."""
        self.paths = sorted(glob.glob(os.path.join(self.proj_dir, RENDERINGS, "*.svg")))
        self.names = [os.path.basename(s) for s in self.paths]
        self._built = False
        self._l1_cache = {}
        self._layout = None                          # (Modell, Pfad) – lazy
        self._layout_by_name = None                  # CAD-Name -> Layout-Eintrag – lazy

    # ------------------------------------------------------------------ Blätter
    def has(self, name):
        return name in self.names

    def resolve(self, name):
        """Blattname tolerant auflösen (auch ohne „.svg“) — oder None."""
        if not name:
            return None
        if name in self.names:
            return name
        return name + ".svg" if name + ".svg" in self.names else None

    def svg_path(self, name):
        return os.path.join(self.proj_dir, RENDERINGS, name)

    def l1_path(self, name):
        """renderings/<blatt>.svg -> import_L1/<blatt>_L1.json (gleiche Basis)."""
        return os.path.join(self.proj_dir, IMPORT_L1, os.path.splitext(name)[0] + "_L1.json")

    def l1(self, name):
        """L1 eines Blatts (gecacht, {} wenn nicht lesbar)."""
        if name not in self._l1_cache:
            self._l1_cache[name] = ioutil.read_json(self.l1_path(name), {}) or {}
        return self._l1_cache[name]

    def label(self, name):
        self._build()
        return self.sheet_label.get(name, name)

    def main_page(self, preferred=None):
        """Startblatt: das vom Navigator genannte Hauptblatt, sonst *_TOP, sonst das erste."""
        if preferred and preferred in self.names:
            return preferred
        return next((n for n in self.names if n.endswith("_TOP.svg")),
                    self.names[0] if self.names else None)

    # ------------------------------------------------------------------ Index
    def _build(self):
        """Alle Blätter einmal einlesen: Blocksymbol->Blatt (aus `block`), Fähnchen,
        RefDes, Pins und Testpunkte -> Blatt + Lage."""
        if self._built:
            return
        self._built = True
        self.block_map, self.flag_index, self.sheet_label = {}, {}, {}
        self.refdes_index, self.refdes_bbox, self.pin_index = {}, {}, {}
        self.cad_names, self.cad_symbols = {}, {}
        for base in self.names:
            l1 = ioutil.read_json(self.l1_path(base))
            if l1 is None:                                 # fehlt/unlesbar: Blatt ohne Index
                continue
            blk = l1.get("block") or ""
            self.sheet_label[base] = blk or os.path.splitext(base)[0]
            prefix = blk.split(":")[0] if blk else ""     # "B2:Page1" -> "B2"
            if prefix:
                self.block_map[prefix] = base
            for sr in bus_flags(l1):
                nm, pos = sr.get("name"), sr.get("pos_grid")
                if nm and pos:
                    self.flag_index.setdefault(nm, []).append((base, list(pos)))
            for comp in l1.get("components", []):         # RefDes -> Blatt + Mittelpunkt
                rd = comp.get("refdes")
                bb = comp.get("body_grid") or comp.get("bbox_grid")
                if rd and bb and not base.endswith(VIEW_SUFFIXES):
                    name = cad_name(comp)
                    self.cad_names[rd] = name
                    self.cad_symbols.setdefault(name, []).append((rd, base, list(bb)))
                if rd and bb and rd not in self.refdes_index:
                    self.refdes_index[rd] = (base, [(bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2])
                    self.refdes_bbox[rd] = list(bb)
                for p in (comp.get("pins") or []):         # (RefDes, Pin) -> Blatt + Pin-Raster
                    g = p.get("grid")
                    if rd and g and (rd, str(p.get("pin"))) not in self.pin_index:
                        self.pin_index[(rd, str(p.get("pin")))] = (base, list(g))
            for tp in l1.get("test_points", []):          # Testpunkte -> Blatt + Position
                rd, pos = tp.get("refdes"), tp.get("pos_grid")
                if not (rd and pos):
                    continue
                r = TP_HIT_R
                bb = [pos[0] - r, pos[1] - r, pos[0] + r, pos[1] + r]
                if not base.endswith(VIEW_SUFFIXES):       # im Layout heißt er genauso
                    self.cad_names[rd] = rd
                    self.cad_symbols.setdefault(rd, []).append((rd, base, bb))
                if rd not in self.refdes_index:
                    self.refdes_index[rd] = (base, list(pos))
                    self.refdes_bbox[rd] = bb
        for symbols in self.cad_symbols.values():         # erstes Gatter zuerst
            symbols.sort(key=lambda s: refdes_key(s[0]))

    def __getattr__(self, name):
        # Index-Tabellen erst beim ersten Zugriff bauen (block_map, flag_index …).
        if name in ("block_map", "flag_index", "sheet_label", "refdes_index",
                    "refdes_bbox", "pin_index", "cad_names", "cad_symbols"):
            self._build()
            return self.__dict__[name]
        raise AttributeError(name)

    # ------------------------------------------------------------------ Layout
    @property
    def layout(self):
        """Layout-Modell (docs/layout-schema.md) oder {} ohne Bestückungsplan."""
        if self._layout is None:
            found = sorted(glob.glob(os.path.join(self.proj_dir, IMPORT_L1,
                                                  "*" + LAYOUT_SUFFIX)), key=os.path.getmtime)
            self._layout = (ioutil.read_json(found[-1]) if found else None) or {}
        return self._layout

    def layout_component(self, name):
        """Eintrag des Layouts zum Bauteil `name` (CAD-Name) oder None."""
        if self._layout_by_name is None:
            self._layout_by_name = {c["refdes"]: c for c in self.layout.get("components", [])}
        return self._layout_by_name.get(name)

    def layout_side(self, name):
        """Seite, auf der das Layout das Bauteil `name` (CAD-Name) führt, oder None."""
        return (self.layout_component(name) or {}).get("side")

    def block_sheet(self, refdes):
        """Blatt eines Blocksymbols (RefDes = Blatt-Präfix wie 'B2') oder None."""
        return self.block_map.get(refdes)

    def component_jump(self, refdes):
        """Sprung zu einem Bauteil/Testpunkt: ganze Bbox einpassen — oder None."""
        loc = self.refdes_index.get(refdes)
        if not loc:
            return None
        return Jump(loc[0], bbox=self.refdes_bbox.get(refdes), select=refdes)

    def component(self, refdes):
        """L1-Bauteil-Dict einer Instanz (über ihr Blatt) oder None."""
        loc = self.refdes_index.get(refdes)
        if not loc:
            return None
        l1 = ioutil.read_json(self.l1_path(loc[0]), {})
        return next((c for c in l1.get("components", []) if c.get("refdes") == refdes), None)

    # ------------------------------------------------------------------ Fähnchen
    def flag_targets(self, name, cur, pos):
        """Andere Fundstellen eines Fähnchens (das angeklickte selbst nicht)."""
        return [(base, p) for base, p in self.flag_index.get(name, [])
                if not (base == cur and list(p) == list(pos))]

    def flag_label(self, name, base, pos, cur, details_only_if_ambiguous=True):
        """Menütext einer Fähnchen-Fundstelle: Blatt, bei mehreren Fundstellen auf dem
        Blatt dazu die Bauteile, die an genau diesem Fähnchen hängen („B6:Page1 (an C64, D1)“)."""
        sheet = "dieses Blatt" if base == cur else self.label(base)
        n_here = sum(1 for b, _ in self.flag_index.get(name, []) if b == base)
        if details_only_if_ambiguous and n_here < 2:
            return sheet
        refs = flag_attachments(self.l1(base), pos)
        return (f"{sheet} (an {', '.join(refs)})" if refs
                else f"{sheet} (bei {pos[0]:g}, {pos[1]:g})")

    # ------------------------------------------------------------------ Befunde
    def locate(self, f):
        """Wohin springt ein Befund? Auflöse-Priorität: main_pin {refdes,pin} (pin-genau,
        rot markiert) -> main_pos {sheet,grid} (rohe Koordinate, rot markiert) -> main_ref
        (Bauteil) -> main_net (Fähnchen) -> irgendein beteiligter RefDes. Ergebnis: Jump
        oder None (msg dann über `unlocatable`)."""
        chk = f.get("checker")
        pin = f.get("main_pin")                       # 1) hierarchisch: exakter Pin
        if isinstance(pin, dict):
            key = (pin.get("refdes"), str(pin.get("pin")))
            hit = self.pin_index.get(key)
            if hit:
                base, pos = hit
                return Jump(base, zoom=pos, mark=pos, select=pin.get("refdes"),
                            msg=f"{chk}: {key[0]}.{key[1]} → {self.label(base)}")
        pos = f.get("main_pos")                       # 2) rohe Koordinate (Fallback)
        if isinstance(pos, dict) and pos.get("grid"):
            base = self.resolve(pos.get("sheet"))     # Blatt-Basis ohne Endung tolerieren
            if base:
                g = pos["grid"]
                return Jump(base, zoom=g, mark=g, msg=f"{chk}: {g} → {self.label(base)}")
        ref = f.get("main_ref")                       # 3) ganzes Bauteil
        if ref and ref in self.refdes_index:
            base, center = self.refdes_index[ref]
            return Jump(base, zoom=center, select=ref, msg=f"{chk}: {ref} → {self.label(base)}")
        net = f.get("main_net")                       # 4) Netz über Fähnchen
        if net and self.flag_index.get(net):
            base, p = self.flag_index[net][0]
            return Jump(base, zoom=p, msg=f"{chk}: Netz {net} → {self.label(base)}")
        for rd in (f.get("refs") or []):              # 5) irgendein beteiligter RefDes
            if rd in self.refdes_index:
                base, center = self.refdes_index[rd]
                return Jump(base, zoom=center, select=rd, msg=f"{chk}: {rd} (beteiligt)")
        return None

    @staticmethod
    def unlocatable(f):
        return (f"{f.get('checker')}: kein lokalisierbarer Bezug "
                f"(main_ref={f.get('main_ref')}, main_net={f.get('main_net')}).")
