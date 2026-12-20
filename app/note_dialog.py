"""
note_dialog.py - Kleiner Plaintext-Editor für Note + Rationale einer Modus-Entscheidung.

Öffnet sich per Notizbuch-Icon im Konfigurations-Panel. Erst nur Plaintext; die
Werte landen als echte YAML-Felder (`note`, `rationale`) im Decision-Log.
"""
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QPlainTextEdit,
                               QVBoxLayout)


class NoteDialog(QDialog):
    def __init__(self, title, note, rationale, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Design Intent — {title}")
        self.resize(460, 360)
        lay = QVBoxLayout(self)

        lay.addWidget(QLabel("Note (freie Notiz):"))
        self.note_edit = QPlainTextEdit(note or "")
        lay.addWidget(self.note_edit, 1)

        lay.addWidget(QLabel("Rationale (Begründung der Entscheidung):"))
        self.rat_edit = QPlainTextEdit(rationale or "")
        lay.addWidget(self.rat_edit, 2)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def values(self):
        """(note, rationale) – leere Felder als leerer String."""
        return self.note_edit.toPlainText().strip(), self.rat_edit.toPlainText().strip()
