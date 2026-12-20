"""led_output_check.py - LED-Ausgänge eines Bausteins gegen den Design-Intent.

Ein PHY, ein Controller oder ein Supervisor hat Pins, die eine Status-LED treiben
(ADIN1100: LED_0, LED_1, LINK_ST). Ob und wie sie beschaltet sind, erklärt der Mensch in
project.cix (Modus vom allgemeinen Typ `led_wiring`, `mode_types.py`), dazu optional, was
die LED anzeigen soll. Datengetrieben aus dem Factsheet-Abschnitt `led_outputs:`:

    led_outputs:
      - id: "LED_1"
        pins: ["LED_1"]                 # mögliche Pin-Namen im Symbol
        wiring_mode: "LED_1"            # Modus mit mode_type led_wiring
        function_mode: "LED_1_FUNCTION" # optional: gedachte Funktion
        default_function: "TXRX_ACTIVITY"
        default_enabled: false          # ab Werk aus -> Firmware muss ihn freischalten
        enable_hint: "…"                # was die Firmware dafür setzt
        function_register: "…"          # Register für eine andere Funktion
        polarity: "autosense"           # autosense | active_high | active_low
        polarity_hint: "…"              # Register für die umgekehrte Polarität
        fixed_function: "…"             # statt function_mode: feste Bedeutung

Die Beschaltung liest der Checker aus dem Netz am Pin, ohne Bauteilwissen (ob am Ende
wirklich eine LED sitzt, prüft er noch nicht): höchstens zwei Zweipole weit nach Masse
oder Versorgung (Potential-Tabelle), an einen Stecker, einen Transistor (Halbleiter mit
mehr als zwei Pins) oder ein anderes IC.

  - Pin beschaltet, Beschaltung nicht erklärt                   -> WARNUNG
  - erklärt (nicht NONE), Pin offen                             -> WARNUNG
  - erklärt NONE, Pin beschaltet                                -> WARNUNG
  - Beschaltung weicht von der Erklärung ab                     -> WARNUNG
  - Netzname nennt eine andere LED dieses Bausteins             -> HINWEIS
  - LED braucht Firmware (ab Werk aus, andere Funktion,
    umgekehrte Polarität) bzw. Funktion nicht erklärt           -> HINWEIS
  - Beschaltung wie erklärt                                     -> OK
"""
import re

from checklib import (comp_pin_nets, is_gnd_net, is_rail_net, pins_named, plain_index,
                      series_ends)
from findings import OK, make_finding, sort_refs

CHECKER = "led_output_check"

# Erklärung -> Merkmal, das im Schaltplan zu finden sein muss
_EXPECT = {"TO_GND": "gnd", "TO_SUPPLY": "supply", "TRANSISTOR": "transistor",
           "TO_HOST": "host", "OFF_BOARD": "off_board"}
# Merkmal, das der Erklärung widerspricht (Pull in die Gegenrichtung)
_CONTRA = {"TO_GND": "supply", "TO_SUPPLY": "gnd"}
_TXT = {"gnd": "nach GND", "supply": "nach Versorgung", "transistor": "an einen Transistor",
        "host": "an ein IC", "off_board": "an einen Stecker"}
_TWO_POLE = {"R", "L", "SEMI", "NETTIE", "FUSE"}        # Zweipole im LED-Pfad (C nicht)


def _rail(net):
    if is_gnd_net(net):
        return "gnd"
    if is_rail_net(net):
        return "supply"
    return None


def wiring(idx, ic, net):
    """Was hängt am Netz eines LED-Pins? -> (Merkmale {gnd, supply, transistor, host,
    off_board}, beteiligte RefDes). Leere Menge: offen (kein anderes Bauteil)."""
    comp, net_of, _net_nodes = idx
    found, refs = set(), set()
    if net is None:
        return found, refs
    ends, rails, passed = series_ends(idx, net, lambda rd: rd == ic, _TWO_POLE)
    found |= {_rail(n) for n in rails}
    refs |= passed
    for rd, _pin in ends:
        kind = (comp.get(rd) or {}).get("kind")
        if kind == "CONN":
            found.add("off_board"); refs.add(rd)
        elif kind == "IC":
            found.add("host"); refs.add(rd)
        elif kind == "SEMI" and len(comp_pin_nets(rd, net_of)) > 2:
            found.add("transistor"); refs.add(rd)
    return found, refs


def _norm(s):
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


def check(fs, model, ic, declared_modes, ic_pins=None):
    """LED-Ausgänge einer Instanz. `model`: Netzmodell (oder Blatt) mit components/nets;
    `ic_pins`: Pin-Namen des Symbols (upper) — um einen fehlenden Pin von einem offenen
    zu unterscheiden; ohne Angabe gilt jeder Pin als vorhanden."""
    leds = fs.get("led_outputs") or []
    if not leds:
        return []
    idx = plain_index(model)
    modes = {k: str(v).upper() for k, v in (declared_modes or {}).items() if v is not None}
    out = []

    def emit(level, msg, refs=(ic,), net=None, pin=None, tag=None):
        out.append(make_finding(
            CHECKER, level, msg, confidence="hoch", main_ref=ic, main_net=net,
            main_pin={"refdes": ic, "pin": pin} if pin else None,
            refs=sort_refs(set(refs)), nets=[net] if net else [], tag=tag))

    ids = {_norm(e["id"]): e["id"] for e in leds}
    for e in leds:
        lid, wm = e["id"], e.get("wiring_mode")
        names = [str(p).upper() for p in e.get("pins") or [lid]]
        hits = pins_named(model, ic, names)
        net, pin = (hits[0] if hits else (None, None))
        present = bool(hits) or ic_pins is None or any(n in ic_pins for n in names)
        if net is not None and all(rd == ic for rd, _ in idx[2].get(net, [])):
            net = None                                  # Netz ohne anderes Bauteil = offen
        found, refs = wiring(idx, ic, net)
        what = " und ".join(_TXT[f] for f in sorted(found)) or "nichts"
        where = f"{ic}.{lid}" + (f" (Netz '{net}')" if net else "")
        want = modes.get(wm)

        if not present:
            if want and want != "NONE":
                emit("WARNUNG", f"{lid}: laut Design-Intent als {want} beschaltet, das Symbol "
                     f"von {ic} hat aber keinen Pin {'/'.join(names)}.", tag="LED_PIN_MISSING")
            continue
        if net is not None:                             # Netzname nennt eine andere LED?
            other = [v for k, v in ids.items() if k != _norm(lid) and k in _norm(net)]
            if other and _norm(lid) not in _norm(net):
                emit("HINWEIS", f"{where}: der Netzname nennt {', '.join(other)}, liegt aber "
                     f"an {lid} — Pin im Symbol vertauscht?", net=net, pin=pin,
                     tag="LED_NET_NAME")
        if want is None:
            if found:
                emit("WARNUNG", f"{where} ist beschaltet ({what}), die LED-Beschaltung "
                     f"(Modus {wm}) ist in project.cix nicht erklärt.", refs={ic, *refs},
                     net=net, pin=pin, tag="LED_UNDECLARED")
            continue
        if want == "NONE":
            if found:
                emit("WARNUNG", f"{where}: laut Design-Intent unbenutzt, ist aber beschaltet "
                     f"({what}).", refs={ic, *refs}, net=net, pin=pin, tag="LED_NOT_EXPECTED")
            else:
                emit(OK, f"{lid} unbenutzt und offen, wie erklärt.", pin=pin, tag="LED_MATCH")
            continue
        if not found:
            emit("WARNUNG", f"{where}: laut Design-Intent {want}, am Pin ist aber keine "
                 f"Beschaltung zu finden.", net=net, pin=pin, tag="LED_MISSING")
            continue
        need, contra = _EXPECT.get(want), _CONTRA.get(want)
        if need not in found or (contra and contra in found):
            emit("WARNUNG", f"{where}: laut Design-Intent {want}, beschaltet ist der Pin "
                 f"{what}.", refs={ic, *refs}, net=net, pin=pin, tag="LED_WIRING_MISMATCH")
            continue
        fixed = e.get("fixed_function")
        fn = modes.get(e.get("function_mode")) if e.get("function_mode") else None
        shown = fixed or fn or (f"ab Werk {e['default_function']}"
                                if e.get("default_function") else None)
        emit(OK, f"{lid} beschaltet {_TXT[need]}, wie erklärt ({want})"
             + (f"; Anzeige: {shown}." if shown else "."), refs={ic, *refs}, net=net,
             pin=pin, tag="LED_MATCH")

        fw = []                                         # was die Firmware tun muss
        if e.get("default_enabled") is False:
            fw.append(f"ab Werk aus: {e.get('enable_hint') or 'freischalten'}")
        if fn and e.get("default_function") and fn != str(e["default_function"]).upper():
            fw.append(f"Funktion {fn} statt {e['default_function']}: "
                      f"{e.get('function_register') or 'Register setzen'}")
        if want == "TO_SUPPLY" and e.get("polarity") == "active_high" or \
                want == "TO_GND" and e.get("polarity") == "active_low":
            fw.append(f"Beschaltung {want} ist umgekehrt zur Ausgangspolarität: "
                      f"{e.get('polarity_hint') or 'Polarität umstellen'}")
        if fw:
            emit("HINWEIS", f"{lid}: braucht Firmware-Konfiguration — {'; '.join(fw)}.",
                 pin=pin, tag="LED_FIRMWARE")
        if e.get("function_mode") and not fn:
            emit("HINWEIS", f"{lid}: gedachte Anzeige (Modus {e['function_mode']}) nicht "
                 f"erklärt" + (f"; ab Werk {e['default_function']}."
                               if e.get("default_function") else "."),
                 pin=pin, tag="LED_FUNCTION_UNDECLARED")
    return out
