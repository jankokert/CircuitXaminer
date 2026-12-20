"""
supplier_dialog.py - Dialog „Lieferanten-Zugänge“ (Bauteile-Menü, Stücklisten-Dialog).

Pflegt die API-Zugangsdaten der Lieferanten (Digikey; Nexar/Octopart nur mit `SHOW_NEXAR`) je Benutzer:
%APPDATA%\\CircuitXaminer\\credentials.json, gelesen und geschrieben über
`partsdb.config`. Dieselben Daten nutzen die Kalkulation (Preise) und die Anreicherung der
Bauteil-DB. Die Datei liegt außerhalb von Repo und Projekt; die Secrets stehen dort im
Klartext (wie zuvor in der Entwickler-Datei), im Dialog verdeckt.

Dazu die gemeinsamen Bausteine eines Abrufs bei den Lieferanten (Kalkulation der
Stückliste, Lieferstand der Library): `FetchProgress` und `credentials_missing`.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGroupBox, QLabel, QLineEdit, QMessageBox, QProgressDialog,
                               QVBoxLayout)

from partsdb import config

# Abschnitt „Nexar / Octopart“ zeigen. Aus, solange die Abfrage über Nexar nicht
# angebunden ist; vorhandene Zugangsdaten bleiben beim Speichern erhalten.
SHOW_NEXAR = False


class SupplierDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Lieferanten-Zugänge")
        self.setMinimumWidth(520)
        try:
            self.data = config.load_credentials()
        except config.CredentialsMissing as e:
            QMessageBox.warning(self, "Lieferanten-Zugänge", str(e))
            self.data = {}
        lay = QVBoxLayout(self)

        dk = self.data.get("digikey") or {}
        box = QGroupBox("Digikey (Product Information V4)")
        form = QFormLayout(box)
        self.dk_id = QLineEdit(dk.get("client_id") or "")
        self.dk_secret = self._secret(dk.get("client_secret"))
        self.dk_env = QComboBox()
        for env in config.API_HOSTS:
            self.dk_env.addItem(env, env)
        self.dk_env.setCurrentIndex(max(0, self.dk_env.findData(dk.get("environment"))))
        form.addRow("Client-ID:", self.dk_id)
        form.addRow("Client-Secret:", self.dk_secret)
        form.addRow("Umgebung:", self.dk_env)
        lay.addWidget(box)

        if SHOW_NEXAR:
            nx = self.data.get("nexar") or {}
            box = QGroupBox("Nexar / Octopart")
            form = QFormLayout(box)
            self.nx_id = QLineEdit(nx.get("client_id") or "")
            self.nx_secret = self._secret(nx.get("client_secret"))
            form.addRow("Client-ID:", self.nx_id)
            form.addRow("Client-Secret:", self.nx_secret)
            note = QLabel("Octopart wird über die Nexar-API abgefragt (ein Zugang für beide). "
                          "Die Preisabfrage über Nexar ist noch nicht angebunden; die "
                          "Zugangsdaten werden bereits gespeichert.")
            note.setWordWrap(True)
            note.setStyleSheet("color:palette(mid)")
            form.addRow(note)
            lay.addWidget(box)

        where = QLabel(f"Gespeichert je Benutzer in {config.credentials_path()}")
        where.setWordWrap(True)
        where.setStyleSheet("color:palette(mid)")
        lay.addWidget(where)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    @staticmethod
    def _secret(value):
        e = QLineEdit(value or "")
        e.setEchoMode(QLineEdit.Password)
        return e

    def _save(self):
        data = dict(self.data)
        data["digikey"] = {"client_id": self.dk_id.text(), "client_secret": self.dk_secret.text(),
                           "environment": self.dk_env.currentData()}
        if not (self.dk_id.text().strip() or self.dk_secret.text().strip()):
            data["digikey"] = {}                     # ohne Zugang auch keine Umgebung merken
        if SHOW_NEXAR:
            data["nexar"] = {"client_id": self.nx_id.text(),
                             "client_secret": self.nx_secret.text()}
        try:
            config.save_credentials(data)
        except OSError as e:
            QMessageBox.critical(self, "Lieferanten-Zugänge", f"Speichern fehlgeschlagen:\n{e}")
            return
        self.accept()


def open_dialog(parent):
    return SupplierDialog(parent).exec()


def credentials_missing(parent, title, error):
    """Zugangsdaten fehlen/ungültig: melden und den Dialog „Zugänge …“ anbieten."""
    box = QMessageBox(QMessageBox.Warning, title, str(error), parent=parent)
    b_access = box.addButton("Zugänge …", QMessageBox.AcceptRole)
    box.addButton(QMessageBox.Close)
    box.exec()
    if box.clickedButton() is b_access:
        open_dialog(parent)


class FetchProgress:
    """Fortschritt eines Abrufs bei den Lieferanten (`progress(i, n, Text)` von
    price_sources): der Dialog erscheint erst, wenn wirklich abgerufen wird (aus dem
    Zwischenspeicher geht es ohne); „Abbrechen“ beendet den Abruf. Erwartet einen
    gesetzten Wartecursor (QApplication.setOverrideCursor) und nimmt ihn zurück."""

    def __init__(self, parent, title):
        self.parent, self.title, self.dialog = parent, title, None

    def __call__(self, i, n, text):
        if self.dialog is None:
            QApplication.restoreOverrideCursor()
            self.dialog = QProgressDialog("", "Abbrechen", 0, n, self.parent)
            self.dialog.setWindowTitle(self.title)
            self.dialog.setWindowModality(Qt.WindowModal)
            self.dialog.setMinimumDuration(0)
            self.dialog.setMinimumWidth(380)
        self.dialog.setMaximum(n)
        self.dialog.setLabelText(text)
        self.dialog.setValue(i)
        QApplication.processEvents()
        return not self.dialog.wasCanceled()

    def close(self):
        if self.dialog is None:
            QApplication.restoreOverrideCursor()
        else:
            self.dialog.close()
