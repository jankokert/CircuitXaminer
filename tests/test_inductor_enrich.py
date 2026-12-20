"""Spulen: Suchwort 'Serie Wert', Strom/DCR/Baugröße aus dem Namen, Gleichstand,
generische Spulen der Library-Konvention, MPN der Instanz vor dem Library-Teil."""
import os
import sys

import conventions
import partmap

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "capabilities", "parts", "skills", "enrich"))
import digikey_enrich as de  # noqa: E402


def _p(mpn, inductance="100 µH", rated="270 mA", isat="260mA", dcr="1.908Ohm Max",
       size="(3.00mm x 3.00mm)", tol="±20%", maker="Murata Electronics", status="Active"):
    params = {"Inductance": inductance, "Current Rating (Amps)": rated,
              "Current - Saturation (Isat)": isat, "DC Resistance (DCR)": dcr,
              "Size / Dimension": f'0.1" L x 0.1" W {size}', "Tolerance": tol}
    return {"ManufacturerProductNumber": mpn, "Manufacturer": {"Name": maker},
            "ProductStatus": {"Status": status}, "Category": {"Name": "Fixed Inductors"},
            "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in params.items()]}


LQH3 = "SPULE_100uH_3030_A260_1R90_20%0_murata_LQH3"


def test_suchwort_serie_und_wert():
    assert de.derive_mpn_candidates(LQH3, "100uH") == ["LQH3 100uH"]
    assert de.derive_mpn_candidates("CC2824 _470UH_A700_R200_LAIRD", "CC2824_470uH")[0] \
        == "CC2824 470uH"
    assert de.derive_mpn_candidates("SPULE_2uH20_1008_2A30_R082_20%0 ", "2uH20") == []
    assert de.series_tokens("SPULE_10uH_2520_A210_2R20_10%0_Panasonic_ELJ") == []


def test_kennwerte_aus_dem_namen():
    r = de.derive_inductor_ratings(LQH3)
    assert r["current"] == 0.26 and r["dcr"] == 1.9 and r["size"] == (30, 30)
    assert r["tolerance"] == 20.0 and "murata" in r["makers"]
    assert de._size_matches((10, 8), _p("x", size="(2.50mm x 2.00mm)"))      # Zoll 1008
    assert de._size_matches((30, 30), _p("x"))                               # metrisch 3030
    assert not de._size_matches((32, 25), _p("x"))


def _rank(products, kw="LQH3 100uH", name=LQH3):
    return de.rank_matches(products, kw, passive_value=de.derive_passive_value(name),
                           ratings=de.derive_inductor_ratings(name))


def test_gleichstand_sichtbar_und_baugroesse_entscheidet():
    ranked = _rank([_p("LQH3NPN101MMEL"), _p("LQH3NPH101MMEL", rated="430 mA"),
                    _p("LQH3NPZ101MMEL", rated="430 mA", isat="-"),
                    _p("LQH32PN101MN0L", size="(3.20mm x 2.50mm)")])
    top = ranked[0][0][0]
    assert {p["ManufacturerProductNumber"] for (s, _), p in ranked if s == top} \
        == {"LQH3NPN101MMEL", "LQH3NPH101MMEL"}


def test_serie_filtert_nachbau_und_abgekuendigt_zaehlt_weniger():
    name = "SPULE_330uH_DO3316P_A600_1R02_10%0"
    assert _rank([_p("CTDO3316PF-334", inductance="330 µH")], "DO3316P 330uH", name) == []
    ranked = de.rank_matches([_p("CC2824E474R-00", status="Obsolete"), _p("CC2824E474R-10")],
                             "CC2824 470uH")
    assert ranked[0][1]["ManufacturerProductNumber"] == "CC2824E474R-10"


def test_override_ohne_gross_kleinschreibung():
    conv = conventions.Conventions({"mpn_overrides": {LQH3: {"mpn": "LQH3NPZ101MMEL"}}})
    assert conv.mpn_override(LQH3.upper()) == "LQH3NPZ101MMEL"
    assert de.override_for({"customer": "ACME", "part_name": LQH3.upper()},
                           {"acme": {LQH3.casefold(): "LQH3NPZ101MMEL"}}) == "LQH3NPZ101MMEL"


def test_taster_schaltleistung_und_grundflaeche():
    import json
    dk_map = json.load(open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "knowledge", "digikey_map.json"), encoding="utf-8"))
    assert dk_map["category_map"]["Tactile Switches"] == "tactile_switch"
    product = {"Parameters": [
        {"ParameterText": "Circuit", "ValueText": "SPST-NO"},
        {"ParameterText": "Contact Rating @ Voltage", "ValueText": "0.05A @ 24VDC"},
        {"ParameterText": "Outline", "ValueText": "6.60mm x 6.00mm"},
        {"ParameterText": "Mounting Type", "ValueText": "Surface Mount"}]}
    params, unmapped = de.map_parameters(product, "tactile_switch", dk_map,
                                         de.load_category_schema("tactile_switch"))
    assert params["current_rating"] == 0.05 and params["rated_voltage"] == 24.0
    assert params["package"] == "6.60mm x 6.00mm" and params["switch_circuit"] == "SPST-NO"
    assert unmapped == []
