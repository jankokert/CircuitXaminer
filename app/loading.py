"""loading.py - gemeinsamer Lade-/Fortschrittsbildschirm.

EINE Oberfläche für alle Fortschrittsanzeigen (wenig redundanter Code):

* Start-Splash beim Programmstart (`mode="splash"`): Firmenlogo (Branding, optional),
  App-Icon, Titel/Untertitel, dezente Platinen-Grafik, Statuszeile mit
  Live-Kommentar zu jedem geladenen Element, Fortschrittsbalken und ein
  Hinweis zur Urheberschaft/Bereitstellung.
* Aufbereiten/Neu-Import und Neu-Check (`mode="task"`): dieselbe Oberfläche,
  kompakt und modal über dem Hauptfenster.

Beide werden über dieselbe Methode gefüttert:
    scr.report("Rendere Blatt B3 …", 0.42)   # frac (0..1) treibt den Balken
    scr.report("Suche Bauteile …")           # frac=None -> unbestimmter Balken
    scr.finish()

Der `progress`-Callback des Runners (check_project.run) ruft genau
`report(msg, frac)`, sodass Start und Neu-Check exakt denselben Mechanismus
nutzen.
"""
import functools
import math

from PySide6.QtWidgets import (QWidget, QLabel, QProgressBar, QVBoxLayout,
                               QHBoxLayout, QApplication)
from PySide6.QtGui import (QPainter, QColor, QPen, QPixmap, QImage, QFont,
                           QPainterPath, QPainterPathStroker, QPolygonF,
                           QLinearGradient)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtCore import Qt, QRectF, QPointF

import appinfo

# --- feste Farben (bewusst hell, damit ein blaues Logo
#     kontrastreich sitzt - unabhängig vom Dark-Mode der App). ------------------
_BLUE = "#0B62AB"      # Blau des App-Icons
_BLUE2 = "#1A78C8"
_GREY = "#5B6672"
_INK = "#20303C"
_CARD = "#FFFFFF"
_BORDER = "#D7DFE7"
_TRACK = "#E6EEF6"     # Balken-Hintergrund

_RAD = 16              # Eckradius der Karte
_ACCENT = 6           # Höhe des blauen Akzentstreifens oben


# --- Platinen-Grafik: stilisierter Ausschnitt einer bestückten Leiterplatte -----
# Farben (bewusst blass: Hintergrundschmuck, nicht Inhalt)
_PCB_POUR = "#EBF2F9"   # Massefläche
_PCB_CU = "#D5E3F0"     # Leiterbahnen, Pads, Vias
_PCB_SILK = "#C2D2E2"   # Bestückungsdruck (Umrisse, Namen)

PCB_W, PCB_H = 320, 150  # Entwurfsraum der Szene (wird in die Zone skaliert)
PCB_CLEAR = 4            # Mindestabstand Kupfer ↔ fremdes Kupfer
PCB_VIA, PCB_DRILL = 4, 1.6     # Via: Außenradius, Bohrung
PCB_SPOKE = 3            # Breite der Thermal-Stege


def _pcb_scene():
    """Ein Stück Platine als reine Daten (keine Qt-Typen, testbar in
    tests/test_splash_pcb.py): SOIC-8 U1 mit Abblock-C C1, Widerstand R1,
    Stiftleiste J1, Testpunkt TP1, Signal- und Versorgungs-Vias und eine
    GND-Fläche mit Freistellung, Thermal-Pads und Stitching-Vias.

    Regeln, die der Test prüft: Bahnen nur unter 0°/45°/90°; jedes Bahnende
    und jeder Knick sitzt exakt auf einer Pad- bzw. Via-Mitte desselben Netzes
    oder auf der Massefläche; zwischen Kupfer verschiedener Netze mindestens
    PCB_CLEAR. Die parallelen Schrägen von SIG_A/SIG_B liegen auf x − y = c mit
    Δc = 10·√2 (Mittenabstand 10 auf Waagrechter und Schräge gleich).

    Rückgabe: dict mit
      traces  [(netz, breite, [(x, y), …])]
      pads    [(netz, x, y, b, h, form)]   form 'rect' | 'round' (b = h = Ø)
      vias    [(netz, x, y)]
      pour    (netz, [(x, y), …])            Polygon der Fläche
      thermal [(x, y, b, h)]                 Pads mit Thermal-Anschluss
      silk    [('rect', x0, y0, x1, y1) | ('dot', x, y, r) | ('text', x, y, s)]"""
    s2 = math.sqrt(2)
    ca = 85.0                   # SIG_A-Schräge: x − y = 85
    cb = ca - 10 * s2           # SIG_B parallel im Abstand 10
    traces = [
        ("SIG_A", 3, [(170, 55), (140, 55), (120, 35), (40, 35)]),
        ("SIG_B", 3, [(170, 65), (cb + 65, 65), (cb + 45, 45), (96, 45)]),
        ("SIG_B2", 3, [(80, 45), (70, 45), (60, 55), (40, 55)]),
        ("SIG_C", 3, [(170, 75), (150, 75), (135, 90), (112, 90)]),
        ("GND", 4, [(170, 85), (170, 112)]),
        ("VCC", 4, [(210, 55), (220, 55), (235, 40), (252, 40), (282, 40)]),
        ("OUT", 3, [(210, 85), (240, 85), (255, 100), (290, 100)]),
    ]
    pads = []
    u1 = {1: "SIG_A", 2: "SIG_B", 3: "SIG_C", 4: "GND",
          5: "OUT", 6: "NC6", 7: "NC7", 8: "VCC"}
    for pin, net in u1.items():               # SOIC-8: Raster 10, Reihen 40 auseinander
        left = pin <= 4
        yy = 55 + 10 * ((pin - 1) if left else (8 - pin))
        pads.append((net, 170 if left else 210, yy, 12, 6, "rect"))
    pads += [
        ("VCC", 252, 40, 10, 8, "rect"), ("GND", 252, 56, 10, 8, "rect"),   # C1
        ("SIG_B", 96, 45, 8, 8, "rect"), ("SIG_B2", 80, 45, 8, 8, "rect"),  # R1
        ("SIG_A", 40, 35, 11, 11, "rect"), ("SIG_B2", 40, 55, 11, 11, "round"),  # J1
        ("OUT", 290, 100, 12, 12, "round"),                                 # TP1
    ]
    drills = [(40, 35), (40, 55)]              # J1 bedrahtet
    vias = [("SIG_C", 112, 90), ("VCC", 282, 40)]
    vias += [("GND", vx, 126) for vx in (100, 130, 160, 200, 240, 270)]
    vias += [("GND", 296, 26), ("GND", 296, 70)]
    pour = ("GND", [(70, 142), (70, 122), (82, 110), (230, 110), (230, 24),
                    (242, 12), (306, 12), (312, 18), (312, 136), (306, 142)])
    thermal = [(252, 56, 10, 8)]
    silk = [
        ("rect", 179, 49, 201, 91), ("dot", 160, 47, 1.6), ("text", 190, 70, "U1"),
        ("rect", 30, 25, 50, 65), ("text", 40, 74, "J1"),
        ("text", 88, 58, "R1"), ("text", 268, 50, "C1"), ("text", 290, 116, "TP1"),
    ]
    return {"traces": traces, "pads": pads, "vias": vias, "drills": drills,
            "pour": pour, "thermal": thermal, "silk": silk}


def _stroke(pts, width):
    """Umriss eines Linienzugs der Breite `width` (runde Enden, spitze Knicke)."""
    path = QPainterPath(QPointF(*pts[0]))
    for pt in pts[1:]:
        path.lineTo(QPointF(*pt))
    st = QPainterPathStroker()
    st.setWidth(width)
    st.setCapStyle(Qt.RoundCap)
    st.setJoinStyle(Qt.MiterJoin)
    return st.createStroke(path).simplified()


def _grow(path, d):
    """`path` um `d` nach außen vergrößert (Freistellung)."""
    st = QPainterPathStroker()
    st.setWidth(2 * d)
    st.setJoinStyle(Qt.RoundJoin)
    return path.united(st.createStroke(path)).simplified()


@functools.lru_cache(maxsize=1)
def _pcb_paths():
    """(Massefläche, Kupfer) der Szene als QPainterPath, einmal gerechnet:
    Fläche = Polygon − Freistellung um fremdes Kupfer − Ring um Thermal-Pads
    + Thermal-Stege (selbst wieder freigestellt)."""
    sc = _pcb_scene()
    nets = {}

    def add(net, path):
        nets[net] = nets.get(net, QPainterPath()).united(path)

    for net, w, pts in sc["traces"]:
        add(net, _stroke(pts, w))
    for net, x, y, b, h, form in sc["pads"]:
        pp = QPainterPath()
        if form == "round":
            pp.addEllipse(QPointF(x, y), b / 2, h / 2)
        else:
            pp.addRoundedRect(QRectF(x - b / 2, y - h / 2, b, h), 1, 1)
        add(net, pp)
    for net, x, y in sc["vias"]:
        pp = QPainterPath()
        pp.addEllipse(QPointF(x, y), PCB_VIA, PCB_VIA)
        add(net, pp)
    pour_net, poly = sc["pour"]
    keep = QPainterPath()
    for net, path in nets.items():
        if net != pour_net:
            keep = keep.united(_grow(path, PCB_CLEAR))
    pour = QPainterPath()
    pour.addPolygon(QPolygonF([QPointF(*pt) for pt in poly]))
    pour.closeSubpath()
    spokes = QPainterPath()
    for x, y, b, h in sc["thermal"]:
        ring = QPainterPath()
        ring.addRect(QRectF(x - b / 2 - PCB_CLEAR, y - h / 2 - PCB_CLEAR,
                            b + 2 * PCB_CLEAR, h + 2 * PCB_CLEAR))
        pour = pour.subtracted(ring)
        spokes.addRect(QRectF(x - b / 2 - PCB_CLEAR - 1, y - PCB_SPOKE / 2,
                              b + 2 * PCB_CLEAR + 2, PCB_SPOKE))
        spokes.addRect(QRectF(x - PCB_SPOKE / 2, y - h / 2 - PCB_CLEAR - 1,
                              PCB_SPOKE, h + 2 * PCB_CLEAR + 2))
    pour = pour.subtracted(keep).united(spokes.subtracted(keep)).simplified()
    copper = QPainterPath()
    for path in nets.values():
        copper = copper.united(path)
    return pour, copper.simplified()


def render_icon(size):
    """Das App-Icon scharf in der gewünschten (logischen) Größe rendern — aus dem
    Vektor (icon.svg), skaliert mit dem DevicePixelRatio des Bildschirms, damit es
    auch auf HiDPI nicht verpixelt. Fallback: icon.png/.ico."""
    dpr = 1.0
    app = QApplication.instance()
    if app is not None and app.primaryScreen() is not None:
        dpr = app.primaryScreen().devicePixelRatio()
    px = max(1, int(round(size * dpr)))
    svg = appinfo.asset("icon.svg")
    if svg:
        img = QImage(px, px, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        pt = QPainter(img)
        pt.setRenderHint(QPainter.Antialiasing, True)
        QSvgRenderer(svg).render(pt)
        pt.end()
        pm = QPixmap.fromImage(img)
    else:
        src = appinfo.icon_path()
        pm = (QPixmap(src).scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
              if src else QPixmap())
    if not pm.isNull():
        pm.setDevicePixelRatio(dpr)
    return pm


class LoadingScreen(QWidget):
    def __init__(self, repo_dir=None, mode="splash", title=None, parent=None):
        super().__init__(parent)
        self.mode = mode
        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        if mode == "splash":
            flags |= Qt.SplashScreen
        else:
            flags |= Qt.Dialog
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        if mode == "task":
            self.setWindowModality(Qt.ApplicationModal)

        self._busy = False
        self._build(title)
        self.resize(640, 400) if mode == "splash" else self.resize(470, 176)

    # ------------------------------------------------------------------ Aufbau
    def _build(self, title):
        splash = self.mode == "splash"
        pad = 40 if splash else 26
        lay = QVBoxLayout(self)
        lay.setContentsMargins(pad, pad, pad, pad - (14 if splash else 6))
        lay.setSpacing(0)

        # Kopf: App-Icon + Titelblock
        head = QHBoxLayout()
        head.setSpacing(16 if splash else 12)
        ic = QLabel()
        pm = render_icon(64 if splash else 40)
        if not pm.isNull():
            ic.setPixmap(pm)
        head.addWidget(ic, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(2)
        name = QLabel(appinfo.APP_NAME)
        nf = QFont()
        nf.setPointSize(26 if splash else 15)
        nf.setWeight(QFont.DemiBold)
        name.setFont(nf)
        name.setStyleSheet(f"color:{_BLUE};")
        col.addWidget(name)
        sub = QLabel(appinfo.TAGLINE if splash else (title or "wird vorbereitet"))
        sub.setWordWrap(True)
        sub.setStyleSheet(f"color:{_GREY}; font-size:{'11' if splash else '10'}pt;")
        col.addWidget(sub)
        if splash:                                   # dezente Build-Kennung (Datum · Build · Commit)
            ver = QLabel(appinfo.VERSION_FULL)
            ver.setStyleSheet(f"color:{_GREY}; font-size:8pt;")
            col.addWidget(ver)
        head.addLayout(col, 1)
        lay.addLayout(head)

        lay.addStretch(1)

        # Statuszeile (Live-Kommentar) + Fortschrittsbalken
        self._status = QLabel("Startet …")
        self._status.setStyleSheet(f"color:{_INK}; font-size:{'11' if splash else '10'}pt;")
        self._status.setTextInteractionFlags(Qt.NoTextInteraction)
        lay.addWidget(self._status)
        lay.addSpacing(8)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(9)
        self.bar.setStyleSheet(
            f"QProgressBar{{border:none;background:{_TRACK};border-radius:4px;}}"
            f"QProgressBar::chunk{{background:{_BLUE};border-radius:4px;}}")
        lay.addWidget(self.bar)

        # Fußzeile nur im Splash: Urheberschaft + Logo (Branding, optional)
        if splash:
            lay.addSpacing(16)
            foot = QHBoxLayout()
            foot.setSpacing(12)
            own = QLabel(appinfo.OWNERSHIP_SHORT)
            own.setWordWrap(True)
            own.setStyleSheet(f"color:{_GREY}; font-size:8pt;")
            foot.addWidget(own, 1, Qt.AlignVCenter)
            lp = appinfo.logo_path()
            if lp:
                logo = QLabel()
                logo.setPixmap(QPixmap(lp).scaledToHeight(26, Qt.SmoothTransformation))
                foot.addWidget(logo, 0, Qt.AlignVCenter | Qt.AlignRight)
            lay.addLayout(foot)

    # ---------------------------------------------------------------- Zeichnen
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect().adjusted(0, 0, -1, -1))
        card = QPainterPath()
        card.addRoundedRect(r, _RAD, _RAD)
        p.fillPath(card, QColor(_CARD))

        p.save()                                     # Platinen-Grafik in die Karte clippen
        p.setClipPath(card)
        # Grafik in eine freie Zone legen (rechts, oberhalb von Statuszeile/Balken),
        # damit nichts mit dem Fortschrittsbalken kollidiert.
        # Splash: Streifen zwischen Kopf (bis y ≈ 125) und Statuszeile (ab y ≈ 315).
        if self.mode == "splash":
            box = QRectF(r.right() - 40 - PCB_W, r.top() + 145, PCB_W, PCB_H)
        else:
            box = QRectF(r.right() - 20 - 0.4 * PCB_W, r.top() + 40,
                         0.4 * PCB_W, 0.4 * PCB_H)
        self._paint_traces(p, box)
        # blauer Akzentstreifen oben (Ecken folgen der Karte durch den Clip)
        grad = QLinearGradient(r.left(), 0, r.right(), 0)
        grad.setColorAt(0.0, QColor(_BLUE))
        grad.setColorAt(1.0, QColor(_BLUE2))
        p.fillRect(QRectF(r.left(), r.top(), r.width(), _ACCENT), grad)
        p.restore()

        p.setPen(QPen(QColor(_BORDER), 1))           # Rahmen
        p.drawPath(card)
        p.end()

    def _paint_traces(self, p, box):
        """Platinen-Ausschnitt (`_pcb_scene`) in die garantiert freie Zone `box`
        skaliert — kollidiert nie mit Kopf, Statuszeile oder Balken."""
        sc = box.width() / PCB_W
        pour, copper = _pcb_paths()
        scene = _pcb_scene()
        p.save()
        p.translate(box.topLeft())
        p.scale(sc, sc)
        p.setPen(Qt.NoPen)
        p.fillPath(pour, QColor(_PCB_POUR))
        p.fillPath(copper, QColor(_PCB_CU))
        p.setBrush(QColor(_CARD))                    # Bohrungen
        for _net, vx, vy in scene["vias"]:
            p.drawEllipse(QPointF(vx, vy), PCB_DRILL, PCB_DRILL)
        for dx, dy in scene["drills"]:
            p.drawEllipse(QPointF(dx, dy), 2.2, 2.2)
        silk = QColor(_PCB_SILK)                     # Bestückungsdruck
        font = QFont()
        font.setPixelSize(7)
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        for item in scene["silk"]:
            kind = item[0]
            if kind == "rect":
                p.setPen(QPen(silk, 1))
                p.setBrush(Qt.NoBrush)
                p.drawRect(QRectF(QPointF(*item[1:3]), QPointF(*item[3:5])))
            elif kind == "dot":
                p.setPen(Qt.NoPen)
                p.setBrush(silk)
                p.drawEllipse(QPointF(item[1], item[2]), item[3], item[3])
            elif kind == "text" and sc >= 0.7:       # klein skaliert unleserlich
                p.setPen(silk)
                p.drawText(QRectF(item[1] - 15, item[2] - 5, 30, 10),
                           Qt.AlignCenter, item[3])
        p.restore()

    # --------------------------------------------------------------- Steuerung
    def _center(self):
        if self.mode == "task" and self.parent() is not None:
            g = self.parent().frameGeometry()
        else:
            scr = QApplication.primaryScreen()
            g = scr.availableGeometry() if scr else self.frameGeometry()
        self.move(g.center().x() - self.width() // 2,
                  g.center().y() - self.height() // 2)

    def showEvent(self, ev):
        self._center()
        super().showEvent(ev)

    def report(self, msg, frac=None):
        """Statuszeile + Balken aktualisieren und die Ereignisschleife pumpen.
        frac None -> unbestimmter (laufender) Balken; 0..1 -> bestimmter Wert."""
        if msg is not None:
            self._status.setText(str(msg))
        if frac is None:
            if not self._busy:
                self.bar.setRange(0, 0)              # Busy-Animation
                self._busy = True
        else:
            if self._busy:
                self.bar.setRange(0, 1000)
                self._busy = False
            self.bar.setValue(max(0, min(1000, int(frac * 1000))))
        QApplication.processEvents()

    def finish(self):
        self.close()
        self.deleteLater()
