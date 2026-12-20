"""
altium_prj.py - Altium-Projekt (.PrjPCB): Blätter zur Hierarchie zusammensetzen.

Die Quelle eines Altium-Schaltplans ist das PROJEKT, nicht ein einzelnes Blatt: erst
die .PrjPCB sagt, welche .SchDoc dazugehören, welche Bestückungsvariante aktiv ist und
wie Bauteile in mehrfach eingebundenen Blättern heißen. Dieses Modul liest das Projekt,
öffnet jedes Blatt EINMAL (altium_schdoc.SchDoc) und rechnet daraus, was ein einzelnes
Blatt nicht weiß:

  Blattinstanzen   ab dem Wurzelblatt (keine anderen Blatt verweist darauf) über die
                   Blocksymbole. Ein Blatt, das mehrfach eingebunden ist (zwei
                   Blocksymbole auf dieselbe Datei oder ``Repeat(Name,1,4)``), ist ein
                   KANAL: je Kanal eine eigene Instanz.
  RefDes           in Kanälen nach ``ChannelDesignatorFormatString`` (``$Component_
                   $ChannelIndex`` -> R51_1, R51_2 - wie in PCB, PDF und Stückliste).
  Bestückung       Variante ``CurrentVariant``: ``Kind=1`` = nicht bestückt. Erkannt über
                   den UniqueId-Pfad (Blocksymbol-IDs + Bauteil-ID), damit je Kanal
                   eigenständig.
  Netze            hierarchisch und mit EINEM projektweit eindeutigen Namen je Netz.
                   Altium verbindet Blätter über Port <-> Blatteintrag gleichen Namens,
                   Power-Ports gelten global, Net-Labels nur auf ihrem Blatt (pro
                   Kanal). Das globale Netzmodell (netmodel.py) vereinigt dagegen nach
                   NAMEN - deshalb muss hier jedes Netz seinen endgültigen Namen
                   bekommen, sonst verschmölzen fremde Netze gleichen Namens.

Namensregel je Netz (Altium „Net Identifier“): Net-Label vor Power-Port (umgekehrt mit
``PowerPortNamesTakePriority``), dann Blatteintrag (``AllowSheetEntryNetNames``), dann
Port (``AllowPortNetNames``); bei gleichem Rang gewinnt die höhere Hierarchieebene.
Ohne Bezeichner: ``Net<RefDes>_<Pin>`` (Altiums Schema). Labels in einem Kanal tragen
den Kanalindex wie die RefDes (``Freq`` -> ``Freq_1``).

Aufruf: altium_prj.py <projekt.PrjPCB>     (Übersicht: Instanzen, Netze, Befunde)
"""
from __future__ import annotations

import os
import re
import sys
from collections import defaultdict

import altium_schdoc as asch
from refsort import refdes_key

REPEAT = re.compile(r"^\s*Repeat\(\s*([^,()]+?)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)\s*$", re.I)
NOT_FITTED = "1"                                       # Variation Kind=1: nicht bestückt


def read_ini(path):
    """.PrjPCB als {Abschnitt: {Schlüssel: Wert}} (UTF-8 mit BOM, sonst Latin-1).
    Eigener Leser: configparser stolpert über '%' und doppelte Schlüssel."""
    raw = open(path, "rb").read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    out, cur = {}, None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            cur = out.setdefault(line[1:-1], {})
        elif cur is not None and "=" in line:
            k, v = line.split("=", 1)
            cur[k.strip()] = v
    return out


def _bool(v, default=False):
    return default if v is None else str(v).strip() not in ("0", "", "F", "False")


def channel_name(fmt, component, index, prefix=""):
    """RefDes/Netzname in einem Kanal nach dem Altium-Format (``$Component_$ChannelIndex``).
    ``$ChannelAlpha`` = A, B, …; ``$ChannelPrefix`` = Name des Blocksymbols."""
    alpha = ""
    n = index
    while n > 0:
        n, r = divmod(n - 1, 26)
        alpha = chr(65 + r) + alpha
    return (fmt.replace("$ComponentPrefix", re.sub(r"\d.*$", "", component))
               .replace("$Component", component)
               .replace("$ChannelIndex", str(index))
               .replace("$ChannelAlpha", alpha)
               .replace("$ChannelPrefix", prefix))


def is_single_sheet(path):
    """Einzelnes Blatt statt Projekt? (.SchDoc ohne .PrjPCB, z.B. ein in Altium
    gezeichnetes ExBD) - dann ein Ein-Blatt-Projekt ohne Varianten und Kanäle."""
    return str(path).lower().endswith(".schdoc")


def sheet_files(path):
    """Die .SchDoc-Dateien eines Projekts (absolut), ohne sie zu öffnen."""
    if is_single_sheet(path):
        return [os.path.abspath(path)]
    base = os.path.dirname(os.path.abspath(path))
    ini = read_ini(path)
    out = []
    for sec in sorted((s for s in ini if re.fullmatch(r"Document\d+", s)),
                      key=lambda s: int(s[8:])):
        rel = ini[sec].get("DocumentPath") or ""
        if rel.lower().endswith(".schdoc"):
            out.append(os.path.normpath(os.path.join(base, rel.replace("\\", os.sep))))
    return out


class Instance:
    """Eine eingebundene Blattinstanz (Wurzel oder Kind über ein Blocksymbol)."""

    def __init__(self, doc, parent=None, symbol=None, block=None, channel=None):
        self.doc = doc                                 # altium_schdoc.SchDoc
        self.parent = parent
        self.symbol = symbol                           # Blocksymbol im Elternblatt (dict)
        self.block = block                             # Block-Kürzel (None = Wurzel)
        self.channel = channel                         # Kanalindex (None = kein Kanal)
        self.children = []
        self.depth = 0 if parent is None else parent.depth + 1
        self.uid_path = (() if parent is None
                         else parent.uid_path + ((symbol or {}).get("unique_id") or "",))
        self.page = doc.name if block is None else f"{block}:{doc.name}"

    @property
    def channels(self):
        """Kanalindizes von außen nach innen (für verschachtelte Kanäle)."""
        out = [] if self.parent is None else self.parent.channels
        return out + ([self.channel] if self.channel is not None else [])


class Project:
    def __init__(self, path):
        self.path = path
        self.dir = os.path.dirname(os.path.abspath(path))
        self.name = os.path.splitext(os.path.basename(path))[0]
        ini = {} if is_single_sheet(path) else read_ini(path)
        design = ini.get("Design", {})
        self.settings = design
        self.channel_format = design.get("ChannelDesignatorFormatString") or "$Component_$ChannelIndex"
        self.power_first = _bool(design.get("PowerPortNamesTakePriority"))
        self.entry_names = _bool(design.get("AllowSheetEntryNetNames"), True)
        self.port_names = _bool(design.get("AllowPortNetNames"))
        self.findings = []                             # Projekt-Befunde (style_findings)

        # --- Blätter des Projekts
        self.doc_paths = sheet_files(path)
        self.docs = {}
        for p in self.doc_paths:
            if os.path.isfile(p):
                self.docs[os.path.basename(p).lower()] = asch.SchDoc(p)
            else:
                self.findings.append({"kind": "altium_sheet_missing",
                                      "issue": f"Blatt '{os.path.basename(p)}' aus dem Projekt fehlt",
                                      "hint": "Pfad in der .PrjPCB bzw. Ablage der .SchDoc prüfen."})

        # --- Varianten
        self.variants = {}
        for sec in sorted(s for s in ini if re.fullmatch(r"ProjectVariant\d+", s)):
            v = ini[sec]
            nf = set()
            for i in range(1, int(v.get("VariationCount") or 0) + 1):
                f = dict(t.split("=", 1) for t in (v.get(f"Variation{i}") or "").split("|")
                         if "=" in t)
                if f.get("Kind") == NOT_FITTED:
                    nf.add(f.get("UniqueId", "").strip())
            self.variants[v.get("Description") or sec] = nf
        cur = design.get("CurrentVariant")
        self.variant = cur if cur in self.variants else None

        self._build_tree()
        self._resolve_nets()

    # ------------------------------------------------------------ Hierarchie
    def _doc(self, fname):
        return self.docs.get(os.path.basename((fname or "").replace("\\", "/")).lower())

    def _build_tree(self):
        referenced = {os.path.basename((s["file"] or "").replace("\\", "/")).lower()
                      for d in self.docs.values() for s in d.sheet_symbols}
        roots = [d for k, d in self.docs.items() if k not in referenced]
        if not roots:
            raise ValueError("Altium-Projekt ohne Wurzelblatt (Blattverweise im Kreis?)")
        # Mehrere Wurzeln: das Blatt mit den meisten Blocksymbolen ist der Schaltplan,
        # die anderen sind lose Blätter derselben Ebene (Altium: flach daneben).
        roots.sort(key=lambda d: (-len(d.sheet_symbols), d.name.lower()))
        self.root = Instance(roots[0])
        self.instances = [self.root]
        # Wie oft wird jede Datei eingebunden? Mehrfach = Kanal.
        uses = defaultdict(int)
        for d in self.docs.values():
            for s in d.sheet_symbols:
                m = REPEAT.match(s["name"] or "")
                n = (int(m.group(3)) - int(m.group(2)) + 1) if m else 1
                uses[os.path.splitext(os.path.basename((s["file"] or "").replace("\\", "/")))[0]
                     .lower()] += n
        # Wie oft kommt ein Blocksymbol-Name vor? Eindeutig (U_AIN1 … U_AIN4) = der Name ist
        # schon der Kanal; mehrfach (zweimal „U_CH“) braucht das Kanal-Suffix zur Unterscheidung.
        sym_names = defaultdict(int)
        for d in self.docs.values():
            for s in d.sheet_symbols:
                sym_names[(s["name"] or "").upper()] += 1
        counter = defaultdict(int)
        taken = set()

        def visit(inst, chain):
            for s in inst.doc.sheet_symbols:
                child_doc = self._doc(s["file"])
                if child_doc is None:
                    self.findings.append({
                        "kind": "altium_sheet_missing", "page": inst.page,
                        "issue": f"Blocksymbol '{s['name']}' verweist auf '{s['file']}', "
                                 f"das nicht im Projekt steht",
                        "hint": "Blatt dem Projekt hinzufügen oder Verweis korrigieren."})
                    continue
                if child_doc.name.lower() in chain:
                    self.findings.append({"kind": "altium_recursion", "page": inst.page,
                                          "issue": f"Blattverweis im Kreis: {s['file']}"})
                    continue
                m = REPEAT.match(s["name"] or "")
                base = m.group(1) if m else (s["name"] or child_doc.name)
                key = child_doc.name.lower()
                if m:
                    chans = list(range(int(m.group(2)), int(m.group(3)) + 1))
                elif uses[key] > 1:
                    counter[key] += 1
                    chans = [counter[key]]
                else:
                    chans = [None]
                for ch in chans:
                    # Eigenes, eindeutig benanntes Blocksymbol je Kanal (U_AIN1 … U_AIN4):
                    # Altium nennt den Kanal nach dem Symbol, das Kanal-Suffix gehört nur an
                    # Bauteile/Netze. Repeat(…) und gleichnamige Symbole brauchen das Suffix.
                    unique = not m and sym_names[(s["name"] or "").upper()] == 1
                    blk = base if ch is None or unique else channel_name(self.channel_format, base, ch, base)
                    if blk in taken:                   # gleiches Kürzel woanders: Eltern davor
                        blk = f"{inst.block}_{blk}" if inst.block else f"{blk}_{len(taken)}"
                    taken.add(blk)
                    child = Instance(child_doc, inst, s, blk, ch)
                    inst.children.append(child)
                    self.instances.append(child)
                    visit(child, chain | {key})

        visit(self.root, {self.root.doc.name.lower()})
        self.by_page = {i.page: i for i in self.instances}

    # ------------------------------------------------------------ Bauteile
    def refdes(self, inst, designator):
        """Endgültiger RefDes eines Bauteils in dieser Instanz (Kanal-Format)."""
        rd = designator or ""
        for ch in inst.channels:
            rd = channel_name(self.channel_format, rd, ch, inst.block or "")
        return rd

    def net_label_name(self, inst, text):
        name = asch.plain_name(text)
        for ch in inst.channels:
            name = channel_name(self.channel_format, name, ch, inst.block or "")
        return name

    def not_fitted(self, inst, comp):
        if not self.variant:
            return False
        key = "\\" + "\\".join(inst.uid_path + (comp.get("unique_id") or "",))
        return key in self.variants[self.variant]

    def excluded_variants(self, inst, comp):
        key = "\\" + "\\".join(inst.uid_path + (comp.get("unique_id") or "",))
        return sorted(v for v, nf in self.variants.items() if key in nf)

    # ------------------------------------------------------------ Netze
    def _resolve_nets(self):
        """Globale Netze über alle Instanzen: DSU über (Instanz, Gruppe), Namen nach der
        Altium-Regel, projektweit eindeutig. Ergebnis: ``self.group_net[(i, g)]`` =
        Netzname (None für reine Grafik-Drähte ohne Bezeichner und Pins)."""
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb

        self.groups = {}                               # Instanz-Index -> [Gruppen]
        conn_cache = {}
        inst_ix = {id(inst): k for k, inst in enumerate(self.instances)}
        power = defaultdict(list)                      # globaler Name -> Knoten
        for k, inst in enumerate(self.instances):
            d = inst.doc
            if id(d) not in conn_cache:
                conn_cache[id(d)] = d.connectivity()
            gs = conn_cache[id(d)]
            self.groups[k] = gs
            by_label, by_port = defaultdict(list), defaultdict(list)
            pp = {p["index"]: p for p in d.power_ports}
            nl = {n["index"]: n for n in d.net_labels}
            po = {p["index"]: p for p in d.ports}
            for g, grp in enumerate(gs):
                find((k, g))
                for i in grp["labels"]:
                    by_label[asch.plain_name(nl[i]["text"])].append((k, g))
                for i in grp["ports"]:
                    by_port[asch.plain_name(po[i]["name"])].append((k, g))
                for i in grp["power"]:
                    if pp[i]["text"]:
                        power[asch.plain_name(pp[i]["text"])].append((k, g))
            for nodes in list(by_label.values()) + list(by_port.values()):
                for n in nodes[1:]:
                    union(nodes[0], n)
            # versteckte Pins hängen am Netz ihres HiddenNetName
            for p in d.pins:
                if p["hidden"] and p["hidden_net"]:
                    power[p["hidden_net"]].append(("hidden", k, p["index"], p["hidden_net"]))
        for nodes in power.values():
            for n in nodes[1:]:
                union(nodes[0], n)

        # Port im Kind <-> Blatteintrag am Blocksymbol im Eltern
        for inst in self.instances[1:]:
            k, pk = inst_ix[id(inst)], inst_ix[id(inst.parent)]
            ports = defaultdict(list)
            po = {p["index"]: p for p in inst.doc.ports}
            for g, grp in enumerate(self.groups[k]):
                for i in grp["ports"]:
                    ports[asch.plain_name(po[i]["name"])].append((k, g))
            sym_ix = inst.symbol["index"]
            entries = {e["index"]: e for e in inst.symbol["entries"]}
            seen = set()
            for g, grp in enumerate(self.groups[pk]):
                for s_ix, e_ix in grp["entries"]:
                    if s_ix != sym_ix:
                        continue
                    nm = asch.plain_name(entries[e_ix]["name"])
                    seen.add(nm)
                    if nm in ports:
                        for n in ports[nm]:
                            union((pk, g), n)
                    else:
                        self.findings.append({
                            "kind": "altium_entry_unmatched", "page": inst.parent.page,
                            "issue": f"Blatteintrag '{nm}' an '{inst.block}' hat keinen Port "
                                     f"gleichen Namens auf {inst.doc.name}",
                            "hint": "Port im Unterblatt anlegen oder Eintrag umbenennen "
                                    "(Synchronize Sheet Entries and Ports)."})
            for nm in sorted(set(ports) - seen):
                self.findings.append({
                    "kind": "altium_port_unmatched", "page": inst.page,
                    "issue": f"Port '{nm}' auf {inst.doc.name} hat am Blocksymbol "
                             f"'{inst.block}' keinen Blatteintrag",
                    "hint": "Blatteintrag ergänzen - sonst bleibt das Netz im Blatt."})

        # --- Mitglieder je globalem Netz sammeln
        members = defaultdict(list)
        for k, gs in self.groups.items():
            for g in range(len(gs)):
                members[find((k, g))].append((k, g))
        for nodes in power.values():
            for n in nodes:
                if n[0] == "hidden":
                    members[find(n)]                  # Netz existiert auch ohne Gruppe

        # Rang eines Bezeichners: (Priorität, Tiefe, Name); kleiner gewinnt
        lab_p, pow_p = (2, 1) if self.power_first else (1, 2)
        # (k, Pin-Index) -> (RefDes, Pin, Name, RefDes in der Blatt-Vorlage)
        self.pin_ref = {}
        for k, inst in enumerate(self.instances):
            d = inst.doc
            comps = {c["index"]: c for c in d.components}
            for p in d.pins:
                c = comps[p["owner_index"]]
                # Auto-Netzname nach dem Bauteil, nicht dem Teil (NetIC9_123, nicht IC9A)
                des = c["refdes"] or f"?{c['index']}"
                self.pin_ref[(k, p["index"])] = (self.refdes(inst, des), p["designator"],
                                                 asch.pin_label(p["name"]), des)
        # Blocksymbol -> eingebundene Kind-Instanzen (ein Repeat-Symbol hat mehrere)
        kids = defaultdict(list)
        for inst in self.instances[1:]:
            kids[(id(inst.parent), inst.symbol["index"])].append(inst)

        def tpl(inst, plain):
            """Name in der Blatt-Vorlage, wenn der Kanal ihn umbenannt hat, sonst ""."""
            return plain if inst.channels else ""

        def candidates(nodes):
            out, pins = [], []
            for n in nodes:
                if n[0] == "hidden":
                    _, k, pi, net = n
                    out.append((pow_p, self.instances[k].depth, net, ""))
                    pins.append(self.pin_ref[(k, pi)])
                    continue
                k, g = n
                inst, grp, d = self.instances[k], self.groups[k][g], self.instances[k].doc
                nl = {x["index"]: x for x in d.net_labels}
                pp = {x["index"]: x for x in d.power_ports}
                po = {x["index"]: x for x in d.ports}
                for i in grp["labels"]:
                    if nl[i]["text"]:
                        out.append((lab_p, inst.depth, self.net_label_name(inst, nl[i]["text"]),
                                    tpl(inst, asch.plain_name(nl[i]["text"]))))
                for i in grp["power"]:
                    if pp[i]["text"]:
                        out.append((pow_p, inst.depth, asch.plain_name(pp[i]["text"]), ""))
                if self.entry_names:
                    syms = {s["index"]: s for s in d.sheet_symbols}
                    for s_ix, e_ix in grp["entries"]:
                        e = next(e for e in syms[s_ix]["entries"] if e["index"] == e_ix)
                        # Eintrag an einem Kanal-Blocksymbol: das Netz gehört dem Kanal und
                        # trägt dessen Suffix (RELAY_NC an U_RELAY1A -> RELAY_NCA), sonst
                        # hießen die Netze aller Kanäle gleich.
                        ch = kids.get((id(inst), s_ix), [])
                        owner = ch[0] if len(ch) == 1 and ch[0].channel is not None else inst
                        out.append((3, inst.depth, self.net_label_name(owner, e["name"]),
                                    tpl(owner, asch.plain_name(e["name"]))))
                if self.port_names:
                    for i in grp["ports"]:
                        out.append((4, inst.depth, self.net_label_name(inst, po[i]["name"]),
                                    tpl(inst, asch.plain_name(po[i]["name"]))))
                pins += [self.pin_ref[(k, pi)] for pi in grp["pins"]]
            return out, pins

        named = {}                                     # Wurzel -> (Rang, Name, Pinzahl)
        self.net_template = {}                         # Wurzel -> Name in der Blatt-Vorlage
        for root, nodes in members.items():
            cands, pins = candidates(nodes)
            if cands:
                best = min(cands)
                named[root] = (best[:2], best[2], len(pins))
                if best[3]:
                    self.net_template[root] = best[3]
                # Nur gleichrangige Bezeichner konkurrieren; ein Label tiefer in der
                # Hierarchie weicht dem oberen still (Altium-Verhalten, kein Befund).
                others = sorted({c[2] for c in cands if c[:2] == best[:2] and c[2] != best[2]})
                if others:
                    k0 = next((n[0] for n in nodes if n[0] != "hidden"), 0)
                    self.findings.append({
                        "kind": "altium_net_multiple_names", "page": self.instances[k0].page,
                        "issue": f"Netz '{best[2]}' trägt weitere Bezeichner: {', '.join(others)}",
                        "hint": "Altium nimmt nur einen Namen; die anderen Labels/Power-Ports "
                                "benennen dasselbe Netz. Im CAD vereinheitlichen."})
            elif pins:
                rd, pn, _, des = min(pins, key=lambda t: (refdes_key(t[0]), refdes_key(t[1])))
                named[root] = ((9, 0), f"Net{rd}_{pn}", len(pins))
                if des != rd:
                    self.net_template[root] = f"Net{des}_{pn}"
        # Eindeutigkeit: gleicher Name an zwei Netzen -> der stärkere behält ihn
        by_name = defaultdict(list)
        for root, (rank, nm, npins) in named.items():
            by_name[nm].append((rank, -npins, root))
        self.net_names = {}
        for nm, lst in by_name.items():
            lst.sort(key=lambda t: (t[0], t[1], str(t[2])))
            self.net_names[lst[0][2]] = nm
            for rank, _, root in lst[1:]:
                k0 = next((n[0] for n in members[root] if n[0] != "hidden"), 0)
                inst = self.instances[k0]
                alt = f"{nm}_{inst.block or inst.doc.name}"
                self.net_names[root] = alt
                self.net_template.pop(root, None)      # Ersatzname gilt nur hier
                self.findings.append({
                    "kind": "altium_net_name_conflict", "page": inst.page,
                    "issue": f"Zwei getrennte Netze heißen '{nm}' -> dieses heißt hier '{alt}'",
                    "hint": "Net-Labels gelten in Altium nur auf ihrem Blatt; gleichnamige "
                            "Labels auf verschiedenen Blättern sind verschiedene Netze. "
                            "Eindeutig benennen oder per Port verbinden."})
        self.group_net = {}
        self.name_template = {}                        # Netzname -> Name in der Vorlage
        for root, nodes in members.items():
            if root in self.net_template and root in self.net_names:
                self.name_template[self.net_names[root]] = self.net_template[root]
            for n in nodes:
                if n[0] != "hidden":
                    self.group_net[n] = self.net_names.get(root)
        self.hidden_pins = defaultdict(list)            # Instanz-Index -> [(Pin-Index, Netz)]
        for nodes in power.values():
            for n in nodes:
                if n[0] == "hidden":
                    self.hidden_pins[n[1]].append((n[2], self.net_names.get(find(n))))
        self.instance_index = inst_ix

    @staticmethod
    def gate_of(comp):
        """Teilbuchstabe eines mehrteiligen Bauteils (A, B, …), sonst None."""
        if comp["n_parts"] > 1:
            return channel_name("$ChannelAlpha", "", comp["part_id"])
        return None

    def comp_refdes(self, inst, comp):
        """RefDes einer Teil-Instanz, wie Altium ihn zeigt: Teilbuchstabe direkt am
        Designator, das Kanal-Format darum (LD1A; im Kanal IC18A_1)."""
        return self.refdes(inst, (comp["refdes"] or f"?{comp['index']}")
                           + (self.gate_of(comp) or ""))

    def dependent_files(self):
        """Alle Dateien, aus denen das L1 entsteht (für den Build-Stempel)."""
        return list(dict.fromkeys([os.path.abspath(self.path)]
                                  + [d.path for d in self.docs.values()]))


_CACHE = {}


def load(path):
    """Projekt laden (gecacht über Pfad + mtime/size ALLER Blätter)."""
    key = os.path.abspath(path)
    hit = _CACHE.get(key)
    if hit and all(os.path.isfile(f) and _stamp(f) == s for f, s in hit[0].items()):
        return hit[1]
    prj = Project(path)
    _CACHE.clear()
    _CACHE[key] = ({f: _stamp(f) for f in prj.dependent_files()}, prj)
    return prj


def _stamp(f):
    st = os.stat(f)
    return (st.st_mtime, st.st_size)


def main(argv):
    if not argv:
        sys.stderr.write(__doc__)
        return 2
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    prj = load(argv[0])
    print(f"Projekt {prj.name}: {len(prj.docs)} Blätter, Variante {prj.variant!r} "
          f"(von {', '.join(prj.variants) or '-'}), Kanal-Format {prj.channel_format}")
    for inst in prj.instances:
        print(f"  {'  ' * inst.depth}{inst.page}  ({len(inst.doc.components)} Bauteile"
              + (f", Kanal {inst.channel}" if inst.channel is not None else "") + ")")
    names = sorted({n for n in prj.group_net.values() if n}, key=refdes_key)
    print(f"Netze: {len(names)}")
    for f in prj.findings:
        print(f"  [{f['kind']}] {f.get('page', '')}: {f['issue']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
