"""Eigenschaften-Panel: Datenmodell (app/inspector_model.py) und die reinen Erzeuger
für Bauteil, Block (app/part_props.py) und Netz (app/net_info.py)."""
import pytest

import inspector_model as im
import part_props
from net_info import NetInfo


# ------------------------------------------------------------------ Datenmodell
def test_leere_zeilen_und_abschnitte_entfallen():
    assert im.ro("Wert", None) is None
    assert im.ro("Wert", "") is None
    assert im.ro("Pins", 0) is not None                  # 0 ist ein Wert
    assert im.group("x", "X", [None, im.ro("A", "")]) is None
    g = im.group("x", "X", [im.ro("A", 1), None])
    assert [f.label for f in g.fields] == ["A"]
    assert im.groups(None, g, None) == (g,)


def test_anzeigetext_mit_einheit():
    assert im.Field("U", 5.0, unit="V").text == "5 V"
    assert im.Field("C", 1.5e-9, unit="F").text == "1.5e-09 F"
    assert im.Field("bestückt", True).text == "ja"
    assert im.Field("Netze", ["A", "B"]).text == "A, B"
    assert im.Field("leer", None, unit="V").text == ""


def test_unbekannte_zeilenart_wird_abgewiesen():
    with pytest.raises(ValueError):
        im.Field("X", 1, kind="slider")


# ------------------------------------------------------------------ Bauteil
@pytest.fixture(autouse=True)
def _ohne_factsheet_suche(monkeypatch):
    """Bestellschlüssel nicht über die echten Factsheets suchen (Test ohne Wissen)."""
    monkeypatch.setattr(part_props, "factsheet_hit", lambda comp, row: None)


def test_pinning_abschnitt(monkeypatch):
    """Pinning: Gehäuse des Bondings und Stand im Online-Puffer, ohne die Pin-Liste."""
    import checker_registry
    import pinout_fetch
    from partsdb import cli
    monkeypatch.setattr(cli, "get_pinouts", lambda mpn: [])
    assert part_props.part_sheet(_comp()).group("pinning") is None          # Widerstand
    s = part_props.part_sheet(_comp(kind="SEMI"), known_mpn="S4X8BSRP")
    assert [(f.label, f.text) for f in s.group("pinning").fields] == [
        ("Bonding (Factsheet)", "kein Factsheet"), ("Online-Puffer", "kein Datensatz")]
    monkeypatch.setattr(checker_registry, "factsheet_bonding",
                        lambda fs, m: {"label": "", "package": "SOT89",
                                       "pins": {"1": "K", "2": "A", "3": "G"}})
    monkeypatch.setattr(pinout_fetch, "buffer_state",
                        lambda recs, src: ("SOT-89, abgerufen 2026-12-18 · ungeprüft", True))
    g = part_props.pinning_group(_comp(kind="SEMI"), ({}, {}, None), "S4X8BSRP")
    assert [f.text for f in g.fields] == [
        "Gehäuse SOT89 · 3 Pins", "EasyEDA: SOT-89, abgerufen 2026-12-18 · ungeprüft"]


def _comp(**kw):
    c = {"refdes": "R12", "kind": "RES", "part": "R0603_10K", "value": "10k",
         "sheet": "Power", "pins": [{"pin": "1"}, {"pin": "2"}]}
    c.update(kw)
    return c


def test_bauteil_ohne_db_nur_bauteil_abschnitt():
    s = part_props.part_sheet(_comp())
    assert s.subject == im.Subject("part", "R12")
    assert s.title == "R12"
    assert [g.id for g in s.groups] == ["part"]
    assert s.groups[0].title == "Bauteil"
    labels = [f.label for f in s.groups[0].fields]
    assert labels[0] == "Typ" and "Block" in labels and "Pins" in labels
    assert "Gruppe" not in labels                        # ohne DB-Gruppe keine Zeile
    assert s.status[0] == "error"


def test_reihenfolge_der_abschnitte_unabhaengig_vom_aufruf():
    cfg = im.group("config", "Konfiguration", [im.ro("Modus EN", "extern")])
    calcs = im.group("calcs", "Rechnungen", [im.Field("Spannungsbegrenzung", "öffnen",
                                                      kind="link", action="calc.open")])
    row = {"mpn": "RC0603FR-0710KL", "manufacturer": "Yageo", "package": "0603",
           "params": {"resistance": 10000.0}}
    s = part_props.part_sheet(_comp(), row, "resistor", calcs=calcs, config=cfg)
    assert [g.id for g in s.groups] == ["part", "config", "db", "calcs"]
    assert s.status[:2] == ("ok", "DB-Treffer:")
    db = s.group("db")
    assert [f.label for f in db.fields][:3] == ["MPN", "Hersteller", "Package"]


def test_generische_kennwerte_nur_ohne_db_treffer():
    gen = {"params": {"resistance": 10000.0, "tolerance": 1.0}}
    s = part_props.part_sheet(_comp(), None, "resistor", gen)
    assert [g.id for g in s.groups] == ["part", "generic"]
    assert s.status[:2] == ("ok", "Generisch:")
    row = {"mpn": "X", "params": {}}
    assert s.group("generic") and not part_props.part_sheet(
        _comp(), row, "resistor", gen).group("generic")


def test_geratene_gruppe_ohne_db_abschnitt():
    s = part_props.part_sheet(_comp(), None, "resistor")
    assert s.status[0] == "warn" and s.group("db") is None


def test_kennzeichen_ex_und_platzhalter():
    s = part_props.part_sheet(_comp(ex_relevant=True, placeholder=True))
    assert s.badges == (("Ex", "info"), ("Platzhalter", "error"))


def test_ex_im_cad_nur_bei_abweichung():
    same = part_props.part_group(_comp(ex_live="ja", ex_orig="ja"))
    diff = part_props.part_group(_comp(ex_live="ja", ex_orig="docu"))
    assert "Ex im CAD" not in [f.label for f in same.fields]
    assert ("Ex im CAD", "docu") in [(f.label, f.value) for f in diff.fields]


def test_footprint_und_seite_nur_mit_pcb():
    ohne = part_props.part_group(_comp())
    assert "Footprint" not in [f.label for f in ohne.fields]
    mit = part_props.part_sheet(_comp(), layout={"footprint": "SOT89", "side": "bottom"})
    fields = [(f.label, f.value) for f in mit.group("part").fields]
    assert ("Footprint", "SOT89") in fields and ("Bestückseite", "unten") in fields


def test_db_qualifizierer_ins_label():
    g = part_props.db_group({"mpn": "X", "params": {"supply_voltage_max": 5.5}}, None)
    assert ("supply voltage (max)", "5.5") in [(f.label, f.text) for f in g.fields]


def test_url_felder_nur_mit_schalter(monkeypatch):
    row = {"mpn": "X", "datasheet_url": "https://example.com/x.pdf"}
    assert "datasheet url" not in [f.label for f in part_props.db_group(row, None).fields]
    monkeypatch.setattr(part_props, "SHOW_URLS", True)
    assert "datasheet url" in [f.label for f in part_props.db_group(row, None).fields]


def test_block():
    s = part_props.block_sheet({"refdes": "B2", "part": "POWER", "sheet": "Power",
                                "ex_relevant": True, "placeholder": True})
    assert s.subject.kind == "block"
    assert [(f.label, f.value) for f in s.groups[0].fields][:1] == [("Typ", "BLOCK")]
    assert s.badges == (("Ex", "info"),)                 # Platzhalter nur am Bauteil
    assert s.footer and s.status is None


# ------------------------------------------------------------------ Netz
class _Netz(NetInfo):
    """NetInfo ohne Projektordner: Modell und Ex-Domänen direkt vorgegeben."""

    def __init__(self, model, exdom):
        self._model, self._exdom = model, exdom


def _netinfo():
    model = {"nets": [{"name": "+3V3", "sheets": ["Power"],
                       "nodes": [{"refdes": "U10", "pin": "2"}, {"refdes": "C2", "pin": "1"}]}],
             "net_attrs_functional": {"+3V3": {"v_nom": 3.3, "origin": "netzname"}}}
    return _Netz(model, {"domains": [], "barriers": []})


def test_netz_gruppen_und_reihenfolge():
    s = _netinfo().net_sheet("+3V3")
    assert s.subject == im.Subject("net", "+3V3") and s.title == "Netz +3V3"
    assert [g.id for g in s.groups] == ["net.func", "net.ex", "net.potential", "net.topology"]
    soll = s.group("net.func").fields[0]                 # einstellbar wie unter Spannungs-Rails
    assert soll.label == "Sollspannung" and soll.value is None
    assert soll.hint == "erkannt 3,3 V · aus dem Netznamen" and soll.action is None
    assert soll.target == im.Target("rails", ("+3V3",))
    pins = s.group("net.topology").fields[1].value
    assert pins == "2: C2.1, U10.2"                      # natürlich sortiert


def test_netz_im_ex_blockdiagramm_ex_zuerst():
    s = _netinfo().net_sheet("+3V3", ex_view=True)
    assert [g.id for g in s.groups][:2] == ["net.ex", "net.func"]


# ------------------------------------------------------------------ Zeilen-Regeln
def test_editor_braucht_ziel_und_aktion_braucht_namen():
    with pytest.raises(ValueError):
        im.Field("Modus", "A", kind="enum")
    with pytest.raises(ValueError):
        im.Field("Ändern …", kind="button")
    assert im.Field("Ändern …", kind="button", action="pinout.edit").action == "pinout.edit"


def test_auswahl_zeigt_ihre_erlaeuterung():
    f = im.Field("VOS", "VOS0", kind="enum", labels={"VOS0": "VCAP 1,35 V"},
                 target=im.Target("project", ("x",)))
    assert f.text == "VOS0 — VCAP 1,35 V"


# ------------------------------------------------------------------ Konfiguration
import config_props                                       # noqa: E402

_FS = {"modes": [{"mode_id": "VOS", "options": ["VOS0", "VOS1"], "description": "Kernspannung"}],
       "provides_rail": [{"pin": "VCAP", "v_nom": 1.35, "when_mode": {"VOS": "VOS0"}}],
       "analog_config": [{"calc": "rt_freq_powerlaw"}]}


def test_konfiguration_modi_mit_zielen():
    """Analoge Parameter sind Rechnungen, keine Zeilen der Konfiguration."""
    inst = {"factsheet": "x.yaml", "modes": {"VOS": {"choice": "VOS0", "note": "warum"}}}
    g = config_props.config_group("U3", inst, _FS, {"VOS": ("WARNUNG", "⚠", "passt nicht")})
    (mode,) = g.fields
    assert (mode.kind, mode.value, mode.options) == ("enum", "VOS0", ("VOS0", "VOS1"))
    assert mode.target == im.Target("project", ("instances", "U3", "modes", "VOS", "choice"))
    assert mode.note == ("instances", "U3", "modes", "VOS") and mode.noted
    assert mode.labels == {"VOS0": "VCAP 1,35 V"} and mode.status == "⚠"
    assert "passt nicht" in mode.tip and "Kernspannung" in mode.tip


def test_keine_konfiguration_ohne_modi_und_parameter():
    assert config_props.config_group("U3", {"factsheet": "x.yaml"}, {}) is None
    assert config_props.config_group("U3", None, _FS) is None


def test_steckerbelegung_knoepfe():
    leer = config_props.connector_group("X3", None)
    assert [(f.kind, f.action, f.arg) for f in leer.fields[1:]] == [("button", "pinout.edit", "X3")]
    da = config_props.connector_group("X3", "Belegung.xlsx")
    assert [f.action for f in da.fields[1:]] == ["pinout.edit", "pinout.remove"]


# ------------------------------------------------------------------ Projekt, Ex
import project_props                                      # noqa: E402


def test_projekt_lesen_und_einstellen_in_einer_liste():
    man = {"project": "Board A", "inputs": {"schematic": "../a.sch", "cad_type": "pulsonix"},
           "power": {"v_tol_default": 0.05, "rail_voltages": {"+5V": 5.0}}}
    s = project_props.project_sheet(man, "C:/x/xaminer", input_exists=lambda d: True)
    assert s.title == "Board A" and s.subject == im.Subject("project")
    ids = [g.id for g in s.groups]
    assert ids[:2] == ["project", "project.data"] and "project.import" in ids
    power = s.group("project.power")
    # die Schienen stellt der Navigator-Eintrag „Spannungs-Rails“ ein, nicht diese Liste
    assert [f.target.path for f in power.fields] == [("power", "v_tol_default")]
    zo = s.group("project.import").fields[0]
    assert zo.target.path == ("import", "zero_ohm_short") and zo.value == "l1"
    assert "✓" in s.group("project.inputs").fields[0].value
    assert s.group("project.pinouts").fields[-1].arg == ""          # neu zuordnen


def test_ex_spezifikation():
    s = project_props.ex_spec_sheet({"intrinsic_safety": {
        "apparatus": {"protection_level": "ia"},
        "interfaces": [{"name": "APL", "direction": "input", "members": ["X1"], "Ui": 17.5}]}})
    lvl = s.group("ex.apparatus").fields[0]
    assert lvl.value == "ia" and lvl.target.path == ("intrinsic_safety", "apparatus",
                                                     "protection_level")
    assert s.group("ex.interfaces").fields[1].value == "input · 1 Klemmen · Ui 17.5 V"


# ------------------------------------------------------------------ Interfaces
import ex_interfaces                                      # noqa: E402


def test_interface_sheet():
    iface = {"name": "APL", "direction": "input", "members": ["X1"], "Ui": 17.5}
    derived = {"nets": ["APL+", "APL-"], "reference": "APL-", "detected": "APL-",
               "ref_present": True}
    s = ex_interfaces.interface_sheet(iface, ["X1", "X2", "TP3"], derived, ["APL+", "APL-"],
                                      highlight=["X2"])
    assert s.subject == im.Subject("interface", "APL")
    pins = s.group("iface.pins").fields
    assert (pins[0].kind, pins[0].action, pins[0].arg) == ("item", "iface.member_remove", "X1")
    assert pins[1].options == ("X2", "TP3") and pins[1].marked == {"X2"}
    ui = s.group("iface.entity_in").fields[0]
    assert ui.value == 17.5 and ui.target == im.Target(ex_interfaces.STORE, ("APL", "Ui"))
    ref = s.group("iface.reference").fields[1]
    assert ref.marked == "APL-" and ref.target.path == ("APL", "reference")


# ------------------------------------------------------------------ Suche
def test_suche_schreibt_sonderzeichen_aus():
    from property_grid import search_text
    assert search_text("0-Ω-Brücke") == "0 ohm brücke"
    assert search_text("Clim [µH]") == "clim [uh]"
    assert "0 ohm" in search_text("0-Ω-Widerstände verschmelzen")


# ------------------------------------------------------------------ Rechnungen
_CALCS = [{"id": "divider@R2", "title": "Spannungsteiler", "refs": {"R_top": ["R1"], "R_bot": ["R2"]}},
          {"id": "zener_clamp@R1", "title": "Spannungsbegrenzung",
           "refs": {"R_v": ["R1"], "D_z": ["D3"]}, "verdict": "ok"}]


def test_rechnungen_haupt_bauteil_zuerst():
    assert [c["id"] for c in part_props.calcs_of("R1", _CALCS)] == ["zener_clamp@R1", "divider@R2"]
    assert part_props.is_main(_CALCS[1], "R1") and not part_props.is_main(_CALCS[0], "R1")
    assert part_props.calcs_of("C9", _CALCS) == []


def test_abschnitt_rechnungen_mit_links():
    g = part_props.calcs_group("R1", _CALCS)
    assert [(f.label, f.value, f.kind, f.action, f.arg) for f in g.fields] == [
        ("Spannungsbegrenzung", "öffnen (Haupt-Bauteil)", "link", "calc.open", "zener_clamp@R1"),
        ("Spannungsteiler", "öffnen (R_top)", "link", "calc.open", "divider@R2")]
    assert part_props.calcs_group("C9", _CALCS) is None
    assert g.fields[0].note == ("calculations", "zener_clamp@R1") and g.fields[1].note is None
    noted = part_props.calcs_group("R1", _CALCS, {"zener_clamp@R1": {"rationale": "EMV"}})
    assert noted.fields[0].noted
    s = part_props.part_sheet(_comp(refdes="R1"), calcs=g)
    assert [x.id for x in s.groups][-1] == "calcs"


# ------------------------------------------------------------------ Einstellungen
def test_einstellungen_als_zeilen():
    import options
    import options_dialog
    values = {o.key: o.default for o in options.OPTIONS}
    groups = options_dialog.option_groups(values)
    fields = {f.target.path[0]: f for g in groups for f in g.fields if f.target}
    zo = fields["checks.zero_ohm_bridges_part"]
    assert zo.kind == "bool" and zo.default is False and zo.target.store == "options"
    assert "Fundstelle: import_findings.WARN_ZERO_OHM_BRIDGES_PART" in zo.tip
    lv = fields["gui.layout_version"]
    assert lv.kind == "int" and lv.default == 6
    # Schalter, deren Modul hier nicht ladbar ist: nur lesen
    one = next(iter(values))
    missing = options_dialog.option_field(options.BY_KEY[one], {})
    assert missing.kind == "ro" and missing.value == "— hier nicht geladen —"


def test_projekt_loetstopplack_nur_mit_layout():
    man = {"project": "Board A", "inputs": {"schematic": "a.sch", "cad_type": "pulsonix"}}
    s = project_props.project_sheet(man, "C:/x/xaminer")
    assert s.group("project.pcb") is None                         # ohne Layout keine Platine
    man["inputs"]["layout"] = "a.pcb"
    f = project_props.project_sheet(man, "C:/x/xaminer").group("project.pcb").fields[0]
    assert (f.kind, f.value, f.target.path) == ("enum", "green", ("pcb", "solder_mask"))
    assert f.labels["red"] == "Rot" and "light_blue" in f.options
    man["pcb"] = {"solder_mask": "red"}
    assert project_props.project_sheet(man, "C:/x/xaminer").group("project.pcb") \
        .fields[0].value == "red"


def test_rail_eingabe_lesen_und_schreiben():
    assert project_props.parse_rail_text("3,3") == (3.3, None)
    assert project_props.parse_rail_text("9,6…15 V") == ({"min": 9.6, "max": 15.0}, None)
    assert project_props.parse_rail_text("15 (9.6..15)") == ({"nom": 15.0, "min": 9.6, "max": 15.0}, None)
    assert project_props.parse_rail_text("  ") == (None, None)          # Erklärung entfällt
    for bad in ("drei", "16 (9,6…15)", "5…3"):
        assert project_props.parse_rail_text(bad)[1], bad
    for v in (3.3, {"min": 2.1, "max": 3.3}, {"nom": 15, "min": 9.6, "max": 15}):
        assert project_props.parse_rail_text(project_props.rail_text(v))[0] == v


def test_spannungs_rails_je_bezugspotential():
    model = {"potentials": {"nets": {
                 "3V3": {"role": "supply", "domain": "GND"},
                 "VDD_ISO": {"role": "supply", "domain": "GND_ISO"},
                 "VBUS": {"role": "supply", "domain": "GND"},
                 "GND": {"role": "ground", "domain": "GND"}}},
             "net_attrs_functional": {
                 "3V3": {"v_nom": 3.3, "origin": "netzname", "intent": True},
                 "$12": {"v_nom": 3.048, "origin": "fb_teiler:U5", "intent": False},
                 "VBUS": {"v_nom": 5.0, "v_min": 4.4, "v_max": 5.5, "range": "deklariert",
                          "origin": "deklariert", "intent": True}}}
    man = {"power": {"rail_voltages": {"VBUS": {"nom": 5.0, "min": 4.4, "max": 5.5}, "ALT": 12}}}
    s = project_props.rails_sheet(man, model)
    assert s.subject == im.Subject("rails")
    assert [g.title for g in s.groups] == ["Gerechnete und vorgeschlagene Spannungen", "Bezug GND (2)",
                                           "Bezug GND_ISO (1)", "Bezug unbekannt (1)",
                                           "Nicht im Schaltplan (1)"]
    gnd = {f.label: f for f in s.group("rails.Bezug GND").fields}
    assert gnd["3V3"].hint == "erkannt 3,3 V · aus dem Netznamen"    # Intent: nichts zu übernehmen
    assert gnd["3V3"].value is None and gnd["3V3"].action is None
    assert gnd["VBUS"].value == "5 (4,4…5,5)" and gnd["VBUS"].action is None
    reg = s.group("rails.Bezug unbekannt").fields[0]                 # gerechneter Regler-Ausgang
    assert reg.label == "$12" and reg.arg == "3,048" and reg.action_label == "Übernehmen"
    iso = s.group("rails.Bezug GND_ISO").fields[0]
    assert iso.hint.startswith("unbekannt") and iso.action is None
    (btn,) = s.group("rails.adopt").fields
    assert btn.arg == {"$12": "3,048"}
    assert s.status[0] == "warn"                                     # VDD_ISO ohne Spannung

