"""connector_pinout_check + pinout_table: Steckerbelegung gegen eine Belegungsliste."""
import openpyxl

import connector_pinout_check as cpc
import pinout_table
from findings import OK

ROWS = [("Pin", "Seite", "Port", "Netzname"),
        (1, "oben", None, "GND"),
        (2.0, "unten", "PA0", "PA0"),
        (3, "oben", "PA1", None),                 # leeres Netz: keine Vorgabe
        (4, "unten", "PA2", "SWDIO")]


def test_from_rows_by_header_and_number():
    t = pinout_table.from_rows(ROWS, {"pin": "pin", "net": 4})
    assert t["problems"] == [] and t["pins"] == {"1": "GND", "2": "PA0", "4": "SWDIO"}


def test_from_rows_missing_column_and_duplicates():
    t = pinout_table.from_rows(ROWS, {"pin": "Pin", "net": "Signal"})
    assert t["pins"] == {} and "Signal" in t["problems"][0]
    t = pinout_table.from_rows(ROWS + [(1, "", "", "VCC")], {"pin": 1, "net": 4})
    assert t["pins"]["1"] == "GND" and "mehrfach" in t["problems"][0]


def test_load_xlsx(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Belegung"
    for r in ROWS:
        ws.append(list(r))
    path = tmp_path / "pins.xlsx"
    wb.save(path)
    t = pinout_table.load(str(path), {"pin": "Pin", "net": "Netzname"}, sheet="Belegung")
    assert t["pins"] == {"1": "GND", "2": "PA0", "4": "SWDIO"}
    t = pinout_table.load(str(path), {"pin": "Pin", "net": "Netzname"}, sheet="Fehlt")
    assert "Fehlt" in t["problems"][0]
    assert "nicht gefunden" in pinout_table.load(str(tmp_path / "x.xlsx"), {})["problems"][0]


def _pin(n, net, auto=False):
    return {"refdes": f"X1.{n}", "pin": str(n), "net": net, "auto": auto}


def _conn(pins, expected, nc=()):
    return [{"connector": "X1", "pinout": "MODUL", "source": "pins.xlsx",
             "expected": expected, "problems": [], "pins": pins, "not_connected": list(nc)}]


def _levels(f):
    return [(x["level"], x["tag"]) for x in f]


def test_match_mismatch_open_and_unknown():
    exp = {"1": "GND", "2": "PA0", "3": "SWDIO", "4": "TDI"}
    pins = [_pin(1, "GND"), _pin(2, "$12", auto=True), _pin(3, None), _pin(4, "TDI"),
            _pin(5, "EXTRA")]
    f = cpc.check(_conn(pins, exp))["findings"]
    assert sorted(_levels(f)) == sorted([("FEHLER", "NET_MISMATCH"), ("WARNUNG", "PIN_OPEN"),
                                         ("FEHLER", "PIN_NOT_IN_PINOUT"), (OK, "PINOUT_MATCH")])
    mm = next(x for x in f if x["tag"] == "NET_MISMATCH")
    assert "automatisch" in mm["msg"] and mm["main_pin"] == {"refdes": "X1.2", "pin": "2"}
    ok = next(x for x in f if x["level"] == OK)
    assert ok["refs"] == ["X1.1", "X1.4"] and "2 von 5" in ok["msg"]


def test_not_connected_allows_open_pin():
    f = cpc.check(_conn([_pin(1, None)], {"1": "VCAP"}, nc=[1]))["findings"]
    assert _levels(f) == [(OK, "PINOUT_MATCH")]


def test_no_connect_dash():
    exp = {"1": "-", "2": "-", "3": "-"}
    pins = [_pin(1, None), _pin(2, "GND")]                # Pin 3 fehlt: nichts zu vermissen
    f = cpc.check(_conn(pins, exp))["findings"]
    assert sorted(_levels(f)) == sorted([("FEHLER", "PIN_MUST_BE_OPEN"), (OK, "PINOUT_MATCH")])
    bad = next(x for x in f if x["tag"] == "PIN_MUST_BE_OPEN")
    assert "nichts angeschlossen" in bad["msg"] and bad["main_net"] == "GND"
    assert pinout_table.from_rows([("Pin", "Netz"), (7, " - ")], {"pin": 1, "net": 2})["pins"]         == {"7": pinout_table.NO_CONNECT}


def test_open_pin_without_pinout_entry_is_fine_and_missing_pins_reported():
    f = cpc.check(_conn([_pin(1, "GND"), _pin(9, None)], {"1": "GND", "2": "PA0"}))["findings"]
    assert sorted(_levels(f)) == sorted([("WARNUNG", "PIN_MISSING"), (OK, "PINOUT_MATCH")])


def test_connector_missing_and_source_problem():
    c = _conn([], {})
    c[0]["problems"] = ["Datei nicht gefunden: x.xlsx"]
    assert _levels(cpc.check(c)["findings"]) == [("WARNUNG", "PINOUT_SOURCE"),
                                                ("WARNUNG", "CONNECTOR_MISSING")]
