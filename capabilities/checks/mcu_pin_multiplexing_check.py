"""
mcu_pin_multiplexing_check.py - Pin-Belegung gegen die SILIZIUM-FÄHIGKEITEN des Datenblatts.

Rolle „Firmware/Hardware-Schnittstelle", aber OHNE Konfigurationswerkzeug: geprüft
wird nicht, ob der Schaltplan zu einer .ioc passt (das macht `mcu_pin_mapping_check`),
sondern ob er überhaupt MÖGLICH und PLAUSIBEL ist. Grundlage ist die Mux-Tabelle
des Datenblatts (`knowledge/pinmux/<familie>.json`, Modell in `pinmux/`):

  1. VARIANTE   Welche Familien-/Gehäusevariante ist verbaut? (Pin-Nummern-Abgleich)
  2. PINOUT     Symbol-Pin-Nummer != Datenblatt-Nummer  -> FEHLER (Bibliotheksfehler)
  3. TAKT       Oszillator-Bauteil an den FALSCHEN Pins, unvollständig oder nur am
                Eingang (externer Takt)? Die Bestätigung „sitzt richtig" bleibt still —
                die Oszillator-Pins sind fest, da gibt es nichts zu entscheiden.
  4. DEBUG      Debug-Pins (SWCLK/SWDIO) beschaltet?
  5. VERSORGUNG Speist eine vorhandene Schiene die Domäne der belegten Ports?
                (inkl. der Fußnoten der Tabelle — z.B. „VDDIO kommt aus VDDANA")
  6. ANALOG     Netz ist analog (Evidenz: Factsheet des GEGENSTÜCKS) -> der Pin muss
                eine Analogfunktion haben. Ohne Evidenz: KEINE Aussage (kein Raten).
  6b. BUS       Netz ist Leitung eines Busses (bus_interfaces.py, aus den Factsheets
                der Gegenstellen) -> der Port muss sie laut Mux-Tabelle führen können
                (`bus_signals` der Familie), alle Leitungen über EINE Peripherie.
                Ohne Zuordnung in der Familie: keine Aussage.
  7. RESSOURCEN Belegte Pins mit Referenz-Sonderfunktion (VREFA …) -> HINWEIS;
                unbeschaltete Pins mit Analogfunktion nur auf Wunsch (EMIT_FREE_ANALOG).

Kein implizites Wissen: Die Bedeutung einer Peripherie (analog? Takt?) steht als
`peripheral_kinds` IN DEN DATEN, die Bauteilart (OSC …) kommt aus der Kunden-
`conventions.json` über das L1-Feld `kind`. Fehlt Wissen -> Finding statt Rateschluss.
"""
import fnmatch
import os
import re

import bus_interfaces
import mcupins
from findings import make_finding, sort_refs, OK

try:                                       # als Paket ODER flach importierbar
    from . import pinmux
except ImportError:
    import pinmux

# Versorgungs-/Massenetz: dort hängen ALLE Bauteile — es sagt nichts über eine
# Signalverbindung aus und muss aus Nachbarschafts-Suchen heraus.
from checklib import is_rail_net as _is_supply      # Masse/Versorgung (Potential-Tabelle)


CHECKER = "mcu_pin_multiplexing_check"
CHECK_ANALOG_REF = True       # belegte Referenz-Sonderfunktion (VREFA/VREFB) melden
EMIT_UNKNOWN_CLASS = False    # INFO für Netze ohne Signalklasse (kein Factsheet am Gegenstück)
EMIT_FREE_ANALOG = False      # freie Pins mit Analogfunktion auflisten (Ressourcen-Übersicht)
MIN_VARIANT_SCORE = 0.60      # darunter gilt die Variante als unsicher (kein Pinout-FEHLER)
ANALOG_KINDS = ("analog_in", "analog_out", "analog", "analog_ref")

# Signalnamen der Datenblatt-Tabellen: Eingangsseite eines Oszillators (XIN, OSC_IN,
# XIN32, OSC32_IN). Nur der Eingang belegt = extern eingespeister Takt (Bypass).
_IN_SIGNAL = re.compile(r"IN\d*$")


# --------------------------------------------------------- Netz-Signalklassen
def signal_classes(sheets, instances, load_factsheet, factsheet_dir):
    """{Netzname -> (signal_class, Evidenz-Text)} aus den Factsheets der GEGENSTÜCKE.

    Ein Netz ist analog, weil sein anderes Ende es ist — nicht, weil es so heißt.
    Quelle ist der Factsheet-Abschnitt `signal_classes:` des jeweiligen Bauteils:

        signal_classes:
          - pins: ["REFIN1+", "AIN*"]      # Pin-NAMEN des Symbols (Glob erlaubt)
            signal_class: "analog_in"
            note: "Analogeingang"

    Ohne Factsheet bleibt das Netz unklassifiziert — der Checker sagt dann nichts
    (graceful degradation), statt aus dem Netznamen zu raten.
    """
    out = {}
    for ic, spec in (instances or {}).items():
        fs_name = (spec or {}).get("factsheet")
        if not fs_name:
            continue
        fs_path = os.path.join(factsheet_dir, fs_name)
        if not os.path.exists(fs_path):
            continue
        try:
            fs = load_factsheet(fs_path)
        except Exception:
            continue
        rules = fs.get("signal_classes") or []
        if not rules:
            continue
        for label, l1 in sheets.items():
            base = {c["refdes"]: c.get("refdes_base") or c["refdes"]
                    for c in l1.get("components", [])}    # Teil (IC9A) -> Bauteil (IC9)
            for net in l1.get("nets", []):
                for nd in net.get("nodes", []):
                    if base.get(nd.get("refdes"), nd.get("refdes")) != ic:
                        continue
                    pin_name = (nd.get("pin_name") or "").upper()
                    for rule in rules:
                        pats = rule.get("pins") or []
                        if not any(fnmatch.fnmatch(pin_name, p.upper()) for p in pats):
                            continue
                        cls = rule.get("signal_class") or ""
                        why = (f"{ic}.{nd.get('pin_name')} = {cls}"
                               f"{' (' + rule['note'] + ')' if rule.get('note') else ''} "
                               f"laut Factsheet {fs_name}")
                        out.setdefault(net["name"], (cls, why))
    return out


# --------------------------------------------------------------- Hilfsmittel
def _fmt(fns, limit=4):
    labels = [f.label for f in fns]
    return ", ".join(labels[:limit]) + (" …" if len(labels) > limit else "")


def _port_label(port, nr):
    return f"{port} (Pin {nr})" if nr else port


# ------------------------------------------------------------------ Prüfung
def check(fam, l1, ic, net_class=None, sheet=None, bus_lines=None, where=None):
    """Alle Prüfungen für EINE MCU-Instanz gegen EINE Mux-Familie. `bus_lines`:
    {Netz: (Bus, Leitung)} aus bus_interfaces.line_nets. `where` (mcupins.unit_view):
    Pin-Nummer -> (Teil-RefDes, Blatt) eines mehrteiligen Bauteils."""
    out = []
    where = where or {}
    home = next(iter(where.values()), (ic, sheet))
    net_class = net_class or {}
    sym = mcupins.symbol_ports(l1, ic)                 # Port -> Pin-Nr (auch unbeschaltet)
    port_nets, _ball = mcupins.port_index(l1, ic)      # Port -> Netze (nur beschaltet)
    fnets = mcupins.func_nets(l1, ic)                  # Pin-Name -> Netze (Versorgungspins)
    part = (mcupins.component(l1, ic) or {}).get("part", "")

    def F(level, tag, msg, port=None, nets=(), conf="hoch", sources=None, copyables=None,
          refs=()):
        nr = sym.get(port)
        ref, sh = where.get(nr, home)
        out.append(make_finding(CHECKER, level, msg, confidence=conf, main_ref=ref,
                                main_pin={"refdes": ref, "pin": nr} if nr else None,
                                refs=[ref if r == ic else r for r in refs] or [ref],
                                nets=list(nets), tag=tag, sheet=sh,
                                sources=sources, copyables=copyables, instance=ic))

    # --- 1. Variante/Gehäuse bestimmen --------------------------------------
    variant, score, ev = fam.detect_variant(mcupins.symbol_pins(l1, ic))
    src = fam.source or {}
    quelle = f"{src.get('datasheet', '?')}, Tab. {src.get('table', '?')}"
    if not variant:
        F("WARNUNG", "VARIANTE",
          f"{ic} ({part}): Familie {fam.family} erkannt, aber keine Variante — die "
          f"Symbol-Pins passen zu keiner Spalte der Mux-Tabelle ({quelle}).", conf="niedrig")
        return out
    conf = "hoch" if score >= 0.9 else ("mittel" if score >= MIN_VARIANT_SCORE else "niedrig")
    # Sichere Zuordnung = reine Auskunft (INFO); nur eine unsichere verlangt einen Blick.
    F("INFO" if conf == "hoch" else "HINWEIS", "VARIANTE",
      f"{ic} ({part}) der Pinmux-Familie {fam.family}, Variante {variant} zugeordnet — "
      f"Konfidenz {conf}: {ev['matched']}/{ev['sym_ports']} Pin-Nummern stimmen. Quelle: {quelle}.",
      conf=conf, sources=[{"cite": src.get("datasheet", ""), "at": {"table": src.get("table", "")}}])
    vpins = {p.upper(): str(n) for p, n in (fam.variants.get(variant, {}).get("pins") or {}).items()}

    # --- 2. Pinout: Symbol-Pin-Nummer gegen das Datenblatt -------------------
    # Nur bei belastbarer Variante — sonst wären es Folgefehler der Zuordnung.
    if score >= MIN_VARIANT_SCORE:
        # Pins ohne echte Nummer: manche CAD-Exporte setzen bei Sonderzeichen im
        # Pin-Namen den NAMEN als Nummer ein (PA13_40_JTMS_47_SWDIO_41_). Für die
        # sind Pin-Nummern nicht prüfbar -> einmal sammeln, nicht je Pin melden.
        ohne_nr = sorted(p for p, nr in sym.items() if mcupins.is_port(str(nr)))
        if ohne_nr:
            F("HINWEIS", "PINOUT",
              f"{ic}: {len(ohne_nr)} Symbol-Pins tragen keine Pin-Nummer, sondern noch den "
              f"Pin-Namen ({', '.join(ohne_nr[:6])}{' …' if len(ohne_nr) > 6 else ''}) — "
              f"für diese ist das Pinout nicht prüfbar (CAD-Export).", conf="hoch")
        for port, nr in sorted(sym.items()):
            d = fam.pin(port)
            if d is None:
                F("WARNUNG", port,
                  f"{ic}: Pin {nr} heißt '{port}', diesen Port kennt die Familie "
                  f"{fam.family} nicht — Symbol/Bauteil prüfen.", port=port, conf="mittel")
                continue
            soll = vpins.get(d.port.upper())
            if soll and not mcupins.is_port(str(nr)) and str(nr) != soll:
                F("FEHLER", port,
                  f"{ic}: {port} liegt im Symbol auf Pin {nr}, laut Datenblatt "
                  f"({variant}) auf Pin {soll} — Symbol oder Gehäusevariante ist falsch.",
                  port=port, copyables=[["Pin laut Datenblatt", soll]])

    # --- 3. Takt: Oszillator-Pins -------------------------------------------
    osc_ports = {}                                     # Gruppe -> [(port, eintrag)]
    for key, f in fam.fixed_ports("clock").items():
        port = f"{key[0]}{key[1]:02d}"
        port = next((p for p in sym if pinmux.canon_port(p) == key), port)
        osc_ports.setdefault(f.get("group", "OSC"), []).append((port, f))
    for group, entries in sorted(osc_ports.items()):
        used = [(p, f) for p, f in entries if port_nets.get(p)]
        if not used:
            F(OK, "TAKT", f"{ic}: {group} nicht benutzt ({', '.join(p for p, _ in entries)} "
                          f"unbeschaltet).", conf="hoch")
            continue
        if len(used) < len(entries):
            frei = [(p, f) for p, f in entries if not port_nets.get(p)]
            # Nur der Eingang belegt = externe Taktquelle (Bypass), ein normaler Entwurf;
            # alles andere ist ein unvollständiger Quarz-Anschluss.
            if all(_IN_SIGNAL.search(f["signal"]) for _p, f in used) and                not any(_IN_SIGNAL.search(f["signal"]) for _p, f in frei):
                F("HINWEIS", "TAKT",
                  f"{ic}: von {group} ist nur der Eingang belegt "
                  f"({', '.join(f['signal'] + '=' + p for p, f in used)}; "
                  f"{', '.join(p for p, _ in frei)} offen) — externe Taktquelle (Bypass). "
                  f"Die Firmware muss die Quelle entsprechend konfigurieren.",
                  port=used[0][0], nets=sorted(port_nets.get(used[0][0], [])), conf="hoch")
            else:
                F("WARNUNG", "TAKT",
                  f"{ic}: {group} nur teilweise beschaltet — {', '.join(p for p, _ in frei)} offen. "
                  f"Ein Quarz/Resonator braucht beide Pins "
                  f"({', '.join(f['signal'] for _p, f in entries)}).",
                  port=used[0][0], nets=sorted(port_nets.get(used[0][0], [])))
            continue
        partners = None
        for p, _f in used:                             # gemeinsames Bauteil an allen Pins?
            here = set()
            for n in port_nets.get(p, []):
                if _is_supply(n):
                    continue
                here |= set(mcupins.net_partners(l1, ic, n))
            partners = here if partners is None else (partners & here)
        kinds = {c["refdes"]: c.get("kind") for c in l1.get("components", [])}
        osc = sort_refs(r for r in (partners or set()) if kinds.get(r) == "OSC")
        pins_txt = ", ".join(f"{f['signal']}={p}" for p, f in used)
        if osc:
            # Bestätigung: die Oszillator-Pins sind fest, es gibt keine Alternative.
            val = (mcupins.component(l1, osc[0]) or {}).get("value_display", "")
            F(OK, "TAKT",
              f"{ic}: {osc[0]} ({val}) liegt an {pins_txt} — das sind laut Datenblatt die "
              f"{group}-Pins. Takterzeugung plausibel.", port=used[0][0],
              nets=sorted({n for p, _ in used for n in port_nets.get(p, [])}), refs=osc)
        elif partners:
            F("HINWEIS", "TAKT",
              f"{ic}: {group}-Pins ({pins_txt}) sind beschaltet; gemeinsames Bauteil "
              f"{', '.join(sort_refs(partners))} ist kein Oszillator (kind OSC) — prüfen.",
              port=used[0][0], conf="mittel")
        else:
            F("WARNUNG", "TAKT",
              f"{ic}: {group}-Pins ({pins_txt}) sind beschaltet, aber kein gemeinsames "
              f"Bauteil an beiden Pins — Takterzeugung prüfen.", port=used[0][0], conf="mittel")

    # Taktbauteile an Nicht-Oszillator-Pins (externer Takt ist erlaubt, wenn der Pin
    # eine Takt-Funktion anbietet — sonst ist es ein Fehlanschluss).
    osc_keys = set(fam.fixed_ports("clock"))
    kinds = {c["refdes"]: c.get("kind") for c in l1.get("components", [])}
    for port, nets in sorted(port_nets.items()):
        if pinmux.canon_port(port) in osc_keys:
            continue
        for n in sorted(nets):
            if _is_supply(n):                          # GND/VDD verbindet alles
                continue
            for r in mcupins.net_partners(l1, ic, n, kind="OSC"):
                clock_fn = fam.functions_of_kind(port, ("clock",))
                if clock_fn:
                    F("HINWEIS", "TAKT",
                      f"{ic}: Taktbauteil {r} an {port} (kein Oszillator-Pin) — als externer "
                      f"Takt über {_fmt(clock_fn)} möglich; Firmware muss die Quelle so wählen.",
                      port=port, nets=[n], conf="mittel")
                else:
                    F("WARNUNG", "TAKT",
                      f"{ic}: Taktbauteil {r} liegt an {port}. Dieser Pin bietet laut "
                      f"Datenblatt weder Oszillator- noch Takt-Funktion.", port=port, nets=[n])

    # --- 4. Debug-Pins ------------------------------------------------------
    dbg = fam.fixed_ports("debug")
    if dbg:
        names = {}
        for key, f in dbg.items():
            port = next((p for p in sym if pinmux.canon_port(p) == key), f["port"])
            names[port] = f["signal"]
        offen = [p for p in names if not port_nets.get(p)]
        if len(offen) == len(names):
            F("HINWEIS", "DEBUG",
              f"{ic}: kein Debug-Zugang — {', '.join(f'{names[p]}={p}' for p in sorted(names))} "
              f"unbeschaltet. Programmier-/Debug-Schnittstelle bewusst weggelassen?",
              port=sorted(names)[0], conf="mittel")
        elif offen:
            F("WARNUNG", "DEBUG",
              f"{ic}: Debug-Schnittstelle unvollständig — {', '.join(f'{names[p]}={p}' for p in sorted(offen))} "
              f"unbeschaltet.", port=offen[0])

    # --- 5. Versorgungsdomänen der belegten Ports ---------------------------
    by_supply = {}
    for port in sorted(port_nets):
        d = fam.pin(port)
        if d and d.supply:
            by_supply.setdefault(d.supply.upper(), []).append(port)
    for supply, ports in sorted(by_supply.items()):
        nets_here = fnets.get(supply) or set()
        if nets_here:
            F(OK, "VERSORGUNG",
              f"{ic}: Ports {', '.join(ports[:6])} werden aus {supply} gespeist "
              f"({', '.join(sorted(nets_here))}).", port=ports[0], nets=sorted(nets_here))
            continue
        note_ids = sorted({n for p in ports for n in (fam.pin(p).supply_notes or [])})
        notes = [fam.notes[n] for n in note_ids if n in fam.notes]
        if notes:
            F("HINWEIS", "VERSORGUNG",
              f"{ic}: {len(ports)} belegte Ports ({', '.join(ports[:6])}"
              f"{' …' if len(ports) > 6 else ''}) gehören laut Datenblatt zur Domäne {supply}, "
              f"das Bauteil hat aber keinen {supply}-Pin. Fußnote: „{notes[0]}“",
              port=ports[0], conf="hoch",
              sources=[{"cite": src.get("datasheet", ""), "at": {"table": src.get("table", ""),
                                                                "note": ", ".join(note_ids)}}])
        else:
            F("WARNUNG", "VERSORGUNG",
              f"{ic}: {len(ports)} belegte Ports ({', '.join(ports[:6])}) gehören zur "
              f"Versorgungsdomäne {supply}, für die das Symbol keinen angeschlossenen Pin "
              f"hat — Versorgung dieser I/Os prüfen.", port=ports[0], conf="mittel")

    # --- 6. Analoge Erreichbarkeit (nur mit Evidenz vom Gegenstück) ---------
    for port, nets in sorted(port_nets.items()):
        for n in sorted(nets):
            cls, why = net_class.get(n, (None, None))
            if not cls:
                if EMIT_UNKNOWN_CLASS:
                    F("INFO", port, f"{ic}: {port} liegt auf '{n}' — Signalklasse unbekannt "
                                    f"(kein Factsheet am Gegenstück).", port=port, nets=[n], conf="niedrig")
                continue
            if not cls.startswith("analog"):
                continue
            afns = fam.functions_of_kind(port, ANALOG_KINDS)
            if afns:
                F(OK, port,
                  f"{ic}: {port} führt das analoge Netz '{n}' und bietet {_fmt(afns)} — passt. "
                  f"({why})", port=port, nets=[n])
            else:
                F("FEHLER", port,
                  f"{ic}: {port} führt das ANALOGE Netz '{n}', bietet laut Datenblatt aber keine "
                  f"Analogfunktion (nur {_fmt(fam.pin(port).functions)}). Evidenz: {why}.",
                  port=port, nets=[n])

    # --- 6b. Busleitungen (Bus erkannt aus den Factsheets der Gegenstellen) --
    # Nur die Gegenprobe: führt der Port die Leitung, die der Bus an ihm verlangt? Ein
    # Urteil nur, wenn die Familie das Protokoll zuordnet (`bus_signals`) und der Port
    # bekannt ist — FEHLER nur, wenn es laut Datenblatt sicher nicht geht.
    per_bus = {}
    for port, nets in sorted(port_nets.items()):
        for n in sorted(nets):
            hit = (bus_lines or {}).get(n)
            if hit and fam.pin(port):
                per_bus.setdefault(hit[0]["id"], (hit[0], []))[1].append((port, hit[1], n))
    for _bid, (bus, ports) in sorted(per_bus.items()):
        if bus["protocol"] not in fam.bus_signals:
            continue                                   # Familie ohne Zuordnung: keine Aussage
        res = [(port, ln, n, fam.bus_functions(port, bus["protocol"], ln))
               for port, ln, n in ports]
        res = [r for r in res if r[3] is not None]     # Leitung ohne Zuordnung (CS = GPIO)
        order = list(bus_interfaces.PROTOCOLS[bus["protocol"]]["lines"])
        res.sort(key=lambda r: order.index(r[1]) if r[1] in order else len(order))
        if not res:
            continue
        partner = ", ".join(m["refdes"] for m in bus["members"])
        bad = [r for r in res if not r[3]]
        for port, ln, n, _fns in bad:
            F("FEHLER", port,
              f"{ic}: {port} führt {bus['label']}-{ln} ({n}, Bus mit {partner}), bietet laut "
              f"Datenblatt aber keine {ln}-Funktion (nur {_fmt(fam.pin(port).functions)}).",
              port=port, nets=[n])
        if bad:
            continue
        txt = ", ".join(f"{ln}={port}" for port, ln, _n, _f in res)
        common = set.intersection(*({f.peripheral for f in fns} for *_x, fns in res))
        combos = fam.bus_pinouts.get(bus["protocol"])
        if common and combos:
            # Innerhalb einer Peripherie: zulässige Kombination der Signale (z.B. DOPO)
            def fits(per):
                sig = {ln: next(f.signal.upper() for f in fns if f.peripheral == per)
                       for _p, ln, _n, fns in res}
                return any(all(sig[ln] in c[ln] for ln in sig if ln in c) for c in combos)
            ok = {p for p in common if fits(p)}
            if not ok:
                F("FEHLER", "BUS",
                  f"{ic}: {bus['label']}-Leitungen "
                  + ", ".join(f"{ln}={port}" for port, ln, _n, _f in res)
                  + f" (Bus mit {', '.join(m['refdes'] for m in bus['members'])}) liegen auf "
                  f"{', '.join(sorted(common))}, aber in keiner zulässigen Pad-Kombination "
                  f"des Datenblatts.", port=res[0][0], nets=[r[2] for r in res])
                continue
            common = ok
        if common:
            F(OK, "BUS",
              f"{ic}: {bus['label']}-Bus mit {partner} ({txt}) liegt auf Pins von "
              f"{', '.join(sorted(common))} — passt zum Datenblatt.",
              port=res[0][0], nets=[r[2] for r in res])
        else:
            F("FEHLER", "BUS",
              f"{ic}: {bus['label']}-Leitungen {txt} (Bus mit {partner}) gehören zu "
              f"verschiedenen Peripherien ("
              + "; ".join(f"{ln}: {_fmt(fns)}" for _p, ln, _n, fns in res)
              + ") — eine Peripherie muss alle Leitungen führen.",
              port=res[0][0], nets=[r[2] for r in res])

    # --- 7. Ressourcen: freie Analogpins / belegte Referenz-Pins ------------
    frei = [] if EMIT_FREE_ANALOG else None
    for port, nr in (sorted(sym.items()) if EMIT_FREE_ANALOG else ()):
        if port_nets.get(port) or not fam.pin(port):
            continue
        afns = fam.functions_of_kind(port, ("analog_in", "analog_out"))
        if afns:
            frei.append(f"{_port_label(port, nr)}: {_fmt(afns, 3)}")
    if frei:
        F("INFO", "FREI",
          f"{ic}: {len(frei)} unbeschaltete Pins mit Analogfunktion — "
          + "; ".join(frei) + ".", conf="hoch")

    if CHECK_ANALOG_REF:
        for port, nets in sorted(port_nets.items()):
            refs = fam.functions_of_kind(port, ("analog_ref",))
            if not refs:
                continue
            F("HINWEIS", port,
              f"{ic}: {port} ist mit '{', '.join(sorted(nets))}' belegt und trägt zugleich die "
              f"Referenz-Sonderfunktion {_fmt(refs)} — diese externe Referenz steht damit nicht "
              f"mehr zur Verfügung.", port=port, nets=sorted(nets), conf="mittel")
    return out


# ------------------------------------------------------------------ Treiber
def analyze(sheets, instances=None, net_class=None, families=None, bus_lines=None):
    """Alle ICs aller Blätter, für die eine Mux-Familie bekannt ist. Liefert Findings.

    Die MCU wird über `match.part_patterns` der Familien-Datei erkannt — es braucht
    KEINE Deklaration im project.cix. Override je Instanz: instances[ic].pinmux =
    "<datei>.json" (bindet die Familie fest)."""
    fams = families if families is not None else pinmux.load_all()
    if not fams:
        return []
    out = []
    # Je IC-EINHEIT (refdes_base): ein auf mehrere Teile verteiltes MCU mit allen Pins
    for ic, parts in mcupins.ic_units(sheets).items():
        fam = pinmux.for_instance(parts[0][1].get("part", ""),
                                  ((instances or {}).get(ic) or {}).get("pinmux"), fams)
        if not fam:
            continue
        l1, label, where = mcupins.unit_view(sheets, ic, parts)
        out += check(fam, l1, ic, net_class=net_class, sheet=label, bus_lines=bus_lines,
                     where=where)
    return out


# ---------------------------------------------------------------------- CLI
