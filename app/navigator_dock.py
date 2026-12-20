"""
navigator_dock.py - Projekt-Navigator: drei Bäume in drei Docks (links, als Tabs).

Wie rechts Eigenschaften/Konfiguration sind es zwei eigenständige Docks, die der
Benutzer frei anordnen kann (Tabs, nebeneinander; die Aufteilung merkt sich die App).

  Dock „Schaltplan" (NavigatorDock) — das Design
    Schaltplan (TOP)         -> zeigt das TOP-Blatt
      └ B1 …                 -> je Blatt/Block das Schaltplanblatt
          └ D1 STM32…        -> nur KONFIGURIERTE Bauteile (Projektdatei, instances)
    Dokumente                -> verknüpfte Unterlagen (project.cix `documents:`)
      └ Schaltplan Olimex …  -> je Dokument, darunter je PDF-Seite ein Knoten
    Bestückungsplan          -> nur mit Layout
    Blockdiagramm            -> das generierte Blockdiagramm
    Projekt-Konfiguration    -> Projekteigenschaften (rechts im Eigenschaften-Panel)
      └ Spannungs-Rails      -> Versorgungen je Bezugspotential, Spannung einstellen

  Docks der Plugins (app/plugins.py, `navigator`) — Unterklassen von `_TreeDock` mit
    `load_project(win)`; eigene Knotenarten behandelt `_on_other(kind, payload)`.

  Dock „Rechnungen" (CalcNavigatorDock) — Rechnungen (capabilities/calc)
    Im Projekt               -> je Kapitel die an Bauteile gebundenen Rechnungen (Ampel)
    Freie Rechner            -> alle Vorlagen ohne Bindung (lädt beim Aufklappen)

Alle Docks tragen dieselbe Ampel (Datenstand) und dieselben Signale; das Hauptfenster
verbindet sie gleich.

Signale:
  page_requested(svg_name)      -> Hauptfenster lädt renderings/<svg_name>
  assembly_requested()          -> Hauptfenster zeigt den Bestückungsplan
  assembly_menu_requested(pos)  -> Kontextmenü dieses Eintrags
  document_page_requested(key, page) -> Hauptfenster zeigt die PDF-Seite (0-basiert)
  documents_menu_requested(key, pos) -> Kontextmenü „Dokumente“ (key "") bzw. eines Dokuments
  component_requested(refdes)   -> Eigenschaften-Panel zeigt die BT-Konfig
  project_props_requested()     -> Eigenschaften-Panel zeigt Projekteigenschaften
  rails_requested()             -> Eigenschaften-Panel zeigt die Spannungs-Rails
  spec_requested()              -> Eigenschaften-Panel zeigt die Ex-Spezifikation
  findings_requested(checker)   -> Findings-Dock auf diesen Checker filtern
  calc_requested(calc)          -> Dock „Rechnung“ öffnet die Rechnung (Dict) / Vorlage (ID)
"""
from refsort import sort_refs                     # natürliche RefDes-Ordnung
import glob
import json
import os

import project_file
import projectdocs                                # Dokumente des Projekts (Literatur-Katalog)

import ioutil
import severity

import yamlio
from PySide6.QtCore import Qt, Signal, QPointF
from PySide6.QtGui import QIcon, QPixmap, QColor, QPainter, QFont, QPen, QPolygonF
from PySide6.QtCore import QSize
from PySide6.QtWidgets import (QDockWidget, QHBoxLayout, QLabel, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from findings_dock import _status_icon          # dieselbe Ampel wie im Findings-Dock
from sheet_index import VIEW_SUFFIXES             # generierte Sichten, keine Blätter
from refsort import refdes_key
from project_file import BUILD_STAMP, IMPORT_L1, RENDERINGS, REPORTS   # Ordner im xaminer/

_ROLE = Qt.UserRole + 1                            # payload: (kind, data)



def _icon(letter, bg, fg="#ffffff"):
    """Kleines rundes Icon mit 1-2 Buchstaben (kein Asset nötig)."""
    pm = QPixmap(16, 16)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setBrush(QColor(bg))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(0, 0, 16, 16, 4, 4)
    p.setPen(QColor(fg))
    f = QFont()
    f.setBold(True)
    f.setPixelSize(9 if len(letter) > 1 else 11)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, letter)
    p.end()
    return QIcon(pm)


def _tile(bg):
    """32px-Grundkachel (rundes Ex-farbenes Feld) für Symbol-Icons; gibt (pm, painter)."""
    pm = QPixmap(32, 32)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setBrush(QColor(bg))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(0, 0, 32, 32, 8, 8)
    return pm, p


def _icon_diode(bg="#e0a800", fg="#222222"):
    """Ex-Bauteile: gefüllte Diode (Dreieck + Kathodenbalken + Leitungen) auf Ex-Kachel."""
    pm, p = _tile(bg)
    pen = QPen(QColor(fg))
    pen.setWidthF(2.4)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(5, 16, 11, 16)                          # linke Anschlussleitung
    p.drawLine(21, 16, 27, 16)                         # rechte Anschlussleitung
    p.setBrush(QColor(fg))
    p.drawPolygon(QPolygonF([QPointF(11, 8), QPointF(11, 24), QPointF(21, 16)]))  # Anoden-Dreieck
    p.drawLine(21, 8, 21, 24)                          # Kathodenbalken
    p.end()
    return QIcon(pm)


def _icon_connector(bg="#e0a800", fg="#222222"):
    """Ex-Interfaces: zweipoliger Stecker (Gehäuse + zwei Stifte) auf Ex-Kachel."""
    pm, p = _tile(bg)
    pen = QPen(QColor(fg))
    pen.setWidthF(2.4)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(6, 9, 12, 14, 3, 3)              # Steckergehäuse
    p.drawLine(18, 13, 27, 13)                         # oberer Stift
    p.drawLine(18, 19, 27, 19)                         # unterer Stift
    p.end()
    return QIcon(pm)


def _icon_barrier(bg="#e0a800", fg="#222222"):
    """Ex-Barrieren: zwei Anschlüsse, dazwischen ein diagonaler Trennstrich —
    das Sinnbild für „hier endet die eine Domäne und die nächste beginnt"."""
    pm, p = _tile(bg)
    pen = QPen(QColor(fg))
    pen.setWidthF(2.4)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(5, 16, 13, 16)                          # linker Anschluss
    p.drawLine(19, 16, 27, 16)                         # rechter Anschluss
    pen.setWidthF(3.0)
    p.setPen(pen)
    p.drawLine(19, 7, 13, 25)                          # Trennstrich (diagonal)
    p.end()
    return QIcon(pm)


def _icon_dot(color):
    """Farbpunkt einer Domäne — dieselbe Farbe wie ihre Leitungen im ExBD."""
    pm = QPixmap(16, 16)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setBrush(QColor(color or "#888888"))
    p.setPen(Qt.NoPen)
    p.drawEllipse(3, 3, 10, 10)
    p.end()
    return QIcon(pm)


# ------------------------------------------------------------ Projektdaten
def _read_manifest(proj_dir):
    ppath = project_file.manifest_path(proj_dir)
    if os.path.exists(ppath):
        try:
            return yamlio.load(ppath) or {}
        except Exception:
            return {}
    return {}


def _outputs(proj_dir, manifest):
    """(Namen aller renderings/*.svg, Dateipräfix "<project>_"). Die Dateibasis aller
    Ausgaben ist "<project>_" (check_project.py); nur falls der Projektname nicht zu den
    Dateien passt, auf "_TOP" bzw. den gemeinsamen Präfix zurückfallen."""
    names = {os.path.basename(r)
             for r in glob.glob(os.path.join(proj_dir, RENDERINGS, "*.svg"))}
    if not names:
        return names, ""
    pname = manifest.get("project")
    if pname and any(n.startswith(f"{pname}_") for n in names):
        return names, f"{pname}_"
    t = next((n for n in names if n.endswith("_TOP.svg")), None)
    return names, (t[:-len("TOP.svg")] if t else os.path.commonprefix(sorted(names)))


def _read_findings(path):
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            return (json.load(fh) or {}).get("findings", []) or []
    except Exception:
        return []


# ------------------------------------------------------------ gemeinsame Basis
class _TreeDock(QDockWidget):
    """Kopfzeile mit Ampel + Baum + Klick-Verteilung. Beide Navigator-Docks erben
    davon und haben damit dieselben Signale."""
    page_requested = Signal(str)
    component_requested = Signal(str)
    project_props_requested = Signal()
    rails_requested = Signal()                        # „Spannungs-Rails“ unter Projekt-Konfiguration
    spec_requested = Signal()                         # Klick auf „Ex-Spezifikation"
    interface_requested = Signal(str)                 # Klick auf ein Interface -> Editor + 1. Mitglied
    interfaces_root_requested = Signal()              # Klick auf "Interfaces" -> Neu anlegen/Übersicht
    findings_requested = Signal(str)                  # Klick auf einen Checker -> Findings filtern
    exbom_seed_requested = Signal()                   # „Ex-BOM aus Schaltplan anlegen …"
    update_requested = Signal()                       # Ampel geklickt -> veraltete Stufen nachziehen
    nachweis_requested = Signal()                     # „Nachweis öffnen“ (Entwicklungs-Doku)
    calc_requested = Signal(object)                   # Rechnung (Dict aus _calcs.json) oder Vorlagen-ID
    assembly_requested = Signal()                     # Bestückungsplan
    assembly_menu_requested = Signal(object)          # Rechtsklick darauf -> globalPos
    document_page_requested = Signal(str, int)        # Dokument (Katalogschlüssel), Seite ab 0
    documents_menu_requested = Signal(str, object)    # Rechtsklick „Dokumente“ ("") / Dokument

    def __init__(self, title, object_name, parent=None):
        super().__init__(title, parent)
        self.setObjectName(object_name)
        self.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.itemClicked.connect(self._on_click)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._on_menu)

        # Kopfzeile: EINE Ampel für den ganzen Datenstand (Import, Ex-Analyse, ExBD,
        # Checker). Sie sitzt hier, weil man die Änderungen im Navigator auslöst —
        # Interface bearbeiten, Mitglied hinzufügen — und die Folge sofort sehen soll.
        root = QWidget(self)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(6, 6, 6, 4)
        lay.setSpacing(4)
        head = QHBoxLayout()
        self.state_btn = QToolButton()
        self.state_btn.setAutoRaise(True)
        self.state_btn.setFixedSize(26, 26)
        self.state_btn.setIconSize(QSize(18, 18))
        self.state_btn.clicked.connect(lambda: self.update_requested.emit())
        head.addWidget(self.state_btn)
        self.state_lbl = QLabel("")
        self.state_lbl.setWordWrap(False)
        head.addWidget(self.state_lbl, 1)
        lay.addLayout(head)
        lay.addWidget(self.tree, 1)
        self.set_state("ok", "Daten aktuell", "")
        self.setWidget(root)

        self._ic = {
            "top":   _icon("S", "#2f6fb0"),        # Schaltplan
            "bd":    _icon("▦", "#6c757d"),        # Blockdiagramm
            "asm":   _icon("P", "#2f8f6f"),        # Bestückungsplan
            "block": _icon("B", "#3f7fbf"),        # Blatt/Block
            "comp":  _icon("IC", "#2e9b57"),       # konfiguriertes Bauteil
            "ex":    _icon("Ex", "#e0a800", "#222222"),   # offizielles Ex-Gelb
            "spec":  _icon("⚙", "#e0a800", "#222222"),
            "dom":   _icon("D", "#e0a800", "#222222"),
            "exc":   _icon("C", "#e0a800", "#222222"),
            "exr":   _icon("R", "#e0a800", "#222222"),
            "props": _icon("⚙", "#6c757d"),
            "doc":   _icon("✓", "#6c757d"),        # Nachweis (Entwicklungs-Doku)
            "pdf":   _icon("D", "#a8503a"),        # Dokumente (PDF)
            "pdfpg": _icon("S", "#c98a73"),        # Seite eines Dokuments
            "cov":   _status_icon("ok"),           # Prüfabdeckung: derselbe Haken wie die Ampel
            "part":  _icon_diode(),                # Ex-Bauteile: Diode/Widerstand
            "conn":  _icon_connector(),            # Ex-Interfaces: Stecker
            "barr":  _icon_barrier(),              # Ex-Barrieren: Trennstrich
        }

    # -------------------------------------------------------------- Ampel
    def set_state(self, state, text, tip=""):
        """Datenstand anzeigen: 'ok' (grün) | 'stale' (oranger Pfeil) | 'running'.
        `text` steht daneben, `tip` nennt im Tooltip die betroffenen Stufen."""
        self.state_btn.setIcon(_status_icon(state))
        self.state_btn.setEnabled(state != "running")
        self.state_btn.setToolTip(tip or text)
        self.state_lbl.setText(text)
        self.state_lbl.setToolTip(tip or text)

    # ------------------------------------------------------------- Helfer
    def _add(self, parent_item, label, kind=None, payload=None, icon=None, tip=None):
        it = QTreeWidgetItem([label])
        if kind:
            it.setData(0, _ROLE, (kind, payload))
        if icon is not None:
            it.setIcon(0, icon)
        if tip:
            it.setToolTip(0, tip)
        if parent_item is None:
            self.tree.addTopLevelItem(it)
        else:
            parent_item.addChild(it)
        return it

    def _add_members(self, parent, refs):
        for rd in sort_refs(refs):                   # R1, R2, R10 — überall gleich
            self._add(parent, rd, "component", rd, self._ic["comp"])

    # ------------------------------------------------------------- Klick
    def _on_menu(self, pos):
        item = self.tree.itemAt(pos)
        kind, payload = (item.data(0, _ROLE) if item else None) or (None, None)
        gpos = self.tree.viewport().mapToGlobal(pos)
        if kind == "assembly":
            self.assembly_menu_requested.emit(gpos)
        elif kind == "docs":
            self.documents_menu_requested.emit("", gpos)
        elif kind == "pdfdoc":
            self.documents_menu_requested.emit(payload, gpos)
        elif kind == "pdfpage":
            self.documents_menu_requested.emit(payload[0], gpos)

    def _on_click(self, item, _col=0):
        kind, payload = item.data(0, _ROLE) or (None, None)
        if kind == "page" and payload:
            self.page_requested.emit(payload)
        elif kind == "component" and payload:
            self.component_requested.emit(payload)
        elif kind == "project":
            self.project_props_requested.emit()
        elif kind == "rails":
            self.rails_requested.emit()
        elif kind == "spec":
            self.spec_requested.emit()
        elif kind == "interface":
            self.interface_requested.emit(payload)
        elif kind == "interfaces":
            self.interfaces_root_requested.emit()
        elif kind == "findings" and payload:
            self.findings_requested.emit(payload)
        elif kind == "exbom_seed":
            self.exbom_seed_requested.emit()
        elif kind == "nachweis":
            self.nachweis_requested.emit()
        elif kind == "calc" and payload:
            self.calc_requested.emit(payload)
        elif kind == "assembly":
            self.assembly_requested.emit()
        elif kind == "pdfdoc" and payload:
            self.document_page_requested.emit(payload, 0)
        elif kind == "pdfpage" and payload:
            self.document_page_requested.emit(payload[0], payload[1])
        elif kind:
            self._on_other(kind, payload)

    def _on_other(self, kind, payload):
        """Knotenarten der Plugin-Docks (Unterklassen überschreiben)."""

# ------------------------------------------------------------ Dock „Schaltplan"
class NavigatorDock(_TreeDock):
    def __init__(self, parent=None):
        super().__init__("Schaltplan", "NavigatorDock", parent)

    def load(self, proj_dir, summary=None, has_layout=False):
        """Baum aus renderings/ + Projektdatei + L1 aufbauen. `has_layout`: es gibt
        einen Bestückungsplan."""
        self.tree.clear()
        manifest = _read_manifest(proj_dir)
        names, prefix = _outputs(proj_dir, manifest)
        if not names:
            return
        instances = manifest.get("instances", {}) or {}

        def svg(suffix):
            n = f"{prefix}{suffix}.svg"
            return n if n in names else None

        # Blattnamen aus dem ExBD-Modell: der EDIF-Zellname je Seite (= Name des Blocks im
        # Schaltplan). Bewusst KEINE Pflege in der Projektdatei — die veraltet beim
        # nächsten Umbenennen/Umnummerieren im CAD.
        exbd_model = ioutil.read_json(
            os.path.join(proj_dir, IMPORT_L1, f"{prefix}ExBD.json"), {})
        auto_names = {}
        for bl in exbd_model.get("blocks", []) or []:
            dz = (bl.get("page") or "").split(":")[0]
            if dz and bl.get("cell"):
                auto_names[dz] = bl["cell"]

        # --- Blätter: der Build-Stempel führt Buch (label -> Dateibasis) ------------
        # .build.json nennt GENAU die Blätter des letzten Laufs. Damit fallen die
        # generierten Sichten heraus (die tragen selbst ein 'block'-Feld und würden
        # sonst als Blatt mit allen Blöcken als Kindern erscheinen) und ebenso
        # Altlasten aus einem früheren Projektnamen, die noch in renderings/ liegen.
        views = {svg("blockdiagram"), svg("ExBD_2d")}
        stamp = ioutil.read_json(os.path.join(proj_dir, BUILD_STAMP), {}) or {}
        index = [(e.get("label"), e.get("base")) for e in stamp.get("sheets") or []]
        if not index:                                  # ohne Stempel: aus den Dateien raten
            index = [(None, os.path.splitext(n)[0]) for n in sorted(names)
                     if not n.endswith(VIEW_SUFFIXES)]
        # Blattschlüssel = Teil vor ':' ("B4:Page2" -> "B4"): ein Block kann mehrere
        # Blätter haben — der Blockknoten öffnet das erste, die weiteren hängen darunter.
        pages = {}                                     # Blattschlüssel -> {svg, sub, comps}
        for label, base in index:
            n = f"{base}.svg"
            if not base or n not in names:
                continue
            d = ioutil.read_json(os.path.join(proj_dir, IMPORT_L1, base + "_L1.json")) or {}
            full = label or d.get("block") or ""
            key = full.split(":")[0]
            if not key:
                continue
            comps = d.get("components", []) or []
            if key in pages:
                pages[key]["sub"].append((full.partition(":")[2] or full, n))
                pages[key]["comps"] = pages[key]["comps"] + comps
                continue
            pages[key] = {"svg": n, "sub": [], "comps": comps,
                          "first": full.partition(":")[2],
                          "tpl": (d.get("channel") or {}).get("template")}

        # Hierarchie: Blatt Y ist Kind von X, wenn auf X ein Blocksymbol mit RefDes Y
        # sitzt (dieselbe Regel wie der Blockklick im Viewer). Wurzel = kein Elternteil.
        children = {k: [] for k in pages}
        parent = {}
        for k, s in pages.items():
            for c in s["comps"]:
                rd = c.get("refdes")
                if rd in pages and rd != k and rd not in parent:
                    parent[rd] = k
                    children[k].append(rd)
        # Hauptblatt = Wurzel mit den meisten Unterblättern (leere Doku-Seiten hängen
        # an keinem Blatt und würden sonst als zweites "Schaltplan (…)" erscheinen).
        roots = sorted((k for k in pages if k not in parent),
                       key=lambda k: (-len(children[k]), k)) or sorted(pages)

        # Welche konfigurierten Bauteile liegen auf welchem Blatt?
        # Eine Instanz kann eine Einheit aus Gattern sein (U6 = U6A, U6B) oder die Vorlage
        # eines wiederholten Blatts (U7 gilt für U7A … U7D, channels.expand_instances):
        # gezeigt und angesprungen wird das erste Teil je Einheit.
        by_sheet = {}                                          # "B6" -> [(refdes, kurztext), …]
        shown = set()
        for k, s in pages.items():
            for c in s["comps"]:
                rd = c.get("refdes")
                unit = c.get("refdes_base") or rd
                if unit in shown or not ({rd, unit, c.get("refdes_base_tpl")} & set(instances)):
                    continue
                shown.add(unit)
                part = c.get("part_label") or c.get("part") or ""
                by_sheet.setdefault(k, []).append((rd, f"{unit}  {part}".rstrip()))

        def sheet_label(key):
            nice = auto_names.get(key)
            return f"{key}  {nice}" if nice and nice != key else key

        def add_sheet(parent_item, key, seen, main=False):
            """Blatt + (rekursiv) seine Unterblätter + konfigurierte Bauteile."""
            seen.add(key)
            label = f"Schaltplan ({sheet_label(key)})" if main else sheet_label(key)
            node = self._add(parent_item, label, "page", pages[key]["svg"],
                             self._ic["top"] if main else self._ic["block"])
            if pages[key]["sub"]:                      # weitere Blätter desselben Blocks
                self._add(node, pages[key]["first"] or "Blatt 1", "page", pages[key]["svg"],
                          self._ic["block"])
                for sub_name, sub_svg in pages[key]["sub"]:
                    self._add(node, sub_name, "page", sub_svg, self._ic["block"])
            for rd, short in by_sheet.get(key, []):
                self._add(node, short, "component", rd, self._ic["comp"])
            # Wiederholte Blätter (Altium-Kanäle): EIN Vorlagen-Knoten „AIn_Isolator (4×)“,
            # die Kanäle darunter; einmal vorkommende Blätter direkt.
            kids = [ch for ch in sorted(children.get(key, []), key=refdes_key) if ch not in seen]
            by_tpl = {}
            for ch in kids:
                by_tpl.setdefault(pages[ch].get("tpl") or ch, []).append(ch)
            for ch in kids:
                group = by_tpl.get(pages[ch].get("tpl") or ch) or []
                if ch in seen or not group:
                    continue
                if len(group) == 1:
                    add_sheet(node, ch, seen)
                    continue
                tpl_node = self._add(node, f"{pages[ch]['tpl']}  ({len(group)}×)", "page",
                                     pages[group[0]]["svg"], self._ic["block"])
                for g in group:
                    add_sheet(tpl_node, g, seen)
                by_tpl[pages[ch].get("tpl") or ch] = []
            return node

        # 1) Hauptblatt + Unterblätter + konfigurierte Bauteile darunter; danach
        #    Blätter ohne Elternblock (Doku-Seiten, verwaiste Blätter) oben.
        seen = set()
        for i, r in enumerate(roots):
            add_sheet(None, r, seen, main=(i == 0)).setExpanded(True)
        for k in sorted(pages):                       # von keiner Wurzel erreicht (Zyklus)
            if k not in seen:
                add_sheet(None, k, seen).setExpanded(True)
        if not pages:                                 # kein L1 -> wenigstens die SVGs anbieten
            for n in sorted(n for n in names if n not in views
                            and not n.endswith(VIEW_SUFFIXES)):
                self._add(None, os.path.splitext(n)[0], "page", n, self._ic["top"])

        # 2) Dokumente: verknüpfte Unterlagen, je PDF-Seite ein Knoten
        self._add_documents(manifest)

        # 3) Bestückungsplan (beide Seiten, gewendet wird in der Ansicht)
        if has_layout:
            self._add(None, "Bestückungsplan", "assembly", None, self._ic["asm"])

        # 4) Prüfabdeckung (coverage.json des Runners): offene Bauteile nach Art
        self._add_coverage(ioutil.read_json(
            os.path.join(proj_dir, REPORTS, f"{prefix}coverage.json"), {}) or {})

        # 5) Blockdiagramm (generiert) — direkt über der Projekt-Konfiguration
        if svg("blockdiagram"):
            self._add(None, "Blockdiagramm", "page", svg("blockdiagram"), self._ic["bd"])

        # 6) Projekt-Konfiguration (ganz unten)
        cfg = self._add(None, "Projekt-Konfiguration", "project", None, self._ic["props"])
        self._add(cfg, "Spannungs-Rails", "rails", None, self._ic["props"],
                  tip="Versorgungen je Bezugspotential: erkannte und erklärte Spannung")
        cfg.setExpanded(True)

    def _add_documents(self, manifest):
        """Hauptpunkt „Dokumente“ (immer da: Rechtsklick verknüpft ein Dokument), darunter
        je verknüpftem Dokument ein Knoten und je PDF-Seite einer. Nicht geladene
        Dokumente stehen grau da (Rechtsklick: herunterladen)."""
        entries = projectdocs.resolve(manifest, page_count=projectdocs.page_count)
        root = self._add(None, f"Dokumente ({len(entries)})" if entries else "Dokumente",
                         "docs", None, self._ic["pdf"],
                         tip="Unterlagen zum Projekt (Original-Schaltplan, Bestückungsplan …) "
                             "aus dem Literatur-Katalog, verknüpft in der Projektdatei "
                             "(documents:). Rechtsklick: Dokument verknüpfen.")
        for e in entries:
            if not e["known"]:
                it = self._add(root, f"{e['key']}  (nicht im Katalog)", "pdfdoc", e["key"],
                               self._ic["pdf"], tip="Schlüssel fehlt in knowledge/documents.yaml.")
                it.setForeground(0, QColor("#999999"))
                continue
            if not e["path"]:
                it = self._add(root, f"{e['label']}  (nicht geladen)", "pdfdoc", e["key"],
                               self._ic["pdf"], tip="Noch nicht in der Bibliothek — "
                                                    "Rechtsklick: Herunterladen.")
                it.setForeground(0, QColor("#999999"))
                continue
            it = self._add(root, e["label"], "pdfdoc", e["key"], self._ic["pdf"],
                           tip=e["path"])
            for page in range(e["pages"]):
                self._add(it, f"Seite {page + 1}", "pdfpage", (e["key"], page),
                          self._ic["pdfpg"])
        root.setExpanded(True)

    def select_document_page(self, key, page):
        """Seitenknoten markieren (der Betrachter hat die Seite gewechselt)."""
        for i in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(i)
            if (root.data(0, _ROLE) or (None,))[0] != "docs":
                continue
            for d in range(root.childCount()):
                doc = root.child(d)
                for p in range(doc.childCount()):
                    if (doc.child(p).data(0, _ROLE) or (None, None))[1] == (key, page):
                        doc.setExpanded(True)
                        self.tree.setCurrentItem(doc.child(p))
                        return

    def _add_coverage(self, cov):
        """„Prüfabdeckung 91/297 (31 %)“ mit den noch nicht betrachteten Bauteilen je
        Art (größte Gruppe zuerst). Klick auf ein Bauteil springt hin."""
        t = cov.get("totals") or {}
        if not t.get("counted"):
            return
        pct = round(100.0 * t["covered"] / t["counted"])
        node = self._add(None, f"Prüfabdeckung  {t['covered']}/{t['counted']} ({pct} %)",
                         None, None, self._ic["cov"],
                         tip="Abgedeckt = Bauteil mit Factsheet oder von einem Checker als "
                             "richtig bestätigt. Darunter die Bauteile, die noch kein Checker "
                             "betrachtet hat. DNP und Netzbrücken zählen nicht.")
        self._add(node, "Nachweis öffnen", "nachweis", None, self._ic["doc"],
                  tip="Entwicklungs-Doku: je Instanz (in Block-Reihenfolge des Top-Schematics) "
                      "der erklärte Design-Intent und alles, was ein Checker als richtig "
                      "bestätigt hat (reports/<Projekt>_nachweis.md).")
        by_kind = {}
        parts = cov.get("parts") or {}
        for rd in cov.get("uncovered") or []:
            by_kind.setdefault((parts.get(rd) or {}).get("kind", "?"), []).append(rd)
        if not by_kind:
            return
        open_ = self._add(node, f"Nicht betrachtet ({len(cov['uncovered'])})")
        for kind, refs in sorted(by_kind.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            self._add_members(self._add(open_, f"{kind} ({len(refs)})"), refs)

    def main_page(self):
        """SVG-Name des Hauptblatts (oberster 'page'-Knoten des Baums) oder None.
        Der Viewer nimmt das als Startblatt — unabhängig vom Dateinamen."""
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            kind, payload = it.data(0, _ROLE) or (None, None)
            if kind == "page" and payload:
                return payload
        return None


# ------------------------------------------------------------ Dock „Rechnungen"
class CalcNavigatorDock(_TreeDock):
    """Rechnungen des Projekts (aus `reports/<Projekt>_calcs.json`, vom Runner), gegliedert
    nach Kapitel (= Rechendokument-Abschnitt der Vorlage), mit Ampel je Rechnung; darunter
    die freien Rechner (alle Vorlagen ohne Bindung). Klick öffnet das Dock „Rechnung“."""

    def __init__(self, parent=None):
        super().__init__("Rechnungen", "CalcNavigatorDock", parent)
        self._free_root = None
        self.tree.itemExpanded.connect(self._on_expand)

    def load(self, calcs_path=None):
        self.tree.clear()
        calcs = (ioutil.read_json(calcs_path, {}) or {}).get("calcs", []) if calcs_path else []
        proj = self._add(None, f"Im Projekt ({len(calcs)})", icon=self._ic["doc"],
                         tip="Rechnungen, die die Prüfschritte an Bauteile gebunden haben.")
        chapters = {}
        for c in calcs:
            chapters.setdefault(c.get("chapter") or "—", []).append(c)
        for chap in sorted(chapters):
            node = self._add(proj, chap)
            for c in sorted(chapters[chap], key=lambda c: (c.get("title") or "", c["id"])):
                main = c["id"].partition("@")[2]
                v = c.get("verdict")
                icon = (_status_icon("ok") if v == "OK" else
                        _icon_dot(severity.color(v)) if v else _icon_dot("#7f7f7f"))
                tip = f"{c['id']} · Urteil: {v or 'nicht prüfbar'}"
                self._add(node, f"{c.get('title')} · {main}" if main else c.get("title"),
                          "calc", c, icon, tip)
            node.setExpanded(True)
        proj.setExpanded(True)
        if not calcs:
            self._add(proj, "keine — Projekt prüfen (Ampel) erzeugt sie")
        # Freie Rechner: Vorlagenliste erst beim Aufklappen laden (SymPy-Import kostet)
        self._free_root = self._add(None, "Freie Rechner", icon=self._ic["props"],
                                    tip="Alle Rechenvorlagen ohne Bindung an den Schaltplan.")
        self._free_root.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)

    def _on_expand(self, item):
        if item is not self._free_root or item.childCount():
            return
        import calcsheet
        by_chap = {}
        for t in calcsheet.templates().values():
            by_chap.setdefault(t.chapter, []).append(t)
        for chap in sorted(by_chap):
            node = self._add(item, chap)
            for t in sorted(by_chap[chap], key=lambda t: (t.rank, t.mode or t.title)):
                self._add(node, t.mode or t.title, "calc", t.id,
                          tip=f"{t.title} · Vorlage {t.id}" if t.mode else f"Vorlage {t.id}")
            node.setExpanded(True)

