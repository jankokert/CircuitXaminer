"""Gezeichnete Verdrahtung als Graph (capabilities/schematic/wire_graph.py) und die
Nähe-Schicht darauf (build_l2.pin_proximity)."""
from wire_graph import WireGraph
from build_l2 import pin_proximity


def _l1():
    """U1.VCC (0,0) — Leitung nach rechts bis (10,0), dort C1.1. Von (5,0) geht ein
    T-Stoß nach unten zu C2.1 (5,-4). Eine senkrechte Leitung bei x=8 KREUZT die
    Hauptleitung ohne Stoß und führt zu C3.1 (8,5). C4 liegt ohne Leitung daneben
    (nur Netzlabel) bei (1,2)."""
    return {
        "components": [
            {"refdes": "U1", "kind": "IC", "pins": [{"pin": "1", "grid": [0, 0]},
                                                     {"pin": "2", "grid": [0, 10]}]},
            {"refdes": "C1", "kind": "C", "value_display": "100n",
             "pins": [{"pin": "1", "grid": [10, 0]}, {"pin": "2", "grid": [10, -4]}]},
            {"refdes": "C2", "kind": "C", "value_display": "10n",
             "pins": [{"pin": "1", "grid": [5, -4]}, {"pin": "2", "grid": [5, -8]}]},
            {"refdes": "C3", "kind": "C", "value_display": "1u",
             "pins": [{"pin": "1", "grid": [8, 5]}, {"pin": "2", "grid": [8, 9]}]},
            {"refdes": "C4", "kind": "C", "value_display": "1u",
             "pins": [{"pin": "1", "grid": [1, 2]}, {"pin": "2", "grid": [1, 4]}]},
        ],
        "wires_grid": [[[0, 0], [10, 0]], [[5, 0], [5, -4]], [[8, -3], [8, 5]]],
    }


def test_t_stoss_verbindet_kreuzung_nicht():
    hits = WireGraph(_l1()).reach([0, 0])
    assert hits["U1"] == 0
    assert hits["C2"] == 9          # 5 nach rechts + 4 nach unten
    assert hits["C1"] == 10
    assert "C3" not in hits         # Kreuzung bei (8,0) ohne Stoß
    assert "C4" not in hits         # nur Label, keine Leitung


def test_start_innen_auf_der_leitung():
    hits = WireGraph(_l1()).reach([7, 0])
    assert hits["C1"] == 3 and hits["U1"] == 7


def test_pin_proximity_rang_nach_weg():
    prox = pin_proximity({"B1": _l1()})
    assert prox["U1"]["n_pins"] == 2
    assert [e["refdes"] for e in prox["U1"]["pins"]["1"]] == ["C2", "C1"]
    assert "2" not in prox["U1"]["pins"]    # Pin 2 hängt an keiner Leitung
