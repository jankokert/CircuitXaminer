"""
assembly_board.py - Die Zeichnung des Bestückungsplans mit Zwischenspeicher.

Das SVG einer Platine zu malen dauert (Füllflächen, Tausende Pads) bis zu einigen
Zehntelsekunden - zu lange für jeden Schritt beim Verschieben. `BoardItem` malt deshalb
aus Bildern:

- einem scharfen Bild des sichtbaren Ausschnitts samt Rand im aktuellen Maßstab,
- darunter einem Bild der ganzen Platine in fester Auflösung.

Während verschoben oder gezoomt wird, kommen nur diese Bilder auf den Schirm (der alte
Ausschnitt skaliert, außerhalb davon das Gesamtbild). Neue Bilder entstehen nebenher in
Häppchen: Die Zeichnung ist dafür in Teile zerlegt, nach höchstens `SLICE_MS` ist wieder
die Bedienung an der Reihe. (Ein zweiter Thread hülfe nicht - Qt hält beim Malen aus
Python die Interpretersperre.) Nur das erste Bild entsteht in einem Zug.
"""
import math
import time

from PySide6.QtCore import Qt, QByteArray, QRectF, QTimer
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QGraphicsItem

# Interne Schalter (Define)
SHARPEN_DELAY_MS = 40            # nach einer Änderung des Maßstabs so lange warten
SLICE_MS = 12                    # so lange am Stück zeichnen, dann kommt die Bedienung
CACHE_MARGIN = 0.75              # Rand um den Ausschnitt, als Anteil seiner Kantenlänge
BASE_PIXELS = 4800               # längere Seite des Bilds der ganzen Platine
PART_CHARS = 20000               # Umfang eines Zeichnungsteils (Zeichen SVG)


def split_drawing(head, elements, tail="</svg>"):
    """Eine Zeichnung (`head`, Elemente, `tail`) in SVG-Dokumente handlicher Größe teilen;
    übereinander gemalt ergeben sie die ganze Zeichnung."""
    parts, run, size = [], [], 0
    for element in elements:
        if run and size + len(element) > PART_CHARS:
            parts.append(run)
            run, size = [], 0
        run.append(element)
        size += len(element)
    parts.append(run)
    return ["\n".join([head, *run, tail]) for run in parts]


class _Image:
    """Ein Bild des Szenen-Rechtecks `area` mit `scale` Gerätepixeln je Einheit, das
    Teil für Teil entsteht."""

    def __init__(self, area, scale):
        self.area, self.scale = area, scale
        self.pixmap = None
        self.next = 0                                # nächstes zu malendes Teil

    def covers(self, seen, scale):
        return (abs(self.scale - scale) < 1e-6 * scale
                and self.area.adjusted(-0.5, -0.5, 0.5, 0.5).contains(seen))

    def paint_some(self, parts, board, seconds=None) -> bool:
        """Weitermalen, höchstens `seconds` lang (None: bis zum Ende) -> fertig?"""
        if self.pixmap is None:
            self.pixmap = QPixmap(max(1, math.ceil(self.area.width() * self.scale)),
                                  max(1, math.ceil(self.area.height() * self.scale)))
            self.pixmap.fill(Qt.transparent)
        target = QRectF((board.x() - self.area.x()) * self.scale,
                        (board.y() - self.area.y()) * self.scale,
                        board.width() * self.scale, board.height() * self.scale)
        end = None if seconds is None else time.perf_counter() + seconds
        p = QPainter(self.pixmap)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        while self.next < len(parts):
            parts[self.next].render(p, target)
            self.next += 1
            if end is not None and time.perf_counter() >= end:
                break
        p.end()
        return self.next >= len(parts)

    def draw(self, painter):
        painter.drawPixmap(QRectF(self.area.x(), self.area.y(),
                                  self.pixmap.width() / self.scale,
                                  self.pixmap.height() / self.scale),
                           self.pixmap, QRectF(self.pixmap.rect()))


class BoardItem(QGraphicsItem):
    """Die Platinenzeichnung (`documents`: SVG-Texte aus split_drawing) in `view`."""

    def __init__(self, view, documents):
        super().__init__()
        self._view = view
        self._parts = [QSvgRenderer(QByteArray(d.encode("utf-8"))) for d in documents]
        self._rect = QRectF(self._parts[0].viewBoxF())
        longest = max(self._rect.width(), self._rect.height())
        self._base = None                            # fertiges Bild der ganzen Platine
        self._base_job = _Image(self._rect, BASE_PIXELS / longest)
        self._sharp = None                           # fertiges scharfes Bild
        self._job = None                             # scharfes Bild in Arbeit
        self._timer = QTimer(view)                   # gehört der Ansicht, s. dispose
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._work)

    def dispose(self):
        """Vor dem Entfernen aus der Szene: kein Weitermalen mehr."""
        self._timer.stop()
        self._timer.deleteLater()

    def busy(self):
        """Sind noch Bilder in Arbeit?"""
        return self._job is not None or self._base is None

    def boundingRect(self):
        return self._rect

    def _wanted(self):
        """(sichtbarer Teil der Platine, Maßstab in Gerätepixeln je Einheit)."""
        view = self._view
        seen = view.mapToScene(view.viewport().rect()).boundingRect() & self._rect
        return seen, view.transform().m11() * view.viewport().devicePixelRatioF()

    def _plan(self, seen, scale):
        """Auftrag für den Ausschnitt `seen` samt Rand, auf das Pixelraster gelegt."""
        mx, my = seen.width() * CACHE_MARGIN, seen.height() * CACHE_MARGIN
        area = seen.adjusted(-mx, -my, mx, my) & self._rect
        x, y = math.floor(area.x() * scale) / scale, math.floor(area.y() * scale) / scale
        return _Image(QRectF(x, y, math.ceil((area.right() - x) * scale) / scale,
                             math.ceil((area.bottom() - y) * scale) / scale), scale)

    def _work(self):
        """Ein Häppchen: zuerst am scharfen Bild, sonst am Gesamtbild."""
        if self._job is not None:
            if self._job.paint_some(self._parts, self._rect, SLICE_MS / 1000):
                self._sharp, self._job = self._job, None
                self.update()
        elif self._base is None:
            if self._base_job.paint_some(self._parts, self._rect, SLICE_MS / 1000):
                self._base = self._base_job
                self.update()
        if self.busy():
            self._timer.start(0)

    def paint(self, painter, option, widget=None):
        seen, scale = self._wanted()
        if seen.isEmpty():
            return
        if self._sharp is None:                      # erstes Bild: nur der Ausschnitt, sofort
            first = _Image(self._plan(seen, scale).area & seen.adjusted(-1, -1, 1, 1), scale)
            first.paint_some(self._parts, self._rect)
            self._sharp = first
            self._timer.start(0)                     # Gesamtbild und Rand folgen
        # Nachschub schon holen, bevor der Rand aufgebraucht ist
        rx, ry = seen.width() * CACHE_MARGIN / 3, seen.height() * CACHE_MARGIN / 3
        need = seen.adjusted(-rx, -ry, rx, ry) & self._rect
        if self._sharp.covers(need, scale):
            self._job = None
        elif self._job is None or not self._job.covers(need, scale):
            zoomed = abs(self._sharp.scale - scale) > 1e-6 * scale
            self._job = self._plan(seen, scale)
            self._timer.start(SHARPEN_DELAY_MS if zoomed else 0)
        if self.busy() and not self._timer.isActive():
            self._timer.start(0)
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        self._draw(painter, seen, scale)
        painter.restore()

    def _draw(self, painter, seen, scale):
        """Das Beste zeigen, was schon fertig ist."""
        sharp, base = self._sharp, self._base
        if sharp.covers(seen, scale) or base is None:
            sharp.draw(painter)
        elif sharp.scale < min(scale, base.scale):    # hineingezoomt: Gesamtbild ist feiner
            base.draw(painter)
        else:
            painter.save()                            # die Zeichnung ist durchsichtig:
            outside = QPainterPath()                  # Gesamtbild nur neben dem scharfen
            outside.addRect(self._rect)
            inner = QPainterPath()
            inner.addRect(sharp.area)
            painter.setClipPath(outside.subtracted(inner), Qt.IntersectClip)
            base.draw(painter)
            painter.restore()
            sharp.draw(painter)
