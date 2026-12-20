"""MCU-Checker mit mehrteiligem IC: zwei Teile (U1A auf Blatt S1, U1B auf Blatt S2,
refdes_base U1) sind EINE MCU - Ports aller Teile zählen, Befunde zeigen auf das Teil,
an dem der Pin sitzt."""
import mcu_pin_mapping_check
import mcupins
from pinmap import McuPinConfig, PinCfg


def _comp(refdes, base, pins):
    return {"refdes": refdes, "refdes_base": base, "kind": "IC", "part": "STM32F427ZIT6",
            "pins": [{"pin": nr, "pin_name": nm} for nr, nm in pins]}


def _sheets():
    s1 = {"components": [_comp("U1A", "U1", [("1", "PA0"), ("2", "PA1")]),
                         {"refdes": "R1", "kind": "R", "pins": []}],
          "nets": [{"name": "LED", "nodes": [{"refdes": "U1A", "pin": "1", "pin_name": "PA0"},
                                             {"refdes": "R1", "pin": "1"}]},
                   {"name": "BTN", "nodes": [{"refdes": "U1A", "pin": "2", "pin_name": "PA1"}]}]}
    s2 = {"components": [_comp("U1B", "U1", [("40", "PE15"), ("41", "PE9")])],
          "nets": [{"name": "FAN", "nodes": [{"refdes": "U1B", "pin": "40", "pin_name": "PE15"}]},
                   {"name": "PWM", "nodes": [{"refdes": "U1B", "pin": "41", "pin_name": "PE9"}]}]}
    return {"S1": s1, "S2": s2}


def _cfg():
    pins = [PinCfg("PA0", "GPIO_Output", "LED"), PinCfg("PA1", "GPIO_Input", "BTN"),
            PinCfg("PE15", "GPIO_Output", "FAN"), PinCfg("PE9", "TIM1_CH1", "PWM")]
    return McuPinConfig(source="test", path="t.ioc", pins=pins,
                        device={"family": "STM32F4", "package": "", "cpn": "STM32F427ZIT6"},
                        configured_ports={p.port for p in pins})


def test_unit_view_merges_parts():
    l1, label, where = mcupins.unit_view(_sheets(), "U1")
    assert label == "S1"
    assert mcupins.ic_ports(l1, "U1") == {"PA0", "PA1", "PE15", "PE9"}
    assert where["40"] == ("U1B", "S2")


def test_single_part_view_is_the_sheet():
    sheets = _sheets()
    sheets["S2"]["components"][0]["refdes_base"] = "U2"
    l1, label, where = mcupins.unit_view(sheets, "U2")
    assert l1 is sheets["S2"] and label == "S2" and where == {}


def test_mapping_sees_all_parts_and_points_to_part():
    ic, label, fnd = mcu_pin_mapping_check.analyze(_sheets(), _cfg())
    assert ic == "U1"
    assert not [f for f in fnd if "nicht angeschlossen" in f["msg"]]
    fan = next(f for f in fnd if f["tag"] == "PE15")
    assert fan["main_pin"] == {"refdes": "U1B", "pin": "40"} and fan["sheet"] == "S2"
    assert next(f for f in fnd if f["tag"] == "DETECT")["main_ref"] == "U1A"
