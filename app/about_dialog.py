"""
about_dialog.py - "Über CircuitXaminer" (Hilfe-Menü).

Zeigt Autor, Version, Lizenz und die Kurzfassung des Compliance-Leitprinzips.
Alle inhaltlichen Angaben kommen aus appinfo.py (eine Quelle der Wahrheit); der
Knopf "Compliance & Leitprinzipien" öffnet das vollständige Kapitel im
Standardprogramm für Markdown.
"""
import os

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QFrame, QDialogButtonBox)
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtCore import Qt, QUrl

import appinfo
from loading import render_icon


class AboutDialog(QDialog):
    """Modaler Info-Dialog. `repo_dir` = Wurzel, unter der die Doku liegt
    (für den Compliance-Knopf); None blendet den Knopf aus."""

    def __init__(self, parent=None, repo_dir=None):
        super().__init__(parent)
        self.setWindowTitle(f"Über {appinfo.APP_NAME}")
        self.setModal(True)
        self.setMinimumWidth(460)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(10)

        # Kopf: App-Icon + Name (groß) + Version daneben. Icon scharf aus dem Vektor
        # (render_icon, DPI-abhängig) — nicht aus der 16px-.ico hochskaliert.
        head = QHBoxLayout()
        head.setSpacing(14)
        badge = QLabel()
        pm = render_icon(52)
        if not pm.isNull():
            badge.setPixmap(pm)
            head.addWidget(badge, 0, Qt.AlignVCenter)
        name = QLabel(appinfo.APP_NAME)
        nf = QFont()
        nf.setPointSize(20)
        nf.setWeight(QFont.DemiBold)
        name.setFont(nf)
        ver = QLabel(f"Version {appinfo.VERSION}")
        ver.setStyleSheet("color: palette(mid);")
        head.addWidget(name)
        head.addStretch(1)
        head.addWidget(ver, 0, Qt.AlignBottom)
        lay.addLayout(head)

        tagline = QLabel(appinfo.TAGLINE)
        tagline.setWordWrap(True)
        tagline.setStyleSheet("color: palette(mid);")
        lay.addWidget(tagline)

        lay.addWidget(self._rule())

        desc = QLabel(appinfo.DESCRIPTION)
        desc.setWordWrap(True)
        lay.addWidget(desc)

        meta = QLabel(f"<b>Build:</b> {appinfo.VERSION_FULL}<br>"
                      f"<b>Autor:</b> {appinfo.AUTHOR}<br>"
                      f"<b>Lizenz:</b> {appinfo.LICENSE}")
        meta.setWordWrap(True)
        meta.setTextFormat(Qt.RichText)
        lay.addWidget(meta)

        # Urheberschaft & kostenfreie Bereitstellung (geistiges Eigentum).
        own = QLabel(appinfo.OWNERSHIP)
        own.setWordWrap(True)
        own.setStyleSheet("color: palette(mid);")
        lay.addWidget(own)

        lay.addWidget(self._rule())

        # Compliance-Kurzfassung, optisch abgesetzt.
        comp_title = QLabel("Compliance-Leitprinzip")
        ctf = QFont()
        ctf.setWeight(QFont.DemiBold)
        comp_title.setFont(ctf)
        lay.addWidget(comp_title)

        comp = QLabel(appinfo.COMPLIANCE_SHORT)
        comp.setWordWrap(True)
        comp.setStyleSheet(
            "background: palette(alternate-base);"
            "border-radius: 6px; padding: 10px 12px;")
        lay.addWidget(comp)

        # Lizenz-Kurzfassung (öffentliche Fassung), gleich abgesetzt wie die Compliance.
        if appinfo.LICENSE_SUMMARY:
            lic_title = QLabel("Lizenz")
            lic_title.setFont(ctf)
            lay.addWidget(lic_title)
            lic = QLabel(appinfo.LICENSE_SUMMARY)
            lic.setWordWrap(True)
            lic.setStyleSheet(
                "background: palette(alternate-base);"
                "border-radius: 6px; padding: 10px 12px;")
            lay.addWidget(lic)

        lay.addSpacing(4)

        # Knöpfe: Was ist neu (CHANGELOG) + Compliance-Doku öffnen + Schließen.
        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)

        self._changelog_path = self._doc_in(repo_dir, appinfo.CHANGELOG_DOC)
        if self._changelog_path:
            new_btn = QPushButton("Was ist neu")
            new_btn.clicked.connect(lambda: self._open(self._changelog_path))
            btns.addButton(new_btn, QDialogButtonBox.ActionRole)

        self._license_path = (self._doc_in(repo_dir, appinfo.LICENSE_DOC)
                              if appinfo.LICENSE_SUMMARY else None)
        if self._license_path:
            lic_btn = QPushButton("Lizenz öffnen")
            lic_btn.clicked.connect(self._show_license)
            btns.addButton(lic_btn, QDialogButtonBox.ActionRole)

        self._doc_path = self._doc_in(repo_dir, appinfo.COMPLIANCE_DOC)
        if self._doc_path:
            open_btn = QPushButton("Compliance && Leitprinzipien öffnen")
            open_btn.clicked.connect(self._open_doc)
            btns.addButton(open_btn, QDialogButtonBox.ActionRole)
        lay.addWidget(btns)

    @staticmethod
    def _doc_in(repo_dir, rel):
        """Absoluter Pfad zu einer Doku unter repo_dir, falls vorhanden - sonst None."""
        if not repo_dir:
            return None
        cand = os.path.join(repo_dir, *rel.split("/"))
        return cand if os.path.isfile(cand) else None

    @staticmethod
    def _open(path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _rule(self):
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        return line

    def _show_license(self):
        """Volltext der Lizenz im Programm zeigen — die Datei LICENSE hat keine Endung,
        Windows wüsste nicht, womit es sie öffnen soll."""
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QDialog, QPlainTextEdit, QVBoxLayout
        with open(self._license_path, encoding="utf-8") as fh:
            text = fh.read()
        dlg = QDialog(self)
        dlg.setWindowTitle("Lizenz — GNU General Public License v3.0")
        dlg.resize(720, 640)
        v = QVBoxLayout(dlg)
        view = QPlainTextEdit(text)
        view.setReadOnly(True)
        view.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        v.addWidget(view)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        dlg.exec()

    def _open_doc(self):
        if self._doc_path:
            self._open(self._doc_path)
