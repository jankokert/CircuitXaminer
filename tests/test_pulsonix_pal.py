"""Pulsonix-Part-Library (.pal): Bauteil-Body und Kopf aus Byte-Strömen lesen.

Der Body ist ein echter Strom (Doppeldiode, Schema 5916: zwei Gatter, Footprint,
Kennbuchstabe); der Kopf wird hier im neuen String-Format (UTF-16) zusammengesetzt."""
import os
import struct
import sys

_SCH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "capabilities", "schematic")
if _SCH not in sys.path:
    sys.path.insert(0, _SCH)

import pulsonix_pal as P  # noqa: E402

DUAL_DIODE = bytes.fromhex(
    "ffff1c1709004350617274426f6479000000000000000000000000ffff1c170c0043506172745265704c6973"
    "740600ffff1c170800435061727452657006000000000000000000000000ffff1c170a004347617465417272"
    "61790a00ffff1c17050043476174650a00000000000000000000000161ffff1c170f00434c69624974656d52"
    "65664c6973740e00ffff1c170b00434c69624974656d5265660e00000000000000000000000444494f310000"
    "00000000000000000000000000000000000000000000000000000000000000000000ffff1c170c0043506172"
    "7450696e4c6973740e00ffff1c170800435061727450696e0e00000000000000000000000141013100013101"
    "3100000000000015800e0000000000000000000000034b2f4101330001320133000000000000000000000000"
    "000000000d800a000000000000000000000001620f80180011801800000000000000000000000444494f3100"
    "0000000000000000000000000000000000000000000000000000000000000000000000138018001580180000"
    "000000000000000000034b2f41013300013101330000000000001580180000000000000000000000014b0132"
    "000132013200000000000000000000000000000000000000000000000000000e5363686f74746b792d44696f"
    "64650f80060011800600000000000000000000000f534f5432335f544f2d3233362d41420000000000000000"
    "0000000000000000000000000000000000000000000000000000000001560300000000000000ffff1c171000"
    "4350696e547970654e616d654c6973740000000000000000")


def test_body_zwei_gatter_footprint_kennbuchstabe():
    body = P.read_body(DUAL_DIODE)
    assert body["schema"] == 5916 and body["gates"] == ["a", "b"]
    assert body["pins"] == [["a", "DIO1", "1", "1", "A"], ["a", "DIO1", "2", "3", "K/A"],
                            ["b", "DIO1", "1", "3", "K/A"], ["b", "DIO1", "2", "2", "K"]]
    assert body["description"] == "Schottky-Diode"
    assert body["footprints"] == ["SOT23_TO-236-AB"]
    assert body["name_stem"] == "V" and body["pin_count"] == 3
    assert body["part_type"] == "Normal"


def test_reste_einer_aelteren_fassung_werden_nicht_gelesen():
    # Hinter dem Ende des Bauteils kann der Strom Bytes einer älteren Fassung tragen
    junk = DUAL_DIODE[DUAL_DIODE.find(b"\x15\x80\x18\x00"):] * 2
    body = P.read_body(DUAL_DIODE + junk)
    assert len(body["pins"]) == 4 and body["footprints"] == ["SOT23_TO-236-AB"]
    assert body["pin_count"] == 3


def _s(text):                                            # String im neuen Format
    return b"\xff\xfe\xff" + bytes([len(text)]) + text.encode("utf-16-le")


def _head(name, attrs, when):
    """Namens-Strom im neuen Format: Attribute, Name, Zeit (FILETIME), Benutzer."""
    out = b"\x03\x80" + struct.pack("<H", 7212) + b"\x00" * 4 + b"\xff\xff" \
        + struct.pack("<H", 7212) + b"\x0f\x00CAttributeArray"
    for i, (k, v) in enumerate(attrs.items()):
        out += _s(k) + struct.pack("<I", 0x3D + i) + b"\x03\x00\x00\x00\x0a\x00\x00\x00" \
            + _s("") + b"\x03\x00" + _s(v) + b"\x00\x00"
    ft = struct.pack("<Q", int((when + 11644473600) * 1e7))
    out += b"\xff\xff" + struct.pack("<H", 7212) + b"\x13\x00CAttributeNameArray" + b"\x00" * 16
    return out + _s(name) + _s("") + ft + _s("anwender") + _s("anwender") + _s("") + ft


def test_kopf_attribute_name_und_speicherzeit():
    import datetime as dt
    when = dt.datetime(2026, 5, 4, 12, 30, 0).timestamp()
    a = _head("TEIL_A", {"<Part Family>": "Dioden", "Value": "X1", "Artikelnummer": "123\r\n123"},
              when)
    head = P.read_head(a)
    assert head["name"] == "TEIL_A" and head["saved"] == "04.05.2026 12:30:00"
    assert head["attributes"] == {"<Part Family>": "Dioden", "Value": "X1",
                                  "Artikelnummer": "123\r\n123"}
    part = P.read_part({"TEIL_A": a, "[\x01Part Body]": DUAL_DIODE})
    assert part["family"] == "Dioden" and part["value_raw"] == "X1"
    # Stromnamen tragen „/“ als Tabulator; ab 32 Zeichen gilt der Name aus dem Kopf
    assert P.read_part({"TEIL\tB": a})["part_name"] == "TEIL/B"
    assert P.read_part({"@@abcdef": a})["part_name"] == "TEIL_A"
    assert P._first_line("123\r\n123") == "123"
