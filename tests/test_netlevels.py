"""netlevels: funktionale Spannungsebene — Startwert aus dem Netznamen, Weitergabe nur
über niveauerhaltende Bauteile."""
import netlevels


def _c(rd, kind, part="", v=None, **kw):
    return {"refdes": rd, "kind": kind, "part": part, "value_si": v, **kw}


def _n(name, *nodes):
    return {"name": name, "nodes": [{"refdes": r, "pin": p, "pin_name": pn} for r, p, pn in nodes]}


def _levels(comps, nets):
    levels, _ = netlevels.build({"components": comps, "nets": nets})
    return {k: v["v_nom"] for k, v in levels.items()}


def test_weitergabe_ueber_drossel_und_0r():
    lv = _levels([_c("U1", "IC"), _c("L1", "L", "FERRIT"), _c("R5", "R", "0R", 0.0)],
                 [_n("3V3", ("U1", "1", "VOUT"), ("L1", "1", "1")),
                  _n("VA", ("L1", "2", "2"), ("R5", "1", "1")),
                  _n("VB", ("R5", "2", "2"))])
    assert lv == {"3V3": 3.3, "VA": 3.3, "VB": 3.3}


def test_keine_weitergabe_ueber_widerstand_uebertrager_dnp():
    """R ≠ 0 (Teiler oder Pull-up? entscheidet der Strompfad), mehrpolige Drossel/
    Übertrager (getrennte Wicklungen) und nicht bestückte Bauteile reichen nichts weiter."""
    lv = _levels([_c("U1", "IC"), _c("R6", "R", "10K", 1e4), _c("T1", "L", "TRAFO"),
                  _c("R7", "R", "0R", 0.0, dnp=True)],
                 [_n("3V3", ("U1", "1", "VOUT"), ("R6", "1", "1"), ("T1", "1", "1"),
                     ("R7", "1", "1")),
                  _n("VC", ("R6", "2", "2")),
                  _n("VD", ("T1", "2", "2")), _n("VE", ("T1", "3", "3")),
                  _n("VF", ("R7", "2", "2"))])
    assert lv == {"3V3": 3.3}


def _full(comps, nets, **kw):
    return netlevels.build({"components": comps, "nets": nets}, **kw)


def test_bereich_aus_toleranz_und_erklaert_wandert_mit():
    """Kurzform = Nennwert ± v_tol_default; ein erklärter Bereich geht über niveau-
    erhaltende Bauteile mit."""
    comps = [_c("U1", "IC"), _c("L1", "L", "FERRIT")]
    nets = [_n("3V3", ("U1", "1", "VOUT")),
            _n("VIN", ("U1", "2", "VIN"), ("L1", "1", "1")),
            _n("VIN_F", ("L1", "2", "2"))]
    lv, f = _full(comps, nets, rail_voltages={"VIN": {"nom": 12, "min": 9.6, "max": 15}},
                  tol=0.1)
    assert not f
    assert (lv["3V3"]["v_min"], lv["3V3"]["v_max"], lv["3V3"]["range"]) == (2.97, 3.63, "toleranz")
    assert (lv["VIN_F"]["v_nom"], lv["VIN_F"]["v_min"], lv["VIN_F"]["v_max"]) == (12.0, 9.6, 15.0)
    assert lv["VIN_F"]["range"] == "deklariert"


def test_umschaltbare_schiene_nur_bereich():
    lv, f = _full([_c("U1", "IC")], [_n("VDD_SW", ("U1", "1", "VOUT"))],
                  rail_voltages={"VDD_SW": {"min": 2.1, "max": 3.3}}, tol=0.05)
    assert not f
    assert lv["VDD_SW"]["v_nom"] is None and (lv["VDD_SW"]["v_min"], lv["VDD_SW"]["v_max"]) == (2.1, 3.3)
    assert netlevels.level_text(lv["VDD_SW"]) == "2,1…3,3 V"


def test_unlesbarer_eintrag_ist_hinweis():
    for bad in ({"min": 5}, {"nom": 3.3, "max": 3.0}, {"nom": 5, "typ": 5}, "x"):
        lv, f = _full([_c("U1", "IC")], [_n("VX", ("U1", "1", "VOUT"))],
                      rail_voltages={"VX": bad})
        assert "VX" not in lv and [x["level"] for x in f] == ["HINWEIS"], bad


def test_intent_kennzeichen_wandert_mit():
    """Netzname = Intent; ein gerechneter Regler-Ausgang (fb_teiler) bleibt auch
    weitergereicht ein Istwert."""
    comps = [_c("U1", "IC"), _c("L1", "L", "FERRIT")]
    nets = [_n("3V3", ("U1", "1", "VOUT")), _n("$5", ("U1", "2", "SW"), ("L1", "1", "1")),
            _n("$6", ("L1", "2", "2"))]
    lv, _ = _full(comps, nets, detections=[{"type": "A", "top": "$5", "vout": 3.05, "ic": "U1"}])
    assert lv["3V3"]["intent"] is True
    assert lv["$5"]["intent"] is False and lv["$6"]["intent"] is False


def _jumper(rd, base):
    return _c(rd, "MECH", "2PLG", refdes_base=base, device_subtype="jumper")


def test_steckbruecke_reicht_die_benannte_schiene_weiter_vor_dem_fb_teiler():
    """Reglerausgang '$2' hängt über die Steckbrücke J1 (zwei Gatter J1.1/J1.2) an
    'VCC_3V0': die benannte Schiene gilt, nicht der aus dem FB-Teiler gerechnete Wert —
    als Vorschlag, denn ob die Brücke gesteckt ist, sagt der Schaltplan nicht."""
    comps = [_c("U1", "IC"), _jumper("J1.1", "J1"), _jumper("J1.2", "J1")]
    nets = [_n("$2", ("U1", "1", "VOUT"), ("J1.1", "1", "1")),
            _n("VCC_3V0", ("J1.2", "1", "1"))]
    det = [{"type": "A", "top": "$2", "vout": 3.048, "ic": "U1"}]
    lv, f = _full(comps, nets, detections=det)
    assert lv["$2"]["v_nom"] == 3.0
    assert lv["$2"]["origin"] == "propagiert:VCC_3V0>J1"
    assert lv["$2"]["confirmed"] is False and lv["$2"]["intent"] is False
    assert not f                                       # gesteckt? kein Konflikt-Versprechen
    # Ohne Brücke bleibt nur der gerechnete Wert — und der reicht auch durch die Brücke.
    lv, _ = _full([_c("U1", "IC")], [_n("$2", ("U1", "1", "VOUT"))], detections=det)
    assert (lv["$2"]["v_nom"], lv["$2"]["origin"]) == (3.048, "fb_teiler:U1")
    lv, _ = _full(comps, [nets[0], _n("$3", ("J1.2", "1", "1"))], detections=det)
    assert (lv["$3"]["v_nom"], lv["$3"]["confirmed"]) == (3.048, False)


def test_fb_teiler_nur_ohne_jedes_andere_indiz():
    """Auch ein Vorschlag (Festspannungsregler, weitergereicht …) geht vor dem gerechneten
    Regler-Ausgang; dreipolige oder nicht bestückte Steckbrücken reichen nichts weiter."""
    comps = [_c("U1", "IC"), _jumper("J1.1", "J1"), _jumper("J1.2", "J1"),
             _jumper("J1.3", "J1"), _c("J2", "MECH", device_subtype="jumper", dnp=True)]
    nets = [_n("$2", ("U1", "1", "VOUT"), ("J1.1", "1", "1"), ("J2", "1", "1")),
            _n("3V3", ("J1.2", "1", "1"), ("J2", "2", "2")), _n("$4", ("J1.3", "1", "1"))]
    lv, _ = _full(comps, nets, detections=[{"type": "A", "top": "$2", "vout": 3.2, "ic": "U1"}],
                  proposals=[{"net": "$2", "v": 3.3, "origin": "vorschlag:regler:U1"}])
    assert lv["$2"]["origin"] == "vorschlag:regler:U1"
    assert "$4" not in lv


# ---------------------------------------------------------------- Vorschläge (E4)
def _model(comps, nets, supplies=()):
    return {"components": comps, "nets": nets,
            "potentials": {"nets": {"GND": {"role": "ground"},
                                    **{s: {"role": "supply"} for s in supplies}}}}


def test_festspannungsregler_vorschlag_wandert_mit_und_ist_unbestaetigt():
    """Regler-Form (IN + genau ein OUT) mit Spannungscode im Namen; über den Ferrit
    weitergereicht bleibt der Wert ein Vorschlag."""
    m = _model([_c("U1", "SEMI", "LDO_3V30_SOT23"), _c("L1", "L", "FERRIT")],
               [_n("VIN", ("U1", "1", "IN")), _n("VDD_A", ("U1", "2", "OUT"), ("L1", "1", "1")),
                _n("VDD_B", ("L1", "2", "2")), _n("GND", ("U1", "3", "GND"))])
    props = netlevels.proposals(m)
    assert props == [{"net": "VDD_A", "v": 3.3,
                      "origin": "vorschlag:regler:U1:Spannungscode im Bauteilnamen"}]
    lv, _ = netlevels.build(m, proposals=props)
    assert lv["VDD_A"]["v_nom"] == 3.3 and lv["VDD_B"]["v_nom"] == 3.3
    assert lv["VDD_A"]["confirmed"] is False and lv["VDD_B"]["confirmed"] is False
    assert lv["VDD_A"]["intent"] is False
    assert netlevels.how_text(lv["VDD_A"]) == \
        "Vorschlag: Festspannungsregler U1 (Spannungscode im Bauteilnamen), nicht bestätigt"
    assert netlevels.how_text(lv["VDD_B"]) == "über VDD_A → L1, vorgeschlagen, nicht bestätigt"


def test_regler_aus_der_bauteil_db_und_anderes_bauteil_kein_regler():
    m = _model([_c("U1", "IC", "REG_X"), _c("D1", "SEMI", "ESD_3V30")],
               [_n("VIN", ("U1", "1", "VIN"), ("D1", "1", "IN")),
                _n("V1", ("U1", "2", "VOUT")), _n("V2", ("D1", "2", "OUT"))])
    db = {"U1": {"category": "ldo", "params": {"output_voltage_fixed": 1.8}},
          "D1": {"category": "tvs_diode", "params": {}}}
    assert netlevels.proposals(m, db.get) == [
        {"net": "V1", "v": 1.8, "origin": "vorschlag:regler:U1:Bauteil-DB"}]


def test_netzname_geht_vor_vorschlag():
    m = _model([_c("U1", "SEMI", "LDO_3V30")],
               [_n("VIN", ("U1", "1", "IN")), _n("5V0", ("U1", "2", "OUT"))])
    lv, f = netlevels.build(m, proposals=netlevels.proposals(m))
    assert lv["5V0"]["v_nom"] == 5.0 and lv["5V0"]["confirmed"] is True
    assert [x["level"] for x in f] == ["HINWEIS"] and "3.3 V" in f[0]["msg"]


def test_batterie_vorschlag():
    m = _model([_c("G1", "SUPPLY", "CR2032_3V00")],
               [_n("VBAT", ("G1", "1", "+")), _n("GND", ("G1", "2", "-"))])
    assert [(p["net"], p["v"]) for p in netlevels.proposals(m)] == [("VBAT", 3.0)]
    db = {"G1": {"category": "battery", "params": {"rated_voltage": 3.6}}}
    assert netlevels.proposals(m, db.get) == [
        {"net": "VBAT", "v": 3.6, "origin": "vorschlag:batterie:G1:Bauteil-DB"}]
    other = {"G1": {"category": "oscillator", "params": {}}}
    assert netlevels.proposals(m, other.get) == []


def test_standard_stecker_nur_als_versorgungseingang():
    std = {"standards": {"usb_c": {"label": "USB", "pins": {
        "1": {"name": "VBUS", "role": "supply_out", "voltage_v": 5.0}}}}}
    m = _model([_c("X1", "CONN", "USB", refdes_base="X1")],
               [_n("VBUS_IN", ("X1", "1", "1")), _n("GND", ("X1", "2", "2"))])
    assert netlevels.proposals(m, connectors={"X1": {"standard": "usb_c"}}, standards=std) == []
    props = netlevels.proposals(m, connectors={"X1": {"standard": "usb_c", "supply": "input"}},
                                standards=std)
    assert props == [{"net": "VBUS_IN", "v": 5.0, "origin": "vorschlag:stecker:X1.VBUS:USB"}]


def test_gpio_versorgung_erbt_die_io_versorgung_nur_in_einer_richtung():
    """EE_VCC hängt an PB7 der MCU: Spannung von VDD der MCU, als Vorschlag; die
    Gegenrichtung reicht nichts zurück."""
    comps = [_c("D1", "IC", "MCU"), _c("D2", "IC", "EEPROM")]
    nets = [_n("3V3", ("D1", "1", "VDD")), _n("EE_VCC", ("D1", "2", "PB7"), ("D2", "1", "VCC")),
            _n("GND", ("D1", "3", "VSS"))]
    m = _model(comps, nets, supplies=("3V3", "EE_VCC"))
    fd = netlevels.feeds(m)
    assert fd == [("3V3", "EE_VCC", "D1", "gpio:D1.PB7")]
    lv, f = netlevels.build(m, feeds=fd)
    assert lv["EE_VCC"]["v_nom"] == 3.3 and lv["EE_VCC"]["confirmed"] is False
    assert lv["3V3"]["confirmed"] is True and not f
    # Eingang laut Factsheet treibt keine Versorgung
    assert netlevels.feeds(m, pin_type=lambda rd, pn: "I" if pn == "PB7" else None) == []
    # Gegenrichtung: nur das Ziel kennt eine Spannung -> die Quelle bleibt offen
    m2 = _model(comps, [_n("VDD_X", ("D1", "1", "VDD")),
                        _n("EE_1V8", ("D1", "2", "PB7"), ("D2", "1", "VCC"))],
                supplies=("VDD_X", "EE_1V8"))
    lv2, _ = netlevels.build(m2, feeds=netlevels.feeds(m2))
    assert "VDD_X" not in lv2


def test_lastschalter_ic_aus_der_bauteil_db():
    m = _model([_c("U2", "IC", "LSW")],
               [_n("3V3", ("U2", "1", "VIN")), _n("VDD_SW", ("U2", "2", "VOUT"))])
    fd = netlevels.feeds(m, {"U2": {"category": "load_switch"}}.get)
    assert fd == [("3V3", "VDD_SW", "U2", "lastschalter:U2")]
    lv, _ = netlevels.build(m, feeds=fd)
    assert lv["VDD_SW"]["v_nom"] == 3.3 and lv["VDD_SW"]["confirmed"] is False


def test_urteil_auf_vorschlag_hoechstens_hinweis():
    assert netlevels.capped("FEHLER", True) == "HINWEIS"
    assert netlevels.capped("WARNUNG", True) == "HINWEIS"
    assert netlevels.capped("OK", True) == "OK"
    assert netlevels.capped("FEHLER", False) == "FEHLER"
