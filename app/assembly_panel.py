"""
assembly_panel.py - Bestückungsplan mit seiner Werkzeugleiste.

Das Panel ist die Einheit, die entweder in der zentralen Fläche des Hauptfensters oder im
eigenen Fenster (assembly_window.py) sitzt - die Werkzeugleiste ist also in beiden Fällen
da: RefDes suchen, um 90° drehen, Platine wenden (TOP/BOT), die Hervorhebung des
gewählten Bauteils (Fadenkreuz oder Schein, nie beides), Platinenoberfläche und
Bestückungsdruck (beides aus = Bestückungsplan) und das eigene Fenster. Die Symbole
(assembly_icons.py) folgen der Textfarbe des Designs.

Rechts kann eine Seitenleiste eines Plugins sitzen (`set_side_widget` mit ihren
Betriebsarten als Knöpfe), die mit diesen Knöpfen auf- und zugeht (`mode_changed`); das
Panel kennt ihren Inhalt nicht. Vor „Eigenes Fenster“ kann sie einen eigenen Knopf setzen
(`set_export`), vor die Betriebsarten ein eigenes Widget (`set_bar_widget`). Ebenen der
Plugins (`view.overlays`) bekommen mit `add_overlay_toggle` einen Knopf zum Ein-/Ausblenden. Liegen Markierungen auf der anderen Seite der Platine, zeigt die Leiste
„n auf BOT“; ein Klick wendet dorthin.
"""
from PySide6.QtCore import Qt, QEvent, QSize, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (QCompleter, QLabel, QLineEdit, QSizePolicy, QSplitter,
                               QToolBar, QToolButton, QVBoxLayout, QWidget)

import assembly_icons
from assembly_view import AssemblyView
from refsort import sort_refs

SIDE_LABEL = {"top": "Oberseite (TOP)", "bottom": "Unterseite (BOT)"}
HIGHLIGHT_ACTIONS = (("crosshair", "Fadenkreuz", "Gewählte Bauteile mit einem Zielkreuz zeigen"),
                     ("glow", "Glow", "Schein um die gewählten Bauteile"))
LAYER_ACTIONS = (("surface", "PCB-Oberfläche", "Platine mit Lötstopplack, Kupfer, Pads und Vias"),
                 ("silkscreen", "Silkscreen", "Bestückungsdruck der Platine"))
NO_SURFACE = ("Das Layout-Modell enthält noch keine Platinenoberfläche: Projekt neu "
              "importieren (Ansicht ▸ Neu Rendern).")
SIDE_SHORT = {"top": "TOP", "bottom": "BOT"}
SIDE_WIDTH = 360                                    # Breite der Seitenleiste beim ersten Öffnen
ICON_PX = 22


class AssemblyPanel(QWidget):
    search_requested = Signal(str)                  # RefDes aus dem Suchfeld
    view_settings_changed = Signal()                # Drehung, Hervorhebung, Lagen
    float_requested = Signal(bool)                  # Plan ins eigene Fenster / zurück
    mode_changed = Signal(str)                      # Seitenleiste: Betriebsart oder ""

    def __init__(self):
        super().__init__()
        self.view = AssemblyView()
        bar = self.bar = QToolBar(self)
        bar.setIconSize(QSize(ICON_PX, ICON_PX))
        self._icons = []                            # (Aktion, Symbolname)

        self.search = QLineEdit()
        self.search.setPlaceholderText("RefDes suchen …")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(200)
        self.search.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.search.setToolTip("RefDes eingeben und Eingabetaste (Strg+F springt hierher)")
        self.search.returnPressed.connect(self._search)
        self._lens = self.search.addAction(assembly_icons.icon("search", "#888888"),
                                           QLineEdit.LeadingPosition)
        self._icons.append((self._lens, "search"))
        bar.addWidget(self.search)
        find = QShortcut(QKeySequence(QKeySequence.Find), self)
        find.setContext(Qt.WidgetWithChildrenShortcut)
        find.activated.connect(self._focus_search)

        bar.addSeparator()
        turn = bar.addAction("Drehen 90°")
        self._icons.append((turn, "rotate"))
        turn.setToolTip("Ansicht um 90° im Uhrzeigersinn drehen")
        turn.triggered.connect(self._rotate)
        flip = bar.addAction("Flip Board")
        self._icons.append((flip, "flip"))
        flip.setToolTip("Platine wenden: Blick auf die andere Seite")
        flip.triggered.connect(self.view.flip)
        self.side_label = QLabel("")
        self.side_label.setContentsMargins(6, 0, 6, 0)
        bar.addWidget(self.side_label)
        self.view.side_changed.connect(
            lambda side: self.side_label.setText(SIDE_LABEL[side]))
        self.other_marks = QToolButton()            # Markierungen auf der anderen Seite
        self.other_marks.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.other_marks.setToolTip("Markierungen auf der anderen Seite: Platine wenden")
        self.other_marks.clicked.connect(self._to_other_marks)
        self._other_marks = bar.addWidget(self.other_marks)
        self._other_marks.setVisible(False)
        self.view.markings_changed.connect(self._marks_changed)

        bar.addSeparator()
        group = QActionGroup(self)                  # entweder - oder, beide dürfen aus sein
        group.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        self.highlights = {}
        for key, text, tip in HIGHLIGHT_ACTIONS:
            act = QAction(text, group)
            act.setCheckable(True)
            act.setToolTip(tip)
            act.triggered.connect(self._highlight)
            bar.addAction(act)
            self.highlights[key] = act
            self._icons.append((act, key))

        bar.addSeparator()
        self.layer_actions = {}
        for key, text, tip in LAYER_ACTIONS:
            act = bar.addAction(text)
            act.setCheckable(True)
            act.setToolTip(f"{text}: {tip}")
            act.triggered.connect(self._layers)
            self.layer_actions[key] = act
            self._icons.append((act, key))
        self.pins_action = bar.addAction("Pin-Nummern")
        self.pins_action.setCheckable(True)
        self.pins_action.setToolTip("Pin-Nummern der Footprints zeigen (ab einer "
                                    "Zoomstufe, in der sie lesbar sind)")
        self.pins_action.triggered.connect(self._pins)
        self._icons.append((self.pins_action, "pins"))
        self.nets_action = bar.addAction("Netznamen")
        self.nets_action.setCheckable(True)
        self.nets_action.setToolTip("Netznamen auf die Leiterbahnen der Platinenoberfläche "
                                    "schreiben (ab einer Zoomstufe, in der sie in die Bahn passen)")
        self.nets_action.triggered.connect(self._nets)
        self._icons.append((self.nets_action, "nets"))
        self._overlay_anchor = bar.addSeparator()   # Knöpfe der Plugin-Ebenen davor
        self._overlay_anchor.setVisible(False)
        self.overlay_actions = {}
        self._overlay_wanted = {}                   # gemerkte Sichtbarkeit je Ebene

        space = QWidget()
        space.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        bar.addWidget(space)
        self._bar_slot = None                       # Platz für ein Widget der Seitenleiste
        self._modes = QActionGroup(self)
        self._modes.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        self.mode_actions = {}
        self.side_opener = None                     # fn(mode, activate) der Seitenleiste
        self._mode_sep = bar.addSeparator()
        self._mode_sep.setVisible(False)
        self.export_action = bar.addAction("Exportieren")   # Ziel setzt die Seitenleiste
        self.export_action.setVisible(False)
        self._icons.append((self.export_action, "export"))
        self.float_action = bar.addAction("Eigenes Fenster")
        self.float_action.triggered.connect(
            lambda: self.float_requested.emit(not self._floating))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(bar)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.view)
        self.side = QWidget()                       # Platz für die Seitenleiste
        self.side_layout = QVBoxLayout(self.side)
        self.side_layout.setContentsMargins(0, 0, 0, 0)
        self.side.hide()
        self.split.addWidget(self.side)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        lay.addWidget(self.split, 1)
        self._side_width = SIDE_WIDTH
        self._names = None
        self._floating = False
        self.set_floating(False)

    # ------------------------------------------------------------ Einstellungen
    def apply_settings(self, rotation, highlight, surface=False, silk=False, pins=False,
                       overlays=None, nets=False):
        """Gemerkte Drehung, Hervorhebung, Lagen, Pin-Nummern, Netznamen und Sichtbarkeit
        der Plugin-Ebenen ({Name: bool}) setzen (vor dem ersten Zeichnen)."""
        self.view.set_pin_numbers(pins)
        self.pins_action.setChecked(self.view.pin_numbers)
        self.view.set_net_names(nets)
        self.nets_action.setChecked(self.view.net_names)
        self._overlay_wanted = dict(overlays or {})
        for name, act in self.overlay_actions.items():
            self._set_overlay(name, self._overlay_wanted.get(name, True))
        self.view.set_layers(surface, silk)
        self.layer_actions["surface"].setChecked(self.view.surface)
        self.layer_actions["silkscreen"].setChecked(self.view.silk)
        self.view.rotation = rotation if rotation in (0, 90, 180, 270) else 0
        self.view.set_highlight(highlight)
        for key, act in self.highlights.items():
            act.setChecked(key == self.view.highlight)

    def _highlight(self):
        self.view.set_highlight(next((k for k, a in self.highlights.items() if a.isChecked()),
                                     "none"))
        self.view_settings_changed.emit()

    def _layers(self):
        self.view.set_layers(self.layer_actions["surface"].isChecked(),
                             self.layer_actions["silkscreen"].isChecked())
        self.view_settings_changed.emit()

    def set_surface_available(self, on):
        """Ohne Oberfläche im Layout-Modell sind die beiden Knöpfe gesperrt."""
        for key, text, tip in LAYER_ACTIONS:
            act = self.layer_actions[key]
            act.setEnabled(on)
            act.setToolTip(f"{text}: {tip}" if on else NO_SURFACE)
        self.nets_action.setEnabled(on)

    def _pins(self):
        self.view.set_pin_numbers(self.pins_action.isChecked())
        self.view_settings_changed.emit()

    def _nets(self):
        self.view.set_net_names(self.nets_action.isChecked())
        self.view_settings_changed.emit()

    # ------------------------------------------------------------ Ebenen der Plugins
    def add_overlay_toggle(self, name, layer, text, tip, icon):
        """Ebene `layer` (Objekt mit `visible`, `paint`) als `view.overlays[name]` und ihr
        Knopf zum Ein-/Ausblenden (versteckt bis `set_overlay_available`)."""
        self.view.overlays[name] = layer
        act = QAction(text, self)
        act.setCheckable(True)
        act.setToolTip(tip)
        act.setVisible(False)
        act.triggered.connect(lambda on, n=name: (self._set_overlay(n, on),
                                                  self.view_settings_changed.emit()))
        self.bar.insertAction(self._overlay_anchor, act)
        self.overlay_actions[name] = act
        self._icons.append((act, icon))
        self._set_overlay(name, self._overlay_wanted.get(name, True))
        self._apply_icons()

    def _set_overlay(self, name, on):
        self.view.overlays[name].visible = bool(on)
        self.overlay_actions[name].setChecked(bool(on))
        self.view.viewport().update()

    def set_overlay_available(self, name, on):
        """Knopf der Ebene nur, wenn es etwas zu zeigen gibt."""
        if name in self.overlay_actions:
            self.overlay_actions[name].setVisible(bool(on))

    def overlay_visibility(self):
        """{Name: sichtbar} der Plugin-Ebenen (zum Merken)."""
        return {**self._overlay_wanted,
                **{n: lay.visible for n, lay in self.view.overlays.items()}}

    def set_floating(self, on):
        """Knopf an den Fensterzustand angleichen."""
        self._floating = bool(on)
        self.float_action.setText("In die Hauptansicht" if on else "Eigenes Fenster")
        self.float_action.setToolTip(
            "Plan in die Hauptansicht zurückholen" if on else
            "Plan in ein eigenes Fenster lösen (zweiter Bildschirm)")
        self._apply_icons()

    # ------------------------------------------------------------ Symbole
    def _apply_icons(self):
        colour = self.palette().color(QPalette.ButtonText)
        for action, name in self._icons:
            action.setIcon(assembly_icons.icon(name, colour))
        self.float_action.setIcon(
            assembly_icons.icon("dock" if self._floating else "window", colour))

    def changeEvent(self, ev):
        super().changeEvent(ev)
        if ev.type() == QEvent.PaletteChange and hasattr(self, "float_action"):
            self._apply_icons()                     # helles/dunkles Design

    # ------------------------------------------------------------ Seitenleiste
    def set_side_widget(self, widget, modes=(), opener=None):
        """Inhalt der Seitenleiste setzen und ihre Betriebsarten als Knöpfe
        (`modes` = [(Schlüssel, Text, Tooltip)], Symbol = Schlüssel, assembly_icons);
        `opener(mode, activate)` öffnet sie von außen (Wiederherstellen beim Start)."""
        while self.side_layout.count():
            old = self.side_layout.takeAt(0).widget()
            if old is not None:
                old.setParent(None)
        if widget is not None:
            self.side_layout.addWidget(widget)
        for key, text, tip in modes:
            if key in self.mode_actions:
                continue
            act = QAction(text, self._modes)
            act.setCheckable(True)
            act.setToolTip(tip)
            act.triggered.connect(self._mode)
            self.bar.insertAction(self._mode_sep, act)
            self.mode_actions[key] = act
            self._icons.append((act, key))
        self._apply_icons()
        self.side_opener = opener
        for act in self.mode_actions.values():
            act.setVisible(widget is not None)
        self._mode_sep.setVisible(widget is not None)
        if widget is None:
            self.set_mode("")

    def set_bar_widget(self, widget):
        """Widget der Seitenleiste (z. B. eine Auswahl) links vor die Betriebsarten."""
        if self._bar_slot is None and self.mode_actions:
            self._bar_slot = self.bar.insertWidget(next(iter(self.mode_actions.values())),
                                                   widget)

    def set_export(self, text, tip, slot):
        """Knopf vor „Eigenes Fenster“ (z. B. Export der Inbetriebnahme); None = keiner."""
        act = self.export_action
        try:
            act.triggered.disconnect()
        except (RuntimeError, TypeError):
            pass
        act.setVisible(slot is not None)
        if slot is not None:
            act.setText(text)
            act.setToolTip(tip)
            act.triggered.connect(slot)

    def mode(self):
        return next((k for k, a in self.mode_actions.items() if a.isChecked()), "")

    def set_mode(self, mode):
        """Betriebsart setzen (ohne Signal); "" schließt die Seitenleiste."""
        for key, act in self.mode_actions.items():
            act.setChecked(key == mode)
        self._show_side(bool(mode))

    def _mode(self):
        self._show_side(bool(self.mode()))
        self.mode_changed.emit(self.mode())

    def _show_side(self, on):
        if on == self.side.isVisible():
            return
        if not on:
            self._side_width = self.side.width() or self._side_width
        self.side.setVisible(on)
        if on:
            total = self.split.width()
            self.split.setSizes([max(total - self._side_width, 200), self._side_width])

    def side_width(self):
        return self.side.width() if self.side.isVisible() else self._side_width

    def set_side_width(self, width):
        if width:
            self._side_width = int(width)

    # ------------------------------------------------------------ Markierungen
    def _marks_changed(self, here, other):
        side = "bottom" if self.view.side == "top" else "top"
        self.other_marks.setText(f"{other} auf {SIDE_SHORT[side]} ▸")
        self._other_marks.setVisible(other > 0)

    def _to_other_marks(self):
        self.view.flip()
        self.view.reveal([m["name"] for m in self.view.marks.items])

    def _rotate(self):
        self.view.rotate_view()
        self.view_settings_changed.emit()

    # ------------------------------------------------------------ Suche
    def set_names(self, names):
        """Vorschlagsliste des Suchfelds (RefDes)."""
        names = sort_refs(names)
        if names == self._names:
            return
        self._names = names
        completer = QCompleter(names, self.search)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.activated.connect(self.search_requested)
        self.search.setCompleter(completer)

    def _focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def _search(self):
        text = self.search.text().strip()
        if text:
            self.search_requested.emit(text)
