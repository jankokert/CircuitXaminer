"""lifecycle_check: obsolet → FEHLER, Last Time Buy → WARNUNG, ein Befund je MPN."""
import lifecycle_check


def _levels(parts):
    return {f["tag"]: (f["level"], f["refs"])
            for f in lifecycle_check.check(parts)["findings"]}


def test_obsolet_ist_fehler_ltb_warnung():
    got = _levels({
        "D3": {"mpn": "FLASH-1", "lifecycle_status": "Obsolete", "via": "Library"},
        "U2": {"mpn": "LDO-1", "lifecycle_status": "Last Time Buy", "via": "Library"},
        "U3": {"mpn": "OPA-1", "lifecycle_status": "Active", "via": "Library"},
    })
    assert got == {"OBSOLETE": ("FEHLER", ["D3"]), "LAST_TIME_BUY": ("WARNUNG", ["U2"])}


def test_ein_befund_je_mpn_mit_allen_bauteilen():
    found = lifecycle_check.check({
        "R10": {"mpn": "X", "lifecycle_status": "obsolete"},
        "R2": {"mpn": "X", "lifecycle_status": "obsolete"},
    })["findings"]
    assert len(found) == 1 and found[0]["refs"] == ["R2", "R10"]
    assert found[0]["main_ref"] == "R2"


def test_weg_der_mpn_steht_in_der_meldung():
    f = lifecycle_check.check({"D3": {"mpn": "FLASH-1", "lifecycle_status": "Obsolete",
                                      "via": "Artikelnummer 4711",
                                      "stock_checked": "2026-11-20"}})["findings"][0]
    assert "Artikelnummer 4711" in f["msg"] and "2026-11-20" in f["msg"]


def test_ohne_mpn_oder_status_kein_befund():
    assert lifecycle_check.check({"D1": {"lifecycle_status": "Obsolete"},
                                  "D2": {"mpn": "Y"},
                                  "D4": {"mpn": "Z", "lifecycle_status": "Preliminary"}}
                                 )["findings"] == []
