"""
overlays.py - Overlay-Ebenen über der Schaltplan-Zeichnung.

Die Zeichnung (SVG aus render_l1) ist das Abbild des CAD und bleibt unverändert. Alles,
was die App DARÜBER legt und was sich live ändern kann — heute die Ex-Kennzeichnung aus
der Ex-BOM und die Interface-Rahmen, später z.B. Barrieren als klickbare Kästen — ist
eine Overlay-Ebene. Das hält die Regel „ein Mechanismus je Markierung“ ein: nichts davon
steckt mehr im gerenderten SVG.

Bausteine:
  Overlay          Basisklasse EINER Ebene: key, label, z, build(ctx) -> QGraphicsItems
  OverlayContext   was eine Ebene zum Zeichnen braucht: L1 des Blatts, Blattname,
                   Raster->Szene-Umrechnung und den Stift-Maßstab
  OverlayManager   hängt die Ebenen an die Szene, baut sie bei Blattwechsel oder
                   Datenänderung neu und schaltet ihre Sichtbarkeit

Jede Ebene zeichnet in eine eigene, inhaltslose Elternebene (_Layer). Sichtbarkeit und
z-Lage gelten damit für die ganze Ebene; die Kinder bleiben einzeln ansprechbar (Klick,
Hover, Tooltip), anders als bei einer QGraphicsItemGroup, die Ereignisse schluckt.

Neue Ebene = Overlay-Unterklasse schreiben und im Hauptfenster registrieren; das
Ansicht-Menü (Overlays ▸ …) und das Merken der Sichtbarkeit kommen dann von allein.
"""
from collections import defaultdict

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainterPath, QPainterPathStroker, QPen
from PySide6.QtWidgets import (QGraphicsEllipseItem, QGraphicsItem, QGraphicsRectItem,
                               QGraphicsSimpleTextItem)

import ex_marks
from sheet_index import VIEW_SUFFIXES

# Generierte Sichten (ExBD, Blockdiagramm: sheet_index.VIEW_SUFFIXES) sind keine
# CAD-Blätter: dort gibt es keine Kennzeichnung aus dem CAD, gegen die man abgleichen
# könnte.
EXBD_SUFFIX = "_ExBD_2d.svg"           # vom Runner erzeugte Ex-Blockdiagramm-Sicht

# Interner Schalter (Define): Text „Ex“ über dem Ex-Kreis. Aus = nur der Kreis; der
# sagt es bereits und die Schrift stört bei eng stehenden Bauteilen.
DRAW_EX_LABEL = False

# Interner Schalter (Define): grauer Kreis für Ex = docu auch im Ex-Blockdiagramm. Aus
# (Standard) = im ExBD nur die aktiven Ex-Bauteile kennzeichnen; docu-Bauteile stehen
# dort ohnehin nur zum Verständnis. In den CAD-Blättern bleibt der Kreis immer.
DRAW_DOCU_IN_EXBD = False

# Stile der Ex-Kennzeichnung (Raster-Strichstärke, damit sie wie Zeichnung wirkt und
# mitzoomt). Farbe je Zustand gegenüber dem CAD:
#   ok       Ex-BOM 'ja' und im CAD gekennzeichnet (bzw. ohne Ex-BOM: Ex = ja)
#   missing  Ex-BOM 'ja', im CAD fehlt die Kennzeichnung -> im CAD nachziehen
#   surplus  im CAD gekennzeichnet, nicht in der Ex-BOM -> entfernen oder aufnehmen
#   docu     Ex-BOM 'docu' (zum Verständnis behalten)
EX_STYLE = {
    "ok":      {"color": "#188038", "width": 0.24, "dash": (2.5, 2.1)},
    "missing": {"color": "#e07a00", "width": 0.36, "dash": (2.5, 2.1)},
    "surplus": {"color": "#c8282c", "width": 0.30, "dash": (1.0, 2.0)},
    "docu":    {"color": "#7f8c8d", "width": 0.20, "dash": (1.0, 2.0)},
    "iface":   {"color": "#188038", "width": 0.24, "dash": (2.5, 2.1)},
}
EX_TIP = {
    "ok":      "Ex = ja (Ex-BOM) — im Schaltplan gekennzeichnet",
    "missing": "Ex = ja (Ex-BOM) — Kennzeichnung im CAD fehlt, dort nachziehen",
    "surplus": "im CAD als Ex gekennzeichnet, steht aber nicht in der Ex-BOM",
    "docu":    "Ex = docu (Ex-BOM) — zum Verständnis behalten",
}


class OverlayContext:
    """Was eine Ebene zum Zeichnen braucht — unabhängig vom Hauptfenster."""

    def __init__(self, view, l1, sheet):
        self.view = view
        self.l1 = l1 or {}
        self.sheet = sheet or ""
        self.is_view = self.sheet.endswith(VIEW_SUFFIXES)

    def point(self, gx, gy):
        return self.view.grid_to_scene(gx, gy)

    def rect(self, bbox):
        return self.view._grid_rect(bbox)

    def pen(self, color, width_grid, dash=None):
        """Stift in RASTER-Strichstärke (zoomt mit, wirkt wie gezeichnet)."""
        p = QPen(QColor(color), width_grid * self.view._sx)
        if dash:
            p.setDashPattern(list(dash))
        return p

    def circle(self, cx, cy, r):
        return QRectF(self.point(cx - r, cy - r), self.point(cx + r, cy + r)).normalized()


class Overlay:
    """Eine Overlay-Ebene. Unterklassen setzen key/label/z und liefern build()."""
    key = ""
    label = ""
    z = 5.0                      # SVG = 0, Klickboxen = 10: Overlays dazwischen
    default_visible = True

    def build(self, ctx):
        """-> Iterable von QGraphicsItems in Szenen-Koordinaten."""
        return ()


class _Layer(QGraphicsItem):
    """Inhaltslose Elternebene: trägt Sichtbarkeit und z-Lage einer Overlay-Ebene."""

    def __init__(self, z):
        super().__init__()
        self.setFlag(QGraphicsItem.ItemHasNoContents, True)
        self.setZValue(z)

    def boundingRect(self):
        return QRectF()

    def paint(self, *_):
        pass


class OverlayManager:
    def __init__(self, view):
        self.view = view
        self._overlays = []                  # Reihenfolge = Registrierung (Menü)
        self._visible = {}
        self._layers = {}                    # key -> _Layer auf der aktuellen Szene
        self._ctx = None

    def register(self, overlay, visible=None):
        self._overlays.append(overlay)
        self._visible[overlay.key] = overlay.default_visible if visible is None else visible
        return overlay

    def overlays(self):
        return list(self._overlays)

    def is_visible(self, key):
        return self._visible.get(key, False)

    def set_visible(self, key, on):
        self._visible[key] = bool(on)
        layer = self._layers.get(key)
        if layer is not None:
            layer.setVisible(bool(on))

    def attach(self, l1, sheet):
        """Neues Blatt geladen (die Szene wurde geleert): alle Ebenen neu aufbauen."""
        self._layers = {}                    # alte Ebenen gingen mit sc.clear() weg
        self._ctx = OverlayContext(self.view, l1, sheet)
        self.refresh()

    def refresh(self, key=None):
        """Ebene(n) neu aufbauen — nach einer Datenänderung (z.B. Ex-BOM bearbeitet)."""
        if self._ctx is None or self.view._svg_item is None:
            return
        scene = self.view.scene()
        for ov in self._overlays:
            if key is not None and ov.key != key:
                continue
            old = self._layers.pop(ov.key, None)
            if old is not None:
                scene.removeItem(old)
            layer = _Layer(ov.z)
            for it in ov.build(self._ctx) or ():
                it.setParentItem(layer)
            layer.setVisible(self._visible.get(ov.key, True))
            scene.addItem(layer)
            self._layers[ov.key] = layer


# ---------------------------------------------------------------- Ex-Kennzeichnung
class ExMarkOverlay(Overlay):
    """Ex-Kreise aus der Ex-BOM (Design-Intent), abgeglichen mit der Kennzeichnung im
    CAD. `source()` liefert {"bom": {RefDes: Ex}|None, "declared": {RefDes}} — ohne
    Ex-BOM gilt die Ex-Rolle aus dem Import (Attribut/Report/Kreis), wie bisher."""
    key = "ex_marks"
    label = "Ex-Kennzeichnung"
    z = 5.0

    def __init__(self, source):
        self.source = source

    def _state(self, c, bom, compare):
        rd = c.get("refdes")
        marked = bool(c.get("ex_marked"))
        if bom is None:                      # ohne Ex-BOM: Rolle aus dem Import
            ex = c.get("ex_orig", c.get("ex"))
            return {"ja": "ok", "docu": None}.get(ex)
        intent = bom.get(rd)
        if intent == "ja":
            return "ok" if (marked or not compare) else "missing"
        if intent == "docu":
            return "docu"
        return "surplus" if (compare and marked) else None

    def build(self, ctx):
        src = self.source() or {}
        bom, declared = src.get("bom"), src.get("declared") or set()
        compare = not ctx.is_view            # in generierten Sichten kein CAD-Abgleich
        no_docu = ctx.sheet.endswith(EXBD_SUFFIX) and not DRAW_DOCU_IN_EXBD
        items = []
        for c in ctx.l1.get("components", []):
            rd = c.get("refdes")
            if rd in declared or c.get("ex_orig", c.get("ex")) == "con":
                continue                     # Grenzklemme: Interface-Ebene
            st = self._state(c, bom, compare)
            if st == "docu" and no_docu:
                continue
            geo = ex_marks.ex_circle(c) if st else None
            if geo:
                items += self._circle(ctx, geo, st, rd)
        for tp in ctx.l1.get("test_points", []):
            rd = tp.get("refdes")
            if not rd or rd in declared or tp.get("ex_orig", tp.get("ex")) == "con":
                continue
            ex = (bom or {}).get(rd) if bom is not None else tp.get("ex_orig", tp.get("ex"))
            st = {"ja": "ok", "docu": "docu"}.get(ex)
            if st == "docu" and no_docu:
                continue
            geo = ex_marks.testpoint_circle(tp) if st else None
            if geo:
                items += self._circle(ctx, geo, st, rd)
        return items

    def _circle(self, ctx, geo, st, rd):
        cx, cy, r = geo
        sty = EX_STYLE[st]
        e = QGraphicsEllipseItem(ctx.circle(cx, cy, r))
        e.setPen(ctx.pen(sty["color"], sty["width"], sty["dash"]))
        e.setBrush(QBrush(Qt.NoBrush))
        e.setToolTip(f"{rd}: {EX_TIP[st]}")
        out = [e]
        if DRAW_EX_LABEL and st in ("ok", "missing"):
            out.append(_label(ctx, cx, cy - r - 0.5, "Ex", sty["color"]))
        return out


class _Clickable:
    """Mixin: Linksklick ruft `on_click(name)` (Interface-Konfiguration öffnen)."""

    def _setup_click(self, name, on_click):
        self._name, self._on_click = name, on_click
        if name and on_click:
            self.setCursor(Qt.PointingHandCursor)
            self.setAcceptedMouseButtons(Qt.LeftButton)
        else:
            self.setAcceptedMouseButtons(Qt.NoButton)

    def mousePressEvent(self, ev):
        if self._name and self._on_click and ev.button() == Qt.LeftButton:
            self._on_click(self._name)
            ev.accept()
            return
        super().mousePressEvent(ev)


class _FrameItem(_Clickable, QGraphicsRectItem):
    """Interface-Rahmen, klickbar nur auf dem RAND (Breite `grip` in Szenen-Einheiten):
    ein Klick ins Innere trifft weiter die Bauteile bzw. verschiebt das Bild."""

    def __init__(self, rect, grip, name, on_click):
        super().__init__(rect)
        self._grip = grip
        self._setup_click(name, on_click)

    def shape(self):
        p = QPainterPath()
        p.addRect(self.rect())
        s = QPainterPathStroker()
        s.setWidth(self._grip)
        return s.createStroke(p)


class _TitleItem(_Clickable, QGraphicsSimpleTextItem):
    def __init__(self, text, name, on_click):
        super().__init__(text)
        self._setup_click(name, on_click)


class InterfaceOverlay(Overlay):
    """Gestrichelte Rahmen um die Grenzklemmen. Ein ERKLÄRTES Interface (project.cix)
    trägt seinen Namen als Titel und wird — mit ex_marks.INTERFACE_FRAME_ALL — als EIN
    Rahmen um alle seine Mitglieder auf dem Blatt gezogen; Rand und Titel sind klickbar
    (`on_click(name)` -> Konfiguration rechts). `con` aus dem CAD ohne Interface bleibt
    räumlich gebündelt mit dem Titel „Interface"."""
    key = "interfaces"
    label = "Ex-Interfaces"
    z = 5.0

    def __init__(self, source, on_click=None):
        self.source = source
        self.on_click = on_click

    def build(self, ctx):
        src = self.source() or {}
        ifaces = src.get("interfaces") or []
        owner = {}
        for name, mem in ifaces:
            for rd in mem or ():
                owner.setdefault(rd, name)
        declared = (src.get("declared") or set()) | set(owner)
        groups = defaultdict(list)                   # Interface-Name (None = nur con) -> items
        for c in ctx.l1.get("components", []):
            if (c.get("refdes") in declared or c.get("ex_orig", c.get("ex")) == "con") \
                    and c.get("bbox_grid"):
                groups[owner.get(c["refdes"])].append((c["refdes"], list(c["bbox_grid"])))
        for tp in ctx.l1.get("test_points", []):
            if (tp.get("refdes") in declared or tp.get("ex_orig", tp.get("ex")) == "con") \
                    and tp.get("pos_grid"):
                groups[owner.get(tp.get("refdes"))].append(
                    (tp.get("refdes"), ex_marks.testpoint_box(tp)))
        sty = EX_STYLE["iface"]
        grip = 1.2 * ctx.view._sx                    # Klickbreite des Rands (Raster)
        items = []
        for name, members in groups.items():
            frames = ex_marks.interface_frames(
                members, group_all=bool(name) and ex_marks.INTERFACE_FRAME_ALL)
            for bb, refs in frames:
                click = self.on_click if name else None
                r = _FrameItem(ctx.rect(bb), grip, name, click)
                r.setPen(ctx.pen(sty["color"], sty["width"], sty["dash"]))
                r.setBrush(QBrush(Qt.NoBrush))
                tip = f"Ex-Interface {name}" if name else "Ex-Interface"
                tip += ": " + ", ".join(x for x in refs if x)
                if click:
                    tip += "\n(Klick: Konfiguration anzeigen)"
                r.setToolTip(tip)
                items.append(r)
                t = _label(ctx, (bb[0] + bb[2]) / 2, bb[1] - 0.5, name or "Interface",
                           sty["color"], cls=lambda s, n=name, k=click: _TitleItem(s, n, k))
                t.setToolTip(tip)
                items.append(t)
        return items


def _label(ctx, gx, gy, text, color, size_grid=1.8, cls=QGraphicsSimpleTextItem):
    """Kleine Beschriftung, mittig über (gx, gy) — Schriftgröße in Rastereinheiten."""
    t = cls(text)
    f = QFont()
    f.setPixelSize(max(1, int(round(size_grid * ctx.view._sy))))
    t.setFont(f)
    t.setBrush(QBrush(QColor(color)))
    br = t.boundingRect()
    p = ctx.point(gx, gy)
    t.setPos(p.x() - br.width() / 2, p.y() - br.height())
    return t
