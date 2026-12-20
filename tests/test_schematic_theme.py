"""schematic_theme: dunkler Schaltplan durch Umfärben im Speicher, Schalter hält ihn weiß."""
import schematic_theme as st


def test_farben_ersetzt_fremde_bleiben():
    svg = ('<svg><rect fill="white"/><g color="#111"><line stroke="currentColor"/>'
           '<text fill="#1a3a6b">R1</text><line stroke="#1f77b4"/></g></svg>')
    out = st.darken(svg)
    assert f'fill="{st.BG_DARK}"' in out and 'color="#d8dadd"' in out
    assert 'fill="#8fb4ec"' in out
    assert 'stroke="currentColor"' in out and 'stroke="#1f77b4"' in out   # unverändert


def test_folgt_app_design_ausser_schalter(monkeypatch):
    assert st.active(True) and not st.active(False)
    monkeypatch.setattr(st, "SCHEMATIC_ALWAYS_WHITE", True)
    assert not st.active(True)

