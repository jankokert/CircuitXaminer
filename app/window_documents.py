"""
window_documents.py - Mixin des Hauptfensters: Dokumente des Projekts.

Ein Projekt verknüpft Dokumente des Literatur-Katalogs im Block `documents:` seiner
Projektdatei (`capabilities/literature/projectdocs.py`). Der Navigator zeigt sie unter
„Dokumente“ mit je einem Knoten je PDF-Seite; ein Klick zeigt die Seite im Betrachter
(pdf_panel.py), der als dritte Seite in der zentralen Fläche sitzt.

Sprünge:
  - „Im Original zeigen“ (Kontextmenü am Bauteil im Schaltplan und im Bestückungsplan):
    RefDes in den Dokumenten suchen, Seite zeigen, Fundstelle markieren.
  - Mitlaufen: ist der Betrachter gezeigt, folgt die Markierung der Bauteilauswahl
    (Bestückungsplan im eigenen Fenster, Suchfeld); beim Öffnen einer Seite wird die
    aktuelle Auswahl markiert, wenn sie dort steht.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QProgressDialog

import doclibrary
import docfetch
import project_file
import project_yaml
import projectdocs
from pdf_panel import PdfPanel


class DocumentsMixin:
    def _init_documents(self):
        """Betrachter in die zentrale Fläche (nach `_init_central`)."""
        self.doc_panel = PdfPanel()
        self.doc_panel.page_changed.connect(self.nav_dock_select_page)
        self.doc_panel.search_requested.connect(self._search_in_document)
        self.doc_panel.external_requested.connect(
            lambda: self.doc_panel.path and self._open_local(self.doc_panel.path))
        self.central.addWidget(self.doc_panel)
        self.view.selection_changed.connect(lambda *_: self._follow_in_document())

    def _document_shown(self):
        return self.central.currentWidget() is self.doc_panel

    def _project_documents(self):
        return projectdocs.resolve(self._manifest(), page_count=projectdocs.page_count)

    def nav_dock_select_page(self, key, page):
        self.nav_dock.select_document_page(key, page)

    # ------------------------------------------------------------ Seite zeigen
    def _open_document(self, key, page=0, mark=True):
        """Dokument `key` auf Seite `page` zeigen; `mark`: die aktuelle Auswahl dort
        markieren, wenn sie auf dieser Seite steht."""
        entry = next((e for e in self._project_documents() if e["key"] == key), None)
        if entry is None or not entry["path"]:
            self.statusBar().showMessage(
                f"{key}: " + ("nicht im Literatur-Katalog." if entry is None or not entry["known"]
                              else "noch nicht geladen — Rechtsklick ▸ Herunterladen."))
            return False
        self.central.setCurrentWidget(self.doc_panel)     # erst zeigen, dann einpassen
        if not self.doc_panel.open(key, entry["path"], entry["label"], page):
            self.statusBar().showMessage(f"{entry['label']}: PDF nicht lesbar.")
            return False
        self.statusBar().showMessage(f"{entry['label']}  ·  Seite {self.doc_panel.page + 1}")
        if mark:
            self._follow_in_document(switch_page=False)
        return True

    # ------------------------------------------------------------ Bauteil im Original
    def _comp_words(self, comp):
        """(RefDes, Grundname) eines Bauteils so, wie er im Original steht: der Name aus
        dem CAD (vor dem Zusammenfassen von Steckern), sonst der RefDes."""
        comp = comp or {}
        return (comp.get("refdes_cad") or comp.get("refdes"),
                comp.get("refdes_base_cad") or comp.get("refdes_base"))

    def _documents_searchable(self):
        return bool(projectdocs.searchable(self._project_documents()))

    def _show_in_original(self, comp):
        """Kontextmenü „Im Original zeigen“: Seite mit dem Bauteil zeigen und markieren."""
        refdes, base = self._comp_words(comp)
        hit = projectdocs.find_refdes(self._project_documents(), refdes, base)
        if not hit:
            self.statusBar().showMessage(f"{refdes}: in den Dokumenten nicht gefunden.")
            return
        entry, page, rects = hit
        if self._open_document(entry["key"], page, mark=False):
            self.doc_panel.mark(rects)
            self.statusBar().showMessage(
                f"{refdes} → {entry['label']}, Seite {page + 1}")

    def _follow_in_document(self, switch_page=True, comps=None):
        """Mitlaufen: Auswahl (`comps`, sonst die des Schaltplans) im gezeigten Dokument
        markieren. `switch_page`: steht das Bauteil auf einer anderen Seite desselben
        Dokuments, dorthin wechseln."""
        if not self._document_shown() or not self.doc_panel.key:
            return
        comps = self.view.selected_comps() if comps is None else comps
        if not comps:
            self.doc_panel.mark([], reveal=False)
            return
        entry = next((e for e in self._project_documents()
                      if e["key"] == self.doc_panel.key and e["path"]), None)
        if entry is None:
            return
        refdes, base = self._comp_words(comps[0])
        hit = projectdocs.find_refdes([entry], refdes, base)
        if not hit:
            self.doc_panel.mark([], reveal=False)
            self.statusBar().showMessage(f"{refdes}: nicht in {entry['label']}.")
            return
        _e, page, rects = hit
        if page != self.doc_panel.page:
            if not switch_page:
                self.doc_panel.mark([], reveal=False)
                return
            self.doc_panel.show_page(page)
        self.doc_panel.mark(rects)
        self.statusBar().showMessage(f"{refdes} → {entry['label']}, Seite {page + 1}")

    def _search_in_document(self, text):
        """Suchfeld des Betrachters: RefDes erst im gezeigten Dokument, dann in allen."""
        entries = self._project_documents()
        cur = [e for e in entries if e["key"] == self.doc_panel.key]
        comp = self.index.component(text) or self.index.component(text.upper())
        refdes, base = self._comp_words(comp) if comp else (text, None)
        hit = (projectdocs.find_refdes(cur, refdes, base)
               or projectdocs.find_refdes(entries, refdes, base))
        if not hit:
            self.statusBar().showMessage(f"{text}: in den Dokumenten nicht gefunden.")
            return
        entry, page, rects = hit
        if entry["key"] != self.doc_panel.key:
            self.doc_panel.open(entry["key"], entry["path"], entry["label"], page)
        else:
            self.doc_panel.show_page(page)
        self.doc_panel.mark(rects)
        self.statusBar().showMessage(f"{refdes} → {entry['label']}, Seite {page + 1}")

    # ------------------------------------------------------------ Kontextmenü im Navigator
    def _on_documents_menu(self, key, global_pos):
        """Rechtsklick auf „Dokumente“ (`key` leer) bzw. auf ein Dokument."""
        menu = QMenu(self)
        act_link = menu.addAction("Dokument verknüpfen …")
        acts = {}
        if key:
            entry = next((e for e in self._project_documents() if e["key"] == key), None)
            menu.addSeparator()
            if entry and entry["path"]:
                acts[menu.addAction("Anzeigen")] = "show"
                acts[menu.addAction("Im Standardprogramm öffnen")] = "external"
            elif entry and entry["known"]:
                act = menu.addAction("Herunterladen")
                act.setEnabled(bool(entry["url"]))
                acts[act] = "fetch"
            acts[menu.addAction("Verknüpfung entfernen")] = "unlink"
        chosen = menu.exec(global_pos)
        if chosen is act_link:
            self._link_document()
        elif acts.get(chosen) == "show":
            self._open_document(key)
        elif acts.get(chosen) == "external":
            self._open_local(entry["path"])
        elif acts.get(chosen) == "fetch":
            self._fetch_document(key)
        elif acts.get(chosen) == "unlink":
            self._unlink_document(key)

    def _manifest_file(self):
        return project_file.manifest_path(self.proj_dir)

    def _documents_changed(self):
        self._manifest_cache = None
        self.nav_dock.load(self.proj_dir, self.summary, bool(self.index.layout))

    def _link_document(self):
        """Katalog-Eintrag wählen und an `documents:` der Projektdatei anhängen.
        Projektunterlagen (Schaltplan, Bestückungsplan) stehen oben in der Liste."""
        catalog = doclibrary.load_catalog()
        have = set(projectdocs.keys(self._manifest()))
        rank = {t: i for i, t in enumerate(projectdocs.SEARCH_TYPES)}
        keys = sorted((k for k in catalog if k not in have),
                      key=lambda k: (rank.get(catalog[k].get("type"), len(rank)),
                                     projectdocs.label(k, catalog[k]).lower()))
        if not keys:
            self.statusBar().showMessage("Alle Dokumente des Katalogs sind schon verknüpft.")
            return
        items = [f"{projectdocs.label(k, catalog[k])}  [{k}]" for k in keys]
        choice, ok = QInputDialog.getItem(
            self, "Dokument verknüpfen",
            "Dokument aus dem Literatur-Katalog (neue Einträge: knowledge/documents.yaml):",
            items, 0, False)
        if not ok:
            return
        key = keys[items.index(choice)]
        project_yaml.append_list_item(self._manifest_file(), [projectdocs.KEY], key)
        self._documents_changed()
        self.statusBar().showMessage(f"{projectdocs.label(key, catalog[key])} verknüpft.")

    def _unlink_document(self, key):
        raw = [str(k).strip() for k in self._manifest().get(projectdocs.KEY) or []]
        if key not in raw:
            return
        project_yaml.remove_list_item(self._manifest_file(), [projectdocs.KEY], raw.index(key))
        if self.doc_panel.key == key and self._document_shown():
            self._show_sheet(self.index.main_page(self.nav_dock.main_page()))
        self._documents_changed()
        self.statusBar().showMessage(f"{key}: Verknüpfung entfernt (die Datei bleibt).")

    def _fetch_document(self, key):
        """Dokument in die Bibliothek laden (mit Fortschritt, abbrechbar)."""
        doc = doclibrary.load_catalog().get(key)
        if not doc:
            return
        dlg = QProgressDialog(f"{projectdocs.label(key, doc)} wird geladen …", "Abbrechen",
                              0, 0, self)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(300)

        def progress(done, total):
            if total:
                dlg.setMaximum(total)
                dlg.setValue(done)
            QApplication.processEvents()

        try:
            res = docfetch.fetch(doc, progress=progress, cancelled=dlg.wasCanceled)
        finally:
            dlg.close()
        if res["status"] == docfetch.OK:
            self._documents_changed()
            self._open_document(key)
        else:
            self.statusBar().showMessage(f"{projectdocs.label(key, doc)}: {res['status']} "
                                         f"— {res['message']}")
