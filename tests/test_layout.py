"""Layout/Bestückungsplan: Modell- und Zeichenfunktionen an künstlichen Daten."""
import json
import re

import pytest

import paths  # noqa: F401  (Suchpfade)
import build_layout
import build_surface
import render_layout
from sheet_index import SheetIndex, cad_name


def _model(**kw):
    comp = {"refdes": "R1", "side": "top", "pos": [2, 3], "angle": 0, "footprint": "F",
            "outline": [{"pts": [[1, 2], [3, 2], [3, 4], [1, 4]], "closed": True}],
            "label": {"text": "R1", "pos": [2, 3], "angle": 180, "height": 1.0,
                      "valign": "middle"},
            "texts": [], "pins": []}
    comp.update(kw)
    return {"board": [{"pts": [[0, 0], [10, 0], [10, 5], [0, 5]], "closed": True}],
            "components": [comp], "texts": []}


def test_halbkreis_im_uhrzeigersinn_geht_ueber_die_richtige_seite():
    # von (0, 1) nach (0, -1) im Uhrzeigersinn: über (1, 0)
    pts = build_layout._arc_points(1j, -1j, 0, 180)
    mid = pts[len(pts) // 2]
    assert abs(mid - 1) < 1e-6


def test_viertelkreis_gegen_den_uhrzeigersinn():
    pts = build_layout._arc_points(1 + 0j, 1j, 1, 90)
    assert pts and all(abs(abs(z) - 1) < 1e-6 for z in pts)
    assert all(z.real > 0 and z.imag > 0 for z in pts)      # durch den ersten Quadranten


def test_zeichnung_je_seite_mit_bauteilgruppe():
    svg = render_layout.render(_model(), "top")
    assert 'data-refdes="R1"' in svg and ">R1</text>" in svg
    assert "R1" not in render_layout.render(_model(), "bottom")


def test_text_steht_nie_auf_dem_kopf():
    assert "rotate(" not in render_layout.render(_model(), "top")      # 180 Grad -> 0


def test_klickflaeche_umschliesst_den_umriss():
    model = _model()
    area = render_layout.component_areas(model, "top")["R1"]
    pr = render_layout.Projection(model, "top")
    x0, y0, x1, y1 = area["box"]
    assert all(x0 < x < x1 and y0 < y < y1 for x, y in map(pr.point, model["components"][0]["outline"][0]["pts"]))


def test_bauteil_ohne_umriss_bleibt_anklickbar():
    area = render_layout.component_areas(_model(outline=[]), "top")["R1"]
    least = render_layout.STYLE["hit_min"] * render_layout.STYLE["scale"]
    assert area["box"][2] - area["box"][0] >= least


def test_cad_name_ueber_gatter_und_steckergruppe():
    assert cad_name({"refdes": "C21-a", "refdes_base": "C21"}) == "C21"
    assert cad_name({"refdes": "X3.3", "refdes_base": "X3", "refdes_base_cad": "X5"}) == "X5"
    assert cad_name({"refdes": "R1"}) == "R1"


def test_blattindex_ordnet_layout_und_symbole_zu(tmp_path):
    (tmp_path / "renderings").mkdir()
    (tmp_path / "import_L1").mkdir()
    comps = [{"refdes": r, "refdes_base": "C21", "bbox_grid": [0, 0, 2, 2]}
             for r in ("C21-b", "C21-a")]
    for sheet in ("P_TOP", "P_ExBD_2d"):                 # generierte Sicht zählt nicht
        (tmp_path / "renderings" / f"{sheet}.svg").write_text("<svg/>")
        (tmp_path / "import_L1" / f"{sheet}_L1.json").write_text(
            json.dumps({"block": "", "components": comps}))
    index = SheetIndex(str(tmp_path))
    assert [s[0] for s in index.cad_symbols["C21"]] == ["C21-a", "C21-b"]
    assert {s[1] for s in index.cad_symbols["C21"]} == {"P_TOP.svg"}
    assert index.layout == {}
    (tmp_path / "import_L1" / "P_layout.json").write_text(json.dumps(
        {"components": [{"refdes": "C21", "side": "bottom"}]}))
    index.reload()
    assert index.layout_side("C21") == "bottom" and index.layout_side("R9") is None
    assert index.layout_component("C21")["side"] == "bottom"
    assert index.layout_component("R9") is None


def test_testpunkt_ist_im_blattindex_ein_cad_name(tmp_path):
    """Testpunkte heißen im Layout wie im Schaltplan; ohne Eintrag kein Cross-Select."""
    (tmp_path / "renderings").mkdir()
    (tmp_path / "import_L1").mkdir()
    (tmp_path / "renderings" / "P_TOP.svg").write_text("<svg/>")
    (tmp_path / "import_L1" / "P_TOP_L1.json").write_text(json.dumps(
        {"block": "", "components": [], "test_points": [{"refdes": "TP34", "pos_grid": [5, 7]}]}))
    index = SheetIndex(str(tmp_path))
    assert index.cad_names["TP34"] == "TP34"
    assert index.cad_symbols["TP34"][0][:2] == ("TP34", "P_TOP.svg")
    assert index.refdes_index["TP34"] == ("P_TOP.svg", [5, 7])


def test_unterseite_ist_gespiegelt():
    outline = [{"pts": [[1, 1], [2, 1]], "closed": False}]
    top = render_layout.render(_model(outline=outline), "top")
    bottom = render_layout.render(_model(outline=outline, side="bottom"), "bottom")
    scale, margin = render_layout.STYLE["scale"], render_layout.STYLE["margin"]
    assert f"M{(1 + margin) * scale:.2f}," in top
    assert f"M{(10 - 1 + margin) * scale:.2f}," in bottom


@pytest.mark.parametrize("side", ["top", "bottom"])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_abbildung_ist_umkehrbar(side, rotation):
    pr = render_layout.Projection(_model(), side, rotation)
    x, y = pr.point([2.5, 1.0])
    assert 0 <= x <= pr.width and 0 <= y <= pr.height
    back = pr.layout_point(x, y)
    assert abs(back[0] - 2.5) < 1e-9 and abs(back[1] - 1.0) < 1e-9


def test_drehung_im_uhrzeigersinn():
    model = _model()                                     # Platine 10 x 5 mm
    flat = render_layout.Projection(model, "top")
    turned = render_layout.Projection(model, "top", 90)
    assert (turned.width, turned.height) == (flat.height, flat.width)
    # die linke obere Ecke wandert nach rechts oben
    x, y = turned.point([0, 5])
    assert x > turned.width / 2 and y < turned.height / 2


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_text_bleibt_beim_drehen_lesbar(rotation):
    svg = render_layout.render(_model(), "top", rotation)
    angles = [float(m) for m in re.findall(r"rotate\((-?[\d.]+) ", svg)]
    assert all(-90 <= a <= 90 or a >= 270 or a <= -270 for a in angles)


def test_zeichnung_ohne_hintergrund():
    assert "<rect" not in render_layout.render(_model(), "top", background=False)


def test_klickflaeche_dreht_mit():
    model = _model()
    pr = render_layout.Projection(model, "top", 270)
    x0, y0, x1, y1 = render_layout.component_areas(model, "top", 270)["R1"]["box"]
    assert all(x0 < x < x1 and y0 < y < y1
               for x, y in map(pr.point, model["components"][0]["outline"][0]["pts"]))


def _board_with_surface():
    pad = {"p": [2, 2], "a": 0, "s": "rect", "w": 1.0, "h": 0.5}
    layer = {"areas": [], "tracks": [{"pts": [[1, 1], [4, 1]], "w": 0.25}], "copper_texts": [],
             "mask": [], "mask_texts": [], "silk": [], "silk_texts": [],
             "pads": [dict(pad, open=dict(s="rect", w=1.0, h=0.5)),
                      {"p": [5, 2], "a": 0, "s": "round", "w": 0.3, "h": 0.3, "drill": 0.13,
                       "open": None},
                      {"p": [7, 2], "a": 0, "s": "round", "w": 0.7, "h": 0.7, "drill": 0.3,
                       "open": {"s": "round", "w": 0.45, "h": 0.45}}]}
    empty = {k: [] for k in layer}
    return dict(_model(), surface={"top": layer, "bottom": empty})


def test_pad_dreht_um_seine_mitte():
    pts = render_layout.pad_outline({"p": [2, 3], "a": 90, "s": "rect", "w": 4, "h": 2})
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert (round(min(xs), 6), round(max(xs), 6)) == (1, 3)
    assert (round(min(ys), 6), round(max(ys), 6)) == (1, 5)


def test_platine_statt_bestueckungsplan():
    svg = render_layout.render(_board_with_surface(), "top", background=False, surface=True)
    style = {**render_layout.STYLE, **render_layout.board_colours()}
    assert all(style[k] in svg for k in ("mask", "mask_copper", "pad", "hole"))
    assert "data-refdes" not in svg and ">R1</text>" not in svg


def test_abgedecktes_via_zeigt_bohrung_gedaempft():
    svg = render_layout.render(_board_with_surface(), "top", surface=True)
    st = {**render_layout.STYLE, **render_layout.board_colours()}
    assert svg.count(f'fill="{st["hole"]}"') == 1                        # nur das offene
    tented = render_layout._mix(st["mask_copper"], st["hole"], st["tented_hole"])
    assert svg.count(f'fill="{tented}"') == 1                            # das abgedeckte


def test_via_im_pad_zeigt_seine_bohrung():
    """Ein abgedecktes Via in der Öffnung eines SMD-Pads (Micro-Via im Pad) bleibt sichtbar."""
    model = _board_with_surface()
    model["surface"]["top"]["pads"].append(
        {"p": [2.3, 2.1], "a": 0, "s": "round", "w": 0.3, "h": 0.3, "drill": 0.125, "open": None})
    svg = render_layout.render(model, "top", surface=True)
    assert svg.count(f'fill="{render_layout.STYLE["hole"]}"') == 2       # offenes + im Pad


def test_form_in_fremder_aussparung_entfaellt():
    """Pulsonix spart eine Form mit aus, die in der Aussparung einer anderen Form
    desselben Symbols und derselben Lage liegt (Dreieck im „A“ eines Logos)."""
    def pts(*xy):
        return [{"x": x, "y": y} for x, y in xy]
    a = {"_i": 1, "owner": 9, "layer": 5, "closed": True, "pts": pts((0, 0), (100, 0), (50, 100)),
         "cutouts": [{"pts": pts((40, 20), (60, 20), (50, 40))}]}
    tri = {"_i": 2, "owner": 9, "layer": 5, "closed": True, "pts": pts((41, 21), (59, 21), (50, 39))}
    other_layer = dict(tri, _i=3, layer=6)
    outside = dict(tri, _i=4, pts=pts((200, 0), (210, 0), (205, 10)))
    assert build_surface._cut_away([a, tri, other_layer, outside]) == {2}


def test_silkscreen_allein_ohne_lack():
    svg = render_layout.render(_board_with_surface(), "top", background=False, silk=True)
    green = render_layout.board_colours()
    assert ">R1</text>" in svg and green["mask"] not in svg
    both = render_layout.render(_board_with_surface(), "top", surface=True, silk=True)
    assert green["silk"] in both


def test_loetstopplack_farbe_waehlbar():
    masks = render_layout.SOLDER_MASKS
    assert {"green", "red", "blue", "black", "white", "light_blue"} <= set(masks)
    assert render_layout.board_colours(None) is masks[render_layout.SOLDER_MASK_DEFAULT]
    assert render_layout.board_colours("unbekannt") is masks["green"]
    red = render_layout.render(_board_with_surface(), "top", surface=True, silk=True,
                               solder_mask="red")
    assert masks["red"]["mask"] in red and masks["green"]["mask"] not in red
    white = render_layout.render(_board_with_surface(), "top", surface=True, silk=True,
                                 solder_mask="white")
    assert masks["white"]["silk"] in white                # dunkler Druck auf hellem Lack
    plan = render_layout.render(_board_with_surface(), "top", solder_mask="red")
    assert masks["red"]["mask"] not in plan               # Bestückungsplan ohne Lack


def test_freier_text_bleibt_gewendet_an_seinem_anker():
    model = _model()
    model["texts"] = [{"side": "top", "text": "JTAG", "pos": [5, 2], "angle": 180,
                       "height": 1.0, "valign": "bottom", "halign": "left"}]
    assert 'text-anchor="end"' in render_layout.render(model, "top")

