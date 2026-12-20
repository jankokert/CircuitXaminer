"""Benutzerordner und Ort der Bauteil-DB: je Fassung ein eigener Ordner (partsdb.userdirs),
nie der Programmordner; eine DB am früheren Ort wird einmal übernommen. Alles in tmp_path."""
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "capabilities", "parts"))

from partsdb import cli, userdirs  # noqa: E402


def _env(tmp_path, monkeypatch, branding=None):
    monkeypatch.delenv("CIRCUITXAMINER_PARTS_DB", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    mark = tmp_path / "branding.json"
    if branding is not None:
        mark.write_text(branding, encoding="utf-8")
    monkeypatch.setattr(userdirs, "BRANDING", mark)
    monkeypatch.setattr(userdirs, "_migrated", set())


def test_oeffentlich_und_privat_getrennt(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    assert userdirs.folder_name() == "CircuitXaminer"
    assert cli._default_db_path() == tmp_path / "local" / "CircuitXaminer" / "parts.db"
    (tmp_path / "branding.json").write_text('{"user_dir": "CX-intern"}', encoding="utf-8")
    assert userdirs.roaming() == tmp_path / "roaming" / "CX-intern"
    assert cli._default_db_path() == tmp_path / "local" / "CX-intern" / "parts.db"
    monkeypatch.setenv("CIRCUITXAMINER_PARTS_DB", str(tmp_path / "team" / "teile.db"))
    assert cli._default_db_path() == tmp_path / "team" / "teile.db"


def test_privat_zieht_den_gemeinsamen_ordner_einmal_um(tmp_path, monkeypatch):
    for base in ("roaming", "local"):
        old = tmp_path / base / "CircuitXaminer"
        old.mkdir(parents=True)
        (old / "merker.txt").write_text(base, encoding="utf-8")
    _env(tmp_path, monkeypatch, '{"user_dir": "CX-intern"}')
    assert (userdirs.roaming() / "merker.txt").read_text(encoding="utf-8") == "roaming"
    assert (userdirs.local() / "merker.txt").read_text(encoding="utf-8") == "local"
    assert not (tmp_path / "roaming" / "CircuitXaminer").exists()   # umbenannt, nicht kopiert


def _legacy(tmp_path):
    old = tmp_path / "prog" / "db" / "parts.db"
    old.parent.mkdir(parents=True)
    con = sqlite3.connect(old)
    con.execute("CREATE TABLE merker (x TEXT)")
    con.execute("INSERT INTO merker VALUES ('alt')")
    con.commit()
    con.close()
    return old


def test_alte_db_wird_einmal_uebernommen(tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "DB_PATH", cli._default_db_path())
    monkeypatch.setattr(cli, "LEGACY_DB_PATH", _legacy(tmp_path))
    con = cli.get_connection()
    assert con.execute("SELECT x FROM merker").fetchone()[0] == "alt"
    con.close()
    assert cli.LEGACY_DB_PATH.is_file()                     # alte bleibt als Sicherung


def test_umgebogene_db_uebernimmt_nichts(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "eigene.db")
    monkeypatch.setattr(cli, "LEGACY_DB_PATH", _legacy(tmp_path))
    con = cli.get_connection()
    assert not con.execute(
        "SELECT name FROM sqlite_master WHERE name='merker'").fetchone()
    con.close()
