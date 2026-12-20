"""
pinout_fetch_dialog.py - Bauteile ▸ Pinning online holen …: die App-Seite von
pinout_fetch.py.

Der Dialog ist zugleich die Bestätigung: Er nennt die Quelle (EasyEDA/LCSC, inoffizielle
Schnittstelle), was gesendet wird (je MPN eine Suchanfrage, sonst nichts aus dem Projekt)
und listet die Halbleiter des offenen Projekts mit ihrem Stand im Puffer der Bauteil-DB
(`part_pinouts`). Angehakt sind die MPNs ohne Stand; abgerufen wird erst mit dem Knopf
„… abrufen“. Der Abruf läuft im Hintergrund (`FetchWorker`), jede Anfrage erscheint im
Protokoll; „Abbrechen“ hält vor dem nächsten Teil an, eine Sperre der Quelle (HTTP 403)
beendet den Lauf — später fortsetzen, nie umgehen.

Die Stände sind Puffer, kein Urteil: package_check meldet sie als „nicht geprüft“, bis
sie über den Skill `pins-uebernehmen` ins Factsheet übernommen sind. Nach dem Abruf bietet
der Dialog an, die Prüfung neu laufen zu lassen.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView,
                               QLabel, QMessageBox, QPlainTextEdit, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

TITLE = "Pinning online holen"
COLS = ("MPN", "Gehäuse (Library)", "Stand im Puffer")


class FetchWorker(QThread):
    """Ruft die MPNs nacheinander ab (easyeda_pinout.fetch_many); `line` je Protokollzeile,
    `done` mit dem Ergebnis-Dict bzw. {"error": Meldung}."""
    line = Signal(str)
    done = Signal(dict)

    def __init__(self, mpns, accept, parent=None):
        super().__init__(parent)
        self.mpns, self.accept = mpns, accept
        self.cancelled = False

    def run(self):
        from partsdb import easyeda_pinout
        try:
            res = easyeda_pinout.fetch_many(self.mpns, log=self.line.emit, accept=self.accept,
                                            stop=lambda: self.cancelled)
        except Exception as e:                         # Sitzung/Netz: Lauf melden, nicht abstürzen
            res = {"error": f"{type(e).__name__}: {e}"}
        self.done.emit(res)


class PinoutFetchDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        import pinout_fetch
        from partsdb import easyeda_pinout
        from partsdb.cli import get_pinouts
        self.win = win
        self.source = easyeda_pinout.SOURCE
        self.worker = None
        self.fetched_any = False
        self.setWindowTitle(TITLE)
        self.resize(820, 620)

        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.families = pinout_fetch.project_mpns(win.proj_dir)
        finally:
            QGuiApplication.restoreOverrideCursor()
        self.filters = {m: pinout_fetch.variant_filter(f) for m, f in self.families.items()}

        lay = QVBoxLayout(self)
        info = QLabel(
            "Quelle: <b>EasyEDA/LCSC</b> (easyeda.com, inoffizielle Schnittstelle der "
            "Bibliothek). Gesendet wird je MPN eine Suchanfrage und der Abruf des gefundenen "
            "Teils — sonst nichts aus dem Projekt. Zwischen zwei Anfragen liegen "
            f"{easyeda_pinout.PAUSE_S:g} s; sperrt die Quelle, endet der Lauf und setzt beim "
            "nächsten Mal fort.<br>Die Stände landen im Puffer der Bauteil-DB und gelten als "
            "<b>ungeprüft</b>, bis sie ins Factsheet übernommen sind.")
        info.setWordWrap(True)
        lay.addWidget(info)

        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemChanged.connect(lambda _i: self._update_button())
        split.addWidget(self.table)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Protokoll der Anfragen")
        split.addWidget(self.log)
        split.setSizes([380, 160])
        lay.addWidget(split, 1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.fetch_btn = self.buttons.addButton("Abrufen", QDialogButtonBox.ActionRole)
        self.fetch_btn.clicked.connect(self._start)
        self.stop_btn = self.buttons.addButton("Abbrechen", QDialogButtonBox.ActionRole)
        self.stop_btn.setVisible(False)
        self.stop_btn.clicked.connect(self._stop)
        self.buttons.rejected.connect(self.close)
        lay.addWidget(self.buttons)

        self._fill(get_pinouts)

    def _fill(self, get_pinouts):
        import pinout_fetch
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.families))
        for r, (mpn, fam) in enumerate(sorted(self.families.items())):
            text, known = pinout_fetch.buffer_state(get_pinouts(mpn), self.source)
            item = QTableWidgetItem(mpn)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked if known else Qt.Checked)
            self.table.setItem(r, 0, item)
            for c, t in ((1, fam or "—"), (2, text)):
                self.table.setItem(r, c, QTableWidgetItem(t))
        self.table.blockSignals(False)
        if not self.families:
            self.log.setPlainText("Keine Halbleiter mit MPN im Projekt (IC/SEMI, über die "
                                  "Library mit einer MPN verknüpft).")
        self._update_button()

    def _checked(self) -> list[str]:
        return [self.table.item(r, 0).text() for r in range(self.table.rowCount())
                if self.table.item(r, 0).checkState() == Qt.Checked]

    def _update_button(self):
        n = len(self._checked())
        self.fetch_btn.setText(f"{n} MPN{'s' if n != 1 else ''} abrufen")
        self.fetch_btn.setEnabled(n > 0 and self.worker is None)

    def _start(self):
        mpns = self._checked()
        self.worker = FetchWorker(mpns, {m: self.filters.get(m) for m in mpns}, self)
        self.worker.line.connect(self.log.appendPlainText)
        self.worker.done.connect(self._done)
        self.table.setEnabled(False)
        self.fetch_btn.setEnabled(False)
        self.stop_btn.setVisible(True)
        self.log.appendPlainText(f"— {len(mpns)} MPNs bei EasyEDA/LCSC abfragen …")
        self.worker.start()

    def _stop(self):
        if self.worker:
            self.worker.cancelled = True
            self.stop_btn.setEnabled(False)
            self.log.appendPlainText("— wird nach der laufenden Anfrage angehalten …")

    def _done(self, res):
        from partsdb.cli import get_pinouts
        self.worker.deleteLater()
        self.worker = None
        self.stop_btn.setVisible(False)
        self.stop_btn.setEnabled(True)
        self.table.setEnabled(True)
        if res.get("error"):
            self.log.appendPlainText(f"— abgebrochen: {res['error']}")
        else:
            self.fetched_any |= bool(res["ok"] or res["not_found"])
            tail = (" — GESPERRT, später fortsetzen" if res["blocked"] else
                    " — angehalten" if res.get("stopped") else "")
            self.log.appendPlainText(
                f"— gefunden {len(res['ok'])}, nicht gefunden {len(res['not_found'])}, "
                f"Fehler {len(res['errors'])}{tail}")
        self._fill(get_pinouts)

    def closeEvent(self, ev):
        if self.worker is not None:                    # Thread nicht mitten im Abruf zerstören
            self._stop()
            ev.ignore()
            return
        super().closeEvent(ev)

    def done(self, r):                                 # Esc/Schließen-Knopf wie closeEvent
        if self.worker is not None:
            self._stop()
            return
        super().done(r)


def open_dialog(win):
    """Dialog zum offenen Projekt; danach auf Wunsch die Prüfung neu laufen lassen."""
    if not getattr(win, "proj_dir", None):
        QMessageBox.information(win, TITLE, "Kein Projekt geöffnet.")
        return
    dlg = PinoutFetchDialog(win)
    dlg.exec()
    if dlg.fetched_any and QMessageBox.question(
            win, TITLE, "Neue Stände im Puffer. Prüfung jetzt neu laufen lassen, damit "
                        "„Gehäuse, Footprint und Pinning“ sie zeigt?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes:
        win._run_stages({"checks"}, "Prüfung läuft")
