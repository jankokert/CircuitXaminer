"""
options_dialog.py - Dialog „Einstellungen“ (Menü Intern): die Compile-Schalter aus
app/options.py über die Oberfläche.

Dasselbe Property-Grid wie das Panel „Eigenschaften“ (property_grid): je Gruppe ein
zuklappbarer Abschnitt, je Schalter eine Zeile mit passendem Eingabefeld (Häkchen, Zahl,
Auswahl, Text), Tooltip mit Hilfetext, Fundstelle und Standard; „Standard“ setzt eine
Zeile zurück, geänderte Zeilen sind fett (`Field.default`). Übernommen wird erst mit OK
bzw. „Übernehmen“: `options.set` wirkt sofort im laufenden Programm, gespeichert werden
nur die Abweichungen vom Standard (`settings.save_options`). Schalter mit Neuaufbau
wirken erst beim nächsten Import.
"""
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout)

from inspector_model import Field, Group, Target
import options
import settings
from property_grid import PropertyGrid

EDITABLE = (bool, int, float, str)      # andere Typen (Dict …) nur im Code
STORE = "options"                       # Ablage der Zeilen: der Schalter `options.set`


def _tooltip(opt) -> str:
    parts = [opt.help, f"Standard: {opt.default!r}", f"Fundstelle: {opt.module}.{opt.path}"]
    if opt.rebuild:
        parts.append("Wirkt erst nach dem nächsten Import.")
    return "\n".join(parts)


def option_field(o, values) -> Field:
    """Zeile eines Schalters; `values` = aktuelle Werte (fehlt der Schlüssel: Modul hier
    nicht ladbar)."""
    label = o.label + ("  (Import)" if o.rebuild else "")
    if o.key not in values or o.type not in EDITABLE:
        return Field(label, "— nur im Code —" if o.key in values else "— hier nicht geladen —",
                     tip=_tooltip(o))
    if o.type is bool:
        kind = "bool"
    elif o.choices:
        kind = "enum"
    else:
        kind = {int: "int", float: "float"}.get(o.type, "text")
    return Field(label, values[o.key], kind=kind,
                 options=tuple(str(c) for c in o.choices or ()), tip=_tooltip(o),
                 hint="leer = None" if kind in ("int", "float") and o.default is None else "",
                 target=Target(STORE, (o.key,)), default=o.default)


def option_groups(values) -> tuple:
    """Abschnitte der Einstellungen: je Gruppe der Schalter in Verzeichnis-Reihenfolge."""
    by_group = {}
    for o in options.OPTIONS:
        by_group.setdefault(o.group, []).append(option_field(o, values))
    return tuple(Group(f"options.{g}", g, tuple(fs)) for g, fs in by_group.items())


class OptionsDialog(QDialog):
    """`on_applied(geänderte Schlüssel)` wird nach jedem Übernehmen aufgerufen."""

    def __init__(self, parent=None, on_applied=None):
        super().__init__(parent)
        self.setWindowTitle("Einstellungen")
        self.resize(820, 640)
        self.on_applied = on_applied
        self.values = {}                                 # key -> Wert
        for o in options.OPTIONS:
            try:
                self.values[o.key] = options.get(o.key)
            except Exception:                            # Modul hier nicht ladbar
                pass
        self.applied = dict(self.values)

        lay = QVBoxLayout(self)
        intro = QLabel("Interne Schalter der Programmteile. Geänderte Werte sind fett; "
                       "„(Import)“ wirkt erst beim nächsten Import. Gespeichert wird je "
                       "Benutzer; Konsole und Regressionslauf nutzen immer den Standard.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.grid = PropertyGrid()
        self.grid.search.setPlaceholderText("Suchen (Name, Hilfetext, Fundstelle) …")
        self.grid.tree.setHeaderLabels(["Einstellung", "Wert", ""])
        self.grid.tree.setColumnWidth(0, 470)            # Bezeichnungen sind lang
        groups = option_groups(self.values)
        self.fields = {f.target.path[0]: f for g in groups for f in g.fields if f.target}
        self.values = {k: v for k, v in self.values.items() if k in self.fields}
        self.grid.set_groups(groups)
        self.grid.edited.connect(self._changed)
        lay.addWidget(self.grid, 1)

        bar = QHBoxLayout()
        b_all = QPushButton("Alle auf Standard")
        b_all.clicked.connect(self.grid.reset_all)
        bar.addWidget(b_all)
        bar.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel
                              | QDialogButtonBox.Apply)
        bb.button(QDialogButtonBox.Ok).setText("OK")
        bb.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        bb.button(QDialogButtonBox.Apply).setText("Übernehmen")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.Apply).clicked.connect(self.apply)
        bar.addWidget(bb)
        lay.addLayout(bar)

    def _changed(self, field, value):
        key = field.target.path[0]
        if value is None and options.BY_KEY[key].type is str:
            value = ""                                   # leeres Textfeld = leerer Text
        self.values[key] = value

    # ------------------------------------------------------------ Übernehmen
    def apply(self):
        changed = [k for k, v in self.values.items() if v != self.applied.get(k)]
        for key in changed:
            try:
                self.values[key] = options.set(key, self.values[key])
                self.grid.set_value(self.fields[key], self.values[key], notify=False)
            except (TypeError, ValueError) as e:
                QMessageBox.warning(self, "Einstellungen",
                                    f"{options.BY_KEY[key].label}: Wert ungültig ({e}).")
                return False
        self.applied = dict(self.values)
        saved = settings.load_options()                  # hier nicht ladbare bleiben stehen
        saved = {k: v for k, v in saved.items() if k not in self.values}
        saved.update(options.deviations(self.values))
        settings.save_options(saved)
        if any(options.BY_KEY[k].rebuild for k in changed):
            QMessageBox.information(self, "Einstellungen",
                                    "Einige Änderungen wirken erst beim nächsten Import "
                                    "(Projekt neu laden).")
        if changed and self.on_applied:
            self.on_applied(changed)
        return True

    def _ok(self):
        if self.apply():
            self.accept()
