"""Abfrage-Werkzeug (app/query.py) auf einem kleinen künstlichen Modell + echter Mux-Tabelle."""
from argparse import Namespace

import query


def _model():
    sheets = {"B4:Page1": {"components": [
        {"refdes": "X1.1", "refdes_base": "X1", "kind": "CONN", "part": "STECKER_4", "pins": [{"pin": "1", "pin_name": "1"}]},
        {"refdes": "X1.3", "refdes_base": "X1", "kind": "CONN", "part": "STECKER_4", "pins": [{"pin": "3", "pin_name": "1"}]},
        {"refdes": "X1.2", "refdes_base": "X1", "kind": "CONN", "part": "STECKER_4", "pins": []},
        {"refdes": "R10", "refdes_base": "R10", "kind": "R", "part": "10K", "pins": [{"pin": "1"}, {"pin": "2"}]},
        {"refdes": "R2", "refdes_base": "R2", "kind": "R", "part": "10K", "pins": [{"pin": "1"}, {"pin": "2"}]},
    ]}}
    model = {"nets": [
        {"name": "SIG_A", "sheets": ["B4:Page1"], "is_cross_sheet": False, "n_nodes": 2,
         "nodes": [{"refdes": "X1.1", "pin": "1", "sheet": "B4:Page1"},
                   {"refdes": "R10", "pin": "1", "sheet": "B4:Page1"}]},
        {"name": "SIG_B", "sheets": ["B4:Page1", "B5:Page1"], "is_cross_sheet": True, "n_nodes": 2,
         "nodes": [{"refdes": "X1.3", "pin": "3", "sheet": "B4:Page1"},
                   {"refdes": "R2", "pin": "2", "sheet": "B5:Page1"}]},
    ]}
    return model, sheets


def test_pin_key_natuerlich():
    assert sorted(["10", "2", "A10", "A2", "1"], key=query.pin_key) == ["1", "2", "10", "A2", "A10"]


def test_pins_fasst_gatter_zusammen():
    model, sheets = _model()
    rows = query.cmd_pins(model, sheets, Namespace(refdes="X1", json=True))
    assert [(r["pin"], r["gate"], r["net"], r["peers"]) for r in rows] == [
        ("1", "X1.1", "SIG_A", ["R10.1"]), ("3", "X1.3", "SIG_B", ["R2.2"])]


def test_net_muster_und_blattgrenze():
    model, sheets = _model()
    assert [n["name"] for n in query.cmd_net(model, sheets, Namespace(net="SIG_*", json=True))] == ["SIG_A", "SIG_B"]
    cross = query.cmd_cross(model, sheets, Namespace(sheet="B5", json=True))
    assert [n["name"] for n in cross] == ["SIG_B"]


def test_parts_natuerlich_sortiert():
    model, sheets = _model()
    rows = query.cmd_parts(model, sheets, Namespace(sheet=None, kind="R", part=None, min_pins=0, json=True))
    assert [r["refdes"] for r in rows] == ["R2", "R10"]


def test_pinmux_ball_aus_dem_factsheet():
    """Die Ball-Nummer kommt aus dem Bonding des Factsheets (Bestellnummer = Gehäuse)."""
    rows = query.cmd_pinmux(Namespace(family="stm32h5", query="TRACECLK", mpn="STM32H573AII3Q", json=True))
    assert [(r["pin"], r["ball"]) for r in rows] == [("PE2", "C3")]
