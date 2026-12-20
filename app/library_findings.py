"""library_findings.py - Befunde der ganzen Library, auch für Teile ohne Schaltplan.

Prüft die Stammdaten aller Library-Teile eines Kunden (Bauteil-DB, abgeglichen über
„Bauteile ▸ Library neu laden“) mit den Regeln aus capabilities/checks/library_audit.py.
Welche Teile ein Projekt verwendet, kommt aus dem letzten Import der angegebenen
Projekte (import_L1/); es bestimmt die Spalte Projekt und die Reihenfolge. Die
Footprint- und Wicklungsregeln lesen die .pfl und .ssl aus den Library-Ordnern
(--footprints, in der App die Ordner aus „Library neu laden“); den Sollwert der
Wicklungen liefert das Factsheet des Teils (über den Bestellschlüssel gefunden).

Die Übergabeliste für den Kunden (Excel, fortgeschrieben: Status und Kommentar bleiben)
schreibt `export` bzw. die Option --xlsx; Aufbau in library_findings_xlsx.py. In der App:
Bauteile ▸ Library prüfen … (Plugin customer_library).

Aufruf:
  library_findings.py <conventions.json> [--project [NAME=]<xaminer-Ordner> ...]
                      [--footprints ORDNER ...] [--xlsx DATEI]
    NAME   Projektname in der Ausgabe (mehrere Ordner dürfen denselben tragen, z. B.
           drei Boards eines Projekts); ohne NAME der Projektname aus project.cix.
"""
import argparse
import datetime
import os
import sys

import paths  # noqa: F401  (Suchpfade)
import conventions
import library_audit
import library_findings_xlsx as lxlsx
import part_pattern
import project_probe
import pulsonix_pfl
import pulsonix_ssl
import yamlio
from project_file import load_sheets, manifest_path


def project_usage(projects):
    """{Bauteilname casefold: {Projektname …}} aus dem letzten Import der Projekte.
    projects: [(Name oder None, xaminer-Ordner)]."""
    usage = {}
    for name, folder in projects:
        name = name or _manifest_name(folder)
        sheets = load_sheets(folder)
        if not sheets:
            print(f"Warnung: {folder} hat keinen Import (erst das Projekt prüfen).",
                  file=sys.stderr)
        for l1 in sheets.values():
            for c in l1.get("components", []):
                if c.get("part"):
                    usage.setdefault(c["part"].casefold(), set()).add(str(name))
    return usage


class LibraryFindingsError(Exception):
    """Prüfung nicht möglich (Konvention ohne Kunde, Library nicht in der Bauteil-DB)."""


def project_order(projects):
    """Projektnamen in der Reihenfolge der Liste (jeder einmal)."""
    out = []
    for name, folder in projects:
        name = name or _manifest_name(folder)
        if name not in out:
            out.append(name)
    return out


def _manifest_name(folder):
    try:
        name = (yamlio.load(manifest_path(folder)) or {}).get("project")
    except OSError:
        name = None
    return str(name or os.path.basename(os.path.dirname(os.path.abspath(folder))))


def run(conv_path, projects, footprint_dirs=()):
    """(Kunde, Befunde, Zahl der Library-Teile, Zahl der Footprints) für die Library der
    Konvention; sortiert mit den Projekten in der Reihenfolge der Liste. footprint_dirs:
    Ordner mit den .pfl der Library (leer = ohne Footprint-Regeln)."""
    import partsdb
    customer = conventions.customer_of(conv_path)
    if not customer:
        raise LibraryFindingsError(f"{conv_path}: Konvention nennt keinen Kunden.")
    records = partsdb.library_records(customer)
    if not records:
        raise LibraryFindingsError(f"Library von {customer} ist nicht in der Bauteil-DB "
                                   f"(Bauteile ▸ Library neu laden).")
    conv = conventions.load(conv_path)
    footprints = pulsonix_pfl.read_folders(footprint_dirs)
    symbols = pulsonix_ssl.read_folders(footprint_dirs)
    windings, bondings = factsheet_facts(records, symbols, conv)
    found = library_audit.audit(records, conv, project_usage(projects), project_order(projects),
                                footprints, symbols, windings, bondings)
    return customer, found, len(records), len(footprints)


def factsheet_facts(records, symbols, conv):
    """Was das Factsheet eines Library-Teils (über den Bestellschlüssel gefunden) zum
    Vergleich beiträgt: ({Bauteilname: {label, coils}} aus `windings:` - nur für Teile,
    deren Symbol Wicklungen zeigt -, {Bauteilname: {label, pins}} = Bonding des bestellten
    Gehäuses)."""
    from checker_registry import factsheet_bonding
    from paths import FACTSHEETS
    index = project_probe.factsheet_index(FACTSHEETS)
    windings, bondings = {}, {}
    for rec in records:
        comp = {"part": rec["part_name"], "mpn_override": conv.mpn_override(rec["part_name"])}
        hit = part_pattern.best_factsheet(index, part_pattern.candidates(comp, rec.get("mpn")))
        if not hit:
            continue
        bonding = factsheet_bonding(hit[0], hit[1])
        if bonding:
            bondings[rec["part_name"]] = bonding
        if not any((symbols.get(row[1]) or {}).get("windings") for row in rec.get("pins") or ()):
            continue
        fs = yamlio.load(os.path.join(FACTSHEETS, hit[0]["file"])) or {}
        coils = [[str(p) for p in c.get("pins") or ()] for c in
                 (fs.get("windings") or {}).get("coils") or []]
        if coils:
            windings[rec["part_name"]] = {"label": f"Factsheet {hit[0]['file']}", "coils": coils}
    return windings, bondings


def default_xlsx(xaminer_dir, customer):
    """Vorgabe für die Übergabeliste: im xaminer-Ordner des offenen Projekts."""
    return os.path.join(xaminer_dir, f"{customer}_Library-Befunde.xlsx")


def export(conv_path, projects, xlsx_path, footprint_dirs=()):
    """Prüfen und die Übergabeliste fortschreiben. Rückgabe: (Kunde, Zeilen der Liste,
    Befunde des Laufs)."""
    customer, found, n_parts, n_fp = run(conv_path, projects, footprint_dirs)
    names = project_order(projects)
    rows = lxlsx.sort(lxlsx.merge(lxlsx.read(xlsx_path), found), names)
    info = [("Library", customer),
            ("Stand", datetime.datetime.now().strftime("%d.%m.%Y %H:%M")),
            ("Library-Teile geprüft", n_parts),
            ("Footprints gelesen", n_fp or "— (Footprint-Regeln nicht geprüft)"),
            ("Projekte", ", ".join(names) or "—"),
            ("Projektordner", "; ".join(os.path.abspath(f) for _, f in projects) or "—"),
            ("Schweregrad hoch", "Fehler am Bauteil selbst (Pinning, Polarität)"),
            ("Schweregrad mittel", "kann zu falscher Bestückung oder Fertigung führen "
                                   "(Gehäuse, Footprint, Anschluss als Bohrung)"),
            ("Schweregrad niedrig", "Unstimmigkeit ohne unmittelbare Folge (Value, "
                                    "Artikelnummer, Dublette, Name)"),
            ("Reihenfolge", "Projekte in der Reihenfolge oben, dann ungenutzte Teile; "
                            "Namenskonvention am Ende"),
            ("Status", " · ".join(lxlsx.STATUSES)),
            ("Fortschreiben", "Status und Kommentar pflegt der Kunde; ein neuer Lauf "
                              "behält sie, ergänzt neue Befunde und entfernt Zeilen, deren "
                              "Befund nicht mehr auftritt.")]
    for (prio, status), n in sorted(lxlsx.summary(rows).items(), key=str):
        info.append((f"Anzahl {prio} / {status}", n))
    lxlsx.write(xlsx_path, rows, info)
    return customer, rows, found


def _parse_project(arg):
    name, sep, folder = arg.partition("=")
    return (name, folder) if sep and not os.path.exists(arg) else (None, arg)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("conventions", help="knowledge/customers/<kunde>_conventions.json")
    ap.add_argument("--project", action="append", default=[], metavar="[NAME=]ORDNER")
    ap.add_argument("--footprints", action="append", default=[], metavar="ORDNER",
                    help="Ordner mit den Footprint-Libraries (.pfl)")
    ap.add_argument("--xlsx", help="Übergabeliste schreiben bzw. fortschreiben")
    args = ap.parse_args(argv)
    projects = [_parse_project(p) for p in args.project]
    try:
        if args.xlsx:
            customer, rows, found = export(args.conventions, projects, args.xlsx,
                                           args.footprints)
            print(f"{args.xlsx}: {len(rows)} Zeilen")
        else:
            customer, found, _, _ = run(args.conventions, projects, args.footprints)
    except LibraryFindingsError as e:
        raise SystemExit(str(e))
    print(f"Library {customer}: {len(found)} Befunde")
    for prio in library_audit.PRIORITIES:
        group = [f for f in found if f["priority"] == prio]
        print(f"\n== {prio}: {len(group)}")
        for f in group:
            pj = f" [{', '.join(f['projects'])}]" if f["projects"] else ""
            print(f"  {f['title']}: {f['part_name']} ({f['partition']}){pj}")
            print(f"      {f['msg']}")


if __name__ == "__main__":
    main()
