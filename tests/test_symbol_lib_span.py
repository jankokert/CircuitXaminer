"""Symbolbibliothek: ein Grundsymbol je Bauteilart — Körper fest, Anschlussbeine variabel."""
import re

import symbol_lib


def _r(span, kind="R"):
    return {"refdes": "R1", "kind": kind, "pins": [{"pin": "1", "grid": [0, 0]},
                                                   {"pin": "2", "grid": [0, span]}]}


def _rect(svg):
    m = re.search(r'<rect[^>]*height="([\d.]+)"', svg)
    return float(m.group(1))


def _scaled(svg):
    return re.search(r'<g transform="matrix\(([\d.]+) 0 0 \1 ', svg)


def test_widerstand_gleich_lang_bei_jedem_abstand():
    for span in (6, 8, 14):
        svg = symbol_lib.place(_r(span))
        assert _rect(svg) == 5.4 and not _scaled(svg), span


def test_anschlussbeine_bis_zum_pin():
    svg = symbol_lib.place(_r(14))
    # Kanonische Mitte (0,4) liegt auf der realen Mitte (0,7): Anker bei (0,-3) und (0,11)
    assert 'y1="-3"' in svg and 'y2="11"' in svg


def test_zu_kurz_koerper_schrumpft_gleichmaessig():
    m = _scaled(symbol_lib.place(_r(4)))
    assert m and 0.4 < float(m.group(1)) < 1.0
