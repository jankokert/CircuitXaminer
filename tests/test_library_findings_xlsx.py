"""library_findings_xlsx: Übergabeliste fortschreiben (Status/Kommentar bleiben)."""
import library_findings_xlsx as lx


def _f(part, rule="VALUE_MISMATCH", prio="niedrig", projects=(), msg="Befund"):
    return {"rule": rule, "title": "Titel", "todo": "tun", "priority": prio,
            "part_name": part, "partition": "A.pal", "article_no": "1",
            "projects": list(projects), "msg": msg}


def test_new_rows_get_numbers_and_open():
    rows = lx.merge([], [_f("R1"), _f("R2")], today="2026-12-19")
    assert [(r["id"], r["status"], r["first_seen"]) for r in rows] == [
        ("L0001", "offen", "2026-12-19"), ("L0002", "offen", "2026-12-19")]


def test_customer_fields_kept_and_lifecycle():
    old = lx.merge([], [_f("R1"), _f("R2"), _f("R3"), _f("R4")], today="2026-12-01")
    old[0]["status"], old[0]["comment"] = "in Arbeit", "kommt mit Rev. B"
    old[1]["status"] = "korrigiert"
    old[2]["status"] = "kein Fehler"
    # zweiter Lauf: R1 weiter da (jetzt in einem Projekt), R2 wieder da, R3/R4 weg, R5 neu
    rows = lx.merge(old, [_f("R1", prio="hoch", projects=["P"], msg="neu"), _f("R2"), _f("R5")],
                    today="2026-12-19")
    by = {r["part_name"]: r for r in rows}
    assert (by["R1"]["status"], by["R1"]["comment"]) == ("in Arbeit", "kommt mit Rev. B")
    assert (by["R1"]["priority"], by["R1"]["projects"], by["R1"]["msg"]) == ("hoch", "P", "neu")
    assert by["R1"]["first_seen"] == "2026-12-01" and by["R1"]["last_seen"] == "2026-12-19"
    assert by["R2"]["status"] == "wieder offen"
    assert "R3" not in by and "R4" not in by                    # Befund weg: Zeile entfällt
    assert (by["R5"]["id"], by["R5"]["status"]) == ("L0005", "offen")


def test_roundtrip_through_file(tmp_path):
    path = str(tmp_path / "liste.xlsx")
    rows = lx.merge([], [_f("R1"), _f("C 1", rule="NAME_CONVENTION")])
    rows[1]["comment"] = "umbenennen"
    lx.write(path, rows, [("Library", "Kunde")])
    back = lx.read(path)
    assert [(r["id"], r["key"], r["comment"]) for r in back] == [
        ("L0001", "VALUE_MISMATCH|A.pal|R1", None),
        ("L0002", "NAME_CONVENTION|A.pal|C 1", "umbenennen")]


def test_manual_rows_kept_and_numbered():
    old = lx.merge([], [_f("R1")], today="2026-12-01")
    old.append(lx.manual("DROSSEL_X", "Pinning", "Wicklungen vertauscht", "Pinning korrigieren",
                         today="2026-12-01"))
    rows = lx.merge(old, [], today="2026-12-19")
    by = {r["part_name"]: r for r in rows}
    assert "R1" not in by
    assert (by["DROSSEL_X"]["id"], by["DROSSEL_X"]["status"]) == ("L0002", "offen")
    assert by["DROSSEL_X"]["key"].startswith("MANUELL|")


def test_hand_entered_row_without_key(tmp_path):
    path = str(tmp_path / "liste.xlsx")
    row = lx.manual("LED_X", "Polarität", "Punkt widerspricht Strich", "Footprint korrigieren")
    row["key"] = None
    lx.write(path, [row], [])
    back = lx.read(path)
    assert back[0]["key"].startswith("MANUELL|") and back[0]["part_name"] == "LED_X"


def test_alter_status_aus_frueherer_fassung_wird_offen():
    old = lx.merge([], [_f("R1")], today="2026-12-01")
    old[0]["status"] = "behoben (automatisch erkannt)"
    assert lx.merge(old, [_f("R1")])[0]["status"] == "offen"
