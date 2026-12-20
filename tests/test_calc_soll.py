"""
test_calc_soll.py - Soll aus Rechnungen: project.cix `calculations:` lesen/schreiben,
Prüfschritt calc_soll_check, Annahmen im Checker.
"""
import pytest

import calc_soll_check
import calcengine
import oscillator_check as oc
import project_yaml
from findings import OK

pF = 1e-12


def _inst():
    return calcengine.Instance(
        "xtal_load", refs={"Q": "Z5", "IC": "D1", "C_in": "C73", "C_out": "C81"},
        values={"C_L": 4 * pF, "C_pin,in": 5 * pF, "C_pin,out": 5 * pF,
                "C_1": 6.8 * pF, "C_2": 6.8 * pF})


def test_to_saved_trennt_soll_und_annahmen():
    inst = _inst()
    over = inst.set_input({}, "C_1", 2.2 * pF)                 # C_2 folgt (gekoppelt)
    over = inst.set_input(over, "C_stray", 2.5 * pF)
    over = inst.set_input(over, "ΔC_pass", 1 * pF)             # = Standard -> nicht gespeichert
    block = inst.to_saved(over)
    assert block == {"soll": {"C_1": "2,2 pF", "C_2": "2,2 pF"},
                     "annahmen": {"C_stray": "2,5 pF"}}
    soll, ann, err = inst.parse_saved(block)
    assert soll == {"C_1": pytest.approx(2.2 * pF), "C_2": pytest.approx(2.2 * pF)}
    assert ann == {"C_stray": pytest.approx(2.5 * pF)} and err == []


def test_parse_saved_meldet_unbekanntes():
    _s, _a, err = _inst().parse_saved({"soll": {"C_9": "1 pF", "C_1": "x"}})
    assert len(err) == 2 and "C_9" in err[0] and "nicht lesbar" in err[1]


def test_soll_check_abweichung_bestaetigung_verwaist():
    inst = _inst()
    calcs = [inst.to_dict()]
    saved = {"xtal_load@Z5": {"soll": {"C_1": "2,2 pF", "C_2": "6,8 pF"}},
             "xtal_load@Z9": {"soll": {"C_1": "1 pF"}}}
    out = {f["tag"]: f for f in calc_soll_check.check(calcs, saved)}
    f = out["xtal_load@Z5.C_1"]
    assert f["level"] == "HINWEIS" and f["main_ref"] == "C73" and f["calc"] == "xtal_load@Z5"
    assert "Soll 2,2 pF, Schaltplan 6,8 pF" in f["msg"]
    assert out["xtal_load@Z5.C_2"]["level"] == OK                # CAD entspricht dem Soll
    assert out["xtal_load@Z9.STALE"]["level"] == "HINWEIS"


def test_annahme_gilt_im_checker():
    """C_stray aus der Projektdatei ersetzt die Rechnung aus den Pinwerten."""
    from test_oscillator_check import LSE, XTAL, _crystal, _tags
    saved = {"xtal_load@Z5": {"annahmen": {"C_stray": "1 pF"}}}
    res = oc.check(_crystal(), {"D1": [LSE]}, part_data={"Z5": XTAL}.get, saved=saved)
    cl = _tags(res["findings"])["LSE.CL"]
    assert "C_stray vorgegeben in der Projektdatei" in cl["msg"]
    assert "4,4 pF" in cl["msg"]                                 # 6,8/2 + 1,0


def test_remove_block_behaelt_kommentare(tmp_path):
    p = tmp_path / "project.cix"
    p.write_text("# Kopf\nproject: X\ncalculations:\n  a@Z1:\n    soll:\n      C_1: 1 pF\n"
                 "# Ende\n", encoding="utf-8")
    project_yaml.set_block(str(p), ["calculations", "b@Z2"], {"soll": {"C_1": "2 pF"}})
    assert project_yaml.read(str(p))["calculations"]["b@Z2"] == {"soll": {"C_1": "2 pF"}}
    assert project_yaml.remove_block(str(p), ["calculations", "a@Z1"])
    assert project_yaml.remove_block(str(p), ["calculations", "b@Z2"])
    txt = p.read_text(encoding="utf-8")
    assert "calculations" not in txt and "# Ende" in txt and "# Kopf" in txt


def test_vermerk_nennt_soll():
    import calchtml
    inst = _inst()
    saved = {"C_1": 2.2 * pF, "C_2": 2.2 * pF}
    res = inst.evaluate({"C_1": 2.2 * pF, "C_2": 2.2 * pF})
    st = calchtml.state(inst, res, saved=saved)
    assert st["q"]["C_1"]["saved"] and st["q"]["C_1"]["was"] == "Soll (Projektdatei) · Schaltplan: 6,8 pF"
    assert not st["dirty"] and st["has_saved"]
    res = inst.evaluate({"C_1": 3.3 * pF, "C_2": 3.3 * pF})
    st = calchtml.state(inst, res, saved=saved)
    assert st["q"]["C_1"]["was"] == "geändert (Soll: 2,2 pF)" and st["dirty"]
    res = inst.evaluate({})                                     # Schaltplanwert, Soll gespeichert
    st = calchtml.state(inst, res, saved=saved)
    assert st["q"]["C_1"]["changed"] and st["dirty"]
