"""zener_clamp: Rechenvorlage (Vorwiderstand + Z-Diode) und Erkennung im Netz."""
import pytest

import calcengine
import zener_clamp_check as zc
from findings import OK


def _inst(**values):
    base = {"R_V": 49.9, "V_Z": 3.0, "V_in,min": 3.3, "P_tot,R": 1.0}
    base.update(values)
    return calcengine.Instance("zener_clamp", refs={"R": "R1", "Z": "D1"}, values=base)


INTENT = {"I_L": 6e-3, "ΔV_pass": 0.3, "V_in,max": 8.0}


def test_auslegung_wie_im_hinweistext():
    """6 mA, 300 mV -> R_V = 50 Ω (E96 49,9 Ω); Leerlauf 8 V -> 3 V: 100 mA, 0,5 W < 1 W."""
    res = _inst().evaluate(INTENT)
    assert res.value("R_V,max") == pytest.approx(50.0)
    assert res.value("I_Z,max") == pytest.approx(5.0 / 49.9)
    assert res.value("P_R") == pytest.approx(25.0 / 49.9)
    assert res.value("V_L") == pytest.approx(3.3 - 6e-3 * 49.9)
    sug = res.suggests[0]
    assert sug.value == pytest.approx(50.0) and sug.snapped == pytest.approx(49.9)
    verdicts = {c.check.label: c.verdict for c in res.checks}
    assert verdicts["Prüfung der Verlustleistung des Vorwiderstands"] == OK
    assert verdicts["Prüfung der Verlustleistung der Z-Diode"] is None  # P_tot,Z ohne Wert


def test_ohne_design_intent_nicht_pruefbar():
    res = _inst().evaluate()
    assert res.value("I_Z,max") is None and res.value("ΔV_R") is None
    assert res.verdict is None


def test_ueberlast_des_vorwiderstands():
    res = _inst(**{"P_tot,R": 0.25}).evaluate(INTENT)
    c = next(c for c in res.checks if "Vorwiderstands" in c.check.label)
    assert c.verdict == "FEHLER"
    assert res.value("R_V,min") == pytest.approx(25.0 / 0.25)


def test_design_intent_wird_als_annahme_gespeichert():
    inst = _inst()
    block = inst.to_saved(INTENT)
    assert set(block) == {"annahmen"} and set(block["annahmen"]) == set(INTENT)
    _soll, ann, err = inst.parse_saved(block)
    assert not err and ann["V_in,max"] == pytest.approx(8.0)


# ---------------------------------------------------------------- Erkennung
def _model():
    """U1 (Regler) OUT -> R1 -> 3V3 mit D1 (Z-Diode) gegen GND; R2 Pull-up 3V3 -> SIG
    (Signal mit zwei Teilnehmern); D2 ESD-Diode auf SIG; R3 hinter D3 mit Anode an 3V3."""
    comps = {"U1": ("IC", None, "REG"), "R1": ("R", 49.9, "49R9"), "D1": ("SEMI", None, "ZD_3V90"),
             "R2": ("R", 10e3, "10K"), "U2": ("IC", None, "MCU"), "U3": ("IC", None, "X"),
             "D2": ("SEMI", None, "ESD_3V30")}
    nets = {"VIN": [("U1", "1", "IN")],
            "N1": [("U1", "2", "OUT"), ("R1", "1", "1")],
            "3V3": [("R1", "2", "2"), ("D1", "1", "K"), ("R2", "1", "1"), ("U2", "1", "VDD")],
            "SIG": [("R2", "2", "2"), ("U2", "2", "PA0"), ("U3", "1", "OUT"), ("D2", "1", "K")],
            "GND": [("D1", "2", "A"), ("D2", "2", "A"), ("U1", "3", "GND"), ("U2", "3", "VSS")]}
    return {"components": [{"refdes": r, "kind": k, "value_si": v, "part": p}
                           for r, (k, v, p) in comps.items()],
            "nets": [{"name": n, "nodes": [{"refdes": r, "pin": p, "pin_name": pn}
                                           for r, p, pn in nodes]} for n, nodes in nets.items()],
            "potentials": {"nets": {"GND": {"role": "ground"}, "3V3": {"role": "supply"},
                                    "VIN": {"role": "supply"}}}}


def test_erkennung_nur_der_vorwiderstand_zur_quelle():
    det = zc.detect(_model())
    assert det == [{"z": ["D1"], "r": "R1", "net": "3V3", "far": "N1", "src": "U1"}]


def test_pullup_an_einem_eingang_ist_kein_vorwiderstand():
    """R4 von 3V3 an den einzigen Teilnehmer MON (Eingang laut Factsheet): der Strom fließt
    von 3V3 in den Pin, nicht durch R4 zur Diode."""
    m = _model()
    m["components"].append({"refdes": "R4", "kind": "R", "value_si": 1e3, "part": "1K"})
    m["nets"][2]["nodes"].append({"refdes": "R4", "pin": "2", "pin_name": "2"})
    m["nets"].append({"name": "MON", "nodes": [{"refdes": "R4", "pin": "1", "pin_name": "1"},
                                                {"refdes": "U2", "pin": "4", "pin_name": "MON"}]})
    assert [d["r"] for d in zc.detect(m)] == ["R1", "R4"]          # ohne Pin-Typ: unbekannt
    types = {("U2", "MON"): "I"}
    assert [d["r"] for d in zc.detect(m, pin_type=lambda rd, pn: types.get((rd, pn)))] == ["R1"]


def test_diode_mit_anode_an_der_versorgung_ist_keine_klemme():
    m = _model()
    for n in m["nets"]:
        for nd in n["nodes"]:
            if nd["refdes"] == "D1":
                nd["pin_name"] = {"K": "A", "A": "K"}[nd["pin_name"]]
    assert zc.detect(m) == []


def test_check_bindet_rechnung_und_meldet_fehlenden_intent():
    res = zc.check(_model(), levels={"3V3": {"v_nom": 3.3}},
                   part_value=lambda rd, f: (1.0, None) if (rd, f) == ("R1", "power_rating")
                   else None)
    (calc,) = res["calcs"]
    assert calc["id"] == "zener_clamp@R1" and calc["values"]["V_Z"] == pytest.approx(3.9)
    assert calc["refs"] == {"R": ["R1"], "Z": ["D1"], "SRC": ["U1"]}
    tags = {f["tag"].split(".")[-1]: f["level"] for f in res["findings"]}
    assert tags["DETECT"] == "INFO" and tags["MISSING"] == "HINWEIS"
    assert calc["values"]["V_in,min"] == pytest.approx(3.3)
    assert "P_tot,R" not in calc["sources"]                      # Bauteilname: ohne Vermerk


def test_check_mit_annahmen_aus_der_projektdatei():
    saved = {"zener_clamp@R1": {"annahmen": {"I_L": "6 mA", "ΔV_pass": "300 mV", "V_in,max": "8 V"}}}
    res = zc.check(_model(), levels={"3V3": {"v_nom": 3.3}}, saved=saved,
                   part_value=lambda rd, f: (1.0, None) if (rd, f) == ("R1", "power_rating")
                   else None)
    tags = {f["tag"].split(".")[-1]: f["level"] for f in res["findings"]}
    assert "MISSING" not in tags
    assert tags["DROP"] == OK and tags["P_R"] == OK


def test_eingangsspannung_aus_dem_bereich_der_spannungsebene():
    """Kleinste/größte Eingangsspannung kommen aus dem Bereich (hier Nennwert ± 10 %)."""
    lv = {"3V3": {"v_nom": 3.3, "v_min": 2.97, "v_max": 3.63, "range": "toleranz", "tol": 0.1,
                  "origin": "netzname"}}
    (calc,) = zc.check(_model(), levels=lv)["calcs"]
    assert (calc["values"]["V_in,min"], calc["values"]["V_in,max"]) == (2.97, 3.63)
    assert calc["sources"]["V_in,max"] == ("3V3 · Spannungsebene (aus dem Netznamen, "
                                           "Nennwert + 10 % (power.v_tol_default))")
