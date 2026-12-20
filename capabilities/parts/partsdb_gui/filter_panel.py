"""Dynamisches Filterpanel (Stufe 3) - DigiKeys linke Spalte.

Baut aus dem aufgelösten Schema einer Gruppe und deren Facetten die passenden
Bedienelemente auf (Slider, Checkboxen, Textfelder, ja/nein) und fasst deren
Auswahl zu einer Suchanfrage zusammen: (where, any_of) für ``partsdb.query()``.

Die Facetten-Zahlen der Enum-Filter werden nach jeder Auswahl aktualisiert -
faceted search: die Trefferzahl eines Wertes berücksichtigt alle ANDEREN
aktiven Filter, aber nicht die eigene Auswahl des Feldes (sonst zeigte der
gerade abgewählte Nachbarwert fälschlich 0)."""
from __future__ import annotations

import partsdb
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from partsdb_gui.filter_widgets import (
    MAX_CHECKBOX_VALUES,
    BoolFilter,
    EnumChecklistFilter,
    NumberRangeFilter,
    TextContainsFilter,
)

# Spalten, die schon in der Ergebnistabelle stehen bzw. als eigener Filter
# nichts bringen (Einzelwert). Sie bekommen kein Bedienelement im Panel.
SKIP_FIELDS = {"mpn", "manufacturer", "mounting_type"}


class FilterPanel(QWidget):
    """Sammelt die Filterwidgets einer Gruppe und meldet Änderungen gebündelt."""

    filtersChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._category: str | None = None
        self._widgets: list = []

        self._layout = QVBoxLayout(self)
        self._info = QLabel()
        self._info.setWordWrap(True)
        self._layout.addWidget(self._info)

        self.reset_btn = QPushButton("Filter zurücksetzen")
        self.reset_btn.clicked.connect(self.reset)
        self._layout.addWidget(self.reset_btn)

        # Ein Container, dessen Inhalt bei Gruppenwechsel neu aufgebaut wird.
        self._fields_host = QWidget()
        self._fields_layout = QVBoxLayout(self._fields_host)
        self._fields_layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addWidget(self._fields_host)
        self._layout.addStretch(1)

        # Slider feuern viele Ereignisse pro Zug - gebündelt neu suchen.
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(150)
        self._debounce.timeout.connect(self.filtersChanged.emit)

    # -- Aufbau -----------------------------------------------------------
    def build(self, category: str | None) -> None:
        """Baut das Panel für eine Gruppe neu auf (Widgets nach Feldtyp).
        Ohne Gruppe bleibt es leer: Parameter gibt es nur je Gruppe."""
        self._category = category
        self._clear()
        if not category:
            self._info.setText("Keine Gruppe gewählt — Parameterfilter erst nach Wahl einer Gruppe.")
            return

        schema = partsdb.get_schema(category)
        facet = partsdb.facets(category)
        fields = schema.get("fields", {})

        built = 0
        for name, spec in fields.items():
            if name in SKIP_FIELDS:
                continue
            f = facet.get(name)
            if f is None:
                continue
            widget = self._make_widget(name, spec, f)
            if widget is None:
                continue
            widget.changed.connect(self._on_changed)
            self._fields_layout.addWidget(widget)
            self._widgets.append(widget)
            built += 1

        self._info.setText(
            f"Gruppe „{category}“ — {built} Filter. "
            "Fehlende Werte fallen aus der Trefferliste; siehe „nur mit Angabe“. "
            "Generische Library-Teile (kursiv) tragen nur die Kennwerte aus ihrem Namen; "
            "übrige nicht angereicherte Teile stehen nur unter „(alle Gruppen)“."
        )

    def _make_widget(self, name, spec, facet_entry):
        kind = facet_entry.get("kind")
        if kind == "number":
            # Ohne Werte oder ohne Spannweite lässt sich nichts einstellen.
            if not facet_entry.get("count") or facet_entry.get("min") is None:
                return None
            if facet_entry["min"] == facet_entry["max"]:
                return None
            return NumberRangeFilter(name, spec, facet_entry)
        if kind == "boolean":
            if not facet_entry.get("values"):
                return None
            return BoolFilter(name, spec)
        # enum / string
        values = facet_entry.get("values", [])
        if len(values) <= 1:
            return None  # Einzelwert taugt nicht als Filter
        if len(values) > MAX_CHECKBOX_VALUES:
            return TextContainsFilter(name, spec)
        return EnumChecklistFilter(name, spec, facet_entry)

    def _clear(self) -> None:
        for w in self._widgets:
            w.hide()          # ohne Elternteil blitzte ein eben erst eingefügtes Widget auf
            w.deleteLater()
        self._widgets = []

    # -- Auswahl -> Suchanfrage ------------------------------------------
    def current_filters(self) -> tuple[list[str], dict[str, list]]:
        """Die aktuelle Auswahl als (where, any_of) für partsdb.query()."""
        where: list[str] = []
        any_of: dict[str, list] = {}
        for w in self._widgets:
            w.apply_to(where, any_of)
        return where, any_of

    def _on_changed(self) -> None:
        self._debounce.start()

    def reset(self) -> None:
        for w in self._widgets:
            w.reset()
        self.filtersChanged.emit()

    # -- Facetten-Zahlen aktualisieren -----------------------------------
    def refresh_counts(self, availability: dict | None = None) -> None:
        """Aktualisiert die Trefferzahlen der Enum-Filter (faceted).

        Für jeden Enum-Filter werden die Facetten mit allen ANDEREN aktiven
        Filtern berechnet - die eigene Auswahl des Feldes bleibt außen vor.
        `availability` = Lieferbarkeits-Filter des Suchfensters (obsolete/in_stock)."""
        if not self._category:
            return
        base_where, base_any_of = self.current_filters()
        for w in self._widgets:
            if not isinstance(w, EnumChecklistFilter):
                continue
            other = {k: v for k, v in base_any_of.items() if k != w.field}
            try:
                facet = partsdb.facets(self._category, where=base_where, any_of=other,
                                       **(availability or {}))
            except ValueError:
                continue
            entry = facet.get(w.field)
            if entry:
                w.update_counts(entry)
