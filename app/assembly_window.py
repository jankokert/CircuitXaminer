"""
assembly_window.py - Das eigene Fenster des Bestückungsplans (zweiter Bildschirm).

Das Fenster ist nur der Rahmen: das Panel (assembly_panel.py, Ansicht mit Werkzeugleiste)
gehört dem Hauptfenster, das es hineinsetzt und beim Schließen zurückholt
(window_assembly.py). Es ist ein eigenständiges Fenster (eigener Eintrag in der
Taskleiste) mit Statuszeile; Hell/Dunkel folgt der App-Palette.
"""
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QMainWindow


class AssemblyWindow(QMainWindow):
    closed = Signal()                               # Fenster wird geschlossen
    geometry_changed = Signal()                     # verschoben/Größe geändert (gebündelt)

    def __init__(self, panel, title):
        super().__init__()                          # ohne Elternteil: darf hinter das Hauptfenster
        self.setWindowTitle(title)
        self.resize(900, 700)
        self.setCentralWidget(panel)
        panel.show()                                # kam verborgen aus dem Stapel
        self.statusBar()                            # Statuszeile anlegen
        self._moved = QTimer(self)
        self._moved.setSingleShot(True)
        self._moved.setInterval(500)
        self._moved.timeout.connect(self.geometry_changed)

    def moveEvent(self, ev):
        self._moved.start()
        super().moveEvent(ev)

    def resizeEvent(self, ev):
        self._moved.start()
        super().resizeEvent(ev)

    def closeEvent(self, ev):
        self.closed.emit()
        super().closeEvent(ev)
