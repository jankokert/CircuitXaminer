"""connector_pinout_check.check_standards: Stecker gegen feste Belegungen."""
import checklib
import connector_pinout_check as cpc
import led_output_check
import pinout_table

KNOW = cpc.load_standards()
SIG = KNOW["signals"]


def _comps():
    out = [{"refdes": f"X42.{i}", "refdes_base": "X42", "kind": "CONN"} for i in range(1, 7)]
    out += [{"refdes": f"X18.{i}", "refdes_base": "X18", "kind": "CONN"} for i in (19, 49, 51)]
    return out + [{"refdes": "R1", "kind": "R"}, {"refdes": "D1", "kind": "IC"}]


def _model(nets):
    return {"components": _comps(),
            "nets": [{"name": n, "nodes": [{"refdes": r, "pin": p} for r, p in nodes]}
                     for n, nodes in nets.items()]}


def _item(nets, standard="ftdi_ttl232r_3v3", supply=None):
    at = {(r, p): n for n, nodes in nets.items() for r, p in nodes}
    return {"connector": "X42", "standard": standard, "supply": supply,
            "pins": [{"refdes": f"X42.{i}", "pin": str(i), "net": at.get((f"X42.{i}", str(i)))}
                     for i in range(1, 7)]}


BOARD = {"GND": [("X42.1", "1")],
         "DEBUG_UART_RX": [("X42.4", "4"), ("X18.49", "49")],
         "DEBUG_UART_TX": [("X42.5", "5"), ("X18.51", "51")]}
FN = {("X18", "49"): "UART4_RX", ("X18", "51"): "UART4_TX"}


def _run(nets, functions=FN, supply=None, **kw):
    return cpc.check_standards([_item(nets, supply=supply)], _model(nets), KNOW, functions,
                               **kw)["findings"]


def _tags(f):
    return sorted((x["level"], x["tag"]) for x in f)


def test_signals_in_reads_all_function_texts():
    assert cpc.signals_in("FDCAN1_RX / UART4_RX", SIG) == {"UART_RX"}
    assert cpc.signals_in("FDCAN1_RX", SIG) == set() and cpc.signals_in(None, SIG) == set()
    assert cpc.signals_in("LPUART1_TX", SIG) == {"UART_TX"}
    assert cpc.signals_in("DEBUG JTMS/SWDIO", SIG) == {"SWDIO_TMS"}
    assert cpc.signals_in("System-Reset (NRST)", SIG) == {"NRST"}
    assert cpc.signals_in("JTDO / TRACESWO", SIG) == {"SWO_TDO"}
    assert cpc.signals_in("TRACED2", SIG) == {"TRACED2"}
    assert cpc.signals_in("RESET" + chr(92), SIG) == {"NRST"}
    assert cpc.signals_in("USB_DP / FDCAN1_TX", SIG) == {"USB_DP"}


def test_every_standard_uses_known_signals_and_roles():
    roles = {"ground", "supply_out", "target_ref", "signal", "nc", "free"}
    for std in KNOW["standards"].values():
        assert std["label"] and std["source"]
        for p in std["pins"].values():
            assert p["role"] in roles
            assert p["role"] != "signal" or p["expects"] in SIG
            assert p["role"] != "supply_out" or p["voltage_v"] > 0


def test_cable_tx_at_mcu_rx_is_ok():
    f = _run(BOARD)
    assert _tags(f) == [("OK", "STD_GND_MATCH"), ("OK", "STD_SIGNAL_MATCH"),
                        ("OK", "STD_SIGNAL_MATCH"), ("OK", "STD_SUPPLY_UNUSED")]
    msg = next(x for x in f if (x.get("main_pin") or {}).get("pin") == "4")["msg"]
    assert "TXD" in msg and "UART4_RX" in msg


def test_swapped_lines_are_errors_whatever_the_net_name():
    nets = {"GND": BOARD["GND"], "DEBUG_UART_RX": [("X42.5", "5"), ("X18.49", "49")],
            "DEBUG_UART_TX": [("X42.4", "4"), ("X18.51", "51")]}
    assert [x["tag"] for x in _run(nets) if x["level"] == "FEHLER"] == ["STD_SIGNAL_WRONG"] * 2


def test_unknown_far_end_is_a_hint_and_never_read_from_the_net_name():
    assert _tags(_run(BOARD, functions={})).count(("HINWEIS", "STD_SIGNAL_UNKNOWN")) == 2


def test_mux_pin_same_side_is_fine_other_side_is_unclear():
    nets = {"A": [("X42.4", "4"), ("D1", "7")], "B": [("X42.5", "5"), ("D1", "8")],
            "GND": BOARD["GND"]}
    f = _run(nets, ic_text=lambda _r, p: "PD0 UART4_RX UART9_CTS" if p == "7" else
             "PA2 USART2_TX UART4_RX")
    tags = _tags(f)
    assert ("OK", "STD_SIGNAL_MATCH") in tags and ("HINWEIS", "STD_SIGNAL_UNKNOWN") in tags


def test_ic_on_board_through_series_resistor():
    nets = {"A": [("X42.4", "4"), ("R1", "1")], "B": [("R1", "2"), ("D1", "7")],
            "C": [("X42.5", "5"), ("D1", "8")], "GND": BOARD["GND"]}
    f = _run(nets, ic_text=lambda _r, p: "UART4_RX" if p == "7" else "UART4_TX")
    assert _tags(f).count(("OK", "STD_SIGNAL_MATCH")) == 2


def test_supply_pin_without_declaration_must_not_feed_the_board():
    nets = dict(BOARD, DVDD=[("X42.3", "3"), ("X18.19", "19")])
    assert ("FEHLER", "STD_SUPPLY_CONFLICT") in _tags(_run(nets, levels={"DVDD": {"v_nom": 3.0}}))
    assert ("WARNUNG", "STD_SUPPLY_UNKNOWN") in _tags(_run(nets))
    assert ("HINWEIS", "STD_SUPPLY_PARALLEL") in _tags(
        _run(nets, levels={"DVDD": {"v_nom": 5.0}}))


def test_supply_input_declared_treats_pin_as_board_input():
    nets = dict(BOARD, V5=[("X42.3", "3"), ("X18.19", "19")])
    assert ("OK", "STD_SUPPLY_INPUT") in _tags(
        _run(nets, supply="input", levels={"V5": {"v_nom": 5.0}}))
    assert ("FEHLER", "STD_SUPPLY_CONFLICT") in _tags(
        _run(nets, supply="input", levels={"V5": {"v_nom": 3.0}}))
    assert ("HINWEIS", "STD_SUPPLY_UNKNOWN") in _tags(_run(nets, supply="input"))
    assert ("WARNUNG", "STD_SUPPLY_OPEN") in _tags(_run(BOARD, supply="input"))


def test_ground_through_solder_bridge_counts():
    model = _model(dict(BOARD, FOO=[("X42.1", "1"), ("J1", "2")], GND=[("J1", "1")]))
    model["components"].append({"refdes": "J1", "kind": "MECH"})
    item = _item({**BOARD, "FOO": [("X42.1", "1")], "GND": []})
    f = cpc.check_standards([item], model, KNOW, FN)["findings"]
    assert ("OK", "STD_GND_MATCH") in _tags(f) and "STD_GND_WRONG" not in str(_tags(f))


def test_ground_open_extra_pin_and_unknown_standard():
    nets = {"DEBUG_UART_RX": BOARD["DEBUG_UART_RX"], "DEBUG_UART_TX": BOARD["DEBUG_UART_TX"]}
    assert ("WARNUNG", "STD_PIN_OPEN") in _tags(_run(nets))
    nets = dict(BOARD, FOO=[("X42.1", "1"), ("R1", "1")])
    del nets["GND"]
    assert ("FEHLER", "STD_GND_WRONG") in _tags(_run(nets))
    f = cpc.check_standards([_item(BOARD, standard="xyz")], _model(BOARD), KNOW)["findings"]
    assert _tags(f) == [("WARNUNG", "STD_UNKNOWN")]
    f = cpc.check_standards([_item(BOARD, standard="ftdi_ttl232r_rpi")], _model(BOARD), KNOW,
                            FN)["findings"]
    assert ("WARNUNG", "STD_PIN_EXTRA") in _tags(f)


def test_debug_header_key_pin_and_reference():
    comps = [{"refdes": f"X1.{i}", "refdes_base": "X1", "kind": "CONN"} for i in range(1, 11)]
    comps.append({"refdes": "D1", "kind": "IC"})
    nets = {"DVDD": [("X1.1", "1")], "GND": [("X1.3", "3"), ("X1.5", "5"), ("X1.9", "9")],
            "SWDIO": [("X1.2", "2"), ("D1", "A")], "SWCLK": [("X1.4", "4"), ("D1", "B")],
            "RST": [("X1.10", "10"), ("D1", "N")], "OOPS": [("X1.7", "7"), ("D1", "C")]}
    at = {(r, p): n for n, nodes in nets.items() for r, p in nodes}
    item = {"connector": "X1", "standard": "cortex_debug_10",
            "pins": [{"refdes": f"X1.{i}", "pin": str(i), "net": at.get((f"X1.{i}", str(i)))}
                     for i in range(1, 11)]}
    model = {"components": comps, "nets": [
        {"name": n, "nodes": [{"refdes": r, "pin": p} for r, p in v]} for n, v in nets.items()]}
    text = {"A": "PA13 JTMS SWDIO", "B": "PA14 SWCLK", "N": "NRST"}
    f = cpc.check_standards([item], model, KNOW, ic_text=lambda _r, p: text.get(p))["findings"]
    assert _tags(f) == [("OK", "STD_GND_MATCH"), ("OK", "STD_REF_MATCH"),
                        ("OK", "STD_SIGNAL_MATCH"), ("OK", "STD_SIGNAL_MATCH"),
                        ("OK", "STD_SIGNAL_MATCH"), ("WARNUNG", "STD_PIN_NOT_FREE")]


def test_series_ends_stops_at_rails_and_counts_series_parts():
    model = {"components": [{"refdes": "R1", "kind": "R"}, {"refdes": "R2", "kind": "R"},
                            {"refdes": "D1", "kind": "IC"}, {"refdes": "D2", "kind": "IC"}],
             "nets": [{"name": "A", "nodes": [{"refdes": "D1", "pin": "1"},
                                              {"refdes": "R1", "pin": "1"},
                                              {"refdes": "R2", "pin": "1"}]},
                      {"name": "B", "nodes": [{"refdes": "R1", "pin": "2"},
                                              {"refdes": "D2", "pin": "5"}]},
                      {"name": "GND", "nodes": [{"refdes": "R2", "pin": "2"}]}]}
    ends, rails, passed = checklib.series_ends(checklib.plain_index(model), "A",
                                               lambda rd: rd == "D1", {"R"})
    assert ends == [("D2", "5")] and rails == {"GND"} and passed == {"R1", "R2"}
    assert led_output_check.wiring(checklib.plain_index(model), "D1", "A")[0] == {"gnd", "host"}


def test_pinout_table_reads_function_column():
    rows = [["Pin", "Netz", "Funktion"], [49, "DEBUG_UART_RX", "UART4_RX"], [5, "-", "frei"]]
    t = pinout_table.from_rows(rows, {"pin": "Pin", "net": "Netz", "function": "Funktion"})
    assert t["functions"] == {"49": "UART4_RX", "5": "frei"} and not t["problems"]
    t = pinout_table.from_rows(rows, {"pin": 1, "net": 2, "function": "fehlt"})
    assert t["pins"] and "function" in t["problems"][0]
    assert pinout_table.from_rows(rows, {"pin": 1, "net": 2})["functions"] == {}
