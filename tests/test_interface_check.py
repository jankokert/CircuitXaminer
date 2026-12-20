"""interface_check: offene Kette mit Endkriterium (`end_with`)."""
import interface_check


def _l1(esr):
    """U1: VIN über R1 an RAIL, SHUNT über R3 an RAIL. Mit `esr` liegt R2 zwischen RAIL
    und LOAD, an LOAD die Lastkapazität C1 nach RTP (GND); sonst C1 direkt an RAIL."""
    nd = lambda rd, pin, pn=None: {"refdes": rd, "pin": pin, "pin_name": pn or pin}
    comps = [{"refdes": "U1", "kind": "IC"},
             {"refdes": "R1", "kind": "R", "value_si": 15e3},
             {"refdes": "R3", "kind": "R", "value_si": 20e3},
             {"refdes": "C1", "kind": "C", "value_si": 660e-9}]
    load = "LOAD" if esr else "RAIL"
    nets = [{"name": "N_VIN", "nodes": [nd("U1", "8", "VIN"), nd("R1", "1")]},
            {"name": "N_SH", "nodes": [nd("U1", "7", "SHUNT"), nd("R3", "1")]},
            {"name": "RAIL", "nodes": [nd("R1", "2"), nd("R3", "2")]},
            {"name": "GND", "nodes": [nd("U1", "5", "RTP"), nd("C1", "2")]}]
    if esr:
        comps.append({"refdes": "R2", "kind": "R", "value_si": esr})
        nets[2]["nodes"].append(nd("R2", "1"))
        nets.append({"name": "LOAD", "nodes": [nd("R2", "2")]})
    next(n for n in nets if n["name"] == load)["nodes"].append(nd("C1", "1"))
    return {"components": comps, "nets": nets}


FS = {"interfaces": [{
    "id": "ESR",
    "nodes": {"RAIL": {"anchor_pin": "VIN", "kind": "R", "exclude_pins": ["RTP"]}},
    "elements": [{"id": "R", "kind": "R", "series": True, "from": {"node": "RAIL"},
                  "end_with": {"kind": "C", "to": {"pin": "RTP"}},
                  "value_si": 1.0, "value_si_min": 0.33, "value_si_max": 3.0,
                  "criticality": "RANGE"}]}]}


def _levels(esr):
    return [(f["level"], f["refs"]) for f in interface_check.check(FS, _l1(esr), "U1")[1]]


def test_esr_vorhanden():
    """Nur R2 endet an der Lastkapazität — R1/R3 (enden am IC) stören nicht."""
    assert _levels(1.0) == [("OK", ["R2"])]


def test_esr_falscher_wert():
    assert _levels(10.0) == [("WARNUNG", ["R2", "U1"])]


def test_esr_fehlt():
    """Lastkapazität direkt am Knoten: keine Kette endet an ihr -> fehlt."""
    assert [lv for lv, _ in _levels(None)] == ["WARNUNG"]


# --- value_any (nur Topologie) + Spannungsfestigkeit am Einzelteil -------------
def _comp_l1(cval=4.7e-9, cpart="4NF70_0402_10%0_X7R_100V"):
    nd = lambda rd, pin, pn=None: {"refdes": rd, "pin": pin, "pin_name": pn or pin}
    comps = [{"refdes": "U1", "kind": "IC"},
             {"refdes": "R1", "kind": "R", "value_si": 26.7e3},
             {"refdes": "C1", "kind": "C", "value_si": cval, "part": cpart}]
    nets = [{"name": "N_COMP", "nodes": [nd("U1", "6", "COMP"), nd("R1", "1")]},
            {"name": "N_RC", "nodes": [nd("R1", "2"), nd("C1", "1")]},
            {"name": "GND", "nodes": [nd("U1", "7", "GND"), nd("C1", "2")]}]
    return {"components": comps, "nets": nets}


FS_COMP = {"interfaces": [{
    "id": "COMP",
    "nodes": {"RC": {"anchor_pin": "COMP", "kind": "R"}},
    "elements": [{"id": "R", "kind": "R", "between": [{"pin": "COMP"}, {"node": "RC"}],
                  "value_any": True, "criticality": "FIX"},
                 {"id": "C", "kind": "C", "between": [{"node": "RC"}, {"gnd": True}],
                  "value_any": True, "criticality": "FIX"}]}]}


def test_value_any_bestaetigt_topologie():
    out = interface_check.check(FS_COMP, _comp_l1(), "U1")[1]
    assert [(f["level"], f["refs"]) for f in out] == [("OK", ["R1"]), ("OK", ["C1"])]
    assert "nicht bewertet" in out[0]["msg"]


def test_value_any_ohne_lesbaren_wert():
    out = interface_check.check(FS_COMP, _comp_l1(cval=None), "U1")[1]
    assert [f["level"] for f in out] == ["OK", "WARNUNG"]


class _Conv:
    def parse_generic(self, kind, part, value_si):
        return {"params": {"rated_voltage": 6.3 if "6V3" in part else 50.0}}


def test_rated_voltage_einzelteil():
    fs = {"interfaces": [{"id": "B", "elements": [{
        "id": "C", "kind": "C", "between": [{"node": "RC"}, {"gnd": True}],
        "value_any": True, "rated_voltage_min": 10.0}],
        "nodes": {"RC": {"anchor_pin": "COMP", "kind": "R"}}}]}
    out = interface_check.check(fs, _comp_l1(cpart="X_6V3"), "U1", conv=_Conv())[1]
    assert sorted(f["level"] for f in out) == ["OK", "WARNUNG"]
    out = interface_check.check(fs, _comp_l1(cpart="X_50V"), "U1", conv=_Conv())[1]
    assert [f["level"] for f in out] == ["OK"]
