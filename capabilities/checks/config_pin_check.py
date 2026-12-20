"""
config_pin_check.py - Config-/Strap-Pins: Betriebsmodus gegen project.cix VERIFIZIEREN.

Rolle „Inbetriebnahme/Konfiguration": Straps/Config-Pins legen den Betriebsmodus
eines Bauteils fest (MAC-Interface, Sendepegel, BOOT-Quelle …). Dieser Checker liest
den IST-Zustand der Straps aus dem Schaltplan (L1), leitet die IST-Option ab und
vergleicht sie mit dem bewusst gewählten SOLL-Modus im Decision-Log (project.cix).
NUR Verify — es wird nichts geschrieben (die gewollte Betriebsart bleibt menschliche
Entscheidung; später über den interaktiven Projekt-Steckbrief pflegbar).

ZWEI Strap-Arten, beide gegen denselben Decision-Log:
  `mode_straps:`  DIGITAL  - Pegel high/low an einem oder mehreren Pins.
  `value_straps:` WERTKODIERT - EIN Passiv, dessen WERT eine von N festen
                  Stützstellen trifft (Kodierwiderstand: I²C-Adresse, Strom-
                  begrenzung, Timing-Stufe). Eigene Toleranzklasse: nicht ein
                  Bereich und nicht ein Einzelwert, sondern eine TABELLE mit je
                  einem Fenster. Ein Wert zwischen zwei Fenstern ist ein FEHLER -
                  das Bauteil verhält sich dort undefiniert.

Datengetrieben aus dem Factsheet-Abschnitt `mode_straps:` (v2):
  - sets_mode : Modus (Schlüssel in project.cix instances[ic].modes)
  - straps    : logischer Strap -> mögliche Pin-Namen im Schaltplan
  - encoding  : Option -> {Strap: high|low|driven}; `driven` = der Pin hängt (direkt
                oder über einen Serienwiderstand) an einem aktiven Bauteil, das ihn
                zur Laufzeit setzt (TPS388 WDE: Design-Intent HOST_CONTROLLED). Nur Einträge mit
                `driven` suchen nach Treibern — blattübergreifend im Netzmodell.
                `pin:<Name>` = der Strap liegt an einem anderen Pin desselben ICs, direkt
                oder über einen Widerstand (INA226 A0 an SDA, CH340X Pin 6 über R an Pin 5);
                das geht vor dem Pegel des Netzes.
  - default   : Option bei Float (interne Pull-Widerstände)
  - float_level (opt): wohin ein floatender Strap intern zieht (low|high, Default low);
                als Dict je Strap, wenn die internen Pulls verschieden sind (ESP32: GPIO0
                Pull-up, GPIO2 Pull-down)
  - presence  (opt): "required" -> floatender Strap ist ein FEHLER (z.B. BOOT0)
  - pin_kind  (opt): "level" -> KEIN Strap, sondern ein Steuereingang, dessen Pegel
                dauerhaft gilt: fest nach VDD/GND gelegt oder vom Controller gesetzt
                (TPS388 WDE). Gleiche Prüfung, die Meldung spricht vom „Pegel an <Pin>“.
  - link      (opt): "ETH" -> Ende-Konsistenz mit dem MCU-Interface (IOC) prüfen
  - criticality: FIX/RANGE/FLEXIBEL -> FEHLER/WARNUNG/HINWEIS bei Ist≠Soll

Schwere:
  Ist ≠ Soll                         -> criticality (i.d.R. FEHLER)
  Strap floatend + presence:required -> FEHLER
  Strap mehrdeutig/unbekannt         -> WARNUNG (handlungsleitend)
  Modus nicht in project.cix        -> WARNUNG (Ist-Zustand gemeldet; Steckbrief pflegen)
  Ist = Soll                         -> OK (bei Float: HINWEIS „nur interner PD/MCU")
"""
import os
from checklib import (SEV, plain_index, comp_pin_nets,
                      passive_at_pin, val_match, is_gnd_net, mode_matches,
                      is_rail_net as _is_power_net, pins_named, fmt_ohm as _rfmt,
                      PASSIVE_TWO_POLES, make_normalizer)
from findings import make_finding, sort_refs, OK

CHECKER = "config_pin_check"                    # Endung "_check" -> Dock zeigt "config_pin"

# CubeMX/Hersteller-MediaInterface -> kanonisch (für die ETH-Ende-Konsistenz)
_MEDIA = {"HAL_ETH_MII_MODE": "MII", "HAL_ETH_RMII_MODE": "RMII", "HAL_ETH_RGMII_MODE": "RGMII"}


def media_to_mode(media):
    if not media:
        return None
    return _MEDIA.get(str(media).upper(), str(media))


# ------------------------------------------------------------------ Strap-Zustand
def _classify_net(name):
    if is_gnd_net(name):                        # EINE Masse-Erkennung (Potential-Tabelle)
        return "gnd"
    if _is_power_net(name):
        return "power"
    return "signal"


def _ic_pin_names(l1, ic):
    """Alle Pin-Namen (upper) der IC-Instanz — um fehlende Strap-Pins zu erkennen."""
    for c in l1.get("components", []):
        if c.get("refdes") == ic:
            return {(p.get("pin_name") or "").upper() for p in c.get("pins", [])}
    return set()


def _symbol_names(ic_pins, names, norm):
    """Pin-Namen im Symbol zu den Strap-Namen des Factsheets: der Name selbst oder ein
    `function_aliases`-Eintrag („GPIO0/ADC2_CH1/…“ → IO0)."""
    want = {str(n).upper() for n in names}
    return sorted(p for p in ic_pins if p and (p in want or norm(p) in want))


def _strap_resistors(idx, ic, nets):
    """Bestückte Widerstände direkt an den Strap-Netzen (ohne den IC) — die bestätigten
    Bauteile."""
    comp, _net_of, net_nodes = idx
    return {rd for net in nets for rd, _pin in net_nodes.get(net, [])
            if rd != ic and (comp.get(rd) or {}).get("kind") == "R"
            and not comp[rd].get("dnp")}


def _level_of(idx, ic, nets):
    """Strap-Pegel aus der Beschaltung: high (nach Power), low (nach GND),
    float (kein externer Pull) oder ambiguous (beides)."""
    comp, net_of, net_nodes = idx
    levels = set()
    for net in nets:
        c = _classify_net(net)
        if c == "gnd":
            levels.add("low"); continue
        if c == "power":
            levels.add("high"); continue
        for rd, _pin in net_nodes.get(net, []):        # Widerstände auf dem Netz verfolgen
            c = comp.get(rd) or {}
            if rd == ic or c.get("kind") != "R" or c.get("dnp"):   # unbestückt: kein Pull
                continue
            for far in comp_pin_nets(rd, net_of).values():
                if far == net:
                    continue
                fc = _classify_net(far)
                if fc == "gnd":
                    levels.add("low")
                elif fc == "power":
                    levels.add("high")
    if not levels:
        return "float"
    if levels == {"high"}:
        return "high"
    if levels == {"low"}:
        return "low"
    return "ambiguous"


def _uses_driven(entry, strap=None):
    """Kennt die Kodierung den Pegel `driven` (Pin von einem Controller-Port gesetzt) —
    für irgendeinen bzw. für diesen Strap? Nur dann wird nach Treibern gesucht —
    Doppelfunktions-Straps (ADIN1100: RX_CLK am MCU, ESP32: GPIO2 am SD-Slot) hängen
    auch an einem IC, werden dort aber als Strap gelesen."""
    return any(lvl == "driven" for enc in (entry.get("encoding") or {}).values()
               for k, lvl in (enc or {}).items() if strap is None or k == strap)


def _drivers(model, ic, pin_funcs):
    """Aktive Bauteile (kein R/C/L, nicht der IC selbst, nicht DNP), die das Strap-Netz
    treiben — direkt oder über einen Serienwiderstand. Gesucht im globalen Netzmodell,
    denn der Controller liegt meist auf einem anderen Blatt."""
    comp, net_of, net_nodes = plain_index(model)

    def active(rd):
        c = comp.get(rd) or {}
        return rd != ic and not c.get("dnp") and c.get("kind") not in PASSIVE_TWO_POLES

    out = set()
    for net, _pin in pins_named(model, ic, pin_funcs):
        if _classify_net(net) != "signal":
            continue
        for rd, _p in net_nodes.get(net, []):
            if active(rd):
                out.add(rd)
            elif (comp.get(rd) or {}).get("kind") == "R":
                for far in comp_pin_nets(rd, net_of).values():
                    if far != net and _classify_net(far) == "signal":
                        out |= {r for r, _ in net_nodes.get(far, []) if active(r)}
    return out


def _float_level(entry, strap):
    """Ruhepegel eines offenen Straps (interner Pull): Wert oder Dict je Strap."""
    flt = entry.get("float_level", "low")
    return flt.get(strap, "low") if isinstance(flt, dict) else flt


def _pin_targets(entry, strap):
    """Pin-Namen, an denen dieser Strap laut Kodierung liegen kann (`pin:<Name>`)."""
    return {str(enc.get(strap))[4:] for enc in (entry.get("encoding") or {}).values()
            if str((enc or {}).get(strap, "")).startswith("pin:")}


def _linked_pin(idx, l1, ic, nets, targets, resolve):
    """Liegt das Strap-Netz an einem der Ziel-Pins des ICs — direkt oder über einen
    Widerstand? -> `pin:<Name>` oder None. `resolve`: Factsheet-Name -> Symbol-Namen."""
    comp, net_of, net_nodes = idx
    for tgt in sorted(targets):
        tnets = {nm for nm, _ in pins_named(l1, ic, resolve([tgt]))}
        if nets & tnets:
            return f"pin:{tgt}"
        for net in nets:
            for rd, _pin in net_nodes.get(net, []):
                c = comp.get(rd) or {}
                if rd != ic and c.get("kind") == "R" and not c.get("dnp") \
                        and set(comp_pin_nets(rd, net_of).values()) & tnets:
                    return f"pin:{tgt}"
    return None


def _actual_option(entry, states):
    """(option, all_float): IST-Option aus den Strap-Pegeln bestimmen."""
    if states and all(s == "float" for s in states.values()):
        return entry.get("default"), True
    if any(s == "ambiguous" for s in states.values()):
        return None, False
    eff = {k: (v if v in ("high", "low", "driven") or str(v).startswith("pin:")
               else _float_level(entry, k)) for k, v in states.items()}
    for opt, enc in entry.get("encoding", {}).items():
        if all(eff.get(k) == lvl for k, lvl in enc.items()):
            return opt, False
    return None, False


# Soll-Beschaltung je Pegel als Klartext; das Factsheet kann sie über `strap_hints:`
# präzisieren (ADIN1100: High = 4,7 kΩ nach VDDIO).
STRAP_HINTS = {"high": "High (nach Versorgung)", "low": "Low (nach GND)",
               "driven": "an einen Controller-Port (Pegel per Firmware)"}


def _guidance(entry, option, hints=None):
    """Soll-Beschaltung je Strap für eine Zieloption als Klartext."""
    enc = entry.get("encoding", {}).get(option, {})
    hints = {**STRAP_HINTS, **(hints or {})}
    parts = []
    for strap, lvl in enc.items():
        pins = entry["straps"][strap]
        pins = "/".join(pins) if isinstance(pins, list) else str(pins)
        txt = f"an Pin {lvl[4:]}" if str(lvl).startswith("pin:") else hints.get(lvl, lvl)
        parts.append(f"{pins} {txt}")
    return "; ".join(parts)


# ------------------------------------------------------------------ Prüfung
# Fenster je Stützstelle, wenn das Factsheet keins angibt. FAKTOR wie überall im
# Schema (checklib.val_match): min = Wert/down, max = Wert*up — 1.05 also ±5 %.
DEFAULT_CODE_TOL = 1.05


def _code_windows(entry):
    """`encoding` -> [(option, spec)] mit aufgelöster Toleranz je Stützstelle.
    `tol` der Tabelle gilt für alle Einträge, ein eigenes `tol`/`value_si_min|max`
    am Eintrag geht vor (val_match wertet beides aus)."""
    tol = entry.get("tol", DEFAULT_CODE_TOL)
    out = []
    for opt, spec in (entry.get("encoding") or {}).items():
        spec = dict(spec or {})
        spec.setdefault("tol", tol)
        out.append((str(opt), spec))
    return out


def _window(spec):
    """(lo, hi) einer Stützstelle — für Text und Überlappungsprüfung.
    Exakt dieselbe Rechnung wie checklib.val_match, damit Anzeige und Entscheidung
    nicht auseinanderlaufen."""
    v, tol = spec.get("value_si"), spec.get("tol")
    lo, hi = spec.get("value_si_min"), spec.get("value_si_max")
    if v is not None and tol is not None:
        d, u = ((float(tol.get("down", 1.0)), float(tol.get("up", 1.0)))
                if isinstance(tol, dict) else (float(tol), float(tol)))
        tlo, thi = v / d, v * u
        lo = tlo if lo is None else max(lo, tlo)
        hi = thi if hi is None else min(hi, thi)
    return lo, hi


def check_value_straps(fs, l1, ic, declared_modes):
    """`value_straps:` - Kodierwiderstand gegen den Decision-Log verifizieren."""
    out = []
    declared_modes = declared_modes or {}
    for entry in (fs.get("value_straps") or []):
        mode = entry.get("sets_mode")
        sev = SEV.get(entry.get("criticality"), "WARNUNG")
        spec = entry.get("component") or {}
        pin = spec.get("pin")
        hits, ball, _pin_net = passive_at_pin(l1, ic, spec)

        def emit(level, msg, conf="hoch", refs=(ic,)):
            out.append(make_finding(CHECKER, level, msg, confidence=conf, main_ref=ic,
                                    main_pin=({"refdes": ic, "pin": ball} if ball else None),
                                    refs=list(refs), tag=mode,
                                    justification=entry.get("justification"),
                                    sources=entry.get("sources")))

        windows = _code_windows(entry)
        if not windows:
            continue

        # (0) Selbsttest des Factsheets: überlappende Fenster machen die Tabelle mehrdeutig.
        ranges = sorted(((_window(sp), opt) for opt, sp in windows),
                        key=lambda x: (x[0][0] if x[0][0] is not None else 0))
        for (lo_a, hi_a), a in ranges:
            for (lo_b, _hi_b), b in ranges:
                if a < b and hi_a is not None and lo_b is not None and hi_a > lo_b:
                    emit("WARNUNG", f"{mode}: Kodierfenster von '{a}' und '{b}' überlappen "
                                    f"({_rfmt(hi_a)} > {_rfmt(lo_b)}) — Toleranz im Factsheet "
                                    f"zu groß, die Tabelle ist nicht eindeutig.")
                    break

        # (1) Beschaltung eindeutig?
        kind = spec.get("kind", "R")
        if not hits:
            emit(sev, f"{mode}: kein {kind} an {ic}.{pin} (gegen {spec.get('to', 'GND')}) "
                      f"gefunden — der Kodierwert ist nicht gesetzt.")
            continue
        if len(hits) > 1:
            emit("WARNUNG", f"{mode}: mehrere {kind} an {ic}.{pin} "
                            f"({', '.join(rd for rd, _ in hits)}) — eindeutige Beschaltung nötig.",
                 refs=[ic] + [rd for rd, _ in hits])
            continue

        rd, value = hits[0]
        refs = [ic, rd]
        match = [opt for opt, sp in windows if val_match(value, sp)]
        table = ", ".join(f"{_rfmt(sp.get('value_si'))}={opt}"
                          for opt, sp in sorted(windows, key=lambda x: x[1].get("value_si") or 0))

        # (2) Wert trifft keine Stützstelle -> das Bauteil ist dort undefiniert.
        if not match:
            near = sorted(windows, key=lambda x: abs((x[1].get("value_si") or 0) - value))[:2]
            alt = " bzw. ".join(f"{_rfmt(sp.get('value_si'))} ({opt})" for opt, sp in near)
            emit("FEHLER", f"{mode}: {rd} = {_rfmt(value)} trifft keine der "
                           f"{len(windows)} zulässigen Stützstellen — der Wert liegt zwischen "
                           f"zwei Kodierfenstern und ergibt keinen definierten Zustand. "
                           f"Nächstliegend: {alt}. Zulässig: {table}.", refs=refs)
            continue

        # (3) mehrdeutig (überlappende Fenster, s. (0)) -> keine Aussage erzwingen
        if len(match) > 1:
            emit("WARNUNG", f"{mode}: {rd} = {_rfmt(value)} passt auf mehrere Stützstellen "
                            f"({', '.join(match)}) — Factsheet-Toleranz einengen.", refs=refs)
            continue

        actual = match[0]
        decl = declared_modes.get(mode)
        if decl is None:
            emit("WARNUNG", f"{mode}: intended mode nicht in project.cix deklariert; "
                            f"{rd} = {_rfmt(value)} ergibt '{actual}'. In der Projekt-"
                            f"Konfiguration bewusst festlegen.", refs=refs)
        elif str(actual).upper() == str(decl).upper():
            emit(OK, f"{mode} = {actual} verifiziert ({rd} = {_rfmt(value)}).", refs=[rd])
        else:
            want = dict(windows).get(str(decl))
            g = (f"Für '{decl}': {_rfmt(want.get('value_si'))}." if want else
                 f"'{decl}' kommt in der Tabelle nicht vor. Zulässig: {table}.")
            emit(sev, f"{mode}: {rd} = {_rfmt(value)} ergibt '{actual}', project.cix sagt "
                      f"'{decl}' — angleichen. {g}", refs=refs)
    return out


def _glob_any(name, patterns):
    import fnmatch
    u = (name or "").upper()
    return next((p for p in patterns if fnmatch.fnmatchcase(u, str(p).upper())), None)


def _mode_txt(cond):
    """{MODUS: wert|[werte]} -> 'MODUS=a|b' für die Meldung."""
    return ", ".join(f"{k}={'|'.join(v) if isinstance(v, list) else v}"
                     for k, v in (cond or {}).items())


def check_mode_requires(fs, ic, declared_modes):
    """Gegenprobe Modus ↔ Modus (`mode_requires:`): ein erklärter Modus verlangt einen
    bestimmten anderen (ADIN1100: 50-MHz-RMII-Takt nur mit MAC_INTERFACE=RMII). Geurteilt
    wird nur, wenn BEIDE Seiten erklärt sind — ohne Erklärung gibt es nichts zu
    widersprechen; passt es, ist das eine Bestätigung."""
    out, modes = [], declared_modes or {}
    for rule in fs.get("mode_requires") or []:
        cond, need = rule.get("if") or {}, rule.get("then") or {}
        if not mode_matches(cond, modes) or any(k not in modes for k in need):
            continue
        sev = SEV.get(rule.get("criticality"), "WARNUNG")
        just, src = rule.get("justification", ""), rule.get("sources")
        have = ", ".join(f"{k}={modes[k]}" for k in need)
        is_ = ", ".join(f"{k}={modes[k]}" for k in cond)
        if mode_matches(need, modes):
            out.append(make_finding(CHECKER, OK, f"{ic}: {is_} passt zu {have}.",
                                    main_ref=ic, refs=[ic], tag=rule.get("id"),
                                    justification=just, sources=src))
        else:
            out.append(make_finding(
                CHECKER, sev,
                f"{ic}: {is_} verlangt {_mode_txt(need)}, project.cix sagt {have} — "
                f"einen der beiden Modi angleichen.",
                confidence="hoch", main_ref=ic, refs=[ic], tag=rule.get("id"),
                justification=just, sources=src))
    return out


def check_mode_usage(fs, model, ic, declared_modes, pin_cfg=None):
    """Gegenprobe Modus ↔ Umsetzung (`mode_forbids:`): ein erklärter Modus schließt
    Funktionen aus — taucht eine davon trotzdem auf, ist das ein Widerspruch.

    Beispiel STM32: ANALOG_SUPPLY=NONE (kein ADC/DAC/VREFBUF, VDDA/VREF+ ohne
    Entkopplung) — aber die CubeMX-Konfiguration aktiviert ADC2, oder ein Netz namens
    ADC2_INP2 endet an einem MCU-Pin. Gesucht wird an zwei Stellen:
      - `pin_cfg` (normalisierte Pin-Konfiguration, z.B. .ioc): aktivierte Peripherie
        und Pin-Signale;
      - `model` (Netzmodell, blattübergreifend): Netze am IC, deren Name passt — mit
        den übrigen Bauteilen am Netz (z.B. ein Messteiler), damit man sie findet.
    Nur wenn der Modus ERKLÄRT ist — ohne Erklärung gibt es nichts zu widersprechen."""
    out = []
    for rule in fs.get("mode_forbids") or []:
        mode, when = rule.get("mode"), rule.get("when")
        choice = (declared_modes or {}).get(mode)
        if choice is None or str(choice).upper() not in {str(w).upper() for w in
                                                          (when if isinstance(when, list) else [when])}:
            continue
        pats = rule.get("functions") or []
        sev = SEV.get(rule.get("criticality"), "WARNUNG")
        just, src = rule.get("justification", ""), rule.get("sources")
        what = rule.get("label") or ", ".join(pats)

        if pin_cfg is not None:
            ips = sorted(ip for ip in (getattr(pin_cfg, "peripherals", {}) or {})
                         if _glob_any(ip, pats))
            pins = [(p.port, p.signal) for p in (getattr(pin_cfg, "pins", []) or [])
                    if _glob_any(p.signal, pats)]
            if ips or pins:
                src_name = os.path.basename(getattr(pin_cfg, "path", "") or "") or "Pin-Konfiguration"
                detail = []
                if ips:
                    detail.append(f"aktiviert: {', '.join(ips)}")
                if pins:
                    detail.append("Pins: " + ", ".join(f"{pt}={sg}" for pt, sg in pins))
                out.append(make_finding(
                    "config_pin_check", sev,
                    f"{ic}: {mode}={choice} schließt {what} aus, aber '{src_name}' nutzt sie "
                    f"({'; '.join(detail)}). Modus oder Konfiguration anpassen.",
                    confidence="hoch", main_ref=ic, refs=[ic], tag=f"{mode}:{choice}",
                    justification=just, sources=src))

        for n in (model or {}).get("nets") or []:
            at_ic = [nd for nd in n.get("nodes") or [] if nd.get("refdes") == ic]
            if not at_ic or not _glob_any(n.get("name"), pats):
                continue
            others = sort_refs({nd["refdes"] for nd in n["nodes"] if nd.get("refdes") != ic})
            pin = at_ic[0].get("pin_name") or at_ic[0].get("pin")
            out.append(make_finding(
                "config_pin_check", sev,
                f"{ic}: {mode}={choice} schließt {what} aus, aber das Netz '{n['name']}' "
                f"liegt an {ic}.{pin}"
                + (f" (weitere Bauteile am Netz: {', '.join(others)})" if others else "")
                + ". Wird die Funktion noch gebraucht, passt der Modus nicht; sonst die "
                  "Beschaltung entfernen oder umwidmen.",
                confidence="hoch", main_ref=ic, refs=[ic] + others, nets=[n["name"]],
                main_pin={"refdes": ic, "pin": at_ic[0].get("pin")},
                tag=f"{mode}:{choice}", justification=just, sources=src))
    return out


def check(fs, l1, ic, declared_modes, link_media=None, model=None):
    """Straps einer IC-Instanz gegen den Decision-Log verifizieren
    (digital über `mode_straps:`, wertkodiert über `value_straps:`).
    `model`: globales Netzmodell für den Pegel `driven` (Controller auf anderem Blatt);
    ohne Modell wird nur auf dem Blatt `l1` gesucht."""
    out = check_value_straps(fs, l1, ic, declared_modes)
    straps = fs.get("mode_straps") or []
    if not straps:
        return out
    idx = plain_index(l1)
    ic_pins = _ic_pin_names(l1, ic)
    norm = make_normalizer(fs)
    resolve = lambda names: _symbol_names(ic_pins, names, norm) or list(names)
    hints = fs.get("strap_hints")

    for entry in straps:
        mode = entry.get("sets_mode")
        sev = SEV.get(entry.get("criticality"), "WARNUNG")
        states, ball, missing, strap_rs, drivers = {}, None, [], set(), set()
        all_pins = []
        for p in (entry.get("straps") or {}).values():
            all_pins += p if isinstance(p, list) else [p]
        level_pin = entry.get("pin_kind") == "level"
        what = f"Pegel an {'/'.join(all_pins)}" if level_pin else "Strap"
        for name, pin_funcs in (entry.get("straps") or {}).items():
            pf = pin_funcs if isinstance(pin_funcs, list) else [pin_funcs]
            if ic_pins and not _symbol_names(ic_pins, pf, norm):
                missing.append(pf)                      # kein Kandidat ist ein Pin des ICs
            hits = pins_named(l1, ic, resolve(pf))
            nets = {nm for nm, _ in hits}
            ball = ball or (hits[0][1] if hits else None)
            states[name] = _level_of(idx, ic, nets)
            linked = _linked_pin(idx, l1, ic, nets, _pin_targets(entry, name), resolve)
            if linked:                              # Pin-Verbindung geht vor dem Netzpegel
                states[name] = linked
            strap_rs |= _strap_resistors(idx, ic, nets)
            drv = _drivers(model or l1, ic, resolve(pf)) if _uses_driven(entry, name) else set()
            if drv:                                 # Port gewinnt, ein Pull ist nur der Reset-Pegel
                states[name] = "driven"
                drivers |= drv

        def emit(level, msg, conf="hoch", copyables=None, refs=(ic,)):
            out.append(make_finding(CHECKER, level, msg, confidence=conf, main_ref=ic,
                                    main_pin=({"refdes": ic, "pin": ball} if ball else None),
                                    refs=list(refs), tag=mode, copyables=copyables))

        # (0a) Strap-Pin am Symbol nicht auffindbar -> Pinname-Mismatch (Symbol/Factsheet),
        # NICHT still als „floatend" behandeln. Häufige Ursache: vertauschte Buchstaben
        # im Pulsonix-Symbol (z.B. RDX_0 statt RXD_0).
        if missing:
            want = "; ".join("/".join(pf) for pf in missing)
            avail = ", ".join(sorted(p for p in ic_pins if p))
            emit("WARNUNG", f"{mode}: {'Pin' if level_pin else 'Strap-Pin'} {want} an {ic} "
                            f"nicht im Symbol gefunden — Pinname im Schaltplan-Symbol/Factsheet "
                            f"prüfen ({'Pin' if level_pin else 'Strap'} sonst als "
                            f"floatend fehlinterpretiert). Vorhandene Pins u.a.: "
                            f"{', '.join(sorted(p for p in ic_pins if p)[:24])}.",
                 copyables=[["Pinname", want], ["Vorhandene Pins", avail]])   # nur im Text -> kopierbar
            continue

        all_float = bool(states) and all(s == "float" for s in states.values())

        # (0) Präsenz-Pflicht (z.B. BOOT0): floatend = FEHLER
        if entry.get("presence") == "required" and all_float:
            emit("FEHLER", f"{mode}: {what} floatend" + ("" if level_pin else f" ({'/'.join(all_pins)})")
                           + f" — definierten Pegel "
                           f"setzen (kein interner Pull vorhanden).")
            continue

        actual, was_float = _actual_option(entry, states)
        decl = declared_modes.get(mode)

        # (1) ETH-Ende-Konsistenz (MCU-IOC <-> dieser Baustein)
        if entry.get("link") == "ETH" and link_media:
            stm = media_to_mode(link_media)
            other = decl or actual
            if stm and other and str(stm).upper() != str(other).upper():
                emit("FEHLER", f"ETH-Ende-Konsistenz: MCU-Interface (Pin-Konfiguration) = {stm}, {ic} "
                               f"{mode} = {other} — beide Enden des Links müssen gleich sein.")

        # (2) IST vs SOLL
        if actual is None:
            tgt = f"Soll={decl}" if decl else "Soll (nicht deklariert)"
            g = _guidance(entry, decl, hints) if decl else ""
            emit("WARNUNG", f"{mode}: {what} mehrdeutig/unbekannt ({states}). "
                            f"Für {tgt} setze: {g}" if g else
                            f"{mode}: {what} mehrdeutig/unbekannt ({states}).")
        elif decl is None:
            hint = " (nur interner PD/MCU — kein externer Strap)" if was_float else ""
            emit("WARNUNG", f"{mode}: intended mode nicht in project.cix deklariert; {what} ergibt "
                            f"'{actual}'{hint}. In der Projekt-Konfiguration bewusst festlegen.")
        elif str(actual).upper() == str(decl).upper():
            if was_float:
                emit("HINWEIS", f"{mode} = {actual} verifiziert (nur interner PD/MCU — kein externer Strap).")
            elif drivers:
                emit(OK, f"{mode} = {actual} verifiziert (getrieben von "
                         f"{', '.join(sort_refs(drivers))}).", refs=sort_refs(drivers))
            elif strap_rs:
                emit(OK, f"{mode} = {actual} verifiziert ({'Pull' if level_pin else 'Strap'} "
                         f"{', '.join(sort_refs(strap_rs))} "
                         f"passt zu project.cix).", refs=strap_rs)
            else:                                   # ohne Widerstand fest verdrahtet
                emit(OK, f"{mode} = {actual} verifiziert (fest verdrahtet, passt zu "
                         f"project.cix).")
        else:
            emit(sev, f"{mode}: {what} ergibt '{actual}', project.cix sagt '{decl}' — angleichen. "
                      f"Für '{decl}': {_guidance(entry, decl, hints)}.")
    return out


# ------------------------------------------------------------------ CLI
