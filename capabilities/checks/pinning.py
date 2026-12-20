"""
pinning.py - Pinning des Schaltplans gegen eine Online-Quelle (Ebene 3 von package_check).

Verglichen wird je Gehäuse-Anschluss (Pin 1 … n, Lasche — die Nummerierung des Katalogs),
nie je Pin-Nummer: CAD-Anbieter nummerieren oft anders als die Norm (BC817 mit Pad 1 =
Kollektor), physisch ist es dasselbe Bauteil. Die Brücke Pad → Anschluss liefert die Lage
der Pads (footprint_geometry): für die Library die Zelle im Layout, für die Quelle deren
Footprint.

Namen gelten als gleich, wenn ein Wort übereinstimmt (PA0 ~ PA0/WKUP) oder beide dieselbe
Rolle meinen (K ~ KATHODE, G ~ GATE, C = Kollektor oder Kathode); Rollen sind allgemeines
Bauteilwissen. Ergebnis je Anschluss: gleich, vertauscht (der Name des Schaltplans steht
in der Quelle an einem anderen Anschluss — sicheres Zeichen für ein falsches Pinning) oder
nur anders benannt (nicht entscheidbar).
"""
from __future__ import annotations

import re

# Rolle je Kurzname/Langname (allgemeines Wissen, kein Kunden- oder Bauteilbezug)
_ROLES = {
    "A": {"ANODE"}, "AN": {"ANODE"}, "ANODE": {"ANODE"},
    "K": {"CATHODE"}, "KA": {"CATHODE"}, "CATHODE": {"CATHODE"}, "KATHODE": {"CATHODE"},
    "C": {"COLLECTOR", "CATHODE"}, "COLLECTOR": {"COLLECTOR"}, "KOLLEKTOR": {"COLLECTOR"},
    "B": {"BASE"}, "BASE": {"BASE"}, "BASIS": {"BASE"},
    "E": {"EMITTER"}, "EMITTER": {"EMITTER"},
    "G": {"GATE"}, "GATE": {"GATE"},
    "S": {"SOURCE"}, "SOURCE": {"SOURCE"},
    "D": {"DRAIN"}, "DRAIN": {"DRAIN"},
    "GND": {"GND"}, "VSS": {"GND"},
    "VCC": {"SUPPLY"}, "VDD": {"SUPPLY"},
    "EP": {"EPAD"}, "EXP": {"EPAD"}, "EPAD": {"EPAD"}, "THERMAL": {"EPAD"},
}


_NC = {"NC", "DNC", "NU"}


def _words(name) -> set[str]:
    return {w for w in (re.sub(r"[^A-Z0-9]", "", p) for p in
                        re.split(r"[/,_\s\-|()]+", str(name or "").upper())) if w}


def same_pin(a, b) -> bool:
    """Bezeichnen zwei Pin-Namen denselben Anschluss?"""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    if wa & wb:
        return True
    ra = set().union(*(_ROLES.get(w, set()) for w in wa))
    rb = set().union(*(_ROLES.get(w, set()) for w in wb))
    return bool(ra & rb)


def by_terminal(terminals: dict, names: dict, same_as: str | None = None) -> dict:
    """{Anschluss: Name} aus {Pad: Anschluss} und {Pad/Pin-Nummer: Name}; ohne Namen
    entfällt der Anschluss. Ist die Lasche mit einem Pin verbunden (`same_as`), trägt
    sie dessen Namen und umgekehrt (ein Land Pattern kann beide als EIN Pad führen)."""
    out = {}
    for pad, term in terminals.items():
        nm = names.get(str(pad))
        if nm:
            out.setdefault(str(term), nm)
    if same_as:
        if "tab" in out and same_as not in out:
            out[same_as] = out["tab"]
        elif same_as in out and "tab" not in out and "tab" in terminals.values():
            out["tab"] = out[same_as]
    return out


def compare(ours: dict, theirs: dict) -> dict:
    """{Anschluss: Name} des Schaltplans gegen die Quelle.
    Rückgabe {same: [Anschluss], swapped: [(Anschluss, unser, ihr, ihr Anschluss für unseren
    Namen)], differ: [(Anschluss, unser, ihr)]} — nur Anschlüsse mit Namen auf beiden Seiten."""
    res = {"same": [], "swapped": [], "differ": []}
    for term in sorted(set(ours) & set(theirs), key=lambda t: (t == "tab", len(t), t)):
        a, b = ours[term], theirs[term]
        if same_pin(a, b):
            res["same"].append(term)
            continue
        if _words(a) <= _NC or _words(b) <= _NC:
            continue                                   # nicht angeschlossen: kein Urteil
        elsewhere = [t for t, n in theirs.items() if t != term and same_pin(a, n)]
        back = [t for t, n in ours.items() if t != term and same_pin(b, n)]
        if elsewhere and back:                         # beide Namen sitzen beim anderen woanders
            res["swapped"].append((term, a, b, elsewhere[0]))
        else:
            res["differ"].append((term, a, b))
    return res


def term_label(term: str) -> str:
    return "Lasche" if term == "tab" else f"Pin {term}"


def swap_text(swapped, label=term_label) -> str:
    """Vertauschte Anschlüsse aus `compare` als kurzer Text: ein Paar, das gegenseitig
    vertauscht ist, als „VDDCORE und VSW vertauscht (Pin 27/29)“, sonst „VDDCORE an Pin 27
    statt Pin 29“."""
    short = lambda n: str(n).split("/")[0]
    at = {t: (a, u) for t, a, _b, u in swapped}
    done, bits = set(), []
    for t, a, _b, u in swapped:
        if t in done:
            continue
        done.add(t)
        if u in at and at[u][1] == t:
            done.add(u)
            nums = f"{label(t)}/{label(u).removeprefix('Pin ')}"
            bits.append(f"{short(a)} und {short(at[u][0])} vertauscht ({nums})")
        else:
            bits.append(f"{short(a)} an {label(t)} statt {label(u)}")
    return "; ".join(bits)
