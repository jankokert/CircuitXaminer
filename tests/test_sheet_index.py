"""Blatt-Index und Befund-Sprung (app/sheet_index.py), Netz-Klartexte (app/net_info.py)."""
import json

import pytest

from sheet_index import SheetIndex, flag_attachments
import net_info
import netlevels


@pytest.fixture
def proj(tmp_path):
    """Zwei Blätter: P_TOP (Block B1) und P_B1 mit U1, Testpunkt TP1 und Fähnchen SDA."""
    (tmp_path / "renderings").mkdir()
    (tmp_path / "import_L1").mkdir()
    sheets = {
        "P_TOP": {"block": "", "components": [{"refdes": "B1", "bbox_grid": [0, 0, 10, 10]}]},
        "P_B1": {"block": "B1:Page1",
                 "components": [{"refdes": "U1", "body_grid": [0, 0, 20, 10],
                                 "pins": [{"pin": "3", "grid": [20, 5]}]},
                                {"refdes": "R1", "bbox_grid": [30, 0, 34, 2],
                                 "pins": [{"pin": "1", "grid": [30, 1]}]}],
                 "test_points": [{"refdes": "TP1", "pos_grid": [50, 50]}],
                 "signal_refs": [{"name": "SDA", "pos_grid": [40, 1], "kind": "signal"},
                                 {"name": "GND", "pos_grid": [9, 9], "kind": "gnd"}],
                 "wires_grid": [[[30, 1], [40, 1]]]},
    }
    for base, l1 in sheets.items():
        (tmp_path / "renderings" / f"{base}.svg").write_text("<svg/>")
        (tmp_path / "import_L1" / f"{base}_L1.json").write_text(json.dumps(l1))
    return SheetIndex(str(tmp_path))


def test_index(proj):
    assert proj.names == ["P_B1.svg", "P_TOP.svg"]
    assert proj.main_page() == "P_TOP.svg"
    assert proj.main_page("P_B1.svg") == "P_B1.svg"
    assert proj.block_sheet("B1") == "P_B1.svg"
    assert proj.label("P_B1.svg") == "B1:Page1"
    assert "GND" not in proj.flag_index                       # Masse bleibt passiv
    assert proj.refdes_index["U1"] == ("P_B1.svg", [10.0, 5.0])
    assert proj.component("R1")["refdes"] == "R1"
    assert proj.resolve("P_B1") == "P_B1.svg" and proj.resolve("X") is None


def test_locate_prioritaet(proj):
    j = proj.locate({"checker": "c", "main_pin": {"refdes": "U1", "pin": 3}, "main_ref": "R1"})
    assert (j.sheet, j.zoom, j.mark, j.select) == ("P_B1.svg", [20, 5], [20, 5], "U1")
    j = proj.locate({"checker": "c", "main_pos": {"sheet": "P_TOP", "grid": [1, 2]}})
    assert (j.sheet, j.mark) == ("P_TOP.svg", [1, 2])
    j = proj.locate({"checker": "c", "main_net": "SDA", "refs": ["R1"]})
    assert (j.sheet, j.zoom, j.select) == ("P_B1.svg", [40, 1], None)
    j = proj.locate({"checker": "c", "refs": ["X9", "TP1"]})
    assert j.select == "TP1" and j.msg == "c: TP1 (beteiligt)"
    assert proj.locate({"checker": "c", "main_ref": "X9"}) is None


def test_flag_attachments_folgt_der_leitung(proj):
    assert flag_attachments(proj.l1("P_B1.svg"), [40, 1]) == ["R1"]


def test_net_info_texte():
    assert netlevels.origin_text("propagiert:3V3>L1") == "über 3V3 → L1"
    assert netlevels.origin_text("fb_teiler:U5") == "gerechnet am Regler U5"
    assert net_info.volt(3.3) == "3,3 V"
    assert net_info.potential_text({"role": "ground", "symbol": True}) == "Masse  (Symbol)"
    assert net_info.potential_text({"role": None}) is None
