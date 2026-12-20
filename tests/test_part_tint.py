"""part_tint: Bauteilfärbung als CSS — Befund schlägt Abdeckung, beides einzeln schaltbar."""
import part_tint
from render_l1 import svg_id

COV = {"parts": {"R1": {"covered": True, "worst": None},
                 "R2": {"covered": True, "worst": "WARNUNG"},
                 "R3": {"covered": False, "worst": "FEHLER"},
                 "R4": {"covered": False, "worst": "HINWEIS"},
                 "X1.A": {"covered": True, "worst": None}}}


def test_befund_gewinnt_und_schalter_unabhaengig():
    both = part_tint.part_colors(COV)
    assert both["R1"] == part_tint.COVERED
    assert both["R2"] == part_tint.LEVEL_COLORS["WARNUNG"]       # Befund vor Abdeckung
    assert both["R3"] == part_tint.LEVEL_COLORS["FEHLER"]
    assert "R4" not in both                                      # HINWEIS färbt nicht
    assert part_tint.part_colors(COV, show_findings=False)["R2"] == part_tint.COVERED
    assert set(part_tint.part_colors(COV, show_coverage=False)) == {"R2", "R3"}


def test_css_und_einsetzen():
    css = part_tint.stylesheet(part_tint.part_colors(COV))
    assert f"#{svg_id('X1.A')}{{color:" in css and svg_id("X1.A") == "c-X1_A"
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><g id="c-R1"/></svg>'
    out = part_tint.inject(svg, css)
    assert out.startswith('<svg xmlns') and '<style type="text/css">' in out
    assert part_tint.inject(svg, "") == svg


def test_hintergrund_durchsichtig():
    svg = '<svg viewBox="0 0 1 1">\n<rect x="0" y="0" width="1" height="1" fill="white"/>\n<line/></svg>'
    out = part_tint.transparent_background(svg)
    assert 'fill="white"' not in out and out.endswith("<line/></svg>")
    other = '<svg viewBox="0 0 1 1"><line/><rect fill="white"/></svg>'
    assert part_tint.transparent_background(other) == other          # nur das erste Element
