"""config_pin_check: Gegenprobe Modus ↔ Modus (`mode_requires:`)."""
import config_pin_check

FS = {"mode_requires": [
    {"id": "rmii_clk", "if": {"CLOCK_INPUT": ["RMII_A", "RMII_B"]},
     "then": {"MAC_INTERFACE": "RMII"}, "criticality": "FIX"},
    {"id": "mii_clk", "if": {"CLOCK_INPUT": ["CRYSTAL", "EXT_25M"]},
     "then": {"MAC_INTERFACE": ["MII", "RGMII"]}, "criticality": "FIX"}]}


def _run(**modes):
    return [(f["level"], f["tag"]) for f in config_pin_check.check_mode_requires(FS, "U1", modes)]


def test_passt():
    assert _run(CLOCK_INPUT="RMII_B", MAC_INTERFACE="RMII") == [("OK", "rmii_clk")]
    assert _run(CLOCK_INPUT="CRYSTAL", MAC_INTERFACE="RGMII") == [("OK", "mii_clk")]


def test_widerspruch():
    assert _run(CLOCK_INPUT="RMII_A", MAC_INTERFACE="MII") == [("FEHLER", "rmii_clk")]
    assert _run(CLOCK_INPUT="EXT_25M", MAC_INTERFACE="RMII") == [("FEHLER", "mii_clk")]


def test_nur_mit_beiden_modi():
    """Eine Seite nicht erklärt -> kein Urteil (nichts zu widersprechen)."""
    assert _run(CLOCK_INPUT="RMII_A") == []
    assert _run(MAC_INTERFACE="MII") == []


# --- Pegel-Pin (`pin_kind: level`) mit `driven` (TPS388 WDE) ------------------
WDE = {"mode_straps": [{"sets_mode": "WATCHDOG_ENABLE", "pin_kind": "level",
                        "presence": "required",
                        "straps": {"EN": ["WDE"]},
                        "encoding": {"ENABLED": {"EN": "high"}, "DISABLED": {"EN": "low"},
                                     "HOST_CONTROLLED": {"EN": "driven"}},
                        "criticality": "FIX"}]}


def _sheet(wde_net, extra_nodes=(), extra_comps=()):
    comps = [{"refdes": "N1", "kind": "IC", "pins": [{"pin": "12", "pin_name": "WDE"}]},
             *extra_comps]
    nodes = [{"refdes": "N1", "pin": "12", "pin_name": "WDE"}, *extra_nodes]
    return {"components": comps, "nets": [{"name": wde_net, "nodes": nodes}]}


def _wde(l1, choice):
    return [f["level"] for f in config_pin_check.check(WDE, l1, "N1",
                                                       {"WATCHDOG_ENABLE": choice})]


def test_wde_fest_an_versorgung_widerspricht_host_controlled():
    assert _wde(_sheet("3V3"), "HOST_CONTROLLED") == ["FEHLER"]
    assert _wde(_sheet("3V3"), "ENABLED") == ["OK"]      # fest an der Schiene, ohne Strap-R


def test_wde_am_controller_port():
    l1 = _sheet("WD_EN", [{"refdes": "D1", "pin": "A1", "pin_name": "PA0"}],
                [{"refdes": "D1", "kind": "IC", "pins": []}])
    assert _wde(l1, "HOST_CONTROLLED") == ["OK"]
    assert _wde(l1, "ENABLED") == ["FEHLER"]


def test_wde_offen():
    assert _wde(_sheet("WD_EN"), "HOST_CONTROLLED") == ["FEHLER"]


def test_unbestueckter_pull_zaehlt_nicht():
    """Pull-up unbestückt, Pull-down bestückt -> low (nicht „mehrdeutig“)."""
    l1 = _sheet("WD_EN", [{"refdes": "R1", "pin": "1"}, {"refdes": "R2", "pin": "1"}],
                [{"refdes": "R1", "kind": "R", "dnp": True, "pins": []},
                 {"refdes": "R2", "kind": "R", "pins": []}])
    l1["nets"] += [{"name": "3V3", "nodes": [{"refdes": "R1", "pin": "2"}]},
                   {"name": "GND", "nodes": [{"refdes": "R2", "pin": "2"}]}]
    assert _wde(l1, "DISABLED") == ["OK"]


# --- Strap an einem anderen Pin (`pin:<Name>`), Ruhepegel je Strap, Aliase ------
def _ic(pins, nets, comps=()):
    """IC U1 mit Pins {Name: Netz}; weitere Bauteile als (refdes, kind, {pin: netz})."""
    comp = [{"refdes": "U1", "kind": "IC", "pins": [{"pin": str(i), "pin_name": n}
                                                   for i, n in enumerate(pins, 1)]}]
    net_nodes = {}
    for i, (n, net) in enumerate(pins.items(), 1):
        net_nodes.setdefault(net, []).append({"refdes": "U1", "pin": str(i), "pin_name": n})
    for rd, kind, legs in comps:
        comp.append({"refdes": rd, "kind": kind, "value_si": 4700.0, "pins": []})
        for pin, net in legs.items():
            net_nodes.setdefault(net, []).append({"refdes": rd, "pin": pin})
    return {"components": comp, "nets": [{"name": k, "nodes": v} for k, v in net_nodes.items()]}


ADDR = {"mode_straps": [{"sets_mode": "ADDR", "straps": {"A0": ["A0"]},
                         "encoding": {"GND": {"A0": "low"}, "SDA": {"A0": "pin:SDA"}},
                         "criticality": "FIX"}]}


def _levels(fs, l1, **modes):
    return [(f["level"], f["msg"]) for f in config_pin_check.check(fs, l1, "U1", modes)]


def test_strap_direkt_an_anderem_pin():
    """INA226: A0 an SDA — der Pull-up am Bus macht das Netz nicht zu „high“."""
    l1 = _ic({"A0": "I2C_SDA", "SDA": "I2C_SDA"}, {},
             [("R1", "R", {"1": "I2C_SDA", "2": "3V3"})])
    assert [lv for lv, _ in _levels(ADDR, l1, ADDR="SDA")] == ["OK"]
    assert [lv for lv, _ in _levels(ADDR, l1, ADDR="GND")] == ["FEHLER"]


def test_strap_ueber_widerstand_an_anderem_pin():
    """CH340X: 4,7 kΩ von Pin 6 nach Pin 5."""
    fs = {"mode_straps": [{"sets_mode": "PIN6", "straps": {"P6": ["TNOW/DTR#"]},
                           "default": "TNOW", "float_level": "high",
                           "encoding": {"TNOW": {"P6": "high"}, "OD": {"P6": "low"},
                                        "PP": {"P6": "pin:CTS#"}}, "criticality": "FIX"}]}
    l1 = _ic({"TNOW/DTR#": "N6", "CTS#": "N5"}, {}, [("R70", "R", {"1": "N6", "2": "N5"})])
    out = _levels(fs, l1, PIN6="PP")
    assert out[0][0] == "OK" and "R70" in out[0][1]


def test_ruhepegel_je_strap_und_alias():
    """ESP32: GPIO0 offen = high (Pull-up), GPIO2 offen = low; Symbolname über Alias."""
    fs = {"function_aliases": {"IO0": ["GPIO0/*"]},
          "mode_straps": [{"sets_mode": "BOOT", "straps": {"G0": ["IO0"], "G2": ["IO2"]},
                           "float_level": {"G0": "high", "G2": "low"},
                           "encoding": {"SPI": {"G0": "high"}, "DL": {"G0": "low", "G2": "low"}},
                           "criticality": "FIX"}]}
    l1 = _ic({"GPIO0/CLK_OUT1": "N0", "IO2": "N2"}, {}, [("R2", "R", {"1": "N2", "2": "GND"})])
    assert [lv for lv, _ in _levels(fs, l1, BOOT="SPI")] == ["OK"]
    l1 = _ic({"GPIO0/CLK_OUT1": "N0", "IO2": "N2"}, {}, [("R1", "R", {"1": "N0", "2": "GND"})])
    assert [lv for lv, _ in _levels(fs, l1, BOOT="DL")] == ["OK"]
