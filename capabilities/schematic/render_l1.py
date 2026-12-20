"""
render_l1.py - Schaltbild direkt aus dem L1-Modell als SVG rendern.

Zeichnet aus den strukturierten Daten (keine PDF-Primitive mehr):
  Bauteile als kind-abhängige Symbole (R-Box, C-Platten, Dioden-Dreieck,
  IC-Box mit Pin-Stubs), Leitungen, Busse, Junctions, Netz-Flags, Refdes+Werte.
Alle Koordinaten in Raster-Einheiten (block-lokal).
Aufruf: render_l1.py <l1.json> <out.svg>
"""
import sys
import json
import math
import re
from xml.etree import ElementTree

import symbol_lib                       # editierbare Symbolbibliothek (2-Pole: R, C, L, Dioden …)
import potentials                       # Masse/Versorgung am Namen (ESD-Array-Pins)

S = 9          # px pro Rastereinheit (nur für width/height)
EMPTY_SHEET_GRID = 60   # Kantenlänge der Ersatzfläche für ein leeres Blatt (Doku-Seite)

# --- Zentrale Stil-Definition (Farben, Füllungen, Umschalter) ---------------
# Die Umschalter hier sind Compile-Schalter (Defines, bewusst kein Menüpunkt). JEDER
# davon steht zusätzlich im Verzeichnis app/options.py — dort stehen Typ, Standardwert
# und Bedeutung aller Schalter des Programms, und daraus wird später die
# GUI-Konfiguration gebaut. Neuer Schalter ⇒ dort einen Eintrag ergänzen.
STYLE = {
    "diode_fill":  True,        # True: Halbleiter-Körper gefüllt; False: nur Kontur
    "hide_2way_junctions": True,  # keinen Punkt an reinen 2-Wege-Durchverbindungen
    "draw_zero_wire_pin_cross": False,  # Pin-Kreuz an Null-Leitungs-Verbindungen (Symbol direkt am Pin) NICHT zeichnen
    "hide_untitled_groups": True,  # Gruppenrahmen (Kommentarbox) ohne eindeutigen Titel ausblenden
    "symbol":      "#111",      # Symbol-Linien/Füllung
    "wire":        "#111",      # normgerechte Leitung
    "wire_off_grid": "#9aa0a6", # nicht-rastertreue Leitung (grau, siehe Warnung)
    "ic_fill":     "#ffffff",   # IC-Körper (MCU, LDO …): schwarz wie alle Symbole
    "ic_stroke":   "#111",
    "block_fill":  "#faf5ff",   # Blocksymbol (Unterblatt-Container, meist auf TOP): lila
    "block_stroke": "#7952b3",
    "refdes":      "#1a3a6b",
    "value":       "#2c3e50",
    "ex":          "#d32f2f",   # (alt) Rot = Ex-Kreis; nicht mehr maßgeblich
    "gnd":         "#1f6fd0",
    "power":       "#c0392b",
    # Strichbreiten (Raster). Alles andere (Kondensatorplatten, Diodenbalken, Spule, Kern,
    # GND-Stiel, Testpunkt, Rahmen) steht bewusst als Maß am jeweiligen Symbol.
    "line_w":      0.3,         # Leitung (Wire), Pin-Stummel, Zuleitungen und Symbollinien;
                                # die Bibliothekssymbole (symbols/*.svg) tragen denselben Wert
    "wire_class_w": 0.6,        # Leitung eines Netzes mit Netzklasse (farbig)
    "ic_w":        0.4,         # Körper von IC/Block
    "bus_w":       1.0,         # Bus
    "refdes_size": 1.6,         # Schriftgröße Refdes (~-30% ggü. früher 2.2)
    "value_size":  1.4,         # Schriftgröße Wert   (~-30% ggü. früher 1.9)
    "port_size":   1.9,         # Schriftgröße Netz-/Port-Namen an Fähnchen
    "ic_pin_labels": True,      # IC-Kasten: Pin-Namen innen + Pin-Nummern außen am Stummel
    "ic_value_size":    1.4,    # Schriftgröße IC-Wert (Bauteilname), früher 2.2
    "ic_pin_font":      "Arial Narrow",  # Schrift der Pin-Namen/-Nummern (fehlt sie, nimmt Qt Ersatz)
    "ic_pin_name_size": 1.1,    # Schriftgröße Pin-Name im IC-Kasten (Pin-Raster 2)
    "ic_pin_num_size":  0.9,    # Schriftgröße Pin-Nummer am Stummel
    "ic_pin_name_min":  0.9,    # kleinste Pin-Namen-Schrift; darunter darf es in Ecken überlappen
    "ic_pin_length":    1.5,    # Länge der Pin-Stummel am IC-Kasten (früher 1,0; Platz für die Pin-Nummer)
    "dnp_opacity": 0.3,         # unbestücktes Bauteil (L1 dnp): ganzes Symbol samt Beschriftung
                                # blass (Deckkraft) -> hellgrau, auch im dunklen Design
    "label_gap":   0.3,         # Luft Körperkante -> Oberkante RefDes (liegende 2-Pole, Raster)
}
EX_COLOR = STYLE["ex"]

# Symbolmaßstab des gerade gezeichneten Projekts (render() setzt ihn aus l1["symbol_scale"]).
# Manche Bibliotheken zeichnen enger als das 8er-Raster der Grundsymbole (Widerstand mit
# 6 statt 8 Raster Pinabstand, parallele Leitungen 2 Raster auseinander) — dort wären die
# Grundsymbole zu groß und überdeckten Nachbarleitungen. Körper und Beschriftung der
# Bauteile schrumpfen dann mit; Strichstärken bleiben.
SYMBOL = {"scale": 1.0}
SYMBOL_SCALE_MIN = 0.6
SYMBOL_REF_SPAN = 8.0           # Pinabstand des Grund-Widerstands (symbols/r.svg)


def _ks():
    return SYMBOL["scale"]


def _sz(key):
    """Schriftgröße der Bauteil-Beschriftung (RefDes, Wert) im Symbolmaßstab."""
    return STYLE[key] * SYMBOL["scale"]


def project_symbol_scale(l1s):
    """Symbolmaßstab eines Projekts aus seinen Widerständen: häufigster Pinabstand
    eines zweipoligen R gegen den des Grund-Widerstands (8), begrenzt auf
    [SYMBOL_SCALE_MIN, 1]. Ohne Widerstände 1. Allgemein (kein Bibliothekswissen):
    die Zeichnung selbst sagt, wie dicht die Bibliothek ist."""
    from collections import Counter
    spans = Counter()
    for l1 in l1s:
        for c in l1.get("components") or []:
            ps = c.get("pins") or []
            if c.get("kind") == "R" and len(ps) == 2:
                spans[round(math.dist(ps[0]["grid"], ps[1]["grid"]), 1)] += 1
    if not spans:
        return 1.0
    span = max(spans.items(), key=lambda kv: (kv[1], kv[0]))[0]
    return round(max(SYMBOL_SCALE_MIN, min(1.0, span / SYMBOL_REF_SPAN)), 3)
CAP_HEIGHT = 0.72               # Versalhöhe Arial als Anteil der Schriftgröße


def semi_fill():
    """Füllfarbe des Halbleiter-Körpers je nach Stil (gefüllt oder Kontur)."""
    return STYLE["symbol"] if STYLE["diode_fill"] else "none"


def perp(p1, p2):
    mx, my = (p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    L = math.hypot(dx, dy) or 1
    ux, uy = dx / L, dy / L
    return (mx, my), (ux, uy), (-uy, ux), L


def n(v):
    """Koordinate auf 2 Nachkommastellen runden und Nachnullen strippen (schlanker SVG)."""
    return f"{v:.2f}".rstrip("0").rstrip(".")


def line(a, b, w=None, col="#111", cap=None):
    # cap="round": Halbkreis-Endkappen (Wires/Busse) -> an 45°-Ecken schließt der
    # Aussenkeil sauber. cap="square": quadratisch -> keine Kerben an Symbol-Ecken.
    w = STYLE["line_w"] if w is None else w
    lc = f' stroke-linecap="{cap}"' if cap else ""
    return (f'<line x1="{n(a[0])}" y1="{n(a[1])}" x2="{n(b[0])}" y2="{n(b[1])}" '
            f'stroke="{col}" stroke-width="{w}"{lc}/>')


def poly(pts, w=None, col="#111", fill="none"):
    w = STYLE["line_w"] if w is None else w
    p = " ".join(f"{n(x)},{n(y)}" for x, y in pts)
    return f'<polygon points="{p}" fill="{fill}" stroke="{col}" stroke-width="{w}"/>'


def polyline(pts, w=None, col="#111"):
    """Zusammenhängender Linienzug mit SPITZER Ecke (miter) und stumpfen Enden.

    Für jeden Knick IM SYMBOL die richtige Wahl. Zwei getrennte line()-Aufrufe
    treffen sich nur in einem Punkt: mit stumpfer Kappe bleibt außen ein Keil offen
    ("Kuchenstück"), mit quadratischer Kappe ragen beide Enden um die halbe
    Strichstärke über die Ecke hinaus (kleiner Höcker). Runde Kappen sind den
    Wires vorbehalten. Ein Linienzug hat das Problem gar nicht erst."""
    w = STYLE["line_w"] if w is None else w
    p = " ".join(f"{n(x)},{n(y)}" for x, y in pts)
    return (f'<polyline points="{p}" fill="none" stroke="{col}" stroke-width="{w}" '
            f'stroke-linejoin="miter"/>')


# QtSvg rundet font-size auf ganze Nutzereinheiten (0,6/1,0/1,4 -> 1; 2,2 -> 2) — bei
# 1 Einheit = 1 Rasterpunkt viel zu grob. `exact=True` schreibt den Text deshalb in
# EXACT-fach vergrößerten Koordinaten mit transform="scale(1/EXACT)": dann kommt die
# Größe auf 1/EXACT genau an.
EXACT = 10


def label(x, y, t, size=2.4, col="#555", anchor="start", exact=False, font="Arial"):
    t = t.replace("&", "&amp;").replace("<", "&lt;")
    if exact:
        k = EXACT
        return (f'<text x="{n(x * k)}" y="{n(y * k)}" font-size="{n(size * k)}" fill="{col}" '
                f'font-family="{font}" text-anchor="{anchor}" transform="scale({1 / k:g})">{t}</text>')
    return f'<text x="{n(x)}" y="{n(y)}" font-size="{size}" fill="{col}" font-family="Arial" text-anchor="{anchor}">{t}</text>'


def vlabel(x, y, t, size=2.0, col="#555", anchor="start", exact=False, font="Arial"):
    """Vertikale Beschriftung: gegen den Uhrzeigersinn gedreht (von unten nach oben
    lesbar, Kopf nach links) — für senkrechte Fähnchen/Ports an oberer/unterer Kante."""
    t = t.replace("&", "&amp;").replace("<", "&lt;")
    k = EXACT if exact else 1
    sc = f"scale({1 / k:g}) " if exact else ""
    return (f'<text x="{x * k:.2f}" y="{y * k:.2f}" font-size="{n(size * k)}" fill="{col}" '
            f'font-family="{font}" text-anchor="{anchor}" '
            f'transform="{sc}rotate(-90 {x * k:.2f} {y * k:.2f})">{t}</text>')


def role_grid(c, role):
    return next((q["grid"] for q in c["pins"] if q.get("role") == role), None)


TWO_PIN_BOX_HALF = 2.7          # halbe Länge des Zweipol-Kastens (wie der R-Körper in r.svg)


def two_pin_symbol(c):
    """Zweipol ohne Bibliothekssymbol (z.B. Quarz/Resonator OSC): weißer Kasten fester
    Größe zwischen zwei Anschlussbeinen. R, C, L, Sicherung und Dioden kommen aus der
    Symbolbibliothek (symbol_lib), dort mit festem Körper bei jedem Pinabstand."""
    p1, p2 = (q["grid"] for q in c["pins"][:2])
    (mx, my), (ux, uy), (vx, vy), L = perp(p1, p2)
    hl = min(TWO_PIN_BOX_HALF, max(0.3, L / 2 - symbol_lib.MIN_LEAD))   # halbe Körperlänge
    hw = 1.2
    e1 = (mx - ux * hl, my - uy * hl)
    e2 = (mx + ux * hl, my + uy * hl)
    out = [line(p1, e1), line(p2, e2),
           poly([(e1[0] - hw * vx, e1[1] - hw * vy), (e1[0] + hw * vx, e1[1] + hw * vy),
                 (e2[0] + hw * vx, e2[1] + hw * vy), (e2[0] - hw * vx, e2[1] - hw * vy)],
                None, "#111", "#fff")]
    return out + two_pin_labels(c)


def _two_pin_label_lines(c):
    """Lage der Refdes/Wert-Beschriftung eines 2-Pol-Bauteils (GLOBALE Platzierung neben
    dem Körper): [(x, y_grundlinie, text, größe, farbe, anker)]. EINE Quelle für das
    Zeichnen (two_pin_labels) und den Platzbedarf (two_pin_label_box)."""
    grids = [q["grid"] for q in c["pins"]]
    p1, p2 = grids[0], grids[1]
    if c["kind"] == "SEMI":
        a, k = role_grid(c, "anode"), role_grid(c, "cathode")
        if a and k:
            p1, p2 = a, k
    (mx, my), (ux, uy), (vx, vy), L = perp(p1, p2)
    sym = symbol_lib.match(c)
    lab = (sym or {}).get("label") or {}                    # Vorgaben des Bibliothekssymbols
    bodyhw = _ks() * (lab.get("halfwidth") or {"C": 2.4, "R": 1.0, "L": 1.0, "FUSE": 1.0, "SEMI": 1.7}.get(c["kind"], 1.2))   # halbe Körper-Ausdehnung quer zur Achse
    rs, vs = _sz("refdes_size"), _sz("value_size")
    val = (c.get("mpn_override") or c.get("value_rkm") or c.get("value_display")) if lab.get("value", True) else None
    dy = 1.4 * _ks()                                        # enger Zeilenabstand Refdes -> Wert
    if abs(ux) >= abs(uy):
        # Waagerechtes (gedrehtes) Bauteil: Beschriftung UNTER den Körper, zentriert.
        # Die Grundlinie liegt eine VERSALHÖHE (nicht die ganze Schriftgröße — RefDes
        # beginnen mit Großbuchstaben, Unterlängen gibt es nicht) plus halbe Strichstärke
        # plus `label_gap` unter der Unterkante. Früher Kante + rs + 0.3: sichtbar zu viel Luft.
        lx, ly, anc = mx, my + bodyhw + 0.18 + CAP_HEIGHT * rs + STYLE["label_gap"], "middle"
    else:
        # Senkrechtes Bauteil: Beschriftung NEBEN den Körper (rechts), zwei Zeilen.
        lx, ly, anc = mx + bodyhw + 0.4, my - 0.2, "start"
    out = [(lx, ly, c["refdes"], rs, STYLE["refdes"], anc)]
    if val:
        out.append((lx, ly + dy, val, vs, STYLE["value"], anc))
    return out


def two_pin_labels(c):
    """Refdes/Wert-Beschriftung eines 2-Pol-Bauteils. Als eigener Helfer, damit der
    Symbolbibliothek-Pfad (symbol_lib) dieselbe Beschriftung nutzt wie two_pin_symbol."""
    return [label(x, y, t, sz, col, anc) for x, y, t, sz, col, anc in _two_pin_label_lines(c)]


TEXT_W = 0.6                    # mittlere Zeichenbreite Arial als Anteil der Schriftgröße


def two_pin_label_box(c):
    """Rechteck [x0, y0, x1, y1] (Raster), das die Beschriftung eines 2-Pol-Bauteils
    belegt — für Platzierung/Leitungsführung, die nicht über den Text laufen soll.
    None, wenn das Bauteil keine 2-Pol-Beschriftung trägt."""
    if len(c.get("pins") or ()) != 2 or (c.get("kind") not in ("R", "C", "L", "FUSE", "SEMI", "OSC")
                                          and not symbol_lib.match(c)):
        return None
    xs, ys = [], []
    cad = cad_label_lines(c)
    lines = cad if cad is not None else [l_ + (False,) for l_ in _two_pin_label_lines(c)]
    for x, y, t, sz, _col, anc, vert in lines:
        w = len(str(t)) * TEXT_W * sz
        if vert:                                       # senkrecht: von unten nach oben
            y0 = y - w / 2 if anc == "middle" else (y if anc == "end" else y - w)
            xs += [x - CAP_HEIGHT * sz, x + 0.2 * sz]
            ys += [y0, y0 + w]
            continue
        x0 = x - w / 2 if anc == "middle" else (x - w if anc == "end" else x)
        xs += [x0, x0 + w]
        ys += [y - CAP_HEIGHT * sz, y + 0.2 * sz]
    return [min(xs), min(ys), max(xs), max(ys)] if xs else None


def coil(a, b, bumps, sweep, col="#111", w=0.4):
    """Spulen-Bogen von a nach b als Kette von Halbkreisen (SVG-Arcs)."""
    dx, dy = (b[0] - a[0]) / bumps, (b[1] - a[1]) / bumps
    r = math.hypot(dx, dy) / 2
    d = f"M{a[0]:.2f} {a[1]:.2f}"
    x, y = a
    for _ in range(bumps):
        x, y = x + dx, y + dy
        d += f" A{r:.2f} {r:.2f} 0 0 {sweep} {x:.2f} {y:.2f}"
    return f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{w}"/>'


def is_cmc(c):
    """4-poliges Bauteil mit Induktivitäts-Hinweis = stromkompensierte Drossel (CMC)."""
    if len(c["pins"]) != 4:
        return False
    s = ((c.get("value_display") or "") + " " + (c.get("part") or "")).upper()
    return bool(re.search(r"\d+\s*[UMN]?H\b|CHOKE|CMC|\bSL2\b|WE-SL", s))


def cmc_symbol(c):
    """Stromkompensierte Drossel (Common-Mode Choke): zwei gekoppelte Wicklungen
    mit Kern-Doppellinie + Phasenpunkten. Pins = 2 Paare (je Wicklung ein Paar)."""
    pins = [q["grid"] for q in c["pins"]]
    xs = [p[0] for p in pins]
    ys = [p[1] for p in pins]
    horiz = (max(xs) - min(xs)) >= (max(ys) - min(ys))
    along = (lambda p: p[0]) if horiz else (lambda p: p[1])
    perp = (lambda p: p[1]) if horiz else (lambda p: p[0])
    ps = sorted(pins, key=perp)
    w1 = sorted(ps[:2], key=along)                 # Wicklung 1 (linke/obere Seite)
    w2 = sorted(ps[2:], key=along)                 # Wicklung 2
    out = []
    # Wicklungen als Coils, jeweils nach AUSSEN gewölbt (voneinander weg)
    out.append(coil(tuple(w1[0]), tuple(w1[1]), 4, 1 if horiz else 0))
    out.append(coil(tuple(w2[0]), tuple(w2[1]), 4, 0 if horiz else 1))
    # Kern = zwei Linien zwischen den Wicklungen
    a1, b1 = w1[0], w1[1]
    a2, b2 = w2[0], w2[1]
    if horiz:
        cy1 = (a1[1] + a2[1]) / 2 - 0.35
        cy2 = (a1[1] + a2[1]) / 2 + 0.35
        x0c, x1c = min(a1[0], a2[0]) + 1.0, max(b1[0], b2[0]) - 1.0
        out.append(line((x0c, cy1), (x1c, cy1), 0.5))
        out.append(line((x0c, cy2), (x1c, cy2), 0.5))
    else:
        cx1 = (a1[0] + a2[0]) / 2 - 0.35
        cx2 = (a1[0] + a2[0]) / 2 + 0.35
        y0c, y1c = min(a1[1], a2[1]) + 1.0, max(b1[1], b2[1]) - 1.0
        out.append(line((cx1, y0c), (cx1, y1c), 0.5))
        out.append(line((cx2, y0c), (cx2, y1c), 0.5))
    # Phasenpunkte an den gleichseitigen Wicklungsanfängen
    for p in (a1, a2):
        out.append(f'<circle cx="{p[0]:.2f}" cy="{p[1]:.2f}" r="0.5" fill="#111"/>')
    cx = sum(xs) / 4
    rs, vs = _sz("refdes_size"), _sz("value_size")
    out.append(label(cx, max(ys) + 2.2, c["refdes"], rs, STYLE["refdes"], "middle"))
    val = c.get("mpn_override") or c.get("value_rkm") or c.get("value_display")
    if val:
        out.append(label(cx, max(ys) + 2.2 + rs + 0.3, val, vs, STYLE["value"], "middle"))
    return out


def is_transformer(c):
    """Trafo/Übertrager am Part-/Wert-Namen erkennen (mehrpolig, gekoppelte
    Wicklungen). Nicht am RefDes-Präfix — 'Z' trägt hier auch Drosseln (Z1)."""
    s = ((c.get("value_display") or "") + " " + (c.get("part") or "")).upper()
    return bool(re.search(r"TRAFO|TRANSF|XFMR|[UÜ]BERTRAGER", s))


def transformer_symbol(c):
    """Übertrager: zwei gekoppelte Wicklungen (je Spalte bzw. Reihe eine) mit
    Kern-Doppellinie dazwischen. Mittelanzapfungen liegen auf Spulen-Segmentgrenzen
    (bumps gerade), damit auch der Mittel-Pin die Spule berührt. Pins bilden zwei
    Gruppen entlang der kürzeren Achse (links/rechts bzw. oben/unten)."""
    pins = [tuple(q["grid"]) for q in c["pins"]]
    xs = [p[0] for p in pins]; ys = [p[1] for p in pins]
    vertical = (max(ys) - min(ys)) >= (max(xs) - min(xs))   # Wicklungen entlang längerer Achse
    out = []
    if vertical:
        midx = (min(xs) + max(xs)) / 2
        left = sorted([p for p in pins if p[0] <= midx], key=lambda p: p[1])
        right = sorted([p for p in pins if p[0] > midx], key=lambda p: p[1])
        windings = [(left, 1), (right, 0)]              # Spulen nach außen (voneinander weg) wölben
    else:
        midy = (min(ys) + max(ys)) / 2
        top = sorted([p for p in pins if p[1] <= midy], key=lambda p: p[0])
        bot = sorted([p for p in pins if p[1] > midy], key=lambda p: p[0])
        windings = [(top, 0), (bot, 1)]
    for col, sweep in windings:
        if len(col) < 2:
            continue
        a, b = col[0], col[-1]
        out.append(coil(a, b, max(4, 2 * (len(col) - 1)), sweep))
        out.append(f'<circle cx="{a[0]:.2f}" cy="{a[1]:.2f}" r="0.45" fill="#111"/>')  # Punktkonvention
    # Kern = zwei parallele Linien zwischen den Wicklungen
    if vertical:
        cx = (min(xs) + max(xs)) / 2
        y0, y1 = min(ys) + 0.8, max(ys) - 0.8
        out.append(line((cx - 0.35, y0), (cx - 0.35, y1), 0.5))
        out.append(line((cx + 0.35, y0), (cx + 0.35, y1), 0.5))
        lx, ly, anchor = max(xs) + 1.4, (min(ys) + max(ys)) / 2, "start"
    else:
        cy = (min(ys) + max(ys)) / 2
        x0, x1 = min(xs) + 0.8, max(xs) - 0.8
        out.append(line((x0, cy - 0.35), (x1, cy - 0.35), 0.5))
        out.append(line((x0, cy + 0.35), (x1, cy + 0.35), 0.5))
        lx, ly, anchor = (min(xs) + max(xs)) / 2, max(ys) + 2.2, "middle"
    rs, vs = _sz("refdes_size"), _sz("value_size")
    out.append(label(lx, ly, c["refdes"], rs, STYLE["refdes"], anchor))
    val = c.get("mpn_override") or c.get("value_rkm") or c.get("value_display")
    if val:
        out.append(label(lx, ly + rs + 0.3, val, vs, STYLE["value"], anchor))
    return out


def _text_w(t, size):
    """Geschätzte Breite eines Textes (Raster); 0 für keinen Text."""
    return len(str(t)) * TEXT_W * size if t else 0.0


# Arial-Zeichenbreiten (Anteil der Schriftgröße) für die Lage des IC-Titels; RefDes/MPN
# sind meist Versalien/Ziffern, die mittlere TEXT_W wäre dort zu ungenau.
_ARIAL_W = {**dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                       (.667, .667, .722, .722, .667, .611, .778, .722, .278, .5, .667, .556, .833,
                        .722, .778, .667, .778, .722, .667, .611, .722, .667, .944, .667, .667, .611))),
            **{d: .556 for d in "0123456789"},
            " ": .278, ".": .278, ",": .278, "/": .278, "-": .333, "_": .556, "+": .584,
            "~": .584, "#": .556, "(": .333, ")": .333, "i": .222, "l": .222, "m": .833,
            "w": .722, "f": .278, "j": .222, "r": .333, "t": .278}


NARROW_W = 0.82                 # Arial Narrow ist so viel schmaler als Arial


def _arial_w(t, size, font="Arial"):
    """Breite eines Textes in Arial bzw. Arial Narrow (Raster); Kleinbuchstaben sonst 0,556."""
    k = NARROW_W if "Narrow" in font else 1.0
    return sum(_ARIAL_W.get(ch, .556) for ch in str(t or "")) * size * k


def _overlap(r, s):
    """Überlappungsfläche zweier Rechtecke [x0, y0, x1, y1]."""
    w = min(r[2], s[2]) - max(r[0], s[0])
    h = min(r[3], s[3]) - max(r[1], s[1])
    return w * h if w > 0 and h > 0 else 0.0


def _ic_pin_texts(c, side_of, body, col, out, text_cls):
    """Pin-Namen (innen an der Körperkante) und Pin-Nummern (außen am Stummel) eines
    IC-Kastens anhängen — Lage wie in Pulsonix: links/rechts der Name waagerecht, die
    Nummer über dem Stummel (bündig vom Körper weg); oben/unten der Name senkrecht, die
    Nummer links neben dem Stummel. Ein Name, der nur die Nummer wiederholt (Stecker,
    Pins ohne Namen), entfällt. Alle Namen des Symbols stehen in EINER Größe (ruhiges
    Bild): würden sich in einer Ecke ein senkrechter und ein waagerechter Name treffen,
    wird der ganze Satz gemeinsam kleiner (`_ic_name_size`).
    Rückgabe (named, boxes): ob mindestens ein Name steht (dann rückt die Beschriftung
    nach außen) und die Rechtecke der Nummern oben/unten (Hindernis für den Titel)."""
    ix0, iy0, ix1, iy1 = body
    ns, nn, pf = STYLE["ic_pin_name_size"], STYLE["ic_pin_num_size"], STYLE["ic_pin_font"]
    inset = 0.4                                      # Luft Körperkante -> Pin-Name
    cls = f"<text {text_cls}"
    names = []
    for q, s in zip(c["pins"], side_of):
        num = str(q.get("pin") or "")
        name = q.get("pin_name") or ""
        names.append("" if name == num else name)
    ns = _ic_name_size(c, side_of, names, body)
    nn = min(nn, ns)                                 # Nummern nie größer als die Namen
    boxes = []
    for q, s, name in zip(c["pins"], side_of, names):
        px, py = q["grid"]
        num = str(q.get("pin") or "")
        if s in ("L", "R"):
            if num:
                x, anc = (ix0 - 0.35, "end") if s == "L" else (ix1 + 0.35, "start")
                out.append(label(x, py - 0.25, num, nn, col, anc, exact=True, font=pf).replace("<text ", cls, 1))
            if name:
                x, anc = (ix0 + inset, "start") if s == "L" else (ix1 - inset, "end")
                out.append(label(x, py + CAP_HEIGHT * ns / 2, name, ns, col, anc, exact=True, font=pf).replace("<text ", cls, 1))
            continue
        edge = iy0 if s == "T" else iy1
        if num:
            ny = edge - 0.35 if s == "T" else edge + 0.35 + CAP_HEIGHT * nn   # fest ab Kante, nie auf ihr
            out.append(label(px - 0.3, ny, num, nn, col, "end", exact=True, font=pf).replace("<text ", cls, 1))
            boxes.append([px - 0.3 - _arial_w(num, nn, pf), ny - CAP_HEIGHT * nn, px - 0.3, ny])
        if not name:
            continue
        y, anc = (iy0 + inset, "end") if s == "T" else (iy1 - inset, "start")
        out.append(vlabel(px + CAP_HEIGHT * ns / 2, y, name, ns, col, anc, exact=True, font=pf).replace("<text ", cls, 1))
    return any(names), boxes


def _ic_name_size(c, side_of, names, body):
    """Größte Schrift (ab `ic_pin_name_size` in 0,05-Schritten, bis `ic_pin_name_min`),
    bei der kein senkrechter Pin-Name (oben/unten) in einen waagerechten (links/rechts)
    läuft. Kollision über die Zeichenbreiten der Pin-Schrift und die Versalhöhe; unterhalb der
    Untergrenze bleibt eine kleine Überlappung in der Ecke stehen (gewollt: lesbar vor makellos)."""
    ix0, iy0, ix1, iy1 = body
    inset, gap, pf = 0.4, 0.2, STYLE["ic_pin_font"]
    def clash(f):
        rows = []
        for q, s, name in zip(c["pins"], side_of, names):
            if name and s in ("L", "R"):
                w = _arial_w(name, f, pf)
                x0 = ix0 + inset if s == "L" else ix1 - inset - w
                py = q["grid"][1]
                rows.append((x0, py - CAP_HEIGHT * f / 2, x0 + w, py + CAP_HEIGHT * f / 2))
        half = CAP_HEIGHT * f / 2 + gap
        for q, s, name in zip(c["pins"], side_of, names):
            if not name or s in ("L", "R"):
                continue
            px, ln = q["grid"][0], _arial_w(name, f, pf)
            y0, y1 = (iy0 + inset, iy0 + inset + ln) if s == "T" else (iy1 - inset - ln, iy1 - inset)
            if any(r[0] < px + half and r[2] > px - half and r[1] < y1 + gap and r[3] > y0 - gap
                   for r in rows):
                return True
        return False
    f, lo = STYLE["ic_pin_name_size"], STYLE["ic_pin_name_min"]
    while f > lo and clash(f):
        f = round(f - 0.05, 2)
    return max(f, lo)


def _ic_title_place(c, side_of, body, w, h, obstacles, own):
    """Lage von RefDes/Wert außerhalb des IC-Körpers: über oder unter dem Körper, links-
    bzw. rechtsbündig an der Kante oder neben den äußeren Pins dieser Seite. Gewählt wird
    die Lage mit der kleinsten Überdeckung mit `obstacles` (Leitungen, Nachbarbauteile,
    Fähnchen, Titel früherer ICs) und `own` (eigene Pin-Nummern); bei Gleichstand die
    erste (über, links). Der gewählte Titel kommt zu `obstacles`.
    Rückgabe (x, anchor, oben?)."""
    ix0, iy0, ix1, iy1 = body
    mine = list(c["bbox_grid"])                      # eigener Kasten zählt nicht
    cands = []
    for top in (True, False):
        y0, y1 = (iy0 - 0.4 - h, iy0 - 0.4) if top else (iy1 + 0.4, iy1 + 0.4 + h)
        ps = sorted((q["grid"][0], str(q.get("pin") or "")) for q, s in zip(c["pins"], side_of)
                    if s == ("T" if top else "B"))
        opts = [(ix0, "start"), (ix1, "end")]
        if ps:                                       # neben die äußeren Pins (Nummer links am Stummel)
            opts += [(ps[-1][0] + 0.6, "start"),
                     (ps[0][0] - 0.3 - _arial_w(ps[0][1], STYLE["ic_pin_num_size"], STYLE["ic_pin_font"]) - 0.6, "end")]
        for x, anc in opts:
            r = [x, y0, x + w, y1] if anc == "start" else [x - w, y0, x, y1]
            cost = (sum(_overlap(r, o) for o in obstacles if o != mine)
                    + 10 * sum(_overlap(r, o) for o in own))   # eigene Pin-Nummer nie verdecken
            cands.append((cost, len(cands), x, anc, top, r))
    best = min(cands)
    obstacles.append(best[5])                        # spätere ICs meiden diesen Titel
    return best[2], best[3], best[4]


def ic_symbol(c, obstacles=None):
    """IC-/Block-Körper als Rechteck. Jeder Pin wird zunächst seiner SEITE
    (links/rechts/oben/unten) zugeordnet (nächste Kante des Pin-Rasters; bei
    Eck-Gleichstand gewinnt L/R vor O/U, wie bei DIP-artigen ICs). Der Körper
    liegt auf Seiten MIT Pins um `lead` nach innen (Pins ragen als kurze Stummel
    heraus), auf Seiten OHNE Pins bekommt er zusätzlich `margin` Kopffreiheit
    über die äußersten Pins hinaus. Dadurch mündet die Körperkante NIE bündig
    in einen seitlich hochliegenden Pin (z.B. VIN/VOUT oben), sondern der Kasten
    ist dort höher — passend zur Original-PDF. Für hierarchische Blöcke ist die
    bbox größer als der Pin-Span; sie bleibt die Untergrenze der Körpergrösse
    (die Kopffreiheit schiebt nur weiter hinaus, nie herein)."""
    b = c["bbox_grid"]
    pins = [q["grid"] for q in c["pins"]]
    lead, margin = STYLE["ic_pin_length"], 2.0
    side_of = []
    if not pins:                                    # Platzhalter ohne Pins -> nur bbox
        ix0, iy0, ix1, iy1 = b[0] + lead, b[1] + lead, b[2] - lead, b[3] - lead
    else:
        pxmin, pxmax = min(p[0] for p in pins), max(p[0] for p in pins)
        pymin, pymax = min(p[1] for p in pins), max(p[1] for p in pins)
        has = set()
        # Seite = nächste KÖRPER-Kante (bbox), NICHT die Pin-Spanne: bei
        # hierarchischen Blöcken liegen die Pins alle auf EINER bbox-Kante (z.B.
        # rechts, x==b[2]); die Pin-Spanne ist dann entartet (pxmin==pxmax), der
        # L/R-Tie-Break würde sie fälschlich der GEGENSEITE zuordnen und den
        # Stummel quer durch den ganzen Block ziehen. Für pinlose Fallback-ICs
        # (bbox == Pin-Spanne ±1) ist die Zuordnung identisch.
        for px, py in pins:
            dl, dr, dt, db = px - b[0], b[2] - px, py - b[1], b[3] - py
            m = min(dl, dr, dt, db)
            s = "L" if m == dl else "R" if m == dr else "T" if m == dt else "B"
            side_of.append(s)
            has.add(s)
        # Ring = bbox ∪ Pin-Span, um lead nach innen; pinlose Seiten mit Kopffreiheit.
        rx0, rx1 = min(b[0], pxmin), max(b[2], pxmax)
        ry0, ry1 = min(b[1], pymin), max(b[3], pymax)
        ix0, iy0, ix1, iy1 = rx0 + lead, ry0 + lead, rx1 - lead, ry1 - lead
        if "L" not in has:
            ix0 = min(ix0, pxmin - margin)
        if "R" not in has:
            ix1 = max(ix1, pxmax + margin)
        if "T" not in has:
            iy0 = min(iy0, pymin - margin)
        if "B" not in has:
            iy1 = max(iy1, pymax + margin)
    if ix1 - ix0 < 2:                               # entartet schmal -> Mindestmass
        mx = (ix0 + ix1) / 2; ix0, ix1 = mx - 1, mx + 1
    if iy1 - iy0 < 2:
        my = (iy0 + iy1) / 2; iy0, iy1 = my - 1, my + 1
    # Gezeichneten Körper (ohne Pin-Stummel) für die Klickbox merken -> der Viewer
    # extrudiert daraus äquidistant die Hit-Box (statt der Pin-Ring-bbox).
    c["body_grid"] = [round(ix0, 2), round(iy0, 2), round(ix1, 2), round(iy1, 2)]

    dash = ' stroke-dasharray="1.6 1.2"' if c.get("placeholder") else ''
    blk = "block" if c.get("sheet_block") else "ic"
    fill, stroke = STYLE[f"{blk}_fill"], STYLE[f"{blk}_stroke"]
    # IC-Körper/-Text tragen die Klassen für die Färbung der App (component_group); hier
    # gesetzt statt per Textsuche — Bibliothekssymbole haben dieselben Farben.
    body_cls, text_cls = ('', '') if blk == "block" else (' class="icbody"', 'class="ictext" ')

    def ic_label(*a):
        return label(*a, exact=True).replace("<text ", f"<text {text_cls}", 1)
    out = [f'<rect{body_cls} x="{ix0:.1f}" y="{iy0:.1f}" width="{ix1-ix0:.1f}" height="{iy1-iy0:.1f}" '
           f'fill="{fill}" stroke="{stroke}" stroke-width="{STYLE["ic_w"]}"{dash}/>']
    for (px, py), s in zip(pins, side_of):          # Stummel senkrecht aus der zugeordneten Seite
        if s == "L":
            ex, ey = ix0, min(max(py, iy0), iy1)
        elif s == "R":
            ex, ey = ix1, min(max(py, iy0), iy1)
        elif s == "T":
            ex, ey = min(max(px, ix0), ix1), iy0
        else:
            ex, ey = min(max(px, ix0), ix1), iy1
        out.append(line((ex, ey), (px, py)))
    named, own = False, []
    if STYLE["ic_pin_labels"] and blk == "ic" and pins:
        named, own = _ic_pin_texts(c, side_of, (ix0, iy0, ix1, iy1), stroke, out, text_cls)
    mx, my = (ix0 + ix1) / 2, (iy0 + iy1) / 2
    rs, vs = 3.0 * _ks(), STYLE["ic_value_size"] * _ks()
    value = None
    if cad_label_lines(c) is not None:               # CAD legt RefDes/Wert fest (component_svg)
        named = None
    elif c["kind"] != "CONN":                          # Stecker-"Wert" (z.B. 4PLG) ist irrelevant
        value = c.get("mpn_override") or c.get("part_label") or c["part"]   # echte MPN statt Pseudo-Name
    if named is None:
        pass
    elif named:
        # Innen stehen die Pin-Namen -> RefDes und Wert außen an den Körper (wie Pulsonix),
        # an die freieste Ecke über bzw. unter ihm.
        gap = 0.6
        w = max(_arial_w(c["refdes"], rs), _arial_w(value, vs))
        h = CAP_HEIGHT * rs + (gap + CAP_HEIGHT * vs if value else 0)
        x, anc, top = _ic_title_place(c, side_of, (ix0, iy0, ix1, iy1), w, h,
                                       obstacles if obstacles is not None else [], own)
        yr = iy0 - 0.4 - h + CAP_HEIGHT * rs if top else iy1 + 0.4 + CAP_HEIGHT * rs
        out.append(ic_label(x, yr, c["refdes"], rs, stroke, anc))
        if value:
            out.append(ic_label(x, yr + gap + CAP_HEIGHT * vs, value, vs, stroke, anc))
    else:
        out.append(ic_label(mx, my, c["refdes"], rs, stroke, "middle"))
        if value:
            out.append(ic_label(mx, my + 0.8 + CAP_HEIGHT * vs + 0.6, value, vs, stroke, "middle"))
    if c.get("placeholder"):                        # klar als geschätzt kennzeichnen
        out.append(label(mx, my + 5.6, "(Platzhalter – Geometrie fehlt)", 1.8, EX_COLOR, "middle"))
    return out


CONN_PIN_R = 1.0                # Radius des Halbkreises am Stecker-Pin (Raster)
CONN_PIN_EXT = 0.4              # gerade Verlängerung beider Enden (sehr kurz)


def is_connector_pin(c):
    """Einzelner Stecker-Pin: Bauteilart CONN mit genau einem Pin (Gatter X18.1 …, Laborbuchse)."""
    return c["kind"] == "CONN" and len(c["pins"]) == 1


def _conn_pin_dir(c):
    """Richtung vom Pin in das Symbol (achsparallel): zur Mitte der CAD-Symbolbox; ohne
    brauchbare Box nach oben."""
    (px, py), b = c["pins"][0]["grid"], c.get("bbox_grid")
    if b:
        dx, dy = (b[0] + b[2]) / 2 - px, (b[1] + b[3]) / 2 - py
        if abs(dx) > 1e-6 or abs(dy) > 1e-6:
            return (1.0 if dx > 0 else -1.0, 0.0) if abs(dx) >= abs(dy) else \
                   (0.0, 1.0 if dy > 0 else -1.0)
    return 0.0, -1.0


def connector_pin_symbol(c):
    """Stecker-Pin: gerader Abgang vom Pin (Länge = Radius) bis zum Scheitel eines
    Halbkreises, der vom Pin weg offen ist; beide Enden um CONN_PIN_EXT gerade
    verlängert. Bogen samt Verlängerungen ist EIN Linienzug mit Gehrung, Strich wie die
    Leitung. RefDes an der offenen Seite."""
    (px, py) = c["pins"][0]["grid"]
    dx, dy = _conn_pin_dir(c)
    qx, qy = -dy, dx                                   # quer zur Richtung
    r, e = CONN_PIN_R, CONN_PIN_EXT
    top = (px + r * dx, py + r * dy)                   # Scheitel = Ende des Abgangs
    cx, cy = px + 2 * r * dx, py + 2 * r * dy          # Kreismitte
    a = (cx + r * qx, cy + r * qy)
    b = (cx - r * qx, cy - r * qy)
    ta, tb = (a[0] + e * dx, a[1] + e * dy), (b[0] + e * dx, b[1] + e * dy)

    def sweep(p0, p1):                                 # Viertelbogen um die Mitte
        return 1 if (p0[0] - cx) * (p1[1] - cy) - (p0[1] - cy) * (p1[0] - cx) > 0 else 0
    d = (f"M{n(px)},{n(py)} L{n(top[0])},{n(top[1])} "
         f"M{n(ta[0])},{n(ta[1])} L{n(a[0])},{n(a[1])} "
         f"A{n(r)},{n(r)} 0 0 {sweep(a, top)} {n(top[0])},{n(top[1])} "
         f"A{n(r)},{n(r)} 0 0 {sweep(top, b)} {n(b[0])},{n(b[1])} L{n(tb[0])},{n(tb[1])}")
    out = [f'<path d="{d}" fill="none" stroke="{STYLE["symbol"]}" stroke-width="{STYLE["line_w"]}" '
           f'stroke-linejoin="miter"/>']
    xs = [px, ta[0], tb[0]]
    ys = [py, ta[1], tb[1]]
    c["body_grid"] = [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)]
    rs, gap = _sz("refdes_size"), 0.5
    tip = 2 * r + e                                    # Pin -> Ende der Verlängerung
    if dx:                                             # waagerecht: Text hinter der Öffnung
        lx = px + dx * (tip + gap)
        out.append(label(lx, py + CAP_HEIGHT * rs / 2, c["refdes"], rs, STYLE["refdes"],
                         "start" if dx > 0 else "end"))
    else:                                              # senkrecht: über bzw. unter der Öffnung
        ly = py + dy * (tip + gap) + (CAP_HEIGHT * rs if dy > 0 else 0)
        out.append(label(px, ly, c["refdes"], rs, STYLE["refdes"], "middle"))
    return out


JUMPER_R = 0.6                  # Radius der beiden Kontaktkreise (Raster)
JUMPER_PITCH = 3.0              # Kreisabstand beim 2-Pol (wie die Pins der Gatter)
JUMPER_DEPTH = 2.0              # Gatter: Pin -> Kreismitte
JUMPER_GAP = 0.3                # Luft Kreis -> Bügel
JUMPER_RISE = 1.0               # Scheitelhöhe des Bügels über seinen Enden


def is_jumper(c):
    """Steckbrücke: Subtyp `jumper` aus der Library-Konvention (dort steht, welche
    Bauteilklasse und welche Teilenamen dazugehören)."""
    return c.get("device_subtype") == "jumper" and bool(c.get("pins"))


def jumper_mates(l1):
    """Steckbrücken aus zwei einpoligen Gattern (J19.1, J19.2): RefDes -> (Pin des anderen
    Gatters, trägt die Beschriftung). Nur Paare, die nebeneinander in dieselbe Richtung
    zeigen; jedes andere Gatter bleibt ein Kasten."""
    gates = {}
    for c in l1["components"]:
        if is_jumper(c) and len(c["pins"]) == 1 and c.get("refdes_base"):
            gates.setdefault(c["refdes_base"], []).append(c)
    out = {}
    for pair in gates.values():
        if len(pair) != 2:
            continue
        a, b = sorted(pair, key=lambda c: c["refdes"])
        (ax, ay), (bx, by) = a["pins"][0]["grid"], b["pins"][0]["grid"]
        dx, dy = _conn_pin_dir(a)
        if _conn_pin_dir(b) == (dx, dy) and abs((bx - ax) * dx + (by - ay) * dy) < 1e-6:
            out[a["refdes"]] = ((bx, by), True)
            out[b["refdes"]] = ((ax, ay), False)
    return out


def _jumper_half(pin, ctr, apex, nx, ny):
    """Eine Hälfte der Steckbrücke: Zuleitung bis zum Kreis, Kreis, halber Bügel bis zum
    Scheitel. Der Bügel ist eine halbe Parabel; am Scheitel laufen beide Hälften
    tangential aufeinander zu, darum bleibt dort keine Stoßstelle."""
    r, h = JUMPER_R, JUMPER_RISE
    L = math.hypot(ctr[0] - pin[0], ctr[1] - pin[1]) or 1.0
    edge = (ctr[0] - (ctr[0] - pin[0]) / L * r, ctr[1] - (ctr[1] - pin[1]) / L * r)
    s = (ctr[0] + nx * (r + JUMPER_GAP), ctr[1] + ny * (r + JUMPER_GAP))
    q = ((s[0] + apex[0] + nx * h) / 2, (s[1] + apex[1] + ny * h) / 2)
    d = (f"M{n(pin[0])},{n(pin[1])} L{n(edge[0])},{n(edge[1])} "
         f"M{n(s[0])},{n(s[1])} Q{n(q[0])},{n(q[1])} {n(apex[0])},{n(apex[1])}")
    return [f'<path d="{d}" fill="none" stroke="{STYLE["symbol"]}" '
            f'stroke-width="{STYLE["line_w"]}"/>',
            f'<circle cx="{n(ctr[0])}" cy="{n(ctr[1])}" r="{n(r)}" fill="none" '
            f'stroke="{STYLE["symbol"]}" stroke-width="{STYLE["line_w"]}"/>']


def jumper_symbol(c, mate=None, titled=True):
    """Steckbrücke: zwei Kontaktkreise, darüber ein Bügel. Ohne `mate` ein 2-Pol (Pins
    gegenüber, Bügel waagerecht nach oben, senkrecht nach rechts). Mit `mate` ein Gatter
    eines Paars: es zeichnet nur seine Hälfte (eigene Gruppe, eigene Klickfläche und
    Färbung), der Bügel zeigt vom Pin weg. Das Paar trägt EINE Beschriftung ohne
    Gatter-Endung; den Wert (2PLG) zeigt die Steckbrücke nicht."""
    pins = [tuple(q["grid"]) for q in c["pins"]]
    if mate is None:
        p1, p2 = sorted(pins)
        L = math.hypot(p2[0] - p1[0], p2[1] - p1[1]) or 1.0
        ux, uy = (p2[0] - p1[0]) / L, (p2[1] - p1[1]) / L
        nx, ny = uy, -ux
        mid = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
        w = min(JUMPER_PITCH / 2, L * 0.25)
        halves = [(p1, (mid[0] - ux * w, mid[1] - uy * w)),
                  (p2, (mid[0] + ux * w, mid[1] + uy * w))]
    else:
        nx, ny = _conn_pin_dir(c)
        pin, dep = pins[0], JUMPER_DEPTH
        mid = ((pin[0] + mate[0]) / 2 + nx * dep, (pin[1] + mate[1]) / 2 + ny * dep)
        halves = [(pin, (pin[0] + nx * dep, pin[1] + ny * dep))]
    lift = JUMPER_R + JUMPER_GAP + JUMPER_RISE
    apex = (mid[0] + nx * lift, mid[1] + ny * lift)
    out = []
    xs, ys = [apex[0]], [apex[1]]
    for pin, ctr in halves:
        out += _jumper_half(pin, ctr, apex, nx, ny)
        xs += [pin[0], ctr[0] - JUMPER_R, ctr[0] + JUMPER_R]
        ys += [pin[1], ctr[1] - JUMPER_R, ctr[1] + JUMPER_R]
    c["body_grid"] = [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)]
    if titled:
        rs, gap = _sz("refdes_size"), 0.5
        text = (c.get("refdes_base") or c["refdes"]) if mate else c["refdes"]
        lx, ly = apex[0] + nx * gap, apex[1] + ny * gap
        if nx:                                         # Bügel seitlich: Text dahinter
            out.append(label(lx, ly + CAP_HEIGHT * rs / 2, text, rs, STYLE["refdes"],
                             "start" if nx > 0 else "end"))
        else:                                          # Bügel oben/unten: Text mittig davor
            out.append(label(lx, ly + (CAP_HEIGHT * rs if ny > 0 else 0), text, rs,
                             STYLE["refdes"], "middle"))
    return out


def _uvec(dx, dy):
    L = math.hypot(dx, dy) or 1
    return dx / L, dy / L


def _arrow(tip, dux, duy, col, sz=1.0):
    """Gefülltes Pfeil-Dreieck an tip, Spitze in Richtung (dux,duy)."""
    bx, by = tip[0] - dux * sz, tip[1] - duy * sz
    nx, ny = -duy, dux
    return poly([tip, (bx + nx * sz * 0.55, by + ny * sz * 0.55),
                 (bx - nx * sz * 0.55, by - ny * sz * 0.55)], 0.3, col, col)


def _role_pins(c, role, aliases):
    """Alle Pin-Positionen einer ROLLE (aus der Konvention im L1 gesetzt), mit Pin-Namen
    als Rückfall (z.B. GATE oder G). Leistungs-FETs haben mehrere S/D-Pins."""
    al = {a.upper() for a in aliases}
    return [tuple(q["grid"]) for q in c["pins"]
            if q.get("role") == role or (q.get("pin_name") or "").upper() in al]


def _pin_grid(c, role, aliases):
    """Erste Pin-Position einer Rolle (siehe _role_pins) oder None."""
    ps = _role_pins(c, role, aliases)
    return ps[0] if ps else None


def _centroid(pts):
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


class _TrFrame:
    """Bezugsrahmen eines Transistors: Hauptachse durch die Schwerpunkte der beiden
    Hauptanschlüsse (D/S bzw. C/E, mehrere Pins je Rolle erlaubt), Querrichtung zur
    Seite des Steuerpins (G bzw. B). Nur das VORZEICHEN der Querlage zählt — sitzt der
    Steuerpin nicht mittig (Gate auf Höhe von S, wie in manchen Bibliotheken), bleibt
    das Symbol trotzdem rechtwinklig; die Zuleitung nimmt den Versatz mit einem Knick
    auf. a1 = Drain/Kollektor (+Achse), a2 = Source/Emitter (−Achse)."""

    def __init__(self, ctl, a1s, a2s):
        self.ctl, self.a1s, self.a2s = ctl, a1s, a2s
        A1, A2 = _centroid(a1s), _centroid(a2s)
        self.m = ((A1[0] + A2[0]) / 2, (A1[1] + A2[1]) / 2)
        self.a = _uvec(A1[0] - A2[0], A1[1] - A2[1])
        vx, vy = -self.a[1], self.a[0]
        side = (ctl[0] - self.m[0]) * vx + (ctl[1] - self.m[1]) * vy
        self.p = (vx, vy) if side >= 0 else (-vx, -vy)
        self.half = math.dist(A1, A2) / 2               # halber Abstand der Hauptanschlüsse
        self.A1, self.A2 = A1, A2

    def q(self, al, pe):                                # (entlang Achse, quer) -> absolut
        return (self.m[0] + self.a[0] * al + self.p[0] * pe,
                self.m[1] + self.a[1] * al + self.p[1] * pe)

    def local(self, pt):                                # absolut -> (entlang, quer)
        dx, dy = pt[0] - self.m[0], pt[1] - self.m[1]
        return dx * self.a[0] + dy * self.a[1], dx * self.p[0] + dy * self.p[1]

    def ctl_lead(self, t_min, t_max, bar):
        """Zuleitung Steuerpin -> Balken (quer bei `bar`, entlang von t_min bis t_max):
        senkrecht auf den Balken; liegt der Pin entlang der Achse daneben, zuerst
        parallel zur Achse, dann mit Knick auf den Balken — EIN Linienzug."""
        ga, gp = self.local(self.ctl)
        t = max(t_min, min(t_max, ga))
        if abs(ga - t) < 0.05 or gp <= bar:
            return [self.ctl, self.q(t, bar)]
        return [self.ctl, self.q(t, gp), self.q(t, bar)]

    def bus(self, pins, at):
        """Mehrere Pins derselben Rolle: je ein Strich vom Schwerpunkt `at` zum Pin."""
        return [line(at, p) for p in pins if math.dist(at, p) > 0.05]

    def label(self, c, t_gate, depth, body_half):
        """RefDes dort, wo keine Leitung abgeht. Liegen die Hauptanschlüsse auf der
        Achse jenseits des Körpers (`body_half` = halbe Körperlänge entlang der Achse),
        laufen ihre Leitungen entlang der Achse weg: RefDes neben die Achse auf die
        Seite gegenüber dem Steuerpin. Sitzen sie dagegen an den Körperenden (Leitungen
        gehen quer weg), kommt der RefDes ans Achsende, an dem die Steuerleitung NICHT
        ankommt, quer mittig über dem Körper (`depth` = Körpertiefe)."""
        rs = _sz("refdes_size")
        if self.half > body_half + 0.5:
            x, y = self.q(0.0, -1.0)
            dx, dy = -self.p[0], -self.p[1]             # vom Körper weg
        else:
            end = -1 if t_gate > 0.05 else 1            # Steuerpin am +Ende -> anderes Ende
            x, y = self.q(max(self.half, body_half) * end, depth / 2)
            dx, dy = self.a[0] * end, self.a[1] * end
        if abs(dx) >= abs(dy):                          # Platz links/rechts: daneben
            x += 0.6 * (1 if dx > 0 else -1)
            return label(x, y + CAP_HEIGHT * rs / 2, c["refdes"], rs, STYLE["refdes"],
                         "start" if dx > 0 else "end")
        y += (0.6 + CAP_HEIGHT * rs) if dy > 0 else -0.6
        return label(x, y, c["refdes"], rs, STYLE["refdes"], "middle")


def _tr_frame(c):
    """(_TrFrame, Subtyp) für MOSFET/BJT mit vollständigen Rollen, sonst (None, Subtyp)."""
    sub = c.get("device_subtype")
    if sub in ("nmos", "pmos"):
        ctl = _role_pins(c, "gate", ("GATE", "G"))
        a1, a2 = _role_pins(c, "drain", ("DRAIN", "D")), _role_pins(c, "source", ("SOURCE", "S"))
    elif sub in ("npn", "pnp"):
        ctl = _role_pins(c, "base", ("BASE", "B"))
        a1 = _role_pins(c, "collector", ("COLLECTOR", "C"))
        a2 = _role_pins(c, "emitter", ("EMITTER", "E"))
    else:
        return None, sub
    if not (ctl and a1 and a2) or math.dist(_centroid(a1), _centroid(a2)) < 1e-6:
        return None, sub
    return _TrFrame(ctl[0], a1, a2), sub


# MOSFET-Symbol: Maße ABSOLUT in Rastereinheiten, unabhängig von der Pin-Lage der
# Bibliothek (ein Grundsymbol; Zuleitungen nehmen die Differenz auf).
FET_H = 2.0                # halbe Kanalhöhe (Drain-/Source-Finger entlang der Achse)
FET_FINGER = 1.9           # Kanal quer zur D-S-Achse (Länge der Finger)
FET_GATE_GAP = 0.6         # Spalt Gate-Balken <-> Kanal
FET_GAP = 0.5              # Lücke zwischen den Kanal-Segmenten (Enhancement)
BJT_BAR_GAP = 2.2          # Abstand Basis-Balken <-> C-E-Achse (BJT-Symbol)


def body_center(c):
    """Mitte des GEZEICHNETEN Körpers für Symbole mit seitlichem Steueranschluss, deren
    Körper NEBEN der Hauptachse liegt: MOSFET (zwischen D-S-Achse und Gate-Balken) und
    BJT (zwischen C-E-Achse und Basis-Balken). Für alles andere None — dort taugt die
    Pin-Geometrie. Gebraucht vom Ex-Kreis (ex_marks.ex_circle), damit er auf dem Symbol
    sitzt und nicht auf der Achse daneben. Rückgabe (x, y, (Achspin1, Achspin2)) — die
    beiden Achspins braucht der Kreis für seinen Radius."""
    f, sub = _tr_frame(c)
    if not f:
        return None
    off = (FET_FINGER + FET_GATE_GAP if sub in ("nmos", "pmos") else BJT_BAR_GAP) / 2
    x, y = f.q(0.0, off)
    return x, y, (f.A1, f.A2)


def fet_symbol(c, sub):
    """MOSFET-Symbol (Enhancement, OHNE Body-Diode), an der IEC-Norm orientiert:
    Gate-Balken | schmaler Spalt | Kanal aus 3 Segmenten neben der D-S-Achse;
    Drain/Source knicken vom Kanal zur Achse und laufen zu den Pins; Substrat-Pfeil am
    Bulk-Finger (nMOS zum Kanal, pMOS weg). Körper in fester Größe (FET_*), egal wie
    die Bibliothek die Pins legt (_TrFrame); mehrere S-/D-Pins (Leistungs-FET) laufen
    sternförmig auf ihren Schwerpunkt."""
    f, _ = _tr_frame(c)
    if not f:
        return ic_symbol(c)                            # kein sauberes G/D/S -> Kasten
    col, LW = STYLE["symbol"], STYLE["line_w"]
    q = f.q
    h = min(FET_H, max(1.2, f.half))                   # enge D-S-Pins: Kanal passt dazwischen
    cch, gbar = FET_FINGER, FET_FINGER + FET_GATE_GAP
    sl = (2 * h - 2 * FET_GAP) / 3                     # Segmentlänge bei zwei Lücken

    def seg(a, b):                                     # Kanal-Segment: BUTT-Kappe -> Lücken bleiben offen
        return line(a, b, 0.4, col)

    out = [line(q(h + 0.1, gbar), q(-h - 0.1, gbar), 0.4, col)]       # Gate-Balken (BUTT)
    glead = f.ctl_lead(-h, h, gbar)
    out.append(polyline(glead, LW, col) if len(glead) == 3 else line(*glead, LW, col))
    out.append(seg(q(h, cch), q(h - sl, cch)))                        # Kanal: Drain-Segment
    out.append(seg(q(sl / 2, cch), q(-sl / 2, cch)))                  #        Mittel-Segment
    out.append(seg(q(-h + sl, cch), q(-h, cch)))                      #        Source-Segment
    for ctr, sgn in ((f.A1, 1), (f.A2, -1)):                          # Finger -> Achse -> Pin
        pts = [q(h * sgn, cch), q(h * sgn, 0)]
        if math.dist(pts[-1], ctr) > 0.05:
            pts.append(ctr)
        out.append(polyline(pts, LW, col))                            # EIN Zug -> spitze Ecke
    out += f.bus(f.a1s, f.A1) + f.bus(f.a2s, f.A2)
    out.append(polyline([q(0.0, cch), q(0.0, 0), q(-h, 0)], LW, col))  # Bulk -> Achse -> Source
    adir = f.p if sub == "nmos" else (-f.p[0], -f.p[1])               # Substrat-Pfeil
    asz = 0.9                                                         # zentriert auf dem Bulk-Finger
    amid = q(0.0, cch * 0.5)
    out.append(_arrow((amid[0] + adir[0] * asz / 2, amid[1] + adir[1] * asz / 2),
                      adir[0], adir[1], col, asz))
    out.append(f.label(c, f.local(glead[-1])[0], gbar, h))
    return out


NET_LABEL_GAP = 0.4             # Abstand Netzname (side: above) über der Leitung
SOLDER_JUMPER_GAP = 0.25       # halber Spalt zwischen den Pads
SOLDER_JUMPER_R = 1.0           # Pad-Radius (wie im SVG der Bibliothek), schrumpft bei engen Pins
SOLDER_JUMPER_MID = 0.5         # dreipolig: halbe Breite des Mittel-Pads entlang der Achse
SOLDER_JUMPER_BRIDGE = 0.5      # geschlossen: halbe Höhe des Stegs über dem Spalt (Anteil von r)


def is_solder_jumper(c):
    """Lötbrücke: Subtyp `solder_jumper` aus der Library-Konvention. Zweipolig kommt sie
    aus der Symbolbibliothek (solder_jumper.svg bzw. solder_jumper_closed.svg),
    dreipolig aus solder_jumper3_symbol."""
    return c.get("device_subtype") == "solder_jumper"


def _d_pad(cx, cy, r, s, u, v):
    """Gefülltes D-Pad: Halbkreis um (cx, cy), Wölbung in Richtung s·u, flache Seite
    durch den Mittelpunkt (quer zur Achse u)."""
    (ux, uy), (vx, vy) = u, v
    pts = [(cx + r * (math.cos(a) * vx + s * math.sin(a) * ux),
            cy + r * (math.cos(a) * vy + s * math.sin(a) * uy))
           for a in (math.pi * i / 12 for i in range(13))]
    return poly(pts, 0, "none", "#111")


def _axis_rect(m, u, v, a0, a1, h):
    """Gefülltes Rechteck in Achs-Koordinaten: entlang u von a0 bis a1, quer ±h."""
    (mx, my), (ux, uy), (vx, vy) = m, u, v
    pts = [(mx + a * ux + b * vx, my + a * uy + b * vy)
           for a, b in ((a0, -h), (a1, -h), (a1, h), (a0, h))]
    return poly(pts, 0, "none", "#111")


def _closed_pairs(c):
    """Gebrückte Pin-Paare als Mengen (L1 `jumper_closed`, aus der Konvention)."""
    return [frozenset(map(str, p)) for p in c.get("jumper_closed") or [] if len(p) == 2]


def solder_jumper3_symbol(c):
    """Dreipolige Lötbrücke: zwei D-Pads außen (Wölbung nach außen), ein rechteckiges
    Pad in der Mitte, je ein Spalt dazwischen. Die beiden am weitesten auseinander
    liegenden Pins gehören zu den Außen-Pads, der dritte zum Mittel-Pad; seine Leitung
    läuft quer zur Achse an das Pad (mit Knick als ein Linienzug, wenn der Pin seitlich
    versetzt sitzt). Gebrückte Seiten (L1 `jumper_closed`) bekommen einen Steg. RefDes
    auf der Seite gegenüber dem Mittel-Pin."""
    pins = [(str(q["pin"]), tuple(q["grid"])) for q in c["pins"]]
    i, j = max(((0, 1), (0, 2), (1, 2)), key=lambda ij: math.dist(pins[ij[0]][1], pins[ij[1]][1]))
    (na, pa), (nb, pb) = pins[i], pins[j]
    nm, pm = pins[3 - i - j]
    (mx, my), u, v, L = perp(pa, pb)
    ux, uy = u
    vx, vy = v
    g2, hw, r = 2 * SOLDER_JUMPER_GAP, SOLDER_JUMPER_MID, SOLDER_JUMPER_R
    k = min(1.0, (L / 2) * 0.9 / (hw + g2 + r))          # enge Pins: alles gleichmäßig kleiner
    g2, hw, r = g2 * k, hw * k, max(0.3, r * k)
    flat = hw + g2                                       # Achsabstand flache Seite der Außen-Pads
    at = lambda a, b: (mx + a * ux + b * vx, my + a * uy + b * vy)
    out = [_axis_rect((mx, my), u, v, -hw, hw, r)]       # Mittel-Pad
    for s, p in ((-1, pa), (1, pb)):
        out.append(_d_pad(*at(s * flat, 0), r, s, u, v))
        apex = at(s * (flat + r), 0)
        if math.dist(p, apex) > 0.05:
            out.append(line(p, apex))
    da = (pm[0] - mx) * ux + (pm[1] - my) * uy           # Mittel-Pin in Achs-Koordinaten
    db = (pm[0] - mx) * vx + (pm[1] - my) * vy
    side = 1 if db >= 0 else -1
    if abs(db) > r + 0.05:
        t = max(-hw, min(hw, da))
        pts = [pm, at(t, db), at(t, side * r)] if abs(da - t) > 0.05 else [pm, at(t, side * r)]
        out.append(polyline(pts) if len(pts) == 3 else line(*pts))
    closed = _closed_pairs(c)
    for s, n_out in ((-1, na), (1, nb)):
        if frozenset((n_out, nm)) in closed:
            a0, a1 = sorted((s * (hw - 0.05), s * (flat + 0.05)))
            out.append(_axis_rect((mx, my), u, v, a0, a1, r * SOLDER_JUMPER_BRIDGE))
    out += _labels_away((mx, my), u, (-side * vx, -side * vy), r,   # gegenüber dem Mittel-Pin
                        [(c["refdes"], _sz("refdes_size"), STYLE["refdes"])])
    return out


def _labels_away(m, u, d, depth, texts):
    """Beschriftung eines Symbols mit Achse u um m, auf der Seite d (Einheitsvektor quer
    zur Achse), jenseits der halben Körpertiefe `depth`. `texts` = [(Text, Größe, Farbe)]
    als Zeilen in Lesereihenfolge (RefDes zuerst). Liegende Achse: über/unter dem
    Körper, zentriert; stehende Achse: daneben, linksbündig bzw. rechtsbündig."""
    (mx, my), (ux, uy), (dx, dy) = m, u, d
    texts = [t for t in texts if t[0]]
    if not texts:
        return []
    out, step = [], 1.4                                  # Zeilenabstand wie bei den 2-Polen
    if abs(ux) >= abs(uy):
        if dy > 0:
            y = my + depth + 0.18 + CAP_HEIGHT * texts[0][1] + STYLE["label_gap"]
            for t, sz, col in texts:
                out.append(label(mx, y, t, sz, col, "middle"))
                y += step
        else:                                            # darüber: letzte Zeile am Körper
            y = my - depth - 0.18 - STYLE["label_gap"] - (len(texts) - 1) * step
            for t, sz, col in texts:
                out.append(label(mx, y, t, sz, col, "middle"))
                y += step
        return out
    x = mx + (depth + 0.4) * (1 if dx > 0 else -1)
    y = my - (len(texts) - 1) * step / 2 + CAP_HEIGHT * texts[0][1] / 2
    for t, sz, col in texts:
        out.append(label(x, y, t, sz, col, "start" if dx > 0 else "end"))
        y += step
    return out


ARRAY_DIODE_SPAN = 3.0          # Diode in einer Innenschaltung: kleiner als der 2-Pol (k ≈ 0,6)


def _diode_on(p_from, p_to, anode_first, sub=None, body_at=None, span=None):
    """Bibliotheks-Diode (diode.svg, mit sub z.B. tvs_uni) auf der geraden Strecke
    p_from -> p_to, Körper um `body_at` (Vorgabe: Streckenmitte), Länge `span`
    zwischen den kanonischen Ankern (bestimmt die Größe, siehe symbol_lib.MIN_LEAD);
    der Rest der Strecke sind Leitungen. anode_first: Anode liegt bei p_from."""
    L = math.dist(p_from, p_to)
    if L < 1e-6:
        return []
    ux, uy = (p_to[0] - p_from[0]) / L, (p_to[1] - p_from[1]) / L
    sp = min(span or L, L)
    t0 = L / 2 if body_at is None else ((body_at[0] - p_from[0]) * ux + (body_at[1] - p_from[1]) * uy)
    t0 = max(sp / 2, min(L - sp / 2, t0))
    a = (p_from[0] + ux * (t0 - sp / 2), p_from[1] + uy * (t0 - sp / 2))
    b = (p_from[0] + ux * (t0 + sp / 2), p_from[1] + uy * (t0 + sp / 2))
    an, ka = (a, b) if anode_first else (b, a)
    comp = {"refdes": "", "kind": "SEMI", "device_subtype": sub,
            "pins": [{"pin": "A", "role": "anode", "grid": list(an)},
                     {"pin": "K", "role": "cathode", "grid": list(ka)}]}
    out = [e for e in (line(p_from, a) if t0 - sp / 2 > 0.05 else None,
                       line(b, p_to) if L - t0 - sp / 2 > 0.05 else None) if e]
    out.append(symbol_lib.place(comp, {tuple(an), tuple(ka)}, scale=_ks()))
    return out


def _dot(p):
    return f'<circle cx="{n(p[0])}" cy="{n(p[1])}" r="0.6" fill="{STYLE["symbol"]}"/>'


def is_dual_diode(c):
    """Doppeldiode mit gemeinsamem Anschluss (gemeinsame Kathode wie BAT54C/BAV70 oder
    gemeinsame Anode wie BAT54A/BAW56) — universell an den Pin-Rollen erkannt: drei Pins,
    nur anode/cathode, eine Rolle zweimal (die Außen-Pins), die andere einmal (der
    gemeinsame Pin). Woher die Rollen kommen (Pin-Name, pin_number_roles), regelt die
    Konvention."""
    pins = c.get("pins") or []
    if len(pins) != 3 or c.get("kind") not in ("SEMI", "IC"):
        return False
    roles = [q.get("role") for q in pins]
    return (set(roles) == {"anode", "cathode"}
            and sorted(roles.count(r) for r in ("anode", "cathode")) == [1, 2])


def dual_diode_symbol(c):
    """Doppeldiode: die beiden Außen-Pins (gleiche Rolle) liegen auf einer Achse, der
    gemeinsame Pin daneben. Je Hälfte eine Diode aus der Bibliothek (fester Körper) vom
    Außen-Pin zur Mitte, dort Knotenpunkt und die Leitung zum gemeinsamen Pin (mit
    Knick als ein Linienzug, wenn er seitlich versetzt sitzt). Beschriftung auf der Seite
    gegenüber dem gemeinsamen Pin."""
    roles = [q["role"] for q in c["pins"]]
    common = next(r for r in ("anode", "cathode") if roles.count(r) == 1)
    cm = tuple(c["pins"][roles.index(common)]["grid"])
    pa, pb = (tuple(q["grid"]) for q in c["pins"] if q["role"] != common)
    (mx, my), u, v, L = perp(pa, pb)
    da = (cm[0] - mx) * u[0] + (cm[1] - my) * u[1]
    db = (cm[0] - mx) * v[0] + (cm[1] - my) * v[1]
    side = 1 if db >= 0 else -1
    out = []
    for p in (pa, pb):                                   # Außen-Pin -> Mitte
        out += _diode_on(p, (mx, my), (common == "cathode"), span=ARRAY_DIODE_SPAN)
    if math.dist(cm, (mx, my)) > 0.05:                   # Mitte -> gemeinsamer Pin
        if abs(da) > 0.05 and abs(db) > 0.05:
            out.append(polyline([(mx, my), (mx + db * v[0], my + db * v[1]), cm]))
        else:
            out.append(line((mx, my), cm))
        out.append(_dot((mx, my)))
    val = c.get("mpn_override") or c.get("value_display")
    out += _labels_away((mx, my), u, (-side * v[0], -side * v[1]), 1.7,
                        [(c["refdes"], _sz("refdes_size"), STYLE["refdes"]),
                         (val, _sz("value_size"), STYLE["value"])])
    return out


ARRAY_STUB = 1.5               # ESD-Array: Pin -> Kastenkante (wie die IC-Pin-Stummel)
ARRAY_COL = 2.5                # Kastenkante -> erste Diodenspalte
ARRAY_PITCH = 3.5              # Abstand der Diodenspalten
ARRAY_RAIL = 5.0               # Pin-Reihe -> VBUS-/GND-Schiene (Lenkdioden-Array)
ARRAY_BODY_OFF = 2.4           # lange Spalte: Diodenkörper so weit vom I/O-Knoten


def _array_pins(c):
    """Pins eines ESD-Arrays nach Art: (gnd, supply, io) als Listen (Name, (x, y)),
    doppelte Pins (gleiche Nummer und Lage) nur einmal. Masse/Versorgung allein am
    Pin-Namen (potentials: allgemeines Engineering-Wissen)."""
    seen, gnd, sup, io = set(), [], [], []
    for q in c.get("pins") or []:
        key = (q.get("pin"), tuple(q["grid"]))
        if key in seen:
            continue
        seen.add(key)
        nm = q.get("pin_name") or ""
        item = (nm, tuple(q["grid"]))
        if potentials.name_suggests_ground(nm):
            gnd.append(item)
        elif potentials.pin_suggests_supply(nm):
            sup.append(item)
        else:
            io.append(item)
    return gnd, sup, io


def _array_frame(c):
    """Lokaler Rahmen eines ESD-Arrays: alle Pins auf zwei gegenüberliegenden Seiten.
    Rückgabe (to_abs, to_loc, xL, xR) — lokal liegen die Seiten links (xL) und rechts
    (xR), Reihen entlang y; sitzen die Pins oben/unten, sind x und y vertauscht. None,
    wenn die Pins nicht so liegen (dann bleibt es beim Kasten)."""
    pts = [tuple(q["grid"]) for q in c.get("pins") or []]
    for swap in (False, True):
        loc = [(p[1], p[0]) if swap else p for p in pts]
        xs = sorted({round(p[0], 3) for p in loc})
        if len(xs) == 2 and xs[1] - xs[0] >= 2 * (ARRAY_STUB + ARRAY_COL):
            f = (lambda p: (p[1], p[0])) if swap else (lambda p: p)
            return f, f, xs[0], xs[1]
    return None


def is_esd_array(c):
    """Schutz-Array (TVS-/Lenkdioden-Array) — universell erkannt: Halbleiter mit mehr als
    zwei Pins, mindestens einem Masse-Pin und mindestens zwei Signal-Pins, ohne
    Transistor-/Dioden-Rollen; die Pins liegen auf zwei gegenüberliegenden Seiten."""
    if c.get("kind") != "SEMI" or len(c.get("pins") or []) < 3:
        return False
    if any(q.get("role") for q in c["pins"]):
        return False
    gnd, sup, io = _array_pins(c)
    return bool(gnd) and len(io) >= 2 and len(sup) <= 1 and _array_frame(c) is not None


def esd_array_symbol(c):
    """ESD-Schutz-Array als Kasten mit Innenschaltung, Pins dort, wo die Bibliothek sie
    hat. Ohne Versorgungs-Pin: je I/O eine TVS-Diode (tvs_uni) zur GND-Schiene, die
    durch die Höhe des GND-Pins läuft. Mit Versorgungs-Pin (VBUS): Lenkdioden je I/O
    nach VBUS und von GND, beide Schienen außerhalb der Pin-Reihen, dazwischen die
    Z-Diode. Kreuzungen ohne Punkt sind keine Verbindung."""
    to_abs, to_loc, xL, xR = _array_frame(c)
    gnd, sup, io = _array_pins(c)
    L = lambda nm_p: (nm_p[0], to_loc(nm_p[1]))
    gnd, sup, io = [L(x) for x in gnd], [L(x) for x in sup], [L(x) for x in io]
    bxL, bxR = xL + ARRAY_STUB, xR - ARRAY_STUB
    A = to_abs
    segs, out = [], []                                   # segs: lokale Leitungen (für Punkte)

    def wire(*pts):
        segs.append(pts)

    def col_x(side, k):
        return bxL + ARRAY_COL + k * ARRAY_PITCH if side < 0 else bxR - ARRAY_COL - k * ARRAY_PITCH

    def side_of(p):
        return -1 if abs(p[0] - xL) < abs(p[0] - xR) else 1

    gname, gp = gnd[0]
    rows = [p[1] for _, p in io]
    diodes = []                                          # (von, nach, Anode zuerst, sub, Körper)
    if not sup:                                          # TVS je I/O nach GND
        gy = gp[1]
        xs = []
        for _, p in io:
            if abs(p[1] - gy) < 0.05:
                return ic_symbol(c)                      # I/O auf GND-Höhe: kein Platz
            x = col_x(side_of(p), 0)
            xs.append(x)
            wire(p, (x, p[1]))
            diodes.append(((x, gy), (x, p[1]), True, "tvs_uni", None))
        rail = sorted(set(xs + [gp[0]]))
        wire((rail[0], gy), (rail[-1], gy))
        top, bot = min(rows + [gy]), max(rows + [gy])
    else:                                                # Lenkdioden + Z-Diode
        vname, vp = sup[0]
        flip = gp[1] < (min(rows) + max(rows)) / 2       # GND-Pin oben -> GND-Schiene oben
        yT, yB = min(rows) - ARRAY_RAIL, max(rows) + ARRAY_RAIL
        yG, yV = (yT, yB) if flip else (yB, yT)
        xs = []
        for side in (-1, 1):                             # je Seite: obere Reihe innen
            mine = sorted((p for _, p in io if side_of(p) == side), key=lambda p: p[1])
            for k, p in enumerate(reversed(mine)):
                x = col_x(side, k)
                xs.append(x)
                wire(p, (x, p[1]))
                for rail_y, anode_at_node in ((yV, True), (yG, False)):
                    far = abs(rail_y - p[1]) > 2 * ARRAY_BODY_OFF + 1
                    body = (x, p[1] + math.copysign(ARRAY_BODY_OFF, rail_y - p[1])) if far else None
                    diodes.append(((x, p[1]), (x, rail_y), anode_at_node, None, body))
        zx = (bxL + bxR) / 2                             # Z-Diode GND -> VBUS in der Mitte
        diodes.append(((zx, yG), (zx, yV), True, "tvs_uni", None))
        for (_, p), ry in ((gnd[0], yG), (sup[0], yV)):  # Pin -> Schiene, mit Knick
            xk = bxL + 1.0 if side_of(p) < 0 else bxR - 1.0
            wire(p, (xk, p[1]), (xk, ry))
            xs.append(xk)
        xs.append(zx)
        for ry in (yG, yV):
            wire((min(xs), ry), (max(xs), ry))
        top, bot = yT, yB
    y0, y1 = top - 1.5, bot + 1.5
    out.append(poly([A((bxL, y0)), A((bxR, y0)), A((bxR, y1)), A((bxL, y1))], None, "#111", "#fff"))
    for pts in segs:
        absp = [A(p) for p in pts]
        out.append(polyline(absp) if len(absp) > 2 else line(*absp))
    for p_from, p_to, af, sub, body in diodes:
        out += _diode_on(A(p_from), A(p_to), af, sub, A(body) if body else None, ARRAY_DIODE_SPAN)
    ends = {}                                            # Knotenpunkte: >= 3 Leitungsenden/-durchgänge
    allsegs = [(pts[i], pts[i + 1]) for pts in segs for i in range(len(pts) - 1)]
    allsegs += [(d[0], d[1]) for d in diodes]
    cand = {p for s_ in allsegs for p in s_}
    for p in cand:
        deg = 0
        for a, b in allsegs:
            if math.dist(a, p) < 0.05 or math.dist(b, p) < 0.05:
                deg += 1
            elif abs(math.dist(a, p) + math.dist(p, b) - math.dist(a, b)) < 0.02:
                deg += 2                                 # Durchgang durch den Punkt
        if deg >= 3:
            ends[p] = deg
    pin_pts = {p for _, p in gnd + sup + io}
    out += [_dot(A(p)) for p in ends if p not in pin_pts]
    bx0, by0 = A((bxL, y0)); bx1, by1 = A((bxR, y1))
    c["body_grid"] = [min(bx0, bx1), min(by0, by1), max(bx0, bx1), max(by0, by1)]
    tx, ty = min(bx0, bx1), min(by0, by1)                # Beschriftung über dem Kasten
    val = c.get("mpn_override") or c.get("value_display")
    out.append(label(tx, ty - 0.6 - (1.4 if val else 0), c["refdes"], _sz("refdes_size"),
                     STYLE["refdes"], "start"))
    if val:
        out.append(label(tx, ty - 0.6, val, _sz("value_size"), STYLE["value"], "start"))
    return out


def is_net_tie(c):
    """NetTie (auch Sternpunkt): der Import setzt kind NETTIE bzw. net_tie."""
    return c.get("kind") == "NETTIE" or bool(c.get("net_tie"))


def net_tie_symbol(c):
    """NetTie: Leitung Pin zu Pin mit einem Parabel-Buckel in der Mitte (Brücke).
    Linie so dick wie eine Leitung, EIN Pfad (Linie–Parabel–Linie), damit an den
    Übergängen keine Stoßstellen entstehen. Buckel waagerecht nach oben, senkrecht nach
    rechts. Bei mehr als zwei Pins sternförmig über den Schwerpunkt mit Punkt.
    Keine Beschriftung: der RefDes ist ein Ersatzname (im CAD RefDes-los), er steht im
    Eigenschaften-Panel."""
    LW = STYLE["line_w"]
    HALF_W = 1.2                                     # halbe Buckelbreite (Pin-Abstand 6: 40 % Breite)
    H = 1.35                                         # Scheitelhöhe der Parabel (≈ 0,55 × Breite)
    pg = [tuple(q["grid"]) for q in c.get("pins") or []]
    if not pg:
        bb = c.get("bbox_grid") or [0, 0, 0, 0]
        pg = [((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2)]
    ctr = (sum(p[0] for p in pg) / len(pg), sum(p[1] for p in pg) / len(pg))
    if len(pg) == 2:
        p1, p2 = sorted(pg)                          # links->rechts bzw. oben->unten
        L = math.hypot(p2[0] - p1[0], p2[1] - p1[1]) or 1.0
        ux, uy = (p2[0] - p1[0]) / L, (p2[1] - p1[1]) / L
        w = min(HALF_W, L * 0.4)                     # halbe Buckelbreite
        a = (ctr[0] - ux * w, ctr[1] - uy * w)
        b = (ctr[0] + ux * w, ctr[1] + uy * w)
        nx, ny = uy, -ux                             # quer: waagerecht nach oben, senkrecht nach rechts
        # Quadratische Bézierkurve = Parabel; ihr Scheitel liegt auf halber Höhe des
        # Kontrollpunkts -> Kontrollpunkt auf 2*H für die Scheitelhöhe H.
        q = (ctr[0] + nx * 2 * H, ctr[1] + ny * 2 * H)
        d = (f"M{n(p1[0])} {n(p1[1])} L{n(a[0])} {n(a[1])} "
             f"Q{n(q[0])} {n(q[1])} {n(b[0])} {n(b[1])} L{n(p2[0])} {n(p2[1])}")
        return [f'<path d="{d}" fill="none" stroke="#111" stroke-width="{LW}" '
                f'stroke-linejoin="miter"/>']
    out = [line(p, ctr, LW) for p in pg if p != ctr]
    out.append(f'<circle cx="{n(ctr[0])}" cy="{n(ctr[1])}" r="{n(1.5 * LW)}" '
               f'fill="#111" stroke="none"/>')
    return out


def is_thyristor(c):
    """Thyristor (SCR) an den drei Rollen erkennen — universell, ohne Kundenregel:
    ein Bauteil mit genau Anode, Kathode UND Gate IST ein Thyristor. `device_subtype`
    'thyristor' (aus den Konventionen) zählt ebenso, ist aber nicht nötig."""
    if len(c.get("pins") or []) != 3:
        return False
    if c.get("device_subtype") == "thyristor":
        return True
    roles = {q.get("role") for q in c["pins"]}
    return {"anode", "cathode", "gate"} <= roles


def thyristor_symbol(c):
    """Thyristor: Dioden-Körper (Dreieck Anode -> Kathodenbalken) plus Gate, das
    dicht neben der Achse aus dem Kathodenbalken austritt und über eine 45-Grad-
    Diagonale nach außen zum Gate-Pin läuft.

    Masse ABSOLUT (kanonische Rastereinheiten) und aus der Symbolbibliothek
    übernommen, damit Diode und Thyristor gleich groß wirken: symbols/diode.svg
    zeichnet das Dreieck 3.8 hoch bei 1.7 halber Breite, der Balken ist 0.7 dick.
    Der Körper hat feste Größe; unterschiedliche Pin-Abstände nehmen allein die
    Zuleitungen auf (wie in der Symbolbibliothek: nicht dehnen)."""
    A = _pin_grid(c, "anode", ("ANODE", "A"))
    K = _pin_grid(c, "cathode", ("CATHODE", "K"))
    G = _pin_grid(c, "gate", ("GATE", "G"))
    if not (A and K and G):
        return ic_symbol(c)
    col = STYLE["symbol"]
    HALF = 1.9           # halbe Körperlänge: Dreieck-Basis bis Balken (Dreieck 3.8 hoch)
    HW = 1.7             # halbe Dreieckbreite = halbe Balkenlänge (wie diode.svg)
    BAR_W = 0.7          # Balkenstärke (wie diode.svg — dicker als die Zuleitungen)
    LW = STYLE["line_w"]  # Strichstärke der Zuleitungen
    GATE_OFF = 0.7       # Austritt des Gates aus dem Balken, neben der Achse
    DIAG_MIN, DIAG_MAX = 0.6, 1.6    # Grenzen der 45-Grad-Gate-Diagonalen
    mx, my = (A[0] + K[0]) / 2, (A[1] + K[1]) / 2
    ax, ay = _uvec(A[0] - mx, A[1] - my)               # Achse Kathode -> Anode
    nx, ny = -ay, ax                                   # senkrecht dazu
    if (G[0] - mx) * nx + (G[1] - my) * ny < 0:        # zur Gate-Seite orientieren
        nx, ny = -nx, -ny

    def q(al, pe):                                     # (entlang Achse, senkrecht) -> absolut
        return (mx + ax * al + nx * pe, my + ay * al + ny * pe)
    tip = q(-HALF, 0.0)                                # Dreieckspitze = Mitte des Balkens
    out = [polyline([A, q(HALF, 0.0)], LW, col),       # Anoden-Zuleitung
           polyline([tip, K], LW, col),                # Kathoden-Zuleitung
           poly([q(HALF, HW), q(HALF, -HW), tip], 0.3, col, semi_fill()),   # Dreieck
           line(q(-HALF, HW), q(-HALF, -HW), BAR_W, col)]                   # Kathodenbalken
    # Gate: Austritt dicht neben der Achse, dann 45 Grad nach aussen/kathodenwaerts,
    # dann gerade zum Pin. Die Diagonale reicht idealerweise genau bis auf die
    # Achshoehe des Gate-Pins — dann genügt EIN gerades Stück nach außen. Liegt der
    # Pin dafür zu nah oder gar auf der Anodenseite, wird die Diagonale begrenzt und
    # der Rest orthogonal geführt (nie schiefe Reststücke).
    ga = (G[0] - mx) * ax + (G[1] - my) * ay           # Lage des Gate-Pins: entlang Achse
    gp = (G[0] - mx) * nx + (G[1] - my) * ny           #                     und senkrecht
    d = min(DIAG_MAX, max(DIAG_MIN, -HALF - ga))       # axialer (= senkrechter) Anteil
    pts = [q(-HALF, GATE_OFF), q(-HALF - d, GATE_OFF + d)]
    if abs(ga - (-HALF - d)) > 1e-6:                   # Pin nicht auf Diagonalen-Höhe
        pts.append(q(ga, GATE_OFF + d))
    if gp > GATE_OFF + d + 1e-6:
        pts.append(G)
    out.append(polyline(pts, LW, col))
    lp = q(HALF + 0.9, HW + 0.4)                       # Refdes neben dem Dreieck
    out.append(label(lp[0], lp[1], c["refdes"], _sz("refdes_size"), STYLE["refdes"], "start"))
    return out


def bjt_symbol(c, sub):
    """Einfaches BJT-Symbol aus Base/Emitter/Collector. Basis-Balken parallel zur
    C-E-Achse, C/E über Diagonalen mit FESTER Neigung (45 Grad). sub 'npn'|'pnp'
    (Emitter-Pfeil: NPN weg von der Basis, PNP zur Basis)."""
    f, _ = _tr_frame(c)
    if not f:
        return ic_symbol(c)
    col = STYLE["symbol"]
    q = f.q                                            # Rahmen: Achse E->C, quer zur Basis
    Co, E = f.A1, f.A2

    LW = STYLE["line_w"]                               # Strichstärke aller Zuleitungen
    # --- Masse des Symbols, ABSOLUT in kanonischen Rastereinheiten -----------------
    # Bewusst feste Zahlen (keine Formel, kein Bezug auf andere Symbole): so steht das
    # Aussehen hier an EINER Stelle und lässt sich direkt nachmessen. Das Symbol ist
    # damit immer gleich groß; Längenunterschiede beim Pin-Abstand nehmen allein die
    # Zuleitungen auf (wie in der Symbolbibliothek: nicht dehnen).
    # Bezug ist das Norm-Symbol (IEC/IEEE-NPN).
    BAR_W = 0.6          # Strichstärke Basis-Balken (dicker als alles andere)
    BAR_HALF = 2.5       # halbe Balkenlänge -> Balken 5.0 lang
    GAP = BJT_BAR_GAP    # Balkenabstand von der C-E-Achse; zugleich axialer Versatz
                         #   der Diagonalen -> Neigung fest 45 Grad, Länge 3.11.
                         #   Basis-Zuleitung damit 2.8 (Basis-Pin 5.0 von der Achse).
    JOINT = 0.64         # Fußpunkte der Diagonalen am Balken (von der Balkenmitte);
                         #   die beiden Diagonalen laufen dadurch enger am Balken
                         #   zusammen (vorher 0.8), der Winkel bleibt 45 Grad.
    ARROW_LEN = 1.40     # Länge des Emitter-Dreiecks LÄNGS der Diagonalen
    ARROW_HW = 0.70      # halbe Breite QUER dazu -> Dreieck 1.40 x 1.40.
                         #   Eigenes Polygon statt _arrow(): dessen Dreieck ist mit
                         #   1.1*sz BREITER als lang und trägt zusätzlich 0.3 Kontur,
                         #   die es um 0.15 je Seite aufbläht — die Zahl im Code wäre
                         #   dann nicht das Mass im Bild, und genau daran ist die
                         #   Feinabstimmung mehrfach gescheitert.
    # Lage der Dreiecks-MITTE auf der Diagonalen (0 = Balken, 1 = Knick an der Achse).
    # NPN und PNP brauchen verschiedene Werte, weil das Dreieck nicht symmetrisch ist:
    # beim NPN zeigt die SPITZE nach außen und darf dem Knick nahe kommen, beim PNP
    # liegt dort das BREITE Ende — steht es gleich weit außen, schneidet es die
    # Emitter-Zuleitung. Beide Werte halten die hinteren Ecken vom Basis-Balken frei.
    ARROW_AT = 0.75 if sub != "pnp" else 0.50
    bar_w, bar_half, gap = BAR_W, BAR_HALF, GAP
    joint = JOINT
    out = []
    out.append(line(q(bar_half, gap), q(-bar_half, gap), bar_w, col))   # Basis-Balken (BUTT)
    blead = f.ctl_lead(-bar_half, bar_half, gap)       # Basis-Zuleitung (Ende deckt der Balken)
    out.append(polyline(blead, LW, col) if len(blead) == 3 else line(*blead, LW, col))
    cj, ej = q(joint, gap), q(-joint, gap)                     # Anschlusspunkte am Balken
    # Die Diagonalen laufen mit FESTER Neigung (45 Grad: axialer Versatz == gap) auf
    # die C-E-Achse; von dort führt eine gerade Zuleitung zum Pin. Früher gingen sie
    # direkt zum Pin — ihr Winkel hing damit am Pin-Abstand, das Symbol wurde bei
    # anderem Abstand verzerrt. Gleiches Prinzip wie in symbol_lib: nicht dehnen,
    # sondern die Zuleitung die Differenz aufnehmen lassen.
    ac, ae = f.local(Co)[0], f.local(E)[0]                     # axiale Lage der Pins
    dc = min(gap, max(0.0, abs(ac) - joint))                   # bei engem Pin nicht darüber hinaus
    de = min(gap, max(0.0, abs(ae) - joint))
    ck, ek = q(joint + dc, 0.0), q(-joint - de, 0.0)           # Fußpunkte auf der C-E-Achse
    # Diagonale + Zuleitung als EIN Linienzug: der Knick an der Achse wird dadurch
    # eine saubere spitze Ecke (siehe polyline) statt zweier gekappter Enden.
    out.append(polyline([cj, ck, Co], LW, col))                # Kollektor
    out.append(polyline([ej, ek, E], LW, col))                 # Emitter
    out += f.bus(f.a1s, Co) + f.bus(f.a2s, E)                  # mehrere C-/E-Pins
    ux, uy = _uvec(ek[0] - ej[0], ek[1] - ej[1])               # Richtung Balken -> Achse
    dl = math.hypot(ek[0] - ej[0], ek[1] - ej[1])              # Länge der Emitter-Diagonalen
    # Dreieck frei auf der Diagonalen: seine MITTE liegt bei ARROW_AT der Länge, es
    # berührt also weder den Basis-Balken noch den Knick zum Emitter-Pin.
    s0 = max(0.0, dl * ARROW_AT - ARROW_LEN / 2)
    base_pt = (ej[0] + ux * s0, ej[1] + uy * s0)
    tip_pt = (ej[0] + ux * (s0 + ARROW_LEN), ej[1] + uy * (s0 + ARROW_LEN))
    tip, back = (tip_pt, base_pt) if sub != "pnp" else (base_pt, tip_pt)
    nx, ny = -uy, ux                                           # quer zur Diagonalen
    out.append(poly([tip, (back[0] + nx * ARROW_HW, back[1] + ny * ARROW_HW),
                     (back[0] - nx * ARROW_HW, back[1] - ny * ARROW_HW)],
                    0, col, col))                              # ohne Kontur: Mass = Mass
    out.append(f.label(c, f.local(blead[-1])[0], gap, joint + gap))
    return out


DIRV = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0), "?": (0, 1)}


def signal_ref(s):
    """Signal-'Preisschild' (Netz-Ref) / GND-Dreieck / VDD-Rail. pos_grid = Anschluss
    (auf dem Draht); orient zeigt VOM Anschluss WEG (zum Symbolkörper/zur Spitze)."""
    x, y = s["pos_grid"]
    ux, uy = DIRV.get(s.get("orient"), (0, 1))     # weg vom Anschluss
    vx, vy = -uy, ux                                # senkrecht
    horiz = abs(ux) > 0.5
    col = s.get("color") or {"gnd": STYLE["gnd"], "power": STYLE["power"]}.get(
        s["kind"], STYLE["refdes"])
    ps = STYLE["port_size"] * _ks()
    # Beschriftung wie im CAD: ein Block-Port zeigt seinen Portnamen, auch wenn das Netz
    # dahinter anders heißt (Pulsonix: <Block Port Name>); sonst der Netzname.
    text = s.get("port") or s["name"]

    def hlabel(nx, ny):                                            # immer horizontal (GND/VDD)
        return label(nx, ny + 0.7, text, ps, col,
                     "middle" if not horiz else ("start" if ux > 0 else "end"))

    if s["kind"] == "gnd":                                         # Rail-Balken quer + Stiel (Erdungsstrich)
        endp = (x + ux * 2.0, y + uy * 2.0)
        out = [line((x, y), endp, None, col),                      # Stiel wie eine Leitung (line_w)
               line((endp[0] + vx * 1.3, endp[1] + vy * 1.3),
                    (endp[0] - vx * 1.3, endp[1] - vy * 1.3), 0.5, col)]
        out.append(hlabel(x + ux * 3.4, y + uy * 3.4))
        return out
    if s["kind"] == "power":                                      # kurzer Stub + gefülltes Dreieck (VDD-Pfeil), Spitze weg
        endp = (x + ux * 1.0, y + uy * 1.0)                        # Ende des Stubs = Basis des Dreiecks
        apex = (endp[0] + ux * 1.5, endp[1] + uy * 1.5)            # Dreieck-Spitze (kleiner als früher)
        out = [line((x, y), endp, None, col),                      # Stub wie eine Leitung (line_w), nur rot
               poly([(endp[0] + vx * 1.3, endp[1] + vy * 1.3),     # Basis: exakt so breit wie GND-Querbalken (stroke=0,
                     (endp[0] - vx * 1.3, endp[1] - vy * 1.3), apex], 0, col, col)]  # damit Miter an Ecken nicht überragt)
        out.append(hlabel(apex[0] + ux * 1.0, apex[1] + uy * 1.0))
        return out
    # Signal-Referenz (BLOCKPORT): Fünfeck-Preisschild. Spitze am Anschluss (x,y),
    # Körper+Name weg. NUR hier: Name vertikal, wenn der Port senkrecht steht.
    h, bl, pt = 0.9, 4.0, 1.4                                      # schmaler: halbe Höhe + Körperlänge kleiner (Fähnchen überlappen sonst)
    ft1 = (x + ux * pt + vx * h, y + uy * pt + vy * h)             # Front (nahe Spitze)
    ft2 = (x + ux * pt - vx * h, y + uy * pt - vy * h)
    bk1 = (x + ux * (pt + bl) + vx * h, y + uy * (pt + bl) + vy * h)   # Rücken (Name)
    bk2 = (x + ux * (pt + bl) - vx * h, y + uy * (pt + bl) - vy * h)
    out = [poly([(x, y), ft1, bk1, bk2, ft2], 0.4, col, "none")]
    nx, ny = x + ux * (pt + bl + 0.8), y + uy * (pt + bl + 0.8)
    if horiz:
        out.append(label(nx, y + 0.7, text, ps, col, "start" if ux > 0 else "end"))
    else:
        out.append(vlabel(x, ny, text, ps, col, "start" if uy < 0 else "end"))
    return out


def ex_circles_grid(l1):
    """Ex-Kreise in Rastereinheiten. EDIF-Pfad liefert sie schon fertig
    (ex_circles_grid); PDF-Pfad rechnet aus ex_circles_pt via Raster um."""
    pre = l1.get("ex_circles_grid")
    if pre:
        return [(c[0], c[1], c[2]) for c in pre]
    r = l1.get("raster") or {}
    p = r.get("pitch_pt")
    if not p:
        return []
    ox, oy = r["origin_pt"]
    return [((c["cx"] - ox) / p, (c["cy"] - oy) / p, c["r"] / p)
            for c in l1.get("ex_circles_pt", [])]


def visible_junctions(l1):
    """Verbindungspunkte, an denen wirklich ein Knoten (≥3 Anschlüsse) liegt.
    Reine 2-Wege-Durchverbindungen (gerade Leitung, L-Ecke, Pin am Leitungsende)
    bekommen KEINEN Punkt. Grad = Zahl der Leitungs-Richtungen + Pins am Punkt."""
    js = l1["junctions_grid"]
    if not STYLE.get("hide_2way_junctions", True):
        return js
    wires = l1["wires_grid"] + l1.get("off_grid_wires_grid", [])
    # Bauteil-Pin-Beine: Richtung vom Pin zum Körper. Ein Pin, der auf einem Knoten
    # liegt, IST ein Leiter und muss mitgezählt werden (sonst fehlt der Punkt z.B.
    # zwischen R109/R111 oder an R35/C42, wo der Pin direkt auf dem Knoten sitzt).
    pin_legs = {}
    for c in l1["components"]:
        pins = c["pins"]
        if not pins:                                   # pinlos (BBox-only/Platzhalter)
            continue
        cx = sum(p["grid"][0] for p in pins) / len(pins)
        cy = sum(p["grid"][1] for p in pins) / len(pins)
        for p in pins:
            px, py = p["grid"]; dx, dy = cx - px, cy - py
            if dx or dy:
                L = max(abs(dx), abs(dy))
                pin_legs.setdefault((px, py), set()).add((round(dx / L), round(dy / L)))
    cand = {tuple(j) for j in js} | set(pin_legs)
    out = []
    for jx, jy in cand:
        # Grad = distinkte Leiter-Richtungen (Leitungs-Arme + Bauteil-Pin-Beine).
        # >=3 -> Knoten-Punkt. Gerade Durchführung/L-Ecke/Pin am Leitungsende = 2.
        dirs = set(pin_legs.get((jx, jy), ()))
        for (ax, ay), (bx, by) in wires:
            if ax == bx == jx:                         # vertikales Segment durch/an (jx,jy)
                lo, hi = sorted((ay, by))
                if lo <= jy <= hi:
                    if jy > lo:
                        dirs.add((0, -1))
                    if jy < hi:
                        dirs.add((0, 1))
            elif ay == by == jy:                       # horizontales Segment
                lo, hi = sorted((ax, bx))
                if lo <= jx <= hi:
                    if jx > lo:
                        dirs.add((-1, 0))
                    if jx < hi:
                        dirs.add((1, 0))
        if len(dirs) >= 3:
            out.append([jx, jy])
    return out


def bounds(l1):
    xs, ys = [], []
    for c in l1["components"]:
        xs += [c["bbox_grid"][0], c["bbox_grid"][2]]
        ys += [c["bbox_grid"][1], c["bbox_grid"][3]]
    for seg in l1["wires_grid"] + l1.get("off_grid_wires_grid", []):
        for x, y in seg:
            xs.append(x); ys.append(y)
    for b in l1["buses"]:
        xs += [b["seg_grid"][0], b["seg_grid"][2]]; ys += [b["seg_grid"][1], b["seg_grid"][3]]
    for cx, cy, rr in ex_circles_grid(l1):         # Ex-Kreise ragen über die Bauteil-BBox
        xs += [cx - rr, cx + rr]; ys += [cy - rr, cy + rr]
    for nl in l1.get("net_labels", []):            # freistehende Beschriftungen (Block-Sicht)
        xs.append(nl["pos_grid"][0]); ys.append(nl["pos_grid"][1])
    for g in l1.get("groups_grid", []):            # gestrichelte Gruppenrahmen ragen über die Bauteile hinaus
        if STYLE.get("hide_untitled_groups", True) and not (len(g) > 4 and g[4]):
            continue                               # ausgeblendet (s. Zeichnen) -> kein Platz
        xs += [g[0], g[2]]; ys += [g[1], g[3]]
    if not xs or not ys:                           # leeres Blatt (z.B. reine Doku-Seite)
        return 0.0, 0.0, EMPTY_SHEET_GRID, EMPTY_SHEET_GRID
    return min(xs), min(ys), max(xs), max(ys)


def svg_id(refdes):
    """SVG-ID der Bauteilgruppe: „c-“ + RefDes, nur [A-Za-z0-9_-] (XML-/CSS-tauglich).
    Die App färbt darüber einzelne Bauteile per <style> (#c-R78{color:…})."""
    return "c-" + re.sub(r"[^A-Za-z0-9_-]", "_", str(refdes))


def component_group(c, frag):
    """Bauteil-Elemente in EINE Gruppe <g id="c-R78" color="#111">. Die Symbolfarbe steht
    als currentColor darin: ohne Stylesheet sieht alles aus wie bisher, die App kann aber
    je Bauteil umfärben (Prüfabdeckung, Befunde), ohne neu zu rendern. Der IC-Körper
    trägt die Klasse „icbody“, der IC-Text „ictext“ (setzt ic_symbol selbst).
    Unbestückte Bauteile (dnp) zeichnet die Gruppe blass (STYLE dnp_opacity)."""
    sym = STYLE["symbol"]
    body = "\n".join(frag)
    for col in {sym, "#111"}:
        body = body.replace(f'"{col}"', '"currentColor"')
    dnp = f' opacity="{STYLE["dnp_opacity"]}" class="dnp"' if c.get("dnp") else ""
    return f'<g id="{svg_id(c["refdes"])}" color="{sym}"{dnp}>\n{body}\n</g>'


def _label_value(c):
    return c.get("mpn_override") or c.get("value_rkm") or c.get("value_display")


def cad_label_lines(c):
    """Beschriftung an der Stelle, an der das CAD sie zeigt (L1 `labels`, heute aus
    KiCad): [(x, y_grundlinie, text, größe, farbe, anker, senkrecht)]. None, wenn das
    CAD keine Lage liefert — dann setzt das Symbol selbst die Beschriftung. Ein im CAD
    verborgenes Feld bleibt verborgen."""
    labs = c.get("labels")
    if not isinstance(labs, dict) or not any(labs.values()):
        return None
    out = []
    for key, text, col in (("refdes", c.get("refdes"), STYLE["refdes"]),
                           ("value", _label_value(c), STYLE["value"])):
        t = labs.get(key)
        if not t or not text:
            continue
        sz = t.get("size") or STYLE[key + "_size"]
        off = {"top": CAP_HEIGHT * sz, "middle": CAP_HEIGHT * sz / 2}.get(t.get("valign"), 0.0)
        x, y = t["pos"]
        if t.get("vertical"):
            out.append((x + off, y, text, sz, col, t.get("anchor") or "middle", True))
        else:
            out.append((x, y + off, text, sz, col, t.get("anchor") or "middle", False))
    return out


_LABEL_TEXT = re.compile(r'<text [^>]*fill="(?:%s|%s)"[^>]*>[^<]*</text>'
                         % (re.escape(STYLE["refdes"]), re.escape(STYLE["value"])))


def component_svg(c, connected, obstacles=None, jumpers=None):
    """SVG-Elemente eines Bauteils — Symbol nach Art/Untertyp, plus Beschriftung.
    Liefert das CAD die Lage der Beschriftung (cad_label_lines), ersetzt sie die vom
    Symbol gesetzte. `jumpers`: Ergebnis von jumper_mates() für das Blatt."""
    out = _component_svg(c, connected, obstacles, jumpers)
    cad = cad_label_lines(c)
    if cad is None:
        return out
    out = [_LABEL_TEXT.sub("", e) if isinstance(e, str) else e for e in out]
    for x, y, t, sz, col, anc, vert in cad:
        out.append((vlabel if vert else label)(x, y, t, sz, col, anc))
    return out


def _component_svg(c, connected, obstacles=None, jumpers=None):
    sub = c.get("device_subtype")
    placed = symbol_lib.place(c, connected, scale=_ks())
    if placed:                                         # Symbolbibliothek (2-Pole, jeder Pinabstand)
        return [placed] + two_pin_labels(c)
    if is_net_tie(c):                                  # vor allem anderen: nie als Kasten
        return net_tie_symbol(c)
    if is_jumper(c) and len(c["pins"]) == 2:           # Steckbrücke als ein Bauteil
        return jumper_symbol(c)
    if is_solder_jumper(c) and len(c["pins"]) == 3:    # dreipolige Lötbrücke
        return solder_jumper3_symbol(c)
    if jumpers and c["refdes"] in jumpers:             # Steckbrücke aus zwei Gattern
        return jumper_symbol(c, *jumpers[c["refdes"]])
    if is_connector_pin(c):                            # Stecker-Pin: Halbkreis statt Kasten
        return connector_pin_symbol(c)
    if is_transformer(c):                              # vor IC: Trafo nie als Kasten
        return transformer_symbol(c)
    if is_dual_diode(c):                               # Doppeldiode (auch als IC eingestuft)
        return dual_diode_symbol(c)
    if is_esd_array(c):                                # TVS-/Lenkdioden-Array mit Innenschaltung
        return esd_array_symbol(c)
    if c["kind"] == "IC":
        return ic_symbol(c, obstacles)
    if is_cmc(c):
        return cmc_symbol(c)
    if sub in ("nmos", "pmos"):
        return fet_symbol(c, sub)
    if sub in ("npn", "pnp"):
        return bjt_symbol(c, sub)
    if is_thyristor(c):
        return thyristor_symbol(c)
    if len(c["pins"]) == 2 and c["kind"] in ("R", "C", "L", "FUSE", "SEMI", "OSC"):
        return two_pin_symbol(c)                       # nur echte 2-Pin-Bauteile
    return ic_symbol(c, obstacles)                     # LDO/Regler/Mehrpolig/Block -> Kasten


def title_obstacles(l1):
    """Belegte Flächen eines Blatts (Rechtecke, Raster) für die Lage der IC-Titel:
    Leitungen, Busse, Bauteile samt 2-Pol-Beschriftung, Fähnchen, Netznamen, Testpunkte."""
    obs = []
    for seg in l1["wires_grid"] + l1.get("off_grid_wires_grid", []):
        for (ax, ay), (bx, by) in zip(seg, seg[1:]):
            obs.append([min(ax, bx) - 0.3, min(ay, by) - 0.3, max(ax, bx) + 0.3, max(ay, by) + 0.3])
    for b in l1["buses"]:
        g = b["seg_grid"]
        obs.append([min(g[0], g[2]) - 0.4, min(g[1], g[3]) - 0.4, max(g[0], g[2]) + 0.4, max(g[1], g[3]) + 0.4])
    for c in l1["components"]:
        obs.append(list(c["bbox_grid"]))
        lb = two_pin_label_box(c)
        if lb:
            obs.append(lb)
    for sr in l1.get("signal_refs", []) + l1.get("net_flags", []):
        x, y = sr["pos_grid"]
        obs.append([x - 3, y - 3, x + 3, y + 3])
    for nl in l1.get("net_labels", []):
        x, y = nl["pos_grid"]
        w = len(nl["name"]) * TEXT_W * 2.0
        obs.append([x - w, y - 1.5, x + w, y + 1.5])
    for tp in l1.get("test_points", []):
        x, y = tp["pos_grid"]
        obs.append([x - 5, y - 1.5, x + 1.5, y + 1.5])
    return obs


NET_LABEL_SIZE = 2.0            # Schriftgröße reiner Netznamen am Draht (im Symbolmaßstab)


def render(l1, out):
    SYMBOL["scale"] = l1.get("symbol_scale") or 1.0
    x0, y0, x1, y1 = bounds(l1)
    m = 12
    top_extra = 3.0 + 2.6 * len(l1.get("class_legend") or [])   # Platz für die Domänen-Legende (optional)
    W, H = (x1 - x0) + 2 * m, (y1 - y0) + 2 * m + top_extra
    vy = y0 - m - top_extra
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" '
         f'viewBox="{n(x0-m)} {n(vy)} {n(W)} {n(H)}" '
         f'width="{W*S:.0f}" height="{H*S:.0f}">',
         f'<rect x="{n(x0-m)}" y="{n(vy)}" width="{n(W)}" height="{n(H)}" fill="white"/>']
    for g in l1.get("groups_grid", []):            # Gruppenrahmen (gestrichelt) + optionaler Titel
        # Ohne Titel (die Box trägt nur eine lange Erklärung, z.B. Strap-Pins am PHY) sagt
        # der leere Rahmen nichts -> ausblenden.
        if STYLE.get("hide_untitled_groups", True) and not (len(g) > 4 and g[4]):
            continue
        s.append(f'<rect x="{n(g[0])}" y="{n(g[1])}" width="{g[2]-g[0]:.1f}" height="{g[3]-g[1]:.1f}" '
                 f'fill="none" stroke="#9aa0a6" stroke-width="0.4" stroke-dasharray="1.6 1.2"/>')
        if len(g) > 4 and g[4]:                    # Gruppen-Titel oben-links am Rahmen
            s.append(label(g[0] + 0.8, g[1] - 0.8, g[4], 2.2, "#6b6f76"))
    for rail in l1.get("power_rails", []):         # Versorgungs-Rückgrat: dicke, klassenfarbige Bus-Linien (unter den Signal-Wires)
        col = rail.get("color") or "#9aa0a6"
        for seg in rail["segs"]:
            s.append(line(seg[0], seg[1], 1.3, col, cap="round"))
        segs = rail["segs"]
        if segs:                                   # Rail-Name am Anfang der Linie
            mid = segs[len(segs) // 2]
            mx, my = (mid[0][0] + mid[1][0]) / 2, (mid[0][1] + mid[1][1]) / 2
            s.append(label(mx, my - 0.9, rail["name"], 2.0, col, "middle"))
    for seg in l1.get("off_grid_wires_grid", []):  # nicht rastertreu -> grau
        s.append(line(seg[0], seg[1], None, STYLE["wire_off_grid"], cap="round"))
    wcol = l1.get("wire_class_colors") or {}           # Netz -> Klassenfarbe (Netzklassen)
    wnets = l1.get("wires_net_grid")                    # Netzname je Wire (parallel zu wires_grid)
    for i, seg in enumerate(l1["wires_grid"]):
        col = None
        if wcol and wnets and i < len(wnets) and wnets[i]:
            col = wcol.get(wnets[i].upper())
        if col:                                        # klassifiziertes Netz: kräftig + farbig
            s.append(line(seg[0], seg[1], STYLE["wire_class_w"], col, cap="round"))
        else:
            s.append(line(seg[0], seg[1], cap="round"))
    for b in l1["buses"]:
        g = b["seg_grid"]
        s.append(line((g[0], g[1]), (g[2], g[3]), STYLE["bus_w"], "#111", cap="round"))
        if b["name"] and b.get("label_grid"):               # ein Label je Bus, nicht je Segment
            lx, ly = b["label_grid"]
            s.append(label(lx, ly, b["name"], 2.6 * _ks(), "#111", "start"))
    jcol = STYLE["symbol"]
    for j in visible_junctions(l1):
        s.append(f'<circle cx="{n(j[0])}" cy="{n(j[1])}" r="0.6" fill="{jcol}"/>')
    connected = set()                              # belegte Punkte: an ihnen entfällt das Pin-Kreuz
    for seg in l1["wires_grid"]:
        connected.add(tuple(seg[0])); connected.add(tuple(seg[1]))
    for b in l1["buses"]:
        g = b["seg_grid"]; connected.add((g[0], g[1])); connected.add((g[2], g[3]))
    if not STYLE.get("draw_zero_wire_pin_cross", False):   # Null-Leitungs-Verbindungen (Symbol direkt am Pin) gelten als belegt
        for z in l1.get("zero_wire_pin_connections", []):
            connected.add(tuple(z["pos_grid"]))
    obstacles = title_obstacles(l1)                # freie Ecke für RefDes/Wert der ICs
    jumpers = jumper_mates(l1)
    for c in l1["components"]:
        s.append(component_group(c, component_svg(c, connected, obstacles, jumpers)))

    for nl in l1.get("net_labels", []):            # reiner Netzname am Draht (kein Symbol)
        lx, ly = nl["pos_grid"]
        above = nl.get("side") == "above"          # Text über der Leitung statt mittig darauf
        anchor = nl.get("anchor", "middle")
        if nl.get("orient") == "v":                # vertikal am senkrechten Pin-Draht
            if above:
                lx -= NET_LABEL_GAP                # gedreht: „über“ = links der Leitung
            s.append(f'<text x="{lx:.2f}" y="{ly:.2f}" font-size="{n(NET_LABEL_SIZE * _ks())}" fill="#566573" '
                     f'font-family="Arial" text-anchor="{anchor}" '
                     f'transform="rotate(-90 {lx:.2f} {ly:.2f})">{nl["name"]}</text>')
        else:
            s.append(label(lx, ly - NET_LABEL_GAP if above else ly + 0.7, nl["name"], NET_LABEL_SIZE * _ks(),
                           "#566573", anchor))
    for sr in l1.get("signal_refs", []):
        s += signal_ref(sr)
    for tp in l1.get("test_points", []):           # Testpunkt: Kreis + gefüllter Innenkreis
        tx, ty = tp["pos_grid"]
        rad = 1.05                                 # Leitung endet in der Mitte -> kleinerer Kreis = längerer sichtbarer Anschluss
        s.append(f'<circle cx="{n(tx)}" cy="{n(ty)}" r="{rad}" fill="white" '
                 f'stroke="{STYLE["symbol"]}" stroke-width="0.4"/>')
        s.append(f'<circle cx="{n(tx)}" cy="{n(ty)}" r="0.42" fill="{STYLE["symbol"]}"/>')
        s.append(label(tx - rad - 0.6, ty + 0.7, tp["refdes"], 2.2 * _ks(), STYLE["refdes"], "end"))
    # Ex-Kennzeichnung (Kreise, Interface-Rahmen) zeichnet der Renderer NICHT mehr: sie
    # ist ein Overlay der App (app/overlays.py, Geometrie in ex_marks.py) und folgt live
    # der Ex-BOM — ein Mechanismus statt zwei.
    legend = l1.get("class_legend")                # Farb-Legende, falls gesetzt (das ExBD setzt sie
                                                   # nicht mehr — Domänen stehen im Navigator)
    if legend:
        bx0, by0, _bx1, _by1 = bounds(l1)          # frisch: x0/y0 oben wurden zwischenzeitlich überschrieben
        lx, ly = bx0 - m + 1.0, by0 - m - top_extra + 2.5
        s.append(label(lx, ly, "Netzklassen (U im Fehlerfall):", 2.2, "#333", "start"))
        for k, item in enumerate(legend):
            yy = ly + 2.6 * (k + 1)
            s.append(line((lx, yy - 0.6), (lx + 4.0, yy - 0.6), 0.9, item["color"], cap="round"))
            s.append(label(lx + 5.0, yy, item["label"], 2.0, "#333", "start"))
    s.append("</svg>")
    text = "\n".join(s)
    try:                                               # kaputtes SVG zeigt QtSvg nur leer an ->
        ElementTree.fromstring(text)                   # hier laut scheitern statt still
    except ElementTree.ParseError as e:
        raise ValueError(f"render_l1: ungültiges SVG für {out}: {e}") from e
    open(out, "w", encoding="utf-8").write(text)
    print(f"gerendert: {len(l1['components'])} Bauteile, {len(l1['wires_grid'])} Leitungen "
          f"(+{len(l1.get('off_grid_wires_grid', []))} off-grid), {len(l1['buses'])} Busse "
          f"-> {out}")


if __name__ == "__main__":
    l1 = json.load(open(sys.argv[1], encoding="utf-8"))
    render(l1, sys.argv[2])
