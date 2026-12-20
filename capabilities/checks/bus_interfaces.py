"""
bus_interfaces.py - Datenbusse (I²C, SPI, Quad-SPI, später UART …) im Schaltplan erkennen.

Eine reine Sicht, kein Checker: Sie sagt, WELCHE Netze einen Bus bilden und wer daran
hängt. Geprüft wird an anderer Stelle:
  - interface_check.check_buses        Beschaltung (Pull-ups, Fenster, Gegenstelle, CS)
  - mcu_pin_multiplexing_check         MCU-Seite: kann der Port diese Leitung führen?
  - connector_net_check.check_bus_names Netzname nennt die Leitung (SCL/SDA)

Erkannt wird AUSSCHLIESSLICH über die Factsheets der Teilnehmer (Abschnitt
`bus_interfaces:`, je Bus-Anschluss eines Bausteins ein Eintrag). Ein Sensor, Speicher
oder Supervisor weiß aus seinem Datenblatt, dass SCL/SDA I²C sind. Nicht ausgewertet
werden Netznamen (kein Rateschluss), die Mux-Tabelle der MCU (ein Pin, der I²C KANN,
führt deshalb noch keinen I²C) und die MCU-Konfiguration (.ioc fehlt oft). Die MCU
erscheint als weiterer Teilnehmer, weil sie auf denselben Netzen liegt.

    bus_interfaces:
      - protocol: "spi"                  # Schlüssel in PROTOCOLS
        role: "target"                   # target | controller
        unless_mode: {IO_MODE: [QUAD, QPI]}   # optional, wie when_mode (mode_matches)
        pins: {SCK: "SCK", MOSI: "IO0", MISO: "IO1", CS: "CS"}
                                         # Leitung -> Pin-FUNKTION (function_aliases gelten)
        pullup:                          # optional: Pull-up der `pullup_lines` (SI, Ohm)
          value_si_min: 3300.0           # Zahlen ausschreiben: PyYAML liest 1.0e3 als Text
          value_si_max: 200000.0
          to_pin: "VCC"                  # optional: Schiene = Netz dieses eigenen Pins
          criticality: "FIX"             # fehlt/außerhalb -> SEV
          justification: "…"

Protokollwissen (welche Leitungen, Open Drain, CS je Target, Namenskonvention) ist
allgemeines Engineering-Wissen und steht zentral in PROTOCOLS — die Factsheets sagen
nur, was der einzelne Baustein verlangt.
"""
from checklib import make_normalizer, mode_matches, unit_of, unit_parts, PASSIVE_TWO_POLES
from findings import sort_refs

# Allgemeines Engineering-Wissen je Protokoll.
#   lines           Leitungen in Anzeigereihenfolge
#   select          Leitungen, die JEDES Target für sich hat (CS) — die übrigen teilen alle
#   pullup_lines    Leitungen, an die ein Pull-up gehört
#   pullup_required True = ohne Pull-up funktioniert der Bus nicht (Open Drain) -> FEHLER;
#                   False = Empfehlung (CS bleibt während des MCU-Resets inaktiv) -> HINWEIS,
#                   sofern das Factsheet keine eigene Kritikalität nennt
#   name_tokens     Leitung -> Wörter, von denen der Netzname eines enthalten soll
PROTOCOLS = {
    "i2c": {"label": "I²C", "lines": ("SCL", "SDA"), "select": (),
            "pullup_lines": ("SCL", "SDA"), "pullup_required": True,
            "name_tokens": {"SCL": ("SCL",), "SDA": ("SDA",)}},
    "spi": {"label": "SPI", "lines": ("SCK", "MOSI", "MISO", "CS"), "select": ("CS",),
            "pullup_lines": ("CS",), "pullup_required": False, "name_tokens": {}},
    "qspi": {"label": "Quad-SPI", "lines": ("CLK", "CS", "IO0", "IO1", "IO2", "IO3"),
             "select": ("CS",), "pullup_lines": ("CS",), "pullup_required": False,
             "name_tokens": {}},
}

PASSIVE_KINDS = PASSIVE_TWO_POLES                  # R/C/L hängen am Bus, ohne Teilnehmer zu sein


def _member_nets(model, ic, norm):
    """{Pin-FUNKTION (kanonisch): Netz} einer Instanz im globalen Netzmodell."""
    units = unit_parts(model.get("components", []), ic)    # Gatter einer Einheit (U6A)
    out = {}
    for net in model.get("nets", []):
        for nd in net.get("nodes", []):
            if nd.get("refdes") in units:
                out.setdefault(norm((nd.get("pin_name") or "").replace("\\", "")), net["name"])
    return out


def _owner(bus, instances):
    """Instanz, unter der der Bus im Nachweis steht: der erklärte Controller, sonst
    der erste weitere Teilnehmer, der eine Instanz ist (die MCU), sonst der erste
    erklärte Teilnehmer."""
    ctrl = [m["refdes"] for m in bus["members"] if m["role"] == "controller"]
    if ctrl:
        return ctrl[0]
    other = [r for r in bus["others"] if r in (instances or ())]
    return other[0] if other else bus["members"][0]["refdes"]


def undecided(factsheets, modes=None):
    """Instanzen, deren Bus erst ein noch nicht gewählter Modus festlegt: alle
    `bus_interfaces`-Einträge hängen an `when_mode` eines nicht erklärten Modus.
    Rückgabe [(RefDes, [Modus], [Protokoll-Label])] — dann wird kein Bus angenommen."""
    out = []
    for ic in sort_refs(factsheets or {}):
        specs = [s for s in (factsheets[ic] or {}).get("bus_interfaces") or []
                 if str(s.get("protocol") or "").lower() in PROTOCOLS]
        if not specs:
            continue
        intent = (modes or {}).get(ic) or {}
        open_modes = sorted({k for s in specs for k in (s.get("when_mode") or {})
                             if not intent.get(k)})
        if open_modes and not any(mode_matches(s.get("when_mode"), intent, s.get("unless_mode"))
                                  for s in specs):
            labels = list(dict.fromkeys(PROTOCOLS[str(s["protocol"]).lower()]["label"]
                                        for s in specs))
            out.append((ic, open_modes, labels))
    return out


def detect(model, factsheets, instances=(), modes=None):
    """Busse aus den Factsheets der Instanzen. `factsheets`: {RefDes: Factsheet-Dict},
    `instances`: RefDes der Instanzen aus project.cix (für den Besitzer des Busses),
    `modes`: {RefDes: {Modus: Wahl}} für `when_mode`/`unless_mode` der Einträge.

    Rückgabe: Liste von Bussen
        {"id", "protocol", "label",
         "lines": {Leitung: Netz|None},             # gemeinsame Leitungen (ohne CS)
         "members": [{"refdes", "role", "spec",
                      "lines": {Leitung: Netz|None},  # alle Leitungen dieses Teilnehmers
                      "pins": {Funktion: Netz}}],     # alle Pins (für `to_pin`)
         "unconnected": [(RefDes, Leitung, Pin)],   # erklärter Pin ohne Netz
         "others": [RefDes],                        # weitere ICs/Stecker auf den Leitungen
         "owner": RefDes}                           # Instanz im Nachweis (_owner)
    Teilnehmer auf denselben gemeinsamen Netzen bilden EINEN Bus (zwei Targets am
    selben I²C, zwei SPI-Targets mit je eigenem CS)."""
    comps = {c["refdes"]: c for c in model.get("components", [])}
    refs_on = {n["name"]: [nd.get("refdes") for nd in n.get("nodes", []) if nd.get("refdes")]
               for n in model.get("nets", [])}
    buses = []
    for ic in sort_refs(factsheets or {}):
        if (comps.get(ic) or {}).get("dnp"):
            continue
        fs = factsheets[ic] or {}
        intent = (modes or {}).get(ic) or {}
        pins_of = None
        for spec in fs.get("bus_interfaces") or []:
            key = str(spec.get("protocol") or "").lower()
            proto = PROTOCOLS.get(key)
            if proto is None or not mode_matches(spec.get("when_mode"), intent,
                                                 spec.get("unless_mode")):
                continue
            if pins_of is None:
                pins_of = _member_nets(model, ic, make_normalizer(fs))
            pins = {str(k).upper(): str(v).upper() for k, v in (spec.get("pins") or {}).items()}
            lines = {ln: pins_of.get(pins[ln]) for ln in proto["lines"] if ln in pins}
            if not any(lines.values()):                   # Bus des Bausteins nicht benutzt
                continue
            shared = {n for ln, n in lines.items() if n and ln not in proto["select"]}
            bus = next((b for b in buses if b["protocol"] == key
                        and shared & {n for n in b["lines"].values() if n}), None)
            if bus is None:
                bus = {"protocol": key, "label": proto["label"], "lines": {},
                       "members": [], "unconnected": [], "others": []}
                buses.append(bus)
            for ln, n in lines.items():
                if n and ln not in proto["select"] and not bus["lines"].get(ln):
                    bus["lines"][ln] = n
            bus["members"].append({"refdes": ic, "role": spec.get("role") or "",
                                   "spec": spec, "lines": lines, "pins": pins_of})
            bus["unconnected"] += [(ic, ln, pins[ln]) for ln, n in lines.items() if n is None]
    for bus in buses:
        proto = PROTOCOLS[bus["protocol"]]
        bus["lines"] = {ln: bus["lines"].get(ln) for ln in proto["lines"]
                        if ln not in proto["select"]}
        bus["id"] = f'{bus["protocol"].upper()}:' + "/".join(
            n for n in bus["lines"].values() if n)
        members = {m["refdes"] for m in bus["members"]}
        others = set()
        for n in all_nets(bus):
            for rd in refs_on.get(n, []):
                c = comps.get(rd) or {}
                if (c.get("kind") not in PASSIVE_KINDS and not c.get("dnp") and rd not in members
                        and (not c or unit_of(c) not in members)):
                    others.add(rd)
        bus["others"] = sort_refs(others)
        bus["owner"] = _owner(bus, instances)
    return buses


def all_nets(bus):
    """Alle Netze eines Busses: gemeinsame Leitungen + CS je Teilnehmer."""
    out = [n for n in bus["lines"].values() if n]
    for m in bus["members"]:
        out += [n for n in m["lines"].values() if n and n not in out]
    return out


def line_nets(buses):
    """{Netz: (Bus, Leitung)} — für Checker, die je Netz fragen (inkl. CS je Target)."""
    out = {}
    for b in buses or []:
        for m in b["members"]:
            for ln, n in m["lines"].items():
                if n:
                    out.setdefault(n, (b, ln))
    return out
