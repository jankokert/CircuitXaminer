"""
schematic_view.py - Die Zeichenfläche der App: ein Blatt-SVG mit Klick-Ebene.

`SchematicView` (QGraphicsView) zeigt das von render_l1 erzeugte SVG eines Blatts,
zoomt per Mausrad, verschiebt per Ziehen und legt aus dem L1 eine unsichtbare
Klick-Ebene darüber: je Bauteil/Testpunkt ein `HitItem`, je Fähnchen ein
`FlagHitItem`. Die SVG-viewBox ist in Rastereinheiten, QGraphicsSvgItem bildet sie aber
auf Pixel ab — `grid_to_scene`/`scene_to_grid` rechnen um (Faktor aus viewBoxF() vs.
boundingRect()).

Die Ansicht kennt nur die Zeichnung, nicht das Projekt: was sie nicht selbst weiß
(Ex-Rolle eines Bauteils, Tooltip eines Netzes), fragt sie über die vom Hauptfenster
gesetzten Rückrufe `ex_role` und `net_info`. Auswahl und Doppelklicks meldet sie als
Signale.
"""
import os
import json

from PySide6.QtWidgets import (QGraphicsView, QGraphicsScene, QGraphicsRectItem,
                               QGraphicsEllipseItem, QGraphicsItem, QToolTip)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtGui import QPainter, QColor, QPen, QBrush
from PySide6.QtCore import Qt, QRectF, QPointF, Signal, QByteArray

import partmap
import part_tint
import schematic_theme
from overlays import OverlayManager
from sheet_index import bus_flags, TP_HIT_R

# Highlight-Stil (Füllungen über dem Schaltplan bewusst transluzent,
# damit das Symbol darunter sichtbar bleibt). Farben passen zur Viewer-Palette.
PEN_NONE = QPen(Qt.NoPen)
BRUSH_NONE = QBrush(Qt.NoBrush)


def _cosmetic(color, width):
    """Stift mit konstanter Gerätepixel-Dicke (zoom-unabhängig)."""
    p = QPen(color, width)
    p.setCosmetic(True)
    return p


HOVER_PEN = _cosmetic(QColor(41, 121, 255), 1.5)   # Blau, zart
HOVER_BRUSH = QBrush(QColor(41, 121, 255, 40))
SEL_PEN = _cosmetic(QColor(41, 121, 255), 2.0)     # gewählt: dasselbe Blau, kräftiger
SEL_BRUSH = QBrush(QColor(41, 121, 255, 60))

# Fähnchen (Signal-Referenzen / Off-Page-Konnektoren): grüner Akzent, damit sie
# sich optisch von den Bauteil-Klickboxen abheben (Sprung statt Auswahl).
FLAG_HOVER_PEN = _cosmetic(QColor(0, 150, 90), 1.5)
FLAG_HOVER_BRUSH = QBrush(QColor(0, 170, 100, 45))
FLAG_SEL_PEN = _cosmetic(QColor(0, 150, 90), 2.0)
FLAG_SEL_BRUSH = QBrush(QColor(0, 190, 110, 75))

# Richtungsvektoren der Fähnchen-Orientierung (wie render_l1.DIRV, hier lokal
# gehalten, um render_l1 nicht importieren zu müssen). "orient" zeigt vom
# Anschluss WEG zum Preisschild-Körper.
DIRV = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0), "?": (0, 1)}

# Grid-Ausschnitt (Kantenlänge in Rastereinheiten), auf den beim Sprung zu einem
# Fähnchen/Pin hineingezoomt wird (Mindest-Sichtfenster, etwas weiter = weniger nah).
ZOOM_SPAN_GRID = 72

# Zoom-Grenzen fürs Mausrad (Compile-Schalter, app/options.py):
# max. hinein: die kürzere Kante der Ansicht zeigt noch ZOOM_MAX_GRID_SPAN Raster;
# max. heraus: der ganze Plan füllt noch ZOOM_MIN_FIT seiner eingepassten Größe
# (0.5 = die Hälfte der Breite bzw. Höhe).
ZOOM_MAX_GRID_SPAN = 1.0
ZOOM_MIN_FIT = 0.5
ZOOM_STEP = 1.25                                    # Faktor je Mausrad-Raste


def zoom_limits(view_w, view_h, scene_w, scene_h, px_per_grid):
    """(kleinster, größter) Zoomfaktor der Ansicht — s. ZOOM_MAX_GRID_SPAN/ZOOM_MIN_FIT."""
    if min(view_w, view_h, scene_w, scene_h, px_per_grid) <= 0:
        return None
    lo = min(view_w / scene_w, view_h / scene_h) * ZOOM_MIN_FIT
    hi = min(view_w, view_h) / (ZOOM_MAX_GRID_SPAN * px_per_grid)
    return lo, max(lo, hi)


# Äquidistante Extrusion der IC-Klickbox um den gezeichneten Körper (Rastereinheiten).
HIT_MARGIN = 1.0
# Körper, deren kleinere Kante unter diesem Maß liegt (Stecker-Pins, 2 Raster quer), bekommen
# Klickbox-Rand und Schein anteilig kleiner — sonst überdecken sich die Markierungen
# dicht gestapelter Pins (Raster 4).
SMALL_BODY_GRID = 5.0

# Pin-genaue Findings-Markierung: kleiner roter Kreis am Ziel-Rasterpunkt, der beim
# Danebenklicken wieder verschwindet.
MARK_PEN = _cosmetic(QColor(220, 30, 30), 2.5)
MARK_BRUSH = QBrush(QColor(220, 30, 30, 40))
MARK_RADIUS_GRID = 3.0

# Interner Schalter (Define, kein Menü/keine Checkbox): Muss zusätzlich Shift gedrückt
# sein, damit ein Doppelklick den Block öffnet? False (Standard) = Doppelklick genügt;
# True = altes Verhalten (Shift+Doppelklick öffnet den Block, einfacher Doppelklick holt
# nur das Eigenschaften-/Agent-Panel hervor). Perspektivisch als Programmoption
# umschaltbar. (Port-Fähnchen folgen dem Netz unabhängig davon immer schon per einfachem
# Doppelklick.)
REQUIRE_SHIFT_TO_OPEN_BLOCK = False


def _seg_dist2(p, a, b):
    """Quadrat des Abstands Punkt p -> Strecke a-b (Rasterkoordinaten)."""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if not L2 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    qx, qy = ax + t * dx, ay + t * dy
    return (p[0] - qx) ** 2 + (p[1] - qy) ** 2


class HitItem(QGraphicsRectItem):
    """Transparentes, klickbares Rechteck über einem Bauteil (bbox_grid).

    Ein QGraphicsRectItem ist auf seiner ganzen Fläche klickbar (shape()
    enthält die geschlossene Rechteckfläche), auch ohne Füllung -> unsichtbar
    aber treffbar. Unter ScrollHandDrag fängt ein getroffenes Item den
    Mausdruck ab und unterdrückt damit das Verschieben; Klick auf leere Fläche
    schwenkt weiter."""

    def __init__(self, comp, rect, view):
        super().__init__(rect)                      # rect bereits im SVG-Pixelraum
        self.comp = comp
        self.view = view
        self.glow_scale = 1.0                       # Schein-Breite relativ (kleine Körper < 1)
        self._selected = False
        self.setPen(PEN_NONE)
        self.setBrush(BRUSH_NONE)
        self.setZValue(10)                          # über dem SVG (z=0)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(self._tip(comp))

    def _tip(self, c):
        parts = [c.get("refdes", "?")
                 + (f" (CAD: {c['refdes_cad']})" if c.get("refdes_cad") else "")]
        if partmap.display_value(c):
            parts.append(str(partmap.display_value(c)))
        if c.get("part"):
            parts.append(str(c["part"]))
        tip = "  ".join(parts)
        # Ex-Rolle live aus der Ex-BOM (das Hauptfenster setzt view.ex_role); sonst
        # die Rolle aus dem Import.
        role = self.view.ex_role(c) if self.view.ex_role else (
            "ja" if c.get("ex_relevant") else None)
        if self.view.ex_role:
            c["ex_live"] = role                     # fürs Eigenschaften-Panel (Ex-Rolle)
        if role:
            tip += f"   [Ex: {role}]"
        return tip

    def refresh_tip(self):
        self.setToolTip(self._tip(self.comp))

    def set_selected(self, on):
        self._selected = on
        if on:
            self.setPen(SEL_PEN)
            self.setBrush(SEL_BRUSH)
        else:
            self.setPen(PEN_NONE)
            self.setBrush(BRUSH_NONE)

    def hoverEnterEvent(self, ev):
        if not self._selected:
            self.setPen(HOVER_PEN)
            self.setBrush(HOVER_BRUSH)
        super().hoverEnterEvent(ev)

    def hoverLeaveEvent(self, ev):
        if not self._selected:
            self.setPen(PEN_NONE)
            self.setBrush(BRUSH_NONE)
        super().hoverLeaveEvent(ev)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            if ev.modifiers() & Qt.ControlModifier:    # Strg+Klick: Mehrfachauswahl
                self.view.toggle_multi(self)
            else:
                self.view.select_item(self)
                if ev.modifiers() & Qt.ShiftModifier:     # Shift+Klick: Cross-Select
                    self.view.cross_requested.emit(self.comp)
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            shift = bool(ev.modifiers() & Qt.ShiftModifier)
            if shift or not REQUIRE_SHIFT_TO_OPEN_BLOCK:
                # Standard: Doppelklick öffnet den Block (kein Blatt -> normale
                # Aktivierung als Fallback im MainWindow). Schalter an: nur mit Shift.
                self.view.block_activate(self)
            else:
                self.view.activate_item(self)       # -> BauteilAgent/Eigenschaften nach vorn
            ev.accept()
            return
        super().mouseDoubleClickEvent(ev)


class GlowItem(QGraphicsItem):
    """Leichter Schein um ein eingefärbtes Bauteil (part_tint.GLOW_*): gestufte, nach
    außen größer werdende abgerundete Flächen geringer Deckkraft — innen am dichtesten,
    zum Rand weich auslaufend. Liegt UNTER dem SVG (dessen weiße Hintergrundfläche dafür
    im Speicher entfällt), damit Linien und IC-Rahmen ihre Farbe behalten; nimmt keine
    Maus an. Kostet beim Zoomen nichts (reine Rechtecke)."""

    def __init__(self, rect, color, spread):
        super().__init__()
        self._rect, self._spread = rect, spread
        c = QColor(color)                           # leuchtend: gleicher Farbton, heller
        h, s, v, _ = c.getHsv()
        c.setHsv(h, s, max(v, part_tint.GLOW_VALUE), part_tint.GLOW_ALPHA)
        self._brush = QBrush(c)
        self.setZValue(-1)                          # unter dem SVG (Hintergrund transparent)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)

    def boundingRect(self):
        s = self._spread
        return self._rect.adjusted(-s, -s, s, s)

    def paint(self, painter, option, widget=None):
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._brush)
        n = max(1, part_tint.GLOW_LAYERS)
        for i in range(1, n + 1):
            d = self._spread * i / n
            painter.drawRoundedRect(self._rect.adjusted(-d, -d, d, d), d, d)


class FlagHitItem(QGraphicsRectItem):
    """Transparentes, klickbares Rechteck über einem Fähnchen (Signal-Referenz /
    Off-Page-Konnektor). Einfacher Klick markiert es (Statuszeile), Doppelklick
    springt zum passenden gleichnamigen Fähnchen auf einem anderen Blatt."""

    def __init__(self, name, pos_grid, rect, view):
        super().__init__(rect)
        self.name = name
        self.pos = list(pos_grid)
        self.view = view
        self._selected = False
        self.setPen(PEN_NONE)
        self.setBrush(BRUSH_NONE)
        self.setZValue(11)                          # über SVG und Bauteil-Klickboxen
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(self._tip())

    def _tip(self):
        base = f"{self.name}   (Doppelklick: zum verbundenen Blatt springen)"
        info = self.view.net_info(self.name) if getattr(self.view, "net_info", None) else None
        return f"{base}\n{info}" if info else base

    def set_selected(self, on):
        self._selected = on
        if on:
            self.setPen(FLAG_SEL_PEN)
            self.setBrush(FLAG_SEL_BRUSH)
        else:
            self.setPen(PEN_NONE)
            self.setBrush(BRUSH_NONE)

    def hoverEnterEvent(self, ev):
        self.setToolTip(self._tip())
        if not self._selected:
            self.setPen(FLAG_HOVER_PEN)
            self.setBrush(FLAG_HOVER_BRUSH)
        super().hoverEnterEvent(ev)

    def hoverLeaveEvent(self, ev):
        if not self._selected:
            self.setPen(PEN_NONE)
            self.setBrush(BRUSH_NONE)
        super().hoverLeaveEvent(ev)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.view.select_flag(self)
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.view.activate_flag(self)
            ev.accept()
            return
        super().mouseDoubleClickEvent(ev)


class SchematicView(QGraphicsView):
    """QGraphicsView mit Mausrad-Zoom (um den Cursor), Ziehen zum Verschieben
    und einer Hit-Ebene für Bauteil-Auswahl."""

    component_selected = Signal(object)             # comp-dict (oder None beim Abwählen)
    component_activated = Signal(object)            # Doppelklick -> comp-dict
    component_context_menu = Signal(object, object)  # (comp-dict, globalPos) -> Rechtsklick
    block_activated = Signal(object)                # Doppelklick -> comp-dict (Blocksymbol; s. REQUIRE_SHIFT_TO_OPEN_BLOCK)
    flag_selected = Signal(object)                  # Fähnchen einfach geklickt -> name (oder None)
    flag_activated = Signal(str, object)            # Fähnchen doppelt geklickt -> (name, pos_grid)
    cross_requested = Signal(object)                # Shift+Klick -> comp-dict (Cross-Select)
    selection_changed = Signal()                    # jede Änderung der Auswahl (auch stumme)

    def __init__(self):
        super().__init__()
        self._scene = QGraphicsScene(self)          # Parent=self -> bleibt am Leben
        self.setScene(self._scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        # Beim Verschieben NICHT das alte Bild kopieren (Qt-Standard), sondern neu malen:
        # bei gebrochener Bildschirm-Skalierung (Windows 125/150 %) verschiebt die Kopie um
        # Bruchteile eines Pixels, und es bleiben versetzte Streifen stehen, bis ein Zoom
        # alles neu zeichnet. Dazu gehört: das SVG-Item OHNE Bild-Cache (s. load_svg).
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self._dark = False                          # dunkler Schaltplan (schematic_theme)
        self.setBackgroundBrush(QColor(schematic_theme.background(False)))
        self._hits = []
        self._selected = None
        self._multi = []                            # weitere per Strg+Klick gewählte Klickboxen
        self._sel_flag = None
        self._svg_item = None
        self._svg_path = None
        self._renderer = None
        self._glow = []                             # GlowItem je eingefärbtem Bauteil
        self._mark = None                           # roter Findings-Markierungskreis (oder None)
        # Grid -> Szenen-Pixel-Umrechnung (aus load_svg), für Fähnchen + Zoom.
        self._vb = self._br = None
        self._sx = self._sy = 1.0
        # Overlay-Ebenen über der Zeichnung (Ex-Kennzeichnung, Interfaces, …); die
        # Ebenen registriert das Hauptfenster.
        self.overlays = OverlayManager(self)
        self.ex_role = None                         # callable(comp) -> 'ja'|'docu'|'con'|None
        # callable(netzname) -> Tooltip-Text (Sollspannung/Ex-Grenze) oder None. Das
        # Hauptfenster kennt das Projekt, die Ansicht nur die Zeichnung — wie ex_role.
        self.net_info = None
        self._l1 = {}                               # L1 des angezeigten Blatts (Leitungen)
        self._hover_net = None
        self.setMouseTracking(True)                 # Hover über Leitungen ohne Maustaste

    def wheelEvent(self, ev):
        f = ZOOM_STEP if ev.angleDelta().y() > 0 else 1 / ZOOM_STEP
        cur = self.transform().m11()
        lim = (zoom_limits(self.viewport().width(), self.viewport().height(),
                           self.sceneRect().width(), self.sceneRect().height(), self._sx)
               if self._svg_item is not None else None)
        new = min(max(cur * f, lim[0]), lim[1]) if lim else cur * f
        if abs(new - cur) > 1e-9 * cur:                # an der Grenze: nichts tun
            self.scale(new / cur, new / cur)

    def mousePressEvent(self, ev):
        # Klick auf leere Fläche (weder Bauteil- noch Fähnchen-Klickbox) hebt die
        # Auswahl auf; der eigentliche Treffer wird danach von super() zugestellt.
        if ev.button() == Qt.LeftButton and not isinstance(
                self.itemAt(ev.position().toPoint()), (HitItem, FlagHitItem)) \
                and not ev.modifiers() & Qt.ControlModifier:
            self.select_item(None)
            self.select_flag(None)
            self.clear_mark()                       # Danebenklicken -> Findings-Markierung weg
        super().mousePressEvent(ev)

    def contextMenuEvent(self, ev):
        item = self.itemAt(ev.pos())
        if isinstance(item, HitItem):
            if item is not self._selected and item not in self._multi:
                self.select_item(item)              # Rechtsklick markiert das Ziel auch
            self.component_context_menu.emit(item.comp, ev.globalPos())
            ev.accept()
            return
        super().contextMenuEvent(ev)

    def _svg_renderer(self, svg_path, tint=None, glow=False):
        """Renderer für das Blatt; mit `tint` ({RefDes: (Linie, Füllung)}, part_tint) oder
        im dunklen Schaltplan aus dem Speicher statt der Datei — die Datei bleibt
        unverändert, Umfärben braucht kein Neu-Rendern. Mit `glow` bleiben die Symbole in
        ihrer Farbe, nur der Hintergrund wird durchsichtig (der Schein liegt darunter)."""
        if not tint and not self._dark:
            return QSvgRenderer(svg_path)
        with open(svg_path, encoding="utf-8") as fh:
            text = fh.read()
        if tint:                                    # VOR darken: sucht fill="white"
            text = (part_tint.transparent_background(text) if glow
                    else part_tint.inject(text, part_tint.stylesheet(tint)))
        if self._dark:
            text = schematic_theme.darken(text)
        return QSvgRenderer(QByteArray(text.encode("utf-8")))

    def is_dark(self):
        return self._dark

    def set_dark(self, on):
        """Dunklen Schaltplan ein/aus (wirkt beim nächsten load_svg/restyle)."""
        self._dark = bool(on)
        self.setBackgroundBrush(QColor(schematic_theme.background(self._dark)))

    def restyle(self, tint=None, glow=False):
        """Gezeigtes Blatt mit anderer Färbung neu zeichnen — Zoom, Auswahl, Overlays
        und Klickboxen bleiben (gleiche Geometrie, nur andere Farben). `glow`: Schein um
        das Bauteil statt Symbol in Farbe (Symbol bleibt schwarz/lila)."""
        if self._svg_item is None or not self._svg_path:
            return
        self._renderer = self._svg_renderer(self._svg_path, tint, glow)
        self._svg_item.setSharedRenderer(self._renderer)
        self._svg_item.update()
        self._set_glow(tint if glow else None)

    def _set_glow(self, tint):
        """Schein um die eingefärbten Bauteile — um dieselbe Fläche wie ihre Klickbox."""
        for g in self._glow:
            self._scene.removeItem(g)
        self._glow = []
        if not tint:
            return
        spread = part_tint.GLOW_SPREAD * self._sx
        for hit in self._hits:
            col = tint.get(hit.comp.get("refdes"))
            if col:
                g = GlowItem(hit.rect(), col[0], spread * hit.glow_scale)
                self._scene.addItem(g)
                self._glow.append(g)

    def load_svg(self, svg_path, l1_path=None, tint=None, glow=False):
        sc = self._scene
        sc.clear()                                  # entfernt SVG-, Hit- und Overlay-Items
        self._hits = []
        self._selected = None
        self._multi = []
        self._sel_flag = None
        self._mark = None                           # sc.clear() hat den alten Kreis entfernt
        self._svg_path = svg_path
        self._glow = []                             # sc.clear() hat sie entfernt
        self._renderer = self._svg_renderer(svg_path, tint, glow)  # Referenz halten (geteilt)
        item = QGraphicsSvgItem()                   # render_l1-SVG, ggf. eingefärbt
        item.setSharedRenderer(self._renderer)
        # QGraphicsSvgItem puffert VON SICH AUS (DeviceCoordinateCache, max. 1024×768).
        # Bei 150 % Skalierung und bestimmten Zoomstufen malt Qt dieses Pufferbild
        # vergrößert und schiebt es beim Ziehen mit: gestreckte, pixelige Bänder bis zum
        # nächsten Zoom. Ohne Cache wird jedes Mal sauber gezeichnet — gemessen gleich
        # schnell (~17 ms je Verschiebeschritt, Bildwiederholrate).
        item.setCacheMode(QGraphicsItem.NoCache)
        item.setZValue(0)
        sc.addItem(item)
        sc.setSceneRect(item.boundingRect())
        self._svg_item = item
        # Grid (viewBox-Einheiten) -> lokaler SVG-Pixelraum des Items einmal cachen.
        vb = item.renderer().viewBoxF()
        br = item.boundingRect()
        self._vb, self._br = vb, br
        self._sx = br.width() / vb.width() if vb.width() else 1.0
        self._sy = br.height() / vb.height() if vb.height() else 1.0
        l1 = {}
        if l1_path and os.path.exists(l1_path):
            l1 = self._add_hit_layer(l1_path)
        self._set_glow(tint if glow else None)
        self._l1, self._hover_net = l1 or {}, None
        self.overlays.attach(l1, os.path.basename(svg_path))
        self.resetTransform()
        self.fitInView(item.boundingRect(), Qt.KeepAspectRatio)
        return item.boundingRect()

    def scene_to_grid(self, sp):
        """Szenen-Koordinate -> Rasterpunkt (Umkehrung von grid_to_scene)."""
        return ((sp.x() - self._br.x()) / self._sx + self._vb.x(),
                (sp.y() - self._br.y()) / self._sy + self._vb.y())

    def net_at(self, sp, tol_px=4.0):
        """Netz der gezeichneten Leitung unter einer Szenen-Koordinate, sonst None.
        `tol_px` = Fangradius in BILDSCHIRM-Pixeln — unabhängig vom Zoom."""
        if not self._l1 or self._vb is None:
            return None
        segs = self._l1.get("wires_grid") or []
        nets = self._l1.get("wires_net") or []
        scale = self.transform().m11() or 1.0
        tol = tol_px / (self._sx * scale)
        p = self.scene_to_grid(sp)
        best, best_d = None, tol * tol
        for i, seg in enumerate(segs):
            if i >= len(nets) or not nets[i]:
                continue
            d = _seg_dist2(p, seg[0], seg[1])
            if d <= best_d:
                best, best_d = nets[i], d
        return best

    def mouseMoveEvent(self, ev):
        super().mouseMoveEvent(ev)
        # Nur ohne gedrückte Taste (sonst wird verschoben) und nicht über Klickflächen —
        # Bauteile und Fähnchen haben ihre eigenen Tooltips.
        if ev.buttons() or not self.net_info:
            return
        pos = ev.position().toPoint()
        if isinstance(self.itemAt(pos), (HitItem, FlagHitItem)):
            self._hover_net = None
            return
        net = self.net_at(self.mapToScene(pos))
        if net == self._hover_net:
            return
        self._hover_net = net
        txt = self.net_info(net) if net else None
        if txt:
            QToolTip.showText(ev.globalPosition().toPoint(), txt, self)
        else:
            QToolTip.hideText()

    def grid_to_scene(self, gx, gy):
        """Rasterpunkt -> Szenen-Koordinate (lokaler SVG-Pixelraum)."""
        return QPointF(self._br.x() + (gx - self._vb.x()) * self._sx,
                       self._br.y() + (gy - self._vb.y()) * self._sy)

    def _grid_rect(self, b):
        """Grid-Bbox [x0,y0,x1,y1] -> Szenen-QRectF."""
        p0 = self.grid_to_scene(b[0], b[1])
        p1 = self.grid_to_scene(b[2], b[3])
        return QRectF(p0, p1).normalized()

    def _add_hit_layer(self, l1_path):
        with open(l1_path, encoding="utf-8") as fh:
            l1 = json.load(fh)
        blk = (l1.get("block") or "").split(":")[0]   # "Buttons:01" -> "Buttons"
        for comp in l1.get("components", []):
            comp["block"] = blk                      # fürs Eigenschaften-Panel (parts_dock)
            body = comp.get("body_grid")
            scale = 1.0
            if body:                                # Klickbox äquidistant um den gezeichneten Körper
                scale = min(1.0, min(body[2] - body[0], body[3] - body[1]) / SMALL_BODY_GRID)
                m = HIT_MARGIN * scale
                b = [body[0] - m, body[1] - m, body[2] + m, body[3] + m]
            else:                                   # 2-Pol/ohne Körperinfo: wie bisher die bbox
                b = comp.get("bbox_grid")
            if not b:
                continue
            hit = HitItem(comp, self._grid_rect(b), self)
            hit.glow_scale = scale                  # Schein im selben Verhältnis
            self._scene.addItem(hit)
            self._hits.append(hit)
        for tp in l1.get("test_points", []):        # Testpunkte klickbar (con = Grenzklemmen usw.)
            pos, rd = tp.get("pos_grid"), tp.get("refdes")
            if not pos or not rd:
                continue
            r = TP_HIT_R
            tcomp = {"refdes": rd, "kind": "testpoint", "net": tp.get("net"), "ex": tp.get("ex")}
            hit = HitItem(tcomp, self._grid_rect([pos[0] - r, pos[1] - r, pos[0] + r, pos[1] + r]), self)
            self._scene.addItem(hit)
            self._hits.append(hit)
        self._add_flag_layer(l1)
        return l1

    def _add_flag_layer(self, l1):
        """Fähnchen (Signal-Referenzen / Off-Page-Konnektoren) klickbar machen. Die
        Klickbox umschließt das Preisschild-Fünfeck (Spitze am Anschluss pos_grid,
        Körper in orient-Richtung)."""
        for sr in bus_flags(l1):
            name = sr.get("name")
            pos = sr.get("pos_grid")
            if not name or not pos:
                continue
            ux, uy = DIRV.get(sr.get("orient"), (0, 1))     # weg vom Anschluss
            vx, vy = -uy, ux                                 # senkrecht dazu
            # Klickbox eng um das Symbol statt großzügiger Margin -> nebeneinander-
            # liegende Fähnchen bleiben getrennt treffbar. Fünfeck: pt+bl≈5.4 lang,
            # ±h hoch; VDD-Pfeil: Stiel 1.0 + Dreieck 1.5, Basis ±1.3, Name dahinter.
            along, perp = ((-0.5, 4.3), 1.5) if sr.get("kind") == "power" else ((-0.5, 6.5), 1.1)
            xs, ys = [], []
            for a in along:
                for bperp in (-perp, perp):
                    xs.append(pos[0] + ux * a + vx * bperp)
                    ys.append(pos[1] + uy * a + vy * bperp)
            b = [min(xs), min(ys), max(xs), max(ys)]
            flag = FlagHitItem(name, pos, self._grid_rect(b), self)
            self._scene.addItem(flag)

    def toggle_multi(self, hit):
        """Strg+Klick: Klickbox zur Auswahl hinzufügen bzw. wieder herausnehmen. Die
        Hauptauswahl (Eigenschaften-Panel) bleibt die zuerst gewählte."""
        self._toggle_multi(hit)
        self.selection_changed.emit()

    def _toggle_multi(self, hit):
        if self._selected is None:
            self.select_item(hit)
            return
        if hit is self._selected:
            nxt = self._multi.pop(0) if self._multi else None
            self._selected.set_selected(False)
            self._selected = None
            if nxt is not None:
                self.select_item(nxt)
            return
        if hit in self._multi:
            self._multi.remove(hit)
            hit.set_selected(False)
        else:
            self._multi.append(hit)
            hit.set_selected(True)

    def selected_comps(self):
        """Alle gewählten Bauteile (Haupt- + Mehrfachauswahl), Reihenfolge der Wahl."""
        hits = ([self._selected] if self._selected is not None else []) + self._multi
        return [h.comp for h in hits]

    def refresh_tips(self):
        for h in self._hits:
            h.refresh_tip()

    def select_item(self, hit, emit=True, notify=True):
        """Eine Klickbox (oder nichts) wählen. `emit`: component_selected für die Panels;
        `notify`: selection_changed (der Bestückungsplan im eigenen Fenster folgt)."""
        changed = self._set_primary(hit)
        if changed and emit:                            # emit=False: nur hervorheben (Baum-Klick)
            self.component_selected.emit(hit.comp if hit is not None else None)
        if notify:
            self.selection_changed.emit()

    def _set_primary(self, hit):
        for h in self._multi:                           # Einzelauswahl hebt die Mehrfachwahl auf
            if h is not hit:
                h.set_selected(False)
        self._multi = []
        if self._selected is hit:
            return False
        if self._selected is not None:
            self._selected.set_selected(False)
        self._selected = hit
        if hit is not None:
            hit.set_selected(True)
        return True

    def select_refdes(self, refdes, emit=True):
        """Bauteil/Testpunkt per RefDes auf dem AKTUELLEN Blatt selektieren (nach _goto).
        True, wenn gefunden. Zoomt nicht selbst (das erledigt _goto). emit=False hebt nur
        hervor, ohne component_selected auszulösen (der Aufrufer hat die Panels schon bedient)."""
        for h in self._hits:
            if (getattr(h, "comp", None) or {}).get("refdes") == refdes:
                self.select_item(h, emit=emit)
                return True
        return False

    def select_refs(self, refs):
        """Mehrere Bauteile hervorheben (Rechnung geöffnet): das erste gefundene wird die
        Hauptauswahl, die übrigen Mehrfachauswahl. Ohne Signal — die Panels bedient der
        Aufrufer. Gibt die auf diesem Blatt gefundenen RefDes zurück."""
        hits = {(getattr(h, "comp", None) or {}).get("refdes"): h for h in self._hits}
        found = [hits[r] for r in refs if r in hits]
        self.select_item(found[0] if found else None, emit=False, notify=False)
        for h in found[1:]:
            if h not in self._multi:
                self._multi.append(h)
                h.set_selected(True)
        self.selection_changed.emit()
        return [h.comp.get("refdes") for h in found]

    def hover_refs(self, refs):
        """Bauteile kurz markieren (Maus über einer Größe im Dock „Rechnung“); [] hebt auf.
        Gewählte Bauteile behalten ihre Auswahlfarbe."""
        want = set(refs or ())
        for h in self._hits:
            rd = (getattr(h, "comp", None) or {}).get("refdes")
            if getattr(h, "_selected", False):
                continue
            on = rd in want
            h.setPen(HOVER_PEN if on else PEN_NONE)
            h.setBrush(HOVER_BRUSH if on else BRUSH_NONE)

    def activate_item(self, hit):
        self.select_item(hit)
        self.component_activated.emit(hit.comp)

    def block_activate(self, hit):
        """Shift+Doppelklick auf ein Bauteil -> ggf. zum Blatt des Blocks springen.
        Ob das Bauteil wirklich ein Blocksymbol ist, entscheidet das MainWindow
        anhand seines Blatt-Index."""
        self.select_item(hit)
        self.block_activated.emit(hit.comp)

    def select_flag(self, flag):
        if self._sel_flag is flag:
            return
        if self._sel_flag is not None:
            self._sel_flag.set_selected(False)
        self._sel_flag = flag
        if flag is not None:
            flag.set_selected(True)
        self.flag_selected.emit(flag.name if flag is not None else None)

    def activate_flag(self, flag):
        self.select_flag(flag)
        self.flag_activated.emit(flag.name, flag.pos)

    def zoom_to_grid(self, pos_grid, span=ZOOM_SPAN_GRID):
        """Auf einen Rasterpunkt zentrieren und einen span×span-Ausschnitt einpassen."""
        if self._svg_item is None:
            return
        gx, gy = pos_grid[0], pos_grid[1]
        rect = self._grid_rect([gx - span / 2, gy - span / 2,
                                gx + span / 2, gy + span / 2])
        self.fitInView(rect, Qt.KeepAspectRatio)

    def zoom_to_bbox_grid(self, bbox_grid, margin_frac=0.25):
        """Ganze Bauteil-Bbox einpassen — mit Rand von mind. `margin_frac` der
        Bbox-Kante (>=1/4 BT-Höhe/-Breite) und einem Mindest-Sichtfenster, damit
        kleine Bauteile nicht zu nah gezoomt werden."""
        if self._svg_item is None or not bbox_grid:
            return
        x0, y0 = min(bbox_grid[0], bbox_grid[2]), min(bbox_grid[1], bbox_grid[3])
        x1, y1 = max(bbox_grid[0], bbox_grid[2]), max(bbox_grid[1], bbox_grid[3])
        w, h = x1 - x0, y1 - y0
        mx, my = w * margin_frac, h * margin_frac
        # Mindest-Sichtfenster (ZOOM_SPAN_GRID): bei kleinen BT den Rand aufweiten.
        if w + 2 * mx < ZOOM_SPAN_GRID:
            mx = (ZOOM_SPAN_GRID - w) / 2
        if h + 2 * my < ZOOM_SPAN_GRID:
            my = (ZOOM_SPAN_GRID - h) / 2
        rect = self._grid_rect([x0 - mx, y0 - my, x1 + mx, y1 + my])
        self.fitInView(rect, Qt.KeepAspectRatio)

    def reveal_bbox(self, bbox_grid, min_px):
        """Bauteil-Bbox in den Blick holen: mittig; gezoomt wird nur, wenn es sonst
        nicht ganz sichtbar oder auf dem Bildschirm kleiner als `min_px` wäre."""
        if self._svg_item is None or not bbox_grid:
            return
        r, s, view = self._grid_rect(bbox_grid), self.transform().m11(), self.viewport().rect()
        if (max(r.width(), r.height()) * s < min_px or r.width() * s > view.width()
                or r.height() * s > view.height()):
            self.zoom_to_bbox_grid(bbox_grid)
        else:
            self.centerOn(r.center())

    def clear_mark(self):
        """Roten Findings-Markierungskreis entfernen (falls vorhanden)."""
        if self._mark is not None:
            self._scene.removeItem(self._mark)
            self._mark = None

    def mark_grid(self, pos_grid, radius=MARK_RADIUS_GRID):
        """Kleinen roten Kreis pin-genau am Rasterpunkt zeigen (ersetzt einen alten)."""
        self.clear_mark()
        if self._svg_item is None:
            return
        r = self._grid_rect([pos_grid[0] - radius, pos_grid[1] - radius,
                             pos_grid[0] + radius, pos_grid[1] + radius])
        m = QGraphicsEllipseItem(r)
        m.setPen(MARK_PEN)
        m.setBrush(MARK_BRUSH)
        m.setZValue(12)                             # über Hit-/Fähnchen-Ebene
        self._scene.addItem(m)
        self._mark = m
