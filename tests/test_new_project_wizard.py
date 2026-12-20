"""Assistent „Neues Projekt“ (app/new_project.py) ohne Plugins: kein Ex-Schritt, keine
Steckerbelegung, keine Ex-Begriffe — so sieht ihn die öffentliche Fassung."""
import os
import re

import pytest

import new_project as npw
import plugins

_SRC = os.path.join(os.path.dirname(npw.__file__), "new_project.py")


def test_kern_assistent_ohne_ex_begriffe():
    """Eigensicherheit trägt nur das Plugin bei (Haken `wizard`) — der Kern nennt sie nie."""
    text = open(_SRC, encoding="utf-8").read()
    hits = re.findall(r"Ex-\w+|\bEx\b|Eigensicher\w*|IEC 60079|intrinsic_safety|ex_bom",
                      text)
    assert hits == []


def test_keine_steckerbelegung_und_kein_kunde():
    text = open(_SRC, encoding="utf-8").read()
    assert "pinout" not in text.lower()
    assert "Steckerbelegung" not in text.split('"""', 2)[2]     # nur im Modul-Docstring erklärt
    assert "Kunden" not in text


def test_projektdatei_ohne_plugins(tmp_path, monkeypatch):
    monkeypatch.setattr(plugins, "wizard_parts", lambda: [])
    state = {"xaminer_dir": str(tmp_path / "xaminer"), "name": "Board A",
             "source_kind": "kicad", "source_path": str(tmp_path / "a.kicad_pro"),
             "conventions": "knowledge/customers/default_conventions.json"}
    text = open(npw.write_project_yaml(state), encoding="utf-8").read()
    assert "intrinsic_safety" not in text and "pinouts" not in text
    assert "cad_type: kicad" in text


def test_seitenfolge_ohne_plugins(monkeypatch):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(plugins, "wizard_parts", lambda: [])
    wiz = npw.NewProjectWizard()
    assert [name for _pid, name in wiz.steps._steps] == [
        "Willkommen", "Schaltplan-Import", "Projekt", "Attribut-Report", "Erkennung",
        "MCU-Pinning", "Stecker aus Einzel-Pins", "Abschluss"]
    wiz.state.update(source_kind="altium", probe={"mcus": [], "connector_candidates": []})
    assert wiz._skipped() == {npw.P_BOM, npw.P_IOC, npw.P_CGROUP}
