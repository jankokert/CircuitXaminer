"""
new_project.py - Assistent "Neues Projekt" (Import-Wizard).

Legt ein Projekt an, ohne dass man die Projektdatei kennen muss. Der Assistent führt
durch die Entscheidungen, erklärt sie und lässt jede NICHT zwingende Angabe aus:

  1 Willkommen      was das Programm tut, was es dafür braucht
  2 Schaltplan-Import  Typ der Schaltplan-Datei (Pulsonix · EDIF · Altium-/KiCad-Projekt)
                    und die Datei selbst
  3 Projekt         Name, Beschreibung, Library, Speicherort des xaminer-Ordners
    (Plugins)       Seiten der Plugins (Haken `wizard` in app/plugins.py)
  4 Attribut-Report nur beim EDIF: BOM-/Attribut-CSV, erklärt die erwarteten Spalten
                    (Pulsonix/Altium/KiCad tragen Bestückung und Attribute selbst)
  5 Erkennung       Schnell-Probe (project_probe): Blätter, Bauteile und die ICs mit
                    hinterlegtem Wissen -> ankreuzen = `instances:` im Manifest
  6 MCU-Pinning     nur wenn eine MCU erkannt wurde: Pin-Konfiguration aus dem Werkzeug
                    des Herstellers (pinmap.TOOLS, z.B. STM32CubeMX .ioc)
  7 Stecker aus Einzel-Pins  nur wenn einpolige Stecker-Bauteile sich gruppieren lassen
                    (connector_groups.candidates): je Gruppe bestätigen
  8 Abschluss       welche Prüfungen mit den gemachten Angaben laufen - und welche ruhen

Die Reihenfolge steht in `NewProjectWizard.order`; eine Seite entfällt, wenn
`NewProjectWizard._skipped` sie nennt (in der Schrittliste durchgestrichen). Die
Steckerbelegung (Belegungsliste je Stecker) fragt der Assistent bewusst nicht ab — sie
ist zu speziell für den Einstieg und wird im Panel „Konfiguration“ des Steckers gepflegt.

Zwingend sind nur Schaltplan + Speicherort; alles andere ist nachtragbar (Datei-Menü
"Projekt-Pfade ändern …", Navigator/Eigenschaften-Panel). Der Assistent führt KEINEN
vollständigen Lauf aus - das macht danach `check_project.run` mit dem üblichen
Fortschritts-Splash. Hier läuft nur die leichtgewichtige Probe in einem Thread.

Die Grafiken sind gezeichnet (QPainter, reine Palettenfarben) - kein Bitmap im Repo,
und sie tragen hell wie dunkel (siehe theme.py).
"""
import datetime
import html
import os

from PySide6.QtCore import Qt, QThread, Signal, QSize, QRectF, QPointF
from PySide6.QtGui import QFont, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog,
                               QFileDialog, QFormLayout, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox,
                               QProgressBar, QPushButton,
                               QSizePolicy, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget, QWizard, QWizardPage)

import paths
import part_pattern
import connector_group_config
import connector_group_dialog
import pinmap
import plugins
import project_probe
import schematic_source
from project_file import PROJECT_FILE, manifest_path

# Seiten-IDs des Kerns; Plugin-Seiten bekommen IDs ab P_PLUGIN und stehen hinter „Projekt“.
(P_WELCOME, P_SOURCE, P_PROJECT, P_BOM, P_PROBE, P_IOC, P_CGROUP, P_SUMMARY) = range(8)
P_PLUGIN = 100

STEP_TITLES = {P_WELCOME: "Willkommen", P_SOURCE: "Schaltplan-Import", P_PROJECT: "Projekt",
               P_BOM: "Attribut-Report", P_PROBE: "Erkennung",
               P_IOC: "MCU-Pinning", P_CGROUP: "Stecker aus Einzel-Pins",
               P_SUMMARY: "Abschluss"}

# Kacheln der Schaltplan-Typen. Schlüssel, Name, Dateifilter und Verfügbarkeit stehen
# zentral in schematic_source.TYPES; hier nur, wie der Assistent sie zeigt und erklärt.
SOURCE_UI = {
    "pulsonix": {"glyph": "PLX",
                 "text": "Die Pulsonix-Datei wird direkt gelesen. Sie enthält auch Bestückung "
                         "(Varianten), Testpunkte und Attribute."},
    "edif": {"glyph": "EDF",
             "text": "EDIF-Export aus dem CAD. Bestückung und Testpunkt-Nummern fehlen darin; "
                     "die liefert optional ein Attribut-Report."},
    "altium": {"glyph": "ALT",
               "text": "Das Altium-Projekt (.PrjPCB) wird gelesen, mit allen Blättern. Es "
                       "enthält auch Bestückung (Varianten) und Attribute."},
    "kicad": {"glyph": "KIC",
              "text": "Das KiCad-Projekt (.kicad_pro) wird gelesen, mit allen Blättern und den "
                      "darin eingebetteten Symbolen. Es enthält auch Felder und Bestückung (DNP)."},
}
SOURCES = [{"key": k, "title": t["label"], "filter": t["filter"] + ";;Alle Dateien (*)",
            **SOURCE_UI[k]} for k, t in schematic_source.TYPES.items()]

# Spalten des Pulsonix-Attribut-Reports (siehe merge_report.py) — so erklärt sie die
# BOM-Seite. (Spaltenname, Bedeutung)
BOM_COLUMNS = [
    ("Component Name", "RefDes des Bauteils (C21, X1, …), Testpunkte als TP&lt;n&gt;"),
    ("Part-ID", "Bibliotheks-Part — Brücke zum Parameterwissen"),
    ("Value", "Bauteilwert; bei Testpunkten der <b>Netzname</b> (LINE_P, /RESET_SENSOR)"),
    ("Description", "Klartext-Beschreibung"),
    ("Footprint", "Gehäuse/Landmuster"),
]


# --------------------------------------------------------------------------- Grafik

class Figure(QWidget):
    """Gezeichnete Seiten-Illustration. Nur Palettenfarben (hell/dunkel tragfähig),
    `kind` wählt das Motiv."""

    def __init__(self, kind, height=120, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def _colors(self):
        pal = self.palette()
        return (pal.color(QPalette.WindowText), pal.color(QPalette.Mid),
                pal.color(QPalette.Highlight), pal.color(QPalette.Base))

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fg, mid, hl, base = self._colors()
        w, h = self.width(), self.height()
        {"flow": self._flow, "checks": self._checks}.get(
            self.kind, self._flow)(p, w, h, fg, mid, hl, base)
        p.end()

    # -- Motive ----------------------------------------------------------------
    def _box(self, p, r, label, fg, mid, hl, base, accent=False):
        p.setPen(QPen(hl if accent else mid, 1.6))
        p.setBrush(base)
        p.drawRoundedRect(r, 8, 8)
        p.setPen(QPen(fg, 1))
        f = p.font()
        f.setPointSizeF(max(7.5, f.pointSizeF() - 0.5))
        p.setFont(f)
        p.drawText(r.adjusted(6, 0, -6, -6), Qt.AlignHCenter | Qt.AlignBottom, label)

    def _arrow(self, p, x0, x1, y, col):
        p.setPen(QPen(col, 1.6))
        p.drawLine(QPointF(x0, y), QPointF(x1 - 6, y))
        path = QPainterPath(QPointF(x1, y))
        path.lineTo(QPointF(x1 - 7, y - 4))
        path.lineTo(QPointF(x1 - 7, y + 4))
        path.closeSubpath()
        p.setBrush(col)
        p.setPen(Qt.NoPen)
        p.drawPath(path)

    def _flow(self, p, w, h, fg, mid, hl, base):
        """Schaltplan -> Modell -> Prüfung."""
        bw, bh = min(150, (w - 100) / 3.0), h - 24
        gap = (w - 3 * bw) / 4.0
        ys = 12
        rects = [QRectF(gap + i * (bw + gap), ys, bw, bh) for i in range(3)]
        labels = ["Schaltplan (CAD)", "Netz- & Blockmodell", "Prüfung & Nachweis"]
        for i, r in enumerate(rects):
            self._box(p, r, labels[i], fg, mid, hl, base, accent=(i == 2))
            inner = QRectF(r.x() + 12, r.y() + 10, r.width() - 24, r.height() - 34)
            [self._glyph_sheet, self._glyph_graph, self._glyph_check][i](p, inner, fg, mid, hl)
        for i in range(2):
            self._arrow(p, rects[i].right() + 6, rects[i + 1].left() - 6, ys + bh / 2 - 6, mid)

    def _glyph_sheet(self, p, r, fg, mid, hl):
        p.setPen(QPen(mid, 1.3))
        p.setBrush(Qt.NoBrush)
        y = r.center().y()
        p.drawLine(QPointF(r.left(), y), QPointF(r.left() + r.width() * 0.3, y))
        p.drawRect(QRectF(r.left() + r.width() * 0.3, y - 6, r.width() * 0.22, 12))
        p.drawLine(QPointF(r.left() + r.width() * 0.52, y), QPointF(r.right(), y))
        p.drawLine(QPointF(r.right() - 1, y), QPointF(r.right() - 1, y + 9))
        p.setPen(QPen(fg, 1.3))
        p.drawLine(QPointF(r.right() - 6, y + 9), QPointF(r.right() + 4, y + 9))

    def _glyph_graph(self, p, r, fg, mid, hl):
        pts = [QPointF(r.left() + 6, r.center().y() + 8),
               QPointF(r.center().x(), r.top() + 4),
               QPointF(r.right() - 6, r.center().y() + 8)]
        p.setPen(QPen(mid, 1.3))
        p.drawLine(pts[0], pts[1])
        p.drawLine(pts[1], pts[2])
        p.drawLine(pts[0], pts[2])
        p.setBrush(hl)
        p.setPen(Qt.NoPen)
        for pt in pts:
            p.drawEllipse(pt, 3.4, 3.4)

    def _glyph_check(self, p, r, fg, mid, hl):
        p.setPen(QPen(hl, 2.2))
        c = r.center()
        p.drawLine(QPointF(c.x() - 9, c.y()), QPointF(c.x() - 3, c.y() + 6))
        p.drawLine(QPointF(c.x() - 3, c.y() + 6), QPointF(c.x() + 10, c.y() - 7))

    def _checks(self, p, w, h, fg, mid, hl, base):
        """Prüfliste mit Haken."""
        r = QRectF(w / 2 - 110, 8, 220, h - 16)
        p.setPen(QPen(mid, 1.6)); p.setBrush(base)
        p.drawRoundedRect(r, 8, 8)
        y = r.top() + 18
        for i in range(4):
            p.setPen(QPen(hl if i < 3 else mid, 2.0))
            p.drawLine(QPointF(r.left() + 16, y), QPointF(r.left() + 21, y + 5))
            p.drawLine(QPointF(r.left() + 21, y + 5), QPointF(r.left() + 31, y - 6))
            p.setPen(QPen(mid if i < 3 else mid.darker(110), 3.0, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(r.left() + 44, y + 1), QPointF(r.right() - 18 - (i * 22), y + 1))
            y += (r.height() - 30) / 3.0


class SourceCard(QFrame):
    """Anklickbare Kachel für einen Schaltplan-Typ: Symbol + Name. Die
    Erklärung steht nicht in der Kachel, sondern einmal unter der Reihe (SourcePage) —
    so bleiben die Kacheln schmal und überlappen sich nicht."""

    clicked = Signal(str)

    def __init__(self, spec, parent=None):
        super().__init__(parent)
        self.spec = spec
        self.key = spec["key"]
        self._selected = False
        self.setFrameShape(QFrame.StyledPanel)
        # Ignored: Breite allein aus dem Stretch -> alle Kacheln gleich breit
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(110)
        self.setCursor(Qt.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)
        lay.addWidget(_Glyph(spec["glyph"]), 0, Qt.AlignHCenter)
        t = QLabel(f"<b>{spec['title']}</b>")
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("color: palette(text);")
        lay.addWidget(t)
        self._restyle()

    def set_selected(self, on):
        self._selected = bool(on)
        self._restyle()

    def _restyle(self):
        if self._selected:
            self.setStyleSheet("SourceCard { border: 2px solid palette(highlight);"
                               "border-radius: 8px; background: palette(base); }")
        else:
            self.setStyleSheet("SourceCard { border: 1px solid palette(mid);"
                               "border-radius: 8px; background: palette(base); }")

    def mousePressEvent(self, ev):
        self.clicked.emit(self.key)
        super().mousePressEvent(ev)


class _Glyph(QWidget):
    """Kleines Dateisymbol mit Kürzel (EDF/SCH/PDF) — gezeichnet, palettentreu."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.text = text
        self.setFixedSize(QSize(34, 40))

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        col = pal.color(QPalette.Highlight)
        fold = 9
        path = QPainterPath(QPointF(2, 2))
        path.lineTo(self.width() - 2 - fold, 2)
        path.lineTo(self.width() - 2, 2 + fold)
        path.lineTo(self.width() - 2, self.height() - 2)
        path.lineTo(2, self.height() - 2)
        path.closeSubpath()
        p.setPen(QPen(col, 1.5))
        p.setBrush(pal.color(QPalette.Base))
        p.drawPath(path)
        p.drawLine(QPointF(self.width() - 2 - fold, 2), QPointF(self.width() - 2 - fold, 2 + fold))
        p.drawLine(QPointF(self.width() - 2 - fold, 2 + fold), QPointF(self.width() - 2, 2 + fold))
        f = QFont(p.font()); f.setPointSizeF(7.0); f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(col, 1))
        p.drawText(self.rect().adjusted(0, 8, 0, -4), Qt.AlignCenter, self.text)
        p.end()


class StepList(QWidget):
    """Schrittliste links im Assistenten (QWizard-Seitenwidget); `steps` = [(ID, Name)]
    in der Reihenfolge des Assistenten."""

    def __init__(self, steps, parent=None):
        super().__init__(parent)
        self.setFixedWidth(178)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 14, 6, 10)
        lay.setSpacing(7)
        title = QLabel("<b>Neues Projekt</b>")
        lay.addWidget(title)
        lay.addSpacing(6)
        self._labels = {}
        self._steps = list(steps)
        for pid, name in self._steps:
            lab = QLabel(name)
            lab.setWordWrap(True)
            self._labels[pid] = lab
            lay.addWidget(lab)
        lay.addStretch(1)
        self.set_current(P_WELCOME)

    def set_current(self, pid, skipped=()):
        for p, name in self._steps:
            lab = self._labels[p]
            if p == pid:
                lab.setText(f"<b>▸ {name}</b>")
                lab.setStyleSheet("")
            elif p in skipped:
                lab.setText(f"<span style='text-decoration: line-through;'>&nbsp;&nbsp;{name}</span>")
                lab.setStyleSheet("color: palette(mid);")
            else:
                lab.setText(f"<span>&nbsp;&nbsp;{name}</span>")
                lab.setStyleSheet("color: palette(mid);")


# --------------------------------------------------------------------------- Bausteine

class FileRow(QWidget):
    """Zeile 'Pfad + Durchsuchen …' für eine einzelne Datei."""

    changed = Signal()

    def __init__(self, caption, file_filter, placeholder="", parent=None):
        super().__init__(parent)
        self.caption = caption
        self.file_filter = file_filter
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder or "keine Datei gewählt")
        self.edit.textChanged.connect(self.changed)
        lay.addWidget(self.edit, 1)
        btn = QPushButton("Durchsuchen …")
        btn.clicked.connect(self._browse)
        lay.addWidget(btn)

    def _browse(self):
        start = os.path.dirname(self.edit.text()) or ""
        p, _ = QFileDialog.getOpenFileName(self, self.caption, start, self.file_filter)
        if p:
            self.edit.setText(os.path.normpath(p))

    def path(self):
        return self.edit.text().strip()

    def set_path(self, p):
        self.edit.setText(p or "")


TEXT_PT = 1.0          # Aufschlag auf die Systemschrift für Erklärungstexte


def _grow(widget, delta=TEXT_PT):
    """Schrift eines Widgets etwas vergrößern. Nur bei Punktgrößen — manche
    Plattform-Fonts sind in Pixeln definiert (pointSizeF() == -1)."""
    f = widget.font()
    if f.pointSizeF() > 0:
        f.setPointSizeF(f.pointSizeF() + delta)
        widget.setFont(f)
    return widget


def info_label(text):
    """Erklärender Fließtext: volle Textfarbe (nicht gemutet — grau auf grau liest
    sich schlecht) und eine Spur größer als die Systemschrift. `palette(text)` statt
    einer festen Farbe, damit der Text im dunklen Design weiß wird (siehe theme.py)."""
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setTextFormat(Qt.RichText)
    lab.setStyleSheet("color: palette(text);")
    return _grow(lab)


def optional_hint(text="Dieser Schritt ist <b>optional</b> — mit ›Weiter‹ überspringen "
                       "und später im Projekt nachtragen."):
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setTextFormat(Qt.RichText)
    lab.setStyleSheet("border: 1px solid palette(mid); border-radius: 6px; padding: 6px;"
                      "color: palette(text);")
    return _grow(lab)


# --------------------------------------------------------------------------- Seiten

class WelcomePage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Willkommen")
        self.setSubTitle("Was CircuitXaminer aus einem Schaltplan macht — und was es dafür braucht.")
        lay = QVBoxLayout(self)
        lay.addWidget(Figure("flow", 132))
        lay.addWidget(info_label(
            "CircuitXaminer liest den <b>Schaltplan</b> ein, baut daraus ein "
            "Netz- und Blockmodell und gleicht es gegen den <b>Design-Intent</b> ab — also "
            "gegen das, was du an Betriebsart, Beschaltung und Grenzwerten festgelegt hast. "
            "Was nicht zusammenpasst, wird als Befund gemeldet und im Schaltplan angesprungen."))
        lay.addSpacing(6)
        lay.addWidget(QLabel("<b>Dafür brauchst du</b>"))
        lay.addWidget(info_label(
            "• <b>zwingend</b>: den Schaltplan (Altium, KiCad, Pulsonix oder EDIF) und einen "
            "Ordner, in dem das Projekt liegen darf<br>"
            "• <b>optional</b>: die Pin-Konfiguration des Mikrocontrollers aus dem Werkzeug "
            f"des Herstellers ({pinmap.tools_text()}) und beim EDIF einen Attribut-Report "
            "(Bestückung, Testpunkte)"))
        lay.addStretch(1)
        lay.addWidget(info_label(
            "Alles außer Schaltplan und Speicherort lässt sich überspringen und später "
            "nachtragen — der Assistent bleibt an keiner Stelle stehen."))



class SourcePage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Schaltplan-Import")
        self.setSubTitle("Aus welchem CAD stammt der Schaltplan?")
        self._key = None
        lay = QVBoxLayout(self)
        cards = QHBoxLayout()
        cards.setSpacing(8)
        self.cards = []
        for spec in SOURCES:
            c = SourceCard(spec)
            c.clicked.connect(self._pick)
            cards.addWidget(c, 1)
            self.cards.append(c)
        lay.addLayout(cards)
        lay.addSpacing(6)
        self.about = info_label("")                        # Erklärung zum gewählten Typ
        lay.addWidget(self.about)

        lay.addSpacing(10)
        self.file_row = FileRow("Schaltplan-Datei wählen", SOURCES[0]["filter"])
        self.file_row.changed.connect(self.completeChanged)
        form = QFormLayout()
        form.addRow("Datei:", self.file_row)
        lay.addLayout(form)
        lay.addWidget(info_label(
            "Die Datei enthält alle Blätter und bleibt, wo sie ist — das Projekt verweist "
            "nur darauf und importiert neu, wenn sie sich ändert."))
        lay.addStretch(1)

    def initializePage(self):
        if self._key is None:
            self._pick(SOURCES[0]["key"])

    def _pick(self, key):
        self._key = key
        for c in self.cards:
            c.set_selected(c.key == key)
        spec = next(s for s in SOURCES if s["key"] == key)
        self.about.setText(spec["text"])
        self.file_row.file_filter = spec["filter"]
        self.completeChanged.emit()

    def isComplete(self):
        return bool(self._key) and os.path.isfile(self.file_row.path())

    def validatePage(self):
        st = self.wizard().state
        st["source_kind"] = self._key
        st["source_path"] = os.path.abspath(self.file_row.path())
        return True



class ProjectPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Projekt")
        self.setSubTitle("Nach welchen Konventionen wird gelesen — und wo liegt das Projekt?")
        self._auto_name = self._auto_folder = ""           # zuletzt VORGESCHLAGENE Werte
        self._libs = []
        lay = QVBoxLayout(self)
        form = QFormLayout()
        # Die Library steht OBEN: sie entscheidet, wie der Schaltplan überhaupt gelesen
        # wird (Bauteilklassen, ignorierte Symbole, Kennwerte im Namen).
        self.lib = QComboBox()                             # Eintrag = nur der Kurzname;
        self.lib.currentIndexChanged.connect(self._lib_changed)   # Details im Panel darunter
        form.addRow("Library:", self.lib)
        self.name = QLineEdit()
        self.name.textChanged.connect(self.completeChanged)
        form.addRow("Projektname:", self.name)
        self.desc = QLineEdit()
        self.desc.setPlaceholderText("kurze Beschreibung (optional)")
        form.addRow("Beschreibung:", self.desc)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        self.folder = QLineEdit()
        self.folder.textChanged.connect(self.completeChanged)
        rl.addWidget(self.folder, 1)
        btn = QPushButton("Durchsuchen …")
        btn.clicked.connect(self._browse)
        rl.addWidget(btn)
        form.addRow("Projektordner:", row)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        self.datasheets = QLineEdit()
        self.datasheets.setPlaceholderText("optional, z.B. Datenblatt-Ordner im Projektarchiv")
        rl.addWidget(self.datasheets, 1)
        btn = QPushButton("Durchsuchen …")
        btn.clicked.connect(self._browse_datasheets)
        rl.addWidget(btn)
        form.addRow("Datenblätter (Team):", row)
        lay.addLayout(form)
        lay.addSpacing(6)
        lay.addWidget(QLabel("<b>Was diese Library festlegt</b>"))
        self.lib_info = info_label("")
        self.lib_info.setStyleSheet("color: palette(text); border: 1px solid palette(mid);"
                                    "border-radius: 6px; padding: 6px;")
        lay.addWidget(self.lib_info)
        lay.addWidget(info_label(
            "Die Library beschreibt, wie derselbe Schaltplan zu lesen ist: welche "
            "RefDes-Präfixe welcher Bauteilklasse entsprechen, welche Symbole reine "
            "Layout-Hilfen sind und wie generische Teile ihren Wert im Namen tragen. "
            "Deshalb steht sie vor allem anderen. Mehrere Projekte können sich eine "
            "Library teilen."))
        lay.addSpacing(4)
        lay.addWidget(info_label(
            "Der <b>Projektordner</b> (üblich: <tt>xaminer</tt> neben dem Schaltplan) enthält "
            f"nur das Manifest <tt>{PROJECT_FILE}</tt> und die erzeugten Ergebnisse — Importe, "
            "Renderings und Reports. Deine Eingabedateien werden nicht kopiert oder verändert. "
            "Das <b>Team-Verzeichnis</b> der Datenblätter (ein Ordner je Bauteilgruppe) "
            "durchsucht die App vor ihrem eigenen Cache."))
        lay.addStretch(1)

    def _lib_changed(self, _i=0):
        """Info-Panel auf die gewählte Library umschalten (die lange Beschreibung gehört
        hierher, nicht in den Dropdown-Eintrag)."""
        lib = self.lib.currentData()
        spec = next((l for l in self._libs if l["rel"] == lib), None)
        if spec is None:
            self.lib_info.setText("—")
            return
        extra = [ln for part in plugins.wizard_parts()
                 if hasattr(part, "library_lines") for ln in part.library_lines(spec["conv"])]
        bits = [f"{spec['description']}" if spec["description"] else "",
                "<br>" + "".join(f"<br>{ln}" for ln in extra),
                f"<br>• <b>Bauteilklassen:</b> {spec['n_prefixes']} RefDes-Präfixe"
                + (f" nach {spec['standard']}" if spec.get("standard") else "")
                + (f" ({spec['prefixes']} …)" if spec["prefixes"] else ""),
                (f"<br>• <b>Ignorierte Symbole:</b> <tt>{spec['ignore']}</tt>"
                 if spec["ignore"] else "")]
        self.lib_info.setText("".join(b for b in bits if b))

    def initializePage(self):
        # Vorschläge aus der Quelldatei ableiten — aber nur, solange der Nutzer sie
        # nicht selbst angefasst hat (sonst überschriebe ein Schritt zurück seine Eingabe).
        st = self.wizard().state
        src = st.get("source_path") or ""
        name = os.path.splitext(os.path.basename(src))[0] or "Projekt"
        folder = os.path.join(os.path.dirname(src), "xaminer") if src else ""
        if self.name.text() in ("", self._auto_name):
            self.name.setText(name)
            self._auto_name = name
        if folder and self.folder.text() in ("", self._auto_folder):
            self.folder.setText(folder)
            self._auto_folder = folder
        if self.lib.count() == 0:
            self._libs = libraries()
            for spec in self._libs:
                self.lib.addItem(spec["name"], spec["rel"])
                self.lib.setItemData(self.lib.count() - 1, spec["description"], Qt.ToolTipRole)
            if self.lib.count() == 0:                      # keine Library-Konvention gefunden
                fallback = "knowledge/customers/default_conventions.json"
                self._libs = [{"rel": fallback, "name": fallback, "description": "",
                               "n_prefixes": 0, "prefixes": "", "ignore": "", "conv": {}}]
                self.lib.addItem(fallback, fallback)
            self._lib_changed()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Projektordner wählen",
                                             self.folder.text() or "")
        if d:
            self.folder.setText(os.path.normpath(d))

    def _browse_datasheets(self):
        d = QFileDialog.getExistingDirectory(self, "Team-Verzeichnis der Datenblätter wählen",
                                             self.datasheets.text() or self.folder.text() or "")
        if d:
            self.datasheets.setText(os.path.normpath(d))

    def isComplete(self):
        return bool(self.name.text().strip()) and bool(self.folder.text().strip())

    def validatePage(self):
        st = self.wizard().state
        folder = os.path.abspath(self.folder.text().strip())
        yml = manifest_path(folder)
        if os.path.isfile(yml):
            ans = QMessageBox.question(
                self, "Projekt vorhanden",
                f"In diesem Ordner liegt bereits ein Projekt:\n\n{yml}\n\n"
                "Soll das Manifest überschrieben werden? Erzeugte Ergebnisse "
                "(Importe, Renderings, Reports) bleiben liegen.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return False
        st["name"] = self.name.text().strip()
        st["description"] = self.desc.text().strip()
        st["conventions"] = self.lib.currentData()
        spec = next((l for l in self._libs if l["rel"] == st["conventions"]), None)
        st["conv"] = (spec or {}).get("conv") or {}        # für Plugin-Seiten
        st["xaminer_dir"] = folder
        st["datasheets_dir"] = self.datasheets.text().strip()
        return True


class BomPage(QWizardPage):
    """Attribut-Report — nur beim EDIF: die übrigen Schaltpläne enthalten Bestückung und
    Attribute selbst, dort entfällt die Seite."""
    def __init__(self):
        super().__init__()
        self.setTitle("Attribut-Report (BOM)")
        lay = QVBoxLayout(self)
        self.head = info_label("")
        lay.addWidget(self.head)
        self.hint = optional_hint()
        lay.addWidget(self.hint)
        lay.addSpacing(6)
        self.file_row = FileRow("Attribut-Report wählen", "CSV (*.csv);;Alle Dateien (*)")
        self.file_row.changed.connect(self.completeChanged)
        form = QFormLayout()
        form.addRow("CSV-Datei:", self.file_row)
        lay.addLayout(form)
        lay.addSpacing(8)
        lay.addWidget(QLabel("<b>Erwartete Spalten</b> (Kopfzeile, Reihenfolge egal)"))
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        cols = BOM_COLUMNS + [c for part in plugins.wizard_parts()
                              for c in getattr(part, "bom_columns", [])]
        for r, (col, mean) in enumerate(cols):
            k = QLabel(f"<tt><b>{col}</b></tt>")
            k.setTextFormat(Qt.RichText)
            grid.addWidget(k, r, 0, Qt.AlignTop)
            grid.addWidget(info_label(mean), r, 1)
        lay.addLayout(grid)
        lay.addStretch(1)

    def initializePage(self):
        self.setSubTitle("Optional — ergänzt, was im EDIF-Export fehlt.")
        self.head.setText(
            "Der EDIF-Export enthält weder die Bestückung noch die Nummern der Testpunkte. "
            "Ein tabellarischer Attribut-Report aus dem CAD liefert beides: fehlt ein "
            "Bauteil im Report, gilt es als nicht bestückt."
            + "".join(part.bom_note(self.wizard().state) for part in plugins.wizard_parts()
                      if hasattr(part, "bom_note")))
        self.hint.setText(
            "Ohne Report gilt jedes Bauteil als bestückt. Nachtragen jederzeit über "
            "<i>Datei ▸ Projekt-Pfade ändern</i>.")

    def validatePage(self):
        p = self.file_row.path()
        self.wizard().state["bom_path"] = os.path.abspath(p) if p else None
        return True


class ProbeWorker(QThread):
    """Schnell-Probe im Hintergrund — die GUI bleibt bedienbar."""
    progressed = Signal(str, float)
    finished_probe = Signal(dict)

    def __init__(self, kind, path, conv, parent=None):
        super().__init__(parent)
        self.kind, self.path, self.conv = kind, path, conv

    def run(self):
        res = project_probe.probe(
            self.kind, self.path, conv_path=self.conv,
            progress=lambda m, f=None: self.progressed.emit(m, f if f is not None else -1.0))
        self.finished_probe.emit(res)


class ProbePage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Das steckt drin")
        self.setSubTitle("Kurzer Blick in den Schaltplan — noch ohne vollständigen Import.")
        self._worker = None
        self._done = False
        lay = QVBoxLayout(self)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        lay.addWidget(self.bar)
        self.status = QLabel("…")
        self.status.setStyleSheet("color: palette(text);")
        lay.addWidget(self.status)

        self.summary = QLabel("")
        self.summary.setTextFormat(Qt.RichText)
        self.summary.setWordWrap(True)
        _grow(self.summary)
        lay.addWidget(self.summary)

        self.caption = QLabel("<b>Bauteile mit hinterlegtem Wissen</b>")
        lay.addWidget(self.caption)
        lay.addWidget(info_label(
            "Für diese Bauteile liegt ein <b>Factsheet</b> vor: Versorgung, Entkopplung, "
            "Reset, Betriebsarten und Konfigurationspins sind dort aus dem Datenblatt "
            "aufbereitet. Angekreuzte Bauteile kommen ins Projekt und werden geprüft; "
            "ihre Betriebsart legst du danach im Programm fest."))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["RefDes", "Gefunden", "Schema", "Wissen"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.NoSelection)
        self.tree.setAlternatingRowColors(True)
        lay.addWidget(self.tree, 1)
        self.note = info_label("")
        lay.addWidget(self.note)

    def initializePage(self):
        st = self.wizard().state
        self._done = False
        self.tree.clear()
        self.summary.setText("")
        self.note.setText("")
        self.bar.setRange(0, 0)                            # unbestimmt, bis die Probe meldet
        self.status.setText("Schaltplan wird überflogen …")
        self.completeChanged.emit()
        # Parent = die Seite: so hält Qt den Thread am Leben, solange die Seite lebt.
        self._worker = ProbeWorker(st.get("source_kind"), st.get("source_path"),
                                   st.get("conventions"), parent=self)
        self._worker.progressed.connect(self._on_progress)
        self._worker.finished_probe.connect(self._on_done)
        self._worker.start()

    def cleanupPage(self):                                 # Zurück-Taste: Probe verwerfen
        self._stop_worker()

    def _stop_worker(self):
        """Laufende Probe beenden, bevor die Seite verlassen oder der Assistent
        geschlossen wird. Warten ist hier richtig: einen laufenden QThread zu
        zerstören bricht den Prozess ab, und die Probe dauert nur Sekunden."""
        w, self._worker = self._worker, None
        if w and w.isRunning():
            w.wait(15000)

    def _on_progress(self, msg, frac):
        self.status.setText(msg)
        if frac >= 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(frac * 100))

    def _on_done(self, res):
        if self.sender() is not self._worker:              # Ergebnis einer verworfenen Probe
            return
        self._done = True
        self.wizard().state["probe"] = res
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        if res.get("error"):
            self.status.setText("Der Schaltplan konnte nicht überflogen werden.")
            self.summary.setText(f"<b>{res['error']}</b>")
            self.note.setText(
                "Das Projekt kann trotzdem angelegt werden — der vollständige Import läuft "
                "danach und meldet den Fehler mit mehr Kontext. Häufigste Ursache: die "
                "Datei passt nicht zum gewählten Schaltplan-Typ oder ist unvollständig geschrieben.")
            self.caption.hide()
            self.tree.hide()
            self.completeChanged.emit()
            return
        self.caption.show()
        self.tree.show()
        self.status.setText("Fertig.")
        sheets = ", ".join(s["name"] for s in res["sheets"][:8])
        if len(res["sheets"]) > 8:
            sheets += " …"
        extra = "".join(f"<br>{ln}" for part in plugins.wizard_parts()
                        if hasattr(part, "probe_lines") for ln in part.probe_lines(res))
        self.summary.setText(
            f"<b>{res['n_sheets']}</b> Schaltplanseiten · <b>{res['n_components']}</b> Bauteile "
            f"· <b>{res['n_ics']}</b> integrierte Schaltkreise<br>"
            f"<span>{sheets}</span>" + extra)
        for h in res["hits"]:
            bits = [f"{o['name']} {o['value']}" for o in h["options"] if o["value"] is not None]
            if h["n_modes"]:
                bits.append(f"{h['n_modes']} Betriebsart" + ("en" if h["n_modes"] > 1 else ""))
            if h["n_straps"]:
                bits.append(f"{h['n_straps']} Strap-Pin" + ("s" if h["n_straps"] > 1 else ""))
            if h["n_analog"]:
                bits.append(f"{h['n_analog']} analoge" + ("r" if h["n_analog"] == 1 else "")
                            + " Parameter")
            # Gefunden = der Text, über den das Factsheet erkannt wurde (MPN aus der
            # Bauteil-DB, Override oder Library-Name); Schema = die Familie des
            # Factsheets, der feste Stamm fett (LT8440{temp}).
            schema = part_pattern.display(h["part_number"])
            it = QTreeWidgetItem([h["refdes"], h["matched_pn"], "",
                                  " · ".join(bits) or h["category"] or "Versorgung/Entkopplung"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked)
            tip = (f"{h['part']}\nerkannt über {h['matched_by']}: {h['matched_pn']}"
                   f"\n{h['description']}")
            it.setToolTip(1, tip)
            it.setData(0, Qt.UserRole, h)
            self.tree.addTopLevelItem(it)
            stem = schema.split("{", 1)[0]
            lab = QLabel(f"<b>{html.escape(stem)}</b>{html.escape(schema[len(stem):])}")
            lab.setTextFormat(Qt.RichText)
            lab.setContentsMargins(3, 0, 3, 0)
            lab.setToolTip(tip)
            self.tree.setItemWidget(it, 2, lab)
            it.setSizeHint(2, lab.sizeHint())
        for c in range(4):
            self.tree.resizeColumnToContents(c)
        if not res["hits"]:
            self.note.setText(
                "Zu keinem Bauteil liegt bisher ein Factsheet vor. Import, Renderings und "
                "Spannungsteiler-Prüfung laufen trotzdem; die bauteilbezogenen Prüfungen kommen dazu, "
                "sobald ein Factsheet für das Bauteil existiert.")
        elif res["mcus"]:
            m = res["mcus"][0]
            self.note.setText(f"Mikrocontroller erkannt: <b>{m['refdes']}</b> "
                              f"({m['part']}, {m['n_ports']} Portpins) — im nächsten Schritt "
                              f"kannst du seine Pin-Konfiguration angeben.")
        self.completeChanged.emit()

    def isComplete(self):
        return self._done

    def validatePage(self):
        chosen = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it.checkState(0) == Qt.Checked:
                chosen.append(it.data(0, Qt.UserRole))
        self.wizard().state["instances"] = chosen
        self._stop_worker()
        return True



class IocPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("MCU-Pinning")
        self.setSubTitle("Pin-Konfiguration des Mikrocontrollers gegen den Schaltplan prüfen.")
        lay = QVBoxLayout(self)
        lay.addWidget(optional_hint())
        self.head = info_label("")
        lay.addWidget(self.head)
        lay.addWidget(info_label(
            "Die Pin-Konfiguration stammt aus dem Werkzeug des Herstellers (unterstützt: "
            f"{pinmap.tools_text()}). Mit ihr wird jeder konfigurierte Pin gegen das Netz "
            "am Schaltplan-Pin geprüft: erwartet wird der vergebene <b>Name</b> (bei "
            "STM32CubeMX das User-Label), sonst der Standard-Signalname. Gemeldet werden "
            "abweichende Netznamen, konfigurierte aber unbeschaltete Pins, beschaltete "
            "aber unkonfigurierte Pins und ein Gehäuse, das nicht zum Schaltplan passt."))
        row = QHBoxLayout()
        self.list = QListWidget()
        row.addWidget(self.list, 1)
        col = QVBoxLayout()
        b_add = QPushButton("Hinzufügen …")
        b_add.clicked.connect(self._add)
        b_del = QPushButton("Entfernen")
        b_del.clicked.connect(self._remove)
        col.addWidget(b_add)
        col.addWidget(b_del)
        col.addStretch(1)
        row.addLayout(col)
        lay.addLayout(row, 1)
        lay.addWidget(info_label(
            "Mehrere Dateien sind erlaubt (mehrere Mikrocontroller). Die Zuordnung zum "
            "Bauteil findet das Programm selbst über die Portnamen und meldet, wie sicher "
            "sie ist."))

    def initializePage(self):
        mcus = (self.wizard().state.get("probe") or {}).get("mcus") or []
        names = ", ".join(f"{m['refdes']} ({m['part']})" for m in mcus[:3])
        self.head.setText(f"Erkannt: <b>{names}</b>" if names else "")

    def _add(self):
        st = self.wizard().state
        start = os.path.dirname(st.get("source_path") or "")
        paths, _ = QFileDialog.getOpenFileNames(self, "Pin-Konfiguration wählen", start,
                                                pinmap.file_filter())
        for p in paths:
            self.list.addItem(QListWidgetItem(os.path.normpath(p)))

    def _remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))

    def validatePage(self):
        self.wizard().state["ioc_paths"] = [self.list.item(i).text()
                                            for i in range(self.list.count())]
        return True



class ConnectorGroupPage(QWizardPage):
    """Einpolige Stecker-Bauteile zu Steckern zusammenfassen (connector_group_dialog)."""

    def __init__(self):
        super().__init__()
        self.setTitle("Stecker aus Einzel-Pins")
        self.setSubTitle("Einpolige Stecker-Bauteile zu einem Stecker zusammenfassen.")
        lay = QVBoxLayout(self)
        lay.addWidget(optional_hint())
        lay.addWidget(info_label(connector_group_dialog.INTRO))
        self.table = connector_group_dialog.GroupTable()
        lay.addWidget(self.table, 1)
        lay.addWidget(info_label(
            "Vorab angehakt sind Teile, die die Library als Stecker-Einzelpin kennt. "
            "Später: Datei ▸ Projekt-Pfade ändern … ▸ Stecker aus Einzel-Pins …"))
        self._shown = None

    def initializePage(self):
        probe = self.wizard().state.get("probe") or {}
        if self._shown is not probe:                       # Haken beim Zurückblättern behalten
            self.table.set_rows(probe.get("connector_candidates") or [])
            self._shown = probe

    def validatePage(self):
        try:
            groups = connector_group_config.groups_value(self.table.checked_rows())
        except ValueError as e:
            QMessageBox.warning(self, "Stecker aus Einzel-Pins", str(e))
            return False
        self.wizard().state["connector_groups"] = groups
        return True



class SummaryPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Fertig")
        self.setSubTitle("Das läuft mit deinen Angaben — und das ruht noch.")
        lay = QVBoxLayout(self)
        lay.addWidget(Figure("checks", 92))
        self.body = QLabel("")
        self.body.setTextFormat(Qt.RichText)
        self.body.setWordWrap(True)
        _grow(self.body)
        lay.addWidget(self.body)
        self.checks = QTreeWidget()
        self.checks.setHeaderLabels(["Prüfung", "Status"])
        self.checks.setRootIsDecorated(False)
        self.checks.setSelectionMode(QAbstractItemView.NoSelection)
        self.checks.setAlternatingRowColors(True)
        lay.addWidget(self.checks, 1)
        lay.addWidget(info_label(
            f"Mit ›Fertigstellen‹ wird der Projektordner samt <tt>{PROJECT_FILE}</tt> angelegt "
            "und der vollständige Import mit allen Prüfungen gestartet. Deine Eingabedateien "
            "werden dabei nur gelesen."))

    def initializePage(self):
        st = self.wizard().state
        probe = st.get("probe") or {}
        inst = st.get("instances") or []
        from_edif = st.get("source_kind") == "edif"
        has_bom = not from_edif or bool(st.get("bom_path"))   # Bestückung: Schaltplan bzw. Report
        has_ioc = bool(st.get("ioc_paths"))
        n_straps = sum(1 for h in inst if h.get("n_straps"))
        n_analog = sum(1 for h in inst if h.get("n_analog"))

        self.body.setText(
            f"<b>{st.get('name')}</b> · {probe.get('n_sheets', 0)} Blätter · "
            f"{probe.get('n_components', 0)} Bauteile · {len(inst)} Bauteile mit Wissen<br>"
            f"<span>{st.get('xaminer_dir')}</span>")

        # (Bezeichnung, Zustand, Begründung). Zustand: True = läuft vollständig,
        # "teil" = läuft, aber auf unvollständiger Datenbasis, False = ruht.
        rows = [
            ("Schaltplan-Import, Renderings, Netz- und Blockmodell", True, ""),
            ("Versorgung, Entkopplung und Reset je Bauteil", bool(inst),
             "kein Bauteil mit Factsheet ausgewählt"),
            ("Schnittstellen-Beschaltung (Abschluss, Kopplung)", bool(inst),
             "kein Bauteil mit Factsheet ausgewählt"),
            ("Betriebsart gegen Konfigurations-/Strap-Pins", bool(n_straps),
             "kein ausgewähltes Bauteil hat Strap-Pins"),
            ("Analoge Konfiguration (Bauteilwert ↔ Datenblatt-Formel)", bool(n_analog),
             "kein ausgewähltes Bauteil hat analoge Parameter"),
            ("Spannungsteiler und Feedback-Netze (Ausgangsspannung)", True, ""),
            ("MCU-Pinning gegen die Pin-Konfiguration", has_ioc,
             "keine Pin-Konfiguration angegeben"),
            ("Stecker aus Einzel-Pins zusammengesetzt", bool(st.get("connector_groups")),
             "keine Gruppe bestätigt"),
            ("Bestückung und Testpunkt-Nummern aus dem Attribut-Report" if from_edif
             else "Bestückung und Testpunkt-Nummern aus dem Schaltplan", has_bom,
             "kein Attribut-Report angegeben"),
        ] + [r for part in plugins.wizard_parts() if hasattr(part, "summary_rows")
             for r in part.summary_rows(st, probe)]
        self.checks.clear()
        for label, state, why in rows:
            status = ("läuft" if state is True else
                      f"eingeschränkt — {why}" if state == "teil" else f"ruht — {why}")
            it = QTreeWidgetItem([label, status])
            if state is not True:
                for c in (0, 1):
                    it.setForeground(c, self.palette().color(QPalette.Mid))
            self.checks.addTopLevelItem(it)
        self.checks.resizeColumnToContents(0)



# --------------------------------------------------------------------------- Wizard

def libraries():
    """Vorhandene Library-Konventionen (knowledge/customers/<name>_conventions.json)
    -> Liste von Specs für Dropdown + Info-Panel: {rel, name, description, standard,
    n_prefixes, prefixes, ignore, conv (die ganze Konvention, für Plugins)}. Der Dropdown zeigt NUR `name` — die
    (langen) Beschreibungen gehören ins Panel darunter."""
    import json
    base = os.path.join(paths.KNOWLEDGE, "customers")
    out = []
    try:
        names = sorted(n for n in os.listdir(base) if n.endswith("_conventions.json"))
    except OSError:
        return out
    for n in names:
        f = os.path.join(base, n)
        d, title, prefixes = {}, None, []
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
            std = d.get("refdes_standard")
            if std:                                         # Norm-Kennbuchstaben + Ergänzung der Library
                with open(os.path.join(paths.KNOWLEDGE, "standards", f"{std}.json"),
                          encoding="utf-8") as fh:
                    sd = json.load(fh)
                title = (sd.get("title") or std).split(" — ")[0]
                prefixes = list(sd.get("letters") or {})
        except Exception:                                  # defekte Konvention nie fatal
            pass
        prefixes += [k for k in (d.get("refdes_kind") or {})
                     if not k.startswith("_") and k not in prefixes]
        out.append({"rel": f"knowledge/customers/{n}",
                    "name": d.get("name") or n[:-len("_conventions.json")],
                    "description": (d.get("description") or "").strip(),
                    "standard": title,
                    "n_prefixes": len(prefixes),
                    "prefixes": ", ".join(prefixes[:8]),
                    "ignore": d.get("ignore_part_regex") or "",
                    "conv": d})
    return out


def _store_path(xaminer_dir, p):
    """Absoluten Pfad für die YAML aufbereiten: relativ zum Projektordner, wenn auf
    demselben Laufwerk — sonst absolut. Immer mit '/'-Trennern (wie project_open)."""
    p = os.path.abspath(p)
    try:
        return os.path.relpath(p, xaminer_dir).replace("\\", "/")
    except ValueError:
        return p.replace("\\", "/")


def _yaml_str(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_project_yaml(state):
    """Projektdatei aus dem Assistenten-Zustand schreiben (kommentiert, Decision-Log-
    Stil, 2-Space-Ebenen). Gibt den Pfad der geschriebenen Datei zurück.

    Der Aufbau ist auf den kommentar-erhaltenden Schreiber (project_yaml) abgestimmt,
    der ZEILENBASIERT arbeitet und beim Suchen des Blockendes Kommentarzeilen
    überspringt. Daraus folgen zwei Regeln, an die sich diese Vorlage hält:
      * Erklärungen stehen INNERHALB ihres Abschnitts (eingerückt unter dem Schlüssel),
        nie als Kommentarblock davor — sonst zieht ein späteres Schreiben den Abschnitt
        über den Kommentar hinweg bzw. verschluckt ihn.
      * `instances:` steht als LETZTER Abschnitt, weil dort im Betrieb am meisten
        ergänzt wird (modes/choice/rationale je Bauteil).
    """
    d = state["xaminer_dir"]
    os.makedirs(d, exist_ok=True)
    today = datetime.date.today().isoformat()
    L = []
    L.append("# CircuitXaminer — Projektmanifest")
    L.append("# " + "-" * 73)
    L.append(f"# Angelegt am {today} mit dem Assistenten „Neues Projekt“.")
    L.append("# Diese Datei ist Manifest UND Decision-Log: jede Festlegung darf eine")
    L.append("# Begründung tragen (note/rationale). Kommentare bleiben erhalten, wenn")
    L.append("# das Programm Werte ändert — von Hand ergänzen ist ausdrücklich erwünscht.")
    L.append("# " + "-" * 73)
    L.append(f"project: {_yaml_str(state['name'])}")
    L.append(f"description: {_yaml_str(state.get('description') or '')}")
    # Library-Konvention: wie Bauteile aus RefDes, Part-Name und Pin-Namen
    # erkannt werden. Pfad relativ zur App-Wurzel.
    L.append(f"conventions: {_yaml_str(state.get('conventions') or 'knowledge/customers/default_conventions.json')}"
             "   # Bauteil-Erkennung (RefDes/Part/Pins)")
    L.append("")
    L.append("inputs:")
    L.append("  # Eingabedateien — Pfade relativ zu DIESEM Ordner (auch mit ..) oder absolut.")
    L.append("  # Sie bleiben, wo sie sind; ihre Änderungszeit entscheidet über den Neu-Import.")
    kind = state.get("source_kind")
    L.append(f"  schematic: {_yaml_str(_store_path(d, state['source_path']))}")
    L.append(f"  cad_type: {schematic_source.TYPES[kind]['cad']}"
             f"   # {' | '.join(schematic_source.CAD_TYPES)} — Schaltplan, Layout, Library")
    if kind == "edif":                                     # Attribut-Report nur beim EDIF
        if state.get("bom_path"):
            L.append(f"  bom_report: {_yaml_str(_store_path(d, state['bom_path']))}"
                     "   # Attribut-Report (CSV): Bestückung + Testpunkt-RefDes")
        else:
            L.append('  bom_report: ""')
            L.append("  #   Attribut-Report (CSV): Bestückung und Testpunkt-RefDes, die der")
            L.append("  #   EDIF-Export nicht enthält. Leer = jedes Bauteil gilt als bestückt.")
    iocs = state.get("ioc_paths") or []
    if iocs:
        L.append("  pin_maps:                              # Pin-Konfigurationen der MCUs (z.B. STM32CubeMX .ioc)")
        for p in iocs:
            L.append(f"    - {_yaml_str(_store_path(d, p))}")
    else:
        L.append("  pin_maps: []                           # Pin-Konfigurationen der MCUs (z.B. STM32CubeMX .ioc)")
    if state.get("datasheets_dir"):
        L.append(f"  datasheets: {_yaml_str(_store_path(d, state['datasheets_dir']))}"
                 "   # Team-Verzeichnis der Datenblätter (vor dem Cache)")
    else:
        L.append('  datasheets: ""                         # Team-Verzeichnis der Datenblätter (leer = nur Cache)')
    L.append("")

    groups = state.get("connector_groups") or {}
    if groups:
        L.append("connector_groups:")
        L.append("  # Stecker aus Einzel-Pins (von der App verwaltet): Mitglieder als CAD-RefDes,")
        L.append("  # kleinster = Stecker, Pin = RefDes-Nummer − Basis + 1.")
        for base, g in groups.items():
            L.append(f"  {base}:")
            L.append(f"    members: {_yaml_str(g['members'])}")
            L.append(f"    sheet: {_yaml_str(g.get('sheet') or '')}")
        L.append("")

    L.append("power:")
    L.append("  # Projektweite Prüf-Parameter. v_tol_default = erlaubte relative")
    L.append("  # Abweichung bei Spannungsvergleichen.")
    L.append("  v_tol_default: 0.05")
    # Bewusst NICHT als leeres `rail_voltages: {}` — ein Flow-Mapping liesse sich vom
    # zeilenbasierten Schreiber nicht um Einträge erweitern. Fehlt der Schlüssel, legt
    # set_path ihn sauber als Block an.
    L.append("  # rail_voltages:                       # bekannte Versorgungen")
    L.append("  #   3V3: 3.3")
    L.append("  #   Vin: {nom: 12, min: 9.6, max: 15}  # mit Bereich (sonst ± v_tol_default)")
    L.append("")

    for part in plugins.wizard_parts():
        if hasattr(part, "manifest_lines"):
            L += part.manifest_lines(state)

    inst = state.get("instances") or []
    L.append("instances:")
    L.append("  # Bauteile mit hinterlegtem Wissen: je Bauteil ein Factsheet aus")
    L.append("  # knowledge/factsheets/. Die Betriebsarten (modes: <NAME>: choice:)")
    L.append("  # legst du im Programm fest — sie sind der Design-Intent, gegen den")
    L.append("  # geprüft wird, und dürfen note/rationale tragen.")
    for h in inst:
        L.append(f"  {h['refdes']}:"
                 + (f"                                   # {part_pattern.display(h['part_number'])}"
                    if h.get("part_number") else ""))
        L.append(f"    factsheet: {_yaml_str(h['factsheet'])}")
    if not inst:
        L.append("  # (noch keins — ergibt sich, sobald ein Factsheet zu einem Bauteil passt)")

    path = manifest_path(d)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    return path


class NewProjectWizard(QWizard):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = {"source_kind": None, "source_path": None, "name": "", "description": "",
                      "conventions": None, "conv": {}, "xaminer_dir": None,
                      "bom_path": None, "probe": None, "instances": [],
                      "ioc_paths": [], "connector_groups": {}}
        self.setWindowTitle("Neues Projekt — CircuitXaminer")
        self.setWizardStyle(QWizard.ModernStyle)
        self.setOption(QWizard.NoBackButtonOnStartPage, True)
        self.setOption(QWizard.NoCancelButtonOnLastPage, False)
        self.setMinimumSize(940, 660)
        self.setButtonText(QWizard.BackButton, "< Zurück")
        self.setButtonText(QWizard.NextButton, "Weiter >")
        self.setButtonText(QWizard.FinishButton, "Fertigstellen")
        self.setButtonText(QWizard.CancelButton, "Abbrechen")

        # Reihenfolge: Kern bis „Projekt“, dann die Seiten der Plugins, dann der Rest.
        core = {P_WELCOME: WelcomePage(), P_SOURCE: SourcePage(), P_PROJECT: ProjectPage(),
                P_BOM: BomPage(), P_PROBE: ProbePage(), P_IOC: IocPage(),
                P_CGROUP: ConnectorGroupPage(), P_SUMMARY: SummaryPage()}
        extra = [(P_PLUGIN + i, title, page) for i, (title, page) in enumerate(
            pg for part in plugins.wizard_parts() if hasattr(part, "pages")
            for pg in part.pages())]
        self.order = ([P_WELCOME, P_SOURCE, P_PROJECT] + [pid for pid, _t, _p in extra]
                      + [P_BOM, P_PROBE, P_IOC, P_CGROUP, P_SUMMARY])
        titles = {**STEP_TITLES, **{pid: title for pid, title, _p in extra}}
        pages = {**core, **{pid: page for pid, _t, page in extra}}
        for pid in self.order:
            self.setPage(pid, pages[pid])
        self.steps = StepList([(pid, titles[pid]) for pid in self.order])
        self.setSideWidget(self.steps)
        self.setStartId(P_WELCOME)
        self.currentIdChanged.connect(self._sync_steps)

    def _skipped(self):
        """Schritte, die mit den bisherigen Angaben entfallen — in der Schrittliste
        durchgestrichen, damit klar ist, warum sie übersprungen werden."""
        out = {pid for pid in self.order
               if hasattr(self.page(pid), "skipped") and self.page(pid).skipped(self.state)}
        if self.state.get("source_kind") != "edif":    # Attribut-Report nur beim EDIF
            out.add(P_BOM)
        probe = self.state.get("probe")
        if probe is not None and not probe.get("mcus"):
            out.add(P_IOC)
        if probe is not None and not probe.get("connector_candidates"):
            out.add(P_CGROUP)
        return out

    def nextId(self):
        """Nächste Seite in `order`, die nicht entfällt; -1 auf der letzten."""
        cur = self.currentId()
        if cur not in self.order:
            return -1
        skipped = self._skipped()
        return next((pid for pid in self.order[self.order.index(cur) + 1:]
                     if pid not in skipped), -1)

    def _sync_steps(self, pid):
        self.steps.set_current(pid, self._skipped())

    def done(self, result):
        """Auch bei Abbruch/Schließen die Probe sauber beenden (siehe _stop_worker)."""
        page = self.page(P_PROBE)
        if page is not None:
            page._stop_worker()
        super().done(result)

    def accept(self):
        try:
            path = write_project_yaml(self.state)
        except OSError as e:
            QMessageBox.critical(self, "Projekt konnte nicht angelegt werden",
                                 f"{self.state.get('xaminer_dir')}\n\n{e}")
            return
        self.result_dir = os.path.dirname(path)
        for part in plugins.wizard_parts():
            if hasattr(part, "finish"):
                part.finish(self.state, self.result_dir)
        super().accept()


def run_wizard(parent=None):
    """Assistent zeigen. Rückgabe: der angelegte Projektordner (xaminer) oder None."""
    wiz = NewProjectWizard(parent)
    if wiz.exec() != QDialog.Accepted:
        return None
    return getattr(wiz, "result_dir", None)
