"""Minimales Qt-Suchfenster für die Bauteildatenbank (Stufe 2).

Kategorie-Auswahl, ein einfaches Filterfeld (CLI-Bedingungssyntax) und eine
sortierbare Ergebnistabelle. Bewusst schlank: das dynamische Filterpanel mit
Slidern und Checkboxen aus facets() ist Stufe 3. Dieses Fenster beweist den
Stack und macht BauteilAgent eigenständig grafisch durchsuchbar.

Architekturregel (siehe gui-konzept.md): kein Datenbankzugriff hier. Alle Daten
kommen ausschließlich über die headless API in ``partsdb`` - dieselbe Sicht,
die später ein Web-Frontend oder der CircuitXaminer-Agent nutzt.
"""
from __future__ import annotations

import re

import partsdb
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDockWidget,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStyle,
    QStyleOptionHeader,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from partsdb_gui.filter_panel import FilterPanel
from partsdb_gui.parts_table_model import PartsSortProxy, PartsTableModel

# Trennzeichen zwischen mehreren Bedingungen im Filterfeld. Semikolon, weil die
# Bedingungen selbst keine Semikolons enthalten (Feld<op>Wert), Werte aber
# durchaus Kommas tragen können (z.B. Enum-Werte).
CONDITION_SEP = ";"
# Eine Angabe ohne Vergleichsoperator ist Freitext: gesucht in MPN ODER
# Artikelnummer (enthält, ohne Groß-/Kleinschreibung), z.B. 'TPS63070' oder '47110004'.
OPERATOR_RE = re.compile(r">=|<=|!=|~|=|>|<")
ALL_GROUPS = "(alle Gruppen)"
# Auswahl Lebenszyklus -> query(obsolete=…)
STATUS_CHOICES = (("alle Status", None), ("nicht obsolet", False), ("nur obsolet", True))
FILTER_TOOLTIP = ("Wird mit den Filtern links UND-verknüpft. Text ohne Operator sucht in "
                  "MPN oder Artikelnummer, sonst feld=wert, feld>=zahl, feld~text "
                  "(auch article_no=…).")


def parse_conditions(text: str) -> tuple[list[str], list[str]]:
    """Experten-Filter -> (where, text) für partsdb.query(): Bedingungen mit Operator
    nach where, Freitext (MPN oder Artikelnummer) nach text."""
    conds = [c.strip() for c in text.split(CONDITION_SEP) if c.strip()]
    return ([c for c in conds if OPERATOR_RE.search(c)],
            [c for c in conds if not OPERATOR_RE.search(c)])


class TwoLineHeader(QHeaderView):
    """Waagerechter Tabellenkopf, der mehrzeilige Titel korrekt VERMISST.

    Qt berechnet die Spaltenbreite eines Kopfes mit '\\n' so, als stünde der Text
    in EINER Zeile (das '\\n' zählt wie ein Leerzeichen) - die Spalte wird dadurch
    unnötig breit, obwohl auf zwei Zeilen gezeichnet wird. Hier wird die Breite so
    bestimmt, wie sie ein einzeiliger Kopf mit der BREITEREN der beiden Zeilen bekäme
    (über den Stil, damit Ränder und Sortierpfeil exakt passen); die zweizeilige
    Höhe von der Basisklasse bleibt erhalten."""

    def sectionSizeFromContents(self, logical_index):
        size = super().sectionSizeFromContents(logical_index)   # Höhe (zwei Zeilen) behalten
        model = self.model()
        text = model.headerData(logical_index, Qt.Horizontal, Qt.DisplayRole) if model else None
        if text and "\n" in str(text):
            fm = self.fontMetrics()
            widest = max(str(text).split("\n"), key=fm.horizontalAdvance)
            opt = QStyleOptionHeader()
            self.initStyleOption(opt)
            opt.section = logical_index
            opt.text = widest
            one = self.style().sizeFromContents(
                QStyle.CT_HeaderSection, opt, fm.size(0, widest), self)
            size.setWidth(one.width())
        return size


class SearchWindow(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("BauteilAgent - Parametersuche")
        self.resize(1100, 650)

        self._row_actions: list[tuple[str, object]] = []   # add_row_action
        self._model = PartsTableModel(self)
        self._proxy = PartsSortProxy(self)
        self._proxy.setSourceModel(self._model)

        self.filter_panel = FilterPanel(self)
        self.filter_panel.filtersChanged.connect(self._run_search)

        self._build_ui()
        self._build_class_index()
        self._populate_class_box()
        self._populate_categories()
        # Gleich suchen (alle Gruppen), damit das Fenster nicht leer startet.
        self._on_category_changed()

    # -- Aufbau -----------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        outer = QVBoxLayout(central)

        controls = QHBoxLayout()
        # Umschalter für das Filter-Panel (links). Bekommt weiter unten die
        # toggleViewAction des Docks als Default-Action -> Beschriftung, Checkzustand
        # und Sichtbarkeit bleiben automatisch synchron. Ersetzt den früheren
        # Ansicht-Menüeintrag.
        self._filter_btn = QToolButton()
        self._filter_btn.setCheckable(True)
        controls.addWidget(self._filter_btn)

        # Typ (grober type, z.B. IC) schränkt die Gruppenliste ein - die ist
        # inzwischen lang. "Alle Typen" zeigt wie bisher jede Gruppe.
        controls.addWidget(QLabel("Typ:"))
        self.class_box = QComboBox()
        self.class_box.setToolTip(
            "Grober Bauteiltyp. Schränkt die Gruppenliste rechts daneben ein."
        )
        self.class_box.currentIndexChanged.connect(self._on_class_changed)
        controls.addWidget(self.class_box)

        controls.addWidget(QLabel("Gruppe:"))
        self.category_box = QComboBox()
        # Alle Gruppen auf einen Blick zeigen, statt sie hinter einem
        # Scrollbalken zu verstecken (Qt zeigt sonst nur ~10 Einträge).
        # combobox-popup: 0 erzwingt das Listen-Popup, das maxVisibleItems
        # respektiert - sonst ignoriert das native Windows-Popup den Wert.
        self.category_box.setMaxVisibleItems(30)
        self.category_box.setStyleSheet("QComboBox { combobox-popup: 0; }")
        self.category_box.currentTextChanged.connect(self._on_category_changed)
        controls.addWidget(self.category_box)

        controls.addWidget(QLabel("Experten-Filter:"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(
            "MPN/Artikelnummer (Teil davon) oder Bedingungen mit ; trennen, z.B. TPS630 ; supply_voltage_max>=24"
        )
        self.filter_edit.setToolTip(FILTER_TOOLTIP)
        self.filter_edit.returnPressed.connect(self._run_search)
        controls.addWidget(self.filter_edit, stretch=1)

        controls.addWidget(QLabel("max:"))
        self.limit_box = QSpinBox()
        self.limit_box.setRange(1, 100000)
        self.limit_box.setValue(500)
        self.limit_box.setToolTip("Höchstzahl angezeigter Treffer")
        controls.addWidget(self.limit_box)

        # Lieferbarkeit (Stand der letzten Lieferstand-Abfrage, Spalten Status/Bestand).
        self.status_box = QComboBox()
        for label, value in STATUS_CHOICES:
            self.status_box.addItem(label, value)
        self.status_box.setToolTip(
            "Lebenszyklus beim Lieferanten (obsolet = Obsolete, Discontinued, Last Time Buy). "
            "Mit Filter fallen Library-Teile ohne MPN weg.")
        self.status_box.currentIndexChanged.connect(self._run_search)
        controls.addWidget(self.status_box)
        self.stock_check = QCheckBox("lieferbar")
        self.stock_check.setToolTip("Nur Bauteile mit Bestand beim Lieferanten (Stand: Spalte "
                                    "Bestand, Datum im Tooltip)")
        self.stock_check.toggled.connect(self._run_search)
        controls.addWidget(self.stock_check)

        self.search_btn = QPushButton("Suchen")
        self.search_btn.clicked.connect(self._run_search)
        controls.addWidget(self.search_btn)

        outer.addLayout(controls)
        self._controls = controls

        self.table = QTableView()
        self.table.setModel(self._proxy)
        self.table.setHorizontalHeader(TwoLineHeader(Qt.Horizontal, self.table))
        # Sortierung selbst steuern (Dreizustand: auf -> ab -> keine), statt Qts
        # eingebautem Zweizustand. setSortingEnabled(False), Klicks fangen wir ab.
        self.table.setSortingEnabled(False)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setAlternatingRowColors(True)
        # Helle Markierung mit dunkler Schrift - der Zellinhalt muss auch in
        # der ausgewählten Zeile gut lesbar bleiben (die Qt-Standardmarkierung
        # verschluckt dunklen Text).
        self.table.setStyleSheet(
            "QTableView { selection-background-color: #cfe3ff; selection-color: #101010; }"
        )
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setStretchLastSection(True)
        # Zweizeilige Köpfe (Name / "in <Einheit> (min|max)"): feste Höhe für zwei
        # Zeilen, links-oben ausgerichtet. Schmalere Kopf-Zeilen => schmalere Spalten.
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignTop)
        hh.setFixedHeight(hh.fontMetrics().height() * 2 + 8)
        # Dreizustands-Sortierung per Kopfklick: aufsteigend -> absteigend ->
        # keine (Ausgangsreihenfolge) -> aufsteigend ...
        hh.setSectionsClickable(True)
        hh.setSortIndicatorShown(True)
        hh.sectionClicked.connect(self._cycle_sort)
        self._sort_col = -1
        self._sort_state = "none"
        self.table.verticalHeader().setVisible(False)
        # Datenblatt/Produktseite öffnen: per Rechtsklick-Menü und Doppelklick.
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.doubleClicked.connect(self._on_double_click)
        outer.addWidget(self.table)

        self.setCentralWidget(central)

        # Linkes Dock: dynamisches Filterpanel (scrollbar, da je nach Gruppe
        # viele Filter). DigiKeys linke Spalte.
        dock = QDockWidget("Filter", self)
        dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.filter_panel)
        scroll.setMinimumWidth(300)
        dock.setWidget(scroll)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self.filter_dock = dock
        # Standard: Filter-Panel aus. Wieder einblendbar über die Ansicht-Aktion
        # (filter_toggle_action) - eingebettet hängt der Viewer sie in SEIN
        # Ansicht-Menü, standalone tut app.py das. Bewusst KEINE eigene Menüleiste
        # hier, damit das eingebettete Fenster keinen Platz an eine Menüzeile verliert.
        dock.hide()
        toggle = dock.toggleViewAction()
        toggle.setText("Filter")
        toggle.setToolTip("Das linke Filter-Panel ein- oder ausblenden")
        self._filter_toggle = toggle
        # Der Toolbar-Button spiegelt die Dock-Aktion (Beschriftung/Checkzustand).
        self._filter_btn.setDefaultAction(toggle)

        # Enter im Filterfeld sucht bereits; F5 als bequemes Neu-Suchen.
        QShortcut(QKeySequence(Qt.Key_F5), self, activated=self._run_search)

        self.statusBar().showMessage("Bereit.  (Doppelklick öffnet das Datenblatt, Rechtsklick für mehr)")
        # Statuszeile bewusst ausgeblendet (Wunsch); die _set_status/_set_error-
        # Aufrufe bleiben im Code erhalten, falls sie später doch nützlich sind.
        self.statusBar().hide()

    # -- Klasse (grober type) filtert die Gruppenliste ------------------
    @staticmethod
    def _class_label(type_name: str) -> str:
        """Anzeigename einer Klasse: 'ic' -> 'IC', sonst kapitalisiert."""
        return "IC" if type_name == "ic" else type_name.capitalize()

    def _build_class_index(self) -> None:
        """Ordnet jeder Gruppe ihren groben 'type' aus dem Schema zu (einmalig)."""
        self._cat_types: dict[str, str] = {}
        for cat in partsdb.list_categories():
            try:
                self._cat_types[cat] = partsdb.get_schema(cat).get("type") or ""
            except Exception:
                self._cat_types[cat] = ""

    def _populate_class_box(self) -> None:
        types = sorted({t for t in self._cat_types.values() if t}, key=self._class_label)
        self.class_box.blockSignals(True)
        self.class_box.clear()
        # userData=None: kein Filter, alle Gruppen (bisheriges Verhalten).
        self.class_box.addItem("Alle Typen", None)
        for t in types:
            self.class_box.addItem(self._class_label(t), t)
        self.class_box.blockSignals(False)

    def _populate_categories(self) -> None:
        """Füllt die Gruppenliste, ggf. auf die gewählte Klasse eingeschränkt."""
        selected = self.class_box.currentData()   # None = alle Klassen
        cats = [c for c in partsdb.list_categories()
                if selected is None or self._cat_types.get(c) == selected]
        self.category_box.blockSignals(True)
        self.category_box.clear()
        # userData=None: keine Gruppe gewählt, gesucht wird über alle (des Typs).
        self.category_box.addItem(ALL_GROUPS, None)
        for c in cats:
            self.category_box.addItem(c, c)
        self.category_box.blockSignals(False)

    def current_category(self) -> str | None:
        """Gewählte Gruppe oder None (alle Gruppen)."""
        return self.category_box.currentData()

    def _on_class_changed(self) -> None:
        """Typ gewechselt: Gruppenliste live kürzen und neu suchen."""
        self._populate_categories()
        self._on_category_changed()

    def _cycle_sort(self, col: int) -> None:
        """Kopfklick schaltet die Sortierung der Spalte im Dreitakt weiter:
        aufsteigend -> absteigend -> keine (Ausgangsreihenfolge)."""
        if col != self._sort_col:
            self._sort_col, self._sort_state = col, "asc"
        elif self._sort_state == "asc":
            self._sort_state = "desc"
        elif self._sort_state == "desc":
            self._sort_state = "none"
        else:
            self._sort_state = "asc"

        header = self.table.horizontalHeader()
        if self._sort_state == "none":
            self._proxy.sort(-1)                    # zurück zur Ausgangsreihenfolge
            header.setSortIndicatorShown(False)
            self._sort_col = -1
        else:
            order = Qt.AscendingOrder if self._sort_state == "asc" else Qt.DescendingOrder
            header.setSortIndicatorShown(True)
            header.setSortIndicator(col, order)     # sichtbarer Pfeil
            self._proxy.sort(col, order)

    # -- Aktionen ---------------------------------------------------------
    def _on_category_changed(self) -> None:
        """Neue Gruppe: Spalten und Filterpanel aus deren Schema aufbauen.

        Der Experten-Filter wird geleert, weil seine Bedingungen zur alten
        Gruppe gehörten und in der neuen zu Feldfehlern führen würden.
        Ohne Gruppe gibt es keine Parameterspalten und kein Filterpanel, dafür
        eine Spalte mit der Gruppe jedes Treffers."""
        category = self.current_category()
        try:
            schema = (partsdb.get_schema(category) if category
                      else {"fields": {"category": {}}})
            # Panel neu aufbauen, ohne dass sein Umbau schon eine Suche auslöst.
            self.filter_panel.blockSignals(True)
            self.filter_panel.build(category)
            self.filter_panel.blockSignals(False)
        except Exception as e:  # defekte/fehlende Schemadatei
            self.filter_panel.blockSignals(False)
            self._set_error(f"Schema für '{category}' nicht ladbar: {e}")
            return
        self._model.set_schema(schema)
        self.filter_edit.blockSignals(True)
        self.filter_edit.clear()
        self.filter_edit.blockSignals(False)
        self._run_search()

    def _run_search(self) -> None:
        category = self.current_category()
        # Panel-Filter und Experten-Filter zusammenführen (alles UND).
        where, any_of = self.filter_panel.current_filters()
        expert, text = parse_conditions(self.filter_edit.text())
        where = where + expert
        try:
            rows = partsdb.query(category=category,
                                 type=None if category else self.class_box.currentData(),
                                 where=where or None, any_of=any_of or None, text=text or None,
                                 include_unlinked=True,
                                 limit=self.limit_box.value(),
                                 **self.availability_filters())
        except ValueError as e:
            # Ungültiges Feld oder ungültiger Operator - Nutzerfehler, am Feld
            # selbst melden (die Statuszeile ist ausgeblendet).
            self.filter_edit.setStyleSheet("QLineEdit { border: 1px solid #b00020; }")
            self.filter_edit.setToolTip(f"Fehler: {e}")
            self._set_error(str(e))
            return
        self.filter_edit.setStyleSheet("")
        self.filter_edit.setToolTip(FILTER_TOOLTIP)
        self._model.set_rows(rows)
        self.table.resizeColumnsToContents()
        n_filters = len(where) + len(text) + sum(len(v) for v in any_of.values())
        self._set_status(f"{len(rows)} Treffer in '{category or ALL_GROUPS}'"
                         + (f" mit {n_filters} Filterbedingung(en)" if n_filters else ""))
        # Trefferzahlen der Enum-Filter an die aktuelle Auswahl anpassen.
        self.filter_panel.refresh_counts(self.availability_filters())

    def availability_filters(self) -> dict:
        """Lieferbarkeits-Filter als Schlüsselwörter für partsdb.query()/facets()."""
        return {"obsolete": self.status_box.currentData(),
                "in_stock": self.stock_check.isChecked()}

    def add_control(self, widget) -> None:
        """Bedienelement des einbettenden Programms rechts an die Steuerzeile hängen
        (z.B. der Knopf „Lieferstand aktualisieren“ des Viewers)."""
        self._controls.addWidget(widget)

    def add_row_action(self, label: str, callback) -> None:
        """Eintrag des einbettenden Programms im Rechtsklick-Menü der Tabelle (z.B.
        „Über DigiKey anreichern“ des Viewers): ``callback(rows)`` bekommt die
        gewählten Treffer-Dicts (die Zeile unter dem Mauszeiger, falls sie nicht zur
        Auswahl gehört)."""
        self._row_actions.append((label, callback))

    def selected_rows(self) -> list[dict]:
        """Treffer-Dicts der gewählten Tabellenzeilen, in Anzeige-Reihenfolge."""
        indexes = sorted(self.table.selectionModel().selectedRows(), key=lambda i: i.row())
        return [r for r in (self._row_for_index(i) for i in indexes) if r is not None]

    def refresh(self) -> None:
        """Mit unveränderten Filtern neu suchen (nach geänderten DB-Daten)."""
        self._run_search()

    # -- Statuszeile ------------------------------------------------------
    def _set_status(self, text: str) -> None:
        self.statusBar().setStyleSheet("")
        self.statusBar().showMessage(text)

    def _set_error(self, text: str) -> None:
        self.statusBar().setStyleSheet("color: #b00020;")
        self.statusBar().showMessage("Fehler: " + text)

    # -- Links öffnen (Datenblatt / Produktseite) -------------------------
    def _row_for_index(self, index) -> dict | None:
        """Das Treffer-Dict hinter einem (Proxy-)Index - oder None."""
        if not index.isValid():
            return None
        source = self._proxy.mapToSource(index)
        return self._model.row_dict(source.row())

    def _open_url(self, url: str, label: str) -> None:
        if not url:
            self._set_status(f"Keine {label}-URL für dieses Bauteil hinterlegt.")
            return
        if QDesktopServices.openUrl(QUrl(url)):
            self._set_status(f"{label} geöffnet: {url}")
        else:
            self._set_error(f"{label} konnte nicht geöffnet werden: {url}")

    def _show_context_menu(self, pos) -> None:
        row = self._row_for_index(self.table.indexAt(pos))
        if row is None:
            return
        datasheet = row.get("datasheet_url")
        product = row.get("product_url")

        menu = QMenu(self)
        act_datasheet = menu.addAction("Datenblatt öffnen")
        act_datasheet.setEnabled(bool(datasheet))
        act_product = menu.addAction("Produktseite öffnen (DigiKey)")
        act_product.setEnabled(bool(product))
        if not datasheet and not product:
            # Kein aktivierbarer Eintrag - dem Nutzer sagen, warum.
            hint = menu.addAction("Keine Links hinterlegt")
            hint.setEnabled(False)
        extra = {}
        if self._row_actions:
            menu.addSeparator()
            for label, callback in self._row_actions:
                extra[menu.addAction(label)] = callback

        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen in extra:
            selected = self.selected_rows()
            extra[chosen](selected if any(r is row for r in selected) else [row])
        elif chosen == act_datasheet:
            self._open_url(datasheet, "Datenblatt")
        elif chosen == act_product:
            self._open_url(product, "Produktseite")

    def _on_double_click(self, index) -> None:
        """Doppelklick öffnet bevorzugt das Datenblatt, sonst die Produktseite."""
        row = self._row_for_index(index)
        if row is None:
            return
        if row.get("datasheet_url"):
            self._open_url(row["datasheet_url"], "Datenblatt")
        elif row.get("product_url"):
            self._open_url(row["product_url"], "Produktseite")
        else:
            self._set_status(f"Für {row.get('mpn', 'dieses Bauteil')} ist keine URL hinterlegt.")
