"""LEDs: Subtyp aus der Konvention, Symbol, Bauteilgruppe, Farbabgleich beim Enrichment."""
import os
import sys

import conventions
import partmap
import symbol_lib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "capabilities", "parts", "skills", "enrich"))
import digikey_enrich as de  # noqa: E402


def _led(part="LED_GREEN_0603_HSMG-C190"):
    pins = [{"pin": "1", "pin_name": "K", "role": "cathode", "grid": [94.0, -112.0]},
            {"pin": "2", "pin_name": "A", "role": "anode", "grid": [102.0, -112.0]}]
    conv = conventions.Conventions({"device_subtype": [
        {"part_regex": "(?:^|[_ ])LED(?=[_ ]|$)", "subtype": "led"}]})
    return {"refdes": "V21", "kind": "SEMI", "part": part, "pins": pins,
            "device_subtype": conv.subtype_of(part, pins, "SEMI")}


def test_led_subtype_symbol_and_group():
    c = _led()
    assert c["device_subtype"] == "led"
    assert symbol_lib.match(c)["name"] == "led"
    assert partmap.guess_category(c) == "led"
    assert _led("D_BAS52_SOD523")["device_subtype"] is None   # keine LED
    assert _led("CONTROLLED_X")["device_subtype"] is None                # 'LED' nur als Token


def test_led_colors_from_name():
    assert de.derive_led_colors("LED_GREEN_0603_HSMG-C190") == {"green"}
    assert de.derive_led_colors("LED_ROT/GRÜN_PLCC4_LSGT77K") == {"red", "green"}
    assert de.derive_led_colors("LED_R+G+B_ASMT-YTB2") == {"red", "green", "blue"}
    assert de.derive_led_colors("LED_LRTB-GVTG_OSRAM") is None           # Farbe nicht genannt
    assert de.derive_led_colors("BAS52_RED") is None                     # keine LED
    assert de.led_color_matches({"red", "green"}, "Red, Green")
    assert not de.led_color_matches({"green"}, "Blue")


def test_led_value_is_no_mpn_candidate():
    """Value 'PLCC4' (Gehäuse) bzw. 'GREEN/RED' (Farben) ist keine Teilenummer."""
    assert "PLCC4" not in de.derive_mpn_candidates("LED_GRÜN_PLCC4_KA3528AMGC", "PLCC4")
    assert de.derive_mpn_candidates("LED_GREEN/RED_LSLPS_OSRAM", "GREEN/RED") == []
