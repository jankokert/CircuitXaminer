"""
voltage_divider_check.py - Spannungsteiler & Feedback-Netzwerke erkennen und prüfen (KEIN LLM).

Projektweiter Checker: findet resistive Teiler und
klassifiziert sie in zwei Typen, dokumentiert Teilungsverhältnis + resultierende
Spannungen und prüft — wo eine Soll-Spannung im Design steht — auf Abweichung.

  Typ A  Regler-Feedback: der Mittelabgriff geht auf einen FB-/VSNS-/ADJ-Pin eines
         DC/DC-Wandlers/LDO. Der Regler stellt V(FB)=Vref (Datenblatt) ein, also
             Vout = Vref · (Rtop + Rbot) / Rbot.
         Vref kommt aus der Parts-DB (Feld fb_ref_voltage), Soll-Vout aus der
         Spannungsebene des Ausgangsnetzes (netlevels: Netzname "3V0", power.rail_voltages,
         Factsheet, weitergereicht — ohne gerechnete Regler-Ausgänge, sonst prüfte sich der
         Teiler gegen sich selbst). Gerechnet und geurteilt wird
         in der Rechenvorlage `fb_divider` (capabilities/calc), die der Checker je
         Regler-FB bindet (Kennung fb_divider@<oberer Widerstand>, Annahmen aus `calculations:`).

  Typ B  Sense-/Monitor-Teiler: der Mittelabgriff geht auf einen hochohmigen
         Eingang (ADC/OPV/Komparator/Monitor). Ist die obere Spannung Vin bekannt
         (Spannungsebene des oberen Netzes), bindet der Checker die Rechenvorlage
         `divider_tap` (Kennung divider_tap@<oberer Widerstand>):
             Vmid = Vin · Rbot / (Rtop + Rbot);
         Soll ist die Spannung im Namen des Abgriffs (nur echte Mess-Eingänge), als
         Annahme änderbar. Abgriffe an Schwell-Eingängen (Schwellbereich im Namen,
         z. B. EN_1V18_1V23, oder `threshold_pins`) bleiben hier ERKANNT; die Rechnung
         `divider_threshold` bindet analog_config_check aus dem Factsheet.

Erkennung ist heuristisch -> jede Erkennung wird als INFO MIT CONFIDENCE gemeldet.
Serien-/Parallel-Ketten (E-Reihen-Feinabgleich mit 3 Widerständen) werden über die
Reduktion in checklib.resistor_legs aufgelöst.

Rückgabe: {"findings": [{level, confidence, msg, tag, detail}], "detections": [...],
           "n_err": int}. Schwere: FEHLER (Exit-Code) / WARNUNG / HINWEIS / INFO.
"""
from findings import sort_refs, OK                 # natürliche RefDes-Ordnung (refsort), Bestätigung
from checklib import plain_index, resistor_legs, pin_index, fmt_ohm as _rfmt, AUTO_NET
from netname_volt import parse_voltage, parse_range, format_v
import netlevels                                    # Herkunftstext der Spannungsebene

CHECKER = "voltage_divider_check"       # Ursprung jeder Meldung (Finding-Feld)
TEMPLATE = "fb_divider"                 # Rechenvorlage der Typ-A-Teiler (capabilities/calc)
TAP_TEMPLATE = "divider_tap"            # Rechenvorlage der Typ-B-Teiler mit bekannter V_in

from checklib import is_gnd_net as _is_gnd       # EINE Masse-Erkennung (Potential-Tabelle)
# Rail/Versorgungsnetz? Die WEITE Frage der Potential-Tabelle: auch wenn das Netz lokal
# (blattweise) nur R-Pins trägt (Cross-Sheet-Rail wie 'Vin') — sonst würde die obere
# Teiler-Rail wegkollabieren.
from potentials import may_be_supply as _looks_supply

# FB-/Sense-Pin-Funktionsnamen, die einen Regler-Feedback-Abgriff kennzeichnen.
FB_PINS = {"FB", "VFB", "VSNS", "VSENSE", "SENSE", "ADJ", "FBX", "VOSNS", "VOSENSE"}
# Hochohmige Mess-/Vergleichs-Eingänge -> Typ B mit etwas mehr Vertrauen.
SENSE_PINS = {"ADC", "AIN", "INP", "INN", "IN+", "IN-", "MON", "VMON", "CMP", "COMP_IN"}
DEFAULT_TOL = 0.10                      # ±10 %, wenn im Projekt nichts steht (= fb_divider.V_TOLERANCE)


def _tol_for(cfg, part_base, ic):
    """(Toleranz, Herkunft): per_instance > per_part > v_tol_default > DEFAULT_TOL.
    Herkunft None = Standardwert."""
    cfg = cfg or {}
    pi = (cfg.get("per_instance") or {})
    pp = (cfg.get("per_part") or {})
    if ic and ic in pi:
        return float(pi[ic]), f"Projektdatei · power.per_instance.{ic}"
    for k, v in pp.items():                # per_part: Schlüssel = Basis-Partnummer (Teilstring)
        if part_base and k.upper() in part_base.upper():
            return float(v), f"Projektdatei · power.per_part.{k}"
    if cfg.get("v_tol_default") is not None:
        return float(cfg["v_tol_default"]), "Projektdatei · power.v_tol_default"
    return DEFAULT_TOL, None


def _anon(net):
    """Anonymes Zählnetz (EDIF 'N02214', Pulsonix '$2214') -> Namensvorschlag sinnvoll."""
    return bool(AUTO_NET.match(net or ""))


def _consumers(mid, comp, net_nodes, pin_names):
    """Nicht-R-Verbraucher am Mittelknoten: [(refdes, kind, pin_name, part)]."""
    out = []
    for rd, pin in net_nodes.get(mid, []):
        c = comp.get(rd) or {}
        if c.get("kind") == "R":
            continue
        out.append((rd, c.get("kind"), pin_names.get((rd, pin), ""),
                    c.get("part") or c.get("value_display") or ""))
    return out


def _classify(mid, consumers, db_lookup):
    """(typ, ic, part, vref, category, confidence, pin_ok) bestimmen.
    typ in {'A','B',None}. pin_ok = FB-Pin per Name erkannt (nicht nur DB-Heuristik)."""
    def db_of(part):
        return (db_lookup(part) if (db_lookup and part) else None) or {}

    # Regler/Referenzen sind mal IC, mal SEMI (z.B. NCP781_ADJ-LDO, TL431).
    ACT = ("IC", "SEMI")
    fb_hit = [(rd, part) for rd, kind, pn, part in consumers
              if kind in ACT and pn in FB_PINS]
    unknown_ic = [(rd, part) for rd, kind, pn, part in consumers
                  if kind in ACT and not pn]
    sense_hit = [(rd, part) for rd, kind, pn, part in consumers
                 if kind in ACT and (pn in SENSE_PINS or pn.startswith(("MON", "AIN", "ADC")))]
    ic_any = [(rd, part) for rd, kind, pn, part in consumers if kind in ACT]

    # --- Typ A: NUR bei echtem FB-Pin (VSNS/FB/ADJ …). Ein EN-/GPIO-Teiler ist
    #     KEIN Feedback. Als Rückfall zählt ein adjustable-Regler mit UNBENANNTEM
    #     Pin am Knoten (niedriges Vertrauen). ---
    if fb_hit:
        rd, part = fb_hit[0]
        info = db_of(part)
        # Der FB-/ADJ-Pinname ist ein starkes, eindeutiges Signal -> Confidence hoch,
        # UNABHÄNGIG davon, ob das Teil in der DB steht (DB liefert nur zusätzlich Vref).
        return "A", rd, part, info.get("fb_ref_voltage"), info.get("category"), "hoch", True
    for rd, part in unknown_ic:
        info = db_of(part)
        if info.get("category") in ("dcdc_converter", "ldo") and info.get("output_type") == "adjustable":
            return "A", rd, part, info.get("fb_ref_voltage"), info.get("category"), "niedrig", False

    # --- Typ B: hochohmiger Mess-/Vergleichseingang (mittel) bzw. sonstiger
    #     IC-Eingang (niedrig, wird im Aufrufer streng gefiltert). ---
    if sense_hit:
        rd, part = sense_hit[0]
        return "B", rd, part, None, db_of(part).get("category"), "mittel", False
    if ic_any:
        rd, part = ic_any[0]
        return "B", rd, part, None, db_of(part).get("category"), "niedrig", False
    return None, None, None, None, None, None, False


def _fb_calc(ic, rtop_refs, rbot_refs, rtop, rbot, vref, vref_src, soll, soll_src, tol,
             tol_src, saved):
    """Rechnung `fb_divider` für einen Typ-A-Teiler binden und auswerten (Annahmen aus der
    Projektdatei angewandt). -> (Instance, Result)."""
    import calcengine                    # zieht SymPy — erst beim Rechnen, nicht beim App-Start
    chain = " (Ersatzwert)" if len(rtop_refs) > 1 or len(rbot_refs) > 1 else ""
    values = {"V_FB": vref, "R_1": rtop, "R_2": rbot, "V_out,soll": soll}
    sources = {"R_1": f"{', '.join(rtop_refs)} · Schaltplan{chain}",
               "R_2": f"{', '.join(rbot_refs)} · Schaltplan{chain}"}
    if vref_src:
        sources["V_FB"] = vref_src
    if soll_src:
        sources["V_out,soll"] = soll_src
    if tol_src:                                         # sonst Standardwert der Vorlage
        values["δV_pass"] = tol
        sources["δV_pass"] = tol_src
    # Hauptrolle = oberer Widerstand (Kennung fb_divider@<R_top>), natürlich sortiert
    inst = calcengine.Instance(TEMPLATE, refs={"R_top": sort_refs(rtop_refs),
                                               "R_bot": sort_refs(rbot_refs), "IC": ic},
                               values=values, sources=sources)
    _soll, annahmen, _err = inst.parse_saved(saved.get(inst.id))
    return inst, inst.evaluate(annahmen)


def _tap_calc(ic, rtop_refs, rbot_refs, rtop, rbot, vin, vin_src, soll, soll_src, tol, tol_src,
              saved):
    """Rechnung `divider_tap` für einen Mess-Teiler (Typ B) binden und auswerten (Annahmen
    aus der Projektdatei angewandt). -> (Instance, Result)."""
    import calcengine                    # zieht SymPy — erst beim Rechnen, nicht beim App-Start
    chain = " (Ersatzwert)" if len(rtop_refs) > 1 or len(rbot_refs) > 1 else ""
    values = {"V_in": vin, "R_1": rtop, "R_2": rbot, "V_mid,soll": soll}
    sources = {"V_in": vin_src,
               "R_1": f"{', '.join(rtop_refs)} · Schaltplan{chain}",
               "R_2": f"{', '.join(rbot_refs)} · Schaltplan{chain}"}
    if soll_src:
        sources["V_mid,soll"] = soll_src
    if tol_src:                                         # sonst Standardwert der Vorlage
        values["δV_pass"] = tol
        sources["δV_pass"] = tol_src
    inst = calcengine.Instance(TAP_TEMPLATE, refs={"R_top": sort_refs(rtop_refs),
                                                   "R_bot": sort_refs(rbot_refs), "IC": ic},
                               values=values, sources=sources)
    _soll, annahmen, _err = inst.parse_saved(saved.get(inst.id))
    return inst, inst.evaluate(annahmen)


def _check_sheet(l1, cfg, db_lookup, sheet_label, findings, detections, saved, calcs,
                 threshold_pins=frozenset(), levels=None, pins=None):
    comp, net_of, net_nodes = plain_index(l1)
    pin_names = {k: (pn or "").upper() for k, (_net, pn) in pin_index(l1).items()}

    def has_nonR_pin(net):
        return any((comp.get(rd) or {}).get("kind") != "R"
                   for rd, _p in net_nodes.get(net, []))

    def is_terminal(net):
        return (_is_gnd(net) or has_nonR_pin(net) or _looks_supply(net))

    levels, pins = levels or {}, pins or {}

    def gname(net):
        """Name im globalen Netzmodell: ein Blattnetz heißt dort u.U. anders (lokales
        '$12' im hierarchischen Blatt = '+3V0' oben) — über einen seiner Pins."""
        for rd, p in net_nodes.get(net, []):
            hit = pins.get((rd, p))
            if hit and hit[0]:
                return hit[0]
        return net

    def rail_voltage(net):
        """Nennspannung einer Schiene aus der Spannungsebene (None = unbekannt bzw. nur
        ein Bereich erklärt)."""
        return (levels.get(gname(net)) or {}).get("v_nom")

    def rail_source(net):
        return netlevels.source_text(gname(net), levels.get(gname(net)) or {})

    def rail_guess(net):
        """Schienenspannung nur vorgeschlagen: Urteil höchstens HINWEIS."""
        return netlevels.proposed(levels.get(gname(net)))

    def _pin_on_net(rd, net):
        """Pin von RefDes `rd`, der am Netz `net` hängt (für pin-genauen Findings-Sprung)."""
        for r, p in net_nodes.get(net, []):
            if r == rd:
                return p
        return None

    def emit(level, conf, msg, main_ref, main_net, refs=(), nets=(), tag="", main_pin=None,
             calc=None):
        if main_pin is None and main_ref and main_net:   # auf den IC-Pin am Haupt-Netz zentrieren
            pn = _pin_on_net(main_ref, main_net)
            if pn is not None:
                main_pin = {"refdes": main_ref, "pin": pn}
        findings.append({
            "level": level, "confidence": conf, "msg": msg, "tag": tag,
            "checker": CHECKER, "main_ref": main_ref, "main_net": main_net,
            "main_pin": main_pin, "main_pos": None,
            "refs": sort_refs({r for r in refs if r}),
            "nets": [n for n in dict.fromkeys(nets) if n],
            "sheet": sheet_label or None, "detail": None, "calc": calc})

    for mid in list(net_nodes):
        if _is_gnd(mid):
            continue
        consumers = _consumers(mid, comp, net_nodes, pin_names)
        if not consumers:                              # reiner Passiv-Knoten -> kein Interesse
            continue
        legs = resistor_legs(mid, comp, net_of, net_nodes, is_terminal)
        if len(legs) != 2:                             # kein sauberer 2-Bein-Teiler
            continue
        rails = list(legs)                             # zwei Rail-Netze
        # unteres Bein = GND-Rail; oberes Bein = die andere Rail
        gnd_rails = [r for r in rails if _is_gnd(r)]
        if gnd_rails:
            bot = gnd_rails[0]
            top = next(r for r in rails if r != bot)
        else:                                          # kein GND -> niedrigere Namensspannung = unten
            vs = {r: rail_voltage(r) for r in rails}
            top = max(rails, key=lambda r: (vs[r] is not None, vs[r] or 0))
            bot = next(r for r in rails if r != top)
        rtop_refs, rtop = legs[top]
        rbot_refs, rbot = legs[bot]
        if rtop <= 0 or rbot <= 0:                     # 0R-Bein = Brücke/Short, kein Teiler
            continue
        ratio = rbot / (rtop + rbot)                   # V(mid)/V(top) bei V(bot)=0

        typ, ic, part, vref, category, conf, pin_ok = _classify(mid, consumers, db_lookup)
        if typ is None:
            continue
        # Rausch-Gate: topologie-only Typ B (kein erkannter Mess-Eingang) nur, wenn
        # es wie ein echter Sense-Teiler aussieht (unten GND, oben eine Versorgung) — oder
        # am Schwell-Pin, den das Factsheet erklärt (analog_config `kind: divider`).
        at_threshold = (ic, pin_names.get((ic, _pin_on_net(ic, mid)), "")) in threshold_pins
        if typ == "B" and conf == "niedrig" and not at_threshold \
                and not (_is_gnd(bot) and _looks_supply(top)):
            continue
        loc = f" Blatt {sheet_label}" if sheet_label else ""
        tol, tol_src = _tol_for(cfg, part, ic)
        all_refs = [ic] + rtop_refs + rbot_refs
        all_nets = [mid, top, bot]
        div_txt = (f"Rtop={_rfmt(rtop)} ({'+'.join(rtop_refs)}), "
                   f"Rbot={_rfmt(rbot)} ({'+'.join(rbot_refs)}), Verhältnis {ratio:.4g}")

        # Netze der Erkennung mit ihrem GLOBALEN Namen: Spannungsebene, Pin-Bereiche und
        # Potentiale fragen das globale Modell (Meldungen nennen das Blattnetz).
        det = {"type": typ, "sheet": sheet_label, "mid": gname(mid), "top": gname(top),
               "bot": gname(bot),
               "ic": ic, "part": part, "ratio": ratio, "rtop": rtop, "rbot": rbot,
               "refs": rtop_refs + rbot_refs, "rtop_refs": rtop_refs, "rbot_refs": rbot_refs,
               "confidence": conf}

        if typ == "A":
            # Highlight (roter Kreis) auf den FB-/Sense-Pin des Reglers am Mittelabgriff
            # setzen, NICHT auf den Ausgangs-/Eingangsknoten 'top' — der FB-Pin ist der
            # eindeutige Bezugspunkt eines Feedback-Netzwerks.
            _fbp = _pin_on_net(ic, mid)
            fb_ref = {"refdes": ic, "pin": _fbp} if _fbp is not None else None
            # Vref: primär Parts-DB (fb_ref_voltage), Rückfall = im FB-Netznamen kodiert.
            vref_db = vref
            vref_name = parse_voltage(mid).value
            if vref_db is not None:
                vref_use, vsrc = vref_db, "Datenblatt/DB"
            elif vref_name is not None:
                # FB-Netzname (z.B. U7_FB_0V6) ist eine explizite Entwickler-Angabe ->
                # als Vref-Quelle vollwertig (Confidence bleibt an der Struktur, nicht an DB).
                vref_use, vsrc = vref_name, "Netzname"
            else:
                vref_use, vsrc = None, None
            det["vref"] = vref_use; det["vref_src"] = vsrc
            # Rechnung binden: das Urteil trägt die Vorlage `fb_divider`, nicht dieser Code.
            soll = rail_voltage(top)
            soll_src = rail_source(top) if soll is not None else None
            vref_txt = {"Datenblatt/DB": f"{ic} · Bauteil-DB (fb_ref_voltage)",
                        "Netzname": f"{mid} · Netzname"}.get(vsrc)
            inst, res = _fb_calc(ic, rtop_refs, rbot_refs, rtop, rbot, vref_use, vref_txt,
                                 soll if soll is not None and soll > 0 else None, soll_src,
                                 tol, tol_src, saved)
            calcs.append(inst.to_dict(res))
            cid = inst.id
            if vref_use is None:
                emit("HINWEIS", conf,
                     f"FB-Netzwerk an {ic} ({part}) erkannt, aber Vref unbekannt (kein "
                     f"Parts-DB-Feld fb_ref_voltage, keine Spannung im FB-Netznamen) -> Vout "
                     f"nicht berechenbar. {div_txt}. Ausgang '{top}'.{loc}",
                     ic, top, all_refs, all_nets, tag="FB", main_pin=fb_ref, calc=cid)
                det["vout"] = None
                detections.append(det); continue
            vout = res.value("V_out")
            det["vout"] = vout
            src_note = "" if vsrc == "Datenblatt/DB" else f" (Vref aus {vsrc}, kein DB-Wert)"
            emit("INFO", conf,
                 f"FB-Netzwerk an {ic} ({part}): Vref={format_v(vref_use)}{src_note} am "
                 f"Mittelabgriff '{mid}', {div_txt} -> Vout={format_v(vout)} am Ausgang '{top}'.{loc}",
                 ic, top, all_refs, all_nets, tag="FB", main_pin=fb_ref, calc=cid)
            # Soll und Toleranz, wie die Rechnung sie anwendet (Annahmen der Projektdatei zuerst)
            soll_q, tol_q = res.quantities["V_out,soll"], res.quantities["δV_pass"]
            soll_use, tol_use = soll_q.value, tol_q.value
            guess = not soll_q.overridden and rail_guess(top)
            soll_txt = (f"Soll {format_v(soll_use)} (Projektdatei)" if soll_q.overridden
                        else f"Netz '{gname(top)}' = {format_v(soll_use)}"
                             + (" vorgeschlagen, nicht bestätigt" if guess else ""))
            narrow, wide = (c.passed for c in res.checks)
            if soll_use is not None and narrow is not None:
                dev = abs(vout - soll_use) / soll_use
                if not narrow:
                    # Vref (DB ODER FB-Netzname) und Soll (Ausgangsnetz) sind beide
                    # deklarierte Werte -> grobe Abweichung ist ein echter FEHLER.
                    lvl = netlevels.capped("WARNUNG" if wide else "FEHLER", guess)
                    emit(lvl, conf,
                         f"{ic}: berechnete Vout={format_v(vout)} weicht {dev*100:.1f} % vom Soll "
                         f"({soll_txt}, Toleranz ±{tol_use*100:.0f} %) ab.",
                         ic, top, all_refs, all_nets, tag="FB", main_pin=fb_ref, calc=cid)
                else:                            # Bestätigung: FB-Teiler trifft das Soll
                    emit(OK, conf,
                         f"{ic}: FB-Teiler {div_txt} ergibt Vout={format_v(vout)} — passt zum "
                         f"{soll_txt} (±{tol_use*100:.0f} %).",
                         ic, top, [r for r in all_refs if r != ic], all_nets, tag="FB",
                         main_pin=fb_ref, calc=cid)
            else:
                emit("INFO", conf,
                     f"{ic}: Ausgangsnetz '{top}' kodiert keine Soll-Spannung -> "
                     f"Ausgangsspannung beträgt rechnerisch {format_v(vout)}. Soll in der "
                     f"Rechnung eingeben und übernehmen.",
                     ic, top, all_refs, all_nets, tag="FB", main_pin=fb_ref, calc=cid)
            # Gegenprobe nur wenn Vref aus DB stammt und der Name etwas anderes suggeriert
            if vsrc == "Datenblatt/DB" and vref_name is not None \
                    and abs(vref_name - vref_use) > tol * max(vref_use, 1e-9):
                emit("WARNUNG", "hoch",
                     f"{ic}: FB-Netzname '{mid}' suggeriert {format_v(vref_name)}, die "
                     f"Referenzspannung ist aber {format_v(vref_use)} (Datenblatt).",
                     ic, mid, all_refs, all_nets, tag="FB")

        else:  # Typ B
            vin = rail_voltage(top)
            lo, hi = parse_range(mid)          # Schwell-/UVLO-Bereich im Namen (z.B. 1V18_1V23)
            mid_v = parse_voltage(mid).value
            det["vin"] = vin
            det["vin_src"] = rail_source(top) if vin is not None else None
            if vin is not None and lo is None and not at_threshold:
                # Mess-Abgriff mit bekannter Eingangsspannung: Rechnung `divider_tap` binden,
                # das Urteil der Namens-Gegenprobe trägt die Vorlage. Soll aus dem Netznamen
                # NUR für echte Mess-Abgriffe (conf != niedrig) — ein EN-/GPIO-Name ist keine
                # Spannungsangabe. Abgriff mit Schwellbereich im Namen: Modus Schwelle (später).
                vin_src = det["vin_src"]
                soll = mid_v if conf != "niedrig" and mid_v is not None and mid_v > 0 else None
                inst, res = _tap_calc(ic, rtop_refs, rbot_refs, rtop, rbot, vin, vin_src,
                                      soll, f"{mid} · Netzname" if soll is not None else None,
                                      tol, tol_src, saved)
                calcs.append(inst.to_dict(res))
                cid = inst.id
                vmid = res.value("V_mid")
                det["vmid"] = vmid
                emit("INFO", conf,
                     f"Spannungsteiler an {ic} ({part}): Vin='{top}'={format_v(vin)}, {div_txt} "
                     f"-> Mittelabgriff '{mid}' = {format_v(vmid)}.{loc}",
                     ic, mid, all_refs, all_nets, tag="DIV", calc=cid)
                soll_q, tol_q = res.quantities["V_mid,soll"], res.quantities["δV_pass"]
                (passed,) = (c.passed for c in res.checks)
                if passed is not None and vmid:
                    soll_txt = (f"Soll {format_v(soll_q.value)} (Projektdatei)" if soll_q.overridden
                                else f"Netznamen ({format_v(soll_q.value)}")
                    if not passed:
                        msg = (f"{ic}: Netzname '{mid}' suggeriert {format_v(soll_q.value)}, "
                               f"berechnet sind {format_v(vmid)}." if not soll_q.overridden else
                               f"{ic}: Abgriff '{mid}' = {format_v(vmid)} weicht vom "
                               f"{soll_txt} ab (±{tol_q.value*100:.0f} %).")
                        if rail_guess(top):
                            msg += f" Eingangsspannung '{gname(top)}' vorgeschlagen, nicht bestätigt."
                        emit(netlevels.capped("WARNUNG", rail_guess(top)), "mittel", msg, ic, mid,
                             all_refs, all_nets, tag="DIV", calc=cid)
                    else:
                        tail = (f"{soll_txt}, ±{tol_q.value*100:.0f} %)" if not soll_q.overridden
                                else f"{soll_txt} (±{tol_q.value*100:.0f} %)")
                        emit(OK, "mittel",
                             f"{ic}: Messteiler {div_txt} ergibt {format_v(vmid)} am Abgriff "
                             f"'{mid}' — passt zum {tail}.",
                             ic, mid, [r for r in all_refs if r != ic], all_nets, tag="DIV",
                             calc=cid)
            elif vin is not None:              # Schwell-Eingang (EN/UVLO): Rechnung über
                vmid = vin * ratio              # analog_config (divider_threshold), hier ERKANNT
                det["vmid"] = vmid
                rng = (f" (Namens-Schwelle {format_v(lo)}…{format_v(hi)})" if lo is not None else "")
                emit("INFO", conf,
                     f"Spannungsteiler an {ic} ({part}): Vin='{top}'={format_v(vin)}, {div_txt} "
                     f"-> Mittelabgriff '{mid}' = {format_v(vmid)}{rng}.{loc}",
                     ic, mid, all_refs, all_nets, tag="DIV")
            else:
                det["vmid"] = None
                rng = f" (Namens-Schwellbereich {format_v(lo)}…{format_v(hi)})" if lo is not None else ""
                emit("INFO", conf,
                     f"Spannungsteiler an {ic} ({part}): {div_txt}; obere Rail '{top}' ohne "
                     f"bekannte Spannung -> bei Vin=U ergibt sich Umid = {ratio:.4g}·U am "
                     f"Abgriff '{mid}'{rng}.{loc}",
                     ic, mid, all_refs, all_nets, tag="DIV")

        # Namenskonvention (großzügig): anonymer Mittelabgriff -> sanfter Vorschlag
        if _anon(mid):
            suffix = "_FB" if typ == "A" else "_SNS"
            hint_rail = top if rail_voltage(top) is not None else "<RAIL>"
            emit("HINWEIS", "—",
                 f"Abgriffnetz '{mid}' ist anonym; Konvention empfiehlt einen sprechenden "
                 f"Namen wie '{hint_rail}{suffix}' (bzw. '<REFDES>{suffix}_<Uref>').",
                 ic, mid, all_refs, all_nets, tag="NAME")
        detections.append(det)


def build_partsdb_lookup():
    """Callable part_str -> {category, output_type, fb_ref_voltage, output_voltage_min}
    aus der Parts-DB (Regler-Kategorien), Match über base_product_number/mpn als
    Teilstring des Schaltplan-Part-Strings. Ohne DB/Modul: None (graceful)."""
    try:                                        # pragma: no cover - umgebungsabhängig
        import partsdb                          # Suchpfad: app/paths bzw. editable install
    except Exception:
        return None
    table = {}
    for cat in ("dcdc_converter", "ldo"):
        try:
            rows = partsdb.query(cat, where=[])
        except Exception:
            continue
        for r in rows:
            key = (r.get("base_product_number") or r.get("mpn") or "").upper()
            if not key:
                continue
            p = r.get("params") or {}
            entry = {
                "category": r.get("category"),
                "output_type": p.get("output_type"),
                "fb_ref_voltage": p.get("fb_ref_voltage"),
                "output_voltage_min": p.get("output_voltage_min")}
            # Bei mehreren Zeilen je Basis-Partnummer die mit gepflegtem Vref bevorzugen.
            prev = table.get(key)
            if prev is None or (prev.get("fb_ref_voltage") is None
                                and entry.get("fb_ref_voltage") is not None):
                table[key] = entry
    if not table:
        return None
    keys = sorted(table, key=len, reverse=True)   # längster (spezifischster) Treffer zuerst

    def lookup(part):
        if not part:
            return None
        P = part.upper()
        for k in keys:
            if k in P:
                return table[k]
        return None
    return lookup


def check(sheets, project_cfg=None, db_lookup=None, saved=None, threshold_pins=(), levels=None,
          pins=None):
    """sheets: {blatt_label: l1} ODER ein einzelnes l1-dict. levels: Spannungsebene je Netz
    ({netz: {v_nom, origin, …}}, netlevels) — Quelle jeder Schienenspannung; pins:
    checklib.pin_index des globalen Modells (Blattnetz -> globaler Name). saved: Block `calculations:`
    der Projektdatei (Annahmen der Rechnungen: Soll-Spannung, Toleranz). threshold_pins:
    {(IC, Pin-Name)} mit Schaltschwelle im Factsheet (analog_config, `kind: divider`) — dort
    bindet analog_config_check `divider_threshold`, hier kein Abgriff. Rückgabe s. Modul-Doc."""
    if isinstance(sheets, dict) and "components" in sheets:     # einzelnes L1
        sheets = {sheets.get("block", ""): sheets}
    findings, detections, calcs = [], [], []
    for label, l1 in sheets.items():
        _check_sheet(l1, project_cfg, db_lookup, label, findings, detections,
                     saved or {}, calcs, frozenset(threshold_pins or ()), levels, pins)
    n_err = sum(1 for f in findings if f["level"] == "FEHLER")
    return {"findings": findings, "detections": detections, "calcs": calcs, "n_err": n_err}
