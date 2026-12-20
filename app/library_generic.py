"""library_generic.py - generische Library-Teile für die Bauteilsuche einordnen.

Ein generisches Teil (Widerstand, Kondensator, Sicherung …) hat keine MPN; seine
Kennwerte stehen nur im Library-Namen ('R_10K0_0402_1%'). Wie man sie
liest, sagt die Library-Konvention (Block `generic_parts`) — dieselbe Regel wie für
Schaltplanbauteile (`partmap.generic_of`). Hier wird sie auf jedes Teil der
Library angewandt und das Ergebnis (Gruppe + Kennwerte) über die
partsdb-API in library_parts geschrieben. Die Bauteilsuche zeigt solche Teile dann
in ihrer Gruppe, mit Filterpanel, aber weiter als „nicht angereichert“.

Die Zuordnung ist vollständig abgeleitet: `refresh` schreibt nur Änderungen und
läuft beim Öffnen der Bauteilsuche und nach „Library neu laden“. Die
Parts-Capability selbst kennt keine Konvention (bleibt eigenständig).

Aufruf: library_generic.py [<conventions.json>]   (Default: Standard-Konvention)
"""
from __future__ import annotations

import sys

import paths                                  # noqa: F401  (setzt die Suchpfade)
import conventions
from build_l1_edif import refine_kind, value_of


def classify(conv, part_name: str, name_stem: str | None):
    """(gruppe, {feld: wert}) für ein generisches Library-Teil, sonst None. Der
    Kennbuchstabe (Name Stem der Library) gibt die Bauteilklasse wie eine RefDes."""
    if not part_name or not name_stem:
        return None
    kind = refine_kind(part_name, conv.kind_of(f"{name_stem}1", part_name))
    _, value_si, _ = value_of(part_name, kind)
    g = conv.parse_generic(kind, part_name, value_si)
    return (g["category"], g["params"]) if g and g.get("category") else None


def refresh(conv_path=None) -> tuple[int, int]:
    """Zuordnung der Library dieser Konvention neu ableiten und schreiben.
    Rückgabe (generische Teile, geänderte Zeilen). (0, 0) ohne Kunde/Bauteil-DB."""
    customer = conventions.customer_of(conv_path)
    try:
        import partsdb.cli as cli
    except ImportError:
        return 0, 0
    if not customer:
        return 0, 0
    conv = conventions.load(conv_path)
    generic = {}
    for r in cli.library_generic_inputs(customer):
        hit = classify(conv, r["part_name"], r["name_stem"])
        if hit:
            generic[(r["partition"], r["part_name"])] = hit
    return len(generic), cli.set_library_generic(customer, generic)


if __name__ == "__main__":
    n, changed = refresh(sys.argv[1] if len(sys.argv) > 1 else None)
    print(f"{n} generische Library-Teile, {changed} Zeilen geändert.")
