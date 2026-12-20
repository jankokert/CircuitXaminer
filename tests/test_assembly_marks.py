"""Markierungen im Bestückungsplan (app/assembly_marks.py) ohne Fenster."""
from PySide6.QtCore import QPointF

import paths  # noqa: F401  (Suchpfade)
import assembly_marks
import render_layout


def _model():
    def comp(ref, side, pos, pins):
        return {"refdes": ref, "side": side, "pos": pos, "angle": 0, "footprint": "F",
                "outline": [], "label": None, "texts": [],
                "pins": [{"num": n, "pos": p} for n, p in pins]}
    return {"board": [{"pts": [[0, 0], [50, 0], [50, 30], [0, 30]], "closed": True}],
            "components": [comp("J1", "top", [10, 10], [("1", [9, 10]), ("2", [11, 10])]),
                           comp("X1", "top", [30, 10], [("1", [30, 10])]),
                           comp("TP1", "bottom", [20, 20], [("1", [20, 20])])],
            "texts": []}


def test_roles_sides_and_best_side():
    m = assembly_marks.Markings()
    m.set([{"name": "J1", "pin": "1", "role": "probe_plus"},
           {"name": "TP1", "role": "probe_minus"},
           {"name": "X1", "role": "supply"},
           {"name": "Q9", "role": "involved"},
           {"name": "X1", "role": "unbekannt"}], focus=True)
    model = _model()
    assert len(m.items) == 4 and m.focus                     # unbekannte Rolle fällt weg
    assert m.count(model, "top") == (2, 1, 1)
    assert m.best_side(model, "bottom") == "top"             # Seite der Plus-Spitze
    m.set([{"name": "TP1", "role": "probe_plus"}])
    assert m.best_side(model, "top") == "bottom"


def test_pin_point_and_nearest_pin():
    m = assembly_marks.Markings()
    model = _model()
    proj = render_layout.Projection(model, "top")
    p2 = QPointF(*proj.point([11, 10]))
    assert m.nearest_pin(model, proj, "J1", p2 + QPointF(0.5, 0), 3) == "2"
    assert m.nearest_pin(model, proj, "J1", p2 + QPointF(500, 0), 3) is None
    m._index(model)
    assert m.pin_point(proj, "J1", "2") == p2
    assert m.pin_point(proj, "J1", None) is None


def test_probes_crossed():
    plus, minus = {"role": "probe_plus"}, {"role": "probe_minus"}
    def laid(xp, xm):
        return [(plus, None, None, QPointF(xp, 0)), (minus, None, None, QPointF(xm, 0))]
    assert assembly_marks.Markings.probes_crossed(laid(10, 50))      # + links von −
    assert not assembly_marks.Markings.probes_crossed(laid(50, 10))
    assert not assembly_marks.Markings.probes_crossed(laid(10, 50)[:1])
