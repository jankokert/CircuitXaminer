"""Symbolmaßstab je Projekt und Beschriftungslage aus dem CAD (KiCad-Felder)."""
import kicad_sch as K
import render_l1
import symbol_lib


def _r(span, ref="R1"):
    return {"refdes": ref, "kind": "R", "value_display": "10k", "value_rkm": "10k",
            "pins": [{"pin": "1", "grid": [0, 0]}, {"pin": "2", "grid": [span, 0]}]}


def test_massstab_aus_dem_haeufigsten_widerstand():
    assert render_l1.project_symbol_scale([{"components": [_r(8), _r(8), _r(6)]}]) == 1.0
    assert render_l1.project_symbol_scale([{"components": [_r(6), _r(6), _r(8)]}]) == 0.75
    assert render_l1.project_symbol_scale([{"components": [_r(2), _r(2)]}]) == render_l1.SYMBOL_SCALE_MIN
    assert render_l1.project_symbol_scale([{"components": []}]) == 1.0


def test_verkleinerter_koerper_behaelt_die_leitungsstaerke():
    svg = symbol_lib._keep_strokes('<line stroke-width="0.3"/><line stroke-width="0.6"/>', 0.75)
    assert 'stroke-width="0.4"' in svg                 # 0,3 bleibt nach der Skalierung 0,3
    assert 'stroke-width="0.6"' in svg                 # Platte schrumpft mit: 0,6 · 0,75 = 0,45


def _prop(x, y, ang, justify=()):
    return {"value": "X", "at": (x, y, ang), "hide": False, "justify": list(justify), "size": 1.27}


def test_kicad_feld_im_gedrehten_symbol():
    # Doppeldiode, Symbol 270° gespiegelt, Feld 90° linksbündig: KiCad zeigt es waagerecht,
    # vom Anker nach rechts laufend
    sym = {"angle": 270, "mirror": "x"}
    pos, vertical, h, v, size = K.field_text(_prop(193.75, 372.19, 90, ["left"]), sym)
    assert (vertical, h, v) == (False, "start", "middle")
    # Kondensator ungedreht, Feld 90° linksbündig: senkrecht, von unten nach oben
    assert K.field_text(_prop(36.6, 225.3, 90, ["left"]), {"angle": 0, "mirror": None})[1:4] == \
        (True, "start", "middle")
    # 180° gedreht, Feld 0° linksbündig: lesbar bleibt es, wächst aber nach links
    assert K.field_text(_prop(0, 0, 0, ["left"]), {"angle": 180, "mirror": None})[1:4] == \
        (False, "end", "middle")
    hidden = dict(_prop(0, 0, 0), hide=True)
    assert K.field_text(hidden, {"angle": 0, "mirror": None}) is None


def test_cad_beschriftung_ersetzt_die_eigene():
    c = _r(8)
    c["labels"] = {"refdes": {"pos": [20, 30], "vertical": False, "anchor": "start",
                              "valign": "middle", "size": 1.0}, "value": None}
    svg = "".join(render_l1.component_svg(c, set()))
    assert svg.count(">R1<") == 1 and 'x="20"' in svg   # nur die CAD-Lage
    assert ">10k<" not in svg                           # im CAD verborgener Wert bleibt weg
    box = render_l1.two_pin_label_box(c)
    assert box[0] == 20                                 # Platzbedarf an der CAD-Lage


def test_kasten_mit_cad_beschriftung_ohne_eigenen_refdes():
    c = {"refdes": "X1", "kind": "CONN", "part": "CON3", "value_display": "CON3", "bbox_grid": [-2, 2, 0, 6],
         "pins": [{"pin": str(i), "pin_name": "", "grid": [0, 2 * i]} for i in (1, 2, 3)],
         "labels": {"refdes": {"pos": [0, -2], "vertical": False, "anchor": "middle",
                               "valign": "middle", "size": 1.2}, "value": None}}
    svg = "".join(render_l1.component_svg(c, set()))
    assert svg.count(">X1<") == 1                       # nur die CAD-Beschriftung


def test_unbestuecktes_bauteil_blass():
    c = _r(8)
    assert "opacity" not in render_l1.component_group(c, ["<line/>"])
    c["dnp"] = True
    g = render_l1.component_group(c, ["<line/>"])
    assert f'opacity="{render_l1.STYLE["dnp_opacity"]}"' in g and 'class="dnp"' in g
