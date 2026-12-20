"""Bauteilliste → Bauteil-DB: Werte lesen und Zeilen den Gruppen zuordnen (ohne Datei)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "capabilities", "parts", "skills", "import"))
sys.path.insert(0, os.path.join(ROOT, "capabilities", "parts"))

import parts_list_import as pl  # noqa: E402


def test_werte():
    assert pl.value("3V3") == 3.3
    assert pl.value("57A5") == 57.5
    assert abs(pl.value("100mA") - 0.1) < 1e-12
    assert abs(pl.value("0R025") - 0.025) < 1e-12
    assert abs(pl.value("4mA7") - 0.0047) < 1e-12
    assert pl.value("2kV") == 2000
    assert pl.value("25MHz") == 25e6
    assert pl.value("27,12MHz") == 27.12e6
    assert pl.value("3V3 or 5V0") is None
    assert pl.value_range("1V2-37V") == (1.2, 37.0)
    assert pl.value_range("+-4V0-22V") == (None, None)
    assert pl.temperature("-55°C") == -55 and pl.temperature("n.a.") is None
    assert pl.ohm("4,7k") == 4700 and pl.ohm("4k7") == 4700
    assert pl.channels(None, "4-fach") == 4 and pl.channels("2Ch") == 2


def _row(**kw):
    row = dict.fromkeys(list(pl.COLUMNS) + ["hersteller"])
    row.update(sperr=1, id="112345", tech="SMT", hersteller="TEXAS INSTRUMENTS",
               bauform="SOT23", tmin="-40°C", tmax="+125°C")
    row.update(kw)
    return row


def test_mosfet():
    rec, _ = pl.to_record(_row(typ="T", gruppe="N-FET", mpn="BSS138", u="50V", i="200mA",
                               r="3R5"))
    assert rec["category"] == "mosfet"
    p = rec["params"]
    assert p["fet_type"] == "n-channel" and p["drain_source_voltage"] == 50
    assert p["on_resistance"] == 3500 and p["mounting_type"] == "SMD"   # mOhm
    assert p["operating_temp_min"] == -40 and rec["manufacturer"] == "Texas Instruments"


def test_quarz_ldo_logik():
    q, _ = pl.to_record(_row(typ="Q", gruppe="Quarz", mpn="Q1", wert="25MHz", weitere="8pF"))
    assert q["params"]["frequency"] == 25000 and q["params"]["load_capacitance"] == 8
    ldo, _ = pl.to_record(_row(typ="IC", gruppe="LDO", mpn="L1", u="3V3", i="100mA",
                               p1="Vin: 4V0-28V"))
    assert ldo["params"]["output_voltage_fixed"] == 3.3
    assert ldo["params"]["supply_voltage_max"] == 28
    g, _ = pl.to_record(_row(typ="IC", gruppe="NAND", mpn="74HC00D", p1="4Ch"))
    assert g["category"] == "logic" and g["params"]["function"] == "nand"
    assert g["params"]["channels"] == 4


def test_ausgelassen():
    assert pl.to_record(_row(typ="T", gruppe="N-FET", mpn="X", sperr=2))[1] == "Sperr-KZ"
    assert pl.to_record(_row(typ="T", gruppe="N-FET", mpn="X", id="999012"))[1] == "unbestückt"
    for mpn in ("MMA 0204 xCxxxxFxxxx", "n.b.", ""):
        assert pl.to_record(_row(typ="R", mpn=mpn))[0] is None
    assert pl.to_record(_row(typ="CONN", mpn="M20-9991646"))[0] is None


def test_eigene_library():
    assert pl.article_no(112345) == "112.345" and pl.article_no("106.675.A5") == "106.675.A5"
    rows = [_row(typ="R", mpn="MMA 0204 xCxxxxFxxxx", wert="1K0", bez="R 1K0 0204"),
            _row(typ="T", gruppe="N-FET", mpn="BSS138", id="112346", bez="T N-FET BSS138"),
            _row(typ="T", mpn="X", id="999001"),                  # unbestückt
            _row(typ="T", mpn="Y", id="112347", sperr=2)]         # gesperrt
    recs = pl.library_records(rows)
    assert [r["article_no"] for r in recs] == ["112.345", "112.346"]
    assert recs[0]["_mpn"] is None and recs[0]["value_raw"] == "1K0"
    assert recs[1]["_mpn"] == "BSS138" and recs[1]["part_name"] == "112.346"
