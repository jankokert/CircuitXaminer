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
    assert _wde(_sheet("3V3"), "ENABLED") == []          # direkt an der Schiene: kein Strap-R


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
