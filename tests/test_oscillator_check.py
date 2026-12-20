"""oscillator_check: Lastkapazität, Anschwingen, Resonator, aktiver Oszillator."""
import pytest

import oscillator_check as oc
from findings import OK

PF = 1e-12

LSE = {"id": "LSE", "label": "LSE", "in": "OSC32_IN", "out": "OSC32_OUT",
       "freq_min": 32768, "freq_max": 32768,
       "pin_capacitance": {"in": 5 * PF, "out": 5 * PF}, "series_resistor": "forbidden",
       "gm_crit_max": [{"stage": "Low", "value": 0.5e-6}, {"stage": "Medium Low", "value": 0.75e-6},
                       {"stage": "High", "value": 2.7e-6}],
       "bypass": {"input": "OSC32_IN", "freq_max": 1e6}, "supply": ["VDD"]}
HSE = {"id": "HSE", "label": "HSE", "in": "OSC_IN", "out": "OSC_OUT",
       "freq_min": 4e6, "freq_max": 50e6, "pin_capacitance": {"in": 5 * PF, "out": 5 * PF},
       "bypass": {"input": "OSC_IN", "freq_max": 50e6}, "supply": ["VDD"]}
XTAL = {"category": "crystal", "params": {"load_capacitance": 4.0, "esr": 60000.0}}


def _model(comps, nets, roles=None):
    """comps: {refdes: (kind, value_si)}; nets: {netz: [(refdes, pin, pin_name)]}."""
    return {"components": [{"refdes": r, "kind": k, "value_si": v} for r, (k, v) in comps.items()],
            "nets": [{"name": n, "nodes": [{"refdes": r, "pin": p, "pin_name": pn}
                                           for r, p, pn in nodes]} for n, nodes in nets.items()],
            "potentials": {"nets": {n: {"role": r} for n, r in (roles or {}).items()}}}


def _crystal(c_in=6.8 * PF, c_out=6.8 * PF, rext=False):
    comps = {"D1": ("IC", None), "Z5": ("OSC", 32768.0), "C1": ("C", c_in), "C2": ("C", c_out),
             "D2": ("IC", None)}
    out_node = [("D1", "B1", "PC15-OSC32_OUT")]
    nets = {"OSC32_IN": [("D1", "A1", "PC14-OSC32_IN"), ("Z5", "1", None), ("C1", "2", None)],
            "GND": [("C1", "1", None), ("C2", "1", None), ("D1", "G1", "VSS")],
            "VDD": [("D1", "V1", "VDD")]}
    if rext:
        comps["R1"] = ("R", 330.0)
        nets["OSC32_OUT"] = out_node + [("R1", "1", None)]
        nets["XO"] = [("R1", "2", None), ("Z5", "2", None), ("C2", "2", None)]
    else:
        nets["OSC32_OUT"] = out_node + [("Z5", "2", None), ("C2", "2", None)]
    return _model(comps, nets, {"GND": "ground", "VDD": "supply"})


def _run(model, specs=None, rows=None, levels=None, fs=()):
    return oc.check(model, {"D1": specs or [LSE]}, part_data=(rows or {}).get,
                    levels=levels, factsheet_ics=fs)["findings"]


def _tags(findings):
    return {f["tag"]: f for f in findings}


# ------------------------------------------------------------------ Physik
def test_gm_crit_matches_an2867_example():
    # AN2867 §3.4: 8 MHz, ESR 80 Ω, C0 7 pF, CL 10 pF -> 0,23 mA/V
    assert oc.gm_crit(80, 8e6, 7 * PF, 10 * PF) == pytest.approx(0.233e-3, rel=0.01)


# ------------------------------------------------------------------ Quarz
def test_too_much_load_warns_and_names_stage():
    f = _tags(_run(_crystal(), rows={"Z5": XTAL}))
    assert f["LSE.CL"]["level"] == "WARNUNG" and "zu langsam" in f["LSE.CL"]["msg"]
    assert "2,0 pF je Knoten" in f["LSE.CL"]["msg"]
    assert f["LSE.GM"]["level"] == "HINWEIS" and "Medium Low" in f["LSE.GM"]["msg"]
    assert "reichte Low" in f["LSE.GM"]["msg"]


def test_matching_load_confirmed_with_lowest_stage():
    f = _tags(_run(_crystal(2 * PF, 2 * PF), rows={"Z5": XTAL}))
    assert f["LSE.CL"]["level"] == OK and f["LSE.GM"]["level"] == OK
    assert "Low" in f["LSE.GM"]["msg"] and f["LSE.GM"]["instance"] == "D1"


def test_series_resistor_forbidden_on_lse():
    f = _tags(_run(_crystal(rext=True), rows={"Z5": XTAL}))
    assert f["LSE.REXT"]["level"] == "FEHLER" and f["LSE.REXT"]["main_ref"] == "R1"


def test_missing_part_data_is_a_hint():
    f = _tags(_run(_crystal()))
    assert f["LSE.NO_PART_DATA"]["level"] == "HINWEIS" and "LSE.CL" not in f


def test_esr_limit_variant():
    spec = dict(LSE, gm_crit_max=None, esr_max=[{"freq_max": 32768, "value": 50e3}])
    f = _tags(_run(_crystal(2 * PF, 2 * PF), specs=[spec], rows={"Z5": XTAL}))
    assert f["LSE.ESR"]["level"] == "WARNUNG"


# ------------------------------------------------------------------ Resonator
def _resonator(with_caps):
    comps = {"D1": ("IC", None), "Z3": ("OSC", 4e6)}
    nets = {"OSC_IN": [("D1", "A1", "PH0-OSC_IN"), ("Z3", "1", None)],
            "OSC_OUT": [("D1", "A2", "PH1-OSC_OUT"), ("Z3", "3", None)],
            "GND": [("Z3", "2", None)]}
    if with_caps:
        comps["C9"] = ("C", 15 * PF)
        nets["OSC_IN"].append(("C9", "2", None))
        nets["GND"].append(("C9", "1", None))
    return _model(comps, nets, {"GND": "ground"})


def test_resonator_with_builtin_caps():
    assert _tags(_run(_resonator(False), specs=[HSE]))["HSE.RES"]["level"] == OK
    assert _tags(_run(_resonator(True), specs=[HSE]))["HSE.RES_CAPS"]["level"] == "HINWEIS"


# ------------------------------------------------------------------ aktiver Oszillator
def _active(osc_supply="VDD", to_pin="OSC_IN"):
    comps = {"D1": ("IC", None), "Z4": ("OSC", 25e6)}
    pin_name = "PH0-OSC_IN" if to_pin == "OSC_IN" else "PH1-OSC_OUT"
    nets = {"CLK": [("D1", "H1", pin_name), ("Z4", "3", None)],
            "VDD": [("D1", "V1", "VDD")], "GND": [("Z4", "2", None)]}
    nets.setdefault(osc_supply, []).extend([("Z4", "4", None), ("Z4", "1", None)])
    return _model(comps, nets, {"GND": "ground", "VDD": "supply", "V1V8": "supply"})


def test_active_oscillator_same_supply_ok():
    assert _tags(_run(_active(), specs=[HSE]))["HSE.LEVEL"]["level"] == OK


def test_active_oscillator_level_mismatch():
    levels = {"VDD": {"v_nom": 3.3}, "V1V8": {"v_nom": 1.8}}
    f = _tags(_run(_active("V1V8"), specs=[HSE], levels=levels))
    assert f["HSE.LEVEL"]["level"] == "WARNUNG" and "1,80 V" in f["HSE.LEVEL"]["msg"]


def test_active_oscillator_on_wrong_pin():
    f = _tags(_run(_active(to_pin="OSC_OUT"), specs=[HSE]))
    assert f["HSE.BYPASS"]["level"] == "FEHLER"


def test_oscillator_without_spec_is_named():
    f = oc.check(_crystal(), {}, factsheet_ics=["D1"])["findings"]
    assert [x["tag"] for x in f] == ["NO_OSC_SPEC"] and "oscillators:" in f[0]["msg"]


def test_unequal_caps_go_into_calc_as_is():
    """Ungleiche Lastkondensatoren: die Rechnung bekommt beide Schaltplanwerte."""
    res = oc.check(_crystal(c_in=4.7 * PF, c_out=10 * PF), {"D1": [LSE]},
                   part_data={"Z5": XTAL}.get)
    calc = res["calcs"][0]
    assert calc["values"]["C_1"] == pytest.approx(4.7 * PF)
    assert calc["values"]["C_2"] == pytest.approx(10 * PF)
    assert calc["sources"]["C_1"] == "C1 · Schaltplan"
    assert calc["refs"] == {"Q": ["Z5"], "IC": ["D1"], "C_in": ["C1"], "C_out": ["C2"]}
    f = _tags(res["findings"])
    assert "C1 4,7 pF" in f["LSE.CL"]["msg"] and "C2 10,0 pF" in f["LSE.CL"]["msg"]



def test_calc_sources_are_structured():
    """Die Rechnung bekommt die Herkunft so, dass die App die Fundstelle findet:
    Pinkapazität mit Factsheet-Zitat, Quarzwerte mit MPN + Parameter."""
    spec = dict(LSE, pin_capacitance={"in": 5 * PF, "out": 5 * PF, "note": "C_IO",
                                      "sources": [{"cite": "X", "at": {"table": "59"}}]})
    part = dict(XTAL, mpn="ABS06-107-32.768KHZ-T", datasheet_url="https://x/ds.pdf")
    res = oc.check(_crystal(), {"D1": [spec]}, part_data={"Z5": part}.get)
    src = res["calcs"][0]["sources"]
    assert src["C_pin,in"]["sources"] == [{"cite": "X", "at": {"table": "59"}}]
    assert src["C_L"] == {"text": "Z5 · Bauteil-DB", "mpn": "ABS06-107-32.768KHZ-T",
                          "param": "load_capacitance", "url": "https://x/ds.pdf"}
    assert src["C_0"]["text"] == "angenommen"             # C0 fehlt in den Testdaten
    cl = _tags(res["findings"])["LSE.CL"]
    assert cl["sources"] == [{"cite": "X", "at": {"table": "59"}}]


def test_active_oscillator_behind_series_resistor():
    """Takt über einen Dämpfungswiderstand an den Takteingang (CR1 -> R36 -> CLKIN)."""
    m = _active()
    m["components"].append({"refdes": "R1", "kind": "R", "value_si": 10.0})
    clk = next(n for n in m["nets"] if n["name"] == "CLK")
    clk["nodes"] = [nd for nd in clk["nodes"] if nd["refdes"] != "Z4"] + [
        {"refdes": "R1", "pin": "1", "pin_name": None}]
    m["nets"].append({"name": "CLK_RAW", "nodes": [{"refdes": "R1", "pin": "2", "pin_name": None},
                                                   {"refdes": "Z4", "pin": "3", "pin_name": None}]})
    f = _tags(_run(m, specs=[HSE]))
    assert f["HSE.LEVEL"]["level"] == OK and "über R1" in f["HSE.LEVEL"]["msg"]
    assert "NO_OSC_SPEC" not in f
