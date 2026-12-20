"""
calc_dock.py - Dock „Rechnung“: EINE Rechnung live, neben Eigenschaften/Konfiguration.

Zeigt eine Rechnung (capabilities/calc) als HTML-Seite in einer QWebEngineView. Die Seite
baut `calchtml.page`; Eingaben meldet ihr JS über QWebChannel an `_Bridge`, die mit
`calcengine` neu rechnet und nur den veränderten Zustand zurückgibt. Gerechnet wird
ausschließlich in Python — JS zeigt an.

Freie Eingaben (Bauteilwerte, Annahmen; beim freien Rechner alle Eingaben) gelten nur in
der Sitzung. „Als Soll übernehmen“ speichert sie in der Projektdatei (`calculations.<id>`:
soll = Bauteilwerte, annahmen = Annahmen/vorgegebene Rechengrößen); beim Öffnen sind sie
wieder da, ↺/„Zurücksetzen“ führen auf das gespeicherte Soll zurück, „Soll löschen“
entfernt es. Geschrieben wird im Hauptfenster (Signale), nicht hier.

Signale an das Hauptfenster (Verwebung mit dem Schaltplan):
  refs_selected(list)  Rechnung geöffnet -> beteiligte Bauteile hervorheben
  refs_hovered(list)   Maus über einer Größe/einem Chip -> Bauteil kurz markieren ([] = aus)
  ref_jump(str)        Chip geklickt -> zum Bauteil springen
  soll_save_requested(str, object)  Kennung + Block {soll, annahmen} -> Projektdatei
  soll_delete_requested(str)        Kennung -> Block aus der Projektdatei entfernen
  failed(str)                       Rechnung nicht zu öffnen (Vorlage fehlt/fehlerhaft)

Nachladen: SymPy, Rechen-Engine, Vorlagen und die Web-Anzeige (eigener Chromium-Prozess)
kosten beim ersten Mal einige Sekunden. Das Dock lädt sie deshalb NICHT beim Start der
App, sondern kurz danach (`warm_up`, angestoßen vom Hauptfenster) — die Python-Module in
einem Hintergrund-Thread, die Web-Anzeige danach im GUI-Thread — und zeigt solange einen
Ladebalken. Wird vorher eine Rechnung gewählt, startet das Laden sofort; die Rechnung
erscheint, sobald alles bereit ist.
"""
import importlib
import json
import threading

from PySide6.QtCore import QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QDockWidget, QLabel, QProgressBar,
                               QStackedWidget, QVBoxLayout, QWidget)

import bibliography
import settings

try:      # vor der QApplication importieren (Qt verlangt es); die Anzeige selbst kommt später
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineWidgets import QWebEngineView
    _HAVE_WEBENGINE = True
except Exception:                                   # pragma: no cover
    _HAVE_WEBENGINE = False

# Interne Schalter (Defines)
WARMUP_DELAY_MS = 1500    # so lange nach dem Start der App wird mit dem Nachladen gewartet

_SETTING_CLOSED = "calc_closed_sections"           # Abschnitt -> eingeklappt (gemerkt)

# Nachladen im Hintergrund: (Text am Ladebalken, Modul bzw. Aufruf)
_WARMUP_STEPS = (
    ("Rechen-Engine (SymPy) laden …", "sympy"),
    ("Rechnungen vorbereiten …", "calcengine"),
    ("Einheiten laden …", "calcunits"),
    ("Rechenvorlagen laden …", "calcsheet.templates"),
    ("Darstellung vorbereiten …", "calchtml"),
)
_STEP_VIEW = "Anzeige starten …"                   # danach im GUI-Thread: QWebEngineView


def _run_step(what):
    """Ein Schritt des Nachladens: Modul importieren bzw. `modul.funktion()` aufrufen."""
    mod, _, fn = what.partition(".")
    m = importlib.import_module(mod)
    if fn:
        getattr(m, fn)()


def _colors():
    """Farben der Seite aus der App-Palette (Hell/Dunkel)."""
    app = QApplication.instance()
    pal = app.palette() if app else None
    if pal is None:
        return {}
    return {"fg": pal.text().color().name(), "bg": pal.base().color().name(),
            "muted": pal.placeholderText().color().name(), "line": pal.mid().color().name(),
            "accent": pal.highlight().color().name(), "field": pal.base().color().name()}


class _Bridge(QObject):
    """Von JS aufrufbar; Rückgaben sind JSON (calchtml.state)."""

    def __init__(self, dock):
        super().__init__(dock)
        self.dock = dock

    @Slot(str, str, result=str)
    def set_input(self, name, text):
        return self.dock._set_input(name, text)

    @Slot(str, result=str)
    def reset_input(self, name):
        return self.dock._reset(name)

    @Slot(result=str)
    def reset_all(self):
        return self.dock._reset(None)

    @Slot(int, result=str)
    def apply_suggest(self, i):
        return self.dock._apply_suggest(i)

    @Slot(str, bool)
    def set_closed(self, title, closed):
        """Ein-/Ausklappen eines Abschnitts merken (gilt für alle Rechnungen)."""
        settings.update(_SETTING_CLOSED, **{title: bool(closed)})

    @Slot(str)
    def hover(self, refs_json):
        try:
            refs = json.loads(refs_json or "[]")
        except ValueError:
            refs = []
        self.dock.refs_hovered.emit(refs)

    @Slot(str)
    def jump(self, refdes):
        self.dock.ref_jump.emit(refdes)

    @Slot(result=str)
    def save_soll(self):
        return self.dock._save_soll()

    @Slot(result=str)
    def delete_soll(self):
        return self.dock._delete_soll()

    @Slot(str)
    def open_url(self, url):
        """Herkunft ohne Fundstelle im Katalog: Link im Standardprogramm öffnen."""
        if url:
            QDesktopServices.openUrl(QUrl(url))

    @Slot(str)
    def open_source(self, cite_json):
        """Fundstelle ({cite, at} als JSON) im internen Betrachter zeigen."""
        try:
            src = json.loads(cite_json or "null")
        except ValueError:
            src = None
        if isinstance(src, dict):
            self.dock.source_requested.emit(src)


class _Loader(QObject):
    """Meldungen des Hintergrund-Threads; die Signale laufen in den GUI-Thread."""
    step = Signal(int, str)                          # Schritt (0-basiert), Text
    done = Signal()
    failed = Signal(str)

    def run(self):
        try:
            for i, (text, what) in enumerate(_WARMUP_STEPS):
                self.step.emit(i, text)
                _run_step(what)
        except Exception as e:                       # pragma: no cover - Installation kaputt
            self.failed.emit(f"{type(e).__name__}: {e}")
            return
        self.done.emit()


class CalcDock(QDockWidget):
    refs_selected = Signal(list)
    refs_hovered = Signal(list)
    ref_jump = Signal(str)
    soll_save_requested = Signal(str, object)
    soll_delete_requested = Signal(str)
    source_requested = Signal(dict)                  # Fundstelle -> interner Betrachter
    failed = Signal(str)                             # Rechnung nicht zu öffnen

    def __init__(self, parent=None):
        super().__init__("Rechnung", parent)
        self.setObjectName("CalcDock")
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self._inst = None
        self._over = {}                              # freie Eingaben: Größe -> SI
        self._saved = {}                             # gespeichertes Soll/Annahmen: Größe -> SI
        self._web = None
        self._state_load = "idle"                    # idle → loading → ready (bzw. error)
        self._pending = None                         # (calc, saved), gewählt während des Ladens
        self._stack = QStackedWidget(self)
        self._stack.addWidget(self._loading_page())
        self.setWidget(self._stack)
        if not _HAVE_WEBENGINE:                      # pragma: no cover
            self._loading_text.setText("Rechnungen brauchen QtWebEngine.")
            self._bar.hide()
            self._state_load = "error"

    def _loading_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.addStretch(1)
        self._loading_text = QLabel("Rechnungen werden nachgeladen …")
        self._loading_text.setAlignment(Qt.AlignCenter)
        self._loading_text.setWordWrap(True)
        lay.addWidget(self._loading_text)
        self._bar = QProgressBar()
        self._bar.setRange(0, len(_WARMUP_STEPS) + 1)
        self._bar.setValue(0)
        self._bar.setTextVisible(False)
        lay.addWidget(self._bar)
        lay.addStretch(2)
        return page

    # ------------------------------------------------------------------ nachladen
    def warm_up(self):
        """Engine und Anzeige nachladen (einmalig; weitere Aufrufe tun nichts)."""
        if self._state_load != "idle":
            return
        self._state_load = "loading"
        self._loader = _Loader()
        self._loader.step.connect(self._on_step)
        self._loader.done.connect(self._make_view)
        self._loader.failed.connect(self._on_load_failed)
        threading.Thread(target=self._loader.run, name="calc-warmup", daemon=True).start()

    def is_ready(self):
        return self._state_load == "ready"

    def _on_step(self, i, text):
        self._bar.setValue(i)
        self._loading_text.setText(self._wait_text(text))

    def _wait_text(self, step):
        head = "Rechnung wird geladen …" if self._pending else "Rechnungen werden nachgeladen …"
        return f"{head}\n{step}"

    def _on_load_failed(self, msg):
        self._state_load = "error"
        self._bar.hide()
        self._loading_text.setText(f"Rechnungen nicht verfügbar:\n{msg}")
        if self._pending:
            self._pending = None
            self.failed.emit(msg)

    def _make_view(self):
        """Im GUI-Thread: Web-Anzeige anlegen; bereit, sobald die erste Seite steht."""
        self._bar.setValue(len(_WARMUP_STEPS))
        self._loading_text.setText(self._wait_text(_STEP_VIEW))
        self._web = QWebEngineView(self._stack)
        self._bridge = _Bridge(self)
        self._channel = QWebChannel(self._web.page())
        self._channel.registerObject("bridge", self._bridge)
        self._web.page().setWebChannel(self._channel)
        self._stack.addWidget(self._web)
        self._web.loadFinished.connect(self._on_view_ready)
        self._show_empty()

    def _on_view_ready(self, _ok=True):
        if self._state_load == "ready":
            return
        self._web.loadFinished.disconnect(self._on_view_ready)
        self._state_load = "ready"
        self._bar.setValue(self._bar.maximum())
        self._stack.setCurrentWidget(self._web)
        if self._pending:
            calc, saved = self._pending
            self._pending = None
            self._open_now(calc, saved)

    # ------------------------------------------------------------------ öffnen
    def open_calc(self, calc, saved=None):
        """Rechnung aus `<Projekt>_calcs.json` (Dict) oder Vorlagen-ID (freier Rechner).
        saved: Block `calculations.<id>` der Projektdatei (gespeichertes Soll).
        Ist die Engine noch nicht geladen, erscheint die Rechnung nach dem Ladebalken."""
        self.show()
        self.raise_()
        if self._state_load == "error":
            self.failed.emit("Rechnungen nicht verfügbar.")
            return
        if self._state_load != "ready":
            self._pending = (calc, saved)
            self._loading_text.setText(self._wait_text(""))
            self.warm_up()
            return
        self._open_now(calc, saved)

    def _open_now(self, calc, saved):
        import calcengine
        try:
            self._inst = (calcengine.Instance(calc) if isinstance(calc, str)
                          else calcengine.Instance.from_dict(calc))
            soll, annahmen, _err = self._inst.parse_saved(saved)   # Fehler meldet der Prüfschritt
            self._saved = {**soll, **annahmen}
            self._over = dict(self._saved)
            self._render()
        except Exception as e:                   # Vorlage fehlt/fehlerhaft: melden, nicht abstürzen
            self._inst, self._saved, self._over = None, {}, {}
            self._show_empty()
            self.failed.emit(str(e))
            return
        self.show()
        self.raise_()
        self.refs_selected.emit(self._inst.all_refs())

    def current_id(self):
        return self._inst.id if self._inst else None

    def refresh_theme(self):
        if self._web is None:                        # noch nicht geladen: Ladeseite folgt der Palette
            return
        if self._inst is not None:
            self._render()
        else:
            self._show_empty()

    def _render(self):
        import calchtml
        if self._web is None:
            return
        res = self._inst.evaluate(self._over)
        closed = settings.get(_SETTING_CLOSED, {})
        docs = bibliography.load_documents()             # Fundstellen frisch (Datei editierbar)
        self._web.setHtml(calchtml.page(self._inst, res, _colors(),
                                        resolve=lambda src: bibliography.calc_source(src, docs),
                                        saved=self._saved, closed=closed),
                          QUrl("qrc:///"))

    def _show_empty(self):
        if self._web is None:
            return
        c = _colors()
        self._web.setHtml(
            f'<body style="background:{c.get("bg", "#fff")};color:{c.get("muted", "#888")};'
            f'font-family:Segoe UI,sans-serif;font-size:12px;padding:12px">'
            f"Keine Rechnung gewählt.<br><br>Rechnungen öffnen: im Navigator „Rechnungen“ "
            f"oder per Rechtsklick auf einen Befund („Rechnung öffnen“).</body>")

    # ------------------------------------------------------------------ Eingaben
    def _state(self, bad=()):
        import calchtml
        return json.dumps(calchtml.state(self._inst, self._inst.evaluate(self._over), bad,
                                         saved=self._saved), ensure_ascii=False)

    def _set_input(self, name, text):
        import calcunits
        if self._inst is None:
            return ""
        q = self._inst.spec.sheet.quantities.get(name)
        if q is None or not self._inst.editable(q):
            return self._state()
        if not str(text or "").strip():
            self._over = self._inst.reset_input(self._over, name)
            return self._state()
        v = calcunits.parse(text, q.unit)
        if v is None:
            return self._state(bad=[name])
        self._over = self._inst.set_input(self._over, name, v)
        return self._state()

    def _reset(self, name):
        if self._inst is None:
            return ""
        if name is None:
            self._over = dict(self._saved)           # zurück auf das gespeicherte Soll
        else:
            self._over = self._inst.reset_input(self._over, name)
            sh = self._inst.spec.sheet
            for n in [name] + [f.name for f in sh.followers(sh.quantities[name].symbol)]:
                if n in self._saved:
                    self._over[n] = self._saved[n]
        return self._state()

    # ------------------------------------------------------------------ Soll
    def _save_soll(self):
        """Freie Eingaben als Soll in die Projektdatei (über das Hauptfenster)."""
        if self._inst is None or self._inst.free:
            return ""
        block = self._inst.to_saved(self._over)
        if not block:
            return self._delete_soll()
        self.soll_save_requested.emit(self._inst.id, block)
        soll, annahmen, _err = self._inst.parse_saved(block)
        self._saved = {**soll, **annahmen}
        return self._state()

    def _delete_soll(self):
        """Gespeichertes Soll entfernen; die Eingaben bleiben als freie Eingaben stehen."""
        if self._inst is None or self._inst.free:
            return ""
        self.soll_delete_requested.emit(self._inst.id)
        self._saved = {}
        return self._state()

    def _apply_suggest(self, i):
        if self._inst is None:
            return ""
        res = self._inst.evaluate(self._over)
        if not 0 <= i < len(res.suggests) or res.suggests[i].snapped is None:
            return self._state()
        s = res.suggests[i]
        sh = self._inst.spec.sheet
        for sym in [s.suggest.var, *s.suggest.tie]:
            self._over[sh.q(sym).name] = s.snapped
        return self._state()
