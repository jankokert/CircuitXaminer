"""connector_pinout_check.py - Steckerbelegung gegen eine führende Belegungsliste.

Ein Stecker verbindet zwei Baugruppen (Trägerplatine ↔ Modul). Seine Belegung steht in
einer Liste neben dem Projekt (Excel, `pinout_table.py`), und beide Schaltpläne müssen ihr
folgen. Welcher Stecker welche Belegung hat, sagt die Projektdatei:

    connectors:
      X18:
        pinout: MODUL              # Schlüssel unter `pinouts:` (Quelle + Spalten)
        not_connected: []         # Pins, die auf DIESER Platine offen bleiben dürfen

Der Vergleich ist hart: Pinnummer und Netzname kommen aus der Liste, die Netze aus dem
globalen Netzmodell. Gruppiert wird über `refdes_base` des Importers (X18.1 … X18.144
-> X18), ohne Namenswissen.

  - Netz weicht ab (auch: automatisch vergebener Name statt des gelisteten) -> FEHLER
  - Pin laut Liste nicht anzuschließen (Netzname `-`), aber angeschlossen  -> FEHLER
  - Pin laut Liste belegt, auf der Platine offen                          -> WARNUNG
    (außer er steht in `not_connected`)
  - Pin auf der Platine belegt, in der Liste nicht vorhanden              -> FEHLER
  - Pins der Liste, die der Stecker im Schaltplan nicht hat               -> WARNUNG
  - Liste nicht lesbar, Stecker nicht im Schaltplan                       -> WARNUNG
  - übereinstimmende Pins (auch: `-` und offen)                          -> OK (Bestätigung)

Offen heißt: kein Netz, oder ein automatisch benanntes Netz, das kein anderes Bauteil
erreicht (hängt in der Luft). Das bestimmt der Adapter; hier wird nur verglichen.

Die zweite Quelle sind Standard-Stecker (`check_standards`): USB-UART-Kabel, Debug-Stecker
und USB haben eine feste Belegung, sie steht in `knowledge/standards/connectors.yaml`:

    connectors:
      X42:
        standard: ftdi_ttl232r_3v3
        supply: input             # optional: Platine wird über diesen Stecker versorgt

Hier zählt nicht der Netzname, der ist meist aus Sicht der MCU vergeben, sondern die
Funktion am anderen Ende der Leitung. TXD eines Kabels ist sein Ausgang und muss auf einen
Empfänger treffen. Das andere Ende liefert bei einem IC die Mux-Tabelle oder der Pin-Name,
bei einem Stecker die Funktionsspalte seiner Belegungsliste (MCU auf anderer Baugruppe).

  - Leitung trifft auf ein widersprechendes Signal (TX an TX)          -> FEHLER
  - Masse-Pin an einem anderen Netz                                   -> FEHLER
  - Stecker liefert Spannung, Netz hat eine andere                    -> FEHLER
  - Stecker liefert Spannung auf ein Netz unbekannter Spannung, ohne
    `supply: input`                                                   -> WARNUNG
  - Pflicht-Pin offen oder fehlt, Codier-Pin belegt, zusätzlicher
    belegter Pin, Referenz-Pin nicht an einer Versorgung, Standard
    unbekannt                                                         -> WARNUNG
  - `supply: input`, Pin aber offen                                   -> WARNUNG
  - Stecker speist parallel zur Versorgung der Platine, ohne
    `supply: input`                                                   -> HINWEIS
  - Funktion am anderen Ende nicht feststellbar oder mehrdeutig       -> HINWEIS
  - Leitung, Masse, Referenz und Versorgung wie gefordert             -> OK
"""
import os
import re

import netlevels
import yamlio
from check_paths import KNOWLEDGE
from checklib import is_gnd_net, is_rail_net, plain_index, series_ends
from findings import OK, make_finding, sort_refs
from pinout_table import NO_CONNECT
from refsort import refdes_key

CHECKER = "connector_pinout_check"
SERIES_KINDS = {"R", "L", "NETTIE", "FUSE", "MECH"}   # Serienbauteile (MECH: Lötbrücke)


def _pin_ref(p):
    return {"refdes": p["refdes"], "pin": p["pin"]}


def _pin_txt(x, p):
    """'X18 Pin 3', bei Steckern aus Einzel-Pins mit CAD-Bezeichnung: 'X1 Pin 3 (CAD: X3.1)'."""
    return f"{x} Pin {p['pin']}" + (f" (CAD: {p['cad']})" if p.get("cad") else "")


def check(connectors):
    """connectors: [{connector, pinout, source, expected {Pin: Netz}, problems [Text],
    pins [{refdes, pin, net|None, auto, cad}], not_connected [Pin]}] — `cad`: CAD-Bezeichnung
    eines Pins aus einem Stecker aus Einzel-Pins (sonst None). — `pins` leer, wenn der
    Stecker im Schaltplan fehlt."""
    findings = []
    for c in connectors or []:
        x, name = c["connector"], c.get("pinout") or "?"
        src = c.get("source") or name
        for msg in c.get("problems") or []:
            findings.append(make_finding(
                CHECKER, "WARNUNG", f"{x}: Belegung '{name}' ({src}): {msg}",
                confidence="hoch", main_ref=x, refs=[x], tag="PINOUT_SOURCE"))
        expected = c.get("expected") or {}
        pins = sorted(c.get("pins") or [], key=lambda p: refdes_key(p["pin"]))
        if not pins:
            findings.append(make_finding(
                CHECKER, "WARNUNG",
                f"{x}: laut Projektdatei mit Belegung '{name}' zu prüfen, aber im Schaltplan "
                f"nicht gefunden.", confidence="hoch", main_ref=x, refs=[x],
                tag="CONNECTOR_MISSING"))
            continue
        if not expected:
            continue
        nc = {str(p) for p in c.get("not_connected") or []}
        matched = []
        for p in pins:
            want, net = expected.get(p["pin"]), p.get("net")
            if want is None:
                if net is not None:
                    findings.append(make_finding(
                        CHECKER, "FEHLER",
                        f"{_pin_txt(x, p)} liegt auf '{net}', die Belegung '{name}' führt "
                        f"diesen Pin nicht.", confidence="hoch", main_ref=p["refdes"],
                        main_net=net, main_pin=_pin_ref(p), refs=[p["refdes"]], nets=[net],
                        tag="PIN_NOT_IN_PINOUT"))
            elif want == NO_CONNECT:
                if net is None:
                    matched.append(p)
                    continue
                findings.append(make_finding(
                    CHECKER, "FEHLER",
                    f"{_pin_txt(x, p)} liegt auf '{net}', laut Belegung '{name}' darf an "
                    f"diesem Pin nichts angeschlossen sein.", confidence="hoch",
                    main_ref=p["refdes"], main_net=net, main_pin=_pin_ref(p),
                    refs=[p["refdes"]], nets=[net], tag="PIN_MUST_BE_OPEN"))
            elif net == want:
                matched.append(p)
            elif net is None:
                if p["pin"] in nc:
                    matched.append(p)
                    continue
                findings.append(make_finding(
                    CHECKER, "WARNUNG",
                    f"{_pin_txt(x, p)} ist offen, laut Belegung '{name}' führt er "
                    f"'{want}'.", confidence="hoch", main_ref=p["refdes"],
                    main_pin=_pin_ref(p), refs=[p["refdes"]], nets=[want], tag="PIN_OPEN"))
            else:
                how = " (automatisch vergebener Netzname)" if p.get("auto") else ""
                findings.append(make_finding(
                    CHECKER, "FEHLER",
                    f"{_pin_txt(x, p)} liegt auf '{net}'{how}, laut Belegung '{name}' "
                    f"muss er '{want}' führen.", confidence="hoch", main_ref=p["refdes"],
                    main_net=net, main_pin=_pin_ref(p), refs=[p["refdes"]],
                    nets=[net, want], copyables=[["Soll-Netz", want]],
                    tag="NET_MISMATCH"))
        have = {p["pin"] for p in pins}
        absent = sorted((pn for pn, want in expected.items()
                         if pn not in have and want != NO_CONNECT), key=refdes_key)
        if absent:
            findings.append(make_finding(
                CHECKER, "WARNUNG",
                f"{x}: {len(absent)} Pin(s) der Belegung '{name}' fehlen am Stecker im "
                f"Schaltplan ({', '.join(absent)}).", confidence="hoch", main_ref=x,
                refs=[x], tag="PIN_MISSING"))
        if matched:
            gates = sort_refs({p["refdes"] for p in matched})
            findings.append(make_finding(
                CHECKER, OK,
                f"{x}: {len(matched)} von {len(pins)} Pins entsprechen der Belegung "
                f"'{name}'.", confidence="hoch", main_ref=gates[0], refs=gates,
                tag="PINOUT_MATCH"))
    return {"findings": findings}


def load_standards():
    """Wissen über Standard-Stecker: {"signals": {…}, "standards": {…}}."""
    return yamlio.load(os.path.join(KNOWLEDGE, "standards", "connectors.yaml"))


def signals_in(text, signals):
    """Signale, die ein Funktionstext nennt: 'FDCAN1_RX / UART4_RX' -> {'UART_RX'}. Andere
    Peripherie mit gleichem Signalnamen (FDCAN1_RX) zählt nicht."""
    words = re.split(r"[\s/,;()]+", str(text or "").upper())
    return {sid for sid, s in (signals or {}).items()
            if any(re.fullmatch(s["pattern"], w) for w in words if w)}


def _contradicts(want, got, signals):
    """Widerspricht Signal `got` dem gesuchten `want`? Gleiche Gruppe, andere Seite."""
    a, b = signals[want], signals[got]
    return got != want and a["group"] == b["group"] and (
        a.get("side") is None or a.get("side") != b.get("side"))


def _line(idx, x, net):
    """Leitung ab einem Pin des Steckers `x`: `series_ends` ohne den Stecker selbst und
    ohne nicht bestückte Bauteile."""
    comp = idx[0]

    def skip(rd):
        c = comp.get(rd) or {}
        return (c.get("refdes_base") or rd) == x or bool(c.get("dnp"))

    return series_ends(idx, net, skip, SERIES_KINDS)


def _far_functions(idx, x, net, functions, ic_text):
    """Andere Enden einer Leitung, die etwas über ihre Funktion sagen:
    [(Anzeige, Funktionstext, RefDes)]."""
    comp = idx[0]
    out = []
    for rd, pin in _line(idx, x, net)[0]:
        c = comp.get(rd) or {}
        base = c.get("refdes_base") or rd
        if c.get("kind") == "CONN":
            text = functions.get((base, str(pin)))
        elif c.get("kind") == "IC":
            text = ic_text(rd, pin)
        else:
            continue
        if text:
            out.append((f"{base} Pin {pin}", text, rd))
    return out


def _check_signal(emit, x, p, spec, idx, signals, functions, ic_text):
    want = spec["expects"]
    head = f"{x} Pin {p['pin']} ({spec['name']}) → Netz '{p['net']}'"
    group = signals[want]["group"]
    ends = []                                            # (Anzeige, Text, RefDes, Signale)
    for lbl, text, rd in _far_functions(idx, x, p["net"], functions, ic_text):
        sigs = {s for s in signals_in(text, signals) if signals[s]["group"] == group}
        if sigs:
            ends.append((lbl, text, rd, sigs))
    refs = {p["refdes"], *(e[2] for e in ends)}
    wrong = [e for e in ends if want not in e[3]
             and any(_contradicts(want, s, signals) for s in e[3])]
    unclear = [e for e in ends if want in e[3]
               and any(_contradicts(want, s, signals) for s in e[3])]
    if wrong:
        lbl, text = wrong[0][:2]
        emit("FEHLER", f"{head} → {lbl} ({text}): falsch angeschlossen, gebraucht wird "
             f"{want}.", p, refs, "STD_SIGNAL_WRONG")
    elif unclear or not [e for e in ends if want in e[3]]:
        where = ", ".join(f"{e[0]} ({e[1]})" for e in ends) or "ohne Angabe"
        emit("HINWEIS", f"{head}: Funktion am anderen Ende nicht eindeutig ({where}), "
             f"gebraucht wird {want}. Im Schaltplan prüfen oder die Funktionsspalte der "
             f"Belegungsliste nutzen.", p, refs, "STD_SIGNAL_UNKNOWN")
    else:
        goal = ", ".join(f"{e[0]} ({e[1]})" for e in ends if want in e[3])
        emit(OK, f"{head} → {goal}: Gegenseite führt {want}.", p, refs, "STD_SIGNAL_MATCH")


def _check_supply(emit, x, p, spec, feed, levels, v_tol):
    """`feed`: laut Projektdatei versorgt dieser Stecker die Platine."""
    v, net = spec["voltage_v"], p["net"]
    pin = f"{x} Pin {p['pin']} ({spec['name']}, {v:g} V)"
    refs = {p["refdes"]}
    if net is None:
        if feed:
            emit("WARNUNG", f"{pin}: laut Projektdatei wird die Platine hier versorgt, der "
                 f"Pin ist aber offen.", p, refs, "STD_SUPPLY_OPEN")
        else:
            emit(OK, f"{pin} ist offen, der Stecker speist nichts ein.", p, refs,
                 "STD_SUPPLY_UNUSED")
        return
    lv = levels.get(net) or {}
    # Die Spannung, die die Spannungsebene aus genau diesem Stecker vorschlägt, ist keine
    # Gegenprobe: sie zählt hier als unbekannt. Ein anderer Vorschlag zählt, das Urteil
    # darauf ist höchstens HINWEIS.
    own = str(lv.get("origin") or "").startswith(f"vorschlag:stecker:{x}.")
    have = None if own else lv.get("v_nom")
    guess = netlevels.proposed(lv)
    if have is None:
        if feed:
            emit("HINWEIS", f"{pin} versorgt '{net}', die Spannung des Netzes ist nicht "
                 f"bekannt.", p, refs, "STD_SUPPLY_UNKNOWN")
        else:
            emit("WARNUNG", f"{pin} liegt auf '{net}', die Spannung des Netzes ist nicht "
                 f"bekannt. Soll die Platine hier versorgt werden, `supply: input` setzen.",
                 p, refs, "STD_SUPPLY_UNKNOWN")
    elif abs(have - v) > v_tol * v:
        how = ("Versorgungseingang und Netz weichen voneinander ab" if feed else
               "der Stecker speist gegen die Schiene, Pin offen lassen")
        emit(netlevels.capped("FEHLER", guess),
             f"{pin} liegt auf '{net}' ({have:g} V{', vorgeschlagen, nicht bestätigt' if guess else ''}): "
             f"{how}.", p, refs, "STD_SUPPLY_CONFLICT")
    elif feed:
        emit(OK, f"{pin} versorgt '{net}' ({have:g} V), wie in der Projektdatei erklärt.",
             p, refs, "STD_SUPPLY_INPUT")
    else:
        emit("HINWEIS", f"{pin} liegt auf '{net}' ({have:g} V) und speist parallel zur "
             f"Versorgung der Platine ein. Ist das gewollt, `supply: input` setzen.", p, refs,
             "STD_SUPPLY_PARALLEL")


def check_standards(connectors, model, knowledge, functions=None, ic_text=None, levels=None,
                    v_tol=0.05):
    """connectors: [{connector, standard, supply, pins [{refdes, pin, net|None}]}];
    `knowledge`: `load_standards()`; `functions`: {(Stecker, Pin): Funktionstext} aus den
    Belegungslisten; `ic_text(RefDes, Pin)`: Funktionstext eines IC-Pins; `levels`:
    Spannungsebenen je Netz."""
    idx = plain_index(model)
    signals, standards = knowledge.get("signals") or {}, knowledge.get("standards") or {}
    functions, levels = functions or {}, levels or {}
    ic_text = ic_text or (lambda _rd, _pin: None)
    out = []

    def emit(level, msg, p, refs, tag):
        net = p.get("net")
        out.append(make_finding(
            CHECKER, level, msg, confidence="hoch", main_ref=p["refdes"], main_net=net,
            main_pin=_pin_ref(p), refs=sort_refs(set(refs)), nets=[net] if net else [],
            tag=tag))

    def note(level, x, msg, tag):
        out.append(make_finding(CHECKER, level, msg, confidence="hoch", main_ref=x, refs=[x],
                                tag=tag))

    for c in connectors or []:
        x, sid = c["connector"], c["standard"]
        std = standards.get(sid)
        if std is None:
            note("WARNUNG", x, f"{x}: Standard '{sid}' ist nicht bekannt "
                 f"(knowledge/standards/connectors.yaml).", "STD_UNKNOWN")
            continue
        pins = {}
        for p in c.get("pins") or []:
            net = p.get("net")
            if net and not is_rail_net(net) and all(
                    ((idx[0].get(r) or {}).get("refdes_base") or r) == x
                    for r, _pin in idx[2].get(net, [])):
                net = None                               # hängt in der Luft -> offen
            pins[p["pin"]] = {**p, "net": net}
        if not pins:
            note("WARNUNG", x, f"{x}: laut Projektdatei {std['label']}, aber im Schaltplan "
                 f"nicht gefunden.", "CONNECTOR_MISSING")
            continue
        specs = {str(k): v for k, v in (std.get("pins") or {}).items()}
        grounds = []
        for pin in sorted(set(specs) | set(pins), key=refdes_key):
            spec, p = specs.get(pin), pins.get(pin)
            if p is None:
                if not spec.get("optional") and spec["role"] != "free":
                    note("WARNUNG", x, f"{x}: Pin {pin} ({spec['name']}) fehlt im Schaltplan.",
                         "STD_PIN_MISSING")
                continue
            if spec is None:
                if p["net"] is not None and not std.get("ignore_extra"):
                    emit("WARNUNG", f"{x} Pin {pin} liegt auf '{p['net']}', {std['label']} "
                         f"hat diesen Pin nicht.", p, {p["refdes"]}, "STD_PIN_EXTRA")
                continue
            role = spec["role"]
            if role == "supply_out":
                _check_supply(emit, x, p, spec, c.get("supply") == "input", levels, v_tol)
            elif role == "free":
                continue
            elif role == "nc":
                if p["net"] is not None:
                    emit("WARNUNG", f"{x} Pin {pin} ({spec['name']}) liegt auf '{p['net']}', "
                         f"der Pin muss frei bleiben.", p, {p["refdes"]}, "STD_PIN_NOT_FREE")
            elif p["net"] is None:
                if not spec.get("optional"):
                    emit("WARNUNG", f"{x} Pin {pin} ({spec['name']}) ist offen.", p,
                         {p["refdes"]}, "STD_PIN_OPEN")
            elif role == "ground":
                if is_gnd_net(p["net"]) or any(is_gnd_net(r) for r in _line(idx, x, p["net"])[1]):
                    grounds.append(p)
                else:
                    emit("FEHLER", f"{x} Pin {pin} ({spec['name']}) liegt auf '{p['net']}', "
                         f"nicht auf Masse.", p, {p["refdes"]}, "STD_GND_WRONG")
            elif role == "target_ref":
                if is_rail_net(p["net"]):
                    emit(OK, f"{x} Pin {pin} ({spec['name']}) liegt an der Versorgung "
                         f"'{p['net']}'.", p, {p["refdes"]}, "STD_REF_MATCH")
                else:
                    emit("WARNUNG", f"{x} Pin {pin} ({spec['name']}) liegt auf '{p['net']}', "
                         f"das ist keine Versorgung.", p, {p["refdes"]}, "STD_REF_WRONG")
            elif role == "signal":
                _check_signal(emit, x, p, spec, idx, signals, functions, ic_text)
        if grounds:
            gates = sort_refs({p["refdes"] for p in grounds})
            nums = ", ".join(p["pin"] for p in grounds)
            out.append(make_finding(
                CHECKER, OK, f"{x}: Masse-Pin(s) {nums} liegen auf Masse.", confidence="hoch",
                main_ref=gates[0], refs=gates, tag="STD_GND_MATCH"))
    return {"findings": out}
