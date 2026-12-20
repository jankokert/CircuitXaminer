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
"""
import json

from PySide6.QtCore import QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QVBoxLayout, QWidget

import bibliography
import settings

try:
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineWidgets import QWebEngineView
    _HAVE_WEBENGINE = True
except Exception:                                   # pragma: no cover
    _HAVE_WEBENGINE = False

_SETTING_CLOSED = "calc_closed_sections"           # Abschnitt -> eingeklappt (gemerkt)

# Rechter Rand folgt der Auswahl (Define, app/options.py `gui.calc_follows_selection`):
#   True  = EIN Panel rechts, keine Tab-Leiste: ist der Navigator „Rechnungen“ vorn und das
#           angeklickte Bauteil in einer Rechnung, zeigt es die Rechnung, sonst die
#           Eigenschaften; vor jedem anderen Navigator nie eine Rechnung (viewer._sync_right)
#   False = Eigenschaften und Rechnung als Tabs; der Tab „Rechnung“ erscheint erst mit
#           einer geöffneten Rechnung
FOLLOW_SELECTION = True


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
        """Fundstelle öffnen: Datenblatt im Standard-Viewer (#page=N), sonst der Link."""
        if url:
            QDesktopServices.openUrl(QUrl(url))


class CalcDock(QDockWidget):
    refs_selected = Signal(list)
    refs_hovered = Signal(list)
    ref_jump = Signal(str)
    soll_save_requested = Signal(str, object)
    soll_delete_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__("Rechnung", parent)
        self.setObjectName("CalcDock")
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self._inst = None
        self._over = {}                              # freie Eingaben: Größe -> SI
        self._saved = {}                             # gespeichertes Soll/Annahmen: Größe -> SI
        root = QWidget(self)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        self._web = None
        if _HAVE_WEBENGINE:
            self._web = QWebEngineView(root)
            self._bridge = _Bridge(self)
            self._channel = QWebChannel(self._web.page())
            self._channel.registerObject("bridge", self._bridge)
            self._web.page().setWebChannel(self._channel)
            lay.addWidget(self._web)
        else:                                        # pragma: no cover
            lay.addWidget(QLabel("Rechnungen brauchen QtWebEngine."))
        self.setWidget(root)
        self._show_empty()

    # ------------------------------------------------------------------ öffnen
    def open_calc(self, calc, saved=None):
        """Rechnung aus `<Projekt>_calcs.json` (Dict) oder Vorlagen-ID (freier Rechner).
        saved: Block `calculations.<id>` der Projektdatei (gespeichertes Soll)."""
        import calcengine                            # SymPy erst bei Bedarf laden
        self._inst = (calcengine.Instance(calc) if isinstance(calc, str)
                      else calcengine.Instance.from_dict(calc))
        soll, annahmen, _err = self._inst.parse_saved(saved)   # Fehler meldet der Prüfschritt
        self._saved = {**soll, **annahmen}
        self._over = dict(self._saved)
        self._render()
        self.show()
        self.raise_()
        self.refs_selected.emit(self._inst.all_refs())

    def current_id(self):
        return self._inst.id if self._inst else None

    def has_calc(self):
        """Ist eine Rechnung geöffnet? Ohne bleibt das Dock ausgeblendet."""
        return self._inst is not None

    def refresh_theme(self):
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
