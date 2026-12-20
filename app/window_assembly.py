"""
window_assembly.py - Mixin des Hauptfensters: Bestückungsplan und Cross-Select.

Der Bestückungsplan (assembly_panel.py: Ansicht mit Werkzeugleiste) sitzt entweder in
der zentralen Fläche (`self.central`, im Wechsel mit dem Schaltplan) oder in einem eigenen
Fenster (assembly_window.py). In einer Fläche
wechselt ein normaler Klick nie die Ansicht; Shift+Klick oder das Kontextmenü springen zur
anderen Ansicht und markieren das Bauteil, beim Wechsel über den Navigator wird die
Auswahl mitgenommen. Im eigenen Fenster folgt jede Ansicht zusätzlich schon dem normalen
Klick in der anderen - allein der Fensterzustand entscheidet, es gibt keinen Schalter.

Übersetzt wird zwischen den Symbolen des Schaltplans (RefDes, auch Gatter und
zusammengefasste Stecker) und den Bauteilen des Layouts (Name im CAD) über
`SheetIndex.cad_names`/`cad_symbols`.
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMenu, QStackedWidget

import assembly_view
import schematic_theme
import settings
import theme
from assembly_panel import AssemblyPanel
from assembly_window import AssemblyWindow
from inspector_model import Field, Sheet, Subject, Target, group, groups
from refsort import compress_refs
from sheet_index import Jump

SIDE_TITLE = {"top": "Oberseite", "bottom": "Unterseite"}
FLOAT_KEY = "assembly_floating"             # Häkchen „Eigenes Fenster“ (Ablage „view“)
START_KEY = "assembly_start"                # settings.json: Plan gezeigt, Seitenleiste beim Schließen
VIEW_SUBJECT = Subject("view", "assembly")


class AssemblyMixin:
    def _init_central(self):
        """Zentrale Fläche: Schaltplanansicht (self.view) und Bestückungsplan."""
        self.plan_panel = AssemblyPanel()
        self.assembly = self.plan_panel.view
        saved = settings.get(assembly_view.SETTINGS_KEY, {})
        self.plan_panel.apply_settings(
            assembly_view.saved_rotation(self.proj_dir),
            saved.get("highlight", "none"), saved.get("surface", False),
            saved.get("silk", False), saved.get("pins", False), saved.get("overlays", {}),
            saved.get("nets", False))
        self.plan_panel.float_requested.connect(self._set_plan_floating)
        self.plan_panel.search_requested.connect(self._search_assembly)
        self.plan_panel.view_settings_changed.connect(self._save_view_settings)
        self.assembly.side_changed.connect(
            lambda side: self._plan_message(f"Bestückungsplan {SIDE_TITLE[side]}"))
        self.assembly.set_dark(schematic_theme.active(theme.load_pref()))
        self.assembly.selection_changed.connect(self._on_assembly_selected)
        self.assembly.cross_requested.connect(self._show_in_schematic)
        self.assembly.context_requested.connect(self._on_assembly_menu)
        self.view.cross_requested.connect(lambda comp: self._show_in_assembly([comp]))
        self.view.selection_changed.connect(self._follow_schematic)
        self._assembly_pick = []           # zuletzt IM PLAN gewählte Bauteile (CAD-Namen)
        self._plan_window = None           # eigenes Fenster, None = in der zentralen Fläche
        self._syncing = False              # Kopplung läuft: Antwort der Gegenseite übergehen
        self._plan_state_frozen = True     # bis zur Wiederherstellung bzw. ab dem Schließen
        self.central = QStackedWidget()
        self.central.addWidget(self.view)
        self.central.addWidget(self.plan_panel)
        self.setCentralWidget(self.central)
        # Zustand sofort merken, nicht erst beim Schließen (endet die App ungeordnet,
        # z. B. mit der Konsole, kam closeEvent nie an)
        self.central.currentChanged.connect(lambda *_: self._save_plan_start())
        self.plan_panel.mode_changed.connect(lambda *_: self._save_plan_start())

    def _assembly_shown(self):
        return self.central.currentWidget() is self.plan_panel

    def _save_view_settings(self):
        rotation = settings.get(assembly_view.SETTINGS_KEY, {}).get("rotation") or {}
        settings.update(
            assembly_view.SETTINGS_KEY, highlight=self.assembly.highlight,
            surface=self.assembly.surface, silk=self.assembly.silk,
            pins=self.assembly.pin_numbers, overlays=self.plan_panel.overlay_visibility(),
            nets=self.assembly.net_names,
            rotation={**rotation, os.path.abspath(self.proj_dir): self.assembly.rotation})

    # ------------------------------------------------------------ Zuordnung
    def _layout_names(self, comps):
        """CAD-Namen der Symbole, die das Layout führt (Reihenfolge der Auswahl)."""
        known = {c["refdes"] for c in self.index.layout.get("components", [])}
        names = [self.index.cad_names.get((c or {}).get("refdes")) for c in comps]
        return [n for n in dict.fromkeys(names) if n in known]

    # ------------------------------------------------------------ Plan zeigen
    def _plan_message(self, text):
        """Meldung zum Plan: in die Statuszeile des Fensters, in dem er sitzt."""
        (self._plan_window or self).statusBar().showMessage(text)

    def _load_side(self, side):
        """Die Seite `side` in die Ansicht holen, falls dort eine andere liegt."""
        if not self.index.layout:
            return False
        known = {c["refdes"] for c in self.index.layout.get("components", [])}
        self.plan_panel.set_names(known | {rd for rd, n in self.index.cad_names.items()
                                           if n in known})
        self.plan_panel.set_surface_available("surface" in self.index.layout)
        self._apply_solder_mask()
        if self.assembly.side != side:
            self.assembly.load(self.index.layout, side, fit=self.assembly.side is None)
        return True

    def _open_assembly(self, side=None, names=(), reveal=True):
        """Bestückungsplan zeigen (ohne `side` die zuletzt gezeigte) und `names` markieren."""
        if not self.index.layout:
            self.statusBar().showMessage("Dieses Projekt hat kein Layout "
                                         "(Datei ▸ Projekt-Pfade ändern).")
            return False
        side = side or self.assembly.side or "top"
        if self._plan_window is None and settings.load_assembly_window()[0]:
            self._float_assembly()                       # Vorgabe: eigenes Fenster
        if self._plan_window is None:
            self.central.setCurrentWidget(self.plan_panel)   # erst zeigen, dann einpassen
        self._load_side(side)
        found = self.assembly.select(names) if names else self.assembly.selected_names()
        if reveal and found:
            self.assembly.reveal(found)
        text = f"Bestückungsplan {SIDE_TITLE[side]}"
        if found:
            text += "  ·  " + ", ".join(compress_refs(found))
        self._plan_message(text)
        return True

    def _on_nav_assembly(self):
        """Navigator: Plan öffnen; die Auswahl des Schaltplans kommt mit."""
        names = self._layout_names(self.view.selected_comps())
        side = self.index.layout_side(names[0]) if names else None
        if self._open_assembly(side, names) and self._plan_window is not None:
            self._raise_plan()
        self._show_assembly_options()

    def _on_nav_assembly_menu(self, global_pos):
        menu = QMenu(self)
        floating = self._plan_window is not None
        show = menu.addAction("Anzeigen")
        move = menu.addAction("In die Hauptansicht zurückholen" if floating
                              else "In eigenem Fenster öffnen")
        chosen = menu.exec(global_pos)
        if chosen is show:
            self._on_nav_assembly()
        elif chosen is move:
            if floating:
                self._dock_assembly(to_main=True)
                self._open_assembly()
            else:
                self._float_assembly()

    def _search_assembly(self, text):
        """Suchfeld: Bauteil wählen, zeigen (bei Bedarf wenden) und wie einen Klick
        behandeln. Gesucht wird nach dem Namen im Layout oder Schaltplan, sonst nach
        einem eindeutigen Anfang."""
        known = {c["refdes"].upper(): c["refdes"] for c in
                 self.index.layout.get("components", [])}
        aliases = {rd.upper(): n for rd, n in self.index.cad_names.items()
                   if n.upper() in known}
        key = text.upper()
        name = known.get(key) or aliases.get(key)
        if not name:
            hits = [n for u, n in known.items() if u.startswith(key)]
            if len(hits) != 1:
                self._plan_message(f"{text}: " + (f"{len(hits)} Treffer, bitte genauer."
                                                  if hits else "nicht im Layout."))
                return
            name = hits[0]
        self._load_side(self.index.layout_side(name))
        self.assembly.select([name])
        self.assembly.reveal([name])
        self._on_assembly_selected([name])

    # ------------------------------------------------------------ eigenes Fenster
    def _assembly_view_sheet(self):
        """Ansicht-Optionen des Bestückungsplans (nie in der Projektdatei)."""
        return Sheet(VIEW_SUBJECT, "Bestückungsplan", groups=groups(group("view", "Ansicht", [
            Field("Eigenes Fenster", self._plan_window is not None, kind="bool",
                  tip="Plan in einem eigenen Fenster (zweiter Bildschirm). Dort folgen Plan "
                      "und Schaltplan einander schon beim normalen Klick.",
                  target=Target("view", (FLOAT_KEY,)))])))

    def _show_assembly_options(self):
        self.props_dock.show_sheet(self._assembly_view_sheet(), front=True)

    def _write_view(self, _subject, field, value):
        """Ansicht-Option geändert (Ablage „view“)."""
        if field.target.path == (FLOAT_KEY,):
            self._set_plan_floating(value)

    def _set_plan_floating(self, on):
        """Menü Ansicht bzw. Häkchen: Plan herausnehmen oder zurückholen."""
        if on:
            self._float_assembly()
        else:
            self._dock_assembly(to_main=True)
        self._sync_plan_option()

    def _sync_plan_option(self):
        """Menüeintrag und Häkchen an den Fensterzustand angleichen."""
        floating = self._plan_window is not None
        self.act_plan_window.setEnabled(floating or bool(self.index.layout))
        self.act_plan_window.setChecked(floating)
        if self.props_dock.subject == VIEW_SUBJECT:      # gezeigtes Häkchen nachziehen
            self.props_dock.show_sheet(self._assembly_view_sheet())
        self.plan_panel.set_floating(floating)

    def _float_assembly(self, activate=True):
        """Den Plan in sein eigenes Fenster setzen; Auswahl kommt mit."""
        if self._plan_window is not None:
            self._raise_plan()
            return
        if not self.index.layout:
            self.statusBar().showMessage("Dieses Projekt hat keinen Bestückungsplan "
                                         "(Datei ▸ Projekt-Pfade ändern).")
            return
        names = self._layout_names(self.view.selected_comps())
        side = ((self.index.layout_side(names[0]) if names else None)
                or self.assembly.side or "top")
        title = f"Bestückungsplan - {self.windowTitle().split(' - ', 1)[-1]}"
        self.central.setCurrentWidget(self.view)
        self.central.removeWidget(self.plan_panel)
        win = AssemblyWindow(self.plan_panel, title)
        win.setWindowIcon(self.windowIcon())
        win.closed.connect(self._dock_assembly)
        win.geometry_changed.connect(self._save_plan_window)   # Lage sofort merken
        self._plan_window = win
        geometry = settings.load_assembly_window()[1]
        if not (geometry and win.restoreGeometry(geometry)):
            self._place_on_other_screen(win)
        win.setAttribute(Qt.WA_ShowWithoutActivating, not activate)
        win.show()
        self._load_side(side)
        found = self.assembly.select(names) if names else self.assembly.selected_names()
        self.assembly.fit()                                # ganzes Board, Auswahl markiert
        self._plan_message(f"Bestückungsplan {SIDE_TITLE[side]}"
                           + (f"  ·  {', '.join(compress_refs(found))}" if found else ""))
        self._save_plan_window()
        self._sync_plan_option()
        self._save_plan_start()

    def _place_on_other_screen(self, win):
        """Erstes Öffnen: gibt es einen zweiten Bildschirm, das Fenster dort groß zeigen."""
        other = next((s for s in QApplication.screens() if s is not self.screen()), None)
        if other is not None:
            win.setGeometry(other.availableGeometry().adjusted(40, 60, -40, -40))
            win.setWindowState(Qt.WindowMaximized)

    def _raise_plan(self):
        win = self._plan_window
        if win.isMinimized():
            win.setWindowState(win.windowState() & ~Qt.WindowMinimized)
        win.show()
        win.raise_()
        win.activateWindow()

    def _save_plan_window(self):
        if self._plan_window is not None:
            settings.save_assembly_window(True, self._plan_window.saveGeometry())

    def _dock_assembly(self, to_main=False):
        """Das eigene Fenster schließen, die Ansicht kommt zurück. Nur `to_main` (der
        Bediener holt den Plan ausdrücklich in die Hauptansicht) gibt das eigene Fenster
        auf; Schließen per X oder mit dem Hauptfenster behält es für das nächste Öffnen."""
        win = self._plan_window
        if win is None:
            if to_main:
                settings.save_assembly_window(False, settings.load_assembly_window()[1] or b"")
            return
        settings.save_assembly_window(not to_main, win.saveGeometry())
        self._plan_window = None
        self.central.addWidget(win.takeCentralWidget())
        win.close()                        # im eigenen closeEvent wirkungslos
        win.deleteLater()
        self._sync_plan_option()
        self._save_plan_start()

    def _save_plan_start(self, final=False):
        """Bei jeder Änderung und beim Schließen (`final`, danach eingefroren): ist der
        Plan gezeigt (Hauptansicht oder eigenes Fenster) und welche Seitenleiste offen?"""
        if self._plan_state_frozen and not final:
            return
        if final:
            self._plan_state_frozen = True             # das Zurückholen beim Schließen zählt nicht
        settings.put(START_KEY, {"shown": self._assembly_shown() or self._plan_window is not None,
                                 "mode": self.plan_panel.mode()})

    def _restore_plan_window(self):
        """Beim Start: Plan im eigenen Fenster öffnen (Vorgabe, auch wenn er beim Schließen
        zu war); wer ihn in die Hauptansicht geholt hat, bekommt ihn dort, wenn er gezeigt
        war. Dazu die damals offene Seitenleiste."""
        if not self.index.layout:
            return
        start = settings.get(START_KEY, {})
        if settings.load_assembly_window()[0]:
            self._float_assembly(activate=False)
        elif start.get("shown"):
            self._open_assembly()
        mode = start.get("mode") or ""
        opener = self.plan_panel.side_opener
        if (opener and mode in self.plan_panel.mode_actions
                and (start.get("shown") or self._plan_window)):
            opener(mode, activate=False)
        self._plan_state_frozen = False                # ab jetzt jede Änderung merken

    # ------------------------------------------------------------ Kopplung im eigenen Fenster
    def _follow_schematic(self):
        """Auswahl im Schaltplan -> Plan-Fenster: Seite wählen, markieren, zeigen."""
        if self._plan_window is None or self._syncing:
            return
        comps = self.view.selected_comps()
        names = self._layout_names(comps)
        if not names:
            self.assembly.select([])
            if comps:
                self._plan_message(f"{comps[0].get('refdes', '?')}: nicht im Layout.")
            return
        side = self.index.layout_side(names[0])
        self._load_side(side)
        found = self.assembly.select(names)
        self.assembly.reveal(found)
        self._plan_message(f"Bestückungsplan {SIDE_TITLE[side]}  ·  "
                           + ", ".join(compress_refs(found)))

    def _follow_plan(self, names):
        """Auswahl im Plan-Fenster -> Schaltplan: nach Möglichkeit auf dem gezeigten
        Blatt bleiben, sonst zum ersten Symbol des (ersten) Bauteils."""
        self._syncing = True
        try:
            if not names:
                self.view.select_item(None, emit=False)
                return
            symbols = self.index.cad_symbols.get(names[0])
            if not symbols:
                return
            rd, sheet, bbox = next((s for s in symbols if s[1] == self.sheet), symbols[0])
            if sheet != self.sheet:
                self._goto(sheet, zoom_bbox=bbox)
            else:
                self._goto(sheet)
                self.view.reveal_bbox(bbox, assembly_view.REVEAL_MIN_PX)
            here = [s[0] for n in names for s in self.index.cad_symbols.get(n, [])
                    if s[1] == sheet and s[0] != rd]
            self.view.select_refs([rd] + here)
            self.statusBar().showMessage(f"{rd} → {self.index.label(sheet)}")
        finally:
            self._syncing = False

    def _show_in_assembly(self, comps):
        """Schaltplan -> Plan (Shift+Klick, Kontextmenü)."""
        if not self.index.layout:
            self.statusBar().showMessage("Dieses Projekt hat kein Layout "
                                         "(Datei ▸ Projekt-Pfade ändern).")
            return
        names = self._layout_names(comps)
        if not names:
            refs = ", ".join((c or {}).get("refdes", "?") for c in comps)
            self.statusBar().showMessage(f"{refs}: nicht im Layout.")
            return
        side = self.index.layout_side(names[0])
        if self._open_assembly(side, names):
            if self._plan_window is not None:
                self._raise_plan()
            self._assembly_pick = []
            other = [n for n in names if self.index.layout_side(n) != side]
            if other:
                self.statusBar().showMessage(
                    f"Auf der anderen Seite: {', '.join(compress_refs(other))}")

    def _on_assembly_selected(self, names):
        """Klick im Plan: merken und die Panels wie beim Klick im Schaltplan bedienen; im
        eigenen Fenster folgt der Schaltplan."""
        self._assembly_pick = list(names)
        if not names:
            self._plan_message(f"Bestückungsplan {SIDE_TITLE[self.assembly.side]}")
        else:
            self._plan_message(f"Bestückungsplan {SIDE_TITLE[self.assembly.side]}  ·  "
                               + ", ".join(compress_refs(names)))
        symbols = self.index.cad_symbols.get(names[0]) if names else None
        if names and not symbols:
            self._plan_message(f"{names[0]}: nicht im Schaltplan.")
        comp = self.index.component(symbols[0][0]) if symbols else None
        if comp:
            self._on_selected(comp)
        if self._plan_window is not None and self._document_shown():
            self._follow_in_document(comps=[comp] if comp else [])   # Dokument bleibt vorn
        elif self._plan_window is not None:
            self._follow_plan(names)

    # ------------------------------------------------------------ zurück zum Schaltplan
    def _show_in_schematic(self, name, refdes=None):
        """Plan -> Schaltplan (Shift+Klick, Kontextmenü): zum Symbol `refdes`, sonst zum
        ersten des Bauteils - im eigenen Fenster bevorzugt zu dem auf dem gezeigten Blatt."""
        symbols = self.index.cad_symbols.get(name)
        if not symbols:
            self._plan_message(f"{name}: nicht im Schaltplan.")
            return
        floating = self._plan_window is not None
        if floating and refdes is None:
            self._follow_plan([name])
        else:
            rd, sheet, bbox = next((s for s in symbols if s[0] == refdes), symbols[0])
            msg = f"{rd} → {self.index.label(sheet)}"
            if len(symbols) > 1 and refdes is None:
                msg += f"  ({len(symbols)} Symbole, weitere im Kontextmenü des Plans)"
            self._syncing = True                           # der Plan zeigt das Bauteil schon
            try:
                self._jump(Jump(sheet, bbox=bbox, select=rd, msg=msg), emit=True)
            finally:
                self._syncing = False
        self._assembly_pick = []
        if floating:
            if self.isMinimized():
                self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
            self.raise_()
            self.activateWindow()

    def _carry_selection_to_schematic(self):
        """Blattwechsel über den Navigator, während der Plan gezeigt war: das dort
        gewählte Bauteil auf dem neuen Blatt markieren."""
        refs = [s[0] for n in self._assembly_pick
                for s in self.index.cad_symbols.get(n, []) if s[1] == self.sheet]
        if refs:
            self.view.select_refs(refs)
        self._assembly_pick = []

    def _on_assembly_menu(self, name, global_pos):
        menu = QMenu(self.assembly)
        symbols = self.index.cad_symbols.get(name, [])
        acts = {}
        if len(symbols) > 1:
            sub = menu.addMenu("Im Schaltplan zeigen")
            for rd, sheet, _ in symbols:
                acts[sub.addAction(f"{rd}  ({self.index.label(sheet)})")] = rd
        else:
            act = menu.addAction("Im Schaltplan zeigen")
            act.setEnabled(bool(symbols))
            acts[act] = None
        act_original = None
        if self._documents_searchable():
            act_original = menu.addAction("Im Original zeigen")
            act_original.setEnabled(bool(symbols))
        chosen = menu.exec(global_pos)
        if chosen is act_original:
            if self._plan_window is not None:
                self.raise_()
                self.activateWindow()
            self._show_in_original(self.index.component(symbols[0][0])
                                   or {"refdes": symbols[0][0]})
        elif chosen in acts:
            self._show_in_schematic(name, acts[chosen])

    def _apply_solder_mask(self):
        """Lackfarbe der Platine aus der Projektdatei (`pcb: solder_mask:`)."""
        self.assembly.solder_mask = (self._manifest().get("pcb") or {}).get("solder_mask")

    # ------------------------------------------------------------ nach einem Lauf
    def _refresh_assembly(self):
        """Layout wurde neu erzeugt (oder entfernt) oder das Design gewechselt: gezeigten
        Plan neu zeichnen."""
        side = self.assembly.side
        if side is None:
            return
        if self.index.layout:
            self.plan_panel.set_surface_available("surface" in self.index.layout)
            self._apply_solder_mask()
            self.assembly.load(self.index.layout, side, fit=False)
        else:
            self._dock_assembly()
            self.assembly.clear()
            if self._assembly_shown():
                self.central.setCurrentWidget(self.view)
