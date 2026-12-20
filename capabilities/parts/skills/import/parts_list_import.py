#!/usr/bin/env python3
"""
skills/import/parts_list_import.py

Bauteilliste (Tabelle, eine Zeile je Artikel) → Grundwissen der Bauteil-DB.

Übernommen wird nur das Wichtigste, vor allem der Halbleiter: Hersteller, Teilenummer,
Gruppe (aus den Spalten „Typ“ und „Gruppe“ der Liste), Gehäuse, Montageart,
Temperaturbereich und je Gruppe die wenigen Kennwerte, die die Liste führt
(Spannung/Strom/Leistung/RDSon, Frequenz und Last-C bei Quarzen, Farbe bei LEDs …).
Damit kennt die App die Art eines Bauteils auch ohne DigiKey-Zugang.

Ausgelassen werden:
- Zeilen mit Sperr-KZ ≠ 1 und unbestückte Bauteile (Art.-Nr. 999.xxx);
- Teilenummern mit Platzhaltern (`MMA 0204 xCxxxxFxxxx`) oder ohne Angabe („n.b.“);
- Bauteilarten ohne passende Gruppe (Widerstände, Kondensatoren, Stecker, Mechanik …)
  und Zeilen, denen ein Pflichtfeld der Gruppe fehlt;
- alle Firmen-/Einkaufsspalten (Art.-Nr., Lieferant, Freigaben, Bearbeiter, Links);
- Bauteile, die die DB schon kennt (ihre DigiKey-/Handdaten bleiben unberührt).

Quelle in der DB ist `parts_list` — unter DigiKey eingestuft (cli.SOURCE_RANK): eine
spätere Anreicherung überschreibt die groben Listenwerte, die Liste nie die DigiKey-Daten.
Die Liste selbst bleibt außerhalb des Repos; mitgeliefert wird das Ergebnis über die
Grund-DB (`cli.py export-seed`).

Eigene Library (`--library NAME`): Die Artikel der Liste (Sperr-KZ = 1, ohne 999.xxx,
auch ohne verwertbare Teilenummer) kommen zusätzlich als Library NAME in die LOKALE
DB — ohne Partition, Artikelnummer wie in der Liste (z. B. 112.345), Teilename = Artikelnummer,
Beschreibung = Artikelbezeichnung, Wert, Bauform, Typ/Gruppe; mit der MPN verknüpft,
wo die DB das Bauteil kennt. Die Grund-DB enthält nie Library-Teile, die eigene Library
bleibt also privat.

Nutzung:
  python skills/import/parts_list_import.py <Bauteilliste.xlsx> [--dry-run] [--library NAME]
"""
import argparse
import re
import sys
from collections import Counter
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
from partsdb.cli import (get_connection, link_library_part_to_mpn,  # noqa: E402
                          load_category_schema, sync_library_parts, upsert_records)
from partsdb.digikey_values import to_target_unit  # noqa: E402

SOURCE = "parts_list"

# Spalten über den Anfang des Kopfes finden (Umlaute im Kopf sind je nach Export kaputt).
COLUMNS = {
    "id": "Art.-Nr.", "tech": "Technologie", "typ": "Typ", "gruppe": "Gruppe",
    "wert": "Wert", "bauform": "Bauform", "u": "Spannung", "i": "Strom",
    "r": "Rbias/RDSon", "p": "Leistung", "tmin": "Temperaturbereich MIN",
    "tmax": "Temperaturbereich MAX", "weitere": "weitere Parameter", "p1": "Param 1",
    "p2": "Param 2", "bez": "Artikelbezeichnung", "mpn": "Hersteller-Bezeichnung",
    "sperr": "Sperr-KZ",
}
COL_MANUFACTURER = "Hersteller"          # genau, sonst träfe es „Hersteller-Bezeichnung“

# ---------------------------------------------------------------------------- Werte
_MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0,
         "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
_UNITS = "V|A|W|Hz|HZ|F|H|R|Ω|Ohm"
# RKM: Einheit oder Vorsatz als Komma (3V3, 57A5, 0R025, 4mA7, 2kV, 100mA, 1K0)
_RE_RKM = re.compile(rf"^(\d+)([pnuµmkKMG]?)({_UNITS})(\d*)$")
_RE_RKM_PREFIX = re.compile(rf"^(\d+)([pnuµkKMG])(\d+)({_UNITS})?$")
_RE_DEC = re.compile(rf"^(\d+(?:[.,]\d+)?)\s*([pnuµmkKMG]?)({_UNITS})$")


def value(text) -> float | None:
    """Ein Wert mit Einheit in RKM- oder Dezimalschreibweise → SI-Zahl; sonst None."""
    if text is None:
        return None
    s = str(text).strip().replace(" ", "")
    m = _RE_RKM.match(s)
    if m:
        a, pre, _unit, frac = m.groups()
        return float(f"{a}.{frac or 0}") * _MULT[pre]
    m = _RE_RKM_PREFIX.match(s)
    if m:
        a, pre, frac, _unit = m.groups()
        return float(f"{a}.{frac}") * _MULT[pre]
    m = _RE_DEC.match(s)
    if m:
        return float(m.group(1).replace(",", ".")) * _MULT[m.group(2)]
    return None


def value_range(text) -> tuple[float | None, float | None]:
    """„1V2-37V“ → (1.2, 37); ein einzelner Wert → (v, v); sonst (None, None)."""
    if text is None:
        return None, None
    s = str(text).strip().replace(" ", "")
    if s.startswith(("+-", "±")):
        return None, None
    parts = re.split(r"(?<=[\dVAWz])-(?=\d)", s)
    if len(parts) == 2:
        lo, hi = value(parts[0]), value(parts[1])
        return (lo, hi) if lo is not None and hi is not None and lo <= hi else (None, None)
    v = value(s)
    return v, v


def ohm(text) -> float | None:
    """Widerstand ohne Einheit: „47k“, „4,7k“, „4k7“, „10k“ → Ohm."""
    s = str(text or "").strip().replace(",", ".")
    m = re.match(r"^(\d+(?:\.\d+)?)([kKM]?)$", s)
    if m:
        return float(m.group(1)) * _MULT[m.group(2)]
    return value(s)


def temperature(text) -> float | None:
    m = re.match(r"^\s*([+-]?\d+(?:[.,]\d+)?)\s*\S?\s*C\s*$", str(text or ""))
    return float(m.group(1).replace(",", ".")) if m else None


def channels(*texts) -> int | None:
    for t in texts:
        s = str(t or "")
        m = re.search(r"\b(\d+)\s*Ch\b", s) or re.search(r"\b(\d+)-fach\b", s)
        if m:
            return int(m.group(1))
        m = re.search(r"\b(single|dual|triple|quad|hex|octal)\b", s, re.I)
        if m:
            return {"single": 1, "dual": 2, "triple": 3, "quad": 4, "hex": 6,
                    "octal": 8}[m.group(1).lower()]
    return None


def vin_range(*texts):
    """„Vin: 8V0-40V“ bzw. „Vin: 24V max.“ in einer der Zusatzspalten → (min, max)."""
    for t in texts:
        m = re.search(r"Vin:\s*([^\s]+)(\s*max\.?)?", str(t or ""))
        if m:
            if m.group(2):
                return None, value(m.group(1))
            return value_range(m.group(1))
    return None, None


# ---------------------------------------------------------------------------- Zuordnung
def _word(text) -> str:
    return str(text or "").lower()


LOGIC_FUNCTIONS = {
    "Buffer": "buffer", "Inverter": "inverter", "AND": "and", "NAND": "nand", "OR": "or",
    "NOR": "nor", "XOR": "xor", "Schmitt Trigger": "schmitt-trigger",
    "D-Flip Flop": "flip-flop", "D-Flip-Flop": "flip-flop", "Flip-Flop": "flip-flop",
    "Latch": "latch", "Shift Reg": "shift-register", "Counter": "counter",
    "Demultiplexer": "demultiplexer", "Level Shifter": "level-shifter",
    "Monoflop": "monoflop",
}
PROTOCOLS = {"RS-485": "rs485", "RS-422": "rs422", "RS-422/RS-485": "rs422, rs485",
             "RS-232": "rs232", "CAN": "can"}
MEMORIES = {"EEPROM": ("eeprom", "non-volatile"), "Flash": ("flash", "non-volatile"),
            "FRAM": ("fram", "non-volatile"), "RAM": ("ram", "volatile"),
            "SRAM": ("ram", "volatile")}
POWER_SPECIAL = {"Charger": "Batterieladegerät", "Battery Gauge": "Ladezustandsmessung",
                 "Surge Stopper": "Überspannungsbegrenzer", "eFuse": "elektronische Sicherung",
                 "PowerORing": "Power-ORing", "Hot-Plug Controller": "Hot-Plug-Steuerung",
                 "Power-Monitor": "Versorgungsüberwachung"}
TOPOLOGIES = {"step-down": "buck", "buck": "buck", "step-up": "boost", "boost": "boost",
              "buck-boost": "buck-boost", "inverter": "charge-pump", "charge pump": "charge-pump",
              "sepic": "sepic", "flyback": "flyback"}
COLORS = ("red", "green", "yellow", "orange", "blue", "white", "amber", "rgb")


def classify(row) -> tuple[str | None, dict]:
    """(Gruppe, Kennwerte in SI) einer Listenzeile; Gruppe None = nicht übernehmen."""
    typ, grp = row["typ"], row["gruppe"]
    extra = " ".join(str(row[k] or "") for k in ("weitere", "p1", "p2"))
    u, i, r, p = (row[k] for k in ("u", "i", "r", "p"))
    out: dict = {}
    if typ == "T":
        if grp in ("N-FET", "P-FET"):
            out = {"fet_type": "n-channel" if grp == "N-FET" else "p-channel",
                   "drain_source_voltage": value(u), "drain_current": value(i),
                   "on_resistance": value(r), "power_max": value(p)}
            return "mosfet", out
        if grp == "N-JFET":
            return "jfet", {"fet_type": "n-channel", "drain_source_voltage": value(u),
                            "power_max": value(p)}
        bjt = {"NPN": "NPN", "PNP": "PNP", "NPN Darl.": "NPN - Darlington",
               "PNP Darl.": "PNP - Darlington", "NPN Digital": "NPN - Pre-Biased",
               "PNP Digital": "PNP - Pre-Biased", "NPN/PNP": "1 NPN, 1 PNP",
               "NPN/PNP Digital": "1 NPN, 1 PNP - Pre-Biased"}.get(grp)
        if bjt:
            out = {"transistor_type": bjt, "collector_emitter_voltage": value(u),
                   "collector_current": value(i), "power_max": value(p)}
            m = re.search(r"Rbias\s+(\S+?)-(\S+)", extra)
            if m:
                out.update(r1=ohm(m.group(1)), r2=ohm(m.group(2)))
            return "bjt", out
        return None, {}
    if typ == "D":
        if grp == "Zener":
            return "diode_zener", {"zener_voltage": value(u), "power_max": value(p)}
        if grp == "TVS":
            out = {"standoff_voltage": value(u), "peak_pulse_power": value(p)}
            if "bidir" in _word(extra):
                out["tvs_direction"] = "bidirectional"
            elif "unidir" in _word(extra):
                out["tvs_direction"] = "unidirectional"
            return "diode_tvs", out
        if grp == "Shunt Ref":
            return "voltage_reference", {"reference_type": "shunt",
                                         "output_voltage_fixed": value(u)}
        if grp in ("Schottky", None, "Hochspannung", "Diode Array"):
            return "diode", {"technology": "schottky" if grp == "Schottky" else "standard",
                             "reverse_voltage": value(u), "forward_current": value(i)}
        return None, {}
    if typ == "LED":
        w = _word(row["weitere"])
        color = next((c for c in COLORS if c in w), None)
        out = {"vf": value(u), "vf_if": value(i)}
        if color:
            out["color"] = "Red, Green, Blue" if color == "rgb" else color.capitalize()
        return "led", out
    if typ == "Q":
        if grp == "Quarz":
            return "crystal", {"frequency": value(row["wert"]),
                               "load_capacitance": value(row["weitere"])}
        if grp == "Oscillator":
            lo, hi = value_range(u)
            return "oscillator", {"frequency": value(row["weitere"]) or value(row["wert"]),
                                  "supply_voltage_min": lo, "supply_voltage_max": hi}
        if grp == "Resonator":
            return "resonator", {"frequency": value(row["wert"])}
        return None, {}
    if typ == "Thyristor" and grp is None:
        return "thyristor", {"off_state_voltage": value(u)}
    if typ != "IC":
        return None, {}

    lo, hi = value_range(u)
    ch = channels(row["p1"], row["p2"], row["weitere"], row["bez"])
    if grp in ("LDO", "V-Reg"):
        vin = vin_range(row["weitere"], row["p1"], row["p2"])
        out = {"output_current_max": value(i), "channels": ch,
               "supply_voltage_min": vin[0], "supply_voltage_max": vin[1]}
        if lo is not None and lo == hi:
            out["output_voltage_fixed"] = lo
        elif lo is not None:
            out.update(output_voltage_min=lo, output_voltage_max=hi)
        return "ldo", out
    if grp == "DC-DC":
        w = _word(row["weitere"])
        topo = next((t for k, t in TOPOLOGIES.items() if k in w), None)
        vin = vin_range(row["weitere"], row["p1"], row["p2"])
        out = {"topology": topo, "output_current_max": value(i), "channels": ch,
               "supply_voltage_min": vin[0], "supply_voltage_max": vin[1]}
        if lo is not None and lo == hi:
            out["output_voltage_fixed"] = lo
        elif lo is not None:
            out.update(output_voltage_min=lo, output_voltage_max=hi)
        return "dcdc_converter", out
    if grp == "OP":
        n = ch
        return "opamp", {"channels": n, "supply_voltage_min": lo, "supply_voltage_max": hi}
    if grp == "Comparator":
        w = _word(extra + " " + str(row["bez"] or ""))
        stage = ("open-drain" if "open drain" in w or "open-drain" in w else
                 "open-collector" if "open collector" in w or "open-collector" in w else
                 "push-pull" if "push-pull" in w or "push pull" in w else None)
        return "comparator", {"channels": ch, "output_stage": stage,
                              "supply_voltage_min": lo, "supply_voltage_max": hi}
    if grp in LOGIC_FUNCTIONS or (grp == "Multiplexer" and not str(row["mpn"]).startswith("CD405")):
        return "logic", {"function": LOGIC_FUNCTIONS.get(grp, "multiplexer"), "channels": ch,
                         "supply_voltage_min": lo, "supply_voltage_max": hi}
    if grp in ("Switch", "Multiplexer"):
        return "analog_switch", {"channels": ch, "supply_voltage_min": lo,
                                 "supply_voltage_max": hi}
    if grp == "Reset":
        return "supervisor", {"supervisor_type": "reset", "channels": ch}
    if grp in MEMORIES:
        cat, kind = MEMORIES[grp]
        return cat, {"memory_type": kind, "supply_voltage_min": lo, "supply_voltage_max": hi}
    if grp in PROTOCOLS:
        return "transceiver", {"protocol": PROTOCOLS[grp], "channels": ch,
                               "supply_voltage_min": lo, "supply_voltage_max": hi}
    if grp == "V-Ref":
        return "voltage_reference", {"output_voltage_fixed": lo if lo == hi else None}
    if grp == "Shunt Ref":
        return "voltage_reference", {"reference_type": "shunt",
                                     "output_voltage_fixed": lo if lo == hi else None}
    if grp in ("ADC", "DAC"):
        m = re.search(r"(\d+)\s*-?\s*Bit", extra, re.I)
        return grp.lower(), {"resolution": int(m.group(1)) if m else None, "channels": ch}
    if grp == "HighSide":
        return "load_switch", {"channels": ch, "supply_voltage_min": lo,
                               "supply_voltage_max": hi}
    if grp == "Contr.":
        dsp = re.match(r"(TMS320|ADSP|DSP)", str(row["mpn"]))
        return ("dsp" if dsp else "mcu"), {"supply_voltage_min": lo, "supply_voltage_max": hi}
    if grp in POWER_SPECIAL:
        return "power_management", {"application": POWER_SPECIAL[grp],
                                    "supply_voltage_min": lo, "supply_voltage_max": hi}
    if grp == "Oscillator":
        return "oscillator", {"supply_voltage_min": lo, "supply_voltage_max": hi}
    return None, {}


# ---------------------------------------------------------------------------- Zeilen
_MANUFACTURERS = {
    "TEXAS INSTRUMENTS": "Texas Instruments", "ANALOG DEVICES": "Analog Devices",
    "ON SEMICONDUCTOR": "onsemi", "ONSEMI": "onsemi", "NXP/NEXPERIA": "Nexperia",
    "NXP": "NXP", "NEXPERIA": "Nexperia", "STMICROELECTRONICS": "STMicroelectronics",
    "ST MICROELECTRONICS": "STMicroelectronics", "MICROCHIP": "Microchip Technology",
    "DIODES INCORPORATED": "Diodes Incorporated", "INFINEON": "Infineon Technologies",
    "VISHAY": "Vishay", "ROHM": "Rohm", "LINEAR TECHNOLOGY": "Analog Devices",
    "MAXIM": "Analog Devices", "MAXIM INTEGRATED": "Analog Devices",
}


def manufacturer(text) -> str | None:
    s = str(text or "").strip()
    if not s:
        return None
    if s.upper() in _MANUFACTURERS:
        return _MANUFACTURERS[s.upper()]
    return " ".join(w if len(w) <= 3 else w.capitalize() for w in s.split())


def placeholder(mpn: str) -> bool:
    """Platzhalter in der Teilenummer: kleines x (Großbuchstaben X sind echte Codes)."""
    return "x" in mpn or mpn.lower() in ("", "-", "n.b.", "n.a.", "tbd")


def read_rows(path: Path) -> list[dict]:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    head = [str(h or "").replace("\n", " ").strip() for h in next(it)]

    def col(prefix):
        return next(n for n, h in enumerate(head) if h.startswith(prefix))
    idx = {k: col(p) for k, p in COLUMNS.items()}
    idx["hersteller"] = head.index(COL_MANUFACTURER)
    rows = []
    for raw in it:
        if not any(raw):
            continue
        rows.append({k: (raw[n] if n < len(raw) else None) for k, n in idx.items()})
    return rows


def to_record(row) -> tuple[dict | None, str]:
    """Listenzeile → upsert-Record, oder (None, Grund)."""
    if row["sperr"] != 1:
        return None, "Sperr-KZ"
    if str(row["id"] or "").startswith("999"):
        return None, "unbestückt"
    mpn = str(row["mpn"] or "").strip()
    if placeholder(mpn):
        return None, "Platzhalter/ohne Teilenummer"
    man = manufacturer(row["hersteller"])
    if not man:
        return None, "ohne Hersteller"
    cat, params = classify(row)
    if not cat:
        return None, f"keine Gruppe ({row['typ']})"
    fields = load_category_schema(cat)["fields"]
    params.update({
        "package": str(row["bauform"]).strip() if row["bauform"] not in (None, "") else None,
        "mounting_type": {"SMT": "SMD", "THT": "THT", "THR": "THT"}.get(row["tech"]),
        "operating_temp_min": temperature(row["tmin"]),
        "operating_temp_max": temperature(row["tmax"]),
    })
    out = {}
    for name, v in params.items():
        if v is None or name not in fields:
            continue
        unit = fields[name].get("unit")
        if unit and unit != "degC" and fields[name].get("type") == "number":
            v = to_target_unit(v, unit)
        if v is not None:
            out[name] = round(v, 6) if isinstance(v, float) else v
    rec = {"mpn": mpn, "manufacturer": man, "category": cat, "params": out}
    if row["bez"]:
        rec["description"] = str(row["bez"]).strip()
    return rec, ""


def article_no(raw) -> str:
    """Artikelnummer wie in der Liste: 112345 → „112.345“, „106.675.A5“ bleibt."""
    s = str(raw or "").strip()
    return f"{s[:-3]}.{s[-3:]}" if s.isdigit() and len(s) > 3 else s


def library_records(rows) -> list[dict]:
    """Library-Einträge der eigenen Library: jeder gültige Artikel (Sperr-KZ = 1, nicht
    unbestückt), unabhängig davon, ob er als Bauteil übernommen wurde."""
    out, seen = [], set()
    for row in rows:
        no = article_no(row["id"])
        if row["sperr"] != 1 or not no or no.startswith("999") or no in seen:
            continue
        seen.add(no)
        mpn = str(row["mpn"] or "").strip()
        out.append({
            "part_name": no, "partition": None, "article_no": no,   # Liste: keine Partitionen
            "description": str(row["bez"] or "").strip() or None,
            "value_raw": str(row["wert"]).strip() if row["wert"] not in (None, "") else None,
            "footprint": str(row["bauform"]).strip() if row["bauform"] not in (None, "") else None,
            "part_type": row["typ"], "family": row["gruppe"],
            "_mpn": None if placeholder(mpn) else mpn,
        })
    return out


def write_library(rows, name: str, dry_run: bool) -> None:
    """Eigene Library abgleichen (sync_library_parts) und mit bekannten MPNs verknüpfen."""
    recs = library_records(rows)
    res = sync_library_parts([{**{k: v for k, v in r.items() if k != "_mpn"}, "customer": name}
                              for r in recs], name, source=SOURCE, apply=not dry_run,
                             allow_missing_libraries=True)   # die Liste ist vollständig
    for e in res["errors"][:10]:
        print("  ", e)
    print(f"Library {name}: {len(recs)} Artikel — neu {len(res['added'])}, geändert "
          f"{len(res['changed'])}, entfällt {len(res['removed'])}, unverändert {res['unchanged']}")
    if dry_run or not res["applied"]:
        return
    con = get_connection()
    known = {m.upper().replace(" ", ""): m for (m,) in con.execute("SELECT mpn FROM parts")}
    ids = {pn: i for i, pn in con.execute(
        "SELECT id, part_name FROM library_parts WHERE customer=? AND partition IS NULL",
        (name,))}
    linked = 0
    for r in recs:
        mpn = r["_mpn"] and known.get(r["_mpn"].upper().replace(" ", ""))
        if mpn and r["part_name"] in ids:
            link_library_part_to_mpn(ids[r["part_name"]], mpn)
            linked += 1
    print(f"Library {name}: {linked} Artikel mit einem Bauteil der DB verknüpft")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file", help="Bauteilliste als .xlsx (erstes Blatt)")
    ap.add_argument("--dry-run", action="store_true", help="nur prüfen, nichts schreiben")
    ap.add_argument("--library", metavar="NAME",
                    help="Artikel zusätzlich als eigene Library NAME in die lokale DB")
    args = ap.parse_args()
    reasons, records, seen = Counter(), [], set()
    # Bekannte Bauteile fasst die Liste nicht an: ihre DigiKey-/Handdaten sind genauer,
    # und eine abweichende Gruppe der Liste brächte fremde Felder in den Datensatz.
    known = {m.upper() for (m,) in get_connection().execute("SELECT mpn FROM parts")}
    rows = read_rows(Path(args.file))
    for row in rows:
        rec, why = to_record(row)
        if rec is None:
            reasons[why] += 1
        elif rec["mpn"].upper() in known:
            reasons["schon in der DB"] += 1
        elif rec["mpn"].upper() in seen:
            reasons["doppelt"] += 1
        else:
            seen.add(rec["mpn"].upper())
            records.append(rec)
    print(f"übernommen: {len(records)}")
    for cat, n in Counter(r["category"] for r in records).most_common():
        print(f"  {cat:20} {n}")
    print("ausgelassen:")
    for why, n in reasons.most_common():
        print(f"  {why:40} {n}")
    res = upsert_records(records, source=SOURCE, dry_run=args.dry_run)
    print(f"{'würde schreiben' if args.dry_run else 'geschrieben'}: {res['imported']}, "
          f"abgewiesen: {len(res['errors'])}")
    for e in res["errors"][:40]:
        print("  ", e)
    if args.library:
        write_library(rows, args.library, args.dry_run)


if __name__ == "__main__":
    main()
