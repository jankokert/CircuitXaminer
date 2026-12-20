"""
build_l1_kicad.py - L1-Import aus einem KiCad-Projekt (.kicad_pro / .kicad_sch).

Gegenstück zu build_l1_altium.py: DASSELBE L1-Schema, damit render_l1.py und die
Checker unverändert laufen. Die Formatschicht ist kicad_sch.py (ein Blatt), die
Projektschicht kicad_prj.py (Hierarchie, Referenzen, Konnektivität, Netznamen); hier
liegt nur die Abbildung einer BLATTINSTANZ auf L1.

Eine L1-Seite je Blattinstanz: das Wurzelblatt heißt wie seine Datei
(„ESP32-EVB_Rev_L“), jedes Unterblatt `<Blattpfad>:<Datei>` („Power:power“).

Je Bauteil: `refdes` mit Einheitenbuchstaben bei mehrteiligen Symbolen (U1A),
`refdes_base` = Referenz; `part` = Bibliothekssymbol (`lib_id`), Wert aus dem Feld
`Value`, `attrs` = alle Felder, `dnp`/`in_bom`/`on_board` aus den Merkmalen der
Instanz. Power-Symbole und PWR_FLAG sind keine Bauteile: Power-Symbole werden
`signal_refs`/`net_flags` mit ihrem Netznamen. Pins an einem No-Connect-Marker tragen
`no_connect: true`.

Netznamen: der KiCad-Name ohne das führende „/“ des Wurzelblatts („BUT1“,
„Sub/SDA“, „+3.3V“, „Net-(R1-Pad1)“); `kicad_name` behält den Originalnamen.

Koordinaten: mm -> EDIF-Einheit (0,01 mil), dann auf die kanonische L1-Einheit
`UNIT_PT` (50 mil = 1,27 mm) wie in den anderen Importen; Y zeigt schon nach unten.

Freie Grafik (Texte, Linien, Bilder) kommt nicht ins L1 — Annotation, keine Leitung.

Aufruf: build_l1_kicad.py <projekt.kicad_pro|.kicad_sch> <out_l1.json> [Seite|RefDes] [conventions.json]
"""
from __future__ import annotations

import json
import math
import sys
from collections import Counter, defaultdict

import conventions
import kicad_prj
import kicad_sch as K
import potentials
from build_l1_edif import (UNIT_PT, apply_ex_marking, cardinal, detect_zero_wire_pin_connections,
                           refine_kind)
from refsort import refdes_key
from rkm import parse_value, rkm_value

EDIF_PER_MM = 1 / 0.000254                 # EDIF-Einheit = 0,01 mil
_UNIT = {"R": "Ω", "C": "F", "L": "H", "OSC": "Hz"}
# Label-Winkel (Text läuft vom Anker weg) -> Richtung des Pfeils zum Draht
_LABEL_ORIENT = {0: "left", 90: "down", 180: "right", 270: "up"}


def page_names(prj):
    return [i.page_name for i in prj.instances]


def top_page_names(prj):
    return {prj.root.page_name}


def l1_net_name(kicad_name):
    """KiCad-Netzname -> L1: ohne das führende „/“ des Wurzelblatts."""
    return kicad_name[1:] if kicad_name.startswith("/") else kicad_name


def _value(text, kind):
    """(Anzeige, SI, RKM) aus dem Feld Value. Nur die Einheit des Bauteils zählt."""
    want = _UNIT.get(kind)
    if not text or not want:
        return text or None, None, text or None
    si, u = parse_value(text, want)
    if si is None or u != want:
        return text, None, text
    return text, si, rkm_value(si, kind, text)


def _attrs(sym):
    """Felder der Instanz; ohne KiCad-interne (ki_…) und Simulator-Felder (Sim.…), die
    sich zwischen KiCad-Versionen ändern, ohne dass sich die Schaltung ändert."""
    return {k: v["value"] for k, v in sym["props"].items()
            if not k.startswith(("ki_", "Sim.")) and v["value"] not in (None, "")}


def build(path, page_sel=None, conv=None, prj=None):
    conv = conv or conventions.load()
    prj = prj or kicad_prj.load(path)
    inst = next((i for i in prj.instances if i.page_name == page_sel), None) if page_sel else None
    if inst is None and page_sel:                      # RefDes gesucht -> dessen Blatt
        for i in prj.instances:
            if any(prj.reference(i, s)[0] == page_sel for s in i.sheet.symbols):
                inst = i
                break
    inst = inst or prj.root
    ii = prj.instances.index(inst)
    sh = inst.sheet

    # --- Netz je Knoten dieser Seite
    net_of = prj.net_of()                              # Knoten-ID -> Netz
    spans = {l1_net_name(n["kicad_name"]): len({nid[1] for nid in n["ids"]})
             for n in prj.netlist()}                   # Netzname -> Anzahl Seiten

    # --- Koordinaten: Ursprung auf die L1-Einheit gerastet
    pts = [p for w in sh.wires for p in w] + [p["pos"] for s in sh.symbols for p in s["pins"]]
    pts += [lb["pos"] for lb in sh.labels]
    xs = [p[0] * EDIF_PER_MM for p in pts] or [0]
    ys = [p[1] * EDIF_PER_MM for p in pts] or [0]
    ox = math.floor(min(xs) / UNIT_PT) * UNIT_PT
    oy = math.floor(min(ys) / UNIT_PT) * UNIT_PT

    def G(pt):
        return [round((pt[0] * EDIF_PER_MM - ox) / UNIT_PT, 4),
                round((pt[1] * EDIF_PER_MM - oy) / UNIT_PT, 4)]

    def bbox(points):
        if not points:
            return None
        gs = [G(p) for p in points]
        return [min(p[0] for p in gs), min(p[1] for p in gs),
                max(p[0] for p in gs), max(p[1] for p in gs)]

    def text_pos(prop, sym):
        """Beschriftung eines Feldes wie in KiCad (L1 `labels`), None wenn verborgen."""
        t = K.field_text(prop, sym)
        if not t:
            return None
        pos, vertical, h, v, size = t
        return {"pos": G(pos), "vertical": vertical, "anchor": h, "valign": v,
                "size": round(size * EDIF_PER_MM / UNIT_PT, 3)}

    style_findings = [dict(f) for f in prj.findings if f.get("page") in (None, inst.page_name)]
    if sh.buses or sh.bus_entries:
        style_findings.append({
            "kind": "kicad_unsupported",
            "issue": f"Busse x{len(sh.buses)} auf {sh.name}: vom KiCad-Import noch nicht aufgelöst",
            "hint": "Verbindungen über Busse fehlen im Netzmodell (Plan K3)."})
    nc_pts = {K.q(*p) for p in sh.no_connects}

    # --- Bauteile
    components, test_points = [], []
    pin_node = {}                                      # Knoten-ID -> Netzknoten
    hidden_pins = []
    for si, s in enumerate(sh.symbols):
        ref, unit = prj.reference(inst, s)
        if s["power"] or not ref or ref.startswith("#"):
            continue
        part = s["lib_id"]
        if conv.is_ignored(part) or conv.is_ignored(s["value"]):
            continue
        gate = K.unit_letter(unit) if s["units"] > 1 else None
        refdes = ref + (gate or "")
        pins = []
        # Pins in natürlicher Reihenfolge der Nummer, bei gleicher Nummer (Schirm, mehrfache
        # Kontakte) nach Lage: die Datei ordnet je KiCad-Version anders
        order = sorted(range(len(s["pins"])), key=lambda i: (refdes_key(s["pins"][i]["number"]),
                                                             s["pins"][i]["pos"]))
        for pi in order:
            p = s["pins"][pi]
            name = "" if p["name"] == "~" else p["name"]
            pd = {"pin": p["number"], "grid": G(p["pos"]), "role": conv.pin_role(name),
                  "pin_name": name}
            if K.q(*p["pos"]) in nc_pts:
                pd["no_connect"] = True
            if p["hidden"] and p["type"] == "power_in":
                pd["hidden"] = True
                hidden_pins.append(f"{refdes}.{p['number']} ({name})")
            pins.append(pd)
            pin_node[("p", ii, si, pi)] = {"refdes": refdes, "pin": p["number"], "pin_name": name}
        kind = refine_kind(part, conv.kind_of(ref, part))
        attrs = _attrs(s)
        if kind == "TESTPOINT" and len(s["pins"]) == 1:
            nid = ("p", ii, si, 0)
            n = net_of(nid)
            test_points.append({"refdes": refdes, "net": l1_net_name(n["kicad_name"]) if n else None,
                                "pos_grid": G(s["pins"][0]["pos"]), "ex": None})
            pin_node.pop(nid, None)
            continue
        net_tie = conv.is_net_tie(part) or conv.is_net_tie(s["value"])
        if net_tie:
            kind = "NETTIE"
        # unbestückt laut Merkmal (dnp) oder laut Wert-Kennzeichnung der Konvention (NA(…))
        dnp_mark, value = conv.dnp_value(s["value"])
        disp, si_val, rkm = _value(value, kind)
        lib_desc = (s["props"].get("Description") or {}).get("value")
        comp = {
            "refdes": refdes, "refdes_base": ref, "kind": kind, "part": part,
            **conv.split_part(part),
            "value_display": disp, "value_si": si_val, "value_rkm": rkm,
            "mpn_override": conv.mpn_override(part) or conv.mpn_from(attrs),
            "article_no": conv.erp_number(attrs),
            "bbox_grid": bbox(s["outline"] + [p["pos"] for p in s["pins"]] or [(s["x"], s["y"])]),
            "pins": conv.fill_pin_roles(part, pins),
            "ex": None,
            "device_subtype": conv.subtype_of(part, pins, kind),
            "jumper_closed": conv.jumper_closed(part, pins),
            "description": lib_desc or None,
            # über das EDIF hinaus (aus dem Original):
            "value_attr": s["value"],
            "attrs": attrs,
            "dnp": bool(s["dnp"] or dnp_mark),
            "in_bom": s["in_bom"], "on_board": s["on_board"],
            "symbol": s["lib_id"], "gate": gate,
            "footprint": (s["props"].get("Footprint") or {}).get("value") or None,
            "labels": {"refdes": text_pos(s["props"].get("Reference"), s),
                       "value": text_pos(s["props"].get("Value"), s)},
        }
        if net_tie:
            comp["net_tie"] = True
        components.append(comp)
    if hidden_pins:
        style_findings.append({
            "kind": "kicad_hidden_power_pin",
            "issue": f"versteckte Versorgungs-Pins auf {sh.name}: {', '.join(hidden_pins[:12])}"
                     + (" …" if len(hidden_pins) > 12 else ""),
            "hint": "Sie verbinden unsichtbar über ihren Pin-Namen; besser sichtbar ins Symbol."})

    # --- Blocksymbole (Unterblätter): Pins = Blattpins
    for ch in inst.children:
        sn = ch.sheet_node
        (x, y), (w, h) = sn["pos"], sn["size"]
        pins = [{"pin": sp["name"], "grid": G(sp["pos"]), "role": None, "pin_name": sp["name"]}
                for sp in sn["pins"]]
        components.append({
            "refdes": sn["name"], "refdes_base": sn["name"], "kind": conv.kind_of(sn["name"]),
            "part": ch.sheet.name, "value_display": None, "value_si": None, "value_rkm": None,
            "mpn_override": None, "article_no": None,
            "bbox_grid": bbox([(x, y), (x + w, y + h)]),
            "pins": pins, "ex": None, "device_subtype": None, "sheet_block": True})

    # --- Netze dieser Seite
    by_name = {}
    for nid, node in pin_node.items():
        n = net_of(nid)
        if n is None:
            continue
        name = l1_net_name(n["kicad_name"])
        net = by_name.setdefault(name, {"name": name, "kicad_name": n["kicad_name"],
                                        "is_port": spans.get(name, 1) > 1, "external_refs": [],
                                        "nodes": []})
        net["nodes"].append(node)
    for lb_i, lb in enumerate(sh.labels):              # Port: globales/hierarchisches Label
        n = net_of(("l", ii, lb_i))
        if n and lb["kind"] in ("global", "hier"):
            name = l1_net_name(n["kicad_name"])
            if name in by_name:
                by_name[name]["is_port"] = True
    for net in by_name.values():
        net["nodes"].sort(key=lambda d: (d["refdes"], d["pin"]))
        if potentials.name_suggests_ground(net["name"]) or any(
                s["global_power"] and s["value"] == net["kicad_name"] for s in sh.symbols):
            net["is_port"] = True
    nets = sorted(by_name.values(), key=lambda n: n["name"])

    # --- Leitungen
    wires, wire_net = [], []
    for wi, w in enumerate(sh.wires):
        for sgi, (a, b) in enumerate(zip(w, w[1:])):
            ga, gb = G(a), G(b)
            if ga == gb:
                continue
            n = net_of(("w", ii, wi, sgi))
            wires.append([ga, gb])
            wire_net.append(l1_net_name(n["kicad_name"]) if n else None)

    # --- Power-Symbole, globale/hierarchische Labels, lokale Labels
    signal_refs, net_flags = [], []
    for si, s in enumerate(sh.symbols):
        if not s["global_power"] or not s["pins"]:
            continue
        name = s["value"]
        p = s["pins"][0]
        pos = G(p["pos"])
        gnd = potentials.name_suggests_ground(name)
        signal_refs.append({"name": name, "pos_grid": pos, "kind": "gnd" if gnd else "power",
                            "orient": cardinal(*p["dir"]) if p["dir"] != (0, 0) else "up",
                            "bidirectional": False, "ex": None,
                            "symbol": s["lib_id"], "port": None})
        net_flags.append({"name": name, "pos_grid": pos})
    net_labels = []
    for li, lb in enumerate(sh.labels):
        n = net_of(("l", ii, li))
        name = l1_net_name(n["kicad_name"]) if n else lb["text"]
        pos = G(lb["pos"])
        if lb["kind"] == "local":
            ang = int(lb["angle"]) % 360               # KiCad: Text steht über der Leitung
            net_labels.append({"name": name, "text": lb["text"], "pos_grid": pos,
                               "orient": "v" if ang % 180 else "h",
                               "anchor": "end" if ang in (180, 270) else "start",
                               "side": "above"})
            continue
        signal_refs.append({"name": name, "pos_grid": pos, "kind": "signal",
                            "orient": _LABEL_ORIENT.get(int(lb["angle"]) % 360, "left"),
                            "bidirectional": lb["shape"] == "bidirectional", "ex": None,
                            "symbol": f"{lb['kind']}_label", "port": lb["text"]})
        net_flags.append({"name": name, "pos_grid": pos})

    # --- Junctions: explizite + Leitungsendpunkte (render_l1 filtert >=3 Richtungen)
    endpt = Counter()
    for a, b in wires:
        endpt[tuple(a)] += 1
        endpt[tuple(b)] += 1
    junctions = {tuple(G(j)) for j in sh.junctions} | {p for p, c in endpt.items() if c >= 2}

    for c in components:
        c["ex_marked"] = False                         # KiCad: keine grafische Ex-Kennzeichnung
    result = {
        "block": inst.page_name,
        "level": "L1 (KiCad-Projekt, Konnektivität + Geometrie, kanonische Rastereinheiten)",
        "sources": {"kicad": prj.path, "sheet": sh.path, "page": inst.page_name,
                    "kicad_version": sh.version, "free_graphics_ignored": sh.free_graphics},
        "title": sh.title,
        "raster": {"pitch_pt": UNIT_PT, "pitch_mil": None, "origin_pt": [ox, oy],
                   "unit_pt": UNIT_PT},
        "consistency": {"verdict": "OK (KiCad-Original ist Ground Truth)"},
        "channel": None,
        "naming": {"gate_sep": "", "conn_pin_sep": "."},   # KiCad: U1A, Stecker-Pin X1.1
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
    print(f"KiCad-Import Seite '{l1['block']}': {len(l1['components'])} Bauteile, "
          f"{len(l1['nets'])} Netze, {len(l1['wires_grid'])} Leitungen, "
          f"{len(l1['signal_refs'])} Power-Symbole/Labels, {len(l1['test_points'])} Testpunkte, "
          f"{sum(1 for c in l1['components'] if c.get('dnp'))} unbestückt, "
          f"{len(l1['style_findings'])} Befunde -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
