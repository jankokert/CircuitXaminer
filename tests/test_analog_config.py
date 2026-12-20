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
    assert c["sources"]["A"] == "N1 · Factsheet (DB Gl. 5, S. 13)"
    levels = {f["tag"].split(".")[-1]: f["level"] for f in res["findings"]}
    assert levels == {"DETECT": "INFO", "SOLL": "WARNUNG", "CHECK0": OK}
    assert all(f["calc"] == "rt_freq_powerlaw@N1" for f in res["findings"])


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
