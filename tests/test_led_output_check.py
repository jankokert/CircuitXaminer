"""led_output_check: LED-Ausgänge gegen die erklärte Beschaltung (led_wiring)."""
import os

import checklib
import led_output_check as loc
import mode_types
from check_paths import KNOWLEDGE

FS = {"led_outputs": [
    {"id": "LED_0", "pins": ["LED_0"], "wiring_mode": "LED_0",
     "function_mode": "LED_0_FUNCTION", "default_function": "LINKUP_TXRX_ACTIVITY",
     "default_enabled": True, "polarity": "autosense"},
    {"id": "LED_1", "pins": ["LED_1"], "wiring_mode": "LED_1", "default_enabled": False,
     "enable_hint": "Pin-Mux setzen", "polarity": "autosense"},
    {"id": "LINK_ST", "pins": ["LINK_ST/PHYAD_2"], "wiring_mode": "LINK_ST_LED",
     "fixed_function": "Link-Status", "polarity": "active_high",
     "polarity_hint": "Polaritätsbit"}]}
IC_PINS = {"LED_0", "LED_1", "LINK_ST/PHYAD_2"}


def _model(nets, comps=()):
    """nets: {Netz: [(RefDes, Pin, Pin-Name)]}; N5 ist der PHY."""
    phy = {"refdes": "N5", "kind": "IC"}
    return {"components": [phy, *comps],
            "nets": [{"name": n, "nodes": [{"refdes": r, "pin": p, "pin_name": pn}
                                           for r, p, pn in nodes]}
                     for n, nodes in nets.items()]}


R = lambda rd: {"refdes": rd, "kind": "R"}                       # noqa: E731
D = lambda rd: {"refdes": rd, "kind": "SEMI"}                    # noqa: E731
X = {"refdes": "X1", "kind": "CONN"}

# LED_0: R1 + V1 nach GND (active high), LED_1 offen, LINK_ST über Stecker
LED0_GND = {"LED0_NET": [("N5", "3", "LED_0"), ("R1", "1", "1")],
            "MID": [("R1", "2", "2"), ("V1", "A", "A")],
            "GND": [("V1", "K", "K")]}


def _tags(f):
    return sorted((x["level"], x["tag"]) for x in f)


def test_undeclared_wired_pin_warns():
    f = loc.check(FS, _model(LED0_GND, [R("R1"), D("V1")]), "N5", {}, IC_PINS)
    assert _tags(f) == [("WARNUNG", "LED_UNDECLARED")]
    assert "nach GND" in f[0]["msg"] and f[0]["refs"] == ["N5", "R1", "V1"]


def test_declared_matches_and_function_hint():
    f = loc.check(FS, _model(LED0_GND, [R("R1"), D("V1")]), "N5",
                  {"LED_0": "TO_GND", "LED_0_FUNCTION": "LINKUP_ONLY"}, IC_PINS)
    assert _tags(f) == [("HINWEIS", "LED_FIRMWARE"), ("OK", "LED_MATCH")]
    assert "LINKUP_ONLY" in next(x for x in f if x["level"] == "OK")["msg"]


def test_mismatch_open_and_none():
    m = _model(LED0_GND, [R("R1"), D("V1")])
    assert _tags(loc.check(FS, m, "N5", {"LED_0": "TO_SUPPLY"}, IC_PINS)) == [
        ("WARNUNG", "LED_WIRING_MISMATCH")]
    assert _tags(loc.check(FS, m, "N5", {"LED_0": "NONE"}, IC_PINS)) == [
        ("WARNUNG", "LED_NOT_EXPECTED")]
    f = loc.check(FS, m, "N5", {"LED_0": "TO_GND", "LED_0_FUNCTION": "LINKUP_TXRX_ACTIVITY",
                                "LED_1": "OFF_BOARD"}, IC_PINS)
    assert _tags(f) == [("OK", "LED_MATCH"), ("WARNUNG", "LED_MISSING")]


def test_off_board_led1_needs_firmware_and_net_name_hint():
    nets = {"PHY_LED_0": [("N5", "4", "LINK_ST/PHYAD_2"), ("X1", "133", "133")],
            "PHY_LED_1": [("N5", "6", "LED_1"), ("X1", "135", "135")]}
    f = loc.check(FS, _model(nets, [X]), "N5",
                  {"LED_1": "OFF_BOARD", "LINK_ST_LED": "OFF_BOARD"}, IC_PINS)
    assert _tags(f) == [("HINWEIS", "LED_FIRMWARE"), ("HINWEIS", "LED_NET_NAME"),
                        ("OK", "LED_MATCH"), ("OK", "LED_MATCH")]
    assert "LED_0" in next(x for x in f if x["tag"] == "LED_NET_NAME")["msg"]


def test_active_high_output_to_supply_needs_polarity():
    nets = {"LS": [("N5", "4", "LINK_ST/PHYAD_2"), ("R2", "1", "1")],
            "VDDIO": [("R2", "2", "2")]}
    f = loc.check(FS, _model(nets, [R("R2")]), "N5", {"LINK_ST_LED": "TO_SUPPLY"}, IC_PINS)
    assert _tags(f) == [("HINWEIS", "LED_FIRMWARE"), ("OK", "LED_MATCH")]
    assert "Polaritätsbit" in next(x for x in f if x["level"] == "HINWEIS")["msg"]


def test_adin1100_factsheet_led_modes():
    fs = checklib.load_factsheet(os.path.join(KNOWLEDGE, "factsheets", "adin1100.yaml"))
    by = {m["mode_id"]: m for m in fs["modes"]}
    assert by["LED_1"]["options"] == mode_types.MODE_TYPES["led_wiring"]["options"]
    assert "TXRX_ACTIVITY" in by["LED_1_FUNCTION"]["options"]
    assert {e["wiring_mode"] for e in fs["led_outputs"]} <= set(by)
    addr = next(s for s in fs["mode_straps"] if s["sets_mode"] == "PHY_ADDRESS")
    assert addr["encoding"]["ADDR_5"] == {"AD0": "high", "AD1": "low", "AD2": "high"}
