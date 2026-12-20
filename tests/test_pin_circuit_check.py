"""pin_circuit_check: Pflichtbauteile je Pin — fehlt, falscher Wert, oder gehört zu einer anderen Regel."""
import pin_circuit_check


def _l1(parts):
    """IC U1 mit Pin VCAP (Netz VCAP) und GND; `parts` = [(RefDes, Wert in F)] zwischen VCAP und GND."""
    comps = [{"refdes": "U1", "kind": "IC"}] + [{"refdes": rd, "kind": "C", "value_si": v}
                                                 for rd, v in parts]
    nets = [{"name": "VCAP", "nodes": [{"refdes": "U1", "pin": "1", "pin_name": "VCAP"}]
             + [{"refdes": rd, "pin": "1"} for rd, _ in parts]},
            {"name": "GND", "nodes": [{"refdes": "U1", "pin": "2", "pin_name": "GND"}]
             + [{"refdes": rd, "pin": "2"} for rd, _ in parts]}]
    return {"components": comps, "nets": nets}


def _fs(*rules):
    return {"power_topology": {"required_parts": [
        {"id": rid, "on_pin": "VCAP", "kind": "C", "value_display": disp, "value_si": v,
         "to_net": "GND", "per": "net", "count_min": 1, "criticality": crit,
         "justification": "Test"} for rid, disp, v, crit in rules]}}


BULK = ("bulk", "4.7uF", 4.7e-6, "FIX")
HF = ("hf", "100nF", 100e-9, "FLEXIBEL")


def _msgs(fs, parts):
    """Nur die Befunde (ohne Bestätigungen, level OK)."""
    return [f["msg"] for f in pin_circuit_check.check(fs, _l1(parts), "U1")[1] if f["level"] != "OK"]


def _oks(fs, parts):
    return [f for f in pin_circuit_check.check(fs, _l1(parts), "U1")[1] if f["level"] == "OK"]


def test_falscher_wert_heisst_nicht_fehlt():
    (msg,) = _msgs(_fs(("pu", "10K0", 10e3, "FIX")), [("C9", 499e3)])
    assert "vorhanden (C9 = 499k" in msg and "außerhalb" in msg


def test_teil_einer_anderen_regel_ist_kein_falscher_wert():
    """VCAP: 4,7 µF Bulk vorhanden, optionale 100 nF fehlen -> „nicht vorhanden“ für
    die 100 nF, NICHT „4,7 µF ist der falsche Wert für 100 nF“."""
    (msg,) = _msgs(_fs(BULK, HF), [("C43", 4.7e-6)])
    assert msg == "100nF (C) an VCAP -> GND: nicht vorhanden."


def test_beides_da_kein_befund():
    assert _msgs(_fs(BULK, HF), [("C43", 4.7e-6), ("C44", 100e-9)]) == []


def test_port_funktion_ueber_alias():
    """Regel an SWCLK, Symbol-Pin heißt PA30: erst mit Alias (aus der Pinmux-Tabelle)
    wird geprüft. Fehlt der Pull-up -> Befund; ohne Alias -> still wie bisher."""
    fs = {"power_topology": {"required_parts": [
        {"id": "swclk", "on_pin": "SWCLK", "kind": "R", "value_display": "1kΩ",
         "value_si": 1e3, "tol": {"down": 1.05, "up": 1.05}, "to_net": "VDDIN",
         "per": "net", "count_min": 1, "criticality": "RANGE", "justification": "Test"}]}}

    def l1(parts):
        comps = [{"refdes": "U1", "kind": "IC"}] + [{"refdes": rd, "kind": "R", "value_si": v}
                                                     for rd, v in parts]
        nets = [{"name": "SWCLK_NET", "nodes": [{"refdes": "U1", "pin": "31", "pin_name": "PA30"}]
                 + [{"refdes": rd, "pin": "1"} for rd, _ in parts]},
                {"name": "VDD", "nodes": [{"refdes": "U1", "pin": "30", "pin_name": "VDDIN"}]
                 + [{"refdes": rd, "pin": "2"} for rd, _ in parts]}]
        return {"components": comps, "nets": nets}

    alias = {"SWCLK": "PA30"}
    assert pin_circuit_check.check(fs, l1([]), "U1")[1] == []
    (f,) = pin_circuit_check.check(fs, l1([]), "U1", aliases=alias)[1]
    assert f["level"] == "WARNUNG" and "SWCLK" in f["msg"]
    (ok,) = pin_circuit_check.check(fs, l1([("R78", 1e3)]), "U1", aliases=alias)[1]
    assert ok["level"] == "OK" and ok["refs"] == ["R78"] and ok["main_ref"] == "R78"


def test_bestaetigung_nennt_die_bauteile():
    """Erfüllte Regel -> eine Bestätigung (level OK) mit den Bauteilen, ohne den IC."""
    (ok,) = _oks(_fs(BULK), [("C43", 4.7e-6)])
    assert ok["refs"] == ["C43"] and "vorhanden und richtig angeschlossen" in ok["msg"]
    assert _oks(_fs(BULK), []) == []


def _chain():
    """Drei gleiche Bausteine U1 -> U2 -> U3 in Serie (RTP der einen an RTN der nächsten),
    U3.RTP an GND; ein fremder Baustein X1 hängt am Rückleiter von U1."""
    comps = [{"refdes": rd, "kind": "IC", "part": "LIM_SO8"} for rd in ("U1", "U2", "U3")]
    comps.append({"refdes": "X1", "kind": "IC", "part": "OTHER"})
    nd = lambda rd, pn: {"refdes": rd, "pin": pn, "pin_name": pn}
    nets = [{"name": "RET", "nodes": [nd("U1", "RTN"), nd("U1", "RTN_1"), nd("X1", "RTP")]},
            {"name": "R12", "nodes": [nd("U1", "RTP"), nd("U2", "RTN"), nd("U2", "RTN_1")]},
            {"name": "R23", "nodes": [nd("U2", "RTP"), nd("U3", "RTN")]},
            {"name": "GND", "nodes": [nd("U3", "RTP")]}]
    return {"components": comps, "nets": nets}


_CHAIN_RULES = [
    {"id": "from_prev", "when_mode": {"POS": ["MIDDLE", "LAST"]},
     "require_peer": {"pin": "RTN", "peer_pin": "RTP"}, "criticality": "FIX"},
    {"id": "to_next", "when_mode": {"POS": ["FIRST", "MIDDLE"]},
     "require_peer": {"pin": "RTP", "peer_pin": "RTN"}, "criticality": "FIX"},
    {"id": "no_prev", "when_mode": {"POS": ["FIRST", "SINGLE"]},
     "forbid_peer": {"pin": "RTN", "peer_pin": "RTP"}, "criticality": "FIX"},
    {"id": "no_next", "when_mode": {"POS": ["LAST", "SINGLE"]},
     "forbid_peer": {"pin": "RTP", "peer_pin": "RTN"}, "criticality": "FIX"},
]


def _chain_findings(ic, pos):
    fs = {"power_topology": {"connectivity_rules": _CHAIN_RULES}}
    return pin_circuit_check.check(fs, _chain(), ic, {"POS": pos})[1]


def test_kette_richtig_erklaert():
    """Erste/mittlere/letzte Stufe passend erklärt -> nur Bestätigungen. Der fremde
    Baustein X1 am Rückleiter zählt nicht als Vorgänger (anderer Library-Part)."""
    for ic, pos in (("U1", "FIRST"), ("U2", "MIDDLE"), ("U3", "LAST")):
        fnd = _chain_findings(ic, pos)
        assert [f for f in fnd if f["level"] != "OK"] == [], (ic, fnd)
        assert any(f["level"] == "OK" for f in fnd)


def test_kette_falsche_position():
    """U3 als MIDDLE: RTP hängt an GND statt an einer Folgestufe -> FEHLER;
    U2 als LAST: an RTP hängt noch U3 -> FEHLER mit U3 in den refs."""
    (f,) = [f for f in _chain_findings("U3", "MIDDLE") if f["level"] != "OK"]
    assert f["level"] == "FEHLER" and f["tag"] == "to_next" and "RTP (GND)" in f["msg"]
    (f,) = [f for f in _chain_findings("U2", "LAST") if f["level"] != "OK"]
    assert f["tag"] == "no_next" and "U3" in f["refs"]


def test_mehrfach_pins_ein_netz_und_alle_angeschlossen():
    """RTN, RTN_1, RTN_2 (Alias „RTN_*“) müssen alle auf EINEM Netz liegen. Ein offener
    Pin steht in keinem Netz — sichtbar wird er erst über die Symbol-Pinliste."""
    fs = {"function_aliases": {"RTN": ["RTN_*"]},
          "power_topology": {"connectivity_rules": [
              {"id": "rtn", "require_single_net": "RTN", "criticality": "FIX"}]}}
    pins = [{"pin": p, "pin_name": n} for p, n in (("3", "RTN"), ("4", "RTN_1"), ("9", "RTN_2"))]
    nd = lambda p, n: {"refdes": "U1", "pin": p, "pin_name": n}
    l1 = lambda nets: {"components": [{"refdes": "U1", "kind": "IC"}], "nets": nets}

    def run(nets):
        return [(f["level"], f["msg"]) for f in pin_circuit_check.check(fs, l1(nets), "U1", pins=pins)[1]]

    assert run([{"name": "A", "nodes": [nd("3", "RTN"), nd("4", "RTN_1"), nd("9", "RTN_2")]}]) == [
        ("OK", "RTN: alle 3 Pins (RTN, RTN_1, RTN_2) auf A.")]
    (lv, msg), = run([{"name": "A", "nodes": [nd("3", "RTN"), nd("4", "RTN_1")]}])
    assert lv == "FEHLER" and "Pin 9 (RTN_2) nicht angeschlossen" in msg
    (lv, msg), = run([{"name": "A", "nodes": [nd("3", "RTN"), nd("4", "RTN_1")]},
                      {"name": "B", "nodes": [nd("9", "RTN_2")]}])
    assert "verschiedenen Netzen ['A', 'B']" in msg


def test_vorwiderstand_ohne_zielnetz():
    """`to_net: any`: nur Existenz + Wert (Ex-Vorwiderstand am LT8440, Zielnetz beliebig).
    Fehlt er, wird der `requirement`-Text mitgemeldet."""
    fs = {"power_topology": {"required_parts": [
        {"id": "linea_r", "on_pin": "LINEA", "kind": "R", "value_display": "20k",
         "value_si": 20e3, "value_si_min": 15e3, "value_si_max": 33e3, "to_net": "any",
         "per": "net", "count_min": 1, "criticality": "RANGE", "justification": "Test",
         "requirement": "Serien-Strombegrenzung nach LINEA."}]}}

    def l1(parts):
        comps = [{"refdes": "N1", "kind": "IC"}] + [{"refdes": rd, "kind": "R", "value_si": v}
                                                     for rd, v in parts]
        nets = [{"name": "N_LA", "nodes": [{"refdes": "N1", "pin": "1", "pin_name": "LINEA"}]
                 + [{"refdes": rd, "pin": "1"} for rd, _ in parts]},
                {"name": "LINE_P", "nodes": [{"refdes": rd, "pin": "2"} for rd, _ in parts]}]
        return {"components": comps, "nets": nets}

    (ok,) = pin_circuit_check.check(fs, l1([("R23", 20e3)]), "N1")[1]
    assert ok["level"] == "OK" and ok["refs"] == ["R23"]
    (f,) = pin_circuit_check.check(fs, l1([]), "N1")[1]
    assert f["msg"] == "20k (R) an LINEA: nicht vorhanden. Serien-Strombegrenzung nach LINEA."
    (f,) = pin_circuit_check.check(fs, l1([("R23", 4.7e3)]), "N1")[1]
    assert "außerhalb" in f["msg"]


def test_unbestueckt_erfuellt_nichts():
    """Ein unbestückter Kondensator (dnp) zählt nicht als Pflichtbauteil."""
    l1 = _l1([("C43", 4.7e-6)])
    l1["components"][1]["dnp"] = True
    msgs = [f["msg"] for f in pin_circuit_check.check(_fs(BULK), l1, "U1")[1]]
    assert msgs == ["4.7uF (C) an VCAP -> GND: nicht vorhanden."]
