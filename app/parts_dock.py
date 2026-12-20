"""
parts_dock.py - BauteilAgent-Dock (unten): kapselt das wiederverwendete ``SearchWindow``
(BauteilAgent) mit der breiten Parametertabelle. Teilt sich den unteren Bereich mit dem
FindingsDock - es ist immer nur eines von beiden sichtbar (Umschaltung über Ansicht bzw.
die Leiste über dem Navigator). Das Eigenschaften-Panel rechts ist `inspector_dock`.

``SearchWindow`` ist ein QMainWindow; eingebettet muss das Qt::Window-Flag auf
``Qt.Widget`` zurückgesetzt werden, sonst behandelt der Fenstermanager es als
eigenes Fenster. Fehlt der Editable-Install, zeigt der Agent-Dock einen Hinweis
statt abzustürzen; das Eigenschaften-Panel funktioniert davon unabhängig.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDockWidget, QLabel, QMessageBox, QPushButton

import library_generic                           # generische Library-Teile für die Suche
import part_enrich                                # Rechtsklick: über DigiKey anreichern
import partmap
import supplier_dialog                             # Abruf-Fortschritt, Zugangsdaten

_INSTALL_HINT = ("BauteilAgent nicht verfügbar.\n\n"
                 "Editable-Install im venv nachholen:\n"
                 "    .venv\\Scripts\\pip install -e .\\capabilities\\parts[gui]")

class AgentDock(QDockWidget):
    """Unteres Dock: das BauteilAgent-Suchfenster (breite Parametertabelle).

    Das Suchfenster entsteht erst, wenn das Dock gebraucht wird (erstes Zeigen bzw.
    `available()`): es lädt beim Bau die ganze Bauteil-DB in die Tabelle (~0,9 s),
    das Dock ist beim Start aber verborgen."""

    def __init__(self, parent=None):
        super().__init__("BauteilAgent – Parametersuche", parent)
        self.setObjectName("AgentDock")
        self.search = None
        self._built = False

    def showEvent(self, ev):
        self._build()
        super().showEvent(ev)

    def _build(self):
        if self._built:
            return
        self._built = True
        try:
            from partsdb_gui.search_window import SearchWindow
            # Generische Library-Teile nach der aktuellen Konvention einordnen (nur
            # Änderungen, ~0,2 s), damit die Suche sie in ihrer Gruppe zeigt.
            try:
                library_generic.refresh()
            except Exception:
                pass                                     # Suche geht auch ohne
            self.search = SearchWindow(self)             # QMainWindow ...
            self.search.setWindowFlags(Qt.Widget)        # ... als eingebettetes Widget
            btn = QPushButton("Lieferstand aktualisieren")
            btn.setToolTip("Bestand und Lebenszyklus (obsolet) aller Library-Bauteile mit MPN "
                           "beim Lieferanten abfragen — wie die Kalkulation der Stückliste, "
                           "mit deren Zwischenspeicher. Strg+Klick: Zwischenspeicher übergehen.")
            btn.clicked.connect(self._refresh_availability)
            self.search.add_control(btn)
            self.search.add_row_action("Über DigiKey anreichern", self._enrich_rows)
            self.setWidget(self.search)
        except Exception as e:                           # Extra fehlt / Importfehler
            lbl = QLabel(_INSTALL_HINT + f"\n\n({type(e).__name__}: {e})")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setWordWrap(True)
            lbl.setMargin(16)
            self.setWidget(lbl)

    def stats_text(self) -> str:
        """Kennzahlen der Bauteil-DB für die Statuszeile (leer, wenn nicht lesbar)."""
        try:
            from partsdb import cli as partsdb_cli
            st = partsdb_cli.db_stats()
        except Exception:
            return ""
        if not st:
            return ""
        def n(x):
            return f"{x:,}".replace(",", ".")
        return (f"Bauteil-DB: {n(st['parts'])} Bauteile in {st['categories']} Gruppen"
                f"  ·  Library: {n(st['library'])} Teile, {n(st['linked'])} mit MPN")

    def available(self) -> bool:
        self._build()
        return self.search is not None

    def _refresh_availability(self):
        """Lieferstand der Library-Bauteile holen (availability.refresh_library), die
        Suche neu laden und das Ergebnis melden. Strg+Klick übergeht den Zwischenspeicher."""
        import availability
        from partsdb.config import CredentialsMissing
        refresh = bool(QApplication.keyboardModifiers() & Qt.ControlModifier)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        progress = supplier_dialog.FetchProgress(self, "Lieferstand abrufen")
        try:
            res = availability.refresh_library(refresh=refresh, progress=progress)
        except CredentialsMissing as e:
            progress.close()
            supplier_dialog.credentials_missing(self, "Lieferstand", e)
            return
        except Exception as e:
            progress.close()
            QMessageBox.critical(self, "Lieferstand", f"Abruf fehlgeschlagen:\n{e}")
            return
        progress.close()
        self.search.refresh()
        QMessageBox.information(self, "Lieferstand", "\n".join(availability.summary(res)))

    def _enrich_rows(self, rows):
        """Rechtsklick „Über DigiKey anreichern“: Zeilen mit MPN direkt; Library-Teile
        ohne MPN fragen je Zeile eine MPN ab (Vorschlag aus Library-Referenz/Wert) und
        werden danach mit ihr verknüpft."""
        jobs = []
        for row in rows:
            if row.get("mpn"):
                jobs.append({"mpn": row["mpn"]})
                continue
            name = row.get("library_ref")
            cands = part_enrich.ask_mpn(self.window(), f"Library-Teil „{name}“",
                                        part_enrich.candidates(name, row.get("value_raw"),
                                                               row.get("customer")))
            if cands:
                jobs.append({"candidates": cands, "what": name, "library_part": {
                    "part_name": name, "partition": row.get("partition"),
                    "customer": row.get("customer")}})
        part_enrich.start(self.window(), jobs, on_done=lambda _res: self.refresh())

    def refresh(self):
        """Suche mit unveränderten Filtern neu laden, falls der Agent schon gebaut ist."""
        if self.search is not None:
            self.search.refresh()

    def prefill_for(self, comp) -> str:
        """Kategorie/MPN best-effort aus dem Bauteil vorbelegen und suchen.
        Gibt eine kurze Status-Meldung zurück."""
        if not self.available():
            return "BauteilAgent nicht installiert."
        row, cat, generic = partmap.resolve_part(comp)
        box = self.search.category_box
        if cat and box.findText(cat) != -1:
            box.setCurrentText(cat)                      # löst Kategorie-Suche aus (leert Filter)
        if row:                                          # exakter Treffer -> auf mpn filtern
            self.search.filter_edit.setText(f"mpn~{row['mpn']}")
            self.search.search_btn.click()
            return f"BauteilAgent: {row['mpn']} ({cat})"
        if generic:                                      # generisch -> Kennwerte als Filter
            conds = generic.get("conditions") or []
            self.search.filter_edit.setText(" ; ".join(conds))
            self.search.search_btn.click()
            return f"BauteilAgent: generisch '{cat}' — Filter aus Kennwerten gesetzt"
        self.search.filter_edit.clear()
        if cat:
            self.search.search_btn.click()
            return f"BauteilAgent: Gruppe '{cat}' (kein exakter Treffer)"
        return f"BauteilAgent: keine Gruppe zu {comp.get('refdes')} erkannt"
