"""Einzelanreicherung über DigiKey (digikey_enrich.enrich_mpn): Gruppenzuordnung der
neuen Gruppen opamp/comparator/logic, neu/aktualisiert/nicht gefunden/Gruppe unbekannt,
abweichender Treffer, Verknüpfung mit dem Library-Teil, Meldetext.

DigiKey ist gemockt (kein Netz); geschrieben wird in eine Wegwerf-DB in tmp_path."""
import os
import sys

import pytest

from partsdb import cli

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "capabilities", "parts", "skills", "enrich"))
import digikey_enrich as de  # noqa: E402


def _product(mpn, category, params, maker="Texas Instruments"):
    return {"ManufacturerProductNumber": mpn, "Manufacturer": {"Name": maker},
            "ProductStatus": {"Status": "Active"}, "Category": {"Name": category},
            "Description": {"ProductDescription": f"{mpn} Testteil"},
            "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in params.items()]}


OPAMP = _product("OPA2333AIDR", "Instrumentation, Op Amps, Buffer Amps", {
    "Number of Circuits": "2", "Voltage - Supply Span (Min)": "1.8 V",
    "Voltage - Supply Span (Max)": "5.5 V", "Operating Temperature": "-40°C ~ 125°C (TA)",
    "Mounting Type": "Surface Mount", "Supplier Device Package": "8-SOP"})
COMPARATOR = _product("LM393DR", "Comparators", {
    "Type": "Standard (General Purpose)", "Number of Elements": "2",
    "Output Type": "Open-Collector, Rail-to-Rail",
    "Voltage - Supply, Single/Dual (±)": "2V ~ 36V, ±1V ~ 18V",
    "Supplier Device Package": "8-SOIC"})
MAGNITUDE = _product("74HC85D", "Comparators", {
    "Type": "Magnitude Comparator", "Voltage - Supply": "2V ~ 6V",
    "Supplier Device Package": "16-SO"}, maker="Nexperia")
LATCH = _product("SN74HC573ADWR", "Latches", {
    "Logic Type": "D-Type Transparent Latch", "Independent Circuits": "1",
    "Voltage - Supply": "2V ~ 6V", "Supplier Device Package": "20-SOIC"})


class FakeClient:
    """Liefert je Suchwort die hinterlegten Produkte (Antwortform der Keyword-Suche)."""

    def __init__(self, products):
        self.products = products
        self.calls = []

    def search(self, keyword, limit=5, filters=None):
        self.calls.append(keyword)
        found = [p for p in self.products
                 if p["ManufacturerProductNumber"].upper().startswith(keyword.upper())]
        return {"Products": found}


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    cli.init_db()
    return cli


@pytest.mark.parametrize("product, group, expect", [
    (OPAMP, "opamp", {"channels": 2, "supply_voltage_min": 1.8, "supply_voltage_max": 5.5}),
    (COMPARATOR, "comparator", {"channels": 2, "output_stage": "open-collector",
                                "supply_voltage_min": 2.0, "supply_voltage_max": 36.0}),
    (MAGNITUDE, "logic", {"supply_voltage_max": 6.0}),
    (LATCH, "logic", {"function": "latch", "channels": 1}),
])
def test_neue_gruppen_werden_zugeordnet(product, group, expect):
    res = de.lookup_mpn(FakeClient([product]), product["ManufacturerProductNumber"],
                        de.load_map())
    assert res["status"] is None and res["category"] == group
    params = res["record"]["params"]
    assert {k: params.get(k) for k in expect} == expect


def test_neu_dann_aktualisiert(db):
    client = FakeClient([OPAMP])
    first = de.enrich_mpn("OPA2333AIDR", client=client)
    assert first["status"] == de.NEW
    rows = db.get_connection().execute("SELECT category FROM parts WHERE mpn='OPA2333AIDR'")
    assert [r[0] for r in rows] == ["opamp"]
    assert de.enrich_mpn("OPA2333AIDR", client=client)["status"] == de.UPDATED
    assert "neu — Gruppe opamp" in de.describe(first)


def test_nicht_gefunden_und_gruppe_unbekannt(db):
    assert de.enrich_mpn("GIBTSNICHT", client=FakeClient([]))["status"] == de.NOT_FOUND
    odd = _product("XYZ123", "Kategorie ohne Gruppe", {})
    res = de.enrich_mpn("XYZ123", client=FakeClient([odd]))
    assert res["status"] == de.NO_GROUP and "Kategorie ohne Gruppe" in res["note"]
    assert db.get_connection().execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 0


def test_bestellbar_unter_htn_abweichend_nicht(db):
    res = de.enrich_mpn("74HC85", client=FakeClient([MAGNITUDE]))
    assert res["status"] == de.NEW and res["relation"] == "bestellbar"
    assert res["mpn"] == "74HC85"                         # HTN führend
    other = dict(OPAMP, ManufacturerProductNumber="LMV358IDR")
    client = FakeClient([other])
    client.search = lambda kw, limit=5, filters=None: {"Products": [other]}
    res = de.enrich_mpn("OPA2333", client=client)
    assert res["status"] == de.MISMATCH and res["dk_mpn"] == "LMV358IDR"
    assert not db.get_connection().execute(
        "SELECT 1 FROM parts WHERE mpn='OPA2333'").fetchone()


def test_verknuepft_library_teil(db):
    db.sync_library_parts([{"part_name": "OPV_DUAL_SOP8", "partition": "OPV.pal",
                            "customer": "ACME", "value_raw": "OPA2333"}],
                          "ACME", "pulsonix_report", apply=True)
    res = de.enrich_mpn("OPA2333AIDR", client=FakeClient([OPAMP]),
                        library_part={"part_name": "OPV_DUAL_SOP8", "partition": "OPV.pal"})
    assert res["linked"] == 1
    assert db.resolve_library_part("OPV_DUAL_SOP8")["mpn"] == "OPA2333AIDR"
    assert "verknüpft" in de.describe(res)


def test_kandidaten_fuer_die_mpn_eingabe(monkeypatch):
    assert de.part_candidates(None, "LM393") == ["LM393"]
    assert de.part_candidates("TPS54061DRBR_SON8", None)[0] == "TPS54061DRBR"
    monkeypatch.setattr(de, "load_mpn_overrides",
                        lambda: {"acme": {"adc/051_qfn": "AD7124-8BCPZ"}})
    assert de.part_candidates("ADC/051_QFN", "ADC/051", "ACME") == ["AD7124-8BCPZ"]
    # zerlegter Name (L1 part_label): ohne Bibliothek und Bauform, nicht „Lib_IC“
    assert de.part_candidates("Lib_IC:LAN8710A-EZC(QFN32)", "LAN8710A-EZC(QFN32)", None,
                              "LAN8710A-EZC", "QFN32")[0] == "LAN8710A-EZC"


def test_knopf_im_eigenschaften_panel():
    import part_props
    comp = {"refdes": "N3", "kind": "IC", "part": "OPV_DUAL_SOP8"}
    sheet = part_props.part_sheet(comp, enrich=True, known_mpn="OPA2333AIDR")
    [knopf] = sheet.group("db").fields
    assert (knopf.kind, knopf.action) == ("button", "part.enrich") and "OPA2333AIDR" in knopf.tip
    ohne = part_props.part_sheet(comp, enrich=True).group("db").fields[0]
    assert ohne.label.endswith("…")                       # erst MPN-Eingabe
    generisch = part_props.part_sheet(comp, None, "resistor", {"params": {}}, enrich=True)
    assert generisch.group("db") is None                  # generisch: bewusst ohne MPN
    assert part_props.part_sheet(comp).group("db") is None
