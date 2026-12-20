"""
build_l1_edif.py - L1-Import aus EDIF 2.0.0 (OrCAD/Pulsonix-Export) statt PDF.

Warum EDIF statt PDF? Das EDIF trägt die Schaltplan-Struktur EXPLIZIT:
  - Instanz-Orientierung (orientation R90/R270/MX ...) -> Symbole korrekt gedreht.
  - Wire-Segmente PRO NETZ (figure WIRE) -> keine fehlenden/erfundenen Leitungen,
    keine geometrische Netz-Validierung nötig.
  - Pin-Koordinaten exakt aus der Symbol-Definition (connectLocation dot).
  - Ports/GND/Power/Testpunkte sind eigene Zell-Instanzen (DGND/VCC/SIGNAL/
    INPUT/TESTPUNKT) MIT Orientierung -> kein Raten mehr.

Die Ausgabe ist DASSELBE L1-Schema wie build_l1.py (PDF-Pfad), damit render_l1.py
und pin_circuit_check.py unverändert funktionieren. PDF-Pfad bleibt als Alternative.

Aufruf: build_l1_edif.py <datei.edf> <out_l1.json> [seite]
  seite: EDIF-Seitenname (z.B. "B6:Page1") ODER ein Refdes (z.B. D1) -> dessen Blatt.
"""
from refsort import sort_refs                     # natürliche RefDes-Ordnung
import sys
import json
import re
from collections import defaultdict, Counter

import edif
import conventions
from rkm import parse_rkm, rkm_value

# 0-Ω-Widerstände (replace_zero_ohm) und NetTies (build, `merge_net_ties`) verschmelzen
# ist eine Projekt-Einstellung: project.cix Block `import:` (zero_ohm_short,
# merge_net_ties), Standardwerte und Bedeutung in schematic_source.IMPORT_DEFAULTS.
# NetTies (auch Sternpunkt/Star Point; Erkennung über `net_tie_part_regex` der Kunden-
# Konvention) sind im LAYOUT eine Brücke auf einen zentralen Punkt, im SCHALTPLAN trennen
# sie zwei Netznamen.

# Blätter OHNE ein einziges Bauteil überspringen: reine Dokumentations-/Deckblätter
# (Revisionstabelle, Legende, Stempel). Sie tragen keine Schaltung, also nichts zu
# prüfen und nichts zu zeichnen — im Blattverzeichnis und im ExBD stehen sie nur im
# Weg. Erkannt wird das am Inhalt (null Bauteile), NICHT am Blattnamen.
SKIP_EMPTY_SHEETS = True


def is_empty_sheet(l1):
    """Blatt ohne Bauteile? Grafik und Texte allein machen keine Schaltung."""
    return not ((l1 or {}).get("components") or [])


# Kanonisches Kürzel des Wurzelblatts. Der Blattname selbst ist KEIN Merkmal: bei Board A
# heißt das Top-Level-Schematic „TOP", bei Board D „19". Wer wissen will, ob ein Blatt
# die Wurzel ist, fragt `top_page_names()` — und vergleicht danach gegen TOP_BLOCK.
TOP_BLOCK = "TOP"


def top_page_names(tree):
    """Namen der TOP-Blätter (Hierarchie-Wurzel), aus der STRUKTUR gelesen.

    Reihenfolge der Quellen:
      1. der `design`-Knoten — EDIF nennt dort die Wurzel-Cell; deren Blätter sind die
         obersten (ein Deckblatt neben dem Top-Schaltplan liegt in derselben Cell),
      2. sonst die Cell mit Blättern, auf die kein Blocksymbol zeigt
         (`instance -> viewRef/cellRef`) — die Wurzel des Verweisbaums,
      3. sonst ein Blatt, das tatsächlich „TOP" heißt.
    """
    cell_pages, keys = {}, {}
    for c in edif.find_all(tree, "cell"):
        pgs = [edif.name_of(pg) for pg in edif.find_all(c, "page")]
        if pgs:
            cid = edif.rename_id(c) or edif.name_of(c)
            cell_pages.setdefault(cid, []).extend(pgs)
            keys[cid] = _cell_keys(c)
    if not cell_pages:
        return set()

    roots = [cid for cid, ks in keys.items()
             for d in edif.find_all(tree, "design")
             for cr in edif.find_all(d, "cellRef")
             if str(cr[1]).lstrip("&").upper() in ks]
    if not roots:                                      # kein design-Knoten: Verweise zählen
        seen = {str(cr[1]).lstrip("&").upper()
                for inst in edif.find_all(tree, "instance")
                for cr in edif.find_all(inst, "cellRef")}
        roots = [cid for cid, ks in keys.items() if not (ks & seen)]
    out = {pg for r in dict.fromkeys(roots) for pg in cell_pages[r]}
    if out:
        return out
    return {pg for pgs in cell_pages.values() for pg in pgs if pg == TOP_BLOCK}


def cell_display_names(tree):
    """EDIF-Token einer Cell (GROSSBUCHSTABEN) -> Anzeigename des Herstellers:
    `SENSOR_45_RC` -> `Sensor-RC`. Ein cellRef nennt immer den Token; wer den
    Klartext zeigen will (Blocktitel im Navigator, ExBD), schlägt ihn hier nach."""
    out = {}
    for c in edif.find_all(tree, "cell"):
        tok = (edif.rename_id(c) or "").lstrip("&").upper()
        if tok:
            out[tok] = edif.name_of(c) or tok
    return out


def _cell_keys(cell):
    """Beide Schreibweisen einer Cell in GROSSBUCHSTABEN: der Anzeigename ('ADC+Ernie')
    UND der EDIF-Token ('ADC_43_ERNIE'). Ein cellRef nennt den Token, eine Blattliste
    den Anzeigenamen — wer beide Seiten vergleicht, braucht beide Formen."""
    return {str(x).upper() for x in (edif.name_of(cell), edif.rename_id(cell)) if x}


def sheet_cells(tree):
    """Namen aller Cells, die ein eigenes Blatt tragen (GROSS geschrieben).

    Damit erkennt man ein Blocksymbol daran, WORAUF es zeigt: eine Instanz, deren
    cellRef auf eine solche Cell verweist, ist ein Unterblatt-Container und kein
    Bauteil. Das ersetzt die Annahme, Blockkürzel begännen mit „B" — bei Board D
    heißen sie „Buttons", „Battery Input", „BLE Modul" …
    """
    return {k for c in edif.find_all(tree, "cell") if edif.find_all(c, "page")
            for k in _cell_keys(c)}


def block_of_page(page_name, tops=()):
    """Blattname -> Block-Kürzel: 'B6:Page1' -> 'B6'. Das Wurzelblatt bekommt immer das
    kanonische Kürzel TOP, egal wie es im CAD heißt — daran hängt überall die
    Unterscheidung „Container oder echte Schaltung?"."""
    if page_name in (tops or ()):
        return TOP_BLOCK
    return page_name.split(":")[0] if page_name else page_name

# Kanonische Rastereinheit aller L1-Koordinaten, in EDIF-Einheiten (1 EDIF-Einheit =
# 254 nm = 0,01 Mil): 5000 = 50 Mil = 1,27 mm. Ein 2-Pol-Symbol spannt damit in JEDEM
# Projekt 8 Einheiten (400 Mil).
#
# Warum nicht einfach das erkannte Platzierungsraster des Blatts? Weil das eine reine
# Zeichner-Einstellung ist: Board A ist auf 50 Mil gezeichnet, Board D auf 25 Mil, in
# einem Board D-Blatt sogar auf 10 Mil. Stünden die L1-Koordinaten in diesem Raster,
# hänge jede physikalische Größe daran — Symbolkörper, Schrift- und Strichstärken
# im Renderer, die Spannweiten-Prüfung der Symbolbibliothek und jeder in
# Rastereinheiten geeichte Schwellwert (Ex-Marker-Toleranz, Interface-Clustering).
# Board D kam so mit doppelt so langen Widerständen und halb so großer Schrift heraus.
# QUANTISIERT wird weiterhin auf dem erkannten Raster (verlustfrei); erst das Ergebnis
# wird in die kanonische Einheit umgerechnet — L1-Koordinaten sind darum Vielfache von
# pitch/UNIT_PT und nicht mehr zwingend ganzzahlig.
UNIT_PT = 5000


# Versorgungs-/Masse-Netz allein nach dem Namen: beim Import je Blatt gibt es die
# Potential-Tabelle noch nicht (sie entsteht im globalen Netzmodell). Echte Symbole
# gewinnen hier ohnehin vorher (signal_refs kind power/gnd, siehe _canon).
from potentials import name_is_rail as _is_power_net


def _bridged_parts(cn, pins_on_net, skip):
    """Bauteile, die mit ZWEI VERSCHIEDENEN Pins an den beiden Netzen `cn` hängen.

    Genau die werden von einer 0R zwischen diesen Netzen überbrückt: ihr Pfad über
    das Bauteil ist danach kurzgeschlossen. `skip` = die 0R selbst. Rückgabe:
    [{refdes, pin_a, pin_b}] mit den PIN-NAMEN (Nummer als Rückfall), sortiert."""
    if len(cn) != 2 or cn[0] == cn[1]:
        return []
    side = []
    for nm in cn:
        d = {}
        for rd, pin, pin_name in pins_on_net.get(nm, ()):
            if rd != skip:
                d.setdefault(rd, (pin, pin_name))
        side.append(d)
    out = []
    for rd in sorted(set(side[0]) & set(side[1])):
        (pa, na), (pb, nb) = side[0][rd], side[1][rd]
        if pa == pb:                                    # derselbe Pin -> nichts überbrückt
            continue
        out.append({"refdes": rd, "pin_a": na or pa, "pin_b": nb or pb})
    return out


def replace_zero_ohm(l1, conv=None):
    """0R-Widerstände (value == 0R, 2-polig) in einem L1-Dict durch einen SHORT ERSETZEN:
    Bauteil ENTFERNEN, seine beiden Pin-Netze FUSIONIEREN (kanonisch: Power > echter Name
    > Auto-Name) und grafisch eine LEITUNG zwischen den Pins durchziehen. Mutiert l1
    in-place (components, nets, wires_grid, wires_net, signal_refs, net_flags, test_points,
    net_labels, junctions_grid) und hängt style_findings an. Von überall aufrufbar (L1-Import
    UND ExBD), idempotent (keine 0R -> no-op). Rückgabe: Anzahl ersetzter 0R."""
    conv = conv or conventions.load()
    comps = l1.get("components", [])
    # NUR bestückte 0R ersetzen: ein DNP-0R (nicht bestückt) ist eine OFFENE Stelle
    # (z.B. Not-/Test-Brücke), KEIN Short. DNP wird von merge_report gesetzt (Bauteil in
    # der EDIF, aber nicht in der bestückten BOM/CSV). Ohne CSV ist dnp unbekannt (None).
    # Ein 0R MIT Ex-Attribut ist kein Verdrahtungsbehelf, sondern eine Aussage: der
    # Entwickler erklärt hier eine Domänengrenze (typisch bei einer Trennung im
    # Rückleiter, die man sonst im Schaltplan nicht sieht — links und rechts derselben
    # Stelle sollen zwei Netznamen und zwei Netzklassen stehen). Würde man ihn zum Short
    # auflösen, verschwände genau diese Aussage samt der beiden Netznamen.
    z0 = [c for c in comps if c.get("kind") == "R" and c.get("value_si") == 0
          and len(c.get("pins", [])) == 2 and not c.get("dnp") and not c.get("ex")]
    kept = [c["refdes"] for c in comps if c.get("kind") == "R" and c.get("value_si") == 0
            and len(c.get("pins", [])) == 2 and not c.get("dnp") and c.get("ex")]
    if kept:
        l1.setdefault("style_findings", []).append(
            {"kind": "zero_ohm_declared", "refs": sort_refs(kept),
             "issue": f"0 Ω mit Ex-Attribut bleibt als erklärte Domänengrenze stehen "
                      f"(nicht zum Short aufgelöst): {', '.join(sort_refs(kept))}"})
    if not z0:
        return 0
    net_of, pins_on_net = {}, defaultdict(list)
    for n in l1.get("nets", []):
        for nd in n["nodes"]:
            net_of[(nd["refdes"], nd["pin"])] = n["name"]
            pins_on_net[n["name"]].append((nd["refdes"], nd["pin"], nd.get("pin_name")))
    parent = {}

    def _f(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    specs = []                                          # (refdes, [na, nb], [grid_a, grid_b])
    for c in z0:
        cn = [net_of.get((c["refdes"], p["pin"])) for p in c["pins"]]
        if not all(cn):
            continue
        specs.append((c["refdes"], cn, [tuple(p["grid"]) for p in c["pins"]]))
        if cn[0] != cn[1]:
            parent[_f(cn[0])] = _f(cn[1])
    if not specs:
        return 0
    groups = defaultdict(set)
    for nm in list(parent):
        groups[_f(nm)].add(nm)

    sym_nets = {s["name"].upper() for s in l1.get("signal_refs", [])  # Netze mit Power/GND-Symbol
                if s.get("kind") in ("power", "gnd") and s.get("name")}  # (case-insensitiv: VIN=Vin)

    def _canon(grp):
        syms = sorted(n for n in grp if n.upper() in sym_nets)       # echtes Supply-Symbol gewinnt
        if syms:
            return syms[0]
        powers = sorted(n for n in grp if _is_power_net(n))          # sonst Power-Name
        if powers:
            return powers[0]
        named = sorted(n for n in grp if not conv.is_auto_net(n))
        return named[0] if named else sorted(grp)[0]
    rename, canon_of = {}, {}
    for grp in groups.values():
        c0 = _canon(grp)
        for nm in grp:
            canon_of[nm] = c0
            if nm != c0:
                rename[nm] = c0

    wires = l1.setdefault("wires_grid", [])
    wire_net = l1.setdefault("wires_net", [])
    findings = l1.setdefault("style_findings", [])
    remove = set()
    for refdes, cn, grids in specs:
        c0 = canon_of.get(cn[0], cn[0])
        remove.add(refdes)
        if len(grids) == 2 and grids[0] != grids[1]:                # Leitung statt Bauteil
            wires.append([list(grids[0]), list(grids[1])])
            wire_net.append(c0)
        power_tie = all(_is_power_net(nm) for nm in cn)
        extra = " ; ACHTUNG: verbindet ZWEI Power-Netze -> evtl. Konfig-0R" if power_tie else ""
        ctr = [round(sum(g[0] for g in grids) / len(grids)),        # Mitte des entfernten Bauteils
               round(sum(g[1] for g in grids) / len(grids))] if grids else None
        sf = {
            "refdes": refdes,
            "pos_grid": ctr,
            "issue": "0R als Short ersetzt: %s -> '%s'%s"
                     % (" + ".join(dict.fromkeys(cn)), c0, extra),
            "hint": "0R-Widerstand als Short ersetzt: Bauteil entfernt, Netze vereint "
                    "(Power-Name bleibt), Leitung durchgezogen. Einstellbar in der "
                    "Projekt-Konfiguration (0-Ω-Widerstände verschmelzen)."}
        # Liegen BEIDE Netze an zwei verschiedenen Pins DESSELBEN Bauteils, dann
        # überbrückt die 0R dieses Bauteil — sein Signalpfad ist damit wirkungslos.
        # Reiner FAKT, die Bewertung macht checks/import_findings.py. Ein Tie zweier
        # Power-Netze (VDDIN<->VDDANA, zwei Massepins) ist die legitime Ausnahme und
        # wird über `power_tie` unterschieden, nicht hier ausgefiltert.
        bridged = _bridged_parts(cn, pins_on_net, skip=refdes)
        if bridged:
            sf["kind"] = "zero_ohm_bridges_part"
            sf["power_tie"] = power_tie
            sf["bridged"] = bridged
            sf["issue"] += " ; überbrückt " + ", ".join(
                "%s (%s <-> %s)" % (b["refdes"], b["pin_a"], b["pin_b"]) for b in bridged)
        findings.append(sf)
    l1["components"] = [c for c in comps if c["refdes"] not in remove]
    merged, order = {}, []                              # Rename + Netze mergen + Knoten strippen
    for n in l1.get("nets", []):
        nm = rename.get(n["name"], n["name"])
        n["name"] = nm
        n["nodes"] = [nd for nd in n["nodes"] if nd["refdes"] not in remove]
        if nm in merged:
            merged[nm]["nodes"].extend(n["nodes"])
        else:
            merged[nm] = n; order.append(nm)
    l1["nets"] = [merged[nm] for nm in order]
    l1["wires_net"] = [rename.get(x, x) if x else x for x in l1.get("wires_net", [])]
    for key_list, key in (("net_flags", "name"), ("signal_refs", "name"),
                          ("test_points", "net"), ("net_labels", "name")):
        for it in l1.get(key_list, []):
            if it.get(key) in rename:
                it[key] = rename[it[key]]
    endpt = defaultdict(int)                            # Junctions neu (Brücken-Endpunkte mit)
    for seg in l1.get("wires_grid", []):
        endpt[tuple(seg[0])] += 1; endpt[tuple(seg[1])] += 1
    l1["junctions_grid"] = [list(p) for p, cnt in endpt.items() if cnt >= 2]
    return len(remove)


# Zell-Namensprefixe der Nicht-Bauteil-Symbole (Flags/Ports/Testpunkte).
FLAG_GND = ("DGND", "AGND", "GND")
FLAG_PWR = ("VCC", "VDD", "DVDD", "AVDD", "VDDA", "VBAT", "POWER")
PORTLIKE = ("SIGNAL", "INPUT", "OUTPUT", "BIDIR", "PORT", "OFFPAGE", "OFF-PAGE")
TESTPT = ("TESTPUNKT", "TESTPOINT", "TP")


def orient_xy(x, y, o):
    """EDIF-Orientierung auf lokale Symbolkoordinaten anwenden (CCW-Rotationen,
    MX = Spiegelung an X-Achse). Rückgabe (x', y')."""
    if o == "R0" or o is None:
        return (x, y)
    if o == "R90":
        return (-y, x)
    if o == "R180":
        return (-x, -y)
    if o == "R270":
        return (y, -x)
    if o == "MX":
        return (x, -y)
    if o == "MY":
        return (-x, y)
    if o == "MXR90":                                   # MX dann R90
        return (y, x)
    if o == "MYR90":                                   # MY dann R90
        return (-y, -x)
    if o == "R45":                                     # selten (Deko) - grob als R0
        return (x, y)
    return (x, y)


def port_token(node):
    """EDIF-TOKEN eines Port-Knotens — genau die Zeichenkette, mit der portRef,
    portImplementation und portInstance den Pin ansprechen. Nicht der Klartext:
    `(port (rename PC14_45_OSC32_IN "PC14-OSC32_IN"))` hat den Token
    `PC14_45_OSC32_IN` (`_45_` ist Dezimal-ASCII für '-'), der Anzeigename steht
    daneben. Beide Seiten brauchen denselben Schlüssel, sonst findet die Pin-Nummer
    ihren Pin nicht."""
    return edif.unescape(str(edif.rename_id(node) or ""))


def build_symbols(tree):
    """cell-rename-id -> {prefix, part, ports{token:(x,y)}, pinnum{token:desig},
    pinname{token:klartext}, bbox}. Alle drei Abbildungen tragen den EDIF-TOKEN als
    Schlüssel (siehe port_token), weil jede Referenz im Blatt ihn nennt."""
    cells = {}
    for c in edif.find_all(tree, "cell"):
        rid = edif.rename_id(c)
        view = edif.kid(c, "view")
        iface = edif.kid(view, "interface") if view else None
        if not iface:
            continue
        desig = edif.kid(iface, "designator")
        prefix = str(desig[1]) if desig and len(desig) > 1 else None
        sym = edif.kid(iface, "symbol")
        ports = {}
        if sym:
            for pi in edif.kids(sym, "portImplementation"):
                nm = port_token(pi)
                cl = edif.kid(pi, "connectLocation")
                pt = edif.first_pt(cl) if cl else None
                if nm and pt:
                    ports[nm] = pt
        # `pinname` hält den Klartext des Herstellers ("VREF-", "PC14-OSC32_IN");
        # ohne ihn stünde der escapte Token in Zeichnung, Bericht und Netzliste.
        pinnum, pinname = {}, {}
        for p in edif.kids(iface, "port"):
            tok = port_token(p)
            if not tok:
                continue
            d = edif.kid(p, "designator")
            pinnum[tok] = str(d[1]) if d and len(d) > 1 else None
            pinname[tok] = edif.name_of(p) or tok
        bbox = None
        if sym:
            bb = edif.kid(sym, "boundingBox")
            pts = edif.find_all(bb, "pt") if bb else []
            if len(pts) >= 2:
                bbox = [int(pts[0][1]), int(pts[0][2]), int(pts[1][1]), int(pts[1][2])]
        ct = edif.kid(c, "cellType")
        cells[rid] = {"prefix": prefix, "part": edif.name_of(c),
                      "celltype": str(ct[1]) if ct and len(ct) > 1 else None,
                      "ports": ports, "pinnum": pinnum, "pinname": pinname, "bbox": bbox}
    return cells


def cell_role(cellid, prefix):
    """Klassifiziert ein Symbol als Bauteil / gnd / power / port / testpoint."""
    up = (cellid or "").upper().lstrip("&")
    if up.startswith(TESTPT) or (prefix or "").upper() == "TP":
        return "testpoint"
    if up.startswith(FLAG_GND):
        return "gnd"
    if up.startswith(FLAG_PWR):
        return "power"
    if up.startswith(PORTLIKE):
        return "signal"
    return "component"


def instance_info(inst):
    """(refdes, cellid, orientation, origin_pt) einer Instanz."""
    d = edif.kid(inst, "designator")
    refdes = None
    if d:
        sd = edif.kid(d, "stringDisplay")
        refdes = str(sd[1]) if sd and len(sd) > 1 else (str(d[1]) if len(d) > 1 else None)
    cr = edif.find_all(inst, "cellRef")
    cellid = str(cr[0][1]) if cr else None
    tr = edif.kid(inst, "transform")
    o = edif.kid(tr, "orientation") if tr else None
    orient = str(o[1]) if o else "R0"
    origin = edif.first_pt(edif.kid(tr, "origin")) if tr and edif.kid(tr, "origin") else (0, 0)
    return refdes, cellid, orient, origin


def instance_pinnum(inst, sym):
    """Pin-Nummern einer Instanz: token -> Nummer. Die Nummer an der Instanz
    (`portInstance` -> `designator`) geht vor der Zelle. Pulsonix legt Stecker gern als
    einpolige Gatter an (X18A … X18EN): die Zelle nennt dann für ihren einen Port ALLE
    Nummern ("1 2 3 … 144"), welche davon dieses Gatter ist, steht nur an der Instanz."""
    pinnum = dict(sym.get("pinnum") or {})
    for pi in edif.kids(inst, "portInstance"):
        tok = port_token(pi)
        d = edif.kid(pi, "designator")
        sd = edif.kid(d, "stringDisplay") if d else None
        nr = str(sd[1]) if sd and len(sd) > 1 else (str(d[1]) if d and len(d) > 1
                                                     and isinstance(d[1], str) else None)
        if tok and nr:
            pinnum[tok] = nr
    return pinnum


def _first_str(node):
    """Erstes String-Literal (edif.Str) irgendwo im Teilbaum, oder None."""
    if isinstance(node, edif.Str):
        return str(node)
    if isinstance(node, list):
        for x in node:
            r = _first_str(x)
            if r is not None:
                return r
    return None


def ex_attr(inst):
    """Ex-Attribut einer Instanz -> "ja" | "con" | "docu" | None (MASSGEBLICH für
    Ex-Relevanz; ersetzt die alten gestrichelten Kreise). Pulsonix exportiert den
    Wert als Anzeigetext "Ex=<wert>" (nur wenn das Attribut auf sichtbar steht).
      ja   = eigensicherheitsrelevantes Bauteil
      con  = Interface-/Grenzklemme (eigensichere I/O)
      docu = zum Verständnis behalten (z.B. Trafo/Isolator)"""
    for p in edif.kids(inst, "property"):
        if edif.name_of(p) != "Ex":
            continue
        raw = _first_str(edif.kid(p, "string"))
        if raw:
            return (raw.split("=", 1)[1] if "=" in raw else raw).strip().lower()
    return None


def refdes_base(inst, refdes):
    """RefDes des Bauteils ohne Gatter: der Export hängt die Gatterkennung an
    (C21A, X7A) und nennt sie in der Property 'Designator' ("A")."""
    for p in edif.kids(inst, "property"):
        if edif.name_of(p) == "Designator":
            gate = _first_str(edif.kid(p, "string")) or ""
            if gate and refdes and refdes.endswith(gate) and len(refdes) > len(gate):
                return refdes[:-len(gate)]
    return refdes


def ex_find(node):
    """Wie ex_attr, aber sucht die 'Ex'-Property REKURSIV (z.B. Testpunkt-Flags, wo
    das Attribut an der verschachtelten Symbol-Instanz hängt statt direkt am Knoten)."""
    for p in edif.find_all(node, "property"):
        if edif.name_of(p) != "Ex":
            continue
        raw = _first_str(edif.kid(p, "string"))
        if raw:
            return (raw.split("=", 1)[1] if "=" in raw else raw).strip().lower()
    return None


# Welche Einheit der WERT eines Bauteils hat. Bei Quarzen/Resonatoren/Oszillatoren
# ist das die Frequenz — die Lastkapazität steht zwar auch im Part-Namen
# ("4MHZ00_CSTCR_0%50_39pF"), ist aber ein Nebenwert.
_UNIT = {"R": "Ω", "C": "F", "L": "H", "OSC": "Hz", "Q": "Hz"}


def refine_kind(part, kind):
    """DIN 40719 'Z' (kind OSC) fasst Quarze/Resonatoren UND Filter zusammen. Trägt der
    Part-Name keine Frequenz, aber eine Induktivität ('CC2824 _470UH_…_LAIRD',
    'TRAFO_…_475UH_…'), ist es eine Drossel bzw. ein Übertrager -> kind L. Allgemeines
    Wissen (Einheit des Werts), keine Library-Konvention."""
    if kind != "OSC":
        return kind
    units = {parse_rkm(t)[1] for t in (part or "").split("_")}
    return "L" if "H" in units and "Hz" not in units else kind


def value_of(part, kind):
    """Wert (display + SI + RKM) aus dem Part-Namen. Der Wert steht je nach Bauform in
    einem anderen Token: '100NF_0603_...' (1. Token) vs. 'SPULE_2UH20_...' /
    'FERRIT_220R_...' (2. Token). Daher ALLE '_'-Tokens durch parse_rkm schicken und
    das mit passender Einheit (kind: R->Ω, C->F, L->H) bevorzugen, sonst das erste."""
    toks = (part or "").split("_")
    want = _UNIT.get(kind)
    first = None
    for t in toks:
        si, u = parse_rkm(t)
        if si is None:
            continue
        if first is None:
            first = (t, si, u)
        if u == want:
            return t, si, rkm_value(si, kind, t)
    if first:                                          # Einheit passt nicht zum kind (z.B.
        t, si, u = first                               # Ferrit 220R) -> Roh-Token statt Henry
        return t, si, t
    return (toks[0] if toks else ""), None, (toks[0] if toks else "")


def cardinal(dx, dy):
    return ("right" if dx > abs(dy) else "left" if -dx > abs(dy)
            else "down" if dy > 0 else "up")


def placeholder_component(refdes, kind, part, origin_grid, names, pinnum, conv):
    """Synthetisiert einen beschrifteten Platzhalter-Kasten für ein Bauteil OHNE
    EDIF-Symbolgeometrie (z.B. defekter/leerer Symbol-Export eines manuell
    editierten Blocksymbols). Ports werden aus der Interface-Liste links/rechts
    verteilt, der Kasten sitzt am Instanz-Ursprung. NICHT CAD-genau (Position/
    Größe geschätzt, Pins evtl. unverbunden) — nur damit der Block im Review
    sichtbar bleibt; begleitet von einem style_finding. Markiert via
    `placeholder: True` (Renderer zeichnet gestrichelt)."""
    ogx, ogy = origin_grid
    pitch, w = 4, 16
    x0, x1 = ogx - w // 2, ogx + w // 2
    nL = (len(names) + 1) // 2
    left, right = names[:nL], names[nL:]

    def column(items):
        k = len(items)
        return [ogy - ((k - 1) / 2.0) * pitch + i * pitch for i in range(k)]

    pins = []
    for side_x, side in ((x0, left), (x1, right)):
        for nm, y in zip(side, column(side)):
            pins.append({"pin": pinnum.get(nm) or nm, "grid": [side_x, round(y)],
                         "role": (conv.pin_role(nm) if conv else None), "pin_name": nm})
    ys = [p["grid"][1] for p in pins] or [ogy]
    bbox = [x0, min(ys) - 2, x1, max(ys) + 2]
    disp, si, rkm = value_of(part, kind)
    return {"refdes": refdes, "kind": kind, "part": part,
            "value_display": disp, "value_si": si, "value_rkm": rkm,
            "article_no": None, "bbox_grid": bbox, "pins": pins,
            "device_subtype": None, "placeholder": True}


# Rekonstruktion geometrieloser (Platzhalter-)Blöcke aus gleichnamigen Netzen:
#   CATCH = max. Kante-zu-Kante-Abstand (Rastereinheiten), in dem ein freies
#           Leitungsende eines GETEILTEN Netzes (GND/VDD/…) noch dem vorläufigen
#           Blockkörper zugeschlagen wird.
#   RATIO    = Länge:Quer eines Kastens, dessen Gegenkante keine Pins trägt
#              (Pins nur auf EINER Achse -> unbekannte Dimension = bekannte/RATIO).
#   MINSHORT = Mindestlänge der Kurzseite (Rastereinheiten).
#   CM       = Eckabstand: kein Pin sitzt näher als CM an einer Blockecke.
BLOCK_RECON_CATCH = 10
BLOCK_RECON_RATIO = 1.5
BLOCK_RECON_MINSHORT = 6
BLOCK_RECON_CM = 2


def _reconstruct_blocks(placeholders, net_segs, occupied,
                        catch=BLOCK_RECON_CATCH):
    """Position + Größe geometrieloser Blöcke aus den gleichnamigen TOP-Netzen ableiten.

    Ein hierarchischer Blockport verbindet sich über den PORTNAMEN mit dem gleichnamigen
    Elternnetz. Verliert das defekte Blocksymbol seine Ports (0 Ports/Null-BBox im
    Export), endet dieses Netz an einem FREIEN Leitungsende (globaler Grad 1) genau dort,
    wo der Blockpin läge. `net_segs` = {NETZNAME_GROSS: [(a,b), …]} ALLER Netz-WIRE-
    Segmente (auch der knotenlosen Stichnetze zu portlosen Blöcken). Je Block sind die
    Kandidaten die freien Enden seiner gleichnamigen Netze; der DICHTESTE Cluster bestimmt
    den Ort (verstreute Versorgungs-/GND-Enden hängen sich nur nah am Kern an, bis `catch`).

    Jeder Pin liegt GENAU AUF einer Kante: die Kante (L/R/T/B) folgt aus der Richtung des
    anschließenden Leitungsarms (Leitung geht nach links weg -> linke Kante), die Kante
    selbst liegt auf den Pin-Koordinaten. Nur so zeichnet `ic_symbol()` die Stummel
    waagerecht/senkrecht. Eine Kante ohne Pins wird über RATIO/MINSHORT in die von den
    Leitungen ABGEWANDTE Richtung aufgezogen; CM hält Pins von den Ecken fern.
    Aktualisiert die rekonstruierbaren Platzhalter in-place (bbox_grid, pins,
    placeholder=False, reconstructed=True); nicht rekonstruierbare bleiben Platzhalter."""
    from collections import defaultdict, Counter
    RATIO, MINSHORT, CM = BLOCK_RECON_RATIO, BLOCK_RECON_MINSHORT, BLOCK_RECON_CM
    # Globaler Grad + Netz + Leitungsarm-Richtung je Punkt (Grad-1-Punkt = genau ein Segment).
    gdeg = Counter()
    pt_net, armdir = {}, defaultdict(set)
    for nm, segs in net_segs.items():
        for a, b in segs:
            gdeg[a] += 1; gdeg[b] += 1
            pt_net[a] = nm; pt_net[b] = nm
            dx, dy = b[0] - a[0], b[1] - a[1]
            L = max(abs(dx), abs(dy)) or 1
            armdir[a].add((round(dx / L), round(dy / L)))
            armdir[b].add((round(-dx / L), round(-dy / L)))
    free_by_net = defaultdict(list)                        # NETZNAME -> [freie Enden] (Grad 1, unbelegt)
    for p, d in gdeg.items():
        if d == 1 and p not in occupied:
            free_by_net[pt_net[p]].append(p)

    def bbox_of(pts):
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        return [min(xs), min(ys), max(xs), max(ys)]

    def edge_dist(bb, p):
        dx = max(bb[0] - p[0], p[0] - bb[2], 0)
        dy = max(bb[1] - p[1], p[1] - bb[3], 0)
        return (dx * dx + dy * dy) ** 0.5

    def cluster(pts, thr):                                 # Single-Linkage über L1-Abstand
        parent = list(range(len(pts)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]; i = parent[i]
            return i
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                if abs(pts[i][0] - pts[j][0]) + abs(pts[i][1] - pts[j][1]) <= thr:
                    parent[find(i)] = find(j)
        groups = defaultdict(list)
        for i, p in enumerate(pts):
            groups[find(i)].append(p)
        return list(groups.values())

    used = set()                                           # global vergebene freie Enden
    for blk in placeholders:
        cand = {}                                          # freies Ende -> Pinname (= Netzname)
        for p in blk["pins"]:
            for e in free_by_net.get((p["pin_name"] or "").upper(), []):
                if e not in used:
                    cand.setdefault(e, p["pin_name"])
        if not cand:
            continue                                       # nicht rekonstruierbar -> Platzhalter
        pts = list(cand)
        clusters = cluster(pts, catch)
        core = max(clusters, key=lambda cl: (len({cand[e] for e in cl}), len(cl)))
        corebb = bbox_of(core)
        keep = set(core) | {e for e in pts if e not in core and edge_dist(corebb, e) <= catch}
        used |= keep

        desig = {(p["pin_name"] or "").upper(): p["pin"] for p in blk["pins"]}
        role = {(p["pin_name"] or "").upper(): p.get("role") for p in blk["pins"]}
        x = [p[0] for p in keep]; y = [p[1] for p in keep]

        # Jeden Pin über seine Leitungsarm-Richtung (zeigt vom Block WEG) einer KANTE
        # zuordnen: Arm nach links -> linke Kante, nach oben (grid -y) -> obere Kante usw.
        def edge_of(pt):
            ax = ay = 0
            for dx, dy in armdir.get(pt, ()):
                ax += dx; ay += dy
            if abs(ax) >= abs(ay):
                return "L" if ax < 0 else "R"
            return "T" if ay < 0 else "B"
        eg = {e: edge_of(e) for e in keep}
        Lx = [p[0] for p in keep if eg[p] == "L"]; Rx = [p[0] for p in keep if eg[p] == "R"]
        Ty = [p[1] for p in keep if eg[p] == "T"]; By = [p[1] for p in keep if eg[p] == "B"]

        # Kanten MIT Pins liegen AUF den Pins (Pins damit exakt auf der Kante, nach außen).
        left = min(Lx) if Lx else None; right = max(Rx) if Rx else None
        top = min(Ty) if Ty else None; bot = max(By) if By else None
        xspan, yspan = max(x) - min(x), max(y) - min(y)
        if left is None and right is None:                 # keine L/R-Pins -> Breite = x-Spanne (+Eckrand)
            left, right = min(x) - CM, max(x) + CM
        if top is None and bot is None:                    # keine O/U-Pins -> Höhe = y-Spanne (+Eckrand)
            top, bot = min(y) - CM, max(y) + CM
        # Fehlende Gegenkante über die 1.5-Regel (Kasten ~1.5x länger längs der Pinreihe,
        # mind. MINSHORT) zur Blockinnenseite (weg von der populierten Pin-Kante) aufziehen.
        if left is None:
            left = right - max(round(yspan / RATIO), MINSHORT)
        elif right is None:
            right = left + max(round(yspan / RATIO), MINSHORT)
        if top is None:
            top = bot - max(round(xspan / RATIO), MINSHORT)
        elif bot is None:
            bot = top + max(round(xspan / RATIO), MINSHORT)
        # Eckabstand: an populierten Kanten die Quer-Ausdehnung ÜBER die äußersten Pins
        # hinaus sichern, damit kein Pin in der Ecke sitzt (der Renderer zöge ihn sonst schräg).
        vert = [p for p in keep if eg[p] in ("L", "R")]
        horz = [p for p in keep if eg[p] in ("T", "B")]
        if vert:
            top = min(top, min(p[1] for p in vert) - CM); bot = max(bot, max(p[1] for p in vert) + CM)
        if horz:
            left = min(left, min(p[0] for p in horz) - CM); right = max(right, max(p[0] for p in horz) + CM)

        blk["pins"] = [{"pin": desig.get(name.upper(), name), "grid": [e[0], e[1]],
                        "role": role.get(name.upper()), "pin_name": name}
                       for e, name in ((e, cand[e]) for e in keep)]
        blk["bbox_grid"] = [left, top, right, bot]         # Pins liegen AUF den Kanten (Stummel nach außen)
        blk["placeholder"] = False
        blk["reconstructed"] = True


def build(edif_path, page_sel=None, conv=None, tree=None, merge_net_ties=False):
    conv = conv or conventions.load()                  # Kunden-/Library-Konventionen
    # tree optional vorgeparst übergeben (ExBD baut alle Blätter -> die 3-MB-Datei
    # nicht je Blatt neu parsen). Ohne tree: wie bisher aus edif_path lesen.
    if tree is None:
        tree = edif.parse_file(edif_path)
    cells = build_symbols(tree)
    sheet_cellids = sheet_cells(tree)                  # Blocksymbol = Instanz einer Cell MIT Blatt
    pages = {edif.name_of(p): p for p in edif.find_all(tree, "page")}

    # Seite wählen: direkter Name, sonst Blatt mit dem gesuchten Refdes.
    page = None
    if page_sel and page_sel in pages:
        page = pages[page_sel]
    elif page_sel:
        for nm, pg in pages.items():
            for inst in edif.find_all(pg, "instance"):
                if instance_info(inst)[0] == page_sel:
                    page, page_sel = pg, nm
                    break
            if page:
                break
    if page is None:                                   # Standard: größtes Blatt
        page_sel, page = max(pages.items(), key=lambda kv: len(edif.find_all(kv[1], "instance")))

    insts = edif.kids(page, "instance")                # NUR direkte Bauteil-Instanzen
    ports = edif.kids(page, "portImplementation")      # Ports/Flags/Signal-Refs/Testpunkte
    nets_raw = edif.find_all(page, "net")

    id_of = {edif.rename_id(inst): inst for inst in insts}

    # --- NetTies (auch Sternpunkt/Star Point) ----------------------------------------
    # Im LAYOUT eine Brücke auf einen zentralen Punkt, im SCHALTPLAN trennt der NetTie
    # zwei Netznamen (Pulsonix-Zellen 'NetTie', 'STERNPUNKT_nPLG'). Die Symbole werden
    # RefDes-LOS exportiert (kein designator) -> hier auf Zell-Ebene erkannt
    # (conv.is_net_tie über den Part-Namen), nicht über die Bauteilliste. Was dann
    # passiert, entscheidet merge_net_ties: Bauteil kind NETTIE (Standard) oder Short.
    def _cid_norm(cid):
        return (cid or "").lstrip("&").upper()
    cells_norm = {_cid_norm(k): v for k, v in cells.items()}   # Instanz-cellRef ('NETTIE')
    tie_cellids = {k for k, c in cells_norm.items() if conv.is_net_tie(c.get("part"))}   # weicht vom
    tie_rids, tie_part_of, tie_inst = set(), {}, {}            # cells-Key ('&NETTIE') ab -> normalisieren
    if tie_cellids:
        for inst in insts:
            r, cid, orient, origin = instance_info(inst)
            if _cid_norm(cid) in tie_cellids:
                rid = edif.rename_id(inst)
                sym = cells_norm.get(_cid_norm(cid), {})
                tie_rids.add(rid)
                tie_part_of[rid] = sym.get("part") or cid
                tie_inst[rid] = (sym, orient, origin)   # aufgelöstes Symbol -> Kurzschluss-Brücke
    tie_touch = defaultdict(set)                        # tie-rid -> berührte Netznamen

    def tie_refdes(rid):
        """Ersatz-RefDes eines NetTie (im CAD RefDes-los): 'NetTie' + Instanznummer.
        Pulsonix vergibt die Instanz-IDs (I00148) projektweit eindeutig, das ExBD
        schlüsselt Bauteile über den RefDes."""
        m = re.fullmatch(r"I0*(\d+)", rid or "")
        return "NetTie" + (m.group(1) if m else "_" + str(rid))

    # --- Rastererkennung: Pitch/Origin aus Wire-Endpunkten + Pin-Punkten -----------
    raw_pts = []
    for net in nets_raw:
        for fig in edif.find_all(net, "figure"):
            if fig[1] == "WIRE":
                for pt in edif.find_all(fig, "pt"):
                    raw_pts.append((int(pt[1]), int(pt[2])))
    xs = [p[0] for p in raw_pts] or [0]
    ys = [p[1] for p in raw_pts] or [0]
    ox, oy = min(xs), min(ys)

    # Raster-Pitch: EIN gemeinsames Raster über BEIDE Achsen (Schaltplan-Raster ist
    # quadratisch). Kombiniert + coarsest-first macht die Erkennung robust gegen eine
    # Minderheit off-grid platzierter Bauteile: früher ließ die getrennte Prüfung +
    # min(x,y) schon ~11% Ausreißer auf einer Achse den Pitch auf 1000 kollabieren
    # (Blatt dann 5x zu groß gerendert).
    def detect_pitch(residuals):
        for P in (10000, 5000, 2500, 2000, 1250, 1000):
            if sum(1 for v in residuals if v % P == 0) / len(residuals) >= 0.9:
                return P
        return 1000
    pitch = detect_pitch([x - ox for x in xs] + [y - oy for y in ys])

    unit = pitch / UNIT_PT                              # kanonische Einheiten je Rasterschritt

    def G(x, y):                                        # EDIF-Koordinate -> kanonische Einheit
        # erst auf das erkannte Raster quantisieren (verlustfrei), dann in die feste
        # physikalische Einheit umrechnen (siehe UNIT_PT). Y-Flip: EDIF Y-up -> SVG Y-down.
        return [round(round((x - ox) / pitch) * unit, 4),
                round(round(-(y - oy) / pitch) * unit, 4)]

    # --- Bauteile (direkte Instanzen) ----------------------------------------------
    components, net_flags, signal_refs, test_points, net_labels = [], [], [], [], []
    style_findings = []
    pending_recon = []                                 # geometrielose Blöcke -> aus Netznamen rekonstruieren
    refdes_of_id = {}
    ignored_rids = set()                                # kundenspezifisch ignoriert (PREFORM …)
    for inst in insts:
        rid = edif.rename_id(inst)
        refdes, cellid, orient, origin = instance_info(inst)
        is_tie = rid in tie_rids and not merge_net_ties   # NetTie bleibt Bauteil
        if is_tie:
            refdes = tie_refdes(rid)
        refdes_of_id[rid] = refdes
        sym = cells.get(cellid) or (cells_norm.get(_cid_norm(cellid), {}) if is_tie else {})
        if not refdes:                                 # Titelblock/Ripper/Deko -> kein Bauteil
            continue
        if conv.is_ignored(sym.get("part")):           # Kunde PREFORM_* u.ä.: früh raus (nicht rendern)
            ignored_rids.add(rid)
            continue
        ex = ex_attr(inst)                             # Ex-Attribut (ja/con/docu) — maßgeblich

        def place(pt, orient=orient, origin=origin):   # lokal -> absolut -> Raster
            rx, ry = orient_xy(pt[0], pt[1], orient)
            return G(origin[0] + rx, origin[1] + ry)

        kind = "NETTIE" if is_tie else refine_kind(sym.get("part"), conv.kind_of(refdes, sym.get("part")))
        sym_ports = sym.get("ports") or {}             # NICHT `ports` (das sind die Seiten-Flags!)
        bb = sym.get("bbox")
        bb_ok = bool(bb) and bb[2] != bb[0] and bb[3] != bb[1]   # nicht-entartete BBox
        if not sym_ports and not bb_ok:                # WEDER Pins NOCH BBox (leerer/defekter
            # Symbol-Export, z.B. manuell editiertes Blocksymbol B5/B8): NICHT stillschweigend
            # weglassen -> synthetisierter Platzhalter am Instanz-Ursprung + lautes Finding.
            pname_of = sym.get("pinname") or {}
            names = [pname_of.get(t) or t for t in sym.get("pinnum", {})]
            by_name = {pname_of.get(t) or t: nr for t, nr in sym.get("pinnum", {}).items()}
            components.append(placeholder_component(
                refdes, kind, sym.get("part"), G(origin[0], origin[1]),
                names, by_name, conv))
            components[-1]["ex"] = ex
            components[-1]["refdes_base"] = refdes_base(inst, refdes)
            if _cid_norm(cellid) in sheet_cellids:
                components[-1]["sheet_block"] = True
            pending_recon.append(components[-1])       # Geometrie später aus gleichnamigen Netzen ableiten
            continue

        # `sym_ports` ist nach TOKEN geschlüsselt; angezeigt und geprüft wird der Klartext.
        sym_pname = sym.get("pinname") or {}
        pinnum = instance_pinnum(inst, sym)
        pins = [{"pin": pinnum.get(tok) or sym_pname.get(tok) or tok, "grid": place(ppt),
                 "role": conv.pin_role(sym_pname.get(tok) or tok),
                 "pin_name": sym_pname.get(tok) or tok} for tok, ppt in sym_ports.items()]
        if bb_ok:                                       # echte BBox -> CAD-genauer Umriss
            corners = [place((bb[0], bb[1])), place((bb[2], bb[1])),
                       place((bb[2], bb[3])), place((bb[0], bb[3]))]
            gxs = [c[0] for c in corners]; gys = [c[1] for c in corners]
            bbox_grid = [min(gxs), min(gys), max(gxs), max(gys)]
        else:
            gxs = [p["grid"][0] for p in pins] or [0]; gys = [p["grid"][1] for p in pins] or [0]
            bbox_grid = [min(gxs) - 1, min(gys) - 1, max(gxs) + 1, max(gys) + 1]
        if not pins:                                    # BBox da, aber keine Pin-Koordinaten
            # (z.B. Steckverbinder X1A-D, Pulsonix-Multi-Pin mit portRef "1 2 3 4"): Umriss
            # CAD-genau; Pins werden unten aus den Netz-Leitungsenden auf der BBox abgeleitet.
            style_findings.append({
                "refdes": refdes, "kind": "pins_from_wires",
                "issue": "Pin-Koordinaten fehlen im EDIF-Symbol -> Kasten (CAD-genau) "
                         "gezeichnet, Pins aus den Netz-Leitungsenden abgeleitet",
                "hint": "Der EDIF-Export dieses Symbols enthält eine BBox, aber keine "
                        "connectLocation je Pin (Pulsonix-Multi-Pin-Connector). Die Anschlüsse "
                        "werden aus den anliegenden Netz-Leitungsenden rekonstruiert."})
        disp, si, rkm = value_of(sym.get("part"), kind)
        components.append({"refdes": refdes, "refdes_base": refdes_base(inst, refdes),
                           "kind": kind, "part": sym.get("part"),
                           **conv.split_part(sym.get("part")),
                           "value_display": disp, "value_si": si, "value_rkm": rkm,
                           # Kunden-Override Pseudo-Name -> MPN (Anzeige; part bleibt CAD-getreu)
                           "mpn_override": conv.mpn_override(sym.get("part")),
                           "article_no": None, "bbox_grid": bbox_grid, "pins": conv.fill_pin_roles(sym.get("part"), pins), "ex": ex,
                           "device_subtype": conv.subtype_of(sym.get("part"), pins, kind),
                           "jumper_closed": conv.jumper_closed(sym.get("part"), pins)})
        if _cid_norm(cellid) in sheet_cellids:          # Unterblatt-Container (Renderer: lila Kasten)
            components[-1]["sheet_block"] = True
        if is_tie:
            components[-1]["net_tie"] = True           # Ex-Analyse: mit Ex-Attribut = erklärte Grenze
            components[-1]["value_display"] = components[-1]["value_rkm"] = None

    # --- Netze + Wires (ZUERST: Flag-Orientierung braucht die Leitungsrichtung) -----
    # wire_isbus: Segment gehört zu einem BUS-Netz. EDIF markiert Busse/Buendel mit
    # einem (array ...)-Kind am Netz -> der GANZE (oft L-förmige) Bus-Pfad steckt in
    # dieser einen WIRE-Figur. Das ist zuverlässiger als die Ripper-/Ketten-Heuristik
    # (die z.B. den vertikalen Abzweig zum Block verpasst) und wird unten einbezogen.
    nets, wires, wire_net, wire_isbus = [], [], [], []
    for net in nets_raw:
        nm = edif.name_of(net)
        is_arr = edif.kid(net, "array") is not None    # Bus-/Buendel-Netz
        joined = edif.kid(net, "joined")
        nodes, external = [], []
        had_ignored = False                            # Netz berührte ein ignoriertes (PREFORM-)Symbol
        for pr in edif.kids(joined, "portRef") if joined else []:
            ir = edif.kid(pr, "instanceRef")
            pname = edif.unescape(str(pr[1]))          # EDIF-'&'-Escape (z.B. &1 -> 1)
            if ir:
                rid = str(ir[1])
                if rid in ignored_rids:                # PREFORM u.ä.: Knoten nicht ins Netz
                    had_ignored = True
                    continue
                if rid in tie_rids:                    # NetTie-Pin -> Netz merken
                    tie_touch[rid].add(nm)
                refdes = refdes_of_id.get(rid)
                if refdes and rid in id_of:
                    sym = cells.get(instance_info(id_of[rid])[1], {})
                    disp = (sym.get("pinname") or {}).get(pname) or pname
                    nodes.append({"refdes": refdes,
                                  "pin": instance_pinnum(id_of[rid], sym).get(pname) or disp,
                                  "pin_name": disp})
        if not nodes and not external and had_ignored:  # verwaist NUR wegen PREFORM -> ganz weg (inkl. Stub-Wires)
            continue
        # Node-lose Netze OHNE PREFORM-Bezug (Busse verbinden über Ripper, hierarchische
        # Block-Stubs zu portlosen Symbolen) NICHT verwerfen: die Topologie ist leer, aber
        # die WIRE-Geometrie (dicke Bus-Linien, Blockanschlüsse) MUSS erhalten bleiben.
        nets.append({"name": nm, "is_port": False, "external_refs": external, "nodes": nodes})
        for fig in edif.find_all(net, "figure"):
            if fig[1] != "WIRE":
                continue
            for path in edif.find_all(fig, "path"):
                pts = edif.find_all(path, "pt")
                for a, b in zip(pts, pts[1:]):
                    seg = [G(int(a[1]), int(a[2])), G(int(b[1]), int(b[2]))]
                    wires.append(seg)
                    wire_net.append(nm)
                    wire_isbus.append(is_arr)

    keep = [i for i, s in enumerate(wires) if s[0] != s[1]]   # entartete (Nulllängen-) raus
    wires = [wires[i] for i in keep]                   # Parallel-Arrays MIT filtern (Index-Sync)
    wire_net = [wire_net[i] for i in keep]
    wire_isbus = [wire_isbus[i] for i in keep]
    # Leitungsrichtungen je Punkt (Einheitsvektoren der abgehenden Wire-Arme) PLUS
    # Bauteil-Pin-Beine (Richtung zum Bauteilkörper) — so bekommt ein Flag, das direkt
    # auf einem Bauteil-Pin sitzt (ohne eigene Leitung), trotzdem die richtige Richtung.
    wiredir = defaultdict(set)
    for (ax, ay), (bx, by) in wires:
        dx, dy = bx - ax, by - ay
        L = max(abs(dx), abs(dy))
        u = (round(dx / L), round(dy / L))
        wiredir[(ax, ay)].add(u)
        wiredir[(bx, by)].add((-u[0], -u[1]))
    for c in components:
        if not c["pins"]:                                     # pinlos (BBox-only/Platzhalter)
            continue
        gxs = [p["grid"][0] for p in c["pins"]]; gys = [p["grid"][1] for p in c["pins"]]
        cx, cy = sum(gxs) / len(gxs), sum(gys) / len(gys)      # Körper-Schwerpunkt
        for p in c["pins"]:
            px, py = p["grid"]
            dx, dy = cx - px, cy - py
            if dx or dy:
                L = max(abs(dx), abs(dy))
                wiredir[(px, py)].add((round(dx / L), round(dy / L)))

    # --- Ports/Flags/Signal-Refs/Testpunkte (portImplementation der Seite) ----------
    # Ein portImplementation nennt seinen Anschluss nur mit dem EDIF-TOKEN
    # (`(name &_36_861)`). Den Klartext trägt entweder das gleichnamige Netz
    # (`(net (rename &_36_861 "$861"))`) oder — bei hierarchischen Anschlüssen ohne
    # eigenes Netz auf diesem Blatt — die Port-Liste der Zell-Schnittstelle, die
    # `build_symbols` schon als `pinname` mitführt. Ohne diese Auflösung stünde der
    # Token als Flag-Beschriftung im Schaltplan und als Testpunkt-Name im Bericht.
    net_display = {t.upper(): d for c in cells.values()
                   for t, d in (c.get("pinname") or {}).items()}
    for net in nets_raw:
        tok = port_token(net)
        if tok:
            net_display[tok.upper()] = edif.name_of(net) or tok
    for pi in ports:
        tok = edif.name_of(pi) or ""
        name = net_display.get(tok.upper(), tok)
        cl = edif.kid(pi, "connectLocation")
        cpt = edif.first_pt(cl) if cl else None        # ABSOLUTE Anschlussposition
        if not cpt:
            continue
        pos = G(*cpt)
        nested = edif.kid(pi, "instance")
        ncr = edif.find_all(nested, "cellRef") if nested else []
        ncell = str(ncr[0][1]) if ncr else None
        role = cell_role(ncell, cells.get(ncell, {}).get("prefix")) if ncell else "signal"
        # Orientierung = WEG von der Leitung: das Symbol zeigt entgegengesetzt zu der
        # Richtung, in der die Leitung in den Schaltkreis läuft (CAD-unabhängig,
        # robust gegen fehlende Zell-Geometrie).
        dirs = wiredir.get(tuple(pos))
        if dirs:
            ix = sum(d[0] for d in dirs); iy = sum(d[1] for d in dirs)   # in den Kreis
            orient_card = cardinal(-ix, -iy) if (ix or iy) else "down"
        else:
            orient_card = "down"
        pex = ex_find(pi)                              # Ex-Attribut am Flag/Testpunkt (z.B. con)
        if role == "testpoint":
            # TP-Refdes bevorzugt aus dem Designator der verschachtelten Symbol-Instanz
            # (z.B. TP19); nur wenn der Export ihn nicht enthält, Netzname als Fallback.
            td = edif.kid(nested, "designator") if nested else None
            tsd = edif.kid(td, "stringDisplay") if td else None
            tp_ref = (str(tsd[1]) if tsd and len(tsd) > 1 else
                      (str(td[1]) if td and len(td) > 1 else None)) or name
            test_points.append({"refdes": tp_ref, "net": name, "pos_grid": pos, "ex": pex})
        else:
            signal_refs.append({"name": name, "pos_grid": pos, "kind": role,
                                "orient": orient_card, "bidirectional": False, "ex": pex})
            net_flags.append({"name": name, "pos_grid": pos})

    # --- Geometrielose Blöcke aus gleichnamigen Netzen rekonstruieren ---------------
    # (jetzt sind Netze/Wires UND Flags/Testpunkte bekannt -> belegte Punkte korrekt).
    if pending_recon:
        occupied = set()
        for c in components:
            if c.get("placeholder"):                   # eigene (Platzhalter-)Pins zählen nicht als belegt
                continue
            for p in c["pins"]:
                occupied.add(tuple(p["grid"]))
        for coll in (signal_refs, test_points, net_flags):
            for e in coll:
                occupied.add(tuple(e["pos_grid"]))
        # ALLE Netz-WIRE-Segmente (auch knotenlose Stichnetze zu portlosen Blöcken, die oben
        # bei der Netz-/Wire-Bildung verworfen wurden) direkt aus nets_raw sammeln.
        recon_segs = defaultdict(list)
        for net in nets_raw:
            nm = edif.name_of(net)
            if not nm:
                continue
            for fig in edif.find_all(net, "figure"):
                if fig[1] != "WIRE":
                    continue
                for path in edif.find_all(fig, "path"):
                    pts = edif.find_all(path, "pt")
                    for a, b in zip(pts, pts[1:]):
                        ga = tuple(G(int(a[1]), int(a[2])))
                        gb = tuple(G(int(b[1]), int(b[2])))
                        if ga != gb:
                            recon_segs[nm.upper()].append((ga, gb))
        _reconstruct_blocks(pending_recon, recon_segs, occupied)
        for blk in pending_recon:
            if blk.get("reconstructed"):
                style_findings.append({
                    "refdes": blk["refdes"],
                    "issue": "EDIF-Symbolgeometrie fehlt -> Position/Größe aus den "
                             "gleichnamigen Netzen rekonstruiert (nicht CAD-genau)",
                    "hint": "Der EDIF-Export dieses Blocksymbols enthält keine Geometrie "
                            "(0 Ports / Null-BBox). Position und Grösse wurden aus den freien "
                            "Leitungsenden der gleichnamigen Netze abgeleitet (hierarchische "
                            "Port=Netz-Verbindung). Zur CAD-genauen Darstellung Symbol im CAD "
                            "neu exportieren (vermutlich Pulsonix-Export-Defekt)."})
            else:
                style_findings.append({
                    "refdes": blk["refdes"],
                    "issue": "EDIF-Symbolgeometrie fehlt (0 Ports / Null-BBox im Export) "
                             "-> Platzhalter gezeichnet",
                    "hint": "Der EDIF-Export dieses (Block-)Symbols enthält keine Geometrie "
                            "(weder Pin-Koordinaten noch BBox) und keine gleichnamigen Netze "
                            "zur Rekonstruktion. Position/Grösse NICHT CAD-genau; Symbol im CAD "
                            "prüfen/neu exportieren (vermutlich Pulsonix-Export-Defekt)."})

    # --- Ripper (45°-Bus-Terminals) + Bus-Erkennung --------------------------------
    # Ripper = Zelle cellType RIPPER (XRIP*): Diagonale Port&1(Bus)->Port&2(Signal).
    # Mehrere Ripper auf einer Linie (gleiche Zeile/Spalte) => dort liegt ein BUS.
    rip_diag, rip_bus = [], []                          # Diagonalen; Bus-Anschlusspunkte (grid)
    for inst in insts:
        r, cid, orient, origin = instance_info(inst)
        sym = cells.get(cid, {})
        if sym.get("celltype") != "RIPPER":
            continue
        pts = list(sym.get("ports", {}).values())
        if len(pts) < 2:
            continue
        pa = orient_xy(pts[0][0], pts[0][1], orient); pb = orient_xy(pts[1][0], pts[1][1], orient)
        a = G(origin[0] + pa[0], origin[1] + pa[1]); b = G(origin[0] + pb[0], origin[1] + pb[1])
        rip_diag.append([a, b])
        rip_bus.append(tuple(a))                        # Port &1 (0,0) = Bus-Seite
    # Ripper-Anschlusspunkte je Bus-Zeile/-Spalte MIT ihrer Ausdehnung merken: ein Bus
    # ist NICHT die ganze unendliche Rasterzeile, sondern nur der Lauf ZWISCHEN seinen
    # Rippern. Sonst wird jede zufällig höhengleiche Leitung (z.B. die Verbindung
    # zweier Abblock-Cs) fälschlich als Bus gewertet.
    rip_row_x = defaultdict(list)                       # Bus-Zeile y -> [x der Ripper]
    rip_col_y = defaultdict(list)                       # Bus-Spalte x -> [y der Ripper]
    for x, y in rip_bus:
        rip_row_x[y].append(x); rip_col_y[x].append(y)
    bus_rows = {y for y, xs in rip_row_x.items() if len(xs) >= 2}
    bus_cols = {x for x, ys in rip_col_y.items() if len(ys) >= 2}
    _BUS_SPAN_TOL = 1                                   # Raster-Toleranz an den Bus-Enden

    def _in_row_span(y, xlo, xhi):                      # x-Bereich [xlo,xhi] berührt den Bus-Lauf?
        xs = rip_row_x[y]
        return xlo <= max(xs) + _BUS_SPAN_TOL and xhi >= min(xs) - _BUS_SPAN_TOL

    def _in_col_span(x, ylo, yhi):
        ys = rip_col_y[x]
        return ylo <= max(ys) + _BUS_SPAN_TOL and yhi >= min(ys) - _BUS_SPAN_TOL

    # --- Gruppen-Rahmen + Titel (Seiten-commentGraphics) ---------------------------
    # Gruppen = Rechteck-Polygone mit property "GROUPS"; Titel = nächstes kurzes
    # annotate an einer horizontalen Kante (Notizen sind lange Sätze -> ausgefiltert).
    groups_grid = []
    cg = edif.kid(page, "commentGraphics")
    if cg:
        anns = []
        for a in edif.kids(cg, "annotate"):
            sd = edif.kid(a, "stringDisplay")
            if sd and len(sd) > 1 and isinstance(sd[1], str) and edif.first_pt(sd):
                anns.append((str(sd[1]), edif.first_pt(sd)))
        for f in edif.kids(cg, "figure"):
            if not any(s[1] == "GROUPS" for s in edif.find_all(f, "string") if len(s) > 1):
                continue
            poly = edif.find_all(f, "polygon")
            if not poly:
                continue
            pts = [(int(p[1]), int(p[2])) for p in edif.find_all(poly[0], "pt")]
            xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
            m = 800
            cand = [(min(abs(py - y0), abs(py - y1)), t)
                    for t, (px, py) in anns
                    if x0 - m <= px <= x1 + m and y0 - m <= py <= y1 + m and len(t) <= 30]
            title = min(cand)[1] if cand else ""
            g0, g1 = G(x0, y0), G(x1, y1)                # Y-Flip -> Rechteck neu ordnen
            groups_grid.append([min(g0[0], g1[0]), min(g0[1], g1[1]),
                                max(g0[0], g1[0]), max(g0[1], g1[1]), title])

    # --- Grafische Ex-Kennzeichnung ------------------------------------------------
    # WIE ein Bauteil im Schaltplan als eigensicherheitsrelevant markiert wird, ist
    # KUNDENSPEZIFISCH und steht deshalb in der Library (conv.ex_marker), nicht hier:
    # Kunde zeichnet einen gestrichelten Kreis (EDIF: commentGraphics-Figur mit der
    # Property DASHED, darin eine (circle ptA ptB) = Durchmesser-Enden). Ohne Eintrag
    # in der Library-Konvention findet keine grafische Erkennung statt.
    marker = conv.ex_marker() or {}
    ex_circles = []                                    # [cx, cy, r] in Rastereinheiten
    styles = Counter()                                 # welche Linienstile trugen die Kreise
    for (ax, ay), (bx, by), style in marker_circles(page, marker):
        c = G((ax + bx) / 2, (ay + by) / 2)
        r = ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 / 2 / UNIT_PT
        ex_circles.append([c[0], c[1], round(r, 2)])
        styles[style or "—"] += 1

    # Zuordnung Kreis -> Bauteil: Mittelpunkt der Bauteil-BBox innerhalb des Kreises.
    # Ein Kreis darf MEHRERE Bauteile umfassen (ein umrandetes R-Paar teilt sich einen).
    # Ergebnis steht in `ex_marked` — einem EIGENEN Feld, das der spätere Report-Merge
    # NICHT überschreibt (der setzt `ex`). Erst `apply_ex_marking` führt beide zusammen.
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
                  "unmatched": [ex_circles[i] for i in range(len(ex_circles))
                                if i not in matched]}

    # Bus = (1) orthogonale Segmente auf einer Ripper-Zeile/-Spalte PLUS (2) Ketten aus
    # Netz-Pfad-Segmenten, deren beide Kettenenden auf Bus-Linien liegen: 45°-Ecken (und
    # kurze Geraden), die zwei Bus-Läufe verbinden. So bleibt der Bus über Ecken hinweg
    # durchgehend dick. Ripper-Anzapfungen sind separate rip_diag (nicht in wires) und
    # werden daher nie fälschlich als Bus erfasst.
    def _onbus(p):
        x, y = p
        return ((y in bus_rows and _in_row_span(y, x, x)) or
                (x in bus_cols and _in_col_span(x, y, y)))
    # (0) Segmente eines (array)-Bus-Netzes sind IMMER Bus (ganzer Pfad, inkl. Ecken/
    #     Abzweig zum Block); (1) Ripper-Zeile/-Spalte INNERHALB des Bus-Laufs; (2) Ketten.
    is_bus = [wire_isbus[i]
              or (ay == by and ay in bus_rows and _in_row_span(ay, min(ax, bx), max(ax, bx)))
              or (ax == bx and ax in bus_cols and _in_col_span(ax, min(ay, by), max(ay, by)))
              for i, ((ax, ay), (bx, by)) in enumerate(wires)]
    free = [i for i, f in enumerate(is_bus) if not f]
    parent = {}

    def _find(p):
        parent.setdefault(p, p)
        while parent[p] != p:
            parent[p] = parent[parent[p]]; p = parent[p]
        return p
    for i in free:                                     # Ketten aus freien Segmenten bilden
        parent[_find(tuple(wires[i][0]))] = _find(tuple(wires[i][1]))
    anchors = defaultdict(set)                          # Bus-Linien-Berührungen je Kette
    for i in free:
        for p in (tuple(wires[i][0]), tuple(wires[i][1])):
            if _onbus(p):
                anchors[_find(p)].add(p)
    for i in free:                                     # Kette verbindet >=2 Bus-Linienpunkte -> Bus
        if len(anchors.get(_find(tuple(wires[i][0])), ())) >= 2:
            is_bus[i] = True

    buses_out, norm_wires, norm_net = [], [], []
    for i, seg in enumerate(wires):
        (ax, ay), (bx, by) = seg
        if is_bus[i]:                                  # Bus-Name mehrdeutig (mehrere Signale) -> leer
            buses_out.append({"name": "", "seg_grid": [ax, ay, bx, by], "port_grid": None})
        else:
            norm_wires.append(seg); norm_net.append(wire_net[i])
    wires, wire_net = norm_wires, norm_net
    wires += rip_diag                                   # 45°-Ripper-Terminals als (dünne) Leitungen
    wire_net = wire_net + [None] * len(rip_diag)        # Netz je Leitung (rip_diag ohne Netz)

    # --- BBox-only-Connectors (Pulsonix Multi-Pin X1A..D: 0 connectLocation im Export) ----
    # Pins aus den Netz-Leitungsenden auf/an der BBox ABLEITEN: so hat der Connector echte
    # Pins (Anschlüsse verankert -> Leitungen bleiben, werden nicht als Stummel geprunt).
    comp_nets = defaultdict(list)
    for n in nets:
        for nd in n["nodes"]:
            comp_nets[nd["refdes"]].append((n["name"], nd["pin"]))
    for c in components:
        bb = c.get("bbox_grid")
        if c["pins"] or c.get("placeholder") or not bb:
            continue
        seen_pin = set()
        for netname, pindes in comp_nets.get(c["refdes"], []):
            for seg, nm in zip(wires, wire_net):
                if nm != netname:
                    continue
                for p in (tuple(seg[0]), tuple(seg[1])):
                    if (bb[0] - 1 <= p[0] <= bb[2] + 1 and bb[1] - 1 <= p[1] <= bb[3] + 1
                            and p not in seen_pin):
                        seen_pin.add(p)
                        c["pins"].append({"pin": pindes, "grid": [p[0], p[1]],
                                          "role": None, "pin_name": pindes})

    # --- NetTies prüfen: ein NetTie, der nichts trennt, ist verdächtig --------------
    if not merge_net_ties:
        for rid in sorted(tie_rids):
            names = sorted(tie_touch.get(rid, ()))
            if len(names) >= 2:
                continue
            c = next((x for x in components if x["refdes"] == tie_refdes(rid)), None)
            style_findings.append({
                "refdes": tie_refdes(rid),
                "pos_grid": (c["pins"][0]["grid"] if c and c["pins"] else None),
                "issue": ("NetTie liegt mit beiden Seiten im selben Netz '%s' -> trennt nichts"
                          % names[0]) if names else "NetTie ist nicht angeschlossen",
                "hint": "Ein NetTie trennt im Schaltplan zwei Netznamen. Liegt er ganz in "
                        "EINEM Netz oder hängt er frei, ist er überflüssig oder falsch "
                        "verdrahtet — im CAD prüfen."})

    # --- NetTies als Short auflösen (nur merge_net_ties): berührte Netze vereinen ------
    # Jeder NetTie vereint ALLE berührten Netze (>=2) zu EINEM (Union-Find). Kanonischer
    # Name je Gruppe: Power-Netz > echter Name > Auto-Name. Symbol wird entfernt + Brücke.
    # Wirkung auf ALLE Programmteile (hier im L1 umbenannt). 0R-Shorts -> replace_zero_ohm().
    if tie_touch and merge_net_ties:
        sp_parent = {}
        def _spf(x):
            sp_parent.setdefault(x, x)
            while sp_parent[x] != x:
                sp_parent[x] = sp_parent[sp_parent[x]]; x = sp_parent[x]
            return x
        for names in tie_touch.values():
            names = list(names)
            for other in names[1:]:
                sp_parent[_spf(names[0])] = _spf(other)
        groups = defaultdict(set)
        for nm in list(sp_parent):
            groups[_spf(nm)].add(nm)

        def _canon(grp):
            powers = sorted(n for n in grp if _is_power_net(n))       # Power-Name gewinnt
            if powers:
                return powers[0]
            named = sorted(n for n in grp if not conv.is_auto_net(n))
            return named[0] if named else sorted(grp)[0]
        rename, canon_of = {}, {}
        for grp in groups.values():
            if len(grp) < 2:
                continue
            canon = _canon(grp)
            for nm in grp:
                canon_of[nm] = canon
                if nm != canon:
                    rename[nm] = canon
        # Import-Report + Kurzschluss-Brücke je NetTie (Symbol wird entfernt).
        for rid in sorted(tie_touch):
            names = sorted(tie_touch[rid])
            if len(names) < 2:
                continue
            canon = canon_of.get(names[0], names[0])
            others = [n for n in names if n != canon]
            real = [n for n in names if not conv.is_auto_net(n)]
            # Grafische Kurzschluss-Brücke: der NetTie-Körper hinterlässt sonst eine
            # LÜCKE zwischen den Netz-Leitungen. Pins der Zelle -> Rasterpunkte; sternförmig
            # über den Schwerpunkt verbinden (2 Pins => durchgehende Gerade, 3+ => echter
            # Stern). Als Leitungen des vereinten (kanonischen) Netzes eintragen.
            sym, orient, origin = tie_inst.get(rid, ({}, "R0", (0, 0)))
            ppts = list((sym.get("ports") or {}).values())
            grids = []
            for lx, ly in ppts:
                rx, ry = orient_xy(lx, ly, orient)
                grids.append(G(origin[0] + rx, origin[1] + ry))
            ctr = ([round(sum(g[0] for g in grids) / len(grids)),   # Mitte des entfernten NetTie
                    round(sum(g[1] for g in grids) / len(grids))] if grids else list(G(*origin)))
            if len(grids) >= 2:
                for g in grids:
                    if g != ctr:
                        wires.append([g, ctr])
                        wire_net.append(canon)
            extra = ("; ACHTUNG: verbindet mehrere BENANNTE Netze (%s) -> im CAD prüfen"
                     % ", ".join(real)) if len(real) >= 2 else ""
            style_findings.append({
                "refdes": tie_part_of.get(rid, rid),
                "pos_grid": ctr,
                "issue": "NetTie verbindet %s -> als Short behandelt, %s in '%s' umbenannt%s"
                         % (", ".join(names),
                            ", ".join("'%s'" % o for o in others) or "—", canon, extra),
                "copyables": [["Netzname", canon]],      # beibehaltener Netzname (kopierbar)
                "hint": "NetTies verschmelzen (Projekt-Konfiguration): die berührten Netze werden zu "
                        "EINEM Netz vereint (echter Name bleibt, Auto-Namen weichen)."})
        # Umbenennung auf alle namenstragenden Strukturen anwenden + doppelte Netze mergen.
        if rename:
            merged, order = {}, []
            for n in nets:
                nm = rename.get(n["name"], n["name"])
                n["name"] = nm
                if nm in merged:
                    merged[nm]["nodes"].extend(n["nodes"])
                else:
                    merged[nm] = n; order.append(nm)
            nets = [merged[nm] for nm in order]
            wire_net = [rename.get(x, x) if x else x for x in wire_net]
            for coll, key in ((net_flags, "name"), (signal_refs, "name"),
                              (test_points, "net"), (net_labels, "name")):
                for it in coll:
                    if it.get(key) in rename:
                        it[key] = rename[it[key]]

    # --- Junction-Kandidaten = Wire-Endpunkte (render_l1 filtert >=3 Richtungen) ----
    # NACH den NetTie-Brücken, damit deren Endpunkte korrekt mitgezählt werden.
    endpt = defaultdict(int)
    for seg in wires:
        endpt[tuple(seg[0])] += 1
        endpt[tuple(seg[1])] += 1
    junctions = [list(p) for p, n in endpt.items() if n >= 2]

    result = {
        "block": page_sel,
        "level": "L1 (EDIF, Konnektivität + Geometrie, kanonische Rastereinheiten)",
        "sources": {"edif": edif_path, "page": page_sel},
        # pitch_pt = Platzierungsraster des CAD-Blatts (nur Diagnose);
        # unit_pt  = physikalische Größe EINER L1-Koordinateneinheit (maßgeblich).
        "raster": {"pitch_pt": pitch, "pitch_mil": None, "origin_pt": [ox, oy],
                   "unit_pt": UNIT_PT},
        "consistency": {"verdict": "OK (EDIF ist Ground Truth)"},
        "style_findings": style_findings,
        "components": components,
        "nets": nets,
        "wires_net": wire_net,                        # Netzname je Leitung (parallel zu wires_grid)
        "net_flags": net_flags,
        "net_labels": net_labels,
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
        "ex_markers": ex_markers,                     # Bilanz der grafischen Kennzeichnung
    }
    # Grafische Kennzeichnung ins Ex-Attribut überführen (setzt auch ex_relevant).
    # Läuft hier für den Direktaufruf (CLI/Einzelschritt); die Projekt-Pipeline ruft
    # es NACH dem Report-Merge nochmal auf - die Funktion ist idempotent.
    apply_ex_marking(result)
    result["zero_wire_pin_connections"] = detect_zero_wire_pin_connections(result)
    # 0R-Ersetzung (Projekt-Option zero_ohm_short) NICHT hier: sie braucht die DNP-Info aus dem
    # CSV-Merge (merge_report). Die Pipeline ruft replace_zero_ohm() NACH apply_to_l1 auf
    # (check_project für L1/Checker, build_exbd und Plugins fürs ExBD).
    return result


def figure_style(fig):
    """Linienstil einer EDIF-Figur: der NAME der figureGroup, die sie überschreibt
    (`(property (rename LINEWIDTH …) (string STYLE8))`). EDIF überträgt weder Farbe
    noch Strichmuster — der Stilname ist alles, was die Datei über das Aussehen sagt,
    und Pulsonix vergibt ihn PRO PROJEKT ('DASHED' hier, 'STYLE8' dort)."""
    for p in edif.find_all(fig, "property"):
        if edif.rename_id(p) == "LINEWIDTH":
            s = edif.kid(p, "string")
            if s and len(s) > 1:
                return str(s[1])
    return None


def marker_circles(page, marker):
    """Kandidaten für die grafische Ex-Kennzeichnung einer Seite:
    [((ax, ay), (bx, by), style), …] — Kreise (Durchmesser-Endpunkte) aus den
    ANNOTATIONSGRAFIKEN der Seite (`commentGraphics`).

    Warum nicht über den Stilnamen allein? Weil er projektweise erzeugt wird (siehe
    figure_style) und 'gestrichelt' in EDIF gar nicht steht. Tragfähig ist die
    Herkunft: Symbolgrafik liegt in den ZELLEN, hier stehen nur Grafiken, die jemand
    auf das Blatt gezeichnet hat. `edif_styles` (Positivliste, leer = alle) und
    `edif_styles_exclude` erlauben es, das kundenseitig nachzuschärfen; der eigentliche
    Filter ist aber die Geometrie — ein Kreis ohne Bauteil darin wird gemeldet, nicht
    stillschweigend verwertet."""
    if (marker or {}).get("shape") != "circle":
        return []
    cg = edif.kid(page, "commentGraphics")
    if not cg:
        return []
    allow = {str(s).upper() for s in (marker.get("edif_styles") or [])}
    deny = {str(s).upper() for s in (marker.get("edif_styles_exclude") or [])}
    out = []
    for f in edif.kids(cg, "figure"):
        style = figure_style(f)
        up = (style or "").upper()
        if allow and up not in allow:
            continue
        if up in deny:
            continue
        for circ in edif.find_all(f, "circle"):         # (circle ptA ptB) = Durchmesser
            cp = edif.find_all(circ, "pt")
            if len(cp) < 2:
                continue
            out.append(((int(cp[0][1]), int(cp[0][2])),
                        (int(cp[1][1]), int(cp[1][2])), style))
    return out


def apply_ex_marking(l1):
    """Grafische Ex-Kennzeichnung (`ex_marked`) und Ex-Attribut (`ex`) zusammenführen
    und `ex_relevant` neu setzen. Idempotent — wird nach dem Report-Merge erneut gerufen.

    Regel (vom User festgelegt): **der Kreis gilt für 'ja'**. Er setzt das Attribut,
    wo NICHTS steht — auch gegen einen leeren Report-Eintrag, denn die Kennzeichnung im
    Schaltplan ist die menschlich geprüfte Aussage. Ein spezifischeres Attribut bleibt
    dagegen unangetastet: `con` (Grenzklemme) und `docu` sagen mehr aus, als ein Kreis
    ausdrücken kann. Jede Abweichung kann eine Ex-Prüfung als HINWEIS melden.

    `ex_source` hält fest, woher der Wert kommt: 'grafik' | 'report' | 'cad'.
    Rückgabe: Anzahl der aus der Zeichnung gefüllten Bauteile — gezählt wird der
    ZUSTAND (ex_source == 'grafik'), nicht die Änderung dieses Aufrufs, damit der
    zweite Aufruf nach dem Merge dieselbe Zahl liefert wie der erste."""
    for c in l1.get("components", []):
        if c.get("ex_marked") and not c.get("ex"):
            c["ex"] = "ja"
            c["ex_source"] = "grafik"
        elif c.get("ex") and not c.get("ex_source"):
            c["ex_source"] = "cad"                     # sichtbares Attribut aus dem EDIF
        c["ex_relevant"] = (c.get("ex") == "ja")
    return sum(1 for c in l1.get("components", []) if c.get("ex_source") == "grafik")


def detect_zero_wire_pin_connections(l1):
    """Null-Leitungs-Verbindungen: ein Bauteilpin liegt EXAKT auf einem Versorgungs-/
    Signalsymbol (signal_ref) bzw. auf einem anderen Pin, OHNE dass dort eine Leitung
    endet (klassischer Altium-/Pulsonix-Fall: 3V3-Symbol direkt am Pin -> im SVG sonst
    nur ein Pin-Kreuz). Liefert pro Verbindung genau EINEN Eintrag je beteiligtem Pin,
    mit exakter Rasterposition, für klickbare Findings und Kreuz-Unterdrückung im Render.

      {pos_grid:[gx,gy], refdes, pin, pin_name, net, kind}   kind: signal_ref-Art
      bzw. kind="pin" bei reiner Pin↔Pin-Berührung (net dann evtl. None)."""
    wire_pts = set()
    for seg in l1.get("wires_grid", []):
        wire_pts.add(tuple(seg[0])); wire_pts.add(tuple(seg[1]))
    for b in l1.get("buses", []):
        g = b.get("seg_grid")
        if g:
            wire_pts.add((g[0], g[1])); wire_pts.add((g[2], g[3]))

    pins_at = {}                                   # Rasterpunkt -> [(refdes, pin, pin_name)]
    for c in l1.get("components", []):
        for p in c.get("pins", []):
            g = p.get("grid")
            if g is None:
                continue
            pins_at.setdefault(tuple(g), []).append(
                (c.get("refdes"), p.get("pin"), p.get("pin_name")))
    sr_at = {}                                     # Rasterpunkt -> signal_ref (letzter gewinnt)
    for s in l1.get("signal_refs", []):
        g = s.get("pos_grid")
        if g is not None:
            sr_at[tuple(g)] = s

    out = []
    for pt, pins in pins_at.items():
        if pt in wire_pts:                         # echte Leitung endet hier -> keine Null-Verbindung
            continue
        sr = sr_at.get(pt)
        if sr is not None:                         # Pin(s) ↔ Versorgungs-/Signalsymbol
            for refdes, pin, pin_name in pins:
                out.append({"pos_grid": list(pt), "refdes": refdes, "pin": pin,
                            "pin_name": pin_name, "net": sr.get("name"),
                            "kind": sr.get("kind")})
        elif len(pins) >= 2:                        # reine Pin↔Pin-Berührung ohne Symbol/Leitung
            for refdes, pin, pin_name in pins:
                out.append({"pos_grid": list(pt), "refdes": refdes, "pin": pin,
                            "pin_name": pin_name, "net": None, "kind": "pin"})
    out.sort(key=lambda z: (z["pos_grid"][0], z["pos_grid"][1], z["refdes"] or "", str(z["pin"])))
    return out


if __name__ == "__main__":
    edf, out = sys.argv[1], sys.argv[2]
    sel = sys.argv[3] if len(sys.argv) > 3 else None
    conv = conventions.load(sys.argv[4]) if len(sys.argv) > 4 else None  # optional: Konventions-JSON
    l1 = build(edf, sel, conv)
    json.dump(l1, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"EDIF-Import Seite '{l1['block']}': {len(l1['components'])} Bauteile, "
          f"{len(l1['nets'])} Netze, {len(l1['wires_grid'])} Leitungen, "
          f"{len(l1['signal_refs'])} Signal/Flags, {len(l1['test_points'])} Testpunkte "
          f"-> {out}")
