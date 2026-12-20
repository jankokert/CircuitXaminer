"""fb_divider: Rechenvorlage Rückkopplungsteiler und ihre Bindung im voltage_divider_check."""
import pytest

import calcengine
import calchtml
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


def _inst(**values):
    base = {"V_FB": 0.6, "R_1": 180e3, "R_2": 40.2e3, "V_out,soll": 3.3}
    base.update(values)
    return calcengine.Instance("fb_divider", refs={"IC": "U1", "R_top": "R1", "R_bot": "R2"},
                               values=base)


def _verdicts(res):
    return [c.verdict for c in res.checks]


def test_kennung_am_oberen_widerstand():
    """Familie Spannungsteiler: Hauptrolle R_top, bei einer Kette das erste Glied."""
    inst = calcengine.Instance("fb_divider", refs={"IC": "U1", "R_top": ["R3", "R10"],
                                                   "R_bot": "R2"})
    assert inst.id == "fb_divider@R3" and inst.spec.chapter == "Spannungsteiler"


def test_ausgangsspannung_und_vorschlag():
    """0,6 V · (1 + 180k/40,2k) = 3,287 V; für 3,3 V: R_1 = 180,9 kΩ -> E96 182 kΩ."""
    inst = _inst()
    res = inst.evaluate()
    assert inst.id == "fb_divider@R1"
    assert res.value("V_out") == pytest.approx(0.6 * (1 + 180 / 40.2))
    assert _verdicts(res) == [OK, OK] and res.verdict == OK
    sug = res.suggests[0]
    assert sug.value == pytest.approx(40.2e3 * (3.3 / 0.6 - 1))
    assert sug.snapped == pytest.approx(182e3)


def test_abweichung_warnung_und_fehler():
    """±10 %: 3,8 V weicht 15 % ab (WARNUNG), 4,3 V 30 % (FEHLER, doppelte Toleranz)."""
    warn = _inst(R_1=40.2e3 * (3.8 / 0.6 - 1)).evaluate()
    assert _verdicts(warn) == ["WARNUNG", OK]
    fail = _inst(R_1=40.2e3 * (4.3 / 0.6 - 1)).evaluate()
    assert fail.verdict == "FEHLER"


def test_ohne_soll_nicht_pruefbar_und_annahme_speicherbar():
    inst = _inst(**{"V_out,soll": None})
    res = inst.evaluate()
    assert res.value("V_out") is not None and res.verdict is None
    over = inst.set_input({}, "V_out,soll", 3.3)
    assert inst.to_saved(over) == {"annahmen": {"V_out,soll": "3,3 V"}}
    assert inst.evaluate(over).verdict == OK


def test_seite_baut():
    inst = _inst()
    assert "V_out" in calchtml.page(inst, inst.evaluate())


# ------------------------------------------------------------------ Bindung im Checker
def _l1(r1=180e3, r2=40.2e3, out="+3V3"):
    comps = [{"refdes": "U1", "kind": "IC", "part": "REG_ADJ"},
             {"refdes": "R1", "kind": "R", "value_si": r1},
             {"refdes": "R2", "kind": "R", "value_si": r2},
             {"refdes": "C1", "kind": "C", "value_si": 10e-6}]
    nets = [{"name": out, "nodes": [{"refdes": "R1", "pin": "1"}, {"refdes": "C1", "pin": "1"},
                                    {"refdes": "U1", "pin": "2", "pin_name": "SW"}]},
            {"name": "FB", "nodes": [{"refdes": "R1", "pin": "2"}, {"refdes": "R2", "pin": "1"},
                                     {"refdes": "U1", "pin": "5", "pin_name": "FB"}]},
            {"name": "GND", "nodes": [{"refdes": "R2", "pin": "2"}, {"refdes": "C1", "pin": "2"},
                                      {"refdes": "U1", "pin": "1", "pin_name": "GND"}]}]
    return {"components": comps, "nets": nets}


def _db(_part):
    return {"category": "dcdc_converter", "fb_ref_voltage": 0.6}


def test_checker_bindet_rechnung():
    res = _vdc({"S": _l1()}, None, _db)
    (c,) = res["calcs"]
    assert c["id"] == "fb_divider@R1" and c["verdict"] == OK
    assert c["refs"] == {"IC": ["U1"], "R_top": ["R1"], "R_bot": ["R2"]}
    res_c = calcengine.Instance.from_dict(c).evaluate()                   # Belastung
    assert res_c.value("I_q") == pytest.approx(res_c.value("V_out") / 220.2e3)
    assert c["sources"]["V_out,soll"] == "+3V3 · Spannungsebene (aus dem Netznamen)"
    fb = [f for f in res["findings"] if f["tag"] == "FB"]
    assert {f["level"] for f in fb} == {"INFO", OK}
    assert all(f["calc"] == "fb_divider@R1" for f in fb)


def test_checker_wendet_annahmen_der_projektdatei_an():
    """Ausgangsnetz ohne Spannung im Namen: erst nur ERKANNT, mit gespeichertem Soll geprüft."""
    l1 = _l1(out="VOUT")
    res = _vdc({"S": l1}, None, _db)
    assert res["calcs"][0]["verdict"] is None
    assert not any(f["level"] == OK for f in res["findings"])
    saved = {"fb_divider@R1": {"annahmen": {"V_out,soll": "5 V"}}}
    res = _vdc({"S": l1}, None, _db, saved=saved)
    bad = [f for f in res["findings"] if f["level"] == "FEHLER"]
    assert bad and "Soll 5 V (Projektdatei)" in bad[0]["msg"]


def test_checker_toleranz_aus_der_projektdatei():
    res = _vdc({"S": _l1(r1=40.2e3 * (3.8 / 0.6 - 1))}, {"v_tol_default": 0.2}, _db)
    c = res["calcs"][0]
    assert c["values"]["δV_pass"] == pytest.approx(0.2) and c["verdict"] == OK


# ------------------------------------------------------------------ angelegte Rechnung
import calc_soll_check                                         # noqa: E402

_COMPS = {"U1": {"refdes": "U1", "kind": "IC"}, "R1": {"refdes": "R1", "value_si": 180e3},
          "R2": {"refdes": "R2", "value_si": 40.2e3}}
_BLOCK = {"refs": {"IC": ["U1"], "R_top": ["R1"], "R_bot": ["R2"]},
          "annahmen": {"V_FB": "0,6 V", "V_out,soll": "3,3 V"}}


def test_angelegte_rechnung_wird_nachgebaut():
    """Bauteilwerte aus dem Schaltplan, V_FB (given) aus den Annahmen — frei eingebbar."""
    calcs, findings = calc_soll_check.bind_saved({"fb_divider@R1": _BLOCK}, _COMPS)
    (c,) = calcs
    assert c["manual"] and c["verdict"] == OK and c["values"]["R_1"] == 180e3
    assert {f["level"] for f in findings} == {OK}
    inst = calcengine.Instance.from_dict(c)
    assert inst.editable(inst.spec.sheet.quantities["V_FB"])


def test_angelegte_rechnung_fehlendes_bauteil_und_doppelt():
    block = {**_BLOCK, "refs": {**_BLOCK["refs"], "R_bot": ["R9"]}}
    calcs, findings = calc_soll_check.bind_saved({"fb_divider@R1": block}, _COMPS)
    assert calcs[0]["verdict"] is None
    assert any(f["tag"] == "fb_divider@R1.BIND" and "R9" in f["msg"] for f in findings)
    calcs, findings = calc_soll_check.bind_saved({"fb_divider@R1": _BLOCK}, _COMPS,
                                                 detected={"fb_divider@R1"})
    assert not calcs and findings[0]["tag"] == "fb_divider@R1.DOUBLE"


def test_nur_bloecke_mit_refs_und_passender_kennung():
    calcs, findings = calc_soll_check.bind_saved(
        {"fb_divider@R1": {"annahmen": {"V_out,soll": "5 V"}},              # erkannt, kein refs
         "fb_divider@U1": _BLOCK}, _COMPS)                                  # Hauptrolle ist R1
    assert not calcs and findings[0]["tag"] == "fb_divider@U1.BIND"


def test_blattnetz_mit_globalem_namen():
    """Lokales Blattnetz ('$5' im hierarchischen Blatt) heißt im globalen Modell '+3V3':
    Soll und Meldung kommen über den globalen Namen."""
    l1 = _l1(out="$5")
    glob = _l1(out="+3V3")
    pins = {(nd["refdes"], nd["pin"]): (n["name"], nd.get("pin_name"))
            for n in glob["nets"] for nd in n["nodes"]}
    levels = netlevels.build(glob)[0]
    res = vdc.check({"S": l1}, None, _db, levels=levels, pins=pins)
    (c,) = res["calcs"]
    assert c["verdict"] == OK
    assert c["sources"]["V_out,soll"] == "+3V3 · Spannungsebene (aus dem Netznamen)"
    assert any("'+3V3'" in str(f) for f in res["findings"] if f["level"] == OK)
