"""DigiKey-Anreicherung: Spannungscode in Typnummern (Z-/TVS-Dioden) und die Zuordnung
der DigiKey-Kategorien zu unseren Gruppen (category_map/category_refine + Schema).

Ohne Netz und ohne DB: reine Funktionen von digikey_enrich und die Zuordnungsdatei."""
import os
import sys

import pytest

from partsdb import cli

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "capabilities", "parts", "skills", "enrich"))
import digikey_enrich as de  # noqa: E402


def _product(mpn, category, params, maker="Hersteller"):
    return {"ManufacturerProductNumber": mpn, "Manufacturer": {"Name": maker},
            "ProductStatus": {"Status": "Active"}, "Category": {"Name": category},
            "Parameters": [{"ParameterText": k, "ValueText": v} for k, v in params.items()]}


@pytest.mark.parametrize("token, expected", [
    ("BZM55B5V10", ["BZM55B5V1"]),             # nachgestellte Null weg
    ("MM5Z4V30", ["MM5Z4V3"]),
    ("BZX384C10V0", ["BZX384C10"]),            # ganze Spannung ohne 'V'
    ("ZM4733A5V10", ["ZM4733A"]),              # vollständige Typnummer: Code nicht anhängen
    ("ZM4749A-24V0", ["ZM4749A"]),
    ("SMAJ6V50A", ["SMAJ6V5A", "SMAJ6.5A"]),   # TVS: zusätzlich mit Punkt
    ("SMAJ12V0A", ["SMAJ12A"]),
    ("TGL34-6V80C", ["TGL34-6V8C", "TGL34-6.8C"]),
    ("BZX84C4V7", []),                         # schon Hersteller-Schreibweise
    ("TPS7A4401", []),                         # kein Spannungscode
    ("LT8606", []),
])
def test_voltage_code_candidates(token, expected):
    assert de.voltage_code_candidates(token) == expected


def test_zener_candidates_follow_library_spelling():
    """Die Hersteller-Schreibweise steht direkt hinter der Library-Fassung."""
    assert de.derive_mpn_candidates("5V10_BZM55B_UMELF_ZD", "BZM55B5V10") == [
        "BZM55B5V10", "BZM55B5V1"]
    assert de.derive_mpn_candidates("22V0_ZM4748A_MELF_ZD", "ZM4748A22V0")[:2] == [
        "ZM4748A22V0", "ZM4748A"]


def test_generic_prefix_optocoupler():
    """Bauteilart-Präfix vorne im Namen ist keine Teilenummer."""
    assert de.derive_mpn_candidates("OPTOKOP_HCPL0601", "HCPL0601") == ["HCPL0601"]


def test_name_voltage_fits():
    assert de.name_voltage_fits(5.1, [None, 5.1, None]) is True
    assert de.name_voltage_fits(5.1, [None, 4.7, None]) is False
    assert de.name_voltage_fits(5.1, [None, None]) is None
    # TVS nach Nenn-Durchbruchspannung benannt: 6,8 V nominal, 6,45 V min, 5,8 V Arbeitsspannung
    assert de.name_voltage_fits(6.8, [None, None, 5.8], breakdown_min=6.45) is True
    assert de.name_voltage_fits(12.0, [None, None, 5.8], breakdown_min=6.45) is False


def test_zener_voltage_ranks_variant():
    """Der Spannungscode im Namen wählt die Z-Diode mit passender Zenerspannung."""
    z47 = _product("ZM4733", "Zener Diodes - Single", {"Voltage - Zener (Nom) (Vz)": "4.7 V"})
    z51 = _product("ZM4733A", "Zener Diodes - Single", {"Voltage - Zener (Nom) (Vz)": "5.1 V"})
    ranked = de.rank_matches([z47, z51], "ZM4733", target_voltage=5.1)
    assert ranked[0][1]["ManufacturerProductNumber"] == "ZM4733A"


def test_norm_mpn_ignores_spaces():
    assert de._norm_mpn("SFH 309 FA") == de._norm_mpn("SFH309FA")
    assert de.mpn_relation("PCF85063TP", "PCF85063TP/1,118") == "bestellbar"


DK_MAP = de.load_map()


@pytest.mark.parametrize("dk_category, params, group", [
    ("Real Time Clocks", {}, "rtc"),
    ("LED Drivers", {}, "led_driver"),
    ("RF Switches", {}, "rf_switch"),
    ("RF Transceiver Modules and Modems", {}, "rf_module"),
    ("Controllers", {"Function": "Bridge, USB to UART"}, "interface_controller"),
    ("Special Purpose Regulators", {}, "power_management"),
    ("Hot Swap Controllers", {}, "power_management"),
    ("Microprocessors", {}, "mpu"),
    ("Sensor and Detector Interfaces", {}, "sensor_interface"),
    ("Modems - ICs and Modules", {}, "modem"),
    ("Phototransistors", {}, "phototransistor"),
    ("Solid State Relays (SSR)", {}, "ssr"),
    ("Motor Drivers, Controllers", {}, "motor_driver"),
    ("ADCs/DACs - Special Purpose", {"Type": "DAC"}, "dac"),
    ("ADCs/DACs - Special Purpose", {"Type": "Inductance-to-Digital Converter"}, "adc"),
])
def test_category_mapping(dk_category, params, group):
    assert de.resolve_category(_product("X", dk_category, params), DK_MAP) == (dk_category, group)


def test_every_mapped_group_has_schema():
    """Jede Gruppe aus category_map/category_refine hat ein Schema — sonst bleibt die
    MPN trotz Zuordnung leer."""
    groups = set(DK_MAP["category_map"].values())
    for rules in DK_MAP["category_refine"].values():
        if isinstance(rules, list):
            groups |= {r["category"] for r in rules}
    for group in sorted(groups):
        assert cli.load_category_schema(group)["category"] == group


NEW_GROUPS = ("rtc", "led_driver", "rf_switch", "interface_controller", "motor_driver", "mpu",
              "sensor_interface", "modem", "phototransistor", "ssr")


@pytest.mark.parametrize("group", NEW_GROUPS)
def test_parameter_map_targets_exist(group):
    """Einfache Ziele der parameter_map (ohne '__'-Handler) sind Felder des Schemas."""
    fields = cli.load_category_schema(group)["fields"]
    for name, target in DK_MAP["parameter_map"][group].items():
        if not target.startswith("__"):
            assert target in fields, f"{group}: {name} -> {target}"


def test_rtc_record():
    rtc = _product("PCF85063TP/1Z", "Real Time Clocks", {
        "Type": "Clock/Calendar", "Features": "Alarm, Leap Year, Square Wave Output",
        "Interface": "I²C, 2-Wire Serial", "Voltage - Supply": "0.9V ~ 5.5V",
        "Current - Timekeeping (Max)": "0.6µA @ 3.3V", "Mounting Type": "Surface Mount",
        "Supplier Device Package": "8-HWSON (2x3)"}, maker="NXP USA Inc.")
    dk_category, group = de.resolve_category(rtc, DK_MAP)
    record, _ = de.build_record(rtc, group, DK_MAP)
    p = record["params"]
    assert group == "rtc" and p["interface"] == "i2c" and p["package"] == "8-HWSON (2x3)"
    assert p["supply_voltage_min"] == 0.9 and p["quiescent_current_max"] == 0.6
    assert cli.validate_params("rtc", p) == []
