"""pinout_config: Steckerbelegungen in project.cix schreiben/lesen/entfernen; peek."""
import json
import os

import openpyxl

import pinout_config
import pinout_table
import project_yaml

_CIX = """project: "T"
inputs:
  schematic: "../board.sch"  # Kommentar bleibt
instances:
  N1:
    factsheet: "x.yaml"
"""


def _project(tmp_path):
    x = tmp_path / "xaminer"
    (x / "import_L1").mkdir(parents=True)
    (x / "project.cix").write_text(_CIX, encoding="utf-8")
    return str(x)


def _value(x, connector="X18", name="MODUL"):
    return {"connector": connector, "name": name,
            "source": os.path.join(os.path.dirname(x), "pins", "map.xlsx"),
            "sheet": "Belegung", "header_row": 1, "columns": {"pin": "Pin", "net": 5}}


def test_save_edit_remove(tmp_path):
    x = _project(tmp_path)
    pinout_config.save_entry(x, _value(x))
    pinout_config.save_entry(x, _value(x, connector="X7"))
    man = project_yaml.read(os.path.join(x, "project.cix"))
    assert man["pinouts"]["MODUL"] == {"source": "../pins/map.xlsx", "sheet": "Belegung",
                                      "header_row": 1, "columns": {"pin": "Pin", "net": 5}}
    assert man["connectors"] == {"X18": {"pinout": "MODUL"}, "X7": {"pinout": "MODUL"}}
    assert man["instances"]["N1"]["factsheet"] == "x.yaml"
    assert "# Kommentar bleibt" in open(os.path.join(x, "project.cix"), encoding="utf-8").read()
    assert [e["connector"] for e in pinout_config.manifest_entries(man)] == ["X7", "X18"]

    pinout_config.save_entry(x, _value(x, connector="X19"), old_connector="X7")   # umbenannt
    pinout_config.remove_entry(x, "X18")
    man = project_yaml.read(os.path.join(x, "project.cix"))
    assert man["connectors"] == {"X19": {"pinout": "MODUL"}} and "MODUL" in man["pinouts"]
    pinout_config.remove_entry(x, "X19")                      # letzte Nutzung -> Belegung weg
    man = project_yaml.read(os.path.join(x, "project.cix"))
    assert not man.get("connectors") and not man.get("pinouts")


def test_same_file_other_sheet_gets_own_entry(tmp_path):
    x = _project(tmp_path)
    pinout_config.save_entry(x, _value(x))
    other = dict(_value(x, connector="X41"), sheet="Debug", columns={"pin": 1, "net": 2})
    assert pinout_config.save_entry(x, other) == "MODUL_2"
    man = project_yaml.read(os.path.join(x, "project.cix"))
    assert man["pinouts"]["MODUL"]["sheet"] == "Belegung"
    assert man["pinouts"]["MODUL_2"]["sheet"] == "Debug"
    assert man["connectors"]["X41"] == {"pinout": "MODUL_2"}
    # X18 ändern: X41 bleibt unberührt, der alte Eintrag von X18 verschwindet nicht,
    # weil X18 ihn weiter allein nutzt und überschreibt
    pinout_config.save_entry(x, dict(_value(x), sheet="Neu"), old_connector="X18")
    man = project_yaml.read(os.path.join(x, "project.cix"))
    assert man["pinouts"]["MODUL"]["sheet"] == "Neu" and man["pinouts"]["MODUL_2"]["sheet"] == "Debug"
    assert man["connectors"] == {"X18": {"pinout": "MODUL"}, "X41": {"pinout": "MODUL_2"}}


def test_connectors_from_l1_groups_gates(tmp_path):
    x = _project(tmp_path)
    l1 = {"components": [
        {"refdes": "X18.1", "refdes_base": "X18", "kind": "CONN", "part": "SO", "pins": [{"pin": "1"}]},
        {"refdes": "X18.2", "refdes_base": "X18", "kind": "CONN", "part": "SO", "pins": [{"pin": "2"}]},
        {"refdes": "X2", "refdes_base": "X2", "kind": "CONN", "part": "K",
         "pins": [{"pin": "1"}, {"pin": "2"}]},
        {"refdes": "R1", "refdes_base": "R1", "kind": "R", "pins": []}]}
    with open(os.path.join(x, "import_L1", "B1_L1.json"), "w", encoding="utf-8") as fh:
        json.dump(l1, fh)
    assert pinout_config.connectors_from_l1(x) == [
        {"refdes": "X2", "part": "K", "n_pins": 2}, {"refdes": "X18", "part": "SO", "n_pins": 2}]


def test_peek_sheets_and_header(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.title = "Legende"
    ws = wb.create_sheet("Belegung")
    ws.append(["Titel"])
    ws.append(["Pin", "Netzname"])
    path = str(tmp_path / "m.xlsx")
    wb.save(path)
    p = pinout_table.peek(path, "Belegung", header_row=2)
    assert p["sheets"] == ["Legende", "Belegung"] and p["header"] == ["Pin", "Netzname"]
    assert pinout_table.peek(path)["sheet"] == "Legende"


def test_standard_only_connector(tmp_path):
    x = _project(tmp_path)
    yml = os.path.join(x, "project.cix")
    assert pinout_config.save_entry(x, {"connector": "X42", "standard": "s", "supply": "input"}) is None
    man = project_yaml.read(yml)
    assert man["connectors"]["X42"] == {"standard": "s", "supply": "input"} and not man.get("pinouts")
    e = pinout_config.manifest_entries(man)[0]
    assert e["name"] is None and "Standard s" in pinout_config.entry_text(e)
    pinout_config.save_entry(x, dict(_value(x, connector="X42"), standard="s", supply=None))
    assert project_yaml.read(yml)["connectors"]["X42"] == {"standard": "s", "pinout": "MODUL"}
    pinout_config.remove_entry(x, "X42")
    assert not project_yaml.read(yml).get("connectors")
