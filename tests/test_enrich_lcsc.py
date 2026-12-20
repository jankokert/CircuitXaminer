"""Anreicherung über LCSC (lcsc_enrich): Übersetzung eines LCSC-Produkts auf das
DigiKey-Vokabular (Kategorie, Parameter, Schreibweise), Listen einzelner Werte ohne
Grenzen, Lebenszyklus, Rückfall der DigiKey-Einzelanreicherung bei „nicht gefunden“.

LCSC und DigiKey sind gemockt (kein Netz); geschrieben wird in eine Wegwerf-DB."""
import os
import sys

import pytest

from partsdb import cli, lcsc_client

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "capabilities", "parts", "skills", "enrich"))
import digikey_enrich as de  # noqa: E402
import lcsc_enrich as le  # noqa: E402

FET = {"productCode": "C213159", "productModel": "WPM2015-3/TR", "brandNameEn": "WILLSEMI",
       "catalogName": "Single FETs, MOSFETs", "encapStandard": "SOT-23",
       "productDescEn": "P-Channel 20V 2.4A 0.9W Surface Mount SOT-23",
       "productCycle": "stop_product", "pdfUrl": "https://datasheet.lcsc.com/x.pdf",
       "paramVOList": [
           {"paramNameEn": "Type", "paramValueEn": "P-Channel"},
           {"paramNameEn": "Drain to Source Voltage", "paramValueEn": "20V"},
           {"paramNameEn": "RDS(on)", "paramValueEn": "110mΩ@4.5V"},
           {"paramNameEn": "Operating Temperature", "paramValueEn": "-55℃~+150℃"},
           {"paramNameEn": "Gate Threshold Voltage (Vgs(th))", "paramValueEn": "810mV"},
           {"paramNameEn": "Configuration", "paramValueEn": "-"}]}
USB = {"productCode": "C3035748", "productModel": "CH340X", "brandNameEn": "WCH",
       "catalogName": "Interface Controllers", "encapStandard": "MSOP-10",
       "productCycle": "normal",
       "paramVOList": [{"paramNameEn": "Voltage - Supply", "paramValueEn": "3.3V;5V"},
                       {"paramNameEn": "Applications Function",
                        "paramValueEn": "USB to serial;USB to Parallel"}]}
CHARGER = {"productCode": "C83783", "productModel": "BL4054B-42TPRN", "brandNameEn": "BL",
           "catalogName": "Battery Management", "encapStandard": "SOT-23-5",
           "productCycle": "normal",
           "paramVOList": [
               {"paramNameEn": "Type of Battery", "paramValueEn": "Lithium Battery"},
               {"paramNameEn": "Operating Voltage", "paramValueEn": "4.25V~6.5V"},
               {"paramNameEn": "Charge Current - Max", "paramValueEn": "800mA"},
               {"paramNameEn": "Features", "paramValueEn":
                "Constant current charging;Programmable charging current;Soft-start"}]}
IR = {"productCode": "C90464", "productModel": "VS1838B", "brandNameEn": "Vishay",
      "catalogName": "Infrared Receivers", "paramVOList": []}


@pytest.fixture
def lcsc(monkeypatch):
    """LCSC-Katalog im Test: MPN -> Produkt."""
    shop = {p["productModel"]: p for p in (FET, USB, CHARGER, IR)}
    monkeypatch.setattr(lcsc_client, "find",
                        lambda mpn, s=None: (shop.get(mpn) or {}).get("productCode"))
    monkeypatch.setattr(lcsc_client, "product", lambda code, s=None: next(
        (p for p in shop.values() if p["productCode"] == code), None))


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    cli.init_db()
    return cli


def test_produkt_in_digikey_vokabular():
    p = le.to_product(FET, de.load_map()["lcsc"])
    params = {x["ParameterText"]: x["ValueText"] for x in p["Parameters"]}
    assert p["Category"]["Name"] == "Single FETs, MOSFETs"
    assert params["Rds On (Max) @ Id, Vgs"] == "110mOhm@4.5V"
    assert params["Operating Temperature"] == "-55°C ~ +150°C"
    assert params["Supplier Device Package"] == "SOT-23"
    assert "Vgs(th) (Max) @ Id" not in params          # LCSC sagt nicht, ob typ oder max
    assert p["ProductStatus"]["Status"] == "Obsolete"
    assert p["ProductUrl"] == "https://www.lcsc.com/product-detail/C213159.html"


def test_liste_einzelner_werte_ergibt_keine_grenzen(lcsc):
    rec = le.lookup("CH340X", de.load_map())["record"]
    assert rec["category"] == "interface_controller"
    assert "supply_voltage_min" not in rec["params"]
    assert rec["params"]["protocol"] == "usb"


def test_lcsc_schreibt_mit_eigener_quelle(lcsc, db):
    res = le.enrich("WPM2015-3/TR")
    assert res["status"] == de.NEW and res["source"] == "lcsc" and res["lcsc"] == "C213159"
    assert res["record"]["params"]["fet_type"] == "p-channel"
    assert res["record"]["params"]["on_resistance"] == pytest.approx(110)
    row = db.get_connection().execute(
        "SELECT source, manufacturer FROM parts WHERE mpn = ?", ("WPM2015-3/TR",)).fetchone()
    assert tuple(row) == ("lcsc", "WILLSEMI")


def test_katalog_ohne_gruppe(lcsc):
    res = le.lookup("VS1838B", de.load_map())
    assert res["status"] == de.NO_GROUP and "Infrared Receivers" in res["note"]


def test_lade_ic_in_eigener_gruppe(lcsc):
    p = le.lookup("BL4054B-42TPRN", de.load_map())["record"]["params"]
    assert p["battery_chemistry"] == "li-ion" and p["charge_current_setting"] == "programmable"
    assert p["charge_current_max"] == pytest.approx(0.8)
    assert (p["supply_voltage_min"], p["supply_voltage_max"]) == (4.25, 6.5)


def test_lcsc_nummer_ausdruecklich_gebunden(lcsc):
    res = le.lookup("TP4054-42-SOT25-R", de.load_map(), code="C83783")
    assert res["record"]["mpn"] == "TP4054-42-SOT25-R" and res["lcsc"] == "C83783"


class _NichtsBeiDigikey:
    def search(self, keyword, limit=5, filters=None):
        return {"Products": []}


def test_digikey_rueckfall_auf_lcsc(lcsc, db):
    res = de.enrich_mpn("CH340X", client=_NichtsBeiDigikey())
    assert res["status"] == de.NEW and res["source"] == "lcsc"
    res = de.enrich_candidates(["CH340XMSOP-10", "WPM2015-3/TR"], client=_NichtsBeiDigikey())
    assert res["status"] == de.NEW and res["mpn"] == "WPM2015-3/TR"


def test_ohne_lcsc_treffer_bleibt_es_bei_digikey(lcsc, db):
    res = de.enrich_mpn("GIBTESNICHT", client=_NichtsBeiDigikey())
    assert res["status"] == de.NOT_FOUND and "DigiKey" in res["note"]
