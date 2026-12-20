"""severity.py - EINE Quelle für die Darstellung der Finding-Schweregrade.

Alle Anzeigen (Findings-Baum, Bauteil-Status, Config-/Analog-Status, Detail-Panel)
nutzen dieselbe Zuordnung Level -> Symbol/Farbe, damit FEHLER/WARNUNG/HINWEIS/INFO
überall gleich aussehen. Die Farbe gibt es als Hex (für HTML/Rich-Text) und als
QColor (für Qt-Malerei). Die Werte hängen vom aktiven Design ab (hell/dunkel, aus
der Palette) — deshalb bei jedem Zeichnen abfragen.
"""
from PySide6.QtGui import QColor

from findings import level_label


LEVELS = ["FEHLER", "WARNUNG", "HINWEIS", "INFO"]
LEVEL_ORDER = {lv: i for i, lv in enumerate(LEVELS)}

SYMBOL = {"FEHLER": "✗", "WARNUNG": "⚠", "HINWEIS": "✓", "INFO": "ℹ"}

# Ampel je Design (hell/dunkel). HINWEIS ist normale Schrift: KEINE eigene Farbe, sondern
# die Textfarbe der aktuellen Palette (hell: schwarz, dunkel: fast weiß). WARNUNG auf
# hellem Grund kräftiger/dunkler (gut lesbar auf Weiß), auf dunklem Grund heller.
_HEX_LIGHT = {"FEHLER": "#c8282c", "WARNUNG": "#b45f00", "INFO": "#286ebe"}
_HEX_DARK = {"FEHLER": "#f0605a", "WARNUNG": "#f0a030", "INFO": "#6aa8ee"}

_FALLBACK = "#787878"


def _palette():
    from PySide6.QtGui import QGuiApplication, QPalette
    app = QGuiApplication.instance()
    return (app.palette(), QPalette) if app is not None else (None, QPalette)


def is_dark():
    """Dunkles Design aktiv? (aus der aktuellen Palette: Fensterhintergrund dunkel)"""
    pal, QPalette = _palette()
    return pal is not None and pal.color(QPalette.Window).lightness() < 128


def _hex(level):
    if level == "HINWEIS":                       # normale Schrift = Textfarbe der Palette
        pal, QPalette = _palette()
        return pal.color(QPalette.Text).name() if pal is not None else "#000000"
    return (_HEX_DARK if is_dark() else _HEX_LIGHT).get(level, _FALLBACK)


def label(level):
    """Anzeigename der Stufe (INFO -> „ERKANNT“, s. findings.LEVEL_LABEL)."""
    return level_label(level)


def symbol(level):
    return SYMBOL.get(level, "")


def color(level):
    """QColor für Qt-Malerei (Icons, Brushes) — passend zum AKTUELLEN Design; nach einem
    Designwechsel neu abfragen, nicht zwischenspeichern."""
    return QColor(_hex(level))


def css(level):
    """Hex-String für HTML/Rich-Text (z.B. style='color:…')."""
    return _hex(level)
