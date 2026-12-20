"""Pin-Übersicht und Spannungsfenster: Versorgungsbereich (`power_topology.supply_ranges`)
und Signalart (`pins[].signal`) aus dem Factsheet."""
import mcu_pin_multiplexing_check as mux
import pin_range_check
from findings import OK


def _node(rd, pin, name):
    return {"refdes": rd, "pin": pin, "pin_name": name}


def test_versorgungsbereich():
    """Der Betriebsbereich einer Versorgung wird wie ein Pin-Fenster geprüft; die
    Spannung kommt aus der Spannungsebene des Netzes."""
    l1 = {"nets": [{"name": "+3V3", "nodes": [_node("U1", "8", "VDD")]},
                   {"name": "+12V", "nodes": [_node("U2", "8", "VDD")]}]}
    fs = {"power_topology": {"supply_ranges": [
        {"pins": ["VDD"], "min_v": 2.6, "max_v": 5.5, "criticality": "FIX"}]}}
    levels = {"+3V3": {"v_nom": 3.3, "origin": "Netzname"},
              "+12V": {"v_nom": 12.0, "origin": "Netzname"}}
    ok = pin_range_check.check(fs, l1, "U1", detections=[], levels=levels)
    bad = pin_range_check.check(fs, l1, "U2", detections=[], levels=levels)
    assert [f["level"] for f in ok] == [OK]
    assert [f["level"] for f in bad] == ["FEHLER"] and "ÜBER" in bad[0]["msg"]


def test_signalart_aus_pin_uebersicht():
    """analog + Eingang = analog_in, analog + Ausgang = analog_out; Versorgungs-Pins ohne
    Signalart fallen weg."""
    fs = {"pins": [{"name": "VSENSE", "pin_type": "I", "signal": "analog"},
                   {"name": "COMP", "pin_type": "O", "signal": "analog"},
                   {"name": "SCL", "pin_type": "I", "signal": "digital"},
                   {"name": "VIN", "pin_type": "PWR"}]}
    got = {r["pins"][0]: r["signal_class"] for r in mux.pin_signal_classes(fs)}
    assert got == {"VSENSE": "analog_in", "COMP": "analog_out", "SCL": "digital"}
