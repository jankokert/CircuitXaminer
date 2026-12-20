"""Grobe Gruppe eines Schaltplan-Bauteils ohne DB-Treffer (app/partmap.py)."""
import partmap


def _osc(*pin_names):
    return {"kind": "OSC", "part": "X", "pins": [{"pin_name": n} for n in pin_names]}


def test_taktgeber_nach_pin_namen():
    assert partmap.guess_category(_osc("TRI-S", "GND", "OUT", "VDD")) == "oscillator"
    assert partmap.guess_category(_osc("IN", "GND", "OUT")) == "resonator"
    assert partmap.guess_category(_osc("", "")) == "crystal"
    assert partmap.guess_category(_osc("X1", "GND", "X2", "GND")) == "crystal"   # Gehäuse-Masse
