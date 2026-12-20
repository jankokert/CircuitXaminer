"""Oszillator-Pins der Mux-Tabelle: Quarz erkannt, Ports ohne Taktbauteil als GPIO,
Netz nur mit dem Pin selbst = offen."""
import pinmux
import mcu_pin_multiplexing_check
from findings import OK


def _fam():
    ff = lambda port, sig: {"port": port, "signal": sig, "group": "OSC", "kind": "clock"}
    return pinmux._family_from_dict({
        "family": "T", "peripheral_kinds": {},
        "pins": {"PH0": {"functions": []}, "PH1": {"functions": []}},
        "fixed_functions": [ff("PH0", "OSC_IN"), ff("PH1", "OSC_OUT")]})


def _model(ph0, ph1):
    """ph0/ph1: Netzname und weitere Teilnehmer am Netz (RefDes, kind)."""
    nets, comps = [], [{"refdes": "D1", "kind": "IC"}]
    for port, nr, (net, others) in (("PH0", "5", ph0), ("PH1", "6", ph1)):
        if not net:
            continue
        nodes = [{"refdes": "D1", "pin": nr, "pin_name": port}]
        for rd, kind in others:
            nodes.append({"refdes": rd, "pin": "1", "pin_name": "1"})
            if not any(c["refdes"] == rd for c in comps):
                comps.append({"refdes": rd, "kind": kind})
        nets.append({"name": net, "nodes": nodes})
    comps[0]["pins"] = [{"pin": "5", "pin_name": "PH0"}, {"pin": "6", "pin_name": "PH1"}]
    return {"components": comps, "nets": nets, "potentials": {"nets": {}}}


def _takt(m):
    nodes = {n["name"]: len(n["nodes"]) for n in m["nets"]}
    fnd = mcu_pin_multiplexing_check.check(_fam(), m, "D1", net_nodes=nodes)
    return [f["level"] for f in fnd if f["tag"].endswith("TAKT")]


def test_quarz_an_beiden_pins():
    assert _takt(_model(("XI", [("Z1", "OSC")]), ("XO", [("Z1", "OSC")]))) == [OK]


def test_offenes_netz_und_gpio_ohne_warnung():
    # PH0 an einem Netz nur mit dem Pin selbst, PH1 als GPIO an einem Widerstand
    assert _takt(_model(("$1", []), ("SENS", [("R1", "R")]))) == ["INFO"]


def test_quarz_nur_an_einem_pin_warnt():
    assert _takt(_model(("$1", []), ("XO", [("Z1", "OSC")]))) == ["WARNUNG"]
