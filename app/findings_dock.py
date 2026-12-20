"""
findings_dock.py - FindingsDock: grafische, filterbare Meldungsanzeige.

Liest AUSSCHLIESSLICH die vom Runner erzeugte
`reports/<Projekt>_findings.json` (entkoppelt vom Checker-Code) und
zeigt die Befunde als nach Haupt-RefDes gruppierten Baum. Filter: Freitext,
Schweregrad (FEHLER/WARNUNG/HINWEIS/INFO) und Checker. Ein Klick auf einen
Befund meldet ihn per Signal `finding_activated` an das Hauptfenster, das dann
zum Blatt springt und Bauteil/Netz selektiert.

Datenstruktur je Finding (kanonisch, s. capabilities/checks/findings.py):
  checker, level, confidence, msg, main_ref, main_net, refs[], nets[],
  tag, clause, sources, justification, sheet, id
"""
from refsort import refdes_key                    # natürliche RefDes-Ordnung
import json
import os

from PySide6.QtCore import Qt, QPoint, QSize, Signal, QUrl
from PySide6.QtGui import (QColor, QBrush, QIcon, QPixmap, QPainter, QPalette, QPen, QPolygon,
                           QDesktopServices)
from PySide6.QtWidgets import (QDockWidget, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QLineEdit, QComboBox, QCheckBox, QTreeWidget,
                               QTreeWidgetItem, QToolButton, QMenu, QApplication,
                               QAbstractItemView)

import bibliography                              # Zitierschlüssel -> Dokument, Locator-Text
import checker_registry                          # alle Checker für das Dropdown
import severity                                # gemeinsame Schweregrad-Symbole/-Farben
import settings
LEVELS = severity.LEVELS
LEVEL_ORDER = severity.LEVEL_ORDER
_ROLE = Qt.UserRole + 1
SETTINGS_KEY = "findings_dock"               # settings.json: gemerkte Gruppierung
_GROUP_ROLE = Qt.UserRole + 2                # Gruppen-Kopf: RefDes/Checker-Schlüssel

# Interner Schalter (Define, kein Menü): Gruppierung „RefDes" hierarchisch? True = ein
# Befund steht unter der IC-Instanz, für die sein Checker lief (Feld `instance`), und
# darunter unter seinem Bauteil (ADIN1100 N5 ▸ C13 ▸ Koppel-C-Befund). False = flach
# nach Haupt-Bauteil wie früher (C13 als eigene oberste Gruppe).
GROUP_BY_INSTANCE = True

# Interner Schalter (Define, kein Menü): Meldungstext im Baum kürzen?
# 0 / None = keine Kürzung (volle Meldung); >0 = max. Zeichen, dann mit „…".
MSG_MAX_CHARS = 0


def _status_icon(state):
    """16px-Statusicon für den Re-Run-Button (dient zugleich als Statusanzeige):
       'ok'      -> grüner Kreis mit Haken (Checks aktuell)
       'stale'   -> oranger Refresh-Pfeil (Konfig geändert -> erneut prüfen)
       'running' -> grauer Kreis (Check läuft)
    """
    pm = QPixmap(18, 18)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    if state == "ok":
        p.setBrush(QColor("#2e9e4f"))
        p.setPen(Qt.NoPen)
        p.drawEllipse(1, 1, 16, 16)
        pen = QPen(QColor("#ffffff"))
        pen.setWidth(2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(5, 9, 8, 12)
        p.drawLine(8, 12, 13, 6)
    elif state == "running":
        p.setBrush(QColor("#9aa4b0"))
        p.setPen(Qt.NoPen)
        p.drawEllipse(1, 1, 16, 16)
    else:  # stale: oranger Kreisbogen + Pfeilspitze = "erneut prüfen"
        pen = QPen(QColor("#e07a00"))
        pen.setWidth(2)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(3, 3, 12, 12, 40 * 16, 280 * 16)   # offener Kreis (Lücke oben rechts)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#e07a00"))
        p.drawPolygon(QPolygon([QPoint(13, 1), QPoint(16, 7), QPoint(10, 6)]))  # Pfeilspitze
    p.end()
    return QIcon(pm)


class FindingsDock(QDockWidget):
    finding_activated = Signal(object)           # finding-dict (Klick/Doppelklick)
    rerun_requested = Signal()                   # Re-Run-Button gedrückt
    calc_requested = Signal(str)                 # „Rechnung öffnen“ -> Kennung (vorlage@RefDes)
    source_requested = Signal(dict)              # „Quelle öffnen“ -> interner Betrachter

    def __init__(self, parent=None):
        super().__init__("Checker Findings", parent)
        self.setObjectName("FindingsDock")
        self._findings = []
        self._docs = {}                              # Bibliografie (knowledge/documents.yaml)

        root = QWidget(self)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        # Alles in einer Zeile (vertikaler Platz ist knapp): Schweregrad-
        # Checkboxen mit Gesamtzahl je Stufe, sichtbar-Zähler, Gruppierung,
        # Checker-Filter und ganz rechts das Suchfeld.
        row = QHBoxLayout()
        # Ganz links: Re-Run-Button, der zugleich den Prüf-Status anzeigt (grün =
        # aktuell, oranger Pfeil = Konfiguration geändert -> erneut prüfen).
        self.rerun_btn = QToolButton()
        self.rerun_btn.setAutoRaise(True)
        self.rerun_btn.setFixedSize(26, 26)
        self.rerun_btn.setIconSize(QSize(18, 18))
        self.rerun_btn.clicked.connect(lambda: self.rerun_requested.emit())
        row.addWidget(self.rerun_btn)
        row.addSpacing(6)
        self._status = None
        self.set_status("ok")
        self.level_cb = {}
        for lv in LEVELS:
            cb = QCheckBox(severity.label(lv).capitalize())
            cb.setChecked(lv != "INFO")          # INFO standardmäßig aus (Doku-Rauschen)
            cb.stateChanged.connect(self._rebuild)
            self.level_cb[lv] = cb
            row.addWidget(cb)
        self.summary = QLabel("")                # "27/82 sichtbar"
        row.addWidget(self.summary)
        row.addSpacing(12)
        row.addWidget(QLabel("Gruppierung:"))
        self.group_combo = QComboBox()          # Gruppier-Modus: nach RefDes oder nach Checker
        self.group_combo.addItem("RefDes", "ref")
        self.group_combo.addItem("Checker", "checker")
        i = self.group_combo.findData(settings.get(SETTINGS_KEY, {}).get("group"))
        self.group_combo.setCurrentIndex(max(0, i))      # gemerkte Gruppierung
        self.group_combo.currentIndexChanged.connect(self._rebuild)
        self.group_combo.currentIndexChanged.connect(self._remember_group)
        row.addWidget(self.group_combo)
        self.checker_combo = QComboBox()
        self.checker_combo.addItem("alle Checker", None)
        self.checker_combo.currentIndexChanged.connect(self._rebuild)
        row.addWidget(self.checker_combo)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Suche (Meldung, RefDes, Netz) …")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._rebuild)
        row.addWidget(self.search, 1)
        lay.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.itemClicked.connect(self._on_click)
        self.tree.itemActivated.connect(self._on_click)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        lay.addWidget(self.tree, 1)

        self.setWidget(root)

    # --------------------------------------------------------------- Status
    def set_status(self, state):
        """Statuszustand des Re-Run-Buttons setzen: 'ok' | 'stale' | 'running'."""
        self._status = state
        self.rerun_btn.setIcon(_status_icon(state))
        self.rerun_btn.setToolTip({
            "ok":      "Checker aktuell — erneut prüfen",
            "stale":   "Projekt-Konfiguration geändert — Checker erneut laufen lassen",
            "running": "Checker laufen …",
        }.get(state, "Checker erneut laufen lassen"))
        self.rerun_btn.setEnabled(state != "running")

    # ------------------------------------------------------------------ laden
    def load_path(self, path):
        """findings.json einlesen (oder leeren, wenn nicht vorhanden)."""
        if not path or not os.path.exists(path):
            self._findings = []
            self.summary.setText("Keine findings.json gefunden (Projekt prüfen lassen).")
            self.tree.clear()
            return
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as e:                    # pragma: no cover
            self._findings = []
            self.summary.setText(f"findings.json nicht lesbar: {type(e).__name__}: {e}")
            self.tree.clear()
            return
        self._findings = data.get("findings", [])
        self._docs = bibliography.load_documents()   # bei jedem Laden frisch (Datenblatt ersetzt?)
        found = {f.get("checker") for f in self._findings if f.get("checker")}
        grey = QBrush(self.palette().color(QPalette.Disabled, QPalette.Text))
        self.checker_combo.blockSignals(True)
        self.checker_combo.clear()
        self.checker_combo.addItem("alle Checker", None)
        for c in sorted(found | set(checker_registry.checker_order())):
            # Anzeige kürzen: Endung "_check" spart Platz, Datenwert bleibt voll.
            label = c[:-6] if c.endswith("_check") else c
            self.checker_combo.addItem(label, c)
            if c not in found:                           # gelaufen ohne Befund oder ruht
                i = self.checker_combo.count() - 1
                self.checker_combo.setItemData(i, grey, Qt.ForegroundRole)
                self.checker_combo.setItemData(i, "Keine Befunde", Qt.ToolTipRole)
        self.checker_combo.blockSignals(False)
        self._counts = data.get("counts", {})
        self._rebuild()

    def show_checker(self, checker):
        """Von außen (Ex-Navigator) auf einen Checker filtern. Bleibt so nichts
        sichtbar, weil der Checker nur INFO liefert, wird INFO mit eingeschaltet."""
        i = self.checker_combo.findData(checker)
        if i < 0:
            return
        self.search.clear()
        self.checker_combo.setCurrentIndex(i)
        if not any(self._passes(f) for f in self._findings):
            self.level_cb["INFO"].setChecked(True)

    # --------------------------------------------------------------- filtern
    def _passes(self, f):
        if not self.level_cb.get(f.get("level"), None) or not self.level_cb[f["level"]].isChecked():
            return False
        sel = self.checker_combo.currentData()
        if sel and f.get("checker") != sel:
            return False
        q = self.search.text().strip().lower()
        if q:
            hay = " ".join([str(f.get("msg", "")), str(f.get("main_ref") or ""),
                            str(f.get("main_net") or ""), " ".join(f.get("refs") or []),
                            " ".join(f.get("nets") or [])]).lower()
            if q not in hay:
                return False
        return True

    def _group_key(self, f):
        if self.group_combo.currentData() == "checker":     # nach Thema: alle gleichartigen zusammen
            return f.get("checker") or "?"
        return f.get("main_ref") or f.get("main_net") or "Allgemein"

    def _remember_group(self, *_):
        settings.update(SETTINGS_KEY, group=self.group_combo.currentData())

    def _rebuild(self):
        self.tree.clear()
        shown = [f for f in self._findings if self._passes(f)]
        # Gesamtzahl je Stufe (aus der Datei) direkt in den Checkbox-Text;
        # daneben nur noch der sichtbar/gesamt-Zähler.
        cnt = getattr(self, "_counts", {}) or {}
        for lv in LEVELS:
            self.level_cb[lv].setText(f"{severity.label(lv).capitalize()} ({cnt.get(lv, 0)})")
        self.summary.setText(f"{len(shown)}/{len(self._findings)} sichtbar")

        # {oberste Gruppe: {Untergruppe|None: [Befunde]}} — Untergruppen nur bei
        # hierarchischer RefDes-Gruppierung (GROUP_BY_INSTANCE).
        groups = {}
        for f in shown:
            top, sub = self._group_path(f)
            groups.setdefault(top, {}).setdefault(sub, []).append(f)

        def worst(fs):
            return min(LEVEL_ORDER.get(x["level"], 9) for x in fs)

        def all_of(subs):
            return [f for fs in subs.values() for f in fs]

        for key in sorted(groups, key=lambda k: (worst(all_of(groups[k])), refdes_key(k))):
            subs = groups[key]
            top = self._group_item(key, all_of(subs))
            self.tree.addTopLevelItem(top)
            # Eigene Befunde und Untergruppen gemeinsam nach Schweregrad: eine WARNUNG
            # am Kondensator steht vor einem HINWEIS am IC.
            rows = [(LEVEL_ORDER.get(f["level"], 9), 0, "", f) for f in subs.get(None, [])]
            rows += [(worst(subs[k]), 1, k, None) for k in subs if k is not None]
            for _lv, _kind, sk, f in sorted(rows, key=lambda r: (r[0], r[1], refdes_key(r[2]))):
                if f is not None:
                    self._add_findings(top, [f])
                    continue
                child = self._group_item(sk, subs[sk])
                top.addChild(child)
                self._add_findings(child, subs[sk])
                child.setExpanded(worst(subs[sk]) <= LEVEL_ORDER["WARNUNG"])
            top.setExpanded(worst(all_of(subs)) <= LEVEL_ORDER["WARNUNG"])   # Fehler/Warnungen offen

    def refresh_colors(self):
        """Nach einem Designwechsel: Baum mit den Farben des neuen Designs neu aufbauen,
        die Auswahl bleibt erhalten."""
        cur = self.tree.currentItem()
        f = cur.data(0, _ROLE) if cur is not None else None
        self._rebuild()
        if f:
            self._select_finding(f)

    def _group_path(self, f):
        """(oberste Gruppe, Untergruppe|None). Hierarchisch: die Instanz, für die der
        Checker lief, oben, das Haupt-Bauteil darunter — sofern es nicht sie selbst ist."""
        own = self._group_key(f)
        inst = f.get("instance")
        if (GROUP_BY_INSTANCE and self.group_combo.currentData() != "checker"
                and inst and inst != own):
            return inst, own
        return own, None

    @staticmethod
    def _group_item(key, fs):
        fs = sorted(fs, key=lambda x: LEVEL_ORDER.get(x["level"], 9))
        it = QTreeWidgetItem([f"{key}  ({len(fs)})"])
        it.setForeground(0, QBrush(severity.color(fs[0]["level"])))
        it.setData(0, _GROUP_ROLE, key)
        return it

    def _add_findings(self, parent, fs):
        for f in sorted(fs, key=lambda x: LEVEL_ORDER.get(x["level"], 9)):
            short = (f["msg"] if not MSG_MAX_CHARS or len(f["msg"]) <= MSG_MAX_CHARS
                     else f["msg"][:MSG_MAX_CHARS - 1] + "…")
            it = QTreeWidgetItem([f"[{severity.label(f['level'])}] {short}"])
            it.setForeground(0, QBrush(severity.color(f["level"])))
            tip = (f"{f['checker']} · {f.get('tag') or ''}\n{f['msg']}"
                   + (f"\nNorm: {f['clause']}" if f.get('clause') else "")
                   + "".join(f"\nQuelle: {bibliography.source_label(s, self._docs)}"
                             for s in f.get("sources") or [])
                   + (f"\nRefDes: {', '.join(f['refs'])}" if f.get('refs') else "")
                   + (f"\nNetze: {', '.join(f['nets'])}" if f.get('nets') else ""))
            it.setToolTip(0, tip)
            it.setData(0, _ROLE, f)
            parent.addChild(it)

    def _items(self):
        """Alle Einträge des Baums in Anzeige-Reihenfolge (Gruppen und Befunde)."""
        stack = [self.tree.topLevelItem(i) for i in reversed(range(self.tree.topLevelItemCount()))]
        while stack:
            it = stack.pop()
            yield it
            stack.extend(it.child(j) for j in reversed(range(it.childCount())))

    def _focus(self, item):
        """Eintrag auswählen, seine Vorfahren (und ihn als Gruppe) aufklappen, hinscrollen."""
        p = item.parent()
        while p is not None:
            p.setExpanded(True)
            p = p.parent()
        if item.data(0, _GROUP_ROLE) is not None:
            item.setExpanded(True)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item, QAbstractItemView.PositionAtTop)

    def _on_click(self, item, _col=0):
        f = item.data(0, _ROLE)
        if f:
            self.finding_activated.emit(f)

    # ----------------------------------------------------------- Kontextmenü
    @staticmethod
    def _short_checker(c):
        """Anzeige-Kürzel eines Checkers (Endung '_check' weg, wie im Dropdown)."""
        return c[:-6] if c and c.endswith("_check") else (c or "?")

    def _set_group(self, key):
        """Gruppier-Modus umschalten ('ref'|'checker') -> löst _rebuild aus."""
        i = self.group_combo.findData(key)
        if i >= 0:
            self.group_combo.setCurrentIndex(i)

    def select_ref(self, refdes):
        """Von außen (Doppelklick im Schaltplan): den Eintrag dieses Bauteils auswählen,
        ohne die Gruppierung zu ändern. Gruppierung RefDes: seine Gruppe (oberste oder,
        hierarchisch, die Untergruppe unter seiner Instanz). Gruppierung Checker: sein
        schwerster Befund (unter allen, die es als Haupt-Bauteil oder in `refs` nennen).
        Rückgabe False, wenn das Bauteil in keinem sichtbaren Befund vorkommt."""
        items = list(self._items())
        if self.group_combo.currentData() != "checker":
            grp = next((it for it in items if it.data(0, _GROUP_ROLE) == refdes), None)
            if grp is not None:
                self._focus(grp)
                return True
        finds = [(it, it.data(0, _ROLE)) for it in items if it.data(0, _ROLE)]

        # Schwerster Befund, der das Bauteil nennt (= der, der es einfärbt); bei
        # Gleichstand der mit ihm als Haupt-Bauteil, dann der erste im Baum.
        cands = [(LEVEL_ORDER.get(f["level"], 9), f.get("main_ref") != refdes, i, it)
                 for i, (it, f) in enumerate(finds)
                 if f.get("main_ref") == refdes or refdes in (f.get("refs") or [])]
        hit = min(cands)[3] if cands else None
        if hit is None:
            return False
        self._focus(hit)
        return True

    def _select_finding(self, target):
        """Nach dem Umgruppieren denselben Befund wieder auswählen und in den
        sichtbaren Bereich holen (Vergleich per id, sonst Objekt-Identität)."""
        tid = target.get("id")
        for it in self._items():
            fd = it.data(0, _ROLE)
            if fd is target or (tid is not None and fd and fd.get("id") == tid):
                self._focus(it)
                return

    def _show_context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            return
        f = item.data(0, _ROLE)
        if not f:                                    # Gruppen-Kopf -> kein Menü
            return
        net = f.get("main_net") or next(iter(f.get("nets") or []), None)
        ref = f.get("main_ref") or next(iter(f.get("refs") or []), None)

        menu = QMenu(self.tree)
        a_net = menu.addAction("Kopiere Netname")
        a_net.setEnabled(bool(net))
        a_ref = menu.addAction("Kopiere RefDes")
        a_ref.setEnabled(bool(ref))
        a_msg = menu.addAction("Kopiere Nachricht")
        # Zusatz-Kopierwerte des Checkers (z.B. "Netname (Vorschlag)" zu einem
        # unverbundenen Pin, "Vorhandene Pins"): Wert steckt nicht in main_net/ref.
        copy_extra = []
        for label, value in f.get("copyables") or []:
            copy_extra.append((menu.addAction(f"Kopiere {label}"), value))
        a_just = menu.addAction("Begründung kopieren")
        a_just.setEnabled(bool(f.get("justification")))
        menu.addSeparator()
        a_calc = menu.addAction("Rechnung öffnen")
        a_calc.setEnabled(bool(f.get("calc")))
        # Quelle öffnen ▸ je Quelle ein Eintrag: Datenblatt im internen Betrachter, die
        # Stelle markiert (fehlt die PDF, fragt das Hauptfenster nach dem Laden).
        # Im PDF-Programm öffnen ▸ dasselbe extern mit #page=N (ob der Viewer springt,
        # liegt an ihm).
        src_menu = menu.addMenu("Quelle öffnen")
        ext_menu = menu.addMenu("Im PDF-Programm öffnen")
        open_src, open_ext = [], []
        for s in f.get("sources") or []:
            label = bibliography.source_label(s, self._docs)
            act = src_menu.addAction(label)
            ok = bibliography.openable(s, self._docs)
            act.setEnabled(ok)
            act.setToolTip(f"„{s['quote']}“" if ok and s.get("quote") else
                           "" if ok else "Dokument nicht in knowledge/documents.yaml")
            open_src.append((act, s))
            url = bibliography.source_url(s, self._docs)
            act = ext_menu.addAction(label)
            act.setEnabled(bool(url))
            if not url:
                act.setToolTip("Dokument nicht in knowledge/documents.yaml oder Datei fehlt")
            open_ext.append((act, url))
        src_menu.setEnabled(any(a.isEnabled() for a, _ in open_src))
        ext_menu.setEnabled(any(a.isEnabled() for a, _ in open_ext))
        src_menu.setToolTipsVisible(True)
        ext_menu.setToolTipsVisible(True)
        menu.addSeparator()
        # Pivot: bei RefDes-Gruppierung -> "Alle <checker> Meldungen" (auf Checker
        # umschalten); steht die Gruppierung schon auf Checker -> "Alle <refdes>".
        if self.group_combo.currentData() == "checker":
            a_pivot = menu.addAction(f"Alle {ref or '?'} Meldungen")
            a_pivot.setEnabled(bool(ref))
            pivot_key = "ref"
        else:
            a_pivot = menu.addAction(f"Alle {self._short_checker(f.get('checker'))} Meldungen")
            a_pivot.setEnabled(bool(f.get("checker")))
            pivot_key = "checker"

        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is a_calc:
            self.calc_requested.emit(f["calc"])
        elif chosen is a_net:
            QApplication.clipboard().setText(str(net))
        elif chosen is a_ref:
            QApplication.clipboard().setText(str(ref))
        elif chosen is a_msg:
            QApplication.clipboard().setText(str(f.get("msg", "")))
        elif any(chosen is act for act, _ in copy_extra):
            QApplication.clipboard().setText(next(v for act, v in copy_extra if act is chosen))
        elif chosen is a_just:
            QApplication.clipboard().setText(" ".join(str(f.get("justification", "")).split()))
        elif any(chosen is act for act, _ in open_src):
            self.source_requested.emit(next(s for act, s in open_src if act is chosen))
        elif any(chosen is act for act, _ in open_ext):
            QDesktopServices.openUrl(QUrl(next(u for act, u in open_ext if act is chosen)))
        elif chosen is a_pivot:
            self._set_group(pivot_key)               # _rebuild läuft synchron
            self._select_finding(f)                  # denselben Eintrag erneut markieren
