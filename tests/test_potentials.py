"""Potential-Tabelle (potentials.py): Masse/Versorgung, Symbol vor Name, Domänen, Bezug."""
import pytest

import potentials
import build_l2
import potential_check


def _net(name, *nodes, sheets=("B1",)):
    return {"name": name, "sheets": list(sheets),
            "nodes": [{"refdes": r, "pin": p} for r, p in nodes]}


# ------------------------------------------------------------------ Namenswissen
@pytest.mark.parametrize("name", ["GND", "AGND", "DGND", "PGND", "GND_MEAS", "gnd_iso", "VSS", "VSSA"])
def test_name_ground(name):
    assert potentials.name_suggests_ground(name)
    assert not potentials.name_suggests_supply(name)


@pytest.mark.parametrize("name", ["VDD", "AVDD", "VDD_MEAS", "VCCIO", "VEE", "3V3", "8V0", "+12V"])
def test_name_supply(name):
    assert potentials.name_suggests_supply(name)


@pytest.mark.parametrize("name", ["LINE_N", "U5_FB_0V8", "Vin", "SDA", "", None])
def test_name_weder_noch(name):
    """Nur am Namen: 'Vin' ist KEINE Versorgung (das sagt erst das Symbol), ein FB-Knoten
    mit Spannung im Namen auch nicht."""
    assert not potentials.name_is_rail(name)


@pytest.mark.parametrize("name, expect", [
    ("Vin", True), ("VBUS", True), ("Supply3.3V", True), ("U5_FB_0V8", True),
    ("3V3", True), ("SDA", False), ("LINE_N", False),
])
def test_may_be_supply_weit(name, expect):
    assert potentials.may_be_supply(name) is expect


# ------------------------------------------------------------------ Tabelle
def _table():
    nets = [_net("GND", ("C1", 2)), _net("AGND", ("C2", 2)), _net("Vin", ("C1", 1)),
            _net("3V3", ("C2", 1)), _net("SDA", ("R1", 1))]
    sheets = {"B1": {"signal_refs": [{"name": "GND", "kind": "gnd"},
                                     {"name": "VIN", "kind": "power"}]}}   # Groß/Klein egal
    return potentials.build(nets, sheets)


def test_build_symbol_vor_name():
    t = _table()["nets"]
    assert t["GND"]["role"] == "ground" and t["GND"]["symbol"]
    assert t["AGND"]["role"] == "ground" and not t["AGND"]["symbol"]   # nur Name
    assert t["Vin"]["role"] == "supply" and t["Vin"]["symbol"]          # nur Symbol
    assert t["3V3"]["role"] == "supply" and not t["3V3"]["symbol"]
    assert "SDA" not in t                                               # Signal


def test_abfragen_mit_aktiver_tabelle():
    potentials.activate(_table())
    assert potentials.is_ground("gnd")                  # Groß/Klein egal
    assert potentials.is_supply("VIN")
    assert potentials.is_rail("3V3")
    assert not potentials.is_rail("SDA")
    assert potentials.has_symbol("Vin") and not potentials.has_symbol("AGND")


def test_abfragen_ohne_tabelle_nach_namen():
    assert potentials.is_ground("GND_X")
    assert not potentials.is_supply("Vin")              # ohne Symbol kennt niemand 'Vin'


# ------------------------------------------------------------------ Bezugspotential
def _model_paar_am_stecker():
    return {"components": [{"refdes": "X1", "kind": "CONN"}, {"refdes": "R1", "kind": "R"}],
            "nets": [_net("LOOP_P", ("X1", 1), ("R1", 1)), _net("LOOP_N", ("X1", 2)),
                     _net("MID", ("R1", 2))]}


def test_bezug_diff_paar():
    m = _model_paar_am_stecker()
    assert potentials.derive_reference({"LOOP_P", "LOOP_N", "MID"}, m) == ("LOOP_N", "diff_paar")


def test_bezug_stecker():
    m = {"components": [{"refdes": "X1", "kind": "CONN"}, {"refdes": "R1", "kind": "R"},
                        {"refdes": "R2", "kind": "R"}],
         "nets": [_net("A", ("X1", 1), ("R1", 1), ("R2", 1)), _net("B", ("X1", 2), ("R1", 2))]}
    assert potentials.derive_reference({"A", "B"}, m) == ("A", "stecker")


def test_bezug_nicht_ableitbar():
    m = {"components": [{"refdes": "R1", "kind": "R"}], "nets": [_net("A", ("R1", 1))]}
    assert potentials.derive_reference({"A"}, m) == (None, None)


# ------------------------------------------------------------------ Domänen + Checker
def _model_zwei_domaenen():
    """Domäne 1: GND (Symbol) + AGND ohne Symbol. Domäne 2 hinter Übertrager T1, ganz
    ohne Masse: LOOP_P/LOOP_N am Stecker X1."""
    comps = [{"refdes": "R1", "kind": "R", "part": "10K"}, {"refdes": "C1", "kind": "C", "part": "100N"},
             {"refdes": "T1", "kind": "L", "part": "TRAFO_UEBERTRAGER"},
             {"refdes": "X1", "kind": "CONN", "part": "STECKER"},
             {"refdes": "R2", "kind": "R", "part": "1K"}, {"refdes": "C2", "kind": "C", "part": "1N"}]
    nets = [_net("GND", ("R1", 2), ("C1", 2), ("T1", 2)), _net("AGND", ("C1", 1), ("R1", 1)),
            _net("SIG", ("T1", 1)),
            _net("LOOP_P", ("T1", 3), ("X1", 1), ("R2", 1)), _net("LOOP_N", ("T1", 4), ("X1", 2), ("C2", 2)),
            _net("MID", ("R2", 2), ("C2", 1))]
    m = {"components": comps, "nets": nets, "blocks": []}
    m["potentials"] = potentials.activate(potentials.build(
        nets, {"B1": {"signal_refs": [{"name": "GND", "kind": "gnd"}]}}))
    return m


def test_domaenen_und_bezug():
    m = _model_zwei_domaenen()
    gd = build_l2.galvanic_domains(m)
    doms = {d["gnd"]: d for d in gd["domains"]}
    assert set(doms) == {"GND", "LOOP_N"}                # Masse mit Symbol benennt die Domäne
    assert doms["GND"]["ground"] and not doms["LOOP_N"]["ground"]
    assert doms["LOOP_N"]["reference_origin"] == "diff_paar"
    potentials.attach_domains(m["potentials"], gd, m)
    assert potentials.info("AGND", m)["domain"] == "GND"
    assert potentials.info("MID", m)["domain"] == "LOOP_N"   # auch Signale kennen ihre Domäne


def test_potential_check_masse_regeln():
    m = _model_zwei_domaenen()
    potentials.attach_domains(m["potentials"], build_l2.galvanic_domains(m), m)
    fs = potential_check.check(m)["findings"]
    assert {f["main_net"] for f in fs} == {"AGND", "LOOP_N"}
    assert all(f["level"] == "WARNUNG" for f in fs)


def test_potential_check_versorgung():
    """Quelle (Spannung im Namen) + zwei Blätter + kein Symbol -> WARNUNG; geschaltete
    Schiene (propagiert) und lokale Hilfsspannung -> nichts."""
    comps = [{"refdes": "U1", "kind": "IC"}, {"refdes": "U2", "kind": "IC"}, {"refdes": "C1", "kind": "C"}]
    nets = [_net("GND", ("U1", 1)),
            _net("Supply3.3V", ("U1", 2), ("U2", 2), sheets=("B1", "B2")),
            _net("SW_3V3", ("U2", 3), sheets=("B2", "B3")),
            _net("AUX_1V1", ("U1", 4), ("C1", 1))]
    m = {"components": comps, "nets": nets, "blocks": [],
         "potentials": potentials.build(nets, {"B1": {"signal_refs": [{"name": "GND", "kind": "gnd"}]}})}
    levels = {"Supply3.3V": {"v_nom": 3.3, "origin": "netzname"},
              "SW_3V3": {"v_nom": 3.3, "origin": "propagiert:Supply3.3V>Q1"},
              "AUX_1V1": {"v_nom": 1.1, "origin": "netzname"}}
    fs = potential_check.check(m, levels)["findings"]
    assert [f["main_net"] for f in fs] == ["Supply3.3V"]
