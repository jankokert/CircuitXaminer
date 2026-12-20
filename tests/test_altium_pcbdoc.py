"""Altium-Layout (.PcbDoc): Reader-Bausteine und Modellbau an künstlichen Datensätzen."""
import math
import struct
from types import SimpleNamespace

import pytest

import paths  # noqa: F401  (Suchpfade)
import altium_pcbdoc as A
import layout_geometry as G
import build_layout
import render_layout

MM = 1 / A.UNIT_MM                                       # mm -> interne Einheit


def _xy(x, y):
    return struct.pack("<ii", round(x * MM), round(y * MM))


def _head(layer, comp=A.NONE16, flags2=0, polygon=A.NONE16):
    """Gemeinsamer Kopf der Binär-Primitive: Lage, Flags, Netz, Polygon, Bauteil."""
    return (bytes([layer, 0x0C, flags2]) + struct.pack("<HHH", 0xFFFF, polygon, comp)
            + b"\xff" * 4)


def _track(layer, a, b, w, comp=A.NONE16):
    return _head(layer, comp) + _xy(*a) + _xy(*b) + struct.pack("<i", round(w * MM)) + b"\0" * 16


def _text(layer, comp, pos, value, rot=0.0, box=(2.0, 1.0), designator=False, h=1.0):
    b = bytearray(252)
    b[0] = layer
    b[7:9] = struct.pack("<H", comp)
    b[13:21] = _xy(*pos)
    b[21:25] = struct.pack("<i", round(h * MM))
    b[27:35] = struct.pack("<d", rot)
    b[41] = int(designator)
    b[124:132] = _xy(*box)
    s = value.encode("latin-1")
    return [bytes(b), bytes([len(s)]) + s]


def _pad(comp, name, pos, size, layer=A.TOP, shape=A.SHAPE_RECT, drill=0.0):
    b = bytearray(202)
    b[0] = layer
    b[7:9] = struct.pack("<H", comp)
    b[13:21] = _xy(*pos)
    for off in (21, 29, 37):
        b[off:off + 8] = _xy(*size)
    b[45:49] = struct.pack("<i", round(drill * MM))
    b[49] = b[50] = b[51] = shape
    b[102] = 1                                           # Lötstopp nach Regel
    return [bytes([len(name)]) + name.encode(), b"\0", b"", b"\0", bytes(b), b""]


# ------------------------------------------------------------------ Grundbausteine
def test_laengen_mit_einheit():
    assert A.length_mm("1000mil") == pytest.approx(25.4)
    assert A.length_mm("0.5mm") == 0.5
    assert A.length_mm(None, 1.0) == 1.0


def test_textdatensaetze_hintereinander():
    raw = b"".join(struct.pack("<I", len(p)) + p
                   for p in (b"|A=1|B=x\0", b"|LAYER=TOP|X=10mil\0"))
    assert A.text_records(raw) == [{"A": "1", "B": "x"}, {"LAYER": "TOP", "X": "10mil"}]


def test_binaerdatensaetze_mit_unterteilen():
    raw = b"".join(bytes([5]) + struct.pack("<I", len(a)) + a + struct.pack("<I", len(b)) + b
                   for a, b in ((b"xy", b"\x02R1"), (b"z", b"")))
    assert A.binary_records(raw, 2) == [(5, [b"xy", b"\x02R1"]), (5, [b"z", b""])]
    with pytest.raises(A.FormatError):
        A.binary_records(raw[:-3], 2)


def test_bahn_lesen():
    t = A.track(_track(A.TOP, (1, 2), (3, 2), 0.25, comp=7))
    assert t["comp"] == 7 and t["layer"] == A.TOP
    assert t["a"] == pytest.approx((1, 2), abs=1e-5) and t["w"] == pytest.approx(0.25, abs=1e-5)


def test_text_mit_kennzeichen_designator():
    t = A.text(_text(33, 4, (5, 6), "U7A", designator=True))
    assert t["designator"] and not t["comment"] and t["text"] == "U7A" and t["box"] == pytest.approx((2, 1))


def test_pad_mit_name_und_form():
    p = A.pad(_pad(3, "12", (1, 1), (0.6, 1.2)))
    assert p["name"] == "12" and p["comp"] == 3 and p["shape"]["top"] == A.SHAPE_RECT
    assert p["size"]["top"] == pytest.approx((0.6, 1.2), abs=1e-5) and p["mask_manual"] is None


def test_flaeche_mit_ausschnitt():
    props = b"|V7_LAYER=BOTTOM|KIND=0\0"
    outline = [(0, 0), (4, 0), (4, 4), (0, 4)]
    head = bytearray(_head(1, comp=A.NONE16)) + b"\0"     # 14 Byte, Lochzahl folgt
    head += struct.pack("<H", 1) + b"\0\0"
    b = bytes(head) + struct.pack("<I", len(props)) + props + struct.pack("<I", len(outline) - 1)
    for x, y in outline:
        b += b"\0" + _xy(x, y) + _xy(0, 0) + struct.pack("<i", 0) + struct.pack("<dd", 0, 0)
    hole = [(1, 1), (2, 1), (2, 2)]
    b += struct.pack("<I", len(hole)) + b"".join(struct.pack("<dd", x * MM, y * MM) for x, y in hole)
    r = A.region(b)
    assert r["layer"] == A.BOTTOM and len(r["pts"]) == 4
    assert r["holes"][0][1] == pytest.approx((2, 1))


def test_mechanische_lage_ueber_nummer():
    assert A.mech_layer("MECHANICAL5") == A.MECH_LEGACY + 5
    assert A.mech_layer("MECHANICAL19") == A.MECH_BASE + 19
    assert A.mech_layer("TOP") is None


# ------------------------------------------------------------------ Geometrie
def test_viertelbogen_gegen_den_uhrzeigersinn():
    pts = G.arc_points((0, 0), 1, 0, 90)
    assert pts[0] == pytest.approx((1, 0)) and pts[-1] == pytest.approx((0, 1), abs=1e-9)
    assert all(x >= -1e-9 and y >= -1e-9 for x, y in pts)


def test_bogen_ueber_null_grad():
    pts = G.arc_points((0, 0), 1, 270, 90)               # rechte Hälfte
    assert all(x >= -1e-9 for x, _ in pts)


def test_strecken_zum_geschlossenen_zug():
    sq = [[(0, 0), (1, 0)], [(1, 1), (1, 0)], [(1, 1), (0, 1)], [(0, 1), (0, 0)]]
    out = G.chain_segments(sq)
    assert len(out) == 1 and out[0]["closed"] and len(out[0]["pts"]) == 4


def test_offene_strecken_bleiben_offen():
    out = G.chain_segments([[(0, 0), (1, 0)], [(5, 5), (6, 5)]])
    assert len(out) == 2 and not any(o["closed"] for o in out)


def test_textmitte_dreht_mit():
    t = {"p": (0, 0), "box": (4, 2), "rot": 90, "mirror": False}
    x, y = A.text_centre(t)
    assert (x, y) == pytest.approx((-1, 2))


def test_pad_formen():
    assert A.pad_geometry(A.SHAPE_ROUND, 1, 1)["s"] == "round"
    oval = A.pad_geometry(A.SHAPE_ROUND, 2, 1)
    assert oval["s"] == "rect" and oval["r"] == 0.5
    assert A.pad_geometry(A.SHAPE_ROUNDRECT, 2, 1, 50)["r"] == 0.25
    octa = A.pad_geometry(A.SHAPE_OCTAGON, 2, 2)
    assert octa["s"] == "poly" and len(octa["pts"]) == 8
    opening = G.grow(oval, 0.1)
    assert (opening["w"], opening["h"], opening["r"]) == pytest.approx((2.2, 1.2, 0.6))


# ------------------------------------------------------------------ Modell
def _doc(texts=(), tracks=(), pads=(), components=None):
    """Künstliches Dokument: ein Bauteil (Index 0) oben, Lagentypen wie in Altium."""
    return SimpleNamespace(
        components=components or [{"LAYER": "TOP", "X": "0mil", "Y": "0mil",
                                   "ROTATION": "90", "PATTERN": "SOT23",
                                   "SOURCEDESIGNATOR": "U7"}],
        tracks=list(tracks), arcs=[], fills=[], vias=[], regions=[], texts=list(texts),
        pads=list(pads), origin=(0.0, 0.0),
        board_outline=lambda: [(0, 0), (10, 0), (10, 5), (0, 5)],
        mask_expansion=lambda side: (0.1, False),
        layer_kind={61: "AssemblyTop", 71: "CourtyardTop"}.get)


def test_refdes_aus_dem_designator_text_nicht_aus_dem_quellnamen():
    texts = [A.text(_text(33, 0, (1, 1), "U7A", designator=True))]
    comp = A._Builder(_doc(texts)).build()["components"][0]
    assert comp["refdes"] == "U7A" and comp["label"]["text"] == "U7A"
    assert comp["angle"] == 90 and comp["footprint"] == "SOT23"


def test_umriss_assembly_vor_courtyard_sonst_druck():
    asm = A.track(_track(61, (0, 0), (1, 0), 0.1, comp=0))
    court = A.track(_track(71, (0, 0), (2, 0), 0.1, comp=0))
    silk = A.track(_track(33, (0, 0), (3, 0), 0.1, comp=0))
    pick = lambda *t: A._Builder(_doc(tracks=t)).build()["components"][0]["outline"]
    assert pick(court, asm)[0]["pts"][-1] == [1, 0]
    assert pick(court, silk)[0]["pts"][-1] == [2, 0]
    assert pick(silk)[0]["pts"][-1] == [3, 0]


def test_beschriftung_aus_der_assembly_kopie():
    texts = [A.text(_text(33, 0, (1, 1), "U7A", designator=True)),
             A.text(_text(61, 0, (4, 4), ".Designator", box=(2, 2)))]
    label = A._Builder(_doc(texts)).build()["components"][0]["label"]
    assert label["text"] == "U7A" and label["pos"] == [5, 5]


def test_pads_als_pins_und_auf_der_oberflaeche():
    pads = [A.pad(_pad(0, "1", (1, 1), (0.6, 1.2))),
            A.pad(_pad(0, "2", (3, 1), (1.0, 1.0), layer=A.MULTI, shape=A.SHAPE_ROUND,
                       drill=0.5))]
    model = A._Builder(_doc(pads=pads)).build()
    assert [p["num"] for p in model["components"][0]["pins"]] == ["1", "2"]
    top, bottom = model["surface"]["top"]["pads"], model["surface"]["bottom"]["pads"]
    assert len(top) == 2 and len(bottom) == 1 and bottom[0]["drill"] == 0.5
    assert top[0]["open"]["w"] == pytest.approx(0.8)    # Regel: 0,1 mm je Seite
    assert model["silk_outlines"] is False


def test_layouttyp_nach_endung():
    assert build_layout.type_for("Main.PcbDoc") == "altium"
    assert build_layout.type_for("board.pcb") == "pulsonix"
    assert set(build_layout.TYPES) == set(build_layout.FILTERS)


def test_druck_ohne_bauteilumrisse_wenn_das_modell_es_sagt():
    comp = {"refdes": "R1", "side": "top", "pos": [2, 3], "angle": 0, "footprint": "F",
            "outline": [{"pts": [[1, 2], [3, 2]], "closed": False}], "label": None,
            "texts": [], "pins": []}
    empty = {k: [] for k in ("areas", "tracks", "pads", "copper_texts", "mask",
                             "mask_texts", "silk", "silk_texts")}
    model = {"board": [{"pts": [[0, 0], [10, 0], [10, 5], [0, 5]], "closed": True}],
             "components": [comp], "texts": [], "surface": {"top": empty, "bottom": empty}}
    lines = render_layout.render(model, "top", silk=True).count("<path")
    model["silk_outlines"] = False
    assert render_layout.render(model, "top", silk=True).count("<path") == lines - 1


def test_bogen_in_der_kontur_bleibt_auf_dem_kreis():
    pts = G.arc_points((5, 5), 2, 180, 0)
    assert all(math.isclose(math.hypot(x - 5, y - 5), 2) for x, y in pts)
