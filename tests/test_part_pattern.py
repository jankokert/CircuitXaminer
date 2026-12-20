"""Bestellschlüssel-Muster der Factsheets (capabilities/checks/part_pattern.py)."""
import glob
import os

import pytest
import yaml

import part_pattern as pp

TPS = "TPS388C06<code>[RTE][R][-Q1]"
TPS_OPT = {"code": {"pattern": "[0-9]{3}", "values": {"001": "Schwellensatz 001"}}}
LT = "LT8440<grade>[S8E][#[TR[M]]PBF]"
LT_OPT = {"grade": {"values": {"R": "-55 … 150 °C"}}}


def test_library_name_lasst_optionen_offen():
    m = pp.match(TPS, TPS_OPT, "TPS388C06001")
    assert m["options"] == {"code": "001"} and not m["complete"]


def test_volle_mpn_mit_trennzeichen_egal():
    for cand in ("TPS388C06001RTERQ1", "TPS388C06001RTER-Q1"):
        m = pp.match(TPS, TPS_OPT, cand)
        assert m["complete"] and m["options"]["code"] == "001"


def test_fester_anfang_muss_vollstaendig_sein():
    assert pp.match(TPS, TPS_OPT, "TPS388") is None
    assert pp.match(TPS, TPS_OPT, "TPS54061") is None


def test_verschachtelte_gruppen_und_offene_option():
    assert pp.match(LT, LT_OPT, "LT8440RS8E#TRMPBF")["complete"]
    m = pp.match(LT, LT_OPT, "LT8440")                 # Library: nur der Grundtyp
    assert m["options"] == {"grade": None}


def test_unbekannter_optionswert_ist_kein_treffer():
    assert pp.match("ADIN1100<temp>CPZ[-R7]", {"temp": {"values": {"B": "", "C": ""}}},
                    "ADIN1100XCPZ") is None


def test_leerer_code_nur_wenn_der_kandidat_weitergeht():
    pat, opt = "DS3231M<package>[V][<packing>]", {"package": {"values": {"Z": "8 SO", "": "16 SO"}},
                                                   "packing": {"values": {"TRL": "Rolle"}}}
    assert pp.match(pat, opt, "DS3231MZ+TRL")["options"]["package"] == "Z"
    assert pp.match(pat, opt, "DS3231M+TRL")["options"]["package"] == ""
    assert pp.match(pat, opt, "DS3231M+")["options"]["package"] is None   # mehrdeutig: offen
    found = pp.match(pat, opt, "DS3231M+TRL")["options"]
    pins = [{"name": "GND", "pin_numbers": {"Z": ["5"], "": ["13"]}}]
    assert pp.bonding(pat, pins, found)[1].keys() == {"13"}


def test_validierung():
    assert pp.validate(TPS, TPS_OPT) == []
    assert any("<code>" in e for e in pp.validate(TPS, {}))
    assert any("[" in e for e in pp.validate("A[B", {}))


def test_best_factsheet_db_mpn_vor_library():
    idx = [{"file": "tps.yaml", "part_number": TPS, "part_options": TPS_OPT},
           {"file": "lt.yaml", "part_number": LT, "part_options": LT_OPT}]
    comp = {"part": "LT8440_SO8", "mpn_override": None}
    fs, m, src = pp.best_factsheet(idx, pp.candidates(comp, db_mpn="LT8440RS8E#PBF"))
    assert fs["file"] == "lt.yaml" and m["options"]["grade"] == "R" and src[0] == "Bauteil-DB"


def test_kandidat_aus_kicad_symbolnamen():
    comp = {"part": "Lib_Regulators:TPS62A02ADRLR(SOT-563-6)"}
    assert pp.candidates(comp) == [("Library", "TPS62A02ADRLR")]
    assert pp.candidates({"part": "LT8440_SO8"}) == [("Library", "LT8440")]


def test_alle_factsheets_haben_gueltiges_muster():
    root = os.path.join(os.path.dirname(__file__), "..", "knowledge", "factsheets")
    for f in glob.glob(os.path.join(root, "*.yaml")):
        fs = yaml.safe_load(open(f, encoding="utf-8")) or {}
        if fs.get("part_number"):
            opts = pp.resolve_options(fs.get("part_options"))
            assert pp.validate(fs["part_number"], opts) == [], f


CODES = {"ti": {"manufacturer": "Texas Instruments", "options": {
    "package": {"meaning": "Gehäuse", "values": {"DCK": "SC70", "DBV": "SOT-23"},
                "sources": [{"cite": "X"}]}}}}


def test_herstellerwissen_only_und_eigene_werte():
    o = pp.resolve_options({"package": {"values_from": "ti.package", "only": ["DCK"],
                                        "values": {"DCK": "SC70-6"}}}, CODES)["package"]
    assert o["values"] == {"DCK": "SC70-6"} and o["meaning"] == "Gehäuse"
    assert o["from"] == "Texas Instruments" and o["sources"] == [{"cite": "X"}]
    assert pp.match("TMUX1119<package>", o and {"package": o}, "TMUX1119DCKR")


def test_herstellerwissen_fehler():
    with pytest.raises(pp.PatternError):
        pp.resolve_options({"package": {"values_from": "ti.gibtsnicht"}}, CODES)
    with pytest.raises(pp.PatternError):
        pp.resolve_options({"package": {"values_from": "ti.package", "only": ["XYZ"]}}, CODES)
    assert pp.validate("A<package>", {"package": {"values_from": "ti.package"}})


def test_echte_teilenummern_mit_herstellerwissen():
    root = os.path.join(os.path.dirname(__file__), "..", "knowledge", "factsheets")

    def m(fn, cand):
        fs = yaml.safe_load(open(os.path.join(root, fn), encoding="utf-8"))
        return pp.match(fs["part_number"], pp.resolve_options(fs["part_options"]), cand)
    assert m("tlv803e.yaml", "TLV803EA26DBZRG4")["options"]["material"] == "G4"
    assert m("ad7124-8.yaml", "AD7124-8WBBCPZ-RL7")["options"] == {
        "qual": "W", "grade": "BB", "package": "CP", "material": "Z", "packing": "RL7"}
    assert m("lt8440.yaml", "LT8440RS8E#TRMPBF")["options"]["packing"] == "TRM"
    assert m("stm32h573.yaml", "STM32H563AII3QTR")["options"]["flash"] == "I"
    assert m("atsaml21e17b.yaml", "ATSAML21E17B-MUT")["options"]["packing"] == "T"


def test_display_ohne_spitze_klammern():
    assert pp.display(TPS) == "TPS388C06{code}"  # Testmuster mit fester Kanalzahl
    assert pp.display("STM32H5<sub>AII<temp>Q[TR]") == "STM32H5{sub}AII{temp}Q"


def test_neue_instanzen_nur_ohne_vorhandene_und_bestueckt():
    import check_project
    sheets = {"B1": {"components": [
        {"refdes": "N12", "refdes_base": "N12", "part": "TPS388C06001_WQFN16"},
        {"refdes": "N10", "refdes_base": "N10", "part": "TPS54061_DFN8"},            # schon Instanz
        {"refdes": "N3", "refdes_base": "N3", "part": "TMUX1119_SC70-6", "dnp": True},  # unbestückt
        {"refdes": "R1", "refdes_base": "R1", "part": "10K0_0603"}]}}
    new = check_project.find_new_instances(sheets, {"instances": {"N10": {"factsheet": "tps54061.yaml"}}})
    assert [(n["refdes"], n["factsheet"]) for n in new] == [("N12", "tps388c06-q1.yaml")]
