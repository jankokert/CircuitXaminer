"""
netname_volt.py - Generischer Netzname -> Spannungs-Parser (KEIN LLM).

Extrahiert aus einem Netznamen die kodierte Spannung nach der verbreiteten
"<Ganzzahl>V<Nachkomma>"-Konvention:

    3V3 -> 3.3     3V0 -> 3.0     8V -> 8.0     1V2 -> 1.2
    3.3V -> 3.3    1.8V -> 1.8    24.0V -> 24.0  (Dezimalpunkt-Variante)
    12V -> 12.0    P5V0 -> +5.0   N19_Vref_1V2 -> 1.2 (eingebettet)

Bewusst KONSERVATIV, damit reine Zählnetze (Pulsonix vergibt "N02214",
"N0xxxx") NICHT als Spannung fehlinterpretiert werden: es zählt nur ein
"<Ziffer>V<Ziffer>"-Kern (oder "<Ziffer>V" am Wortende). Ein "N"-Präfix wird
NUR als Minus-Vorzeichen gewertet, wenn es unmittelbar am Spannungs-Kern klebt
(z.B. "N5V0"); ein loses "N" (wie in "N02214") ist nie ein Vorzeichen. Weil
"N5V0" mit dem Netzpräfix "N#####" kollidieren kann, ist das Vertrauen bei
negativen Treffern niedriger (siehe confidence).

Wiederverwendbar für andere Checker/Skills - deshalb ein eigenes, abhängigkeits-
freies Modul. Rückgabe ist ein NamedTuple, damit Aufrufer nur `.value` brauchen.

Dazu `part_vcode` für Bauteilnamen (Klemm-/Zenerspannung, 5V60 -> 5,6 V).
"""
import re
from collections import namedtuple

# Spannungs-Kern: optionales Polaritätspräfix (P/N) direkt am Kern, dann
# <Ziffern>V[<Ziffern>], NICHT eingebettet in längeren Buchstaben/Ziffern-Laeufen.
# Beispiele die matchen: 3V3, 3V0, 8V, 12V, 1V2, P5V0, N5V0, ..._1V2
# Nicht matchen: N02214 (kein V-Kern), Vin (keine Ziffern), VCC (keine Ziffern).
_CORE = re.compile(
    r"(?<![A-Za-z0-9.])(?P<sign>[PN])?(?P<int>\d{1,3})V(?P<frac>\d{1,3})?(?![A-Za-z0-9])",
    re.IGNORECASE,
)

# Dezimalpunkt-Schreibweise: '3.3V', '1.8V', '24.0V'. Kommt in der Praxis vor
# (Board D: 'Supply3.3V') und MUSS vor _CORE geprüft werden: in '3.3V' matcht _CORE
# sonst das hintere '3V' und liefert 3,0 statt 3,3 - bei '1.8V' sogar 8,0 und bei
# '24.0V' glatte 0,0. Der Punkt selbst darf links nicht stehen, damit aus '1.2.3V'
# nichts Wildes wird.
_CORE_DOT = re.compile(
    r"(?<![0-9.])(?P<sign>[PN])?(?P<int>\d{1,3})\.(?P<frac>\d{1,3})V(?![A-Za-z0-9.])",
    re.IGNORECASE,
)


def _hits(name):
    """Treffer beider Schreibweisen in Reihenfolge des Namens, Dezimalpunkt zuerst.
    Ein von der Punkt-Form belegter Bereich wird von der V-Form nicht noch einmal
    gemeldet (sonst wäre '3.3V' zugleich 3,3 und 3,0)."""
    dots = list(_CORE_DOT.finditer(name))
    taken = [(m.start(), m.end()) for m in dots]
    out = list(dots)
    for m in _CORE.finditer(name):
        if any(a <= m.start() < b for a, b in taken):
            continue
        out.append(m)
    return sorted(out, key=lambda m: m.start())

VoltHit = namedtuple("VoltHit", ["value", "span", "confidence"])


def parse_voltage(name):
    """Erste plausible Spannung aus `name` -> VoltHit(value, span, confidence).

    value:      float (mit Vorzeichen) oder None, wenn nichts Plausibles gefunden.
    span:       der erkannte Teilstring (z.B. "3V3") oder None.
    confidence: "hoch" | "niedrig" | None. Positiv-Treffer = hoch; negative
                (führendes N) = niedrig (Kollision mit N#####-Netzpräfix möglich).
    """
    if not name:
        return VoltHit(None, None, None)
    for m in _hits(name):
        frac = m.group("frac")
        # "3V" (ohne Nachkomma) ist gültig (=3.0). Rein zur Sicherheit: der
        # Ganzzahlteil darf nicht lächerlich lang sein (max 3 Stellen via Regex).
        whole = int(m.group("int"))
        dec = 0.0
        if frac:
            dec = int(frac) / (10 ** len(frac))
        val = whole + dec
        sign = (m.group("sign") or "").upper()
        conf = "hoch"
        if sign == "N":
            val = -val
            conf = "niedrig"                       # könnte auch Netzpräfix "N.." sein
        elif sign == "P":
            conf = "hoch"
        return VoltHit(val, m.group(0), conf)
    return VoltHit(None, None, None)


def parse_all(name):
    """ALLE Spannungen aus `name` als [VoltHit] (Reihenfolge im Namen).
    Nützlich für Bereiche im Namen, z.B. UVLO 'U5_UVLO_1V18_1V23' -> [1.18, 1.23]."""
    if not name:
        return []
    out = []
    for m in _hits(name):
        frac = m.group("frac")
        val = int(m.group("int")) + (int(frac) / (10 ** len(frac)) if frac else 0.0)
        sign = (m.group("sign") or "").upper()
        conf = "hoch"
        if sign == "N":
            val, conf = -val, "niedrig"
        out.append(VoltHit(val, m.group(0), conf))
    return out


def parse_range(name):
    """Falls der Name ≥2 Spannungen kodiert -> (min, max), sonst (None, None).
    Für Schwell-/UVLO-Netze wie 'U5_UVLO_1V18_1V23' -> (1.18, 1.23)."""
    vals = [h.value for h in parse_all(name) if h.value is not None]
    if len(vals) >= 2:
        return min(vals), max(vals)
    return None, None


# Spannungscode in BAUTEILNAMEN (allgemeine Engineering-Notation, kein Kundenwissen):
# '<Ganzzahl>V<Nachkomma>' wie 5V60, 6V20, 40V0. Strenger als der Netznamen-Kern oben:
# im Part-Namen zählt nur die Form MIT Nachkommastellen ('100V_MUH1PB' ist die Sperr-
# spannung einer Gleichrichterdiode, kein Klemmwert) — und es gilt der ERSTE Treffer.
_PART_VCODE = re.compile(r"(\d+)V(\d+)")


def part_vcode(part):
    """Erster Spannungscode im Bauteilnamen [V] (5V60 -> 5.6, 6V20 -> 6.2, 40V0 -> 40.0)
    oder None. Die EINE Stelle für Klemm-/Zenerspannungen aus dem Part-Namen."""
    m = _PART_VCODE.search(part or "")
    if not m:
        return None
    whole, frac = m.group(1), m.group(2)
    return int(whole) + int(frac) / (10 ** len(frac))


def format_v(v):
    """Kompakte Spannungsausgabe für Meldungen (3.3 -> '3,3 V')."""
    if v is None:
        return "?"
    s = f"{v:.4g}".replace(".", ",")
    return f"{s} V"
