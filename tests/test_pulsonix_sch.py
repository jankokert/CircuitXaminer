"""Pulsonix-Reader: Grundbausteine des CArchive-Formats an synthetischen Bytes."""
import struct

import pulsonix_sch as ps
from build_l1_pulsonix import edif_xy, style_token

DECL = b"\xff\xff" + struct.pack("<H", 0x1C8C)


def s(text):
    return b"\xff\xfe\xff" + bytes([len(text)]) + text.encode("utf-16-le")


def archive(data):
    a = ps._Archive(data, 0x1C8C)
    a.map = [None, {"_c": "Document", "_i": 1}]
    return a


def test_string_and_long_string():
    long = "x" * 300
    data = s("R93") + b"\xff\xfe\xff\xff" + struct.pack("<H", 300) + long.encode("utf-16-le")
    a = archive(data)
    assert a.s() == "R93"
    assert a.s() == long


def test_class_decl_tag_and_backref():
    # neue Klasse CVariant + Objekt, dann zweites Objekt per Klassen-Tag, dann Rückverweis
    name = b"CVariant"
    obj = struct.pack("<H", 1) + b"\x00" * 10 + s("V1") + s(".00")
    data = (DECL + struct.pack("<H", len(name)) + name + obj
            + struct.pack("<H", 0x8000 | 2) + obj.replace("V1".encode("utf-16-le"), "V2".encode("utf-16-le"))
            + struct.pack("<H", 3) + b"\x00\x00")
    a = archive(data)
    v1, v2, ref, null = a.obj(), a.obj(), a.obj(), a.obj()
    assert (v1["_c"], v1["_i"], v1["name"]) == ("CVariant", 3, "V1")
    assert (v2["_i"], v2["name"]) == (4, "V2")
    assert ref is v1 and null is None
    assert a.map[2] == ("class", "CVariant")


def _variant_list(names, current):
    """CVariantList des Dokuments: Besitzer (Rückverweis aufs Dokument), Varianten, Ende,
    dahinter der Verweis (u32) auf die aktive Variante."""
    ln, vn = b"CVariantList", b"CVariant"
    data = DECL + struct.pack("<H", len(ln)) + ln + struct.pack("<H", 1)
    for i, n in enumerate(names):
        head = (DECL + struct.pack("<H", len(vn)) + vn) if i == 0 else struct.pack("<H", 0x8000 | 4)
        data += head + struct.pack("<H", 1) + b"\x00" * 10 + s(n) + s(".00")
    return data + b"\x00\x00" + struct.pack("<I", current)


def _doc_of(a):
    doc = ps.PulsonixDoc.__new__(ps.PulsonixDoc)
    doc._a, doc.objects = a, a.map
    return doc


def test_current_variant():
    # Objekte: 2 Klasse Liste, 3 Liste, 4 Klasse Variante, 5 und 6 Varianten
    a = archive(_variant_list(["Master", "1177696"], 6))
    lst = a.obj()
    assert [v["name"] for v in lst["items"]] == ["Master", "1177696"]
    assert _doc_of(a).current_variant() == "1177696"


def test_current_variant_ohne_varianten():
    a = archive(DECL + struct.pack("<H", 12) + b"CVariantList" + struct.pack("<H", 1) + b"\x00\x00")
    a.obj()
    assert _doc_of(a).current_variant() is None


def test_segments_with_arc():
    name = b"CShapeSegment"
    pt = lambda x, y, kind: struct.pack("<HIiiB", 5, 0, x, y, kind)
    data = (struct.pack("<I", 2) + DECL + struct.pack("<H", len(name)) + name
            + pt(0, 0, 0) + pt(1000, 0, 1) + bytes([0, 1]) + struct.pack("<i", 18000000))
    pts = archive(data).segments()
    assert pts[0] == {"x": 0, "y": 0}
    assert pts[1]["arc"] == 180.0 and pts[1]["arc_dir"] == 0       # erstes Byte = Richtung


def test_leiterbahn_bogen_vor_dem_segmentstil():
    name = b"CTrackSegment"
    pt = lambda x, y, kind: struct.pack("<HIiiB", 5, 0, x, y, kind)
    data = (struct.pack("<I", 2) + DECL + struct.pack("<H", len(name)) + name
            + pt(0, 0, 1) + bytes([1, 1]) + struct.pack("<i", 9000000) + struct.pack("<H", 0x408)
            + pt(1000, 0, 0) + struct.pack("<H", 0))
    pts = archive(data).segments(track=True)
    assert (pts[0]["arc_dir"], pts[0]["arc"], pts[0]["style"]) == (1, 90.0, 0x408)
    assert pts[1] == {"x": 1000, "y": 0}


def test_units_and_style_token():
    assert edif_xy(26968000, 29009000) == (1061732, 1142087)     # R93 in Board A
    assert style_token("Symbol Outlines") == "SYMBOL_32_OUTLINES"
    assert style_token("Galv.Iso") == "GALV_46_ISO"


# ------------------------------------------------------------------ Pipeline-Anbindung
def _project(tmp_path, inputs):
    x = tmp_path / "xaminer"
    x.mkdir()
    (x / "project.cix").write_text("inputs:\n" + "".join(f"  {k}: \"{v}\"\n" for k, v in inputs.items()),
                                   encoding="utf-8")
    return str(x)


def test_schematic_format_aus_cad_system_und_endung(tmp_path):
    import schematic_source
    from check_project import load_project
    (tmp_path / "a.edf").write_bytes(b"x")
    proj = load_project(_project(tmp_path, {"schematic": "../a.edf", "cad_type": "pulsonix",
                                            "bom_report": ""}))
    assert proj["cad_type"] == "pulsonix" and proj["schematic_format"] == "edif"
    assert schematic_source.type_of(proj["schematic"]) == "edif"
    assert schematic_source.format_for("pulsonix", "x.sch") == "pulsonix"
    assert schematic_source.format_for("kicad", "x.kicad_pro") == "kicad"


def test_attribut_report_nur_beim_edif(tmp_path):
    from check_project import load_project
    (tmp_path / "a.sch").write_bytes(b"x")
    proj = load_project(_project(tmp_path, {"schematic": "../a.sch", "cad_type": "pulsonix",
                                            "bom_report": "../fehlt.csv"}))
    assert proj["bom_report"] is None and proj["bom_report_unused"] == "../fehlt.csv"
    assert proj["missing"] == []                                  # wird nicht verlangt


def test_cad_system_fehlt_oder_unbekannt(tmp_path):
    import pytest
    from check_project import load_project, ProjectError
    (tmp_path / "a.sch").write_bytes(b"x")
    with pytest.raises(ProjectError, match="fehlt"):
        load_project(_project(tmp_path, {"schematic": "../a.sch"}))
    x2 = tmp_path / "k"
    x2.mkdir()
    with pytest.raises(ProjectError, match="unbekannt"):
        load_project(_project(x2, {"schematic": "../a.sch", "cad_type": "xyz"}))
    x3 = tmp_path / "alt"
    x3.mkdir()
    with pytest.raises(ProjectError, match="durch cad_type ersetzt"):
        load_project(_project(x3, {"schematic": "../a.sch", "schematic_type": "pulsonix"}))


def test_schematic_input_fehlt(tmp_path):
    from check_project import load_project
    proj = load_project(_project(tmp_path, {"schematic": "../fehlt.sch",
                                            "cad_type": "pulsonix"}), require=False)
    assert [m["key"] for m in proj["missing"]] == ["schematic"]


def test_net_sort_key_wie_edif():
    from checklib import net_sort_key, AUTO_NET
    assert net_sort_key("$257") == "N00257" == net_sort_key("N00257")
    assert sorted(["$257", "3V3", "VDD"], key=net_sort_key) == ["3V3", "$257", "VDD"]
    assert AUTO_NET.match("$2670") and AUTO_NET.match("N02670") and not AUTO_NET.match("N1")


def test_port_richtung_aus_symbolgrafik():
    # Port-/Versorgungssymbol zeigt vom Anschluss zur Mitte seiner Grafik — auch direkt
    # am Bus, wo keine Leitung eine Richtung verrät
    from build_l1_pulsonix import _body_center
    from build_l1_edif import cardinal
    G = lambda x, y: [x, -y]
    si = {"shapes": {"items": [{"pts": [{"x": 10, "y": 1}, {"x": 20, "y": -1}]}]}}
    cx, cy = _body_center(si, G)
    assert cardinal(cx - 0, cy - 0) == "right"
    assert _body_center({"shapes": None}, G) is None


def test_counter_before_dib_list_is_no_object_start():
    """Vor CDibList steht ein Zähler; Null-Byte + Zähler kann wie ein Klassen-Tag aussehen."""
    import types
    decl = b"\xff\xff\x8c\x1c"
    head = b"\x00" * 6 + b"\x00\x00\x00\x00\x83\x75\x00\x00"
    doc = ps.PulsonixDoc.__new__(ps.PulsonixDoc)
    doc._a = types.SimpleNamespace(d=head + decl + b"\x08\x00CDibList", decl=decl)
    assert list(doc._doc_fields()) == list(range(6, 14))
    doc._a.d = b"\x00" * 16
    assert not doc._doc_fields()
