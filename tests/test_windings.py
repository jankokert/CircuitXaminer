"""Wicklungen aus dem Factsheet gegen den Schaltplan (package_check.check_windings)."""
import os

import package_check
import part_pattern
from checklib import load_factsheet
from check_paths import KNOWLEDGE

COILS = [{"pins": ["1", "4"], "dot": "1"}, {"pins": ["2", "3"], "dot": "2"}]


def _item(nets, conn, function="common_mode"):
    return {"refdes": "Z1", "sheet": "S", "part": "DROSSEL", "label": "CMC (Rev. H)",
            "function": function, "coils": COILS, "nets": nets, "conn_nets": set(conn)}


def _tags(items):
    return [(f["level"], f["tag"]) for f in package_check.check_windings(items)]


def test_quer_angeschlossen_ist_fehler():
    # Symbol nimmt 1-2 und 4-3 als Wicklung an: real verbindet 1-4 beide Leitungen
    nets = {"1": "LINE_N", "2": "N_INT", "3": "P_INT", "4": "LINE_P"}
    assert _tags([_item(nets, {"LINE_N", "LINE_P"})]) == [("FEHLER", "WINDING_CROSSED")]


def test_richtig_angeschlossen_ist_ok():
    nets = {"1": "LINE_N", "4": "N_INT", "2": "LINE_P", "3": "P_INT"}
    assert _tags([_item(nets, {"LINE_N", "LINE_P"})]) == [("OK", "WINDING_OK")]


def test_anfaenge_auf_verschiedenen_seiten():
    nets = {"1": "LINE_N", "4": "N_INT", "3": "LINE_P", "2": "P_INT"}
    assert _tags([_item(nets, {"LINE_N", "LINE_P"})]) == [("WARNUNG", "WINDING_DOTS")]


def _item_ohne_stecker(nets, **kw):
    return dict(_item(nets, set()), **kw)


def test_ohne_stecker_leitungspaar_ist_fehler():
    nets = {"1": "CAN_H", "4": "CAN_L", "2": "H_INT", "3": "L_INT"}
    assert _tags([_item_ohne_stecker(nets)]) == [("FEHLER", "WINDING_CROSSED")]


def test_ohne_stecker_masse_gegen_versorgung_ist_fehler():
    nets = {"1": "VIN_EXT", "4": "GND_EXT", "2": "VIN", "3": "GND"}
    roles = {"VIN_EXT": "supply", "VIN": "supply", "GND_EXT": "ground", "GND": "ground"}
    assert _tags([_item_ohne_stecker(nets, roles=roles)]) == [("FEHLER", "WINDING_CROSSED")]
    # richtig: jede Wicklung bleibt in ihrer Leitung (Versorgung bzw. Masse)
    nets = {"1": "VIN_EXT", "4": "VIN", "2": "GND_EXT", "3": "GND"}
    assert _tags([_item_ohne_stecker(nets, roles=roles)]) == []


def test_ohne_stecker_verschiedene_spannungen_ist_fehler():
    nets = {"1": "A", "4": "B", "2": "C", "3": "D"}
    assert _tags([_item_ohne_stecker(nets, levels={"A": 24.0, "B": 0.0})]) == [
        ("FEHLER", "WINDING_CROSSED")]
    assert _tags([_item_ohne_stecker(nets, levels={"A": 24.0, "B": 23.9})]) == []


def test_leitungspaar_namen():
    from potentials import diff_pair
    assert diff_pair("LINE_P", "LINE_N") and diff_pair("CAN_H", "can_l") and diff_pair("D+", "D-")
    assert diff_pair("AIN0P", "AIN0N")
    assert not diff_pair("LINE_P", "LINE_P") and not diff_pair("LINE_N", "LOOP_P")
    assert not diff_pair("P", "N") and not diff_pair("SCL", "SDA")


def test_ohne_stecker_kein_urteil_und_uebertrager_ungeprueft():
    nets = {"1": "A", "2": "B", "3": "C", "4": "D"}
    assert _tags([_item(nets, set())]) == []
    nets = {"1": "LINE_N", "2": "N_INT", "3": "P_INT", "4": "LINE_P"}
    assert _tags([_item(nets, {"LINE_N", "LINE_P"}, "transformer")]) == []


def test_wicklung_ist_gleichstrompfad():
    from checklib import level_preserving
    cmc = {"kind": "L", "windings": [["1", "4"], ["2", "3"]]}
    assert level_preserving(cmc, "A", "B", None, 4, nums=("4", "1")) == "wicklung"
    assert level_preserving(cmc, "A", "B", None, 4, nums=("1", "2")) is None
    assert level_preserving({"kind": "L"}, "A", "B", None, 4, nums=("1", "4")) is None
    assert level_preserving(dict(cmc, dnp=True), "A", "B", None, 4, nums=("1", "4")) is None


def test_factsheet_cc2824_wird_gefunden():
    fs = load_factsheet(os.path.join(KNOWLEDGE, "factsheets", "cc2824.yaml"))
    opts = part_pattern.resolve_options(fs["part_options"])
    assert part_pattern.match(fs["part_number"], opts, "CC2824E474R-10")
    assert fs["windings"]["function"] == "common_mode"
    assert [c["pins"] for c in fs["windings"]["coils"]] == [["1", "4"], ["2", "3"]]
