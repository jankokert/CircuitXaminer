"""
kicad_prj.py - Projektschicht des KiCad-Imports: Hierarchie, Referenzen, Konnektivität,
Netznamen.

Eingang ist die .kicad_pro (Wurzelblatt = gleichnamige .kicad_sch) oder direkt das
Wurzelblatt. Jedes eingebundene Blatt wird je Instanz (Pfad der Blatt-UUIDs) einmal
geführt; Referenzen kommen aus den `instances` des Symbols (KiCad 7+) bzw. aus
`symbol_instances` des Wurzelblatts (KiCad 6).

Konnektivität (docs/kicad-importer-plan.md §4.4, geprüft gegen kicad-cli):
  1. Punkte, die zusammenfallen, verbinden: Drahtenden, Pin-Anschlüsse, Junctions,
     Label-Anker, Blattpins.
  2. Pin, Label, Junction, Blattpin oder Drahtende AUF einem Draht verbindet mit ihm;
     zwei sich kreuzende Drähte nur mit Junction (die dann auf beiden liegt).
  3. Gleichnamige lokale Labels verbinden innerhalb einer Blattinstanz, globale Labels
     und Power-Symbole (Name = Wert) im ganzen Projekt, hierarchische Labels mit dem
     gleichnamigen Blattpin im Elternblatt. Versteckte Versorgungs-Pins normaler
     Symbole hängen am globalen Netz ihres Pin-Namens und verbinden zusätzlich an
     ihrem Anschlusspunkt wie jeder Pin.

Netzname nach Treiber-Vorrang wie KiCad: globales Label > Power-Symbol > lokales Label
> hierarchisches Label > Blattpin > Pin; lokale Namen mit Blattpfad („/BUT1“), ohne
Treiber „Net-(R1-Pad1)“, ein einzelner Pin „unconnected-(U3-NC-Pad32)“. Der KiCad-Name
steht in `kicad_name`; L1 benutzt ihn ohne das führende „/“ des Wurzelblatts.
"""
from __future__ import annotations

import os
from collections import defaultdict

import kicad_sch as K

# Treiber-Vorrang (höher gewinnt)
PRIO_PIN, PRIO_SHEET_PIN, PRIO_HIER, PRIO_LOCAL, PRIO_POWER, PRIO_GLOBAL = range(1, 7)


class Instance:
    """Eine Blattinstanz: Datei + Pfad in der Hierarchie."""

    def __init__(self, sheet, path, kpath, name, page, parent=None, sheet_node=None):
        self.sheet = sheet                 # kicad_sch.Sheet
        self.path = path                   # Blatt-UUIDs ohne Wurzel: "/" bzw. "/<uuid>/…"
        self.kpath = kpath                 # wie in `instances` der Symbole: "/<wurzel-uuid>/…"
        self.name = name                   # Blattname (Wurzel: Dateiname)
        self.names = []                    # Blattnamen von der Wurzel her (ohne Wurzel)
        self.page = page                   # Seitennummer (Text, aus KiCad)
        self.parent = parent
        self.sheet_node = sheet_node       # Blatt-Symbol im Elternblatt
        self.children = []

    @property
    def page_name(self):
        if self.parent is None:
            return self.sheet.name
        return f"{'/'.join(self.names)}:{self.sheet.name}"

    @property
    def name_prefix(self):
        """Präfix lokaler Netznamen: "/" bzw. "/Sub/Unter/"."""
        return "/" + "".join(n + "/" for n in self.names)


class UF:
    def __init__(self):
        self.p = {}

    def find(self, a):
        p = self.p
        p.setdefault(a, a)
        while p[a] != a:
            p[a] = p[p[a]]
            a = p[a]
        return a

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def _on_segment(p, a, b):
    """p liegt auf der Strecke a-b (Endpunkte eingeschlossen), exakt auf 1e-4 mm."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    if (bx - ax) * (py - ay) != (by - ay) * (px - ax):
        return False
    return min(ax, bx) <= px <= max(ax, bx) and min(ay, by) <= py <= max(ay, by)


class Project:
    def __init__(self, path):
        path = os.path.abspath(path)
        root_sch = root_sheet(path)
        if not os.path.isfile(root_sch):
            raise FileNotFoundError(f"Wurzelblatt fehlt: {root_sch}")
        self.path = path
        self.dir = os.path.dirname(root_sch)
        self.findings = []
        root = K.load(root_sch)
        self.root = Instance(root, "/", "/" + (root.uuid or ""), root.name,
                             root.sheet_instances.get("/", "1"))
        self.instances = [self.root]
        self._descend(self.root, set())
        self._connect()

    # --- Hierarchie ---------------------------------------------------------------
    def _descend(self, inst, seen):
        for sn in inst.sheet.sheets:
            f = os.path.join(os.path.dirname(inst.sheet.path), sn["file"])
            if not os.path.isfile(f):
                self.findings.append({"kind": "kicad_sheet_missing", "page": inst.page_name,
                                      "issue": f"Unterblatt {sn['name']!r}: Datei {sn['file']!r} fehlt",
                                      "hint": "Datei neben das Wurzelblatt legen."})
                continue
            if os.path.abspath(f) in seen:             # Rekursion in der Hierarchie
                continue
            path = inst.path.rstrip("/") + "/" + sn["uuid"]
            kpath = inst.kpath + "/" + sn["uuid"]
            page = next((pg for p, _, _, pg in sn["instances"]
                         if p in (inst.kpath, inst.path) and pg), None)
            page = page or self.root.sheet.sheet_instances.get(path) or ""
            ch = Instance(K.load(f), path, kpath, sn["name"], page, inst, sn)
            ch.names = inst.names + [sn["name"]]
            inst.children.append(ch)
            self.instances.append(ch)
            self._descend(ch, seen | {os.path.abspath(inst.sheet.path)})

    def reference(self, inst, sym):
        """(Referenz, Einheit) eines Symbols in einer Blattinstanz."""
        for p, ref, unit, _ in sym["instances"]:
            if p in (inst.kpath, inst.path):
                return ref, unit
        si = self.root.sheet.symbol_instances      # KiCad 6
        if si:
            hit = si.get(inst.path.rstrip("/") + "/" + (sym["uuid"] or ""))
            if hit:
                return hit
        return sym["reference"], sym["unit"]

    # --- Konnektivität ------------------------------------------------------------
    def _connect(self):
        uf = UF()
        self.items = {}                            # Knoten-ID -> Beschreibung
        named = defaultdict(list)                  # Verbindungsschlüssel -> [Knoten-ID]
        for ii, inst in enumerate(self.instances):
            sh = inst.sheet
            pts = defaultdict(list)                # q(Punkt) -> [Knoten-ID]
            segs = []                              # (Knoten-ID, qa, qb)
            for wi, w in enumerate(sh.wires):
                for si_, (a, b) in enumerate(zip(w, w[1:])):
                    nid = ("w", ii, wi, si_)
                    qa, qb = K.q(*a), K.q(*b)
                    segs.append((nid, qa, qb))
                    pts[qa].append(nid)
                    pts[qb].append(nid)
                    uf.find(nid)
            for si_, sym in enumerate(sh.symbols):
                ref, unit = self.reference(inst, sym)
                for pi, p in enumerate(sym["pins"]):
                    nid = ("p", ii, si_, pi)
                    self.items[nid] = {"type": "pin", "inst": inst, "sym": sym, "pin": p,
                                       "ref": ref, "unit": unit}
                    uf.find(nid)
                    if sym["global_power"]:
                        named[("G", sym["value"])].append(nid)
                    elif p["hidden"] and p["type"] == "power_in":
                        named[("G", p["name"])].append(nid)   # verbindet AUCH geometrisch
                    pts[K.q(*p["pos"])].append(nid)
            for li, lb in enumerate(sh.labels):
                nid = ("l", ii, li)
                self.items[nid] = {"type": lb["kind"], "inst": inst, "label": lb}
                uf.find(nid)
                pts[K.q(*lb["pos"])].append(nid)
                if lb["kind"] == "global":
                    named[("G", lb["text"])].append(nid)
                elif lb["kind"] == "local":
                    named[("L", inst.path, lb["text"])].append(nid)
                else:
                    named[("H", inst.path, lb["text"])].append(nid)
            for ji, j in enumerate(sh.junctions):
                nid = ("j", ii, ji)
                uf.find(nid)
                pts[K.q(*j)].append(nid)
            for ci, ch in enumerate(inst.children):
                for pi, sp in enumerate(ch.sheet_node["pins"]):
                    nid = ("s", ii, ci, pi)
                    self.items[nid] = {"type": "sheet_pin", "inst": inst, "child": ch, "pin": sp}
                    uf.find(nid)
                    pts[K.q(*sp["pos"])].append(nid)
                    named[("H", ch.path, sp["name"])].append(nid)
            # 1. zusammenfallende Punkte
            for ids in pts.values():
                for o in ids[1:]:
                    uf.union(ids[0], o)
            # 2. Punkt auf einem Draht (ohne dessen Endpunkte, die sind schon in pts)
            for nid, qa, qb in segs:
                if qa == qb:
                    continue
                x0, x1 = sorted((qa[0], qb[0]))
                y0, y1 = sorted((qa[1], qb[1]))
                for p, ids in pts.items():
                    if p == qa or p == qb or not (x0 <= p[0] <= x1 and y0 <= p[1] <= y1):
                        continue
                    if _on_segment(p, qa, qb):
                        for o in ids:
                            uf.union(nid, o)
        # 3. Namen verbinden
        for ids in named.values():
            for o in ids[1:]:
                uf.union(ids[0], o)
        self.uf = uf

    # --- Netze --------------------------------------------------------------------
    def _driver(self, it):
        """(Vorrang, KiCad-Name) eines Treibers oder None."""
        t = it["type"]
        inst = it.get("inst")
        if t == "global":
            return PRIO_GLOBAL, it["label"]["text"]
        if t == "local":
            return PRIO_LOCAL, inst.name_prefix + it["label"]["text"]
        if t == "hier":
            return PRIO_HIER, inst.name_prefix + it["label"]["text"]
        if t == "sheet_pin":
            return PRIO_SHEET_PIN, it["child"].name_prefix + it["pin"]["name"]
        if t == "pin":
            sym, p = it["sym"], it["pin"]
            if sym["global_power"]:
                return PRIO_POWER, sym["value"]
            if p["hidden"] and p["type"] == "power_in":
                return PRIO_POWER, p["name"]
        return None

    @staticmethod
    def _pin_label(ref, sym, p, unit=1, unconnected=False):
        """Pin-Teil des Standard-Netznamens wie KiCad: „R1-Pad1“, „U2-FB“, mehrteilig
        „U1A-G“; einzeln oder mehrdeutig (gleicher Pin-Name mehrfach im Symbol)
        „U3-NC-Pad32“. Ein Pin-Name gleich der Nummer zählt nicht als Name."""
        if sym["units"] > 1:
            ref += K.unit_letter(unit)
        shown = "" if p["name"] in ("~", p["number"]) else p["name"]
        multiple = bool(shown) and sum(1 for q in sym["pins"] if q["name"] == p["name"]) > 1
        if unconnected or multiple:
            return f"{ref}-{shown}-Pad{p['number']}" if shown else f"{ref}-Pad{p['number']}"
        if shown:
            return f"{ref}-{shown}"
        return f"{ref}-Pad{p['number']}"

    def netlist(self):
        """Netze: [{kicad_name, nodes: [{refdes, pin, pin_name, unit}], ids, roots}] — je
        Netz die Pins (ohne Power-Symbole), sortiert nach KiCad-Namen; `roots` = Wurzeln
        in `uf` (für `net_of`)."""
        groups = defaultdict(list)
        for nid in list(self.uf.p):
            groups[self.uf.find(nid)].append(nid)
        nets = []
        for all_ids in groups.values():
            ids = [i for i in all_ids if i in self.items]
            its = [self.items[i] for i in ids]
            pins = [it for it in its if it["type"] == "pin" and not it["sym"]["power"]
                    and not it["ref"].startswith("#")]
            drivers = [d for d in (self._driver(it) for it in its) if d]
            if drivers:
                top = max(d[0] for d in drivers)
                name = min(n for p_, n in drivers if p_ == top)
            elif pins:
                alone = len(all_ids) == 1
                cands = []
                for it in pins:
                    label = self._pin_label(it["ref"], it["sym"], it["pin"], it["unit"], alone)
                    cands.append((label.endswith(f"-Pad{it['pin']['number']}"), label))
                label = min(cands)[1]
                name = f"unconnected-({label})" if alone else f"Net-({label})"
            else:
                continue
            nodes, seen = [], set()
            for it in sorted(pins, key=lambda it: (it["ref"], it["pin"]["number"])):
                key = (it["ref"], it["pin"]["number"])
                if key in seen:
                    continue
                seen.add(key)
                nodes.append({"refdes": it["ref"], "pin": it["pin"]["number"],
                              "pin_name": it["pin"]["name"], "unit": it["unit"]})
            if not nodes and not any(d[0] >= PRIO_LOCAL for d in drivers):
                continue
            nets.append({"kicad_name": name, "nodes": nodes, "ids": ids,
                         "roots": {self.uf.find(all_ids[0])}})
        merged = {}
        for n in nets:                             # gleicher Name = ein Netz
            m = merged.setdefault(n["kicad_name"], {"kicad_name": n["kicad_name"],
                                                    "nodes": [], "ids": [], "roots": set()})
            m["nodes"] += [x for x in n["nodes"] if x not in m["nodes"]]
            m["ids"] += n["ids"]
            m["roots"] |= n["roots"]
        return sorted(merged.values(), key=lambda n: n["kicad_name"])

    def net_of(self):
        """Knoten-ID (auch Drähte, Junctions) -> Netz aus `netlist()`."""
        by_root = {r: n for n in self.netlist() for r in n["roots"]}
        return lambda nid: by_root.get(self.uf.find(nid)) if nid in self.uf.p else None

    def components(self):
        """Bauteile über alle Instanzen, je Referenz EIN Eintrag (Einheiten vereint)."""
        out = {}
        for inst in self.instances:
            for sym in inst.sheet.symbols:
                ref, unit = self.reference(inst, sym)
                if sym["power"] or not ref or ref.startswith("#"):
                    continue
                c = out.setdefault(ref, {"refdes": ref, "value": sym["value"],
                                         "footprint": (sym["props"].get("Footprint") or {}).get("value"),
                                         "units": [], "symbols": []})
                c["units"].append(unit)
                c["symbols"].append((inst, sym))
        return list(out.values())


def root_sheet(path) -> str:
    """.kicad_pro -> gleichnamiges Wurzelblatt; ein .kicad_sch ist selbst die Wurzel."""
    path = os.path.abspath(path)
    return os.path.splitext(path)[0] + ".kicad_sch" if path.lower().endswith(".kicad_pro") else path


def sheet_files(path) -> list:
    """Alle Dateien, aus denen der Schaltplan besteht, außer der Projektdatei selbst:
    Wurzelblatt (bei .kicad_pro) und Unterblätter — für den Build-Stempel. Liest nur die
    Blattverweise, keine Konnektivität."""
    root = root_sheet(path)
    out, todo = [], [root]
    while todo:
        f = todo.pop()
        if f in out or not os.path.isfile(f):
            continue
        out.append(f)
        todo += [os.path.join(os.path.dirname(f), sn["file"]) for sn in K.load(f).sheets]
    return [f for f in out if f != os.path.abspath(path)]


_CACHE: dict = {}


def load(path) -> Project:
    key = os.path.abspath(path)
    p = Project(key)
    _CACHE.clear()
    _CACHE[key] = p
    return p
