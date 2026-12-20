"""Build-Stempel der Library-Konvention: eine geänderte Regel verlangt einen Neu-Import,
eine geänderte Notiz oder Beschreibung nicht."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "capabilities", "schematic"))

import conventions  # noqa: E402

BASE = {"name": "Kunde", "description": "Beispiel", "refdes_standard": "ieee315",
        "part_kind": [{"part_regex": "^LIB_Jumpers:", "kind": "MECH"}],
        "_part_kind_note": "Lötbrücken"}


def _stamp(tmp_path, data):
    f = tmp_path / "kunde_conventions.json"
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return conventions.fingerprint(str(f))


def test_regel_aendert_stempel(tmp_path):
    changed = dict(BASE, part_kind=[{"part_regex": "^LIB_Jumpers:", "kind": "CONN"}])
    assert _stamp(tmp_path, BASE)["sha1"] != _stamp(tmp_path, changed)["sha1"]


def test_notiz_und_beschreibung_aendern_nichts(tmp_path):
    changed = dict(BASE, name="Anders", description="neu", _part_kind_note="anders erklärt")
    assert _stamp(tmp_path, BASE) == _stamp(tmp_path, changed)


def test_formatierung_aendert_nichts(tmp_path):
    a = _stamp(tmp_path, BASE)
    f = tmp_path / "kunde_conventions.json"
    f.write_text(json.dumps(BASE, ensure_ascii=False, indent=4), encoding="utf-8")
    assert conventions.fingerprint(str(f)) == a


def test_norm_zaehlt_mit(tmp_path):
    assert _stamp(tmp_path, BASE)["sha1"] != _stamp(tmp_path, dict(BASE, refdes_standard="din40719"))["sha1"]


def test_fehlende_datei(tmp_path):
    missing = str(tmp_path / "fehlt_conventions.json")
    assert conventions.fingerprint(missing) == {"path": missing, "sha1": None}


def test_pfad_wie_angegeben():
    assert conventions.fingerprint(None)["path"] is None
    assert conventions.fingerprint(None)["sha1"]          # Vorgabe-Konvention vorhanden
