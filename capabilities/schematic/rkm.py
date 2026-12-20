"""
rkm.py - RKM-/BS-1852-Wertnotation in SI-Zahl umsetzen.

Beispiele:
  1K20 -> 1200.0 Ohm       26R7 -> 26.7 Ohm      0R00 -> 0.0 Ohm
  49K9 -> 49900.0 Ohm      499K -> 499000.0 Ohm  R47  -> 0.47 Ohm
  100nF -> 1e-7 F          18pF0 -> 1.8e-11 F    1uF00 -> 1e-6 F
  4u7H  -> 4.7e-6 H
  4MHZ00 -> 4e6 Hz         32KHZ768 -> 32768 Hz  25MHZ -> 2.5e7 Hz

parse_rkm(s) -> (value_si, unit) oder (None, None) wenn nicht erkannt.
rkm_value(si, kind, display) -> Anzeige im RKM-Code (Rückrichtung: 4.7e-6 F -> 4u7).
Deterministisch, kein Raten - genau die "Berechnung als Tool"-Leitlinie.
"""
import re

_MULT_R = {"R": 1.0, "K": 1e3, "M": 1e6}
_MULT_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3}
_MULT_HZ = {"": 1.0, "k": 1e3, "m": 1e6, "g": 1e9}

# Widerstand/Impedanz: 1K20, 26R7, 499K, 0R00
_RE_R = re.compile(r"^(\d+)([RKM])(\d*)$")
_RE_R_LEAD = re.compile(r"^([RKM])(\d+)$")          # R47 = 0.47
# Kondensator: 100nF, 18pF0, 1uF00 — und RKM mit dem Multiplikator als Komma: 4u7F
_RE_C = re.compile(r"^(\d+)([pnuµ])(\d*)F(\d*)$", re.I)
# Induktivität: 220nH, 10uH0 — und RKM mit dem Multiplikator als Komma: 4u7H
_RE_L = re.compile(r"^(\d+)([pnuµm])(\d*)H(\d*)$", re.I)
# Frequenz (Quarze/Resonatoren/Oszillatoren): 4MHZ00, 25MHZ, 32KHZ768, 8MHZ
_RE_HZ = re.compile(r"^(\d+)([kMG]?)HZ(\d*)$", re.I)


def _decimal(intpart, fracpart):
    return float(intpart + ("." + fracpart if fracpart else ""))


def _si(v):
    """Float-Darstellungsrauschen entfernen (6 signifikante Stellen genügen)."""
    return float(f"{v:.6g}")


def parse_rkm(s):
    if s is None:
        return None, None
    s = s.strip()
    m = _RE_R.match(s)
    if m:
        return _si(_decimal(m.group(1), m.group(3)) * _MULT_R[m.group(2)]), "Ω"
    m = _RE_R_LEAD.match(s)
    if m:
        return _si(float("0." + m.group(2)) * _MULT_R[m.group(1)]), "Ω"
    m = _RE_C.match(s)
    if m:                                   # Nachkomma vor ODER hinter der Einheit
        return _si(_decimal(m.group(1), m.group(3) + m.group(4))
                   * _MULT_SI[m.group(2).lower()]), "F"
    m = _RE_L.match(s)
    if m:
        return _si(_decimal(m.group(1), m.group(3) + m.group(4))
                   * _MULT_SI[m.group(2).lower()]), "H"
    m = _RE_HZ.match(s)
    if m:
        return _si(_decimal(m.group(1), m.group(3)) * _MULT_HZ[m.group(2).lower()]), "Hz"
    return None, None

# Ingenieursschreibweise mit Dezimalpunkt bzw. ohne Einheit: 10k, 2.2uF, 6.8 µH, 33, 0R1,
# 5k11, 220R@100MHz (Ferrit: Impedanz bei Frequenz), 1uF/50V (Wert vor Zusatzangabe)
_RE_ENG = re.compile(r"^(\d+(?:[.,]\d+)?)\s*([pnuµmkKMG]?)\s*(Ω|Ohm|R|F|H|Hz|HZ)?$")
_RE_ENG_RKM = re.compile(r"^(\d+)([pnuµmkKMGR])(\d+)\s*(Ω|Ohm|F|H|Hz)?$")
_ENG_MULT = {"": 1.0, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3,
             "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "R": 1.0}
_ENG_UNIT = {"Ω": "Ω", "Ohm": "Ω", "R": "Ω", "F": "F", "H": "H", "Hz": "Hz", "HZ": "Hz"}
# Frequenz mit ausgeschriebener Einheit mitten im Wert (nur für Taktgeber, unit "Hz"):
# Zahl direkt nach Buchstabe/Trenner, Einheit kHz/MHz/GHz/Hz, danach kein Buchstabe.
_RE_HZ_ANY = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*([kMG]?)Hz(?![A-Za-z])")


def parse_value(s, unit=None):
    """Wert aus einem Wert-Feld (CAD-Parameter „Value“), auch in Ingenieursschreibweise
    und ohne Einheit. `unit` ("Ω", "F", "H", "Hz") ist die Einheit, die zum Bauteil
    gehört; ohne Einheit im Text gilt sie. Zuerst wird RKM versucht (parse_rkm), dann
    das Feld bis zum ersten Trenner (@, /, Leerzeichen, Komma vor Zusatzangaben).
    -> (value_si, unit) oder (None, None)."""
    if not s:
        return None, None
    s = str(s).strip()
    si, u = parse_rkm(s)
    if si is not None:
        return si, u
    head = re.split(r"[@/;]|\s{1,}(?=\d)|\s+[±+-]", s)[0].strip()
    m = _RE_ENG_RKM.match(head)
    if m and m.group(2) in _ENG_MULT:
        mult = m.group(2)
        u2 = _ENG_UNIT.get(m.group(4) or "") or ("Ω" if mult in "RkKM" and unit in (None, "Ω")
                                                 else unit)
        if mult == "M" and u2 != "Ω":                   # 4M7 ist bei C/L Milli, nicht Mega
            mult = "m"
        return _si(_decimal(m.group(1), m.group(3)) * _ENG_MULT[mult]), u2
    m = _RE_ENG.match(head)
    if not m:
        if unit == "Hz":                                # Takt: Frequenz mit Einheit irgendwo im
            m = _RE_HZ_ANY.search(s)                     # Wert (Hersteller-Präfix, Q50MHz/25ppm/…)
            if m:
                return _si(float(m.group(1).replace(",", ".")) * _ENG_MULT[m.group(2)]), "Hz"
        return None, None
    mult, u_txt = m.group(2), m.group(3)
    u2 = _ENG_UNIT.get(u_txt or "") or unit
    if u2 is None:
        return None, None
    if mult == "M" and u2 in ("F", "H"):                # 1MF gibt es nicht: Milli
        mult = "m"
    return _si(float(m.group(1).replace(",", ".")) * _ENG_MULT[mult]), u2


def rkm_value(value_si, kind, value_display):
    """Wert im RKM-Code (IEC 60062): der Multiplikator-Buchstabe ersetzt das Komma,
    kleingeschrieben, OHNE Kunden-Einheit. 100nF->100n, 10pF->10p, 5.00kΩ->5k0,
    4.7µF->4u7, 220µH->220u. So wird der interpretierte Wert gezeigt (nicht die
    kundenspezifische Roh-Value, nicht der SI-Wert)."""
    if value_si is None:
        return value_display
    if kind == "R":
        units = [(1e-3, "L"), (1.0, "R"), (1e3, "k"), (1e6, "M"), (1e9, "G")]
        zero = "0R"
    elif kind == "C":
        units = [(1e-12, "p"), (1e-9, "n"), (1e-6, "u"), (1e-3, "m"), (1.0, "F")]
        zero = "0"
    elif kind == "L":
        units = [(1e-9, "n"), (1e-6, "u"), (1e-3, "m"), (1.0, "H")]
        zero = "0"
    else:
        return value_display                               # z.B. Quarz-Frequenz: unverändert
    v = abs(value_si)
    if v == 0:
        return zero
    mult, letter = units[0]
    for m_, l_ in units:                                   # größter Multiplikator mit scaled>=1
        if v / m_ >= 1:
            mult, letter = m_, l_
    scaled = v / mult
    if scaled >= 100:
        return f"{round(scaled)}{letter}"
    r = round(scaled, 1)
    ip = int(r)
    fr = int(round((r - ip) * 10))
    if fr == 10:                                           # Rundungsüberlauf (9.96->10.0)
        ip, fr = ip + 1, 0
    if scaled >= 10 and fr == 0:                           # 2-stellig ganzzahlig: kein Komma
        return f"{ip}{letter}"
    return f"{ip}{letter}{fr}"                             # 1-stellig immer 1 Nachkommastelle

if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")   # Ω/µ auch auf cp1252-Konsolen
    for t in ["1K20", "26R7", "0R00", "49K9", "499K", "R47",
              "100nF", "18pF0", "1uF00", "10nF0", "680nF", "220nH",
              "4MHZ00", "25MHZ", "32KHZ768", "8MHZ"]:
        v, u = parse_rkm(t)
        print(f"  {t:8} -> {v!r} {u}")
