"""zero_wire_pin_connection_check: Einzelbefunde je Pin oder ein Sammel-HINWEIS."""
import zero_wire_pin_connection_check as zw

SHEETS = {"A": {"zero_wire_pin_connections": [
    {"refdes": "R10", "pin": "1", "net": "3V3", "kind": "power", "pos_grid": [0, 0]},
    {"refdes": "R2", "pin": "2", "net": "GND", "kind": "ground", "pos_grid": [1, 0]},
    {"refdes": "R2", "pin": "1", "net": None, "kind": None, "pos_grid": [2, 0]}]}}


def test_sammelhinweis(monkeypatch):
    monkeypatch.setattr(zw, "SUMMARY_ONLY", True)
    (f,) = zw.summarize(zw.check(SHEETS)["findings"])
    assert f["level"] == "HINWEIS" and f["refs"] == ["R2", "R10"]
    assert f["msg"].startswith("3 Null-Leitungs-Verbindung(en) an 2 Bauteil(en)")


def test_einzeln(monkeypatch):
    monkeypatch.setattr(zw, "SUMMARY_ONLY", False)
    fs = zw.summarize(zw.check(SHEETS)["findings"])
    assert len(fs) == 3 and fs[0]["main_pin"] == {"refdes": "R10", "pin": "1"}


def test_ohne_null_leitungen():
    assert zw.check({"A": {}})["findings"] == []


# ------------------------------------------------------------------ import_findings
def test_abgeleitete_pins_still(monkeypatch):
    import import_findings
    sheets = {"A": {"style_findings": [
        {"refdes": "X1", "kind": "pins_from_wires", "issue": "Pin-Koordinaten fehlen"},
        {"refdes": "U1", "issue": "Platzhalter"}]}}
    monkeypatch.setattr(import_findings, "REPORT_PINS_FROM_WIRES", False)
    assert [f["main_ref"] for f in import_findings.check(sheets)["findings"]] == ["U1"]
    monkeypatch.setattr(import_findings, "REPORT_PINS_FROM_WIRES", True)
    assert len(import_findings.check(sheets)["findings"]) == 2
