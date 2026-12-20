"""pulsonix_pfl: Pads und Befestigungsbohrungen eines Footprint-Stroms (.pfl)."""
import struct

import paths  # noqa: F401  (Suchpfade)
import pulsonix_pfl as pfl

DOC = b"\x03\x00"                        # Besitzer: das Dokument (Objekt 3)


def _string(text):
    return b"\xff\xfe\xff" + bytes([len(text)]) + text.encode("utf-16-le")


def _pad(tag, name, x, y, style):
    return (bytes([tag, 0x80]) + DOC + bytes(10) + struct.pack("<ii", x, y) + b"\x00"
            + struct.pack("<H", style) + bytes(18) + b"\x75\x00" + _string(name) + bytes(4))


def _attr(name, x, y):
    """Attribut mit derselben Gestalt wie ein Pad, aber anderer Klasse."""
    return (b"\xb4\x80" + DOC + bytes(10) + struct.pack("<ii", x, y) + b"\x00"
            + struct.pack("<H", 0x20) + bytes(18) + b"\x10\x00" + _string(name) + bytes(4))


def _stream(schema, body):
    decl = b"\xff\xff" + struct.pack("<H", schema)
    head = (b"\x01\x00\x00\x00" + decl + b"\x0d\x00CPcbSymDesign" + bytes(12)
            + _string("STECKER_1") + bytes(8))
    return head + body


def _list(schema, name, items):
    decl = b"\xff\xff" + struct.pack("<H", schema)
    return decl + struct.pack("<H", len(name)) + name.encode() + DOC + b"".join(items) + bytes(2)


def test_pads_and_holes():
    hole = (b"\x1d\x80" + DOC + bytes(10) + struct.pack("<ii", 50_000_000, 50_508_000)
            + b"\x00" + struct.pack("<H", 0x6A) + bytes(20))
    body = (_attr("Toleranz", 50_100_000, 50_000_000)
            + _list(7056, "CMountingHoleList", [hole])
            + _list(7056, "CPadArray", [_pad(0x3D, "1", 50_000_000, 50_000_000, 0x6A),
                                        _pad(0x3D, "10", 50_254_000, 50_000_000, 0x6A)]))
    fp = pfl.read_footprint(_stream(7056, body))
    assert fp["name"] == "STECKER_1"
    assert [(p["name"], p["x"], p["y"], p["style"]) for p in fp["pads"]] == [
        ("1", 500.0, 500.0, 0x6A), ("10", 502.54, 500.0, 0x6A)]
    assert fp["holes"] == [{"x": 500.0, "y": 505.08, "style": 0x6A}]


def test_unchecked_schema_not_read():
    fp = pfl.read_footprint(_stream(5765, b""))
    assert fp == {"name": "STECKER_1", "schema": 5765, "unread": True}
    assert pfl.read_footprint(b"\x00" * 40) is None
