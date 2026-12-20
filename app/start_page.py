"""
start_page.py - Startseite: das Fenster, wenn kein Projekt offen ist.

Erscheint beim ersten Start (kein zuletzt geöffnetes Projekt) und nach
„Datei ▸ Projekt schließen“ — die App bleibt offen, statt sich zu beenden.
Angeboten werden: neues Projekt anlegen, vorhandenes öffnen, die zuletzt geöffneten
Projekte und die mitgelieferten Demo-Projekte (`example-projects/*/xaminer/`).

Das eigentliche Öffnen (prüfen, reparieren, Fenster aufbauen) erledigt der Aufrufer
über `open_fn(xaminer_dir) -> bool`; die Startseite kennt kein Hauptfenster.
"""
import os
import subprocess
import sys

from paths import REPO

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

import appinfo
import project_file
import settings

DEMO_ROOT = os.path.join(REPO, "example-projects")
FETCH_SCRIPT = "fetch_cad.py"           # holt die Original-CAD-Daten eines Demo-Projekts


def demo_projects():
    """Mitgelieferte Demo-Projekte: [(Titel, Kurzbeschreibung, xaminer-Ordner)].
    Titel und Beschreibung aus der README des Demo-Ordners (erste Überschrift, erster
    Absatz); ohne README der Ordnername."""
    out = []
    if not os.path.isdir(DEMO_ROOT):
        return out                                      # z. B. in der EXE nicht enthalten
    for name in sorted(os.listdir(DEMO_ROOT)):
        x = os.path.join(DEMO_ROOT, name, "xaminer")
        if not project_file.has_project(x):
            continue
        title, text = name, ""
        readme = os.path.join(DEMO_ROOT, name, "README.md")
        if os.path.isfile(readme):
            title, text = _readme_intro(readme, name)
        out.append((title, text, x))
    return out


def _readme_intro(path, fallback):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    title, para = fallback, []
    for ln in lines:
        s = ln.strip()
        if s.startswith("# ") and title == fallback and not para:
            title = s[2:].split(":", 1)[-1].strip() or fallback
        elif s and not s.startswith("#"):
            para.append(s.replace("**", ""))
        elif para:
            break
    text = " ".join(para)
    if len(text) > 220:                                 # Liste bleibt übersichtlich
        text = text[:220].rsplit(" ", 1)[0] + " …"
    return title, text


def missing_inputs(xaminer_dir):
    """Fehlende Inputs des Projekts (leer = vollständig)."""
    try:
        import check_project
        return check_project.load_project(xaminer_dir, require=False)["missing"]
    except Exception:
        return []


class StartPage(QMainWindow):
    """Startseite ohne offenes Projekt. `open_fn(xaminer_dir) -> bool` öffnet ein Projekt
    (True = Hauptfenster steht, die Startseite schließt sich)."""

    def __init__(self, open_fn):
        super().__init__()
        self._open_fn = open_fn
        self.setWindowTitle(appinfo.APP_NAME)
        self.resize(760, 620)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 24, 28, 20)

        head = QLabel(f"<span style='font-size:20pt; font-weight:600'>{appinfo.APP_NAME}</span>"
                      f"&nbsp;&nbsp;<span style='color:palette(mid)'>{appinfo.VERSION}</span>")
        lay.addWidget(head)
        lay.addWidget(QLabel("Ein Projekt verweist auf deinen Schaltplan und sammelt Importe, "
                             "Renderings und Prüf-Ergebnisse an einem Ort."))
        lay.addSpacing(10)

        row = QHBoxLayout()
        b_new = QPushButton("Neues Projekt anlegen …")
        b_new.clicked.connect(self._new)
        b_open = QPushButton("Vorhandenes Projekt öffnen …")
        b_open.clicked.connect(self._open_dialog)
        row.addWidget(b_new)
        row.addWidget(b_open)
        row.addStretch(1)
        lay.addLayout(row)

        lay.addSpacing(12)
        lay.addWidget(self._section("Zuletzt geöffnet"))
        self.recent = QListWidget()
        self.recent.itemActivated.connect(lambda it: self._open(it.data(Qt.UserRole)))
        self.recent.setContextMenuPolicy(Qt.CustomContextMenu)
        self.recent.customContextMenuRequested.connect(self._recent_menu)
        lay.addWidget(self.recent, 3)

        self.demos = demo_projects()
        if self.demos:
            lay.addSpacing(8)
            lay.addWidget(self._section("Demo-Projekte"))
            self.demo_list = QListWidget()
            self.demo_list.setWordWrap(True)
            for title, text, x in self.demos:
                it = QListWidgetItem(f"{title}\n{text}" if text else title)
                it.setData(Qt.UserRole, x)
                it.setToolTip(x)
                self.demo_list.addItem(it)
            self.demo_list.itemActivated.connect(lambda it: self._open_demo(it.data(Qt.UserRole)))
            lay.addWidget(self.demo_list, 2)

        hint = QLabel("Doppelklick öffnet ein Projekt.")
        hint.setStyleSheet("color: palette(mid)")
        lay.addWidget(hint)
        self.setCentralWidget(body)
        self.fill_recent()

    @staticmethod
    def _section(text):
        lab = QLabel(f"<b>{text}</b>")
        return lab

    def fill_recent(self):
        self.recent.clear()
        entries = settings.recent_projects()
        if not entries:
            it = QListWidgetItem("(noch keine)")
            it.setFlags(Qt.NoItemFlags)
            self.recent.addItem(it)
            return
        for p in entries:
            it = QListWidgetItem(f"{settings.recent_label(p)}   —   {p}")
            it.setData(Qt.UserRole, p)
            self.recent.addItem(it)

    def _recent_menu(self, pos):
        it = self.recent.itemAt(pos)
        if it is None or not it.data(Qt.UserRole):
            return
        m = QMenu(self)
        act = m.addAction("Aus der Liste entfernen")
        if m.exec(self.recent.mapToGlobal(pos)) is act:
            settings.remove_recent(it.data(Qt.UserRole))
            self.fill_recent()

    # ------------------------------------------------------------------ Aktionen
    def _open(self, xaminer_dir):
        if not xaminer_dir:
            return
        if not project_file.has_project(xaminer_dir):
            QMessageBox.warning(self, "Projekt nicht gefunden",
                                f"Hier liegt kein Projekt mehr:\n{xaminer_dir}")
            return
        if self._open_fn(xaminer_dir, self):
            self.close()
        else:
            self.fill_recent()

    def _open_demo(self, xaminer_dir):
        """Demo öffnen; fehlen die CAD-Originaldaten, zuerst anbieten, sie zu holen
        (das Skript fetch_cad.py des Demo-Ordners lädt sie vom Herausgeber)."""
        if missing_inputs(xaminer_dir) and not self._fetch_demo(xaminer_dir):
            return
        self._open(xaminer_dir)

    def _fetch_demo(self, xaminer_dir):
        script = os.path.join(os.path.dirname(xaminer_dir), FETCH_SCRIPT)
        if not os.path.isfile(script) or getattr(sys, "frozen", False):
            return True                                 # nichts zu holen: Reparatur-Dialog fragt
        ans = QMessageBox.question(
            self, "CAD-Daten herunterladen?",
            "Die Original-CAD-Daten dieses Demo-Projekts liegen noch nicht vor. Sie werden "
            "nicht mitverteilt, sondern direkt vom Herausgeber geladen (Internet nötig).\n\n"
            "Jetzt herunterladen?")
        if ans != QMessageBox.Yes:
            return False
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            r = subprocess.run([sys.executable, script], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=600)
        except (OSError, subprocess.TimeoutExpired) as e:
            r = None
            err = str(e)
        finally:
            QApplication.restoreOverrideCursor()
        if r is None or r.returncode != 0:
            msg = err if r is None else (r.stdout + r.stderr).strip()[-1500:]
            QMessageBox.warning(self, "Download fehlgeschlagen", msg or "unbekannter Fehler")
            return False
        return True

    def _new(self):
        import new_project
        x = new_project.run_wizard(self)
        if x:
            self._open(x)

    def _open_dialog(self):
        import project_open
        x = project_open.open_project_dialog(self)
        if x:
            self._open(x)
