"""
window_factsheet.py - Hauptfenster, Teil „Factsheet“: das Dock rechts neben
„Eigenschaften“ mit dem Factsheet des angeklickten Bauteils.

Trägt zusammen, was `factsheet_facts.summarize` braucht — Factsheet der Instanz
(project.cix `instances:`), Netzmodell (NetInfo), Befunde und Bestätigungen des letzten
Laufs, die Zuordnung Abschnitt → Checker aus der Registry — und gibt das Ergebnis an
`factsheet_dock.FactsheetDock`. Gerechnet wird nur, wenn das Dock zu sehen ist.

Mixin für `viewer.MainWindow` — nutzt `fs_dock`, `index`, `nets`, `_manifest()`,
`_load_factsheet()`, `_findings_path()`, `_summary_output()`.
"""
import os

from PySide6.QtCore import QTimer

import checker_registry
import factsheet_facts
import ioutil
import part_pattern
from paths import FACTSHEETS


class FactsheetMixin:
    def _setup_factsheet_dock(self):
        self.fs_dock.set_titles(checker_registry.title)
        self.fs_dock.refs_selected.connect(self._show_factsheet_refs)
        self.fs_dock.refs_hovered.connect(self.view.hover_refs)
        self.fs_dock.open_file.connect(self._open_local)
        self.fs_dock.source_requested.connect(self.show_source)   # window_documents
        self.fs_dock.visibilityChanged.connect(lambda on: on and self._show_factsheet())
        # Einschalten (Menü, Leiste) holt den Tab vor „Eigenschaften“ nach vorn
        # (erst nach dem Einblenden, sonst bleibt der Tab dahinter)
        self.fs_dock.toggleViewAction().toggled.connect(
            lambda on: on and QTimer.singleShot(0, self.fs_dock.raise_))
        self._fs_results = (None, None)              # (Schlüssel aus mtimes, Ergebnisse)

    def _factsheet_of(self, comp):
        """Name des Factsheets der Instanz (project.cix `instances:`) oder None."""
        rd = (comp or {}).get("refdes_base") or (comp or {}).get("refdes")
        inst = (self._manifest().get("instances") or {}).get(rd)
        return inst.get("factsheet") if isinstance(inst, dict) else None

    def _open_factsheet(self, comp):
        """Kontextmenü „Factsheet anzeigen“ / Doppelklick: Dock öffnen, nach vorn holen
        und das Bauteil zeigen."""
        self.fs_dock.show()
        self.fs_dock.raise_()
        self._show_factsheet(comp)

    def _show_factsheet_refs(self, refs):
        """Zeile im Dock geklickt: zum ersten Bauteil springen, alle hervorheben — ohne
        Auswahl-Signal, das Dock bleibt beim Bauteil des Factsheets."""
        j = self.index.component_jump(refs[0])
        if j:
            self._goto(j.sheet, j.zoom, zoom_bbox=j.bbox)
        found = self.view.select_refs(refs)
        missing = [r for r in refs if r not in found]
        if missing:
            self.statusBar().showMessage(f"Auf diesem Blatt nicht sichtbar: {', '.join(missing)}")

    def _run_results(self):
        """Befunde + Bestätigungen des letzten Laufs (einmal je Lauf gelesen)."""
        paths = [self._findings_path(),
                 self._summary_output("confirmations_path", "*_confirmations.json")]
        key = tuple((p, os.path.getmtime(p)) for p in paths if p and os.path.exists(p))
        if self._fs_results[0] != key:
            out = []
            for p, what in zip(paths, ("findings", "confirmations")):
                if p and os.path.exists(p):
                    out += (ioutil.read_json(p, {}) or {}).get(what) or []
            self._fs_results = (key, out)
        return self._fs_results[1]

    @staticmethod
    def _ordered_package(comp, name):
        """Gehäuse-Schlüssel des bestellten Bondings (für die Fundstelle der Pins) aus dem
        Bestellschlüssel, nur wenn er zum zugeordneten Factsheet `name` führt; sonst None."""
        import part_props
        import partmap
        try:
            row = partmap.resolve_part(comp)[0]
            hit = part_props.factsheet_hit(comp, row)
        except Exception:                                  # DB-Problem nie fatal
            return None
        if not hit or hit[0].get("file") != name:
            return None
        return (checker_registry.factsheet_bonding(hit[0], hit[1]) or {}).get("package")

    def _show_factsheet(self, comp=None):
        """Bauteil ins Dock „Factsheet“ (nur wenn es zu sehen ist). comp=None: das
        gewählte Bauteil."""
        if not self.fs_dock.isVisible():
            return
        if comp is None:
            comp = next(iter(self.view.selected_comps() or ()), None)
        if not comp:
            self.fs_dock.show_message("Bauteil anklicken, um sein Factsheet zu sehen.")
            return
        rd = comp.get("refdes_base") or comp.get("refdes")
        name = self._factsheet_of(comp)
        if not name:
            self.fs_dock.show_message(
                f"{rd}: kein Factsheet zugeordnet (project.cix, Abschnitt instances:).")
            return
        fs = self._load_factsheet(name)
        if not fs:
            self.fs_dock.show_message(f"{rd}: Factsheet „{name}“ nicht gefunden.")
            return
        model = self.nets.model() or {}
        symbol = self.index.component(comp.get("refdes")) or comp
        summary = factsheet_facts.summarize(fs, rd, model, self._run_results(),
                                            checker_registry.factsheet_readers(),
                                            symbol_pins=symbol.get("pins") or (),
                                            package=self._ordered_package(symbol, name))
        title = " ".join(x for x in (fs.get("manufacturer"),
                                     part_pattern.display(fs.get("part_number"))) if x)
        if fs.get("category"):
            title = f"{title} — {fs['category']}" if title else fs["category"]
        self.fs_dock.show_summary({"refdes": rd, "file": name,
                                   "path": os.path.join(FACTSHEETS, name), "title": title,
                                   "status": fs.get("factsheet_status"),
                                   "updated": str(fs.get("last_updated") or "")}, summary)
