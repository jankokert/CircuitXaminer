"""
part_tint.py - Bauteile im Schaltplan einfärben, ohne neu zu rendern.

Der Renderer legt jedes Bauteil in eine Gruppe <g id="c-R78" color="#111"> und zeichnet
die Symbollinien in currentColor (render_l1.component_group). Hier entsteht daraus ein
<style>-Block, den die Zeichenfläche beim Laden in das SVG einsetzt — QtSvg lässt CSS
dabei die festen Attribute übersteuern. Ohne Stylesheet sieht der Plan aus wie immer.

Zwei unabhängige Ebenen (Ansicht ▸ Bauteile einfärben), wie Abdeckung und Befund-Stufe
selbst unabhängig sind (coverage.py):
  - Prüfabdeckung: abgedeckte Bauteile dezent grün, Bauteile mit Factsheet kräftiger
    grün (Dock „Factsheet“ zeigt, was es weiß);
  - Befunde: Bauteile mit offenem FEHLER rot, mit WARNUNG orange.
Sind beide an, gewinnt der Befund (er verlangt eine Handlung).

Im Ex-Blockdiagramm (EXBD_CHECK_TINT aus) färbt nur die Ex-Abdeckung (scope „ex“, aus
der Ex-Rechnung); Befunde und die Abdeckung der übrigen Checker sind Prüfthemen der
Schaltplanblätter.

Zwei Darstellungen (Ansicht ▸ Bauteile einfärben ▸ Glow verwenden):
  - Glow: das Symbol bleibt schwarz/lila, ein leichter Schein in der Farbe liegt darum
    (GLOW_*, eigene Ebene der Zeichenfläche UNTER dem SVG — dafür nimmt
    `transparent_background` dem SVG im Speicher die weiße Hintergrundfläche);
  - ohne Glow: das Symbol selbst in der Farbe (Stylesheet).
"""
import re

from render_l1 import svg_id

# Farben: Linie/Text, Füllung des IC-Körpers. Dezent — der Plan bleibt lesbar.
COVERED = ("#259248", "#edf7ef")
FACTSHEET = ("#0f5f2a", "#cde8d4")     # abgedeckt und Factsheet zugeordnet: dunkler
LEVEL_COLORS = {"FEHLER": ("#c62828", "#fdecec"),
                "WARNUNG": ("#d9730d", "#fff3e6")}
# Dasselbe für den dunklen Schaltplan (schematic_theme): Linie heller, Körper dunkel getönt.
COVERED_DARK = ("#4cc777", "#1c3324")
FACTSHEET_DARK = ("#7fe6a2", "#24573a")
LEVEL_COLORS_DARK = {"FEHLER": ("#ef5350", "#3b1e1e"),
                     "WARNUNG": ("#ffa040", "#3b2a18")}


# Schein um eingefärbte Bauteile (zeichnet die Zeichenfläche, schematic_view.GlowItem):
# weich auslaufender Rand in der Bauteilfarbe. Bewusst KEIN SVG-Filter — QtSvg rechnet
# den bei jedem Neuzeichnen für jedes Bauteil in voller Zoom-Auflösung (8x Zoom: 2 s).
GLOW_SPREAD = 1.2        # Breite des Scheins nach außen [Raster]
GLOW_LAYERS = 8          # Stufen, aus denen der weiche Rand entsteht
GLOW_ALPHA = 11          # Deckkraft je Stufe (0…255); innen summiert ≈ LAYERS·ALPHA
GLOW_VALUE = 235         # Helligkeit (HSV-V) des Scheins: Farbton der Linie, aber leuchtend

# Interner Schalter (Define): im Ex-Blockdiagramm auch Befunde und die Abdeckung ALLER
# Checker färben. Aus (Standard) = dort nur die Ex-Abdeckung (EXBD_SCOPE), keine Befunde.
EXBD_CHECK_TINT = False
EXBD_SCOPE = "ex"


def part_colors(cov, show_coverage=True, show_findings=True, dark=False, scope=None):
    """{RefDes: (Linie, Füllung)} aus coverage.json (`parts`); `dark` = Farben für den
    dunklen Schaltplan; `scope` = nur Abdeckung in diesem Prüfbereich zählt (z.B. „ex“)."""
    levels, covered, fs_col = ((LEVEL_COLORS_DARK, COVERED_DARK, FACTSHEET_DARK) if dark
                               else (LEVEL_COLORS, COVERED, FACTSHEET))
    out = {}
    for rd, p in ((cov or {}).get("parts") or {}).items():
        col = None
        if show_findings and p.get("worst") in levels:
            col = levels[p["worst"]]
        elif show_coverage and (p.get("covered") if scope is None
                                else scope in (p.get("scopes") or {})):
            col = fs_col if scope is None and "factsheet" in (p.get("scopes") or {}) else covered
        if col:
            out[rd] = col
    return out


def stylesheet(colors):
    """CSS für die Bauteilgruppen aus `part_colors`; "" wenn nichts eingefärbt wird."""
    rules = []
    for rd, (line, fill) in (colors or {}).items():
        g = f"#{svg_id(rd)}"
        rules.append(f"{g}{{color:{line}}} {g} .ictext{{fill:{line}}} "
                     f"{g} .icbody{{stroke:{line};fill:{fill}}}")
    return "\n".join(rules)


def transparent_background(svg_text):
    """Die weiße Hintergrundfläche, die render_l1 als erstes Element zeichnet, entfernen
    (nur im Speicher) — damit ein Schein UNTER dem Schaltplan durchscheint. Die
    Zeichenfläche selbst ist weiß, das Bild ändert sich sonst nicht."""
    m = re.match(r'(\s*<svg[^>]*>\s*)<rect [^>]*fill="white"\s*/>', svg_text)
    return m.group(1) + svg_text[m.end():] if m else svg_text


def inject(svg_text, css):
    """`css` als <style> direkt hinter das öffnende <svg …>-Tag setzen."""
    if not css:
        return svg_text
    i = svg_text.find("<svg")
    j = svg_text.find(">", i) if i >= 0 else -1
    if j < 0:
        return svg_text
    return f'{svg_text[:j + 1]}\n<style type="text/css">\n{css}\n</style>{svg_text[j + 1:]}'
