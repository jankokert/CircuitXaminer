"""
window_project.py - Hauptfenster, Teil „Projekt“: Datenstand (Ampel), Prüflauf,
Projektverwaltung (neu/öffnen/zuletzt/Pfade/Verknüpfung), Berichte und Hilfe.

Mixin für `viewer.MainWindow` — die Methoden laufen auf dem Hauptfenster (`self`) und
nutzen dessen Docks (nav_dock, findings_dock …), `proj_dir`, `summary` und
`_switch_project(x)` (Fenster für ein anderes Projekt öffnen, dieses schließen).
"""
import os
import sys
import glob

from PySide6.QtWidgets import QMessageBox
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QTimer, QUrl

import appinfo
import project_file
import project_open
import settings
from about_dialog import AboutDialog
from loading import LoadingScreen

from paths import REPO
from project_file import REPORTS   # Ordner im xaminer/


def _stage_label(stage):
    """Klartext einer Stufe für die Ampel (Kern + Plugins, check_project.stage_labels)."""
    import check_project
    return check_project.stage_labels().get(stage, stage)


def _cheap_stages():
    """Stufen, die bei jeder Prüfung mitlaufen: alle außer den teuren (Import, Sichten)."""
    import check_project
    return set(check_project.all_stages()) - {"import", "views"}


class ProjectMixin:
    @staticmethod
    def _generated_path(name):
        """Zielpfad für generierte HTML-Berichte. Im Entwicklungsbaum <repo>/docs/generated/
        (gitignored, regenerierbar); in der eingefrorenen EXE liegt das Bundle read-only
        (Program Files/Netzlaufwerk) -> stattdessen in den Benutzerordner (generated/)."""
        if getattr(sys, "frozen", False):
            from partsdb import userdirs
            d = str(userdirs.roaming() / "generated")
        else:
            d = os.path.join(REPO, "docs", "generated")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, name)

    def _open_symbol_library(self):
        """Intern -> Symbolbibliothek: HTML-Übersicht der Symbol-SVGs erzeugen und
        im Browser öffnen (keine Qt-Tabelle, inline-SVG mit Raster-Vorschau)."""
        try:
            import symbol_overview
            path = self._generated_path("circuitxaminer_symbols.html")
            symbol_overview.write(path)
            self._open_local(path)
            self.statusBar().showMessage(f"Symbolbibliothek: {path}")
        except Exception as e:                          # pragma: no cover
            self.statusBar().showMessage(f"Symbolbibliothek-Fehler: {type(e).__name__}: {e}")

    def _open_options(self):
        """Intern -> Einstellungen: Compile-Schalter über die Oberfläche."""
        from options_dialog import OptionsDialog

        def applied(_keys):
            self.view.viewport().update()               # sofort wirksame Zeichen-Schalter
            self.assembly.viewport().update()
        OptionsDialog(self, on_applied=applied).exec()

    def _open_literature(self):
        """Intern -> Literaturverzeichnis: Bestand der Datenblätter/Literatur mit Lampe,
        Download fehlender Dokumente, Datei zuordnen."""
        import literature_dialog
        literature_dialog.open_dialog(self)

    def _open_pinout_fetch(self):
        """Bauteile -> Pinning online holen: Halbleiter des Projekts mit Stand im Puffer,
        Abruf bei EasyEDA/LCSC erst nach Bestätigung, Protokoll je Anfrage."""
        import pinout_fetch_dialog
        pinout_fetch_dialog.open_dialog(self)

    def check_literature(self):
        """Nach dem Öffnen: fehlt Literatur auf diesem Rechner, einmal je Programmlauf
        fragen, ob das Literaturverzeichnis geöffnet werden soll."""
        import literature_dialog
        literature_dialog.check_on_start(self)

    def _open_schema_overview(self):
        """Intern -> Schema-/Typbaum: den gesamten Parts-Grammatikbaum
        (BT-Typen -> Kategorien -> Felder inkl. Vererbung) als einklappbaren
        HTML-Bericht erzeugen und im Browser öffnen."""
        try:
            import partsdb.schema_overview as schema_overview
            path = self._generated_path("circuitxaminer_schema.html")
            schema_overview.write(path)
            self._open_local(path)
            self.statusBar().showMessage(f"Schema-/Typbaum: {path}")
        except Exception as e:                          # pragma: no cover
            self.statusBar().showMessage(f"Schema-Bericht-Fehler: {type(e).__name__}: {e}")

    def _refresh_summary_label(self):
        """Statuszeile rechts: bei sichtbarem BauteilAgent die Kennzahlen der Bauteil-DB,
        sonst die Bilanz der Prüfung aus self.summary."""
        agent = getattr(self, "agent_dock", None)
        if agent is not None and agent.isVisible():
            text = agent.stats_text()
            if text:
                self._summary_lbl.setText(f"  {text}  ")
                return
        s = self.summary or {}
        self._summary_lbl.setText(
            f"  {s.get('n_err',0)} FEHLER  ·  "
            f"{s.get('n_warn',0)} WARNUNG  ·  {s.get('n_import',0)} Import-Warnungen  ")


    def _refresh_state(self):
        """Datenstand neu bewerten und die Ampel setzen (Navigator + Findings-Dock).
        Aufrufen, wann immer sich die Projektdatei geändert haben kann: nach dem
        Speichern, nach einem Lauf, beim Öffnen und beim Zurückkehren ins Fenster
        (die Datei kann auch im Editor bearbeitet worden sein)."""
        if not getattr(self, "proj_dir", None):
            return
        try:
            import check_project
            st = check_project.project_state(self.proj_dir)
        except Exception:                                # Zustand ist Komfort, nie fatal
            return
        self._state = st
        offen = st["stale"] + st["missing"]
        if not offen:
            self._set_nav_state("ok", "Daten aktuell",
                                "Alle Stufen sind auf dem Stand von Schaltplan und "
                                "Projektdatei.")
            self.findings_dock.set_status("ok")
            return
        names = [_stage_label(k) for k in offen]
        gruende = {st["reasons"].get(k) for k in offen} - {None}
        text = names[0] if len(names) == 1 else f"{len(names)} Stufen veraltet"
        self._set_nav_state(
            "stale", f"{text} — aktualisieren",
            "Nicht mehr auf dem Stand: " + ", ".join(names) + "."
            + (" Grund: " + "; ".join(sorted(gruende)) + "." if gruende else "")
            + " Klicken zieht genau diese Stufen nach.")
        self.findings_dock.set_status("stale")           # dieselbe Ampel, zweite Anzeige

    def _update_stale(self):
        """Ampel/Re-Run: GENAU die veralteten Stufen nachziehen. Ist der teure
        CAD-Import dabei, vorher fragen — der dauert deutlich länger als der Rest."""
        try:
            import check_project
        except Exception as e:
            self.statusBar().showMessage(f"Runner nicht verfügbar: {type(e).__name__}: {e}")
            return
        st = getattr(self, "_state", None) or check_project.project_state(self.proj_dir)
        offen = set(st["stale"] + st["missing"]) or {"ex", "checks"}
        if "import" in offen:
            r = QMessageBox.question(
                self, "Schaltplan neu importieren?",
                "Die CAD-Quellen haben sich geändert — der vollständige Import erzeugt "
                "alle Blatt-Zeichnungen neu und dauert entsprechend.\n\n"
                "Jetzt importieren? (Nein = nur Analyse, Sichten und Prüfung)",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if r != QMessageBox.Yes:
                offen.discard("import")
        title = ("Import & Prüfung läuft" if "import" in offen
                 else "Sichten & Prüfung läuft" if "views" in offen else "Prüfung läuft")
        self._run_stages(offen, title)

    def _run_stages(self, stages, title, force=False):
        """Runner mit den genannten Stufen laufen lassen und danach ALLES neu einlesen,
        was davon abhängt (Blattliste, Navigator, Findings, aktuelles Blatt)."""
        import check_project
        self._set_nav_state("running", "läuft …")
        self.findings_dock.set_status("running")
        dlg = LoadingScreen(REPO, mode="task", title=title, parent=self)
        dlg.show()
        dlg.report("Los geht's …", 0.0)

        def cb(msg, frac=None):
            dlg.report(msg, frac)
        try:
            summary = check_project.run(self.proj_dir, progress=cb, force=force,
                                        stages=set(stages) | _cheap_stages())
            self.summary = summary or self.summary
            self._reload_outputs()
            QTimer.singleShot(0, self.check_ex_bom)       # nach dem Fortschrittsdialog
            self.statusBar().showMessage(
                "Aktualisiert: " + ", ".join(_stage_label(k)
                                             for k in (summary or {}).get("stages", []))
                + f"  ·  {self.summary.get('n_err', 0)} FEHLER, "
                  f"{self.summary.get('n_warn', 0)} WARNUNG.")
            QTimer.singleShot(0, self.notify_new_instances)
        except Exception as e:
            self.statusBar().showMessage(f"Aktualisieren fehlgeschlagen: {type(e).__name__}: {e}")
        finally:
            dlg.finish()
            self._refresh_state()

    def notify_new_instances(self):
        """Kurze Meldung, wenn der letzte Lauf neue Konfigurationen angelegt hat
        (Bauteil passt zu einem Factsheet). Einmal je Lauf, danach gelöscht."""
        new = (self.summary or {}).pop("new_instances", None)
        if not new:
            return
        names = ", ".join(f"{n['refdes']} ({n['part']})" for n in new)
        QMessageBox.information(
            self, "Neue Konfigurationen",
            f"Für {len(new)} Bauteil{'e' if len(new) > 1 else ''} gibt es jetzt Wissen "
            f"(Factsheet) — angelegt und geprüft:\n\n{names}\n\n"
            f"Die Betriebsarten stellst du im Konfigurations-Dock ein.")

    def _rerender_all(self):
        """Ansicht -> Neu Rendern: der Holzhammer. Vollständiger Neu-Import (force),
        alle Blatt-SVGs, ExBD-Sichten und Befunde neu — auch wenn nichts veraltet ist.
        Für den Alltag genügt die Ampel im Navigator, die nur das Nötige nachzieht."""
        import check_project
        self._run_stages(set(check_project.all_stages()), "Neu rendern", force=True)

    def _summary_output(self, key, pattern):
        """Pfad zu einer Runner-Ausgabe: bevorzugt aus der Summary (key, absolut
        aufgelöst), sonst die neueste reports/<pattern> nach mtime. None, wenn nichts da."""
        p = self.summary.get(key)
        if p:
            if not os.path.isabs(p):
                p = os.path.join(REPO, p)
            if os.path.exists(p):
                return p
        cands = glob.glob(os.path.join(self.proj_dir, REPORTS, pattern))
        return max(cands, key=os.path.getmtime) if cands else None

    def _report_path(self):
        """Import-/Check-Report (aus Summary, sonst neueste reports/*_report.md)."""
        return self._summary_output("report_path", "*_report.md")

    def _open_report(self):
        rp = self._report_path()
        if rp:
            self._open_local(rp)

    def _open_nachweis(self):
        """Nachweis (Entwicklungs-Doku, nachweis_md) im Standardprogramm öffnen."""
        p = self._summary_output("nachweis_path", "*_nachweis.md")
        if p:
            self._open_local(p)
        else:
            self.statusBar().showMessage(
                "Noch kein Nachweis vorhanden — er entsteht beim nächsten Prüflauf.", 6000)

    def _calcs_path(self):
        """Rechnungen des letzten Laufs (reports/<Projekt>_calcs.json)."""
        return self._summary_output("calcs_path", "*_calcs.json")

    def _findings_path(self):
        """Maschinenlesbare findings.json (aus Summary, sonst neueste reports/*_findings.json)."""
        return self._summary_output("findings_path", "*_findings.json")

    def _show_about(self):
        AboutDialog(self, repo_dir=REPO).exec()

    def _open_compliance(self):
        """Compliance-Kapitel im Standardprogramm öffnen; fehlt es, freundlicher Hinweis."""
        doc = os.path.join(REPO, *appinfo.COMPLIANCE_DOC.split("/"))
        if os.path.isfile(doc):
            self._open_local(doc)
        else:
            self.statusBar().showMessage(
                f"Compliance-Dokument nicht gefunden: {appinfo.COMPLIANCE_DOC}", 6000)

    # ---------------------------------------------------- Projektverwaltung
    def _new_project(self):
        """Assistent 'Neues Projekt': Import-Weg + Eingaben abfragen, Projektdatei
        anlegen und das frische Projekt im neuen Fenster öffnen (voller Lauf)."""
        import new_project
        x = new_project.run_wizard(self)
        if x and project_open.validate_and_repair(x, self):
            settings.push_recent(x)
            self._open_project_window(x)
            self.close()

    def _file_association(self):
        """Dateityp .cix mit dieser App verknüpfen (oder die Verknüpfung entfernen).

        Bewusst KEIN stilles Schreiben in die Registry: der Dialog zeigt zuerst den
        aktuellen Stand und jeden Schlüssel, der geschrieben würde. Es geht nur um
        HKEY_CURRENT_USER — der eigene Benutzer, keine Adminrechte, systemweite
        Zuordnungen bleiben unberührt."""
        import register_filetype as rf
        if not rf.is_supported():
            QMessageBox.information(self, "Nicht verfügbar",
                                    "Die Dateityp-Verknüpfung gibt es nur unter Windows.")
            return
        entries = "\n".join(f"  {k}\n      = {v}" for k, _n, v in rf.planned_entries())
        box = QMessageBox(self)
        box.setWindowTitle(f"{project_file.EXT}-Dateien verknüpfen")
        box.setIcon(QMessageBox.Question)
        box.setText(f"Ein Doppelklick auf eine {project_file.PROJECT_FILE} öffnet dann "
                    f"{appinfo.APP_NAME} mit genau diesem Projekt.\n\n{rf.status_text()}")
        box.setInformativeText("Geschrieben wird ausschließlich unter HKEY_CURRENT_USER "
                               "(nur dein Benutzer, keine Administratorrechte).")
        box.setDetailedText("Diese Einträge werden gesetzt:\n\n" + entries)
        b_reg = box.addButton("Verknüpfen", QMessageBox.AcceptRole)
        b_un = box.addButton("Verknüpfung entfernen", QMessageBox.DestructiveRole)
        box.addButton("Abbrechen", QMessageBox.RejectRole)
        box.setDefaultButton(b_reg)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_reg:
            ok, msg = rf.register()
        elif clicked is b_un:
            ok, msg = rf.unregister()
        else:
            return
        (QMessageBox.information if ok else QMessageBox.warning)(
            self, f"{project_file.EXT}-Verknüpfung", msg)

    def _open_project(self):
        """Anderes Projekt öffnen (Ordner wählen -> validieren/reparieren -> Fenster)."""
        x = project_open.open_project_dialog(self)
        if x and project_open.validate_and_repair(x, self):
            settings.push_recent(x)
            self._open_project_window(x)
            self.close()

    def _open_recent(self, xaminer_dir):
        if not project_file.has_project(xaminer_dir):
            self.statusBar().showMessage(f"Projekt nicht gefunden: {xaminer_dir}", 6000)
            self._rebuild_recent_menu()
            return
        if project_open.validate_and_repair(xaminer_dir, self):
            settings.push_recent(xaminer_dir)
            self._open_project_window(xaminer_dir)
            self.close()

    def _rebuild_recent_menu(self):
        """'Zuletzt geöffnet' aus den Einstellungen füllen (aktuelles Projekt ausgenommen)."""
        self._recent_menu.clear()
        cur = os.path.abspath(self.proj_dir)
        entries = [p for p in settings.recent_projects() if os.path.abspath(p) != cur]
        if not entries:
            self._recent_menu.addAction("(keine)").setEnabled(False)
            return
        for p in entries:
            self._recent_menu.addAction(f"{settings.recent_label(p)}   —   {p}").triggered.connect(
                lambda _=False, x=p: self._open_recent(x))

    def _edit_paths(self):
        """Freie Input-Pfade (EDIF/BOM/Pin-Maps) ändern; danach Projekt neu laden.
        Ist danach ein Input defekt/fehlend und wird nicht repariert -> Projekt schließen."""
        if not project_open.edit_inputs_dialog(self.proj_dir, self):
            return                                         # nichts geändert
        self._manifest_cache = None
        if project_open.validate_and_repair(self.proj_dir, self):
            self._open_project_window(self.proj_dir)  # neu laden (regeneriert bei Bedarf)
        self.close()                                       # altes Fenster zu (bzw. Projekt schließen)

    @staticmethod
    def _open_url(url):
        QDesktopServices.openUrl(QUrl(url))         # gleiche Mechanik wie in BauteilAgent

    @staticmethod
    def _open_local(path):
        """Lokale Datei im Standardprogramm öffnen (Report, generiertes HTML, Doku)."""
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
