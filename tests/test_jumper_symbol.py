"""Steckbrücke: Erkennung über die Konvention, Gatterpaar und 2-Pol im Renderer."""
import conventions
import render_l1


def _gate(ref, base, pin, bbox):
    return {"refdes": ref, "refdes_base": base, "kind": "MECH", "device_subtype": "jumper",
            "pins": [{"pin": "1", "grid": list(pin)}], "bbox_grid": bbox}


def _pair():
    return [_gate("J19.1", "J19", (13, -101), [13, -102, 17, -100]),
            _gate("J19.2", "J19", (13, -98), [13, -99, 17, -97])]


def test_nur_mech_ist_jumper():
    conv = conventions.Conventions({"device_subtype": [
        {"part_regex": "(?:^|_)2PLG_", "kind": "MECH", "subtype": "jumper"}]})
    assert conv.subtype_of("2PLG_1x2_RM2.54_THT", [], "MECH") == "jumper"
    assert conv.subtype_of("JUMPER_2PLG_1x2", [], "MECH") == "jumper"
    assert conv.subtype_of("2PLG_1x2_RM2.54_THT", [], "CONN") is None   # RefDes X
    assert conv.subtype_of("12PLG_2REI_2RM54", [], "MECH") is None


def test_gatterpaar_eine_beschriftung():
    comps = _pair()
    mates = render_l1.jumper_mates({"components": comps})
    assert mates == {"J19.1": ((13, -98), True), "J19.2": ((13, -101), False)}
    first = "".join(render_l1.jumper_symbol(comps[0], *mates["J19.1"]))
    second = "".join(render_l1.jumper_symbol(comps[1], *mates["J19.2"]))
    assert ">J19<" in first and "<text" not in second
    assert comps[0]["body_grid"][2] > 13                # Bügel zeigt vom Pin weg nach rechts


def test_gatter_ohne_partner_bleibt_kasten():
    assert render_l1.jumper_mates({"components": _pair()[:1]}) == {}


def test_gatter_gegenlaeufig_bleibt_kasten():
    a, b = _pair()
    b["pins"][0]["grid"], b["bbox_grid"] = [40, -98], [36, -99, 40, -97]   # zeigt nach links
    assert render_l1.jumper_mates({"components": [a, b]}) == {}


def test_zweipol_buegel_nach_oben():
    c = {"refdes": "J27", "kind": "MECH", "device_subtype": "jumper",
         "bbox_grid": [79, -130, 87, -130],
         "pins": [{"pin": "1", "grid": [87, -130]}, {"pin": "2", "grid": [79, -130]}]}
    svg = "".join(render_l1.component_svg(c, set()))
    assert svg.count("<circle") == 2 and ">J27<" in svg
    assert c["body_grid"][1] < -130 - render_l1.JUMPER_R
