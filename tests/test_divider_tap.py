"""divider_tap: Spannungsteiler mit Abgriff und seine Bindung im voltage_divider_check (Typ B)."""
import pytest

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


def test_abgriffspannung_und_vorschlag():
    """24 V · 10k/(100k + 10k) = 2,18 V; für 2,5 V: R_2 = 11,63 kΩ -> E96 11,5 kΩ."""
    inst = calcengine.Instance("divider_tap", refs={"R_top": ["R7", "R12"], "R_bot": "R2",
                                                    "IC": "U5"},
                               values={"V_in": 24, "R_1": 100e3, "R_2": 10e3,
                                       "V_mid,soll": 2.5})
    res = inst.evaluate()
    assert inst.id == "divider_tap@R7" and inst.spec.chapter == "Spannungsteiler"
    assert res.value("V_mid") == pytest.approx(24 * 10 / 110)
    assert res.value("I_q") == pytest.approx(24 / 110e3)
    assert res.verdict == "WARNUNG"                        # 2,18 V statt 2,5 V: > 10 %
    sug = res.suggests[0]
    assert sug.value == pytest.approx(100e3 * 2.5 / (24 - 2.5))
    assert sug.snapped == pytest.approx(11.5e3)


def _l1(top="+24V", mid="AIN_2V2", pin="AIN0", r1=100e3, r2=10e3):
    comps = [{"refdes": "U5", "kind": "IC", "part": "ADC"},
             {"refdes": "R1", "kind": "R", "value_si": r1},
             {"refdes": "R2", "kind": "R", "value_si": r2},
             {"refdes": "C1", "kind": "C", "value_si": 1e-6}]
    nets = [{"name": top, "nodes": [{"refdes": "R1", "pin": "1"}, {"refdes": "C1", "pin": "1"}]},
            {"name": mid, "nodes": [{"refdes": "R1", "pin": "2"}, {"refdes": "R2", "pin": "1"},
                                    {"refdes": "U5", "pin": "3", "pin_name": pin}]},
            {"name": "GND", "nodes": [{"refdes": "R2", "pin": "2"}, {"refdes": "C1", "pin": "2"},
                                      {"refdes": "U5", "pin": "1", "pin_name": "GND"}]}]
    return {"components": comps, "nets": nets}


def test_checker_bindet_messteiler():
    res = _vdc({"S": _l1()})
    (c,) = res["calcs"]
    assert c["id"] == "divider_tap@R1" and c["template"] == "divider_tap"
    assert c["refs"] == {"R_top": ["R1"], "R_bot": ["R2"], "IC": ["U5"]}
    assert c["sources"]["V_in"] == "+24V · Spannungsebene (aus dem Netznamen)"
    assert c["sources"]["V_mid,soll"] == "AIN_2V2 · Netzname" and c["verdict"] == OK
    div = [f for f in res["findings"] if f["tag"] == "DIV"]
    assert {f["level"] for f in div} == {"INFO", OK}
    assert all(f["calc"] == "divider_tap@R1" for f in div)


def test_checker_namens_gegenprobe_aus_der_rechnung():
    res = _vdc({"S": _l1(mid="AIN_3V0")})
    warn = [f for f in res["findings"] if f["level"] == "WARNUNG"]
    assert warn and "suggeriert 3 V" in warn[0]["msg"] and res["calcs"][0]["verdict"] == "WARNUNG"
    saved = {"divider_tap@R1": {"annahmen": {"V_mid,soll": "2,2 V"}}}
    res = _vdc({"S": _l1(mid="AIN_3V0")}, saved=saved)
    ok = [f for f in res["findings"] if f["level"] == OK]
    assert ok and "(Projektdatei)" in ok[0]["msg"]


def test_ohne_soll_und_mit_schwellbereich():
    """Abgriff ohne Spannung im Namen: Rechnung ohne Urteil; Schwellbereich: keine Rechnung."""
    res = _vdc({"S": _l1(mid="AIN_SNS")})
    assert res["calcs"][0]["verdict"] is None
    res = _vdc({"S": _l1(mid="EN_1V18_1V23")})
    assert not res["calcs"]
    res = _vdc({"S": _l1(top="VIN")})                 # Eingangsspannung unbekannt
    assert not res["calcs"]
