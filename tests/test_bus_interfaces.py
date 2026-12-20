"""Busse: Erkennung nur aus den Factsheets, Pull-ups je Bus, MCU-Gegenprobe, Netznamen."""
import bus_interfaces
import connector_net_check
import interface_check
import pinmux
import mcu_pin_multiplexing_check
from findings import OK

TARGET = {"bus_interfaces": [{"protocol": "i2c", "role": "target",
                              "pins": {"SCL": "SCL", "SDA": "SDA"},
                              "pullup": {"value_si_min": 1e3, "value_si_max": 10e3,
                                         "criticality": "RANGE"}}]}


def _model(r_scl=4700.0, r_sda=4700.0, sda_net="I2C_SDA", sda_rail="VDD"):
    comp = lambda rd, kind, v=None: {"refdes": rd, "kind": kind, "value_si": v}
    node = lambda rd, pin, name=None: {"refdes": rd, "pin": pin, "pin_name": name or pin}
    nets = [
        {"name": "I2C_SCL", "nodes": [node("U1", "16", "SCL"), node("D1", "C6", "PB6"),
                                      node("R1", "1")]},
        {"name": sda_net, "nodes": [node("U1", "15", "SDA"), node("D1", "D6", "PB7"),
                                    node("R2", "1")]},
        {"name": "VDD", "nodes": [node("R1", "2")] + ([node("R2", "2")] if sda_rail == "VDD" else [])},
    ]
    if sda_rail != "VDD":
        nets.append({"name": sda_rail, "nodes": [node("R2", "2")]})
    comps = [comp("U1", "IC"), comp("D1", "IC"), comp("R1", "R", r_scl), comp("R2", "R", r_sda)]
    pot = {"nets": {"VDD": {"role": "supply"}, "3V3": {"role": "supply"}}}
    return {"components": comps, "nets": nets, "potentials": pot}


def _levels(fnd):
    return {f["tag"].split(".", 1)[1]: f["level"] for f in fnd}


def test_erkennung_nur_ueber_factsheet():
    m = _model()
    assert bus_interfaces.detect(m, {"U1": {}}) == []            # ohne Abschnitt: kein Bus
    [bus] = bus_interfaces.detect(m, {"U1": TARGET})
    assert bus["lines"] == {"SCL": "I2C_SCL", "SDA": "I2C_SDA"}
    assert bus["others"] == ["D1"]


def test_pullups_im_fenster_bestaetigt():
    m = _model()
    fnd = interface_check.check_buses(bus_interfaces.detect(m, {"U1": TARGET}, ("U1", "D1")), m)
    lv = _levels(fnd)
    assert lv["BUS"] == "INFO" and lv["SCL.PULLUP"] == OK and lv["SDA.PULLUP"] == OK
    assert all(f["instance"] == "D1" for f in fnd)              # Bus gehört zum Controller
    ok = next(f for f in fnd if f["tag"].endswith("SCL.PULLUP"))
    assert ok["refs"] == ["R1"]


def test_pullup_fehlt_und_ausserhalb():
    m = _model(r_scl=22e3)
    m["components"] = [c for c in m["components"] if c["refdes"] != "R2"]
    lv = _levels(interface_check.check_buses(bus_interfaces.detect(m, {"U1": TARGET}), m))
    assert lv["SCL.PULLUP"] == "WARNUNG" and lv["SDA.PULLUP"] == "FEHLER"


def test_verschiedene_schienen():
    m = _model(sda_rail="3V3")
    lv = _levels(interface_check.check_buses(bus_interfaces.detect(m, {"U1": TARGET}), m))
    assert lv["SCHIENE"] == "HINWEIS"


def test_netzname_ohne_leitung():
    m = _model(sda_net="WD_DATA")
    fnd = connector_net_check.check_bus_names(bus_interfaces.detect(m, {"U1": TARGET}))["findings"]
    assert [(f["level"], f["main_net"]) for f in fnd] == [("HINWEIS", "WD_DATA")]


def _fam():
    fn = lambda p, s: {"peripheral": p, "signal": s}
    return pinmux._family_from_dict({
        "family": "T", "peripheral_kinds": {"I2C": "serial"},
        "bus_signals": {"i2c": {"SCL": r"I2C\d+/I2C\d+_SCL", "SDA": r"I2C\d+/I2C\d+_SDA"}},
        "variants": {"BGA": {"pins": {"PB6": "C6", "PB7": "D6", "PB8": "E6", "PB9": "F6"}}},
        "pins": {"PB6": {"functions": [fn("I2C1", "I2C1_SCL")]},
                 "PB7": {"functions": [fn("I2C1", "I2C1_SDA")]},
                 "PB8": {"functions": [fn("I2C4", "I2C4_SDA")]},
                 "PB9": {"functions": [fn("TIM1", "TIM1_CH1")]}}})


def _mux(sda_port):
    m = _model()
    for n in m["nets"]:
        for nd in n["nodes"]:
            if nd["refdes"] == "D1" and n["name"] == "I2C_SDA":
                nd["pin_name"] = sda_port
    d1 = next(c for c in m["components"] if c["refdes"] == "D1")
    d1["pins"] = [{"pin": nr, "pin_name": p} for p, nr in
                  (("PB6", "C6"), ("PB7", "D6"), ("PB8", "E6"), ("PB9", "F6"))]
    lines = bus_interfaces.line_nets(bus_interfaces.detect(m, {"U1": TARGET}))
    fnd = mcu_pin_multiplexing_check.check(_fam(), m, "D1", bus_lines=lines)
    return [(f["level"], f["tag"]) for f in fnd if "I²C" in f["msg"]]


def test_mcu_gegenprobe():
    assert _mux("PB7") == [(OK, "BUS")]
    assert _mux("PB8") == [("FEHLER", "BUS")]                   # SCL an I2C1, SDA an I2C4
    assert _mux("PB9") == [("FEHLER", "PB9")]                   # kein SDA an diesem Pin


# ------------------------------------------------------------------- SPI
def _spi_model(cs2="CS2", r_cs1=10e3, cs1_rail="VCC"):
    comp = lambda rd, kind, v=None: {"refdes": rd, "kind": kind, "value_si": v}
    node = lambda rd, pin, name=None: {"refdes": rd, "pin": pin, "pin_name": name or pin}
    nets = [
        {"name": "SCK", "nodes": [node("U1", "1", "SCLK"), node("U2", "1", "SCLK"),
                                  node("D1", "1", "PA09")]},
        {"name": "MOSI", "nodes": [node("U1", "2", "DIN"), node("U2", "2", "DIN"),
                                   node("D1", "2", "PA08")]},
        {"name": "MISO", "nodes": [node("U1", "3", "DOUT/RDY"), node("U2", "3", "DOUT/RDY"),
                                   node("D1", "3", "PA10")]},
        {"name": "CS1", "nodes": [node("U1", "4", "CS\\"), node("D1", "4", "PA11"),
                                  node("R1", "1")]},
        {"name": "CS2", "nodes": [node("U2", "4", "CS\\"), node("D1", "5", "PA12")]},
        {"name": "VCC", "nodes": [node("U1", "5", "IOVDD")] + ([node("R1", "2")]
                                                               if cs1_rail == "VCC" else [])},
    ]
    if cs1_rail != "VCC":
        nets.append({"name": cs1_rail, "nodes": [node("R1", "2")]})
    if cs2 == "CS1":                                          # beide Targets am selben CS
        cs = {n["name"]: n for n in nets}
        cs["CS1"]["nodes"] += cs.pop("CS2")["nodes"][:1]
        nets = list(cs.values())
    comps = [comp("U1", "IC"), comp("U2", "IC"), comp("D1", "IC"), comp("R1", "R", r_cs1)]
    pot = {"nets": {"VCC": {"role": "supply"}, "3V3": {"role": "supply"}}}
    return {"components": comps, "nets": nets, "potentials": pot}


ADC = {"function_aliases": {"CS": ["CS\\"], "DOUT": ["DOUT/RDY"]},
       "bus_interfaces": [{"protocol": "spi", "role": "target",
                           "pins": {"SCK": "SCLK", "MOSI": "DIN", "MISO": "DOUT", "CS": "CS"},
                           "pullup": {"optional": True, "value_si_max": 700e3,
                                      "to_pin": "IOVDD", "criticality": "RANGE"}}]}


def _spi(model):
    buses = bus_interfaces.detect(model, {"U1": ADC, "U2": ADC}, ("U1", "U2", "D1"))
    return buses, {f["tag"].split(".", 1)[1]: f["level"]
                   for f in interface_check.check_buses(buses, model)}


def test_spi_zwei_targets_eigener_cs():
    buses, lv = _spi(_spi_model())
    [bus] = buses                                             # ein Bus, zwei Targets
    assert [m["lines"]["CS"] for m in bus["members"]] == ["CS1", "CS2"]
    assert lv["U1.CS.PULLUP"] == OK                           # 10 kΩ im optionalen Fenster
    assert lv["U2.CS.PULLUP"] == "HINWEIS"                    # optional: nur Empfehlung
    assert "CS.GETEILT" not in lv


def test_spi_geteilter_cs_und_fenster():
    _b, lv = _spi(_spi_model(cs2="CS1", r_cs1=1e6))
    assert lv["CS.GETEILT"] == "FEHLER"
    assert lv["U1.CS.PULLUP"] == "WARNUNG"                    # 1 MΩ > 700 kΩ


def test_spi_pullup_falsche_schiene():
    _b, lv = _spi(_spi_model(cs1_rail="3V3"))
    assert lv["U1.CS.PULLUP.SCHIENE"] == "WARNUNG"            # Spannung unbekannt -> RANGE


def _sercom():
    fn = lambda pad: [{"peripheral": "SERCOM0", "signal": f"PAD[{pad}]"}]
    return pinmux._family_from_dict({
        "family": "S", "variants": {"Q": {"pins": {f"PA{n:02d}": str(n) for n in range(8, 13)}}},
        "bus_signals": {"spi": {"SCK": r"SERCOM\d+/PAD\[[13]\]", "MOSI": r"SERCOM\d+/PAD\[[023]\]",
                                "MISO": r"SERCOM\d+/PAD\[[0-3]\]"}},
        "bus_pinouts": {"spi": [{"MOSI": ["PAD[0]"], "SCK": ["PAD[1]"], "MISO": ["PAD[2]", "PAD[3]"]},
                                {"MOSI": ["PAD[2]"], "SCK": ["PAD[3]"], "MISO": ["PAD[0]", "PAD[1]"]}]},
        "pins": {"PA08": {"functions": fn(0)}, "PA09": {"functions": fn(1)},
                 "PA10": {"functions": fn(2)}, "PA11": {"functions": fn(3)},
                 "PA12": {"functions": []}}})


def _spi_mux(miso_port):
    m = _spi_model()
    for n in m["nets"]:
        for nd in n["nodes"]:
            if nd["refdes"] == "D1" and n["name"] == "MISO":
                nd["pin_name"] = miso_port
    d1 = next(c for c in m["components"] if c["refdes"] == "D1")
    d1["pins"] = [{"pin": str(n), "pin_name": f"PA{n:02d}"} for n in range(8, 13)]
    lines = bus_interfaces.line_nets(bus_interfaces.detect(m, {"U1": ADC, "U2": ADC}))
    fnd = mcu_pin_multiplexing_check.check(_sercom(), m, "D1", bus_lines=lines)
    return [f["level"] for f in fnd if "SPI" in f["msg"]]


def test_spi_mcu_padregeln():
    assert _spi_mux("PA10") == [OK]                           # DOPO 0: MOSI 0, SCK 1, MISO 2
    assert _spi_mux("PA08") == ["FEHLER"]                     # MISO auf dem MOSI-Pad: ein Port, zwei Leitungen
