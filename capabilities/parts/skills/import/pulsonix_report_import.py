#!/usr/bin/env python3
"""
skills/import/pulsonix_report_import.py

Import-Skill für den Pulsonix-Report **"Part Details"** (Library Manager ->
Reports -> Part Details, als .txt). Nur dieses Format: der Report "Library
Contents (Parts)" hat weder Pin-Anzahl noch Part-Typ und wird abgelehnt.
Beim Export in Pulsonix "include subfolders" setzen, sonst fehlen Libraries
in Unterordnern (z.B. New_Components) - der Abgleich würde ihre Teile dann
als entfallen melden.

Was dieser Importer macht:
- Parst den Report in Part-Blöcke (ein Block je Bauteil in einer .pal).
- Übernimmt nur Stammdaten: part_name (in der CAD-Library eindeutig),
  Library-Datei, Description, Family, Name Stem, Type, Pin-Anzahl, den
  DEFAULT-Footprint (Zeile mit "(Default)"; bei mehreren Footprints steht er
  nicht immer in der ersten Zeile) sowie die Attribute "Value" und
  Artikelnummer (Attributname je Kunde: erp_number_attr der Konvention,
  Kunde "Artikelnummer" -> article_no).
- Überspringt die Pin- und Gate-Tabellen.
- Schreibt keine elektrischen Parameter - die kommen beim Anreichern.

Geschrieben wird über partsdb.cli.sync_library_parts(): Abgleich statt
Ergänzen (neu / geändert / entfallen). Ohne --apply nur ein Probelauf.
Die Report-Datei bleibt liegen; nach --apply landet eine Kopie mit
Datumsstempel in processed/ (Audit-Trail).

Eingabe (Ausschnitt):
  ADC_X01_QFN32
  ------------------
          Last Saved:     16.01.2026 10:15:55
          Description:    AD Konverter
          Family:         Wandler
          Name Stem:      N
          Type:           Normal
          Number of Pins: 33
          Footprints:     Q5FN32_MO-220-VHHD-5
                          Q5FN32_MO-220-VHHD-5_60PP    (Default)
          Attributes:     Artikelnummer = 47110004
                          Value = ADC_X01

Normalisierter Record:
  {"part_name": "ADC_X01_QFN32", "partition": "Regler.pal",
   "customer": "ACME", "description": "AD Konverter", "family": "Wandler",
   "name_stem": "N", "part_type": "Normal", "pin_count": 33,
   "footprint": "Q5FN32_MO-220-VHHD-5_60PP", "value_raw": "ADC_X01",
   "article_no": "47110004", "mpn": None,
   "last_saved_pulsonix": "16.01.2026 10:15:55"}

Nutzung:
  python skills/import/pulsonix_report_import.py "<AllLibraries (Part Details).txt>" --customer KUNDE
  python skills/import/pulsonix_report_import.py "<…>.txt" --customer KUNDE --apply
Optional: --allow-missing-libraries (Teile ganzer, im Report fehlender .pal entfernen)
"""
import argparse
import json
import re
import shutil
import sys
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
CUSTOMERS_DIR = BASE_DIR.parent.parent / "knowledge" / "customers"
sys.path.insert(0, str(BASE_DIR))
from partsdb.cli import sync_library_parts, format_sync_result  # noqa: E402

REPORT_TITLE = "Part Details"
LIB_FILE_RE = re.compile(r"^[A-Za-z]:\\.*\.pal\s*$", re.IGNORECASE)
KEY_RE = re.compile(r"^(Last Saved|Description|Family|Group|Name Stem|Type|Number of Pins|"
                    r"Footprints|Attributes|Pin Attributes):\s*(.*)$")
DEFAULT_MARK = "(Default)"


class ReportFormatError(ValueError):
    """Datei ist kein Pulsonix-'Part Details'-Report."""


def _is_header(lines: list[str], i: int) -> bool:
    """Part-Kopf: Zeile ohne Einrückung, darunter eine reine Strichlinie."""
    line = lines[i]
    stripped = line.strip()
    return (bool(line) and not line[0].isspace() and set(stripped) != {"-"}
            and i + 1 < len(lines) and lines[i + 1].strip() != ""
            and set(lines[i + 1].strip()) == {"-"})


def _header_name(lines: list[str], i: int) -> str:
    """Part-Name der Kopfzeile, so wie er in der Library steht. Nicht strippen: ein
    Leerzeichen am Namensende gehört zum Namen (Pulsonix unterstreicht es mit), der
    Schaltplan trägt es dann ebenso. Die Strichlinie gibt die Länge vor; was darüber
    hinaus an Leerraum folgt, ist Füllung des Reports."""
    line, dashes = lines[i], len(lines[i + 1].rstrip())
    return line[:max(len(line.rstrip()), dashes)]


def parse_report(text: str) -> tuple[dict, list[dict]]:
    """(meta, blöcke). meta: report_written, library_paths (volle .pal-Pfade).
    Löst ReportFormatError aus, wenn die Datei kein Part-Details-Report ist."""
    lines = text.lstrip("﻿").splitlines()
    first = next((l.strip() for l in lines if l.strip()), "")
    if first != REPORT_TITLE:
        raise ReportFormatError(
            f"Erwartet Pulsonix-Report '{REPORT_TITLE}', gefunden '{first}'. "
            f"Bitte im Library Manager 'Part Details' exportieren (mit 'include subfolders').")

    meta = {"report_written": None, "library_paths": []}
    blocks: list[dict] = []
    current_lib = None
    block = None
    mode = None                     # "footprints" | "attributes" | None
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("Report Written"):
            meta["report_written"] = stripped.partition(":")[2].strip()
        elif LIB_FILE_RE.match(stripped):
            current_lib = stripped
            meta["library_paths"].append(stripped)
            block, mode = None, None
        elif current_lib and _is_header(lines, i):
            block = {"partition": current_lib.split("\\")[-1], "part_name": _header_name(lines, i),
                     "attributes": {}, "footprints": []}
            blocks.append(block)
            mode = None
            i += 2
            continue
        elif block is not None:
            m = KEY_RE.match(stripped)
            if not stripped:
                # Leerzeile beendet die Footprint-Liste; im Attributblock kommen
                # Leerzeilen mittendrin vor (leere Attribute) - der endet erst
                # mit 'Pin Attributes:'.
                if mode == "footprints":
                    mode = None
            elif m:
                key, val = m.group(1), m.group(2).strip()
                mode = None
                if key == "Footprints":
                    mode = "footprints"
                    if val:
                        block["footprints"].append(val)
                elif key == "Attributes":
                    mode = "attributes"
                    if "=" in val:
                        k, _, v = val.partition("=")
                        block["attributes"][k.strip()] = v.strip()
                elif key == "Pin Attributes":
                    block = None    # ab hier Pin-/Gate-Tabellen bis zum nächsten Part
                else:
                    block[key] = val
            elif mode == "footprints":
                block["footprints"].append(stripped)
            elif mode == "attributes" and "=" in stripped:
                k, _, v = stripped.partition("=")
                block["attributes"][k.strip()] = v.strip()
        i += 1
    return meta, blocks


def default_footprint(footprints: list[str]) -> str | None:
    """Der mit '(Default)' markierte Footprint, sonst der einzige/erste."""
    for fp in footprints:
        if fp.endswith(DEFAULT_MARK):
            return fp[: -len(DEFAULT_MARK)].strip()
    return footprints[0].strip() if footprints else None


def erp_attr_for(customer: str) -> str | None:
    """Name des Artikelnummer-Attributs dieses Kunden ('erp_number_attr' in
    knowledge/customers/<kunde>_conventions.json, z. B. 'Artikelnummer'). Ohne
    Konvention oder Schlüssel None: dann wird keine Artikelnummer übernommen."""
    path = CUSTOMERS_DIR / f"{customer.lower()}_conventions.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get("erp_number_attr") or None


def normalize(blocks: list[dict], customer: str) -> list[dict]:
    erp_attr = erp_attr_for(customer)
    records = []
    for b in blocks:
        try:
            pin_count = int(b["Number of Pins"]) if b.get("Number of Pins") else None
        except ValueError:
            pin_count = None
        records.append({
            "part_name": b["part_name"],
            "partition": b.get("partition"),
            "customer": customer,
            "description": b.get("Description") or None,
            "family": b.get("Family") or None,
            "name_stem": b.get("Name Stem") or None,
            "part_type": b.get("Type") or None,
            "pin_count": pin_count,
            "footprint": default_footprint(b["footprints"]),
            "value_raw": b["attributes"].get("Value") or None,
            "article_no": (b["attributes"].get(erp_attr) or None) if erp_attr else None,
            "mpn": None,
            "last_saved_pulsonix": b.get("Last Saved") or None,
        })
    return records


def _saved_key(stamp: str | None) -> str:
    """'16.06.2026 14:58:25' -> '2026-06-16 14:58:25' (sortierbar)."""
    m = re.match(r"(\d\d)\.(\d\d)\.(\d{4})\s*(.*)", stamp or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)} {m.group(4)}" if m else ""


def read_report(path: Path, customer: str) -> tuple[dict, list[dict]]:
    """Report lesen + normalisieren. meta ergänzt um parts, libraries, newest_saved."""
    meta, blocks = parse_report(Path(path).read_text(encoding="utf-8-sig"))
    records = normalize(blocks, customer)
    newest = max(records, key=lambda r: _saved_key(r["last_saved_pulsonix"]), default=None)
    meta.update({
        "source_file": str(path),
        "parts": len(records),
        "libraries": sorted({r["partition"] for r in records}),
        "newest_saved": newest["last_saved_pulsonix"] if newest else None,
    })
    return meta, records


def archive_copy(path: Path) -> Path:
    """Kopie des Reports mit Datumsstempel nach processed/ - das Original bleibt."""
    target_dir = BASE_DIR / "processed"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{path.stem}_{date.today().isoformat()}{path.suffix}"
    shutil.copy2(path, target)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Pulsonix 'Part Details'-Report -> library_parts (Abgleich)")
    parser.add_argument("report_file", help="Pfad zum Pulsonix 'Part Details'-Report (.txt)")
    parser.add_argument("--customer", required=True, help="Kunde dieser Library (z.B. ACME)")
    parser.add_argument("--apply", action="store_true", help="Abgleich schreiben (sonst nur Probelauf)")
    parser.add_argument("--allow-missing-libraries", action="store_true",
                        help="Teile von .pal-Dateien entfernen, die im Report ganz fehlen")
    parser.add_argument("--verbose", action="store_true", help="Alle Namen statt der ersten je Liste")
    args = parser.parse_args()

    path = Path(args.report_file)
    try:
        meta, records = read_report(path, args.customer)
    except ReportFormatError as exc:
        sys.exit(f"FEHLER: {exc}")

    print(f"Report: {path.name}  (geschrieben {meta['report_written']})")
    print(f"  {meta['parts']} Teile in {len(meta['libraries'])} Libraries, "
          f"neuester Speicherstempel {meta['newest_saved']}")

    result = sync_library_parts(records, args.customer, source="pulsonix_report", apply=args.apply,
                                allow_missing_libraries=args.allow_missing_libraries)
    print(format_sync_result(result, limit=None if args.verbose else 15))
    if result["applied"]:
        print(f"\nKopie abgelegt: {archive_copy(path)}")
    elif not result.get("blocked"):
        print("\nProbelauf - nichts geschrieben. Übernehmen mit --apply.")


if __name__ == "__main__":
    main()
