"""
query.py - Schaltplan befragen: Blätter, Bauteile, Pins, Netze, Blattgrenzen, Pin-Mux.

Für Einmal-Fragen (Pin-Mapping eines Eval-Boards, „was hängt an Netz X“, „welche
Alternativfunktionen hat PE2“), die keinen eigenen Checker lohnen. Rechnet nichts und
prüft nichts — es liest das Netzmodell (`netmodel.build`) und die Blatt-L1 und gibt sie
lesbar aus. Kein Wegwerf-Skript mehr je Frage.

Quelle (erstes Argument der Schaltplan-Befehle):
  <xaminer-Ordner>   lädt den Import-Cache des Runners; ist er veraltet oder fehlt er,
                     wird der Schaltplan des Projekts (inputs.schematic, CAD-System
                     aus inputs.cad_type) im Speicher importiert (der Cache bleibt
                     unangetastet)
  <datei.sch|.edf>   importiert die Datei im Speicher (alle Blätter, Standard-Konvention;
                     Typ aus der Endung: .sch = Pulsonix, .edf = EDIF)

Aufruf:
  query.py sheets  <quelle>                    Blätter, Bauteilzahl, Pins der Blocksymbole
  query.py parts   <quelle> [--sheet B4] [--kind IC] [--part REGEX] [--min-pins N]
  query.py pins    <quelle> <RefDes>           Pin, Pin-Name, Netz, Gegenstellen
                                               (X18 fasst die Gatter X18A, X18B, … zusammen)
  query.py net     <quelle> <Netz|Muster>      Knoten eines Netzes über alle Blätter (* ? erlaubt)
  query.py cross   <quelle> [--sheet B4]       Netze über Blattgrenzen
  query.py pinmux  <familie> <Pin|Signal> [--mpn STM32H573AII3Q]
                                               Alternativfunktionen eines Pins bzw. Pins
                                               eines Signals (knowledge/pinmux/<familie>.json);
                                               mit --mpn die Pin-Nummer im bestellten Gehäuse
                                               (Bonding aus dem Factsheet)
Jeder Befehl: --json gibt die Daten maschinenlesbar aus.
"""
import argparse
import fnmatch
import json
import os
import re
import sys

import paths                                             # setzt die Suchpfade (erster App-Import)
import check_project
import conventions
import netmodel
import pinmux
import project_file
from refsort import refdes_key, sort_refs


# ---------------------------------------------------------------- Quelle laden
def load(source):
    """Quelle -> (model, sheets, herkunft). model = netmodel.build-Form (components,
    nets, blocks), sheets = {Blattname: L1}."""
    if os.path.isdir(source) and project_file.has_project(source):
        proj = check_project.load_project(source)
        if not check_project.needs_rebuild(source):
            cached = check_project._load_cached_import(source, proj["project"])
            if cached and cached["model"]:
                return cached["model"], cached["sheets"], f"Cache {proj['project']}"
        conv = conventions.load(proj["manifest"].get("conventions"))
        import connector_groups                        # Stecker aus Einzel-Pins wie im Lauf
        groups = proj["manifest"].get("connector_groups")
        model = netmodel.build(proj["schematic"], conv,
                               on_sheets=lambda sh: connector_groups.apply(sh, groups))
        return model, model.pop("_sheets"), f"{proj['schematic']} (Cache veraltet, im Speicher)"
    if os.path.isfile(source):
        model = netmodel.build(source)
        return model, model.pop("_sheets"), f"{source} (im Speicher)"
    sys.exit(f"Quelle nicht gefunden: {source} (xaminer-Ordner mit project.cix, .sch oder .edf)")


def pin_key(pin):
    """Natürliche Sortierung von Pin-Nummern/-Bällen: 2 < 10, A2 < A10."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(pin))]


def net_index(model):
    """(RefDes, Pin) -> Netz und Netz -> Knoten."""
    by_pin, by_net = {}, {}
    for n in model["nets"]:
        by_net[n["name"]] = n
        for nd in n["nodes"]:
            by_pin[(nd["refdes"], str(nd.get("pin")))] = n["name"]
    return by_pin, by_net


def sheet_short(name):
    return netmodel.block_of_page(name)


# ---------------------------------------------------------------- Befehle
def cmd_sheets(model, sheets, a):
    rows = []
    for pn, l1 in sheets.items():
        rows.append({"sheet": pn, "block": sheet_short(pn), "n_components": len(l1["components"]),
                     "block_symbols": [{"refdes": c["refdes"], "part": c.get("part"),
                                        "pins": [p.get("pin_name") for p in c["pins"]]}
                                       for c in l1["components"] if c.get("sheet_block")]})
    rows.sort(key=lambda r: refdes_key(r["block"]))
    if a.json:
        return rows
    for r in rows:
        print(f"{r['block']:6} {r['sheet']:14} {r['n_components']:4} Bauteile")
        for b in r["block_symbols"]:
            print(f"    {b['refdes']} {b['part']}: {', '.join(p or '' for p in b['pins'])}")


def cmd_parts(model, sheets, a):
    rx = re.compile(a.part, re.I) if a.part else None
    rows = []
    for pn, l1 in sheets.items():
        if a.sheet and sheet_short(pn) != a.sheet and pn != a.sheet:
            continue
        for c in l1["components"]:
            if c.get("sheet_block") or (a.kind and c["kind"] != a.kind.upper()):
                continue
            if (rx and not rx.search(c.get("part") or "")) or len(c["pins"]) < a.min_pins:
                continue
            rows.append({"refdes": c["refdes"], "kind": c["kind"], "part": c.get("part"),
                         "value": c.get("value_display"), "sheet": sheet_short(pn),
                         "n_pins": len(c["pins"])})
    rows.sort(key=lambda r: refdes_key(r["refdes"]))
    if a.json:
        return rows
    for r in rows:
        print(f"{r['refdes']:8} {r['sheet']:5} {r['kind']:7} {r['n_pins']:4} Pins  {r['part']}")
    print(f"{len(rows)} Bauteile")


def cmd_pins(model, sheets, a):
    by_pin, by_net = net_index(model)
    comps = [(pn, c) for pn, l1 in sheets.items() for c in l1["components"]
             if c["refdes"] == a.refdes]
    if not comps:                                       # X18 -> alle Gatter X18.1 …
        comps = [(pn, c) for pn, l1 in sheets.items() for c in l1["components"]
                 if c["refdes_base"] == a.refdes]
    if not comps:
        sys.exit(f"Bauteil {a.refdes} nicht gefunden")
    rows, seen = [], set()
    for pn, c in comps:
        for p in c["pins"]:
            key = (c["refdes"], str(p["pin"]))
            if key in seen:
                continue
            seen.add(key)
            net = by_pin.get(key)
            peers = [f"{nd['refdes']}.{nd.get('pin_name') or nd.get('pin')}"
                     for nd in (by_net[net]["nodes"] if net else [])
                     if nd["refdes"] not in {x[1]["refdes"] for x in comps}]
            rows.append({"pin": str(p["pin"]), "pin_name": p.get("pin_name"), "gate": c["refdes"],
                         "net": net, "sheets": by_net[net]["sheets"] if net else [pn],
                         "peers": sort_refs(peers)})
    rows.sort(key=lambda r: pin_key(r["pin"]))
    if a.json:
        return rows
    c0 = comps[0][1]
    print(f"{a.refdes}  {c0['kind']}  {c0.get('part')}  ({len(comps)} Symbol/Gatter, {len(rows)} Pins)")
    for r in rows:
        name = r["pin_name"] if r["pin_name"] != r["pin"] else ""
        gate_s = r["gate"] if len(comps) > 1 else ""
        print(f"  {r['pin']:>5} {name:18} {gate_s:7} {r['net'] or '—':22} "
              f"{', '.join(r['peers'][:8])}{' …' if len(r['peers']) > 8 else ''}")
    bare = [c["refdes"] for _, c in comps if not c["pins"]]
    if bare:                                               # Gatter ohne Leitung: keine Pin-Geometrie
        print(f"  {len(bare)} Gatter ohne Anschluss: {', '.join(sort_refs(bare)[:12])}"
              f"{' …' if len(bare) > 12 else ''}")


def cmd_net(model, sheets, a):
    pat = a.net
    nets = [n for n in model["nets"]
            if (fnmatch.fnmatchcase(n["name"], pat) if any(ch in pat for ch in "*?[") else n["name"] == pat)]
    if not nets:
        sys.exit(f"Netz {pat} nicht gefunden")
    if a.json:
        return nets
    for n in nets:
        print(f"{n['name']}  ({', '.join(sheet_short(s) for s in n['sheets'])}, {len(n['nodes'])} Knoten)")
        for nd in sorted(n["nodes"], key=lambda d: (refdes_key(d["refdes"]), pin_key(d.get("pin")))):
            name = nd.get("pin_name") if nd.get("pin_name") != nd.get("pin") else ""
            print(f"    {nd['refdes']:8} {str(nd.get('pin')):>5} {name or '':18} {sheet_short(nd['sheet'])}")


def cmd_cross(model, sheets, a):
    rows = [n for n in model["nets"] if n.get("is_cross_sheet")
            and (not a.sheet or any(sheet_short(s) == a.sheet or s == a.sheet for s in n["sheets"]))]
    if a.json:
        return [{"name": n["name"], "sheets": n["sheets"], "n_nodes": n["n_nodes"]} for n in rows]
    for n in rows:
        print(f"{n['name']:28} {', '.join(sheet_short(s) for s in n['sheets'])}")
    print(f"{len(rows)} Netze über Blattgrenzen")


def bonding_by_port(mpn):
    """{kanonischer Port: Pin-Nummer} im Gehäuse der Bestellnummer, aus dem Bonding des
    Factsheets (`pins[].pin_numbers`). Ohne passendes Factsheet bzw. Bonding: Abbruch."""
    import checklib
    import part_pattern
    import project_probe
    hit = part_pattern.best_factsheet(project_probe.factsheet_index(paths.FACTSHEETS),
                                      [("MPN", mpn)])
    if not hit:
        sys.exit(f"{mpn}: kein Factsheet mit passendem Bestellschlüssel")
    fs, m, _cand = hit
    full = checklib.load_factsheet(os.path.join(paths.FACTSHEETS, fs["file"])) or {}
    bond = part_pattern.bonding(fs["part_number"], full.get("pins"), m["options"])
    if not bond:
        sys.exit(f"{mpn}: Factsheet {fs['file']} nennt kein Bonding für dieses Gehäuse")
    return {pinmux.canon_port(p["name"]): num for num, p in bond[1].items()
            if pinmux.canon_port(p.get("name"))}


def cmd_pinmux(a):
    path = os.path.join(paths.KNOWLEDGE, "pinmux", f"{a.family.lower()}.json")
    if not os.path.isfile(path):
        have = sorted(f[:-5] for f in os.listdir(os.path.dirname(path)) if f.endswith(".json"))
        sys.exit(f"Keine Mux-Tabelle {a.family} (vorhanden: {', '.join(have)})")
    with open(path, encoding="utf-8") as fh:
        mux = json.load(fh)
    ball = bonding_by_port(a.mpn) if a.mpn else {}
    q = a.query.upper()
    if q in mux["pins"]:                                   # Pin -> Funktionen
        p = mux["pins"][q]
        rows = [{"pin": q, "ball": ball.get(pinmux.canon_port(q)), "signal": f["signal"], "mux": f["mux"]}
                for f in p["functions"]]
    else:                                                  # Signal(teil) -> Pins
        rows = [{"pin": pn, "ball": ball.get(pinmux.canon_port(pn)), "signal": f["signal"], "mux": f["mux"]}
                for pn, p in mux["pins"].items() for f in p["functions"] if q in f["signal"].upper()]
        rows += [{"pin": ff["port"], "ball": ball.get(pinmux.canon_port(ff["port"])), "signal": ff["signal"], "mux": "fest"}
                 for ff in mux.get("fixed_functions", []) if q in ff["signal"].upper()]
        rows.sort(key=lambda r: (r["signal"], pin_key(r["pin"])))
    if a.json:
        return rows
    if not rows:
        sys.exit(f"{a.query}: kein Pin und kein Signal in {mux.get('family')}")
    for r in rows:
        b = f"[{r['ball']}]" if r["ball"] else ""
        print(f"  {r['pin']:6} {b:7} {r['mux']:4} {r['signal']}")
    if a.mpn and q in mux["pins"] and not ball.get(pinmux.canon_port(q)):
        print(f"  Hinweis: {q} ist im Gehäuse von {a.mpn} nicht herausgeführt")


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="query.py", description=__doc__.split("\n\n")[1],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, help_):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--json", action="store_true", help="maschinenlesbar ausgeben")
        return sp

    s = add("sheets", "Blätter und Blocksymbole"); s.add_argument("source")
    s = add("parts", "Bauteile filtern"); s.add_argument("source")
    s.add_argument("--sheet"); s.add_argument("--kind"); s.add_argument("--part")
    s.add_argument("--min-pins", type=int, default=0)
    s = add("pins", "Pins eines Bauteils mit Netz"); s.add_argument("source"); s.add_argument("refdes")
    s = add("net", "Knoten eines Netzes"); s.add_argument("source"); s.add_argument("net")
    s = add("cross", "Netze über Blattgrenzen"); s.add_argument("source"); s.add_argument("--sheet")
    s = add("pinmux", "Alternativfunktionen aus knowledge/pinmux")
    s.add_argument("family"); s.add_argument("query")
    s.add_argument("--mpn", help="Bestellnummer: Pin-Nummer im bestellten Gehäuse (Factsheet)")
    a = ap.parse_args(argv)

    if a.cmd == "pinmux":
        out = cmd_pinmux(a)
    else:
        model, sheets, origin = load(a.source)
        if not a.json:
            print(f"# Quelle: {origin}")
        out = globals()[f"cmd_{a.cmd}"](model, sheets, a)
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1, default=sorted))


if __name__ == "__main__":
    main()
