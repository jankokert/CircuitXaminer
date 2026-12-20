"""
bom_dialog.py - Dialog „Stückliste exportieren“ (Datei-Menü).

Oben die Art: Summenstückliste, Einzelstückliste oder Kalkulation. Sie steuert die
Reiter darunter:

  Spalten      Auswahl + Reihenfolge per Ziehen, eigene Spalten aus Schaltplan-Attributen.
               Stückliste und Kalkulation haben je ihre eigene Auswahl (Preset); beim
               Wechsel der Art wechselt die Liste.
  Optionen     nicht bestückte Teile, Prüfung der Artikelnummern, Bezeichner je Zeile,
               Ausnahmen, Sortierung, Variante, Vorlage, Ausgabedatei als Formel mit
               Platzhaltern wie <Kunde>, <SCH-Version> (je Art eine eigene Datei).
  Kalkulation  Zielstückzahl, Lieferanten, Losgrößen der Staffelspalten, Pauschalpreis
               für generische Bauteile, Preise neu abrufen (nur bei Art Kalkulation).

Die Projektdaten im Kopf (Kunde, Projekt, Schaltplan-Version …) stehen unter
Projekt-Konfiguration (`project_info:`). „Erzeugen“ speichert die Einstellungen in
project.cix (`bom:`, Kalkulation darunter in `calculation:`) und schreibt die Excel-Datei;
„Stückliste erneut erzeugen“ wiederholt das ohne Dialog.
"""

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QRadioButton, QSpinBox, QTabWidget, QVBoxLayout,
                               QWidget)

import bom
import bom_export
import project_info
import supplier_dialog
from partsdb.config import CredentialsMissing
from project_open import _store_path

ROLE = Qt.UserRole                     # Spalten-Eintrag (Katalog-Schlüssel oder dict)
MODES = (("sum", "Summenstückliste"), ("single", "Einzelstückliste"),
         (bom.CALC, "Kalkulation"))
# Spalten, die die Kalkulation je Lieferant auffächert: Zusatz in der Spaltenliste
PRICE_HINTS = {"price:unit": "je Lieferant, bei der Zielstückzahl",
               "price:breaks": "je Lieferant und Losgröße"}


class BomDialog(QDialog):
    def __init__(self, proj_dir, parent=None):
        super().__init__(parent)
        self.proj_dir = proj_dir
        self.setWindowTitle("Stückliste exportieren")
        self.setMinimumWidth(600)
        self.proj = bom_export.project(proj_dir)
        self.catalog = bom_export.catalog()
        self.cfg = bom.config(self.proj["manifest"].get(bom_export.BOM_BLOCK))
        self.comps = bom_export.components(proj_dir)
        calc = self.cfg["calculation"]
        # Stückliste und Kalkulation führen Spalten und Ausgabedatei getrennt
        self.calc = self.cfg["mode"] == bom.CALC
        self._columns_of = {False: self.cfg.get("columns"), True: calc.get("columns")}
        self._output_of = {False: self.cfg.get("output") or bom_export.DEFAULT_OUTPUT,
                           True: calc.get("output") or bom_export.DEFAULT_CALC_OUTPUT}

        lay = QVBoxLayout(self)
        self.mode = QButtonGroup(self)
        box = QHBoxLayout()
        box.addWidget(QLabel("Art:"))
        for key, text in MODES:
            rb = QRadioButton(text)
            rb.setProperty("mode", key)
            rb.setChecked(self.cfg["mode"] == key)
            self.mode.addButton(rb)
            box.addWidget(rb)
        box.addStretch(1)
        lay.addLayout(box)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._columns_tab(), "Spalten")
        self.tabs.addTab(self._options_tab(), "Optionen")
        self.tabs.addTab(self._calc_tab(), "Kalkulation")
        lay.addWidget(self.tabs)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.btn_run = bb.addButton("Erzeugen", QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self._run)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.mode.buttonToggled.connect(self._mode_changed)
        self._apply_mode()

    # ------------------------------------------------------------ Art
    def _mode_changed(self, _button, checked):
        """Art gewechselt: Spalten und Ausgabe der bisherigen Art merken, die der neuen
        zeigen."""
        if not checked:
            return
        calc = self.mode.checkedButton().property("mode") == bom.CALC
        if calc != self.calc:
            self._columns_of[self.calc] = self._columns()
            self._output_of[self.calc] = self.output.text().strip()
            self.calc = calc
            self._fill_columns(self._columns_of[calc])
            self.output.setText(self._output_of[calc] or self._default_output())
        self._apply_mode()

    def _apply_mode(self):
        """Was zur Art nicht gehört, ist ausgegraut: die Kalkulation zählt nur Bestücktes
        und prüft keine Artikelnummern; der Reiter Kalkulation gilt nur für sie."""
        self.tabs.setTabEnabled(2, self.calc)
        for w in (self.dnp, self.flag_articles):
            w.setEnabled(not self.calc)
        self.col_hint.setText(
            ("Kalkulation: eine Zeile je MPN, Preisspalten je Lieferant. " if self.calc else "")
            + self._fixed_hint)

    def _default_output(self):
        return bom_export.DEFAULT_CALC_OUTPUT if self.calc else bom_export.DEFAULT_OUTPUT

    # ------------------------------------------------------------ Spalten
    def _columns_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        fixed = [c["header"].replace("\n", " / ") for c in self.catalog["columns"].values()
                 if c.get("fixed")]
        self._fixed_hint = (f"Erste Spalte immer: {', '.join(fixed)}. "
                            "Reihenfolge per Ziehen, Auswahl per Häkchen.")
        self.col_hint = QLabel(self._fixed_hint)
        self.col_hint.setWordWrap(True)
        lay.addWidget(self.col_hint)
        self.col_list = QListWidget()
        self.col_list.setDragDropMode(QAbstractItemView.InternalMove)
        lay.addWidget(self.col_list)
        row = QHBoxLayout()
        b_attr = QPushButton("Attribut-Spalte …")
        b_attr.clicked.connect(self._add_attr_column)
        b_del = QPushButton("Eigene Spalte entfernen")
        b_del.clicked.connect(self._remove_custom)
        b_std = QPushButton("Standard")
        b_std.setToolTip("Standardauswahl der gewählten Art (Stückliste bzw. Kalkulation)")
        b_std.clicked.connect(lambda: self._fill_columns(None))
        for b in (b_attr, b_del, b_std):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self._fill_columns(self._columns_of[self.calc])
        return w

    def _add_item(self, entry, checked):
        if isinstance(entry, dict):
            text = f"{entry.get('header', '').replace(chr(10), ' / ')}   [{entry.get('source')}]"
        else:
            col = self.catalog["columns"][entry]
            text = col["header"].replace("\n", " / ")
            hint = PRICE_HINTS.get(col.get("source")) if self.calc else None
            if hint:
                text += f"   ({hint})"
        it = QListWidgetItem(text)
        it.setData(ROLE, entry)
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
        it.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.col_list.addItem(it)

    def _fill_columns(self, chosen):
        """Spaltenliste der gewählten Art: `chosen` angehakt in ihrer Reihenfolge (None =
        Standardauswahl der Art), dahinter die übrigen wählbaren Spalten."""
        self.col_list.clear()
        cols = bom.selectable_columns(self.catalog, self.calc)
        chosen = chosen or bom.default_columns(self.catalog, self.calc)
        keys = [c for c in chosen if isinstance(c, dict) or (c in cols and not cols[c].get("fixed"))]
        for entry in keys:
            self._add_item(entry, True)
        for k, c in cols.items():
            if not c.get("fixed") and k not in keys:
                self._add_item(k, False)

    def _add_attr_column(self):
        names = bom_export.attribute_names(self.comps)
        if not names:
            QMessageBox.information(self, "Attribut-Spalte",
                                    "Die Bauteile des Schaltplans tragen keine Attribute.")
            return
        name, ok = QInputDialog.getItem(self, "Attribut-Spalte",
                                        "Attribut des Schaltplans:", names, 0, False)
        if ok and name:
            self._add_item({"key": f"attr_{name}", "header": name,
                            "source": f"attr:{name}"}, True)

    def _remove_custom(self):
        it = self.col_list.currentItem()
        if it and isinstance(it.data(ROLE), dict):
            self.col_list.takeItem(self.col_list.row(it))

    def _columns(self):
        out = []
        for i in range(self.col_list.count()):
            it = self.col_list.item(i)
            if it.checkState() == Qt.Checked:
                out.append(it.data(ROLE))
        return out

    # ------------------------------------------------------------ Optionen
    def _options_tab(self):
        w = QWidget()
        form = QFormLayout(w)
        self.dnp = QCheckBox("nicht bestückte Bauteile einfügen (eigener Abschnitt, Menge 0)")
        self.dnp.setChecked(bool(self.cfg["include_dnp"]))
        form.addRow("", self.dnp)
        self.flag_articles = QCheckBox(
            "Artikelnummer rot hinterlegen, wenn sie fehlt, mehrdeutig ist oder von der "
            "Library abweicht (Grund als Kommentar)")
        self.flag_articles.setChecked(bool(self.cfg["flag_articles"]))
        form.addRow("", self.flag_articles)
        self.standard_free = QCheckBox(
            "Standard-Stiftleisten, Jumper und Wannenstecker (THT, RM 2,54) ohne "
            "Herstellerbindung — keine HTN nötig")
        self.standard_free.setToolTip("Welche Teile als Standard gelten, legt die "
                                      "Library-Konvention fest (package_from_name, standard).")
        self.standard_free.setChecked(bool(self.cfg["standard_free"]))
        form.addRow("", self.standard_free)
        self.per_line = QSpinBox()
        self.per_line.setRange(0, 100)
        self.per_line.setSpecialValueText("kein Umbruch")
        self.per_line.setValue(int(self.cfg["designators_per_line"] or 0))
        form.addRow("Bezeichner je Zeile:", self.per_line)
        self.ranges = QCheckBox("Bezeichner in Folge zusammenfassen (C1, C2, C3, C4 → C1-C4)")
        self.ranges.setToolTip("Ab drei aufeinanderfolgenden Bezeichnern; gilt für die "
                               "Summenstückliste und die Kalkulation.")
        self.ranges.setChecked(bool(self.cfg["designator_ranges"]))
        form.addRow("", self.ranges)
        self.freeze = QCheckBox("Kopfzeile der Tabelle in Excel fixieren")
        self.freeze.setChecked(bool(self.cfg["freeze_header"]))
        form.addRow("", self.freeze)
        self.exclude = QLineEdit("; ".join(self.cfg["exclude"]))
        self.exclude.setToolTip("Bauteile, die nicht in die Stückliste sollen: RefDes oder "
                                "Bibliotheksteile, getrennt durch Semikolon, "
                                "z. B. TESTPAD_1MM0; X5")
        form.addRow("Nicht exportieren:", self.exclude)
        self.sort = QComboBox()
        for key, text in (("refdes", "nach Ref. Designator (C1, C2 … R1, R2 …)"),
                          ("description", "nach Library-Referenz (Bibliotheksteil)")):
            self.sort.addItem(text, key)
        self.sort.setCurrentIndex(max(0, self.sort.findData(self.cfg["sort"])))
        form.addRow("Sortierung:", self.sort)
        current, allv = bom_export.variants(self.proj_dir)
        self.variant = QComboBox()
        self.variant.addItem(f"aktuelle Variante ({current})" if current else "—", None)
        for v in allv:
            self.variant.addItem(v, v)
        self.variant.setCurrentIndex(max(0, self.variant.findData(self.cfg.get("variant"))))
        form.addRow("Variante:", self.variant)
        self.template = self._path_row(form, "Vorlage:", self.cfg.get("template"),
                                       "Standardvorlage", save=False)
        # Die Formel steht als Text im Feld (nicht als grauer Platzhalter), damit man sie
        # direkt bearbeiten kann; unverändert gespeichert gilt sie als Standard (None).
        self.output = self._path_row(form, "Ausgabe:", self._output_of[self.calc], "", save=True)
        self.output.setToolTip(
            "Dateiname als Formel, relativ zum xaminer-Ordner (oder absolut); ohne Endung "
            "wird .xlsx angehängt. Platzhalter aus den Projektdaten: "
            + ", ".join(f"<{k}>" for k in project_info.PLACEHOLDERS)
            + ". Leer = Standard. Stückliste und Kalkulation haben je ihre eigene Datei.")
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.preview.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("", self.preview)
        self.output.textChanged.connect(self._update_preview)
        self._update_preview()
        return w

    def _update_preview(self):
        """Fertigen Dateinamen unter der Formel zeigen (bzw. den Fehler)."""
        try:
            text = "→ " + bom_export.expand_output(
                self.proj, self.output.text().strip() or self._default_output())
            self.preview.setStyleSheet("color:palette(mid)")
        except ValueError as e:
            text = str(e)
            self.preview.setStyleSheet("color:#c0392b")
        self.preview.setText(text)

    def _path_row(self, form, label, value, placeholder, save):
        e = QLineEdit(value or "")
        e.setPlaceholderText(placeholder)
        b = QPushButton("…")
        b.setFixedWidth(32)

        def pick():
            filt = "Excel (*.xlsx)"
            if save:
                p, _ = QFileDialog.getSaveFileName(self, label, self.proj_dir, filt)
            else:
                p, _ = QFileDialog.getOpenFileName(self, label, self.proj_dir, filt)
            if p:
                e.setText(_store_path(self.proj_dir, p))
        b.clicked.connect(pick)
        row = QHBoxLayout()
        row.addWidget(e, 1)
        row.addWidget(b)
        form.addRow(label, row)
        return e

    # ------------------------------------------------------------ Kalkulation
    def _calc_tab(self):
        calc = self.cfg["calculation"]
        w = QWidget()
        form = QFormLayout(w)
        info = QLabel("Materialkosten der bestückten Bauteile, eine Zeile je MPN. Bedarf = "
                      "Menge je Platine × Losgröße; es gilt der Preis der höchsten "
                      "Staffel, die der Bedarf erreicht.")
        info.setWordWrap(True)
        form.addRow(info)
        self.quantity = QSpinBox()
        self.quantity.setRange(1, 10_000_000)
        self.quantity.setGroupSeparatorShown(True)
        self.quantity.setSuffix(" Platinen")
        self.quantity.setValue(calc["quantity"])
        form.addRow("Zielstückzahl:", self.quantity)
        self.suppliers = {}
        box = QHBoxLayout()
        for key, text in bom_export.supplier_titles().items():
            cb = QCheckBox(text)
            cb.setChecked(key in calc["suppliers"])
            self.suppliers[key] = cb
            box.addWidget(cb)
        b_access = QPushButton("Zugänge …")
        b_access.setToolTip("API-Zugangsdaten der Lieferanten (je Benutzer gespeichert)")
        b_access.clicked.connect(lambda: supplier_dialog.open_dialog(self))
        box.addStretch(1)
        box.addWidget(b_access)
        form.addRow("Lieferanten:", box)
        self.breaks = QLineEdit("; ".join(str(n) for n in calc["breaks"]))
        self.breaks.setToolTip("Losgrößen (Platinen) der Staffelspalten „Kosten je "
                               "Platine“, getrennt durch Semikolon; leer = keine "
                               "Staffelspalten. Die Summenzeile zeigt die Materialkosten je "
                               "Platine bei jeder Losgröße.")
        form.addRow("Losgrößen:", self.breaks)
        self.generic_alt = QCheckBox(
            "Generische Bauteile (ohne MPN) über Herstellerteile bepreisen")
        self.generic_alt.setToolTip(
            "Sucht beim Lieferanten Teile mit denselben Kennwerten (Wert, Bauform, "
            "Toleranz …), nimmt bis zu drei Hersteller und rechnet mit dem Median ihrer "
            "Preise. Die Teile stehen auf dem Blatt „HTN-Alternativen“, die Zelle des "
            "Bauteils ist eine Formel darauf. Regeln: knowledge/bom/generic_sourcing.yaml.")
        self.generic_alt.setChecked(bool(calc["generic_alternatives"]))
        form.addRow("", self.generic_alt)
        self.flat_prices = QCheckBox(
            "Pauschalpreis für generische Bauteile, zu denen sich kein Herstellerteil findet")
        flat = bom_export.flat_prices()
        self.flat_prices.setToolTip(
            "Stückpreis je Gruppe (knowledge/bom/bom_flat_prices.yaml): "
            + ", ".join(f"{k} {v:g} €" for k, v in flat.items())
            + ". Ohne die Option bleiben generische Bauteile ohne Preis und werden als "
              "solche gezählt.")
        self.flat_prices.setChecked(bool(calc["flat_prices"]))
        form.addRow("", self.flat_prices)
        self.refresh = QCheckBox("Preise neu abrufen (Zwischenspeicher übergehen)")
        self.refresh.setToolTip("Abgerufene Preise gelten einige Tage (je Benutzer "
                                "zwischengespeichert); ein erneutes Erzeugen belastet das "
                                "Tageskontingent der API sonst nicht.")
        form.addRow("", self.refresh)
        return w

    # ------------------------------------------------------------ Einstellungen
    def _config(self):
        self._columns_of[self.calc] = self._columns()
        out = self.output.text().strip()
        self._output_of[self.calc] = out
        default = {False: bom_export.DEFAULT_OUTPUT, True: bom_export.DEFAULT_CALC_OUTPUT}
        output = {k: (v if v not in ("", default[k]) else None)
                  for k, v in self._output_of.items()}
        return {"mode": self.mode.checkedButton().property("mode"),
                "include_dnp": self.dnp.isChecked(),
                "flag_articles": self.flag_articles.isChecked(),
                "standard_free": self.standard_free.isChecked(),
                "designators_per_line": self.per_line.value(),
                "designator_ranges": self.ranges.isChecked(),
                "freeze_header": self.freeze.isChecked(),
                "exclude": bom.parse_exclude(self.exclude.text()),
                "sort": self.sort.currentData(),
                "variant": self.variant.currentData(),
                "template": self.template.text().strip() or None,
                "output": output[False],
                "columns": self._columns_of[False],
                "calculation": {
                    "quantity": self.quantity.value(),
                    "suppliers": [k for k, cb in self.suppliers.items() if cb.isChecked()],
                    "breaks": bom.parse_breaks(self.breaks.text()),
                    "generic_alternatives": self.generic_alt.isChecked(),
                    "flat_prices": self.flat_prices.isChecked(),
                    "columns": self._columns_of[True],
                    "output": output[True]}}

    # ------------------------------------------------------------ Erzeugen
    def _run(self):
        cfg = self._config()
        try:
            bom_export.expand_output(self.proj, bom_export.output_formula(cfg))
        except ValueError as e:
            QMessageBox.warning(self, "Stückliste", str(e))
            return
        if self.calc and not cfg["calculation"]["suppliers"]:
            self.tabs.setCurrentIndex(2)
            QMessageBox.warning(self, "Kalkulation", "Bitte mindestens einen Lieferanten wählen.")
            return
        bom_export.save_settings(self.proj_dir, cfg)
        if hasattr(self.parent(), "_manifest_cache"):
            self.parent()._manifest_cache = None
        if run_export(self, self.proj_dir, cfg, refresh_prices=self.refresh.isChecked()):
            self.accept()


def run_export(parent, proj_dir, cfg=None, refresh_prices=False):
    """Exportieren und das Ergebnis melden (Datei öffnen anbieten). True bei Erfolg."""
    QApplication.setOverrideCursor(Qt.WaitCursor)
    progress = supplier_dialog.FetchProgress(parent, "Preise abrufen")
    try:
        res = bom_export.export(proj_dir, cfg, refresh_prices, progress)
    except PermissionError as e:
        progress.close()
        QMessageBox.warning(parent, "Stückliste",
                            f"Die Datei ist gesperrt (in Excel geöffnet?):\n{e.filename}")
        return False
    except CredentialsMissing as e:                  # SystemExit: nicht die App beenden
        progress.close()
        supplier_dialog.credentials_missing(parent, "Kalkulation", e)
        return False
    except Exception as e:
        progress.close()
        QMessageBox.critical(parent, "Stückliste", f"Export fehlgeschlagen:\n{e}")
        return False
    progress.close()
    text = (f"{res['rows']} Zeilen, {res['quantity']} Bauteile.\n\n{res['path']}")
    if res["calc"]:
        text += "\n\n" + "\n".join(bom_export.calc_summary(res["calc"]))
    if res["missing_mpn"]:
        text += ("\n\nOhne MPN (in der Tabelle markiert): "
                 + ", ".join(bom.compress_refs(res["missing_mpn"])))
    if res["exclude_unmatched"]:
        text += ("\n\nAusnahmen ohne Treffer (Schreibweise prüfen): "
                 + "; ".join(res["exclude_unmatched"]))
    title = "Kalkulation erzeugt" if res["calc"] else "Stückliste erzeugt"
    box = QMessageBox(QMessageBox.Information, title, text, parent=parent)
    open_btn = box.addButton("Öffnen", QMessageBox.AcceptRole)
    box.addButton(QMessageBox.Close)
    box.exec()
    if box.clickedButton() is open_btn:
        QDesktopServices.openUrl(QUrl.fromLocalFile(res["path"]))
    return True


def open_dialog(parent):
    BomDialog(parent.proj_dir, parent).exec()


def regenerate(parent):
    """Mit den gespeicherten Einstellungen erneut erzeugen; ohne Einstellungen den Dialog."""
    manifest = bom_export.project(parent.proj_dir)["manifest"]
    if bom_export.BOM_BLOCK not in manifest:
        open_dialog(parent)
        return
    run_export(parent, parent.proj_dir)
