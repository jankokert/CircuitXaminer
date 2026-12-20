"""pulsonix_ssl: Pins und Wicklungen eines Symbol-Stroms (.ssl)."""
import struct

import paths  # noqa: F401  (Suchpfade)
import pulsonix_ssl as ssl

DOC = b"\x03\x00"


def _string(text):
    return b"\xff\xfe\xff" + bytes([len(text)]) + text.encode("utf-16-le")


def _pin(name, x, y):
    return (b"\x3e\x80" + DOC + bytes(10) + struct.pack("<ii", x, y) + b"\x00"
            + struct.pack("<H", 0x5B) + bytes(20) + _string(name) + bytes(4))


def _point(owner, x, y):
    return struct.pack("<H", owner) + bytes(4) + struct.pack("<ii", x, y) + b"\x00"


def _stream(body, schema=7212):
    decl = b"\xff\xff" + struct.pack("<H", schema)
    return (b"\x04\x00\x00\x00" + decl + b"\x0d\x00CScmSymDesign" + bytes(12)
            + _string("DROSSEL") + bytes(8) + body)


def _symbol(pins):
    decl = b"\xff\xff" + struct.pack("<H", 7212)
    p1, m, p2, p3, p4 = (5_000_000, 5_000_000), (5_500_000, 5_000_000), \
        (6_000_000, 5_000_000), (5_000_000, 6_000_000), (6_000_000, 6_000_000)
    shapes = (decl + b"\x0d\x00CShapeSegment" + _point(0x20, *p1) + _point(0x20, *m)
              + _point(0x20, *p2) + _point(0x24, *p3) + _point(0x24, *p4))
    at = {"1": p1, "2": p2, "3": p3, "4": p4}
    pad = decl + b"\x09\x00CPadArray" + b"\x01\xff\xfe\xff\x00" + DOC + b"".join(
        _pin(n, *at[n]) for n in pins)
    return _stream(shapes + pad)


def test_windings_from_shapes():
    sym = ssl.read_symbol(_symbol(["1", "2", "3", "4"]))
    assert sym["name"] == "DROSSEL"
    assert [p["name"] for p in sym["pins"]] == ["1", "2", "3", "4"]
    assert sym["windings"] == [["1", "2"], ["3", "4"]]


def test_no_windings_when_a_pin_is_alone():
    sym = ssl.read_symbol(_symbol(["1", "2", "3"]))
    assert sym["windings"] is None                     # Pin 3 ohne Gegenstück


def test_unchecked_schema():
    assert ssl.read_symbol(_stream(b"", schema=6000))["unread"] is True
