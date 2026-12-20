#!/usr/bin/env python3
"""
skills/import/manual_parts_import.py

Import-Skill für von Hand gepflegte Bauteil-Stammdaten (parts/part_params),
bei denen die Herstellerteilenummer (HTN/MPN) führend ist - unabhängig von
einer CAD-Library. Gedacht für Werte, die in keiner API stehen: allen voran die
sicherheitskritischen ATEX/IECEx-/Isolationswerte von Trennern/Optokopplern,
aber auch Datenblatt-Kennwerte wie die Feedback-Referenzspannung einstellbarer
Regler (fb_ref_voltage).

Warum ein eigener Skill statt "cli.py import":
- macht die Herkunft explizit (source="manual", höchster Rang im Merge von
  upsert_records() -> Digikey-Läufe können diese Werte nie überschreiben);
- prüft vor dem Schreiben, dass jeder Datensatz ein Ex-Bauteil auch mit einem
  Quellenbeleg (ex_reference) versehen ist - Ex-Angaben ohne Nachweis werden
  abgewiesen, nicht still übernommen;
- ist deterministisch wiederholbar auf VERSIONIERTEN Stammdateien unter `data/`
  (YAML oder JSON), statt dass die Werte im Chat neu "interpretiert" werden.

Partielle Overlays: Ein Record muss KEIN vollständiges Bauteil sein. Ist die MPN
bereits (z.B. per Digikey) angereichert, genügt ein Overlay mit nur den Feldern,
die die manuelle Ebene beisteuert (z.B. sense_input, fb_ref_voltage, ex_*). Pflicht-
felder des Schemas (z.B. package) dürfen aus dem vorhandenen Stand kommen; die
Validierung läuft gegen den ZUSAMMENGEFÜHRTEN Datensatz (upsert_records, dry_run).

Die DB (`db/parts.db`) ist eine generierbare Arbeitsdatei (gitignored). Die
versionierte Wahrheit der manuellen Ebene sind die Dateien unter `data/` -
thematisch aufgeteilt (z.B. ex_parts.yaml, regulator_params.yaml). `--all`
spielt die GESAMTE manuelle Ebene in einem Lauf zurück (Reihenfolge sortiert),
z.B. nach einem DB-Neuaufbau.

Eingabeformat (Liste von Records im upsert_records()-Format), YAML oder JSON.
Optionales `_comment`/`note`-Feld je Record ist erlaubt (Doku; wird beim
Schreiben ignoriert). YAML-Beispiel:

    - mpn: ISO7021DR
      manufacturer: Texas Instruments
      category: digital_isolator
      params:
        package: SOIC-8
        ex_approved: true
        ex_reference: "ti.com ... ATEX/IECEx"

Nutzung:
  python skills/import/manual_parts_import.py --all --dry-run   # ganze data/-Ebene
  python skills/import/manual_parts_import.py --all
  python skills/import/manual_parts_import.py data/ex_parts.yaml # einzelne Datei
"""
import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"
sys.path.insert(0, str(BASE_DIR))
from partsdb.cli import upsert_records  # noqa: E402

try:
    import yaml
except ImportError:                                        # pragma: no cover
    yaml = None


def load_records(path: Path) -> list[dict]:
    """Records aus YAML (.yaml/.yml) oder JSON (.json) laden. Immer eine Liste."""
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".yaml", ".yml"):
        if yaml is None:
            raise SystemExit("PyYAML nicht installiert - für YAML-Dateien nötig.")
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    if data is None:
        return []
    return [data] if isinstance(data, dict) else list(data)


def gather_files(explicit: str | None) -> list[Path]:
    """Zu importierende Dateien: eine explizite ODER die gesamte data/-Ebene."""
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            p = BASE_DIR / p
        return [p]
    files = sorted(DATA_DIR.glob("*.yaml")) + sorted(DATA_DIR.glob("*.yml")) \
        + sorted(DATA_DIR.glob("*.json"))
    return files


def check_ex_provenance(records: list[dict]) -> list[str]:
    """Ex-Angaben ohne Quellenbeleg abweisen. Ein als eigensicher gekennzeichnetes
    Bauteil ohne ex_reference wäre eine unbelegte sicherheitsrelevante Behauptung -
    genau das soll die manuelle Ebene verhindern."""
    problems = []
    for rec in records:
        params = rec.get("params", {})
        if params.get("ex_approved") and not params.get("ex_reference"):
            problems.append(
                f"{rec.get('mpn', '<ohne MPN>')}: ex_approved=true, aber kein "
                f"ex_reference (Quellenbeleg pflicht bei Ex-Angaben)"
            )
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Manuelle Bauteil-Stammdaten (HTN führend) importieren (YAML/JSON)")
    parser.add_argument("file", nargs="?",
                        help="Einzelne YAML/JSON-Datei. Ohne Angabe: --all nutzen.")
    parser.add_argument("--all", action="store_true",
                        help="Gesamte manuelle Ebene: alle data/*.yaml und data/*.json")
    parser.add_argument("--dry-run", action="store_true",
                        help="Nur validieren und zeigen, nichts schreiben")
    args = parser.parse_args()

    if not args.file and not args.all:
        parser.error("Entweder eine Datei angeben oder --all verwenden.")

    files = gather_files(None if args.all else args.file)
    if not files:
        print(f"Keine Eingabedateien gefunden (data/ unter {DATA_DIR}).")
        return

    records: list[dict] = []
    for f in files:
        recs = load_records(f)
        print(f"Datei: {f.relative_to(BASE_DIR)}  ->  {len(recs)} Datensätze")
        records.extend(recs)
    print(f"\nDatensätze gesamt: {len(records)}\n")

    # 1. Ex-Belegpflicht (harte Vorbedingung).
    provenance_problems = check_ex_provenance(records)
    if provenance_problems:
        print("ABBRUCH - Ex-Angaben ohne Quellenbeleg:")
        for p in provenance_problems:
            print(f"  {p}")
        raise SystemExit(1)

    # 2. Schemavalidierung sichtbar machen - MERGE-BEWUSST: ein Pflichtfeld darf
    #    aus dem bereits vorhandenen (z.B. per Digikey angereicherten) Datensatz
    #    kommen, sodass ein reiner Overlay nur die Nicht-Basis-Felder trägt.
    #    Deshalb Vorschau über upsert_records(dry_run=True) statt Standalone-Check.
    preview = upsert_records(records, source="manual", dry_run=True)
    ok_mpns = set(preview["imported_mpns"])
    for rec in records:
        mpn = rec.get("mpn", "<ohne MPN>")
        print(f"  [{'OK ' if mpn in ok_mpns else 'FEHLER'}] {mpn:24s} {rec.get('category', '')}")
    for err in preview["errors"]:
        print(f"           - {err}")

    if args.dry_run:
        print("\n--dry-run: nichts geschrieben.")
        return
    if preview["errors"]:
        print("\nEs gibt Validierungsfehler - nichts geschrieben. Bitte data-Datei korrigieren.")
        raise SystemExit(1)

    result = upsert_records(records, source="manual")
    print(f"\nImport: {result['imported']} geschrieben, {len(result['errors'])} Fehler")
    for err in result["errors"]:
        print(f"  FEHLER: {err}")
    if result["imported"]:
        print("Danach optional: python skills/verify/iecex_check.py --all")


if __name__ == "__main__":
    main()
