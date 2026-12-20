"""Rechnung am Bauteil anlegen: Rollenvorschläge des Dialogs (reine Logik)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import paths  # noqa: E402,F401
from calc_bind_dialog import neighbors_of, role_candidates, role_kind  # noqa: E402


def test_role_kind():
    assert role_kind("R_top") == "R" and role_kind("C_in") == "C" and role_kind("IC") == "IC"
    assert role_kind("Z") == "SEMI" and role_kind("Unbekannt") is None


def test_vorschlaege_nachbarn_und_art_zuerst():
    comps = {"R10": "R", "R2": "R", "C1": "C", "R1": "R"}
    assert role_candidates("R_top", comps, {"R10", "C1"}) == ["R10", "C1", "R1", "R2"]


def test_nachbarn_ohne_grosse_netze():
    l1 = {"nets": [{"nodes": [{"refdes": "U1"}, {"refdes": "R1"}]},
                   {"nodes": [{"refdes": f"C{i}"} for i in range(20)] + [{"refdes": "U1"}]}]}
    assert neighbors_of(l1, "U1") == {"R1"}
