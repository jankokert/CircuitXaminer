"""
calc_bind_dialog.py - Dialog „Rechnung anlegen …“: eine Rechenvorlage selbst an Bauteile
binden (Kontextmenü am Bauteil im Schaltplan).

Für Schaltungen, die kein Prüfschritt erkennt: Vorlage wählen, das angeklickte Bauteil
übernimmt die Hauptrolle, die übrigen Rollen belegt der Anwender — Vorschläge zuerst aus
der Nachbarschaft (Bauteile an einem gemeinsamen Netz), passende Bauteilart vorn. Ergebnis:
Kennung `<vorlage>@<RefDes>` und `refs` {Rolle: [RefDes]} für den Block
`calculations.<Kennung>` der Projektdatei. Geschrieben wird im Hauptfenster.

`role_candidates` ist reine Logik (ohne Qt, testbar).
"""
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QVBoxLayout)

from refsort import refdes_key

NONE = "—"

# Rollenkennung (Teil vor „_“) -> Bauteilart im Schaltplan, für die Reihenfolge der Vorschläge
_ROLE_KIND = {"R": "R", "C": "C", "L": "L", "Z": "SEMI", "D": "SEMI", "IC": "IC", "Q": "OSC",
              "SRC": "IC"}


def role_kind(role):
    """Vermutete Bauteilart einer Rolle aus ihrer Kennung (R_top -> R), sonst None."""
    return _ROLE_KIND.get(role.split("_")[0].upper())


def role_candidates(role, comps, neighbors):
    """RefDes-Vorschläge für eine Rolle: Nachbarn vor dem Rest, je passende Bauteilart vor
    anderer, sonst natürlich sortiert. comps: {RefDes: kind}, neighbors: Menge RefDes."""
    want = role_kind(role)
    return sorted(comps, key=lambda rd: (rd not in neighbors, comps[rd] != want,
                                         refdes_key(rd)))


def neighbors_of(l1, refdes):
    """Bauteile, die mit `refdes` ein Netz teilen (ohne Masse-/Versorgungsnetze mit sehr
    vielen Teilnehmern)."""
    out = set()
    for n in l1.get("nets") or []:
        rds = {nd.get("refdes") for nd in n.get("nodes") or []}
        if refdes in rds and len(rds) <= 12:
            out |= rds
    out.discard(refdes)
    return out


class CalcBindDialog(QDialog):
    def __init__(self, refdes, l1, taken=(), parent=None):
        """refdes: angeklicktes Bauteil (Hauptrolle); l1: Blatt des Bauteils; taken:
        Kennungen, die es schon gibt (erkannt oder angelegt)."""
        super().__init__(parent)
        import calcsheet
        self.setWindowTitle(f"Rechnung anlegen · {refdes}")
        self.setMinimumWidth(460)
        self._refdes = refdes
        self._comps = {c["refdes"]: c.get("kind") for c in l1.get("components") or []
                       if c.get("refdes")}
        self._near = neighbors_of(l1, refdes)
        self._taken = set(taken)
        self._specs = [t for t in sorted(calcsheet.templates().values(),
                                         key=lambda t: (t.chapter, t.title)) if t.main]
        lay = QVBoxLayout(self)
        self.tpl = QComboBox()
        for t in self._specs:
            done = f"{t.id}@{refdes}" in self._taken
            self.tpl.addItem(f"{t.chapter} · {t.title}" + (" (schon vorhanden)" if done else ""),
                             t.id)
            if done:
                self.tpl.model().item(self.tpl.count() - 1).setEnabled(False)
        lay.addWidget(QLabel("Vorlage:"))
        lay.addWidget(self.tpl)
        self.form = QFormLayout()
        lay.addLayout(self.form)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: palette(mid)")
        lay.addWidget(self.note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Anlegen")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self._boxes = {}
        self.tpl.currentIndexChanged.connect(self._fill_roles)
        kind = self._comps.get(refdes)                   # Vorlage, deren Hauptrolle passt, vorn
        order = sorted(range(len(self._specs)), key=lambda i: (
            f"{self._specs[i].id}@{refdes}" in self._taken,
            role_kind(self._specs[i].main) != kind))
        first = order[0] if order else 0
        self.tpl.setCurrentIndex(first)
        self._fill_roles()

    def _spec(self):
        return self._specs[self.tpl.currentIndex()] if self._specs else None

    def _fill_roles(self):
        while self.form.rowCount():
            self.form.removeRow(0)
        self._boxes = {}
        spec = self._spec()
        if spec is None:
            return
        for role, label in spec.roles.items():
            box = QComboBox()
            box.setEditable(True)                        # mehrere: „D1, D2“
            if role == spec.main:
                box.addItem(self._refdes)
                box.setEnabled(False)
            else:
                box.addItem(NONE)
                box.addItems([rd for rd in role_candidates(role, self._comps, self._near)
                              if rd != self._refdes])
            self.form.addRow(f"{label} ({role}):", box)
            self._boxes[role] = box
        done = f"{spec.id}@{self._refdes}" in self._taken
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(not done)
        self.note.setText(
            f"Kennung {spec.id}@{self._refdes}. Bauteilwerte kommen aus dem Schaltplan; "
            f"Datenblattwerte und das Soll gibst du in der Rechnung ein und übernimmst sie. "
            f"Vorschläge: Bauteile am selben Netz zuerst.")

    def result_binding(self):
        """(Kennung, refs) der Auswahl; leere Rollen entfallen."""
        spec = self._spec()
        refs = {}
        for role, box in self._boxes.items():
            rds = [x.strip() for x in box.currentText().replace(";", ",").split(",")
                   if x.strip() and x.strip() != NONE]
            if rds:
                refs[role] = rds
        return f"{spec.id}@{self._refdes}", refs
