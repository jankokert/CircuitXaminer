"""
view_icons.py - gezeichnete Icons für die Ansicht-Leiste des Hauptfensters.

Die Icons zeigen, was die Aktion auf dem Bildschirm bewirkt: die Einfärbung als
Ausschnitt einer Bauteil-Ecke mit genau dem Schein, den die Zeichenfläche malt
(Farben aus part_tint, Verlauf wie schematic_view.GlowItem); der untere Bereich als
Checkliste (Findings) bzw. IC (BauteilAgent), je nach Zustand. Gezeichnet in 64 px,
die Leiste skaliert herunter. Die Aktionen selbst gehören dem Hauptfenster
(viewer.py) — Menü und Leiste teilen dieselbe QAction.
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap,
                           QPolygonF)

import math

import part_tint

S = 64                                 # Zeichenraster
INK = QColor("#2b2b2b")                # Linien wie im Schaltplan (schwarz auf weiß)


def _canvas():
    pm = QPixmap(S, S)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    return pm, p


def _pen(p, color=INK, width=4.0, cap=Qt.FlatCap):
    pen = QPen(QColor(color), width)
    pen.setJoinStyle(Qt.MiterJoin)
    pen.setCapStyle(cap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)


def _icon(pm, p):
    p.end()
    return QIcon(pm)


# ------------------------------------------------------- Einfärbung (Glow)
GLOW_FRAMES = 6                        # Stufen der Mini-Animation aus → an


def _glow_corner(line_color, label, label_color, amount):
    """Ausschnitt: obere linke Ecke eines IC-Körpers mit zwei Pins nach links, darum der
    Schein in der Farbe der Einfärbung — gestufte, nach außen wachsende Flächen wie
    GlowItem. `amount` 0…1 = Stärke des Scheins (0 = aus, Körper schwarz); `label`
    unterscheidet die beiden Einfärbungen."""
    pm, p = _canvas()
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffffff"))                       # Blattfläche
    p.drawRect(QRectF(2, 2, S - 4, S - 4))
    p.setClipRect(QRectF(2, 2, S - 4, S - 4))
    body = QRectF(22, 14, 60, 60)                       # ragt aus dem Bild: nur die Ecke
    if amount > 0:
        c = QColor(line_color)
        h, s, v, _ = c.getHsv()
        alpha = round(min(255, part_tint.GLOW_ALPHA * 3) * amount)   # klein: kräftiger
        c.setHsv(h, s, max(v, part_tint.GLOW_VALUE), alpha)
        p.setBrush(c)
        n, spread = part_tint.GLOW_LAYERS, 14.0 * (0.4 + 0.6 * amount)
        for i in range(1, n + 1):
            d = spread * i / n
            p.drawRoundedRect(body.adjusted(-d, -d, d, d), d, d)
    ink = QColor(line_color) if amount >= 0.5 else INK
    _pen(p, ink, 4.0)
    p.setBrush(QColor("#ffffff"))
    p.drawRect(body)
    for y in (26, 42):                                  # zwei Pins nach links
        p.drawLine(QPointF(4, y), QPointF(22, y))
    f = QFont()
    f.setBold(True)
    f.setPixelSize(32)
    p.setFont(f)
    p.setPen(QColor(label_color))
    p.drawText(QRectF(24, 16, 40, 48), Qt.AlignCenter, label)
    return _icon(pm, p)


def _frames(line_color, label, label_color):
    return [_glow_corner(line_color, label, label_color, i / (GLOW_FRAMES - 1))
            for i in range(GLOW_FRAMES)]


def coverage_frames():
    """Prüfabdeckung: „%“ in grün, Schein grün — Bilder von aus bis an."""
    c = part_tint.COVERED[0]
    return _frames(c, "%", c)


def findings_frames():
    """Offene Befunde: rotes „F“, Schein rot — Bilder von aus bis an."""
    c = part_tint.LEVEL_COLORS["FEHLER"][0]
    return _frames(c, "F", c)


# ------------------------------------------------------- unterer Bereich
def _checklist(p):
    """Befundliste: Zeilen mit Haken."""
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#f4f6f8"))
    p.drawRect(QRectF(6, 6, 52, 52))
    for i, y in enumerate((18, 32, 46)):
        _pen(p, "#259248" if i < 2 else "#c62828", 4.5, Qt.RoundCap)
        if i < 2:
            p.drawPolyline(QPolygonF([QPointF(11, y), QPointF(15, y + 4), QPointF(22, y - 4)]))
        else:
            p.drawLine(QPointF(12, y - 4), QPointF(20, y + 4))
            p.drawLine(QPointF(20, y - 4), QPointF(12, y + 4))
        _pen(p, "#6c757d", 4.0, Qt.RoundCap)
        p.drawLine(QPointF(28, y), QPointF(52, y))


def _ic_chip(p):
    """Bauteil: IC-Gehäuse mit Pins und Pin-1-Kerbe."""
    _pen(p, INK, 3.5)
    for x in (18, 28, 38, 48):                          # Pins oben/unten
        p.drawLine(QPointF(x - 2, 6), QPointF(x - 2, 14))
        p.drawLine(QPointF(x - 2, 50), QPointF(x - 2, 58))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#3a3f44"))
    p.drawRect(QRectF(8, 14, 48, 36))
    p.setBrush(QColor("#9aa3ab"))
    p.drawEllipse(QPointF(16, 42), 3.5, 3.5)            # Pin-1-Markierung
    f = QFont()
    f.setBold(True)
    f.setPixelSize(16)
    p.setFont(f)
    p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(8, 14, 48, 30), Qt.AlignCenter, "IC")


def lower_area():
    """Umschalter unterer Bereich, zeigt was als Nächstes kommt: aus (Findings unten)
    = IC (BauteilAgent), an (BauteilAgent unten) = Checkliste (Findings)."""
    off, p = _canvas()
    _ic_chip(p)
    p.end()
    on, p = _canvas()
    _checklist(p)
    p.end()
    icon = QIcon()
    icon.addPixmap(off, QIcon.Normal, QIcon.Off)
    icon.addPixmap(on, QIcon.Normal, QIcon.On)
    return icon


# ------------------------------------------------------- Docks
def _panel(p, accent):
    """Fenster-Rahmen mit farbiger Titelzeile."""
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffffff"))
    p.drawRect(QRectF(5, 7, 54, 50))
    p.setBrush(QColor(accent))
    p.drawRect(QRectF(5, 7, 54, 13))
    _pen(p, "#8a939b", 2.0)
    p.drawRect(QRectF(5, 7, 54, 50))


def properties():
    """Eigenschaften: Tabelle Name | Wert."""
    pm, p = _canvas()
    _panel(p, "#2f6fb0")
    for y in (28, 38, 48):
        _pen(p, "#2f6fb0", 4.0, Qt.RoundCap)
        p.drawLine(QPointF(12, y), QPointF(24, y))
        _pen(p, "#9aa3ab", 4.0, Qt.RoundCap)
        p.drawLine(QPointF(31, y), QPointF(52, y))
    return _icon(pm, p)


def calculation():
    """Rechnung: Formel im Fenster."""
    pm, p = _canvas()
    _panel(p, "#8a5cc2")
    f = QFont()
    f.setItalic(True)
    f.setPixelSize(24)
    p.setFont(f)
    p.setPen(QColor("#5b3a8a"))
    p.drawText(QRectF(5, 20, 54, 36), Qt.AlignCenter, "f(x)")
    return _icon(pm, p)


def factsheet():
    """Factsheet: Fakten im Fenster, geprüfte mit Haken, ungeprüfte als offener Punkt."""
    pm, p = _canvas()
    _panel(p, "#2a8a7a")
    for i, y in enumerate((29, 39, 49)):
        if i < 2:
            _pen(p, "#259248", 4.0, Qt.RoundCap)
            p.drawPolyline(QPolygonF([QPointF(11, y), QPointF(15, y + 3), QPointF(21, y - 3)]))
        else:
            _pen(p, "#d08a00", 3.0)
            p.drawEllipse(QPointF(16, y), 3.5, 3.5)
        _pen(p, "#9aa3ab", 4.0, Qt.RoundCap)
        p.drawLine(QPointF(28, y), QPointF(52, y))
    return _icon(pm, p)


# ------------------------------------------------------- Sonstiges
def _moon(p, color, bg):
    path = QPainterPath()
    path.addEllipse(QPointF(30, 34), 18, 18)
    cut = QPainterPath()
    cut.addEllipse(QPointF(40, 26), 15, 15)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(bg))
    p.drawRect(QRectF(2, 2, S - 4, S - 4))
    p.setBrush(QColor(color))
    p.drawPath(path.subtracted(cut))
    for x, y, r in ((48, 46, 2.5), (51, 34, 1.8)):
        p.drawEllipse(QPointF(x, y), r, r)


def _sun(p):
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#f4f6f8"))
    p.drawRect(QRectF(2, 2, S - 4, S - 4))
    p.setBrush(QColor("#f2a900"))
    p.drawEllipse(QPointF(32, 32), 10, 10)
    _pen(p, "#f2a900", 4.0, Qt.RoundCap)
    for k in range(8):
        a = k * math.pi / 4
        p.drawLine(QPointF(32 + 15 * math.cos(a), 32 + 15 * math.sin(a)),
                   QPointF(32 + 21 * math.cos(a), 32 + 21 * math.sin(a)))


def dark_design():
    """Design-Umschalter, zeigt was als Nächstes kommt: hell (aus) = schwarze Kachel mit
    Mond, dunkel (an) = helle Kachel mit Sonne."""
    off, p = _canvas()
    _moon(p, "#f2c94c", "#1e1e1e")
    p.end()
    on, p = _canvas()
    _sun(p)
    p.end()
    icon = QIcon()
    icon.addPixmap(off, QIcon.Normal, QIcon.Off)
    icon.addPixmap(on, QIcon.Normal, QIcon.On)
    return icon


def rerender():
    """Neu Rendern: Kreispfeil."""
    pm, p = _canvas()
    _pen(p, "#2f6fb0", 6.0)
    p.drawArc(QRectF(12, 12, 40, 40), 90 * 16, 280 * 16)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#2f6fb0"))
    p.drawPolygon(QPolygonF([QPointF(30, 2), QPointF(42, 12), QPointF(30, 22)]))
    return _icon(pm, p)
