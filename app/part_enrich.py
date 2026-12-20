"""
part_enrich.py - einzelne Bauteile über DigiKey anreichern, direkt aus der App.

Zwei Einstiege: Rechtsklick im BauteilAgent (`parts_dock`) und der Knopf im Abschnitt
„Datenbank“ des Eigenschaften-Panels (`part_props`, Aktion ``part.enrich``). Beide
bauen Aufträge und rufen `start`; die Abfrage läuft in einem QThread (`EnrichWorker`),
Fortschritt in der Statuszeile des Hauptfensters, am Ende eine Meldung je Bauteil.

Aufträge (dict):
- ``{"mpn"}`` — feststehende HTN (Instanz bzw. verknüpftes Library-Teil): genau sie
  abfragen (`enrich_mpn`).
- ``{"candidates"}`` — MPN-Kandidaten eines Bauteils ohne MPN (`candidates`): alle der
  Reihe nach suchen, bis einer exakt trifft (`enrich_candidates`). Trifft keiner, aber
  DigiKey kennt ähnliche Teile, zeigt `PickDialog` die Treffer zur Auswahl; die Wahl
  wird ohne neue Abfrage geschrieben (``{"product"}``, `enrich_product`). Kennt DigiKey
  keinen Kandidaten, wird nichts zugeordnet.
Dazu optional ``library_part`` (danach verknüpfen) und ``part`` (Bauteilname, für den
Aufrufer: `on_done` bekommt die Ergebnisse mit ``job``).

Die Logik ist die des Anreicherungs-Skripts (`capabilities/parts/skills/enrich/
digikey_enrich.py`) — geschrieben wird dort ausschließlich über
`partsdb.cli.upsert_records`. Zugangsdaten aus `partsdb.config`; fehlen sie, verweist
die Meldung auf Bauteile ▸ Lieferanten-Zugänge.
"""
from __future__ import annotations

import importlib.util
import os

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

import paths
import supplier_dialog

SKILLS = os.path.join(paths.REPO, "capabilities", "parts", "skills")

TITLE = "DigiKey-Anreicherung"
_SKILL = None
_RUNNING = []                                      # laufender Worker (gegen Garbage Collection)


def load_skill(sub, name):
    """Skill-Modul per Pfad laden (die Skills unter capabilities/parts/skills liegen bewusst
    nicht auf dem App-Suchpfad). None, wenn es fehlt (EXE)."""
    path = os.path.join(SKILLS, sub, f"{name}.py")
    if not os.path.exists(path):
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def skill():
    """Das Anreicherungs-Skript als Modul (einmal geladen); None, wenn es fehlt."""
    global _SKILL
    if _SKILL is None:
        _SKILL = load_skill("enrich", "digikey_enrich")
    return _SKILL


def candidates(part_name, value_raw=None, customer=None, name=None, package=None,
               sources=None) -> list[str]:
    """MPN-Kandidaten eines Bauteils ohne MPN, beste zuerst (`part_candidates` des
    Skripts): Kunden-Override, sonst Name (L1 `part_label`), Wert und Klammerangabe
    (L1 `part_package`) in der Reihenfolge `sources` der Konvention
    (`partmap.mpn_sources`). Leer ohne Skript."""
    mod = skill()
    try:
        return mod.part_candidates(part_name, value_raw, customer, name, package,
                                   sources) if mod else []
    except Exception:
        return []


def ask_mpn(parent, what, cands=()) -> list[str] | None:
    """MPN für ein Bauteil ohne MPN erfragen: Auswahl aus den Kandidaten oder freie
    Eingabe. Rückgabe: die gewählte bzw. eingegebene HTN zuerst, danach die übrigen
    Kandidaten (es werden alle versucht); None bei Abbruch oder leerer Eingabe."""
    items = [c for c in cands if " " not in c] or [""]
    text, ok = QInputDialog.getItem(
        parent, TITLE,
        f"{what} hat keine MPN.\nHerstellerteilenummer für die Abfrage bei DigiKey "
        "(die übrigen Vorschläge werden danach ebenfalls versucht):",
        items, 0, True)
    text = (text or "").strip()
    if not ok or not text:
        return None
    return [text] + [c for c in cands if c.upper() != text.upper()]


class EnrichWorker(QThread):
    """Arbeitet die Aufträge nacheinander ab. ``failed(art, Meldung)`` mit art
    "credentials" (Zugangsdaten fehlen/ungültig) oder "error"; sonst ``finished_ok``
    mit den Ergebnis-Dicts (je mit ``job``)."""
    progress = Signal(int, int, str)
    finished_ok = Signal(list)
    failed = Signal(str, str)

    def __init__(self, jobs, parent=None):
        super().__init__(parent)
        self.jobs = jobs

    def run(self):
        from partsdb.config import CredentialsMissing
        mod = skill()
        results = []
        try:
            client = mod.DigikeyClient()
            dk_map = mod.load_map()
            for i, job in enumerate(self.jobs):
                self.progress.emit(i, len(self.jobs), job_label(job))
                lib = job.get("library_part")
                if job.get("product"):
                    res = mod.enrich_product(job["product"], job.get("mpn"), dk_map=dk_map,
                                             library_part=lib)
                elif job.get("candidates"):
                    res = mod.enrich_candidates(job["candidates"], client=client,
                                                dk_map=dk_map, library_part=lib)
                else:
                    res = mod.enrich_mpn(job["mpn"], client=client, dk_map=dk_map,
                                         library_part=lib)
                res["job"] = job
                results.append(res)
        except CredentialsMissing as e:              # SystemExit: nicht die App beenden
            self.failed.emit("credentials", str(e))
            return
        except mod.RateLimitReached as e:
            if not results:
                self.failed.emit("error", str(e))
                return
            results.append({"mpn": "…", "status": mod.FAILED, "note": str(e)})
        except Exception as e:
            self.failed.emit("error", f"{type(e).__name__}: {e}")
            return
        self.finished_ok.emit(results)


def job_label(job) -> str:
    """Kurzname eines Auftrags für Statuszeile und Dialogtitel."""
    if job.get("what"):
        return job["what"]
    return job.get("mpn") or " · ".join(job.get("candidates") or []) or "?"


class PickDialog(QDialog):
    """Auswahl aus den DigiKey-Treffern, wenn kein Kandidat exakt traf: Tabelle der
    Treffer (nur Kategorien mit eigener Gruppe, Clone-Hersteller markiert), Suchfeld
    für eine weitere Stichwortsuche. `chosen` = der gewählte Treffer oder None."""

    COLS = ("MPN", "Hersteller", "Gruppe", "DigiKey-Kategorie", "Status")

    def __init__(self, parent, what, res):
        super().__init__(parent)
        self.setWindowTitle(f"DigiKey: Teil auswählen — {what}")
        self.resize(820, 420)
        self.chosen = None
        self._hits = []
        lay = QVBoxLayout(self)
        searched = " · ".join(res.get("searched") or [])
        note = QLabel(f"Gesucht: {searched}\n{res.get('note') or ''}".rstrip())
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addWidget(QLabel("Suche:"))
        self.query = QLineEdit((res.get("searched") or [""])[0])
        self.query.returnPressed.connect(self._search)
        row.addWidget(self.query, 1)
        go = QPushButton("Suchen")
        go.clicked.connect(self._search)
        row.addWidget(go)
        lay.addLayout(row)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.doubleClicked.connect(lambda _i: self._accept())
        lay.addWidget(self.table, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        lay.addWidget(self.detail)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Übernehmen")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self._fill(res.get("hits") or [])

    def _fill(self, hits):
        self._hits = hits
        self.table.setRowCount(len(hits))
        for r, h in enumerate(hits):
            maker = h["manufacturer"] + (" (Clone)" if h["clone"] else "")
            mpn = h["dk_mpn"] + ("  (exakt)" if h["relation"] == "gleich" and not h["clone"]
                                 else "")
            for c, text in enumerate((mpn, maker, h["category"] or "—",
                                      h["dk_category"] or "", h["status"])):
                item = QTableWidgetItem(text)
                if h["clone"]:
                    item.setForeground(self.palette().mid())
                self.table.setItem(r, c, item)
        if hits:
            self.table.selectRow(0)
        else:
            self.detail.setText("Keine Treffer in einer Kategorie mit eigener Gruppe.")
        self._selected()

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        hit = self._hits[rows[0].row()] if rows else None
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(hit is not None)
        if hit:
            self.detail.setText(hit["description"])

    def _search(self):
        text = self.query.text().strip()
        mod = skill()
        if not text or mod is None:
            return
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            hits = mod.search_hits(mod.DigikeyClient(), text, mod.load_map())
        except Exception as e:
            self.detail.setText(f"Suche fehlgeschlagen: {type(e).__name__}: {e}")
            return
        finally:
            QGuiApplication.restoreOverrideCursor()
        self._fill([h for h in hits if h["category"]])

    def _accept(self):
        rows = self.table.selectionModel().selectedRows()
        if rows:
            self.chosen = self._hits[rows[0].row()]
            self.accept()


def start(window, jobs, on_done=None) -> bool:
    """Aufträge im Hintergrund anreichern. ``window`` = Hauptfenster (Statuszeile,
    Eltern der Meldungen); ``on_done(results)`` nach dem Schreiben (Tabelle/Panel neu;
    jedes Ergebnis trägt seinen Auftrag unter ``job``). False, wenn nichts gestartet
    wurde (Skript fehlt, Zugangsdaten fehlen, läuft schon)."""
    jobs = [j for j in jobs if (j.get("mpn") or "").strip() or j.get("candidates")
            or j.get("product")]
    if not jobs:
        return False
    status = window.statusBar()
    if _RUNNING:
        status.showMessage("DigiKey-Anreicherung läuft bereits.", 5000)
        return False
    if skill() is None:
        QMessageBox.information(window, TITLE, "Die Anreicherung ist nur in der "
                                "Entwicklungsumgebung verfügbar (Skript capabilities/parts/"
                                "skills/enrich fehlt).")
        return False
    from partsdb.config import CredentialsMissing, get_digikey_credentials
    try:
        get_digikey_credentials()                    # fehlt etwas -> gleich melden
    except CredentialsMissing as e:
        supplier_dialog.credentials_missing(window, TITLE, e)
        return False
    _run(window, jobs, on_done, [])
    return True


def _run(window, jobs, on_done, earlier):
    """Ein Durchgang: Worker starten; danach Auswahl für die Ergebnisse ohne exakten
    Treffer und ein zweiter Durchgang mit den gewählten Treffern. ``earlier`` = die
    fertigen Ergebnisse des ersten Durchgangs (für die gemeinsame Meldung)."""
    status = window.statusBar()
    worker = EnrichWorker(jobs, window)
    _RUNNING.append(worker)

    def progress(i, n, label):
        status.showMessage(f"DigiKey: {label} abfragen … ({i + 1}/{n})")

    def finish():
        _RUNNING.remove(worker)
        worker.deleteLater()

    def ok(results):
        finish()
        mod = skill()
        picks, done = [], list(earlier)
        for res in results:
            if res.get("status") != mod.CHOICE:
                done.append(res)
                continue
            job = res["job"]
            dlg = PickDialog(window, job_label(job), res)
            if dlg.exec() == QDialog.Accepted and dlg.chosen:
                picks.append({**job, "candidates": None, "product": dlg.chosen["product"],
                              "mpn": dlg.chosen["dk_mpn"]})
            else:
                res["note"] = "Auswahl abgebrochen — nichts geschrieben."
                done.append(res)
        if picks:
            _run(window, picks, on_done, done)
            return
        _report(window, done, on_done)

    def fail(kind, msg):
        finish()
        status.showMessage("DigiKey-Anreicherung abgebrochen.", 8000)
        if kind == "credentials":
            supplier_dialog.credentials_missing(window, TITLE, msg)
        else:
            QMessageBox.critical(window, TITLE, f"Anreicherung fehlgeschlagen:\n{msg}")

    worker.progress.connect(progress)
    worker.finished_ok.connect(ok)
    worker.failed.connect(fail)
    status.showMessage(f"DigiKey: Anreicherung von {len(jobs)} Bauteil(en) gestartet …")
    worker.start()


def _report(window, results, on_done):
    """Statuszeile, `on_done` und die Meldung je Bauteil nach dem letzten Durchgang."""
    mod = skill()
    written = sum(r.get("status") in (mod.NEW, mod.UPDATED) for r in results)
    window.statusBar().showMessage(
        f"DigiKey: {written} von {len(results)} Bauteilen angereichert.", 8000)
    if written and on_done:
        on_done(results)
    icon = QMessageBox.Information if written == len(results) else QMessageBox.Warning
    QMessageBox(icon, TITLE, "\n".join(mod.describe(r) for r in results),
                parent=window).exec()
