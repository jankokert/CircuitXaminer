"""
interface_check.py - Deterministischer Interface-Checker (KEIN LLM).

Schwester von pin_circuit_check.py, aber für SCHNITTSTELLEN statt Einzel-Pins: prüft die
passiven Bauteile, die korrekt sein müssen, damit ein Interface funktioniert —
Terminierungs-/Hybrid-Netzwerke (z.B. ADIN1100 MDI, Datenblatt Fig. 15), diff.
Abschlüsse, Bus-Pull-ups (I2C/MDIO) usw. Rein mechanisch gegen die L1-Netzliste.

Datengetrieben aus dem Factsheet-Abschnitt `interfaces:` (ein Eintrag je
Interface). Grundbausteine kommen aus `checklib.Circuit` (dieselbe Mechanik, die
pin_circuit_check nutzt): „Bauteil an Netz?", „2-Terminal-Bauteil zwischen A und B?",
„Summenwiderstand einer Serienkette?", „Wert 10k ±x%?", „zwei Netze getrennt?".

Ein Interface besteht aus:
  nodes:      virtuelle (Nicht-Pin-)Knoten, TOPOLOGISCH aufgelöst (Anker-Pin +
              einzelnes Serien-Bauteil, dessen fernes Netz kein Ausschluss ist).
  elements:   Bauteil (kind) zwischen zwei Endpunkten {pin|net|node|gnd}; optional
              `series: true` = Ersatzwert einer 2-Terminal-Kette (R addiert, C
              reziprok). Statt `between` ein `from: {node|pin|net}` = Kette mit
              OFFENEM Ende (läuft bis zur ersten Verzweigung, z.B. Koppel-C zur
              Leitung). Je Element optional `when_mode`, `series_count` (Mindestzahl
              Glieder aus einem Modus, z.B. Ex-Redundanz) und `rated_voltage_min`
              (Spannungsfestigkeit der Kette, je Glied aus dem part_name über die Konventionen).
  relations:  Beziehungen ÜBER Elemente hinweg: `equal` (Symmetrie) und `ratio`
              (A = factor × B), z.B. das Hybrid-Gesetz R5 = R6 = 2 × R3 = 2 × R4.

Kritikalität steuert die Schwere:  FIX -> FEHLER, RANGE -> WARNUNG, FLEXIBEL -> HINWEIS.

Zweiter Teil, je BUS statt je IC: `check_buses` prüft die Busse, die bus_interfaces.py
aus den Factsheets der Teilnehmer erkennt (`bus_interfaces:`) — Pull-ups gehören zum
Bus, nicht zu einem Baustein (zwei Targets am selben I²C fordern sie nicht doppelt).
"""
from checklib import SEV, val_match, val_range, Circuit, mode_matches, fmt_si
from findings import make_finding, sort_refs, OK
from refsort import refdes_key


def _excluded_nets(cir, spec):
    """Netzmenge, die ein Knoten-Anker NICHT als 'fernes' Netz haben darf."""
    ex = set()
    for pf in spec.get("exclude_pins", []):
        ex |= cir.func(pf)
    if spec.get("exclude_gnd", True):
        ex |= cir.gnd()
    return ex


def _resolve_nodes(cir, iface):
    """Virtuelle Knoten topologisch auflösen. Rückgabe (nodes, warnings).
    Ein Knoten = das ferne Netz des EINEN Anker-Bauteils (kind) am Anker-Pin,
    dessen fernes Netz nicht in der Ausschlussmenge liegt. Mehrdeutig -> Warnung."""
    nodes, warns = {}, []
    for name, spec in (iface.get("nodes") or {}).items():
        anchor = cir.func(spec["anchor_pin"])
        kind = spec.get("kind", "R")
        exnets = _excluded_nets(cir, spec)
        hits = []
        for rd in cir.comps_on(anchor, kind):
            far = cir.other_nets(rd, anchor)
            if len(far) == 1 and not (far & exnets):
                hits.append((rd, next(iter(far))))
        far_nets = {n for _, n in hits}
        if len(far_nets) == 1:
            nodes[name] = far_nets
        elif not far_nets:
            warns.append(f"Knoten {name}: kein Anker-{kind} an {spec['anchor_pin']} auflösbar.")
        else:
            warns.append(f"Knoten {name}: mehrdeutig ({sorted(far_nets)}) — nicht aufgelöst.")
    return nodes, warns


def _ending_with(cir, chains, spec, nodes):
    """Ketten, an deren Endnetz ein Bauteil der Art `spec.kind` zum Endpunkt `spec.to`
    hängt (z.B. Dämpfungs-R, hinter dem die Lastkapazität nach RTP liegt). So trennt
    der Checker die gesuchte Kette von den übrigen Gliedern am selben Startknoten."""
    kind = spec.get("kind", "C")
    to = cir.endpoint(spec["to"], nodes)
    return [(chain, val, end) for chain, val, end in chains
            if cir.passive_between({end}, to, kind)]


def _match_element(cir, el, nodes):
    """(status, refs, value) für ein Element.
    status: 'ok' | 'badval' | 'missing' | 'skip' (Endpunkt fehlt im Design)
            | 'ambiguous' (offene Kette: mehrere Kandidaten)."""
    kind = el.get("kind", "R")
    if "from" in el:                                     # Kette mit offenem Ende
        a = cir.endpoint(el["from"], nodes)
        if not a:
            return "skip", [], None
        chains = cir.series_chains_from(a, kind, exclude=cir.gnd())
        if el.get("end_with"):                           # nur Ketten, an deren Ende das
            chains = _ending_with(cir, chains, el["end_with"], nodes)   # Gegenstück hängt
        if not chains:
            return "missing", [], None
        if len(chains) > 1:
            return "ambiguous", sorted(r for c, _v, _e in chains for r in c), None
        refs, val, _end = chains[0]
        if val is None:                                  # Glieder da, Wert nicht lesbar
            return "noval", refs, None
        return ("ok" if val_match(val, el) else "badval"), refs, val
    a = cir.endpoint(el["between"][0], nodes)
    b = cir.endpoint(el["between"][1], nodes)
    if not a or not b:                                   # Endpunkt im Design nicht vorhanden
        return "skip", [], None
    if a & b:                                            # Endpunkte auf EINEM Netz: dazwischen
        return "missing", [], None                       # liegt nichts (sonst zählte jedes
                                                         # Bauteil, das dieses Netz berührt)
    if el.get("series"):
        refs, val = cir.series_between(a, b, kind)
        if not refs:
            return "missing", [], None
        return ("ok" if val_match(val, el) else "badval"), refs, val
    refs = cir.passive_between(a, b, kind)
    if not refs:
        return "missing", [], None
    if el.get("value_any"):                              # nur Topologie: Wert ist design-
        known = [rd for rd in refs if cir.value_of(rd) is not None]   # abhängig, wird
        if not known:                                    # nicht bewertet, muss aber lesbar sein
            return "noval", refs, None
        return "ok", known, cir.value_of(known[0])
    good = [rd for rd in refs if cir.value_ok(rd, el)]
    if good:
        return "ok", good, cir.value_of(good[0])
    return "badval", refs, cir.value_of(refs[0])


def _ep(ep):
    """Endpunkt-Spezifikation lesbar: {node: LINE_P} -> 'Knoten LINE_P', {pin: TXN} -> 'TXN'."""
    if isinstance(ep, dict):
        if "node" in ep:
            return f"Knoten {ep['node']}"
        if "net" in ep:
            return f"Netz {ep['net']}"
        if "gnd" in ep:
            return "GND"
        return str(ep.get("pin", ep))
    return str(ep)


def _range_txt(el):
    """Akzeptanzfenster eines Elements als Text, falls absolut angegeben."""
    lo, hi = el.get("value_si_min"), el.get("value_si_max")
    if lo is None and hi is None:
        return ""
    return f" (zulässig {fmt_si(lo) if lo is not None else '…'} … {fmt_si(hi) if hi is not None else '…'})"


def _rated_voltage(conv, cir, rd):
    """Spannungsfestigkeit eines Bauteils [V] aus dem part_name (Library-Konvention
    generic_parts, Feld rated_voltage) oder None."""
    c = cir.comp.get(rd) or {}
    try:
        g = conv.parse_generic(c.get("kind"), c.get("part") or "", c.get("value_si"))
    except Exception:
        return None
    return ((g or {}).get("params") or {}).get("rated_voltage")


def _chain_extras(el, refs, intent, conv, cir):
    """Zusatzprüfungen an einer gefundenen Kette: Mindestzahl der Glieder
    (`series_count`, aus einem Modus) und Spannungsfestigkeit der Kette
    (`rated_voltage_min`). Rückgabe: Liste (sev, suffix, msg, just, src)."""
    out = []
    sc = el.get("series_count")
    if sc:
        mode = sc.get("by_mode")
        choice = str(intent.get(mode, "") or "").upper()
        want = (sc.get("map") or {}).get(choice)
        if want is None:
            out.append(("HINWEIS", "series_count",
                f"{el.get('role', el.get('id'))}: {len(refs)} Glied(er) in Serie "
                f"({', '.join(refs)}); gewollte Anzahl nicht deklariert "
                f"(Modus {mode} in project.cix).", sc.get("justification", ""), sc.get("sources")))
        elif len(refs) < int(want):
            out.append((SEV.get(sc.get("criticality", "FIX"), "FEHLER"), "series_count",
                f"{el.get('role', el.get('id'))}: nur {len(refs)} Glied(er) in Serie "
                f"({', '.join(refs)}), deklariert {mode}={choice} verlangt {want}.",
                sc.get("justification", ""), sc.get("sources")))
    vmin = el.get("rated_voltage_min")
    if vmin is not None and conv is not None:
        # Maßstab ist die KETTE, nicht das einzelne Glied: in Serie addieren sich die
        # Spannungsfestigkeiten. Bei Kondensatoren teilt sich die Spannung umgekehrt zur
        # Kapazität auf (Q gleich) — die Kette hält min(U_i·C_i)/C_ges aus; bei gleichen
        # Werten ist das genau die Summe, bei ungleichen weniger.
        rated = {rd: _rated_voltage(conv, cir, rd) for rd in refs}
        known = {rd: v for rd, v in rated.items() if v is not None}
        unknown = [rd for rd, v in rated.items() if v is None]
        name = el.get("role", el.get("id"))
        just = el.get("rated_voltage_justification", "")
        caps = {rd: (cir.comp.get(rd) or {}).get("value_si") for rd in known}
        if known and (el.get("kind") or "").upper() == "C" and all(caps.values()):
            c_tot = 1.0 / sum(1.0 / c for c in caps.values())
            chain = min(known[rd] * caps[rd] for rd in known) / c_tot
            how = "kapazitiv aufgeteilt"
        else:
            chain = sum(known.values())
            how = "Summe"
        parts = ", ".join(f"{rd}={v:g} V" for rd, v in known.items())
        if unknown and chain < vmin:
            out.append(("HINWEIS", "rated_voltage",
                f"{name}: Spannungsfestigkeit von {', '.join(unknown)} nicht ermittelbar; "
                f"die bekannten Glieder ({parts or '—'}) erreichen zusammen {chain:.4g} V, "
                f"Empfehlung {vmin:g} V für die Kette.", just, el.get("sources")))
        elif not unknown and chain < vmin:
            sev = SEV.get(el.get("rated_voltage_criticality", "RANGE"), "WARNUNG")
            n = len(known)
            out.append((sev, "rated_voltage",
                f"{name}: Spannungsfestigkeit {parts}"
                + (f" — als Kette ({n} in Serie, {how}) {chain:.4g} V" if n > 1 else "")
                + f", unter der Empfehlung {vmin:g} V.", just, el.get("sources")))
    return out


def check(fs, l1, ic, design_intent=None, conv=None):
    """`l1` darf ein Blatt-L1 ODER das globale Netzmodell (netmodel/ExBD: gleiche
    components/nets-Form) sein — Letzteres, wenn Teile des Interfaces auf anderen
    Blättern liegen (z.B. Koppel-C im Power-Blatt, Hybrid im PHY-Blatt). `conv`
    (Library-Konventionen) nur für `rated_voltage_min` nötig."""
    intent = {m["mode_id"]: m["target"] for m in fs.get("modes", []) if m.get("target")}
    intent.update(design_intent or {})
    cir = Circuit(fs, l1, ic)
    findings = []
    ifaces = fs.get("interfaces") or []
    if not ifaces:
        return "interfaces", findings

    for iface in ifaces:
        if not mode_matches(iface.get("when_mode"), intent, iface.get("unless_mode")):
            continue
        iid = iface.get("id", "interface")
        nodes, nwarns = _resolve_nodes(cir, iface)
        for w in nwarns:
            findings.append(("HINWEIS", iid, w, iface.get("description", ""), None, []))

        matched = {}                                    # el-id -> value (für relations)
        for el in iface.get("elements", []):
            if not mode_matches(el.get("when_mode"), intent, el.get("unless_mode")):
                continue
            sev = SEV.get(el.get("criticality", "RANGE"), "WARNUNG")
            eid = el.get("id", "?")
            role = el.get("role", eid)
            tag = f"{iid}.{eid}"
            status, refs, val = _match_element(cir, el, nodes)
            if status == "skip" or (status == "missing" and el.get("optional")):
                continue                 # optional: fehlt es, ist das zulässig — nur ein
                                         # VORHANDENES Bauteil wird bewertet
            chain = "from" in el
            just = el.get("justification", "")
            src = el.get("sources")
            want = el.get("value_display", fmt_si(el.get("value_si")))
            if status in ("ok", "badval", "noval"):   # Zusatzprüfungen (Kette oder Einzelteil)
                for xsev, xtag, xmsg, xjust, xsrc in _chain_extras(el, refs, intent, conv, cir):
                    findings.append((xsev, f"{tag}.{xtag}", xmsg, xjust or just, xsrc or src, refs))
            if status == "ok":
                matched[eid] = val
                vals = (f"{len(refs)} in Serie ({', '.join(refs)}) = {fmt_si(val)}" if chain
                        else f"{', '.join(refs)} = {fmt_si(val)}")
                verdict = ("Topologie passt (Wert designabhängig, hier nicht bewertet)"
                           if el.get("value_any") else f"passt (Soll {want})")
                findings.append((OK, tag, f"{role}: {vals} — {verdict}.",
                                 just, src, refs))
                continue
            if status == "ambiguous":
                findings.append(("HINWEIS", tag,
                    f"{role}: mehrere {el.get('kind','R')}-Ketten ab {_ep(el['from'])} "
                    f"({', '.join(refs)}) — nicht eindeutig, nicht bewertet.", just, src, refs))
            elif status == "noval":  # Glieder gefunden, Wert aus dem Bauteilnamen nicht lesbar
                unread = [rd for rd in refs if cir.value_of(rd) is None]
                names = "; ".join(f"{rd} = '{(cir.comp.get(rd) or {}).get('part')}'" for rd in unread)
                what = (f"{len(refs)} in Serie ({', '.join(refs)})" if chain
                        else ", ".join(refs))
                findings.append(("WARNUNG", tag,
                    f"{role}: {what}, aber der Wert von "
                    f"{', '.join(unread)} ist aus dem Bauteilnamen nicht lesbar ({names}) — "
                    f"nicht prüfbar (Soll {want}{_range_txt(el)}). "
                    f"Bauteilname in der Bibliothek prüfen.", just, src, refs))
            elif status == "missing":
                where = (f"ab {_ep(el['from'])}" if chain else
                         f"zwischen {_ep(el['between'][0])} und {_ep(el['between'][1])}")
                findings.append((sev, tag,
                    f"{role}: erwartetes {el.get('kind','R')}-Bauteil ({want}) "
                    f"{where} fehlt.", just, src, []))
            elif chain:  # badval einer Kette: Glieder + Ersatzwert nennen
                matched[eid] = val
                parts = ", ".join(f"{rd}={fmt_si(cir.value_of(rd))}" for rd in refs)
                findings.append((sev, tag,
                    f"{role}: {len(refs)} in Serie ({parts}) = {fmt_si(val)}, "
                    f"erwartet {want}{_range_txt(el)}.", just, src, refs))
            else:  # badval
                matched[eid] = val                       # Wert existiert (nur falsch) -> Relationen
                findings.append((sev, tag,
                    f"{role}: {', '.join(refs)} = {fmt_si(val)}, erwartet {want}.", just, src, refs))

        # --- Relationen über Elemente hinweg -------------------------------
        for rel in iface.get("relations", []):
            sev = SEV.get(rel.get("criticality", "RANGE"), "WARNUNG")
            rid = rel.get("id", "rel")
            tag = f"{iid}.{rid}"
            just = rel.get("justification", "")
            src = rel.get("sources")
            if "equal" in rel:
                ids = rel["equal"]
                vals = [(i, matched.get(i)) for i in ids if matched.get(i) is not None]
                if len(vals) >= 2:
                    v0 = vals[0][1]
                    tol = float(rel.get("tol", 0.05))
                    bad = [i for i, v in vals if abs(v - v0) > tol * max(abs(v0), 1e-30)]
                    if bad:
                        findings.append((sev, tag,
                            "Symmetrie verletzt: " +
                            ", ".join(f"{i}={fmt_si(v)}" for i, v in vals) + ".", just, src, []))
            elif "ratio" in rel:
                ia, ib = rel["ratio"]
                factor = float(rel.get("factor", 1.0))
                va, vb = matched.get(ia), matched.get(ib)
                if va is not None and vb is not None and vb != 0:
                    tol = float(rel.get("tol", 0.15))
                    want = factor * vb
                    if abs(va - want) > tol * abs(want):
                        findings.append((sev, tag,
                            f"Verhältnis verletzt: {ia}={fmt_si(va)}, soll {factor:g}×{ib} "
                            f"= {fmt_si(want)} (ist {va/vb:.2g}×{ib}).", just, src, []))
    # Kanonisches Schema: Ursprung + Haupt-RefDes. Betrifft ein Befund eine Kette
    # (refs), zeigt main_ref auf deren erstes Glied — der Klick springt dann zu den
    # Bauteilen, nicht zum IC.
    # Bestätigungen (OK) nennen nur die bestätigten Bauteile, nicht den IC.
    canon = [make_finding("interface_check", sev, msg, main_ref=(refs[0] if refs else ic),
                          refs=(list(refs) if sev == OK else [ic] + list(refs)), tag=tag,
                          justification=just, sources=src)
             for (sev, tag, msg, just, src, refs) in findings]
    return "interfaces", canon


# ====================================================================== Busse
def _pullup_window(members):
    """Schnittmenge der Pull-up-Fenster der Teilnehmer: (lo, hi, kritikalität,
    [Quellen-RefDes], Begründung, verlangt) oder None, wenn keiner eines nennt. Die
    Kritikalität ist die strengste genannte; sie gilt auch, wenn der Pull-up fehlt —
    außer alle Fenster sind `optional` (dann nur bewerten, wenn einer da ist)."""
    lo, hi, crit, who, just, need = 0.0, float("inf"), None, [], [], False
    rank = {"FLEXIBEL": 0, "RANGE": 1, "FIX": 2}
    for m in members:
        pu = (m["spec"] or {}).get("pullup") or {}
        if not pu:
            continue
        need = need or not pu.get("optional")
        rng = val_range(pu) or (0.0, float("inf"))
        lo, hi = max(lo, rng[0]), min(hi, rng[1])
        c = pu.get("criticality", "RANGE")
        crit = c if crit is None or rank.get(c, 1) > rank.get(crit, 0) else crit
        who.append(m["refdes"])
        if pu.get("justification"):
            just.append(f'{m["refdes"]}: {" ".join(str(pu["justification"]).split())}')
    return (lo, hi, crit, who, " ".join(just), need) if who else None


def check_undecided_buses(undecided):
    """Bus hängt an einem nicht gewählten Modus (bus_interfaces.undecided) -> HINWEIS:
    der Bus wird nicht angenommen und damit weder hier noch im Pin-Multiplexing geprüft."""
    return [make_finding(
        "interface_check", "HINWEIS",
        f"{ic}: {', '.join(mods)} nicht gewählt — welcher Bus anliegt "
        f"({' oder '.join(labels)}), legt erst dieser Modus fest; Busanschluss nicht "
        f"geprüft. Modus im Eigenschaften-Panel wählen.",
        confidence="hoch", main_ref=ic, refs=[ic], tag="BUS_MODE_UNDECIDED", instance=ic)
        for ic, mods, labels in undecided or []]


def check_buses(buses, model, levels=None):
    """Beschaltung der erkannten Busse (bus_interfaces.detect) über das globale
    Netzmodell. Je Bus ein ERKANNT (INFO) mit allen Teilnehmern, dann:
      - jede gemeinsame Leitung erreicht dieselbe Gegenstelle (sonst WARNUNG);
      - CS je Target eigen (zwei Targets am selben CS -> FEHLER);
      - Pull-up je `pullup_lines`-Leitung nach einer Versorgung: fehlt er -> FEHLER bei
        Open Drain (auch wenn der Bus das Board verlässt), sonst Kritikalität des
        Factsheets bzw. HINWEIS (Empfehlung); Parallelwert außerhalb des Fensters
        (Schnittmenge der Teilnehmer) -> Kritikalität; passt er -> Bestätigung;
        liegt er nicht an der Schiene `to_pin` -> HINWEIS (gleiche Spannung) bzw.
        Kritikalität."""
    import bus_interfaces
    import potentials
    comps = {c["refdes"]: c for c in model.get("components", [])}
    nodes = {n["name"]: n.get("nodes", []) for n in model.get("nets", [])}
    comp_nets = {}
    for name, nds in nodes.items():
        for nd in nds:
            comp_nets.setdefault(nd.get("refdes"), set()).add(name)
    table = model.get("potentials")
    levels = levels or {}
    out = []

    def rail_txt(net):
        v = (levels.get(net) or {}).get("v_nom")
        return f"{net} ({fmt_si(v)}V)" if v is not None else net

    def pullups(net):
        """[(RefDes, Schiene)] der Widerstände von `net` direkt nach einer Versorgung."""
        pus = []
        for nd in nodes.get(net, []):
            c = comps.get(nd.get("refdes")) or {}
            if c.get("kind") != "R" or c.get("dnp"):
                continue
            far = comp_nets.get(c["refdes"], set()) - {net}
            sup = [n for n in far if potentials.is_supply(n, table)]
            if len(far) == 1 and sup:
                pus.append((c["refdes"], sup[0]))
        return sorted(pus, key=lambda p: refdes_key(p[0]))

    for bus in buses or []:
        proto = bus_interfaces.PROTOCOLS[bus["protocol"]]
        owner, lab = bus["owner"], bus["label"]
        nets = bus_interfaces.all_nets(bus)
        members = [m["refdes"] for m in bus["members"]]

        def F(level, tag, msg, refs, net=None, just=None):
            out.append(make_finding("interface_check", level, msg, confidence="hoch",
                                    main_ref=refs[0] if refs else owner, main_net=net,
                                    refs=refs, nets=[net] if net else nets,
                                    tag=f'{bus["id"]}.{tag}', justification=just,
                                    instance=owner))

        def role_txt(m):
            sel = "".join(f", {ln}={n}" for ln, n in m["lines"].items()
                          if ln in proto["select"] and n)
            return f'{m["refdes"]} ({(m["role"] or "Teilnehmer").capitalize()}{sel})'

        roles = ", ".join(role_txt(m) for m in bus["members"])
        weitere = f'; weitere Teilnehmer: {", ".join(bus["others"])}' if bus["others"] else ""
        lines_txt = ", ".join(f"{ln}={n}" for ln, n in bus["lines"].items() if n)
        F("INFO", "BUS", f"{lab}-Bus erkannt ({lines_txt}): {roles} laut Factsheet{weitere}.",
          sort_refs(members + bus["others"]))
        for ic, ln, pin in bus["unconnected"]:
            F("WARNUNG", f"{ic}.{ln}.OFFEN",
              f"{lab}: {ic} Pin {pin} ({ln}) ist nicht angeschlossen, der Bus auf "
              f"{lines_txt} aber schon.", [ic])

        # --- Gegenstelle: alle gemeinsamen Leitungen enden beim selben Baustein ---
        far = {ln: {nd.get("refdes") for nd in nodes.get(n, [])} & set(bus["others"])
               for ln, n in bus["lines"].items() if n}
        lonely = [ln for ln, s in far.items() if not s]
        if lonely and len(lonely) < len(far):
            F("WARNUNG", "GEGENSTELLE",
              f"{lab}: " + ", ".join(f"{ln} ({bus['lines'][ln]})" for ln in lonely)
              + " erreicht keinen weiteren Teilnehmer, die übrigen Leitungen schon — "
                "Leitung offen?", sort_refs(members), bus["lines"][lonely[0]])
        elif far and not lonely and not set.intersection(*far.values()):
            F("WARNUNG", "GEGENSTELLE",
              f"{lab}: die Leitungen enden bei verschiedenen Bausteinen ("
              + "; ".join(f"{ln} → {', '.join(sort_refs(s))}" for ln, s in far.items())
              + ") — es gibt keine gemeinsame Gegenstelle.", sort_refs(members))

        # --- CS je Target -----------------------------------------------------
        for ln in proto["select"]:
            by_net = {}
            for m in bus["members"]:
                if m["lines"].get(ln):
                    by_net.setdefault(m["lines"][ln], []).append(m["refdes"])
            for n, who in by_net.items():
                if len(who) > 1:
                    F("FEHLER", f"{ln}.GETEILT",
                      f"{lab}: {', '.join(who)} teilen sich {ln} ({n}) — jedes Target "
                      f"braucht seine eigene Auswahlleitung.", who, n)

        # --- Pull-ups ---------------------------------------------------------
        targets = []                                      # (Leitung, Netz, [Teilnehmer])
        for ln in proto["pullup_lines"]:
            if ln in proto["select"]:
                targets += [(ln, m["lines"][ln], [m]) for m in bus["members"]
                            if m["lines"].get(ln)]
            elif bus["lines"].get(ln):
                targets.append((ln, bus["lines"][ln], bus["members"]))
        rails = {}
        for ln, net, who in targets:
            sel = ln in proto["select"]
            tag = f"{who[0]['refdes']}.{ln}.PULLUP" if sel else f"{ln}.PULLUP"
            name = f"{lab} {ln} von {who[0]['refdes']} ({net})" if sel else f"{lab} {ln} ({net})"
            who_refs = sort_refs(m["refdes"] for m in who)
            window = _pullup_window(who)
            pus = pullups(net)
            if not pus:
                if proto["pullup_required"]:
                    F("FEHLER", tag, f"{name}: kein Pull-up nach einer Versorgung. Die Leitung "
                                     f"ist Open Drain und bleibt ohne Pull-up auf Low.",
                      who_refs, net)
                elif window and window[5]:
                    F(SEV.get(window[2], "WARNUNG"), tag,
                      f"{name}: kein Pull-up nach einer Versorgung ({', '.join(window[3])} "
                      f"verlangt einen).", who_refs, net, window[4])
                else:
                    F("HINWEIS", tag,
                      f"{name}: kein Pull-up — solange der Controller-Pin nach dem Reset "
                      f"hochohmig ist, liegt {ln} undefiniert und das Target kann "
                      f"angesprochen werden.", who_refs, net)
                continue
            rails[(ln, net)] = {r for _rd, r in pus}
            refs = [rd for rd, _r in pus]
            vals = [comps[rd].get("value_si") for rd in refs]
            to = ", ".join(rail_txt(r) for r in sorted(rails[(ln, net)]))
            if None in vals:
                F("HINWEIS", tag, f"{name}: Pull-up {', '.join(refs)} nach {to} vorhanden, "
                                  f"Wert nicht lesbar — Fenster nicht prüfbar.", refs, net)
                continue
            desc = ", ".join(f"{rd} {fmt_si(v)}Ω" for rd, v in zip(refs, vals))
            r_eq = 1.0 / sum(1.0 / v for v in vals)
            par = f" (parallel {fmt_si(r_eq)}Ω)" if len(vals) > 1 else ""
            # Schiene: Netz des eigenen Pins `to_pin` (z.B. VCC des Flash), sofern genannt
            want = set()
            for m in who:
                tp = ((m["spec"] or {}).get("pullup") or {}).get("to_pin")
                if tp and m["pins"].get(str(tp).upper()):
                    want.add(m["pins"][str(tp).upper()])
            crit = window[2] if window else "RANGE"
            just = window[4] if window else None
            if want and not (rails[(ln, net)] & want):
                v_is = {(levels.get(r) or {}).get("v_nom") for r in rails[(ln, net)]}
                v_want = {(levels.get(r) or {}).get("v_nom") for r in want}
                same = None not in (v_is | v_want) and v_is == v_want
                F("HINWEIS" if same else SEV.get(crit, "WARNUNG"), f"{tag}.SCHIENE",
                  f"{name}: Pull-up {desc} liegt an {to}, verlangt ist "
                  f"{', '.join(rail_txt(r) for r in sorted(want))}"
                  + (" — gleiche Spannung, gewollt?" if same else "."), refs, net, just)
            if window is None:
                F(OK, tag, f"{name}: Pull-up {desc}{par} nach {to}. Kein Teilnehmer nennt "
                           f"ein Wertefenster.", refs, net)
                continue
            lo, hi, _crit, src, _just, _need = window
            rng = (f"≥ {fmt_si(lo)}Ω" if hi == float("inf") else f"≤ {fmt_si(hi)}Ω" if lo <= 0
                   else f"{fmt_si(lo)}Ω … {fmt_si(hi)}Ω")
            if lo <= r_eq <= hi:
                F(OK, tag, f"{name}: Pull-up {desc}{par} nach {to} liegt im Fenster {rng} "
                           f"({', '.join(src)}).", refs, net, just)
            else:
                F(SEV.get(crit, "WARNUNG"), tag,
                  f"{name}: Pull-up {desc}{par} nach {to} liegt außerhalb des Fensters "
                  f"{rng} ({', '.join(src)}).", refs, net, just)
        shared = {k: v for k, v in rails.items() if k[0] not in proto["select"]}
        if len(shared) > 1 and len(set().union(*shared.values())) > 1:
            F("HINWEIS", "SCHIENE",
              f"{lab}: die Pull-ups liegen an verschiedenen Schienen ("
              + "; ".join(f"{ln} → {', '.join(sorted(r))}" for (ln, _n), r in shared.items())
              + ") — alle Leitungen eines Busses gehören an die Busspannung.",
              sort_refs(members), None)
    return out
