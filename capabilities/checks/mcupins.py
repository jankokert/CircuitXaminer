"""
mcupins.py - geteilte Primitiven für MCU-bezogene Checker.

Gemeinsame Basis von `mcu_pin_mapping_check` (Konfiguration aus einem Herstellerwerkzeug
gegen den Schaltplan) und `mcu_pin_multiplexing_check` (Datenblatt-Fähigkeiten gegen den
Schaltplan). Hier steht NUR, was beide brauchen: Portnamen normalisieren, Ports
eines IC-Symbols finden, Netze je Port, Kondensator-Sonderfall. Masse beantwortet checklib.is_gnd_net (Potential-Tabelle).

Bewusst ohne Wissen über Hersteller, Peripherie oder Kunden — das liegt in
`pinmux/` (Datenblatt) bzw. `pinmap/` (Werkzeug-Konfiguration).
"""
from findings import sort_refs                     # natürliche RefDes-Ordnung (refsort)
from checklib import AUTO_NET
import re
from collections import defaultdict

_PORT = re.compile(r"^(P[A-Z]\d{1,2})")           # Portpin-Präfix (Basis-Port)
UNNAMED = AUTO_NET                                 # CAD-Auto-Netzname (checklib)


def base_port(pin_name):
    """L1-pin_name -> kanonischer Portname. 'PA13(JTMS/SWDIO)' -> 'PA13';
    'PC14-OSC32_IN' -> 'PC14'; 'PA1' -> 'PA1'. Nicht-Ports unverändert (großgeschrieben)."""
    s = (pin_name or "").upper()
    m = _PORT.match(s)
    return m.group(1) if m else s


def is_port(pin_name):
    return bool(_PORT.match((pin_name or "").upper()))


def ic_units(sheets):
    """{refdes_base: [(Blatt, Bauteil)]} aller ICs. Ein mehrteiliges Bauteil (Altium
    IC9A + IC9B, Pulsonix-Gatter) ist EINE Einheit, auch über Blätter verteilt."""
    out = {}
    for label, l1 in sheets.items():
        for c in l1.get("components", []):
            if c.get("kind") == "IC":
                out.setdefault(c.get("refdes_base") or c["refdes"], []).append((label, c))
    return out


def unit_view(sheets, base, parts=None):
    """Sicht auf EINE IC-Einheit, in der die Primitiven dieses Moduls unverändert
    arbeiten: (l1, Blatt, Lage). Einteilig: das Blatt-L1 selbst, Lage {}. Mehrteilig:
    ein zusammengesetztes L1 mit EINEM Bauteil `base` (Pins aller Teile) und den Netzen
    aller beteiligten Blätter (Knoten der Teile auf `base` umbenannt, gleichnamige Netze
    vereint). Lage {Pin-Nummer: (Teil-RefDes, Blatt)} - dorthin springt ein Befund."""
    parts = parts if parts is not None else ic_units(sheets).get(base, [])
    if not parts:
        return None, None, {}
    label0 = parts[0][0]
    if len(parts) == 1:
        return sheets[label0], label0, {}
    gates = {c["refdes"] for _, c in parts}
    where = {p.get("pin"): (c["refdes"], label) for label, c in parts for p in c.get("pins", [])}
    merged = dict(parts[0][1], refdes=base,
                  pins=[p for _, c in parts for p in c.get("pins", [])])
    comps, seen, nets = [merged], set(gates), {}
    for label in dict.fromkeys(lb for lb, _ in parts):
        l1 = sheets[label]
        for c in l1.get("components", []):
            if c["refdes"] not in seen:
                seen.add(c["refdes"])
                comps.append(c)
        for net in l1.get("nets", []):
            n = nets.setdefault(net["name"], dict(net, nodes=[]))
            n["nodes"] += [dict(nd, refdes=base) if nd.get("refdes") in gates else nd
                           for nd in net.get("nodes", [])]
    return {"components": comps, "nets": list(nets.values())}, label0, where


def component(l1, ic):
    return next((c for c in l1.get("components", []) if c.get("refdes") == ic), None)


def symbol_pins(l1, ic):
    """Alle Pins des IC-Symbols: [(pin_nummer, pin_name)] — auch UNBESCHALTETE.
    (Die Netzliste kennt nur verbundene Pins; für 'was ist frei' braucht es das Symbol.)"""
    c = component(l1, ic) or {}
    return [(p.get("pin"), p.get("pin_name")) for p in c.get("pins", [])]


def symbol_ports(l1, ic):
    """{Basis-Port -> Pin-Nummer} aus dem SYMBOL (inkl. unbeschalteter Ports)."""
    out = {}
    for nr, name in symbol_pins(l1, ic):
        if is_port(name):
            out.setdefault(base_port(name), nr)
    return out


def port_index(l1, ic):
    """{Basis-Port -> set(Netze)} aus der NETZLISTE und {Basis-Port -> eine Pin-Nummer},
    auch für offene Ports aus den Pins des Symbols (Befund „nicht angeschlossen“ zeigt
    so auf den Pin statt nur auf das Bauteil)."""
    port_nets, port_ball = defaultdict(set), {}
    for net in l1.get("nets", []):
        for nd in net.get("nodes", []):
            if nd.get("refdes") != ic or not is_port(nd.get("pin_name")):
                continue
            bp = base_port(nd["pin_name"])
            port_nets[bp].add(net["name"])
            port_ball.setdefault(bp, nd.get("pin"))
    for c in l1.get("components", []):
        if c.get("refdes") != ic:
            continue
        for p in c.get("pins", []):
            if is_port(p.get("pin_name")):
                port_ball.setdefault(base_port(p["pin_name"]), p.get("pin"))
    return port_nets, port_ball


def ic_ports(l1, ic):
    """Menge der im Schaltplan ANGESCHLOSSENEN Basis-Ports einer IC-Instanz."""
    return {base_port(nd["pin_name"])
            for net in l1.get("nets", []) for nd in net.get("nodes", [])
            if nd.get("refdes") == ic and is_port(nd.get("pin_name"))}


def func_nets(l1, ic):
    """{Pin-Name (groß) -> set(Netze)} der IC-Instanz — für Nicht-Port-Pins
    (VDDIN, VDDANA, VSW …), die kein Portmux haben."""
    out = defaultdict(set)
    for net in l1.get("nets", []):
        for nd in net.get("nodes", []):
            if nd.get("refdes") == ic and nd.get("pin_name"):
                out[nd["pin_name"].upper()].add(net["name"])
    return out


def cap_only_nets(l1, ic):
    """set(Netznamen), deren einzige Nicht-IC-Bauteile Kondensatoren (kind 'C') sind.
    So ein Pin trägt KEIN Konfigurations-/Funktionssignal: Betriebsmodi/Straps werden
    über WIDERSTÄNDE realisiert, ein Kondensator ist Entkopplung/Reset-Cap bzw. eine
    stufenlose Zeitkonstante — kein Grund für „nicht konfiguriert"."""
    kinds = {c.get("refdes"): c.get("kind") for c in l1.get("components", [])}
    out = set()
    for net in l1.get("nets", []):
        others = [nd for nd in net.get("nodes", []) if nd.get("refdes") != ic]
        if others and all(kinds.get(nd.get("refdes")) == "C" for nd in others):
            out.add(net["name"])
    return out


def net_partners(l1, ic, net_name, kind=None):
    """Alle Bauteile (RefDes) an einem Netz außer `ic`, optional auf ein L1-`kind`
    gefiltert (kind kommt aus conventions.json des Kunden, nicht aus dem Code)."""
    kinds = {c.get("refdes"): c.get("kind") for c in l1.get("components", [])}
    for net in l1.get("nets", []):
        if net.get("name") != net_name:
            continue
        return sort_refs({nd["refdes"] for nd in net.get("nodes", [])
                       if nd.get("refdes") != ic and (kind is None or kinds.get(nd["refdes"]) == kind)})
    return []
