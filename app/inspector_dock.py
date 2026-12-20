"""
inspector_dock.py - Dock „Eigenschaften“ (rechts): EIN Panel für alles, was man anklickt
— Bauteil, Block, Netz, Stecker, Projekt, Ex-Spezifikation, Barriere, Interface,
Ansicht. Lesen und Einstellen stehen in derselben Liste.

Inhalt ist ein `inspector_model.Sheet` (Erzeuger: part_props, config_props,
project_props, net_info, ex_interfaces, Plugins). Kopf = Titel, Kennzeichen und
Statuszeile, darunter das Property-Grid, darunter ein optionaler Schlusssatz. Gemeldet
werden der Gegenstand und das Field; das Fenster verteilt (window_config).
"""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDockWidget, QLabel, QVBoxLayout, QWidget

import severity
from property_grid import PropertyGrid


def _colors():
    return {"ok": "#2e9e4f", "info": "#0a58ca", "warn": severity.css("WARNUNG"),
            "error": severity.css("FEHLER")}


class PropertiesDock(QDockWidget):
    edited = Signal(object, object, object)              # Subject, Field, Wert
    action = Signal(object, str, object, object)         # Subject, Aktion, Field, Nutzlast

    def __init__(self, parent=None):
        super().__init__("Eigenschaften", parent)
        self.setObjectName("PropertiesDock")
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.setMinimumWidth(260)
        self.subject = None                              # gezeigter Gegenstand

        root = QWidget(self)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        self.head = QLabel()
        self.head.setTextFormat(Qt.RichText)
        self.head.setWordWrap(True)
        self.head.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.head)
        self.grid = PropertyGrid()
        self.grid.edited.connect(lambda f, v: self.edited.emit(self.subject, f, v))
        self.grid.action.connect(lambda name, f, arg: self.action.emit(self.subject, name, f, arg))
        lay.addWidget(self.grid, 1)
        self.foot = QLabel()
        self.foot.setWordWrap(True)
        self.foot.hide()
        lay.addWidget(self.foot)
        self.setWidget(root)
        self.show_message("Bauteil anklicken oder doppelklicken …")

    def is_open(self):
        """Dock offen — auch wenn es gerade hinter einem anderen Tab liegt."""
        return self.toggleViewAction().isChecked()

    def show_message(self, text):
        """Nichts zu zeigen: nur ein Satz."""
        self.subject = None
        self.head.setText(html.escape(text))
        self.grid.set_groups(())
        self.foot.hide()

    def show_sheet(self, sheet, front=False):
        """Sheet zeigen; front=True holt das Dock nach vorn."""
        self.subject = sheet.subject
        c = _colors()
        head = f"<b style='font-size:13px'>{html.escape(sheet.title)}</b>"
        for text, level in sheet.badges:
            head += f" &nbsp;<span style='color:{c[level]}'>[{html.escape(text)}]</span>"
        if sheet.status:
            level, lead, rest = sheet.status
            head += (f"<div style='margin-top:3px'><span style='color:{c[level]}'>"
                     f"{html.escape(lead)}</span> {html.escape(rest)}</div>")
        self.head.setText(head)
        self.grid.set_groups(sheet.groups)
        self.foot.setText(sheet.footer)
        self.foot.setVisible(bool(sheet.footer))
        if front:
            self.show()
            self.raise_()
