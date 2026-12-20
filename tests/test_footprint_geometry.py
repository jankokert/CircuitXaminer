"""Zelle im Layout gegen die Sollage des Gehäuses (capabilities/checks/footprint_geometry.py)."""
import math

import footprint_geometry as fg


def _place(local, pos=(50.0, 30.0), angle=0.0, bottom=False):
    """Pads einer Zelle (lokal, von oben) wie im Layout-Modell platzieren."""
    out = []
    a = math.radians(angle)
    for num, (x, y) in local:
        x, y = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
        if bottom:
            x = -x
        out.append({"num": num, "pos": [pos[0] + x, pos[1] + y]})
    return out


SOT89 = [("1", (-1.5, 0)), ("2", (0, 0)), ("3", (1.5, 0)), ("4", (0, 3.75))]


def test_sot89_richtig_in_allen_lagen():
    for ang in (0, 90, 180, 270, 45):
        for bottom in (False, True):
            r = fg.evaluate("SOT89", None, _place(SOT89, angle=ang, bottom=bottom),
                            "bottom" if bottom else "top", ang)
            assert r["status"] == "ok", (ang, bottom, r)
            assert r["terminals"] == {"1": "1", "2": "2", "3": "3", "4": "tab"}


def test_sot89_aus_dem_layout():
    """Lage wie im Anlassfall: Unterseite, 90°, Lasche links."""
    pads = [{"num": "1", "pos": [62.6, 37.65]}, {"num": "2", "pos": [62.6, 36.15]},
            {"num": "3", "pos": [62.6, 34.65]}, {"num": "4", "pos": [58.85, 36.15]}]
    assert fg.evaluate("SOT89", None, pads, "bottom", 90.0)["status"] == "ok"


def test_sot89_spiegelverkehrt_und_falsches_raster():
    mirrored = [("3", (-1.5, 0)), ("2", (0, 0)), ("1", (1.5, 0)), ("4", (0, 3.75))]
    assert fg.evaluate("SOT89", None, _place(mirrored), "top")["status"] == "mirrored"
    wide = [("1", (-1.9, 0)), ("2", (0, 0)), ("3", (1.9, 0)), ("4", (0, 3.75))]
    r = fg.evaluate("SOT89", None, _place(wide), "top")
    assert r["status"] == "geometry" and "neben der Sollage" in r["text"]


def test_sot23_nummerierung():
    ok = [("1", (-0.95, -1.1)), ("2", (0.95, -1.1)), ("3", (0, 1.1))]
    assert fg.evaluate("SOT23", 3, _place(ok, angle=180), "top", 180)["status"] == "ok"
    swapped = [("1", (-0.95, -1.1)), ("3", (0.95, -1.1)), ("2", (0, 1.1))]
    r = fg.evaluate("SOT23", 3, _place(swapped), "top")
    assert r["status"] == "numbering" and "Pad 3 an Pin 2" in r["text"]


def _soic(n, pitch=1.27, span=5.4, ep=False):
    h = n // 2
    out = [(str(k), ((k - (h + 1) / 2) * pitch, -span / 2)) for k in range(1, h + 1)]
    out += [(str(h + k), (((h + 1) / 2 - k) * pitch, span / 2)) for k in range(1, h + 1)]
    if ep:
        out.append((str(n + 1), (0, 0)))
    return out


def test_soic_raster_pinzahl_mittelpad():
    assert fg.evaluate("SOIC", 8, _place(_soic(8), angle=90), "top", 90)["status"] == "ok"
    r = fg.evaluate("SOIC", 8, _place(_soic(8, ep=True)), "bottom")
    assert r["status"] == "mirrored"                   # Unterseite, aber nicht gespiegelt
    r = fg.evaluate("SOIC", 8, _place(_soic(8, ep=True), bottom=True), "bottom")
    assert r["status"] == "ok" and "Mittelpad" in r["text"]
    assert fg.evaluate("SOIC", 8, _place(_soic(8, pitch=0.65)), "top")["status"] == "geometry"
    r = fg.evaluate("SOIC", 14, _place(_soic(8)), "top")
    assert r["status"] == "geometry" and "8 Pads" in r["text"]


def test_ausgesparte_anschluesse():
    """Hochvolt-DFN: oben zwei Pads im dreifachen Raster, unten vier."""
    pads = [("1", (-0.975, 1.5)), ("2", (0.975, 1.5)), ("3", (0.975, -1.5)),
            ("4", (0.325, -1.5)), ("5", (-0.325, -1.5)), ("6", (-0.975, -1.5)), ("7", (0, 0))]
    r = fg.evaluate("NOLEAD", 6, _place(pads, angle=155, bottom=True), "bottom", 155)
    assert r["status"] == "irregular"
    assert "2+4" in r["text"] or "4+2" in r["text"]


def test_qfn_gegen_uhrzeigersinn():
    m, p, e = 4, 0.5, 1.5
    c = (m + 1) / 2
    pads = [(str(k), (-e, (c - k) * p)) for k in range(1, m + 1)]
    pads += [(str(m + k), ((k - c) * p, -e)) for k in range(1, m + 1)]
    pads += [(str(2 * m + k), (e, (k - c) * p)) for k in range(1, m + 1)]
    pads += [(str(3 * m + k), ((c - k) * p, e)) for k in range(1, m + 1)]
    pads.append(("17", (0, 0)))
    assert fg.evaluate("QFN", 16, _place(pads, angle=270), "top", 270)["status"] == "ok"
    assert fg.evaluate("NOLEAD", 16, _place(pads), "top")["status"] == "ok"


def test_ohne_sollage():
    assert fg.evaluate("BGA", 169, _place(SOT89), "top")["status"] == "unknown"
    assert fg.evaluate(None, None, [], "top")["status"] == "unknown"
