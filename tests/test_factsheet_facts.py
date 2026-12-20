"""Dock „Factsheet“: Fakten, Pin-Abdeckung und Begleitbauteile (factsheet_facts.py) und
die Zuordnung Abschnitt → Checker in der Registry (Step.reads)."""
import glob
import os
import re

import checker_registry as reg
import factsheet_facts as ff
import yamlio
from paths import FACTSHEETS, REPO


def _node(rd, pin, name=""):
    return {"refdes": rd, "pin": pin, "pin_name": name}


def _regler():
    """Abwärtsregler U1: VIN mit C1, SW mit Spule L1, FB mit Teiler R1/R2, PG offen."""
    comps = [{"refdes": r, "refdes_base": r, "kind": k}
             for r, k in (("U1", "IC"), ("C1", "C"), ("L1", "L"), ("R1", "R"), ("R2", "R"),
                          ("C2", "C"))]
    nets = [
        {"name": "GND", "nodes": [_node("U1", "1", "GND"), _node("C1", "2"), _node("R2", "2"),
                                  _node("C2", "2")]},
        {"name": "VIN", "nodes": [_node("U1", "3", "VIN"), _node("U1", "4", "EN"),
                                  _node("C1", "1")]},
        {"name": "SW", "nodes": [_node("U1", "2", "SW"), _node("L1", "1")]},
        {"name": "FB", "nodes": [_node("U1", "5", "FB"), _node("R1", "1"), _node("R2", "1")]},
        {"name": "+3V3", "nodes": [_node("L1", "2"), _node("R1", "2"), _node("C2", "1")]},
        {"name": "unconnected-PG", "nodes": [_node("U1", "6", "PG")]},
    ]
    pots = {"GND": {"role": "ground", "symbol": True}, "+3V3": {"role": "supply", "symbol": True}}
    return {"components": comps, "nets": nets, "potentials": pots}


FS = {
    "part_number": "REG1",
    "power_topology": {"applies_in_mode": "ALL", "required_parts": [
        {"id": "vin_cap", "on_pin": "VIN", "kind": "C", "role": "Eingangskondensator",
         "to_net": "GND"}]},
    "pins": [{"name": "PG", "pin_type": "OD"}],
}
READERS = {"power_topology": ["pin_circuit_check"]}
RESULTS = [
    {"checker": "pin_circuit_check", "level": "OK", "instance": "U1", "main_ref": "C1",
     "refs": ["C1"], "tag": "VIN"},
    {"checker": "voltage_divider_check", "level": "OK", "instance": None, "main_ref": "U1",
     "main_pin": {"refdes": "U1", "pin": "5"}, "refs": ["R1", "R2"], "tag": "FB"},
]


def test_pin_abdeckung_und_begleitbauteile():
    s = ff.summarize(FS, "U1", _regler(), RESULTS, READERS)
    state = {p["name"]: p["state"] for p in s["pins"]}
    assert state == {"GND": ff.GROUND, "SW": ff.NO_FACT, "VIN": ff.CHECKED, "EN": ff.NO_FACT,
                     "FB": ff.CHECKED_NO_FACT, "PG": ff.UNCONNECTED}
    # Masse und unbeschaltet zählen nicht mit; PG steht zwar in der Pin-Liste, ist aber offen
    assert s["counts"] == {"total": 4, "with_fact": 1, "checked": 2, "ground": 1,
                           "unconnected": 1}
    # die Spule am SW-Pin nennt kein Ergebnis; C1 und der Teiler sind erfasst, C2 hängt an
    # einer Schiene
    assert [c["ref"] for c in s["companions"]] == ["L1"]
    assert s["unread_sections"] == ["pins"]


def test_ergebnis_je_fakt():
    s = ff.summarize(FS, "U1", _regler(), RESULTS, READERS)
    vin = next(f for f in s["facts"] if f["section"] == "power_topology.required_parts")
    assert vin["pins"] == ["VIN"] and vin["checkers"] == ["pin_circuit_check"]
    assert vin["level"] == "OK" and vin["refs"] == ["C1"]
    pg = next(f for f in s["facts"] if f["section"] == "pins")
    assert pg["checkers"] == [] and pg["pins"] == ["PG"]


def test_mehrfachname_und_unterkennung():
    """KiCad-Pin „XTAL1/CLKIN“ heißt auch XTAL1; Kennung REFCLK.LEVEL gehört zu REFCLK; das
    Netz unter `to_net` ist kein Pin."""
    model = {"components": [{"refdes": "U4", "refdes_base": "U4", "kind": "IC"}],
             "nets": [{"name": "X1", "nodes": [_node("U4", "5", "XTAL1/CLKIN"), _node("Q1", "1")]},
                      {"name": "GND", "nodes": [_node("U4", "1", "GND"), _node("C9", "2")]}],
             "potentials": {"GND": {"role": "ground", "symbol": True}}}
    fs = {"oscillators": [{"id": "REFCLK", "in": "XTAL1", "out": "XTAL2", "to_net": "GND"}]}
    res = [{"checker": "oscillator_check", "level": "WARNUNG", "instance": "U4",
            "main_ref": "Q1", "main_pin": {"refdes": "U4", "pin": "5"}, "refs": ["Q1", "U4"],
            "tag": "REFCLK.LEVEL"}]
    s = ff.summarize(fs, "U4", model, res, {"oscillators": ["oscillator_check"]})
    f = s["facts"][0]
    assert f["pins"] == ["XTAL1/CLKIN"] and f["level"] == "WARNUNG" and f["refs"] == ["Q1"]


def test_bus_pullup_am_target():
    """Der Bus-Befund gehört dem Besitzer (Controller U9) und nennt nur den Pull-up R5; am
    Target U2 zählt er trotzdem, weil er am Netz seines SCL-Pins hängt — R5 ist dann kein
    Begleitbauteil ohne Prüfung."""
    model = {"components": [{"refdes": r, "refdes_base": r, "kind": k}
                            for r, k in (("U2", "IC"), ("U9", "IC"), ("R5", "R"))],
             "nets": [{"name": "SCL", "nodes": [_node("U2", "1", "SCL"), _node("U9", "7", "PB6"),
                                                _node("R5", "1")]},
                      {"name": "+3V3", "nodes": [_node("R5", "2"), _node("U2", "2", "VDD")]}],
             "potentials": {"+3V3": {"role": "supply", "symbol": True}}}
    fs = {"bus_interfaces": [{"protocol": "i2c", "role": "target", "pins": {"SCL": "SCL"}}]}
    res = [{"checker": "interface_check", "level": "OK", "instance": "U9", "main_ref": "R5",
            "main_net": "SCL", "refs": ["R5"], "tag": "I2C1.SCL.PULLUP"}]
    s = ff.summarize(fs, "U2", model, res, {"bus_interfaces": ["interface_check"]})
    f = s["facts"][0]
    assert f["level"] == "OK" and f["refs"] == ["R5"]
    assert s["companions"] == []
    assert next(p for p in s["pins"] if p["name"] == "SCL")["state"] == ff.CHECKED


def test_unbeschaltete_symbol_pins():
    """Pins, die im Netzmodell fehlen, kommen aus dem Symbol und gelten als unbeschaltet."""
    s = ff.summarize({}, "U1", _regler(), [], {},
                     symbol_pins=[{"pin": "7", "pin_name": "NC"}])
    assert s["pins"][-1]["name"] == "NC" and s["pins"][-1]["state"] == ff.UNCONNECTED


def test_registry_reads():
    readers = reg.factsheet_readers()
    assert readers["power_topology"] == ["pin_circuit_check"]
    assert readers["oscillators"] == ["oscillator_check"]


def test_jeder_gelesene_abschnitt_ist_gebucht():
    """Jeder Abschnitt, den ein Adapter über `instances_with(...)` holt, steht in einem
    `Step.reads` — sonst zeigt das Dock seine Fakten als „ohne Checker“."""
    src = open(os.path.join(REPO, "app", "checker_registry.py"), encoding="utf-8").read()
    used = set()
    for args in re.findall(r"instances_with\(([^)]*)\)", src):
        used |= set(re.findall(r'"([a-z_]+)"', args))
    booked = set(reg.factsheet_readers())
    assert used - booked == set()


# Wissens-Audit (Regel „In die Tiefe statt in die Breite“, CLAUDE.md): jeder Abschnitt eines
# Factsheets ist im Schema beschrieben. Ein Abschnitt darf Datenblatt-Wissen sammeln, das
# noch kein Checker prüft (das Dock zeigt ihn als „beschrieben, ohne Checker“).
# Abschnitte, die ein privates Plugin liest und beschreibt (nicht im Kern-Schema).
PLUGIN_ABSCHNITTE = {"ex_barrier"}


def _factsheet_abschnitte():
    keys = set()
    for p in glob.glob(os.path.join(FACTSHEETS, "*.yaml")):
        keys |= set(yamlio.load(p) or {})
    return keys


def test_factsheet_abschnitte_bekannt():
    """Jeder Abschnitt der Factsheets hat einen Anzeigenamen oder ist Kopfdaten — ein neuer
    Abschnitt fällt hier auf."""
    known = set(ff.META_KEYS) | set(reg.factsheet_readers()) | {
        k.split(".")[0] for k in ff.SECTION_TITLES}
    assert _factsheet_abschnitte() - known == set()


def test_jeder_abschnitt_im_schema():
    """Jeder Abschnitt der Factsheets steht in docs/factsheet-schema.md — das Schema bleibt
    die eine Referenz fürs Anlegen; ein neuer Abschnitt braucht erst seine Beschreibung."""
    doc = open(os.path.join(REPO, "docs", "factsheet-schema.md"), encoding="utf-8").read()
    fehlt = {k for k in _factsheet_abschnitte() - PLUGIN_ABSCHNITTE
             if f"`{k}" not in doc and f"{k}:" not in doc}
    assert fehlt == set(), "Abschnitt im Schema beschreiben (oder bestehenden erweitern)"


def test_gelesene_abschnitte_im_schema():
    """Jeder Abschnitt, den ein Kern-Prüfschritt liest, ist in docs/factsheet-schema.md
    beschrieben — das Schema bleibt die eine Referenz fürs Anlegen von Factsheets."""
    doc = open(os.path.join(REPO, "docs", "factsheet-schema.md"), encoding="utf-8").read()
    fehlt = {k for k in reg.factsheet_readers() if k not in PLUGIN_ABSCHNITTE
             and f"`{k}" not in doc}
    assert fehlt == set()


def test_quellen_je_fakt_und_pin():
    """Fakten tragen ihre Quellen (auch tiefer im Eintrag, doppelte einmal); ein Block aus
    Listen vererbt seine `sources` an Fakten ohne eigene; Pins die ihres Eintrags in `pins:`."""
    a = {"cite": "REG1_datasheet", "at": {"table": "7-1", "page": 28}}
    b = {"cite": "REG1_datasheet", "at": {"section": "8.2", "page": 30}, "quote": "Place C"}
    fs = {
        "part_number": "REG1",
        "power_topology": {"sources": [b], "required_parts": [
            {"id": "vin_cap", "on_pin": "VIN", "kind": "C", "sources": [a]},
            {"id": "en_pull", "on_pin": "EN", "kind": "R"}]},
        "oscillators": [{"id": "xo", "pins": ["SW"], "sources": [a],
                         "pin_capacitance": {"value": "3 pF", "sources": [a, b]}}],
        "pins": [{"name": "PG", "function": "Power good", "sources": [a]},
                 {"name": "SW", "function": "Schaltknoten"}],
    }
    s = ff.summarize(fs, "U1", _regler(), [], READERS)
    by = {f["label"]: f for f in s["facts"]}
    assert by["vin_cap"]["sources"] == [a]                # eigene Quelle
    assert by["en_pull"]["sources"] == [b]                # vom Block geerbt
    assert by["xo"]["sources"] == [a, b]                  # tiefer im Eintrag, ohne Doppel
    assert "power_topology.sources" not in {f["section"] for f in s["facts"]}
    assert by["PG"]["pin"] == "PG" and by["PG"]["description"] == "Power good"
    pins = {p["name"]: p for p in s["pins"]}
    assert pins["PG"]["sources"] == [a]                   # Pin-Übersicht -> Pin
    assert pins["SW"]["sources"] == [] and pins["VIN"]["sources"] == []


def test_pin_quelle_aus_bonding_sources():
    """Pins ohne eigene Quelle tragen die Fundstelle des Bondings (`bonding_sources`) des
    bestellten Gehäuses; eine eigene Quelle am Pin geht vor; ohne bekanntes Gehäuse alle."""
    tab = {"cite": "REG1_datasheet", "at": {"table": "5-1", "page": 3}}
    fig = {"cite": "REG1_datasheet", "at": {"figure": "5-2", "page": 4}}
    own = {"cite": "REG1_datasheet", "at": {"section": "5.4", "page": 25}}
    pins = [{"name": "PG", "function": "Power good", "sources": [own]},
            {"name": "SW", "function": "Schaltknoten"}]
    s = ff.summarize({"bonding_sources": [tab], "pins": pins}, "U1", _regler(), [], READERS)
    by = {p["name"]: p for p in s["pins"]}
    assert by["PG"]["sources"] == [own] and by["SW"]["sources"] == [tab]
    assert by["VIN"]["sources"] == []                      # nicht in `pins:` beschrieben
    assert "bonding_sources" not in {f["section"] for f in s["facts"]}
    per_pkg = {"bonding_sources": {"A": [tab], "B": [fig]}, "pins": pins}
    sw = lambda pkg: next(p for p in ff.summarize(per_pkg, "U1", _regler(), [], READERS,
                                                  package=pkg)["pins"] if p["name"] == "SW")
    assert sw("B")["sources"] == [fig]
    assert sw(None)["sources"] == [tab, fig]
