"""analog_config_check: Passiv am Pin erkennen und die Rechenvorlage aus dem Factsheet binden
(Vorlage rt_freq_powerlaw: Schaltfrequenz über Timing-Widerstand)."""
import pytest

import analog_config_check as acc
import calcengine
from findings import OK

GIVEN = {"A": 71657e3, "b": 1.039, "f_0": 1e3, "f_SW,min": 50e3, "f_SW,max": 1100e3}
FS = {"analog_config": [{
    "calc": "rt_freq_powerlaw",
    "component": {"kind": "R", "pin": "RT", "to": "GND", "role": "R_T"},
    "given": {"A": "71657 kΩ", "b": 1.039, "f_0": "1 kHz", "f_SW,min": 50, "f_SW,max": 1100},
    "sources": [{"cite": "DB", "at": {"equation": 5, "page": 13}}]}]}


def _inst(r_t=121e3):
    return calcengine.Instance("rt_freq_powerlaw", refs={"IC": "N1", "R_T": "R1"},
                               values={**GIVEN, "R_T": r_t})


def test_vorlage_rechnet_wie_das_datenblatt():
    """R_T = 121 kΩ -> f_SW = (71657/121)^(1/1,039) kHz ≈ 466 kHz; für 500 kHz -> 113 kΩ."""
    res = _inst().evaluate({"f_SW,soll": 500e3})
    assert res.value("f_SW") == pytest.approx((71657 / 121) ** (1 / 1.039) * 1e3)
    assert [c.verdict for c in res.checks] == [OK, OK]
    sug = res.suggests[0]
    assert sug.value == pytest.approx(71657e3 * (1 / 500) ** 1.039)
    assert sug.snapped == pytest.approx(113e3)


def test_vorlage_ausserhalb_des_datenblatt_bereichs():
    res = _inst(r_t=10e3).evaluate()                       # ≈ 5,4 MHz
    assert res.checks[0].verdict == "FEHLER" and res.checks[1].passed is None


def _l1(rs=((121e3, "GND"),)):
    comps = [{"refdes": "N1", "kind": "IC"}]
    nets = [{"name": "RT_NET", "nodes": [{"refdes": "N1", "pin": "6", "pin_name": "RT"}]},
            {"name": "GND", "nodes": [{"refdes": "N1", "pin": "9", "pin_name": "GND"}]}]
    for i, (v, far) in enumerate(rs, 1):
        comps.append({"refdes": f"R{i}", "kind": "R", "value_si": v})
        nets[0]["nodes"].append({"refdes": f"R{i}", "pin": "1"})
        next(n for n in nets if n["name"] == far)["nodes"].append({"refdes": f"R{i}", "pin": "2"})
    return {"components": comps, "nets": nets}


def test_checker_bindet_rechnung_und_fordert_soll():
    res = acc.check(FS, _l1(), "N1")
    (c,) = res["calcs"]
    assert c["id"] == "rt_freq_powerlaw@N1" and c["refs"] == {"IC": ["N1"], "R_T": ["R1"]}
    assert c["sources"]["A"] == {"text": "N1 · Factsheet",
                                 "sources": [{"cite": "DB", "at": {"equation": 5, "page": 13}}]}
    levels = {f["tag"].split(".")[-1]: f["level"] for f in res["findings"]}
    assert levels == {"DETECT": "INFO", "SOLL": "WARNUNG", "CHECK0": OK}
    assert all(f["calc"] == "rt_freq_powerlaw@N1" for f in res["findings"])


def test_je_wert_genau_eine_fundstelle():
    """Eigene Fundstelle am Wert geht vor, leer = ohne; sonst die erste des Eintrags."""
    fs = {"analog_config": [{**FS["analog_config"][0],
          "given": {**FS["analog_config"][0]["given"],
                    "f_SW,min": {"value": "50 kHz", "sources": [{"cite": "DB", "at": {"page": 4}}]},
                    "f_SW,max": {"value": 1100, "sources": []}},
          "sources": [{"cite": "DB", "at": {"equation": 5}}, {"cite": "DB", "at": {"page": 9}}]}]}
    (c,) = acc.check(fs, _l1(), "N1")["calcs"]
    assert c["sources"]["A"]["sources"] == [{"cite": "DB", "at": {"equation": 5}}]
    assert c["sources"]["f_SW,min"]["sources"] == [{"cite": "DB", "at": {"page": 4}}]
    assert c["sources"]["f_SW,max"]["sources"] == []


def test_checker_wendet_soll_aus_der_projektdatei_an():
    saved = {"rt_freq_powerlaw@N1": {"annahmen": {"f_SW,soll": "300 kHz"},
                                     "rationale": "EMV"}}
    res = acc.check(FS, _l1(), "N1", saved)
    bad = [f for f in res["findings"] if f["level"] == "WARNUNG"]
    assert len(bad) == 1 and "gegen das Soll nicht bestanden" in bad[0]["msg"]
    assert "R_T ≈" in bad[0]["msg"]


def test_checker_ohne_bzw_mehrdeutiges_passiv():
    none = acc.check(FS, _l1(rs=()), "N1")
    assert [f["tag"] for f in none["findings"]] == ["rt_freq_powerlaw@N1.MISSING"]
    two = acc.check(FS, _l1(rs=((121e3, "GND"), (100e3, "GND"))), "N1")
    assert [f["tag"] for f in two["findings"]] == ["rt_freq_powerlaw@N1.AMBIGUOUS"]
    assert not none["calcs"] and not two["calcs"]


TP4054 = {"V_PROG": 1.0, "R_PROG,ref": 2e3, "I_OUT,ref": 0.5, "I_OUT,min": 0.0,
          "I_OUT,max": 0.5}
MIC2860 = {"V_PROG": 1.27, "R_PROG,ref": 9.53e3, "I_OUT,ref": 30.2e-3, "I_OUT,min": 10e-3,
           "I_OUT,max": 30.2e-3}


def test_vorlage_rprog_current_referenz_und_stromspiegel():
    """TP4054: k_I = 500 mA · 2 kΩ / 1 V = 1000; I_PROG = 1 V / 2 kΩ = 500 µA -> 500 mA;
    für 300 mA -> 3,33 kΩ (E96 3,32 kΩ)."""
    inst = calcengine.Instance("rprog_current", refs={"IC": "U1", "R_PROG": "R8"},
                               values={**TP4054, "R_PROG": 2e3})
    res = inst.evaluate({"I_OUT,soll": 0.3})
    assert res.value("k_I") == pytest.approx(1000)
    assert res.value("I_PROG") == pytest.approx(0.5e-3)
    assert res.value("I_OUT") == pytest.approx(0.5)
    assert [c.verdict for c in res.checks][0] == OK and res.checks[1].verdict == "WARNUNG"
    assert res.suggests[0].value == pytest.approx(1000 / 0.3)
    assert res.suggests[0].snapped == pytest.approx(3.32e3)
    assert calcengine.Instance("rprog_current", refs={}, values={
        **TP4054, "R_PROG": 1.4e3}).evaluate().checks[0].verdict == "FEHLER"


def test_vorlage_rprog_current_led_treiber():
    """MIC2860: Referenz 1,27 V, Bezugspunkt 9,53 kΩ -> 30,2 mA (k_I ≈ 226,6);
    Tab. 4-1 28,7 kΩ -> 10,0 mA, 61,9 kΩ -> 4,65 mA außerhalb des Bereichs."""
    def ev(r):
        return calcengine.Instance("rprog_current", refs={},
                                   values={**MIC2860, "R_PROG": r}).evaluate()
    assert ev(9.53e3).value("k_I") == pytest.approx(30.2e-3 * 9.53e3 / 1.27)
    assert ev(28.7e3).value("I_OUT") == pytest.approx(10.0e-3, rel=5e-3)
    low = ev(61.9e3)
    assert low.value("I_OUT") == pytest.approx(4.65e-3, rel=5e-3)
    assert low.checks[0].verdict == "FEHLER"


def test_erkannt_nennt_das_hauptergebnis_nicht_die_zwischengroesse():
    """rprog_current: k_I und I_PROG stehen vor I_OUT; die Meldung nennt I_OUT (`result`)."""
    fs = {"analog_config": [{"calc": "rprog_current",
                             "component": {"kind": "R", "pin": "RSET", "to": "GND",
                                           "role": "R_PROG"},
                             "given": {"V_PROG": "1.27 V", "R_PROG,ref": "9.53 kΩ",
                                       "I_OUT,ref": "30.2 mA"}}]}
    l1 = _l1(rs=((9.53e3, "GND"),))
    l1["nets"][0]["nodes"][0]["pin_name"] = "RSET"
    det = acc.check(fs, l1, "N1")["findings"][0]
    assert det["tag"].endswith(".DETECT") and "I_OUT = 30,2 mA aus R1" in det["msg"]


def test_vorlage_shunt_fullscale():
    """I_max = U_SH,FS / R_SH: 81,92 mV / 100 mΩ = 819,2 mA; P_SH = 67,1 mW."""
    inst = calcengine.Instance("shunt_fullscale", refs={"IC": "U17", "R_SH": "R26"},
                               values={"U_SH,FS": 81.92e-3, "R_SH": 0.1})
    res = inst.evaluate({"I_soll": 0.5})
    assert res.value("I_max") == pytest.approx(0.8192)
    assert res.value("P_SH") == pytest.approx(0.8192 ** 2 * 0.1)
    assert res.checks[0].verdict == OK
    assert inst.evaluate({"I_soll": 1.0}).checks[0].verdict == "WARNUNG"


def test_shunt_zwischen_zwei_pins_mit_alias():
    """Bauteil zwischen IN+ und IN− (Symbol: VIN+/VIN−), Gegenbein an einem IC-Pin."""
    fs = {"function_aliases": {"IN+": ["VIN+"], "IN-": ["VIN-"]},
          "analog_config": [{"calc": "shunt_fullscale",
                             "component": {"kind": "R", "pin": "IN+", "to": {"pin": "IN-"},
                                           "role": "R_SH"},
                             "given": {"U_SH,FS": "81.92 mV"}}]}
    l1 = {"components": [{"refdes": "U1", "kind": "IC", "pins": []},
                         {"refdes": "R26", "kind": "R", "value_si": 0.1, "pins": []},
                         {"refdes": "R9", "kind": "R", "value_si": 1e4, "pins": []}],
          "nets": [{"name": "VPRE", "nodes": [{"refdes": "U1", "pin": "10", "pin_name": "VIN+"},
                                              {"refdes": "R26", "pin": "2"},
                                              {"refdes": "R9", "pin": "1"}]},
                   {"name": "24V", "nodes": [{"refdes": "U1", "pin": "9", "pin_name": "VIN-"},
                                             {"refdes": "R26", "pin": "1"}]},
                   {"name": "GND", "nodes": [{"refdes": "R9", "pin": "2"}]}]}
    out = acc.check(fs, l1, "U1")
    assert out["calcs"] and "R26 = 100 mΩ" in out["findings"][0]["msg"]
