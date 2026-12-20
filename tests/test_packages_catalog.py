"""Gehäuse-Katalog (knowledge/standards/packages.yaml) und Standardnamen im Footprint."""
import packages as pk


def test_katalog_vollstaendig():
    cat = pk.catalog()
    assert {"SOT23", "SOT89", "SOT223", "TO252", "QFN", "NOLEAD"} <= set(cat)
    for fam, e in cat.items():
        assert e.get("leads") in ("leaded", "nolead", "tab", "array"), fam
        assert e.get("names") and e.get("digikey"), fam
        for other in e.get("either") or ():
            assert other in cat, (fam, other)


def test_standardnamen_ohne_regel():
    s = pk.from_footprint("SOT89_TO-243-AA", 4, [])
    assert (s["family"], s["pins"], s["ep"]) == ("SOT89", None, None)
    assert pk.from_footprint("TO243AA_SOT-89", None, [])["family"] == "SOT89"   # Reihenfolge
    assert pk.from_footprint("sot-89", None, [])["family"] == "SOT89"           # Schreibweise
    d = pk.from_footprint("SOT23-5_Hersteller", 5, [])
    assert (d["family"], d["pins"], d["ep"]) == ("SOT23", 5, False)
    q = pk.from_footprint("QFN32_irgendwas", 33, [])
    assert (q["family"], q["pins"], q["ep"]) == ("QFN", 32, True)
    assert pk.from_footprint("SOIC8", None, [])["pins"] == 8
    assert pk.from_footprint("DPAK", None, [])["family"] == "TO252"
    assert pk.from_footprint("SOT235", None, []) is None        # mehrdeutig ohne Bindestrich
    assert pk.from_footprint("SOT89_SOT223", None, []) is None  # zwei Familien
    assert pk.from_footprint("0402_KOND", None, []) is None


def test_regel_der_konvention_geht_vor():
    rules = pk.compile_footprint_rules([{"regex": "^SOT89", "family": "SOT223"}])
    assert pk.from_footprint("SOT89_TO-243-AA", None, rules)["family"] == "SOT223"


def test_digikey_mit_lasche():
    for text in ("SOT-89", "SOT-89-3", "TO-243AA", "TO-252-3, DPak (2 Leads + Tab), SC-63",
                 "SOT-223-4"):
        d = pk.from_digikey(text)
        assert d and d["pins"] is None and d["ep"] is None, text
    assert pk.from_digikey("TO-243AA")["family"] == "SOT89"
    assert pk.from_digikey("8-HTSSOP")["ep"] is True


def test_bauteilname_als_quelle():
    import package_check
    cell = pk.from_footprint("D5FN8_MLP8", 9, pk.compile_footprint_rules(
        [{"regex": "^D(?P<body>\\d)FN(?P<pins>\\d+)", "family": "DFN"}]))
    item = {"refdes": "U3", "footprint_name": "D5FN8_MLP8", "footprint": None, "cell": cell,
            "part": "FLASH_SO8_NOR", "name_package": pk.from_standard_name("FLASH_SO8_NOR")}
    f = package_check.check([item])["findings"]
    assert [x["level"] for x in f] == ["WARNUNG"]
    assert "Bauteilname" in f[0]["msg"] and "DFN ≠ SOIC" in f[0]["msg"]
    # „DFN3“ im Namen: nur die Familie zählt, keine Pinzahl 3
    item = {**item, "part": "RTC_DFN3_TIMER", "name_package": pk.from_standard_name("RTC_DFN3_TIMER")}
    f = package_check.check([item])["findings"]
    assert [x["level"] for x in f] == ["OK"] and "Bauteilname" in f[0]["msg"]


def test_vergleich_lasche_und_nolead():
    fp = pk.from_footprint("SOT89_TO-243-AA", 4, [])
    assert pk.compare(fp, pk.from_digikey("SOT-89")) == []
    assert pk.compared_fields(fp, pk.from_digikey("SOT-89")) == ["family"]
    assert [f for f, _ in pk.compare(fp, pk.from_digikey("SOT-223-4"))] == ["family"]
    assert pk.family_compatible("NOLEAD", "QFN") and pk.family_compatible("DFN", "NOLEAD")
    assert not pk.family_compatible("QFN", "DFN")
