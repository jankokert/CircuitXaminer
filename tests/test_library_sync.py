"""Library-Import: Pulsonix-'Part Details'-Parser und Abgleich sync_library_parts.

Der Abgleich läuft gegen eine Wegwerf-DB in tmp_path (DB_PATH umgebogen)."""
import os
import sys

import pytest

_PARTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "capabilities", "parts")
for _p in (_PARTS, os.path.join(_PARTS, "skills", "import")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from partsdb import cli  # noqa: E402
import pulsonix_report_import as rep  # noqa: E402

REPORT = """\ufeffPart Details
------------

Report Written : 07.10.2026 09:45:54

C:\\Lib\\LIB\\Regler.pal
---------------------------

ADC_X01_QFN32
-------------
        Last Saved:     16.01.2026 10:15:55
        Description:    AD Konverter
        Family:         Wandler
        Group:
        Name Stem:      N
        Type:           Normal
        Number of Pins: 33

        Footprints:     Q5FN32_MO-220-VHHD-5
                        Q5FN32_MO-220-VHHD-5_60PP    (Default)

        Attributes:     Artikelnummer = 47110004

                        Value = ADC_X01
        Pin Attributes:

        Footprint Pin      Pin Name       Net         Pin Type      Pin Network
        -------------      --------       ---         --------      -----------
              1               1

C:\\Lib\\New_Components\\Neu.pal
-------------------------------

LT8440_SO8
------------
        Last Saved:     30.07.2026 06:42:46
        Description:    Power Conditioner
        Family:         Wandler
        Group:
        Name Stem:      N
        Type:           Normal
        Number of Pins: 9

        Footprints:     SOIC8    (Default)

        Attributes:     Artikelnummer = 47110005
                        Value = LT8440
        Pin Attributes:
"""


def test_part_name_keeps_trailing_space():
    text = REPORT.replace("LT8440_SO8\n------------\n", "LT8440_SO8 \n-------------\n")
    text = text.replace("ADC_X01_QFN32\n", "ADC_X01_QFN32   \n")   # Füllung, kein Name
    _, blocks = rep.parse_report(text)
    assert [b["part_name"] for b in blocks] == ["ADC_X01_QFN32", "LT8440_SO8 "]


def test_rejects_library_contents_report():
    with pytest.raises(rep.ReportFormatError):
        rep.parse_report("\ufeffLibrary Contents\n----------------\n")


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    cli.init_db()
    return cli


def _rec(name, lib, value, **kw):
    return {"part_name": name, "partition": lib, "customer": "ACME", "value_raw": value, **kw}


def test_sync_add_change_remove(db):
    db.sync_library_parts([_rec("A", "X.pal", "a"), _rec("B", "X.pal", "b"), _rec("OLD", "Neu.pal", "o")],
                          "ACME", "pulsonix_report", apply=True)
    conn = db.get_connection()
    conn.execute("UPDATE library_parts SET mpn='MPN-B', match_status='ok' WHERE part_name='B'")
    conn.commit(); conn.close()

    new = [_rec("A", "X.pal", "a", footprint="F"), _rec("B", "X.pal", "b2"),
           _rec("C", "X.pal", "c"), _rec("NEU", "Neu.pal", "n")]
    dry = db.sync_library_parts(new, "ACME", "pulsonix_report")
    assert not dry["applied"]
    assert [i["part_name"] for i in dry["added"]] == ["C", "NEU"]
    assert [i["part_name"] for i in dry["removed"]] == ["OLD"]
    changed = {c["part_name"]: c for c in dry["changed"]}
    assert set(changed["A"]["fields"]) == {"footprint"} and not changed["A"]["relink"]
    assert changed["B"]["relink"]                                # Wert geändert, war verknüpft

    db.sync_library_parts(new, "ACME", "pulsonix_report", apply=True)
    conn = db.get_connection()
    rows = dict(conn.execute("SELECT part_name, mpn FROM library_parts").fetchall())
    conn.close()
    assert set(rows) == {"A", "B", "C", "NEU"}
    assert rows["B"] is None                                     # Verknüpfung gelöst


def test_sync_blocks_when_library_missing(db):
    db.sync_library_parts([_rec("A", "X.pal", "a"), _rec("N", "Neu.pal", "n")], "ACME", "p", apply=True)
    res = db.sync_library_parts([_rec("A", "X.pal", "a")], "ACME", "p", apply=True)
    assert res["blocked"] and not res["applied"] and res["missing_libraries"] == ["Neu.pal"]
    res = db.sync_library_parts([_rec("A", "X.pal", "a")], "ACME", "p", apply=True,
                                allow_missing_libraries=True)
    assert res["applied"] and [i["part_name"] for i in res["removed"]] == ["N"]


def test_sync_keeps_manual_link(db):
    db.sync_library_parts([_rec("M", "X.pal", "m")], "ACME", "p", apply=True)
    conn = db.get_connection()
    conn.execute("UPDATE library_parts SET mpn='MAN', match_status='manual_ok'")
    conn.commit(); conn.close()
    res = db.sync_library_parts([_rec("M", "X.pal", "m2")], "ACME", "p", apply=True)
    assert res["changed"][0]["manual"]
    conn = db.get_connection()
    assert conn.execute("SELECT mpn FROM library_parts").fetchone()[0] == "MAN"
    conn.close()


def test_query_includes_unlinked_library_parts(db):
    db.sync_library_parts([_rec("10K0_0402", "R.pal", "10K0", article_no="4711007"),
                           _rec("SPULE_X", "L.pal", "2u2", article_no="999")],
                          "ACME", "p", apply=True)
    hits = db.query(text=["4711007"], include_unlinked=True)
    assert [(h["library_ref"], h["enriched"], h["mpn"]) for h in hits] == [("10K0_0402", False, None)]
    assert db.query(text=["4711007"]) == []                       # ohne Schalter wie bisher
    assert db.query(where=["article_no=999"], include_unlinked=True)[0]["library_ref"] == "SPULE_X"
    assert db.query(text=["spule"], include_unlinked=True)[0]["library_ref"] == "SPULE_X"
    # Gruppe/Parameter unbekannt -> nicht erfüllt
    assert db.query(text=["4711007"], category="resistor", include_unlinked=True) == []
    assert db.query(where=["resistance>=1"], include_unlinked=True) == []


def test_migrates_part_number_column(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE library_parts (id INTEGER PRIMARY KEY, part_name TEXT, part_number TEXT)")
    monkeypatch.setattr(cli, "DB_PATH", path)
    conn = cli.get_connection()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(library_parts)")}
    conn.close()
    assert "article_no" in cols and "part_number" not in cols


def test_generic_library_parts_in_their_group(db):
    db.sync_library_parts([_rec("10K0_0402", "R.pal", "10K0", article_no="4711007", name_stem="R"),
                           _rec("1K00_0603", "R.pal", "1K00", name_stem="R"),
                           _rec("LDO_X", "U.pal", "LDO", name_stem="N")], "ACME", "p", apply=True)
    gen = {("R.pal", "10K0_0402"): ("resistor", {"resistance": 10000.0, "package": "0402"}),
           ("R.pal", "1K00_0603"): ("resistor", {"resistance": 1000.0, "package": "0603"})}
    assert db.set_library_generic("ACME", gen) == 2
    assert db.set_library_generic("ACME", gen) == 0                   # nur Änderungen

    hits = db.query(category="resistor", include_unlinked=True)
    assert [(h["library_ref"], h["generic"], h["package"]) for h in hits] == [
        ("10K0_0402", True, "0402"), ("1K00_0603", True, "0603")]
    assert [h["library_ref"] for h in db.query(category="resistor", where=["resistance>=5000"],
                                               include_unlinked=True)] == ["10K0_0402"]
    assert [h["library_ref"] for h in db.query(category="resistor", package="0603",
                                               include_unlinked=True)] == ["1K00_0603"]
    assert len(db.query(type="passive", include_unlinked=True)) == 2
    assert db.query(category="resistor", where=["power_rating>=0.1"], include_unlinked=True) == []
    assert db.facets("resistor")["resistance"]["count"] == 2

    db.set_library_generic("ACME", {})                                # Konvention geändert
    assert db.query(category="resistor", include_unlinked=True) == []
