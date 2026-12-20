"""Kalkulation generischer Bauteile: Herstellerteile über Kennwerte finden, Median-Formeln
auf das Blatt der HTN-Alternativen; dazu Bezeichner-Bereiche und die Kopfzeilen-Option."""
import os

import openpyxl

import bom
import bom_cost
import bom_xlsx
import generic_sourcing
import yamlio

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = bom.load_catalog(os.path.join(_REPO, "knowledge", "bom", "bom_columns.yaml"))
TEMPLATE = os.path.join(_REPO, "knowledge", "bom", "bom_template.xlsx")
RULES = yamlio.load(os.path.join(_REPO, "knowledge", "bom", "generic_sourcing.yaml"))
R20K = {"resistance": 20000.0, "package": "0402", "tolerance": 1.0,
        "temp_coefficient": 50.0, "power_rating": 0.063}


def _product(mpn, maker, price, category="Chip Resistor - Surface Mount", **params):
    base = {"Resistance": "20 kOhms", "Tolerance": "±1%", "Power (Watts)": "0.063W, 1/16W",
            "Temperature Coefficient": "±50ppm/°C", "Package / Case": "0402 (1005 Metric)"}
    base.update(params)
    return {"ManufacturerProductNumber": mpn, "Manufacturer": {"Name": maker},
            "Category": {"Name": "Resistors", "ChildCategories": [{"Name": category}]},
            "ProductStatus": {"Status": "Active"},
            "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in base.items()],
            "ProductVariations": [{
                "DigiKeyProductNumber": mpn + "-CT", "PackageType": {"Name": "Cut Tape (CT)"},
                "MinimumOrderQuantity": 1, "QuantityAvailableforPackageType": 100,
                "StandardPricing": [{"BreakQuantity": 1, "UnitPrice": price}]}]}


def _comp(ref, part):
    return {"refdes": ref, "refdes_base": ref, "kind": "R", "part": part}


# ------------------------------------------------------------------ Suche
def test_suchtexte_in_der_schreibweise_des_lieferanten():
    assert generic_sourcing.keywords(RULES["resistor"], R20K) == [
        "20 kOhms 0402 50ppm/°C", "20 kOhms 0402 0.063W", "20 kOhms 0402 0.1W",
        "20 kOhms 0402 0.125W", "20 kOhms 0402 1%", "20 kOhms 0402"]
    # Mindestleistung: die geforderte und die zwei nächsthöheren Normstufen
    r1k = dict(R20K, resistance=1000.0, package="0603", power_rating=0.15)
    assert [k for k in generic_sourcing.keywords(RULES["resistor"], r1k) if "W" in k] == [
        "1 kOhms 0603 0.15W", "1 kOhms 0603 0.2W", "1 kOhms 0603 0.25W"]
    cap = {"capacitance": 0.033, "package": "0402", "dielectric": "X7R", "rated_voltage": 50.0}
    assert generic_sourcing.keywords(RULES["capacitor"], cap) == [
        "0.033uF 0402 X7R 50V", "0.033uF 0402 50V"]
    cap["capacitance"] = 0.01                                # bis 10000 pF schreibt Digikey pF
    assert generic_sourcing.keywords(RULES["capacitor"], cap)[0] == "10000 pF 0402 X7R 50V"


def test_ohne_pflichtkennwert_wird_nicht_gesucht():
    assert generic_sourcing.searchable(RULES["resistor"], R20K)
    assert not generic_sourcing.searchable(RULES["resistor"],
                                           {"resistance": 100.0, "package": "0805"})
    assert not generic_sourcing.searchable(
        RULES["capacitor"], {"capacitance": 0.001, "package": "0603", "dielectric": "X7R"})


def test_kennwerte_muessen_passen():
    def ok(**kw):
        return generic_sourcing.matches(RULES["resistor"], R20K, _product("A", "X", 1, **kw))
    assert ok()
    assert ok(**{"Tolerance": "±0.1%", "Power (Watts)": "0.1W, 1/10W"})      # besser passt
    assert not ok(**{"Resistance": "2 kOhms"})
    assert not ok(**{"Tolerance": "±5%"})
    assert not ok(**{"Temperature Coefficient": "±100ppm/°C"})
    assert not ok(**{"Power (Watts)": "0.05W, 1/20W"})
    assert not ok(**{"Package / Case": "0603 (1608 Metric)"})
    assert not ok(**{"Temperature Coefficient": "-"})                         # fehlt: passt nicht
    assert not generic_sourcing.matches(RULES["resistor"], R20K,
                                        _product("A", "X", 1, category="Through Hole Resistors"))
    eol = _product("A", "X", 1)
    eol["EndOfLife"] = True
    assert not generic_sourcing.matches(RULES["resistor"], R20K, eol)


def test_bruecke_ohne_toleranz_und_dielektrikum_alias():
    jumper = dict(R20K, resistance=0.0)
    p = _product("J", "X", 1, **{"Resistance": "0 Ohms", "Tolerance": "Jumper",
                                 "Temperature Coefficient": "-", "Power (Watts)": "-"})
    assert generic_sourcing.matches(RULES["resistor"], jumper, p)
    spec = RULES["capacitor"]["fields"]["dielectric"]
    assert generic_sourcing._field_ok(spec, "NPO", "C0G, NP0")
    assert not generic_sourcing._field_ok(spec, "X7R", "X5R")


def test_pick_je_hersteller_das_guenstigste_teil():
    products = [_product("A1", "Yageo", 0.03), _product("A2", "Yageo", 0.01),
                _product("B1", "Vishay", 0.02), _product("C1", "KOA", 0.05),
                _product("D1", "Susumu", 0.04),
                _product("X", "Falsch", 0.001, **{"Resistance": "2 kOhms"})]
    cands = generic_sourcing.candidates(RULES["resistor"], R20K, products)
    assert [c["mpn"] for c in cands] == ["A1", "A2", "B1", "C1", "D1"]
    assert [c["mpn"] for c in generic_sourcing.pick(cands, 100, 3)] == ["A2", "B1", "D1"]


class _Client:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def search(self, keyword, limit=5, filters=None):
        self.asked.append(keyword)
        return self.answers.get(keyword, {"Products": []})


def test_fetch_sucht_weiter_bis_genug_hersteller():
    client = _Client({"20 kOhms 0402 50ppm/°C": {"Products": [_product("A", "Yageo", 0.01)]},
                      "20 kOhms 0402 1%": {"Products": [_product("B", "Vishay", 0.02),
                                                        _product("C", "KOA", 0.03)]}})
    found = generic_sourcing.fetch(client, RULES["resistor"], R20K, enough=3)
    assert [f["mpn"] for f in found] == ["A", "B", "C"]
    assert client.asked[-1] == "20 kOhms 0402 1%" and len(client.asked) == 5   # dann genug
    assert generic_sourcing.fetch(_Client({}), RULES["resistor"], {"resistance": 1.0}) == []


# ------------------------------------------------------------------ Tabelle
def _generic_table(cands, flat=None):
    comps = [_comp("R1", "20K0_0402"), _comp("R2", "20K0_0402")]

    def resolve(_comp):
        return None, "resistor", {"category": "resistor", "params": R20K}
    cfg = {"mode": "calc", "calculation": {"quantity": 1000, "breaks": [1]}}
    table = bom.build(comps, resolve, cfg, CATALOG)
    key = generic_sourcing.key("resistor", R20K)
    assert list(bom_cost.generic_items(table)) == [key]
    return bom_cost.apply(table, bom.config(cfg)["calculation"], {"digikey": {}},
                          {"digikey": "Digikey"}, flat, {"digikey": {key: cands}}, 3)


def _cand(mpn, maker, breaks):
    return {"found": True, "exact": True, "mpn": mpn, "manufacturer": maker,
            "offers": [{"sku": mpn + "-CT", "packaging": "Cut Tape (CT)", "moq": 1,
                        "breaks": breaks}]}


def test_median_formel_auf_das_blatt_der_alternativen():
    table = _generic_table([_cand("A", "Yageo", [[1, 0.10], [1000, 0.01]]),
                            _cand("B", "Vishay", [[1, 0.20], [1000, 0.02]]),
                            _cand("C", "KOA", [[1, 0.90], [1000, 0.09]])])
    row = table["rows"][0]
    sheet = table["extra_sheet"]
    assert sheet["title"] == "HTN-Alternativen" and len(sheet["rows"]) == 3
    assert [h.split("\n")[0] for h in sheet["header"][-2:]] == [
        "Einzelpreis (1 Stück)", "Einzelpreis (1000 Stück)"]
    assert sheet["rows"][0] == ["HTN-Alternative", "R1, R2", "20K0_0402", "Digikey", "Yageo",
                                "A", "A-CT", 0.10, 0.01]
    assert row["values"]["unit_price:digikey"] == "=MEDIAN('HTN-Alternativen'!I2:I4)"
    assert row["values"]["price_breaks:digikey:1"] == "={qty}*MEDIAN('HTN-Alternativen'!H2:H4)"
    assert row["cell_marks"]["unit_price:digikey"]["kind"] == "info"
    stats = table["price_stats"]["digikey"]
    assert stats["alternatives"] == 1 and stats["missing"] == [] and stats["flat"] == 0
    assert abs(stats["per_board"] - 2 * 0.02) < 1e-12        # Median 0,02 × 2 Stück


def test_wenige_alternativen_gelb_ohne_alternative_pauschal_oder_leer():
    table = _generic_table([_cand("A", "Yageo", [[1, 0.10]])])
    mark = table["rows"][0]["cell_marks"]["unit_price:digikey"]
    assert mark["kind"] == "note" and "weniger als 3" in mark["comment"]
    table = _generic_table([], flat={"resistor": 0.002})
    assert "extra_sheet" not in table
    assert table["rows"][0]["values"]["unit_price:digikey"] == 0.002
    table = _generic_table([])
    assert table["price_stats"]["digikey"]["missing"] == ["R1", "R2"]


def test_excel_blatt_der_alternativen_und_mengenbezug(tmp_path):
    table = _generic_table([_cand("A", "Yageo", [[1, 0.10]]), _cand("B", "Vishay", [[1, 0.20]])])
    out = str(tmp_path / "kalkulation.xlsx")
    bom_xlsx.write(TEMPLATE, out, {}, table)
    wb = openpyxl.load_workbook(out)
    alt = wb["HTN-Alternativen"]
    assert [alt.cell(2, c).value for c in (5, 6, 8)] == ["Yageo", "A", 0.10]
    assert alt.cell(3, 8).number_format == bom_cost.PRICE_FORMAT
    ws = wb.active
    formulas = [c.value for row in ws.iter_rows() for c in row
                if isinstance(c.value, str) and "MEDIAN" in c.value]
    assert "=MEDIAN('HTN-Alternativen'!I2:I3)" in formulas
    board = next(f for f in formulas if "*MEDIAN" in f)
    assert "{qty}" not in board and board.endswith("*MEDIAN('HTN-Alternativen'!H2:H3)")
    assert ws.freeze_panes is None                           # Kopfzeile nur auf Wunsch fixiert


# ------------------------------------------------------------------ Bezeichner, Kopfzeile
def test_bezeichner_als_bereiche():
    assert bom.compress_refs(["C4", "C1", "C2", "C3", "C7", "R1", "R2", "X3.1", "X3.2"]) == [
        "C1-C4", "C7", "R1", "R2", "X3.1", "X3.2"]
    assert bom.designator_text(["R1", "R2", "R3", "R5"], 0, ranges=True) == "R1-R3, R5"
    comps = [_comp(f"R{i}", "10K0_0402") for i in (1, 2, 3, 4, 9)]

    def resolve(_comp):
        return None, "resistor", {"category": "resistor", "params": {}}
    cfg = {"mode": "sum", "designator_ranges": True, "freeze_header": True}
    table = bom.build(comps, resolve, cfg, CATALOG)
    assert table["rows"][0]["values"]["designator"] == "R1-R4, R9"
    assert table["rows"][0]["refs"] == ["R1", "R2", "R3", "R4", "R9"] and table["freeze_header"]


def test_kopfzeile_fixieren_nur_auf_wunsch(tmp_path):
    comps = [_comp("R1", "10K0_0402")]

    def resolve(_comp):
        return None, "resistor", {"category": "resistor", "params": {}}
    for freeze in (False, True):
        table = bom.build(comps, resolve, {"freeze_header": freeze}, CATALOG)
        out = str(tmp_path / f"bom_{freeze}.xlsx")
        bom_xlsx.write(TEMPLATE, out, {}, table)
        assert bool(openpyxl.load_workbook(out).active.freeze_panes) is freeze
