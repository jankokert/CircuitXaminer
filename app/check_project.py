"""
check_project.py - Projekt-Runner: EIN Aufruf, alle Checker über alle Instanzen.

Fasst zusammen, was früher pro IC manuell lief (build_l1_edif + Beschaltungs-Check).
Einstieg/Repo-Karte für Entwickler: CLAUDE.md in der Repo-Wurzel.
Projekt-Wurzel = der `xaminer/`-Ordner (an beliebigem Ort, z.B. im ECAD-Verzeichnis
eines CAD-Projekts). Er enthält NUR die Projektdatei + die generierten Ordner:
  project.cix    Manifest + Decision-Log + inputs-Block (Schaltplan/BOM/IOC referenziert).
                 Inhalt ist YAML; die eigene Endung macht das Projekt im Explorer
                 doppelklickbar (siehe app/project_file.py + app/register_filetype.py).
  import_L1/     generierte L1-Dumps je Blatt + ExBD-Netzmodell (Runner-Ausgabe)
  import_L2/     L2-Graph: Block-Nachbarschaft/Gewichte + galvanische Domänen
  renderings/    generierte SVG je Blatt (PNG nur mit WRITE_PNG) sowie Block-Sicht + Detail-ExBD (2D)
  reports/       generierte Checker-Reports           (Runner-Ausgabe)
  .build.json    Input-Pfade + mtime/size vom letzten Lauf (Regen-Entscheidung)

Die Inputs (EDIF/BOM-CSV/IOC) liegen AUSSERHALB und werden über die Projektdatei
(inputs:) referenziert — relativ zum xaminer-Ordner (auch mit `..`) oder absolut.
Ausgabe-Dateinamen tragen KEINE Revision: <Projekt>_<Blatt>[_L1].<ext>; ein erneuter
Lauf überschreibt sie. Aktualität wird über die Datei-mtime der Inputs entschieden
(needs_rebuild), NICHT über eine SVN-/Datei-Revision.

Ablauf:
  1. Liest <xaminer>/project.cix  (Manifest + Decision-Log + inputs).
  2. Löst den referenzierten Schaltplan auf (inputs.schematic, CAD-System in
     inputs.cad_type; bei Pulsonix Original oder EDIF-Export nach der Endung; eine
     Datei = alle Blätter) und prüft alle Inputs auf Existenz (fehlt etwas -> MissingInputs, im
     Viewer reparierbar).
  3. Baut L1 je Blatt EINMAL (Cache) und lokalisiert jede IC-Instanz auf ihrem
     Blatt (Refdes -> Blatt automatisch, EDIF trägt alle Seiten).
  4. Schreibt je Blatt L1 (import_L1/) + SVG (renderings/; PNG nur mit WRITE_PNG) - ohne Revision,
     ein erneuter Lauf überschreibt. Zusätzlich: ExBD-Netzmodell (import_L1/),
     L2-Graph (import_L2/) sowie Block-Sicht + Detail-ExBD-2D (renderings/). Sind
     alle Quellen unverändert (mtime/size), wird dieser Schritt aus dem Cache
     wiederverwendet (siehe needs_rebuild / _load_cached_import).
  5. Ruft ALLE Checker auf — als geordnete Schritte aus checker_registry.STEPS, jeder
     mit dem Projekt-Kontext (project_context.ProjectContext: Manifest, Blätter, Modell,
     Factsheets, Zwischenergebnisse); je Instanz mit deren Design-Intent (Modus-'choice'
     aus project.cix). Alle Findings laufen
     über findings.py in EINEN aggregierten Report (Konsole + Markdown nach
     reports/) und nach reports/<Projekt>_findings.json (speist das FindingsDock).
     Das globale out/ (Repo-Wurzel) bleibt für interne Tests/Scratch.

Factsheets/Conventions werden projektübergreifend aus der App-Wurzel (knowledge/,
knowledge/customers/) aufgelöst — getrennt von den Projekt-Inputs.

Aufruf (Argument = der xaminer-Ordner, liegt außerhalb des Repos):
  app/check_project.py "C:/…/10_Hardware/<Board>/10_ECAD/xaminer"
  app/check_project.py "C:/…/10_ECAD/xaminer" --report out/reports/board.md
  app/check_project.py "C:/…/10_ECAD/xaminer" --force     # Cache verwerfen, alles neu importieren
Exit-Code: 0 = ohne FEHLER, 1 = mindestens ein FEHLER, 2 = referenzierte Inputs fehlen.
"""
import sys
import os
import re
import hashlib
import glob
import json
import datetime
import contextlib
import io

from paths import REPO, FACTSHEETS, KNOWLEDGE   # setzt die Suchpfade (capabilities/…), s. paths.py
import build_l1_edif
import schematic_source
import render_l1
from checklib import load_factsheet
import conventions
import merge_report          # Attribut-Report (CSV) = führende Attribut-Quelle
import build_layout
import build_exbd            # ExBD-0: globales, hierarchie-flaches Netzmodell
import ex_bom                # Ex-BOM (xaminer/ex_bom.csv): führende Ex-Rolle ja/docu
import connector_groups      # Stecker aus Einzel-Pins (project.cix connector_groups)
import partmap               # Bauteil-DB: Transistor-Feinklasse für die Symbolwahl
import coverage             # Prüfabdeckung (Factsheet + Bestätigungen)
import build_l2              # L2-Graph: Block-Nachbarschaft/Gewichte + galvanische Domänen
import potentials            # Masse-/Versorgungspotentiale: EINE Tabelle (Symbol vor Name)
import findings as findingslib  # kanonisches Finding-Schema (checker/main_ref/…) + IDs
from project_context import ProjectContext, resolve_input   # Kontext eines Prüflaufs
import plugins                # Erweiterungen (Wissensdateien für den Stempel)
import checker_registry        # geordnete Liste ALLER Prüfschritte (Adapter je Checker)
import yaml
import yamlio
import pymupdf as fitz
from project_file import PROJECT_FILE, manifest_path, IMPORT_L1, IMPORT_L2, RENDERINGS, REPORTS, BUILD_STAMP
import bibliography            # Zitierschlüssel -> Dokument (knowledge/documents.yaml)
import report_md               # Markdown-Report des Laufs
import nachweis_md             # Nachweis: was geprüft und bestätigt ist (Entwicklungs-Doku)
import appinfo



# Formatstand der generierten L1-Dumps. Bei jeder Änderung, die die ERZEUGTEN Daten
# anders aussehen lässt (nicht nur die Eingaben), hochzählen: ein alter Cache passt
# dann nicht mehr zum Code und wird verworfen, obwohl sich kein Input geändert hat.
#   2 = L1-Koordinaten in kanonischen Rastereinheiten (build_l1_edif.UNIT_PT)
#   3 = NetTies als Bauteil kind NETTIE (merge_net_ties aus)
#   4 = ExBD-Modell trägt net_tie je Bauteil
#   5 = Ex-Kennzeichnung nicht mehr im SVG (Overlay der App), ex_orig je Bauteil
#   6 = Modell trägt die Potential-Tabelle (model["potentials"], Masse/Versorgung)
#   7 = SVG: jedes Bauteil eine Gruppe <g id="c-RefDes"> mit currentColor (Färbung in der App)
#   8 = Bauteil sheet_block (Unterblatt-Container): Blöcke lila, ICs schwarz
#   9 = Z-Teile mit Henry-Wert (Drossel/Übertrager) kind L statt OSC
#  10 = style_findings „Pins aus Leitungsenden abgeleitet“ tragen kind pins_from_wires
#  11 = Pin-Nummer je Instanz (portInstance): einpolige Gatter (X18A…) tragen ihre Nummer
#  12 = Bauteil refdes_base; Pulsonix-Gatter wie im Original benannt (C21-a, X18.1)
#  13 = SVG: einpolige Stecker-Pins als Halbkreis statt Kasten
#  14 = SVG: Stecker-Pin mit geradem Abgang (Länge = Radius)
#  15 = Stecker aus Einzel-Pins (refdes_cad/refdes_base_cad), L1 trägt naming
#  16 = Datenquellen-Zeile nennt den Schaltplan-Typ (gate.source; Altium neben Pulsonix)
#  17 = SVG: IC-Kasten mit Pin-Namen/-Nummern, RefDes/Wert über dem Körper
#  18 = SVG: dünnere Linien (STYLE line_w/wire_class_w/ic_w/bus_w)
#  19 = SVG: Pin-Texte in Arial Narrow, Pin-Namen größer (1,1, min. 0,9)
#  20 = SVG: Stiel von GND-/VDD-Symbol in line_w
#  21 = device_subtype auch außerhalb SEMI (Regel mit kind), Lötbrücke als Bibliothekssymbol
#  22 = Pulsonix-Pins tragen pin_style und (wenn gesetzt) pin_type
#  23 = Pulsonix: mpn_override auch aus dem MPN-Attribut (mpn_attr der Konvention)
#  24 = Steckbrücken (Subtyp jumper): Kreise mit Bügel statt Kasten, Gatterpaar als ein Symbol
#  25 = L1 trägt die Seitennummer `page` (Position im Dokument, schematic_source)
#  26 = Bauteil `part_label` (part_label_regex der Konvention), KiCad-Netznamen über der Leitung,
#       part_kind/Lötbrücken-Symbol, Domänen mit `label`
#  27 = Bauteilname zerlegt (part_name_regex): part_label, part_library, part_package
#  28 = Lötbrücke: Zustand `jumper_closed` (jumper_closed_regex), dreipoliges Symbol
#  29 = SVG: ein Grundsymbol je Art (2-Pole aus der Bibliothek bei jedem Pinabstand, MOSFET/BJT
#       mit festem Körper), Pin-Rollen aus der Nummer (pin_number_roles)
#  30 = SVG: Doppeldiode und ESD-Array als Symbol (Innenschaltung) statt Kasten
#  31 = KiCad: Beschriftungslage aus dem CAD (labels); Symbolmaßstab je Projekt (symbol_scale)
#  32 = SVG: Kasten-RefDes, Netznamen, Busnamen, Testpunkte im Symbolmaßstab bzw. nach CAD
#  33 = SVG: unbestückte Bauteile (dnp) blass
#  34 = Layout-Modell: Testpunkte als Bauteile (kind testpoint), anklickbar
#  35 = Layout-Modell: Seite der Testpunkte aus der (absoluten) Lage des Pads
#  36 = Layout-Modell: Befestigungsloch ohne Bohrung nur auf der Seite seines Bauteils
#  37 = Layout-Modell: Form in der Aussparung einer anderen Form entfällt (Logo)
L1_FORMAT = 37
PNG_SCALE = 2.0            # Raster-Faktor SVG -> PNG (Punkte * Faktor)
# Interner Schalter (perspektivisch Programmoption): zu jedem SVG zusätzlich ein PNG
# rastern. Die App zeigt ausschließlich die SVG; die PNGs waren nur für den Blick
# von außen gedacht und kosten bei jedem Lauf spürbar Zeit und Plattenplatz.
WRITE_PNG = False



def _svg_to_png(svg_path, png_path, scale=PNG_SCALE, max_px=8000):
    """SVG mit PyMuPDF rastern. Skala wird gedeckelt, damit sehr große Sichten
    (detaillierter 2D-ExBD) nicht das fitz-Bildlimit sprengen."""
    doc = fitz.open(svg_path)
    page = doc[0]
    r = page.rect
    s = min(scale, max_px / max(r.width, r.height, 1))
    page.get_pixmap(matrix=fitz.Matrix(s, s)).save(png_path)
    doc.close()


def _write_json(path, obj):
    """JSON einheitlich schreiben (ensure_ascii=False, indent=1) und Handle schließen."""
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)


def _read_json(path):
    """JSON lesen (mit `with`); wirft bei Fehler wie json.load — Aufrufer fangen ggf. ab."""
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# Neue Konfigurationen automatisch anlegen: passt ein Bauteil zum Bestellschlüssel eines
# Factsheets und hat noch keine Instanz in project.cix, legt der Lauf sie an
# (`instances: <RefDes>: factsheet:`) und prüft sie gleich mit. Aus = nur Assistent.
AUTO_INSTANCES = True


class ProjectError(ValueError):
    """Projektdatei inhaltlich unbrauchbar (z.B. Schaltplan-Typ fehlt/unbekannt) — anders
    als MissingInputs nicht per Dateidialog reparierbar."""


class MissingInputs(Exception):
    """Referenzierte Input-Datei(en) fehlen. `items`: Liste von dicts
    {key, index, declared, path}; path = aufgelöst (evtl. nicht existent) oder None."""

    def __init__(self, items):
        self.items = items
        super().__init__(", ".join(f"{it['key']}={it['declared']!r}" for it in items))


def _declared_inputs(manifest):
    """inputs-Block -> [(key, index, declared_path)]. pin_maps ist eine Liste."""
    inp = manifest.get("inputs") or {}
    out = [("schematic", None, inp.get("schematic")),
           ("bom_report", None, inp.get("bom_report")),
           ("layout", None, inp.get("layout"))]
    for i, pm in enumerate(inp.get("pin_maps") or []):
        out.append(("pin_maps", i, pm))
    return out


def _original_gate(sheets, label, unused_report=None):
    """Datenquellen-Zeile für ein CAD-Original (Pulsonix, Altium): aktive Variante,
    unbestückte Bauteile, Testpunkte und Ex-Attribute, wie sie der Import selbst gelesen
    hat. `label` = Anzeigename des Schaltplan-Typs."""
    variant = next((l1.get("variant") for l1 in sheets.values() if l1.get("variant")), {})
    comps = [c for l1 in sheets.values() for c in l1.get("components", [])]
    dnp = {c["refdes_base"] for c in comps if c.get("dnp")}
    gate = {"status": "sch", "source": label, "variant": variant.get("current"),
            "variants": variant.get("all") or [], "n_dnp": len(dnp),
            "n_ex": sum(1 for c in comps if c.get("ex") and c.get("ex_source") != "grafik"),
            "n_tp": sum(1 for l1 in sheets.values() for t in l1.get("test_points", [])
                        if (t.get("refdes") or "").upper().startswith("TP"))}
    if unused_report:
        gate["infos"] = [f"inputs.bom_report ({unused_report}) wird nicht gelesen: der "
                         f"{label}-Schaltplan enthält Bestückung, Testpunkt-RefDes und "
                         f"Ex-Attribute selbst."]
    return gate


def find_new_instances(sheets, manifest):
    """Bauteile, zu denen ein Factsheet passt (Bestellschlüssel, project_probe.match_part),
    die aber noch keine Instanz in project.cix haben: [{refdes, factsheet, part}] in
    natürlicher RefDes-Folge. Unbestückte Bauteile, Blöcke und NetTies zählen nicht.
    Ein Bauteil eines wiederholten Blatts (Kanal) bekommt EINE Instanz unter seinem
    Vorlagen-RefDes (U7 für U7A … U7D, `refdes_base_tpl`); sie gilt für jeden Kanal
    (channels.expand_instances). Ist ein Kanal schon einzeln eingetragen, wird für die
    Vorlage nichts vorgeschlagen."""
    import project_probe
    import part_pattern
    from refsort import refdes_key
    index = project_probe.factsheet_index(FACTSHEETS)
    have = set((manifest.get("instances") or {}))
    memo, found = {}, {}
    comps = [c for l1 in sheets.values() for c in l1.get("components", [])]
    units = {c["refdes_base"] for c in comps}
    have |= {c["refdes_base_tpl"] for c in comps                # ein Kanal schon eingetragen
             if c.get("refdes_base_tpl") and c["refdes_base"] in have}
    for l1 in sheets.values():
        for c in l1.get("components", []):
            if c.get("sheet_block") or c.get("net_tie") or c.get("dnp"):
                continue
            rd = c.get("refdes_base_tpl")
            if not rd or rd in units:                      # kein Kanal / Name schon vergeben
                rd = c["refdes_base"]
            if not rd or rd in have or rd in found:
                continue
            key = (c.get("part"), c.get("mpn_override"))
            if key not in memo:                            # gleiche Teile nur einmal abgleichen
                memo[key] = project_probe.match_part(key[0], key[1], index)
            hit = memo[key]
            if hit:
                found[rd] = {"refdes": rd, "factsheet": hit[0]["file"],
                             "part": part_pattern.display(hit[0]["part_number"])}
    return [found[r] for r in sorted(found, key=refdes_key)]


def add_instances(xaminer_dir, new):
    """Neue Instanzen kommentar-erhaltend in project.cix eintragen."""
    import project_yaml
    path = manifest_path(xaminer_dir)
    for n in new:
        project_yaml.set_path(path, ["instances", n["refdes"], "factsheet"], n["factsheet"])


def pending_instances(xaminer_dir):
    """Günstiger Vorab-Test fürs Öffnen: gibt es neue Konfigurationen im zuletzt
    importierten Schaltplan (Factsheets können seither dazugekommen sein)? Liest nur die
    Blatt-L1 aus dem Cache. Liste wie find_new_instances, leer ohne Cache/Schalter."""
    if not AUTO_INSTANCES:
        return []
    try:
        proj = load_project(xaminer_dir, require=False)
        sheets = _cached_sheets(xaminer_dir)
    except Exception:
        return []
    return find_new_instances(sheets, proj["manifest"]) if sheets else []


def load_project(xaminer_dir, require=True):
    """Projektdatei aus dem xaminer-Ordner lesen und die Input-Pfade auflösen.

    Rückgabe-dict: manifest, project (Name), xaminer_dir, cad_type (CAD-System aus
    schematic_source.CAD_TYPES, gilt für Schaltplan, Layout und Library), schematic
    (Pfad), schematic_format (Schlüssel aus schematic_source.TYPES), bom_report,
    bom_report_unused (deklarierter Report, der nicht gelesen wird), pin_maps (Liste
    absoluter Pfade), missing (Liste {key,index,declared,path}).
    Das Format wird bei schematic_source angemeldet: jeder spätere Zugriff auf die Datei
    liest mit diesem Importer. Fehlt das CAD-System oder ist es unbekannt -> ProjectError.
    Der Attribut-Report gehört zum EDIF-Weg: das Pulsonix-Original trägt Bestückung,
    Testpunkt-RefDes und Ex-Attribute selbst. Bei anderem Typ wird er weder gelesen noch
    verlangt.
    `require=True`: fehlt der Schaltplan oder eine deklarierte Datei -> MissingInputs.
    Die Reparatur (GUI) nutzt `missing`; headless führt die Exception zum Abbruch.
    """
    xaminer_dir = os.path.normpath(xaminer_dir)
    manifest = yamlio.load(manifest_path(xaminer_dir)) or {}
    project = (manifest.get("project")
               or os.path.basename(os.path.dirname(xaminer_dir)) or "Projekt")

    inputs = manifest.get("inputs") or {}
    cad = inputs.get("cad_type")
    if cad not in schematic_source.CAD_TYPES:
        old = [k for k in ("schematic_type", "layout_type") if k in inputs]
        raise ProjectError(
            f"{PROJECT_FILE}: inputs.cad_type " + (f"{cad!r} ist unbekannt" if cad
                                                   else "fehlt")
            + f" (möglich: {', '.join(schematic_source.CAD_TYPES)})."
            + (f" {' und '.join(old)} sind durch cad_type ersetzt: ein Eintrag für "
               "Schaltplan, Layout und Library." if old else ""))
    kind = schematic_source.format_for(cad, inputs.get("schematic"))
    try:                                                 # Block `import:` (0 Ω, NetTies)
        import_opts = schematic_source.import_options(manifest.get("import"))
    except ValueError as e:
        raise ProjectError(f"{PROJECT_FILE}: {e}.")

    if inputs.get("layout") and cad not in build_layout.TYPES:
        raise ProjectError(f"{PROJECT_FILE}: Layout aus {cad!r} wird noch nicht gelesen "
                           f"(möglich: {', '.join(build_layout.TYPES)}).")
    schematic = bom_report = bom_report_unused = layout = None
    pin_maps, missing = [], []
    for key, idx, decl in _declared_inputs(manifest):
        ap = resolve_input(xaminer_dir, decl)
        present = bool(ap) and os.path.isfile(ap)
        if key == "schematic":
            schematic = ap
            if not present:                              # Pflicht
                missing.append({"key": key, "index": None, "declared": decl, "path": ap})
            else:
                schematic_source.declare_type(ap, kind)
                schematic_source.declare_options(ap, import_opts)
        elif key == "layout":                            # optional: Bestückungsplan
            layout = ap if present else None
            if decl and not present:
                missing.append({"key": key, "index": None, "declared": decl, "path": ap})
        elif key == "bom_report" and kind != "edif":
            bom_report_unused = decl or None             # das Original ersetzt den Report
        elif key == "bom_report":
            bom_report = ap if present else None
            if decl and not present:                     # nur ein DEKLARIERTER Pfad muss stimmen
                # Der Report ist die einzige Quelle der Ex-Attribute (inkl. Testpunkt-con) und
                # für Ex-Projekte damit praktisch Pflicht. Es gibt aber Schaltpläne OHNE
                # Ex-Relevanz, die nur geprüft werden sollen — deshalb ist ein NICHT
                # deklarierter Report eine bewusste Entscheidung (KEIN Glob-Fallback) und kein
                # Ladefehler. Fehlt dagegen eine deklarierte Datei, ist der Pfad kaputt
                # -> reparieren. Ohne Report ohne Ex-Spec: nur ein Hinweis im Report;
                # mit Ex-Spec setzt run() eine WARNUNG als Finding.
                missing.append({"key": key, "index": None, "declared": decl, "path": ap})
        else:                                            # pin_maps (Liste)
            if present:
                pin_maps.append(ap)
            elif decl:
                missing.append({"key": key, "index": idx, "declared": decl, "path": ap})

    proj = {"manifest": manifest, "project": project, "xaminer_dir": xaminer_dir,
            "cad_type": cad, "schematic": schematic, "schematic_format": kind,
            "bom_report": bom_report, "bom_report_unused": bom_report_unused,
            "pin_maps": pin_maps,
            "layout": layout,
            "missing": missing}
    if require and missing:
        raise MissingInputs(missing)
    return proj


def _build_layout(proj, gate):
    """Layout-Modell des Bestückungsplans erzeugen (ohne `inputs: layout` nur ein altes
    entfernen). Ein nicht lesbares Layout bricht den Lauf nicht ab."""
    l1_dir = os.path.join(proj["xaminer_dir"], IMPORT_L1)
    if not proj.get("layout"):
        build_layout.remove_model(l1_dir, proj["project"])
        return
    try:
        build_layout.write_model(proj["layout"], proj["cad_type"], l1_dir, proj["project"])
    except Exception as e:
        msg = f"Bestückungsplan nicht erzeugt: {type(e).__name__}: {e}"
        gate.setdefault("warnings", []).append(msg)
        gate["layout_error"] = msg                       # -> Befund (Import-Befunde)


def _seed_ex_bom_if_requested(proj_dir, sheets, ex_spec):
    """Vom Assistenten angeforderte Ex-BOM aus dem frisch importierten Schaltplan anlegen
    (einmalig; eine vorhandene Ex-BOM wird nie überschrieben). Hängt sie an `ex_spec`
    und gibt sie zurück, sonst None."""
    if not ex_bom.seed_requested(proj_dir):
        return None
    ex_bom.clear_seed_request(proj_dir)
    if ex_bom.exists(proj_dir):
        return None
    bom = ex_bom.seed_from_sheets(sheets)
    ex_bom.save(proj_dir, bom)
    ex_spec[ex_bom.SPEC_KEY] = bom
    return bom


def build_all_sheets(src_path, conv=None):
    """L1 je Blatt EINMAL bauen (Quelle: .sch oder EDIF, siehe schematic_source). Gibt
    {blatt_label: l1}, {refdes: blatt_label} und die Labels der übersprungenen leeren
    Blätter (Dokumentationsseiten, siehe build_l1_edif.SKIP_EMPTY_SHEETS)."""
    src = schematic_source.open_source(src_path)
    sheets, skipped = {}, []
    for pn in src.page_names():
        l1 = src.sheet(pn, conv)
        label = l1["block"]
        if build_l1_edif.SKIP_EMPTY_SHEETS and build_l1_edif.is_empty_sheet(l1):
            skipped.append(label)
            continue
        sheets[label] = l1
    return sheets, refdes_sheet_index(sheets), skipped


def refdes_sheet_index(sheets):
    """{RefDes: Blatt-Label} für jedes Bauteil und jede Bauteil-Einheit (`refdes_base`:
    ein mehrteiliges IC U6 aus den Gattern U6A, U6B — auf dem Blatt seines ersten Teils).
    Kanäle sind eigene Einheiten (U7A, U7B), s. l1-schematic-schema.md."""
    out = {}
    for label, l1 in sheets.items():
        for c in l1.get("components", []):
            out[c["refdes"]] = label
    for label, l1 in sheets.items():
        for c in l1.get("components", []):
            out.setdefault(c.get("refdes_base") or c["refdes"], label)
    return out


def _stamp(path):
    try:
        st = os.stat(path)
        return {"path": path, "mtime": st.st_mtime, "size": st.st_size}
    except OSError:
        return None


def input_stamps(proj):
    """{pfad,mtime,size}-Stempel aller vorhandenen Inputs (für .build.json)."""
    out = {"schematic": _stamp(proj["schematic"]) if proj["schematic"] else None,
           "bom_report": _stamp(proj["bom_report"]) if proj["bom_report"] else None,
           "pin_maps": [_stamp(p) for p in proj["pin_maps"]],
           # bestätigte Stecker aus Einzel-Pins ändern die RefDes im L1 -> Neu-Import
           "connector_groups": connector_groups.fingerprint(
               (proj.get("manifest") or {}).get("connector_groups")),
           # 0 Ω / NetTies verschmelzen ändert Netze und Bauteile im L1 -> Neu-Import
           "import_options": schematic_source.import_options(
               (proj.get("manifest") or {}).get("import")),
           # andere oder geänderte Library-Konvention (Kennbuchstaben, MPN-Attribut …)
           # -> Neu-Import; gestempelt wird der wirksame Inhalt, nicht nur der Pfad
           "conventions": conventions.fingerprint(
               (proj.get("manifest") or {}).get("conventions"))}
    # Schaltplan aus mehreren Dateien (Altium: .PrjPCB + .SchDoc): jedes Blatt mitstempeln
    parts = schematic_source.dependent_files(proj["schematic"]) if proj["schematic"] else []
    if parts:
        out["schematic_parts"] = [_stamp(p) for p in parts]
    if proj.get("layout"):                     # nur mit Layout: alte Stempel bleiben gültig
        out["layout"] = _stamp(proj["layout"])
    return out


# Die Stufen EINES Laufs. `import` und `views` sind die teuren (EDIF parsen, Layout
# rechnen) und darum einzeln ansteuerbar; Ex-Analyse und Checker kosten zusammen rund
# eine Sekunde und laufen immer mit, sobald das Modell da ist.
# Zwischen Import und Prüfung liegen die Stufen der Plugins (app/plugins.py, `stages`);
# gilt ein Plugin für ein Projekt nicht, stehen seine Stufen auf "off".
def all_stages():
    """Alle Stufen in Laufreihenfolge (Kern + vorhandene Plugins)."""
    return ("import", *[st for p in plugins.load() for st in p.stages], "checks")


def stage_labels():
    """{Stufe: Klartext} für die Ampel im Navigator."""
    out = {"import": "Schaltplan-Import"}
    for p in plugins.load():
        out.update(p.stages)
    out["checks"] = "Prüfergebnisse"
    return out


def _plugin_stages(manifest, active=True):
    return {st for p in plugins.load() if p.active(manifest) == active for st in p.stages}


def config_fingerprint(manifest, xaminer_dir=None, scope="stages"):
    """SHA1 über die Teile der Projektdatei, von denen eine Stufe abhängt.

    scope="stages" (Stufen der Plugins): `conventions`, je Instanz NUR das Factsheet und
    was die Plugins dazu nennen (`config_data`). Modi, Parameter und Notizen einer
    Instanz ändern deren Ergebnis nicht — sonst zeichnete jede Moduswahl neu.
    Dazu die Ex-BOM (RefDes -> Ex-Rolle), sofern es sie gibt.

    scope="checks" (Prüfung): die GANZE Projektdatei — die Checker lesen Modi,
    Parameter, `power` (Toleranzen, rail_voltages) usw.

    Kommentare und Formatierung zählen bewusst NICHT mit — verglichen wird der
    gelesene Inhalt.
    """
    m = manifest or {}
    if scope == "checks":
        data = {"manifest": m}
    else:
        data = {"conventions": m.get("conventions"),
                "factsheets": {ic: (spec or {}).get("factsheet") if isinstance(spec, dict) else None
                               for ic, spec in (m.get("instances") or {}).items()}}
        for p in plugins.load():
            if p.config_data:
                data.update(p.config_data(m, xaminer_dir))
    bom = ex_bom.load(xaminer_dir) if xaminer_dir else None
    if bom is not None:
        data["ex_bom"] = ex_bom.fingerprint_data(bom)
    blob = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def _sha1_file(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha1(fh.read()).hexdigest()
    except OSError:
        return None                                   # fehlt -> zählt auch als Zustand


def _factsheet_chain(name):
    """Factsheet-Datei + ihre `extends`-Basen (relativ zu FACTSHEETS)."""
    out, seen = [], set()
    path = os.path.join(FACTSHEETS, name) if name else None
    while path and path not in seen:
        seen.add(path)
        out.append(path)
        try:
            base = (yamlio.load(path) or {}).get("extends")
        except (OSError, yaml.YAMLError):
            base = None
        path = os.path.join(os.path.dirname(path), base) if base else None
    return out


def knowledge_stamps(manifest, scope="stages"):
    """{Wissensdatei (relativ zu knowledge/): SHA1} — woraus eine Stufe liest.

    Gegenstück zu `config_fingerprint`: dort die Projektdatei, hier das globale Wissen.
    Ändert sich ein Factsheet (Regel, Toleranz, Pinmux-Tabelle …), ist der Befund
    veraltet, obwohl Projektdatei und CAD gleich blieben.

    scope="checks": die Factsheet-DATEIEN der Instanzen samt `extends`-Basen, Pinmux-
    Tabellen, Formeln, Dokumentliste (Quellen), Library-Konvention + Norm-Tabelle.
    scope="stages": aus den Factsheets NUR die Felder, die die Plugins lesen
    (`factsheet_keys`; sonst zeichnete jede neue Prüfregel neu), dazu die Wissensdateien
    der Plugins (`knowledge_files`) und die Konvention.
    Je Datei ein eigener Hash, damit der Grund die geänderte Datei nennen kann."""
    m = manifest or {}
    def rel(f):
        try:
            return os.path.relpath(f, KNOWLEDGE).replace("\\", "/")
        except ValueError:                                # anderes Laufwerk
            return f
    out, files = {}, set()
    names = sorted({spec.get("factsheet") for spec in (m.get("instances") or {}).values()
                    if isinstance(spec, dict) and spec.get("factsheet")})
    for name in names:
        chain = _factsheet_chain(name)
        if scope == "checks":
            files.update(chain)
            continue
        try:
            fs = load_factsheet(chain[0])
            part = {k: fs.get(k) for k in plugins.factsheet_keys()}
        except Exception:                                 # fehlt/defekt -> eigener Zustand
            part = None
        blob = json.dumps(part, sort_keys=True, ensure_ascii=False, default=str)
        out[rel(chain[0]) + " (Ex-Teil)"] = hashlib.sha1(blob.encode("utf-8")).hexdigest()
    conv = conventions.resolve_path(m.get("conventions"))
    files.add(conv)
    try:
        with open(conv, encoding="utf-8") as fh:
            std = json.load(fh).get("refdes_standard")
        if std:
            files.add(os.path.join(conventions.STANDARDS_DIR, f"{std}.json"))
    except (OSError, ValueError):
        pass
    if scope == "checks":
        files.update(glob.glob(os.path.join(KNOWLEDGE, "pinmux", "*.json")))
        files.update(f for f in bibliography.doclibrary.catalog_files() if os.path.isfile(f))
    files.update(plugins.knowledge_files(scope))
    out.update({rel(f): _sha1_file(f) for f in files})
    return dict(sorted(out.items()))


def _knowledge_reason(old, new):
    """Klartext „Wissen geändert: factsheets/x.yaml, …“ aus zwei Stempeln."""
    changed = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
    names = ", ".join(changed[:3]) + (f" (+{len(changed) - 3})" if len(changed) > 3 else "")
    return f"Wissen geändert: {names}"


def _stage_record(proj, manifest):
    """Womit ist eine Stufe gelaufen? Input-Stempel + Konfigurations-Fingerabdruck."""
    xd = proj.get("xaminer_dir")
    return {"inputs": input_stamps(proj),
            "config": config_fingerprint(manifest, xd, "stages"),
            "config_checks": config_fingerprint(manifest, xd, "checks"),
            "knowledge": knowledge_stamps(manifest, "stages"),
            "knowledge_checks": knowledge_stamps(manifest, "checks")}


def _read_stamp(xaminer_dir):
    try:
        with open(os.path.join(xaminer_dir, BUILD_STAMP), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _without_options(stamps):
    """Stempel ohne die Projekt-Einstellungen des Imports (Optionen, Konvention)."""
    return {k: v for k, v in (stamps or {}).items()
            if k not in ("import_options", "conventions")}


def project_state(proj_dir):
    """Welche Stufe ist noch aktuell? {stage: 'ok'|'stale'|'missing'} + Klartextgründe.

    Grundlage ist `.build.json`: dort steht je Stufe, mit welchen Inputs und welcher
    Projektkonfiguration sie zuletzt gelaufen ist. Ein alter Stempel ohne diesen Block
    gilt einmalig als veraltet — lieber einmal zu viel nachziehen als eine falsche
    Zahl zeigen.
    """
    order = all_stages()
    out = {"stages": {k: "ok" for k in order}, "reasons": {}, "stale": [], "missing": []}
    try:
        proj = load_project(proj_dir, require=True)
    except (MissingInputs, OSError) as e:
        out["stages"] = {k: "missing" for k in order}
        out["reasons"] = {k: f"Projekt nicht auswertbar: {e}" for k in order}
        out["missing"] = list(order)
        return out
    project, manifest = proj["project"], proj["manifest"]
    for st in _plugin_stages(manifest, active=False):  # Plugin gilt nicht: Stufe ruht
        out["stages"][st] = "off"
    stamp = _read_stamp(proj_dir)
    now_in = input_stamps(proj)
    now_cfg = {"config": config_fingerprint(manifest, proj_dir, "stages"),
               "config_checks": config_fingerprint(manifest, proj_dir, "checks"),
               "knowledge": knowledge_stamps(manifest, "stages"),
               "knowledge_checks": knowledge_stamps(manifest, "checks")}
    rec = stamp.get("stages") or {}

    art = {"import": glob.glob(os.path.join(proj_dir, RENDERINGS, "*.svg")),
           "checks": [os.path.join(proj_dir, REPORTS, f"{project}_findings.json")]}
    for p in plugins.load():
        if p.outputs:
            art.update(p.outputs(proj_dir, project))
    for st in order:
        if out["stages"][st] == "off":
            continue
        files = art.get(st)
        if not files or not all(os.path.isfile(f) for f in files):
            out["stages"][st] = "missing"
            out["reasons"][st] = "noch nicht erzeugt"
            continue
        r = rec.get(st)
        if not r:
            out["stages"][st] = "stale"
            out["reasons"][st] = "Stand unbekannt (älterer Build-Stempel)"
        elif r.get("inputs") != now_in:
            out["stages"][st] = "stale"
            out["reasons"][st] = ("Import-Optionen oder Konvention geändert"
                                  if _without_options(r["inputs"]) == _without_options(now_in)
                                  else "CAD-Quellen geändert")
        elif st != "import":
            # Der reine CAD-Import hängt NICHT an der Projektdatei: Blatt-SVG und L1
            # kommen allein aus der EDIF. Ex-Analyse und ExBD hängen nur am Ex-Teil
            # (config), die Prüfung an der ganzen Datei (config_checks).
            # Dazu das globale Wissen (Factsheets, Pinmux …), aus dem die Stufe liest.
            key = "config_checks" if st == "checks" else "config"
            kkey = "knowledge_checks" if st == "checks" else "knowledge"
            if r.get(key) != now_cfg[key]:
                out["stages"][st] = "stale"
                out["reasons"][st] = ("Projektdatei geändert" if st == "checks"
                                      else "Projektdatei (Teil der Stufe) oder Ex-BOM geändert")
            elif r.get(kkey) != now_cfg[kkey]:
                out["stages"][st] = "stale"
                out["reasons"][st] = ("Wissensstand unbekannt (älterer Build-Stempel)"
                                      if r.get(kkey) is None
                                      else _knowledge_reason(r.get(kkey), now_cfg[kkey]))
    out["stale"] = [k for k in order if out["stages"][k] == "stale"]
    out["missing"] = [k for k in order if out["stages"][k] == "missing"]
    return out


def _write_build_stamp(proj, sheet_index=None, gate=None, stages=None, manifest=None,
                       skipped_sheets=None):
    """Input-Stempel nach <xaminer>/.build.json schreiben (Basis für needs_rebuild).
    Zusätzlich das Blatt-Verzeichnis (label->Dateibasis) und das Report-Gate ablegen,
    damit ein späterer Lauf den Import bei unveränderten Quellen WIEDERVERWENDEN kann
    (siehe _load_cached_import), statt die EDIF erneut zu parsen und zu rendern.
    `skipped_sheets` (leere Blätter, nur beim Neu-Import bekannt) wird mitgeschrieben,
    damit der Cache-Pfad dasselbe INFO-Finding erzeugt wie der Neu-Import."""
    prev = _read_stamp(proj["xaminer_dir"])
    rec = dict(prev.get("stages") or {})
    if stages:                                            # nur die Stufen, die JETZT liefen
        done = _stage_record(proj, manifest if manifest is not None else proj.get("manifest"))
        rec.update({st: done for st in stages})
    data = {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
            "l1_format": L1_FORMAT,
            "inputs": input_stamps(proj),
            "sheets": sheet_index or [],
            "skipped_sheets": list(skipped_sheets or []),
            "gate": (None if gate is None else
                     {k: v for k, v in gate.items() if k != "run_warnings"}),
            "stages": rec}
    _write_json(os.path.join(proj["xaminer_dir"], BUILD_STAMP), data)


def _cached_sheets(proj_dir, sheet_index=None):
    """Blatt-L1 des letzten Imports {Blatt: L1} oder None, wenn eines fehlt/kaputt ist.
    Ohne `sheet_index` aus .build.json gelesen."""
    if sheet_index is None:
        try:
            sheet_index = _read_json(os.path.join(proj_dir, BUILD_STAMP)).get("sheets")
        except Exception:
            return None
        if not sheet_index:
            return None
    l1_dir = os.path.join(proj_dir, IMPORT_L1)
    sheets = {}
    for ent in sheet_index:
        label, base = ent.get("label"), ent.get("base")
        fp = os.path.join(l1_dir, f"{base}_L1.json")
        if not label or not os.path.isfile(fp):
            return None
        try:
            sheets[label] = _read_json(fp)
        except Exception:
            return None
    return sheets


def _load_cached_import(proj_dir, project):
    """Die zuletzt erzeugten L1/L2-Artefakte LADEN statt neu bauen — nur aufrufen, wenn
    die Quellen unverändert sind (needs_rebuild == False). Gibt
    {sheets, refdes_sheet, model, g2, gate, sheet_index, skipped_sheets} zurück oder
    None, falls der Cache unvollständig ist (dann normaler Neu-Import). model/g2 dürfen fehlen (None) —
    dann entfällt die ExBD-Analyse wie bei einem fehlgeschlagenen Import."""
    try:
        stamp = _read_json(os.path.join(proj_dir, BUILD_STAMP))
    except Exception:
        return None
    sheet_index = stamp.get("sheets")
    if not sheet_index:                                    # altes .build.json ohne Blattliste
        return None
    if stamp.get("l1_format") != L1_FORMAT:                # älterer Formatstand -> neu bauen
        return None
    skipped_sheets = stamp.get("skipped_sheets")
    if skipped_sheets is None:                             # Stempel ohne leere Blätter -> neu
        return None                                        # bauen, sonst fehlte das INFO-Finding
    l1_dir = os.path.join(proj_dir, IMPORT_L1)
    sheets = _cached_sheets(proj_dir, sheet_index)
    if sheets is None:
        return None                                        # Blatt fehlt -> lieber neu bauen
    refdes_sheet = refdes_sheet_index(sheets)
    model = g2 = None                                      # ExBD-Netzmodell + L2-Graph (optional)
    mp = os.path.join(l1_dir, f"{project}_ExBD.json")
    gp = os.path.join(proj_dir, IMPORT_L2, f"{project}_L2.json")
    if os.path.isfile(mp) and os.path.isfile(gp):
        try:
            model = _read_json(mp)
            g2 = _read_json(gp)
        except Exception:
            model = g2 = None
        if g2 is not None and "layout" not in g2:
            return None                                    # L2 ohne Nähe-Schicht -> neu bauen
    return {"sheets": sheets, "refdes_sheet": refdes_sheet, "model": model, "g2": g2,
            "gate": stamp.get("gate"), "sheet_index": sheet_index,
            "skipped_sheets": list(skipped_sheets)}


def needs_rebuild(xaminer_dir):
    """True, wenn (Re-)Generierung nötig ist: keine Renderings, kein Build-Stempel,
    oder ein Input hat sich seit dem letzten Lauf geändert (mtime/size/Pfad).
    Rein mtime-basiert (keine SVN-Revision). Fehlende Pflicht-Inputs -> False
    (die Validierung/Reparatur greift zuvor)."""
    try:
        proj = load_project(xaminer_dir, require=True)
    except (MissingInputs, OSError):
        return False
    if not glob.glob(os.path.join(xaminer_dir, RENDERINGS, "*.svg")):
        return True
    stamp_path = os.path.join(xaminer_dir, BUILD_STAMP)
    if not os.path.isfile(stamp_path):
        return True
    try:
        stamp = _read_json(stamp_path)
    except Exception:
        return True
    if stamp.get("l1_format") != L1_FORMAT:            # Cache aus einem älteren Formatstand
        return True
    return stamp.get("inputs") != input_stamps(proj)


def _draw_view(proj_dir, project, name, l1v):
    """Eine Sicht (L1) nach renderings/<Projekt>_<name>.svg rendern, dazu das Hit-Layer-
    JSON passend zum SVG-Namen (import_L1/<Projekt>_<name>_L1.json), damit der Viewer
    die Bauteile klickbar macht."""
    svgp = os.path.join(proj_dir, RENDERINGS, f"{project}_{name}.svg")
    with contextlib.redirect_stdout(io.StringIO()):
        render_l1.render(l1v, svgp)
    if WRITE_PNG:
        _svg_to_png(svgp, os.path.join(proj_dir, RENDERINGS, f"{project}_{name}.png"))
    _write_json(os.path.join(proj_dir, IMPORT_L1, f"{project}_{name}_L1.json"), l1v)


def _check_parts_db():
    """Bauteil-DB vor dem Lauf öffnen und prüfen: eine beschädigte DB bricht den Lauf mit
    partsdb.cli.DatabaseCorrupt ab. Die Checker fangen DB-Fehler sonst einzeln ab und
    liefern still Befunde ohne Bauteilwissen — eine Regression sähe dann „Änderungen“
    statt der kaputten DB. Ohne Bauteil-DB (nicht installiert) kein Abbruch."""
    try:
        from partsdb import cli as partsdb_cli
    except ImportError:
        return
    partsdb_cli.get_connection().close()


def run(proj_dir, report_path=None, dump_l1=True, progress=None, force=False, stages=None):
    """Einen Lauf ausführen. `stages` (Teilmenge von all_stages()) grenzt die TEUREN
    Stufen ein: 'import' (EDIF parsen, alle Blatt-SVGs) und 'views' (Sichten der Plugins,
    Sekunden bis Minuten). Analyse und Checker kosten zusammen etwa eine Sekunde und
    laufen immer mit, sobald das Modell vorliegt — sie einzeln abzuschalten würde nur
    veraltete Zahlen im Bericht hinterlassen. None = alle Stufen (wie bisher)."""
    # stdout robust auf UTF-8 stellen: der Report enthält Sonderzeichen (z.B. ℹ, ×, Ω);
    # ohne das crasht print(report) bei cp1252-stdout (GUI-Start / umgeleitete Ausgabe).
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    def _p(msg, frac=None):                                 # Live-Fortschritt (GUI-Splash/CLI)
        if progress:                                        # frac: 0..1 für den Fortschrittsbalken
            progress(msg, frac)
    want = set(stages) if stages else set(all_stages())
    proj_dir = os.path.normpath(proj_dir)
    _check_parts_db()
    proj = load_project(proj_dir, require=True)            # validiert Inputs (headless: MissingInputs)
    manifest = proj["manifest"]
    project = proj["project"]
    active = plugins.active(manifest)                      # Plugins, die für das Projekt gelten
    want -= _plugin_stages(manifest, active=False)
    for p in plugins.load():                               # Erzeugnisse eines früheren Laufs,
        if p not in active and p.cleanup:                  # als das Plugin noch galt
            p.cleanup(proj_dir, project)

    conv = conventions.load(manifest.get("conventions"))   # Kunden-/Library-Konventionen
    src_path = proj["schematic"]                            # inputs.schematic (Format: schematic_format)
    csv_path = proj["bom_report"]                          # aus inputs.bom_report (optional)

    # Eigensicherheits-Spezifikation (Gasgruppe/Ui/Ex-Grenze/Netzklassen) — menschliche
    # Design-Eingabe, direkt in project.cix (Block `intrinsic_safety:`), optional.
    # Shape: {apparatus, interfaces} — Ui/Ii/… je Interface; Domänen/Barrieren leitet
    # eine Ex-Analyse (Plugin) aus dem Schaltplan ab.
    ex_spec = dict(manifest.get("intrinsic_safety") or {})
    # Ex-BOM (xaminer/ex_bom.csv): Design-Intent, FÜHREND für die Ex-Rolle ja/docu.
    # Reist an ex_spec mit und erreicht so jeden Baupfad (ExBD, Blocksicht, Layout).
    exbom = ex_bom.load(proj_dir)
    if exbom is not None:
        ex_spec[ex_bom.SPEC_KEY] = exbom

    model = None                                          # ExBD-Netzmodell (Basis der Ex-Analysen)
    g2 = None                                             # L2-Graph (Domänen/Barrieren)
    sheet_index = None                                    # [{label, base}] fürs .build.json (Cache)
    # Ausgangszustand VOR dem Lauf: entscheidet, ob die teuren Sichten nötig sind, und
    # wird am Ende je gelaufener Stufe fortgeschrieben.
    _state0 = project_state(proj_dir)
    done_stages = set()

    # --- Import WIEDERVERWENDEN, wenn keine Quelldatei sich geändert hat ---------------
    # Der EDIF-Import + das Rendern sind der teuerste Teil (die große EDIF wird mehrfach
    # geparst). Sind alle Inputs unverändert (mtime/size, siehe needs_rebuild) und die
    # zuletzt erzeugten L1/L2-Artefakte vorhanden, werden sie GELADEN statt neu gebaut —
    # das beschleunigt Programmstart und Neu-Prüfung erheblich. Eine geänderte Quelle
    # (oder force=True) erzwingt weiterhin den vollständigen Neu-Import.
    cached = None
    if dump_l1 and not force and ("import" not in want or not needs_rebuild(proj_dir)):
        cached = _load_cached_import(proj_dir, project)
    if cached:
        _p("Import unverändert — Ergebnisse werden geladen …", 0.45)
        done_stages.add("import")                         # Artefakte passen zu den Inputs
        sheets = cached["sheets"]
        refdes_sheet = cached["refdes_sheet"]
        model, g2 = cached["model"], cached["g2"]
        # Masse-/Versorgungstabelle des geladenen Modells für alle Checker aktivieren
        # (beim Neu-Import macht das netmodel.build selbst).
        potentials.activate((model or {}).get("potentials"))
        gate = cached["gate"] or {"status": "no_report", "n_ex": 0, "n_tp": 0}
        sheet_index = cached["sheet_index"]
        # Das geladene Modell kennt nur die Ex-Rollen des letzten Imports. Eine seither
        # geänderte Ex-BOM oder erklärte Interface-Klemme muss hier nachgezogen werden,
        # sonst wirkte sie erst nach dem nächsten CAD-Import — und der Ex-Teilgraph des
        # Modells auf der Platte passte nicht zu dem, womit gerechnet wurde.
        _seeded = _seed_ex_bom_if_requested(proj_dir, sheets, ex_spec)
        exbom = _seeded or exbom
        if _seeded and "views" in _state0["stages"]:      # neue Ex-Rollen: Sichten neu zeichnen
            _state0["stages"]["views"] = "stale"
        if model is not None:
            if build_exbd.refresh_ex_roles(model, sheets, ex_spec):
                _write_json(os.path.join(proj_dir, IMPORT_L1, f"{project}_ExBD.json"), model)
        else:
            ex_bom.apply_to_sheets(sheets, ex_spec)
        skipped_sheets = cached["skipped_sheets"]         # aus .build.json (letzter Neu-Import)
    else:
        _p(f"{schematic_source.TYPES[proj['schematic_format']]['label']}-Schaltplan importieren "
           f"(L1, alle Blätter) …", 0.02)
        sheets, refdes_sheet, skipped_sheets = build_all_sheets(src_path, conv)

        # --- Attribut-Quelle ----------------------------------------------------------
        # Pulsonix: das Original trägt Bestückung (aktive Variante), Testpunkt-RefDes und
        # Ex-Attribute selbst — kein Report-Merge.
        # EDIF: der Export ist unvollständig (nur SICHTBARE Attribute). Der Pulsonix-
        # Attribut-Report (CSV) liefert ALLE Attribute inkl. Testpunkt-Ex und TP-RefDes;
        # das Gate prüft strenge RefDes-Deckungsgleichheit. Läuft auch OHNE Report.
        spec = schematic_source.TYPES[proj["schematic_format"]]
        if spec.get("original"):
            gate = _original_gate(sheets, spec["label"], proj.get("bom_report_unused"))
        else:
            gate = merge_report.check_sources(src_path, csv_path)
            gate["n_tp"] = gate["n_ex"] = 0
        if proj["schematic_format"] == "edif" and csv_path and gate["status"] != "no_report":
            try:
                idx = merge_report.report_index(merge_report.load(csv_path))
                for label, l1 in sheets.items():
                    ne, nt = merge_report.apply_to_l1(l1, idx)
                    gate["n_ex"] += ne; gate["n_tp"] += nt
            except Exception as e:                          # Merge nie fatal
                gate.setdefault("warnings", []).append(
                    f"Report-Merge fehlgeschlagen: {type(e).__name__}: {e}")

        # --- Stecker aus Einzel-Pins (project.cix connector_groups) -----------------
        # Nach dem Report-Merge (der gleicht über die CAD-RefDes ab), vor allem, was die
        # RefDes weiterträgt (Ex-BOM, Render, Modell).
        for old, new in connector_groups.apply(
                sheets, manifest.get("connector_groups")).items():
            if old in refdes_sheet:
                refdes_sheet[new] = refdes_sheet.pop(old)

        # --- Transistor-Symbole aus der Bauteil-DB -----------------------------------
        # Konvention und Pin-Namen kennen nicht jeden Transistor; steht die MPN in der
        # Bauteil-DB (bjt NPN/PNP, mosfet n/p), bestimmt sie das Symbol. Vor dem Rendern.
        try:
            partmap.use_part_mpns(manifest.get("part_mpns"))
            gate["db_subtypes"] = partmap.apply_db_subtypes(sheets)
        except Exception as e:                          # Bauteil-DB nie fatal
            gate.setdefault("warnings", []).append(f"Bauteil-DB (Symbole): {e}")

        # --- Grafische Ex-Kennzeichnung nachziehen -----------------------------------
        # Der Merge oben überschreibt `ex` aus dem Report — auch auf LEER. Die im
        # Schaltplan gezeichnete Kennzeichnung (ex_marked) überlebt das in ihrem eigenen
        # Feld und wird hier erneut angewandt: sie setzt 'ja', wo nichts deklariert ist.
        # Damit ist ein Ex-Projekt auch ohne Attribut-Report auswertbar; die Abweichungen
        # meldet die Ex-Prüfung. Muss VOR build_exbd und Ex-Analysen laufen (die lesen `ex`).
        gate["n_ex_graphic"] = sum(build_l1_edif.apply_ex_marking(l1)
                                   for l1 in sheets.values())
        # Neues Projekt mit „Ex-BOM anlegen“ aus dem Assistenten: jetzt, wo der Import
        # steht, aus dem Schaltplan befüllen.
        exbom = _seed_ex_bom_if_requested(proj_dir, sheets, ex_spec) or exbom
        # Ex-BOM zuletzt: sie ist führend und überstimmt Attribut, Report und Kreis. Der
        # CAD-Wert bleibt in `ex_orig` stehen (für den Abgleich und das Erstbefüllen).
        ex_bom.apply_to_sheets(sheets, ex_spec)

        # 0R (bestückt) als Short ersetzen — NACH dem CSV-Merge (DNP-Info steht jetzt);
        # wirkt auf Checker, L1-Dumps und Render. Unbestückte (DNP) 0R bleiben offen.
        if schematic_source.zero_ohm_mode(src_path) == "l1":
            for l1 in sheets.values():
                build_l1_edif.replace_zero_ohm(l1, conv)

        if dump_l1:
            if proj.get("layout"):
                _p("Bestückungsplan aus dem Layout erzeugen …", 0.09)
            _build_layout(proj, gate)
            l1_dir = os.path.join(proj_dir, IMPORT_L1)
            rnd_dir = os.path.join(proj_dir, RENDERINGS)
            os.makedirs(l1_dir, exist_ok=True)
            os.makedirs(rnd_dir, exist_ok=True)
            sheet_index = []
            _scale = render_l1.project_symbol_scale(sheets.values())   # dichte Bibliothek -> kleinere Symbole
            for _l1 in sheets.values():
                _l1["symbol_scale"] = _scale
            _n_sheets = max(1, len(sheets))
            for _i, (label, l1) in enumerate(sheets.items()):
                _p(f"Rendere Blatt {label} …", 0.10 + 0.45 * (_i / _n_sheets))
                safe = re.sub(r"[^\w.-]", "_", label)
                base = f"{project}_{safe}"             # Projekt + Blatt (ohne Revision, mtime-getrackt)
                svg_path = os.path.join(rnd_dir, base + ".svg")
                # Ein einzelnes Blatt darf den Lauf NICHT abbrechen (sonst bleibt der
                # Build-Stempel aus und es wird bei jedem Start neu importiert).
                try:
                    with contextlib.redirect_stdout(io.StringIO()):   # render_l1-Ausgabe dämpfen
                        render_l1.render(l1, svg_path)                # annotiert body_grid an ICs/Blöcken
                    _write_json(os.path.join(l1_dir, base + "_L1.json"), l1)   # danach dumpen
                    if WRITE_PNG:
                        _svg_to_png(svg_path, os.path.join(rnd_dir, base + ".png"))
                except Exception as e:
                    gate.setdefault("warnings", []).append(
                        f"Blatt '{label}' nicht gerendert: {type(e).__name__}: {e}")
                    _write_json(os.path.join(l1_dir, base + "_L1.json"), l1)   # L1 trotzdem sichern
                sheet_index.append({"label": label, "base": base})

            # Leere Blätter (Dokumentationsseiten) sind gar nicht erst importiert worden.
            # Aus einem früheren Lauf können aber noch Zeichnung und L1 herumliegen — der
            # Navigator listet das Verzeichnis, also müssen die Reste weg.
            for _label in skipped_sheets:
                _base = f"{project}_{re.sub(r'[^\w.-]', '_', _label)}"
                for _dir, _name in ((rnd_dir, _base + ".svg"), (rnd_dir, _base + ".png"),
                                    (l1_dir, _base + "_L1.json")):
                    try:
                        os.remove(os.path.join(_dir, _name))
                    except OSError:                       # nicht da = nichts zu tun
                        pass

            # --- ExBD-Modell + L2-Graph (aus derselben EDIF) -> import_L1/import_L2 ----
            os.makedirs(os.path.join(proj_dir, IMPORT_L2), exist_ok=True)
            try:
                _p("ExBD-Netzmodell / L2-Graph …", 0.58)
                model = build_exbd.build(src_path, conv, csv_path, ex_spec,
                                         manifest.get("connector_groups"))
                _write_json(os.path.join(l1_dir, f"{project}_ExBD.json"), model)
                g2 = build_l2.build(src_path, conv=conv, model=model, sheets=sheets)
                _write_json(os.path.join(proj_dir, IMPORT_L2, f"{project}_L2.json"), g2)
            except Exception as e:                        # Modell/Graph nie fatal für den Check
                gate.setdefault("warnings", []).append(
                    f"ExBD/L2-Erzeugung fehlgeschlagen: {type(e).__name__}: {e}")
                model = g2 = None

            # Build-Stempel schon hier schreiben: der teure Import steht auf der Platte.
            # Scheitert danach ein Checker/Report, bleibt der Cache trotzdem nutzbar
            # (am Ende des Laufs wird der Stempel mit dem vollständigen Gate erneuert).
            done_stages.add("import")
            _write_build_stamp(proj, sheet_index, gate, done_stages, manifest, skipped_sheets)

    # --- Neue Konfigurationen: Bauteile mit passendem Factsheet ohne Instanz anlegen ---
    # und gleich mitprüfen. Die Meldung reist in gate (Report) und summary (GUI) mit.
    new_instances = find_new_instances(sheets, manifest) if AUTO_INSTANCES else []
    if new_instances:
        add_instances(proj_dir, new_instances)
        manifest = load_project(proj_dir, require=False)["manifest"]
        proj["manifest"] = manifest
        gate["new_instances"] = new_instances
        _p("Neu konfiguriert: " + ", ".join(n["refdes"] for n in new_instances), None)

    # --- Projekt-Kontext: alles, was die Prüfschritte lesen (project_context.py) ------
    ctx = ProjectContext(
        proj_dir=proj_dir, project=project, manifest=manifest, conv=conv, ex_spec=ex_spec,
        exbom=exbom, schematic_path=src_path, schematic_format=proj["schematic_format"],
        csv_path=csv_path, pin_maps=proj["pin_maps"],
        sheets=sheets, refdes_sheet=refdes_sheet, model=model, g2=g2, gate=gate,
        factsheet_dir=FACTSHEETS, repo=REPO, load_factsheet=load_factsheet,
        model_path=os.path.join(proj_dir, IMPORT_L1, f"{project}_ExBD.json"), progress=progress)
    ctx.data["skipped_sheets"] = skipped_sheets

    # --- Analyse aus Modell+Graph (günstig, in BEIDEN Pfaden) ------------------------
    # Schritte der Phase „analysis“ (heute aus Plugins) arbeiten nur auf model+g2 und
    # laufen bei jedem Lauf neu, damit Änderungen der Projektdatei sofort wirken. Danach
    # schreiben die Plugins ihr Ergebnis (in BEIDEN Pfaden, sonst zeigte die App nach
    # einer reinen Konfigurationsänderung die Zahlen des letzten CAD-Imports).
    checker_registry.run_phase(ctx, "analysis")
    for p in active:
        if p.after_analysis:
            try:
                done_stages |= set(p.after_analysis(ctx, dump_l1) or ()) & want
            except Exception as e:
                gate.setdefault("warnings", []).append(
                    f"{p.title}: Ergebnis nicht geschrieben: {type(e).__name__}: {e}")

    # --- Sichten der Plugins -----------------------------------------------------------
    # Teuer (Layout-Optimierung), darum nur wenn nötig: nach einem echten Import, auf
    # Verlangen (force / stages) oder wenn der Zustand sie als veraltet meldet.
    _views_stale = (force or not cached
                    or _state0["stages"].get("views") in ("stale", "missing"))
    for p in active:
        drawn = {}
        if (p.views and "views" in want and _views_stale and dump_l1
                and model is not None and g2 is not None):
            _p(f"{p.title}: Sichten zeichnen …", 0.66)
            try:
                for name, l1v in p.views(ctx):
                    _draw_view(proj_dir, project, name, l1v)
                    drawn[name] = l1v
                done_stages.add("views")
            except Exception as e:                        # Sichten nie fatal für den Check
                gate.setdefault("warnings", []).append(
                    f"{p.title}: Sichten fehlgeschlagen: {type(e).__name__}: {e}")
        if p.after_views:
            p.after_views(ctx, drawn)

    # --- Alle übrigen Checker (Reihenfolge = Datenabhängigkeit, s. checker_registry) ----
    checker_registry.run_phase(ctx, "checks")
    all_findings = ctx.findings
    for i, f in enumerate(all_findings):
        f["id"] = findingslib.finding_id(f, i)
    totals = findingslib.counts(all_findings)             # {FEHLER,WARNUNG,HINWEIS,INFO}

    # Prüfabdeckung: Factsheet-Instanzen + bestätigte Bauteile (level OK, getrennt von
    # den Befunden). Eigenes Merkmal neben der Befund-Stufe, s. coverage.py.
    cov = coverage.compute(sheets, [ic for ic in ctx.instances if ctx.factsheet(ic)],
                           ctx.confirmations, all_findings)

    if report_path is None:
        report_path = os.path.join(proj_dir, REPORTS, f"{project}_report.md")
    report_dir = os.path.dirname(os.path.abspath(report_path))
    os.makedirs(report_dir, exist_ok=True)

    _p("Report erzeugen …", 0.97)
    bibliography.use_project(proj_dir)                   # Team-Verzeichnis vor dem Cache
    docs = bibliography.load_documents()
    report = report_md.render_report(
        project, src_path, sheets, sum(1 for ic in ctx.instances if ctx.factsheet(ic)),
        all_findings, checker_registry.report_sections(), totals, gate=gate, coverage=cov)
    with open(report_path, "w", encoding="utf-8") as fh:  # nur schreiben; Ausgabe macht main()
        fh.write(report)
    nachweis_path = os.path.join(report_dir, f"{project}_nachweis.md")
    with open(nachweis_path, "w", encoding="utf-8") as fh:
        fh.write(nachweis_md.render_nachweis(
            project, sheets, ctx.instances, ctx.factsheet, ctx.confirmations, cov,
            ctx.refdes_sheet, docs, version=appinfo.VERSION_FULL,
            inputs=input_stamps(proj), calculations=ctx.manifest.get("calculations")))

    n_err = totals.get("FEHLER", 0)                       # Gesamtbilanz = ALLE Checker
    n_warn = totals.get("WARNUNG", 0)
    n_import = sum(len(l1.get("style_findings", [])) for l1 in sheets.values())

    findings_path = os.path.join(report_dir, f"{project}_findings.json")
    _write_json(findings_path, {
        "project": project,
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "counts": totals, "findings": all_findings})
    _write_json(os.path.join(report_dir, f"{project}_confirmations.json"), {
        "project": project,
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "count": len(ctx.confirmations), "confirmations": ctx.confirmations})
    calcs_path = os.path.join(report_dir, f"{project}_calcs.json")
    _write_json(calcs_path, {
        "project": project,
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "calcs": ctx.calcs})
    _write_json(os.path.join(report_dir, f"{project}_coverage.json"), {
        "project": project,
        "generated": datetime.datetime.now().isoformat(timespec="seconds"), **cov})

    summary = {"project": project, "n_err": n_err, "n_warn": n_warn,
               "n_import": n_import, "report_path": report_path,
               "nachweis_path": nachweis_path,
               "findings_path": findings_path, "calcs_path": calcs_path,
               "source_schematic": src_path,
               "coverage": {**cov["totals"], "percent": coverage.percent(cov["totals"])},
               "inputs": input_stamps(proj),             # Traceability (Pfad+mtime der Quellen)
               "new_instances": gate.pop("new_instances", []),   # nur für DIESEN Lauf melden
               "generated": datetime.datetime.now().isoformat(timespec="seconds")}
    done_stages.add("checks")
    summary["stages"] = sorted(done_stages)               # was dieser Lauf erneuert hat
    _write_json(os.path.join(report_dir, f"{project}_summary.json"), summary)
    if sheet_index is None:                               # Cache-Pfad: Blattliste beibehalten
        sheet_index = (_read_stamp(proj_dir).get("sheets") or [])
    _write_build_stamp(proj, sheet_index, gate, done_stages, manifest, skipped_sheets)
    return summary


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    proj_dir = argv[0]                                     # der xaminer-Ordner (enthält die Projektdatei)
    report_path = None
    force = False
    i = 1
    while i < len(argv):
        if argv[i] == "--report" and i + 1 < len(argv):
            report_path = argv[i + 1]; i += 2
        elif argv[i] == "--force":                         # Cache ignorieren, alles neu importieren
            force = True; i += 1
        else:
            sys.exit(f"Unbekanntes Argument: {argv[i]}")
    try:
        summary = run(proj_dir, report_path, force=force)
    except MissingInputs as e:                             # headless: kein Dialog -> klarer Abbruch
        print("FEHLER: referenzierte Input-Datei(en) fehlen (Reparatur im Viewer):", file=sys.stderr)
        for it in e.items:
            where = it["path"] or "(kein Pfad deklariert)"
            print(f"  - {it['key']}: {it['declared']!r}  ->  {where}", file=sys.stderr)
        sys.exit(2)
    # Ausgabe gehört in die CLI (nicht in run(), das auch die GUI aufruft):
    with open(summary["report_path"], encoding="utf-8") as fh:
        print(fh.read())
    print(f"\n(Report gespeichert: {os.path.relpath(summary['report_path'], proj_dir)})")
    return summary["n_err"]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    # Exit: 0 = ohne FEHLER, 1 = mindestens ein FEHLER (MissingInputs -> 2, siehe main()).
    sys.exit(1 if main(sys.argv[1:]) else 0)
