"""
window_config.py - Hauptfenster, Teil „Eigenschaften und Design-Intent“: was im
Panel „Eigenschaften“ steht (Bauteil, Projekt, Ex-Spezifikation) und der
Rückweg daraus — Änderungen kommentar-erhaltend in die Projektdatei (project_yaml).

Die Inhalte erzeugen reine Funktionen als `Sheet` (part_props, config_props,
project_props); hier wird nur zusammengetragen, angezeigt und verteilt: jede
Änderung nach `Field.target.store`, jede Aktion nach ihrem Namen (`_on_panel_edited`,
`_on_panel_action`).

Mixin für `viewer.MainWindow` — nutzt dessen props_dock (inspector_dock), `index`
(sheet_index.SheetIndex), `proj_dir` und `_refresh_state()`.
"""
import os

import config_props
import ex_interfaces
import ioutil
import project_file
import new_project
import part_enrich
import part_props
import partmap
import pinout_config
import pinout_dialog
import project_info
import project_props
import project_yaml
import severity
from note_dialog import NoteDialog
from sheet_index import cad_name

from paths import FACTSHEETS


class ConfigMixin:
    def _manifest(self):
        if self._manifest_cache is None:
            p = project_file.manifest_path(self.proj_dir)
            self._manifest_cache = project_yaml.read(p) if os.path.exists(p) else {}
        return self._manifest_cache

    def _load_factsheet(self, name):
        if not name:
            return {}
        try:
            import checklib
            return checklib.load_factsheet(os.path.join(FACTSHEETS, name))
        except Exception:
            return {}

    def _status_by_tag(self, ic, checker):
        """{tag: (level, symbol, msg)} aus den <checker>-Findings der findings.json für ic."""
        out = {}
        fp = self._findings_path()
        if not fp or not os.path.exists(fp):
            return out
        data = ioutil.read_json(fp, {})
        for f in data.get("findings", []):
            if f.get("checker") == checker and f.get("main_ref") == ic and f.get("tag"):
                out[f["tag"]] = (f["level"], severity.symbol(f["level"]), f.get("msg", ""))
        return out

    def _config_status(self, ic):
        """{modus: (level, symbol, msg)} aus den config_pin_check-Findings."""
        return self._status_by_tag(ic, "config_pin_check")

    # ---------------------------------------------------------------- Bauteil
    def _config_group(self, refdes):
        """Abschnitt „Konfiguration“ einer Instanz der Projektdatei (None: keine)."""
        inst = (self._manifest().get("instances") or {}).get(refdes)
        if not isinstance(inst, dict):
            return None
        return config_props.config_group(
            refdes, inst, self._load_factsheet(inst.get("factsheet")),
            self._config_status(refdes))

    def _connector_group(self, refdes):
        """Abschnitt „Steckerbelegung“, wenn das Bauteil ein Stecker ist (sonst None)."""
        connector = self._connector_of(refdes)
        if not connector:
            return None
        e = self._pinout_entry(connector)
        return config_props.connector_group(connector,
                                            pinout_config.entry_text(e) if e else None)

    def _part_sheet(self, comp):
        """Sheet eines Bauteils (mit Konfiguration und Steckerbelegung) bzw. Blocks."""
        if self._is_block(comp):                         # Block: keine DB, Typ=BLOCK
            return part_props.block_sheet(comp)
        rd = comp.get("refdes")
        return part_props.part_sheet(comp, *partmap.resolve_part(comp),
                                     config=self._config_group(rd),
                                     connector=self._connector_group(rd),
                                     calcs=part_props.calcs_group(
                                         rd, self._calcs(), self._manifest().get("calculations")),
                                     enrich=True, known_mpn=partmap.known_mpn(comp),
                                     # Footprint/Seite, sofern es eine PCB gibt
                                     layout=self.index.layout_component(cad_name(comp)))

    def _part_enrich(self, subject, _field, _arg):
        """Knopf „Über DigiKey anreichern“: feststehende MPN (Instanz bzw. verknüpftes
        Library-Teil) direkt abfragen; sonst die MPN-Kandidaten des Bauteils anbieten
        (geratener DB-Treffer, Name/Wert/Klammer in der Reihenfolge der Konvention,
        `mpn_sources`) und alle versuchen. Das Ergebnis wird festgehalten: am
        Library-Teil (Verknüpfung), ohne Library-Teil in project.cix `part_mpns`."""
        comp = self.index.component(subject.id)
        if comp is None:
            return
        mpn, lib, part = partmap.known_mpn(comp), None, comp.get("part")
        job = {"mpn": mpn, "what": subject.id}
        if not mpn:
            row, _cat, _gen = partmap.resolve_part(comp)
            res = partmap.library_part_of(comp)
            cands = part_enrich.candidates(
                part, comp.get("value_display"),
                ((res or {}).get("library") or {}).get("customer"), comp.get("part_label"),
                comp.get("part_package"), partmap.mpn_sources(part))
            if (row or {}).get("mpn"):
                cands = [row["mpn"]] + [c for c in cands if c != row["mpn"]]
            cands = part_enrich.ask_mpn(self, subject.id, cands)
            if not cands:
                return
            lib = {"part_name": res["part_name"]} if res else None
            job = {"candidates": cands, "what": subject.id, "library_part": lib,
                   "part": None if lib else part}

        def done(results):
            self._remember_part_mpns(results)
            self._reshow(subject)
            self.agent_dock.refresh()

        part_enrich.start(self, [job], on_done=done)

    def _remember_part_mpns(self, results):
        """Angereicherte Bauteile ohne Library-Teil: HTN je Bauteilname in project.cix
        (`part_mpns`) festhalten, damit die App das Bauteil wiederfindet."""
        wrote = False
        for res in results:
            part = (res.get("job") or {}).get("part")
            if part and res.get("status") in ("neu", "aktualisiert") and res.get("mpn"):
                try:
                    project_yaml.set_path(project_file.manifest_path(self.proj_dir),
                                          ["part_mpns", part], res["mpn"])
                    wrote = True
                except Exception as e:
                    self.statusBar().showMessage(
                        f"part_mpns nicht geschrieben: {type(e).__name__}: {e}")
        if wrote:
            self._manifest_cache = None
            partmap.use_part_mpns(self._manifest().get("part_mpns"))

    def _show_part(self, comp, front=False):
        """Bauteil ins Panel „Eigenschaften“. Ist es offen, wird es mitgeführt — auch
        hinter dem Tab „Rechnung“, ohne den Tab zu wechseln; front=True holt es nach vorn
        (Doppelklick, Navigator)."""
        if front or self.props_dock.is_open():
            self.props_dock.show_sheet(self._part_sheet(comp), front=front)

    def _show_component_config(self, refdes):
        """Navigator-Klick auf ein Bauteil."""
        comp = self.index.component(refdes)
        if comp is None:
            self.props_dock.show_message(f"{refdes}: nicht im Schaltplan.")
            return
        self._show_part(comp, front=True)

    def _connector_of(self, refdes):
        """Stecker (refdes_base, Gatter zusammengefasst) zu einem RefDes, sonst None."""
        comp = self.index.component(refdes) if refdes else None
        if (comp or {}).get("kind") == "CONN":
            return comp.get("refdes_base") or refdes
        return None

    def _pinout_entry(self, connector):
        return next((e for e in pinout_config.manifest_entries(self._manifest())
                     if e["connector"] == connector), None)

    def _pinout_edit(self, subject, _field, connector):
        self._pinout_change(subject, "edit", connector)

    def _pinout_remove(self, subject, _field, connector):
        self._pinout_change(subject, "remove", connector)

    def _pinout_change(self, subject, action, connector):
        """Steckerbelegung: zuordnen, ändern (Dialog) oder entfernen."""
        try:
            if action == "remove":
                pinout_config.remove_entry(self.proj_dir, connector)
            else:
                connector = self._edit_pinout(connector)
                if connector is None:                    # abgebrochen
                    return
            self._manifest_cache = None
            self._refresh_state()                        # Konfig geändert -> Ampel nachziehen
            done = "entfernt" if action == "remove" else "gespeichert"
            self.statusBar().showMessage(f"Steckerbelegung {connector} {done}.")
        except Exception as e:
            self.statusBar().showMessage(f"Schreiben fehlgeschlagen: {type(e).__name__}: {e}")
            return
        self._reshow(subject)

    def _edit_pinout(self, connector):
        """Dialog für einen Stecker ("" = Stecker wählen). Gibt den gespeicherten Stecker
        zurück, None bei Abbruch."""
        entry = self._pinout_entry(connector)
        initial = dict(entry) if entry else {"connector": connector}
        if initial.get("source"):
            initial["source"] = os.path.normpath(os.path.join(self.proj_dir, initial["source"]))
        sch = (self._manifest().get("inputs") or {}).get("schematic")
        sch_dir = os.path.dirname(os.path.normpath(os.path.join(self.proj_dir, sch or "")))
        d = pinout_dialog.PinoutDialog(pinout_config.connectors_from_l1(self.proj_dir), sch_dir,
                                       initial, pinout_config.nearby_tables(sch_dir), self)
        if d.exec() != pinout_dialog.QDialog.Accepted:
            return None
        value = d.result_value()
        pinout_config.save_entry(self.proj_dir, value,
                                 old_connector=connector if entry else None)
        return value["connector"]

    # ---------------------------------------------------------------- Projekt, Ex
    def _show_project_props(self):
        """Navigator „Projekt“: Eigenschaften und Einstellungen der Projektdatei."""
        import check_project
        man = self._manifest()
        inp = man.get("inputs") or {}

        def exists(decl):
            ap = check_project.resolve_input(self.proj_dir, decl)
            return bool(ap and os.path.isfile(ap))
        info = project_info.effective(
            man, check_project.resolve_input(self.proj_dir, inp.get("schematic"))
            if inp.get("schematic") else None)
        sheet = project_props.project_sheet(
            man, self.proj_dir, summary=self.summary, input_exists=exists,
            report_path=self._report_path(), findings_path=self._findings_path(),
            libraries=new_project.libraries(), info=info)
        self.props_dock.show_sheet(sheet, front=True)

    def _show_rails(self):
        """Navigator „Spannungs-Rails“: Versorgungen je Bezugspotential zum Einstellen."""
        self.props_dock.show_sheet(project_props.rails_sheet(self._manifest(), self.nets.model()),
                                   front=True)

    def _show_exc_config(self):
        """Ex-Navigator „Ex-Spezifikation“: Angaben zum Gerät + Interfaces-Übersicht."""
        sheet = project_props.ex_spec_sheet(self._manifest())
        self.props_dock.show_sheet(sheet, front=True)

    # ---------------------------------------------------------------- Rückweg
    def _on_panel_edited(self, subject, field, value):
        """Geänderte Zeile -> nach ihrer Ablage schreiben."""
        {"project": self._write_project,
         project_props.RAILS: self._write_rail,
         ex_interfaces.STORE: self._write_interface,
         "view": self._write_view}[field.target.store](subject, field, value)

    def _on_panel_action(self, subject, name, field, arg):
        """Knopf/Icon/Auswahl im Panel -> Aktion nach ihrem Namen."""
        {"note": self._edit_note,
         "pinout.edit": self._pinout_edit,
         "pinout.remove": self._pinout_remove,
         "iface.new": self._iface_new,
         "iface.delete": self._iface_delete,
         "iface.member_add": self._iface_member_add,
         "iface.member_remove": self._iface_member_remove,
         "calc.open": self._calc_link,
         "rails.adopt": self._rail_adopt,
         "rails.adopt_all": self._rails_adopt_all,
         "part.enrich": self._part_enrich}[name](subject, field, arg)

    def _calc_link(self, _subject, _field, calc_id):
        """Link im Abschnitt „Rechnungen“: die Rechnung öffnen (holt ihren Tab nach vorn)."""
        self._open_calc_id(calc_id)

    def _reshow(self, subject):
        """Gegenstand nach einer Änderung neu zeigen (Icons, Ampel, abgeleitete Werte)."""
        show = {"part": lambda: self._show_component_config(subject.id),
                "project": self._show_project_props,
                "rails": self._show_rails,
                "net": lambda: self.props_dock.show_sheet(
                    self.nets.net_sheet(subject.id, self._exbd_view,
                                        rails=(self._manifest().get("power") or {})
                                        .get("rail_voltages") or {})),
                "ex_spec": self._show_exc_config,
                "interface": lambda: self._reopen_interface(subject.id),
                "interfaces": self._on_interfaces_root,
                "view": self._show_assembly_options}.get(subject.kind if subject else None)
        if show:
            show()

    def _write_project(self, _subject, field, value):
        """Zeile der Projektdatei schreiben. Leer bzw. „(nicht gewählt)“ schreibt nichts."""
        if value is None:
            return
        path = list(field.target.path)
        try:
            res = project_yaml.set_path(project_file.manifest_path(self.proj_dir), path,
                                        "" if value is None else value)
            self._manifest_cache = None
            self._refresh_state()                        # Konfig geändert -> Ampel nachziehen
            if path[0] == "pcb":                         # Lackfarbe: Platine neu zeichnen
                self._refresh_assembly()
            self.statusBar().showMessage(f"{'.'.join(path)} = {value!r} gespeichert ({res}).")
        except Exception as e:
            self.statusBar().showMessage(f"Schreiben fehlgeschlagen: {type(e).__name__}: {e}")

    def _write_rail(self, subject, field, value):
        """Spannung einer Schiene: Eingabetext -> power.rail_voltages.<Netz> (Zahl oder
        {nom, min, max}); leer entfernt die Erklärung. Unlesbares wird nicht geschrieben."""
        net = field.target.path[0]
        entry, err = project_props.parse_rail_text(value)
        if err:
            self.statusBar().showMessage(f"Spannung {net} nicht gespeichert: {err}")
            self._reshow(subject)                          # Eingabe zurücksetzen
            return
        p = project_file.manifest_path(self.proj_dir)
        try:
            if entry is None:
                done = project_yaml.remove_block(p, ["power", "rail_voltages", net])
                msg = (f"Spannung {net}: Erklärung entfernt — es gilt, was erkannt ist."
                       if done else None)
            else:
                project_yaml.set_path(p, ["power", "rail_voltages", net], entry)
                msg = f"Spannung {net} = {project_props.rail_text(entry)} V gespeichert."
            self._manifest_cache = None
            self._refresh_state()                          # Konfig geändert -> Ampel nachziehen
            if msg:
                self.statusBar().showMessage(msg + " Wirkt nach „Projekt prüfen“.")
        except Exception as e:
            self.statusBar().showMessage(f"Schreiben fehlgeschlagen: {type(e).__name__}: {e}")
        self._reshow(subject)

    def _rail_adopt(self, subject, field, text):
        """Knopf „Übernehmen“: die gerechnete Spannung als erklärtes Soll schreiben."""
        self._write_rail(subject, field, text)

    def _rails_adopt_all(self, subject, _field, texts):
        """„Alle übernehmen“: je Schiene die gerechnete bzw. vorgeschlagene Spannung als Soll schreiben."""
        p = project_file.manifest_path(self.proj_dir)
        try:
            for net, text in texts.items():
                entry, err = project_props.parse_rail_text(text)
                if entry is not None and not err:
                    project_yaml.set_path(p, ["power", "rail_voltages", net], entry)
            self._manifest_cache = None
            self._refresh_state()
            self.statusBar().showMessage(f"{len(texts)} Spannungen als Soll übernommen. "
                                         f"Wirkt nach „Projekt prüfen“.")
        except Exception as e:
            self.statusBar().showMessage(f"Schreiben fehlgeschlagen: {type(e).__name__}: {e}")
        self._reshow(subject)

    def _edit_note(self, subject, field, _arg=None):
        """Notizbuch-Icon: Note + Rationale einer Entscheidung (Modus, Rechnung)."""
        dv = self._manifest()
        for key in field.note:
            dv = dv.get(key) if isinstance(dv, dict) else None
        dv = dv if isinstance(dv, dict) else {}
        dlg = NoteDialog(f"{subject.id} · {field.label}", dv.get("note"), dv.get("rationale"), self)
        if dlg.exec() != NoteDialog.Accepted:
            return
        note, rationale = dlg.values()
        p = project_file.manifest_path(self.proj_dir)
        try:
            project_yaml.set_path(p, [*field.note, "note"], note)
            project_yaml.set_path(p, [*field.note, "rationale"], rationale)
            self._manifest_cache = None
            self.statusBar().showMessage(f"{'.'.join(field.note)}: Note/Rationale gespeichert.")
            self._reshow(subject)                        # Icon (blau/‚+') aktualisieren
        except Exception as e:
            self.statusBar().showMessage(f"Schreiben fehlgeschlagen: {type(e).__name__}: {e}")
