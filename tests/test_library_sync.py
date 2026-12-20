"""Library-Abgleich sync_library_parts (Leser der Library-Dateien: test_pulsonix_pal.py).

Der Abgleich läuft gegen eine Wegwerf-DB in tmp_path (DB_PATH umgebogen)."""
import os
import sys

import pytest

_PARTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "capabilities", "parts")
if _PARTS not in sys.path:
    sys.path.insert(0, _PARTS)

from partsdb import cli  # noqa: E402


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    cli.init_db()
    return cli


def _rec(name, lib, value, **kw):
    return {"part_name": name, "partition": lib, "customer": "ACME", "value_raw": value, **kw}


def test_sync_add_change_remove(db):
    db.sync_library_parts([_rec("A", "X.pal", "a"), _rec("B", "X.pal", "b"), _rec("OLD", "Neu.pal", "o")],
                          "ACME", "pulsonix", apply=True)
    conn = db.get_connection()
    conn.execute("UPDATE library_parts SET mpn='MPN-B', match_status='ok' WHERE part_name='B'")
    conn.commit(); conn.close()

    new = [_rec("A", "X.pal", "a", footprint="F"), _rec("B", "X.pal", "b2"),
           _rec("C", "X.pal", "c"), _rec("NEU", "Neu.pal", "n")]
    dry = db.sync_library_parts(new, "ACME", "pulsonix")
    assert not dry["applied"]
    assert [i["part_name"] for i in dry["added"]] == ["C", "NEU"]
    assert [i["part_name"] for i in dry["removed"]] == ["OLD"]
    changed = {c["part_name"]: c for c in dry["changed"]}
    assert set(changed["A"]["fields"]) == {"footprint"} and not changed["A"]["relink"]
    assert changed["B"]["relink"]                                # Wert geändert, war verknüpft

    db.sync_library_parts(new, "ACME", "pulsonix", apply=True)
    conn = db.get_connection()
    rows = dict(conn.execute("SELECT part_name, mpn FROM library_parts").fetchall())
    conn.close()
    assert set(rows) == {"A", "B", "C", "NEU"}
    assert rows["B"] is None                                     # Verknüpfung gelöst


def test_sync_setzt_quelle_fuer_alle_zeilen(db):
    db.sync_library_parts([_rec("A", "X.pal", "a")], "ACME", "alt", apply=True)
    db.sync_library_parts([_rec("A", "X.pal", "a"), _rec("B", "X.pal", "b")], "ACME", "pulsonix",
                          apply=True)
    conn = db.get_connection()
    assert {r[0] for r in conn.execute("SELECT source FROM library_parts")} == {"pulsonix"}
    conn.close()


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
