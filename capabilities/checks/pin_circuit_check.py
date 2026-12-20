"""
pin_circuit_check.py - Pin-Beschaltung eines ICs gegen sein Factsheet (KEIN LLM).

Vergleicht die reale Beschaltung eines ICs (aus L1) gegen ein Factsheet (YAML,
von KI/Mensch einmal erstellt). Findet Verdrahtungs- und Wertfehler rein
mechanisch:
  - connectivity_rules  (z.B. "VDDSMPS-Netz == VDD-Netz"; require_same_rail
                         erlaubt zusätzlich ein Filterglied dazwischen)
  - required_parts      JEDE Pflicht-Beschaltung an einem Pin, mit Wert + Zielnetz:
                        Entkopplung/Bulk, Pull-ups, RC am Reset, Ex-Vorwiderstände.
                        `to_net: any` = nur Existenz + Wert (Serienwiderstand),
                        `requirement` = Klartext, der bei „fehlt“ mitgemeldet wird.

Abgrenzung: Bus-Pull-ups (I²C/SPI) prüft interface_check über `bus_interfaces`,
Kodier-/Strap-Widerstände config_pin_check (`mode_straps`/`value_straps`).

Kritikalität steuert die Schwere:
  FIX -> FEHLER, RANGE -> WARNUNG, FLEXIBEL -> HINWEIS.

Die Prüf-Grundbausteine (Factsheet-Laden, val_match, build_index, resolve_rail …)
liegen gemeinsam mit anderen Checkern in `checklib` (dort ausgelagert, gleiche
Semantik). Dieses Modul enthält nur die `check()`-Logik der Pin-Beschaltung.
"""
from checklib import (SEV, val_match, val_range, fmt_si, make_normalizer,
                      build_index, comp_pin_nets, resolve_rail, mode_matches)
from findings import make_finding, sort_refs, OK

CHECKER = "pin_circuit_check"

# Pflichtbauteil mit richtigem Wert, aber an einer ANDEREN Versorgungsschiene als der im
# Factsheet genannten: liegt deren Sollspannung höchstens so weit neben der Soll-Schiene,
# gilt die Spannung als passend -> HINWEIS („gewollt?“) statt FEHLER. Relativ (0.10 = ±10 %). Eine
# Regel kann das Fenster mit `other_rail: {min_ratio, max}` selbst festlegen.
OTHER_RAIL_TOL = 0.10

# Ab dieser Pinzahl darf die Entkopplung als GRUPPE neben dem IC gezeichnet sein (MCU,
# FPGA: viele Versorgungspins, die Kondensatoren stehen gesammelt und hängen über das
# Netz dran — Engineering-Standard). Darunter soll ein Kondensator, den das Factsheet
# fordert, per Leitung AM Pin gezeichnet sein; sonst HINWEIS „besser zeichnen", denn
# der Schaltplan ist die Vorlage für die Platzierung im Layout.
GROUP_DECOUPLING_MIN_PINS = 64


def check(fs, l1, ic, design_intent=None, levels=None, sheet_of=None, proximity=None,
          aliases=None, pins=None):
    """`l1` = ein Blatt ODER das globale Netzmodell (blattübergreifend, gleiche Form).
    `levels` = funktionale Spannungsebene je Netz ({netz: {v_nom, origin}}, s. netlevels) —
    nur für die Bewertung „andere Schiene“. `sheet_of(refdes)` -> Blattname, um
    Pflichtbauteile auf einem anderen Blatt als dem IC zu benennen. `proximity` = der
    Eintrag dieses ICs aus L2 `layout.proximity` (am Pin gezeichnete Bauteile); ohne ihn
    keine Aussage zur Zeichnung. `aliases` = {FUNKTION: Pin-Name} aus der Pinmux-Tabelle
    (`pinmux.function_aliases`), damit Regeln an Port-Funktionen wie SWCLK den Pin „PA30“
    finden. `pins` = Pinliste des Symbols (L1-Blatt, `components[].pins`): damit sieht
    `require_single_net` auch unbeschaltete Pins einer Funktion. Alle optional."""
    norm = make_normalizer(fs)
    comp, net_of, net_nodes, func_nets, func_balls = build_index(l1, ic, norm, aliases)
    findings = []
    pt = fs.get("power_topology")
    if not pt:                              # Factsheet ohne Power-Topologie (z.B. reines
        return "?", findings               # analog_config-Factsheet) -> nichts zu prüfen
    mode = pt.get("applies_in_mode", "?")

    # Gewählte Modi: Factsheet-Defaults (mode.target) + Design-Intent-Datei
    intent = {m["mode_id"]: m["target"] for m in fs.get("modes", []) if m.get("target")}
    intent.update(design_intent or {})

    def mode_ok(when, unless=None):
        return mode_matches(when, intent, unless)

    # --- 1. Konnektivitäts-Regeln (deklarativ, optional modusabhängig) ------
    for r in pt.get("connectivity_rules", []):
        if not mode_ok(r.get("when_mode"), r.get("unless_mode")):
            continue
        sev = SEV.get(r["criticality"], "HINWEIS")
        rid = r.get("id", "regel")
        just = r.get("justification", "")
        rsrc = r.get("sources")
        if "require_same_net" in r:
            a, b = r["require_same_net"]
            na, nb = resolve_rail(a, func_nets), resolve_rail(b, func_nets)
            if na and nb and not (na & nb):
                findings.append((sev, rid,
                    f"{a} ({sorted(na)}) und {b} ({sorted(nb)}) sind nicht verbunden.", just, rsrc))
        elif "require_same_rail" in r:
            # Wie require_same_net, erlaubt aber EIN Filterglied dazwischen (Ferrit/
            # Drossel/Widerstand): gleiche Gleichspannung, entkoppelte Masche — die
            # übliche Analog-Versorgung (VDDANA hinter L aus VDDIN).
            a, b = r["require_same_rail"]
            na, nb = resolve_rail(a, func_nets), resolve_rail(b, func_nets)
            if na and nb and not (na & nb):
                kinds = [k.upper() for k in (r.get("via_kinds") or ["L"])]
                bridge = None
                for na_net in na:
                    for rd, _pin in net_nodes.get(na_net, []):
                        if rd == ic or (comp.get(rd, {}).get("kind") or "").upper() not in kinds:
                            continue
                        if set(comp_pin_nets(rd, net_of).values()) & nb:
                            bridge = rd
                            break
                    if bridge:
                        break
                if not bridge:
                    findings.append((sev, rid,
                        f"{a} ({sorted(na)}) und {b} ({sorted(nb)}) liegen weder auf demselben "
                        f"Netz noch über ein Filterglied ({'/'.join(kinds)}) an derselben "
                        f"Versorgung.", just, rsrc))
        elif "require_different_net" in r:
            a, b = r["require_different_net"]
            na, nb = resolve_rail(a, func_nets), resolve_rail(b, func_nets)
            shared = na & nb
            if shared:
                # Neutral formuliert: die Regel trennt nicht nur Spannungsdomänen,
                # sondern auch Signalpfade (z.B. die beiden Seiten eines Analogschalters,
                # die laut Wahrheitstabelle nie gleichzeitig verbunden sein dürfen).
                # Das WARUM steht in der `justification` der Regel.
                findings.append((sev, rid,
                    f"{a} und {b} teilen sich Netz {sorted(shared)} — sie müssen "
                    f"getrennt bleiben.", just, rsrc))
        elif "require_connected" in r:
            # Pin MUSS im gewählten Modus beschaltet sein (z.B. VSW im Schaltbetrieb).
            # Nötig, weil required_parts an einem UNBESCHALTETEN Pin nichts prüfen kann.
            a = r["require_connected"]
            if not func_nets.get(a):
                findings.append((sev, rid,
                    f"{a} ist nicht angeschlossen, im gewählten Modus muss der Pin beschaltet "
                    f"sein.", just, rsrc))
        elif "require_unconnected" in r:
            # Gegenstück zu require_same_net: dieser Pin MUSS offen bleiben (z.B. der
            # Schaltknoten VSW, wenn der interne Regler im Linearbetrieb läuft).
            a = r["require_unconnected"]
            na = func_nets.get(a, set())
            if na:
                findings.append((sev, rid,
                    f"{a} ist an {sorted(na)} angeschlossen, im gewählten Modus muss der Pin "
                    f"offen bleiben.", just, rsrc))
        elif "require_single_net" in r:
            a = r["require_single_net"]
            na = func_nets.get(a, set())
            # Mit Symbol-Pinliste fällt auch ein OFFENER Pin der Funktion auf (er steht
            # in keinem Netz und wäre sonst unsichtbar).
            want = {pn["pin"]: pn.get("pin_name") for pn in (pins or [])
                    if norm(pn.get("pin_name")) == a}
            open_ = sorted(set(want) - func_balls.get(a, set()), key=str)
            if open_:
                findings.append((sev, rid,
                    f"{a}: Pin {', '.join(f'{p} ({want[p]})' for p in open_)} nicht "
                    f"angeschlossen — alle {len(want)} {a}-Pins gehören auf ein Netz.", just, rsrc))
            if len(na) > 1:
                findings.append((sev, rid,
                    f"{a}-Pins liegen auf verschiedenen Netzen {sorted(na)} (sollten zusammen).", just, rsrc))
            elif len(want) > 1 and not open_ and na:
                findings.append(("OK", rid,
                    f"{a}: alle {len(want)} Pins ({', '.join(want[p] for p in sorted(want, key=str))}) "
                    f"auf {next(iter(na))}.", just, rsrc, None, [ic]))
        elif "require_peer" in r or "forbid_peer" in r:
            # Verkettung gleicher Bausteine (Serienstufen): am Netz von `pin` hängt der
            # `peer_pin` einer ANDEREN Instanz desselben Bauteils (gleicher Library-Part).
            spec = r.get("require_peer") or r.get("forbid_peer")
            a, pp = spec["pin"].upper(), spec["peer_pin"].upper()
            na = func_nets.get(a, set())
            peers = _peers(na, ic, pp, comp, l1, norm)
            part = _part_id(comp.get(ic))
            if "require_peer" in r:
                if peers:
                    findings.append(("OK", rid,
                        f"{a} ({', '.join(sorted(na))}) an {pp} von {', '.join(peers)} "
                        f"({part}) — Verkettung passt.", just, rsrc, None, [ic] + peers))
                else:
                    where = f"({', '.join(sorted(na))})" if na else "(offen)"
                    findings.append((sev, rid,
                        f"{a} {where} ist nicht mit {pp} einer weiteren {part}-Instanz "
                        f"verbunden — im gewählten Modus gehört dort die Nachbarstufe hin.",
                        just, rsrc))
            elif peers:
                findings.append((sev, rid,
                    f"{a} ({', '.join(sorted(na))}) ist mit {pp} von {', '.join(peers)} "
                    f"({part}) verbunden — im gewählten Modus darf dort keine weitere "
                    f"Stufe hängen.", just, rsrc, None, peers))

    # --- 2. Benötigte Bauteile je Power-Pin -------------------------------
    for p in pt.get("required_parts", []):
        if not mode_ok(p.get("when_mode"), p.get("unless_mode")):   # modusabhängig
            continue
        sev = SEV.get(p["criticality"], "HINWEIS")
        func = p["on_pin"].upper()
        kind = p["kind"]
        src_nets = func_nets.get(func, set())
        if not src_nets:
            continue                              # Funktion im Design nicht vorhanden -> separat
        anywhere = p.get("to_net") in (None, "any")    # nur Existenz + Wert (z.B. Vorwiderstand)
        tgt_nets = set() if anywhere else resolve_rail(p["to_net"], func_nets)
        nballs = max(1, len(func_balls.get(func, {"x"})))
        need = p.get("count_min", 1) * (nballs if p.get("per") == "pin" else 1)

        good, wrong_end = [], []                  # richtig / richtiger Wert aber falsches Zielnetz
        off_value = []                            # richtig angeschlossen, Wert außerhalb
        # Weitere aktive Regeln an DEMSELBEN Pin für dieselbe Bauteilart (VCAP: 4,7 µF
        # Bulk UND 100 nF HF). Ein Teil, das eine davon erfüllt, gehört dorthin — es ist
        # für diese Regel kein „falscher Wert“.
        siblings = [q for q in pt.get("required_parts", [])
                    if q is not p and q["on_pin"].upper() == func and q["kind"] == kind
                    and mode_ok(q.get("when_mode"), q.get("unless_mode"))]
        seen = set()
        for src in src_nets:
            for rd, pin in net_nodes.get(src, []):
                if rd == ic or rd in seen:
                    continue
                c = comp.get(rd)
                if not c or c["kind"] != kind or c.get("dnp"):   # unbestückt erfüllt nichts
                    continue
                pn = comp_pin_nets(rd, net_of)
                other = {net for pp, net in pn.items() if net not in src_nets}
                ends_ok = anywhere or bool(other & tgt_nets)
                if not val_match(c.get("value_si"), p):
                    if (ends_ok and c.get("value_si") is not None
                            and not any(val_match(c.get("value_si"), q) for q in siblings)):
                        off_value.append(rd)
                    continue
                seen.add(rd)
                if ends_ok:
                    good.append(rd)
                elif p["to_net"] in ("VCAP", "VDD") or tgt_nets:
                    wrong_end.append((rd, sorted(other)))

        label = (f"{p['value_display']} ({kind}) an {func}"
                 + ("" if anywhere else f" -> {p['to_net']}"))
        if good:                                  # Bestätigung je Regel (Abdeckung/Nachweis)
            findings.append(("OK", func,
                f"{label}: {_vals(good, comp, kind)} vorhanden und richtig angeschlossen"
                + (f" ({len(good)} von {need} gefordert)." if len(good) < need else "."),
                p["justification"], p.get("sources"), None, sort_refs(good)))
        if len(good) >= need:
            # Vorhanden — liegt es aber (zum Teil) NUR auf einem anderen Blatt als der IC,
            # sieht man es beim Überarbeiten eines der beiden Blätter nicht. Kein Fehler,
            # ein Hinweis; einer je Regel, und nur wenn das IC-Blatt allein nicht reicht.
            s_ic = sheet_of(ic) if sheet_of else None
            if s_ic:
                away = [rd for rd in good if (sheet_of(rd) or s_ic) != s_ic]
                if away and len(good) - len(away) < need:
                    where = sort_refs({sheet_of(rd) for rd in away})
                    role = p.get("role") or p.get("id") or label
                    findings.append(("HINWEIS", func,
                        f"{label}: {', '.join(sort_refs(away))} ({role}) liegt auf Blatt "
                        f"{', '.join(where)}, nicht auf dem Blatt von {ic} ({s_ic}). Beim "
                        f"Überarbeiten eines der beiden Blätter leicht zu übersehen.",
                        p["justification"], p.get("sources"), None, sort_refs(away)))
                    continue
            hint = _not_drawn_at_pin(p, func, label, good, src_nets,
                                     func_balls.get(func, set()), proximity)
            if hint:
                findings.append(hint)
            continue
        if wrong_end:
            rd, oe = wrong_end[0]
            alt = _other_rail(p, oe, tgt_nets, levels)
            s_ic, s_rd = (sheet_of(ic), sheet_of(rd)) if sheet_of else (None, None)
            away = (f" {rd} liegt außerdem auf Blatt {s_rd}, nicht auf dem Blatt von {ic} "
                    f"({s_ic}) — beim Überarbeiten leicht zu übersehen."
                    if s_ic and s_rd and s_rd != s_ic else "")
            if alt and alt[0]:
                _ok, net, v, v_ref, lo, hi = alt
                note = (p.get("other_rail") or {}).get("note")
                findings.append(("HINWEIS", func,
                    f"{label}: {rd} hängt an {net} ({_v(v)}) statt an {p['to_net']} "
                    f"({', '.join(sorted(tgt_nets))}, {_v(v_ref)}). Die Spannung passt "
                    f"(zulässig {_v(lo)} … {_v(hi)}), es ist aber eine andere "
                    f"Versorgungsschiene — gewollt?" + (f" {note.strip()}" if note else "") + away,
                    p["justification"], p.get("sources"), None, [rd]))
            elif alt:
                _ok, net, v, v_ref, lo, hi = alt
                findings.append((sev, func,
                    f"{label}: {rd} hängt an {net} ({_v(v)}) statt an {p['to_net']} "
                    f"({', '.join(sorted(tgt_nets))}, {_v(v_ref)}) — Spannung außerhalb "
                    f"{_v(lo)} … {_v(hi)}." + away, p["justification"], p.get("sources"), None, [rd]))
            else:
                findings.append((sev, func,
                    f"{label}: {rd} hat den richtigen Wert, ist aber auf {oe} statt {p['to_net']} — falsch angeschlossen." + away,
                    p["justification"], p.get("sources"), None, [rd]))
        elif off_value and len(good) + len(off_value) >= need:
            # Das Bauteil ist da und richtig angeschlossen — nur der Wert liegt außerhalb
            # des Bereichs aus dem Factsheet. Das ist etwas anderes als „fehlt“.
            rng = val_range(p)
            vals = _vals(off_value, comp, kind)
            span = (f"{fmt_si(rng[0])} … {fmt_si(rng[1])}" if rng and rng[1] != float("inf")
                    else f"≥ {fmt_si(rng[0])}" if rng else "?")
            findings.append((sev, func,
                f"{label}: vorhanden ({vals}), Wert aber außerhalb {span} laut Factsheet.",
                p["justification"], p.get("sources"), None, sort_refs(off_value)))
        else:
            state = (f"nicht ausreichend vorhanden (nur {len(good)} von {need} gefunden)"
                     if good else "nicht vorhanden")
            why = (p.get("requirement") or "").strip()
            # Kopierbar: Funktionsname UND real aufgelöstes Netz (oft ein CAD-Auto-Name
            # wie N02001) — beides steckt sonst nur im Meldungstext.
            nets_str = ", ".join(sorted(src_nets))
            cop = [["Pin-Funktion", func], ["Netzname", nets_str]]
            findings.append((sev, func,
                f"{label}: {state}." + (f" {why}" if why else ""),
                p["justification"], p.get("sources"), cop))

    # Auf das kanonische Finding-Schema heben: Ursprung + Haupt-RefDes (= die IC-Instanz,
    # um die es geht). refs/nets stecken im Meldungstext; main_ref genügt für Gruppierung.
    canon = []
    for t in findings:                    # 5-, 6- oder 7-Tupel (opt. copyables, weitere refs)
        sev, tag, msg, just, src = t[:5]
        cop = t[5] if len(t) > 5 else None
        more = list(t[6]) if len(t) > 6 and t[6] else []
        if sev == OK:                     # Bestätigung: refs = die bestätigten Bauteile
            canon.append(make_finding(CHECKER, OK, msg, main_ref=more[0], refs=more,
                                      tag=tag, justification=just, sources=src))
            continue
        canon.append(make_finding(CHECKER, sev, msg, main_ref=ic, refs=[ic] + more,
                                  tag=tag, justification=just, sources=src, copyables=cop))
    return mode, canon


def _part_id(c):
    """Bauteil-Identität für „gleicher Baustein": Library-Part, sonst der Wert."""
    c = c or {}
    return c.get("part") or c.get("value_display") or "?"


def _peers(nets, ic, peer_pin, comp, l1, norm):
    """Andere Instanzen desselben Bauteils, deren `peer_pin` an einem der `nets` hängt.
    Mehrfach-Pins zählen mit (RTN, RTN_1, RTN_2 -> RTN)."""
    part = _part_id(comp.get(ic))
    out = set()
    for n in l1["nets"]:
        if n["name"] not in nets:
            continue
        for nd in n["nodes"]:
            rd = nd["refdes"]
            if rd == ic or _part_id(comp.get(rd)) != part:
                continue
            g = norm(nd.get("pin_name"))
            if g == peer_pin or g.startswith(peer_pin + "_"):
                out.add(rd)
    return sort_refs(out)


def _vals(refs, comp, kind):
    """„R78 = 1kΩ, R80 = 10kΩ“ — natürlich sortiert."""
    unit = {"R": "Ω", "C": "F", "L": "H"}.get(kind, "")
    return ", ".join(f"{rd} = {fmt_si((comp.get(rd) or {}).get('value_si'))}{unit}"
                     for rd in sort_refs(refs))


def _v(x):
    return f"{x:g} V".replace(".", ",")


def _not_drawn_at_pin(p, func, label, good, src_nets, balls, proximity):
    """HINWEIS-Tupel, wenn ein vorhandenes Pflicht-C bei einem KLEINEN IC nicht per
    Leitung am Pin gezeichnet ist, sonst None. Großen ICs (ab GROUP_DECOUPLING_MIN_PINS)
    ist die gesammelt gezeichnete Entkopplung erlaubt. `per: pin` verlangt den
    Kondensator an jedem Pin der Funktion, sonst genügt einer an irgendeinem."""
    if not proximity or p["kind"] != "C" or not balls:
        return None
    n_pins = proximity.get("n_pins", 0)
    if n_pins >= GROUP_DECOUPLING_MIN_PINS:
        return None
    good = set(good)
    drawn = {b: {e["refdes"] for e in proximity.get("pins", {}).get(str(b), [])} & good
             for b in balls}
    bare = sorted((b for b, refs in drawn.items() if not refs), key=str)
    if p.get("per") != "pin" and len(bare) < len(balls):
        return None                                    # einer an irgendeinem Pin genügt
    if not bare:
        return None
    pins = ", ".join(str(b) for b in bare)
    return ("HINWEIS", func,
            f"{label}: an Pin {pins} ist kein passender Kondensator gezeichnet — "
            f"{len(good)} hängen nur über das Netz {', '.join(sorted(src_nets))} daran. "
            f"Bei einem kleinen IC ({n_pins} Pins) bitte die Entkopplung direkt an den Pin "
            f"zeichnen: der Schaltplan ist die Vorlage für die Platzierung im Layout.",
            p["justification"], p.get("sources"))


def _other_rail(p, other_nets, tgt_nets, levels):
    """Bewertung „richtiger Wert, andere Schiene“: (passt?, netz, v, v_ref, lo, hi) oder
    None, wenn eine der beiden Spannungen unbekannt ist (dann bleibt die alte Meldung).

    v_ref = Sollspannung der geforderten Schiene, v = die der tatsächlich angeschlossenen.
    Fenster aus der Regel (`other_rail: {min_ratio, max}`, z.B. Logik-High-Schwelle und
    Pin-Grenze aus dem Datenblatt), sonst ±OTHER_RAIL_TOL um v_ref."""
    if not levels:
        return None
    def vn(n):
        a = levels.get(n) or {}
        return a.get("v_nom")
    refs = [vn(n) for n in tgt_nets if vn(n) is not None]
    cand = [(n, vn(n)) for n in sorted(other_nets) if vn(n) is not None]
    if not refs or not cand:
        return None
    v_ref = max(refs)
    net, v = cand[0]
    spec = p.get("other_rail") or {}
    lo = v_ref * float(spec["min_ratio"]) if spec.get("min_ratio") is not None \
        else v_ref * (1.0 - OTHER_RAIL_TOL)
    hi = float(spec["max"]) if spec.get("max") is not None else v_ref * (1.0 + OTHER_RAIL_TOL)
    return (lo - 1e-9 <= v <= hi + 1e-9, net, v, v_ref, lo, hi)
