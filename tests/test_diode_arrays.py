"""Doppeldiode und ESD-Array: Erkennung an Rollen bzw. Pin-Namen, Symbol statt Kasten."""
import re

import potentials
import render_l1


def _c(pins, kind="SEMI", ref="D1"):
    return {"refdes": ref, "kind": kind, "value_display": "X",
            "pins": [{"pin": str(i + 1), "pin_name": n, "role": r, "grid": list(g)}
                     for i, (n, r, g) in enumerate(pins)]}


def _n_diodes(svg):
    """Anzahl Bibliotheks-Dioden (je ein Dreieck class=body)."""
    return len(re.findall(r'<polygon[^>]*class="body"', svg))


CC = [("A1", "anode", (0, 0)), ("A2", "anode", (0, 8)), ("CC", "cathode", (-4, 4))]
TVS4 = [("I/O1", None, (0, 0)), ("GND", None, (0, 4)), ("I/O2", None, (0, 8)),
        ("I/O3", None, (16, 8)), ("I/O4", None, (16, 0))]
SRV = [("I/O 1", None, (0, 0)), ("GND", None, (0, 6)), ("I/O 2", None, (0, 12)),
       ("I/O 3", None, (20, 12)), ("VBUS", None, (20, 6)), ("I/O 4", None, (20, 0))]


def test_doppeldiode_an_den_rollen():
    assert render_l1.is_dual_diode(_c(CC))
    assert render_l1.is_dual_diode(_c(CC, kind="IC", ref="U9"))      # RefDes U: trotzdem
    thy = [("A", "anode", (0, 0)), ("K", "cathode", (0, 8)), ("G", "gate", (-4, 4))]
    assert not render_l1.is_dual_diode(_c(thy))


def test_doppeldiode_zeichnet_zwei_dioden_und_knoten():
    svg = "".join(render_l1.component_svg(_c(CC), set()))
    assert svg.count("<circle") == 1                                      # ein Knotenpunkt
    assert _n_diodes(svg) == 2
    assert "<rect" not in svg and ">D1<" in svg


def test_esd_array_erkannt_und_ohne_versorgung():
    c = _c(TVS4, ref="TVS1")
    assert render_l1.is_esd_array(c)
    svg = "".join(render_l1.component_svg(c, set()))
    assert _n_diodes(svg) == 4                                            # je I/O eine TVS
    assert c["body_grid"][0] > 0 and c["body_grid"][2] < 16              # Kasten zwischen den Pins


def test_esd_array_mit_vbus_lenkdioden_und_z_diode():
    c = _c(SRV)
    assert render_l1.is_esd_array(c)
    svg = "".join(render_l1.component_svg(c, set()))
    assert _n_diodes(svg) == 4 * 2 + 1


def test_kein_array_ohne_masse_pin():
    assert not render_l1.is_esd_array(_c([(n.replace("GND", "X"), r, g) for n, r, g in TVS4]))


def test_versorgungs_pin_namen():
    assert potentials.pin_suggests_supply("VBUS")
    assert potentials.pin_suggests_supply("VCC")
    assert not potentials.pin_suggests_supply("GND")
    assert not potentials.pin_suggests_supply("I/O 1")
