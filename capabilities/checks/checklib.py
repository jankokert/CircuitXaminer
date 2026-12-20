"""
checklib.py - Gemeinsame, deterministische Prüf-Primitiven für ALLE Checker.

Bündelt die wiederverwendbaren Grundbausteine, damit alle Checker dieselbe
Mechanik teilen. KEIN LLM: rein mechanisch gegen die L1-Netzliste + das Factsheet (YAML).

Zwei Nutzungsebenen:
  1. Freie Funktionen (val_match, build_index, resolve_rail, Netz-Index,
     Leitfähigkeit, …) — von allen Checkern benutzt.
  2. Klasse `Circuit` — dünner Wrapper um EIN L1 + EINE IC-Instanz, der die
     „Grundfragen" als Methoden anbietet, die der User benannt hat:
       - ist ein Bauteil (kind) an einem Netz?            -> comps_on
       - liegt ein 2-Terminal-Bauteil zwischen zwei Netzen? -> passive_between
       - Ersatzwert einer Serienkette zwischen A..B?        -> series_between
       - Serienkette ab A mit offenem Ende (Koppel-C)?      -> series_chains_from
       - stimmt der Wert (10k ±x%)?                          -> value_ok / val_match
     interface_check baut darauf auf; pin_circuit_check nutzt die freien Funktionen.

Kritikalität -> Report-Schwere (gemeinsam):  FIX->FEHLER, RANGE->WARNUNG, FLEXIBEL->HINWEIS.
"""
import os
import re
from fnmatch import fnmatchcase
from collections import defaultdict, deque

import check_paths                      # noqa: F401  capabilities/schematic auf den Suchpfad
import potentials
import yamlio

SEV = {"FIX": "FEHLER", "RANGE": "WARNUNG", "FLEXIBEL": "HINWEIS"}


# ===========================================================================
# Modus-Gatter (when_mode / unless_mode) — EINE Auswertung für alle Checker
# ===========================================================================
def _mode_vals(v):
    return {str(x).upper() for x in (v if isinstance(v, (list, tuple, set)) else [v])}


def mode_matches(when, intent, unless=None):
    """Gilt eine Regel im gewählten Modus?

    `when`   = {mode: wert | [werte]} — ALLE genannten Modi müssen einen der Werte haben.
               Ein nicht erklärter Modus erfüllt `when` nie (lieber schweigen als raten).
    `unless` = {mode: wert | [werte]} — die Regel entfällt, sobald EIN Modus einen dieser
               Werte hat. Ein nicht erklärter Modus schließt nichts aus: so bleibt eine
               Regel „außer bei NONE" aktiv, bis jemand NONE erklärt (sicherer Default)."""
    intent = intent or {}
    for k, v in (when or {}).items():
        if str(intent.get(k, "")).upper() not in _mode_vals(v):
            return False
    for k, v in (unless or {}).items():
        if k in intent and str(intent.get(k, "")).upper() in _mode_vals(v):
            return False
    return True


# ===========================================================================
# Factsheet laden mit Vererbung (extends: Basis + per-Teil-Override)
# ===========================================================================
def _merge_keyed(base_list, over_list, key):
    """Listen nach Schlüssel (id/mode_id/function) mergen: gleicher Schlüssel
    -> Felder überschreiben; neuer Schlüssel -> anhängen; disabled:true -> raus."""
    out = [dict(x) for x in (base_list or [])]
    idx = {x.get(key): i for i, x in enumerate(out)}
    for o in (over_list or []):
        k = o.get(key)
        if k in idx:
            if o.get("disabled"):
                out[idx[k]] = None
            else:
                out[idx[k]].update(o)
        else:
            out.append(dict(o))
    return [x for x in out if x is not None]


def _merge_factsheet(base, over):
    m = dict(base)
    for k, v in over.items():
        if k == "extends":
            continue
        if k == "power_topology":
            pt = dict(base.get("power_topology", {}))
            for pk, pv in v.items():
                if pk in ("required_parts", "connectivity_rules"):
                    pt[pk] = _merge_keyed(pt.get(pk), pv, "id")
                else:
                    pt[pk] = pv
            m["power_topology"] = pt
        elif k == "interfaces":
            m["interfaces"] = _merge_keyed(base.get("interfaces"), v, "id")
        elif k == "modes":
            m["modes"] = _merge_keyed(base.get("modes"), v, "mode_id")
        elif k in ("mode_forbids", "mode_requires"):
            m[k] = _merge_keyed(base.get(k), v, "id")
        elif k == "function_aliases":
            fa = dict(base.get("function_aliases", {})); fa.update(v); m["function_aliases"] = fa
        elif k in ("experience_notes", "sources"):
            m[k] = (base.get(k) or []) + (v or [])
        else:
            m[k] = v
    return m


def load_factsheet(path):
    """YAML laden; bei 'extends' rekursiv die Basis laden und den Override mergen. Modi
    mit `mode_type` bekommen Werte/Beschreibung aus dem allgemeinen Typ (mode_types)."""
    import copy
    import mode_types
    fs = yamlio.load(path)
    if fs.get("extends"):
        base_path = os.path.join(os.path.dirname(path), fs["extends"])
        fs = _merge_factsheet(load_factsheet(base_path), fs)
    if any(m.get("mode_type") for m in fs.get("modes") or []):
        fs = copy.deepcopy(fs)                         # yamlio-Cache nicht verändern
        mode_types.apply(fs)
    return fs


# ===========================================================================
# Wert-Match (SI). value_si = Nominal; Bereich RELATIV daraus.
# ===========================================================================
def val_range(spec):
    """Akzeptierter Wertebereich (lo, hi) in SI zu einem Soll — oder None, wenn das
    Soll keinen Wert nennt. value_si ist der NOMINAL-/Literaturwert; der Bereich wird
    RELATIV daraus abgeleitet:

    - tol: relative Toleranz um value_si. Skalar (symmetrisch, Faktor) ODER
      {down, up} (asymmetrisch): min = value/down, max = value*up.
    - value_si_min/value_si_max: harte ABSOLUTE Grenzen. Klemmen zusätzlich zu tol.
    - ohne beides: Default-Faktor 1.3 um value_si (E-Reihe + Bauteiltoleranz)."""
    v = spec.get("value_si")
    lo = spec.get("value_si_min")
    hi = spec.get("value_si_max")
    tol = spec.get("tol")
    if tol is not None and v is not None:
        down, up = (float(tol.get("down", 1.0)), float(tol.get("up", 1.0)))             if isinstance(tol, dict) else (float(tol), float(tol))
        tlo, thi = v / down, v * up
        lo = tlo if lo is None else max(lo, tlo)      # absolute Grenze klemmt enger
        hi = thi if hi is None else min(hi, thi)
    if lo is None and hi is None:                     # weder tol noch absolute Grenzen
        if v is None:
            return None
        lo, hi = v / 1.3, v * 1.3
    return (0.0 if lo is None else lo, float("inf") if hi is None else hi)


def val_match(actual, spec):
    """Passt der reale Wert (SI) zum Soll? Bereich siehe val_range."""
    rng = val_range(spec)
    return actual is not None and rng is not None and rng[0] <= actual <= rng[1]


def fmt_si(v):
    """SI-Wert kompakt (M/k bzw. µ/n/p) für Meldungen, drei signifikante Stellen."""
    if v is None:
        return "?"
    for u, f in (("M", 1e6), ("k", 1e3)):
        if abs(v) >= f:
            return f"{v / f:.3g}{u}"
    if 0 < abs(v) < 1:
        for u, f in (("µ", 1e-6), ("n", 1e-9), ("p", 1e-12)):
            if abs(v) >= f:
                return f"{v / f:.3g}{u}"
    return f"{v:.3g}"


def series_value(values, kind):
    """Ersatzwert einer Serienschaltung: Kondensatoren reziprok (1/C = Σ 1/Cᵢ),
    alles andere (R, L) additiv. Ein 0-Wert-C macht die Kette unbestimmt (None)."""
    if kind == "C":
        return None if any(v <= 0 for v in values) else 1.0 / sum(1.0 / v for v in values)
    return float(sum(values))


# ===========================================================================
# Normalisierung Pin-/Aliasname -> kanonische Funktion
# ===========================================================================
def make_normalizer(fs):
    """Alias -> kanonischer Funktionsname. VCAP1/2/3 -> VCAP (Präfix-Regel). Ein Alias
    mit `*` ist ein Muster — „RTN_*“ fasst die durchnummerierten Mehrfach-Pins eines
    Symbols (RTN, RTN_1, RTN_2) unter EINER Funktion zusammen."""
    a2c, globs = {}, []
    for canon, aliases in (fs.get("function_aliases") or {}).items():
        for a in aliases:
            if "*" in a:
                globs.append((a.upper(), canon.upper()))
            else:
                a2c[a.upper()] = canon.upper()

    def norm(pn):
        pn = (pn or "").upper()
        if pn.startswith("VCAP"):
            return "VCAP"
        if pn in a2c:
            return a2c[pn]
        return next((c for g, c in globs if fnmatchcase(pn, g)), pn)
    return norm


# ===========================================================================
# Index über L1 + IC-Instanz
# ===========================================================================
def build_index(l1, ic, norm=lambda x: (x or "").upper(), aliases=None):
    """Index über L1 + IC. `aliases` = {FUNKTION: Pin-Name} für Port-Funktionen, die das
    Symbol nicht beim Namen nennt (SWCLK am Pin „PA30“, aus der Pinmux-Tabelle:
    `pinmux.function_aliases`). Ein Pin, der die Funktion selbst im Namen trägt, geht vor."""
    comp, net_of, net_nodes = plain_index(l1)
    units = unit_parts(l1["components"], ic)
    # IC-Funktion (kanonisch) -> Netze / Balls
    func_nets = defaultdict(set)
    func_balls = defaultdict(set)
    for n in l1["nets"]:
        for nd in n["nodes"]:
            if nd["refdes"] not in units:
                continue
            # Überstrich-Markierung (Altium RST\ = R̅S̅T̅) gehört nicht zur Funktion
            g = norm((nd.get("pin_name") or "").replace("\\", ""))
            if not g:
                continue
            func_nets[g].add(n["name"])
            func_balls[g].add(nd["pin"])
    for fn, pin_name in (aliases or {}).items():
        f, g = norm(fn), norm(pin_name)
        if f and f not in func_nets and g in func_nets:
            func_nets[f] = set(func_nets[g])
            func_balls[f] = set(func_balls[g])
    return comp, net_of, net_nodes, func_nets, func_balls


def comp_pin_nets(refdes, net_of):
    """Alle Netze, an denen ein Bauteil hängt (Pin -> Netz)."""
    return {pin: net for (rd, pin), net in net_of.items() if rd == refdes}


# GND-Aliase der Funktionsseite (Pin-Funktionen laut Factsheet/Datenblatt). Die
# Netzseite beantwortet is_gnd_net über die Potential-Tabelle.
_GND_FUNCS = ("VSS", "VSSSMPS", "VSSA", "EP", "GND", "GNDA", "AGND", "DGND")


def resolve_rail(token, func_nets):
    """Funktions-/Rail-Token -> reale Netznamen im Design.
    GND = VSS/VSSSMPS/VSSA/EP (+ literale GND-Aliase, falls als IC-Funktion da).
    Unbekannte Funktion -> leere Menge (abwesende Pins erzeugen keine Fehlalarme)."""
    if token == "GND":
        out = set()
        for f in _GND_FUNCS:
            out |= func_nets.get(f, set())
        return out
    return set(func_nets.get(token, set()))


# ===========================================================================
# Netz-/designweiter Index (ohne IC-Bindung) + Widerstands-Teiler-Reduktion.
# Wiederverwendbar von Nicht-IC-Checkern (z.B. voltage_divider_check): Spannungsteiler
# erkennen und Serien-/Parallel-Ketten zu einem Ersatzwiderstand reduzieren.
# ===========================================================================
def unit_of(comp):
    """Bauteil-Einheit eines L1-Bauteils: `refdes_base` (Gatter abgestreift, Kanal-Suffix
    bleibt — U6A -> U6, im Kanal U7B -> U7B; s. l1-schematic-schema.md)."""
    return comp.get("refdes_base") or comp["refdes"]


def unit_parts(components, unit):
    """RefDes aller Teile der Einheit `unit` (Gatter U6A, U6B eines ICs U6) samt `unit`
    selbst. Kanäle bleiben getrennt: U7A und U7B sind zwei Einheiten."""
    return {unit} | {c["refdes"] for c in components if unit_of(c) == unit}


def plain_index(l1):
    """Wie build_index, aber ohne IC-Teil: (comp, net_of, net_nodes)."""
    comp = {c["refdes"]: c for c in l1["components"]}
    net_of, net_nodes = {}, {}
    for n in l1["nets"]:
        net_nodes[n["name"]] = [(nd["refdes"], nd["pin"]) for nd in n["nodes"]]
        for nd in n["nodes"]:
            net_of[(nd["refdes"], nd["pin"])] = n["name"]
    return comp, net_of, net_nodes


def series_ends(idx, net, skip=lambda _rd: False, series_kinds=(), max_series=2):
    """Wo endet eine Leitung? Läuft von `net` über höchstens `max_series` Serienbauteile
    (Zweipole der Arten `series_kinds`) und hält an Schienen an. `idx` aus `plain_index`,
    `skip(RefDes)`: Bauteile, die nicht zählen (der Ausgangspunkt).
    -> (Enden [(RefDes, Pin)], Schienen {Netz}, durchlaufene Serienbauteile {RefDes})."""
    comp, net_of, net_nodes = idx
    ends, rails, passed = [], set(), set()

    def is_rail(n):
        return is_gnd_net(n) or is_rail_net(n)

    def look(n, came_from, n_series):
        if is_rail(n):
            rails.add(n)
            return
        for rd, pin in net_nodes.get(n, []):
            if rd == came_from or skip(rd):
                continue
            pins = comp_pin_nets(rd, net_of)
            if (comp.get(rd) or {}).get("kind") not in series_kinds or len(pins) != 2:
                ends.append((rd, pin))
                continue
            far = [x for x in pins.values() if x != n]
            if not far:
                continue
            passed.add(rd)
            if is_rail(far[0]):
                rails.add(far[0])
            elif n_series + 1 < max_series:
                look(far[0], rd, n_series + 1)

    look(net, None, 0)
    return ends, rails, passed


# ===========================================================================
# Netz-Index über ein Modell (L1-Blatt oder globales Netzmodell) — EINE Stelle statt
# einer eigenen Schleife je Checker. Unbenannte Netze und Knoten ohne RefDes zählen nicht.
# ===========================================================================
def _named_nodes(model):
    for n in (model or {}).get("nets") or []:
        nm = n.get("name")
        if not nm:
            continue
        for nd in n.get("nodes") or []:
            if nd.get("refdes"):
                yield nm, nd


def nets_by_ref(model):
    """{refdes: set(netz)} — an welchen Netzen hängt ein Bauteil?"""
    d = defaultdict(set)
    for nm, nd in _named_nodes(model):
        d[nd["refdes"]].add(nm)
    return d


def refs_by_net(model):
    """{netz: set(refdes)} — wer hängt an einem Netz?"""
    d = defaultdict(set)
    for nm, nd in _named_nodes(model):
        d[nm].add(nd["refdes"])
    return d


def pin_index(model):
    """{(refdes, pin): (netz, pin_name)} — Netz und Pin-Name je Bauteil-Pin."""
    return {(nd["refdes"], nd.get("pin")): (nm, nd.get("pin_name"))
            for nm, nd in _named_nodes(model)}


def pins_named(model, refdes, names, numbered=False):
    """[(netz, pin)] der Pins von `refdes`, deren Pin-Name (Groß-/Kleinschreibung egal) in
    `names` liegt. `numbered`: auch die durchnummerierten Mehrfach-Pins, die Pulsonix für
    einen mehrfach vergebenen Namen exportiert (RTN, RTN_1, RTN_2 meinen denselben Anschluss)."""
    want = {str(n).upper() for n in ([names] if isinstance(names, str) else names)}
    out = []
    for nm, nd in _named_nodes(model):
        if nd["refdes"] != refdes:
            continue
        pn = str(nd.get("pin_name") or "").upper()
        if pn in want or (numbered and any(pn.startswith(w + "_") for w in want)):
            out.append((nm, nd.get("pin")))
    return out


class UnionFind:
    """Zusammenhangskomponenten (Netze, die ein Bauteil koppelt) — mit Pfadverkürzung."""

    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


# ===========================================================================
# Leitfähigkeit der Bauteilklassen (`kind`) — EINE Stelle für „was verbindet Netze?“.
# Drei Blickwinkel, bewusst getrennt (dasselbe Bauteil leitet je nach Frage oder nicht):
#   FAULT_CONDUCTORS   Ex-Fehlermodell: kann im Fehlerfall Pin-zu-Pin kurzschließen
#                      (Kante im Domänen-Graph). Stecker/Testpunkte haben keinen internen
#                      Durchgang. Quarz (OSC) und IC zählen: Fehler „Pins kurzgeschlossen“.
#   DC_CONDUCTORS      im Normalbetrieb gleichstromdurchgängig (Serienpfad, Entladepfad):
#                      Widerstand, Drossel, NetTie. Kondensator, Quarz und IC sperren DC.
#   PASSIVE_TWO_POLES  passive Zweipole — ein IC/Halbleiter ist nie ein solcher.
#   level_preserving() funktionale Ebene: erhält das Bauteil das Spannungsniveau?
# Drosseln und Übertrager kommen als kind L (build_l1_edif.refine_kind), nie als OSC.
# ===========================================================================
FAULT_CONDUCTORS = frozenset({"R", "C", "L", "SEMI", "IC", "OSC", "Q", "NETTIE", "FUSE"})
DC_CONDUCTORS = frozenset({"R", "L", "NETTIE"})
PASSIVE_TWO_POLES = frozenset({"R", "C", "L"})


def level_preserving(comp, pin_a, pin_b, conv, n_pins=2, nums=None):
    """Erhält dieses Bauteil das Spannungsniveau zwischen diesen beiden Pins?
    Rückgabe: kurzer Grund (für `origin`) oder None. `nums`: die beiden Pin-Nummern —
    nötig für Wicklungen aus dem Factsheet (`comp["windings"]`: Pin-Paare).

    Bewusst knapp gehalten. Ein Widerstand ≠ 0 fehlt absichtlich: ob er ein Teiler
    oder ein Pull-up ist, entscheidet der Strompfad, nicht das Bauteil."""
    if comp.get("dnp"):
        return None                                   # nicht bestückt = offen
    if comp.get("net_tie"):
        return "net_tie"
    kind = (comp.get("kind") or "").upper()
    if comp.get("windings") and nums:
        # Mehrpolige Drossel/Übertrager mit Factsheet: jede Wicklung ist ein Gleichstrom-
        # pfad zwischen ihren beiden Pins, zwischen den Wicklungen nichts.
        pair = {str(nums[0]), str(nums[1])}
        return "wicklung" if any(set(map(str, w)) == pair for w in comp["windings"]) else None
    if kind == "L":
        # Ferrit/Drossel: DC-durchgängig — nur als Zweipol. Mehrpolig ohne Wicklungswissen
        # (Factsheet `windings:`) ist offen, welche Pins verbunden sind: kein Niveau.
        return "drossel" if n_pins == 2 else None
    if kind == "FUSE":
        return "sicherung"
    if kind == "R" and comp.get("value_si") == 0:
        return "0R"
    if kind in ("SEMI", "TRANSISTOR") and conv is not None:
        # Schalttransistor: NUR zwischen Laststrecke (Source/Drain bzw. Emitter/
        # Collector), nie über das Gate. Rollen kommen aus der Library-Konvention,
        # nicht aus Pinnamen im Code. Der Sollzustand ist „durchgeschaltet".
        ra, rb = conv.pin_role(pin_a), conv.pin_role(pin_b)
        if {ra, rb} in ({"source", "drain"}, {"emitter", "collector"}):
            return "schalter"
    return None


def fmt_ohm(v):
    """Widerstand im RKM-Stil, vier signifikante Stellen: 5360 -> '5k36', 187000 -> '187k',
    63454.5 -> '63k45', 47 -> '47R'. Für alle Meldungen gleich."""
    if v is None:
        return "?"
    suf, div = ("M", 1e6) if abs(v) >= 1e6 else (("k", 1e3) if abs(v) >= 1e3 else ("R", 1))
    t = f"{v / div:.4g}"
    if "." in t:
        a, b = t.split(".")
        return f"{a}{suf}{b}"
    return f"{t}{suf}"


# ===========================================================================
# Wertfluss über den Netzgraphen (Fixpunkt) — geteilte Primitive.
#
# Zwei Ebenen brauchen dieselbe Mechanik mit unterschiedlichem Modell:
#   EX  (Ex-Analyse): Worst-Case-Fehlerspannung. Durchlässig ist ALLES Leitende,
#       verknüpft wird mit MAX, gekappt an den Z-/TVS-Klemmen.
#   FUNC (netlevels):  Soll-Spannung im Normalbetrieb. Durchlässig ist nur, was das
#       Niveau ERHÄLT (Ferrit, 0 Ω, Sicherung, geschlossener Schalter); verknüpft
#       wird nach Quellen-Vorrang, und zwei Wege mit verschiedenen Werten sind ein
#       Befund, kein Maximum.
#
# Deshalb ist hier nur der Fixpunkt-Lauf, alles Fachliche steckt in den Haken.
# ===========================================================================
def propagate(nodes, adj, seed, better, transfer=None, limit=None, guard=2_000_000):
    """Werte über einen ungerichteten Graphen bis zum Fixpunkt verteilen (Worklist).

    nodes    : iterable der Knoten (Netznamen)
    adj      : {knoten: iterable[(nachbar, kante)]} — `kante` ist frei (z.B. das Bauteil)
    seed(n)  : Eigenwert eines Knotens OHNE Nachbarn (Quelle; sonst der neutrale Wert)
    better(neu, alt) -> bool : wird `neu` übernommen? Definiert die Halbordnung und
               damit die Terminierung — muss monoton sein, sonst läuft es im Kreis.
    transfer(wert, kante, von, nach) -> wert | None : was ein Bauteil durchlässt
               (None = undurchlässig). Default: unverändert durchreichen.
    limit(n, wert) -> wert : Deckel AM KNOTEN (z.B. Klemmspannung). Default: unverändert.

    Rückgabe {knoten: wert}. `guard` bricht einen pathologischen Graphen ab, statt
    die App hängen zu lassen.
    """
    transfer = transfer or (lambda v, e, a, b: v)
    limit = limit or (lambda n, v: v)
    nodes = list(nodes)
    V = {n: limit(n, seed(n)) for n in nodes}
    q = deque(nodes)
    while q and guard > 0:
        guard -= 1
        n = q.popleft()
        best = seed(n)
        for m, edge in adj.get(n, ()):
            v = transfer(V[m], edge, m, n)
            if v is not None and better(v, best):
                best = v
        nv = limit(n, best)
        if better(nv, V[n]):
            V[n] = nv
            q.extend(m for m, _e in adj.get(n, ()))
    return V


# Vom CAD automatisch vergebener Netzname: EDIF-Export 'N02368', Pulsonix nativ '$2368'.
AUTO_NET = re.compile(r"^(N\d{3,}|\$\d+)$")


def net_sort_key(name):
    """Sortierschlüssel für Netznamen: ein Pulsonix-Auto-Name '$257' sortiert wie seine
    EDIF-Form 'N00257'. So ergeben beide Quellen dieselbe Reihenfolge - und damit
    dieselben Domänennummern und Beschriftungen."""
    n = name or ""
    if n.startswith("$") and n[1:].isdigit():
        return f"N{int(n[1:]):05d}"
    return n


def is_gnd_net(net):
    """Masse-Netz? (Netzseitig, ohne IC-Bindung — Gegenstück zu resolve_rail.) Die EINE
    Masse-Erkennung aller Checker: zentrale Potential-Tabelle (GND-Symbol vor Name),
    siehe potentials.is_ground."""
    return potentials.is_ground(net)


def is_rail_net(net):
    """Masse- ODER Versorgungsnetz (globales Potential, keine Signalleitung)? Zentrale
    Potential-Tabelle (Symbol vor Name), siehe potentials.is_rail."""
    return potentials.is_rail(net)


def passive_at_pin(l1, ic, spec, norm=None):
    """Passiv `kind` am IC-Pin `pin`, dessen Gegenbein `to` liegt (GND | Netzname | any |
    {pin: <Name>} = an einem anderen Pin desselben ICs, z. B. Shunt zwischen IN+ und IN−).
    `norm`: Pin-Name im Symbol -> Factsheet-Name (`make_normalizer`, function_aliases).

    Die Grundfrage „welches Bauteil stellt an DIESEM Pin etwas ein" stellen mehrere
    Checker (analog_config_check: stetiger Parameter über eine Rechenvorlage; config_pin_check:
    diskreter Kodierwiderstand). Deshalb hier gemeinsam.

    Rückgabe: (list[(refdes, value_si)], Pin-Nummer am IC, Netzname des Pins).
    Kein Pin gefunden -> ([], None, None); Bauteile ohne value_si fallen heraus.
    """
    kind = (spec.get("kind") or "R").upper()
    pin = (spec.get("pin") or "").upper()
    to = spec.get("to")
    comp, net_of, net_nodes = plain_index(l1)

    def named(nd, want):
        pn = (nd.get("pin_name") or "").upper()
        return pn == want or (norm is not None and norm(pn) == want)

    pin_net, ball, to_nets = None, None, set()
    to_pin = str(to.get("pin") or "").upper() if isinstance(to, dict) else None
    for n in l1.get("nets", []):
        for nd in n.get("nodes", []):
            if nd.get("refdes") != ic:
                continue
            if named(nd, pin):
                pin_net, ball = n["name"], nd.get("pin")
            if to_pin and named(nd, to_pin):
                to_nets.add(n["name"])
    if pin_net is None:
        return [], None, None

    hits = []
    for rd, _p in net_nodes.get(pin_net, []):
        c = comp.get(rd) or {}
        if rd == ic or (c.get("kind") or "").upper() != kind:
            continue
        far = [nm for nm in comp_pin_nets(rd, net_of).values() if nm != pin_net]
        ok = (to in (None, "any") or
              (to_pin is not None and any(f in to_nets for f in far)) or
              (to == "GND" and any(is_gnd_net(f) for f in far)) or
              any((f or "").upper() == str(to).upper() for f in far))
        if ok and c.get("value_si") is not None:
            hits.append((rd, float(c["value_si"])))
    return hits, ball, pin_net


def resistor_legs(mid, comp, net_of, net_nodes, is_terminal, max_nodes=16):
    """Ersatzwiderstands-Beine vom Mittelknoten `mid` zu den umgebenden Rails.

    Reduziert das LOKALE Widerstands-Teilnetz um `mid` per Serien-/Parallel-
    Zusammenfassung und liefert je erreichter Rail (Terminal-Netz) ein Bein:
        { rail_net: (sorted[refdes], R_eq) }

    `is_terminal(net) -> bool`: Netz ist eine Rail/ein Terminal (GND, benannte
    Versorgung, Netz mit Nicht-R-Pin, …). `mid` gilt immer als Terminal. Innere
    Knoten (reine 2-R-Zwischenknoten) werden eliminiert. Deckt Serien-Ketten
    (z.B. R97+R98) UND Parallel-Paare (E-Reihen-Feinabgleich) ab.

    Ein klassischer Teiler hat GENAU zwei Beine (Rtop, Rbot)."""
    def term(net):
        return net == mid or is_terminal(net)

    def r_nets(rd):
        return {nm for _pin, nm in comp_pin_nets(rd, net_of).items()}

    # --- lokale R-Kanten per BFS ab mid einsammeln, an Terminals stoppen ---
    edges, seen = [], set()            # edge = [set(refs), na, nb, R]
    frontier, visited = [mid], {mid}
    while frontier:
        net = frontier.pop()
        for rd, _pin in net_nodes.get(net, []):
            if rd in seen or (comp.get(rd) or {}).get("kind") != "R":
                continue
            nets = r_nets(rd)
            if len(nets) != 2 or net not in nets:
                continue                # kein sauberes 2-Terminal-R an diesem Netz
            R = (comp.get(rd) or {}).get("value_si")
            if R is None:
                continue
            far = next(n for n in nets if n != net)
            seen.add(rd)
            edges.append([{rd}, net, far, float(R)])
            if far not in visited and not term(far) and len(visited) < max_nodes:
                visited.add(far); frontier.append(far)

    # --- Serien-/Parallel-Reduktion (Terminals bleiben Knoten) ---
    def deg_map():
        d = {}
        for e in edges:
            d[e[1]] = d.get(e[1], 0) + 1
            d[e[2]] = d.get(e[2], 0) + 1
        return d

    changed = True
    while changed:
        changed = False
        # Parallel: mehrere Kanten zwischen demselben Knotenpaar
        bypair = {}
        for e in edges:
            bypair.setdefault(frozenset((e[1], e[2])), []).append(e)
        for pair, grp in bypair.items():
            if len(grp) > 1 and len(pair) == 2:
                refs, g = set(), 0.0
                for e in grp:
                    refs |= e[0]
                    g += (1.0 / e[3]) if e[3] else 0.0
                na, nb = tuple(pair)
                for e in grp:
                    edges.remove(e)
                edges.append([refs, na, nb, (1.0 / g) if g else 0.0])
                changed = True
                break
        if changed:
            continue
        # Serie: innerer Knoten (kein Terminal) mit genau zwei Kanten
        for node, d in deg_map().items():
            if d != 2 or term(node):
                continue
            inc = [e for e in edges if node in (e[1], e[2])]
            if len(inc) != 2:
                continue
            e1, e2 = inc
            a = e1[2] if e1[1] == node else e1[1]
            b = e2[2] if e2[1] == node else e2[1]
            if a == b:                  # entstünde Parallel-Schleife -> Parallel-Schritt
                continue
            edges.remove(e1); edges.remove(e2)
            edges.append([e1[0] | e2[0], a, b, e1[3] + e2[3]])
            changed = True
            break

    # Ein Bein-Endpunkt ist eine Rail, wenn er Terminal ist ODER nach der Reduktion
    # ein Blatt (Grad 1) bleibt — z.B. eine Cross-Sheet-Rail (VCAP/Vin), die lokal
    # nur EIN Widerstands-Pin trägt und daher nicht als Terminal erkannt wurde.
    fdeg = {}
    for e in edges:
        fdeg[e[1]] = fdeg.get(e[1], 0) + 1
        fdeg[e[2]] = fdeg.get(e[2], 0) + 1
    legs = {}
    for e in edges:
        if mid in (e[1], e[2]):
            other = e[2] if e[1] == mid else e[1]
            if other != mid and (term(other) or fdeg.get(other) == 1):
                legs[other] = (sorted(e[0]), e[3])
    return legs


# ===========================================================================
# Circuit - dünner Wrapper: „Grundfragen" als Methoden (für interface_check)
# ===========================================================================
class Circuit:
    """Ein L1 + eine IC-Instanz, mit wiederverwendbaren Prüf-Grundfragen.

    Netz-Endpunkte werden intern immer als MENGE von Netznamen geführt (eine
    IC-Funktion kann auf mehreren Netzen liegen). Rückgaben sind refdes-Listen
    bzw. Wert-Booleans, damit der aufrufende Checker die Findings baut."""

    def __init__(self, fs, l1, ic):
        self.fs, self.l1, self.ic = fs, l1, ic
        self.norm = make_normalizer(fs)
        (self.comp, self.net_of, self.net_nodes,
         self.func_nets, self.func_balls) = build_index(l1, ic, self.norm)

    # --- Netz-Auflösung ---------------------------------------------------
    def func(self, name):
        """Netze einer IC-Funktion (kanonisch), z.B. 'TXN' -> {'N02132'}."""
        return set(self.func_nets.get(name.upper(), set()))

    def gnd(self):
        """Alle GND-Netze (Funktionsseite + literale GND-Netznamen)."""
        out = resolve_rail("GND", self.func_nets)
        for net in self.net_nodes:                       # literale GND-Netze zulassen
            if is_gnd_net(net):
                out.add(net)
        return out

    def endpoint(self, ep, nodes=None):
        """Endpunkt-Spezifikation -> Netzmenge. ep ist ein dict oder String:
           {pin: 'TXN'} IC-Funktion · {net: 'X'} literales Netz ·
           {node: 'LINE_P'} aufgelöster virtueller Knoten · 'GND'."""
        nodes = nodes or {}
        if isinstance(ep, str):
            return self.gnd() if ep.upper() == "GND" else self.func(ep)
        if "gnd" in ep:
            return self.gnd()
        if "pin" in ep:
            return self.func(ep["pin"])
        if "net" in ep:
            return {ep["net"]} if ep["net"] in self.net_nodes else set()
        if "node" in ep:
            return set(nodes.get(ep["node"], set()))
        return set()

    # --- Grundfrage: Bauteil (kind) an einem Netz? ------------------------
    def comps_on(self, nets, kind=None, exclude=()):
        """Refdes aller Bauteile (optional nur `kind`) mit einem Pin auf `nets`."""
        out = []
        for net in nets:
            for rd, _pin in self.net_nodes.get(net, []):
                if rd == self.ic or rd in exclude or rd in out:
                    continue
                c = self.comp.get(rd)
                if c and (kind is None or c.get("kind") == kind):
                    out.append(rd)
        return out

    def other_nets(self, refdes, ref_nets):
        """Netze eines Bauteils, die NICHT in ref_nets liegen (die 'ferne' Seite)."""
        return {net for _pin, net in comp_pin_nets(refdes, self.net_of).items()
                if net not in ref_nets}

    # --- Grundfrage: 2-Terminal-Bauteil zwischen zwei Netzmengen? ---------
    def passive_between(self, nets_a, nets_b, kind, exclude=()):
        """Refdes aller `kind`-Bauteile mit EINEM Pin auf nets_a UND EINEM auf
        nets_b (direktes 2-Terminal-Bauteil zwischen A und B)."""
        out = []
        for rd in self.comps_on(nets_a, kind, exclude):
            pn = set(comp_pin_nets(rd, self.net_of).values())
            if (pn & nets_a) and (pn & nets_b):
                out.append(rd)
        return out

    # --- Grundfrage: Summenwiderstand einer Serienkette A..B -------------
    def series_between(self, nets_a, nets_b, kind="R", max_len=6):
        """Serienkette von A nach B entlang 2-Terminal-`kind`-Bauteilen aufspüren;
        Rückgabe (refdes_liste, ersatz_wert) oder (None, None). Der Ersatzwert folgt
        der Bauteilart (`series_value`: R/L addieren, C reziprok).

        Zwischenknoten dürfen zusätzliche Anschlüsse ANDERER Art tragen (z.B. eine
        TVS-Anzapfung) — für die Kettenlänge zählen nur `kind`-Pins (Grad 2). Ein
        Zwischenknoten mit einem Pin des geprüften ICs beendet die Kette: dort läuft
        sie in eine andere Funktion des ICs, nicht mehr in Serie zwischen A und B.
        Erreichen mehrere Ketten das Ziel, gilt die kürzeste — das Ergebnis darf nicht
        von der Knotenreihenfolge im CAD-Export abhängen."""
        start = set(nets_a)
        best = (None, None)
        for seed in self.comps_on(start, kind):
            chain, vals, seen = [], [], set()
            cur = start
            rd = seed
            for _ in range(max_len):
                if rd is None or rd in seen:
                    break
                seen.add(rd)
                c = self.comp.get(rd) or {}
                v = c.get("value_si")
                if v is None:
                    break
                chain.append(rd); vals.append(v)
                far = self.other_nets(rd, cur)
                if far & set(nets_b):                    # Ziel erreicht
                    if best[0] is None or len(chain) < len(best[0]):
                        best = (list(chain), series_value(vals, kind))
                    break
                if len(far) != 1:                        # verzweigt -> keine einfache Kette
                    break
                nxt = next(iter(far))
                if any(r == self.ic for r, _p in self.net_nodes.get(nxt, [])):
                    break                                # Knoten ist ein IC-Pin -> keine Serie

                # nächstes `kind`-Bauteil auf dem Zwischenknoten (Grad 2 in `kind`)
                cand = [x for x in self.comps_on({nxt}, kind) if x not in seen]
                if len(cand) != 1:
                    break
                cur = {nxt}; rd = cand[0]
        return best

    # --- Grundfrage: Serienkette ab A mit offenem Ende --------------------
    def series_chains_from(self, nets_a, kind="C", exclude=(), max_len=6):
        """Serienketten, die an A beginnen und dort enden, wo sie auf etwas anderes
        treffen — für Elemente, deren ferne Seite kein IC-Pin und kein benannter
        Knoten ist (z.B. Koppel-C vom Hybrid-Knoten zur Leitung). Rückgabe: Liste
        (refdes_liste, ersatz_wert, end_netz), je Startbauteil eine. Ist der Wert eines
        Glieds unbekannt (Bauteilname nicht lesbar), bleibt die Kette erhalten und der
        Ersatzwert ist None — die Bauteile SIND da, nur ihr Wert fehlt.

        Ein Zwischenknoten führt die Kette nur weiter, wenn dort GENAU EIN weiteres
        Bauteil hängt und es dieselbe Art hat. Alles andere (Verzweigung, fremde
        Bauteilart, IC-Pin) ist das Kettenende. Startbauteile, deren ferne Seite in
        `exclude` liegt (typ. GND: Filter-C statt Serien-C), zählen nicht."""
        start, exclude = set(nets_a), set(exclude)
        out = []
        for seed in self.comps_on(start, kind):
            first_far = self.other_nets(seed, start)
            if len(first_far) != 1 or (first_far & exclude):
                continue
            chain, vals, seen, cur, rd, end = [], [], set(), start, seed, None
            for _ in range(max_len):
                v = (self.comp.get(rd) or {}).get("value_si")
                seen.add(rd)
                chain.append(rd); vals.append(v)
                far = self.other_nets(rd, cur)
                if len(far) != 1:
                    break
                end = next(iter(far))
                others = [r for r, _p in self.net_nodes.get(end, []) if r != rd]
                if (len(others) != 1 or others[0] == self.ic or others[0] in seen
                        or (self.comp.get(others[0]) or {}).get("kind") != kind):
                    break                                # Kettenende erreicht
                cur, rd = {end}, others[0]
            if chain and end:
                known = None not in vals
                out.append((chain, series_value(vals, kind) if known else None, end))
        return out

    # --- Grundfrage: Wert ok? ----------------------------------------------
    def value_ok(self, refdes, spec):
        return val_match((self.comp.get(refdes) or {}).get("value_si"), spec)

    def value_of(self, refdes):
        return (self.comp.get(refdes) or {}).get("value_si")
