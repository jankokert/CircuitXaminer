"""
refsort.py - EINE Sortierung für Bauteilbezeichner (RefDes) im ganzen Programm.

Natürliche Reihenfolge: Zahlen im Namen zählen als Zahl, nicht als Text —
    R1, R2, R10, R100   statt   R1, R10, R100, R2
Gilt für alles, was Menschen lesen: Bäume in der App, Listen in Meldungen, Report.

Groß-/Kleinschreibung spielt keine Rolle; bei sonst gleichem Schlüssel (R01 / R1,
r1 / R1) entscheidet der Originaltext, damit die Ordnung stabil und eindeutig bleibt.
Der Schlüssel taugt auch für Netz- und Blattnamen (N2 vor N10, B2 vor B10).

Interne Rechenreihenfolgen (Domänen-Nummerierung, Layout) nutzen das bewusst NICHT
automatisch — eine andere Reihenfolge dort ändert Ergebnisse, nicht nur die Anzeige.
"""
import re

_SPLIT = re.compile(r"(\d+)")


def refdes_key(rd):
    """Sortierschlüssel: 'R10' -> (('r', 10, ''), 'R10'). Das Split mit Gruppe liefert
    immer abwechselnd Text/Zahl/Text …, daher vergleicht jede Position gleiche Typen."""
    s = "" if rd is None else str(rd)
    parts = _SPLIT.split(s)
    return tuple(int(p) if i % 2 else p.casefold() for i, p in enumerate(parts)), s


def sort_refs(refs):
    """Liste natürlich sortiert (Duplikate bleiben; für eindeutige: sort_refs(set(x)))."""
    return sorted(refs or (), key=refdes_key)


_SIMPLE = re.compile(r"([^\d]*)(\d+)$")       # Kennbuchstabe(n) + Nummer, sonst nichts
RANGE_MIN = 3                                 # ab so vielen aufeinanderfolgenden: Bereich


def compress_refs(refs):
    """Natürlich sortierte Liste, aufeinanderfolgende Nummern als Bereich:
    C1, C2, C3, C4, C7 -> ['C1-C4', 'C7']. Erst ab `RANGE_MIN` Bezeichnern in Folge
    (C1, C2 bleibt 'C1', 'C2'); nur schlichte Bezeichner aus Kennbuchstabe und Nummer —
    X3.3, R51_1 oder X2A bleiben einzeln."""
    out, run = [], []

    def flush():
        if len(run) >= RANGE_MIN:
            out.append(f"{run[0][2]}-{run[-1][2]}")
        else:
            out.extend(r[2] for r in run)
        run.clear()

    for ref in sort_refs(dict.fromkeys(refs or ())):
        m = _SIMPLE.match(str(ref))
        if not m or (m.group(2) != "0" and m.group(2).startswith("0")):   # R01: nicht zählen
            flush()
            out.append(ref)
            continue
        item = (m.group(1), int(m.group(2)), ref)
        if run and (run[-1][0] != item[0] or run[-1][1] + 1 != item[1]):
            flush()
        run.append(item)
    flush()
    return out
