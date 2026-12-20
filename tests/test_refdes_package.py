"""Kennbuchstaben aus der RefDes und Gehäusevergleich MCU-Konfig ↔ Bestellschlüssel."""
import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "capabilities", "schematic"), os.path.join(ROOT, "capabilities", "checks")]

from conventions import Conventions  # noqa: E402
import mcu_pin_mapping_check as mpm  # noqa: E402


def test_prefix_vor_ziffer_unterstrich_bindestrich():
    p = Conventions._prefix
    assert p("R12") == "R"
    assert p("J_AIN1") == "J"
    assert p("J-SUPPLY1") == "J"
    assert p("J_DFU") == "J"
    assert p("SW_BOOT1") == "SW"
    assert p("GND") is None


def _device(pkg_cfg, part, package):
    cfg = SimpleNamespace(device={"package": pkg_cfg, "cpn": ""})
    l1 = {"components": [{"refdes": "U9", "part": part}]}
    return mpm._device_findings(cfg, l1, "U9", package=package)


def test_gehaeuse_aus_bestellschluessel_passt():
    assert _device("UFQFPN48", "STM32G431CBU6", "UFQFPN") == []


def test_gehaeuse_aus_bestellschluessel_weicht_ab():
    f = _device("UFQFPN48", "STM32G431CBT6", "LQFP")
    assert [x["level"] for x in f] == ["FEHLER"]


def test_gehaeuse_nicht_ablesbar_ist_hinweis():
    f = _device("UFQFPN48", "STM32G431CBU6", None)
    assert [x["level"] for x in f] == ["HINWEIS"]


def test_gehaeuse_im_namen():
    assert _device("LQFP100", "STM32F427VIT6_LQFP100", None) == []


def test_build_index_teile_und_ueberstrich():
    import checklib
    l1 = {"components": [{"refdes": "U6A", "refdes_base": "U6"}, {"refdes": "C1"}],
          "nets": [{"name": "3V3", "nodes": [{"refdes": "U6A", "pin": "2", "pin_name": "VCC"},
                                             {"refdes": "U6A", "pin": "4", "pin_name": "RST\\"}]}]}
    *_, func_nets, _ = checklib.build_index(l1, "U6")
    assert func_nets["VCC"] == {"3V3"} and func_nets["RST"] == {"3V3"}


def test_pin_rollen_ohne_konvention():
    conv = Conventions({"name": "leer"}) if callable(Conventions) else None
    pins = [{"pin_name": "B"}, {"pin_name": "C"}, {"pin_name": "E"}]
    assert conv.subtype_of("CMP-1693-00003-4", pins, "SEMI") == "npn"


def test_subtype_aus_bauteil_db():
    sys.path.insert(0, os.path.join(ROOT, "app"))
    import partmap
    assert partmap.subtype_from_row({"category": "bjt", "params": {"transistor_type": "PNP"}}) == "pnp"
    assert partmap.subtype_from_row({"category": "mosfet", "params": {"fet_type": "n-channel"}}) == "nmos"
    assert partmap.subtype_from_row({"category": "bjt", "params": {"transistor_type": "2 NPN (Dual)"}}) is None


def test_bauteilname_zerlegen():
    kicad = Conventions({"part_name_regex":
                         r"^(?P<library>[^:]*):(?P<name>[^(]+?)\s*(?:\((?P<package>.*)\))?$"})
    assert kicad.split_part("Lib_IC:LAN8710A-EZC(QFN32)") == {
        "part_label": "LAN8710A-EZC", "part_library": "Lib_IC", "part_package": "QFN32"}
    assert kicad.split_part("Lib_RCL:C") == {
        "part_label": "C", "part_library": "Lib_RCL", "part_package": None}
    assert kicad.split_part("ohne Bibliothek")["part_label"] == "ohne Bibliothek"  # passt nicht
    pulsonix = Conventions({"part_name_regex": r"^(?P<name>[^_]+)"})
    assert pulsonix.split_part("AD7124-8_TSSOP24")["part_label"] == "AD7124-8"
    assert Conventions({}).split_part("A_B:C") == {                # ohne Regel: ganzer Name
        "part_label": "A_B:C", "part_library": None, "part_package": None}
    assert Conventions({}).split_part(None)["part_label"] is None
