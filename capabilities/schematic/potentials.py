"""
potentials.py - Masse- und Versorgungspotentiale des Projekts: EINE zentrale Tabelle.

WAS: Welche Netze sind Masse, welche Versorgung — und woher weiß man das? Früher hat
jeder Checker das selbst am Netznamen entschieden (rund 20 Varianten). Jetzt wird die
Tabelle EINMAL beim Aufbau des globalen Netzmodells erzeugt (`netmodel.build` ->
`model["potentials"]`), nach dem L2-Graphen um die galvanischen Domänen ergänzt
(`attach_domains`) und von Runner und App aktiviert (`activate`). Alle fragen dann nur
noch `is_ground` / `is_supply` / `is_rail`.

BELEGE (Evidenz je Netz, stärkster zuerst):
  symbol   ein GND- bzw. Versorgungs-SYMBOL hängt am Netz — so erkennt es auch der
           Mensch. Maßgeblich.
  name     nur der Netzname deutet darauf hin ('GND' im Namen, 'VDD', '3V3' …).
           Allgemeines Engineering-Wissen (zentral hier, kein Kundenwissen). Bei Masse
           ohne Symbol meldet `potential_check` eine WARNUNG — gerechnet wird trotzdem
           mit Masse, damit die Ex-Analyse nicht kippt (graceful degradation).

ROLLEN: `ground` (0 V der Domäne) | `supply`. Alle anderen Netze stehen nicht in der
Tabelle (Signal).

DOMÄNEN (nach L2): je galvanischer Domäne die Masse-Netze und Versorgungen. Hat eine
Domäne KEINE Masse, gilt das naheliegendste Bezugspotential: bei einem
differentiellen Paar (_P/_N) das _N-Netz, sonst das Netz am Steckverbinder mit den
meisten Anschlüssen. Nichts davon wird in project.cix festgelegt.

Abgrenzung: Die SPANNUNG eines Netzes steht in den Ebenen FUNC (`netlevels`,
`net_attrs_functional`) und EX (Ex-Analyse, `net_attrs_ex`). Diese Tabelle sagt nur,
WELCHE Netze Potentiale sind; `info(net)` führt beides für die Anzeige zusammen.
"""
import re
from collections import defaultdict

from netname_volt import parse_voltage              # Spannung im Netznamen (3V3, 3.3V, _1V2)

# ------------------------------------------------------------------ Namenswissen
# Allgemeine Engineering-Notation — bewusst HIER zentral und nicht je Kunde.
_GND_NAME = re.compile(r"GND|^VSS", re.I)                 # GND, AGND, PGND, GND_MEAS, VSS…
_SUPPLY_TOKEN = re.compile(r"VDD|VCC|VEE", re.I)          # VDD, AVDD, VDD_MEAS, VCCIO …
_RAIL_VOLT = re.compile(r"^[+-]?\d+V\d*$", re.I)          # ganzer Name ist eine Spannung: 3V3, 8V0, 12V


def name_suggests_ground(name):
    """Deutet der Netzname auf Masse? ('GND' irgendwo, oder beginnt mit 'VSS')."""
    return bool(name) and bool(_GND_NAME.search(str(name)))


def name_suggests_supply(name):
    """Deutet der Netzname auf eine Versorgung? (VDD/VCC/VEE im Namen oder der ganze
    Name ist ein Spannungscode wie 3V3/8V0). Masse-Namen zählen nicht."""
    if not name or name_suggests_ground(name):
        return False
    n = str(name)
    return bool(_SUPPLY_TOKEN.search(n) or _RAIL_VOLT.match(n))


# Typische Präfixe von Versorgungsnamen (Eingang/Bus/Batterie/Ausgang). Nur für die
# WEITE Frage `may_be_supply` — als Rolle in der Tabelle zu unscharf.
_SUPPLY_PREFIX = re.compile(
    r"^[+\-PN]?(VIN|VCC|VDD|VDDA|VDDIO|DVDD|AVDD|VBAT|VBUS|VSYS|VOUT|VS|V\+|V-)\b", re.I)


def pin_suggests_supply(name):
    """Deutet ein PIN-Name auf einen Versorgungsanschluss? (VDD/VCC/… oder typisches
    Präfix wie VBUS/VIN/VBAT). Für Bauteil-Pins ohne Netz-Tabelle, z.B. den VBUS-Pin
    eines ESD-Arrays; Masse-Namen zählen nicht."""
    if not name or name_suggests_ground(name):
        return False
    return name_suggests_supply(name) or bool(_SUPPLY_PREFIX.match(str(name)))


def may_be_supply(name, table=None):
    """WEITE Frage: KÖNNTE das eine Versorgung sein? Tabelle (Symbol/Name), eine
    Spannung irgendwo im Namen ('U5_FB_0V8', 'Supply3.3V') oder ein typisches Präfix
    (VIN, VBUS, VSYS …). Für Heuristiken, die lieber eine Schiene zu viel annehmen —
    z.B. die Oberseite eines Spannungsteilers. Keine Rolle, keine Anzeige."""
    if not name:
        return False
    return (is_rail(name, table) or parse_voltage(name).value is not None
            or bool(_SUPPLY_PREFIX.match(str(name))))


# Zwei Leitungen eines Paars: Namen gleich bis auf die Polarität am Ende (LINE_P/LINE_N,
# CAN_H/CAN_L, D+/D-). Allgemeine Notation, Kennung als letztes Zeichen.
_PAIR_POLES = ({"P", "N"}, {"H", "L"}, {"+", "-"})


def diff_pair(a, b):
    """Sind die Netze a und b die beiden Leitungen eines Paars (Name gleich bis auf die
    Polarität am Ende)?"""
    if not a or not b:
        return False
    a, b = str(a).upper(), str(b).upper()
    return (len(a) == len(b) and len(a) > 1 and a[:-1] == b[:-1]
            and {a[-1], b[-1]} in _PAIR_POLES)


def name_is_rail(name):
    """Masse ODER Versorgung allein nach dem Namen. Für Stellen, an denen die Tabelle
    noch nicht existiert (Import je Blatt, NetTie-Zusammenlegung)."""
    return name_suggests_ground(name) or name_suggests_supply(name)


# ------------------------------------------------------------------ Tabelle bauen
def build(nets, sheets):
    """Potential-Tabelle aus dem globalen Netzmodell + den Blatt-L1.

    nets   = model["nets"] (je Netz name/sheets/nodes)
    sheets = {Blatt: L1} — liefert die Symbole (`signal_refs` mit kind gnd/power).
    Rückgabe: {"nets": {netz: {role, symbol, evidence, symbol_sheets}}, "domains": []}
    """
    sym = {"gnd": defaultdict(set), "power": defaultdict(set)}  # NAME (groß) -> {Blatt}
    for pn, l1 in (sheets or {}).items():
        for s in l1.get("signal_refs") or []:
            k, nm = s.get("kind"), s.get("name")
            if k in sym and nm:
                sym[k][nm.upper()].add(pn)

    table = {}
    for n in nets or []:
        nm = n.get("name")
        if not nm:
            continue
        up = nm.upper()
        ev = []
        if up in sym["gnd"]:
            ev.append({"kind": "symbol", "role": "ground"})
        if up in sym["power"]:
            ev.append({"kind": "symbol", "role": "supply"})
        if name_suggests_ground(nm):
            ev.append({"kind": "name", "role": "ground"})
        elif name_suggests_supply(nm):
            ev.append({"kind": "name", "role": "supply"})
        if not ev:
            continue
        # Symbol schlägt Name; unter den Symbolen schlägt Masse die Versorgung.
        sym_roles = [e["role"] for e in ev if e["kind"] == "symbol"]
        role = ("ground" if "ground" in sym_roles else sym_roles[0]) if sym_roles \
            else ev[0]["role"]
        table[nm] = {"role": role, "symbol": bool(sym_roles), "evidence": ev,
                     "symbol_sheets": sorted(sym["gnd" if role == "ground" else "power"]
                                             .get(up, ()))}
    return {"nets": table, "domains": []}


# ------------------------------------------------------------------ aktive Tabelle
_active = None
_active_upper = {}


def activate(table):
    """Tabelle des laufenden Projekts für die modulweiten Abfragen setzen (Runner je
    Lauf, App beim Laden des Modells). None = keine Tabelle (Namenswissen greift)."""
    global _active, _active_upper
    _active = table if table and table.get("nets") is not None else None
    _active_upper = ({k.upper(): v for k, v in _active["nets"].items()} if _active else {})
    return table


def _entry(net, table=None):
    """Tabelleneintrag eines Netzes (Groß/Klein egal) oder None. Ohne `table` gilt die
    aktive Tabelle."""
    if not net:
        return None
    if table is not None:
        nets = table.get("nets") or {}
        e = nets.get(net)
        if e is None:
            up = str(net).upper()
            e = next((v for k, v in nets.items() if k.upper() == up), None)
        return e
    if _active is None:
        return None
    return _active["nets"].get(net) or _active_upper.get(str(net).upper())


def role(net, table=None):
    """'ground' | 'supply' | None. Steht das Netz nicht in der Tabelle (Signal, oder es
    gibt keine Tabelle), entscheidet das Namenswissen — für Netze des Modells ergibt das
    dasselbe, weil die Tabelle alle Namens-Treffer bereits enthält."""
    e = _entry(net, table)
    if e:
        return e["role"]
    if name_suggests_ground(net):
        return "ground"
    if name_suggests_supply(net):
        return "supply"
    return None


def is_ground(net, table=None):
    """Masse-Netz? Die EINE Masse-Erkennung für Checker, L2, ExBD und App."""
    return role(net, table) == "ground"


def is_supply(net, table=None):
    """Versorgungsnetz (Symbol oder Name)?"""
    return role(net, table) == "supply"


def is_rail(net, table=None):
    """Masse oder Versorgung — Netze, an denen 'alles hängt' (keine Signalaussage)."""
    return role(net, table) is not None


def has_symbol(net, table=None):
    e = _entry(net, table)
    return bool(e and e.get("symbol"))


# ------------------------------------------------------------------ Domänen (nach L2)
def _conn_refs(model):
    return {c["refdes"] for c in model.get("components") or []
            if (c.get("kind") or "").upper() == "CONN"}


def derive_reference(nets, model):
    """Bezugspotential einer Domäne OHNE Masse: (netz, herkunft) oder (None, None).
    1. differentielles Paar _P/_N -> das _N-Netz (am Stecker bevorzugt),
    2. sonst das Netz am Steckverbinder mit den meisten Anschlüssen."""
    nets = set(nets)
    by_name = {n["name"]: n for n in model.get("nets") or [] if n.get("name") in nets}
    conns = _conn_refs(model)
    at_conn = {nm for nm, n in by_name.items()
               if any(nd["refdes"] in conns for nd in n.get("nodes") or [])}
    pairs = [nm for nm in nets if nm.upper().endswith("_N")
             and any(diff_pair(nm, other) for other in nets)]
    if pairs:
        pick = sorted(pairs, key=lambda nm: (nm not in at_conn, nm))[0]
        return pick, "diff_paar"
    if at_conn:
        pick = sorted(at_conn, key=lambda nm: (-len(by_name[nm].get("nodes") or []), nm))[0]
        return pick, "stecker"
    return None, None


def attach_domains(table, galvanic, model):
    """Galvanische Domänen (build_l2) an die Tabelle hängen: je Netz `domain`, dazu
    table["domains"] = [{domain, label, grounds, grounds_without_symbol, supplies, reference,
    reference_origin}]; `domain` ist die Identität aus L2 (großgeschrieben), `label` und
    `reference` stehen in der Schreibweise des Schaltplans. Muss nach build_l2 laufen;
    ändert nur die Tabelle."""
    if not table:
        return table
    nd = {str(k).upper(): v for k, v in ((galvanic or {}).get("net_domain") or {}).items()}
    # ALLE Netze -> Domäne (auch Signale wie LINE_N: Bezugspotential, galvanisch in GND)
    table["net_domain"] = nd
    for nm, e in table["nets"].items():
        e["domain"] = nd.get(nm.upper())
    per = defaultdict(lambda: {"grounds": [], "grounds_without_symbol": [], "supplies": []})
    for nm, e in sorted(table["nets"].items()):
        d = per[e.get("domain")]
        if e["role"] == "ground":
            (d["grounds"] if e["symbol"] else d["grounds_without_symbol"]).append(nm)
        else:
            d["supplies"].append(nm)
    # Domänen heißen in L2 nach dem großgeschriebenen Netznamen (Identität, case-insensitiv);
    # für Meldungen zählt die Schreibweise aus dem Schaltplan (Net-(CON1-Pad1)).
    spelled = {}
    for n in sorted((model or {}).get("nets") or [], key=lambda n: str(n.get("name"))):
        if n.get("name"):
            spelled.setdefault(str(n["name"]).upper(), n["name"])
    out = []
    for dom in (galvanic or {}).get("domains") or []:
        name = dom.get("gnd")
        d = per.get(name) or {"grounds": [], "grounds_without_symbol": [], "supplies": []}
        ref = dom.get("reference") or name
        origin = dom.get("reference_origin") or ("masse" if name else None)
        out.append({"domain": name, "label": spelled.get(str(name).upper(), name),
                    "grounds": d["grounds"],
                    "grounds_without_symbol": d["grounds_without_symbol"],
                    "supplies": d["supplies"],
                    "reference": spelled.get(str(ref).upper(), ref) if ref else ref,
                    "reference_origin": origin, "nets": dom.get("nets")})
    table["domains"] = out
    return table


def attach_levels(table, levels, exclude=()):
    """Versorgungen, die erst die FUNC-Ebene kennt (Spannung aus Name/Erklärung/Factsheet
    oder weitergereicht hinter Schalter/Ferrit), als ANZEIGE-Fakt ablegen:
    table["func_supplies"] = {netz: origin}. Bewusst NICHT in die Rolle: die Rollen
    stehen schon vor den Ex-Analysen fest und müssen in jedem Lauf gleich sein.
    `exclude` = Teiler-Mittelknoten (FB-Abgriffe tragen eine Spannung, sind aber keine
    Versorgung)."""
    if not table:
        return table
    ex = {str(x).upper() for x in exclude or ()}
    table["func_supplies"] = {
        nm: (a or {}).get("origin") for nm, a in sorted((levels or {}).items())
        if (a or {}).get("v_nom") and nm.upper() not in ex and _entry(nm, table) is None}
    return table


def info(net, model):
    """Alles Wissenswerte zu einem Netz für die Anzeige: Rolle, Belege, Domäne,
    Sollspannung (FUNC) und Ulim (EX)."""
    t = (model or {}).get("potentials")
    e = _entry(net, t) if t else None
    fs = ((t or {}).get("func_supplies") or {})
    if e is None and net in fs:                     # Versorgung laut FUNC-Ebene (nur Anzeige)
        e = {"role": "supply", "symbol": False,
             "evidence": [{"kind": "func", "role": "supply", "origin": fs[net]}]}
    dom = (e or {}).get("domain") or ((t or {}).get("net_domain") or {}).get(str(net).upper())
    return {"role": (e or {}).get("role"), "symbol": bool(e and e.get("symbol")),
            "evidence": (e or {}).get("evidence") or [], "domain": dom,
            "func": ((model or {}).get("net_attrs_functional") or {}).get(net) or {},
            "ex": ((model or {}).get("net_attrs_ex") or {}).get(net) or {}}
