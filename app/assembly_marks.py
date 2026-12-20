"""
assembly_marks.py - Markierungen mit Rollen im Bestückungsplan.

Eine Markierung ist `{"name": Bauteil im Layout, "pin": Pad-Nummer oder None, "role": …,
"label": Text, None (Text der Rolle) oder "" (keiner)}`. Die Rollen und ihre Darstellung stehen allein hier
(`MARK_STYLE`); wer markiert (die Inbetriebnahme, später Befunde), kennt nur die Rollen,
keine Farben.

| Rolle | Darstellung |
|---|---|
| `probe_plus` / `probe_minus` | Multimeter-Prüfspitze rot bzw. schwarz, die Spitze am Pad; mit `plug` (Messpunkt ist eine Buchse) und Buchse am Platinenrand: 4-mm-Bananenstecker im Maßstab der Platine |
| `insert` / `remove` | Steckbrücke stecken bzw. ziehen (Prüf-Setup ändern) |
| `closed` | Steckbrücke bleibt gesteckt |
| `supply` | Speisung (Netzgerät) |
| `involved` | beteiligt (gestrichelt) |

Die Markierungen sind eine eigene Ebene über der Zeichnung, unabhängig von der Auswahl:
Klicken und Wählen funktionieren weiter. Marken, Prüfspitzen und Beschriftungen haben
eine feste Größe auf dem Bildschirm; der Umriss der Bauteile folgt dem Zoom. Mit `focus`
wird alles außer den Markierten gedämpft.

Die Ansicht (assembly_view.py) ruft nur `layout()`, `paint()` und `nearest_pin()`.
"""
import math

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QPainterPath, QPen,
                           QPolygonF, QTransform)

ROLES = ("probe_plus", "probe_minus", "insert", "remove", "closed", "supply", "involved")
PROBES = ("probe_plus", "probe_minus")

# Interne Schalter (Define): Farben und Maße je Rolle. `fill` = Deckkraft der Fläche
# (0…255), `dash` = gestrichelter Umriss, `width` = Strichstärke in Bildschirm-Pixeln.
MARK_STYLE = {
    "probe_plus":  {"color": (214, 40, 57), "text": "+"},
    "probe_minus": {"color": (28, 28, 30), "text": "−"},
    "insert":      {"color": (32, 150, 72), "fill": 70, "width": 2.6, "label": "stecken"},
    "remove":      {"color": (226, 128, 0), "fill": 70, "width": 2.6, "label": "ziehen"},
    "closed":      {"color": (32, 150, 72), "fill": 0, "width": 1.6},
    "supply":      {"color": (124, 86, 214), "fill": 60, "width": 2.6, "label": "Speisung"},
    "involved":    {"color": (128, 128, 128), "fill": 0, "width": 1.6, "dash": True},
}
PROBE_LENGTH_PX = 74             # Prüfspitze von der Spitze bis zum Kabelansatz
PROBE_ANGLE = 55                 # Neigung gegen die Waagerechte; + nach rechts, − nach links
                                 # (gespiegelt, wenn + links von − liegt: probes_crossed)
PIN_RING_PX = 6                  # Ring um das Pad unter der Spitze
PIN_PICK_PX = 10                 # Klick so nah an einem Pad wählt den Pin
LABEL_FONT_PX = 11
LABEL_GAP_PX = 6
FOCUS_ALPHA = 95                 # Dämpfung des Rests (0…255)
FOCUS_MARGIN_PX = 10             # Rand um Markiertes, der hell bleibt
# Bananenstecker (4 mm), Maße in mm entlang der Steckachse ab der Buchsenöffnung
PLUG_COLLAR_MM = (3.0, 10.0)     # Bund: Länge, Durchmesser
PLUG_BODY_MM = (30.0, 9.0)       # Griff
PLUG_CAP_MM = (3.0, 6.0)         # Endkappe (Kabelausgang)
PLUG_CABLE_MM = 3.0              # Kabeldurchmesser
PLUG_EDGE_MM = 1.0               # Buchsenöffnung höchstens so weit vom Platinenrand
PLUG_ASPECT = 1.5                # Umriss der Buchse mindestens so lang wie breit
METAL = QColor(176, 182, 192)
METAL_DARK = QColor(110, 116, 126)


def _qcolor(rgb, alpha=255):
    return QColor(rgb[0], rgb[1], rgb[2], alpha)


class Markings:
    """Markierungen einer Ansicht: Daten, Lage auf der gezeigten Seite, Zeichnen."""

    def __init__(self):
        self.items = []                  # Markierungen wie übergeben (Layout-Namen)
        self.focus = False
        self._comps = {}                 # Name -> Bauteil des Layout-Modells
        self._model = None

    # ------------------------------------------------------------ Daten
    def set(self, marks, focus=None):
        self.items = [dict(m) for m in marks or [] if m.get("role") in ROLES and m.get("name")]
        if focus is not None:
            self.focus = bool(focus)

    def _index(self, model):
        if model is not self._model:
            self._model = model
            self._comps = {c["refdes"]: c for c in (model or {}).get("components", [])}

    def side_of(self, model, name):
        self._index(model)
        c = self._comps.get(name)
        return c["side"] if c else None

    def count(self, model, side):
        """(auf `side`, auf der anderen Seite, nicht im Layout)."""
        self._index(model)
        here = other = missing = 0
        for m in self.items:
            s = self.side_of(model, m["name"])
            if s is None:
                missing += 1
            elif s == side:
                here += 1
            else:
                other += 1
        return here, other, missing

    def best_side(self, model, default):
        """Seite, auf der die Markierungen am besten zu sehen sind: die der Plus-Spitze,
        sonst die mit den meisten Markierungen."""
        sides = [self.side_of(model, m["name"]) for m in self.items]
        plus = [s for m, s in zip(self.items, sides) if m["role"] == "probe_plus" and s]
        if plus:
            return plus[0]
        sides = [s for s in sides if s]
        if not sides:
            return default
        return max(("top", "bottom"), key=lambda s: (sides.count(s), s == default))

    def pin_point(self, proj, name, pin):
        """Szenenpunkt des Pads `pin` von `name` (None, wenn unbekannt)."""
        c = self._comps.get(name)
        if not c or pin in (None, ""):
            return None
        for p in c.get("pins") or []:
            if str(p.get("num")) == str(pin):
                return QPointF(*proj.point(p["pos"]))
        return None

    def nearest_pin(self, model, proj, name, scene_pos, max_dist):
        """Pad von `name`, das `scene_pos` am nächsten liegt (Abstand in Szenen-Einheiten)."""
        self._index(model)
        c = self._comps.get(name)
        best, dist = None, max_dist
        for p in (c or {}).get("pins") or []:
            q = QPointF(*proj.point(p["pos"])) - scene_pos
            d = math.hypot(q.x(), q.y())
            if d <= dist:
                best, dist = str(p.get("num")), d
        return best

    # ------------------------------------------------------------ Lage
    def layout(self, view):
        """Was auf der gezeigten Seite zu zeichnen ist, in Bildschirm-Koordinaten:
        [(Markierung, Umriss in der Szene oder None, Bildschirm-Rechteck, Spitze oder None)]."""
        self._index(view._model)
        out = []
        for m in self.items:
            item = view._items.get(m["name"])
            if item is None:
                continue
            box = QRectF(view.mapFromScene(item.rect()).boundingRect())
            tip = None
            if m["role"] in PROBES:
                pt = self.pin_point(view._proj, m["name"], m.get("pin"))
                tip = QPointF(view.mapFromScene(pt if pt is not None else item.rect().center()))
                m["_plug"] = self._plug_axis(view, m["name"]) if m.get("plug") else None
            out.append((m, item._shape, box, tip))
        return out

    def _plug_axis(self, view, name):
        """Steckachse einer Buchse am Platinenrand: (Öffnung auf dem Bildschirm, Winkel nach
        außen in Grad, Pixel je mm) oder None (keine liegende Buchse am Rand)."""
        c = self._comps.get(name)
        board = ((view._model or {}).get("board") or [{}])[0].get("pts")
        outline = next((o["pts"] for o in (c or {}).get("outline") or [] if o.get("closed")), None)
        if not board or not outline:
            return None
        xs, ys = [p[0] for p in outline], [p[1] for p in outline]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        w, h = x1 - x0, y1 - y0
        if w >= PLUG_ASPECT * h:
            ends = [((x0, (y0 + y1) / 2), (-1, 0)), ((x1, (y0 + y1) / 2), (1, 0))]
        elif h >= PLUG_ASPECT * w:
            ends = [(((x0 + x1) / 2, y0), (0, -1)), (((x0 + x1) / 2, y1), (0, 1))]
        else:
            return None
        bx, by = [p[0] for p in board], [p[1] for p in board]

        def edge(pt):
            return min(abs(pt[0] - min(bx)), abs(pt[0] - max(bx)),
                       abs(pt[1] - min(by)), abs(pt[1] - max(by)))
        (ox, oy), (dx, dy) = min(ends, key=lambda e: edge(e[0]))
        if edge((ox, oy)) > PLUG_EDGE_MM:
            return None
        proj = view._proj
        a = QPointF(view.mapFromScene(QPointF(*proj.point((ox, oy)))))
        b = QPointF(view.mapFromScene(QPointF(*proj.point((ox + dx, oy + dy)))))
        v = b - a
        scale = math.hypot(v.x(), v.y())
        if scale <= 0:
            return None
        return a, math.degrees(math.atan2(v.y(), v.x())), scale

    # ------------------------------------------------------------ Zeichnen
    def paint(self, view, painter, dark):
        laid = self.layout(view)
        if not laid:
            return
        if self.focus:
            self._paint_focus(view, painter, laid)
        painter.save()                                      # Umrisse: im Szenenmaßstab
        for m, shape, box, tip in laid:
            if m["role"] not in PROBES:
                self._paint_part(painter, m["role"], shape)
        painter.restore()
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        taken = []
        mirror = self.probes_crossed(laid)
        for m, shape, box, tip in laid:                     # Spitzen über den Umrissen
            if tip is not None:
                if m.get("_plug"):
                    end = self._paint_plug(painter, *m["_plug"], m["role"], dark)
                else:
                    end = self._paint_probe(painter, tip, m["role"], dark, mirror)
                taken.append(QRectF(tip.x() - PIN_RING_PX, tip.y() - PIN_RING_PX,
                                    2 * PIN_RING_PX, 2 * PIN_RING_PX))
                if m.get("label"):
                    self._paint_label(painter, QRectF(end, end), m["label"], m["role"], taken)
        for m, shape, box, tip in laid:
            if tip is None:
                text = m.get("label")                 # None: Text der Rolle, "": keiner
                if text is None:
                    text = MARK_STYLE[m["role"]].get("label")
                if text:
                    self._paint_label(painter, box, text, m["role"], taken)
        painter.restore()

    @staticmethod
    def probes_crossed(laid):
        """Plus-Spitze links der Minus-Spitze: in der Grundlage (+ nach rechts, − nach links)
        lägen die Griffe übereinander — dann beide gespiegelt zeichnen."""
        xs = {r: [tip.x() for m, _s, _b, tip in laid if tip is not None and m["role"] == r]
              for r in PROBES}
        if not xs["probe_plus"] or not xs["probe_minus"]:
            return False
        mean = {r: sum(v) / len(v) for r, v in xs.items()}
        return mean["probe_plus"] < mean["probe_minus"]

    def _paint_focus(self, view, painter, laid):
        area = QPainterPath()
        area.addRect(QRectF(view.viewport().rect()))
        holes = QPainterPath()
        for m, shape, box, tip in laid:
            r = box if tip is None else QRectF(tip, tip)
            holes.addRoundedRect(r.adjusted(-FOCUS_MARGIN_PX, -FOCUS_MARGIN_PX,
                                            FOCUS_MARGIN_PX, FOCUS_MARGIN_PX), 6, 6)
        painter.save()
        painter.resetTransform()
        bg = view.backgroundBrush().color()
        bg.setAlpha(FOCUS_ALPHA)
        painter.setPen(Qt.NoPen)
        painter.setBrush(bg)
        painter.drawPath(area.subtracted(holes.simplified()))
        painter.restore()

    @staticmethod
    def _paint_part(painter, role, shape):
        st = MARK_STYLE[role]
        pen = QPen(_qcolor(st["color"]), st["width"])
        pen.setCosmetic(True)                               # Breite in Bildschirm-Pixeln
        pen.setJoinStyle(Qt.MiterJoin)
        if st.get("dash"):
            pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(_qcolor(st["color"], st["fill"]) if st.get("fill") else Qt.NoBrush)
        painter.drawPath(shape)

    @staticmethod
    def _paint_probe(painter, tip, role, dark, mirror=False):
        """Prüfspitze mit der Spitze auf `tip`; liefert das Kabelende (für die Beschriftung).
        Aufbau von der Spitze aus: Nadel, Hülse, Fingerschutz, Griff mit Rillen, Endkappe,
        Kabel. `mirror`: + nach links, − nach rechts (sonst überkreuzt)."""
        st = MARK_STYLE[role]
        body = _qcolor(st["color"])
        edge = QColor(235, 235, 235) if role == "probe_minus" and dark else body.darker(160)
        sign = (1 if role == "probe_plus" else -1) * (-1 if mirror else 1)
        angle = -PROBE_ANGLE if sign > 0 else -(180 - PROBE_ANGLE)
        t = QTransform().translate(tip.x(), tip.y()).rotate(angle)

        painter.save()
        painter.setPen(QPen(body, 2))                       # Ring ums Pad
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(tip, PIN_RING_PX, PIN_RING_PX)
        painter.setTransform(t, True)
        k = PROBE_LENGTH_PX / 74.0
        shadow = QColor(0, 0, 0, 55)
        painter.setPen(Qt.NoPen)
        painter.setBrush(shadow)                            # Schatten unter dem Griff
        painter.drawRoundedRect(QRectF(26 * k, -3.5 * k, 38 * k, 9 * k), 4 * k, 4 * k)
        painter.setBrush(METAL)                             # Nadel
        painter.setPen(QPen(METAL_DARK, 0.8))
        painter.drawPolygon(QPolygonF([QPointF(0, 0), QPointF(17 * k, -1.4 * k),
                                       QPointF(17 * k, 1.4 * k)]))
        painter.drawRect(QRectF(17 * k, -2.4 * k, 4 * k, 4.8 * k))     # Hülse
        painter.setPen(QPen(edge, 1))
        painter.setBrush(body)
        painter.drawRoundedRect(QRectF(21 * k, -6.5 * k, 4 * k, 13 * k), 1.5 * k, 1.5 * k)
        painter.drawRoundedRect(QRectF(25 * k, -4.5 * k, 38 * k, 9 * k), 4 * k, 4 * k)
        light = QColor(255, 255, 255, 90 if role == "probe_minus" else 70)
        painter.setPen(QPen(light, 1.2))
        for x in (29, 32.5, 36):                            # Griffrillen
            painter.drawLine(QPointF(x * k, -3.6 * k), QPointF(x * k, 3.6 * k))
        painter.setPen(QPen(QColor(255, 255, 255, 110), 1))  # Glanzkante
        painter.drawLine(QPointF(40 * k, -2.6 * k), QPointF(60 * k, -2.6 * k))
        painter.setPen(QPen(edge, 1))
        painter.setBrush(body.darker(130))
        painter.drawRoundedRect(QRectF(63 * k, -3 * k, 5 * k, 6 * k), 1.2 * k, 1.2 * k)
        cable = QPainterPath(QPointF(68 * k, 0))
        cable.cubicTo(QPointF(80 * k, 0), QPointF(86 * k, 6 * k * sign),
                      QPointF(96 * k, 10 * k * sign))
        pen = QPen(body if role == "probe_plus" else edge if dark else body, 2.2 * k)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(cable)
        painter.restore()

        badge = t.map(QPointF(48 * k, 0))                   # +/− aufrecht auf dem Griff
        painter.save()
        font = QFont(painter.font())
        font.setPixelSize(round(11 * k))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(QRectF(badge.x() - 6, badge.y() - 7, 12, 14), Qt.AlignCenter, st["text"])
        painter.restore()
        return t.map(QPointF(70 * k, 0))

    @staticmethod
    def _paint_plug(painter, opening, angle, px_mm, role, dark):
        """4-mm-Bananenstecker in der Buchse, von der Öffnung nach außen, im Maßstab der
        Platine (`px_mm` Pixel je mm); liefert das Kabelende (für die Beschriftung)."""
        st = MARK_STYLE[role]
        body = _qcolor(st["color"])
        edge = QColor(235, 235, 235) if role == "probe_minus" and dark else body.darker(160)
        t = QTransform().translate(opening.x(), opening.y()).rotate(angle).scale(px_mm, px_mm)
        (lc, dc), (lb, db), (le, de) = PLUG_COLLAR_MM, PLUG_BODY_MM, PLUG_CAP_MM
        painter.save()
        painter.setTransform(t, True)
        pen = QPen(edge, 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(body.darker(120))                      # Bund
        painter.drawRoundedRect(QRectF(0, -dc / 2, lc, dc), 0.8, 0.8)
        painter.setBrush(body)                                  # Griff
        painter.drawRoundedRect(QRectF(lc, -db / 2, lb, db), 2, 2)
        light = QPen(QColor(255, 255, 255, 90 if role == "probe_minus" else 70), 0.5)
        painter.setPen(light)
        for x in (0.25, 0.35, 0.45):                            # Griffrillen
            painter.drawLine(QPointF(lc + x * lb, -db / 2 + 1), QPointF(lc + x * lb, db / 2 - 1))
        painter.setPen(pen)
        painter.setBrush(body.darker(130))                      # Endkappe
        painter.drawRoundedRect(QRectF(lc + lb, -de / 2, le, de), 0.8, 0.8)
        x = lc + lb + le
        cable = QPainterPath(QPointF(x, 0))
        cable.cubicTo(QPointF(x + 8, 0), QPointF(x + 12, 3), QPointF(x + 18, 6))
        cpen = QPen(body if role == "probe_plus" else edge if dark else body, PLUG_CABLE_MM)
        cpen.setCapStyle(Qt.RoundCap)
        painter.setPen(cpen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(cable)
        painter.restore()

        badge = t.map(QPointF(lc + 0.7 * lb, 0))                # +/− aufrecht auf dem Griff
        size = max(8, round(0.7 * db * px_mm))
        painter.save()
        font = QFont(painter.font())
        font.setPixelSize(size)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(QRectF(badge.x() - size, badge.y() - size, 2 * size, 2 * size),
                         Qt.AlignCenter, st["text"])
        painter.restore()
        return t.map(QPointF(x + 18, 6))

    @staticmethod
    def _paint_label(painter, anchor, text, role, taken):
        """Beschriftung als Plakette neben `anchor`; weicht anderen Plaketten aus."""
        font = QFont(painter.font())
        font.setPixelSize(LABEL_FONT_PX)
        font.setBold(True)
        fm = QFontMetricsF(font)
        w, h = fm.horizontalAdvance(text) + 10, fm.height() + 4
        g = LABEL_GAP_PX
        cands = [QRectF(anchor.center().x() - w / 2, anchor.top() - g - h, w, h),
                 QRectF(anchor.center().x() - w / 2, anchor.bottom() + g, w, h),
                 QRectF(anchor.right() + g, anchor.center().y() - h / 2, w, h),
                 QRectF(anchor.left() - g - w, anchor.center().y() - h / 2, w, h)]
        rect = next((r for r in cands if not any(r.intersects(o) for o in taken)), cands[0])
        taken.append(rect)
        st = MARK_STYLE[role]
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(_qcolor(st["color"], 235)))
        painter.drawRoundedRect(rect, h / 2, h / 2)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(rect, Qt.AlignCenter, text)
