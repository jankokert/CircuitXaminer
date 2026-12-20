"""Tabellenmodell für die Bauteilsuche.

Kapselt die flachen Ergebnis-Dicts aus ``partsdb.query()`` als Qt-Tabelle.
Bewusst dünn: das Modell hält nur Daten und weiß nichts über die Datenbank -
alles kommt fertig aus der headless Such-API. Die Spalten werden aus dem
aufgelösten Schema der gewählten Gruppe abgeleitet (get_schema), damit die
Tabelle für jede Kategorie die passenden Parameter zeigt (DigiKey-artig).
"""
from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QSortFilterProxyModel
from partsdb.cli import OBSOLETE_STATUSES
from PySide6.QtGui import QBrush, QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

# Warum ein Library-Teil (noch) keine angereicherte MPN hat - aus
# library_parts.match_status (None = noch kein Anreicherungslauf).
UNLINKED_REASONS = {
    None: "nicht angereichert",
    "no_hit": "kein Digikey-Treffer",
    "ambiguous": "mehrdeutig",
    "no_group": "keine passende Gruppe",
}


def unlinked_reason(row: dict) -> str:
    if row.get("generic"):
        return "generisch"
    status = row.get("match_status")
    return UNLINKED_REASONS.get(status, status or UNLINKED_REASONS[None])


def unlinked_tooltip(row: dict) -> str:
    """Was von einem nicht angereicherten Library-Teil bekannt ist."""
    if row.get("generic"):
        lines = ["Generisches Library-Teil ohne MPN — Kennwerte aus dem Library-Namen, "
                 "übrige Felder unbekannt."]
    else:
        lines = [f"Nur Library-Daten ({unlinked_reason(row)}) — Hersteller, Gehäuse und "
                 "Parameter erst nach der Digikey-Anreicherung."]
    for label, key in (("Beschreibung", "description"), ("Wert", "value_raw"),
                       ("Footprint", "footprint"), ("Hinweis", "match_note")):
        if row.get(key):
            lines.append(f"{label}: {row[key]}")
    return "\n".join(lines)

# Feste Spalten, die es in jeder Gruppe gibt und die immer zuerst stehen.
# Sie kommen als eigene Felder aus query() (parts-Spalten bzw. angehängte
# Anzeige-Felder), nicht aus params. article_no/library_ref/partition stammen
# aus library_parts (Artikelnummer, CAD-Symbolname, Partition), von query() je
# MPN angehängt.
LEADING_COLUMNS = ("mpn", "manufacturer", "article_no", "library_ref", "partition", "package",
                   "lifecycle_status", "stock")

# Lesbare Kopfzeilen für Leitspalten, deren Feldname allein zu kryptisch wäre.
# (Andere Leitspalten zeigen ihren Feldnamen unverändert.)
LEADING_HEADERS = {
    "article_no": "Artikelnummer",
    "library_ref": "Library-Referenz",
    "partition": "Partition",
    "lifecycle_status": "Status",
    "stock": "Bestand",
}

# Obsolete Teile: Status-Zelle in dieser Farbe (lesbar hell wie dunkel).
OBSOLETE_COLOR = "#d03030"

# Roh-Einheit (aus dem Schema) -> wissenschaftliches Symbol. TEILSTRING-Ersetzung,
# damit zusammengesetzte Einheiten (ppm/degC, mOhm, kV/us) automatisch mitlaufen -
# kein Doppelpflegen jeder Voll-Einheit.
UNIT_PRETTY = {
    "degC": "°C",
    "Ohm": "Ω",
    "uA": "µA", "uF": "µF", "uH": "µH", "us": "µs",
}

# Qualifizierer-Suffixe eines Feldnamens (…_min/_max/…). Sie wandern aus dem
# Namen (Zeile 1) in die Einheiten-Zeile (Zeile 2) als "(min)"/"(max)".
FIELD_QUALIFIERS = ("min", "max", "typ", "nom", "abs", "rms", "pp", "peak")


def _leading_headers() -> list[str]:
    """Kopfzeilen der Leitspalten (lesbares Label, sonst der Feldname)."""
    return [LEADING_HEADERS.get(c, c) for c in LEADING_COLUMNS]


def _pretty_unit(unit: str) -> str:
    for raw, sym in UNIT_PRETTY.items():
        unit = unit.replace(raw, sym)
    return unit


def pretty_header(name: str, unit: str | None) -> str:
    """Zweizeiliger Spaltenkopf, generisch aus Feldname + Einheit abgeleitet
    (keine zweite Textquelle):

      Zeile 1: Feldname ohne Qualifizierer, Unterstriche als Leerzeichen
      Zeile 2: "in <Einheit>" und/oder "(<Qualifizierer>)"

    z.B. ("operating_temp_max", "degC") -> "operating temp\\nin °C (max)".
    Immer zwei Zeilen (ggf. leere zweite), damit alle Köpfe gleich hoch sind."""
    base, qual = name, None
    for q in FIELD_QUALIFIERS:
        if base.endswith("_" + q):
            base, qual = base[: -(len(q) + 1)], q
            break
    line1 = base.replace("_", " ")
    bits = []
    if unit:
        bits.append(f"in {_pretty_unit(unit)}")
    if qual:
        bits.append(f"({qual})")
    return f"{line1}\n{' '.join(bits)}"

# Sortier-Rolle: liefert den typgerechten Rohwert (Zahl bleibt Zahl), damit
# der Proxy numerisch statt alphabetisch sortiert.
SORT_ROLE = Qt.UserRole + 1


def _format_value(value) -> str:
    """Wandelt einen Rohwert in den Anzeigetext der Zelle."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "ja" if value else "nein"
    if isinstance(value, float):
        # Ganzzahlige Floats ohne Nachkommastellen zeigen (24.0 -> "24").
        if value.is_integer():
            return str(int(value))
        return f"{value:g}"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


class PartsTableModel(QAbstractTableModel):
    """Read-only-Tabelle über einer Liste von query()-Ergebnisdicts."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []
        self._columns: list[str] = list(LEADING_COLUMNS)
        self._headers: list[str] = _leading_headers()


    # -- Aufbau -----------------------------------------------------------
    def set_schema(self, schema: dict) -> None:
        """Legt die Spalten anhand eines aufgelösten Gruppen-Schemas fest.

        Reihenfolge: feste Leitspalten, dann die Schemafelder (mit Einheit im
        Kopf). Muss vor set_rows() aufgerufen werden, wenn sich die Gruppe
        ändert - sonst passen Spalten und Zeilen nicht zusammen."""
        fields = schema.get("fields", {})
        columns = list(LEADING_COLUMNS)
        headers = _leading_headers()
        for name, spec in fields.items():
            if name in columns:
                continue
            columns.append(name)
            headers.append(pretty_header(name, spec.get("unit")))

        self.beginResetModel()
        self._columns = columns
        self._headers = headers
        self._rows = []
        self.endResetModel()

    def set_rows(self, rows: list[dict]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def _cell_value(self, row: dict, field: str):
        """Rohwert einer Zelle - egal ob feste Spalte oder in params."""
        if field in row:
            return row[field]
        return row.get("params", {}).get(field)

    def row_dict(self, source_row: int) -> dict:
        """Das vollständige Treffer-Dict einer Zeile (für Detailansichten)."""
        return self._rows[source_row]

    # -- Qt-Schnittstelle -------------------------------------------------
    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._columns)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid():
            return None
        row, field = self._rows[index.row()], self._columns[index.column()]
        value = self._cell_value(row, field)
        if not row.get("enriched", True):
            # Library-Teil ohne angereicherte MPN: nur Library-Daten bekannt. Die
            # MPN-Zelle sagt, warum; die Zeile steht kursiv/gedämpft.
            if role == Qt.DisplayRole and field == "mpn":
                return f"({unlinked_reason(row)})"
            if role == Qt.FontRole:
                font = QFont()
                font.setItalic(True)
                return font
            if role == Qt.ForegroundRole:
                return QBrush(QApplication.palette().color(QPalette.PlaceholderText))
            if role == Qt.ToolTipRole:
                return unlinked_tooltip(row)
        if field == "stock" and role == Qt.ToolTipRole and row.get("stock_checked"):
            return f"Bestand beim Lieferanten, Stand {row['stock_checked']}"
        if field == "lifecycle_status" and role == Qt.ForegroundRole \
                and str(value or "").lower() in OBSOLETE_STATUSES:
            return QBrush(QColor(OBSOLETE_COLOR))
        if role == Qt.DisplayRole:
            return _format_value(value)
        if role == SORT_ROLE:
            return value
        if role == Qt.TextAlignmentRole and isinstance(value, (int, float)) \
                and not isinstance(value, bool):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def headerData(self, section: int, orientation, role: int = Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            return self._headers[section]
        return section + 1


class PartsSortProxy(QSortFilterProxyModel):
    """Sortier-Proxy, der den typgerechten Rohwert vergleicht und Bauteile
    ohne Wert für die Sortierspalte immer ans Ende stellt.

    Ohne das würden Zahlen als Text sortiert (»100« vor »9«) und fehlende
    Werte je nach Richtung nach vorn wandern - beides irreführend."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        a = self.sourceModel().data(left, SORT_ROLE)
        b = self.sourceModel().data(right, SORT_ROLE)

        # Bauteile ohne Wert für die Sortierspalte sollen immer unten stehen -
        # in beide Richtungen. Qt dreht das lessThan-Ergebnis bei absteigender
        # Sortierung um, deshalb muss die Sortierrichtung hier mitberücksichtigt
        # werden, sonst wandern die fehlenden Werte bei DESC nach oben.
        a_missing = a is None or a == ""
        b_missing = b is None or b == ""
        if a_missing and b_missing:
            return False
        if a_missing != b_missing:
            if self.sortOrder() == Qt.AscendingOrder:
                return b_missing  # der fehlende Wert gilt als "größer" -> unten
            return a_missing      # bei DESC umgekehrt, damit er nach dem Dreh unten bleibt

        # Zahlen numerisch, alles andere per Kleinschreibung vergleichen.
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a < b
        return str(a).lower() < str(b).lower()
