"""connector_net_check.py - Stecker-Pins brauchen benutzerdefinierte Netznamen.

Ein Stecker ist eine Schnittstelle nach außen bzw. zu einer anderen Baugruppe: Kabelplan,
Prüfadapter und Firmware sprechen über seine Signale. Hängt ein Pin nur an einem vom CAD
automatisch vergebenen Netz (Kunde/Pulsonix 'N00227'), ist die Schnittstelle nicht
dokumentiert. Elektrisch ist alles in Ordnung -> HINWEIS.

Erkennung ohne Namenslisten:
  - Stecker = kind CONN (DIN 40719: X), nicht DNP.
  - Automatischer Netzname = conv.is_auto_net (Muster 'auto_net_regex' der
    Library-Konvention). Fehlt das Muster, gibt es EINEN HINWEIS statt eines Rateschlusses.
  - Grundlage ist das globale Netzmodell: ein über Ports/Off-Page-Labels mit einem
    benannten Netz verbundener Pin trägt dort bereits den echten Namen.

Mehrgattrige Stecker (Pulsonix: je Pin ein Gatter, X1.1, X1.2 …) werden über
`refdes_base` des Importers zu EINEM Stecker zusammengefasst (X1); der Befund nennt die
Gatter, keine Pinnummern — die EDIF führt je Gatter alle tauschbaren Nummern ('1 2 3 4').

Übersprungen werden Pins, die in der Luft hängen: ihr Netz erreicht kein anderes Bauteil
(nur Pins desselben Steckers) und ist keine Versorgung/Masse. Sie brauchen kein Label.
Pins ganz ohne Netz tauchen im Modell ohnehin nicht auf.

Ein Stecker, dessen angeschlossene Pins alle benannt sind, wird bestätigt (level OK) und
zählt damit zur Prüfabdeckung.

Dieselbe Frage für Busse (`check_bus_names`): eine erkannte Busleitung (bus_interfaces.py)
soll ihre Leitung im Netznamen nennen — I²C-Netze enthalten SCL bzw. SDA.
"""
from findings import OK, make_finding, sort_refs
from refsort import refdes_key
import potentials

CHECKER = "connector_net_check"
CONN_KINDS = {"CONN"}


def check(model, conv):
    """model: globales Netzmodell (components, nets, potentials). conv: Library-Konvention."""
    comps = {c["refdes"]: c for c in model.get("components", [])
             if c.get("kind") in CONN_KINDS and not c.get("dnp")}
    if not comps:
        return {"findings": []}
    if conv is None or not conv.has_auto_net_rule():
        return {"findings": [make_finding(
            CHECKER, "HINWEIS",
            "Library-Konvention ohne 'auto_net_regex' — automatisch vergebene Netznamen an "
            "Steckern lassen sich nicht erkennen, Prüfung übersprungen.",
            confidence="hoch", tag="NO_AUTONET_RULE")]}

    base_of = {c["refdes"]: c["refdes_base"] for c in model.get("components", [])}
    table = model.get("potentials") or {}       # Potential-Tabelle des Modells (Masse/Versorgung)
    pins = {}                                    # Stecker -> [(gate, pin, netz, angeschlossen?)]
    for net in model.get("nets", []):
        nodes = net.get("nodes") or []
        for node in nodes:
            rd = node.get("refdes")
            if rd not in comps:
                continue
            base = base_of[rd]
            others = any(base_of.get(n.get("refdes"), n.get("refdes")) != base for n in nodes)
            connected = others or potentials.is_rail(net["name"], table)
            pins.setdefault(base, []).append((rd, node.get("pin"), net["name"], connected))

    findings = []
    for base in sort_refs(pins):
        relevant = [p for p in pins[base] if p[3]]           # in der Luft hängende Pins: egal
        if not relevant:
            continue
        auto = [p for p in relevant if conv.is_auto_net(p[2])]
        gates = sort_refs({p[0] for p in relevant})
        if not auto:
            findings.append(make_finding(
                CHECKER, OK,
                (f"{base}: der angeschlossene Pin trägt einen benutzerdefinierten Netznamen "
                 f"({relevant[0][2]})." if len(relevant) == 1 else
                 f"{base}: alle {len(relevant)} angeschlossenen Pins tragen benutzerdefinierte "
                 f"Netznamen."),
                confidence="hoch", main_ref=gates[0], refs=gates,
                nets=sorted({p[2] for p in relevant}), tag="NAMED"))
            continue
        auto.sort(key=lambda p: refdes_key(p[0]))
        detail = ", ".join(f"{g} → {n}" for g, _, n, _ in auto)
        first = auto[0]
        findings.append(make_finding(
            CHECKER, "HINWEIS",
            f"{base}: {len(auto)} von {len(relevant)} angeschlossenen Pins nur mit automatisch "
            f"vergebenem Netznamen ({detail}) — Schnittstelle nicht dokumentiert. "
            f"Netze im CAD benennen.",
            confidence="hoch", main_ref=first[0], main_net=first[2],
            main_pin={"refdes": first[0], "pin": first[1]},
            refs=sort_refs({p[0] for p in auto}), nets=sorted({p[2] for p in auto}),
            tag="AUTO_NET_ON_CONNECTOR"))
    return {"findings": findings}


def check_bus_names(buses):
    """Busleitungen sollen ihre Leitung im Netznamen nennen (I²C: SCL/SDA). Allgemeine
    Engineering-Konvention (bus_interfaces.PROTOCOLS `name_tokens`), keine Kundenregel:
    wer den Schaltplan, das Layout oder die Firmware liest, erkennt den Bus am Namen.
    Fehlt das Wort -> HINWEIS; tragen alle Leitungen es -> Bestätigung."""
    import bus_interfaces
    findings = []
    for bus in buses or []:
        tokens = bus_interfaces.PROTOCOLS[bus["protocol"]]["name_tokens"]
        if not tokens:                                   # keine Konvention für dieses Protokoll
            continue
        lines = {ln: n for ln, n in bus["lines"].items() if n and ln in tokens}
        bad = [(ln, n) for ln, n in lines.items()
               if not any(t in n.upper() for t in tokens[ln])]
        members = sort_refs(m["refdes"] for m in bus["members"])
        if not bad:
            findings.append(make_finding(
                CHECKER, OK,
                f"{bus['label']}-Bus: die Netznamen nennen ihre Leitung "
                f"({', '.join(f'{ln}={n}' for ln, n in lines.items())}).",
                confidence="hoch", main_ref=members[0], nets=sorted(lines.values()),
                tag=f"{bus['id']}.NAME", instance=bus["owner"]))
            continue
        for ln, n in bad:
            findings.append(make_finding(
                CHECKER, "HINWEIS",
                f"{bus['label']}-Bus: das Netz '{n}' führt {ln}, der Name enthält aber nicht "
                f"'{'/'.join(tokens.get(ln, (ln,)))}' — Bus im Schaltplan schwer erkennbar. "
                f"Netz im CAD umbenennen.",
                confidence="hoch", main_ref=members[0], main_net=n, refs=members, nets=[n],
                tag=f"{bus['id']}.{ln}.NAME", instance=bus["owner"]))
    return {"findings": findings}
