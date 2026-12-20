"""Grund-DB: export_seed -> import_seed in eine leere DB ergibt dieselben Bauteile."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "capabilities", "parts"))

from partsdb import cli  # noqa: E402


def test_seed_rundweg(tmp_path, monkeypatch):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps([
        {"mpn": "BSS138", "manufacturer": "onsemi", "category": "mosfet", "source": "digikey",
         "params": {"package": "SOT-23-3", "fet_type": "n-channel"}},
        {"mpn": "X-MANUELL", "manufacturer": "Y", "category": "mosfet", "source": "manual",
         "params": {"package": "SOT-23-3", "fet_type": "p-channel"}},
    ]), encoding="utf-8")
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    res = cli.import_seed(seed, only_missing=True)
    assert res["imported"] == 2, res
    assert cli.import_seed(seed, only_missing=True) == {"imported": 0, "errors": [], "skipped": 2}
    out = tmp_path / "back.json"
    assert cli.export_seed(out) == 2
    back = {r["mpn"]: r for r in json.loads(out.read_text(encoding="utf-8"))}
    assert back["BSS138"]["params"]["package"] == "SOT-23-3"
    assert back["X-MANUELL"]["source"] == "manual"


def test_seed_ohne_library_und_bestand():
    if not cli.SEED_PATH.is_file():
        return
    recs = json.loads(cli.SEED_PATH.read_text(encoding="utf-8"))
    keys = set().union(*(r.keys() for r in recs))
    assert not keys & {"stock", "stock_checked", "customer", "article_no", "part_name"}


def test_echte_grund_db_laesst_sich_ganz_einspielen(tmp_path, monkeypatch):
    if not cli.SEED_PATH.is_file():
        return
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    n = len(json.loads(cli.SEED_PATH.read_text(encoding="utf-8")))
    res = cli.import_seed(cli.SEED_PATH, only_missing=True)
    assert res["errors"] == [] and res["imported"] == n
