"""Transistor-Symbole: ein Grundsymbol unabhängig von der Pin-Lage der Bibliothek."""
import re

import conventions
import render_l1


def _fet(pins, sub="nmos"):
    return {"refdes": "Q1", "kind": "SEMI", "device_subtype": sub,
            "pins": [{"pin": str(i + 1), "pin_name": n, "role": r, "grid": list(g)}
                     for i, (n, r, g) in enumerate(pins)]}


def _gate_bar(svg):
    """Endpunkte des Gate-Balkens (erste Linie mit Strichstärke 0.4)."""
    m = re.search(r'<line x1="([-\d.]+)" y1="([-\d.]+)" x2="([-\d.]+)" y2="([-\d.]+)" '
                  r'stroke="[^"]+" stroke-width="0.4"', svg)
    return [float(v) for v in m.groups()]


def test_gate_versetzt_bleibt_rechtwinklig():
    # Gate auf Höhe der Source statt mittig: früher kippte das ganze Symbol
    svg = "".join(render_l1.fet_symbol(_fet([("G", "gate", (8, 4)), ("S", "source", (0, 4)),
                                             ("D", "drain", (0, 0))]), "nmos"))
    x1, y1, x2, y2 = _gate_bar(svg)
    assert x1 == x2                                     # Balken parallel zur D-S-Achse
    assert "<polyline" in svg


def test_koerper_gleich_gross_bei_jedem_gate_abstand():
    bars = []
    for gx in (4, 6, 10):
        svg = "".join(render_l1.fet_symbol(_fet([("D", "drain", (0, 0)), ("G", "gate", (gx, 4)),
                                                 ("S", "source", (0, 8))]), "nmos"))
        x1, y1, x2, y2 = _gate_bar(svg)
        bars.append((x1, abs(y2 - y1)))
    assert len(set(bars)) == 1                          # Lage und Länge des Balkens fest


def test_mehrere_source_pins_ein_symbol():
    pins = ([("S", "source", (0, y)) for y in (0, 2, 4)] + [("G", "gate", (0, 6))]
            + [("D", "drain", (10, y)) for y in (-2, 0, 2, 4, 6)])
    svg = "".join(render_l1.fet_symbol(_fet(pins), "nmos"))
    assert "<rect" not in svg                           # kein Kasten


def test_pin_rollen_aus_der_nummer():
    conv = conventions.Conventions({"pin_number_roles": [
        {"part_regex": "^Lib:P-MOS", "roles": {"1": "gate", "2": "source", "3": "drain"}}]})
    pins = [{"pin": "1", "pin_name": "", "role": None}, {"pin": "2", "pin_name": "", "role": None},
            {"pin": "3", "pin_name": "D", "role": "drain"}]
    conv.fill_pin_roles("Lib:P-MOS+DIOD", pins)
    assert [q["role"] for q in pins] == ["gate", "source", "drain"]
    other = [{"pin": "1", "role": None}]
    assert conv.fill_pin_roles("Lib:R", other)[0]["role"] is None
