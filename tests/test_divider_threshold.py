"""divider_threshold: Teiler an einer Schaltschwelle (EN/UVLO) und seine Bindung über
analog_config (`kind: divider`) auf den Erkennungen von voltage_divider_check."""
import pytest

import analog_config_check as acc
import calcengine
import voltage_divider_check as vdc
import netlevels


def _vdc(sheets, *args, **kw):
    """Teiler-Check mit der Spannungsebene der Blätter (wie im Runner: ohne gerechnete
    Regler-Ausgänge)."""
    levels = {}
    for l1 in sheets.values():
        levels.update(netlevels.build(l1, tol=(args[0] or {}).get("v_tol_default")
                                      if args else None)[0])
    return vdc.check(sheets, *args, levels=levels, **kw)
from findings import OK

# TI-Beispiel (TPS54061, Abschnitt „Enable and Adjusting UVLO“): 7,5 V ein, 6,5 V aus
_TI = {"V_th,rise": 1.23, "V_th,fall": 1.18, "I_pu": 1.2e-6, "I_hys": 3.5e-6}


def test_schaltspannungen_und_vorschlag_wie_im_datenblatt():
    inst = calcengine.Instance("divider_threshold",
                               refs={"R_top": "R90", "R_bot": "R89", "IC": "N10"},
                               values={**_TI, "R_1": 196e3, "R_2": 36.5e3,
                                       "V_in,on,soll": 7.5, "V_in,off,soll": 6.5})
    res = inst.evaluate()
    assert inst.id == "divider_threshold@R90"
    assert res.value("V_in,on") == pytest.approx(1.23 * (1 + 196 / 36.5) - 1.2e-6 * 196e3)
    assert res.value("V_in,off") == pytest.approx(1.18 * (1 + 196 / 36.5) - 4.7e-6 * 196e3)
    assert res.verdict == OK
    r1, r2 = res.suggests
    assert r1.value == pytest.approx(195.9e3, rel=1e-3) and r1.snapped == pytest.approx(196e3)
    assert r2.value == pytest.approx(37.06e3, rel=1e-3)


def test_ohne_pin_stroeme_und_hysterese():
    """Komparator: I_pu = I_hys = 0, eine Schwelle -> V_in = V_th · (1 + R_1/R_2)."""
    inst = calcengine.Instance("divider_threshold", values={
        "V_th,rise": 1.2, "V_th,fall": 1.2, "I_pu": 0, "I_hys": 0, "R_1": 90e3, "R_2": 10e3})
    res = inst.evaluate()
    assert res.value("V_in,on") == pytest.approx(12) and res.value("ΔV_in") == pytest.approx(0)


def _l1(top="VIN_X"):
    comps = [{"refdes": "N10", "kind": "IC", "part": "BUCK"},
             {"refdes": "R90", "kind": "R", "value_si": 100e3},
             {"refdes": "R89", "kind": "R", "value_si": 100e3},
             {"refdes": "C1", "kind": "C", "value_si": 1e-6}]
    nets = [{"name": top, "nodes": [{"refdes": "R90", "pin": "1"}, {"refdes": "C1", "pin": "1"},
                                    {"refdes": "N10", "pin": "2", "pin_name": "VIN"}]},
            {"name": "EN_NODE", "nodes": [{"refdes": "R90", "pin": "2"},
                                          {"refdes": "R89", "pin": "1"},
                                          {"refdes": "N10", "pin": "3", "pin_name": "EN"}]},
            {"name": "GND", "nodes": [{"refdes": "R89", "pin": "2"}, {"refdes": "C1", "pin": "2"},
                                      {"refdes": "N10", "pin": "7", "pin_name": "GND"}]}]
    return {"components": comps, "nets": nets}


_FS = {"analog_config": [{"calc": "divider_threshold",
                          "component": {"kind": "divider", "pin": "EN"},
                          "given": {"V_th,rise": "1,23 V", "V_th,fall": "1,18 V",
                                    "I_pu": "1,2 µA", "I_hys": "3,5 µA"},
                          "sources": [{"cite": "X_datasheet", "at": {"page": 12}}]}]}


def test_bindung_ueber_analog_config():
    pins = acc.divider_pins(_FS, "N10")
    assert pins == {("N10", "EN")}
    l1 = _l1()
    d = _vdc({"S": l1}, threshold_pins=pins)          # Gate offen am Schwell-Pin
    assert not d["calcs"] and len(d["detections"]) == 1     # kein Abgriff, aber erkannt
    res = acc.check(_FS, l1, "N10", {}, d["detections"])
    (c,) = res["calcs"]
    assert c["id"] == "divider_threshold@R90"
    assert c["refs"] == {"R_top": ["R90"], "R_bot": ["R89"], "IC": ["N10"]}
    assert c["sources"]["V_th,rise"]["text"] == "N10 · Factsheet"
    det, soll = (f for f in res["findings"])
    assert det["level"] == "INFO" and "V_in,on = 2,34 V aus R90 = 100 kΩ, R89 = 100 kΩ" in det["msg"]
    assert soll["level"] == "WARNUNG" and "V_in,on,soll, V_in,off,soll" in soll["msg"] \
        and "V_in nicht" not in soll["msg"]
    saved = {"divider_threshold@R90": {"annahmen": {"V_in,on,soll": "2,3 V",
                                                    "V_in,off,soll": "1,9 V"}}}
    res = acc.check(_FS, l1, "N10", saved, d["detections"])
    assert [f["level"] for f in res["findings"]] == ["INFO", OK, OK]


def test_ohne_teiler_und_ohne_schwell_pin():
    res = acc.check(_FS, _l1(), "N10", {}, ())
    assert res["findings"][0]["tag"] == "divider_threshold@N10.MISSING"
    d = _vdc({"S": _l1()})                             # ohne Factsheet: Rausch-Gate
    assert not d["detections"]


def test_familie_modi_in_reihenfolge():
    """Navigator „Freie Rechner“: Spannungsteiler als Modi Abgriff, Schwelle, Rückkopplung."""
    import calcsheet
    fam = sorted((t for t in calcsheet.templates().values() if t.chapter == "Spannungsteiler"),
                 key=lambda t: t.rank)
    assert [(t.id, t.mode) for t in fam] == [("divider_tap", "Abgriff"),
                                             ("divider_threshold", "Schwelle"),
                                             ("fb_divider", "Rückkopplung am Regler")]
