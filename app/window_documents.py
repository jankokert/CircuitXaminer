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
  - Fundstelle zeigen (`show_source`): eine Quelle {cite, at, quote} aus Factsheet,
    Befund oder Rechnung — Datenblatt aus dem Literatur-Katalog im selben Betrachter
    öffnen (Schlüssel `lit:<cite>`), Stelle suchen (`citations.locate`), Seite zeigen und
    markieren. Fehlt die PDF, fragt die App, ob sie sie laden soll.
  - „Zurück“ (Werkzeugleiste des Betrachters): wieder die Ansicht davor (Schaltplan bzw.
    Bestückungsplan) — etwa nach einer Fundstelle aus dem Dock „Rechnung“.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QMessageBox, QProgressDialog

import bibliography
import citations
import doclibrary
import docfetch
import project_file
import project_yaml
import projectdocs
from pdf_panel import PdfPanel


LIT_PREFIX = "lit:"            # Schlüssel eines Katalog-Dokuments im Betrachter


def _size_text(size):
    """Byte -> „2,7 MB“."""
    if not size:
        return ""
    mb = int(size) / 1e6
    return (f"{mb:.1f} MB" if mb >= 1 else f"{int(size) // 1000} kB").replace(".", ",")


class DocumentsMixin:
    def _init_documents(self):
        """Betrachter in die zentrale Fläche (nach `_init_central`)."""
        self.doc_panel = PdfPanel()
        self.doc_panel.page_changed.connect(self.nav_dock_select_page)
        self.doc_panel.search_requested.connect(self._search_in_document)
        self.doc_panel.external_requested.connect(
            lambda: self.doc_panel.path and self._open_local(self.doc_panel.path))
        self.doc_panel.back_requested.connect(self._leave_document)
        self.central.addWidget(self.doc_panel)
        self._doc_return = None            # Ansicht vor dem Betrachter (für „Zurück“)
        self.view.selection_changed.connect(lambda *_: self._follow_in_document())

    def _document_shown(self):
        return self.central.currentWidget() is self.doc_panel

    def _show_document_panel(self):
        """Betrachter in die zentrale Fläche; die Ansicht davor merkt sich „Zurück“."""
        cur = self.central.currentWidget()
        if cur is not self.doc_panel:
            self._doc_return = cur
        self.central.setCurrentWidget(self.doc_panel)

    def _leave_document(self):
        """„Zurück“: die Ansicht vor dem Betrachter wieder zeigen (Schaltplan bzw.
        Bestückungsplan); sitzt der Plan inzwischen im eigenen Fenster, den Schaltplan."""
        back = self._doc_return
        if back is None or back is self.doc_panel or self.central.indexOf(back) < 0:
            back = self.view
        self.central.setCurrentWidget(back)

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
        self._show_document_panel()                       # erst zeigen, dann einpassen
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
        if (not self._document_shown() or not self.doc_panel.key
                or self.doc_panel.key.startswith(LIT_PREFIX)):   # Datenblatt: Fundstelle bleibt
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
        """Projekt-Dokument laden (Navigator ▸ Herunterladen) und zeigen."""
        doc = doclibrary.load_catalog().get(key)
        if doc and self._download(key, doc):
            self._documents_changed()
            self._open_document(key)

    def _download(self, key, doc):
        """Dokument in die Bibliothek laden (mit Fortschritt, abbrechbar) -> True bei Erfolg."""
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
            return True
        self.statusBar().showMessage(f"{projectdocs.label(key, doc)}: {res['status']} "
                                     f"— {res['message']}")
        return False

    # ------------------------------------------------------------ Fundstelle zeigen
    def show_source(self, src):
        """Quelle {cite, at: {page, table|figure|section …}, quote} im internen Betrachter:
        Datenblatt öffnen, Stelle suchen, Seite zeigen und markieren; Ergebnis in der
        Statuszeile. Fehlt die PDF: nachfragen und laden. -> True, wenn das Dokument
        gezeigt wird."""
        src = src or {}
        cite = src.get("cite")
        catalog = bibliography.load_documents()
        doc = catalog.get(cite) if cite else None
        if not doc:
            self.statusBar().showMessage(
                f"{cite}: nicht im Literatur-Katalog (knowledge/documents.yaml)." if cite
                else "Quelle ohne Zitierschlüssel — nichts zu öffnen.")
            return False
        name = projectdocs.label(cite, doc)
        path = doclibrary.local_path(doc)
        if not path:
            if not self._offer_download(cite, doc):
                return False
            path = doclibrary.local_path(doc)
            if not path:
                return False
        offset = doc.get("page_offset", 0) or 0
        key = LIT_PREFIX + cite
        guess = citations.pdf_index(src.get("at"), offset)
        if guess is None:                                 # ohne Seite: bleiben bzw. Seite 1
            guess = self.doc_panel.page if self.doc_panel.key == key else 0
        self._show_document_panel()                       # erst zeigen, dann einpassen
        if not self.doc_panel.open(key, path, name, guess):
            self.statusBar().showMessage(f"{name}: PDF nicht lesbar.")
            return False
        if not src.get("at") and not src.get("quote"):    # nur das Dokument (Bauteil-Menü)
            self.doc_panel.mark([], reveal=False)
            self.statusBar().showMessage(name)
            return True
        pdf = self.doc_panel.document()
        cache = getattr(self, "_cite_cache", None)
        if not cache or cache[0] is not pdf:              # gelesene Seiten je offener PDF
            cache = self._cite_cache = (pdf, {})
        res = citations.locate(pdf, src, offset, cache[1])
        if res["page_index"] is not None:
            self.doc_panel.show_page(res["page_index"])
        self.doc_panel.mark(res["rects"], reveal=bool(res["rects"]))
        if not res["rects"]:
            self.doc_panel.view.fit()
        self.statusBar().showMessage(
            f"{bibliography.source_label(src, catalog)} — {citations.describe(res)}")
        return True

    def _offer_download(self, cite, doc):
        """Fehlende PDF: „Dokument X (2,7 MB) laden?“ -> geladen? Ohne Online-Quelle nur
        eine Meldung, wo die Datei hingehört."""
        name = projectdocs.label(cite, doc)
        if not doclibrary.online_url(doc):
            where = doclibrary.expected_path(doc)
            QMessageBox.information(
                self, "Dokument fehlt",
                f"{name} liegt nicht in der Bibliothek und hat keine Online-Quelle."
                + (f"\n\nErwartet unter:\n{where}" if where else ""))
            return False
        size = _size_text((doc.get("pdf") or {}).get("size"))
        ask = QMessageBox.question(
            self, "Dokument laden",
            f"{name}{f' ({size})' if size else ''} ist noch nicht in der Bibliothek.\n\n"
            f"Jetzt laden?", QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        return ask == QMessageBox.Yes and self._download(cite, doc)
