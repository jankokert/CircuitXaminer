"""
factsheet_facts.py - Was ein Factsheet über eine Instanz weiß und was davon geprüft wird.

Für die Anzeige „Factsheet“ der App (app/factsheet_dock.py), ohne Qt: aus dem Factsheet
einer Instanz, dem Netzmodell und den Ergebnissen des letzten Laufs entstehen

  * die **Fakten** je Abschnitt (`power_topology.required_parts`, `bus_interfaces`, …)
    mit den Pins, die sie nennen, den Checkern, die den Abschnitt lesen, und dem
    Ergebnis im Projekt (Befunde/Bestätigungen am selben Pin bzw. derselben Kennung);
  * die **Pin-Abdeckung**: je Pin des Bauteils, ob ein Fakt ihn nennt (mit bzw. ohne
    Checker), ob ihn ein Checker ohne Fakt prüft (FB-Teiler über die Bauteil-DB) — Masse
    und unbeschaltete Pins zählen nicht mit;
  * die **Begleitbauteile ohne Prüfung**: Passive (R/C/L) an einem Pin-Netz, das keine
    Schiene ist, die in keinem Befund und keiner Bestätigung zur Instanz vorkommen
    (die Spule am SW-Pin eines Reglers, dessen Factsheet sie nicht beschreibt).

Welcher Checker welchen Abschnitt liest, sagt die Registry (`Step.reads`,
`checker_registry.factsheet_readers()`); hier kommt es als Parameter `readers` an. Ein
Unterabschnitt (`power_topology.supply_ranges`) kann eigene Leser haben; sonst gelten die
des Abschnitts.
Abschnitte, die kein Checker liest und die keine Kopfdaten sind, erscheinen als
„beschrieben, ohne Checker“ — so wird sichtbar, was im Factsheet steht, aber nicht
geprüft wird.

Masse/Versorgung beantwortet die Potential-Tabelle (`potentials`), die Pin-Namen werden
über die `function_aliases` des Factsheets verglichen (checklib.make_normalizer).
"""
from checklib import PASSIVE_TWO_POLES, make_normalizer
from factsheet_labels import entry_label        # Bezeichnung wie im Quellen-Prüfer
import part_pattern
import potentials

# Kopfdaten und Hilfsangaben: keine prüfbaren Fakten über die Beschaltung.
META_KEYS = frozenset({
    "part_number", "part_options", "manufacturer", "category", "short_description",
    "factsheet_status", "sources", "last_updated", "datasheet", "package", "scope",
    "family", "extends", "modes", "function_aliases", "strap_hints", "experience_notes",
    "bonding_sources",
})

# Anzeigename je Abschnitt (Factsheet-Schema, docs/factsheet-schema.md); unbekannte
# Abschnitte (z. B. aus Plugins) erscheinen mit ihrem Schlüssel.
SECTION_TITLES = {
    "power_topology.required_parts": "Pflicht-Beschaltung der Pins",
    "power_topology.connectivity_rules": "Konnektivitäts-Regeln",
    "power_topology.supply_ranges": "Betriebsbereich der Versorgung",
    "interfaces": "Schnittstellen-Passiva",
    "bus_interfaces": "Bus-Anschlüsse",
    "mode_straps": "Straps (digital)",
    "value_straps": "Straps (wertkodiert)",
    "mode_forbids": "Modus-Ausschlüsse",
    "mode_requires": "Modus-Abhängigkeiten",
    "pin_voltage_ranges": "Pin-Spannungsbereiche",
    "provides_rail": "Pins, die ein Niveau erzeugen",
    "oscillators": "Takt-Oszillatoren",
    "factory_configs": "Werkseinstellungen",
    "led_outputs": "Status-LEDs",
    "analog_config": "Analoge Konfiguration",
    "pins": "Pin-Übersicht",
    "truth_table": "Wahrheitstabelle",
    "ex_barrier": "Ex-Barriere",
}

# Felder, deren Text keinen Pin nennt (Netze, Prosa, Bauteilart) — beim Sammeln der
# Pin-Namen eines Fakts übersprungen.
_NOT_PIN_KEYS = frozenset({
    "to_net", "net", "nets", "rail", "kind", "role", "label", "description", "note",
    "justification", "sources", "source", "value_display", "criticality", "id",
    "applies_in_mode", "applies_in_modes", "when_mode", "unless_mode", "mode", "sets_mode",
    "calc", "protocol", "signal_class", "pin_type", "connection_type", "topic",
})

# Zustand eines Pins (Reihenfolge = Anzeige)
CHECKED = "geprüft"                  # Fakt in einem Abschnitt, den ein Checker liest
DESCRIBED = "beschrieben"            # Fakt nur in Abschnitten ohne Checker
CHECKED_NO_FACT = "geprüft ohne Fakt"   # Checker meldet am Pin, Factsheet nennt ihn nicht
NO_FACT = "ohne Fakt"
GROUND = "Masse"
UNCONNECTED = "unbeschaltet"
COUNTED = (CHECKED, DESCRIBED, CHECKED_NO_FACT, NO_FACT)

_LEVEL_RANK = {"FEHLER": 0, "WARNUNG": 1, "HINWEIS": 2, "INFO": 3, "OK": 4}


# ---------------------------------------------------------------- Fakten
def _section_items(fs):
    """[(Abschnitt, Schlüssel oben, [Einträge], Quellen des Blocks)] in der Reihenfolge
    der Datei. Listen sind je Eintrag ein Fakt, ein Block aus Listen (power_topology)
    teilt sich in Unterabschnitte (seine `sources` erben die Fakten ohne eigene), ein
    einzelner Block ist EIN Fakt."""
    out = []
    for key, val in (fs or {}).items():
        if key in META_KEYS or val in (None, [], {}):
            continue
        if isinstance(val, list):
            out.append((key, key, [v for v in val if v is not None], ()))
        elif isinstance(val, dict) and any(isinstance(v, list) and v and isinstance(v[0], dict)
                                           for k, v in val.items() if k != "sources"):
            inherited = val.get("sources") or ()
            for sub, sv in val.items():
                if sub != "sources" and isinstance(sv, list) and sv:
                    out.append((f"{key}.{sub}", key, sv, inherited))
        else:
            out.append((key, key, [val], ()))
    return out


def _strings(node, key=None):
    """Alle Texte eines Fakts, die ein Pin-Name sein können."""
    if key in _NOT_PIN_KEYS:
        return
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(v, k)
    elif isinstance(node, (list, tuple)):
        for v in node:
            yield from _strings(v, key)


def _label(item, i, key=None):
    if not isinstance(item, dict):
        return str(item)[:60]
    if key == "pins" and item.get("name"):            # Pin-Übersicht: der Pin-Name
        return str(item["name"])
    return entry_label(item) or f"Eintrag {i + 1}"


def _source_key(src):
    return (src.get("cite"), repr(sorted((src.get("at") or {}).items())), src.get("quote"),
            src.get("note"))


def fact_sources(item, inherited=()):
    """Quellen eines Fakts: alle `sources` im Eintrag (beliebig tief, z. B. an
    `pin_capacitance` eines Oszillators), doppelte nur einmal; ohne eigene die des
    Abschnitts (`inherited`). Nur strukturierte Quellen (Dicts)."""
    out, seen = [], set()

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "sources" and isinstance(v, list):
                    for s in v:
                        if isinstance(s, dict) and _source_key(s) not in seen:
                            seen.add(_source_key(s))
                            out.append(s)
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(item)
    return out or [s for s in inherited or () if isinstance(s, dict)]


def pin_aliases(norm, pin_names):
    """{Name: kanonischer Pin-Name}: der ganze Pin-Name und jeder Teil eines
    Mehrfachnamens (KiCad „XTAL1/CLKIN“ heißt auch XTAL1 und CLKIN)."""
    amap = {}
    for n in pin_names:
        if not n:
            continue
        full = norm(n)
        amap.setdefault(full, full)
        for part in str(n).split("/"):
            if part.strip():
                amap.setdefault(norm(part.strip()), full)
    return amap


def facts(fs, pin_names, readers):
    """[{section, key, title, ids, label, pins, sources, pin, checkers}] — je Fakt die
    genannten Pins (kanonisch, nur solche, die das Bauteil hat), seine Kennungen (`id`,
    `sets_mode`), seine Fundstellen (`fact_sources`), bei der Pin-Übersicht der
    beschriebene Pin (`pin`) und die Checker des Abschnitts.
    `pin_names` = Pin-Namen des Bauteils, `readers` = {Schlüssel: [checker]}."""
    norm = make_normalizer(fs or {})
    amap = pin_aliases(norm, pin_names)
    out = []
    for section, key, items, inherited in _section_items(fs):
        for i, item in enumerate(items):
            pins = []
            for s in _strings(item):
                c = amap.get(norm(s.strip()))
                if c and c not in pins:
                    pins.append(c)
            out.append({"section": section, "key": key,
                        "title": SECTION_TITLES.get(section, section),
                        "ids": [str(item[k]) for k in ("id", "sets_mode")
                                if isinstance(item, dict) and item.get(k)],
                        "label": _label(item, i, key), "pins": pins,
                        # Pin-Übersicht: Pin-Beschreibung aus dem Factsheet (`function`)
                        "description": (" ".join(str(item.get("function") or "").split())
                                        if key == "pins" and isinstance(item, dict) else ""),
                        "sources": fact_sources(item, inherited),
                        # Eintrag der Pin-Übersicht: der Pin, den er beschreibt
                        "pin": (amap.get(norm(str(item["name"]).strip()))
                                if key == "pins" and isinstance(item, dict) and item.get("name")
                                else None),
                        "checkers": list(readers.get(section) or readers.get(key) or ())})
    return out


# ---------------------------------------------------------------- Bauteil-Pins
def ic_pins(model, ic, symbol_pins=()):
    """[{refdes, pin, name, net, n_nodes}] aller Pins der Instanz (Gatter über
    refdes_base); Pins aus `symbol_pins`, die im Netzmodell fehlen, ohne Netz."""
    gates = {c["refdes"] for c in (model or {}).get("components") or []
             if c.get("refdes") == ic or c.get("refdes_base") == ic} or {ic}
    out, seen = [], set()
    for n in (model or {}).get("nets") or []:
        nodes = n.get("nodes") or []
        for nd in nodes:
            if nd.get("refdes") in gates:
                k = (nd["refdes"], str(nd.get("pin")))
                if k not in seen:
                    seen.add(k)
                    out.append({"refdes": nd["refdes"], "pin": str(nd.get("pin")),
                                "name": nd.get("pin_name") or str(nd.get("pin")),
                                "net": n.get("name"), "n_nodes": len(nodes)})
    for p in symbol_pins or ():
        k = (ic, str(p.get("pin")))
        if k not in seen and not any(x["pin"] == k[1] for x in out):
            out.append({"refdes": ic, "pin": k[1], "name": p.get("pin_name") or k[1],
                        "net": None, "n_nodes": 0})
    return sorted(out, key=lambda x: _pin_key(x["pin"]))


def _pin_key(pin):
    s = str(pin)
    return (0, int(s), "") if s.isdigit() else (1, 0, s)


# ---------------------------------------------------------------- Ergebnisse
def _related(f, ic, gates):
    mp = f.get("main_pin") or {}
    return (f.get("instance") == ic or f.get("main_ref") in gates
            or mp.get("refdes") in gates)


def _tag_hits(tag, keys):
    """Kennung eines Ergebnisses passt zum Fakt: gleich oder Unterkennung (REFCLK.LEVEL)."""
    t = str(tag or "")
    return bool(t) and any(t == k or t.startswith(k + ".") for k in keys)


def results_for(ic, gates, results):
    """Befunde und Bestätigungen, die zur Instanz gehören."""
    return [f for f in results or () if _related(f, ic, gates)]


def _pin_of(f, pin_name):
    """Kanonischer Pin-Name, an dem ein Ergebnis hängt (main_pin, sonst tag)."""
    mp = f.get("main_pin") or {}
    if mp.get("pin") is not None and str(mp["pin"]) in pin_name:
        return pin_name[str(mp["pin"])]
    return None


def worst(levels):
    lv = [x for x in levels if x]
    return min(lv, key=lambda x: _LEVEL_RANK.get(x, 9)) if lv else None


# ---------------------------------------------------------------- Zusammenfassung
def summarize(fs, ic, model, results, readers, symbol_pins=(), package=None):
    """Alles für die Anzeige einer Instanz:
    {facts, pins, counts, companions, unread_sections}. Fakten und Pins tragen ihre
    Fundstellen (`sources`, je Pin die seines Eintrags in der Pin-Übersicht; ohne eigene
    die Fundstelle des Bondings `bonding_sources` für das bestellte Gehäuse `package`,
    den Schlüssel aus `part_pattern.bonding`; None = Gehäuse unbekannt).

    `results` = Befunde + Bestätigungen des Laufs (findings.py-Dicts), `readers` =
    {Factsheet-Schlüssel: [checker]}."""
    table = (model or {}).get("potentials")
    norm = make_normalizer(fs or {})
    pins = ic_pins(model, ic, symbol_pins)
    gates = {p["refdes"] for p in pins} | {ic}
    pin_name = {p["pin"]: norm(p["name"]) for p in pins}
    fl = facts(fs, [p["name"] for p in pins], readers)
    bonding_src = part_pattern.bonding_sources(fs, package)
    for f in fl:                                       # Pin ohne eigene Quelle: die des Bondings
        if f["key"] == "pins" and not f["sources"]:
            f["sources"] = list(bonding_src)

    # Signalnetze der Pins (ohne Masse/Schienen): ein Ergebnis eines Checkers, der dieses
    # Factsheet liest, gehört auch dann zur Instanz, wenn es am Netz eines ihrer Pins hängt
    # (Bus-Pull-up R5 am SCL eines Targets: Besitzer des Befunds ist der Bus).
    net_pins = {}
    for p in pins:
        if p["net"] and p["n_nodes"] > 1 and not potentials.is_rail(p["net"], table):
            net_pins.setdefault(p["net"], set()).add(pin_name[p["pin"]])
    fs_checkers = {c for f in fl for c in f["checkers"]}
    mine = results_for(ic, gates, results)
    mine += [r for r in results or () if r not in mine and r.get("checker") in fs_checkers
             and r.get("main_net") in net_pins]

    for f in fl:                                       # Ergebnis je Fakt
        keys = set(f["pins"]) | set(f["ids"])
        hits = [r for r in mine if r.get("checker") in f["checkers"]
                and (_tag_hits(r.get("tag"), keys) or _pin_of(r, pin_name) in keys
                     or net_pins.get(r.get("main_net"), set()) & keys)]
        f["level"] = worst(r.get("level") for r in hits)
        f["refs"] = sorted({x for r in hits for x in r.get("refs") or () if x not in gates})

    by_pin = {}
    for f in fl:
        for c in f["pins"]:
            by_pin.setdefault(c, []).append(f)
    amap = pin_aliases(norm, [p["name"] for p in pins])
    checked_at = {}                                   # Pin -> Checker ohne Fakt
    for r in mine:
        c = _pin_of(r, pin_name) or (amap.get(norm(str(r["tag"]))) if r.get("tag") else None)
        for c in ({c} if c else net_pins.get(r.get("main_net"), ())):
            checked_at.setdefault(c, set()).add(r.get("checker"))

    covered_refs = {x for r in mine for x in r.get("refs") or ()}
    kinds = {c["refdes"]: c.get("kind") for c in (model or {}).get("components") or []}
    members = {n.get("name"): [nd.get("refdes") for nd in n.get("nodes") or []]
               for n in (model or {}).get("nets") or []}
    companions, rows = [], []
    for p in pins:
        c = pin_name[p["pin"]]
        net = p["net"]
        pf = by_pin.get(c, [])
        if not net or p["n_nodes"] <= 1:
            state = UNCONNECTED
        elif potentials.is_ground(net, table):
            state = GROUND
        elif any(f["checkers"] for f in pf):
            state = CHECKED
        elif pf:
            state = DESCRIBED
        elif checked_at.get(c):
            state = CHECKED_NO_FACT
        else:
            state = NO_FACT
        parts = []
        if net and state not in (UNCONNECTED, GROUND) and not potentials.is_rail(net, table):
            parts = sorted({r for r in members.get(net, ()) if r not in gates
                            and kinds.get(r) in PASSIVE_TWO_POLES})
            for r in parts:
                if r not in covered_refs and r not in {x["ref"] for x in companions}:
                    companions.append({"ref": r, "pin": p["name"], "net": net})
        checkers = sorted({k for f in pf for k in f["checkers"]} | checked_at.get(c, set()))
        # Fundstelle des Pins: die Quellen seines Eintrags in der Pin-Übersicht (`pins:`),
        # ohne eigene die des Bondings (oben eingesetzt)
        sources = [x for f in pf if f["pin"] == c for x in f["sources"]]
        rows.append({**p, "canon": c, "state": state, "facts": [f["label"] for f in pf],
                     "checkers": checkers, "parts": parts, "sources": sources})

    counted = [r for r in rows if r["state"] in COUNTED]
    counts = {"total": len(counted),
              "with_fact": sum(r["state"] in (CHECKED, DESCRIBED) for r in counted),
              "checked": sum(r["state"] in (CHECKED, CHECKED_NO_FACT) for r in counted),
              "ground": sum(r["state"] == GROUND for r in rows),
              "unconnected": sum(r["state"] == UNCONNECTED for r in rows)}
    unread = list(dict.fromkeys(f["section"] for f in fl if not f["checkers"]))
    return {"facts": fl, "pins": rows, "counts": counts, "companions": companions,
            "unread_sections": unread}
