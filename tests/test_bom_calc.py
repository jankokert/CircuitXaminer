"""Kalkulation: Staffelpreise, Digikey-Antwort, Preis-Zwischenspeicher, Preisspalten der
Stückliste und ihre Excel-Ausgabe."""
import os

import openpyxl

import bom
import bom_cost
import bom_xlsx
import digikey_prices
import price_sources
import pricing

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = bom.load_catalog(os.path.join(_REPO, "knowledge", "bom", "bom_columns.yaml"))
TEMPLATE = os.path.join(_REPO, "knowledge", "bom", "bom_template.xlsx")

CUT = {"sku": "F1-CT", "packaging": "Cut Tape (CT)", "moq": 1, "stock": 500,
       "breaks": [[1, 1.0], [10, 0.8], [100, 0.6], [1000, 0.5]]}
REEL = {"sku": "F1-TR", "packaging": "Tape & Reel (TR)", "moq": 3000, "stock": 9000,
        "breaks": [[3000, 0.35]]}


# ------------------------------------------------------------------ Staffelpreis
def test_unit_price_nimmt_die_hoechste_erreichte_staffel():
    assert pricing.unit_price(CUT["breaks"], 1) == 1.0
    assert pricing.unit_price(CUT["breaks"], 99) == 0.8
    assert pricing.unit_price(CUT["breaks"], 100) == 0.6
    assert pricing.unit_price(CUT["breaks"], 50000) == 0.5
    assert pricing.unit_price(REEL["breaks"], 100) is None
    assert pricing.unit_price([], 100) is None


def test_quote_waehlt_die_guenstigste_erreichbare_verpackung():
    assert pricing.quote([CUT, REEL], 1000)["offer"] is CUT
    q = pricing.quote([CUT, REEL], 3000)
    assert q["offer"] is REEL and q["price"] == 0.35 and not q["below_moq"]


def test_quote_unter_der_mindestmenge_ist_gekennzeichnet():
    q = pricing.quote([REEL], 100)
    assert q["price"] == 0.35 and q["below_moq"]
    assert pricing.quote([], 100) is None
    assert pricing.quote([{"sku": "x", "breaks": []}], 100) is None


# ------------------------------------------------------------------ Digikey-Antwort
def _variation(name, sku, moq, breaks, **kw):
    return {"DigiKeyProductNumber": sku, "PackageType": {"Name": name},
            "MinimumOrderQuantity": moq, "QuantityAvailableforPackageType": 100,
            "StandardPricing": [{"BreakQuantity": q, "UnitPrice": p} for q, p in breaks], **kw}


RESPONSE = {"Products": [
    {"ManufacturerProductNumber": "ABC-123-EVM", "Manufacturer": {"Name": "ACME"},
     "ProductVariations": [_variation("Box", "E-ND", 1, [(1, 99.0)])]},
    {"ManufacturerProductNumber": "ABC-123", "Manufacturer": {"Name": "ACME"},
     "ProductVariations": [
         _variation("Cut Tape (CT)", "A-CT", 1, [(1, 1.0), (100, 0.5)]),
         _variation("Digi-Reel®", "A-DKR", 1, [(1, 1.0)]),
         _variation("Tape & Reel (TR)", "A-TR", 3000, [(3000, 0.3)]),
         _variation("Bulk", "A-MP", 1, [(1, 0.1)], MarketPlace=True)]}]}


def test_digikey_exakte_mpn_vor_aehnlicher_ohne_digireel_und_marktplatz():
    res = digikey_prices.result_of(RESPONSE, "abc123")
    assert res["found"] and res["exact"] and res["mpn"] == "ABC-123"
    assert [o["sku"] for o in res["offers"]] == ["A-CT", "A-TR"]
    assert res["offers"][0]["breaks"] == [[1, 1.0], [100, 0.5]]


def test_digikey_anfang_der_mpn_gilt_als_nicht_exakt():
    res = digikey_prices.result_of(RESPONSE, "ABC-12")
    assert res["found"] and not res["exact"] and res["mpn"] == "ABC-123-EVM"
    assert digikey_prices.result_of(RESPONSE, "XYZ") == {"found": False, "offers": []}


# ------------------------------------------------------------------ Zwischenspeicher
def test_lookup_ruft_nur_fehlendes_und_abgelaufenes_ab(tmp_path, monkeypatch):
    calls = []

    def fetch(_client, mpn):
        calls.append(mpn)
        return None if mpn == "KAPUTT" else {"found": True, "offers": [CUT]}
    monkeypatch.setitem(price_sources.SUPPLIERS, "test", ("Test", lambda: None, fetch, None))
    monkeypatch.setattr(price_sources, "REQUEST_PAUSE", 0)
    path = str(tmp_path / "cache.json")
    r = price_sources.lookup("test", ["A", "B", "A", "KAPUTT"], path=path, now=1000.0)
    assert calls == ["A", "B", "KAPUTT"] and r["fetched"] == 2 and r["failed"] == ["KAPUTT"]
    calls.clear()
    r = price_sources.lookup("test", ["A", "B"], path=path, now=2000.0)
    assert calls == [] and r["cached"] == 2 and set(r["results"]) == {"A", "B"}
    later = 1000.0 + price_sources.PRICE_CACHE_DAYS * 86400 + 1
    price_sources.lookup("test", ["A"], path=path, now=later)
    price_sources.lookup("test", ["B"], path=path, now=2000.0, refresh=True)
    assert calls == ["A", "B"]


def test_lookup_abbruch_laesst_den_rest_aus(tmp_path, monkeypatch):
    monkeypatch.setitem(price_sources.SUPPLIERS, "test",
                        ("Test", lambda: None, lambda _c, _m: {"found": False, "offers": []}, None))
    monkeypatch.setattr(price_sources, "REQUEST_PAUSE", 0)
    r = price_sources.lookup("test", ["A", "B", "C"], path=str(tmp_path / "c.json"),
                             progress=lambda i, n, mpn: i < 1)
    assert r["stopped"] == "abgebrochen" and list(r["results"]) == ["A"]


# ------------------------------------------------------------------ Tabelle
def _comp(ref, kind, part, **kw):
    return {"refdes": ref, "refdes_base": ref, "kind": kind, "part": part, **kw}


COMPS = [_comp("R1", "R", "10K0_0402"), _comp("R2", "R", "10K0_0402"),
         _comp("V1", "T", "FET_A"), _comp("V2", "T", "FET_B"),       # zwei Teile, eine MPN
         _comp("V3", "T", "FET_A", dnp=True),
         _comp("N1", "IC", "UNBEKANNT")]
FET = {"mpn": "PMV450", "manufacturer": "Nexperia", "package": "SOT23", "params": {}}
IC = {"mpn": "NIX-1", "manufacturer": "ACME", "package": "", "params": {}}


def _resolve(comp):
    if comp["kind"] == "R":
        return None, "resistor", {"category": "resistor", "params": {}}
    return (FET if comp["kind"] == "T" else IC), "mosfet", None


def _table(calc=None, flat=None, prices=None):
    cfg = {"mode": "calc", "calculation": calc or {}}
    table = bom.build(COMPS, _resolve, cfg, CATALOG)
    prices = prices if prices is not None else {
        "digikey": {"PMV450": {"found": True, "exact": True, "offers": [CUT, REEL]},
                    "NIX-1": {"found": False, "offers": []}}}
    return bom_cost.apply(table, bom.config(cfg)["calculation"], prices,
                          {"digikey": "Digikey"}, flat)


def test_kalkulation_preset_und_eine_zeile_je_mpn():
    assert bom.default_columns(CATALOG, calc=True) == [
        "designator", "manufacturer", "mpn", "unit_price", "total_price", "price_breaks"]
    assert "price_breaks" not in bom.selectable_columns(CATALOG)
    table = bom.build(COMPS, _resolve, {"mode": "calc"}, CATALOG)
    rows = {tuple(r["refs"]): r for r in table["rows"]}
    assert set(rows) == {("R1", "R2"), ("V1", "V2"), ("N1",)}        # V3 nicht bestückt
    assert rows[("V1", "V2")]["mpn"] == "PMV450" and rows[("R1", "R2")]["mpn"] == ""
    assert bom_cost.priced_mpns(table) == ["NIX-1", "PMV450"]


def test_preisspalten_je_lieferant_und_losgroesse():
    table = _table({"quantity": 1000, "breaks": [1, 100, 2000]})
    keys = [c["key"] for c in table["columns"]]
    assert keys[-5:] == ["unit_price:digikey", "total_price:digikey", "price_breaks:digikey:1",
                         "price_breaks:digikey:100", "price_breaks:digikey:2000"]
    col = {c["key"]: c for c in table["columns"]}
    assert col["total_price:digikey"]["source"] == "formula:={unit_price:digikey}*{qty}"
    assert col["price_breaks:digikey:100"]["header"].startswith("Digikey (100 Stück)\n")
    fet = next(r for r in table["rows"] if r["mpn"] == "PMV450")["values"]
    assert fet["unit_price:digikey"] == 0.5                  # 2 × 1000 = 2000 -> Staffel 1000
    assert fet["price_breaks:digikey:1"] == 2 * 1.0          # Bedarf 2
    assert fet["price_breaks:digikey:100"] == 2 * 0.6        # Bedarf 200
    assert fet["price_breaks:digikey:2000"] == 2 * 0.35      # Bedarf 4000 -> Rolle


def test_positionen_ohne_preis_sind_markiert_und_gezaehlt():
    table = _table()
    stats = table["price_stats"]["digikey"]
    assert stats["missing"] == ["N1", "R1", "R2"] and stats["flat"] == 0
    assert stats["per_board"] == 2 * 0.5 and stats["total"] == 1000.0
    ic = next(r for r in table["rows"] if r["mpn"] == "NIX-1")
    assert ic["values"]["unit_price:digikey"] is None
    assert ic["cell_marks"]["unit_price:digikey"] == {
        "kind": "missing", "comment": "bei Digikey nicht gefunden"}
    missing = next(f for f in table["footer"] if f["label"] == bom_cost.MISSING_LABEL)
    assert missing["cells"] == {"unit_price:digikey": 2}


def test_pauschalpreis_nur_fuer_generische_mit_eintrag():
    table = _table(flat={"resistor": 0.002})
    r = next(r for r in table["rows"] if r["generic"])
    assert r["values"]["unit_price:digikey"] == 0.002
    assert r["values"]["price_breaks:digikey:1"] == 2 * 0.002
    assert r["cell_marks"]["unit_price:digikey"]["kind"] == "note"
    stats = table["price_stats"]["digikey"]
    assert stats["flat"] == 1 and stats["missing"] == ["N1"]


def test_bedarf_unter_mindestmenge_und_aehnliche_mpn_als_kommentar():
    prices = {"digikey": {"PMV450": {"found": True, "exact": False, "mpn": "PMV450ENEAR",
                                     "offers": [REEL]}}}
    table = _table({"quantity": 10, "breaks": []}, prices=prices)
    fet = next(r for r in table["rows"] if r["mpn"] == "PMV450")
    mark = fet["cell_marks"]["unit_price:digikey"]
    assert fet["values"]["unit_price:digikey"] == 0.35 and mark["kind"] == "note"
    assert "Preis von PMV450ENEAR" in mark["comment"] and "Mindestmenge 3000" in mark["comment"]
    ic = next(r for r in table["rows"] if r["mpn"] == "NIX-1")
    assert "nicht abgerufen" in ic["cell_marks"]["unit_price:digikey"]["comment"]


def test_stueckliste_bleibt_ohne_preisspalten_unveraendert():
    table = bom.build(COMPS, _resolve, {"mode": "sum", "columns": ["mpn", "unit_price",
                                                                  "price_breaks"]}, CATALOG)
    assert [c["key"] for c in table["columns"]] == ["quantity", "mpn", "unit_price"]
    assert all(r["values"]["unit_price"] == "" for r in table["rows"])
    assert len(table["rows"]) == 4                           # FET_A und FET_B getrennt


# ------------------------------------------------------------------ Excel
def test_excel_formeln_summe_und_fusszeilen(tmp_path):
    table = _table({"quantity": 1000, "breaks": [100]}, flat={"resistor": 0.002})
    out = str(tmp_path / "kalkulation.xlsx")
    bom_xlsx.write(TEMPLATE, out, {}, table)
    ws = openpyxl.load_workbook(out).active
    head = next(c for row in ws.iter_rows() for c in row
                if str(c.value or "").startswith("Anzahl"))
    cols = {str(ws.cell(head.row, c).value).replace("\n", " | "): c
            for c in range(head.column, head.column + len(table["columns"]))}
    unit = cols["Digikey (1000 Stück) | Einzelpreis"]
    total = cols["Digikey (1000 Stück) | Gesamtpreis"]
    board = cols["Digikey (100 Stück) | Kosten je Platine"]
    first, last = head.row + 1, head.row + len(table["rows"])
    letter = openpyxl.utils.get_column_letter
    fet = next(r for r in range(first, last + 1) if ws.cell(r, unit).value == 0.5)
    assert ws.cell(fet, total).value == f"={letter(unit)}{fet}*{letter(head.column)}{fet}"
    assert ws.cell(fet, unit).number_format == bom_cost.PRICE_FORMAT
    missing = next(r for r in range(first, last + 1) if ws.cell(r, unit).value is None)
    assert ws.cell(missing, unit).comment.text == "bei Digikey nicht gefunden"
    s = last + 1
    assert ws.cell(s, total).value == f"=SUM({letter(total)}{first}:{letter(total)}{last})"
    assert ws.cell(s + 1, total).value == f"={letter(total)}{s}*1000"
    assert ws.cell(s + 1, board).value == f"={letter(board)}{s}*100"
    assert ws.cell(s + 1, unit).value is None
    labels = [ws.cell(s + i, c).value for i in (1, 2) for c in cols.values()]
    assert bom_cost.LOT_LABEL in labels and bom_cost.MISSING_LABEL in labels
    assert ws.cell(s + 2, unit).value == 1


# ------------------------------------------------------------------ Enrichment: Grenzwerte
def test_einzelwert_mit_max_ist_nur_obergrenze():
    import sys
    sys.path.insert(0, os.path.join(_REPO, "capabilities", "parts", "skills", "enrich"))
    import digikey_enrich
    assert digikey_enrich.parse_range("150°C (Max)") == (None, 150.0)
    assert digikey_enrich.parse_range("-40°C (Min)") == (-40.0, None)
    assert digikey_enrich.parse_range("-55°C ~ 150°C (TJ)") == (-55.0, 150.0)
    assert digikey_enrich.parse_range("125°C") == (125.0, 125.0)
