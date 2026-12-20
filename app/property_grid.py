"""
property_grid.py - Property-Grid: ein `inspector_model.Sheet` als Baum mit
zuklappbaren Abschnitten, zwei Spalten „Eigenschaft | Wert“ und einer schmalen
Icon-Spalte (Notiz, Formel).

* Abschnitte sind oberste Knoten; welche zugeklappt sind, merkt sich das Grid je
  `Group.id` in den Benutzereinstellungen (settings.json, Schlüssel COLLAPSED_KEY).
* Nur-Lesen-Werte stehen als Text im Baum und brechen um; Strg+C bzw. das Kontextmenü
  kopiert den Wert der markierten Zeile.
* Bearbeitbare Zeilen bekommen ihren Editor nach `Field.kind`; gemeldet wird immer das
  Field selbst (`edited`, `action`) — wohin eine Änderung geht, steht im Field.
* Mit Vergleichswert (`Field.default`) ist eine abweichende Zeile fett und hat einen
  Knopf „Standard“; `set_value`/`reset_all` setzen Werte von außen.
* Ein Editor mit `Field.action` + `action_label` hat daneben einen Knopf mit dieser
  Beschriftung (z.B. „Übernehmen“), der `action` mit `Field.arg` meldet.
* Das Suchfeld filtert Eigenschaft, Wert und Hilfetext; Sonderzeichen werden ausgeschrieben
  verglichen (`search_text`: „0 ohm“ findet „0-Ω“).
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (QColor, QDoubleValidator, QFont, QGuiApplication, QIcon,
                           QIntValidator, QKeySequence, QPainter, QPixmap, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMenu, QPushButton,
                               QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

import settings
from inspector_model import EDITORS as _EDITORS, NO_DEFAULT

COLLAPSED_KEY = "inspector_collapsed"    # settings.json: zugeklappte Abschnitte (Group.id)
_NONE = "(nicht gewählt)"
_DETECTED = "  (erkannt)"                # Anzeige-Zusatz am selbst ermittelten Eintrag
_FIELD = Qt.UserRole                     # Item-Daten: das Field der Zeile

# Suchtext: Sonderzeichen ausgeschrieben, Bindestriche wie Leerzeichen — „0 ohm“ findet
# „0-Ω-Brücke“. Mehrere Wörter müssen alle vorkommen (Reihenfolge egal).
SEARCH_SPELLING = {"Ω": "ohm", "µ": "u", "μ": "u", "°": "grad", "±": "+-",
                   "≤": "<=", "≥": ">=", "Σ": "sigma", "-": " ", "_": " "}


def search_text(text: str) -> str:
    """Vergleichstext: erst ausschreiben, dann klein (lower() machte aus Ω ein ω)."""
    for char, spelled in SEARCH_SPELLING.items():
        text = text.replace(char, spelled)
    return " ".join(text.lower().split())


def _cast(text, kind):
    """Eingabe -> Wert. Zahlen dürfen deutsch mit Komma geschrieben werden ('17,5');
    sie landen als echte Zahl in der Projektdatei, sonst rechnet später niemand damit."""
    text = text.strip()
    if text == "":
        return None
    try:
        if kind == "int":
            return int(text)
        if kind == "float":
            return float(text.replace(",", "."))
    except ValueError:
        pass
    return text


def _quiet(widget, setter):
    """Setter, der beim Setzen keine Eingabe-Signale des Editors auslöst."""
    def run(value):
        widget.blockSignals(True)
        try:
            setter(value)
        finally:
            widget.blockSignals(False)
    return run


def _doc_icon(has_doc):
    """16px-Icon: blau gefülltes Notizbuch (Notiz vorhanden) bzw. Umriss mit '+'."""
    pm = QPixmap(16, 16)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    blue = QColor("#2f6fb0")
    if has_doc:
        p.setBrush(blue)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(2, 1, 12, 14, 2, 2)
        p.setPen(QColor("#ffffff"))
        for y in (5, 8, 11):
            p.drawLine(5, y, 11, y)
    else:
        pen = p.pen()
        pen.setColor(QColor("#9aa4b0"))
        p.setPen(pen)
        p.setBrush(QColor(0, 0, 0, 0))
        p.drawRoundedRect(2, 1, 12, 14, 2, 2)
        f = QFont()
        f.setBold(True)
        f.setPixelSize(11)
        p.setFont(f)
        p.setPen(blue)
        p.drawText(pm.rect(), Qt.AlignCenter, "+")
    p.end()
    return QIcon(pm)


class PropertyGrid(QWidget):
    edited = Signal(object, object)              # Field, neuer Wert
    action = Signal(str, object, object)         # Aktion ("note"/Field.action), Field, Nutzlast

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = {}                          # id(Field) -> [Field, Item, Setter, Wert]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Eigenschaft suchen …")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        lay.addWidget(self.search)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Eigenschaft", "Wert", ""])
        self.tree.setWordWrap(True)
        self.tree.setUniformRowHeights(False)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setIndentation(12)
        self.tree.setTextElideMode(Qt.ElideNone)
        h = self.tree.header()
        h.setStretchLastSection(False)
        h.setSectionResizeMode(0, QHeaderView.Interactive)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tree.setColumnWidth(0, 150)
        # Umbruch folgt der Spaltenbreite: Zeilenhöhen neu rechnen lassen.
        h.sectionResized.connect(lambda *_: self.tree.doItemsLayout())
        self.tree.itemExpanded.connect(lambda it: self._remember(it, False))
        self.tree.itemCollapsed.connect(lambda it: self._remember(it, True))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        copy = QShortcut(QKeySequence.Copy, self.tree)
        copy.setContext(Qt.WidgetWithChildrenShortcut)
        copy.activated.connect(self._copy)
        lay.addWidget(self.tree, 1)

    # ------------------------------------------------------------- Aufbau
    def clear(self):
        self.tree.clear()
        self._rows = {}

    def set_groups(self, groups):
        """Abschnitte zeigen (ersetzt den bisherigen Inhalt; Suchfilter bleibt)."""
        self.tree.blockSignals(True)                     # Aufklappen beim Aufbau nicht merken
        self.clear()
        collapsed = set(settings.get(COLLAPSED_KEY, []))
        bold = self.tree.font()
        bold.setBold(True)
        for g in groups:
            top = QTreeWidgetItem(self.tree, [g.title])
            top.setFirstColumnSpanned(True)
            top.setFont(0, bold)
            top.setData(0, _FIELD, g.id)
            top.setFlags(top.flags() & ~Qt.ItemIsSelectable)
            for f in g.fields:
                self._add_row(top, f)
            top.setExpanded(g.id not in collapsed)
        self.tree.blockSignals(False)
        self._filter(self.search.text())

    def _add_row(self, parent, f):
        item = QTreeWidgetItem(parent)
        item.setData(0, _FIELD, f)
        item.setToolTip(0, f.tip)
        item.setToolTip(1, f.tip or f.text)
        label = f.label + (f" [{f.unit}]" if f.unit and f.kind != "ro" else "")
        if f.kind != "button":                           # der Knopf trägt seine Beschriftung
            item.setText(0, label + (f"  {f.status}" if f.status else ""))
        if f.kind == "ro":
            item.setText(1, f.text or "—")
        else:
            editor = self._editor(f)
            self.tree.setItemWidget(item, 1, editor)
            # Zeile mit Editor: aktueller Wert + Setter (Zurücksetzen, set_value)
            self._rows[id(f)] = [f, item, getattr(editor, "_set_value", None), f.value]
            self._mark(f)
        icons = self._icons(f)
        if icons:
            self.tree.setItemWidget(item, 2, icons)

    # ------------------------------------------------------------- Werte
    def _edit(self, f, value):
        """Eingabe in einer Zeile: merken, Fettdruck nachziehen, melden."""
        row = self._rows.get(id(f))
        if row is not None:
            row[3] = value
            self._mark(f)
        self.edited.emit(f, value)

    def _mark(self, f):
        """Fett, wenn der Wert vom Vergleichswert (`Field.default`) abweicht."""
        row = self._rows.get(id(f))
        if row is None or f.default is NO_DEFAULT:
            return
        font = row[1].font(0)
        font.setBold(row[3] != f.default)
        row[1].setFont(0, font)

    def value(self, f):
        """Aktueller Wert einer Editor-Zeile."""
        return self._rows[id(f)][3]

    def set_value(self, f, value, notify=True):
        """Wert einer Editor-Zeile setzen; notify=True meldet ihn wie eine Eingabe."""
        row = self._rows[id(f)]
        if row[2] is not None:
            row[2](value)
        if notify:
            self._edit(f, value)
        else:
            row[3] = value
            self._mark(f)

    def reset_all(self):
        """Alle Zeilen mit Vergleichswert auf ihn zurücksetzen."""
        for f, *_ in list(self._rows.values()):
            if f.default is not NO_DEFAULT:
                self.set_value(f, f.default)

    def _icons(self, f):
        """Knöpfe Notiz/Standard in der schmalen dritten Spalte (None ohne)."""
        side = f.kind in _EDITORS and f.action and f.action_label   # Knopf am Editor
        if f.note is None and not side and (
                f.default is NO_DEFAULT or f.kind == "ro"):
            return None
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(2)
        if f.note is not None:
            h.addWidget(self._icon_button(
                _doc_icon(f.noted),
                "Note/Rationale bearbeiten" if f.noted else "Note/Rationale hinzufügen",
                "note", f))
        if f.default is not NO_DEFAULT and f.kind != "ro":
            reset = QToolButton()
            reset.setText("Standard")
            reset.setAutoRaise(True)
            reset.setToolTip(f"Auf {f.default!r} zurücksetzen")
            reset.clicked.connect(lambda _=False, x=f: self.set_value(x, x.default))
            h.addWidget(reset)
        if side:
            act = QToolButton()
            act.setText(f.action_label)
            act.setAutoRaise(True)
            act.setToolTip(f"{f.action_label}: {f.arg}" if f.arg is not None else f.action_label)
            act.clicked.connect(lambda _=False, x=f: self.action.emit(x.action, x, x.arg))
            h.addWidget(act)
        return w

    def _icon_button(self, icon, tip, name, f):
        btn = QToolButton()
        btn.setAutoRaise(True)
        btn.setIcon(icon)
        btn.setFixedSize(20, 20)
        btn.setToolTip(tip)
        btn.clicked.connect(lambda _=False: self.action.emit(name, f, None))
        return btn

    def _editor(self, f):
        """Eingabe bzw. Aktion nach der Art der Zeile."""
        if f.kind == "button":
            b = QPushButton(f.label)
            b.setToolTip(f.tip)
            b.clicked.connect(lambda _=False, x=f: self.action.emit(x.action, x, x.arg))
            return b
        if f.kind == "item":
            b = QToolButton()
            b.setText("Entfernen")
            b.setAutoRaise(True)
            b.setToolTip(f.tip)
            b.clicked.connect(lambda _=False, x=f: self.action.emit(x.action, x, x.arg))
            return b
        if f.kind == "pick":
            return self._picker(f)
        if f.kind == "link":
            val = QLabel(f"<a href='#'>{f.text or f.label}</a>")
            val.linkActivated.connect(lambda _h, x=f: self.action.emit(x.action, x, x.arg))
            return val
        if f.kind == "bool":
            cb = QCheckBox()
            cb.setChecked(bool(f.value))
            cb.toggled.connect(lambda on, x=f: self._edit(x, bool(on)))
            cb._set_value = _quiet(cb, lambda v: cb.setChecked(bool(v)))
            return cb
        if f.kind == "enum":
            return self._combo(f)
        le = QLineEdit("" if f.value is None else str(f.value))
        if f.kind == "int":
            le.setValidator(QIntValidator())
        elif f.kind == "float":
            le.setValidator(QDoubleValidator())
        if f.hint:
            le.setPlaceholderText(f.hint)
        le.editingFinished.connect(
            lambda x=f, w=le: self._edit(x, _cast(w.text(), x.kind)))
        le._set_value = _quiet(le, lambda v: le.setText("" if v is None else str(v)))
        return le

    def _combo(self, f):
        """Auswahlfeld. `marked` = der Eintrag, den das Programm SELBST ermittelt hat; er
        wird fett und mit dem Zusatz „(erkannt)“ dargestellt. `labels` = {Option: Zusatz}
        für eine Erläuterung hinter dem Wert (z.B. „VOS0 — VCAP 1,35 V“). Beides ist
        reine Anzeige — gemeldet wird immer der reine Wert (Item-Daten)."""
        cb = QComboBox()
        value = f.value
        opts = [str(o) for o in (f.options or ())]
        if value and str(value) not in opts:
            opts = [str(value)] + opts
        opts = [_NONE] + opts if not value else opts
        mark = str(f.marked) if f.marked is not None else None
        labels = {str(k): v for k, v in (f.labels or {}).items() if v}

        def _disp(o):
            t = f"{o} — {labels[o]}" if o in labels else o
            return t + _DETECTED if o == mark else t
        for o in opts:
            cb.addItem(_disp(o), None if o == _NONE else o)
        if mark in opts:
            font = cb.font()
            font.setBold(True)
            cb.setItemData(opts.index(mark), font, Qt.FontRole)
        cb.setCurrentIndex(opts.index(str(value) if value else _NONE))
        cb.currentIndexChanged.connect(lambda _i, x=f, c=cb: self._edit(x, c.currentData()))

        def select(v):
            i = cb.findData(str(v)) if v not in (None, "") else cb.findData(None)
            if i < 0 and v not in (None, ""):
                cb.addItem(str(v), str(v))
                i = cb.count() - 1
            cb.setCurrentIndex(max(i, 0))
        cb._set_value = _quiet(cb, select)
        return cb

    def _picker(self, f):
        """Auswahl zum Hinzufügen -> Aktion mit dem gewählten Eintrag. Leer: ausgegraut.
        `marked` hebt die naheliegenden Einträge hervor (fett, Trenner dahinter): die
        Liste führt ALLE Kandidaten, bei ein paar hundert ist das Finden sonst die Arbeit."""
        cb = QComboBox()
        cands = [str(c) for c in f.options]
        if not cands:
            cb.addItem("keine Einträge mehr")
            cb.setEnabled(False)
            return cb
        cb.addItem("auswählen …")
        bold = {str(m) for m in (f.marked or ())}
        font = cb.font()
        font.setBold(True)
        for i, c in enumerate(cands):
            if c not in bold and i and cands[i - 1] in bold:
                cb.insertSeparator(cb.count())
            cb.addItem(c)
            if c in bold:
                cb.setItemData(cb.count() - 1, font, Qt.FontRole)
        cb.currentIndexChanged.connect(
            lambda i, w=cb, x=f: self.action.emit(x.action, x, w.currentText()) if i > 0 else None)
        return cb

    # ------------------------------------------------------------- Bedienung
    def _remember(self, item, collapsed):
        """Auf-/Zuklappen eines Abschnitts merken (nicht während der Suche)."""
        gid = item.data(0, _FIELD)
        if item.parent() is not None or not isinstance(gid, str) or self.search.text():
            return
        ids = set(settings.get(COLLAPSED_KEY, []))
        settings.put(COLLAPSED_KEY, sorted(ids | {gid} if collapsed else ids - {gid}))

    def _filter(self, text):
        """Zeilen zeigen, in deren Eigenschaft, Wert oder Hilfetext alle Suchwörter vorkommen."""
        words = search_text(text).split()
        for g in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(g)
            shown = 0
            for i in range(top.childCount()):
                child = top.child(i)
                f = child.data(0, _FIELD)
                hay = search_text(f"{f.label} {f.text} {f.tip}")
                hit = all(w in hay for w in words)
                child.setHidden(not hit)
                shown += hit
            top.setHidden(shown == 0)
            if words and shown:
                top.setExpanded(True)                    # Treffer nie zugeklappt verstecken

    def selected_text(self):
        """„Eigenschaft: Wert“ der markierten Zeile (leer ohne Auswahl)."""
        item = self.tree.currentItem()
        f = item.data(0, _FIELD) if item else None
        return f"{f.label}: {f.text}" if f is not None and not isinstance(f, str) else ""

    def _copy(self, value_only=True):
        item = self.tree.currentItem()
        f = item.data(0, _FIELD) if item else None
        if f is None or isinstance(f, str):
            return
        QGuiApplication.clipboard().setText(f.text if value_only else self.selected_text())

    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None or item.parent() is None:
            return
        self.tree.setCurrentItem(item)
        menu = QMenu(self)
        menu.addAction("Wert kopieren", self._copy)
        menu.addAction("Zeile kopieren", lambda: self._copy(value_only=False))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

