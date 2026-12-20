"""
eseries.py - Normreihen (IEC 60063) und Einrasten eines Werts auf die nächste Stufe.

Gemeinsam für Rechnungen (Vorschlag „nächster E12-Wert“) und Checker
(`monitor_threshold_check`). Abstand logarithmisch (relativ), wie es der Reihe entspricht.
"""
import math

E6 = [10, 15, 22, 33, 47, 68]
E12 = [10, 12, 15, 18, 22, 27, 33, 39, 47, 56, 68, 82]
E24 = [10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51,
       56, 62, 68, 75, 82, 91]
E96 = [100, 102, 105, 107, 110, 113, 115, 118, 121, 124, 127, 130, 133, 137, 140,
       143, 147, 150, 154, 158, 162, 165, 169, 174, 178, 182, 187, 191, 196, 200,
       205, 210, 215, 221, 226, 232, 237, 243, 249, 255, 261, 267, 274, 280, 287,
       294, 301, 309, 316, 324, 332, 340, 348, 357, 365, 374, 383, 392, 402, 412,
       422, 432, 442, 453, 464, 475, 487, 499, 511, 523, 536, 549, 562, 576, 590,
       604, 619, 634, 649, 665, 681, 698, 715, 732, 750, 768, 787, 806, 825, 845,
       866, 887, 909, 931, 953, 976]

SERIES = {"E6": E6, "E12": E12, "E24": E24, "E96": E96}


def nearest_e(value, series="E96"):
    """Nächster Normwert zu `value` > 0 (logarithmischer Abstand). Unbekannte Reihe
    -> E96. Werte ≤ 0 kommen unverändert zurück."""
    if not value or value <= 0:
        return value
    base = SERIES.get(str(series).upper(), E96)
    step = 10.0 ** (len(str(base[0])) - 1)               # Mantisse 10…99 bzw. 100…999
    decade = math.floor(math.log10(value))
    best, bestd = None, None
    for d in (decade - 1, decade, decade + 1):
        for m in base:
            cand = (m / step) * (10 ** d)
            dist = abs(math.log10(cand / value))
            if bestd is None or dist < bestd:
                best, bestd = cand, dist
    return best
