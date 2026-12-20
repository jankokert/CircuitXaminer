"""coverage: Abdeckung = Factsheet ODER Bestätigung; Befund-Stufe ist ein eigenes Merkmal."""
import coverage
from findings import split_confirmations, OK


def _sheets():
    comps = [{"refdes": r, "kind": k} for r, k in
             (("U1", "IC"), ("R1", "R"), ("R2", "R"), ("C1", "C"), ("NT1", "NETTIE"))]
    comps.append({"refdes": "R3", "kind": "R", "dnp": True})
    return {"B1": {"components": comps}}


def test_split_gibt_scope():
    found, conf = split_confirmations([
        {"checker": "pin_circuit_check", "level": OK, "refs": ["R1"]},
        {"checker": "exc_derating", "level": OK, "refs": ["C1"]},
        {"checker": "pin_circuit_check", "level": "WARNUNG", "refs": ["R2"]}])
    assert [f["level"] for f in found] == ["WARNUNG"]
    assert [c["scope"] for c in conf] == ["general", "ex"]


def test_ex_analyse_bestaetigt_nicht():
    """Ex-Abdeckung kommt erst aus einer Ex-Rechnung (exc_*): erkennende Prüfschritte
    (ex_*) erkennen nur und liefern kein level OK (findings.py, „Ex-Bestätigungen“)."""
    import glob, os, re
    here = os.path.join(os.path.dirname(os.path.abspath(coverage.__file__)), "ex_*.py")
    hits = [f"{os.path.basename(p)}:{i}" for p in glob.glob(here)
            for i, line in enumerate(open(p, encoding="utf-8"), 1)
            if re.search(r"\bOK\b", line.split("#")[0])]
    assert not hits, hits


def test_abdeckung_und_befund_getrennt():
    conf = [{"checker": "pin_circuit_check", "tag": "SWCLK", "scope": "general", "refs": ["R1"]}]
    fnd = [{"level": "WARNUNG", "refs": ["R1"], "main_ref": "U1"},
           {"level": "INFO", "refs": ["C1"]}]
    cov = coverage.compute(_sheets(), ["U1"], conf, fnd)
    p = cov["parts"]
    assert p["U1"]["covered"] and p["U1"]["scopes"] == {"factsheet": ["Factsheet"]}
    assert p["R1"]["covered"] and p["R1"]["worst"] == "WARNUNG"     # abgedeckt UND Befund
    assert not p["R2"]["covered"] and p["C1"]["worst"] is None        # INFO zählt nicht
    t = cov["totals"]
    assert (t["counted"], t["covered"], t["not_counted"]) == (4, 2, 2)  # DNP + NETTIE raus
    assert t["covered_with_finding"] == 2                             # U1 (main_ref) + R1
    assert cov["uncovered"] == ["C1", "R2"]
    assert cov["by_kind"]["R"] == {"total": 2, "covered": 1}
    assert coverage.percent(t) == 50
