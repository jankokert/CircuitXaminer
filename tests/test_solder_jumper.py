"""Lötbrücke: Zustand aus der Konvention (jumper_closed_regex), Symbole zwei- und dreipolig."""
import conventions
import render_l1
import symbol_lib


def _pins(*pts):
    return [{"pin": str(i + 1), "grid": list(p)} for i, p in enumerate(pts)]


def _sj3(closed=None, pins=((0, 0), (4, 4), (8, 0))):
    return {"refdes": "SJ1", "kind": "MECH", "device_subtype": "solder_jumper",
            "pins": _pins(*pins), "bbox_grid": [0, 0, 8, 4], "jumper_closed": closed}


def test_zustand_aus_dem_bauteilnamen():
    conv = conventions.Conventions(
        {"jumper_closed_regex": r"_Closed\((?P<a>\d+)-(?P<b>\d+)\)"})
    three = _pins((0, 0), (4, 4), (8, 0))
    assert conv.jumper_closed("Lib:SJ2W_Closed(1-2)", three) == [["1", "2"]]
    assert conv.jumper_closed("Lib:SJ2W_Closed(2-3)", three) == [["2", "3"]]
    assert conv.jumper_closed("Lib:SJ2W_Closed(4-5)", three) is None    # Pins gibt es nicht
    assert conv.jumper_closed("Lib:SJ", three[:2]) is None              # offen


def test_zustand_ohne_gruppen_gilt_fuer_den_zweipol():
    conv = conventions.Conventions({"jumper_closed_regex": r"_CLOSED$"})
    assert conv.jumper_closed("SJ_CLOSED", _pins((0, 0), (4, 0))) == [["1", "2"]]
    assert conv.jumper_closed("SJ_CLOSED", _pins((0, 0), (4, 0), (8, 0))) is None


def test_ohne_regel_kein_zustand():
    assert conventions.Conventions({}).jumper_closed("SJ_Closed(1-2)", _pins((0, 0))) is None


def test_dreipol_ist_loetbruecke_nicht_kasten():
    c = _sj3()
    assert render_l1.is_solder_jumper(c)
    svg = "".join(render_l1.component_svg(c, set()))
    assert svg.count("<polygon") == 3                    # zwei D-Pads + Mittel-Pad
    assert ">SJ1<" in svg


def test_dreipol_gebrueckt_zeichnet_steg_auf_der_richtigen_seite():
    open_ = render_l1.solder_jumper3_symbol(_sj3())
    closed = render_l1.solder_jumper3_symbol(_sj3([["1", "2"]]))
    assert len(closed) == len(open_) + 1
    bridge = closed[-2]                                  # Steg vor der Beschriftung
    xs = [float(p.split(",")[0]) for p in bridge.split('points="')[1].split('"')[0].split()]
    assert max(xs) < 4                                   # Pin 1 liegt links (x = 0)


def test_dreipol_mittelpin_seitlich_versetzt_ein_linienzug():
    svg = "".join(render_l1.solder_jumper3_symbol(_sj3(pins=((0, 0), (6, 4), (8, 0)))))
    assert "<polyline" in svg and 'stroke-linejoin="miter"' in svg


def test_zweipol_gebrueckt_aus_der_bibliothek():
    c = {"refdes": "SJ2", "kind": "MECH", "device_subtype": "solder_jumper",
         "pins": _pins((0, 0), (0, 8)), "bbox_grid": [-1, 0, 1, 8]}
    assert symbol_lib.match(c)["name"] == "solder_jumper"
    c["jumper_closed"] = [["1", "2"]]
    assert symbol_lib.match(c)["name"] == "solder_jumper_closed"
    c["pins"] = _pins((0, 0), (0, 4))                    # jeder Pinabstand
    assert symbol_lib.match(c)["name"] == "solder_jumper_closed"
