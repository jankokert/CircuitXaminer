"""Lieferstand: Digikey-Antwort (status/stock), Zwischenspeicher-Format, Übernahme in die
Bauteil-DB (set_availability) und die Filter obsolet/lieferbar der Suche.

Die DB-Tests laufen gegen eine Wegwerf-DB in tmp_path (DB_PATH umgebogen)."""
import pytest

import availability
import digikey_prices
import price_sources
from partsdb import cli


def _product(mpn, status="Active", stock=100):
    return {"ManufacturerProductNumber": mpn, "Manufacturer": {"Name": "X"},
            "ProductStatus": {"Status": status}, "QuantityAvailable": stock,
            "ProductVariations": []}


def test_result_of_traegt_status_und_bestand():
    r = digikey_prices.result_of({"Products": [_product("BSS670S2L", "Obsolete", None)]},
                                 "BSS670S2L")
    assert r["exact"] and r["status"] == "Obsolete" and r["stock"] == 0


def test_alter_zwischenspeicher_gilt_als_abgelaufen(tmp_path, monkeypatch):
    calls = []

    def fetch(_client, mpn):
        calls.append(mpn)
        return {"found": True, "exact": True, "status": "Active", "stock": 5, "offers": []}
    monkeypatch.setitem(price_sources.SUPPLIERS, "test", ("Test", lambda: None, fetch, None))
    path = tmp_path / "cache.json"
    path.write_text('{"test": {"A": {"time": 1000.0, "data": {"found": true, "offers": []}}}}',
                    encoding="utf-8")
    r = price_sources.lookup("test", ["A"], path=str(path), now=1001.0)
    assert calls == ["A"] and r["results"]["A"]["stock"] == 5
    r = price_sources.lookup("test", ["A"], path=str(path), now=1002.0)
    assert calls == ["A"] and r["cached"] == 1


def test_records_nur_exakte_treffer():
    recs = availability.records({
        "A": {"found": True, "exact": True, "status": "Obsolete", "stock": 0},
        "B": {"found": True, "exact": False, "status": "Active", "stock": 9},
        "C": {"found": False, "offers": []}})
    assert recs == {"A": {"stock": 0, "lifecycle_status": "Obsolete"},
                    "C": {"stock": 0, "lifecycle_status": None}}


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    cli.init_db()
    res = cli.upsert_records(
        [{"mpn": m, "manufacturer": "X", "category": "mosfet", "lifecycle_status": "Active",
          "params": {"package": "SOT-23", "fet_type": "n-channel"}}
         for m in ("AKTIV", "OBSOLET", "LEER", "UNBEKANNT")], source="digikey")
    assert res["imported"] == 4, res["errors"]
    conn = cli.get_connection()
    conn.executemany("INSERT INTO library_parts (part_name, customer, mpn) VALUES (?, 'K', ?)",
                     [("L1", "AKTIV"), ("L2", "OBSOLET"), ("L3", "LEER"), ("L4", None)])
    conn.commit()
    conn.close()
    return cli


def test_set_availability_und_filter(db):
    assert db.library_mpns() == ["AKTIV", "LEER", "OBSOLET"]
    n = db.set_availability({"AKTIV": {"stock": 50, "lifecycle_status": "Active"},
                             "OBSOLET": {"stock": 0, "lifecycle_status": "Obsolete"},
                             "LEER": {"stock": 0, "lifecycle_status": None},
                             "FREMD": {"stock": 1}}, checked="2026-11-20")
    assert n == 3

    def mpns(**kw):
        return sorted(r["mpn"] or r["library_ref"]
                      for r in db.query(include_unlinked=True, **kw))
    assert mpns() == ["AKTIV", "L4", "LEER", "OBSOLET", "UNBEKANNT"]
    assert mpns(obsolete=True) == ["OBSOLET"]
    assert mpns(obsolete=False) == ["AKTIV", "LEER", "UNBEKANNT"]
    assert mpns(in_stock=True) == ["AKTIV"]
    row = db.query(text=["LEER"])[0]
    assert row["lifecycle_status"] == "Active" and row["stock"] == 0 \
        and row["stock_checked"] == "2026-11-20"
