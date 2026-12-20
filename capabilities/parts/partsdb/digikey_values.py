#!/usr/bin/env python3
"""
partsdb/digikey_values.py

Digikey-Werte lesen: '3.3V', '500mA', '45mOhm', '±1%' -> Zahl in SI-Basiseinheit
(`parse_value`) und weiter in die Zieleinheit eines Schemafelds (`to_target_unit`).
Gemeinsam für die Anreicherung (skills/enrich/digikey_enrich.py) und die Suche nach
Herstellerteilen für generische Bauteile (capabilities/pricing/generic_sourcing.py).
"""
import re

# SI-Präfixe. Achtung: 'm' = milli, 'M' = Mega - Groß-/Kleinschreibung zählt.
SI_PREFIX = {
    "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
    "m": 1e-3, "": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9,
}

# Zielheiten unserer Schemafelder -> Faktor zur SI-Basiseinheit.
TARGET_UNIT_FACTOR = {
    "V": 1.0, "A": 1.0, "uA": 1e-6, "mOhm": 1e-3,
    "kHz": 1e3, "degC": 1.0, "%": 1.0, "ms": 1e-3, "us": 1e-6, "W": 1.0,
    # Diese kommen bereits als reine Zahl aus parse_value:
    # '100ppm/°C' -> 100, '24' Bit -> 24, '3.3k' Samples -> 3300.
    "ppm/degC": 1.0, "bit": 1.0, "SPS": 1.0, "bps": 1.0,
    "uH": 1e-6, "MHz": 1e6, "Ohm": 1.0, "kOhm": 1e3, "pF": 1e-12, "fF": 1e-15, "ns": 1e-9,
    # parse_value expandiert '100kV/µs' bereits zu 100000 (V-Basis, k=1e3);
    # der Faktor rechnet das auf die Zieleinheit kV/µs zurück -> 100.
    "kV/us": 1e3, "mm": 1.0,
    "s": 1.0, "A2s": 1.0,
    # LED: '572nm', '15mcd', '170°' liest parse_value als reine Zahl ('n'/'m' sind
    # dort kein Präfix, weil weder 'm' noch 'cd' eine Basiseinheit ist).
    "nm": 1.0, "mcd": 1.0, "deg": 1.0,
    # Batterie: '220mAh' liest parse_value als 0,22 (Basis A, Präfix m).
    "mAh": 1e-3,
}

# Zahl + optionale Einheit. Das '±' bei Toleranzangaben ('±0.5%') wird
# verworfen, der Betrag zählt. Exponent erlaubt: Digikey schreibt kleine Werte
# wissenschaftlich ('Melting I²t' = '4.0E-4').
VALUE_RE = re.compile(r"^\s*[±+]?\s*([+-]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?)\s*(.*)$", re.DOTALL)

# Basiseinheiten, die nach einem SI-Präfix stehen dürfen. Nur wenn der Rest
# nach dem Präfix mit einer davon beginnt, ist es wirklich ein Präfix -
# sonst wäre 'ppm/°C' fälschlich 'pico' + 'pm/°C' und '100ppm' würde als
# 1e-10 gelesen.
BASE_UNITS = ("Ohm", "Hz", "H", "V", "A", "F", "W", "s", "%", "dB", "°C", "Ω", "bps", "bit")


def parse_value(text: str) -> float | None:
    """Wandelt einen Digikey-Wert wie '3.3V', '500mA', '1.5MHz', '45mOhm'
    in einen Zahlenwert in SI-Basiseinheit um (V, A, Hz, Ohm, ...).
    Liefert None, wenn nichts Sinnvolles erkennbar ist (z.B. '-')."""
    if text is None:
        return None
    text = str(text).strip()
    if not text or text in {"-", "*", "N/A"}:
        return None

    m = VALUE_RE.match(text)
    if not m:
        return None

    number, rest = m.group(1), m.group(2).strip()
    try:
        value = float(number.replace(",", "."))
    except ValueError:
        return None

    # Ein führendes Zeichen ist nur dann ein SI-Präfix, wenn danach eine
    # echte Einheit folgt. Sonst gehört es zur Einheit selbst ('ppm').
    if rest and rest[0] in SI_PREFIX and rest[0] != "":
        remainder = rest[1:]
        # Einheit folgt ('500mA') oder der Präfix steht allein ('3.3k' bei
        # Abtastraten). Nur wenn stattdessen weiterer Text folgt, gehört das
        # Zeichen zur Einheit selbst ('ppm').
        if remainder == "" or remainder.startswith(BASE_UNITS):
            return value * SI_PREFIX[rest[0]]

    return value


def to_target_unit(value_si: float | None, unit: str | None) -> float | None:
    """Rechnet einen SI-Basiswert in die Zieleinheit des Schemafelds um."""
    if value_si is None:
        return None
    factor = TARGET_UNIT_FACTOR.get(unit or "", 1.0)
    result = value_si / factor
    # Fließkomma-Artefakte wie 0.30000000000000004 vermeiden - über signifikante
    # Stellen, nicht Nachkommastellen: round(x, 6) machte aus kleinen Werten
    # (Schmelzintegral 2.5e-7 A²s) eine 0.
    return float(f"{result:.12g}")
