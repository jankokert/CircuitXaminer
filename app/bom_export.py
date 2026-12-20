"""
bom_export.py - Stückliste (BOM) eines Projekts als Excel erzeugen.

Brücke zwischen Projekt und capabilities/bom: sammelt die Bauteile aller Blätter
(import_L1), löst sie über die Bauteil-DB auf (`partmap.PartIndex`), nimmt Spalten und
Optionen aus project.cix (Block `bom:`) und die Projektdaten (Block `project_info:`,
gepflegt unter Projekt-Konfiguration; vorbelegt aus der Library-Konvention und den
Dokument-Eigenschaften des Schaltplans) und schreibt die Vorlage.

Aus der App: Datei ▸ Stückliste exportieren … (Dialog, `bom_dialog.py`) bzw.
Stückliste erneut erzeugen (gespeicherte Einstellungen). Ohne GUI:

    .venv\\Scripts\\python.exe app\\bom_export.py <xaminer-Ordner> [--calc] [--refresh]

Art „Kalkulation“ (`bom: mode: calc` bzw. `--calc`): Zeilen je MPN, dazu die Preise der
Lieferanten (capabilities/pricing, Zwischenspeicher je Benutzer; `--refresh` ruft neu ab)
und die Materialkosten je Platine und Losgröße (`bom_cost.py`). Einstellungen im Block
`bom: calculation:` (Zielstückzahl, Lieferanten, Losgrößen, Pauschalpreise, Spalten,
Ausgabe).
"""
import paths  # noqa: F401  (Suchpfade)

import datetime
import os
import sys

import bom
import bom_cost
import bom_xlsx
import conventions
import partmap
import project_info
import project_yaml
from check_project import load_project
from project_context import resolve_input
from project_file import manifest_path
from sheet_index import SheetIndex
import yamlio

CATALOG = os.path.join(paths.KNOWLEDGE, "bom", "bom_columns.yaml")
# Überlagerung des Katalogs (Kopfzeilen, Zusatzspalten) aus dem privaten Branding
CATALOG_OVERLAY = os.path.join(paths.APP, "assets", "branding", "bom_columns.yaml")
FLAT_PRICES = os.path.join(paths.KNOWLEDGE, "bom", "bom_flat_prices.yaml")
GENERIC_SOURCING = os.path.join(paths.KNOWLEDGE, "bom", "generic_sourcing.yaml")
# Standard-Vorlage: die des privaten Brandings, wenn vorhanden, sonst die neutrale.
TEMPLATE = os.path.join(paths.APP, "assets", "branding", "bom_template.xlsx")
if not os.path.isfile(TEMPLATE):
    TEMPLATE = os.path.join(paths.KNOWLEDGE, "bom", "bom_template.xlsx")
BOM_BLOCK = "bom"                    # Spalten + Optionen der Stückliste in project.cix

# Interner Schalter: Standard-Ausgabe als Formel, relativ zum xaminer-Ordner (dessen
# Elternordner ist das ECAD-Verzeichnis des Boards). Platzhalter in spitzen Klammern aus
# den Projektdaten (project_info.PLACEHOLDERS); eine im Dialog eingetragene Formel
# (`bom: output:`) geht vor. Ohne Endung wird .xlsx angehängt.
DEFAULT_OUTPUT = "../_DOCS/ASS_MD/BOM_<Kunde>_<Projekt>_Bill-of-Materials_Rev-<SCH-Version>"
# Interner Schalter: Standard-Ausgabe der Kalkulation (Art „Kalkulation“), gleiche
# Schreibweise; eine eigene Datei, damit die Stückliste nicht überschrieben wird.
DEFAULT_CALC_OUTPUT = "../_DOCS/ASS_MD/BOM_<Kunde>_<Projekt>_Kalkulation_Rev-<SCH-Version>"

# Projektdaten (project_info.INFO_FIELDS) -> Excel-Name der Vorlage
EXCEL_NAMES = {"customer": "Project_Customer", "name": "Project_Name",
               "schematic_version": "SCH_Version", "engineer": "SCH_Engineer",
               "author": "Author", "reviewer": "Reviewer", "pcba": "PCBA"}


def catalog():
    return bom.load_catalog(CATALOG, CATALOG_OVERLAY if os.path.isfile(CATALOG_OVERLAY)
                            else None)


def project(proj_dir):
    """load_project ohne Pflicht-Inputs (meldet den Schaltplan-Typ an)."""
    return load_project(proj_dir, require=False)


def info_effective(proj):
    """Projektdaten des Projekts (project_info.effective)."""
    return project_info.effective(proj["manifest"], proj.get("schematic"), proj.get("project"))


def components(proj_dir):
    """L1-Bauteile aller Schaltplanblätter (ohne Block-Sicht und ExBD)."""
    idx = SheetIndex(proj_dir)
    out = []
    for name in idx.names:
        l1 = idx.l1(name)
        if str(l1.get("level") or "").startswith("L1"):
            out.extend(l1.get("components") or [])
    return out


def variants(proj_dir):
    """(aktuelle Variante, alle Varianten) aus dem Import."""
    idx = SheetIndex(proj_dir)
    for name in idx.names:
        v = idx.l1(name).get("variant") or {}
        if v.get("all"):
            return v.get("current"), list(v["all"])
    return None, []


def attribute_names(comps):
    """Alle Bauteil-Attribute des Schaltplans (für eigene Spalten)."""
    return sorted({k for c in comps for k in (c.get("attrs") or {}) if not k.startswith("<")})


def _unit_lookup():
    import partsdb
    cache = {}

    def unit_of(category, field):
        if category not in cache:
            try:
                cache[category] = partsdb.get_schema(category).get("fields") or {}
            except Exception:
                cache[category] = {}
        return (cache[category].get(field) or {}).get("unit") or ""
    return unit_of


def customer_library(proj):
    """Library des Projekts aus der Bauteil-DB: {Bibliotheksteil (casefold):
    (Library-Datei, Artikelnummer)} — für den Abgleich der Artikelnummern."""
    try:
        import partsdb
        rows = partsdb.library_part_names(
            conventions.customer_of(proj["manifest"].get("conventions")))
    except Exception:
        return {}
    out = {}
    for name, lib, article in rows:
        out.setdefault(name.casefold(), (lib, article))
    return out


def expand_output(proj, formula):
    """Ausgabe-Formel ('…/BOM_<Kunde>_<Projekt>_Rev-<SCH-Version>') mit den Projektdaten
    füllen, relativ zum xaminer-Ordner; ohne Endung .xlsx. ValueError bei einem
    unbekannten Platzhalter."""
    path = project_info.fill(formula, info_effective(proj))
    return path if path.lower().endswith(".xlsx") else path + ".xlsx"


def default_output(proj):
    """Standard-Ausgabe (DEFAULT_OUTPUT) mit den Projektdaten, relativ zum xaminer-Ordner."""
    return expand_output(proj, DEFAULT_OUTPUT)


def output_formula(cfg):
    """Ausgabe-Formel der gewählten Art: die Kalkulation hat ihre eigene Datei."""
    if cfg.get("mode") == bom.CALC:
        return (cfg.get("calculation") or {}).get("output") or DEFAULT_CALC_OUTPUT
    return cfg.get("output") or DEFAULT_OUTPUT


def output_path(proj, cfg):
    return resolve_input(proj["xaminer_dir"], expand_output(proj, output_formula(cfg)))


def flat_prices():
    """Pauschalpreise generischer Bauteile {Gruppe: Stückpreis} (knowledge/bom)."""
    return dict((yamlio.load(FLAT_PRICES) or {}).get("prices") or {})


def generic_rules():
    """Regeln für die Suche nach Herstellerteilen generischer Bauteile (knowledge/bom)."""
    return yamlio.load(GENERIC_SOURCING) or {}


def supplier_titles():
    """Lieferanten der Kalkulation {Schlüssel: Anzeigename}."""
    import price_sources
    return {s: price_sources.title(s) for s in price_sources.SUPPLIERS}


def add_prices(table, calc, refresh=False, progress=None):
    """Preise der Kalkulation abrufen und in die Tabelle rechnen (`bom_cost.apply`).
    Rückgabe {Lieferant: Ergebnis von price_sources.lookup ohne `results`}.
    `progress(i, n, Text)` meldet den Fortschritt, False bricht ab."""
    import price_sources
    calc["suppliers"] = [s for s in calc["suppliers"] if s in price_sources.SUPPLIERS]
    mpns = bom_cost.priced_mpns(table)
    rules = generic_rules()
    items = bom_cost.generic_items(table) if calc.get("generic_alternatives") else {}
    prices, generics, runs = {}, ({} if calc.get("generic_alternatives") else None), {}
    for s in calc["suppliers"]:
        name = price_sources.title(s)
        report = ((lambda i, n, text, name=name: progress(i, n, f"{name}: {text}"))
                  if progress else None)
        res = price_sources.lookup(s, mpns, refresh=refresh, progress=report)
        prices[s] = res.pop("results")
        runs[s] = res
        if items and not res["stopped"]:
            gen = price_sources.lookup_generic(s, items, rules, refresh=refresh, progress=report)
            generics[s] = gen.pop("results")
            for k in ("fetched", "cached"):
                res[k] += gen[k]
            res["failed"] += gen["failed"]
            res["stopped"] = gen["stopped"]
    titles = {s: price_sources.title(s) for s in calc["suppliers"]}
    bom_cost.apply(table, calc, prices, titles,
                   flat_prices() if calc.get("flat_prices") else None,
                   generics, int(rules.get("alternatives") or 3))
    return runs


def template_path(proj, cfg):
    if cfg.get("template"):
        return resolve_input(proj["xaminer_dir"], cfg["template"])
    return TEMPLATE


def export(proj_dir, cfg=None, refresh_prices=False, progress=None):
    """Stückliste schreiben. `cfg` = Einstellungen (Standard: Block `bom:` aus
    project.cix). Rückgabe {path, rows, quantity, missing_mpn (RefDes ohne MPN),
    exclude_unmatched (Ausnahmen ohne Treffer)}; bei der Art Kalkulation zusätzlich
    `calc` = {quantity, stats: bom_cost-Statistik je Lieferant, runs: Abruf je Lieferant,
    titles}. `refresh_prices` übergeht den Preis-Zwischenspeicher, `progress` wie bei
    `add_prices`."""
    proj = project(proj_dir)
    cfg = bom.config(proj["manifest"].get(BOM_BLOCK) if cfg is None else cfg)
    info = info_effective(proj)
    if not cfg.get("variant"):
        cfg["variant"] = variants(proj_dir)[0]
    library = customer_library(proj) if cfg.get("flag_articles") else None
    conv = conventions.load(proj["manifest"].get("conventions"))
    partmap.use_conventions(proj["manifest"].get("conventions"))
    partmap.use_part_mpns(proj["manifest"].get("part_mpns"))
    table = bom.build(components(proj_dir), partmap.PartIndex().resolve, cfg, catalog(),
                      _unit_lookup(), library, conv.package_from_name, conv.is_standard_part)
    calc_info = None
    if cfg["mode"] == bom.CALC:
        calc = cfg["calculation"]
        runs = add_prices(table, calc, refresh_prices, progress)
        calc_info = {"quantity": calc["quantity"], "stats": table["price_stats"],
                     "runs": runs, "titles": supplier_titles()}
    now = datetime.datetime.now()
    meta = {excel: info.get(key) for key, excel in EXCEL_NAMES.items()}
    meta.update({
        "Data_Source": os.path.basename(proj.get("schematic") or ""),
        "Variant": cfg.get("variant") or "",
        "Report_Date": now.strftime("%d.%m.%Y"),
        "Report_Time": now.strftime("%H:%M"),
    })
    out = output_path(proj, cfg)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bom_xlsx.write(template_path(proj, cfg), out, meta, table)
    missing = [ref for r in table["rows"] if r["missing_mpn"] and not r["dnp"]
               for ref in r["refs"]]
    return {"path": out, "rows": len(table["rows"]),
            "quantity": bom.total_quantity(table["rows"]), "missing_mpn": missing,
            "exclude_unmatched": table["exclude_unmatched"], "calc": calc_info}


def calc_summary(calc_info):
    """Ergebnis der Kalkulation als Textzeilen (Meldung der App, Konsole)."""
    lines = []
    for s, st in calc_info["stats"].items():
        name, run = calc_info["titles"].get(s, s), calc_info["runs"].get(s) or {}
        lines.append(f"{name}: {_eur(st['per_board'])} je Platine, {_eur(st['total'])} für "
                     f"{calc_info['quantity']} Platinen")
        lines.append(f"  Preise: {run.get('fetched', 0)} abgerufen, {run.get('cached', 0)} aus "
                     f"dem Zwischenspeicher")
        if st["alternatives"]:
            lines.append(f"  {st['alternatives']} generische Positionen über Herstellerteile "
                         f"(Median, Blatt „{bom_cost.ALT_SHEET}“)")
        if st["flat"]:
            lines.append(f"  {st['flat']} Positionen mit Pauschalpreis")
        if st["missing"]:
            lines.append(f"  ohne Preis ({len(st['missing'])} Bauteile, in der Summe nicht "
                         f"enthalten): " + ", ".join(bom.compress_refs(st["missing"])))
        if run.get("failed"):
            lines.append("  Abruf fehlgeschlagen: " + ", ".join(run["failed"]))
        if run.get("stopped"):
            lines.append(f"  Abruf unvollständig: {run['stopped']}")
    return lines


def _eur(value):
    return f"{value:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def save_settings(proj_dir, cfg):
    """Einstellungen (`bom:`) in project.cix schreiben (app-verwalteter Block,
    Kommentare außerhalb bleiben)."""
    keep = {k: v for k, v in cfg.items() if v not in (None, "", [])}
    if isinstance(keep.get("calculation"), dict):
        keep["calculation"] = {k: v for k, v in keep["calculation"].items()
                               if v not in (None, "", [])}
    project_yaml.set_block(manifest_path(proj_dir), [BOM_BLOCK], keep)


def main(argv):
    args = [a for a in argv[1:] if not a.startswith("--")]
    flags = set(argv[1:]) - set(args)
    if len(args) != 1 or flags - {"--calc", "--refresh"}:
        print(__doc__)
        return 2
    cfg = None
    if "--calc" in flags:                            # Kalkulation, sonst die gespeicherte Art
        cfg = dict(project(args[0])["manifest"].get(BOM_BLOCK) or {}, mode=bom.CALC)
    try:
        res = export(args[0], cfg, refresh_prices="--refresh" in flags)
    except PermissionError as e:
        print(f"Datei gesperrt (in Excel geöffnet?): {e.filename}")
        return 1
    print(f"Stückliste: {res['path']}  ({res['rows']} Zeilen, {res['quantity']} Bauteile)")
    if res["calc"]:
        print("\n".join(calc_summary(res["calc"])))
    if res["missing_mpn"]:
        print("ohne MPN: " + ", ".join(res["missing_mpn"]))
    if res["exclude_unmatched"]:
        print("Ausnahmen ohne Treffer: " + "; ".join(res["exclude_unmatched"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
