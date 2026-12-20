"""
build_l2.py - L2-Ist-Graph (Block-Ebene) aus dem ExBD-0-Netzmodell.

L2 ist ein GRAPH-Dokument (keine Geometrie): Knoten = platzierbare Einheiten
(Blöcke B1..B8 + Ex-Interface-Gruppen), Kanten = Nachbarschaft mit GEWICHT
(= wie viele Netze zwei Einheiten teilen). Das ist die Aufbereitung, auf der die
Kompaktierung anordnet: stark gekoppelte Einheiten gehören nah zusammen.

Bewusst NICHT enthalten: Positionen. Aus L2 (Ziel) rechnet der Layout-Schritt
später die ExBD-Geometrie (wieder ein L1-Dokument). Power/GND-Netze zählen NICHT
als Kopplung (global, würden alles mit allem verbinden).

Perzeptive Schicht `layout.proximity`: welche Kondensatoren an einen IC-Pin GEZEICHNET
sind (Leitung vom Pin bis zum Bauteil, `wire_graph`), mit Weglänge — die Designabsicht
„dieser 100 nF gehört zu diesem Pin", die keine Netzliste kennt. Abgeleitet aus der
Blatt-Geometrie; gespeichert werden nur Zuordnung und Weglänge, keine Positionen.

Aufruf: build_l2.py <datei.edf> [out_l2.json]
"""
import sys
import re
import json
from collections import defaultdict
from itertools import combinations

import conventions
import build_exbd
import netmodel
import potentials
from refsort import refdes_key
from wire_graph import WireGraph
from potentials import is_ground as _is_gnd       # EINE Masse-Erkennung (Potential-Tabelle)


def _norm(name):
    """Netz-Identität für die Domänen-Analyse case-insensitiv machen. Der Pulsonix-
    Export hat case-Varianten (GND_MEAS/GND_Meas), die den Cross-Sheet-Join
    zerreißen; für 'welche Masse gehört zusammen' zählt der Name unabhängig von Case."""
    return (name or "").upper()


# Bauteil-KLASSEN, die galvanisch trennen (Anschlüsse auf beiden Seiten, aber keine
# DC-Verbindung): am Part-Namen erkannt — GENERISCH, nicht designspezifisch. Jeder
# Treffer wird als Analyse-Befund mit dem gematchten Muster ausgegeben. 'klass' = was
# überbrückt wird (Signal via Isolator/Opto, Leistung via Übertrager/DC-DC). Diese
# Zuordnung ist BAUTEILPHYSIK (nicht designabhängig) und wird ebenfalls berichtet.
BARRIER_PATTERNS = [
    (re.compile(r"ISOLAT|OPTO|\bISO\d"), "Isolator", "Signal"),
    (re.compile(r"TRAFO|TRANSFORM|XFMR|ÜBERTRAGER|DC[_-]?DC"), "Übertrager", "Leistung"),
]


def _majority(counter):
    """Häufigster Schlüssel eines Counters — bei Gleichstand der lexikographisch
    kleinste. `Counter.most_common` bricht Gleichstände über die EINFÜGE-Reihenfolge,
    die bei Iteration über Mengen (Netznamen) von Lauf zu Lauf schwankt; die Artefakte
    wären dann nicht reproduzierbar."""
    return min(counter.items(), key=lambda kv: (-kv[1], kv[0]))[0]


def _barrier_type(part):
    """(typ, klass, gematchtes_muster) falls der Part-Name auf ein Trennbauteil passt."""
    p = (part or "").upper()
    for rx, typ, klass in BARRIER_PATTERNS:
        m = rx.search(p)
        if m:
            return typ, klass, m.group(0)
    return None


def galvanic_domains(model):
    """Galvanische Domänen aus dem Netz-Graphen ABLEITEN (nicht annehmen): getrennte
    Massen = getrennte Domänen. Barriere-Bauteile (per Part-Klasse ODER Kondensator
    über zwei GND) zählen NICHT als leitende Kante -> die Zusammenhangskomponenten der
    Netze sind die Domänen; jede echte Domäne trägt ein GND-Netz.

    Alle Interpretationen kommen als `findings` (Evidenz + Vertrauensgrad) zurück, damit
    man sie prüfen/debuggen kann. Ohne getrennte Massen: EINE Domäne, keine Barriere
    (kein Crash, keine erfundene Trennung).
    Rückgabe: {domains, barriers, case_variants, findings, isolated}."""
    from collections import Counter
    comp = {c["refdes"]: c for c in model["components"]}
    comp_nets = defaultdict(set)                       # refdes -> {norm netname}
    net_blocks = defaultdict(set)                      # norm netname -> {block}
    for n in model["nets"]:
        nm = _norm(n["name"])
        for nd in n["nodes"]:
            comp_nets[nd["refdes"]].add(nm)
            b = comp.get(nd["refdes"], {}).get("block")
            if b:
                net_blocks[nm].add(b)

    findings = []

    # --- Case-Varianten (nur Groß/Klein verschieden -> Cross-Sheet-Join bricht) -----
    low = defaultdict(set)
    for n in model["nets"]:
        if n["name"]:
            low[_norm(n["name"])].add(n["name"])
    case_variants = sorted([sorted(v) for v in low.values() if len(v) > 1])
    if case_variants:
        findings.append({"level": "WARNUNG", "confidence": "hoch",
            "msg": f"{len(case_variants)} Netz-Basisname(n) unterscheiden sich nur in "
                   f"Groß/Klein — der case-sensitive Cross-Sheet-Join reißt sie "
                   f"auseinander; im CAD vereinheitlichen: "
                   + "; ".join("/".join(v) for v in case_variants)})

    # --- GND-Netze (Grundlage der Trennungs-Heuristik) -----------------------------
    gnd_nets = sorted({nm for nm in low if _is_gnd(nm)})
    if not gnd_nets:
        findings.append({"level": "HINWEIS", "confidence": "—",
            "msg": "Kein GND-Netz über die Namensheuristik ('GND' im Namen) gefunden — "
                   "galvanische Domänen nicht ableitbar."})

    # --- Barriere-Bauteile bestimmen (mit Evidenz) ---------------------------------
    barriers = {}                                      # refdes -> (typ, klass, reason, conf)
    for r, nets in comp_nets.items():
        c = comp.get(r, {})
        bt = _barrier_type(c.get("part"))
        gnds = {x for x in nets if _is_gnd(x)}
        if bt:
            typ, klass, matched = bt
            barriers[r] = (typ, klass, f"Part-Name enthält '{matched}'", "hoch")
        elif len(gnds) >= 2 and c.get("kind") == "C":
            barriers[r] = ("Barriere-Kondensator", "—",
                           "Kondensator über zwei verschiedene GND-Netze", "mittel")

    # --- Union-Find über Netze, NUR durch Nicht-Barriere-Bauteile ------------------
    parent = {}
    def find(x):
        parent.setdefault(x, x)
        r = x
        while parent[r] != r:
            r = parent[r]
        while parent[x] != r:
            parent[x], x = r, parent[x]
        return r
    def union(a, b):
        # Wurzel ist IMMER der lexikographisch kleinste Name der Komponente. Sonst
        # entschiede die Vereinigungs-Reihenfolge (Iteration über Mengen) darüber,
        # welcher Name die Wurzel wird — und damit über jede spätere Sortierung.
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    for n in model["nets"]:
        find(_norm(n["name"]))
    # Ein Kondensator verbindet GALVANISCH nicht (sperrt Gleichstrom, vgl.
    # checklib.DC_CONDUCTORS) — und sitzt gerade an der Trennstelle typisch über ihr:
    # Y-Kondensatoren von der Sensormasse zum Leitungseingang (Board A C44/C68/C75 nach
    # TVS_N). Als Kante verschmölzen sie die beiden Massen zu einer Domäne. Was ein
    # Kondensator im Ex-Fehlerfall leitet, ist Sache der Ex-Analyse, nicht von L2.
    def _galvanic(r):
        return r not in barriers and comp.get(r, {}).get("kind") != "C"
    for r, nets in sorted(comp_nets.items()):
        if not _galvanic(r):
            continue
        nets = sorted(nets)
        for x in nets[1:]:
            union(nets[0], x)

    root_gnd = {}
    # Name der Domäne = ihre Masse; bei mehreren gewinnt die mit GND-Symbol.
    for nm in sorted(parent, key=lambda x: (not potentials.has_symbol(x), x)):
        if _is_gnd(nm):
            root_gnd.setdefault(find(nm), nm)

    comp_root = {}
    for r, nets in sorted(comp_nets.items()):
        if not _galvanic(r) and r not in barriers:
            continue                                   # Kondensatoren: unten, nach den Domänen
        roots = [find(x) for x in sorted(nets)]
        if roots:
            comp_root[r] = _majority(Counter(roots))

    # --- Schaltungsteile OHNE Masse: Bezugspotential ableiten (nie deklariert) -------
    # Jede galvanische Domäne braucht eine Masse mit GND-Symbol (potential_check meldet
    # das Fehlen). Fehlt sie ganz, gilt das naheliegendste Bezugspotential: _N eines
    # differentiellen Paars, sonst das Netz am Steckverbinder (potentials.derive_reference).
    # Erst ab zwei Bauteilen — ein einzelnes unbeschaltetes Netz ist keine Domäne — und
    # nur mit mindestens einem nicht-passiven Bauteil: eine Insel aus R/L, die nur über
    # Kondensatoren angebunden ist (Sternpunkt eines EMV-Filters, Board A $29 mit sechs
    # Ferriten), hat keine eigene Quelle und gehört zu der Domäne, an die sie koppelt.
    root_nets = defaultdict(set)
    for nm in parent:
        root_nets[find(nm)].add(nm)
    root_ncomp = Counter(comp_root.values())
    root_active = Counter(root for r, root in comp_root.items()
                          if comp.get(r, {}).get("kind") not in ("R", "L", "C"))
    orig = {k: sorted(v)[0] for k, v in low.items()}          # NORM -> Originalname
    root_ref = {}
    for root, nets_r in sorted(root_nets.items()):
        if root in root_gnd or root_ncomp.get(root, 0) < 2 or not root_active.get(root):
            continue
        ref, origin = potentials.derive_reference({orig.get(x, x) for x in nets_r}, model)
        root_ref[root] = (_norm(ref) if ref else sorted(nets_r)[0], origin)

    domains = {root: {"gnd": gnd, "ground": True, "reference_origin": "masse",
                      "blocks": [], "n_comps": 0}
               for root, gnd in root_gnd.items()}
    for root, (name, origin) in root_ref.items():
        domains[root] = {"gnd": name, "ground": False, "reference_origin": origin,
                         "blocks": [], "n_comps": 0}

    # Kapazitiv angebundene Inseln (ohne eigene Domäne) der Domäne zuschlagen, an die
    # ihre Kondensatoren koppeln — über Ketten hinweg (C44 -> $29 -> C52 -> …), bis sich
    # nichts mehr ändert. Galvanisch verbunden sind sie damit nicht; es ist nur die
    # Zuordnung für Blöcke, ΣC und Anzeige.
    alias = {}

    def res(x):
        return x if x in domains else alias.get(x)
    caps = [r for r, nets in sorted(comp_nets.items()) if not _galvanic(r) and r not in barriers]
    for _ in range(len(caps) + 1):
        votes = defaultdict(Counter)
        for r in caps:
            roots = sorted({find(x) for x in comp_nets[r]})
            known = [res(x) for x in roots if res(x)]
            for x in roots:
                if not res(x):
                    for y in known:
                        votes[x][y] += 1
        if not votes:
            break
        for x, cnt in sorted(votes.items()):
            alias[x] = _majority(cnt)
    for r in list(comp_root):
        comp_root[r] = res(comp_root[r]) or comp_root[r]

    # Kondensatoren gehören zur Domäne, an der sie hängen (Entkopplung an GND); einer
    # zwischen zwei Domänen geht zur Mehrheit seiner Domänen-Netze.
    for r in caps:
        roots = [res(find(x)) or find(x) for x in sorted(comp_nets[r])]
        if roots:
            comp_root[r] = _majority(Counter(x for x in roots if x in domains)
                                     or Counter(roots))
    block_root = defaultdict(Counter)
    for r, root in sorted(comp_root.items()):
        blk = comp.get(r, {}).get("block")
        if blk:
            block_root[blk][root] += 1
    for blk, cnt in sorted(block_root.items()):
        root = _majority(cnt)
        if root in domains:
            domains[root]["blocks"].append(blk)
    for r, root in comp_root.items():
        if root in domains:
            domains[root]["n_comps"] += 1
    dom_list = sorted(
        ({"gnd": d["gnd"], "ground": d["ground"], "reference_origin": d["reference_origin"],
          "blocks": sorted(set(d["blocks"])), "n_comps": d["n_comps"]}
         for d in domains.values()),
        key=lambda d: (-len(d["blocks"]), d["gnd"]))
    dom_name = dict(root_gnd)
    dom_name.update({root: name for root, (name, _o) in root_ref.items()})
    isolated = len(dom_list) >= 2

    # Netz -> Domänenname (GND der Domäne) und Bauteil -> Domänenname. Damit können
    # nachgelagerte Checks (z.B. ΣC je Klasse) Bauteile/Netze der Domäne zuordnen,
    # ohne die Union-Find-Interna zu kennen. Netze/Bauteile ohne GND-Wurzel -> None.
    net_domain = {nm: dom_name.get(res(find(nm)) or find(nm)) for nm in sorted(parent)}
    comp_domain = {r: dom_name.get(root) for r, root in comp_root.items()}

    if gnd_nets:
        if isolated:
            findings.append({"level": "INFO",
                "confidence": "hoch" if barriers else "mittel",
                "msg": f"{len(dom_list)} galvanische Domänen erkannt (getrennte Massen: "
                       f"{', '.join(d['gnd'] for d in dom_list)})."
                       + ("" if barriers else " — aber KEIN Trennbauteil erkannt "
                          "(Isolator/Übertrager); Trennung unsicher.")})
        else:
            findings.append({"level": "INFO", "confidence": "hoch",
                "msg": f"Keine galvanische Trennung erkannt — ein zusammenhängender "
                       f"Massebezug ({gnd_nets[0]})."})

    # --- Barrieren mit Domänen + kreuzenden Signalen (Evidenz, keine Namensannahme) -
    barrier_list = []
    for r, (typ, klass, reason, conf) in sorted(barriers.items()):
        roots = {find(x) for x in comp_nets[r]} & set(root_gnd)
        between = sorted(dom_name[x] for x in roots)
        # kreuzende Signale = Nicht-Power-Netze des Bauteils (roh gelistet, nicht interpretiert)
        signals = sorted(nm for nm in comp_nets[r] if not netmodel.is_power_net(nm))
        barrier_list.append({
            "refdes": r, "type": typ, "klass": klass,
            "block": comp.get(r, {}).get("block"), "part": comp.get(r, {}).get("part"),
            "between": between, "signals": signals, "reason": reason, "confidence": conf})
        if len(between) >= 2:
            sig = f"; kreuzende Netze: {', '.join(signals[:6])}" if signals else ""
            findings.append({"level": "INFO", "confidence": conf,
                "msg": f"Barriere {r} ({typ}, koppelt {klass}): {reason}; überbrückt "
                       f"{' ↔ '.join(between)}{sig}"})

    return {"domains": dom_list, "barriers": barrier_list, "case_variants": case_variants,
            "findings": findings, "isolated": isolated,
            "net_domain": net_domain, "comp_domain": comp_domain}


def _iface_base(net):
    """Interface-Netz auf Gruppennamen normalisieren: LINE_P/LINE_N -> LINE,
    AIN_0/AIN_12 -> AIN, /RESET_SENSOR -> RESET_SENSOR. So werden Paar-/Bus-
    Klemmen zu EINER Interface-Einheit (der 'neue Block' im ExBD)."""
    n = (net or "").lstrip("/").upper()
    n = re.sub(r"_[PN]$", "", n)          # differentielles Paar P/N
    n = re.sub(r"_\d+$", "", n)           # Bus-Index
    return n or (net or "").upper()


def pin_proximity(sheets, kinds=("IC",), near_kinds=("C",)):
    """Nähe-Schicht: je Bauteil der Art `kinds` und Pin die Bauteile der Art `near_kinds`,
    die mit einer GEZEICHNETEN Leitung am Pin hängen (Netzlabels unterbrechen), nach
    Weglänge sortiert.

    Rückgabe {refdes: {"sheets": [...], "n_pins": N,
                       "pins": {pin: [{"refdes", "value_display", "path", "rank"}, …]}}}.
    Pins ohne Treffer fehlen; `n_pins` zählt alle Symbol-Pins (über Teilsymbole auf
    mehreren Blättern summiert) — Maß für die Bauteilgröße."""
    out = {}
    for label, l1 in (sheets or {}).items():
        comp = {c["refdes"]: c for c in l1.get("components", [])}
        anchors = [c for c in comp.values() if c.get("kind") in kinds]
        if not anchors:
            continue
        g = WireGraph(l1)
        for c in anchors:
            ent = out.setdefault(c["refdes"], {"sheets": [], "n_pins": 0, "pins": {}})
            ent["sheets"].append(label)
            ent["n_pins"] += len(c.get("pins") or [])
            for p in c.get("pins") or []:
                if not p.get("grid"):
                    continue
                hits = sorted(((d, rd) for rd, d in g.reach(p["grid"]).items()
                               if rd != c["refdes"]
                               and (comp.get(rd) or {}).get("kind") in near_kinds),
                              key=lambda t: (t[0], refdes_key(t[1])))
                if hits:
                    ent["pins"][str(p.get("pin"))] = [
                        {"refdes": rd, "value_display": comp[rd].get("value_display"),
                         "path": round(d, 1), "rank": i + 1}
                        for i, (d, rd) in enumerate(hits)]
    return out


def build(src_path, conv=None, model=None, sheets=None):
    """`sheets` (Blatt -> L1 mit Geometrie) speist die Nähe-Schicht `layout.proximity`;
    ohne Blätter bleibt sie leer."""
    conv = conv or conventions.load()
    model = model or build_exbd.build(src_path, conv)

    comp_block = {c["refdes"]: c["block"] for c in model["components"]}
    cell_of = {b["block"]: b["cell"] for b in model["blocks"]}
    ncomp_of = {b["block"]: b["n_components"] for b in model["blocks"]}
    sg = model["ex_subgraph"]

    # Ex-relevant = Block hat >=1 Ex-BT (ja/con/docu) ODER einen Ex-Testpunkt.
    # (identisch zur Kollaps-Entscheidung im ExBD-Layout)
    ex_relevant = {c["block"] for c in model["components"] if c.get("ex") in ("ja", "con", "docu")}
    ex_relevant |= {tp["sheet"].split(":")[0] for tp in sg.get("ex_testpoints", [])}

    all_blocks = sorted(b["block"] for b in model["blocks"] if b["block"] != "TOP")

    # --- Knoten: Blöcke -----------------------------------------------------------
    nodes = {}
    for blk in all_blocks:
        nodes[blk] = {
            "id": blk, "type": "block",
            "cell": cell_of.get(blk),
            "n_components": ncomp_of.get(blk, 0),
            "ex_relevant": blk in ex_relevant,
            "collapsed": blk not in ex_relevant,        # Ex-lose -> IC-Box
        }

    # --- Knoten: Ex-Interface-Gruppen (die 'neuen Blöcke') ------------------------
    # Aus con/ja/docu-Testpunkten, nach Netz-Basisnamen gruppiert (LINE_P/N -> IF_LINE).
    iface_nets = defaultdict(set)                       # iface-id -> {netznamen}
    iface_tps = defaultdict(list)                       # iface-id -> [refdes]
    for tp in sg.get("ex_testpoints", []):
        if tp.get("ex") != "con":
            continue                                    # Grenzklemme = Interface
        base = _iface_base(tp.get("net"))
        iid = "IF_" + base
        iface_nets[iid].add(tp.get("net"))
        iface_tps[iid].append(tp["refdes"])
    for iid, nets in iface_nets.items():
        nodes[iid] = {
            "id": iid, "type": "interface",
            "nets": sorted(n for n in nets if n),
            "testpoints": sorted(iface_tps[iid]),
            "ex_relevant": True, "collapsed": False,
        }

    # --- Kanten: geteilte Netze = Gewicht -----------------------------------------
    # Für jedes Nicht-Power-Netz: welche Blöcke berührt es? Jedes Blockpaar bekommt
    # +1. Interface-Gruppen koppeln über ihre Netze an den Landeblock.
    net_block = {}                                      # netname -> {block,...}
    for n in model["nets"]:
        if netmodel.is_power_net(n["name"] or ""):
            continue
        blks = {comp_block.get(nd["refdes"]) for nd in n["nodes"]}
        blks.discard(None); blks.discard("TOP")
        if blks:
            net_block[n["name"]] = blks

    weight = defaultdict(int)                           # (a,b) sortiert -> gewicht
    shared = defaultdict(list)                          # (a,b) -> [netznamen]
    for name, blks in net_block.items():
        for a, b in combinations(sorted(blks), 2):
            weight[(a, b)] += 1
            shared[(a, b)].append(name)

    # Interface -> Landeblock: Netz der Interface-Gruppe im net_block nachschlagen
    for iid, node in list(nodes.items()):
        if node["type"] != "interface":
            continue
        for net in node["nets"]:
            for blk in net_block.get(net, ()):
                key = tuple(sorted((iid, blk)))
                weight[key] += 1
                shared[key].append(net)

    edges = [{"a": a, "b": b, "weight": w, "nets": sorted(shared[(a, b)])}
             for (a, b), w in weight.items()]
    edges.sort(key=lambda e: (-e["weight"], e["a"], e["b"]))

    gd = galvanic_domains(model)
    # Domänen an die zentrale Potential-Tabelle hängen (Masse/Bezug/Versorgung je Domäne)
    potentials.attach_domains(model.get("potentials"), gd, model)
    # Domäne je Block/Interface-Knoten annotieren (schnell erkennbar, welcher Bereich)
    block_domain = {}
    for d in gd["domains"]:
        for blk in d["blocks"]:
            block_domain[blk] = d["gnd"]
    for nid, node in nodes.items():
        if node["type"] == "block":
            node["domain"] = block_domain.get(nid)

    return {
        "level": "L2-Ist-Graph (Block-Ebene; Nachbarschaft/Gewicht + galvanische Domänen)",
        "source": {"schematic": src_path},
        "nodes": nodes,
        "edges": edges,
        "galvanic": gd,
        "layout": {"proximity": pin_proximity(sheets)},
        "stats": {
            "n_nodes": len(nodes),
            "n_blocks": len(all_blocks),
            "n_interfaces": sum(1 for v in nodes.values() if v["type"] == "interface"),
            "n_edges": len(edges),
            "n_domains": len(gd["domains"]),
            "n_barriers": len(gd["barriers"]),
        },
    }


def _print_table(g):
    """Gewichtstabelle lesbar ausgeben (stärkste Kopplung zuerst)."""
    print(f"L2-Ist-Graph: {g['stats']['n_blocks']} Bloecke, "
          f"{g['stats']['n_interfaces']} Interfaces, {g['stats']['n_edges']} Kanten\n")
    print("Knoten:")
    for nid, n in sorted(g["nodes"].items()):
        if n["type"] == "block":
            tag = "kollabiert" if n["collapsed"] else "Ex-relevant"
            print(f"  {nid:5} {n.get('cell') or '?':22} {n['n_components']:3} BT  [{tag}]")
        else:
            print(f"  {nid:5} Interface: {', '.join(n['nets'])}  ({', '.join(n['testpoints'])})")
    print("\nNachbarschaft (Gewicht = geteilte Netze):")
    for e in g["edges"]:
        nets = ", ".join(e["nets"][:6]) + (" …" if len(e["nets"]) > 6 else "")
        print(f"  {e['a']:6} — {e['b']:6}  {e['weight']:3}   {nets}")

    gd = g["galvanic"]
    print(f"\nGalvanische Domänen ({len(gd['domains'])}, isoliert={gd.get('isolated')}):")
    for d in gd["domains"]:
        print(f"  [{d['gnd']:12}] Blöcke {', '.join(d['blocks']) or '—'}  ({d['n_comps']} BT)")
    if gd["barriers"]:
        print("Barrieren (mit Evidenz):")
        for b in gd["barriers"]:
            print(f"  {b['refdes']:5} {b['type']:16} koppelt {b['klass']:8} "
                  f"{' ↔ '.join(b['between']) or '?':24} [{b['confidence']}] {b['reason']}")
    print("\nAnalyse-Befunde:")
    for f in gd.get("findings", []):
        print(f"  [{f['level']}/{f['confidence']}] {f['msg']}")


if __name__ == "__main__":
    edf = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else None
    g = build(edf)
    if out:
        json.dump(g, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    _print_table(g)
    if out:
        print(f"\n-> {out}")
