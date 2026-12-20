"""
assembly_icons.py - Die Symbole der Werkzeugleiste des Bestückungsplans.

Gezeichnet mit QPainter statt aus Bilddateien: scharf in jeder Skalierung und in der
Textfarbe der Palette, also in hellem wie dunklem Design lesbar. Zeichenfeld 24 x 24.
"""
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

SIZE = 24
RESOLUTION = 4                                   # Pixel je Zeichenfeld-Einheit
ACCENT = QColor(40, 130, 255)                    # Glow
CROSS = QColor(220, 30, 30)                      # Fadenkreuz
MASK = QColor(36, 132, 70)                       # Lötstopplack
COPPER = QColor(218, 170, 60)                    # Pads


def _head(p, tip, direction, size=4.2):
    """Pfeilspitze an `tip`, zeigt in `direction` (Einheitsvektor)."""
    d = QPointF(*direction)
    n = QPointF(-d.y(), d.x())
    base = QPointF(*tip) - d * size
    p.save()
    p.setBrush(p.pen().color())
    p.setPen(Qt.NoPen)
    p.drawPolygon(QPolygonF([QPointF(*tip), base + n * size * 0.7, base - n * size * 0.7]))
    p.restore()


def _search(p):
    p.drawEllipse(QRectF(4, 4, 11.5, 11.5))
    p.drawLine(QPointF(14, 14), QPointF(20, 20))


def _rotate(p):
    p.drawArc(QRectF(4.5, 4.5, 15, 15), 90 * 16, 280 * 16)
    _head(p, (16.8, 4.6), (1, 0))
    p.drawRoundedRect(QRectF(9.5, 9.5, 5, 5), 1, 1)


def _flip(p):
    pen = p.pen()
    dashed = QPen(pen)
    dashed.setStyle(Qt.DashLine)
    dashed.setWidthF(1.2)
    p.setPen(dashed)
    p.drawLine(QPointF(12, 2.5), QPointF(12, 21.5))
    p.setPen(pen)
    p.setBrush(pen.color())
    p.drawPolygon(QPolygonF([QPointF(3, 6), QPointF(8.5, 12), QPointF(3, 18)]))
    p.setBrush(Qt.NoBrush)
    p.drawPolygon(QPolygonF([QPointF(21, 6), QPointF(15.5, 12), QPointF(21, 18)]))


def _crosshair(p):
    pen = p.pen()
    pen.setColor(CROSS)
    p.setPen(pen)
    p.drawEllipse(QRectF(6, 6, 12, 12))
    for a, b in (((12, 2), (12, 8)), ((12, 16), (12, 22)), ((2, 12), (8, 12)),
                 ((16, 12), (22, 12))):
        p.drawLine(QPointF(*a), QPointF(*b))


def _glow(p):
    p.setPen(Qt.NoPen)
    soft = QColor(ACCENT)
    soft.setAlpha(55)
    p.setBrush(soft)
    for r in (11, 9, 7):
        p.drawEllipse(QPointF(12, 12), r, r)
    p.setBrush(ACCENT)
    p.drawRoundedRect(QRectF(8, 8.5, 8, 7), 1.5, 1.5)


def _window(p):
    path = QPainterPath(QPointF(10, 6))
    for pt in ((4, 6), (4, 20), (18, 20), (18, 14)):
        path.lineTo(QPointF(*pt))
    p.drawPath(path)
    p.drawLine(QPointF(11, 13), QPointF(19.5, 4.5))
    _head(p, (21, 3), (0.707, -0.707), 5.5)


def _dock(p):
    p.drawRoundedRect(QRectF(3.5, 4, 17, 16), 1.5, 1.5)
    p.drawLine(QPointF(18, 6.5), QPointF(11, 13.5))
    _head(p, (9, 15.5), (-0.707, 0.707), 5.5)


def _silkscreen(p):
    p.drawRect(QRectF(4, 8, 16, 12))
    p.drawEllipse(QPointF(6.5, 4.5), 1.2, 1.2)
    font = p.font()
    font.setPixelSize(9)
    font.setBold(True)
    p.setFont(font)
    p.drawText(QRectF(4, 8, 16, 12), Qt.AlignCenter, "R1")


def _surface(p):
    p.setPen(Qt.NoPen)
    p.setBrush(MASK)
    p.drawRoundedRect(QRectF(2.5, 3.5, 19, 17), 2.5, 2.5)
    pen = QPen(QColor(110, 190, 90), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.drawPolyline(QPolygonF([QPointF(7, 16.5), QPointF(11, 16.5), QPointF(15.5, 8)]))
    p.setPen(Qt.NoPen)
    p.setBrush(COPPER)
    p.drawRect(QRectF(5, 6.5, 5, 4))
    p.drawEllipse(QPointF(16.5, 7.5), 2.6, 2.6)
    p.drawEllipse(QPointF(7, 16.5), 2, 2)


def _pins(p):
    """Pin-Nummern: zwei Pads mit „1“ und „2“."""
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(2.5, 6, 8.5, 12), 1.5, 1.5)
    p.drawRoundedRect(QRectF(13, 6, 8.5, 12), 1.5, 1.5)
    font = p.font()
    font.setPixelSize(9)
    font.setBold(True)
    p.setFont(font)
    p.drawText(QRectF(2.5, 6, 8.5, 12), Qt.AlignCenter, "1")
    p.drawText(QRectF(13, 6, 8.5, 12), Qt.AlignCenter, "2")


def _nets(p):
    """Netznamen: Leiterbahn mit Namen darin."""
    pen = p.pen()
    p.setPen(QPen(COPPER, 8.5, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(4.5, 12), QPointF(19.5, 12))
    p.setPen(pen)
    font = p.font()
    font.setPixelSize(7)
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor(40, 30, 10))
    p.drawText(QRectF(0, 6, 24, 12), Qt.AlignCenter, "SDA")
    p.setPen(pen)


def _export(p):
    """Export: Blatt mit Pfeil nach rechts heraus."""
    path = QPainterPath(QPointF(14, 8))
    for pt in ((14, 3.5), (4, 3.5), (4, 20.5), (14, 20.5), (14, 16)):
        path.lineTo(QPointF(*pt))
    p.drawPath(path)
    for y in (8, 12, 16):
        p.drawLine(QPointF(7, y), QPointF(10, y))
    p.drawLine(QPointF(12, 12), QPointF(19, 12))
    _head(p, (22, 12), (1, 0), 4.5)


_DRAW = {"search": _search, "rotate": _rotate, "flip": _flip, "crosshair": _crosshair,
         "glow": _glow, "window": _window, "dock": _dock, "silkscreen": _silkscreen,
         "surface": _surface, "pins": _pins, "nets": _nets, "export": _export}


def register(name, draw):
    """Symbol eines Plugins anmelden: `draw(painter)` im Zeichenfeld 24 x 24, Stift in der
    Textfarbe (wie die eingebauten)."""
    _DRAW[name] = draw


def icon(name, color) -> QIcon:
    """Symbol `name` in der Strichfarbe `color`."""
    pm = QPixmap(SIZE * RESOLUTION, SIZE * RESOLUTION)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.scale(RESOLUTION, RESOLUTION)
    p.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    _DRAW[name](p)
    p.end()
    return QIcon(pm)
