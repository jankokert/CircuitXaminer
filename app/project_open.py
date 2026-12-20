"""
project_open.py - Projekt öffnen: xaminer-Ordner finden + Inputs validieren/reparieren.

Neues Projektmodell: die Projekt-Wurzel ist der `xaminer/`-Ordner (project.cix +
generierte Ausgaben). Die Input-Dateien (Schaltplan, beim EDIF der Attribut-Report,
Pin-Konfigurationen der MCUs)
liegen außerhalb und werden in der Projektdatei unter `inputs:` referenziert - relativ
zum xaminer-Ordner oder absolut. Der Schaltplan ist genau EINE Datei
(`inputs.schematic`); das CAD-System (`inputs.cad_type`, schematic_source.CAD_TYPES)
gilt für Schaltplan, Layout und Library.

Beim Öffnen werden alle referenzierten Inputs auf Existenz geprüft. Fehlt etwas,
fragt `validate_and_repair` kurz nach; bei "Datei wählen" wählt ein Standard-
Dateidialog die Datei, und der Pfad wird kommentar-erhaltend in die Projektdatei
zurückgeschrieben. Bei "Abbrechen" wird das Projekt NICHT geladen.

Optionale Inputs (`_OPTIONAL`, aktuell nur der Attribut-Report) kennen zusätzlich
"Ohne Report fortfahren": die Deklaration wird geleert, das Projekt lädt weiter.
Ein NICHT deklarierter optionaler Input taucht gar nicht erst als fehlend auf —
Schaltpläne ohne Ex-Relevanz brauchen den Report nicht.
"""
import os

from PySide6.QtWidgets import (QFileDialog, QMessageBox, QDialog, QVBoxLayout,
                               QHBoxLayout, QGridLayout, QLabel, QPushButton,
                               QDialogButtonBox, QWidget, QComboBox)

import paths  # noqa: F401  (Suchpfade für check_project & Co.)
import build_layout
import connector_group_config
import pinmap
import project_yaml
import schematic_source
from project_file import PROJECT_FILE, is_project_file, has_project, manifest_path

# Anzeigename + Dateifilter je Input-Typ (für Nachfrage und Dateidialog).
_LABEL = {"schematic": "Schaltplan", "bom_report": "BOM-/Attribut-Report (CSV)",
          "pin_maps": "MCU-Pinning (Pin-Konfiguration)",
          "layout": "Layout (Bestückungsplan)",
          "datasheets": "Datenblätter (Team-Verzeichnis)"}
# Inputs, ohne die das Projekt trotzdem lädt: Fehlt eine solche DEKLARIERTE Datei, darf
# die Deklaration auch wieder gelöscht werden — (Knopftext, Folge). Der Attribut-Report
# ist die einzige Quelle der Ex-Attribute, für Schaltpläne ohne Ex-Relevanz entbehrlich.
_OPTIONAL = {
    "bom_report": ("Ohne Report fortfahren",
                   "Ohne Attribut-Report fehlen die Ex-Attribute (Ex=ja/con/docu) und die "
                   "Testpunkt-RefDes. Schaltplan-Import, Rendern und alle nicht-Ex-Prüfungen "
                   "laufen normal weiter; die Ex-Nachweise melden die fehlende Datenbasis."),
    "layout": ("Ohne Layout fortfahren",
               "Ohne Layout gibt es keinen Bestückungsplan; alles andere bleibt gleich."),
}
_FILTER = {"bom_report": "CSV (*.csv);;Alle Dateien (*)",
           "pin_maps": pinmap.file_filter()}


def _filter(key, inputs):
    """Dateifilter je Input; Schaltplan und Layout nach dem CAD-System."""
    cad = (inputs or {}).get("cad_type")
    if key == "schematic":
        return (schematic_source.schematic_filter(cad) if cad in schematic_source.CAD_TYPES
                else "Alle Dateien (*)")
    if key == "layout":
        return ";;".join([f for k, f in build_layout.FILTERS.items() if k == cad or not cad]
                         + ["Alle Dateien (*)"])
    return _FILTER.get(key, "Alle Dateien (*)")


def find_xaminer(path):
    """Aus einem Ordner ODER einer Projektdatei den xaminer-Ordner ableiten - direkt,
    oder über den Unterordner 'xaminer'. Sonst None.

    Der Datei-Fall ist der Weg aus dem Explorer: ein Doppelklick auf die `.cix` startet
    die App mit genau diesem Pfad als Argument (siehe app/register_filetype.py)."""
    if not path:
        return None
    path = os.path.abspath(path)
    if os.path.isfile(path) and is_project_file(path):
        return os.path.dirname(path)
    if os.path.isdir(path):
        if has_project(path):
            return path
        sub = os.path.join(path, "xaminer")
        if has_project(sub):
            return sub
    return None


def open_project_dialog(parent=None, start=None):
    """Ordner wählen lassen und den xaminer-Ordner ermitteln. None bei Abbruch."""
    d = QFileDialog.getExistingDirectory(
        parent, "Projektordner wählen (xaminer/ oder dessen Elternordner)", start or "")
    if not d:
        return None
    x = find_xaminer(d)
    if not x:
        QMessageBox.warning(parent, "Kein Projekt",
                            f"In diesem Ordner wurde keine {PROJECT_FILE} gefunden "
                            f"(weder direkt noch unter xaminer/).")
        return None
    return x


def _store_path(xaminer_dir, chosen):
    """Gewählten absoluten Pfad für die YAML aufbereiten: relativ zum xaminer-Ordner,
    wenn möglich (gleiches Laufwerk), sonst absolut. Immer mit '/'-Trennern."""
    chosen = os.path.abspath(chosen)
    try:
        return os.path.relpath(chosen, xaminer_dir).replace("\\", "/")
    except ValueError:                                    # anderes Laufwerk -> absolut
        return chosen.replace("\\", "/")


def edit_inputs_dialog(xaminer_dir, parent=None):
    """Dialog zum Ändern der FREIEN Input-Pfade (Schaltplan + Typ, Attribut-Report beim
    EDIF, Pin-Maps, Team-Verzeichnis der Datenblätter) bei geöffnetem Projekt. Jede Zeile: aktueller (relativer) Pfad + 'Ändern …' (Dateidialog ->
    Pfad relativ zu xaminer/ zurückgeschrieben). Pin-Maps sind eine Liste und lassen
    sich hier auch HINZUFÜGEN und ENTFERNEN — sonst käme man an eine im Assistenten
    übersprungene Pin-Konfiguration nur von Hand in der Projektdatei heran.
    Rückgabe: True, wenn etwas geändert wurde (dann Projekt neu laden)."""
    yml = manifest_path(xaminer_dir)

    dlg = QDialog(parent)
    dlg.setWindowTitle("Projekt-Pfade ändern")
    dlg.setMinimumWidth(620)
    lay = QVBoxLayout(dlg)
    intro = QLabel("Eingabedateien des Projekts (Pfade relativ zum xaminer-Ordner oder "
                   "absolut). Nach dem Schließen wird das Projekt neu geladen.")
    intro.setWordWrap(True)
    lay.addWidget(intro)
    host = QWidget()
    grid = QGridLayout(host)
    grid.setContentsMargins(0, 6, 0, 6)
    grid.setColumnStretch(1, 1)
    lay.addWidget(host)
    state = {"changed": False}

    def add_row(r, key, index, decl):
        name = _LABEL.get(key, key) + (f" {index + 1}" if index is not None else "")
        grid.addWidget(QLabel(name + (" — optional" if key in _OPTIONAL else "") + ":"), r, 0)
        vl = QLabel(decl or "— (nicht gesetzt)")
        grid.addWidget(vl, r, 1)
        btn = QPushButton("Ändern …")

        def change():
            chosen, _ = QFileDialog.getOpenFileName(
                dlg, f"{name} auswählen", xaminer_dir,
                _filter(key, project_yaml.read(yml).get("inputs")))
            if not chosen:
                return
            new_decl = _store_path(xaminer_dir, chosen)
            if key == "pin_maps" and index is not None:
                project_yaml.set_list_item(yml, ["inputs", "pin_maps"], index, new_decl)
            else:
                _set_input(yml, key, new_decl)
            vl.setText(new_decl)
            state["changed"] = True

        btn.clicked.connect(change)
        grid.addWidget(btn, r, 2)

        if key == "pin_maps" and index is not None:        # Listeneintrag -> entfernbar
            rm = QPushButton("Entfernen")

            def remove():
                if project_yaml.remove_list_item(yml, ["inputs", "pin_maps"], index) == "removed":
                    state["changed"] = True
                    rebuild()

            rm.clicked.connect(remove)
            grid.addWidget(rm, r, 3)
        elif key == "layout" and decl:
            rm_layout = QPushButton("Entfernen")

            def remove_layout():
                _set_input(yml, "layout", "")
                state["changed"] = True
                rebuild()

            rm_layout.clicked.connect(remove_layout)
            grid.addWidget(rm_layout, r, 3)

    def rebuild():
        """Zeilen aus der aktuellen Projektdatei neu aufbauen (nach Add/Remove)."""
        while grid.count():
            it = grid.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()                                   # takeAt allein versteckt nicht:
                w.deleteLater()                            # sonst stünde die alte Zeile weiter da
        inp = (project_yaml.read(yml).get("inputs") or {})
        add_type_row(0, inp.get("cad_type"))
        # Der Attribut-Report gehört zum EDIF-Weg; bei anderem Format nur, solange noch
        # einer eingetragen ist (zum Entfernen).
        edif = (inp.get("cad_type") in schematic_source.CAD_TYPES and schematic_source.format_for(
            inp["cad_type"], inp.get("schematic")) == "edif")
        rows = [("schematic", None, inp.get("schematic"))] + (
            [("bom_report", None, inp.get("bom_report"))]
            if edif or inp.get("bom_report") else [])
        rows.append(("layout", None, inp.get("layout")))
        for i, pm in enumerate(inp.get("pin_maps") or []):
            rows.append(("pin_maps", i, pm))
        for r, (key, index, decl) in enumerate(rows, start=1):
            add_row(r, key, index, decl)
        r0 = len(rows) + 1
        add_dir_row(r0, "datasheets", inp.get("datasheets"))

    def add_dir_row(r, key, decl):
        """Ordner statt Datei (Team-Verzeichnis der Datenblätter, z.B. im Projektarchiv):
        Ändern … wählt den Ordner, Entfernen leert die Deklaration."""
        name = _LABEL[key]
        grid.addWidget(QLabel(name + " — optional:"), r, 0)
        vl = QLabel(decl or "— (nicht gesetzt: nur der Cache)")
        vl.setToolTip("Hier sucht die App Datenblätter vor ihrem Cache; das "
                      "Literaturverzeichnis verschiebt Projekt-Datenblätter dorthin.")
        grid.addWidget(vl, r, 1)
        btn = QPushButton("Ändern …")

        def change():
            cur = decl and os.path.normpath(os.path.join(xaminer_dir, decl))
            chosen = QFileDialog.getExistingDirectory(dlg, f"{name} wählen",
                                                      cur or xaminer_dir)
            if chosen:
                project_yaml.set_path(yml, ["inputs", key], _store_path(xaminer_dir, chosen))
                state["changed"] = True
                rebuild()

        btn.clicked.connect(change)
        grid.addWidget(btn, r, 2)
        if decl:
            rm = QPushButton("Entfernen")

            def remove():
                project_yaml.set_path(yml, ["inputs", key], "")
                state["changed"] = True
                rebuild()

            rm.clicked.connect(remove)
            grid.addWidget(rm, r, 3)

    def add_type_row(r, current):
        """CAD-System wählen (Schaltplan, Layout, Library) — die Endung allein ist
        mehrdeutig (.sch)."""
        grid.addWidget(QLabel("CAD-System:"), r, 0)
        cb = QComboBox()
        for k, label in schematic_source.CAD_TYPES.items():
            cb.addItem(label, k)
        if current not in schematic_source.CAD_TYPES:
            cb.insertItem(0, "— bitte wählen —", None)
        cb.setCurrentIndex(max(0, cb.findData(current)))

        def changed(_i):
            k = cb.currentData()
            if k and k != current:
                project_yaml.set_path(yml, ["inputs", "cad_type"], k)
                state["changed"] = True
                rebuild()                                  # Report-Zeile hängt am Typ

        cb.currentIndexChanged.connect(changed)
        grid.addWidget(cb, r, 1)

    rebuild()

    def add_pin_map():
        chosen, _ = QFileDialog.getOpenFileName(
            dlg, f"{_LABEL['pin_maps']} auswählen", xaminer_dir, _FILTER["pin_maps"])
        if not chosen:
            return
        project_yaml.append_list_item(yml, ["inputs", "pin_maps"],
                                      _store_path(xaminer_dir, chosen))
        state["changed"] = True
        rebuild()

    bar = QHBoxLayout()
    b_add = QPushButton("MCU-Pinning hinzufügen …")
    b_add.setToolTip("Eine weitere Pin-Konfiguration eines Mikrocontrollers in das Projekt "
                     f"aufnehmen (unterstützt: {pinmap.tools_text()}).")
    b_add.clicked.connect(add_pin_map)
    bar.addWidget(b_add)
    def edit_groups():
        from connector_group_dialog import GroupDialog
        d = GroupDialog(connector_group_config.proposals(xaminer_dir), dlg)
        if d.exec() != QDialog.Accepted:
            return
        try:
            groups = connector_group_config.groups_value(d.table.checked_rows())
        except ValueError as e:
            QMessageBox.warning(dlg, "Stecker aus Einzel-Pins", str(e))
            return
        mapping = connector_group_config.save_groups(xaminer_dir, groups)
        state["changed"] = True
        rebuild()
        if mapping:
            QMessageBox.information(
                dlg, "Stecker aus Einzel-Pins",
                f"{len(mapping)} RefDes umbenannt (z.B. "
                + ", ".join(f"{a} → {b}" for a, b in list(mapping.items())[:3])
                + "). Verweise in Projektdatei und Ex-BOM sind nachgezogen; das Projekt wird "
                  "neu importiert.")

    b_grp = QPushButton("Stecker aus Einzel-Pins …")
    b_grp.setToolTip("Einpolige Stecker-Bauteile (z.B. 144 Klemmpads) zu einem Stecker "
                     "zusammenfassen.")
    b_grp.clicked.connect(edit_groups)
    bar.addWidget(b_grp)
    bar.addStretch(1)
    lay.addLayout(bar)

    bb = QDialogButtonBox(QDialogButtonBox.Close)
    bb.button(QDialogButtonBox.Close).setText("Schließen")
    bb.rejected.connect(dlg.accept)
    bb.accepted.connect(dlg.accept)
    lay.addWidget(bb)
    dlg.exec()
    return state["changed"]


def _set_input(yml, key, decl):
    """Input in die Projektdatei schreiben (das Layout liest nach `inputs.cad_type`)."""
    project_yaml.set_path(yml, ["inputs", key], decl)


def validate_and_repair(xaminer_dir, parent=None, before_dialog=None):
    """Alle Inputs prüfen; fehlende nacheinander per Dialog reparieren.
    True = alles vorhanden (ggf. nach Reparatur); False = Nutzer bricht ab
    -> Projekt nicht laden.
    `before_dialog`: wird EINMAL aufgerufen, bevor der erste Dialog erscheint — der
    Start-Splash liegt immer im Vordergrund und muss dann weg, sonst verdeckt er den
    Dialog und das Programm ist blockiert. Ohne fehlende Datei kein Aufruf, also kein
    Flackern."""
    import check_project as c
    yml = manifest_path(xaminer_dir)
    prompted = []

    def _prompt():
        if before_dialog is not None and not prompted:
            prompted.append(True)
            before_dialog()

    while True:
        try:
            proj = c.load_project(xaminer_dir, require=False)
        except (OSError, ValueError) as e:              # unlesbar / Typ fehlt (ProjectError)
            _prompt()
            QMessageBox.critical(parent, "Projekt nicht lesbar",
                                 f"{PROJECT_FILE} konnte nicht gelesen werden:\n{e}")
            return False
        if not proj["missing"]:
            return True

        _prompt()
        it = proj["missing"][0]
        label = _LABEL.get(it["key"], it["key"])
        declared = it["declared"] or "(kein Pfad hinterlegt)"
        optional = it["key"] in _OPTIONAL

        box = QMessageBox(parent)
        box.setWindowTitle("Fehlende Projektdatei")
        box.setIcon(QMessageBox.Question)
        box.setText(f"Die referenzierte Datei fehlt:\n\n"
                    f"  {label}\n  {declared}\n\n"
                    f"Aufgelöst: {it['path'] or '—'}")
        box.setInformativeText("Datei jetzt auswählen und den Pfad reparieren?")
        btn_fix = box.addButton("Datei wählen …", QMessageBox.AcceptRole)
        btn_drop = (box.addButton(_OPTIONAL[it["key"]][0], QMessageBox.DestructiveRole)
                    if optional else None)
        box.addButton("Abbrechen", QMessageBox.RejectRole)
        box.setDefaultButton(btn_fix)
        if optional:
            box.setDetailedText(_OPTIONAL[it["key"]][1])
        box.exec()
        clicked = box.clickedButton()
        # `btn_drop` ist None, wenn der Input Pflicht ist — ohne diesen Schutz zählte ein
        # Schließen ohne Knopf (clickedButton() = None) als „ohne Report fortfahren"
        # und die Schleife liefe endlos.
        if btn_drop is not None and clicked is btn_drop:  # Deklaration löschen -> nicht mehr 'missing'
            project_yaml.set_path(yml, ["inputs", it["key"]], "")
            continue
        if clicked is not btn_fix:
            return False

        chosen, _ = QFileDialog.getOpenFileName(
            parent, f"{label} auswählen", xaminer_dir,
            _filter(it["key"], proj["manifest"].get("inputs")))
        if not chosen:                                    # Auswahl abgebrochen -> Projekt nicht laden
            return False

        new_decl = _store_path(xaminer_dir, chosen)
        if it["key"] == "pin_maps" and it["index"] is not None:
            res = project_yaml.set_list_item(yml, ["inputs", "pin_maps"], it["index"], new_decl)
            if res == "missing":                          # Liste/Index weg -> als Skalar nicht sinnvoll
                QMessageBox.critical(parent, "Reparatur fehlgeschlagen",
                                     "Der pin_maps-Eintrag konnte nicht geschrieben werden.")
                return False
        else:
            _set_input(yml, it["key"], new_decl)
        # Schleife: erneut validieren (weitere fehlende Dateien werden nacheinander behandelt)
