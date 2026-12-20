"""Fundstelle anklicken (Plan docs/quellen-nachweis-plan.md, E2): Blatt-Icon im Dock
„Factsheet“ und `show_source` im internen Betrachter — offscreen, mit einer im Test
erzeugten PDF und einem Katalog aus dem Test."""
import os

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMainWindow, QStackedWidget  # noqa: E402

_app = QApplication.instance() or QApplication([])

import bibliography                                  # noqa: E402
import doclibrary                                    # noqa: E402
import factsheet_dock                                # noqa: E402
import window_documents                              # noqa: E402
from pdf_panel import PdfPanel                       # noqa: E402

SRC = {"cite": "X_datasheet", "at": {"table": "7-1", "page": 1}}
DOC = {"type": "datasheet", "name": "X", "rev": "A", "page_offset": 1,
       "source": {"url": "https://example.com/x.pdf", "policy": "latest"},
       "pdf": {"size": 2_718_568}}


@pytest.fixture
def pdf_path(tmp_path):
    doc = pymupdf.open()
    doc.new_page()                                   # Deckblatt: Versatz 1
    p = doc.new_page()
    p.insert_text((50, 160), "Table 7-1. Pin Functions", fontsize=10)
    for i in range(4):
        p.draw_line((50, 170 + i * 18), (290, 170 + i * 18))
    for j in range(4):
        p.draw_line((50 + j * 80, 170), (50 + j * 80, 224))
    for i, row in enumerate((("Pin", "Name", "Function"), ("27", "VDDCORE", "Core"),
                             ("29", "VSW", "Switch"))):
        for j, cell in enumerate(row):
            p.insert_text((54 + j * 80, 183 + i * 18), cell, fontsize=9)
    path = str(tmp_path / "X_Rev-A.pdf")
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setattr(bibliography, "load_documents", lambda: {"X_datasheet": DOC})


class _Window(QMainWindow, window_documents.DocumentsMixin):
    """Das Nötigste des Hauptfensters für `show_source`."""

    def __init__(self):
        super().__init__()
        self.central = QStackedWidget()
        self.setCentralWidget(self.central)
        self.doc_panel = PdfPanel()
        self.central.addWidget(self.doc_panel)
        self.resize(900, 700)


def test_show_source_seite_und_markierung(catalog, pdf_path, monkeypatch):
    monkeypatch.setattr(doclibrary, "local_path", lambda doc, root=None: pdf_path)
    w = _Window()
    assert w.show_source(SRC)
    assert w.doc_panel.key == "lit:X_datasheet" and w.doc_panel.page == 1   # PDF-Seite 2
    marks = [it.rect() for it in w.doc_panel.view._marks]
    assert len(marks) == 1 and marks[0].top() < 160 < marks[0].bottom()      # Beschriftung …
    assert marks[0].bottom() > 220                                           # … + Tabelle
    msg = w.statusBar().currentMessage()
    assert "Tab. 7-1 · S. 1" in msg and "gefunden: Beschriftung und Tabelle" in msg


def test_show_source_fehlende_pdf_fragt(catalog, monkeypatch):
    monkeypatch.setattr(doclibrary, "local_path", lambda doc, root=None: None)
    asked = []
    monkeypatch.setattr(window_documents.QMessageBox, "question",
                        lambda *a, **k: asked.append(a[2]) or window_documents.QMessageBox.No)
    w = _Window()
    assert not w.show_source(SRC)
    assert asked and "(2,7 MB)" in asked[0]
    assert not w.show_source({"cite": "unbekannt"})
    assert "nicht im Literatur-Katalog" in w.statusBar().currentMessage()


def test_dock_icon_quelle_und_doppelklick(catalog):
    """Fundstelle als Blatt-Icon am Eintrag (keine eigene Spalte): Tooltip mit der Stelle,
    Doppelklick öffnet sie; die Pin-Beschreibung steht in der zweiten Spalte."""
    dock = factsheet_dock.FactsheetDock()
    fact = {"section": "power_topology.required_parts", "key": "power_topology",
            "title": "Pflicht-Beschaltung der Pins", "ids": ["vin_cap"], "label": "vin_cap",
            "pins": ["VIN"], "sources": [SRC, {"note": "allgemeine Praxis"}], "pin": None,
            "checkers": ["pin_circuit_check"], "level": "OK", "refs": ["C1"]}
    pin = {"pin": "3", "name": "VIN", "net": "VIN", "state": "geprüft", "checkers": [],
           "facts": ["vin_cap"], "parts": ["C1"], "sources": []}
    summary = {"facts": [fact], "pins": [pin], "companions": [], "unread_sections": [],
               "counts": {"total": 1, "with_fact": 1, "checked": 1, "ground": 0,
                          "unconnected": 0}}
    dock.show_summary({"refdes": "U1", "file": "x.yaml"}, summary)
    assert dock.tree.columnCount() == 3
    assert dock.tree.headerItem().text(1) == "Prüfung/Beschreibung"
    pins_group, facts_group = dock.tree.topLevelItem(0), dock.tree.topLevelItem(1)
    assert pins_group.child(0).icon(0).isNull()                 # Pins: noch ohne Quelle
    item = facts_group.child(0).child(0)
    assert not item.icon(0).isNull()
    tip = dock._source_tip(item.data(0, factsheet_dock._SOURCES))
    assert "Tab. 7-1" in tip and "allgemeine Praxis" in tip
    got = []
    dock.source_requested.connect(got.append)
    dock._on_double_click(item, 0)
    assert got == [SRC]


def test_dock_pin_beschreibung_in_spalte_zwei(catalog):
    dock = factsheet_dock.FactsheetDock()
    desc = "Schaltknoten des internen Buck-Reglers: Drossel nach VDDCORE; " * 3
    fact = {"section": "pins", "key": "pins", "title": "Pin-Übersicht", "ids": [],
            "label": "VSW", "description": desc.strip(), "pins": ["VSW"], "sources": [],
            "pin": "VSW", "checkers": [], "level": None, "refs": []}
    summary = {"facts": [fact], "pins": [], "companions": [], "unread_sections": [],
               "counts": {"total": 0, "with_fact": 0, "checked": 0, "ground": 0,
                          "unconnected": 0}}
    dock.show_summary({"refdes": "U1", "file": "x.yaml"}, summary)
    item = dock.tree.topLevelItem(1).child(0).child(0)
    assert item.text(0) == "VSW" and item.text(1) == desc.strip()
    assert item.toolTip(1) == desc.strip()
    assert dock.tree.columnWidth(1) <= factsheet_dock.DESCRIPTION_MAX_PX
