"""
date_field.py - das EINE Datumsfeld der App: Eingabe mit Kalender (Klappkalender).

Jede Datumseingabe der Oberfläche läuft hierüber — nie ein freies Textfeld für ein Datum:

    f = DateField(optional=True)           # Formular
    f.set_iso("2027-03-01"); f.iso()        # gespeichert wird ISO (JJJJ-MM-TT), "" = leer
    table.setItemDelegateForColumn(c, DateDelegate(optional=True))   # Tabellenspalte

Angezeigt wird TT.MM.JJJJ. Ein optionales Feld darf leer sein („–“): Entf/Rücktaste
leert es, der Kalender öffnet dann beim heutigen Tag.
"""
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QDateEdit, QStyledItemDelegate

DISPLAY = "dd.MM.yyyy"                      # Anzeige
STORE = "yyyy-MM-dd"                        # gespeichert (ISO)
_EMPTY = QDate(1900, 1, 1)                  # Platzhalter für „leer“ (optional)


def to_display(iso):
    """ISO-Text → TT.MM.JJJJ; Unlesbares bleibt, wie es ist."""
    d = QDate.fromString(str(iso or ""), STORE)
    return d.toString(DISPLAY) if d.isValid() else str(iso or "")


class DateField(QDateEdit):
    def __init__(self, optional=False, parent=None):
        super().__init__(parent)
        self.optional = optional
        self.setCalendarPopup(True)
        self.setDisplayFormat(DISPLAY)
        if optional:
            self.setMinimumDate(_EMPTY)
            self.setSpecialValueText("–")
            self.setDate(_EMPTY)
            self.setToolTip("Datum (Kalender öffnen mit dem Pfeil, Entf = leer)")
        else:
            self.setDate(QDate.currentDate())

    def is_empty(self):
        return self.optional and self.date() == _EMPTY

    def iso(self):
        return "" if self.is_empty() else self.date().toString(STORE)

    def set_iso(self, text):
        """ISO-Text setzen; leer/unlesbar → leer (optional) bzw. heute."""
        d = QDate.fromString(str(text or ""), STORE)
        self.setDate(d if d.isValid() else (_EMPTY if self.optional else QDate.currentDate()))

    def clear_date(self):
        if self.optional:
            self.setDate(_EMPTY)

    def keyPressEvent(self, event):
        if self.optional and event.key() in (Qt.Key_Delete, Qt.Key_Backspace) \
                and (self.is_empty() or self.lineEdit().selectedText() == self.text()):
            self.clear_date()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if self.is_empty():                       # Kalender beim heutigen Tag öffnen
            self.setDate(QDate.currentDate())
        super().mousePressEvent(event)


class DateDelegate(QStyledItemDelegate):
    """Tabellenspalte mit Datum: Zelle hält ISO-Text, zeigt TT.MM.JJJJ, bearbeitet mit
    DateField (Kalender)."""

    def __init__(self, optional=True, parent=None):
        super().__init__(parent)
        self.optional = optional

    def displayText(self, value, locale):
        return to_display(value)

    def createEditor(self, parent, option, index):
        return DateField(self.optional, parent)

    def setEditorData(self, editor, index):
        editor.set_iso(index.data(Qt.EditRole))

    def setModelData(self, editor, model, index):
        model.setData(index, editor.iso(), Qt.EditRole)
