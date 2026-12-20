"""
viewer.py - Das Hauptfenster der App (PySide6) und der Programmstart.

Aufbau des Fensters (je Thema ein Modul, das Hauptfenster setzt sie zusammen):

  schematic_view.py   Zeichenfläche: Blatt-SVG + Klick-Ebene (Bauteile, Fähnchen)
  assembly_view.py    Zeichenfläche des Bestückungsplans (Auswahl, Drehen, Wenden)
  assembly_board.py   die Zeichnung darin, aus Zwischenbildern gemalt (flüssig)
  assembly_panel.py   Bestückungsplan mit Werkzeugleiste (Suche, Hervorhebung)
  assembly_window.py  eigenes Fenster des Bestückungsplans (zweiter Bildschirm)
  window_assembly.py  Mixin: Bestückungsplan, Cross-Select, eigenes Fenster
  pdf_panel.py        Betrachter der Projekt-Dokumente (eine PDF-Seite, Markierung)
  window_documents.py Mixin: Dokumente (Navigator „Dokumente“, Im Original zeigen, Mitlaufen)
  sheet_index.py      Blattliste + wo was liegt (RefDes/Pin/Fähnchen -> Blatt), Befund-Sprung
  net_info.py         was das Modell über ein Netz weiß (Tooltip, Eigenschaften)
  window_project.py   Mixin: Datenstand/Ampel, Prüflauf, Projektverwaltung, Berichte
  window_config.py    Mixin: Design-Intent (Modi, analoge Parameter, Projekt-/Ex-Konfiguration)
  window_ex.py        Mixin: Ex-Barrieren/-Domänen, Ex-Interfaces, Ex-BOM
  viewer.py           hier: Docks + Menüs, Blattwechsel, Auswahl, Sprünge, Start

Das gezeigte Blatt ist `self.sheet` (Dateiname des Renderings); gewechselt wird nur
über `_goto` — der Navigator links ist die einzige Blattauswahl.

Aufruf (bevorzugt über den Launcher CircuitXaminer.cmd):
    .venv\\Scripts\\python app\\viewer.py                 # zuletzt geöffnetes Projekt
    .venv\\Scripts\\python app\\viewer.py "C:\\…\\10_ECAD\\xaminer"   # bestimmtes Projekt
Der Viewer hält die Renderings selbst aktuell (check_project bei Bedarf).
"""
import sys
import glob
import os

# Suchpfade (app/, capabilities/…) und Wurzeln an EINER Stelle — muss der erste
# App-Import sein. Wird viewer.py als Skript gestartet, liegt app/ schon auf dem Pfad.
from paths import REPO  # noqa: E402

from PySide6.QtWidgets import (QApplication, QDockWidget, QMainWindow, QLabel, QMenu,
                               QToolBar, QWidget)
from PySide6.QtGui import QCursor, QIcon
from PySide6.QtCore import Qt, QEvent, QSize, QTimer

import bibliography
import bom_dialog
import partmap
import part_props                               # Haupt-Bauteil einer Rechnung
from parts_dock import AgentDock
from inspector_dock import PropertiesDock
from findings_dock import FindingsDock
from navigator_dock import NavigatorDock, CalcNavigatorDock
import plugins                                   # Erweiterungen: eigene Navigator-Docks
import calc_dock as calc_dock_mod
from calc_dock import CalcDock
from loading import LoadingScreen
import project_file
import project_yaml
import project_open
import settings
import supplier_dialog
import appinfo
import theme
import ioutil
import options
import ex_bom
import part_tint
import schematic_theme
import view_icons
from overlays import EXBD_SUFFIX
from schematic_view import SchematicView
from sheet_index import SheetIndex
from net_info import NetInfo
from window_project import ProjectMixin
from window_config import ConfigMixin
from window_ex import ExMixin
from window_assembly import AssemblyMixin
from window_documents import DocumentsMixin
from project_file import REPORTS   # Ordner im xaminer/

# Interner Schalter (Define): Version der gespeicherten Fenster-Aufteilung (Docks,
# Tabs, Fenstergröße in settings.json). Hochzählen, wenn ein Dock dazukommt/wegfällt
# oder die Standard-Anordnung sich ändert — ein Layout mit anderer Version wird beim
# Start verworfen, dann gilt die Anordnung aus dem Code.
VIEW_BAR_ICON = 20                                # Icon-Größe der Ansicht-Leiste [px]
FADE_STEP_MS = 40                                 # Takt der Icon-Überblendung (Ansicht-Leiste)
LAYOUT_VERSION = 6                                 # 6: Eigenschaften + Konfiguration = ein Dock

# Interner Schalter (Define): Im Fähnchen-Sprungmenü die angehängten Bauteile
# („B6:Page1 (an C64, D1)“) nur zeigen, wenn das Label auf DIESEM Blatt mehrfach
# vorkommt — sonst reicht der Blattname. False = immer zeigen.
FLAG_DETAILS_ONLY_IF_AMBIGUOUS = True
LAST_SHEET_KEY = "last_sheet"                 # settings.json: zuletzt gezeigtes Blatt je Projekt


class MainWindow(ProjectMixin, ConfigMixin, ExMixin, AssemblyMixin, DocumentsMixin,
                 QMainWindow):
    def __init__(self, proj_dir, summary=None):
        super().__init__()
        self.proj_dir = proj_dir
        bibliography.use_project(proj_dir)               # Team-Verzeichnis (Datenblätter) des Projekts
        self.summary = summary or {}
        disp = (self.summary.get("project")
                or os.path.basename(os.path.dirname(os.path.normpath(proj_dir)))
                or os.path.basename(proj_dir))
        edition = f" ({appinfo.EDITION})" if appinfo.EDITION else ""   # private Variante
        self.setWindowTitle(f"{appinfo.APP_NAME} · {appinfo.BUILD_LABEL} - {disp}{edition}")
        ic = appinfo.icon_path()
        if ic:
            self.setWindowIcon(QIcon(ic))
        self.resize(1100, 780)

        # Was das Projekt auf der Platte hat: Blätter samt Fundstellen-Index und das
        # Netzwissen (Modell + Ex-Domänen). Beide laden lazy und werden nach einem Lauf
        # in _reload_outputs erneuert.
        self.index = SheetIndex(proj_dir)
        self.nets = NetInfo(proj_dir)
        self.sheet = None                  # gezeigtes Blatt (Dateiname des Renderings)
        self._exbd_view = False            # zeigt das Ex-Blockdiagramm? (Tooltip-Reihenfolge)

        self.view = SchematicView()
        self.view.set_dark(schematic_theme.active(theme.load_pref()))
        self.view.component_selected.connect(self._on_selected)
        self.view.component_activated.connect(self._on_activated)     # Doppelklick
        self.view.component_context_menu.connect(self._on_context_menu)  # Rechtsklick
        self.view.block_activated.connect(self._on_block_activated)   # Doppelklick (s. REQUIRE_SHIFT_TO_OPEN_BLOCK)
        self.view.flag_selected.connect(self._on_flag_selected)       # Fähnchen einfach geklickt
        self.view.flag_activated.connect(self._on_flag_activated)     # Fähnchen doppelt geklickt
        self._init_central()                                          # + Bestückungsplan
        self._init_documents()                                        # + Dokumente (PDF)

        # Ex-BOM (xaminer/ex_bom.csv) = Design-Intent, führend für die Ex-Rolle. Die
        # Overlays zeichnen live daraus; Sichtbarkeit je Ebene wird gemerkt.
        self._ex_bom = ex_bom.load(proj_dir)
        self._exbom_kept = set()      # RefDes, die trotz Fehlens bleiben sollen (Sitzung)
        self._exbom_seed_declined = False  # Anlegen aus den Kreisen abgelehnt (Sitzung)
        self.view.ex_role = self._ex_role_of
        self.view.net_info = self._net_info_text
        # Die Ebenen selbst bringen die Plugins mit (Ex-Kennzeichnung, Ex-Interfaces).
        ov_vis = settings.get("overlays", {})
        for ov in plugins.overlays(self):
            self.view.overlays.register(ov, ov_vis.get(ov.key))

        self._manifest_cache = None                      # Projektdatei (lazy)
        partmap.use_conventions(self._manifest().get("conventions"))   # Generik-Erkennung
        partmap.use_part_mpns(self._manifest().get("part_mpns"))       # MPN je Bauteilname
        self._calc_jump = True                           # Rechnung öffnen: zum Haupt-Bauteil springen

        # Navigator (links, schmal): Bäume in Docks, als Tabs gestapelt — „Schaltplan"
        # (Design), die Docks der Plugins (app/plugins.py, `navigator`) und „Rechnungen".
        # Alle haben dieselben Signale.
        self.nav_dock = NavigatorDock(self)
        self.plugin_navs = [(p, p.navigator(self)) for p in plugins.load() if p.navigator]
        self.calc_nav_dock = CalcNavigatorDock(self)
        chain = [self.nav_dock, *(nav for _p, nav in self.plugin_navs), self.calc_nav_dock]
        # Ansicht-Leiste (Inhalt in _build_menus): als erstes Dock links = ganz oben,
        # ohne Titel und nicht lösbar, so breit wie der Navigator.
        self.view_bar_dock = QDockWidget(self)
        self.view_bar_dock.setObjectName("view_bar_dock")
        self.view_bar_dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        self.view_bar_dock.setTitleBarWidget(QWidget(self.view_bar_dock))
        self.view_bar = QToolBar(self.view_bar_dock)
        self.view_bar_dock.setWidget(self.view_bar)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.view_bar_dock)
        for dock in chain:
            self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        for a, b in zip(chain, chain[1:]):
            self.tabifyDockWidget(a, b)
        self.nav_dock.raise_()                           # Standard: Schaltplan-Tab vorn
        for nav in self._navigators():
            nav.page_requested.connect(self._on_nav_page)
            nav.assembly_requested.connect(self._on_nav_assembly)
            nav.assembly_menu_requested.connect(self._on_nav_assembly_menu)
            nav.document_page_requested.connect(self._open_document)
            nav.documents_menu_requested.connect(self._on_documents_menu)
            nav.component_requested.connect(self._on_nav_component)
            nav.project_props_requested.connect(self._show_project_props)
            nav.spec_requested.connect(self._show_exc_config)
            nav.interface_requested.connect(self._on_interface)
            nav.interfaces_root_requested.connect(self._on_interfaces_root)
            nav.findings_requested.connect(self._show_checker_findings)
            nav.exbom_seed_requested.connect(lambda: self._create_ex_bom(ask=True))
            nav.update_requested.connect(self._update_stale)
            nav.nachweis_requested.connect(self._open_nachweis)
            nav.calc_requested.connect(self._open_calc)

        # Rechter Rand, zwei Panels als Tabs gestapelt:
        #   „Eigenschaften“  = alles zum Angeklickten, Lesen und Einstellen in einer
        #                      Liste (inspector_dock, Inhalt aus window_config)
        #   „Rechnung“       = eine Rechnung live (capabilities/calc)
        # Eigenschaften startet vorn; eine geöffnete Rechnung holt ihren Tab nach vorn.
        # Ohne geöffnete Rechnung ist „Rechnung“ ausgeblendet (keine leere Seite). Mit
        # calc_dock.FOLLOW_SELECTION ist rechts immer nur EINES der beiden zu sehen — welches,
        # entscheidet _sync_right aus Navigator und Auswahl (dann ohne Tab-Leiste).
        self.props_dock = PropertiesDock(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.props_dock)
        self.calc_dock = CalcDock(self)
        self.addDockWidget(Qt.RightDockWidgetArea, self.calc_dock)
        self.tabifyDockWidget(self.props_dock, self.calc_dock)
        self.calc_dock.refs_selected.connect(self._show_calc_refs)
        self.calc_dock.refs_hovered.connect(self.view.hover_refs)
        self.calc_dock.ref_jump.connect(self._jump_to_component)
        self.calc_dock.soll_save_requested.connect(self._save_calc_soll)
        self.calc_dock.soll_delete_requested.connect(self._delete_calc_soll)
        self.props_dock.edited.connect(self._on_panel_edited)       # window_config
        self.props_dock.action.connect(self._on_panel_action)
        self.props_dock.show()                           # Eigenschaften standardmäßig sichtbar
        self.props_dock.raise_()
        self.calc_dock.hide()                            # erst mit einer Rechnung
        self.calc_nav_dock.visibilityChanged.connect(lambda _v: self._sync_right())

        # Unterer Bereich: ENTWEDER Findings ODER die breite BauteilAgent-Tabelle -
        # nie beides. Beide Docks liegen im selben unteren Bereich (tabifiziert),
        # umgeschaltet wird über Ansicht bzw. die Leiste über dem Navigator.
        self.findings_dock = FindingsDock(self)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.findings_dock)
        self.findings_dock.finding_activated.connect(self._locate_finding)
        self.findings_dock.rerun_requested.connect(self._update_stale)
        self.findings_dock.calc_requested.connect(self._open_calc_id)
        self.findings_dock.load_path(self._findings_path())

        self.agent_dock = AgentDock(self)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.agent_dock)
        self.tabifyDockWidget(self.findings_dock, self.agent_dock)
        self.agent_dock.hide()                           # Standard: Findings sichtbar
        # Statuszeile rechts: bei sichtbarem BauteilAgent die DB-Statistik statt der Bilanz
        self.agent_dock.visibilityChanged.connect(lambda _v: self._refresh_summary_label())

        # Datei-Menü = Projektverwaltung (öffnen / zuletzt geöffnet / schließen).
        file_menu = self.menuBar().addMenu("&Datei")
        act_new = file_menu.addAction("Neues Projekt …")
        act_new.triggered.connect(self._new_project)
        act_open = file_menu.addAction("Projekt öffnen …")
        act_open.triggered.connect(self._open_project)
        self._recent_menu = file_menu.addMenu("Zuletzt geöffnet")
        self._rebuild_recent_menu()
        file_menu.addSeparator()
        act_paths = file_menu.addAction("Projekt-Pfade ändern …")
        act_paths.triggered.connect(self._edit_paths)
        file_menu.addSeparator()
        act_bom = file_menu.addAction("Stückliste exportieren …")
        act_bom.triggered.connect(lambda: bom_dialog.open_dialog(self))
        act_bom_again = file_menu.addAction("Stückliste erneut erzeugen")
        act_bom_again.triggered.connect(lambda: bom_dialog.regenerate(self))
        file_menu.addSeparator()
        act_assoc = file_menu.addAction(
            f"{project_file.EXT}-Dateien mit {appinfo.APP_NAME} öffnen …")
        act_assoc.triggered.connect(self._file_association)
        file_menu.addSeparator()
        act_close = file_menu.addAction("Projekt schließen")
        act_close.triggered.connect(self._close_to_start)

        # Ansicht-Menü = Fundament für schaltbare Overlays (Ex-Kreise/Findings,
        # später) + Panel-Umschalter.
        view_menu = self.menuBar().addMenu("&Ansicht")
        # Navigatoren in eigenem Untermenü: die Dock-Titel („Schaltplan“, „Rechnungen“)
        # allein lassen nicht erkennen, dass es die linken Navigatoren sind.
        nav_menu = view_menu.addMenu("Navigator")
        for nav in self._navigators():
            nav_menu.addAction(nav.toggleViewAction())
            # Ohne sichtbaren Navigator bliebe die Ansicht-Leiste allein links stehen
            # und füllte die ganze Höhe als grauer Streifen — dann mit ausblenden.
            nav.toggleViewAction().toggled.connect(self._sync_view_bar)
        view_menu.addAction(self.props_dock.toggleViewAction())
        if not calc_dock_mod.FOLLOW_SELECTION:           # gekoppelt: _sync_right entscheidet
            view_menu.addAction(self.calc_dock.toggleViewAction())
        self.act_plan_window = view_menu.addAction("Bestückungsplan im eigenen Fenster")
        self.act_plan_window.setCheckable(True)
        self.act_plan_window.setEnabled(False)           # erst mit Layout (_sync_plan_option)
        self.act_plan_window.triggered.connect(self._set_plan_floating)
        # Aufteilung (Docks, Tabs, Größen) auf den Standard aus dem Code zurück.
        act_reset_layout = view_menu.addAction("Layout zurücksetzen")
        act_reset_layout.triggered.connect(self._reset_layout)

        # Overlays: live über die Zeichnung gelegte Ebenen (Ex-Kennzeichnung, Interfaces).
        ov_list = self.view.overlays.overlays()
        if ov_list:
            view_menu.addSeparator()
            ov_menu = view_menu.addMenu("Overlays")
        for ov in ov_list:
            act = ov_menu.addAction(ov.label)
            act.setCheckable(True)
            act.setChecked(self.view.overlays.is_visible(ov.key))
            act.toggled.connect(lambda on, k=ov.key: self._set_overlay_visible(k, on))

        # Bauteile einfärben (part_tint): Prüfabdeckung grün, offene Befunde rot/orange.
        # Zwei unabhängige Schalter — Abdeckung und Befund-Stufe sind getrennte Merkmale;
        # dazu die Darstellung: Glow (Symbol bleibt schwarz/lila) oder Symbol in Farbe.
        tint_menu = view_menu.addMenu("Bauteile einfärben")
        saved = settings.get("part_tint", {})
        self._tint = {"coverage": bool(saved.get("coverage", False)),
                      "findings": bool(saved.get("findings", False)),
                      "glow": bool(saved.get("glow", True))}
        self.act_tint = {}
        for key, text in (("coverage", "Prüfabdeckung (grün)"),
                          ("findings", "Offene Befunde (rot/orange)"),
                          ("glow", "Glow verwenden")):
            if key == "glow":
                tint_menu.addSeparator()
            act = tint_menu.addAction(text)
            act.setCheckable(True)
            act.setChecked(self._tint[key])
            act.toggled.connect(lambda on, k=key: self._set_tint(k, on))
            self.act_tint[key] = act

        # Helles/dunkles Design (Schaltplan bleibt bewusst schwarz auf weiß).
        view_menu.addSeparator()
        self.act_dark = view_menu.addAction("Dunkles Design")
        self.act_dark.setCheckable(True)
        self.act_dark.setChecked(theme.load_pref())
        self.act_dark.toggled.connect(self._on_toggle_dark)

        # Unterer Bereich: EIN Umschalter Findings ↔ BauteilAgent (aus = Findings).
        self.act_lower_agent = view_menu.addAction("Unten BauteilAgent statt Findings")
        self.act_lower_agent.setCheckable(True)
        self.act_lower_agent.triggered.connect(
            lambda on: self._set_lower("agent" if on else "findings"))

        # Neu Rendern: alle Blatt-SVGs und ExBD-Sichten aus der Quelle neu erzeugen
        # (Runner mit force=True, Import-Cache umgangen).
        view_menu.addSeparator()
        act_rerender = view_menu.addAction("Neu Rendern")
        act_rerender.triggered.connect(self._rerender_all)

        # Ansicht-Leiste: fest über den Navigatoren (eigenes Dock ohne Titel, nicht
        # lösbar), dieselben Aktionen wie im Menü. Umschalter zeigen das, was als
        # Nächstes kommt; die Einfärbung zeigt ihren Zustand mit kurzem Überblenden.
        for act, icon, tip in (
                (self.act_lower_agent, view_icons.lower_area(),
                 "Unterer Bereich: Findings ↔ BauteilAgent"),
                (self.props_dock.toggleViewAction(), view_icons.properties(),
                 "Eigenschaften ein/aus"),
                (self.calc_dock.toggleViewAction(), view_icons.calculation(),
                 "Rechnung ein/aus"),
                (self.act_dark, view_icons.dark_design(), "Dunkles Design ein/aus"),
                (act_rerender, view_icons.rerender(), "Neu Rendern")):
            act.setIcon(icon)
            act.setToolTip(tip)
        for key, frames, tip in (
                ("coverage", view_icons.coverage_frames(), "Prüfabdeckung einfärben (grün)"),
                ("findings", view_icons.findings_frames(),
                 "Offene Befunde einfärben (rot/orange)")):
            act = self.act_tint[key]
            act.setToolTip(tip)
            act.setIcon(frames[-1 if act.isChecked() else 0])
            act.toggled.connect(lambda on, a=act, f=frames: self._fade_icon(a, f, on))
        bar = self.view_bar
        bar.setIconSize(QSize(VIEW_BAR_ICON, VIEW_BAR_ICON))
        bar.setToolButtonStyle(Qt.ToolButtonIconOnly)
        bar.setMovable(False)
        bar.setFloatable(False)
        # Eckig und mit festem Rahmen in jedem Zustand: Umschalten und Design-Wechsel
        # ändern weder Größe noch Lage der Knöpfe.
        bar.setStyleSheet(
            "QToolBar { border: none; spacing: 0px; padding: 0px; }"
            "QToolButton { border: 1px solid transparent; border-radius: 0px;"
            " padding: 0px; margin: 0px; }"
            "QToolButton:hover { border: 1px solid palette(mid); }"
            "QToolButton:checked { background: rgba(47, 111, 176, 70);"
            " border: 1px solid #2f6fb0; }")
        for i, group in enumerate((
                (self.act_lower_agent,),
                (self.props_dock.toggleViewAction(),
                 *(() if calc_dock_mod.FOLLOW_SELECTION else (self.calc_dock.toggleViewAction(),))),
                (self.act_tint["coverage"], self.act_tint["findings"]),
                (self.act_dark, act_rerender))):
            if i:
                bar.addSeparator()
            bar.addActions(list(group))
        side = VIEW_BAR_ICON + 6
        for act in bar.actions():
            if not act.isSeparator():
                bar.widgetForAction(act).setFixedSize(side, side)
        # Umschalter ohne „gedrückt“-Hinterlegung: das Icon selbst zeigt den Zustand.
        for act in (self.act_lower_agent, self.act_dark,
                    self.act_tint["coverage"], self.act_tint["findings"]):
            bar.widgetForAction(act).setStyleSheet(
                "QToolButton:checked { background: transparent;"
                " border: 1px solid transparent; }"
                "QToolButton:checked:hover { border: 1px solid palette(mid); }")
        bar.setFixedHeight(side)
        self.view_bar_dock.setFixedHeight(side + 4)
        # Der linke Bereich ist nie schmaler als die Leiste.
        width = bar.sizeHint().width() + 4
        for dock in (self.view_bar_dock, *self._navigators()):
            dock.setMinimumWidth(width)

        # Das Filter-Panel des BauteilAgent schaltet der Agent jetzt selbst über
        # einen Toolbar-Button (kein Ansicht-Menüeintrag mehr).

        # Bauteile-Menü = Pflege der Bauteil-DB; Plugins hängen sich über `parts_menu` ein.
        parts_menu = self.parts_menu = self.menuBar().addMenu("&Bauteile")
        act_sup = parts_menu.addAction("Lieferanten-Zugänge …")
        act_sup.triggered.connect(lambda: supplier_dialog.open_dialog(self))

        # Plugins: eigene Menüs, Seitenleiste und Ebenen im Bestückungsplan (app/plugins.py)
        for p in plugins.load():
            if p.window_setup:
                p.window_setup(self)

        # Intern-Menü = Entwickler-/Debug-Werkzeuge (neben Ansicht).
        intern_menu = self.menuBar().addMenu("&Intern")
        act_sym = intern_menu.addAction("Symbolbibliothek")
        act_sym.triggered.connect(self._open_symbol_library)
        act_schema = intern_menu.addAction("Schema-/Typbaum (Bauteiltypen)")
        act_schema.triggered.connect(self._open_schema_overview)
        act_lit = intern_menu.addAction("Literaturverzeichnis …")
        act_lit.triggered.connect(self._open_literature)
        self.act_report = intern_menu.addAction("Import-Report öffnen")
        self.act_report.triggered.connect(self._open_report)
        self.act_report.setEnabled(bool(self._report_path()))
        intern_menu.addSeparator()
        intern_menu.addAction("Einstellungen …").triggered.connect(self._open_options)

        # Hilfe-Menü = About (Autor/Version/Lizenz/Compliance) + Compliance-Kapitel.
        help_menu = self.menuBar().addMenu("&Hilfe")
        act_compliance = help_menu.addAction("Compliance && Leitprinzipien")
        act_compliance.triggered.connect(self._open_compliance)
        help_menu.addSeparator()
        act_about = help_menu.addAction(f"Über {appinfo.APP_NAME}")
        act_about.triggered.connect(self._show_about)

        # Startbilanz aus der Check-Summary: Rev + Fehler/Warnungen dauerhaft in der
        # Statuszeile (rechts), Report per Intern-Menü verlinkt. Nach einem Re-Run
        # aktualisiert (_refresh_summary_label).
        self._summary_lbl = QLabel("")
        self.statusBar().addPermanentWidget(self._summary_lbl)
        self._refresh_summary_label()

        # Fenster-Aufteilung: erst den Standard aus dem Code festhalten (Vorlage für
        # „Layout zurücksetzen"), dann die beim letzten Schließen gemerkte wiederherstellen.
        self._default_layout = self.saveState(LAYOUT_VERSION)
        self._restore_layout()

        if not self.index.names:
            self.statusBar().showMessage(
                "Keine renderings/*.svg gefunden — zuerst das Projekt prüfen lassen.")
            return
        self._load_navigators()                          # Navigatorbäume aufbauen
        self._refresh_state()                            # Ampel: passt der Stand zum Projekt?
        last = settings.get(LAST_SHEET_KEY, {}).get(os.path.abspath(self.proj_dir))
        self._goto(last if last and self.index.has(last)            # zuletzt gezeigtes Blatt,
                   else self.index.main_page(self.nav_dock.main_page()))   # sonst Startblatt
        QTimer.singleShot(0, self._restore_plan_window)  # nach dem Hauptfenster zeigen

    def event(self, ev):
        """Beim Zurückkehren ins Fenster den Datenstand neu bewerten — die Projektdatei
        kann zwischendurch im Editor geändert worden sein."""
        if ev.type() == QEvent.WindowActivate:
            self._refresh_state()
        return super().event(ev)

    # ---------------------------------------------------------------- Blattwechsel
    def _show_sheet(self, name, zoom=None, bbox=None, mark=None):
        """Blatt `name` laden und es zum gezeigten machen; danach Bbox ODER Punkt
        einpassen und pin-genau rot markieren."""
        self.sheet = name
        path = self.index.svg_path(name)
        # Ex-Sicht? Steuert, welche Netzangaben der Tooltip zeigt (_net_info_text).
        self._exbd_view = name.endswith(EXBD_SUFFIX)
        if not os.path.exists(path):
            return
        self.view.load_svg(path, self.index.l1_path(name), tint=self._tint_colors(),
                           glow=self._tint["glow"])
        self.statusBar().showMessage(os.path.relpath(path, REPO))
        self._apply_view(zoom, bbox, mark)

    def _apply_view(self, zoom=None, bbox=None, mark=None):
        if bbox is not None:                       # Bauteil-Bbox einpassen
            self.view.zoom_to_bbox_grid(bbox)
        elif zoom is not None:                     # sonst an die Zielstelle zoomen
            self.view.zoom_to_grid(zoom)
        if mark is not None:                       # und pin-genau rot markieren
            self.view.mark_grid(mark)

    def _goto(self, name, zoom_pos=None, mark_pos=None, zoom_bbox=None):
        """Zum Blatt `name` wechseln (der EINZIGE Weg), optional an zoom_pos/zoom_bbox
        zoomen und mark_pos pin-genau rot markieren. Ist das Blatt schon gezeigt, wird
        nur gezoomt/markiert (eine alte Markierung verschwindet)."""
        if not self.index.has(name):
            self.statusBar().showMessage(f"Blatt {name} gibt es im Projekt nicht.")
            return
        self.central.setCurrentWidget(self.view)       # vor dem Einpassen sichtbar
        if name != self.sheet:
            self._show_sheet(name, zoom_pos, zoom_bbox, mark_pos)
            self._remember_sheet(name)
            return
        if mark_pos is None:
            self.view.clear_mark()
        self._apply_view(zoom_pos, zoom_bbox, mark_pos)

    def _remember_sheet(self, name):
        """Gezeigtes Blatt je Projekt merken (Start öffnet es wieder)."""
        settings.update(LAST_SHEET_KEY, **{os.path.abspath(self.proj_dir): name})

    def _on_nav_page(self, name):
        """Navigator: Blatt zeigen; eine Auswahl aus dem Bestückungsplan kommt mit."""
        from_assembly = self._assembly_shown()
        self._goto(name)
        if from_assembly:
            self._carry_selection_to_schematic()

    def _jump(self, j, emit=True):
        """Einen Sprung (sheet_index.Jump) ausführen: Blatt, Zoom, Markierung, Auswahl."""
        self._goto(j.sheet, j.zoom, mark_pos=j.mark, zoom_bbox=j.bbox)
        if j.select:
            self.view.select_refdes(j.select, emit=emit)
        if j.msg:
            self.statusBar().showMessage(j.msg)

    def _jump_to_component(self, refdes):
        """Bauteil im Schaltplan zeigen (ganze Bbox) und nur hervorheben — die Panels hat
        der Aufrufer schon bedient."""
        j = self.index.component_jump(refdes)
        if j:
            self._jump(j, emit=False)

    def _is_block(self, comp):
        """True, wenn das angeklickte Symbol ein Funktionsblock ist (RefDes = Blatt-
        Präfix wie 'B2'). Ein Block ist kein Bauteil -> keine parts-DB-Auflösung."""
        return bool(comp) and self.index.block_sheet(comp.get("refdes")) is not None

    def _on_block_activated(self, comp):
        """Doppelklick auf ein Blocksymbol -> zu dessen Schaltplanblatt springen. Ist das
        Bauteil KEIN Block (kein anderes Blatt), normal aktivieren (Eigenschaften/Agent)."""
        ref = comp.get("refdes", "")
        tgt = self.index.block_sheet(ref)
        if not tgt or tgt == self.sheet:
            self._on_activated(comp)                 # kein Block -> Eigenschaften/Agent hervorholen
            return
        self._goto(tgt)
        self.statusBar().showMessage(f"Block {ref} → {self.index.label(tgt)}")

    def _on_flag_selected(self, name):
        if not name:
            return
        others = len({b for b, _ in self.index.flag_index.get(name, []) if b != self.sheet})
        tail = {0: "nur auf diesem Blatt", 1: "1 weiteres Blatt"}.get(
            others, f"{others} weitere Blätter")
        self.statusBar().showMessage(f"Netz {name}  ·  {tail}")
        self.props_dock.show_sheet(self.nets.net_sheet(name, self._exbd_view))

    def _flag_label(self, name, base, pos, cur):
        """Menütext einer Fähnchen-Fundstelle (s. SheetIndex.flag_label)."""
        return self.index.flag_label(name, base, pos, cur, FLAG_DETAILS_ONLY_IF_AMBIGUOUS)

    def _on_flag_activated(self, name, pos):
        """Doppelklick auf ein Fähnchen -> zu einem gleichnamigen Fähnchen springen: auf
        anderen Blättern und, falls es dort mehrfach vorkommt, auch auf diesem. JEDE
        Fundstelle ist ein eigener Eintrag, unterschieden durch die Bauteile, die an ihr
        hängen. Genau eine Fundstelle -> direkt; mehrere -> Auswahlmenü."""
        cur = self.sheet
        targets = self.index.flag_targets(name, cur, pos)   # das angeklickte selbst nicht
        if not targets:
            self.statusBar().showMessage(f"Bus-Label {name}: keine weitere Fundstelle.")
            return
        if len(targets) == 1:
            base, p = targets[0]
            self._goto(base, p, mark_pos=p)
            self.statusBar().showMessage(f"{name} → {self._flag_label(name, base, p, cur)}")
            return
        # Mehrere Fundstellen: Auswahlmenü an der Mausposition, sortiert nach Blatt.
        menu = QMenu(self)
        menu.addAction(f"{name} — Fundstelle wählen:").setEnabled(False)
        menu.addSeparator()
        acts = {}
        order = sorted(targets, key=lambda t: (t[0] != cur, self.index.label(t[0]),
                                               t[1][1], t[1][0]))
        for base, p in order:
            acts[menu.addAction(self._flag_label(name, base, p, cur))] = (base, p)
        chosen = menu.exec(QCursor.pos())
        if chosen in acts:
            base, p = acts[chosen]
            self._goto(base, p, mark_pos=p)          # rote Markierung: WELCHES Fähnchen
            self.statusBar().showMessage(f"{name} → {chosen.text()}")

    def _on_selected(self, comp):
        if comp is None:
            self.statusBar().showMessage(os.path.relpath(self.index.svg_path(self.sheet or ""), REPO))
            return
        bits = [comp.get("refdes", "?")]
        if partmap.display_value(comp):
            bits.append(str(partmap.display_value(comp)))
        if comp.get("part"):
            bits.append(str(comp["part"]))
        if comp.get("ex_relevant"):
            bits.append("[Ex]")
        self.statusBar().showMessage("   ".join(bits))
        # Eigenschaften-Panel live mitführen, wenn es sichtbar ist (kein Aufholen);
        # gekoppelt entscheidet _sync_right, ob rechts die Rechnung des Bauteils steht.
        self._show_part(comp)
        self._sync_right(comp)

    def _fade_icon(self, act, frames, on):
        """Mini-Animation der Einfärbungs-Icons: Schein in wenigen Stufen ein-/ausblenden."""
        seq = frames if on else frames[::-1]
        for k, icon in enumerate(seq[1:], 1):
            QTimer.singleShot(k * FADE_STEP_MS, lambda i=icon: act.setIcon(i))

    # -- Unterer Bereich: Findings <-> BauteilAgent -----------------------
    def _set_lower(self, which):
        """Genau eines der beiden unteren Docks zeigen (das andere verstecken); der
        Umschalter (Menü + Leiste) folgt."""
        agent = which == "agent" and self.agent_dock.available()
        self.act_lower_agent.setChecked(agent)
        if agent:
            self.findings_dock.hide()
            self.agent_dock.show()
            self.agent_dock.raise_()
        else:
            self.agent_dock.hide()
            self.findings_dock.show()
            self.findings_dock.raise_()

    # -- Navigatoren (Schaltplan, Plugins, Rechnungen) ----------------------
    def _navigators(self):
        return (self.nav_dock, *(nav for _p, nav in self.plugin_navs), self.calc_nav_dock)

    def _sync_view_bar(self, *_):
        """Ansicht-Leiste nur zusammen mit mindestens einem offenen Navigator
        (ihre Aktionen stehen auch im Ansicht-Menü)."""
        self.view_bar_dock.setVisible(
            any(nav.toggleViewAction().isChecked() for nav in self._navigators()))

    def _apply_plugin_navs(self):
        """Dock eines Plugins nur, wenn das Plugin für das Projekt gilt. Gilt es wieder
        (z. B. Block in der Projektdatei ergänzt), erscheint das Dock wieder."""
        manifest = self._manifest()
        for p, nav in self.plugin_navs:
            act = nav.toggleViewAction()
            on = p.active(manifest)
            if not on:
                nav.hide()
            elif not act.isVisible():
                nav.show()
            act.setVisible(on)

    def _load_navigators(self):
        """Beide Navigatorbäume frisch von der Platte aufbauen (dazu die Prüfabdeckung,
        aus der auch die Bauteilfärbung kommt)."""
        self._coverage = ioutil.read_json(
            self._summary_output("coverage_path", "*_coverage.json"), {}) or {}
        self.nav_dock.load(self.proj_dir, self.summary, bool(self.index.layout))
        self._apply_plugin_navs()
        for _p, nav in self.plugin_navs:
            nav.load_project(self)
        self.calc_nav_dock.load(self._calcs_path())
        self._sync_plan_option()

    def _set_nav_state(self, state, text, tip=""):
        """Dieselbe Ampel in beiden Navigatoren."""
        for nav in self._navigators():
            nav.set_state(state, text, tip)

    def _show_checker_findings(self, checker):
        """Ex-Navigator: Checker angeklickt -> Findings unten zeigen, darauf gefiltert."""
        self._set_lower("findings")
        self.findings_dock.show_checker(checker)

    def _sync_lower(self):
        """Nach Wiederherstellen/Zurücksetzen: die Regel „Findings ODER BauteilAgent"
        durchsetzen und den Umschalter (Menü + Leiste) nachziehen.
        Hat der Benutzer beide geschlossen, bleiben beide zu."""
        # isHidden statt isVisible: läuft auch vor dem ersten show() des Fensters.
        agent_open = not self.agent_dock.isHidden()
        agent = agent_open and self.agent_dock.available()
        if agent and not self.findings_dock.isHidden():
            self._set_lower("agent")                     # beide offen: Agent gewinnt
        elif agent_open and not agent:
            self._set_lower("findings")                  # Agent ohne DB: Findings statt dessen
        self.act_lower_agent.setChecked(agent)

    # -- Fenster-Aufteilung merken / zurücksetzen --------------------------
    def _restore_layout(self):
        """Gemerkte Aufteilung aus settings.json anwenden (Fenster + Docks + Tabs)."""
        geometry, state = settings.load_layout(LAYOUT_VERSION)
        if geometry:
            self.restoreGeometry(geometry)
        if state and self.restoreState(state, LAYOUT_VERSION):
            self._sync_lower()
        self._hide_empty_calc()

    def _hide_empty_calc(self):
        """Gemerkte Aufteilung kann „Rechnung“ offen haben — ohne Rechnung ausblenden."""
        if not self.calc_dock.has_calc():
            self.calc_dock.hide()
            self.props_dock.show()

    def _reset_layout(self):
        """Ansicht -> Layout zurücksetzen: Docks auf die Anordnung aus dem Code, die
        gemerkte Aufteilung wird verworfen. Fenstergröße/-position bleiben."""
        self.restoreState(self._default_layout, LAYOUT_VERSION)
        self._sync_lower()
        self._hide_empty_calc()
        self._apply_plugin_navs()
        self._dock_assembly()
        settings.clear_layout()
        settings.clear_assembly_window()
        self.statusBar().showMessage("Layout auf Standard zurückgesetzt.")

    def _close_to_start(self):
        """Datei ▸ Projekt schließen: Fenster zu, die App bleibt mit der Startseite offen."""
        if self.close():                                 # False = Schließen abgebrochen
            show_start_page()

    def closeEvent(self, ev):
        """Beim Schließen Fenster + Aufteilung merken (auch beim Projektwechsel)."""
        if not all(p.close_check(self) for p in plugins.load() if p.close_check):
            ev.ignore()                                 # ungespeicherte Änderungen eines Plugins
            return
        manifest = self._manifest()
        for p, nav in self.plugin_navs:                  # nur für dieses Projekt verborgen —
            if not p.active(manifest):                   # das nächste passende Projekt soll es sehen
                nav.show()
        settings.save_layout(LAYOUT_VERSION, self.saveGeometry(),
                             self.saveState(LAYOUT_VERSION))
        self._save_plan_start(final=True)                # Plan + Seitenleiste beim nächsten Start
        self._dock_assembly()                            # Plan-Fenster geht mit zu
        super().closeEvent(ev)

    def _on_toggle_dark(self, on):
        """Helles/dunkles Design app-weit umschalten und die Wahl merken."""
        theme.apply(QApplication.instance(), on)
        theme.save_pref(on)
        self.findings_dock.refresh_colors()          # Ampelfarben hängen am Design
        self.view.set_dark(schematic_theme.active(on))   # Schaltplan folgt (schematic_theme)
        self.view.restyle(self._tint_colors(), self._tint["glow"])
        self.assembly.set_dark(schematic_theme.active(on))
        self._refresh_assembly()
        self.calc_dock.refresh_theme()               # Rechnung folgt dem Design

    # -- Rechnungen (Dock „Rechnung“) --------------------------------------
    def _open_calc(self, calc, jump=True):
        """Rechnung (Dict aus _calcs.json) oder freien Rechner (Vorlagen-ID) öffnen.
        jump=False: nicht zum Haupt-Bauteil springen, nur die Beteiligten hervorheben."""
        self._calc_jump = jump
        saved = None
        if isinstance(calc, dict):                       # gespeichertes Soll der Rechnung
            saved = (self._manifest().get("calculations") or {}).get(calc.get("id"))
        try:
            self.calc_dock.open_calc(calc, saved=saved)
        except Exception as e:                   # Vorlage fehlt/fehlerhaft: melden, nicht abstürzen
            self.statusBar().showMessage(f"Rechnung nicht zu öffnen: {e}")
            return
        if calc_dock_mod.FOLLOW_SELECTION:       # eine Rechnung steht nur vor „Rechnungen“
            self._syncing = True
            try:
                self.calc_nav_dock.show()
                self.calc_nav_dock.raise_()
            finally:
                self._syncing = False
            self.props_dock.hide()

    def _calc_for_ref(self, refdes):
        """Rechnung, an der das Bauteil beteiligt ist (Haupt-Bauteil zuerst), sonst None."""
        hits = part_props.calcs_of(refdes, self._calcs()) if refdes else []
        return hits[0] if hits else None

    def _calc_nav_front(self):
        """Liegt der Navigator „Rechnungen“ vorn (nicht hinter einem anderen Tab)?"""
        d = self.calc_nav_dock
        return d.isVisible() and not d.visibleRegion().isEmpty()

    def _sync_right(self, comp=None):
        """Gekoppelter rechter Rand (calc_dock.FOLLOW_SELECTION): genau EIN Panel. Vor dem
        Navigator „Rechnungen“ zeigt ein Bauteil mit Rechnung die Rechnung, sonst gelten
        die Eigenschaften; vor jedem anderen Navigator nie eine Rechnung. comp: frisch
        angeklicktes Bauteil (None = nur Navigatorwechsel)."""
        if not calc_dock_mod.FOLLOW_SELECTION or getattr(self, "_syncing", False):
            return
        calc = None
        if self._calc_nav_front():
            if comp is None and self.calc_dock.has_calc() and self.calc_dock.isVisible():
                return                                   # Rechnung steht schon
            if comp is None:                             # Navigatorwechsel: gewähltes Bauteil
                comp = next(iter(self.view.selected_comps() or ()), None)
            rd = (comp or {}).get("refdes")
            calc = self._calc_for_ref(rd) if rd else None
        if calc is not None:
            if calc.get("id") != self.calc_dock.current_id() or not self.calc_dock.isVisible():
                self._open_calc(calc, jump=False)
            return
        self.calc_dock.hide()
        if self.props_dock.isHidden():
            self.props_dock.show()
            if comp:
                self._show_part(comp, front=True)

    def _calc_notes(self, calc_id):
        """Was beim Übernehmen und Löschen des Solls stehen bleibt: die Bindung einer
        angelegten Rechnung (refs) und die Begründung (note/rationale, gepflegt im
        Eigenschaften-Panel)."""
        old = (self._manifest().get("calculations") or {}).get(calc_id)
        return {k: old[k] for k in ("refs", "note", "rationale")
                if isinstance(old, dict) and old.get(k)}

    def _create_calc(self, comp):
        """Kontextmenü „Rechnung anlegen …“: Vorlage an Bauteile binden (calc_bind_dialog),
        Bindung als `calculations.<id>.refs` in die Projektdatei; der nächste Lauf rechnet."""
        from calc_bind_dialog import CalcBindDialog
        rd = comp.get("refdes")
        loc = self.index.refdes_index.get(rd)
        l1 = ioutil.read_json(self.index.l1_path(loc[0]), {}) if loc else {}
        taken = {c.get("id") for c in self._calcs()} | set(self._manifest().get("calculations") or {})
        dlg = CalcBindDialog(rd, l1, taken=taken, parent=self)
        if not dlg.exec():
            return
        cid, refs = dlg.result_binding()
        try:
            project_yaml.set_block(project_file.manifest_path(self.proj_dir),
                                   ["calculations", cid], {"refs": refs})
        except Exception as e:
            self.statusBar().showMessage(f"Rechnung nicht angelegt: {type(e).__name__}: {e}")
            return
        self._manifest_cache = None
        self._refresh_state()
        self.statusBar().showMessage(
            f"Rechnung {cid} angelegt — „Aktualisieren“ rechnet sie; Datenblattwerte und Soll "
            f"in der Rechnung eingeben und übernehmen.")

    def _remove_calc(self, cid):
        """Kontextmenü „Angelegte Rechnung entfernen“: Block samt Soll und Begründung."""
        try:
            project_yaml.remove_block(project_file.manifest_path(self.proj_dir),
                                      ["calculations", cid])
        except Exception as e:
            self.statusBar().showMessage(f"Rechnung nicht entfernt: {type(e).__name__}: {e}")
            return
        self._manifest_cache = None
        self._refresh_state()
        self.statusBar().showMessage(f"Angelegte Rechnung {cid} entfernt — wirkt nach "
                                     f"„Aktualisieren“.")

    def _save_calc_soll(self, calc_id, block):
        """Dock „Rechnung“: Soll in die Projektdatei (calculations.<id>, app-verwaltet)."""
        p = project_file.manifest_path(self.proj_dir)
        try:
            project_yaml.set_block(p, ["calculations", calc_id],
                                   {**block, **self._calc_notes(calc_id)})
            self._manifest_cache = None
            self._refresh_state()
            self.statusBar().showMessage(
                f"Soll der Rechnung {calc_id} in der Projektdatei gespeichert — der nächste "
                f"Lauf meldet Abweichungen zum Schaltplan.")
        except Exception as e:
            self.statusBar().showMessage(f"Soll nicht gespeichert: {type(e).__name__}: {e}")

    def _delete_calc_soll(self, calc_id):
        p = project_file.manifest_path(self.proj_dir)
        notes = self._calc_notes(calc_id)
        try:
            if notes:                                    # Begründung bleibt stehen
                project_yaml.set_block(p, ["calculations", calc_id], notes)
            else:
                project_yaml.remove_block(p, ["calculations", calc_id])
            self._manifest_cache = None
            self._refresh_state()
            self.statusBar().showMessage(f"Soll der Rechnung {calc_id} entfernt.")
        except Exception as e:
            self.statusBar().showMessage(f"Soll nicht entfernt: {type(e).__name__}: {e}")

    def _calcs(self):
        """Rechnungen des letzten Laufs (`reports/<Projekt>_calcs.json`)."""
        return (ioutil.read_json(self._calcs_path(), {}) or {}).get("calcs", [])

    def _open_calc_id(self, calc_id):
        """Befund bzw. Link „Rechnung öffnen“: Kennung in den Rechnungen des Laufs suchen."""
        c = next((c for c in self._calcs() if c.get("id") == calc_id), None)
        if c is None:
            self.statusBar().showMessage(f"Rechnung {calc_id} nicht gefunden — Projekt neu prüfen.")
            return
        self._open_calc(c)

    def _show_calc_refs(self, refs):
        """Geöffnete Rechnung: zum Haupt-Bauteil springen, alle beteiligten hervorheben."""
        if not refs:
            return
        j = self.index.component_jump(refs[0]) if self._calc_jump else None
        if j:
            self._goto(j.sheet, j.zoom, zoom_bbox=j.bbox)
        found = self.view.select_refs(refs)
        missing = [r for r in refs if r not in found]
        if missing:
            self.statusBar().showMessage(f"Auf diesem Blatt nicht sichtbar: {', '.join(missing)}")

    def _on_activated(self, comp):
        """Doppelklick -> Eigenschaften-Panel nach vorn + alle Parameter zeigen.
        Ist der BauteilAgent unten sichtbar, wird er zusätzlich vorbefüllt."""
        was_hidden = self.props_dock.isHidden()
        is_block = self._is_block(comp)
        self._show_part(comp, front=True)                # Konfiguration mit hervorholen
        if was_hidden:                                   # beim ersten Aufklappen breit genug
            self.resizeDocks([self.props_dock], [360], Qt.Horizontal)
        if not is_block and self.agent_dock.isVisible() and self.agent_dock.available():
            msg = self.agent_dock.prefill_for(comp)      # Blöcke nicht im Agent suchen
        else:
            msg = f"Eigenschaften: {comp.get('refdes', '?')}"
        self.statusBar().showMessage(msg)
        # Bauteil mit offenem Befund (rot/orange, part_tint): im Befund-Dock seinen
        # Eintrag auswählen (in der gerade eingestellten Gruppierung).
        rd = comp.get("refdes")
        part = ((getattr(self, "_coverage", {}) or {}).get("parts") or {}).get(rd) or {}
        if (not is_block and part.get("worst") in part_tint.LEVEL_COLORS
                and self.findings_dock.select_ref(rd)):
            self.findings_dock.show()
            self.findings_dock.raise_()
        # Ist das Bauteil das HAUPT-Bauteil einer Rechnung: sie im Dock „Rechnung“ öffnen
        # (ohne Sprung, das Bauteil ist ja schon im Blick). Nur beteiligt: kein Tab-
        # Wechsel — die Rechnungen stehen als Links in den Eigenschaften.
        calc = None if is_block else next(
            (c for c in self._calcs() if part_props.is_main(c, rd)), None)
        if calc is not None and not calc_dock_mod.FOLLOW_SELECTION:
            self._open_calc(calc, jump=False)       # gekoppelt: Rechnung nur vor „Rechnungen“

    def _reload_outputs(self):
        """Erzeugnisse frisch von der Platte lesen: Blattliste, Navigator, Findings,
        gezeigtes Blatt. Gemeinsam genutzt von Aktualisieren und „Neu rendern"."""
        cur = self.sheet
        self.index.reload()                              # Blattliste + Fundstellen neu
        self.nets.reload()                               # Modelle sind neu auf der Platte
        self._ex_bom = ex_bom.load(self.proj_dir)        # evtl. außerhalb bearbeitet
        self._load_navigators()
        target = cur if self.index.has(cur) else self.index.main_page(self.nav_dock.main_page())
        self.findings_dock.load_path(self._findings_path())
        self._refresh_summary_label()
        self.act_report.setEnabled(bool(self._report_path()))
        if target:                                       # SVG unbedingt frisch von der Platte
            self._show_sheet(target)
        self._refresh_assembly()

    def _on_nav_component(self, refdes):
        """Navigator-Klick auf ein Bauteil/Testpunkt: Konfig zeigen + im Schaltplan
        hinspringen und markieren."""
        self._show_component_config(refdes)
        self._jump_to_component(refdes)

    # ---------------------------------------------------------------- Netze
    def _net_info_text(self, net):
        """Tooltip zu einem Netz — im Ex-Blockdiagramm mit der Ex-Ebene vorn."""
        return self.nets.tooltip(net, self._exbd_view)

    def _locate_finding(self, f):
        """Findings-Klick -> zur betroffenen Stelle springen (Ziel: SheetIndex.locate)."""
        j = self.index.locate(f)
        if j:
            self._jump(j)
        else:
            self.statusBar().showMessage(self.index.unlocatable(f))

    def _open_project_window(self, xaminer_dir):
        """Fenster für ein (anderes oder neu geladenes) Projekt öffnen; das Schließen
        dieses Fensters entscheidet der Aufrufer."""
        self._save_plan_window()                         # das neue Fenster liest den Stand
        _open_window(xaminer_dir, QApplication.instance())

    def _tint_colors(self):
        """Bauteilfärbung {RefDes: (Linie, Füllung)} ({} = Originalfarben)."""
        tint = getattr(self, "_tint", {})
        if not (tint.get("coverage") or tint.get("findings")):
            return {}
        if self._exbd_view and not part_tint.EXBD_CHECK_TINT:
            # Ex-Blockdiagramm: nur die Ex-Abdeckung, keine Befunde der Checker
            return part_tint.part_colors(getattr(self, "_coverage", {}),
                                         tint.get("coverage"), False,
                                         dark=self.view.is_dark(), scope=part_tint.EXBD_SCOPE)
        return part_tint.part_colors(getattr(self, "_coverage", {}),
                                     tint.get("coverage"), tint.get("findings"),
                                     dark=self.view.is_dark())

    def _set_tint(self, key, on):
        """Ansicht ▸ Bauteile einfärben: umschalten, merken, Blatt neu einfärben."""
        self._tint[key] = bool(on)
        settings.put("part_tint", dict(self._tint))
        self.view.restyle(self._tint_colors(), self._tint["glow"])

    def _set_overlay_visible(self, key, on):
        self.view.overlays.set_visible(key, on)
        settings.update("overlays", **{key: bool(on)})

    def _on_context_menu(self, comp, global_pos):
        """Rechtsklick auf die Klickbox: Ex-Rolle (Ex-BOM) setzen, Datenblatt / DigiKey /
        in BauteilAgent suchen. Die Ex-Rolle gilt für ALLE gewählten Bauteile
        (Strg+Klick), Datenblatt & Co. nur für das angeklickte."""
        menu = QMenu(self)
        selected = self.view.selected_comps() or [comp]
        act_assembly = None
        if self.index.layout:
            act_assembly = menu.addAction("Im Bestückungsplan zeigen")
            act_assembly.setEnabled(bool(self._layout_names(selected)))
        act_original = None
        if self._documents_searchable():
            act_original = menu.addAction("Im Original zeigen")
        if menu.actions():
            menu.addSeparator()
        ex_acts = self._add_ex_menu(menu, comp)
        is_tp = (comp or {}).get("kind") == "testpoint"
        act_calc_new = act_calc_del = None
        manual = {cid for cid, b in (self._manifest().get("calculations") or {}).items()
                  if isinstance(b, dict) and b.get("refs")
                  and cid.partition("@")[2] == (comp or {}).get("refdes")}
        if not is_tp and self.proj_dir:
            menu.addSeparator()
            act_calc_new = menu.addAction("Rechnung anlegen …")
            if manual:
                act_calc_del = menu.addAction(f"Angelegte Rechnung entfernen ({sorted(manual)[0]})")
        act_prod = act_search = None
        doc_acts = {}                                     # Aktion -> URL (Dokumente des Bauteils)
        prod_url = None
        if not is_tp:                                     # Testpunkt: kein Part/Datenblatt
            row, _cat, _gen = partmap.resolve_part(comp)
            prod_url = row.get("product_url") if row else None
            menu.addSeparator()
            docs = partmap.part_documents(comp, row)      # Literatur-Katalog, n:m
            if docs:
                sub = menu.addMenu("Dokumente")
                sub.setToolTipsVisible(True)
                for d in docs:
                    act = sub.addAction(d["label"])
                    act.setEnabled(bool(d["url"]))
                    act.setToolTip(f"zugeordnet über {d['via']}")
                    doc_acts[act] = d["url"]
            else:                                         # nicht katalogisiert: Digikey-Link
                ds_url = row.get("datasheet_url") if row else None
                act = menu.addAction("Datenblatt öffnen (Digikey, nicht katalogisiert)")
                act.setEnabled(bool(ds_url))
                doc_acts[act] = ds_url
            act_prod = menu.addAction("DigiKey-Produktseite öffnen")
            act_prod.setEnabled(bool(prod_url))
            menu.addSeparator()
            act_search = menu.addAction("In BauteilAgent suchen")
        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        if chosen is act_calc_new:
            self._create_calc(comp)
        elif chosen is act_calc_del:
            self._remove_calc(sorted(manual)[0])
        elif chosen is act_assembly:
            self._show_in_assembly(selected)
        elif chosen is act_original:
            self._show_in_original(comp)
        elif chosen in ex_acts:
            self._set_ex_role([c.get("refdes") for c in self._ex_targets(comp)],
                              ex_acts[chosen])
        elif doc_acts.get(chosen):
            self._open_url(doc_acts[chosen])
        elif chosen is act_prod and prod_url:
            self._open_url(prod_url)
        elif chosen is act_search:
            self._on_activated(comp)


def _load_summary(proj):
    """Neueste Check-Summary (reports/<Projekt>_summary.json) lesen -> dict|None.
    Die Meldung „neu konfiguriert“ gilt nur für den Lauf, der sie erzeugt hat — aus
    einer gespeicherten Summary wird sie nicht wiederholt."""
    cands = glob.glob(os.path.join(proj, REPORTS, "*_summary.json"))
    if not cands:
        return None
    s = ioutil.read_json(max(cands, key=os.path.getmtime))
    if isinstance(s, dict):
        s.pop("new_instances", None)
    return s


def _ensure_current(proj, app, reporter=None):
    """Renderings aktuell halten: hat sich ein Input seit dem letzten Lauf geändert
    (mtime) oder fehlen Renderings, regeneriert check_project und meldet dabei den
    Fortschritt. `reporter` = LoadingScreen (Start-Splash) — ist keiner gegeben und
    steht eine Regeneration an, wird ein eigener (modaler) Fortschritt gezeigt.
    Rückgabe: Summary (dict)|None."""
    try:
        import check_project
    except Exception as e:                                  # Runner nicht importierbar -> ohne Regen weiter
        print(f"check_project nicht verfügbar: {e}")
        return _load_summary(proj)
    try:
        stale = check_project.needs_rebuild(proj)
    except Exception as e:
        print(f"needs_rebuild fehlgeschlagen: {e}")
        stale = False
    # Neue Konfigurationen (Bauteil passt zu einem Factsheet, noch keine Instanz) lösen
    # ebenfalls einen Lauf aus: er legt sie an und prüft sie mit.
    if not stale and check_project.pending_instances(proj):
        stale = True
    if not stale:
        if reporter is not None:
            reporter.report("Projekt ist aktuell — Ansicht wird geladen …", 0.95)
        return _load_summary(proj)                          # schon aktuell

    own = reporter is None                                  # eigener Fortschritt nötig?
    if own:
        reporter = LoadingScreen(REPO, mode="task", title="Projekt wird aufbereitet")
        reporter.show()
    reporter.report("Projekt wird aufbereitet …", 0.0)

    def cb(msg, frac=None):
        reporter.report(msg, frac)
    try:
        summary = check_project.run(proj, progress=cb)
    except Exception as e:                                  # Regen nie fatal fürs Öffnen
        print(f"Regeneration fehlgeschlagen: {e}")
        summary = _load_summary(proj)
    if own:
        reporter.finish()
    return summary


# Offene Fenster festhalten, damit beim Projektwechsel (neues Fenster, altes zu)
# das neue nicht vom Garbage Collector eingesammelt wird.
_OPEN_WINDOWS = []


def _open_window(xaminer_dir, app, reporter=None):
    """Projekt (xaminer-Ordner) öffnen: aktuell halten + Fenster zeigen.
    `reporter` = laufender Start-Splash, in den der Fortschritt gemeldet wird."""
    summary = _ensure_current(xaminer_dir, app, reporter)
    if reporter is not None:
        reporter.report("Ansicht wird aufgebaut …", 0.98)
    win = MainWindow(xaminer_dir, summary)
    _OPEN_WINDOWS.append(win)
    win.show()
    QTimer.singleShot(0, win.check_ex_bom)                  # Ex-BOM gegen den Import
    QTimer.singleShot(0, win.notify_new_instances)          # „neu konfiguriert: …“
    QTimer.singleShot(0, win.check_literature)              # fehlende Datenblätter laden?
    return win


_START_PAGE = []


def open_project(xaminer_dir, parent=None):
    """Projekt von der Startseite öffnen: Inputs prüfen/reparieren, merken, Fenster
    aufbauen (mit Start-Splash). Rückgabe True, wenn das Hauptfenster steht."""
    if not project_open.validate_and_repair(xaminer_dir, parent):
        return False
    settings.push_recent(xaminer_dir)
    splash = LoadingScreen(REPO, mode="splash")
    splash.show()
    splash.report("Projekt wird geöffnet …", 0.06)
    try:
        _open_window(xaminer_dir, QApplication.instance(), reporter=splash)
    finally:
        splash.finish()
    return True


def show_start_page():
    """Startseite zeigen (kein Projekt offen): letzte Projekte, Demos, neu/öffnen."""
    import start_page
    page = start_page.StartPage(open_project)
    _START_PAGE[:] = [page]                               # Referenz halten
    page.show()
    return page


def _resolve_initial(argv):
    """Startprojekt bestimmen: CLI-Argument > zuletzt geöffnet > (None -> Startseite)."""
    if len(argv) > 1:
        cand = argv[1]
        if not os.path.isabs(cand):
            cand = os.path.join(REPO, cand)
        return project_open.find_xaminer(cand)
    last = settings.last_project()
    return project_open.find_xaminer(last) if last else None


def _install_qt_german(app):
    """Qt-eigene Texte deutsch: Standard-Buttons (Ja/Nein/Abbrechen/OK), Dateidialoge,
    Kontextmenüs der Eingabefelder. Die Übersetzung liefert PySide6 mit (qtbase_de.qm);
    fehlt sie (z. B. im Build), bleibt es englisch — nie fatal."""
    from PySide6.QtCore import QTranslator, QLibraryInfo
    tr = QTranslator(app)
    if tr.load("qtbase_de", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(tr)


def _seed_parts_db(splash):
    """Bauteil-DB aus der mitgelieferten Grund-DB ergänzen (knowledge/parts/parts_seed.json,
    partsdb.cli.import_seed): beim ersten Start ganz, nach einem Update nur die Bauteile,
    deren MPN die DB noch nicht kennt — vorhandene bleiben unberührt. Ein Fehler hier darf
    den Start nie verhindern."""
    try:
        from partsdb import cli as partsdb_cli
        if partsdb_cli.SEED_PATH.is_file():
            splash.report("Bauteil-Datenbank wird geprüft …", 0.05)
            res = partsdb_cli.import_seed(only_missing=True)
            if res.get("imported"):
                print(f"Grund-DB: {res['imported']} neue Bauteile übernommen")
    except Exception as exc:                               # noqa: BLE001 — Start geht vor
        print(f"Grund-DB nicht eingespielt: {exc}")


def run(app, splash, argv):
    """Hauptfenster aufbauen, nachdem `start.py` Qt, Design und den Ladebildschirm
    (`splash`) bereitgestellt hat; liefert den Exit-Code der Ereignisschleife."""
    _install_qt_german(app)                                # Ja/Nein/Abbrechen statt Yes/No
    options.apply(settings.load_options())                 # Einstellungen (Intern-Menü)
    splash.report("Oberfläche wird vorbereitet …", 0.03)
    _seed_parts_db(splash)

    proj = _resolve_initial(argv)
    if proj is None:                                       # nichts vorgegeben -> Startseite
        splash.finish()
        show_start_page()
        return app.exec()
    splash.report("Projekt wird geprüft …", 0.06)
    # Fehlen Inputs (z. B. nach einem Umzug des Projekts), fragt validate_and_repair per
    # Dialog nach. Der Splash liegt immer im Vordergrund — er muss vorher weg, sonst
    # verdeckt er den Dialog und das Programm ist blockiert.
    hidden = []

    def _hide_splash():
        splash.hide()
        hidden.append(True)
    if not project_open.validate_and_repair(proj, before_dialog=_hide_splash):
        splash.finish()
        show_start_page()                                  # nicht reparierbar -> Startseite
        return app.exec()
    if hidden:
        splash.show()
    settings.push_recent(proj)
    _open_window(proj, app, reporter=splash)
    splash.finish()
    return app.exec()


if __name__ == "__main__":                              # Startpunkt ist app/start.py
    import start
    sys.exit(start.main(sys.argv))
