"""DigiKey-Einzelanreicherung über alle MPN-Kandidaten (digikey_enrich.enrich_candidates):
Kandidaten aus Name/Wert/Klammer (Reihenfolge `mpn_sources` der Konvention), exakter
Treffer ohne Rückfrage, Auswahl bei nur ähnlichen Treffern, Clone-Hersteller, kein
Treffer; Gruppen ethernet_phy (MII/RMII), diode_array, Steckersockel. Dazu die
MPN je Bauteilname in project.cix (`part_mpns`).

DigiKey ist gemockt (kein Netz); geschrieben wird in eine Wegwerf-DB in tmp_path."""
import os
import sys

import pytest

from partsdb import cli

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "capabilities", "parts", "skills", "enrich"))
import digikey_enrich as de  # noqa: E402


def _product(mpn, category, params, maker="Microchip Technology", status="Active"):
    return {"ManufacturerProductNumber": mpn, "Manufacturer": {"Name": maker},
            "ProductStatus": {"Status": status}, "Category": {"Name": category},
            "Description": {"ProductDescription": f"{mpn} Testteil"},
            "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in params.items()]}


PHY = _product("LAN8710A-EZC", "Drivers, Receivers, Transceivers", {
    "Type": "Transceiver", "Protocol": "MII, RMII", "Number of Drivers/Receivers": "4/4",
    "Duplex": "Full", "Data Rate": "100Mbps", "Voltage - Supply": "1.6V ~ 3.6V",
    "Supplier Device Package": "32-QFN-EP (5x5)"})
_BAT = {"Diode Configuration": "1 Pair Common Anode", "Technology": "Schottky",
        "Voltage - DC Reverse (Vr) (Max)": "30 V",
        "Current - Average Rectified (Io) (per Diode)": "200mA",
        "Voltage - Forward (Vf) (Max) @ If": "800 mV @ 100 mA",
        "Supplier Device Package": "SOT-23-3 (TO-236)"}
BAT_CLONE = _product("BAT54A", "Single Diodes", _BAT, maker="GOODWORK")
BAT_ORIG = _product("BAT54ALT1G", "Diode Arrays", _BAT, maker="onsemi")
MODULE_OLD = _product("ESP32-WROOM-32-N4", "RF Transceiver Modules and Modems",
                      {"Package / Case": "38-SMD Module"}, maker="Espressif Systems",
                      status="Obsolete")
MODULE = _product("ESP32-WROOM-32E-N4", "RF Transceiver Modules and Modems",
                  {"Package / Case": "38-SMD Module"}, maker="Espressif Systems")
ARINC = _product("EPXBH10Q2PB", "ARINC Inserts", {"Number of Positions": "10"},
                 maker="Radiall USA, Inc.")
SD_SOCKET = _product("DM3AT-SF-PEJM5", "PC Card Sockets", {
    "Card Type": "Secure Digital - microSD™", "Number of Positions": "10 (8 + 2)",
    "Mounting Type": "Surface Mount, Right Angle"}, maker="Hirose Electric Co Ltd")
USB_B = _product("0675031020", "USB, DVI, HDMI Connector Assemblies", {
    "Connector Type": "USB - mini B", "Number of Contacts": "5",
    "Current Rating (Amps)": "1A", "Voltage - Rated": "30VAC/DC"}, maker="Molex")


class FakeClient:
    """Je Suchwort die hinterlegten Produkte: `by_keyword` explizit, sonst alle, deren
    MPN mit dem Suchwort beginnt (wie die Stichwortsuche bei einer HTN)."""

    def __init__(self, products, by_keyword=None):
        self.products, self.by_keyword, self.calls = products, by_keyword or {}, []

    def search(self, keyword, limit=5, filters=None):
        self.calls.append(keyword)
        if keyword in self.by_keyword:
            return {"Products": self.by_keyword[keyword]}
        return {"Products": [p for p in self.products if p["ManufacturerProductNumber"]
                             .upper().startswith(keyword.upper())]}


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    cli.init_db()
    return cli


# --- Kandidaten -----------------------------------------------------------------------

def test_zerlegter_name_wird_nicht_am_unterstrich_getrennt():
    # Vorher: 'MICRO_SD' -> 'MICRO' (Ableitung trennte den schon zerlegten Namen erneut)
    cands = de.mpn_candidates("Lib_Conn:MICRO_SD(TFC-WXCP11-08-LF)", "TFC-WXCP11-08-LF",
                              "MICRO_SD", "TFC-WXCP11-08-LF")
    assert "MICRO" not in cands and cands[0] == "MICRO_SD"
    assert "TFC-WXCP11-08-LF" in cands


def test_wert_mit_klammer_liefert_beide_teile():
    assert de.split_bracket("BH10S(B-D-02x5-LF)") == ["BH10S", "B-D-02x5-LF"]
    assert de.split_bracket("LM393") == ["LM393"]
    cands = de.mpn_candidates("Lib:BH10S", "BH10S(B-D-02x5-LF)", "BH10S", None, ["value"])
    assert cands[:1] == ["BH10S"] and "B-D-02x5-LF" in cands
    assert not any(c.endswith("-") for c in cands)        # Grundnummer ohne Bindestrich


def test_klammerangabe_nur_wenn_sie_wie_eine_teilenummer_aussieht():
    assert de.mpn_candidates(None, None, None, "QFN32", ["package"]) == []
    assert de.mpn_candidates(None, None, None, "SOT23-3", ["package"]) == []
    assert de.mpn_candidates(None, None, None, "TFC-WXCP11-08-LF",
                             ["package"]) == ["TFC-WXCP11-08-LF"]


def test_reihenfolge_der_quellen():
    args = ("Lib:ESP-WROOM-32", "ESP32-WROOM-32E-N4", "ESP-WROOM-32", None)
    assert de.mpn_candidates(*args)[0] == "ESP-WROOM-32"                 # Vorgabe: Name zuerst
    assert de.mpn_candidates(*args, ["value", "package", "name"])[0] == "ESP32-WROOM-32E-N4"


def test_konvention_nennt_die_quellen():
    import conventions
    conv = conventions.Conventions({"mpn_sources": [
        {"part_regex": "^Lib_Conn:", "from": ["package", "value"]},
        {"from": ["value", "name", "unbekannt"]}]})
    assert conv.mpn_sources("Lib_Conn:MICRO_SD(X)") == ["package", "value"]
    assert conv.mpn_sources("Lib_IC:U") == ["value", "name"]        # Unbekanntes fällt weg
    assert conventions.Conventions({}).mpn_sources("x") == list(conventions.MPN_SOURCE_FIELDS)
    assert tuple(conventions.MPN_SOURCE_FIELDS) == de.MPN_SOURCES


# --- Suche über alle Kandidaten --------------------------------------------------------

def test_zweiter_kandidat_trifft_exakt(db):
    # Name trifft nur eine ältere Variante; der Wert nennt das bestückte Modul
    client = FakeClient([MODULE_OLD, MODULE], {"ESP-WROOM-32": [MODULE_OLD]})
    res = de.enrich_candidates(["ESP-WROOM-32", "ESP32-WROOM-32E-N4"], client=client)
    assert res["status"] == de.NEW and res["mpn"] == "ESP32-WROOM-32E-N4"
    assert res["category"] == "rf_module" and client.calls == res["searched"]


def test_suche_endet_beim_ersten_exakten_treffer():
    client = FakeClient([PHY])
    found = de.search_candidates(client, ["LAN8710A-EZC", "LAN8710A"], de.load_map())
    assert found["exact"]["dk_mpn"] == "LAN8710A-EZC" and client.calls == ["LAN8710A-EZC"]


def test_nur_aehnliche_treffer_fuehren_zur_auswahl(db):
    client = FakeClient([], {"ESP-WROOM-32": [MODULE_OLD]})
    res = de.enrich_candidates(["ESP-WROOM-32"], client=client)
    assert res["status"] == de.CHOICE and [h["dk_mpn"] for h in res["hits"]] == \
        ["ESP32-WROOM-32-N4"]
    assert cli.query(where=["mpn=ESP32-WROOM-32-N4"]) == []          # nichts geschrieben
    chosen = de.enrich_product(res["hits"][0]["product"], res["hits"][0]["dk_mpn"])
    assert chosen["status"] == de.NEW and chosen["category"] == "rf_module"


def test_clone_hersteller_ist_nie_der_exakte_treffer(db):
    # Exakt nur beim Clone-Hersteller -> HTN zu kurz -> Auswahl, Original vorn
    client = FakeClient([BAT_CLONE, BAT_ORIG])
    res = de.enrich_candidates(["BAT54A"], client=client)
    assert res["status"] == de.CHOICE and "zu kurz" in res["note"]
    assert res["hits"][0]["dk_mpn"] == "BAT54ALT1G" and res["hits"][-1]["clone"]
    assert "goodwork" in de.clone_set(de.load_map())


def test_ohne_treffer_mit_gruppe_wird_nichts_zugeordnet(db):
    client = FakeClient([], {"BH10S": [ARINC]})
    res = de.enrich_candidates(["BH10S", "B-D-02x5-LF"], client=client)
    assert res["status"] == de.NOT_FOUND and res["hits"] == []
    assert "nicht geführt" in res["note"] and "ARINC Inserts" in res["note"]


def test_zufallstreffer_der_stichwortsuche_nicht_zur_auswahl():
    assert de.similar_mpn("ESP-WROOM-32", "ESP32-WROOM-32-N4")
    assert de.similar_mpn("LM393", "LM393DR")
    assert not de.similar_mpn("BH10", "EM6HD16EWBH-10IH")


# --- Gruppen ---------------------------------------------------------------------------

def test_ethernet_phy_mit_mii_und_rmii():
    res = de.prepare_product(PHY, "LAN8710A-EZC", de.load_map())
    assert res["status"] is None and res["category"] == "ethernet_phy"
    assert res["record"]["params"]["mac_interface"] == "mii, rmii"
    assert res["record"]["params"]["channels"] == 4


@pytest.mark.parametrize("raw, expect", [
    ("1 Pair Common Anode", ("common_anode", 2)),
    ("1 Pair Common Cathode", ("common_cathode", 2)),
    ("1 Pair Series Connection", ("series", 2)),
    ("2 Independent", ("independent", 2)),
    ("Single", (None, None)),
])
def test_diodenkonfiguration(raw, expect):
    assert de.parse_diode_configuration(raw) == expect


@pytest.mark.parametrize("product", [BAT_ORIG, BAT_CLONE])
def test_dioden_array_auch_aus_single_diodes(product):
    res = de.prepare_product(product, product["ManufacturerProductNumber"], de.load_map())
    p = res["record"]["params"]
    assert res["category"] == "diode_array"
    assert (p["configuration"], p["channels"], p["forward_current"]) == ("common_anode", 2, 0.2)


@pytest.mark.parametrize("product, positions", [(SD_SOCKET, 10), (USB_B, 5)])
def test_stecker_sockel_gehoeren_zu_connector(product, positions):
    res = de.prepare_product(product, product["ManufacturerProductNumber"], de.load_map())
    assert res["category"] == "connector"
    assert res["record"]["params"]["positions"] == positions


# --- MPN je Bauteilname in project.cix ---------------------------------------------------

def test_part_mpns_mit_doppelpunkt_im_schluessel(tmp_path):
    import yaml
    import project_yaml
    p = tmp_path / "project.cix"
    p.write_text('project: "X"\n', encoding="utf-8")
    assert project_yaml.set_path(p, ["part_mpns", "Lib_IC:LAN8710A-EZC(QFN32)"],
                                 "LAN8710A-EZC") == "added"
    assert project_yaml.set_path(p, ["part_mpns", "Lib_IC:LAN8710A-EZC(QFN32)"],
                                 "LAN8710AI-EZK") == "updated"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert data["part_mpns"] == {"Lib_IC:LAN8710A-EZC(QFN32)": "LAN8710AI-EZK"}


def test_part_mpns_legt_die_mpn_der_instanz_fest():
    import partmap
    try:
        partmap.use_part_mpns({"Lib:ESP-WROOM-32": "ESP32-WROOM-32E-N4"})
        assert partmap.instance_mpn({"part": "Lib:ESP-WROOM-32"}) == "ESP32-WROOM-32E-N4"
        assert partmap.instance_mpn({"part": "Lib:ESP-WROOM-32",
                                     "mpn_override": "ATTR"}) == "ATTR"   # Attribut vor Projekt
    finally:
        partmap.use_part_mpns(None)


def test_wert_mit_aufzaehlung_liefert_abschnitte():
    """'1N5822/SS34/SMA', 'TB2 DG306-5.0-2P': die Abschnitte sind Kandidaten, Werte mit
    Einheit, Maße und Gehäusekürzel nicht."""
    assert de.mpn_candidates(None, "1N5822/SS34/SMA")[:3] == ["1N5822/SS34/SMA", "1N5822", "SS34"]
    assert "UPZ2012E-601-2R0TF" in de.mpn_candidates(None, "600R/2A/UPZ2012E-601-2R0TF")
    assert "IR333-A" in de.mpn_candidates(None, "LED/IR333-A/5mm")
    assert de.mpn_candidates(None, "TB2 DG306-5.0-2P")[0] == "DG306-5.0-2P"
    assert de.mpn_candidates(None, "47uF/6.3V/20%/X5R/C0805") == ["47uF/6.3V/20%/X5R/C0805"]
    assert not {"25ppm", "5x3.2mm"} & set(de.mpn_candidates(None, "Q50MHz/25ppm/3V/4P/5x3.2mm"))
