"""
pinout_dialog.py - Steckerbelegung einrichten: Stecker ↔ Belegungsliste (Excel).

Ein Dialog für beide Wege — Panel „Konfiguration“ bei geöffnetem Projekt und den
Assistenten „Neues Projekt“. Gewählt werden der Stecker, die Excel-Datei, das
Tabellenblatt, die Kopfzeile und die beiden Spalten (Pinnummer, Netzname); die Vorschau
liest die Liste mit demselben Leser wie der Checker (`pinout_table`) und vergleicht die
Pinzahl mit dem Stecker. Gespeichert wird über `pinout_config` in project.cix.

Die Spalten werden als Spaltenkopf gespeichert (robust gegen eingefügte Spalten), bei
leerem oder doppeltem Kopf als Spaltennummer.
"""
import os

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

import paths  # noqa: F401  (Suchpfade: pinout_table, refsort)
import connector_pinout_check
import pinout_config
import pinout_table
from refsort import refdes_key

EXCEL_FILTER = "Excel (*.xlsx *.xlsm);;Alle Dateien (*)"
# Vorbelegung der Spaltenwahl (nur Vorschlag im Dialog, gespeichert wird die Wahl).
_PIN_HEADS = {"pin", "pin-nr", "pin nr", "pinnr", "pin-nr.", "nr", "nr."}
_NET_HINTS = ("netz", "net", "signal")


class PinoutDialog(QDialog):
    """Eine Zuordnung Stecker -> Belegungsliste bearbeiten. `result_value()` nach exec():
    {connector, name, source (absolut, None ohne Liste), sheet, header_row, columns{pin, net,
    function}, standard, supply}."""

    def __init__(self, connectors, start_dir="", initial=None, suggestions=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle("Steckerbelegung")
        self.setMinimumWidth(640)
        self._start = start_dir
        self._conns = {c["refdes"]: c for c in connectors or []}
        ini = initial or {}
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Die Belegung eines Steckers steht in einer Liste (Excel) und ist führend: "
            "je Pin wird das Netz im Schaltplan gegen den Netznamen der Liste geprüft. "
            "Welche Spalten Pin und Netz tragen, legst du hier fest. Kabel, Debug-Stecker "
            "und USB haben eine feste Belegung: dafür genügt die Wahl des Standards.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        lay.addLayout(form)

        self.conn = QComboBox()
        self.conn.setEditable(True)
        for c in connectors or []:
            self.conn.addItem(f"{c['refdes']} — {c.get('part') or ''} ({c['n_pins']} Pins)",
                              c["refdes"])
        if ini.get("connector"):
            i = self.conn.findData(ini["connector"])
            if i >= 0:
                self.conn.setCurrentIndex(i)
            else:
                self.conn.setEditText(ini["connector"])
        form.addRow("Stecker:", self.conn)

        self._standards = connector_pinout_check.load_standards()["standards"]
        self.standard = QComboBox()
        self.standard.addItem("(keiner)", None)
        for sid, s in sorted(self._standards.items(), key=lambda kv: kv[1]["label"]):
            self.standard.addItem(s["label"], sid)
        self.standard.setCurrentIndex(max(0, self.standard.findData(ini.get("standard"))))
        self.supply_in = QCheckBox("Platine wird über diesen Stecker versorgt")
        self.supply_in.setChecked(ini.get("supply") == "input")
        self.supply_in.setToolTip("Sonst darf der Versorgungs-Pin des Steckers nicht in "
                                  "die Platine speisen.")
        self.use_list = QCheckBox("Gegen eine Belegungsliste prüfen")
        self.use_list.setChecked(bool(ini.get("source")))
        form.addRow("Standard:", self.standard)
        form.addRow("", self.supply_in)
        form.addRow("", self.use_list)

        frow = QHBoxLayout()
        self.file = QComboBox()
        self.file.setEditable(True)
        for s in suggestions:
            self.file.addItem(os.path.normpath(s))
        self.file.setEditText(os.path.normpath(ini["source"]) if ini.get("source") else
                              (self.file.itemText(0) if self.file.count() else ""))
        frow.addWidget(self.file, 1)
        b = QPushButton("Wählen …")
        b.clicked.connect(self._choose)
        frow.addWidget(b)
        host = QWidget()
        host.setLayout(frow)
        frow.setContentsMargins(0, 0, 0, 0)
        form.addRow("Belegungsliste:", host)

        self.sheet = QComboBox()
        form.addRow("Tabellenblatt:", self.sheet)
        self.header_row = QSpinBox()
        self.header_row.setRange(1, 100)
        self.header_row.setValue(int(ini.get("header_row") or 1))
        form.addRow("Kopfzeile:", self.header_row)
        self.col_pin = QComboBox()
        self.col_net = QComboBox()
        form.addRow("Spalte Pinnummer:", self.col_pin)
        form.addRow("Spalte Netzname:", self.col_net)
        self.col_fn = QComboBox()
        self.col_fn.setToolTip("Optional: Funktion am Pin (z.B. UART4_RX). Sie sagt einem "
                               "Standard-Stecker, was am anderen Ende der Leitung liegt, "
                               "wenn die MCU auf einer anderen Baugruppe sitzt.")
        form.addRow("Spalte Funktion (optional):", self.col_fn)
        self.name = QLineEdit(ini.get("name") or "")
        self.name.setToolTip("Name der Belegung in der Projektdatei (pinouts:). Mehrere "
                             "Stecker dürfen dieselbe Belegung nutzen.")
        form.addRow("Name der Belegung:", self.name)

        self.preview = QLabel("")
        self.preview.setWordWrap(True)
        lay.addWidget(self.preview)
        self.bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.bb.button(QDialogButtonBox.Ok).setText("Übernehmen")
        self.bb.button(QDialogButtonBox.Cancel).setText("Abbrechen")
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)

        self._ini_cols = ini.get("columns") or {}
        self._ini_sheet = ini.get("sheet")
        self.file.currentTextChanged.connect(lambda _t: self._load_file())
        self.sheet.currentIndexChanged.connect(lambda _i: self._load_header())
        self.header_row.valueChanged.connect(lambda _v: self._load_header())
        self.col_pin.currentIndexChanged.connect(lambda _i: self._update_preview())
        self.col_net.currentIndexChanged.connect(lambda _i: self._update_preview())
        self.conn.currentTextChanged.connect(lambda _t: self._update_preview())
        self.standard.currentIndexChanged.connect(lambda _i: self._update_preview())
        self.use_list.toggled.connect(lambda _on: self._update_preview())
        self._list_widgets = (host, self.sheet, self.header_row, self.col_pin, self.col_net,
                              self.col_fn, self.name)
        self._load_file()

    # ------------------------------------------------------------------ Auswahl
    def _choose(self):
        cur = self.file.currentText().strip()
        start = os.path.dirname(cur) if cur else self._start
        p, _ = QFileDialog.getOpenFileName(self, "Belegungsliste wählen", start, EXCEL_FILTER)
        if p:
            self.file.setEditText(os.path.normpath(p))

    def _path(self):
        return self.file.currentText().strip()

    def _load_file(self):
        info = pinout_table.peek(self._path())
        self.sheet.blockSignals(True)
        self.sheet.clear()
        for s in info["sheets"]:
            self.sheet.addItem(s)
        want = self._ini_sheet if self._ini_sheet in info["sheets"] else info["sheet"]
        if want:
            self.sheet.setCurrentText(want)
        self.sheet.blockSignals(False)
        if not self.name.text().strip() and self._path():
            self.name.setText(pinout_config.name_from_file(self._path()))
        self._load_header()

    def _load_header(self):
        info = pinout_table.peek(self._path(), self.sheet.currentText() or None,
                                 self.header_row.value())
        header = info["header"]
        counts = {}
        for h in header:
            counts[h.casefold()] = counts.get(h.casefold(), 0) + 1
        for cb, role in ((self.col_pin, "pin"), (self.col_net, "net"),
                         (self.col_fn, "function")):
            cb.blockSignals(True)
            cb.clear()
            if role == "function":
                cb.addItem("(keine)", None)
            for i, h in enumerate(header):
                letter = _col_letter(i)
                # gespeichert wird der Kopf, wenn er eindeutig ist, sonst die Nummer
                data = h if h and counts[h.casefold()] == 1 else i + 1
                cb.addItem(f"{letter}: {h}" if h else f"{letter}: (ohne Kopf)", data)
            pick = self._ini_cols.get(role)
            idx = cb.findData(pick) if pick is not None else -1
            if idx < 0:
                idx = _guess(header, role) if role != "function" else 0
            cb.setCurrentIndex(max(0, idx))
            cb.blockSignals(False)
        self._update_preview(info.get("error"))

    def _update_preview(self, error=None):
        sid = self._standard_id()
        std = self._standards.get(sid) or {}
        self.supply_in.setEnabled(any(p["role"] == "supply_out"
                                      for p in (std.get("pins") or {}).values()))
        use_list = self._use_list()
        for w in self._list_widgets:
            w.setEnabled(use_list)
        ok = False
        if not use_list:
            text = f"Standard: {std['label']}, {len(std['pins'])} Pins."
            conn = self._conns.get(self._connector())
            if conn:
                text += f"<br>Stecker {conn['refdes']} hat {conn['n_pins']} Pins im Schaltplan."
            ok = True
        elif error:
            text = error
        elif self.col_pin.count() == 0:
            text = "Kopfzeile ist leer."
        else:
            t = pinout_table.load(self._path(), self._columns(), self.sheet.currentText() or None,
                                  self.header_row.value())
            pins = t["pins"]
            sample = ", ".join(f"{p} → {n}" for p, n in
                               sorted(pins.items(), key=lambda kv: refdes_key(kv[0]))[:6])
            text = f"<b>{len(pins)} Pins</b> mit Netzname gelesen" + (f": {sample} …" if sample else ".")
            n_nc = sum(1 for n in pins.values() if n == pinout_table.NO_CONNECT)
            if n_nc:
                text += f"<br>{n_nc} davon mit „{pinout_table.NO_CONNECT}“: nicht anschließen."
            conn = self._conns.get(self._connector())
            if conn:
                text += f"<br>Stecker {conn['refdes']} hat {conn['n_pins']} Pins im Schaltplan."
            for p in t["problems"]:
                text += f"<br>⚠ {p}"
            ok = bool(pins)
        self.preview.setText(text)
        self.bb.button(QDialogButtonBox.Ok).setEnabled(ok and bool(self._connector()))

    def _connector(self):
        d = self.conn.currentData()
        txt = self.conn.currentText().strip()
        if d and self.conn.itemText(self.conn.currentIndex()) == txt:
            return d
        return txt.split(" ")[0] if txt else ""

    def _standard_id(self):
        return self.standard.currentData()

    def _use_list(self):
        return not self._standard_id() or self.use_list.isChecked()

    def _columns(self):
        out = {"pin": self.col_pin.currentData(), "net": self.col_net.currentData()}
        if self.col_fn.currentData() is not None:
            out["function"] = self.col_fn.currentData()
        return out

    def result_value(self):
        out = {"connector": self._connector()}
        feed = self.supply_in.isEnabled() and self.supply_in.isChecked()
        out.update({"standard": self._standard_id(),
                    "supply": "input" if feed and self._standard_id() else None})
        if self._use_list():
            out.update({"name": self.name.text().strip()
                        or pinout_config.name_from_file(self._path()),
                        "source": os.path.abspath(self._path()),
                        "sheet": self.sheet.currentText(),
                        "header_row": self.header_row.value(), "columns": self._columns()})
        return out


def _col_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _guess(header, role):
    """Vorschlag für die Spaltenwahl (der Nutzer bestätigt ihn)."""
    low = [h.casefold() for h in header]
    if role == "pin":
        return next((i for i, h in enumerate(low) if h in _PIN_HEADS), 0)
    return next((i for i, h in enumerate(low) if any(k in h for k in _NET_HINTS)), -1)
