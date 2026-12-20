"""
factsheet_dock.py - Dock „Factsheet“: was das Factsheet eines Bauteils weiß und was davon
geprüft wird.

Rechts neben „Eigenschaften“ (als Tab), folgt der Auswahl. Inhalt kommt fertig aus
`factsheet_facts.summarize` (das Hauptfenster trägt Factsheet, Netzmodell und Ergebnisse
zusammen, window_factsheet.py); hier wird nur angezeigt:

  Kopf       Factsheet-Datei (Link öffnet sie), Hersteller/Teilenummer, Status, Stand,
             Pin-Abdeckung in einer Zeile
  Pins       je Pin: Zustand (geprüft / beschrieben / geprüft ohne Fakt / ohne Fakt /
             Masse / unbeschaltet), Checker (Kurzname)
  Fakten     je Abschnitt mit seinem Checker, darunter die Fakten mit Pins und Ergebnis
             (Pin-Übersicht: Pin-Name, in der zweiten Spalte seine Beschreibung)
  Abschnitte ohne Checker   steht im Factsheet, prüft aber niemand
  Bauteile an den Pins ohne Prüfung   Passive an Pin-Netzen, die kein Ergebnis nennt

Drei schmale Spalten: Eintrag, Prüfung/Beschreibung (höchstens DESCRIPTION_MAX_PX breit,
Rest im Tooltip), Ergebnis. Ein Eintrag mit Fundstelle trägt vorn ein kleines Blatt-Icon:
Tooltip darüber = Fundstelle(n) („Tab. 7-1 · S. 28“, Zitat), Klick darauf zeigt sie im
internen Betrachter (mehrere Quellen: Auswahlmenü); ebenso Doppelklick auf die Zeile.
Kontextmenü: „Quelle öffnen“ / „Im PDF-Programm öffnen“. Ein einfacher Klick auf die Zeile
zeigt weiterhin die Bauteile.

Signale an das Hauptfenster:
  refs_selected(list)     Zeile geklickt -> Bauteile zeigen und hervorheben
  refs_hovered(list)      Maus über einer Zeile -> Bauteile kurz markieren ([] = aus)
  open_file(str)          Link im Kopf -> Factsheet-Datei öffnen
  source_requested(dict)  Quelle öffnen -> Datenblatt im Betrachter an der Stelle
"""
import html

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QUrl, Signal
from PySide6.QtGui import (QBrush, QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap)
from PySide6.QtWidgets import (QDockWidget, QLabel, QMenu, QStyle, QToolTip, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

import bibliography
import factsheet_facts as ff
import severity
from refsort import sort_refs

_REFS = Qt.UserRole + 1
_SOURCES = Qt.UserRole + 2
_COLS = 3                                           # Eintrag, Prüfung/Beschreibung, Ergebnis

# Interne Schalter (Defines)
DESCRIPTION_MAX_PX = 260   # größte Breite der Spalte „Prüfung/Beschreibung“ (Pixel)
_ICON_PX = 12              # Blatt-Icon der Fundstelle

# Zustand eines Pins -> Befund-Stufe für die Farbe (None = normale Schrift, "" = grau)
_STATE_LEVEL = {ff.CHECKED: None, ff.DESCRIBED: "HINWEIS", ff.CHECKED_NO_FACT: "INFO",
                ff.NO_FACT: "WARNUNG", ff.GROUND: "", ff.UNCONNECTED: ""}
_OK_HEX = ("#259248", "#5cc27f")                   # hell / dunkel


def _result_text(level):
    if not level:
        return "kein Ergebnis zugeordnet"
    if level == "OK":
        return "✓ OK"
    return f"{severity.symbol(level)} {severity.label(level)}".strip()


def _source_icon():
    """Kleines Blatt mit Eselsohr und Zeilen: „hier steht eine Fundstelle“."""
    pm = QPixmap(_ICON_PX, _ICON_PX)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor("#a8503a"))
    pen.setWidthF(1.0)
    p.setPen(pen)
    p.setBrush(QColor("#fbefe9"))
    w = _ICON_PX - 1
    p.drawPolygon([QPoint(2, 0), QPoint(w - 3, 0), QPoint(w, 3), QPoint(w, w), QPoint(2, w)])
    for y in (4, 6, 8):
        p.drawLine(4, y, w - 2, y)
    p.end()
    return QIcon(pm)


def _level_hex(level):
    if level == "OK":
        return _OK_HEX[severity.is_dark()]
    if level == "":
        return None                                 # grau: Platzhalterfarbe der Palette
    return severity.css(level) if level else None


class FactsheetDock(QDockWidget):
    refs_selected = Signal(list)
    refs_hovered = Signal(list)
    open_file = Signal(str)
    source_requested = Signal(dict)

    def __init__(self, parent=None):
        super().__init__("Factsheet", parent)
        self.setObjectName("factsheet_dock")
        self._last = None                            # (Kopf, Zusammenfassung) für Designwechsel
        self._path = None
        self._docs = {}                              # Literatur-Katalog (je Anzeige frisch)
        self._icon = _source_icon()
        w = QWidget(self)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        self.head = QLabel(w)
        self.head.setWordWrap(True)
        self.head.setTextFormat(Qt.RichText)
        self.head.linkActivated.connect(lambda _l: self._path and self.open_file.emit(self._path))
        lay.addWidget(self.head)
        self.tree = QTreeWidget(w)
        self.tree.setColumnCount(_COLS)
        self.tree.setHeaderLabels(["Eintrag", "Prüfung/Beschreibung", "Ergebnis"])
        self.tree.setMouseTracking(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_menu)
        self.tree.itemClicked.connect(self._on_click)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.itemEntered.connect(self._on_hover)
        self.tree.viewport().installEventFilter(self)
        lay.addWidget(self.tree, 1)
        self.setWidget(w)
        self.show_message("Bauteil anklicken, um sein Factsheet zu sehen.")

    # ------------------------------------------------------------ Anzeige
    def show_message(self, text):
        self._last, self._path = None, None
        self.head.setText(html.escape(text))
        self.tree.clear()
        self.tree.hide()

    def show_summary(self, head, summary):
        """head = {refdes, file, path, title, status, updated}; summary aus
        factsheet_facts.summarize."""
        self._last = (head, summary)
        self._path = head.get("path")
        self._docs = bibliography.load_documents()  # frisch (Katalog editierbar)
        c = summary["counts"]
        bits = [f"<b>{html.escape(head['refdes'])}</b> · "
                f"<a href='open'>{html.escape(head['file'])}</a>"]
        if head.get("title"):
            bits.append(html.escape(head["title"]))
        meta = " · ".join(html.escape(x) for x in (head.get("status"),
                                                    head.get("updated") and f"Stand {head['updated']}")
                          if x)
        if meta:
            bits.append(f"<i>{meta}</i>")
        excl = [f"{n} {w}" for n, w in ((c["ground"], "Masse"), (c["unconnected"], "unbeschaltet"))
                if n]
        bits.append(f"Pins mit Fakt: <b>{c['with_fact']} von {c['total']}</b> · geprüft: "
                    f"{c['checked']} von {c['total']}"
                    + (f" <span style='color:{self.palette().placeholderText().color().name()}'>"
                       f"(ohne {', '.join(excl)})</span>" if excl else ""))
        self.head.setText("<br>".join(bits))
        self._fill(summary)
        self.tree.show()

    def refresh_theme(self):
        if self._last:
            self.show_summary(*self._last)

    # ------------------------------------------------------------ Baum
    def _source_tip(self, sources):
        """Tooltip des Blatt-Icons: je Quelle Dokument · Fundstelle und Zitat."""
        sources = [s for s in sources or () if isinstance(s, dict)]
        if not sources:
            return None
        tips = []
        for s in sources:
            line = (bibliography.source_label(s, self._docs) if s.get("cite")
                    else str(s.get("note") or s.get("reference") or ""))
            if s.get("quote"):
                line += f"\n„{s['quote']}“"
            tips.append(line)
        if any(bibliography.openable(s, self._docs) for s in sources):
            tips.append("Klick: Stelle im Datenblatt zeigen")
        return "\n\n".join(tips)

    def _item(self, parent, texts, refs=(), level=None, tip=None, sources=(), tip1=None):
        it = QTreeWidgetItem(parent, [t or "" for t in texts])
        it.setData(0, _REFS, list(refs))
        sources = [s for s in sources or () if isinstance(s, dict)]
        it.setData(0, _SOURCES, sources)
        if sources:
            it.setIcon(0, self._icon)
        hexc = _level_hex(level)
        if level == "":
            brush = QBrush(self.palette().placeholderText().color())
        elif hexc:
            brush = QBrush(QColor(hexc))
        else:
            brush = None
        if brush is not None:
            for col in range(_COLS):
                it.setForeground(col, brush)
        if tip:
            for col in range(_COLS):
                it.setToolTip(col, tip)
        if tip1:                                     # ganze Beschreibung (Spalte gekürzt)
            it.setToolTip(1, tip1)
        return it

    def _group(self, text, expanded=True):
        it = QTreeWidgetItem(self.tree, [text])
        f = it.font(0)
        f.setBold(True)
        it.setFont(0, f)
        it.setFirstColumnSpanned(True)
        it.setExpanded(expanded)
        return it

    def _fill(self, s):
        self.tree.clear()
        titles = self._titles
        c = s["counts"]
        g = self._group(f"Pins ({c['with_fact']} von {c['total']} mit Fakt)")
        for p in s["pins"]:
            tip = (f"Netz: {p['net'] or '—'}"
                   + (f"\nBauteile am Netz: {', '.join(p['parts'])}" if p["parts"] else "")
                   + (f"\nFakten: {'; '.join(p['facts'])}" if p["facts"] else ""))
            self._item(g, [f"{p['pin']} · {p['name']}",                # Checker kurz, wie im Code
                           ", ".join(p["checkers"]) or "—", p["state"]],
                       refs=p["parts"], level=_STATE_LEVEL.get(p["state"]), tip=tip,
                       sources=p.get("sources"))
        g.setExpanded(True)

        g = self._group(f"Fakten ({len(s['facts'])})")
        sections = {}
        for f in s["facts"]:
            sections.setdefault(f["section"], []).append(f)
        for sec, fl in sections.items():
            checkers = fl[0]["checkers"]
            si = self._item(g, [fl[0]["title"], ", ".join(titles(k) for k in checkers)
                                or "kein Checker", ""], level=None if checkers else "",
                            tip=f"Abschnitt {sec}")
            for f in fl:
                tip = "\n".join(x for x in (f["label"] if len(f["label"]) > 60 else None,
                                             f["refs"] and f"Bauteile: {', '.join(f['refs'])}")
                                 if x)
                desc = f.get("description")
                self._item(si, [f["label"], desc or ", ".join(f["pins"]) or "—",
                                _result_text(f["level"]) if checkers else "—"],
                           refs=f["refs"], level=f["level"] if checkers else "",
                           tip=tip or None, sources=f.get("sources"), tip1=desc or None)
            si.setExpanded(True)
        if not s["facts"]:
            self._item(g, ["Das Factsheet beschreibt keine Beschaltung."], level="")

        if s["unread_sections"]:
            g = self._group("Abschnitte ohne Checker")
            for sec in s["unread_sections"]:
                self._item(g, [ff.SECTION_TITLES.get(sec, sec), sec, "nur beschrieben"], level="")

        comp = s["companions"]
        g = self._group(f"Bauteile an den Pins ohne Prüfung ({len(comp)})", expanded=bool(comp))
        order = {r: i for i, r in enumerate(sort_refs([x["ref"] for x in comp]))}
        for x in sorted(comp, key=lambda x: order[x["ref"]]):
            self._item(g, [x["ref"], f"an {x['pin']}", x["net"]], refs=[x["ref"]],
                       level="WARNUNG", tip=f"{x['ref']} hängt an {x['pin']} ({x['net']}); "
                                            "kein Befund und keine Bestätigung nennt es.")
        if not comp:
            self._item(g, ["keine"], level="")
        for col in range(_COLS):
            self.tree.resizeColumnToContents(col)
        if self.tree.columnWidth(1) > DESCRIPTION_MAX_PX:   # schmal halten, Rest im Tooltip
            self.tree.setColumnWidth(1, DESCRIPTION_MAX_PX)

    def set_titles(self, fn):
        """Anzeigename je Checker (checker_registry.title)."""
        self._titles = fn

    _titles = staticmethod(lambda k: k)

    # ------------------------------------------------------------ Maus
    def _icon_rect(self, item):
        """Bildschirmfläche (Viewport) des Blatt-Icons einer Zeile oder None."""
        if item is None or not item.data(0, _SOURCES):
            return None
        r = self.tree.visualItemRect(item)
        left = self.tree.visualRect(self.tree.indexFromItem(item, 0)).left()
        size = self.tree.iconSize().width()
        if size <= 0:                                # Standard: kleine Icons des Styles
            size = self.tree.style().pixelMetric(QStyle.PM_SmallIconSize)
        return QRect(left, r.top(), size + 6, r.height())

    def _on_icon(self, pos):
        """Zeile, deren Blatt-Icon unter `pos` (Viewport) liegt, oder None."""
        item = self.tree.itemAt(pos)
        rect = self._icon_rect(item)
        return item if rect is not None and rect.contains(pos) else None

    def _open_sources(self, item, global_pos):
        """Quelle(n) einer Zeile zeigen: eine öffnen, bei mehreren Auswahlmenü."""
        sources = [s for s in item.data(0, _SOURCES) or ()
                   if bibliography.openable(s, self._docs)]
        if len(sources) == 1:
            self.source_requested.emit(sources[0])
        elif sources:
            menu = QMenu(self.tree)
            acts = {menu.addAction(bibliography.source_label(s, self._docs)): s for s in sources}
            chosen = menu.exec(global_pos)
            if chosen in acts:
                self.source_requested.emit(acts[chosen])

    def _on_click(self, item, _col):
        pos = self.tree.viewport().mapFromGlobal(self.cursor().pos())
        if self._on_icon(pos) is item:
            self._open_sources(item, self.cursor().pos())
            return
        refs = item.data(0, _REFS) or []
        if refs:
            self.refs_selected.emit(list(refs))

    def _on_double_click(self, item, _col):
        """Doppelklick: Quelle(n) der Zeile im Betrachter zeigen."""
        self._open_sources(item, self.cursor().pos())

    def _on_menu(self, pos):
        """Kontextmenü: Quelle öffnen (intern) / Im PDF-Programm öffnen — bei mehreren
        Quellen je ein Untermenü."""
        item = self.tree.itemAt(pos)
        sources = list(item.data(0, _SOURCES) or ()) if item else []
        if not sources:
            return
        menu = QMenu(self.tree)
        menu.setToolTipsVisible(True)
        acts = {}
        for title, external in (("Quelle öffnen", False), ("Im PDF-Programm öffnen", True)):
            host = menu.addMenu(title) if len(sources) > 1 else menu
            for s in sources:
                label = bibliography.source_label(s, self._docs) if s.get("cite") \
                    else str(s.get("note") or "Quelle ohne Zitierschlüssel")[:60]
                url = bibliography.source_url(s, self._docs) if external else None
                act = host.addAction(label if len(sources) > 1 else f"{title}: {label}")
                act.setEnabled(bool(url) if external else bibliography.openable(s, self._docs))
                acts[act] = (s, url)
        chosen = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if chosen in acts:
            src, url = acts[chosen]
            if url:
                QDesktopServices.openUrl(QUrl(url))
            else:
                self.source_requested.emit(src)

    def _on_hover(self, item, _col):
        self.refs_hovered.emit(list(item.data(0, _REFS) or []))

    def eventFilter(self, obj, ev):
        if obj is self.tree.viewport():
            if ev.type() == QEvent.Leave:
                self.refs_hovered.emit([])
            elif ev.type() == QEvent.ToolTip:           # über dem Blatt-Icon: die Fundstelle
                item = self._on_icon(ev.pos())
                if item is not None:
                    QToolTip.showText(ev.globalPos(),
                                      self._source_tip(item.data(0, _SOURCES)), self.tree)
                    return True
        return super().eventFilter(obj, ev)
