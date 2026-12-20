"""
extract_st.py - Datenblatt (STMicroelectronics STM32) -> knowledge/pinmux/<familie>.json

Liest die Pin-Definitionstabelle („Table 15. STM32H573xx pin/ball definition",
Kapitel 4.2) ins vendor-agnostische pinmux-Schema: je Port die Funktionen. Wie beim
Microchip-Extraktor gilt: SELTEN laufen lassen, Ergebnis EINMAL gegenlesen, dann
versionieren.

Die Pin-Nummern je Gehäuse sind Bonding und gehören ins Factsheet (`pins[].pin_numbers`).
Mit `--bonding <Spalte>[=<Schlüssel>]` (mehrfach) gibt der Extraktor dafür die Pinliste
aller Pins aus — Ports, Versorgung, Reset, BOOT0 —, als Vorlage für das Factsheet
(`--bonding-out`); die Funktionstexte der Sonderpins kommen von Hand aus dem Datenblatt.
Ein Gehäuse: Liste; mehrere: Abbildung je Schlüssel des Bestellschlüssels (z.B. AIQ).

Tabellenprofil ST:
  Kopfzeile 1: Pin number(1)(2) | … | Pin name | Pin type | I/O structure | Notes |
               Alternate functions | Additional functions
  Kopfzeile 2: WLCSP80 SMPS | LQFP100 SMPS | … | UFBGA176+25       (Gehäuse-Spalten)
  Datenzeile : je Gehäuse eine Pin-NUMMER ('-' = nicht vorhanden), dann Name und
               zwei Komma-Listen (AF = digitale Alternativfunktionen, ADD = meist
               die ANALOGEN Zusatzfunktionen ADCx_INPy/DACx_OUTy/OSC…).

Unterstrich-Reparatur: ST setzt die '_' der Signalnamen als eigene Glyphenzeile
unter die Textzeile ('SAI1 CK1, SPI4 SCK,' + '_ _'). Der k-te Unterstrich gehört
zum k-ten reparablen Leerzeichen (= Leerzeichen, das nicht auf ein Komma folgt).

Aufruf:
  python extract_st.py <datenblatt.pdf> <ziel.json> --family STM32H5 --pages 81-108 \
         [--part-pattern "STM32H5"] [--bonding "UFBGA169 SMPS" --bonding-out <pins.yaml>]
"""
import argparse
import datetime
import json
import os
import re
import sys

import pymupdf

# Peripherie-Präfix -> Bedeutungsklasse (landet als Daten in der JSON).
PERIPHERAL_KINDS = {
    "ADC": "analog_in", "DAC": "analog_out", "VREF": "analog_ref", "COMP": "analog_in",
    "OPAMP": "analog", "SPI": "serial", "I2C": "serial", "I3C": "serial",
    "USART": "serial", "UART": "serial", "LPUART": "serial", "SAI": "serial",
    "FDCAN": "serial", "SDMMC": "serial", "OCTOSPI": "serial", "USB": "serial",
    "ETH": "serial", "DCMI": "serial", "PSSI": "serial", "FMC": "memory",
    "TIM": "timer", "LPTIM": "timer", "RTC": "clock", "MCO": "clock", "OSC": "clock",
    "OSC32": "clock", "RCC": "clock", "EXTI": "interrupt", "WKUP": "wakeup",
    "TAMP": "tamper", "SYS": "system", "TRACE": "debug", "TRACECLK": "debug",
    "TRACED0": "debug", "TRACED1": "debug", "TRACED2": "debug", "TRACED3": "debug",
    "JTMS": "debug", "JTCK": "debug", "JTDI": "debug", "JTDO": "debug", "NJTRST": "debug",
    "SWDIO": "debug", "SWCLK": "debug", "EVENTOUT": "event", "PWR": "supply",
}

# Busleitung -> Mux-Funktion (Regex auf "PERIPHERIE/SIGNAL", landet als Daten in der JSON).
# SPI-CS bewusst nicht: NSS darf ein beliebiger GPIO sein (Software-NSS). Beim OCTOSPI
# dagegen führt die Peripherie NCS selbst.
BUS_SIGNALS = {
    "i2c": {"SCL": r"I2C\d+/I2C\d+_SCL", "SDA": r"I2C\d+/I2C\d+_SDA"},
    "spi": {"SCK": r"SPI\d+/SPI\d+_SCK", "MOSI": r"SPI\d+/SPI\d+_MOSI",
            "MISO": r"SPI\d+/SPI\d+_MISO"},
    "qspi": {"CLK": r"OCTOSPI\d+/OCTOSPI\d+_CLK", "CS": r"OCTOSPI\d+/OCTOSPI\d+_NCS",
             "IO0": r"OCTOSPI\d+/OCTOSPI\d+_IO0", "IO1": r"OCTOSPI\d+/OCTOSPI\d+_IO1",
             "IO2": r"OCTOSPI\d+/OCTOSPI\d+_IO2", "IO3": r"OCTOSPI\d+/OCTOSPI\d+_IO3"},
}

_OSC = re.compile(r"^OSC(32)?_(IN|OUT)$")
_PORT = re.compile(r"^(P[A-Z]\d{1,2})")
_UNDERLINE = re.compile(r"^[_ ]+$")


def _repair(cell):
    """ST-Zelle mit separater Unterstrich-Zeile -> normaler Text mit '_'."""
    lines = (cell or "").split("\n")
    out = []
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if nxt and _UNDERLINE.fullmatch(nxt):
            n = nxt.count("_")
            chars, used, prev = list(line), 0, ""
            for k, ch in enumerate(chars):
                if ch == " " and prev != "," and used < n:
                    chars[k] = "_"
                    used += 1
                prev = ch
            line = "".join(chars)
            i += 1
        out.append(line.strip())
        i += 1
    return re.sub(r"\s+", " ", " ".join(x for x in out if x)).strip()


def _split(text):
    """Komma-Liste -> Signale; '/' trennt gleichwertige Namen desselben Pins."""
    out = []
    for item in re.split(r",", text or ""):
        item = item.strip()
        if not item or item == "-":
            continue
        for part in item.split("/"):
            part = part.strip()
            if part:
                out.append(part)
    return out


def _peripheral(signal):
    """'SAI1_CK1' -> 'SAI1'; 'EVENTOUT' -> 'EVENTOUT'."""
    return signal.split("_", 1)[0] if "_" in signal else signal


def _pin_type(name, kind):
    """Pin-Typ des Factsheets aus der Spalte „Pin type“ (S, I/O, I) und dem Namen."""
    if kind == "S":
        if name.startswith("VSS") or name == "VREF-":
            return "GND"
        return "OPWR" if name in ("VCAP", "VLXSMPS") else "PWR"
    return "B" if kind == "I/O" else ("O" if kind == "O" else "I")


def extract(pdf, pages):
    doc = pymupdf.open(pdf)
    bonding, pins, fixed = {}, {}, []           # bonding: Gehäuse -> [(Name, Typ, Nummer)]
    for p in pages:
        for t in doc[p].find_tables().tables:
            rows = [[_repair(c) for c in r] for r in t.extract()]
            hi = next((i for i, r in enumerate(rows[:3])
                       if any(c.startswith("Pin name") for c in r)
                       and "Alternate functions" in r), None)
            if hi is None or hi + 1 >= len(rows):
                continue
            head, pkgs = rows[hi], rows[hi + 1]
            name_c = next(i for i, c in enumerate(head) if c.startswith("Pin name"))
            type_c = next((i for i, c in enumerate(head) if c.startswith("Pin type")), None)
            af_c = head.index("Alternate functions")
            add_c = head.index("Additional functions") if "Additional functions" in head else None
            pkg_names = [re.sub(r"\(\d+\)", "", pkgs[i]).strip() for i in range(name_c)]
            for r in rows[hi + 2:]:
                full = re.sub(r"\(\d+\)", "", r[name_c]).strip()
                name = re.sub(r"\s*\(.*\)\s*$", "", full).replace("- ", "-").strip()
                kind = r[type_c] if type_c is not None else ""
                for i, pkg in enumerate(pkg_names):
                    if pkg and r[i] and r[i] != "-":
                        bonding.setdefault(pkg, []).append((name, _pin_type(name, kind), r[i]))
                m = _PORT.match(full)
                if not m:                                  # VSS/VDD/NRST/PDR_ON …
                    continue
                port = m.group(1)
                d = pins.setdefault(port, {"supply": "", "supply_notes": [], "functions": [],
                                           "name": full})
                for mux, col in (("AF", af_c), ("ADD", add_c)):
                    if col is None or col >= len(r):
                        continue
                    group = "Alternate functions" if mux == "AF" else "Additional functions"
                    for sig in _split(r[col]):
                        fn = {"mux": mux, "group": group,
                              "peripheral": _peripheral(sig), "signal": sig}
                        if fn not in d["functions"]:
                            d["functions"].append(fn)
                        if _OSC.match(sig) and not any(
                                f["port"] == port and f["signal"] == sig for f in fixed):
                            # ST hat keine eigene Oszillator-Tabelle: OSC_IN/OSC32_IN …
                            # stehen in den Zusatzfunktionen. Hier als Festfunktion führen.
                            fixed.append({"table": "", "title": "Additional functions",
                                          "group": "OSC32" if sig.startswith("OSC32") else "OSC",
                                          "signal": sig, "port": port, "supply": "",
                                          "kind": "clock"})
    return bonding, pins, fixed


def bonding_yaml(bonding, columns):
    """Factsheet-Pinliste (YAML-Zeilen) für die Gehäuse-Spalten {Spalte: Schlüssel}:
    je Pin-Name ein Eintrag, Nummern in Tabellenreihenfolge."""
    order, typ, nums = [], {}, {}
    for col, key in columns.items():
        for name, pt, nr in bonding.get(col, []):
            if name not in typ:
                order.append(name)
                typ[name] = pt
            nums.setdefault(name, {}).setdefault(key, []).append(nr)
    out = []
    for name in order:
        q = lambda xs: "[" + ", ".join(f'"{x}"' for x in xs) + "]"
        if len(columns) == 1:
            pn = q(next(iter(nums[name].values())))
        else:
            pn = "{" + ", ".join(f"{k}: {q(v)}" for k, v in nums[name].items()) + "}"
        fn = "Port" if _PORT.match(name) else ""
        out.append(f'  - {{name: "{name}", pin_type: "{typ[name]}", function: "{fn}", pin_numbers: {pn}}}')
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pdf")
    ap.add_argument("out")
    ap.add_argument("--family", required=True)
    ap.add_argument("--vendor", default="STMicroelectronics")
    ap.add_argument("--pages", required=True, help="1-basierte PDF-Seiten, z.B. 81-108")
    ap.add_argument("--table", default="15")
    ap.add_argument("--part-pattern", action="append", default=None)
    ap.add_argument("--bonding", action="append", default=[],
                    help="Gehäuse-Spalte[=Schlüssel im Bestellschlüssel] für die Pinliste")
    ap.add_argument("--bonding-out", help="Datei für die Pinliste (Vorgabe: Ausgabe)")
    a = ap.parse_args()

    lo, _, hi = a.pages.partition("-")
    bonding, pins, fixed = extract(a.pdf, range(int(lo) - 1, int(hi or lo)))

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
        "pins": dict(sorted(pins.items())),
        "fixed_functions": fixed,
        "notes": {},
    }
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    print(f"{a.out}: {len(pins)} Ports, {len(fixed)} Festfunktions-Pins; "
          f"Gehäuse-Spalten: {', '.join(sorted(bonding))}.")
    if a.bonding:
        cols = dict((c.split("=", 1) + [c])[:2] for c in a.bonding)
        unknown = [c for c in cols if c not in bonding]
        if unknown:
            sys.exit(f"Gehäuse-Spalte unbekannt: {', '.join(unknown)}")
        text = "\n".join(["pins:"] + bonding_yaml(bonding, cols)) + "\n"
        if a.bonding_out:
            with open(a.bonding_out, "w", encoding="utf-8") as fh:
                fh.write(text)
            print(f"{a.bonding_out}: Pinliste für {', '.join(cols)}.")
        else:
            print(text)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
