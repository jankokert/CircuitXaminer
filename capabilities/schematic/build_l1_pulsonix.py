"""
build_l1_pulsonix.py - L1-Import direkt aus der nativen Pulsonix-.sch (ERSTE VERSION).

Gegenstück zu build_l1_edif.py: dasselbe L1-Schema (render_l1.py und die Checker laufen
unverändert), aber gelesen aus dem Original statt aus dem EDIF-Export. Den Rohgraphen
liefert pulsonix_sch.py; hier wird er je Blatt in L1 übersetzt.

Was die .sch direkt hergibt (statt es zu rekonstruieren):
  - Pins mit absoluter Lage UND Netz an jedem Pin; Pinnummer/-name über das Gatter des
    Parts (auch frei zuordenbare Stecker-Gatter X1A…D).
  - Leitungen je Netz und Blatt, Busse mit Namen, Testpunkte am Pin.
  - Linienstile mit Strichmuster (gestrichelt ist damit belegbar, nicht nur ein Name).
Zusätzlich je Bauteil (über das L1-Schema hinaus, siehe docs/pulsonix-sch-format.md):
  `value_attr` (Part-Attribut "Value"), `attrs` (Instanz-Attribute), `variants` (die
  Varianten, in denen das Bauteil NICHT bestückt ist).
Bestückung, Testpunkt-RefDes und Ex-Attribut kommen direkt aus der .sch: `dnp` nach der
aktiven Variante (`variant`), Testpunkte mit ihrem Namen (TP…), `ex` aus Instanz- bzw.
Part-Attribut `Ex`. Einen Attribut-Report braucht dieser Weg nicht. `mpn_override` ist
das MPN-Attribut des Bauteils (`mpn_attr`: die Instanz legt die Variante fest, z.B. eine
rote Laborbuchse), sonst `mpn_overrides` der Konvention, sonst das MPN-Attribut des Parts.

Koordinaten werden zuerst in EDIF-Einheiten (0,254 µm) umgerechnet und dann mit
derselben Rasterlogik wie im EDIF-Pfad quantisiert - so liegen beide Importe
deckungsgleich und lassen sich direkt vergleichen.

Aufruf: build_l1_pulsonix.py <datei.sch> <out_l1.json> [blatt|RefDes] [conventions.json]
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict

import conventions
import pulsonix_sch
from build_l1_edif import (UNIT_PT, apply_ex_marking, cardinal,
                           cell_role, detect_zero_wire_pin_connections, refine_kind, value_of)

EDIF_UNIT = 25.4          # interne Einheiten (10 nm) je EDIF-Einheit (0,254 µm)


def edif_xy(x, y):
    return round(x / EDIF_UNIT), round(y / EDIF_UNIT)


def style_token(name):
    """Linienstilname wie im EDIF-Export ('Symbol Outlines' -> 'SYMBOL_32_OUTLINES'),
    damit die Library-Konvention (edif_styles…) für beide Importe gilt."""
    return "".join(c if c.isalnum() or c == "_" else f"_{ord(c)}_" for c in (name or "").upper())


def page_shapes(doc, pidx):
    """Blattgrafik (Rahmen, Gruppen, Kreise …) eines Blatts."""
    area = doc.of_class("CAreaArray")
    return [s for s in ((area[0].get("shapes") or {}).get("items") or [] if area else [])
            if s.get("page") == pidx]


def marker_circles(doc, pidx, marker):
    """Kandidaten der grafischen Ex-Kennzeichnung eines Blatts: [(Form, Stil-Token)].
    Ein Kreis ist eine Blattform aus zwei Halbbögen; Positiv-/Negativliste der Stile
    wie im EDIF-Pfad (Konvention ex_marker). Ohne Kreis-Konvention: leer."""
    if (marker or {}).get("shape") != "circle":
        return []
    styles = {o["_i"]: o.get("name") for o in doc.of_class("LineStyle")}
    allow = {str(s).upper() for s in (marker.get("edif_styles") or [])}
    deny = {str(s).upper() for s in (marker.get("edif_styles_exclude") or [])}
    out = []
    for sh in page_shapes(doc, pidx):
        pts = sh["pts"]
        if len(pts) != 2 or not all("arc" in p for p in pts):
            continue
        tok = style_token(styles.get(sh.get("style")))
        if (allow and tok not in allow) or tok in deny:
            continue
        out.append((sh, tok))
    return out


def top_page_names(doc):
    """Blätter ohne Block = Hierarchie-Wurzel."""
    return {doc.page_name(p) for p in doc.pages() if not p.get("block")}


def page_names(doc):
    return [doc.page_name(p) for p in doc.pages()]


class _Ctx:
    """Nachschlagetabellen über das ganze Dokument (einmal je Datei)."""

    def __init__(self, doc):
        self.doc = doc
        # Trennzeichen der Gatter-/Stecker-Pin-Namen; fehlt der Block, die Werte dieser
        # Firma (Board A, Board D) + Importer-Fakt
        self.naming = doc.naming()
        self.naming_missing = self.naming is None
        if self.naming_missing:
            self.naming = {"gate_sep": "-", "conn_pin_sep": "."}
        self.line_style = {o["_i"]: o for o in doc.of_class("LineStyle")}
        self.pad_style = {o["_i"]: o["name"] for o in doc.of_class("PadStyle")}
        self.netname = {o["_i"]: o["name"] for o in doc.of_class("CNetName")}
        self.net_of_name = {}                      # CNetName-Index -> Net
        for n in doc.of_class("Net"):
            if n.get("netname") is not None:
                self.net_of_name[n["netname"]] = n

    def net(self, netname_idx):
        return self.netname.get(netname_idx)

    def _rep(self, comp):
        part = self.doc.get(comp.get("part"))
        body = self.doc.get(part.get("body")) if part else None
        reps = (body.get("reps") or {}).get("items") if body else None
        return reps[0] if reps else None

    def gated(self, comp, n_inst):
        rep = self._rep(comp)
        if n_inst > 1 or not rep:
            return n_inst > 1
        gates = (rep.get("gates") or {}).get("items") or []
        return len(gates) > 1 or (len(gates) == 1 and not gates[0].get("pins")
                                  and bool(rep.get("pins")))

    def pin_map(self, comp, inst_index, n_inst):
        """Symbol-Pad-Nummer -> (Pinnummer, Pinname, Pin-Type) für die k-te Symbolinstanz
        eines Bauteils, aus den Gattern des Parts. Gatter ohne eigene Pins (frei
        zuordenbare Stecker-Gatter) bekommen den k-ten Pin der Darstellung."""
        rep = self._rep(comp)
        if not rep:
            return {}, None
        gates = (rep.get("gates") or {}).get("items") or []
        gate = gates[inst_index] if len(gates) == n_inst and inst_index < len(gates) else \
            (gates[0] if gates else None)
        out = {}
        if gate and gate.get("pins"):
            for pp in gate["pins"]["items"]:
                name, num, _, sympad, _ = pp["s"]
                out[sympad or num] = (num, pin_label(name) or num,
                                      self.doc.pin_type(pp.get("pin_type")))
        elif rep.get("pins"):
            pins = rep["pins"]["items"]
            if inst_index < len(pins):
                pp = pins[inst_index]
                name, num = pp["s"][0], pp["s"][1]
                out["*"] = (num, pin_label(name) or num, self.doc.pin_type(pp.get("pin_type")))
        return out, (gate or {}).get("name")

    def symbol_refdes(self, comp, inst_index, n_inst, pmap, gate):
        """Bezeichnung der k-ten Symbolinstanz so, wie Pulsonix sie zeigt: Bauteil +
        Gatter-Trennzeichen + Gattername (C21-a), bei frei zuordenbaren Stecker-Gattern
        Bauteil + Stecker-Pin-Trennzeichen + Pinname (X18.1). Trennzeichen aus den
        Naming-Einstellungen der Datei. Ein Gatter ohne Namen bekommt seine Nummer."""
        rd = comp["refdes"]
        if not self.gated(comp, n_inst):
            return rd
        if "*" in pmap:                                     # Stecker-Gatter: Pinname
            return rd + self.naming["conn_pin_sep"] + pmap["*"][1]
        return rd + self.naming["gate_sep"] + (gate or str(inst_index + 1))


def pin_label(name):
    """Pinname in der Schreibweise des EDIF-Exports: Pulsonix schreibt einen ganz
    überstrichenen (aktiv-low) Namen als `__SYNC__`, der Export mit nachgestelltem Backslash - und so
    stehen die Namen in den Factsheets."""
    if name and len(name) > 4 and name.startswith("__") and name.endswith("__"):
        return name[2:-2] + "\\"
    return name


def _ex_value(*attr_dicts):
    for a in attr_dicts:
        raw = (a or {}).get("Ex")
        if raw:
            return (raw.split("=", 1)[1] if "=" in raw else raw).strip().lower()
    return None


def _body_center(si, G):
    """Mitte der Symbolgrafik einer Instanz (L1-Raster) — aus ihr folgt die Richtung,
    in die ein Port-/Versorgungssymbol vom Anschluss weg zeigt. Die .sch kennt die
    gezeichnete Lage; das Raten aus Leitungsrichtungen scheitert an Ports direkt am Bus
    (keine eigene Leitung). None ohne Grafik."""
    pts = [G(p["x"], p["y"]) for s in ((si.get("shapes") or {}).get("items") or [])
           for p in s["pts"]]
    if not pts:
        return None
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def build(sch_path, page_sel=None, conv=None, doc=None, merge_net_ties=False):
    conv = conv or conventions.load()
    doc = doc or pulsonix_sch.load(sch_path)
    ctx = _Ctx(doc)
    variant = doc.current_variant()
    pages = {doc.page_name(p): p for p in doc.pages()}

    # --- Blatt wählen: Name, sonst Blatt mit dem gesuchten RefDes, sonst das größte
    page = pages.get(page_sel) if page_sel else None
    insts = doc.of_class("SymbolInstance")
    if page is None and page_sel:
        for si in insts:
            c = doc.get(si.get("component"))
            if c and c["_c"] == "Component" and c.get("refdes") == page_sel:
                page = doc.get(si["page"])
                break
    if page is None:
        cnt = Counter(si["page"] for si in insts)
        page = doc.get(cnt.most_common(1)[0][0])
    page_sel = doc.page_name(page)
    pidx = page["_i"]

    on_page = [si for si in insts if si.get("page") == pidx]
    blocks = [b for b in doc.of_class("BlockInstance") if b.get("page") == pidx]
    conns = [c for c in doc.of_class("Connection") if c.get("page") == pidx]
    buses = [b for b in doc.of_class("Bus") if b.get("page") == pidx]
    shapes = page_shapes(doc, pidx)
    texts = [t for t in doc.of_class("Text") if t.get("page") == pidx and t.get("owner") == 1]

    # --- Raster wie im EDIF-Pfad: Ursprung/Pitch aus den Leitungspunkten
    raw_pts = [edif_xy(p["x"], p["y"]) for c in conns + buses for p in c["pts"]]
    xs = [p[0] for p in raw_pts] or [0]
    ys = [p[1] for p in raw_pts] or [0]
    ox, oy = min(xs), min(ys)

    def detect_pitch(residuals):
        for P in (10000, 5000, 2500, 2000, 1250, 1000):
            if residuals and sum(1 for v in residuals if v % P == 0) / len(residuals) >= 0.9:
                return P
        return 1000
    pitch = detect_pitch([x - ox for x in xs] + [y - oy for y in ys])
    unit = pitch / UNIT_PT

    def G(x, y):                                       # interne Einheit -> L1-Raster
        ex, ey = edif_xy(x, y)
        return [round(round((ex - ox) / pitch) * unit, 4),
                round(round(-(ey - oy) / pitch) * unit, 4)]

    def bbox_of(o, pins):
        pts = [G(p["x"], p["y"]) for s in ((o.get("shapes") or {}).get("items") or [])
               for p in s["pts"]] + [p["grid"] for p in pins]
        if not pts:
            return None
        gx = [p[0] for p in pts]; gy = [p[1] for p in pts]
        return [min(gx), min(gy), max(gx), max(gy)]

    components, signal_refs, net_flags, test_points = [], [], [], []
    style_findings = []
    pin_owner = {}                                     # Pad-Index -> (refdes, pin, pin_name)
    block_pads = set()                                 # Pins von Blockinstanzen (nicht in Netzknoten)
    ignored_pads = set()

    def bus_at(x, y):
        """Busname, wenn der Punkt auf einem Bus dieses Blatts liegt (Port an einem Bus
        hat kein Netz, nur den Bus)."""
        for b in buses:
            pts = b["pts"]
            for a, c in zip(pts, pts[1:]):
                if (min(a["x"], c["x"]) <= x <= max(a["x"], c["x"])
                        and min(a["y"], c["y"]) <= y <= max(a["y"], c["y"])
                        and (a["x"] == c["x"] or a["y"] == c["y"])):
                    return b.get("name")
        return None

    # --- Bauteile (Symbolinstanzen mit Bauteil) und reine Symbole
    for si in on_page:
        comp = doc.get(si.get("component"))
        sym = doc.get(si.get("symdef")) or {}
        pads = (si.get("pads") or {}).get("items") or []
        if not comp or comp["_c"] != "Component":
            sym_name = sym.get("name") or ""
            if conv.is_net_tie(sym_name) and not merge_net_ties:
                sp = next((p["starpoint"] for p in pads if p.get("starpoint")), None)
                num = re.sub(r"\D", "", (sp or {}).get("name", "")) or str(si["_i"])
                refdes = "NetTie" + num
                pins = []
                for p in pads:
                    pins.append({"pin": p["num"], "grid": G(p["x"], p["y"]),
                                 "role": None, "pin_name": p["num"]})
                    pin_owner[p["_i"]] = (refdes, p["num"], p["num"])
                components.append({
                    "refdes": refdes, "refdes_base": refdes, "kind": "NETTIE", "part": sym_name,
                    "value_display": None, "value_si": None, "value_rkm": None,
                    "mpn_override": None, "article_no": None, "bbox_grid": bbox_of(si, pins),
                    "pins": pins, "ex": _ex_value(doc.attrs(si.get("attrs"))),
                    "device_subtype": None, "net_tie": True})
                continue
            role = cell_role(sym_name, None)
            # Symbole ohne Rolle: Rahmen/Stempel haben keine Netze und fallen unten heraus;
            # Port-Symbole mit eigenem Namen führt das EDIF als Art 'component' - ebenso hier.
            sattrs = doc.attrs(si.get("attrs"))
            pex = _ex_value(sattrs)
            body = _body_center(si, G)
            for p in pads:
                # Portname steht am Symbol ODER am Pin (Bus-Port: Pin-Attribut, der Bus
                # selbst ist oft namenlos)
                port = (sattrs.get("<Block Port Name>")
                        or doc.attrs(p.get("attrs")).get("<Block Port Name>"))
                name = ctx.net(p.get("netname")) or bus_at(p["x"], p["y"]) or port
                if not name:
                    continue
                pos = G(p["x"], p["y"])
                if role == "testpoint":
                    tp = p.get("testpoint")
                    test_points.append({"refdes": (tp or {}).get("name") or name, "net": name,
                                        "pos_grid": pos, "ex": pex})
                else:
                    # Ausrichtung aus der Zeichnung: vom Anschluss zum Symbolkörper
                    orient = (cardinal(body[0] - pos[0], body[1] - pos[1])
                              if body and body != tuple(pos) else None)
                    signal_refs.append({"name": name, "pos_grid": pos, "kind": role,
                                        "orient": orient, "bidirectional": False, "ex": pex,
                                        "symbol": sym_name, "port": port})
                    net_flags.append({"name": name, "pos_grid": pos})
            continue

        part = doc.get(comp.get("part")) or {}
        part_name = part.get("name")
        inst_list = (comp.get("instances") or {}).get("items") or [si]
        k = next((i for i, x in enumerate(inst_list) if x is si), 0)
        pmap, gate = ctx.pin_map(comp, k, len(inst_list))
        refdes = ctx.symbol_refdes(comp, k, len(inst_list), pmap, gate)
        if conv.is_ignored(part_name):
            ignored_pads.update(p["_i"] for p in pads)
            continue
        pins = []
        for p in pads:
            num, name, ptype = pmap.get(p["num"]) or pmap.get("*") or (p["num"], p["num"], None)
            pin = {"pin": num, "grid": G(p["x"], p["y"]),
                   "role": conv.pin_role(name), "pin_name": name,
                   "pin_style": ctx.pad_style.get(p.get("style"))}
            # Pin-Type: Override am Pin der Instanz vor dem Typ des Part-Pins
            ptype = doc.pin_type(p.get("pin_type")) or ptype
            if ptype:
                pin["pin_type"] = ptype
            pins.append(pin)
            pin_owner[p["_i"]] = (refdes, num, name)
        kind = refine_kind(part_name, conv.kind_of(refdes, part_name))
        disp, si_val, rkm = value_of(part_name, kind)
        comp_attrs = doc.attrs(comp.get("attrs"))
        part_attrs = doc.attrs(part.get("attrs"))
        # Variantenliste des Bauteils = die Varianten, in denen es NICHT bestückt ist;
        # bestückt wird nach der aktiven Variante des Dokuments (wie Stückliste/Report).
        excluded = [v["name"] for v in (((comp.get("variants") or {}).get("list") or {})
                                        .get("items") or [])]
        components.append({
            "refdes": refdes, "refdes_base": comp["refdes"], "kind": kind, "part": part_name,
            **conv.split_part(part_name),
            "value_display": disp, "value_si": si_val, "value_rkm": rkm,
            "mpn_override": (conv.mpn_from(comp_attrs) or conv.mpn_override(part_name)
                             or conv.mpn_from(part_attrs)),
            "article_no": conv.erp_number(comp_attrs, part_attrs),
            "bbox_grid": bbox_of(si, pins), "pins": conv.fill_pin_roles(part_name, pins),
            "ex": _ex_value(comp_attrs, part_attrs),
            "device_subtype": conv.subtype_of(part_name, pins, kind),
            "jumper_closed": conv.jumper_closed(part_name, pins),
            # über das EDIF hinaus (aus dem Original):
            "value_attr": part_attrs.get("Value"),
            "attrs": comp_attrs,
            "variants": excluded,
            "dnp": bool(variant) and variant in excluded,
            "symbol": sym.get("name"), "gate": gate})

    # --- Blockinstanzen (Unterblatt-Container)
    for b in blocks:
        design = b.get("design") or {}
        # Blockpins heißen wie die Ports (wie im EDIF; Portnummern sind Pulsonix-intern)
        ports = {pp["s"][3]: (pp["s"][1], pp["s"][1])
                 for pp in ((design.get("ports") or {}).get("items") or [])}
        pins = []
        for p in (b.get("pads") or {}).get("items") or []:
            num, name = ports.get(p["num"], (p["num"], p["num"]))
            pins.append({"pin": num, "grid": G(p["x"], p["y"]), "role": None, "pin_name": name})
            pin_owner[p["_i"]] = (b["name"], num, name)
            block_pads.add(p["_i"])
        kind = conv.kind_of(b["name"])
        components.append({
            "refdes": b["name"], "refdes_base": b["name"], "kind": kind,
            "part": design.get("name"),
            "value_display": None, "value_si": None, "value_rkm": None, "mpn_override": None,
            "article_no": None, "bbox_grid": bbox_of(b, pins), "pins": pins,
            "ex": _ex_value(doc.attrs(b.get("attrs"))), "device_subtype": None,
            "sheet_block": True})

    # --- Netze, Leitungen
    nets, wires, wire_net = [], [], []
    for net in doc.of_class("Net"):
        name = ctx.net(net.get("netname"))
        nodes = []
        for nd in (net.get("nodes") or {}).get("items") or []:
            # Blockpins sind wie im EDIF keine Netzknoten (Verbindung über die Ports)
            if nd["_c"] == "Pad" and nd["_i"] in pin_owner and nd["_i"] not in block_pads:
                refdes, num, pname = pin_owner[nd["_i"]]
                nodes.append({"refdes": refdes, "pin": num, "pin_name": pname})
        segs = []
        for c in ((net.get("conns") or {}).get("items") or []) + \
                 ((net.get("conns_a") or {}).get("items") or []):
            if c.get("page") != pidx:
                continue
            pts = [G(p["x"], p["y"]) for p in c["pts"]]
            segs += [[a, b] for a, b in zip(pts, pts[1:]) if a != b]
        if not nodes and not segs:
            continue
        nets.append({"name": name, "is_port": False, "external_refs": [], "nodes": nodes})
        for s in segs:
            wires.append(s); wire_net.append(name)

    # --- Orientierung der Flags ohne Symbolgrafik: aus den Leitungsrichtungen
    wiredir = defaultdict(set)
    for (ax, ay), (bx, by) in wires:
        dx, dy = bx - ax, by - ay
        L = max(abs(dx), abs(dy))
        u = (round(dx / L), round(dy / L))
        wiredir[(ax, ay)].add(u)
        wiredir[(bx, by)].add((-u[0], -u[1]))
    for sr in signal_refs:
        if sr["orient"]:
            continue
        dirs = wiredir.get(tuple(sr["pos_grid"]))
        if dirs:
            ix = sum(d[0] for d in dirs); iy = sum(d[1] for d in dirs)
            sr["orient"] = cardinal(-ix, -iy) if (ix or iy) else "down"
        else:
            sr["orient"] = "down"

    # --- Busse und Bus-Anzapfungen (Anzapfung als dünne Leitung ohne Netz, wie im EDIF)
    buses_out = []
    for b in buses:
        for t in (b.get("terminals") or {}).get("items") or []:
            a, c = G(t["x"], t["y"]), G(t["x2"], t["y2"])
            if a != c:
                wires.append([c, a]); wire_net.append(None)
        pts = [G(p["x"], p["y"]) for p in b["pts"]]
        # Ein Bus besteht aus mehreren Segmenten, trägt seinen Namen aber EINMAL: an der
        # Namensposition aus dem CAD (Attribut <Item Name>), sonst am Busanfang.
        ap = next(iter((b.get("attrpos") or {}).get("items") or []), None)
        label = (G(ap["x"], ap["y"]) if ap else pts[0]) if b.get("name") else None
        for a, c in zip(pts, pts[1:]):
            if a != c:
                buses_out.append({"name": b.get("name") or "", "seg_grid": [a[0], a[1], c[0], c[1]],
                                  "port_grid": None, "label_grid": label})
                label = None

    # --- Gruppenrahmen + Titel, grafische Ex-Kennzeichnung (Blattgrafik)
    marker = conv.ex_marker() or {}
    circles = {id(sh) for sh, _tok in marker_circles(doc, pidx, marker)}
    anns = [(t["text"], edif_xy(t["x"], t["y"])) for t in texts]
    groups_grid, ex_circles, styles = [], [], Counter()
    for s in shapes:
        ls = ctx.line_style.get(s.get("style")) or {}
        tok = style_token(ls.get("name"))
        pts = s["pts"]
        if ls.get("name") == "Groups" and len(pts) >= 4:
            e = [edif_xy(p["x"], p["y"]) for p in pts]
            x0, x1 = min(p[0] for p in e), max(p[0] for p in e)
            y0, y1 = min(p[1] for p in e), max(p[1] for p in e)
            m = 800
            cand = [(min(abs(py - y0), abs(py - y1)), t) for t, (px, py) in anns
                    if x0 - m <= px <= x1 + m and y0 - m <= py <= y1 + m and len(t) <= 30]
            gs = [G(p["x"], p["y"]) for p in pts]
            groups_grid.append([min(g[0] for g in gs), min(g[1] for g in gs),
                                max(g[0] for g in gs), max(g[1] for g in gs),
                                min(cand)[1] if cand else ""])
            continue
        if id(s) in circles:
            (ax, ay), (bx, by) = (edif_xy(p["x"], p["y"]) for p in pts)
            c = G((pts[0]["x"] + pts[1]["x"]) / 2, (pts[0]["y"] + pts[1]["y"]) / 2)
            r = ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 / 2 / UNIT_PT
            ex_circles.append([c[0], c[1], round(r, 2)])
            styles[tok or "—"] += 1

    tol = float(marker.get("tolerance_grid") or 0.0)
    matched = set()
    for c in components:
        c["ex_marked"] = False
    for i, (cx, cy, r) in enumerate(ex_circles):
        lim = (r + tol) ** 2
        for c in components:
            bb = c.get("bbox_grid")
            if not bb:
                continue
            mx, my = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
            if (mx - cx) ** 2 + (my - cy) ** 2 <= lim:
                c["ex_marked"] = True
                matched.add(i)
    ex_markers = {"label": marker.get("label"), "n_circles": len(ex_circles),
                  "n_components": sum(1 for c in components if c.get("ex_marked")),
                  "styles": dict(styles),
                  "unmatched": [ex_circles[i] for i in range(len(ex_circles)) if i not in matched]}

    # --- Junction-Kandidaten = Leitungsendpunkte (render_l1 filtert >=3 Richtungen)
    endpt = Counter()
    for a, b in wires:
        endpt[tuple(a)] += 1; endpt[tuple(b)] += 1
    junctions = [list(p) for p, n in endpt.items() if n >= 2]

    if ctx.naming_missing and any(c.get("refdes_base") != c["refdes"] for c in components):
        style_findings.append({
            "kind": "naming_missing",
            "issue": "Naming-Einstellungen der .sch nicht gelesen -> Gatter als "
                     "'C1-a', Stecker-Pins als 'X1.1' benannt",
            "hint": "Weichen die Trennzeichen in Pulsonix (Design Settings ▸ Naming) ab, "
                    "passen die Gatter-Bezeichnungen nicht zum Schaltplan."})

    result = {
        "block": page_sel,
        "level": "L1 (Pulsonix .sch, Konnektivität + Geometrie, kanonische Rastereinheiten)",
        "sources": {"pulsonix": sch_path, "page": page_sel},
        "raster": {"pitch_pt": pitch, "pitch_mil": None, "origin_pt": [ox, oy],
                   "unit_pt": UNIT_PT},
        "consistency": {"verdict": "OK (Pulsonix-Original ist Ground Truth)"},
        "variant": {"current": variant, "all": [v["name"] for v in doc.of_class("CVariant")]},
        "naming": dict(ctx.naming),                    # Trennzeichen Gatter/Stecker-Pin (C21-a, X18.1)
        "style_findings": style_findings,
        "components": components,
        "nets": nets,
        "wires_net": wire_net,
        "net_flags": net_flags,
        "net_labels": [],
        "signal_refs": signal_refs,
        "test_points": test_points,
        "groups_grid": groups_grid,
        "buses": buses_out,
        "bus_taps": [],
        "wires_grid": wires,
        "off_grid_wires_grid": [],
        "junctions_grid": junctions,
        "ex_circles_pt": [],
        "ex_circles_grid": ex_circles,
        "ex_markers": ex_markers,
    }
    apply_ex_marking(result)
    result["zero_wire_pin_connections"] = detect_zero_wire_pin_connections(result)
    return result


if __name__ == "__main__":
    sch, out = sys.argv[1], sys.argv[2]
    sel = sys.argv[3] if len(sys.argv) > 3 else None
    conv = conventions.load(sys.argv[4]) if len(sys.argv) > 4 else None
    l1 = build(sch, sel, conv)
    json.dump(l1, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"Pulsonix-Import Blatt '{l1['block']}': {len(l1['components'])} Bauteile, "
          f"{len(l1['nets'])} Netze, {len(l1['wires_grid'])} Leitungen, "
          f"{len(l1['signal_refs'])} Signal/Flags, {len(l1['test_points'])} Testpunkte "
          f"-> {out}")
