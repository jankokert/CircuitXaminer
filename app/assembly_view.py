"""
assembly_view.py - Die Zeichenfläche des Bestückungsplans: eine Platinenseite mit
Klick-Ebene, Auswahl und Hervorhebung.

`AssemblyView` zeichnet das Layout-Modell mit render_layout - die Seite, wie man die
Platine sieht (unten gespiegelt), in Schritten von 90° gedreht - und legt je Bauteil eine
Klickfläche darüber (`AreaItem`). Mit `set_layers` zeigt sie statt des Bestückungsplans
die Platine (Oberfläche und/oder Bestückungsdruck). `flip` wendet die Platine, `rotate_view` dreht sie;
beides lässt die gerade betrachtete Stelle in der Mitte. Ein gewähltes Bauteil wird in der
Auswahlfarbe gefüllt und umrandet; zuschaltbar ist zusätzlich eine Hervorhebung mit
fester Größe auf dem Bildschirm (`set_highlight`: Fadenkreuz oder Schein), mit der auch
ein kleines Bauteil auf dem ganzen Board zu finden ist. Solange nicht gezoomt oder
verschoben wurde, bleibt die Platine eingepasst.

Darüber liegt eine eigene Ebene mit Markierungen nach Rolle (`set_markings`, Darstellung
in assembly_marks.py: Prüfspitzen am Pad, stecken/ziehen, Speisung, beteiligt), unabhängig
von der Auswahl; `show_markings` wendet auf die richtige Seite und holt sie in den Blick.
Ein Klick nahe einem Pad meldet zusätzlich den Pin (`pin_picked`).

Plugins legen weitere Ebenen in `overlays` ({Name: Objekt mit `visible` und
`paint(view, painter)`}) und können mit `editor` (press/move/release/double/key/cursor/
paint) die Maus übernehmen, z. B. für ein Zeichenwerkzeug.

Die Ansicht kennt nur das Layout (Namen = Bauteilnamen im CAD). Was der Schaltplan
dazu weiß, regelt das Hauptfenster (window_assembly.py) über die Signale.
"""
import math
import os

from PySide6.QtCore import Qt, QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QGraphicsRectItem, QGraphicsScene, QGraphicsView

import assembly_marks
import render_layout
import schematic_theme
import settings
from assembly_board import BoardItem, split_drawing
from schematic_view import (HOVER_BRUSH, HOVER_PEN, MARK_PEN, SEL_BRUSH, SEL_PEN,
                            ZOOM_STEP, zoom_limits)

# Interne Schalter (Define): Beim Zeigen eines Bauteils wird nur gezoomt, wenn es nicht
# im Ausschnitt liegt oder auf dem Bildschirm kleiner als REVEAL_MIN_PX wäre; dann zeigt
# der Ausschnitt mindestens REVEAL_SPAN_MM in der kürzeren Richtung.
SETTINGS_KEY = "assembly_view"   # settings.json: Hervorhebung, Lagen, Drehung je Projekt
REVEAL_MIN_PX = 24
REVEAL_SPAN_MM = 25.0

# Interner Schalter (Define): Wie der Plan verschoben wird.
#   "release" - Ziehen mit der linken Taste verschiebt immer, auch auf einem Bauteil;
#               gewählt (und quergewählt) wird erst beim Loslassen, wenn nicht gezogen wurde.
#   "right"   - die rechte Taste verschiebt, die linke wählt nur; Rechtsklick ohne Ziehen
#               öffnet weiter das Kontextmenü.
PAN_MODES = ("release", "right")
PAN_MODE = "release"

HIGHLIGHTS = ("none", "crosshair", "glow")
HIGHLIGHT_MAX = 12               # mehr gewählte Bauteile: nur Füllung, keine Hervorhebung
MARKER_RADIUS_PX = 18            # Fadenkreuz: kleinster Radius des Zielkreises
MARKER_TICK_PX = 14              # Länge der Striche nach außen
GLOW_SPREAD_PX = 22              # Schein: Breite nach außen auf dem Bildschirm
GLOW_LAYERS = 10                 # Stufen, aus denen der weiche Rand entsteht
GLOW_ALPHA = 26                  # Deckkraft je Stufe (0…255)
GLOW_COLOR = (40, 130, 255)

# Interne Schalter (Define): Pin-Nummern. Schriftgröße = PIN_FONT_SHARE × Pin-Raster des
# Bauteils auf dem Bildschirm, höchstens PIN_FONT_MAX_PX; unter PIN_FONT_MIN_PX wird die
# Nummer weggelassen (zu klein zum Lesen). Einpolige Bauteile: Raster PIN_SINGLE_MM.
PIN_FONT_SHARE = 0.55
PIN_FONT_MAX_PX = 12
PIN_FONT_MIN_PX = 6
PIN_SINGLE_MM = 1.0

# Interne Schalter (Define): Netznamen auf Leiterbahnen (wie in KiCad/Altium): der Name
# steht in der Bahn, längs zu ihr und nie kopfüber. Schriftgröße = NET_FONT_SHARE ×
# Bahnbreite auf dem Bildschirm, höchstens NET_FONT_MAX_PX; schmaler als NET_FONT_MIN_PX
# -> kein Name. Auf langen Stücken wiederholt er sich alle NET_REPEAT_PX (mindestens drei
# Namenslängen); die Stellen hängen am Bahnstück, wandern also beim Verschieben mit.
NET_FONT_SHARE = 0.72
NET_FONT_MAX_PX = 14
NET_FONT_MIN_PX = 7
NET_REPEAT_PX = 260


def net_segments(model, side, proj):
    """[(a, b, Breite, Netz)] der Leiterbahnstücke einer Seite in Szenen-Einheiten."""
    out = []
    for t in ((model.get("surface") or {}).get(side) or {}).get("tracks", []):
        net, pts = t.get("net"), t.get("pts") or []
        if not net:
            continue
        w = (t.get("w") or 0) * proj.k
        for a, b in zip(pts, pts[1:]):
            out.append((QPointF(*proj.point(a)), QPointF(*proj.point(b)), w, net))
    return out


def pin_labels(model, side, proj):
    """[(Szenenpunkt, Pin-Nummer, Raster in Szenen-Einheiten)] der Pads einer Seite; Raster =
    kleinster Abstand zweier Pins desselben Bauteils."""
    out = []
    for c in model.get("components", []):
        if c["side"] != side:
            continue
        pins = [p for p in c.get("pins") or [] if p.get("num") not in (None, "")]
        pts = [p["pos"] for p in pins]
        pitch = min((((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
                     for i, a in enumerate(pts) for b in pts[i + 1:i + 9]), default=PIN_SINGLE_MM)
        pitch = max(pitch, 0.2) * proj.k
        for p in pins:
            out.append((QPointF(*proj.point(p["pos"])), str(p["num"]), pitch))
    return out


class AreaItem(QGraphicsRectItem):
    """Klickfläche eines Bauteils (Rechteck um den Umriss); gezeichnet wird bei
    Auswahl und beim Überfahren der Umriss selbst."""

    def __init__(self, name, area):
        x0, y0, x1, y1 = area["box"]
        super().__init__(QRectF(x0, y0, x1 - x0, y1 - y0))
        self.name = name
        self.selected = self._hover = False
        self._shape = QPainterPath()
        self._shape.setFillRule(Qt.WindingFill)
        for pts, closed in area["shapes"]:
            self._shape.moveTo(QPointF(*pts[0]))
            for p in pts[1:]:
                self._shape.lineTo(QPointF(*p))
            if closed:
                self._shape.closeSubpath()
        self.setZValue(10)
        self.setCursor(Qt.PointingHandCursor)

    def rank(self, pos):
        """Rang als Klickziel an `pos` (kleiner gewinnt): erst, ob der Punkt im Umriss
        liegt (schräg gesetzte Bauteile haben überlappende Rechtecke), dann der Abstand
        zur Mitte, dann die Größe (Bauteil in der Mitte eines größeren)."""
        d = self.rect().center() - pos
        return (not self._shape.contains(pos), round(d.x() ** 2 + d.y() ** 2),
                self.rect().width() * self.rect().height())

    def paint(self, painter, option, widget=None):
        if not (self.selected or self._hover):
            return
        painter.setPen(SEL_PEN if self.selected else HOVER_PEN)
        painter.setBrush(SEL_BRUSH if self.selected else HOVER_BRUSH)
        painter.drawPath(self._shape)

    def set_selected(self, on):
        self.selected = on
        self.update()

    def set_hover(self, on):
        self._hover = on
        self.update()


def saved_rotation(proj_dir):
    """Gemerkte Drehung des Bestückungsplans eines Projekts (settings.json; 0, 90, 180,
    270) — die App stellt sie beim Öffnen ein, Berichtsbilder übernehmen sie."""
    saved = settings.get(SETTINGS_KEY, {}).get("rotation") or {}
    turn = saved.get(os.path.abspath(proj_dir), 0)
    return turn if turn in (0, 90, 180, 270) else 0


class AssemblyView(QGraphicsView):
    """Mausrad zoomt, Ziehen verschiebt (Taste nach PAN_MODE); Klick wählt (Strg:
    mehrere)."""

    selection_changed = Signal(object)              # [Name, …] nach einem Klick
    cross_requested = Signal(str)                   # Shift+Klick -> Name
    context_requested = Signal(str, object)         # Rechtsklick -> (Name, globalPos)
    side_changed = Signal(str)                      # gezeigte Seite "top"/"bottom"
    markings_changed = Signal(int, int)             # Markierungen hier, auf der anderen Seite
    pin_picked = Signal(str, str)                   # Klick nahe einem Pad -> (Name, Pin)

    def __init__(self):
        super().__init__()
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)   # s. SchematicView
        self.side = None
        self.rotation = 0                           # Drehung, von oben gesehen
        self.highlight = "none"
        self.surface = self.silk = False            # Platine statt Bestückungsplan
        self.solder_mask = None                     # Lackfarbe (render_layout.SOLDER_MASKS)
        self._model = None
        self._proj = None                           # Projection der gezeigten Seite
        self._items = {}                            # Name -> AreaItem der Seite
        self._wanted = []                           # gewählte Namen, auch der anderen Seite
        self._selection = []                        # davon hier sichtbar, Hauptauswahl zuerst
        self._board = QRectF()
        self._drawing = None                        # BoardItem der gezeigten Seite
        self._hover = None                          # AreaItem unter der Maus
        self._auto_fit = False                      # Größenänderung passt neu ein
        self.marks = assembly_marks.Markings()      # Markierungen mit Rollen
        self.overlays = {}                          # Ebenen der Plugins: {Name: Ebene}
        self.editor = None                          # Werkzeug eines Plugins (Maus, Tasten)
        self.pin_numbers = False                    # Pin-Nummern der Footprints zeigen
        self._pin_labels = []                       # [(Szenenpunkt, Nummer, Raster)] der Seite
        self.net_names = False                      # Netznamen auf Leiterbahnen zeigen
        self._net_segments = []                     # [(a, b, Breite, Netz)] in der Szene
        self._press = None                          # (Taste, Ansichtspunkt, Bauteil, Modifier)
        self._dragged = False                       # seit dem Drücken weiter als ein Klick
        self._pan_last = None                       # „right“: letzter Punkt beim Verschieben
        self.setMouseTracking(True)
        self._apply_pan_mode()
        self.set_dark(False)

    # ------------------------------------------------------------------ Laden
    def set_dark(self, on):
        """Dunkle Zeichnung ein/aus (wirkt beim nächsten load)."""
        self._dark = bool(on)
        self.setBackgroundBrush(QColor(schematic_theme.background(self._dark)))

    def screen_rotation(self):
        """Drehung auf dem Bildschirm: gewendet läuft sie andersherum, so wie sich die
        gedrehte Platine beim Umklappen um die senkrechte Achse verhält."""
        return (self.rotation if self.side != "bottom" else -self.rotation) % 360

    def load(self, model, side, fit=True):
        """Seite `side` des Modells zeichnen; die Auswahl bleibt. `fit`: ganzes Board
        einpassen, sonst bleiben Maßstab und betrachtete Stelle."""
        spot = None
        if not (fit or self._auto_fit) and self._proj is not None:
            centre = self.mapToScene(self.viewport().rect().center())
            spot = self._proj.layout_point(centre.x(), centre.y()), self.transform().m11()
        self._drop_scene()
        self._items, self._selection, self._hover = {}, [], None
        self._model, changed, self.side = model, side != self.side, side
        turn = self.screen_rotation()
        self._proj = render_layout.Projection(model, side, turn)
        real = "surface" in model                   # ältere Modelle kennen nur den Plan
        surface, silk = real and self.surface, real and self.silk
        head, elements = render_layout.render_elements(
            model, side, turn, background=False, surface=surface, silk=silk,
            solder_mask=self.solder_mask)
        documents = split_drawing(head, elements)
        if self._dark and not surface:              # die Platine behält ihre Farben
            documents = [schematic_theme.darken(d) for d in documents]
        # aus Zwischenbildern gemalt: Verschieben und Zoomen bleiben flüssig
        self._drawing = BoardItem(self, documents)
        self._scene.addItem(self._drawing)
        self._board = self._drawing.boundingRect()
        w, h = self._board.width() / 2, self._board.height() / 2
        # Rand, damit sich auch ein Bauteil am Platinenrand in die Mitte rücken lässt
        self._scene.setSceneRect(self._board.adjusted(-w, -h, w, h))
        for name, area in render_layout.component_areas(model, side, turn).items():
            it = AreaItem(name, area)
            self._scene.addItem(it)
            self._items[name] = it
        self._pin_labels = pin_labels(model, side, self._proj)
        self._net_segments = net_segments(model, side, self._proj)
        if spot:
            self.resetTransform()
            self.scale(spot[1], spot[1])
            self.centerOn(QPointF(*self._proj.point(spot[0])))
            self._auto_fit = False
        else:
            self.fit()
        self._mark(self._wanted)
        if changed:
            self.side_changed.emit(side)
        self._emit_marks()

    def set_layers(self, surface, silk):
        """Platinenoberfläche bzw. Bestückungsdruck zeigen; beides aus = Bestückungsplan."""
        self.surface, self.silk = bool(surface), bool(silk)
        if self._model is not None:
            self.load(self._model, self.side, fit=False)

    def flip(self):
        """Platine wenden."""
        if self._model is not None:
            self.load(self._model, "bottom" if self.side == "top" else "top", fit=False)

    def rotate_view(self):
        """Ansicht um 90° im Uhrzeigersinn drehen."""
        step = -90 if self.side == "bottom" else 90
        self.rotation = (self.rotation + step) % 360
        if self._model is not None:
            self.load(self._model, self.side, fit=False)

    def fit(self):
        self.resetTransform()
        self.fitInView(self._board, Qt.KeepAspectRatio)
        self.centerOn(self._board.center())
        self._auto_fit = True

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self._auto_fit and self.side is not None:
            self.fit()

    def _drop_scene(self):
        if self._drawing is not None:
            self._drawing.dispose()
            self._drawing = None
        self._scene.clear()

    def clear(self):
        self._drop_scene()
        self._items, self._wanted, self._selection, self._hover = {}, [], [], None
        self._model = self._proj = self.side = None

    # ------------------------------------------------------------------ Auswahl
    def selected_names(self):
        return list(self._selection)

    def select(self, names):
        """Bauteile markieren (ohne Signal) -> die auf dieser Seite gefundenen Namen.
        Die übrigen bleiben vorgemerkt und erscheinen nach dem Wenden."""
        self._wanted = list(dict.fromkeys(names))
        return self._mark(self._wanted)

    def _mark(self, names):
        found = [n for n in names if n in self._items]
        for name, it in self._items.items():
            it.set_selected(name in found)
        self._selection = found
        self.viewport().update()
        return found

    # ------------------------------------------------------------------ Markierungen
    def set_markings(self, marks, focus=None):
        """Markierungen setzen (s. assembly_marks); `focus`: Rest dämpfen."""
        self.marks.set(marks, focus)
        self._emit_marks()
        self.viewport().update()

    def _emit_marks(self):
        if self._model is not None:
            here, other, _ = self.marks.count(self._model, self.side)
            self.markings_changed.emit(here, other)

    def show_markings(self):
        """Auf die Seite der Markierungen wenden (die der Plus-Spitze) und alle dort in
        den Blick holen."""
        if self._model is None or not self.marks.items:
            return
        side = self.marks.best_side(self._model, self.side)
        if side != self.side:
            self.load(self._model, side, fit=False)
        self.reveal([m["name"] for m in self.marks.items])

    def set_pin_numbers(self, on):
        """Pin-Nummern der Footprints zeigen (nur, wo sie lesbar groß sind)."""
        self.pin_numbers = bool(on)
        self.viewport().update()

    def _draw_pin_numbers(self, painter):
        """Nummer mittig auf dem Pad, Schriftgröße nach dem Pin-Raster des Bauteils;
        zu klein -> weggelassen. Nur die sichtbaren Pads."""
        if not self.pin_numbers or not self._pin_labels:
            return
        scale = self.transform().m11()
        seen = self.mapToScene(self.viewport().rect()).boundingRect()
        font = QFont(painter.font())
        font.setBold(True)
        halo = QColor(self.backgroundBrush().color())
        halo.setAlpha(210)
        ink = QColor(250, 250, 250) if self._dark else QColor(20, 20, 20)
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.Antialiasing)
        for pos, text, pitch in self._pin_labels:
            if not seen.contains(pos):
                continue
            # längere Nummern (A12, 144) etwas kleiner, damit sie im Raster bleiben
            px = min(PIN_FONT_MAX_PX,
                     pitch * scale * PIN_FONT_SHARE / (1 + 0.35 * max(len(text) - 1, 0)))
            if px < PIN_FONT_MIN_PX:
                continue
            font.setPixelSize(round(px))
            p = self.mapFromScene(pos)
            path = QPainterPath()
            w = QFontMetricsF(font).horizontalAdvance(text)
            path.addText(QPointF(p.x() - w / 2, p.y() + px * 0.36), font, text)
            painter.setPen(QPen(halo, max(2.0, px * 0.28)))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
            painter.setPen(Qt.NoPen)
            painter.setBrush(ink)
            painter.drawPath(path)
        painter.restore()

    def set_net_names(self, on):
        """Netznamen auf die Leiterbahnen schreiben (nur mit Platinenoberfläche)."""
        self.net_names = bool(on)
        self.viewport().update()

    def _draw_net_names(self, painter):
        """Name in der Bahn, längs und lesbar gedreht; wiederholt auf langen Stücken."""
        if not (self.net_names and self.surface and self._net_segments):
            return
        scale = self.transform().m11()
        seen = self.mapToScene(self.viewport().rect()).boundingRect()
        view = QRectF(self.viewport().rect())
        font = QFont(painter.font())
        font.setBold(True)
        ink, halo = QColor(255, 255, 255), QColor(0, 0, 0, 150)
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.Antialiasing)
        for a, b, w, net in self._net_segments:
            px = min(NET_FONT_MAX_PX, w * scale * NET_FONT_SHARE)
            if px < NET_FONT_MIN_PX:
                continue
            box = QRectF(a, b).normalized().adjusted(-w, -w, w, w)
            if not seen.intersects(box):
                continue
            pa, pb = QPointF(self.mapFromScene(a)), QPointF(self.mapFromScene(b))
            dx, dy = pb.x() - pa.x(), pb.y() - pa.y()
            length = math.hypot(dx, dy)
            font.setPixelSize(round(px))
            tw = QFontMetricsF(font).horizontalAdvance(net)
            if length < tw + px:
                continue
            angle = math.degrees(math.atan2(dy, dx))
            if angle > 90 or angle <= -90:                # nie kopfüber
                angle -= 180 if angle > 0 else -180
            period = max(NET_REPEAT_PX, 3 * tw)
            count = max(1, int(length // period))
            path = QPainterPath()
            path.addText(QPointF(-tw / 2, px * 0.36), font, net)
            for i in range(count):
                f = (i + 0.5) / count
                c = QPointF(pa.x() + dx * f, pa.y() + dy * f)
                if not view.adjusted(-tw, -tw, tw, tw).contains(c):
                    continue
                painter.save()
                painter.translate(c)
                painter.rotate(angle)
                painter.setPen(QPen(halo, max(1.5, px * 0.2)))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(path)
                painter.setPen(Qt.NoPen)
                painter.setBrush(ink)
                painter.drawPath(path)
                painter.restore()
        painter.restore()

    def overlay_rect(self, name):
        """Rechteck des Bauteils `name` in Szenen-Koordinaten (None, wenn nicht auf der Seite)."""
        item = self._items.get(name)
        return item.rect() if item is not None else None

    def scene_point(self, point_mm):
        """Punkt in Layout-Millimetern -> Szenen-Koordinaten der gezeigten Seite."""
        return QPointF(*self._proj.point(point_mm))

    def show_side(self, side):
        """Auf die Seite `side` wenden (ohne neu einzupassen)."""
        if self._model is not None and side != self.side:
            self.load(self._model, side, fit=False)

    def frame_rects(self, rects, margin=1.4, min_span_mm=REVEAL_SPAN_MM):
        """Ausschnitt auf die Flächen einpassen: mit Rand (`margin` × Ausdehnung), in
        der kürzeren Richtung mindestens `min_span_mm` (für Bilder, ohne Bedienung)."""
        if not rects:
            self.fit()
            return
        area = rects[0]
        for r in rects[1:]:
            area = area.united(r)
        span = min_span_mm * render_layout.STYLE["scale"]
        w, h = max(area.width() * margin, span), max(area.height() * margin, span)
        c = area.center()
        self._auto_fit = False
        self.resetTransform()
        self.fitInView(QRectF(c.x() - w / 2, c.y() - h / 2, w, h), Qt.KeepAspectRatio)
        self.centerOn(c)

    def set_highlight(self, mode):
        """Zusätzliche Hervorhebung der gewählten Bauteile: s. HIGHLIGHTS."""
        self.highlight = mode if mode in HIGHLIGHTS else "none"
        self.viewport().update()

    def click(self, name, modifiers):
        if modifiers & Qt.ControlModifier:
            names = [n for n in self._selection if n != name]
            if len(names) == len(self._selection):
                names.append(name)
        else:
            names = [name]
        self.select(names)
        self.selection_changed.emit(self.selected_names())
        if modifiers & Qt.ShiftModifier and not modifiers & Qt.ControlModifier:
            self.cross_requested.emit(name)

    def reveal(self, names):
        """Die Bauteile in den Blick holen: mittig; Zoom nur, wenn sie sonst nicht
        ganz sichtbar oder zu klein wären."""
        self.reveal_rects([self._items[n].rect() for n in names if n in self._items])

    def reveal_rects(self, rects):
        """Wie `reveal`, für Flächen in Szenen-Koordinaten."""
        if not rects:
            return
        self._auto_fit = False
        area = rects[0]
        for r in rects[1:]:
            area = area.united(r)
        view = self.viewport().rect()
        scale = self.transform().m11()
        too_small = max(area.width(), area.height()) * scale < REVEAL_MIN_PX
        too_big = area.width() * scale > view.width() or area.height() * scale > view.height()
        if too_small or too_big:
            span = REVEAL_SPAN_MM * render_layout.STYLE["scale"]
            w, h = max(area.width() * 1.5, span), max(area.height() * 1.5, span)
            c = area.center()
            self.resetTransform()
            self.fitInView(QRectF(c.x() - w / 2, c.y() - h / 2, w, h), Qt.KeepAspectRatio)
        self.centerOn(area.center())

    # ------------------------------------------------------------------ Ereignisse
    def wheelEvent(self, ev):
        f = ZOOM_STEP if ev.angleDelta().y() > 0 else 1 / ZOOM_STEP
        cur = self.transform().m11()
        lim = zoom_limits(self.viewport().width(), self.viewport().height(),
                          self._board.width(), self._board.height(),
                          render_layout.STYLE["scale"])
        new = min(max(cur * f, lim[0]), lim[1]) if lim else cur * f
        if abs(new - cur) > 1e-9 * cur:
            self._auto_fit = False
            self.scale(new / cur, new / cur)

    def pick(self, view_pos):
        """Bauteil unter einem Punkt der Ansicht (bei Überlappung s. AreaItem.rank)."""
        pos = self.mapToScene(view_pos)
        hits = [i for i in self.items(view_pos) if isinstance(i, AreaItem)]
        return min(hits, key=lambda i: i.rank(pos), default=None)

    def _apply_pan_mode(self):
        """Ziehmodus und Kontextmenü nach PAN_MODE (wirkt beim nächsten Drücken, also
        auch nach einer Änderung im Einstellungsdialog)."""
        right = PAN_MODE == "right"
        self.setDragMode(QGraphicsView.NoDrag if right else QGraphicsView.ScrollHandDrag)
        # „right“: das Kontextmenü kommt beim Loslassen ohne Ziehen (s. mouseReleaseEvent)
        self.setContextMenuPolicy(Qt.PreventContextMenu if right else Qt.DefaultContextMenu)

    def _activate(self, item, view_pos, modifiers):
        """Klick auf ein Bauteil (bzw. daneben: `item` None) ausführen."""
        if item is None:
            if not modifiers & Qt.ControlModifier and self._wanted:
                self.select([])                     # Klick daneben hebt die Auswahl auf
                self.selection_changed.emit([])
            return
        self.click(item.name, modifiers)
        pos = self.mapToScene(view_pos)
        reach = assembly_marks.PIN_PICK_PX / max(self.transform().m11(), 1e-9)
        pin = self.marks.nearest_pin(self._model, self._proj, item.name, pos, reach)
        if pin is not None:
            self.pin_picked.emit(item.name, pin)

    def mousePressEvent(self, ev):
        self._apply_pan_mode()
        if self.editor is not None and self.editor.press(self, ev):
            self._press = None
            ev.accept()
            return
        p = ev.position().toPoint()
        self._dragged = False
        self._press = (ev.button(), p, self.pick(p), ev.modifiers())
        if PAN_MODE == "right":
            if ev.button() == Qt.LeftButton:        # links wählt nur, sofort
                self._activate(self._press[2], p, ev.modifiers())
                ev.accept()
                return
            if ev.button() == Qt.RightButton:       # rechts verschiebt
                self._auto_fit = False
                self._pan_last = p
                self.viewport().setCursor(Qt.ClosedHandCursor)
                ev.accept()
                return
        elif ev.button() == Qt.LeftButton:
            self._auto_fit = False                  # Ziehen verschiebt, auch auf einem Bauteil
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        if self.editor is not None and self.editor.move(self, ev):
            ev.accept()
            return
        p = ev.position().toPoint()
        if self._press and ev.buttons() & self._press[0]:
            if (p - self._press[1]).manhattanLength() >= QApplication.startDragDistance():
                self._dragged = True
            if PAN_MODE == "right" and self._press[0] == Qt.RightButton:
                d, self._pan_last = p - self._pan_last, p
                self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - d.x())
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() - d.y())
                ev.accept()
                return
        super().mouseMoveEvent(ev)
        if self.editor is not None and self.editor.tool:
            self.editor.cursor(self)                   # Werkzeug-Zeiger auch über Bauteilen
        item = None if ev.buttons() else self.pick(p)
        if item is self._hover:
            return
        if self._hover is not None:
            self._hover.set_hover(False)
        self._hover = item
        if item is not None:
            item.set_hover(True)
        self.viewport().setToolTip(item.name if item else "")

    def mouseReleaseEvent(self, ev):
        if self.editor is not None and self.editor.release(self, ev, self._dragged):
            self._press, self._pan_last = None, None
            super().mouseReleaseEvent(ev)              # Ziehmodus beenden
            self.editor.cursor(self)
            ev.accept()
            return
        press, self._press, self._pan_last = self._press, None, None
        if press is None or ev.button() != press[0]:
            super().mouseReleaseEvent(ev)
            return
        button, at, item, modifiers = press
        if PAN_MODE == "right" and button == Qt.RightButton:
            self.viewport().unsetCursor()
            if not self._dragged:                   # Rechtsklick ohne Ziehen: Kontextmenü
                self._context(item, ev.globalPosition().toPoint())
            ev.accept()
            return
        super().mouseReleaseEvent(ev)
        if self.editor is not None:
            self.editor.cursor(self)                   # nach dem Ziehen wieder der des Werkzeugs
        if PAN_MODE == "release" and button == Qt.LeftButton and not self._dragged:
            self._activate(item, at, modifiers)

    def _context(self, item, global_pos):
        if item is None:
            return
        if item.name not in self._selection:
            self.click(item.name, Qt.NoModifier)
        self.context_requested.emit(item.name, global_pos)

    def contextMenuEvent(self, ev):
        item = self.pick(ev.pos())
        if item is not None:
            self._context(item, ev.globalPos())
            ev.accept()
            return
        super().contextMenuEvent(ev)

    # ------------------------------------------------------------------ Hervorhebung
    def mouseDoubleClickEvent(self, ev):
        if self.editor is not None and self.editor.double(self, ev):
            ev.accept()
            return
        super().mouseDoubleClickEvent(ev)

    def keyPressEvent(self, ev):
        if self.editor is not None and self.editor.key(self, ev):
            ev.accept()
            return
        super().keyPressEvent(ev)

    def _screen_boxes(self, mode):
        """Bildschirm-Rechtecke der gewählten Bauteile, wenn `mode` eingeschaltet ist."""
        if self.highlight != mode or not 0 < len(self._selection) <= HIGHLIGHT_MAX:
            return []
        return [QRectF(self.mapFromScene(self._items[n].rect()).boundingRect())
                for n in self._selection]

    def _draw_glow(self, painter):
        """Gestufte Ringe um das Bauteil, innen am dichtesten; die Fläche bleibt frei."""
        boxes = self._screen_boxes("glow")
        if not boxes:
            return
        painter.save()
        painter.resetTransform()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(*GLOW_COLOR, GLOW_ALPHA))
        for box in boxes:
            inner = QPainterPath()
            inner.addRect(box)
            for i in range(1, GLOW_LAYERS + 1):
                d = GLOW_SPREAD_PX * i / GLOW_LAYERS
                ring = QPainterPath()
                ring.addRoundedRect(box.adjusted(-d, -d, d, d), d, d)
                painter.drawPath(ring.subtracted(inner))
        painter.restore()

    def drawForeground(self, painter, rect):
        """Hervorhebung in Bildschirm-Pixeln, über der Zeichnung: Schein rings um das
        Bauteil oder Fadenkreuz (Kreis mit vier Strichen); darunter die Markierungen und
        ganz unten die Ebenen der Plugins."""
        self._draw_net_names(painter)
        for layer in self.overlays.values():
            if layer.visible:
                layer.paint(self, painter)
        if self.editor is not None:
            self.editor.paint(self, painter)
        self._draw_pin_numbers(painter)
        self.marks.paint(self, painter, self._dark)
        self._draw_glow(painter)
        boxes = self._screen_boxes("crosshair")
        if not boxes:
            return
        painter.save()
        painter.resetTransform()
        painter.setPen(MARK_PEN)
        painter.setBrush(Qt.NoBrush)
        for box in boxes:
            c = box.center()
            r = max(MARKER_RADIUS_PX, 0.75 * max(box.width(), box.height()))
            painter.drawEllipse(c, r, r)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                painter.drawLine(QPointF(c.x() + dx * r, c.y() + dy * r),
                                 QPointF(c.x() + dx * (r + MARKER_TICK_PX),
                                         c.y() + dy * (r + MARKER_TICK_PX)))
        painter.restore()
