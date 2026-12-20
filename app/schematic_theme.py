"""
schematic_theme.py - Der Schaltplan im dunklen Design, ohne neu zu rendern.

Der Schaltplan folgt dem App-Design (Ansicht ▸ Dunkles Design, theme.py). Die SVGs auf
der Platte bleiben hell; beim Laden ersetzt `darken` die Farben des Renderers (render_l1.
STYLE, render_layout.STYLE) nach der Tabelle `DARK` — dieselbe Stelle, an der auch die Bauteilfärbung
(part_tint) einsetzt. Farben, die hier nicht stehen (Domänenfarben des ExBD, tab10),
sind mittelsatt und bleiben, wie sie sind.

Compile-Schalter `SCHEMATIC_ALWAYS_WHITE` (app/options.py): True = der Schaltplan bleibt
auch im dunklen App-Design schwarz auf weiß (z.B. zum Vergleich mit dem PDF).
"""
import re

SCHEMATIC_ALWAYS_WHITE = False

BG_DARK = "#1e1f22"                       # wie die Basisfläche der dunklen Palette (theme.py)

# Helle Renderer-Farbe -> dunkle Entsprechung. Linien hellgrau statt reinweiß (flimmert
# nicht), Beschriftungen in aufgehellten Tönen derselben Farbfamilie.
DARK = {
    "#111":    "#d8dadd",                 # Symbole, Leitungen, Text
    "#000000": "#d8dadd",                 # Bestückungsplan: Kontur, Umrisse, Text
    "#ffffff": BG_DARK,                   # Körper von ICs/Bibliothekssymbolen, Fähnchen
    "#fff":    BG_DARK,
    "white":   BG_DARK,                   # Hintergrundfläche
    "#1a3a6b": "#8fb4ec",                 # RefDes
    "#2c3e50": "#b4c0cc",                 # Werte
    "#1f6fd0": "#5c9dff",                 # Masse-Symbole
    "#c0392b": "#ff7a6b",                 # Versorgungs-Symbole
    "#7952b3": "#b79be6",                 # Blocksymbole (lila)
    "#faf5ff": "#2a2433",                 # Blockkörper
    "#9aa0a6": "#6f757c",                 # nicht rastertreue Leitung (grau)
    "#444444": "#b8b8b8",
    "#566573": "#a3adb7",
    "#6b6f76": "#9aa0a6",
    "#7f7f7f": "#9a9a9a",
}

_ATTR = re.compile(r'\b(fill|stroke|color)="([^"]+)"')


def active(app_dark):
    """Dunkler Schaltplan? Folgt dem App-Design, außer der Schalter hält ihn weiß."""
    return bool(app_dark) and not SCHEMATIC_ALWAYS_WHITE


def darken(svg_text):
    """Farben im SVG-Text nach `DARK` ersetzen (nur Attributwerte, exakt)."""
    return _ATTR.sub(lambda m: f'{m.group(1)}="{DARK.get(m.group(2), m.group(2))}"', svg_text)


def background(dark):
    """Hintergrund der Zeichenfläche."""
    return BG_DARK if dark else "#ffffff"
