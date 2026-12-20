"""Bauteilsuche: Experten-Filter ohne Operator sucht in MPN oder Artikelnummer."""
import os
import sys

_PARTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "capabilities", "parts")
if _PARTS not in sys.path:
    sys.path.insert(0, _PARTS)

from partsdb_gui.search_window import parse_conditions  # noqa: E402


def test_bare_text_is_free_text():
    assert parse_conditions(" TPS63070 ; supply_voltage_max>=24 ;; 47110004 ; article_no=1 ") == (
        ["supply_voltage_max>=24", "article_no=1"], ["TPS63070", "47110004"])


def test_empty_filter():
    assert parse_conditions("  ") == ([], [])
