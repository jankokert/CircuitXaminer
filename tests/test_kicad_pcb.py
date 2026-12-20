"""KiCad-Layout (.kicad_pcb): Leser und Modellbau an kleinen künstlichen Ausschnitten."""
import math

import pytest

import paths  # noqa: F401  (Suchpfade)
import build_layout
import kicad_pcb as K
import layout_geometry as G

# Ursprung der Fertigungsdaten bei (100, 50): Modell-x = x - 100, Modell-y = 50 - y
HEAD = """(kicad_pcb (version 20221018) (generator pcbnew)
  (setup (pad_to_mask_clearance 0.05) (aux_axis_origin 100 50)
    (pcbplotparams (viasonmask false)))
  (net 0 "")
  (net 1 "GND")
  (net 2 "/GPIO3{slash}RXD")
"""

BOARD = """
  (gr_line (start 100 50) (end 120 50) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))
  (gr_line (start 120 50) (end 120 40) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))
  (gr_line (start 120 40) (end 100 40) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))
  (gr_line (start 100 40) (end 100 50) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))
  (gr_circle (center 118 42) (end 119 42) (stroke (width 0.1) (type solid)) (fill none)
    (layer "Edge.Cuts"))
"""

R1 = """
  (footprint "Lib:R_0603" (layer "F.Cu") (at 105 45 90)
    (fp_text reference "R1" (at 0 -1.5 90) (layer "F.SilkS")
      (effects (font (size 1 1) (thickness 0.15))))
    (fp_text value "10k" (at 0 1.5 90) (layer "F.Fab")
      (effects (font (size 1 1) (thickness 0.15))))
    (fp_text user "${REFERENCE}" (at 0 0 90) (layer "F.Fab")
      (effects (font (size 0.5 0.5) (thickness 0.08))))
    (fp_rect (start -0.8 -0.4) (end 0.8 0.4) (stroke (width 0.1) (type solid)) (fill none)
      (layer "F.Fab"))
    (fp_line (start -1.5 -0.7) (end 1.5 -0.7) (stroke (width 0.12) (type solid))
      (layer "F.SilkS"))
    (pad "1" smd roundrect (at -0.8 0 90) (size 0.9 1) (layers "F.Cu" "F.Paste" "F.Mask")
      (roundrect_rratio 0.25) (net 1 "GND"))
    (pad "2" smd rect (at 0.8 0 90) (size 0.9 1) (layers "F.Cu" "F.Paste" "F.Mask")
      (solder_mask_margin 0.1) (net 2 "/GPIO3{slash}RXD"))
  )
"""

# Unterseite, KiCad-8-Schreibweise (Eigenschaften statt fp_text), Kinder schon gespiegelt
J1 = """
  (footprint "Lib:SJ" (layer "B.Cu") (at 110 45 180)
    (property "Reference" "J1" (at 0 2 180) (layer "B.SilkS")
      (effects (font (size 1 1) (thickness 0.15)) (justify mirror)))
    (property "Value" "Jumper" (at 0 -2 180) (layer "B.Fab") (hide yes)
      (effects (font (size 1 1) (thickness 0.15)) (justify mirror)))
    (fp_line (start -1 -1) (end 1 -1) (stroke (width 0.12) (type solid)) (layer "B.SilkS"))
    (fp_line (start 1 -1) (end 1 1) (stroke (width 0.12) (type solid)) (layer "B.SilkS"))
    (fp_line (start 1 1) (end -1 1) (stroke (width 0.12) (type solid)) (layer "B.SilkS"))
    (fp_line (start -1 1) (end -1 -1) (stroke (width 0.12) (type solid)) (layer "B.SilkS"))
    (pad "1" smd rect (at -0.5 0 180) (size 0.6 1) (layers "B.Cu" "B.Mask"))
    (pad "2" smd rect (at 0.5 0 180) (size 0.6 1) (layers "B.Cu" "B.Mask"))
  )
"""

MH1 = """
  (footprint "Lib:Hole" (layer "F.Cu") (at 102 42)
    (fp_text reference "MH1" (at 0 -2) (layer "F.SilkS") hide
      (effects (font (size 1 1) (thickness 0.15))))
    (pad "" np_thru_hole circle (at 0 0) (size 3 3) (drill 3) (layers "*.Cu" "*.Mask"))
    (pad "1" thru_hole oval (at 3 0) (size 1.2 1.8) (drill oval 0.6 1.2)
      (layers "*.Cu" "*.Mask"))
  )
"""

COPPER = """
  (segment (start 105 45.8) (end 110 45.8) (width 0.25) (layer "F.Cu") (net 2))
  (arc (start 110 45.8) (mid 111 46.8) (end 110 47.8) (width 0.25) (layer "B.Cu") (net 1))
  (via (at 112 45) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))
  (zone (net 1) (net_name "GND") (layer "B.Cu")
    (polygon (pts (xy 100 40) (xy 120 40) (xy 120 50) (xy 100 50)))
    (filled_polygon (layer "B.Cu")
      (pts (xy 101 41) (xy 119 41) (xy 119 49) (xy 101 49))))
  (gr_rect (start 113 41) (end 115 43) (stroke (width 0.2) (type solid)) (fill none)
    (layer "F.Cu"))
  (gr_text "Rev A\\nBoard" (at 115 48) (layer "F.SilkS")
    (effects (font (size 1 1) (thickness 0.15)) (justify left)))
"""


def _model(tmp_path, body=R1 + J1 + MH1 + COPPER, head=HEAD):
    path = tmp_path / "board.kicad_pcb"
    path.write_text(head + BOARD + body + ")\n", encoding="utf-8")
    return build_layout.build(str(path), "kicad")


def _comp(model, refdes):
    return next(c for c in model["components"] if c["refdes"] == refdes)


# ------------------------------------------------------------------ Geometrie
def test_bogen_durch_drei_punkte():
    pts = G.arc_through((1, 0), (0, 1), (-1, 0))         # obere Hälfte, gegen den Uhrzeiger
    assert pts[0] == (1, 0) and pts[-1] == (-1, 0)
    assert all(y >= -1e-9 and math.isclose(math.hypot(x, y), 1) for x, y in pts)
    pts = G.arc_through((1, 0), (0, -1), (-1, 0))        # untere Hälfte, im Uhrzeiger
    assert all(y <= 1e-9 for _, y in pts)


def test_footprint_drehung_im_uhrzeigersinn_des_bildschirms():
    tf = K.Transform(10, 20, 90)                         # 90° gegen den Uhrzeiger (Bild)
    assert tf((1, 0)) == pytest.approx((10, 19))         # x-Achse zeigt dann nach oben


def test_lagen():
    assert K.layer_of("F.Cu") == ("top", "copper")
    assert K.layer_of("B.Silkscreen") == ("bottom", "silk")
    assert K.layer_of("B.CrtYd") == ("bottom", "courtyard")
    assert K.layer_of("In1.Cu") == (None, None)
    assert K.layer_of("Edge.Cuts") == (None, "edge")


def test_netzname_wie_im_schaltplan():
    assert K.net_name("/GPIO3{slash}RXD") == "GPIO3/RXD"
    assert K.net_name("/Sub/SDA") == "Sub/SDA"
    assert K.net_name("GND") == "GND" and K.net_name("") is None


# ------------------------------------------------------------------ Bauteile
def test_bauteile_lage_drehung_seite(tmp_path):
    model = _model(tmp_path)
    assert model["schema"] == "layout/1" and model["source"] == "board.kicad_pcb"
    assert [c["refdes"] for c in model["components"]] == ["J1", "MH1", "R1"]
    r1, j1 = _comp(model, "R1"), _comp(model, "J1")
    assert (r1["side"], r1["pos"], r1["angle"], r1["footprint"]) == \
        ("top", [5, 5], 90, "R_0603")
    assert (j1["side"], j1["pos"], j1["angle"]) == ("bottom", [10, 5], 180)


def test_pins_mit_footprint_drehung(tmp_path):
    r1 = _comp(_model(tmp_path), "R1")
    pins = {p["num"]: p["pos"] for p in r1["pins"]}
    # 90° gegen den Uhrzeiger: Pad 1 (x -0,8) liegt unter, Pad 2 über der Mitte
    assert pins["1"] == pytest.approx([5, 4.2]) and pins["2"] == pytest.approx([5, 5.8])
    mh1 = _comp(_model(tmp_path), "MH1")
    assert [p["num"] for p in mh1["pins"]] == ["1"]       # namenlose Bohrung: kein Pin


def test_beschriftung_aus_fab_referenz(tmp_path):
    model = _model(tmp_path)
    r1 = _comp(model, "R1")
    assert r1["label"]["text"] == "R1" and r1["label"]["pos"] == pytest.approx([5, 5])
    assert r1["label"]["height"] == 0.5
    j1 = _comp(model, "J1")                               # ohne Fab: RefDes im Druck;
    # um 180° gedreht steht der Text (lokal 2 mm unter der Mitte) darüber
    assert j1["label"]["text"] == "J1" and j1["label"]["pos"] == pytest.approx([10, 7])
    assert _comp(model, "MH1")["label"]["text"] == "MH1"  # ausgeblendet, im Plan trotzdem


def test_umriss_fab_vor_druck(tmp_path):
    model = _model(tmp_path)
    r1 = _comp(model, "R1")
    assert len(r1["outline"]) == 1 and r1["outline"][0]["closed"]          # Rechteck, Fab
    assert len(r1["outline"][0]["pts"]) == 4
    xs = [p[0] for p in r1["outline"][0]["pts"]]
    assert max(xs) - min(xs) == pytest.approx(0.8)        # gedreht: 0,8 breit
    j1 = _comp(model, "J1")                               # nur Druck: vier Strecken -> Zug
    assert len(j1["outline"]) == 1 and j1["outline"][0]["closed"]


def test_kontur_und_ausschnitt(tmp_path):
    board = _model(tmp_path)["board"]
    assert len(board) == 2
    xs = [p[0] for p in board[0]["pts"]]
    ys = [p[1] for p in board[0]["pts"]]
    assert (min(xs), max(xs), min(ys), max(ys)) == (0, 20, 0, 10)
    cx = sum(p[0] for p in board[1]["pts"]) / len(board[1]["pts"])
    assert cx == pytest.approx(18, abs=0.05)


# ------------------------------------------------------------------ Oberfläche
def test_leiterbahnen_mit_netz(tmp_path):
    s = _model(tmp_path)["surface"]
    top = [t for t in s["top"]["tracks"] if t.get("net")]
    assert top == [{"pts": [[5, 4.2], [10, 4.2]], "w": 0.25, "net": "GPIO3/RXD"}]
    arc = s["bottom"]["tracks"][0]
    assert arc["net"] == "GND" and arc["pts"][0] == [10, 4.2] and len(arc["pts"]) > 3


def test_ungefuellte_kupfergrafik_ist_linie(tmp_path):
    s = _model(tmp_path)["surface"]["top"]
    rect = [t for t in s["tracks"] if not t.get("net")]
    assert len(rect) == 1 and len(rect[0]["pts"]) == 5    # geschlossen nachgezogen
    assert not s["areas"]


def test_zone_als_flaeche(tmp_path):
    areas = _model(tmp_path)["surface"]["bottom"]["areas"]
    assert len(areas) == 1 and areas[0]["closed"] and len(areas[0]["pts"]) == 4


def test_pads_formen_und_loetstopp(tmp_path):
    s = _model(tmp_path)["surface"]
    pads = {tuple(p["p"]): p for p in s["top"]["pads"]}
    p1, p2 = pads[(5, 4.2)], pads[(5, 5.8)]
    assert (p1["s"], p1["w"], p1["h"], p1["a"]) == ("rect", 0.9, 1, 90)
    assert p1["r"] == pytest.approx(0.225)                # 25 % der kleineren Seite
    assert p1["open"]["w"] == pytest.approx(1.0)          # Rand der Platine: 0,05
    assert p2["open"]["w"] == pytest.approx(1.1)          # eigener Rand am Pad: 0,1
    oval = pads[(5, 8)]
    assert oval["s"] == "rect" and oval["r"] == 0.6 and oval["drill"] == 0.6
    hole = pads[(2, 8)]
    assert hole.get("bare") and hole["drill"] == 3
    assert len(s["bottom"]["pads"]) == 2 + 2 + 1          # J1, Bohrungen von MH1, Via


def test_via_abgedeckt_ausser_plot_sagt_offen(tmp_path):
    vias = [p for p in _model(tmp_path)["surface"]["top"]["pads"] if p["p"] == [12, 5]]
    assert len(vias) == 1 and vias[0]["open"] is None and vias[0]["drill"] == 0.3
    head = HEAD.replace("(viasonmask false)", "(viasonmask true)")
    vias = [p for p in _model(tmp_path, head=head)["surface"]["top"]["pads"]
            if p["p"] == [12, 5]]
    assert vias[0]["open"]["w"] == pytest.approx(0.7)


def test_druck_und_texte(tmp_path):
    model = _model(tmp_path)
    assert model["silk_outlines"] is False                # Druck vollständig in surface
    top = model["surface"]["top"]
    texts = {t["text"]: t for t in top["silk_texts"]}
    assert "R1" in texts and "MH1" not in texts           # ausgeblendet: nicht gedruckt
    rev, brd = texts["Rev A"], texts["Board"]             # mehrzeilig: je Zeile ein Text
    assert rev["pos"][0] > 15 and rev["pos"][1] > brd["pos"][1]   # links bündig, darunter
    bottom = model["surface"]["bottom"]
    assert [t["text"] for t in bottom["silk_texts"]] == ["J1"]
    assert len(bottom["silk"]) == 4                       # Linien des Drucks einzeln


def test_pad_formen_trapez_und_eigene():
    trap = K._Builder.pad_geometry(["pad", "1", "smd", "trapezoid", ["size", "2", "1"],
                                    ["rect_delta", "0", "0.4"]])
    assert trap["s"] == "poly" and len(trap["pts"]) == 4
    custom = K._Builder.pad_geometry(
        ["pad", "1", "smd", "custom", ["size", "0.5", "0.5"],
         ["primitives", ["gr_poly", ["pts", ["xy", "0", "0"], ["xy", "2", "0"],
                                     ["xy", "2", "1"]]]]])
    assert custom["s"] == "poly" and custom["pts"][2] == [2, -1]   # y nach oben
    cham = K._Builder.pad_geometry(["pad", "1", "smd", "chamfered_rect", ["size", "2", "2"],
                                    ["chamfer_ratio", "0.25"], ["chamfer", "top_left"]])
    assert cham["s"] == "poly" and len(cham["pts"]) == 5


def test_keine_kicad_datei(tmp_path):
    path = tmp_path / "x.kicad_pcb"
    path.write_text("(kicad_sch (version 1))", encoding="utf-8")
    with pytest.raises(K.FormatError):
        K.build(str(path))


def test_layouttyp_kicad():
    assert "kicad" in build_layout.TYPES and "kicad" in build_layout.FILTERS
