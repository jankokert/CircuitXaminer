"""
extract_microchip.py - Datenblatt (Microchip/Atmel SAM) -> knowledge/pinmux/<familie>.json

Liest die Tabelle „PORT Function Multiplexing" (SAM L21: Tab. 7-1) und die
Oszillator-Tabelle (Tab. 7-2) aus dem PDF und schreibt sie ins vendor-agnostische
pinmux-Schema. Wird SELTEN gelaufen; das Ergebnis wird EINMAL gegengelesen und
dann versioniert — zur Prüfzeit parst niemand ein PDF.

Tabellenprofil Microchip SAM:
  Kopfzeile 1: Pin | ... | I/O pin | Supply | A | B(1)(2) | C | D | …   (Mux-Buchstaben)
  Kopfzeile 2: SAML21E | SAML21G | SAML21J | | | EIC/RSTC | REF | ADC | …  (Peripherie)
  Datenzeile : je Variante eine Pin-NUMMER, dann Port, Supply, dann die Funktionszellen.
Die Varianten-Spalten sind genau der Punkt, weshalb EINE Datei die ganze Familie
abdeckt: identische Funktionen, nur andere Pin-Nummern je Gehäuse/Variante.

Aufruf:
  python extract_microchip.py <datenblatt.pdf> <ziel.json> --family SAML21 \
         [--pages 28-31] [--part-pattern "ATSAML21[EGJ]"] [--dump]
"""
import argparse
import datetime
import json
import os
import re
import sys

import pymupdf

# Bedeutungsklassen je Peripherie — landen ALS DATEN in der JSON, damit der
# Checker keine Herstellerbegriffe kennen muss (Regel: kein implizites Wissen).
PERIPHERAL_KINDS = {
    "ADC": "analog_in", "AC": "analog_in", "OPAMP": "analog", "DAC": "analog_out",
    "REF": "analog_ref", "PTC": "touch", "SERCOM": "serial", "TC": "timer",
    "TCC": "timer", "EIC": "interrupt", "RSTC": "reset", "GCLK": "clock",
    "SUPC": "supply", "CCL": "logic", "COM": "display", "SEG": "display",
    "USB": "serial", "SWCLK": "debug", "SWDIO": "debug", "I2S": "serial",
}

# Busleitung -> Mux-Funktion (pinmux/__init__.py `bus_signals`/`bus_pinouts`), SAM L21.
# SERCOM-SPI im Master: DO = MOSI und SCK nach CTRLA.DOPO, DI = MISO nach CTRLA.DIPO
# (frei, aber nicht auf DO/SCK), SS = beliebiger GPIO („System configuration“) —
# DS60001477C S. 560. Bewusst KEIN I²C: SERCOM-I²C geht nur an einem Teil der Pins
# (Fußnote „Only some pins can be used in SERCOM I2C mode“, Liste in 7.2.4 — nicht in
# der Mux-Tabelle); ohne diese Liste sagt der Checker zur MCU-Seite nichts.
BUS_SIGNALS = {
    "spi": {"SCK": r"SERCOM\d+/PAD\[[13]\]", "MOSI": r"SERCOM\d+/PAD\[[023]\]",
            "MISO": r"SERCOM\d+/PAD\[[0-3]\]"},
}
BUS_PINOUTS = {
    "spi": [   # DOPO 0…3: (DO, SCK); DI auf einem der übrigen Pads
        {"MOSI": ["PAD[0]"], "SCK": ["PAD[1]"], "MISO": ["PAD[2]", "PAD[3]"]},
        {"MOSI": ["PAD[2]"], "SCK": ["PAD[3]"], "MISO": ["PAD[0]", "PAD[1]"]},
        {"MOSI": ["PAD[3]"], "SCK": ["PAD[1]"], "MISO": ["PAD[0]", "PAD[2]"]},
        {"MOSI": ["PAD[0]"], "SCK": ["PAD[3]"], "MISO": ["PAD[1]", "PAD[2]"]},
    ],
}

_NOTE = re.compile(r"\((\d+)\)")
_INST = re.compile(r"^([A-Z]+\d*)[/ ]")          # 'SERCOM1/PAD[0]', 'CCL2 IN[0]'


def _clean(cell):
    """Zellentext normalisieren: Zeilenumbrüche der PDF-Zelle sind reine Umbrüche."""
    s = re.sub(r"\s+", " ", (cell or "").replace("\n", " ")).strip()
    return re.sub(r"\s*/\s*", "/", s)            # 'SERCOM1/ PAD[0]' -> 'SERCOM1/PAD[0]'


def _split_function(cell, group):
    """Zelle + Spaltenkopf -> (peripheral, signal).

    1. 'SERCOM1/PAD[0]', 'TCC2/WO[0]', 'AC/CMP[0]', 'CCL2 IN[0]' -> Instanz vorne.
    2. sonst: Peripherie aus dem Spaltenkopf; bei mehrteiligen Köpfen
       ('AC/GCLK/SUPC') das Token wählen, mit dem das Signal beginnt.
    """
    m = _INST.match(cell)
    if m:
        return m.group(1), cell[m.end():].strip()
    tokens = [t for t in re.split(r"[/ ]", group) if t]
    for t in tokens:
        if cell.upper().startswith(t.upper()):
            return t, cell
    return (tokens[0] if tokens else group), cell


def _parse_notes(doc, pages):
    """Fußnoten der Tabelle ('Note: 1. … 2. …') einsammeln."""
    notes, cur, lines = {}, None, []
    for p in pages:
        txt = doc[p].get_text().splitlines()
        start = next((i for i, ln in enumerate(txt) if ln.strip().rstrip(":") == "Note"), None)
        if start is None:
            continue
        for ln in txt[start + 1:]:
            s = ln.strip()
            if re.fullmatch(r"\d+\.", s):
                if cur:
                    notes[cur] = " ".join(lines).strip()
                cur, lines = s[:-1], []
            elif cur is not None:
                if s.startswith(("References", "7.", "Table", "Electrical")):
                    break
                lines.append(s)
        if cur:
            notes[cur] = " ".join(lines).strip()
            cur, lines = None, []
    return notes


# Tabellen-Überschrift -> Bedeutungsklasse der dort festgelegten Pins. Steht im
# Ergebnis mit im JSON (Feld `kind`), ist also gegenlesbar.
_FIXED_KIND = [("oscillator", "clock"), ("debug", "debug"), ("supply", "supply")]


def _captions(doc, p):
    """'Table 7-2. Oscillator Pinout' der Seite MIT y-Position (für die Zuordnung
    Überschrift -> Tabelle; die Reihenfolge allein trügt, weil find_tables nicht
    jede beschriftete Tabelle liefert)."""
    out = []
    for ln in doc[p].get_text().splitlines():
        m = re.match(r"\s*Table\s+([\d-]+)\.\s*(.+)", ln)
        if not m:
            continue
        rects = doc[p].search_for(f"Table {m.group(1)}.")
        y = min((r.y0 for r in rects), default=0.0)
        out.append((y, m.group(1), m.group(2).strip()))
    return sorted(out)


def _caption_for(caps, table):
    """Überschrift oberhalb der Tabelle (die unterste, die noch darüber liegt)."""
    y0 = table.bbox[1]
    above = [c for c in caps if c[0] <= y0]
    return (above[-1][1], above[-1][2]) if above else ("", "")


def _parse_fixed(doc, pages):
    """Festfunktions-Tabellen (Oszillator 7-2, SWD 7-3, Supply-Controller 7-4):
    Pins, die NICHT über den Port-Mux laufen -> [{table,title,group,signal,port,supply,kind}]."""
    out, prev = [], ("", "")
    for p in pages:
        caps = _captions(doc, p)
        for t in doc[p].find_tables().tables:
            rows = [[_clean(c) for c in r] for r in t.extract()]
            # Fortsetzungstabellen beginnen mit einer '..........continued'-Zeile.
            hi = next((i for i, r in enumerate(rows[:3])
                       if "Signal" in r and any(c.startswith("I/O pin") or c.startswith("I/O Pin")
                                                for c in r)), None)
            if hi is None:
                continue
            head = [c.lower() for c in rows[hi]]
            rows = rows[hi:]
            table, title = _caption_for(caps, t) if caps else ("", "")
            if not title:                         # Fortsetzung auf der Folgeseite
                table, title = prev
            prev = (table, title)
            tl = title.lower()
            kind = next((k for key, k in _FIXED_KIND if key in tl), "")
            gi = 0 if head[0] not in ("signal",) else None     # Gruppenspalte (z.B. 'Oscillator')
            ci = {"signal": head.index("signal"),
                  "port": next(i for i, h in enumerate(head) if h.startswith("i/o pin")),
                  "supply": head.index("supply") if "supply" in head else None}
            group = supply = ""
            for r in rows[1:]:
                if gi is not None:
                    group = r[gi] or group        # gemergte Zellen: Wert gilt weiter
                supply = (r[ci["supply"]] if ci["supply"] is not None else "") or supply
                sup = supply
                port, sig = r[ci["port"]], r[ci["signal"]]
                if not re.fullmatch(r"P[A-Z]\d{1,2}", port or ""):
                    continue
                out.append({"table": table, "title": title, "group": group or sig,
                            "signal": sig, "port": port, "supply": sup, "kind": kind})
    return out


def extract(pdf, pages, dump=False):
    doc = pymupdf.open(pdf)
    variants, pins = {}, {}
    for p in pages:
        for t in doc[p].find_tables().tables:
            rows = [[_clean(c) for c in r] for r in t.extract()]
            # Kopfzeilen finden: 'I/O pin' + 'Supply' in der einen, Varianten in der nächsten.
            hi = next((i for i, r in enumerate(rows[:4])
                       if "I/O pin" in r and "Supply" in r
                       and r.index("Supply") == r.index("I/O pin") + 1
                       and r.index("I/O pin") >= 1), None)
            if hi is None or hi + 1 >= len(rows):
                continue
            h_mux, h_grp = rows[hi], rows[hi + 1]
            port_c, sup_c = h_mux.index("I/O pin"), h_mux.index("Supply")
            var_names = [h_grp[i] for i in range(port_c)]
            mux, last = [], ""
            for i in range(len(h_mux)):            # Mux-Buchstabe nach rechts fortschreiben
                cell = _NOTE.sub("", h_mux[i]).strip()
                if i > sup_c and cell:
                    last = cell
                mux.append(last if i > sup_c else "")
            for r in rows[hi + 2:]:
                port = _NOTE.sub("", r[port_c]).strip()
                if not re.fullmatch(r"P[A-Z]\d{1,2}", port):
                    continue
                for i, vname in enumerate(var_names):
                    if vname and r[i]:
                        variants.setdefault(vname, {"pins": {}})["pins"][port] = r[i]
                d = pins.setdefault(port, {"supply": "", "supply_notes": [], "functions": []})
                d["supply"] = _NOTE.sub("", r[sup_c]).strip() or d["supply"]
                d["supply_notes"] = sorted(set(d["supply_notes"]) | set(_NOTE.findall(r[sup_c])))
                for i in range(sup_c + 1, len(r)):
                    cell = r[i]
                    if not cell:
                        continue
                    group = _NOTE.sub("", h_grp[i]).strip()
                    periph, signal = _split_function(cell, group)
                    fn = {"mux": mux[i], "group": group, "peripheral": periph, "signal": signal}
                    if fn not in d["functions"]:
                        d["functions"].append(fn)
            if dump:
                print(f"  Seite {p+1}: {len(rows)-hi-2} Zeilen, Varianten {var_names}", file=sys.stderr)
    return variants, pins, _parse_fixed(doc, pages), _parse_notes(doc, pages)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pdf")
    ap.add_argument("out")
    ap.add_argument("--family", required=True)
    ap.add_argument("--vendor", default="Microchip")
    ap.add_argument("--pages", default="28-31", help="1-basierte PDF-Seiten, z.B. 28-31")
    ap.add_argument("--table", default="7-1")
    ap.add_argument("--part-pattern", action="append", default=None,
                    help="Regex, das den Schaltplan-Part dieser Familie zuordnet")
    ap.add_argument("--dump", action="store_true")
    a = ap.parse_args()

    lo, _, hi = a.pages.partition("-")
    pages = range(int(lo) - 1, int(hi or lo))
    variants, pins, fixed, notes = extract(a.pdf, pages, a.dump)

    # Varianten-Muster: Familienname mit der Varianten-Endung (SAML21E -> ATSAML21E…).
    for name, v in variants.items():
        v["part_patterns"] = [name]
        v["max_pin"] = max((int(n) for n in v["pins"].values() if n.isdigit()), default=0)

    data = {
        "schema": "pinmux/1",
        "family": a.family,
        "vendor": a.vendor,
        "source": {"datasheet": os.path.basename(a.pdf), "table": a.table,
                   "pages": a.pages, "extracted": datetime.date.today().isoformat(),
                   "extractor": os.path.basename(__file__)},
        "match": {"part_patterns": a.part_pattern or [a.family]},
        "peripheral_kinds": PERIPHERAL_KINDS,
        "bus_signals": BUS_SIGNALS,
        "bus_pinouts": BUS_PINOUTS,
        "variants": dict(sorted(variants.items())),
        "pins": dict(sorted(pins.items())),
        "fixed_functions": fixed,
        "notes": notes,
    }
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(f"{a.out}: {len(pins)} Ports, {len(variants)} Varianten "
          f"({', '.join(sorted(variants))}), {len(fixed)} Festfunktions-Pins, {len(notes)} Fußnoten.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
