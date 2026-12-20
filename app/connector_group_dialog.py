"""
connector_group_dialog.py - „Stecker aus Einzel-Pins“ bestätigen (Tabelle + Dialog).

Die Tabelle zeigt die Vorschläge (connector_groups.candidates): je Zeile der künftige
Stecker (kleinster RefDes), die Mitglieder als Bereich, Pinzahl, Blatt und Part. Angehakt
= bestätigt; vorab angehakt sind bestätigte Gruppen und Treffer der Library-Konvention
(`single_pin_connector_parts`). Die Mitglieder sind editierbar — so lässt sich eine Lücke
bewusst überbrücken („X3-X7“, der fehlende Pin bleibt leer). Dieselbe Tabelle nutzt der
Assistent „Neues Projekt“ als eigene Seite.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout)

import paths  # noqa: F401  (Suchpfade: connector_groups)
import connector_groups as cg

INTRO = ("Manche Libraries legen einen Stecker als viele einpolige Bauteile an (z.B. je "
         "Kontakt ein Klemmpad X1 … X144). Angehakte Gruppen werden zu EINEM Stecker: "
         "kleinster RefDes = Stecker, Pin = RefDes-Nummer − Basis + 1 (X5 in der Gruppe X3 "
         "wird X3.3). Die CAD-Bezeichnung bleibt am Pin sichtbar. Mitglieder per "
         "Doppelklick ändern, z.B. um eine Lücke zu überbrücken.")


class GroupTable(QTreeWidget):
    COLS = ["Stecker", "Mitglieder", "Pins", "Blatt", "Part"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderLabels(self.COLS)
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QTreeWidget.NoEditTriggers)  # nur die Mitglieder, per Doppelklick
        self.itemChanged.connect(self._changed)

    def set_rows(self, proposals):
        self.blockSignals(True)
        self.clear()
        for p in proposals or []:
            it = QTreeWidgetItem(["", cg.format_members(p["members"]), "", p.get("sheet") or "",
                                  p.get("part") or ""])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
            it.setCheckState(0, Qt.Checked if p.get("preselected") else Qt.Unchecked)
            it.setData(0, Qt.UserRole, p.get("sheet"))
            self.addTopLevelItem(it)
            self._refresh(it)
        self.blockSignals(False)
        for c in range(len(self.COLS)):
            self.resizeColumnToContents(c)

    def mouseDoubleClickEvent(self, ev):
        it = self.itemAt(ev.position().toPoint())
        col = self.columnAt(int(ev.position().x()))
        if it is not None and col == 1:
            self.editItem(it, 1)
            return
        super().mouseDoubleClickEvent(ev)

    def _refresh(self, it):
        try:
            members = cg.parse_members(it.text(1))
            base = min(members, key=lambda m: cg.split_ref(m)[1]) if members else ""
            it.setText(0, base)
            it.setText(2, str(cg.pin_of(base, max(members, key=lambda m: cg.split_ref(m)[1])))
                       if members else "0")
            it.setToolTip(1, ", ".join(f"{m} → {base}.{cg.pin_of(base, m)}" for m in members[:12])
                          + (" …" if len(members) > 12 else ""))
        except ValueError as e:
            it.setText(0, "?")
            it.setText(2, "")
            it.setToolTip(1, str(e))

    def _changed(self, it, col):
        if col == 1:
            self.blockSignals(True)
            self._refresh(it)
            self.blockSignals(False)

    def checked_rows(self):
        """Angehakte, lesbare Zeilen [{members, sheet}]."""
        out = []
        for i in range(self.topLevelItemCount()):
            it = self.topLevelItem(i)
            if it.checkState(0) != Qt.Checked:
                continue
            try:
                cg.parse_members(it.text(1))
            except ValueError:
                continue
            out.append({"members": it.text(1), "sheet": it.data(0, Qt.UserRole)})
        return out


class GroupDialog(QDialog):
    """Für ein bestehendes Projekt (Projekt-Pfade ändern …)."""

    def __init__(self, proposals, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Stecker aus Einzel-Pins")
        self.setMinimumSize(720, 360)
        lay = QVBoxLayout(self)
        lab = QLabel(INTRO)
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self.table = GroupTable()
        self.table.set_rows(proposals)
        lay.addWidget(self.table, 1)
        if not proposals:
            lay.addWidget(QLabel("Keine einpoligen Stecker gefunden, die sich gruppieren ließen."))
        note = QLabel("Verweise auf die betroffenen RefDes (Ex-Interfaces, Steckerbelegung, "
                      "Ex-BOM) werden beim Übernehmen mit umbenannt; danach wird neu importiert.")
        note.setWordWrap(True)
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Übernehmen")
        bb.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
