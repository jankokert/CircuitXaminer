"""
theme.py - App-weites helles/dunkles Design (umschaltbar über Ansicht-Menü).

Der Umschalter ruft ``apply(app, dark)``. Beide Designs bleiben im Plattform-Stil
(Windows 11): das Farbschema geht über ``QStyleHints.setColorScheme`` an den Stil,
dazu im dunklen die eigene ``QPalette``. Derselbe Stil in beiden Designs hält
Menüleiste, Tabs und Knöpfe beim Umschalten gleich hoch (ein Stilwechsel zu Fusion
hatte das verschoben).

Der Schaltplan folgt dem Design: im dunklen färbt schematic_theme die SVG-Farben
beim Laden um (Compile-Schalter SCHEMATIC_ALWAYS_WHITE hält ihn weiß). Standardtext folgt
der Palette (schwarz hell / weiß dunkel); die wenigen gemuteten Labels ziehen
``palette(mid)`` in ihren Stylesheets und passen sich damit automatisch an.

Die Wahl wird per QSettings projektübergreifend gemerkt.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

# QSettings-Namensraum. Bewusst unverändert gelassen ("shell" war der frühere
# Ordnername): eine Umbenennung würde die gemerkte Hell/Dunkel-Wahl verwerfen.
_ORG, _APP = "CircuitXaminer", "shell"

def _dark_palette():
    """Dunkle Palette (JetBrains-/VSCode-nah): dunkelgraue Flächen, heller Text."""
    win, base, alt = QColor("#2b2d30"), QColor("#1e1f22"), QColor("#323439")
    text, mid, disabled = QColor("#e6e6e6"), QColor("#9aa4b0"), QColor("#6b6f76")
    hl = QColor("#2f6fb0")
    p = QPalette()
    p.setColor(QPalette.Window, win)
    p.setColor(QPalette.WindowText, text)
    p.setColor(QPalette.Base, base)
    p.setColor(QPalette.AlternateBase, alt)
    p.setColor(QPalette.Text, text)
    p.setColor(QPalette.ToolTipBase, alt)
    p.setColor(QPalette.ToolTipText, text)
    p.setColor(QPalette.Button, win)
    p.setColor(QPalette.ButtonText, text)
    p.setColor(QPalette.BrightText, QColor("#ff6b6b"))
    p.setColor(QPalette.Link, hl)
    p.setColor(QPalette.Highlight, hl)
    p.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    p.setColor(QPalette.Mid, mid)                    # gemutete Labels: palette(mid)
    p.setColor(QPalette.PlaceholderText, disabled)
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, disabled)
    return p


def apply(app, dark):
    """Helles/dunkles Design app-weit setzen.

    Nach dem Paletten-/Stilwechsel werden ALLE bereits existierenden Widgets
    neu poliert: Widgets mit eigenem Stylesheet (z.B. die Agent-Tabelle, das
    Eigenschaften-QLabel) übernehmen eine nachträgliche Palettenänderung sonst
    nicht und blieben im vorherigen Modus hängen."""
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    app.setPalette(_dark_palette() if dark else QPalette())   # leer = Palette des Stils
    for w in app.allWidgets():
        st = w.style()
        st.unpolish(w)
        st.polish(w)
        w.update()


def load_pref():
    """Dark-Mode-Wahl aus settings.json (ein Ort für alle Benutzer-Prefs). Fehlt der
    Eintrag, wird einmalig die alte QSettings-Wahl (Registry) übernommen (Migration)."""
    import settings
    val = settings.get("dark_mode")
    if val is None:
        from PySide6.QtCore import QSettings
        val = QSettings(_ORG, _APP).value("dark_mode", False, type=bool)
    return bool(val)


def save_pref(dark):
    import settings
    settings.put("dark_mode", bool(dark))
