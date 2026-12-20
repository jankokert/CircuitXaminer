"""Schutz der Bauteil-DB: Prüfung beim Öffnen, Sicherung vor dem Schreiben, Wiederherstellen.

Gegen eine Wegwerf-DB in tmp_path (DB_PATH umgebogen)."""
import os

import pytest

from partsdb import cli


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    monkeypatch.setattr(cli, "_checked", set())
    monkeypatch.setattr(cli, "_backed_up", set())
    monkeypatch.setattr(cli, "_migrated", set())
    cli.init_db()
    return tmp_path / "parts.db"


def _record(mpn):
    return {"mpn": mpn, "manufacturer": "X", "category": "resistor",
            "params": {"package": "0603", "resistance": 1000}}


def _damage(path):
    """Seitenverweise ins Leere wie im Schadensfall 2026-12-20: Datei kürzen."""
    size = path.stat().st_size
    with open(path, "r+b") as fh:
        fh.truncate(size // 2)


def test_sicherung_vor_dem_ersten_schreiben(db):
    cli.upsert_records([_record("R-1")], "manual")
    assert len(cli.list_backups()) == 1                    # vor dem Schreiben gesichert
    cli.upsert_records([_record("R-2")], "manual")
    assert len(cli.list_backups()) == 1                    # einmal je Prozess genügt


def test_beschaedigte_db_wird_nicht_benutzt(db):
    for i in range(400):                                   # einige Seiten füllen
        cli.upsert_records([_record(f"R-{i}")], "manual")
    cli._checked.clear()
    _damage(db)
    with pytest.raises(cli.DatabaseCorrupt) as e:
        cli.get_connection()
    assert "restore-backup" in str(e.value)
    with pytest.raises(cli.DatabaseCorrupt):               # kaputte DB nie sichern
        cli.backup_db(force=True)


def test_wiederherstellen_aus_der_sicherung(db):
    cli.upsert_records([_record("R-1")], "manual")
    good = cli.backup_db(force=True)
    _damage(db)
    cli._checked.clear()
    assert cli.restore_backup() == good
    conn = cli.get_connection()
    assert conn.execute("SELECT mpn FROM parts").fetchall() == [("R-1",)]
    conn.close()
    aside = [f for f in os.listdir(cli.backup_dir()) if f.startswith("defekt_")]
    assert aside                                           # defekte Datei beiseitegelegt


def test_alte_sicherungen_werden_ausgeduennt(db, monkeypatch):
    monkeypatch.setattr(cli, "BACKUP_KEEP", 2)
    d = cli.backup_dir()
    d.mkdir(exist_ok=True)
    for name in ("2020-01-01_100000", "2020-01-01_110000", "2026-12-19_100000",
                 "2026-12-19_120000", "2026-12-20_090000"):
        (d / f"parts_{name}.db").write_bytes(b"")
    cli._prune_backups()
    left = sorted(f.name for f in cli.list_backups())
    # die zwei jüngsten + je Tag (innerhalb BACKUP_DAYS) die erste; 2020 fällt weg
    assert left == ["parts_2026-12-19_100000.db", "parts_2026-12-19_120000.db",
                    "parts_2026-12-20_090000.db"]
