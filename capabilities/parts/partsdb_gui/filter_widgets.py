"""Einzelne Filter-Bedienelemente für das dynamische Filterpanel (Stufe 3).

Jedes Widget bildet genau ein Schemafeld ab und weiß, wie es seinen Beitrag zu
einer Suchanfrage liefert - über ``apply_to(where, any_of)``. Die Filterlogik
selbst (Vergleich, Einheiten, NULL-Semantik) bleibt in der headless Engine;
diese Widgets erzeugen nur die Bedingungen und lesen Facetten-Zahlen aus.

Bausteine:
- NumberRangeFilter  : Dual-Range-Slider (linear oder logarithmisch) + Schalter
                       "nur mit Angabe"
- EnumChecklistFilter: Checkbox-Liste mit Trefferzahl je Wert (ODER-Auswahl)
- TextContainsFilter : Volltextfeld (~-Operator) für große Enums/freie Strings
- BoolFilter         : egal / ja / nein
"""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from superqt import QDoubleRangeSlider

# Ab diesem Verhältnis max/min bekommt ein Zahlenfeld eine Log-Skala - Werte,
# die sich über viele Dekaden erstrecken (Ruheströme, Widerstände), sind sonst
# am unteren Ende des Sliders nicht bedienbar.
LOG_SPAN_RATIO = 1000

# Enums mit mehr Werten als das werden zum Textfeld statt zur Checkbox-Liste
# (z.B. package mit >20 Gehäusevarianten).
MAX_CHECKBOX_VALUES = 20


def fmt_num(v) -> str:
    """Zahl kompakt und locale-neutral formatieren (Punkt als Dezimaltrenner)."""
    if v is None:
        return "-"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return f"{v:g}"


class FilterWidget(QGroupBox):
    """Basis: eine gerahmte, betitelte Gruppe mit einem 'changed'-Signal."""

    changed = Signal()

    def __init__(self, field: str, title: str, description: str | None = None, parent=None):
        super().__init__(title, parent)
        self.field = field
        if description:
            self.setToolTip(description)

    def apply_to(self, where: list[str], any_of: dict[str, list]) -> None:
        """Hängt den eigenen Beitrag an die Suchanfrage an (mutiert die Container)."""

    def update_counts(self, facet_entry: dict) -> None:
        """Aktualisiert angezeigte Trefferzahlen (nur Enum/Bool nutzen das)."""

    def reset(self) -> None:
        """Setzt das Bedienelement auf 'kein Filter' zurück."""


class NumberRangeFilter(FilterWidget):
    """Dual-Range-Slider für ein Zahlenfeld, wahlweise mit Log-Skala.

    Die Absolutgrenzen (aus den Facetten) bleiben stabil - sie wandern nicht mit
    der Auswahl mit, damit die Handles nicht springen. Ein Feld gilt erst dann
    als Filter, wenn ein Handle bewegt wurde oder 'nur mit Angabe' aktiv ist -
    sonst würden Bauteile ohne Wert stillschweigend herausfallen."""

    def __init__(self, field, spec, facet, parent=None):
        unit = spec.get("unit")
        title = f"{field} [{unit}]" if unit else field
        super().__init__(field, title, spec.get("description"), parent)

        self.fmin = float(facet["min"])
        self.fmax = float(facet["max"])
        self.log = self.fmin > 0 and self.fmax > 0 and (self.fmax / self.fmin) >= LOG_SPAN_RATIO

        # Sliderraum: im Log-Fall in log10(Wert), sonst direkt der Wert.
        self._lo_pos = math.log10(self.fmin) if self.log else self.fmin
        self._hi_pos = math.log10(self.fmax) if self.log else self.fmax

        layout = QVBoxLayout(self)

        self.slider = QDoubleRangeSlider(Qt.Horizontal)
        if hasattr(self.slider, "setDecimals"):
            self.slider.setDecimals(6)
        self.slider.setRange(self._lo_pos, self._hi_pos)
        self.slider.setValue((self._lo_pos, self._hi_pos))
        self.slider.valueChanged.connect(self._on_slider)
        layout.addWidget(self.slider)

        row = QHBoxLayout()
        self.lo_label = QLabel()
        self.hi_label = QLabel()
        self.hi_label.setAlignment(Qt.AlignRight)
        row.addWidget(self.lo_label)
        row.addStretch(1)
        row.addWidget(self.hi_label)
        layout.addLayout(row)

        self.only_present = QCheckBox("nur mit Angabe")
        self.only_present.setToolTip(
            "Nur Bauteile zeigen, für die dieser Wert bekannt ist. "
            "Ohne Haken bleiben Bauteile ohne Angabe in der Liste, "
            "solange der Regler nicht eingeengt wird."
        )
        self.only_present.toggled.connect(lambda _: self.changed.emit())
        layout.addWidget(self.only_present)

        self._update_labels()

    def _pos_to_value(self, pos: float) -> float:
        return 10 ** pos if self.log else pos

    def _on_slider(self, _value=None) -> None:
        self._update_labels()
        self.changed.emit()

    def _update_labels(self) -> None:
        lo, hi = self.slider.value()
        self.lo_label.setText(f"≥ {fmt_num(self._pos_to_value(lo))}")
        self.hi_label.setText(f"≤ {fmt_num(self._pos_to_value(hi))}")

    def apply_to(self, where, any_of) -> None:
        lo, hi = self.slider.value()
        span = self._hi_pos - self._lo_pos
        eps = span * 1e-6 if span else 0
        narrowed_low = lo - self._lo_pos > eps
        narrowed_high = self._hi_pos - hi > eps

        if narrowed_low:
            where.append(f"{self.field}>={self._pos_to_value(lo):.6g}")
        if narrowed_high:
            where.append(f"{self.field}<={self._pos_to_value(hi):.6g}")
        # 'nur mit Angabe' ohne Einengung: eine Bedingung an der Untergrenze
        # erzwingt einen vorhandenen Wert (fehlende Werte liefern NULL und
        # fallen bei jedem Vergleich heraus).
        if self.only_present.isChecked() and not (narrowed_low or narrowed_high):
            where.append(f"{self.field}>={self.fmin:.6g}")

    def reset(self) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue((self._lo_pos, self._hi_pos))
        self.slider.blockSignals(False)
        self.only_present.setChecked(False)
        self._update_labels()


class EnumChecklistFilter(FilterWidget):
    """Checkbox-Liste je Enum-Wert mit Trefferzahl. Mehrfachauswahl = ODER.

    Der Vergleichsoperator (Gleichheit oder 'enthält' bei Token-Listen) wird
    von der Engine anhand des Feldnamens gewählt - hier wird nur die Auswahl
    als any_of übergeben."""

    def __init__(self, field, spec, facet, parent=None):
        super().__init__(field, field, spec.get("description"), parent)
        self._boxes: dict[str, QCheckBox] = {}

        inner = QWidget()
        inner_layout = QVBoxLayout(inner)
        inner_layout.setContentsMargins(0, 0, 0, 0)
        for value, count in facet["values"]:
            cb = QCheckBox(f"{value} ({count})")
            cb.toggled.connect(lambda _: self.changed.emit())
            self._boxes[str(value)] = cb
            inner_layout.addWidget(cb)

        outer = QVBoxLayout(self)
        # Bei vielen Werten scrollbar halten, damit das Panel nicht überläuft.
        if len(self._boxes) > 8:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setMaximumHeight(200)
            scroll.setWidget(inner)
            outer.addWidget(scroll)
        else:
            outer.addWidget(inner)

    def apply_to(self, where, any_of) -> None:
        selected = [v for v, cb in self._boxes.items() if cb.isChecked()]
        if selected:
            any_of[self.field] = selected

    def update_counts(self, facet_entry: dict) -> None:
        counts = {str(v): c for v, c in facet_entry.get("values", [])}
        for value, cb in self._boxes.items():
            c = counts.get(value, 0)
            cb.setText(f"{value} ({c})")
            # Werte, die im aktuellen Kontext nichts mehr treffen, ausgrauen -
            # aber nie einen bereits gesetzten Haken deaktivieren.
            cb.setEnabled(c > 0 or cb.isChecked())

    def reset(self) -> None:
        for cb in self._boxes.values():
            cb.blockSignals(True)
            cb.setChecked(False)
            cb.blockSignals(False)


class TextContainsFilter(FilterWidget):
    """Volltextfeld (~-Operator) für Felder mit zu vielen Werten für Checkboxen
    (z.B. package) oder freie Strings."""

    def __init__(self, field, spec, parent=None):
        unit = spec.get("unit")
        title = f"{field} [{unit}]" if unit else field
        super().__init__(field, title, spec.get("description"), parent)
        layout = QVBoxLayout(self)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("enthält …")
        self.edit.textChanged.connect(lambda _: self.changed.emit())
        layout.addWidget(self.edit)

    def apply_to(self, where, any_of) -> None:
        text = self.edit.text().strip()
        if text:
            where.append(f"{self.field}~{text}")

    def reset(self) -> None:
        self.edit.blockSignals(True)
        self.edit.clear()
        self.edit.blockSignals(False)


class BoolFilter(FilterWidget):
    """egal / ja / nein für ein boolesches Feld."""

    def __init__(self, field, spec, parent=None):
        super().__init__(field, field, spec.get("description"), parent)
        layout = QVBoxLayout(self)
        self.combo = QComboBox()
        self.combo.addItems(["egal", "ja", "nein"])
        self.combo.currentIndexChanged.connect(lambda _: self.changed.emit())
        layout.addWidget(self.combo)

    def apply_to(self, where, any_of) -> None:
        idx = self.combo.currentIndex()
        if idx == 1:
            where.append(f"{self.field}=1")   # JSON true -> json_extract == 1
        elif idx == 2:
            where.append(f"{self.field}=0")

    def reset(self) -> None:
        self.combo.blockSignals(True)
        self.combo.setCurrentIndex(0)
        self.combo.blockSignals(False)
