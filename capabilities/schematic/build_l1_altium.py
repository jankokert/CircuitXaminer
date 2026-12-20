"""
build_l1_altium.py - L1-Import aus einem Altium-Projekt (.PrjPCB).

Gegenstück zu build_l1_pulsonix.py / build_l1_edif.py: DASSELBE L1-Schema, damit
render_l1.py und die Checker unverändert laufen. Die Formatschicht ist
altium_schdoc.py (ein Blatt), die Projektschicht altium_prj.py (Hierarchie, Kanäle,
Varianten, Netznamen); hier liegt nur die Abbildung einer BLATTINSTANZ auf L1.

Eine L1-Seite je Blattinstanz: das Wurzelblatt heißt wie seine Datei („Thermostat“),
jedes Unterblatt `<Block>:<Datei>` („U_AFE:AFE“); ein mehrfach eingebundenes Blatt
(Kanal) ergibt je Kanal eine Seite mit eigenem Block („U_TEC_driver_1:TEC_driver“) und
RefDes nach dem Kanal-Format der .PrjPCB (R51_1).

Je Bauteil über die Pflichtfelder hinaus: `attrs` (alle Parameter), `value_attr`
(Parameter „Value“), `variants` (Varianten, in denen es NICHT bestückt ist) und `dnp`
nach der aktiven Variante; `symbol` = Library-Symbol (LibReference), `part` = das
Library-Bauteil (DesignItemId). Der Wert steht im Kommentar (`Comment`, oft ein
Verweis wie `=Value`), die Hersteller-MPN im Parameter, den die Konvention nennt
(`mpn_attr`).

Koordinaten: Altium-Einheit (10 mil) -> EDIF-Einheit (0,01 mil) x1000, dann auf die
kanonische L1-Einheit `UNIT_PT` (50 mil) wie in den anderen Importen, Y gespiegelt.
Nicht gerundet auf ein Raster: Blatteinträge liegen oft auf 50 mil zwischen den
100-mil-Pins, Rundung risse sie vom Draht.

Freie Grafik (Linien, Rechtecke, Texte ohne Bauteil) kommt nicht ins L1 - sie ist
Annotation, keine Leitung (Altium wird gelegentlich als Zeichenprogramm für ein ExBD
benutzt).

Aufruf: build_l1_altium.py <projekt.PrjPCB> <out_l1.json> [Seite|RefDes] [conventions.json]
"""
from __future__ import annotations

import json
import math
import sys
from collections import Counter, defaultdict

import altium_prj
import altium_schdoc as asch
import conventions
import potentials
from build_l1_edif import (UNIT_PT, apply_ex_marking, cardinal, detect_zero_wire_pin_connections,
                           refine_kind)
from rkm import parse_value, rkm_value

EDIF_PER_UNIT = 1000                   # EDIF-Einheiten (0,01 mil) je Altium-Einheit (10 mil)
_UNIT = {"R": "Ω", "C": "F", "L": "H", "OSC": "Hz"}
# Pfeilrichtung eines Power-Ports/Labels aus Orientation (0..3, Y oben) -> L1 (Y unten)
_ORIENT = {0: "right", 1: "up", 2: "left", 3: "down"}


def page_names(prj):
    return [i.page for i in prj.instances]


def top_page_names(prj):
    return {prj.root.page}


def _resolve_param(params, text, depth=0):
    """Altium-Verweis auflösen: Kommentar ``=Value`` -> Wert des Parameters ``Value``."""
    if text and text.startswith("=") and depth < 4:
        return _resolve_param(params, params.get(text[1:].strip()), depth + 1)
    return text


def _ex_value(params):
    raw = (params or {}).get("Ex")
    if raw:
        return (raw.split("=", 1)[1] if "=" in raw else raw).strip().lower()
    return None


def _value(params, kind):
    """(Anzeige, SI, RKM) aus dem Kommentar/Value. Nur die Einheit des Bauteils zählt;
    ein Ferrit mit 220R@100MHz bleibt beim Rohtext (Impedanz, keine Henry)."""
    disp = _resolve_param(params, params.get("Comment")) or params.get("Value")
    want = _UNIT.get(kind)
    if not disp or not want:
        return disp, None, disp
    si, u = parse_value(disp, want)
    if si is None or u != want:
        return disp, None, disp
    return disp, si, rkm_value(si, kind, disp)


def build(prj_path, page_sel=None, conv=None, prj=None):
    conv = conv or conventions.load()
    prj = prj or altium_prj.load(prj_path)
    inst = prj.by_page.get(page_sel) if page_sel else None
    if inst is None and page_sel:                      # RefDes gesucht -> dessen Blatt
        for i in prj.instances:
            if any(prj.comp_refdes(i, c) == page_sel or c["refdes"] == page_sel
                   for c in i.doc.components):
                inst = i
                break
    inst = inst or prj.root
    k = prj.instance_index[id(inst)]
    doc = inst.doc
    groups = prj.groups[k]

    # --- Gruppe je Objekt (Rückwärtsindex)
    grp_of = {}
    for g, grp in enumerate(groups):
        for f in ("pins", "labels", "power", "ports", "wires"):
            for i in grp[f]:
                grp_of[(f, i)] = g

    def net_of(field, idx):
        g = grp_of.get((field, idx))
        return prj.group_net.get((k, g)) if g is not None else None

    # --- Koordinaten: Ursprung auf die L1-Einheit gerastet, damit Rasterpunkte ganz bleiben
    pts = [p for w in doc.wires for p in w["points"]] + [p["tip"] for p in doc.pins]
    pts += [pp["pos"] for pp in doc.power_ports] + [e for po in doc.ports for e in po["ends"]]
    xs = [p[0] * EDIF_PER_UNIT for p in pts] or [0]
    ys = [p[1] * EDIF_PER_UNIT for p in pts] or [0]
    ox = math.floor(min(xs) / UNIT_PT) * UNIT_PT
    oy = math.floor(min(ys) / UNIT_PT) * UNIT_PT

    def G(pt):
        return [round((pt[0] * EDIF_PER_UNIT - ox) / UNIT_PT, 4),
                round(-(pt[1] * EDIF_PER_UNIT - oy) / UNIT_PT, 4)]

    def bbox(points):
        if not points:
            return None
        gs = [G(p) for p in points]
        return [min(p[0] for p in gs), min(p[1] for p in gs),
                max(p[0] for p in gs), max(p[1] for p in gs)]

    style_findings = [dict(f) for f in prj.findings if f.get("page") in (None, inst.page)]
    for what, n in sorted(doc.unsupported.items()):
        style_findings.append({
            "kind": "altium_unsupported",
            "issue": f"{what} x{n} auf {doc.name}: vom Altium-Import noch nicht verbunden",
            "hint": "Busse/Harnesses werden noch nicht aufgelöst - Verbindungen darüber "
                    "fehlen im Netzmodell."})

    # --- Kanal (wiederholtes Blatt): Vorlage + Kennung, s. l1-schematic-schema.md
    channel = None
    if inst.channels:
        label = "".join(altium_prj.channel_name(prj.channel_format, "", ch, inst.block or "")
                        for ch in inst.channels).strip("_") or str(inst.channels[-1])
        channel = {"template": doc.name, "label": label, "index": inst.channels[-1],
                   "block": inst.block}

    # --- Bauteile
    pins_by_owner = defaultdict(list)
    for p in doc.pins:
        pins_by_owner[p["owner_index"]].append(p)
    hidden_net = dict(prj.hidden_pins.get(k, ()))
    components, test_points = [], []
    pin_node = {}                                      # Pin-Index -> Netzknoten
    for c in doc.components:
        params = c["params"]
        part = c["design_item_id"] or c["lib_ref"]
        if conv.is_ignored(part) or conv.is_ignored(c["lib_ref"]):
            continue
        des = c["refdes"] or f"?{c['index']}"
        base = prj.refdes(inst, des)
        refdes = prj.comp_refdes(inst, c)
        gate = prj.gate_of(c)
        ps = pins_by_owner.get(c["index"], [])
        pins = []
        for p in ps:
            name = asch.pin_label(p["name"])
            pins.append({"pin": p["designator"], "grid": G(p["tip"]),
                         "role": conv.pin_role(asch.plain_name(p["name"])), "pin_name": name})
            pin_node[p["index"]] = {"refdes": refdes, "pin": p["designator"], "pin_name": name}
        kind = refine_kind(part, conv.kind_of(base, part))
        if kind == "TESTPOINT" and len(ps) == 1:      # Testpunkt: kein Bauteil, ein Punkt am Netz
            p = ps[0]
            test_points.append({"refdes": refdes, "net": net_of("pins", p["index"]),
                                "pos_grid": G(p["tip"]), "ex": _ex_value(params)})
            pin_node.pop(p["index"], None)
            continue
        net_tie = conv.is_net_tie(c["lib_ref"]) or conv.is_net_tie(part)
        if net_tie:
            kind = "NETTIE"
        disp, si_val, rkm = _value(params, kind)
        excluded = prj.excluded_variants(inst, c)
        comp = {
            "refdes": refdes, "refdes_base": base, "kind": kind, "part": part,
            **conv.split_part(part),
            "value_display": disp, "value_si": si_val, "value_rkm": rkm,
            "mpn_override": conv.mpn_override(part) or conv.mpn_from(params),
            "article_no": conv.erp_number(params),
            "bbox_grid": bbox(doc.outline(c) + [p["tip"] for p in ps]
                              or [(c["x"], c["y"])]),
            "pins": conv.fill_pin_roles(part, pins),
            "ex": _ex_value(params),
            "device_subtype": (conv.subtype_of(c["lib_ref"], pins, kind)
                               or conv.subtype_of(part, pins, kind)),
            "jumper_closed": (conv.jumper_closed(c["lib_ref"], pins)
                              or conv.jumper_closed(part, pins)),
            "description": c["description"],
            # über das EDIF hinaus (aus dem Original):
            "value_attr": params.get("Value"),
            "attrs": params,
            "variants": excluded,
            "dnp": prj.not_fitted(inst, c),
            "symbol": c["lib_ref"], "gate": gate,
        }
        if net_tie:
            comp["net_tie"] = True
        if channel:                                    # Bauteil eines wiederholten Blatts
            comp["channel"] = channel["label"]
            comp["refdes_tpl"] = des + (gate or "")    # U7 / U9A, wie in der Vorlage
            comp["refdes_base_tpl"] = des
        components.append(comp)

    # --- Blocksymbole (Unterblatt-Container): Pins = Blatteinträge
    child_of = {ch.symbol["index"]: ch for ch in inst.children}
    for s in doc.sheet_symbols:
        ch = child_of.get(s["index"])
        if ch is None:
            continue
        x0, y0, x1, y1 = s["box"]
        pins = [{"pin": asch.plain_name(e["name"]), "grid": G(e["pos"]), "role": None,
                 "pin_name": asch.plain_name(e["name"])} for e in s["entries"]]
        components.append({
            "refdes": ch.block, "refdes_base": ch.block, "kind": conv.kind_of(ch.block),
            "part": ch.doc.name, "value_display": None, "value_si": None, "value_rkm": None,
            "mpn_override": None, "article_no": None,
            "bbox_grid": bbox([(x0, y0), (x1, y1)] + [e["pos"] for e in s["entries"]]),
            "pins": pins, "ex": None, "device_subtype": None, "sheet_block": True})

    # --- Netze + Leitungen
    by_name = {}
    wire_pts = {w["index"]: w["points"] for w in doc.wires}
    wires, wire_net = [], []
    for g, grp in enumerate(groups):
        name = prj.group_net.get((k, g))
        nodes = [pin_node[i] for i in grp["pins"] if i in pin_node]
        for wi in grp["wires"]:
            p = [G(q) for q in wire_pts[wi]]
            for a, b in zip(p, p[1:]):
                if a != b:
                    wires.append([a, b]); wire_net.append(name)
        if name is None or not (nodes or grp["wires"]):
            continue
        net = by_name.setdefault(name, {"name": name, "is_port": False, "external_refs": [],
                                        "nodes": []})
        if prj.name_template.get(name):
            net["name_tpl"] = prj.name_template[name]  # Name in der Blatt-Vorlage
        net["nodes"] += nodes
        net["is_port"] = net["is_port"] or bool(grp["ports"] or grp["entries"] or grp["power"])
    for pi, nm in hidden_net.items():                  # versteckte Pins: Netz ohne Geometrie
        if pi in pin_node and nm:
            by_name.setdefault(nm, {"name": nm, "is_port": True, "external_refs": [],
                                    "nodes": []})["nodes"].append(pin_node[pi])
    nets = list(by_name.values())

    # --- Power-Ports, Ports, Net-Labels
    signal_refs, net_flags = [], []
    for pp in doc.power_ports:
        name = net_of("power", pp["index"]) or asch.plain_name(pp["text"])
        if not name:
            continue
        # Ein Altium-Power-Port ist ein globales Netzsymbol; nur die Masse-FORMEN
        # (Power/Signal Ground, Earth) sagen „Masse“. Ein Balken/Kreis mit „GND“ trägt die
        # Rolle nur im Namen -> zentrale Namensregel der Potential-Tabelle.
        gnd = pp["gnd"] or potentials.name_suggests_ground(name)
        pos = G(pp["pos"])
        signal_refs.append({"name": name, "pos_grid": pos, "kind": "gnd" if gnd else "power",
                            "orient": _ORIENT.get(pp["orientation"] & 3, "up"),
                            "bidirectional": False, "ex": None,
                            "symbol": pp["style_name"], "port": None})
        net_flags.append({"name": name, "pos_grid": pos})
    wired = Counter(tuple(G(q)) for w in doc.wires for q in w["points"])
    for po in doc.ports:
        name = net_of("ports", po["index"]) or asch.plain_name(po["name"])
        if not name:
            continue
        a, b = po["ends"]
        anchor, other = (b, a) if wired[tuple(G(b))] and not wired[tuple(G(a))] else (a, b)
        pos, opos = G(anchor), G(other)
        signal_refs.append({"name": name, "pos_grid": pos, "kind": "signal",
                            "orient": cardinal(opos[0] - pos[0], opos[1] - pos[1]),
                            "bidirectional": po["io_type"] == 3, "ex": None,
                            "symbol": "port", "port": asch.plain_name(po["name"])})
        net_flags.append({"name": name, "pos_grid": pos})
    net_labels = [{"name": net_of("labels", nl["index"]) or asch.plain_name(nl["text"]),
                   "text": asch.plain_name(nl["text"]), "pos_grid": G(nl["pos"]),
                   "orient": "v" if nl["orientation"] & 1 else "h"}
                  for nl in doc.net_labels if nl["text"]]

    # --- Junctions: explizite (Altium) + Leitungsendpunkte (render_l1 filtert >=3 Richtungen)
    endpt = Counter()
    for a, b in wires:
        endpt[tuple(a)] += 1; endpt[tuple(b)] += 1
    junctions = {tuple(G(j)) for j in doc.junctions} | {p for p, n in endpt.items() if n >= 2}

    for c in components:
        c["ex_marked"] = False                         # Altium: keine grafische Ex-Kennzeichnung
    result = {
        "block": inst.page,
        "level": "L1 (Altium-Projekt, Konnektivität + Geometrie, kanonische Rastereinheiten)",
        "sources": {"altium": prj.path, "sheet": doc.path, "page": inst.page,
                    "free_graphics_ignored": doc.free_graphics},
        "raster": {"pitch_pt": UNIT_PT, "pitch_mil": None, "origin_pt": [ox, oy],
                   "unit_pt": UNIT_PT},
        "consistency": {"verdict": "OK (Altium-Original ist Ground Truth)"},
        "variant": {"current": prj.variant, "all": list(prj.variants)},
        "channel": channel,
        "naming": {"gate_sep": "", "conn_pin_sep": "."},   # Altium: LD1A, Stecker-Pin X1.1
        "style_findings": style_findings,
        "components": components,
        "nets": nets,
        "wires_net": wire_net,
        "net_flags": net_flags,
        "net_labels": net_labels,
        "signal_refs": signal_refs,
        "test_points": test_points,
        "groups_grid": [],
        "buses": [],
        "bus_taps": [],
        "wires_grid": wires,
        "off_grid_wires_grid": [],
        "junctions_grid": [list(p) for p in sorted(junctions)],
        "ex_circles_pt": [],
        "ex_circles_grid": [],
        "ex_markers": {"label": None, "n_circles": 0, "n_components": 0, "styles": {},
                       "unmatched": []},
    }
    apply_ex_marking(result)
    result["zero_wire_pin_connections"] = detect_zero_wire_pin_connections(result)
    return result


def main(argv):
    if len(argv) < 2:
        sys.stderr.write(__doc__)
        return 2
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    path, out = argv[0], argv[1]
    sel = argv[2] if len(argv) > 2 else None
    conv = conventions.load(argv[3]) if len(argv) > 3 else None
    l1 = build(path, sel, conv)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(l1, fh, ensure_ascii=False, indent=1)
    print(f"Altium-Import Seite '{l1['block']}': {len(l1['components'])} Bauteile, "
          f"{len(l1['nets'])} Netze, {len(l1['wires_grid'])} Leitungen, "
          f"{len(l1['signal_refs'])} Power-Ports/Ports, {len(l1['test_points'])} Testpunkte, "
          f"{sum(1 for c in l1['components'] if c.get('dnp'))} unbestückt, "
          f"{len(l1['style_findings'])} Befunde -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
