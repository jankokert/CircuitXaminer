"""
literature_dialog.py - Intern ▸ Literaturverzeichnis: Bestand und Download der Dokumente.

Zeigt jeden Eintrag des Literatur-Katalogs (`knowledge/documents.yaml`) mit einer Lampe:

    grün   vorhanden, Prüfsumme = gepinnte Revision
    gelb   abweichende Datei bzw. beim Hersteller eine andere Datei geladen (Kandidat,
           neue Revision?) — die gepinnte fehlt
    rot    fehlt (mit Online-Quelle: laden; ohne: Datei zuordnen)
    blau   wird gerade geladen

Geladen wird über die Browser-Engine (QtWebEngine): sie kommt auch durch den Bot-Schutz
von ST/ADI, an dem direkte Skript-Anfragen scheitern (gemessen 2026-10-16). Prüfen und
Ablegen macht `docfetch.store` — dieselbe Logik wie auf der Kommandozeile.

Gesucht wird erst im Team-Verzeichnis des Projekts (SVN, `inputs: datasheets:`), dann
im Cache; *Ins Team-Verzeichnis …* kopiert ein Dokument mit Standardnamen in den Ordner
seiner Gruppe im Bauteilagenten (committen macht der Benutzer).

Beim Öffnen eines Projekts fragt `check_on_start` einmal je Programmlauf nach, wenn
Dokumente fehlen (Schalter `CHECK_ON_START`).
"""
import os
import urllib.parse

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QFileDialog,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QListWidget,
                               QMenu, QMessageBox, QProgressBar, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

import paths  # noqa: F401  (Suchpfade)
import bibliography  # noqa: F401                   # setzt den Cache-Ort aus den Einstellungen
import docfetch
import doclibrary
import doclinks

# Interner Schalter (Define): beim Öffnen eines Projekts einmal je Programmlauf fragen,
# ob fehlende Literatur geladen werden soll. Aus (2026-11-27): die Frage kam bei jedem
# Start; fehlende Dokumente zeigt Intern ▸ Literaturverzeichnis auf Wunsch.
CHECK_ON_START = False
WHERE_LABELS = {"team": "Team", "cache": "Cache", "lokal": "lokal"}

# Interner Schalter (Define): so lange (s) darf ein Download über die Browser-Engine
# dauern, bevor er als fehlgeschlagen gilt.
WEB_TIMEOUT_S = 120

GREEN, AMBER, RED, BLUE = "#2e9e44", "#e0a100", "#d23c3c", "#3b7ddd"
KIND_LABELS = {"datasheet": "Datenblatt", "application_note": "Applikationsschrift",
               "reference_schematic": "Referenzschaltplan", "standard": "Norm",
               "schematic": "Schaltplan", "assembly_drawing": "Bestückungsplan"}

def doc_state(doc):
    """(Farbe, Text) der Lampe eines Katalog-Eintrags."""
    hit = doclibrary.find(doc)
    if hit:
        _path, _where, how = hit
        if how == "sha":
            return GREEN, "vorhanden"
        if how:
            return GREEN, f"vorhanden ({doclibrary.SAME_LABELS[how]})"
        return AMBER, "abweichende Datei (nicht die gepinnte Revision)"
    if docfetch.candidates(doc):
        return AMBER, "fehlt — beim Hersteller liegt eine andere Datei (Kandidat, neue Revision?)"
    if doclibrary.is_manual(doc):
        return RED, "fehlt — keine Online-Quelle, Datei zuordnen"
    return RED, "fehlt"


def missing_summary(catalog):
    """(fehlende mit Online-Quelle, deren Größe in Byte, fehlende ohne Online-Quelle)."""
    n = size = manual = 0
    for doc in catalog.values():
        if doclibrary.local_path(doc):
            continue
        if doclibrary.is_manual(doc):
            manual += 1
        else:
            n += 1
            size += (doc.get("pdf") or {}).get("size") or 0
    return n, size, manual


def _mb(size):
    return f"{size / 1e6:.1f} MB".replace(".", ",") if size else ""


def _lamp(color):
    pm = QPixmap(14, 14)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(QColor(color).darker(140))
    p.drawEllipse(1, 1, 12, 12)
    p.end()
    return QIcon(pm)


def _rev_text(doc):
    parts = [doc.get("doc_id"), f"Rev. {doc['rev']}" if doc.get("rev") else None, doc.get("date")]
    return " · ".join(str(x) for x in parts if x)


def _source_text(doc):
    if doclibrary.is_manual(doc):
        return "nur lokal"
    url = doclibrary.online_url(doc)
    return urllib.parse.urlparse(url).netloc.removeprefix("www.") if url else "—"


# ---------------------------------------------------------------- Download
class WebFetcher(QObject):
    """Lädt Katalog-Dokumente nacheinander über die Browser-Engine (eigenes,
    flüchtiges Profil; PDF-Anzeige aus, damit ein PDF als Download ankommt)."""
    progress = Signal(str, int, int)                 # Schlüssel, geladen, gesamt (-1 = unbekannt)
    finished = Signal(str, dict)                     # Schlüssel, Ergebnis wie docfetch.store

    def __init__(self, parent=None):
        super().__init__(parent)
        self._profile = None                         # Browser-Engine erst beim ersten Download
        self._queue, self._cur, self._page, self._dl = [], None, None, None
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._timeout)

    def busy(self):
        return self._cur is not None or bool(self._queue)

    def enqueue(self, items):
        self._queue += [it for it in items if it[0] not in {k for k, _ in self._queue}]
        if self._cur is None:
            self._next()

    def cancel(self):
        dropped, self._queue = self._queue, []
        for key, _doc in dropped:
            self.finished.emit(key, {"status": docfetch.FAILED, "message": "abgebrochen"})
        if self._dl is not None:
            self._dl.cancel()
        elif self._cur is not None:
            self._finish({"status": docfetch.FAILED, "message": "abgebrochen"})

    def _next(self):
        if not self._queue:
            self._cur = None
            return
        from PySide6.QtWebEngineCore import QWebEnginePage
        if self._profile is None:
            from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
            self._profile = QWebEngineProfile(self)  # flüchtig (off the record)
            st = self._profile.settings()
            st.setAttribute(QWebEngineSettings.PdfViewerEnabled, False)
            st.setAttribute(QWebEngineSettings.PluginsEnabled, False)
            self._profile.downloadRequested.connect(self._on_download)
        self._cur = self._queue.pop(0)
        self._dl = None
        res = docfetch.from_archive(self._cur[1])        # aus demselben, eben geladenen ZIP
        if res:
            self._page = None
            QTimer.singleShot(0, lambda: self._finish(res))
            return
        self._page = QWebEnginePage(self._profile, self)
        self._page.loadFinished.connect(self._on_loaded)
        self._page.load(QUrl(doclibrary.online_url(self._cur[1])))
        self._timer.start(WEB_TIMEOUT_S * 1000)

    def _on_loaded(self, ok):
        """Seite statt Datei? Kommt kurz nach dem Laden kein Download, gilt es als Fehlschlag."""
        if ok and self._dl is None:
            key = self._cur[0] if self._cur else None
            QTimer.singleShot(8000, lambda: self._no_pdf(key))

    def _no_pdf(self, key):
        if self._cur and self._cur[0] == key and self._dl is None:
            self._finish({"status": docfetch.FAILED,
                          "message": "Hersteller liefert eine Seite statt des PDF (Quelle öffnen)"})

    def _on_download(self, dl):
        if self._cur is None or self._dl is not None:
            dl.cancel()
            return
        key = self._cur[0]
        self._dl = dl
        dl.setDownloadDirectory(docfetch.download_dir())
        dl.setDownloadFileName(f"{key}.part")
        dl.receivedBytesChanged.connect(lambda: self.progress.emit(key, dl.receivedBytes(), dl.totalBytes()))
        dl.isFinishedChanged.connect(lambda: self._on_dl_done(dl))
        dl.accept()

    def _on_dl_done(self, dl):
        if not dl.isFinished() or self._cur is None or dl is not self._dl:
            return
        from PySide6.QtWebEngineCore import QWebEngineDownloadRequest
        path = os.path.join(dl.downloadDirectory(), dl.downloadFileName())
        if dl.state() == QWebEngineDownloadRequest.DownloadCompleted:
            res = docfetch.store(self._cur[1], path)
        else:
            if os.path.exists(path):
                os.remove(path)
            reason = dl.interruptReasonString() or "abgebrochen"
            res = {"status": docfetch.FAILED, "message": f"Download abgebrochen: {reason}"}
        self._finish(res)

    def _timeout(self):
        if self._dl is not None:
            self._dl.cancel()                        # -> _on_dl_done meldet den Abbruch
        else:
            self._finish({"status": docfetch.FAILED, "message": "keine Antwort vom Hersteller"})

    def _finish(self, res):
        self._timer.stop()
        key = self._cur[0]
        if self._page is not None:
            self._page.deleteLater()
        self._cur, self._page, self._dl = None, None, None
        self.finished.emit(key, res)
        QTimer.singleShot(0, self._next)


# ---------------------------------------------------------------- Dialog
class LiteratureDialog(QDialog):
    COLS = ("", "Dokument", "Titel", "Revision", "Art", "Quelle", "Ort", "Projekt", "Größe",
            "Status")

    def __init__(self, parent=None, project_docs=None):
        """`project_docs`: Katalog-Dokumente der Bauteile des geöffneten Projekts
        {Schlüssel: Gruppe des Bauteils} (`project_documents`); None = ohne Projekt."""
        super().__init__(parent)
        self.project_docs = project_docs or {}
        self._rows = None
        self.setWindowTitle("Literaturverzeichnis")
        self.resize(1180, 560)
        self.catalog = doclibrary.load_catalog()
        self.keys = list(self.catalog)
        self.fetcher = WebFetcher(self)
        self.fetcher.progress.connect(self._on_progress)
        self.fetcher.finished.connect(self._on_finished)
        self._results = {}
        self._run_total = self._run_done = 0

        lay = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.info)

        self.table = QTableWidget(len(self.keys), len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)   # Strg/Umschalt, Strg+A
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        for c in range(len(self.COLS)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._open_file())
        lay.addWidget(self.table, 1)

        self.unknown_label = QLabel()
        self.unknown = QListWidget()
        self.unknown.setMaximumHeight(110)
        self.unknown.itemDoubleClicked.connect(
            lambda it: QDesktopServices.openUrl(QUrl.fromLocalFile(it.data(Qt.UserRole))))
        lay.addWidget(self.unknown_label)
        lay.addWidget(self.unknown)

        self.bar = QProgressBar()
        self.bar.setVisible(False)
        lay.addWidget(self.bar)

        # Aktionen der ausgewählten Zeile: EIN Menü „Auswahl“, dasselbe per Rechtsklick.
        self.sel_menu = QMenu(self)
        self.a_load = self.sel_menu.addAction("Laden (erneut)", self._load_selected)
        self.a_team = self.sel_menu.addAction("Ins Team-Verzeichnis …", self._to_team)
        self.a_assign = self.sel_menu.addAction("Datei zuordnen …", self._assign)
        self.sel_menu.addSeparator()
        self.a_open = self.sel_menu.addAction("Datei öffnen", self._open_file)
        self.a_src = self.sel_menu.addAction("Quelle öffnen", self._open_source)
        self.sel_menu.addSeparator()
        self.a_copy = self.sel_menu.addAction("Kopieren", self._copy)
        self.a_copy.setShortcut(QKeySequence.Copy)
        self.a_all = self.sel_menu.addAction("Alles markieren", self.table.selectAll)
        self.a_all.setShortcut(QKeySequence.SelectAll)
        for a in (self.a_copy, self.a_all):              # Tastenkürzel auch ohne offenes Menü
            a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            self.table.addAction(a)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(
            lambda pos: self.sel_menu.exec(self.table.viewport().mapToGlobal(pos)))
        dir_menu = QMenu(self)
        self.a_tdir = dir_menu.addAction("Team-Verzeichnis", self._open_team)
        dir_menu.addAction("Cache", self._open_cache)

        row = QHBoxLayout()
        self.b_all = self._button(row, "Fehlende laden", self._load_missing)
        self.b_proj = self._button(row, "Projekt → Team", self._project_to_team)
        self.b_sel = self._menu_button(row, "Auswahl", self.sel_menu)
        self.b_check = self._button(row, "Prüfen", self._recheck)
        self._menu_button(row, "Ordner", dir_menu)
        row.addStretch(1)
        self.b_cancel = self._button(row, "Abbrechen", self.fetcher.cancel)
        self._button(row, "Schließen", self.close)
        lay.addLayout(row)
        self.b_all.setToolTip("Alle fehlenden Dokumente mit Online-Quelle vom Hersteller laden")
        self.b_check.setToolTip("Bestand neu prüfen (Team-Verzeichnis neu einlesen)")

        QApplication.setOverrideCursor(Qt.WaitCursor)   # erster Lauf: Fingerabdrücke lesen
        try:
            for r in range(len(self.keys)):
                self._fill_row(r)
            self._fill_unknown()
        finally:
            QApplication.restoreOverrideCursor()
        self._update_info()
        self._update_buttons()

    @staticmethod
    def _button(row, text, slot):
        b = QPushButton(text)
        b.clicked.connect(slot)
        row.addWidget(b)
        return b

    @staticmethod
    def _menu_button(row, text, menu):
        b = QPushButton(text)
        b.setMenu(menu)
        row.addWidget(b)
        return b

    # -- Tabelle
    def _fill_row(self, r, busy=None):
        key = self.keys[r]
        doc = self.catalog[key]
        color, text = (BLUE, busy) if busy else doc_state(doc)
        res = self._results.get(key)
        if res and not busy and res.get("status") not in (docfetch.OK,):
            text = f"{text} · {res['message']}"
        hit = None if busy else doclibrary.find(doc)
        p = hit[0] if hit else doclibrary.expected_path(doc)
        cells = ("", key, doc.get("title") or "", _rev_text(doc),
                 KIND_LABELS.get(doc.get("type"), doc.get("type") or ""), _source_text(doc),
                 WHERE_LABELS.get(hit[1], "") if hit else "",
                 "✓" if key in self.project_docs else "",
                 _mb((doc.get("pdf") or {}).get("size")), text)
        for c, val in enumerate(cells):
            it = QTableWidgetItem(val)
            if c == 0:
                it.setIcon(_lamp(color))
                it.setToolTip(text)
            if c == 1 and p:
                it.setToolTip(p)
            if c == 2:
                it.setToolTip(doc.get("title") or "")
            if c in (6, 9):
                it.setToolTip(p if c == 6 and p else text)
            if c == 7 and key in self.project_docs:
                it.setToolTip("gilt für ein Bauteil des geöffneten Projekts")
            self.table.setItem(r, c, it)

    def _row_of(self, key):
        return self.keys.index(key)

    def _selected_keys(self):
        return [self.keys[i.row()] for i in self.table.selectionModel().selectedRows()]

    def _update_info(self):
        n, size, manual = missing_summary(self.catalog)
        have = sum(1 for d in self.catalog.values() if doclibrary.local_path(d))
        team = doclibrary.team_dirs()
        parts = ([f"Team: <code>{team[0]}</code>"] if team else ["kein Team-Verzeichnis "
                 "(Datei ▸ Projekt-Pfade ändern …)"])
        parts += [f"Cache: <code>{doclibrary.library_dir()}</code>",
                  f"{have} von {len(self.catalog)} Dokumenten vorhanden"]
        if n:
            parts.append(f"{n} mit Online-Quelle fehlen ({_mb(size)})")
        if manual:
            parts.append(f"{manual} ohne Online-Quelle fehlen (Datei zuordnen)")
        self.info.setText(" · ".join(parts))

    def _update_buttons(self):
        sel = self._selected_keys()
        busy = self.fetcher.busy()
        online = [k for k in sel if not doclibrary.is_manual(self.catalog[k])]
        n, _size, _manual = missing_summary(self.catalog)
        self.b_all.setEnabled(bool(n) and not busy)
        self.b_check.setEnabled(not busy)
        self.b_sel.setEnabled(bool(sel))
        self.a_copy.setEnabled(bool(sel))
        self.a_load.setEnabled(bool(online) and not busy)
        self.a_assign.setEnabled(len(sel) == 1 and not busy)
        hit = doclibrary.find(self.catalog[sel[0]]) if len(sel) == 1 else None
        self.a_team.setEnabled(bool(doclibrary.team_dirs()) and bool(hit) and hit[1] != "team"
                               and not doclibrary.is_manual(self.catalog[sel[0]]) and not busy)
        self.a_open.setEnabled(bool(hit))
        self.a_src.setEnabled(len(sel) == 1 and bool(self._source_url(sel[0])))
        self.a_tdir.setEnabled(bool(doclibrary.team_dirs()))
        cand = self._project_candidates()
        self.b_proj.setEnabled(bool(doclibrary.team_dirs()) and bool(cand) and not busy)
        self.b_proj.setToolTip(f"Datenblätter der Projekt-Bauteile aus dem Cache ins "
                               f"Team-Verzeichnis verschieben ({len(cand)} liegen nur im Cache)")
        self.b_cancel.setVisible(busy)

    # -- Laden
    def _load_missing(self):
        self._start([k for k, d in self.catalog.items()
                     if not doclibrary.is_manual(d) and not doclibrary.local_path(d)])

    def _load_selected(self):
        self._start([k for k in self._selected_keys() if not doclibrary.is_manual(self.catalog[k])])

    def _start(self, keys):
        if not keys:
            return
        self._run_total = len(keys)
        self._run_done = 0
        self.bar.setRange(0, len(keys))
        self.bar.setValue(0)
        self.bar.setFormat(f"%v von {len(keys)} geladen")
        self.bar.setVisible(True)
        for k in keys:
            self._results.pop(k, None)
            self._fill_row(self._row_of(k), busy="wartet …")
        self.fetcher.enqueue([(k, self.catalog[k]) for k in keys])
        self._update_buttons()

    def _on_progress(self, key, done, total):
        txt = f"lädt … {done * 100 // total} %" if total and total > 0 else f"lädt … {_mb(done)}"
        self._fill_row(self._row_of(key), busy=txt)

    def _on_finished(self, key, res):
        self._results[key] = res
        self._fill_row(self._row_of(key))
        self._run_done += 1
        self.bar.setValue(self._run_done)
        if not self.fetcher.busy():
            self.bar.setVisible(False)
            self._report_run()
        self._update_info()
        self._update_buttons()

    def _report_run(self):
        changed = [k for k, r in self._results.items() if r.get("status") == docfetch.CHANGED]
        failed = [k for k, r in self._results.items() if r.get("status") == docfetch.FAILED]
        if changed:
            QMessageBox.information(
                self, "Andere Datei beim Hersteller",
                "Für diese Dokumente liefert der Hersteller eine andere Datei als die gepinnte "
                "Revision (neue Revision oder neu erzeugt). Sie liegen als Kandidat im Cache-"
                "Ordner „candidates“; die Zitate beziehen sich weiter auf die gepinnte "
                "Revision:\n\n" + "\n".join(changed))
        elif failed:
            QMessageBox.warning(self, "Nicht geladen",
                                "Nicht geladen (Details in der Spalte Status):\n\n" + "\n".join(failed))

    # -- Weitere Aktionen
    def _recheck(self):
        doclibrary.refresh()                             # Team-Verzeichnis neu einlesen
        self._results.clear()
        for r in range(len(self.keys)):
            self._fill_row(r)
        self._fill_unknown()
        self._update_info()
        self._update_buttons()

    def _assign(self):
        key = self._selected_keys()[0]
        doc = self.catalog[key]
        path, _ = QFileDialog.getOpenFileName(self, f"Datei für {key} zuordnen", "",
                                              "PDF (*.pdf)")
        if not path:
            return
        pinned = (doc.get("pdf") or {}).get("sha256")
        if pinned and not doclibrary.same_document(doc, doclibrary.fingerprint(path)):
            if QMessageBox.question(
                    self, "Andere Datei",
                    "Die Datei ist nicht die gepinnte Revision dieses Eintrags (weder dieselbe "
                    "Datei noch derselbe Text noch dieselbe Dokumentnummer). Trotzdem als "
                    "Kandidat ablegen?") != QMessageBox.Yes:
                return
        res = docfetch.assign(doc, path)
        self._results[key] = res
        self._recheck_row(key)

    def _recheck_row(self, key):
        self._fill_row(self._row_of(key))
        self._update_info()
        self._update_buttons()

    def _open_file(self):
        sel = self._selected_keys()
        if len(sel) == 1:
            p = doclibrary.local_path(self.catalog[sel[0]])
            if p:
                QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def _copy(self):
        """Markierte Zeilen als Tabelle (Tab-getrennt, mit Kopfzeile, ohne Lampenspalte)
        in die Zwischenablage — fügt sich in Excel/Word als Tabelle ein."""
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        if not rows:
            return
        lines = ["\t".join(self.COLS[1:])]
        for r in rows:
            lines.append("\t".join((self.table.item(r, c).text() if self.table.item(r, c) else "")
                                   for c in range(1, len(self.COLS))))
        QApplication.clipboard().setText("\n".join(lines))

    def _source_url(self, key):
        doc = self.catalog[key]
        src = doc.get("source") or {}
        return doclibrary.online_url(doc) or src.get("product_page")

    def _open_source(self):
        sel = self._selected_keys()
        if len(sel) == 1 and self._source_url(sel[0]):
            QDesktopServices.openUrl(QUrl(self._source_url(sel[0])))

    def _fill_unknown(self):
        """PDFs im Team-Verzeichnis ohne Katalog-Eintrag (Arbeitsliste fürs Aufnehmen)."""
        team = doclibrary.team_dirs()
        files = doclibrary.team_unknown(self.catalog) if team else []
        self.unknown.clear()
        for f in files:
            self.unknown.addItem(os.path.relpath(f, team[0]))
            self.unknown.item(self.unknown.count() - 1).setData(Qt.UserRole, f)
        self.unknown_label.setText(f"Im Team-Verzeichnis, nicht im Katalog ({len(files)}):")
        self.unknown_label.setVisible(bool(files))
        self.unknown.setVisible(bool(files))

    def _group(self, key):
        """Ordner im Team-Verzeichnis: Gruppe des Bauteilagenten (Katalog `group:` bzw.
        häufigste Gruppe der Bauteile, für die das Dokument gilt), sonst die Gruppe des
        Projekt-Bauteils; GROSS. Leer, wenn keine bekannt ist."""
        if self._rows is None:
            try:
                import partsdb.cli as partsdb
                self._rows = partsdb.query()
            except Exception:
                self._rows = []
        return (doclinks.group_of(self.catalog[key], self._rows)
                or self.project_docs.get(key) or "").upper()

    def _project_candidates(self):
        """Datenblätter der Projekt-Bauteile, die nur im Cache liegen."""
        out = []
        for key in self.project_docs:
            doc = self.catalog.get(key)
            if doc and doc.get("type") == "datasheet":
                hit = doclibrary.find(doc)
                if hit and hit[1] == "cache":
                    out.append(key)
        return out

    def _to_team(self):
        """Ausgewähltes Dokument aus dem Cache ins Team-Verzeichnis verschieben; Ordner wird
        vorgeschlagen (Gruppe), ist aber änderbar."""
        key = self._selected_keys()[0]
        team = doclibrary.team_dirs()[0]
        group = self._group(key)
        folders = sorted(e.name for e in os.scandir(team) if e.is_dir()
                         and not e.name.startswith(("_", ".")))
        choices = ([group] if group else []) + [f for f in folders if f != group]
        folder, ok = QInputDialog.getItem(
            self, "Ins Team-Verzeichnis",
            f"Ordner für {key} (Gruppe im Bauteilagenten{': ' + group if group else ' unbekannt'}):",
            choices or [""], 0, True)
        folder = (folder or "").strip().upper()
        if not ok or not folder:
            return
        status, dst, msg = doclibrary.move_to_team(self.catalog[key], folder)
        self._recheck_row(key)
        QMessageBox.information(self, "Ins Team-Verzeichnis",
                                f"{key}: {msg}\n{dst or ''}"
                                + ("\n\nBitte mit TortoiseSVN committen." if status == "verschoben" else ""))

    def _project_to_team(self):
        """Alle Datenblätter der Projekt-Bauteile aus dem Cache ins Team-Verzeichnis
        verschieben (Ordner = Gruppe); ohne bekannte Gruppe wird übersprungen."""
        keys = self._project_candidates()
        plan = [(k, self._group(k)) for k in keys]
        todo = [(k, g) for k, g in plan if g]
        skipped = [k for k, g in plan if not g]
        lines = [f"{g}\\{doclibrary.file_name(self.catalog[k])}" for k, g in todo]
        text = ("Diese Datenblätter der Projekt-Bauteile werden aus dem Cache ins "
                f"Team-Verzeichnis verschoben:\n\n" + "\n".join(lines))
        if skipped:
            text += "\n\nOhne bekannte Gruppe, übersprungen: " + ", ".join(skipped)
        if not todo or QMessageBox.question(self, "Projekt-Datenblätter ins Team", text) != QMessageBox.Yes:
            return
        results = [(k,) + doclibrary.move_to_team(self.catalog[k], g) for k, g in todo]
        for k in keys:
            self._fill_row(self._row_of(k))
        self._update_info()
        self._update_buttons()
        moved = [k for k, st, _d, _m in results if st == "verschoben"]
        notes = [f"{k}: {m}" for k, st, _d, m in results if m != "verschoben"]
        QMessageBox.information(
            self, "Projekt-Datenblätter ins Team",
            f"{len(moved)} verschoben.\n" + ("\n".join(notes) + "\n" if notes else "")
            + "\nBitte mit TortoiseSVN committen.")

    def _open_team(self):
        if doclibrary.team_dirs():
            QDesktopServices.openUrl(QUrl.fromLocalFile(doclibrary.team_dirs()[0]))

    def _open_cache(self):
        d = doclibrary.library_dir()
        os.makedirs(d, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def closeEvent(self, ev):
        if self.fetcher.busy():
            if QMessageBox.question(self, "Download läuft",
                                    "Laufende Downloads abbrechen und schließen?") != QMessageBox.Yes:
                ev.ignore()
                return
            self.fetcher.cancel()
        super().closeEvent(ev)


# ---------------------------------------------------------------- Einstieg
def project_documents(index):
    """Katalog-Dokumente der Bauteile eines Projekts -> {Schlüssel: Gruppe des Bauteils}.
    `index` = SheetIndex des Hauptfensters (L1 aller Blätter). Die Bauteile werden über
    `partmap.PartIndex` erkannt (alle DB-Teile EINMAL geladen, Abgleich im Speicher)."""
    import partmap
    parts = partmap.PartIndex()
    catalog = doclibrary.load_catalog()
    out, seen = {}, set()
    for name in getattr(index, "names", []):
        for comp in (index.l1(name) or {}).get("components", []):
            part = comp.get("part")
            if not part or part in seen or comp.get("kind") == "testpoint":
                continue
            seen.add(part)
            row, cat, generic = parts.resolve(comp)
            if generic:
                continue
            for d in doclinks.docs_for_part(partmap.candidate_mpns(comp), row, catalog):
                out.setdefault(d["key"], (row or {}).get("category") or cat)
    return out


def open_dialog(parent):
    """Literaturverzeichnis zeigen (nicht modal, ein Fenster je Hauptfenster)."""
    dlg = getattr(parent, "_literature_dialog", None)
    if dlg is None or not dlg.isVisible():
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            docs = project_documents(getattr(parent, "index", None))
        finally:
            QApplication.restoreOverrideCursor()
        dlg = LiteratureDialog(parent, docs)
        parent._literature_dialog = dlg
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg


_asked = False


def check_on_start(parent):
    """Einmal je Programmlauf: fehlt Literatur, fragen, ob das Verzeichnis geöffnet werden soll."""
    global _asked
    if not CHECK_ON_START or _asked:
        return
    _asked = True
    n, size, manual = missing_summary(doclibrary.load_catalog())
    if not n and not manual:
        return
    lines = []
    if n:
        lines.append(f"{n} Dokument{'e' if n != 1 else ''} mit Online-Quelle "
                     f"({_mb(size)}) — können geladen werden.")
    if manual:
        lines.append(f"{manual} Dokument{'e' if manual != 1 else ''} ohne Online-Quelle "
                     "(Norm, Kundenunterlage) — Datei von Hand zuordnen.")
    if QMessageBox.question(
            parent, "Literatur fehlt",
            "Auf diesem Rechner fehlen Dokumente der Literatur:\n\n" + "\n".join(lines)
            + "\n\nLiteraturverzeichnis öffnen?") == QMessageBox.Yes:
        open_dialog(parent)
