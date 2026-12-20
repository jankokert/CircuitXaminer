r"""
verify_import.py - Selbst-Verifikation des KiCad-Imports am Beispiel Olimex ESP32-EVB.

Prüft den Import gegen Quellen, die NICHT aus unserem Leser stammen
(docs/kicad-importer-plan.md §2):

  R1  Netzliste von kicad-cli (KiCad lokal installiert): Pins je Netz, Netznamen,
      Bauteile — Soll 100 %.
  R2  Textschicht des Hersteller-PDFs: Lage jedes sichtbaren RefDes-/Wert-Felds und
      jedes Labels — Soll: alles gefunden, Abstand <= TOL_MM.
  R3  Dieselbe Schaltung im neuesten Format (kicad-cli sch upgrade): L1 identisch.

    .venv\Scripts\python.exe example-projects\esp32-evb\verify_import.py [r1] [r2] [r3]
    .venv\Scripts\python.exe example-projects\esp32-evb\verify_import.py --sch <x.kicad_sch> [--pdf <x.pdf>]

Ohne Angabe laufen alle Prüfungen; ohne kicad-cli entfallen R1/R3 mit Hinweis.
Zwischenstände nach out/kicad-verify/<Name>/. Exit 0 = alles erfüllt.
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "capabilities", "schematic"))

import kicad_sch  # noqa: E402

SCH = os.path.join(HERE, "cad_input", "HARDWARE", "REV-L", "ESP32-EVB_Rev_L.kicad_sch")
PDF = os.path.splitext(SCH)[0] + ".pdf"
TOL_MM = 0.6                      # Feldanker zum Wortrahmen im PDF (Unterlänge der Schrift)
PT_PER_MM = 72 / 25.4


def kicad_cli():
    found = shutil.which("kicad-cli")
    if found:
        return found
    cands = sorted(glob.glob(r"C:\Program Files\KiCad\*\bin\kicad-cli.exe"))
    return cands[-1] if cands else None


def out_dir(sch):
    d = os.path.join(REPO, "out", "kicad-verify", os.path.splitext(os.path.basename(sch))[0])
    os.makedirs(d, exist_ok=True)
    return d


# --- R1: Netzliste ----------------------------------------------------------------

def reference_netlist(cli, sch, out):
    xml = os.path.join(out, "ref_netlist.xml")
    subprocess.run([cli, "sch", "export", "netlist", "--format", "kicadxml", "-o", xml, sch],
                   check=True, capture_output=True)
    root = ET.parse(xml).getroot()
    nets = {}
    for n in root.iter("net"):
        nets[n.get("name")] = frozenset((nd.get("ref"), nd.get("pin")) for nd in n.iter("node"))
    comps = {c.get("ref"): {"value": c.findtext("value"), "footprint": c.findtext("footprint")}
             for c in root.iter("comp")}
    return nets, comps


def check_r1(cli, sch, out):
    import kicad_prj
    ref_nets, ref_comps = reference_netlist(cli, sch, out)
    prj = kicad_prj.load(sch)
    ours = {}
    for net in prj.netlist():
        ours[net["kicad_name"]] = frozenset((n["refdes"], n["pin"]) for n in net["nodes"])
    our_comps = {c["refdes"]: c for c in prj.components()}
    ok = True
    by_set_ref = {v: k for k, v in ref_nets.items()}
    by_set_our = {v: k for k, v in ours.items()}
    miss = [k for k, v in ref_nets.items() if v not in by_set_our]
    extra = [k for k, v in ours.items() if v not in by_set_ref]
    renamed = [(by_set_ref[v], k) for k, v in ours.items() if v in by_set_ref and by_set_ref[v] != k]
    print(f"R1 Netze: Referenz {len(ref_nets)}, Import {len(ours)}; "
          f"Pin-Mengen abweichend {len(miss)}/{len(extra)}, Namen abweichend {len(renamed)}")
    for k in miss[:15]:
        print(f"   nur Referenz: {k}: {sorted(ref_nets[k])[:8]}")
    for k in extra[:15]:
        print(f"   nur Import:   {k}: {sorted(ours[k])[:8]}")
    for a, b in renamed[:15]:
        print(f"   Name: Referenz {a!r} <-> Import {b!r}")
    ok = not (miss or extra or renamed)
    cmiss = sorted(set(ref_comps) - set(our_comps))
    cextra = sorted(set(our_comps) - set(ref_comps))
    cval = sorted(r for r in set(ref_comps) & set(our_comps)
                  if (ref_comps[r]["value"] or "") != (our_comps[r]["value"] or ""))
    print(f"R1 Bauteile: Referenz {len(ref_comps)}, Import {len(our_comps)}; "
          f"fehlen {cmiss[:10]}, überzählig {cextra[:10]}, Wert abweichend {cval[:10]}")
    return ok and not (cmiss or cextra or cval)


# --- R2: PDF-Textschicht ------------------------------------------------------------

def pdf_words(pdf):
    import pymupdf
    doc = pymupdf.open(pdf)
    words = defaultdict(list)                         # Text -> [(x0, y0, x1, y1) in mm]
    for w in doc[0].get_text("words"):
        words[w[4]].append(tuple(v / PT_PER_MM for v in w[:4]))
    return words


def _field_offset(pt, box):
    """(quer, längs): Abstand des Feldankers zum Wortrahmen quer und längs zur
    Schreibrichtung. KiCad legt die unsichtbare Textschicht des PDFs mittig über den
    Strichtext, aber mit eigener Schriftbreite — quer stimmt die Lage exakt, längs nur
    ungefähr (Anker am Textende je nach Ausrichtung)."""
    x, y = pt
    dx = max(box[0] - x, 0, x - box[2])
    dy = max(box[1] - y, 0, y - box[3])
    vertical = (box[3] - box[1]) > (box[2] - box[0])
    return (dx, dy) if vertical else (dy, dx)


def _pin_check(sheet, words):
    """Pinnummern: das eigentliche Maß für Drehung/Spiegelung. Die Nummer steht mittig
    an der Pin-Linie; eine falsche Transformation legt an diese Stelle eine andere
    Nummer (oder keine). Feldpositionen dagegen stehen absolut in der Datei."""
    checked, bad = 0, []
    for s in sheet.symbols:
        if s["power"] or s["pin_numbers_hidden"]:
            continue
        for p in s["pins"]:
            if p["hidden"] or not p["length"] or not p["number"]:
                continue
            x, y = p["pos"]
            dx, dy = p["dir"]
            mid = (x + dx * p["length"] / 2, y + dy * p["length"] / 2)
            boxes = words.get(p["number"], [])
            d = min((math.hypot((b[0] + b[2]) / 2 - mid[0], (b[1] + b[3]) / 2 - mid[1])
                     for b in boxes), default=None)
            checked += 1
            if d is None or d > 1.6:
                bad.append((s["reference"], p["number"], p["name"], None if d is None else round(d, 2)))
    return checked, bad


def check_r2(sch, pdf, out):
    words = pdf_words(pdf)
    sheet = kicad_sch.load(sch)
    want = []                                         # (Art, Text, Anker, Bauteil)
    for s in sheet.symbols:
        for field in ("Reference", "Value"):
            p = s["props"].get(field)
            if not p or p["hide"] or not p["value"] or p["value"].startswith("#") or not p["at"]:
                continue
            if s["power"] and field == "Reference":
                continue
            text = p["value"]
            if field == "Reference" and s["units"] > 1:   # Mehrteiler: REL1A, REL1B …
                text += kicad_sch.unit_letter(s["unit"])
            want.append((field, text, p["at"][:2], s["reference"]))
    for lb in sheet.labels:
        want.append(("Label", lb["text"], lb["pos"], lb["text"]))
    missing, far, report, not_ascii = [], [], [], []
    for kind, text, anchor, who in want:
        if not text.isascii():                         # fehlt in der PDF-Textschicht
            not_ascii.append((kind, text, who))
            continue
        boxes = [b for tok in text.split() for b in words.get(tok, ())]   # PDF trennt an Leerzeichen
        if not boxes:
            missing.append((kind, text, who))
            continue
        best = min(((*_field_offset(anchor, b), max(b[2] - b[0], b[3] - b[1])) for b in boxes),
                   key=lambda t: (t[0] > TOL_MM, t[1]))
        perp, along, length = best
        report.append({"kind": kind, "text": text, "ref": who,
                       "perp_mm": round(perp, 3), "along_mm": round(along, 3)})
        if perp > TOL_MM or along > max(length, 3.0):
            far.append((kind, text, who, round(perp, 2), round(along, 2)))
    n_pins, bad_pins = _pin_check(sheet, words)
    with open(os.path.join(out, "r2_pdf.json"), "w", encoding="utf-8") as fh:
        json.dump({"fields": report, "pins_bad": bad_pins}, fh, ensure_ascii=False, indent=1)
    print(f"R2 PDF: {len(want)} Texte, nicht gefunden {len(missing)}, abseits {len(far)}, "
          f"nicht prüfbar (Nicht-ASCII, fehlt in der Textschicht) {len(not_ascii)}; "
          f"Pinnummern {n_pins}, abseits {len(bad_pins)}")
    for m in not_ascii:
        print("   nicht prüfbar:", m)
    for m in missing[:15]:
        print("   fehlt im PDF:", m)
    for f in far[:15]:
        print("   abseits (quer, längs):", f)
    for b in bad_pins[:15]:
        print("   Pinnummer abseits:", b)
    return not missing and not far and not bad_pins


# --- R3: Format-Upgrade -------------------------------------------------------------

def _l1_signature(path):
    import build_l1_kicad
    l1 = build_l1_kicad.build(path)
    for k in ("sources",):
        l1.pop(k, None)
    return json.dumps(l1, sort_keys=True, ensure_ascii=False)


def check_r3(cli, sch, out):
    up_dir = os.path.join(out, "upgrade")
    os.makedirs(up_dir, exist_ok=True)
    up = os.path.join(up_dir, os.path.basename(sch))
    shutil.copy2(sch, up)
    subprocess.run([cli, "sch", "upgrade", "--force", up], check=True, capture_output=True)
    v_old, v_new = kicad_sch.load(sch).version, kicad_sch.load(up).version
    same = _l1_signature(sch) == _l1_signature(up)
    print(f"R3 Upgrade {v_old} -> {v_new}: L1 {'identisch' if same else 'VERSCHIEDEN'}")
    return same


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("checks", nargs="*", default=["r1", "r2", "r3"])
    ap.add_argument("--sch", default=SCH)
    ap.add_argument("--pdf", default=None)
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not os.path.isfile(a.sch):
        print(f"Schaltplan fehlt: {a.sch} — erst fetch_cad.py ausführen.")
        return 2
    out = out_dir(a.sch)
    cli = kicad_cli()
    pdf = a.pdf or (PDF if a.sch == SCH else None)
    results = {}
    for c in a.checks:
        if c in ("r1", "r3") and not cli:
            print(f"{c.upper()}: kicad-cli nicht gefunden — übersprungen")
            continue
        if c == "r2" and not (pdf and os.path.isfile(pdf)):
            print("R2: kein PDF — übersprungen")
            continue
        results[c] = {"r1": lambda: check_r1(cli, a.sch, out),
                      "r2": lambda: check_r2(a.sch, pdf, out),
                      "r3": lambda: check_r3(cli, a.sch, out)}[c]()
    print("Ergebnis:", ", ".join(f"{k.upper()} {'OK' if v else 'ABWEICHUNG'}"
                                 for k, v in results.items()))
    return 0 if results and all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
