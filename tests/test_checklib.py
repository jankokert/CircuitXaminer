"""Gemeinsame Prüf-Primitiven (checklib.py): Modus-Gatter, Wertvergleich, Propagation,
Netz-Index, Leitfähigkeit."""
import pytest

from checklib import (mode_matches, val_match, propagate, resolve_rail, nets_by_ref, refs_by_net,
                      pin_index, pins_named, UnionFind, fmt_ohm, level_preserving,
                      FAULT_CONDUCTORS, DC_CONDUCTORS)


# ------------------------------------------------------------------ Modus-Gatter
def test_mode_when():
    assert mode_matches({"PHY": "RMII"}, {"PHY": "rmii"})              # Groß/Klein egal
    assert mode_matches({"PHY": ["MII", "RMII"]}, {"PHY": "RMII"})
    assert not mode_matches({"PHY": "MII"}, {"PHY": "RMII"})
    assert not mode_matches({"PHY": "MII"}, {})                        # nicht erklärt: schweigen


def test_mode_unless():
    assert not mode_matches(None, {"ANALOG_SUPPLY": "NONE"}, unless={"ANALOG_SUPPLY": "NONE"})
    assert mode_matches(None, {}, unless={"ANALOG_SUPPLY": "NONE"})    # nicht erklärt: Regel aktiv


# ------------------------------------------------------------------ Wertvergleich
def test_val_match_default_faktor():
    spec = {"value_si": 100e-9}                                        # Default ±Faktor 1,3
    assert val_match(100e-9, spec) and val_match(120e-9, spec)
    assert not val_match(200e-9, spec)
    assert not val_match(None, spec)


def test_val_match_tol_und_grenzen():
    assert val_match(1.05e-6, {"value_si": 1e-6, "tol": 1.1})
    assert not val_match(1.2e-6, {"value_si": 1e-6, "tol": 1.1})
    asym = {"value_si": 10e3, "tol": {"down": 1.0, "up": 2.0}}         # nur nach oben Luft
    assert val_match(19e3, asym) and not val_match(9e3, asym)
    hart = {"value_si": 10e3, "tol": 2.0, "value_si_max": 12e3}        # absolute Grenze klemmt
    assert not val_match(15e3, hart)


# ------------------------------------------------------------------ Propagation
def test_propagate_maximum_mit_sperre():
    """Worst Case (Maximum) über eine Kette A–B–C; das Bauteil 'D' zwischen C und E sperrt."""
    adj = {"A": [("B", "R1")], "B": [("A", "R1"), ("C", "R2")],
           "C": [("B", "R2"), ("E", "D")], "E": [("C", "D")]}
    V = propagate(adj, adj, seed=lambda n: 24.0 if n == "A" else 0.0,
                  better=lambda new, old: new > old,
                  transfer=lambda v, e, a, b: None if e == "D" else v)
    assert V == {"A": 24.0, "B": 24.0, "C": 24.0, "E": 0.0}


def test_propagate_deckel_am_knoten():
    adj = {"A": [("B", "R1")], "B": [("A", "R1")]}
    V = propagate(adj, adj, seed=lambda n: 24.0 if n == "A" else 0.0,
                  better=lambda new, old: new > old,
                  limit=lambda n, v: min(v, 6.2) if n == "B" else v)       # Z-Diode an B
    assert V["B"] == pytest.approx(6.2)


def test_resolve_rail_gnd_aliase():
    func_nets = {"VSS": {"GND"}, "VSSA": {"GNDA"}, "VDD": {"3V3"}}
    assert resolve_rail("GND", func_nets) == {"GND", "GNDA"}
    assert resolve_rail("VDD", func_nets) == {"3V3"}
    assert resolve_rail("VBAT", func_nets) == set()                    # fehlt: keine Fehlalarme



# ------------------------------------------------------------------ Netz-Index
MODEL = {"nets": [
    {"name": "RTN", "nodes": [{"refdes": "N1", "pin": "5", "pin_name": "RTN"},
                              {"refdes": "R1", "pin": "1", "pin_name": "1"}]},
    {"name": "RTN2", "nodes": [{"refdes": "N1", "pin": "6", "pin_name": "RTN_1"}]},
    {"name": "", "nodes": [{"refdes": "N1", "pin": "7", "pin_name": "NC"}]},   # unbenannt: zählt nicht
    {"name": "GND", "nodes": [{"refdes": None, "pin": "1"},                    # ohne RefDes: zählt nicht
                              {"refdes": "R1", "pin": "2", "pin_name": "2"}]}]}


def test_netz_index():
    assert nets_by_ref(MODEL) == {"N1": {"RTN", "RTN2"}, "R1": {"RTN", "GND"}}
    assert refs_by_net(MODEL)["RTN"] == {"N1", "R1"}
    assert pin_index(MODEL)[("N1", "6")] == ("RTN2", "RTN_1")


def test_pins_named_mehrfach_pins():
    """Pulsonix nummeriert mehrfach vergebene Pin-Namen durch (RTN, RTN_1)."""
    assert pins_named(MODEL, "N1", "rtn") == [("RTN", "5")]
    assert pins_named(MODEL, "N1", ["RTN"], numbered=True) == [("RTN", "5"), ("RTN2", "6")]


def test_union_find():
    uf = UnionFind()
    uf.union("A", "B"); uf.union("C", "D"); uf.union("B", "D")
    assert uf.find("A") == uf.find("C") and uf.find("E") != uf.find("A")


@pytest.mark.parametrize("v, txt", [(5360, "5k36"), (187000, "187k"), (63454.5, "63k45"),
                                    (47, "47R"), (1.5e6, "1M5"), (None, "?")])
def test_fmt_ohm(v, txt):
    assert fmt_ohm(v) == txt


# ------------------------------------------------------------------ Leitfähigkeit
def test_leitfaehigkeit_blickwinkel():
    """Quarz und Kondensator: im Fehlerfall Kurzschluss, im Normalbetrieb DC-Sperre."""
    assert {"OSC", "C", "IC"} <= FAULT_CONDUCTORS
    assert not {"OSC", "C", "IC"} & DC_CONDUCTORS
    assert "CONN" not in FAULT_CONDUCTORS                 # Stecker: kein interner Durchgang


@pytest.mark.parametrize("comp, n_pins, why", [
    ({"kind": "L"}, 2, "drossel"), ({"kind": "L"}, 4, None),          # CMC/Übertrager: nein
    ({"kind": "R", "value_si": 0}, 2, "0R"), ({"kind": "R", "value_si": 10}, 2, None),
    ({"kind": "FUSE"}, 2, "sicherung"), ({"kind": "R", "value_si": 0, "dnp": True}, 2, None),
])
def test_niveauerhaltend(comp, n_pins, why):
    assert level_preserving(comp, "1", "2", None, n_pins) == why
