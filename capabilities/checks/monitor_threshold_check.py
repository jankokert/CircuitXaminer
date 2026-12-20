"""
monitor_threshold_check.py - Passt die MON-Beschaltung eines Spannungswächters zu seiner
Werkseinstellung?

Rolle „Power/Analog": konfigurierbare Supervisor (TPS388C0x-Q1) laden ihre Schwellen,
die Kanalfreigabe und die Zuordnung der Fehler zu NIRQ/NRST aus dem OTP. Läuft die
Schaltung ohne I²C-Zugriff (Design-Intent `CONFIG_SOURCE = FACTORY_DEFAULT`), muss
jeder MON-Pin mit der anliegenden Spannung im Fenster der bestellten Variante liegen —
sonst meldet der Baustein dauerhaft Unter-/Überspannung, und ein auf NRST gemappter
Kanal hält den Controller im Reset. Geprüft wird nur, was das Datenblatt dokumentiert
(Factsheet `factory_configs:`, Satz je Bestellschlüssel-Option); ein kundenspezifischer
Code ist nicht prüfbar und wird als solcher gemeldet.

Datengetrieben aus `factory_configs:`:
  option / mode / when : Bestellschlüssel-Option, die den Satz wählt; Design-Intent-Modus
                         und der Wert, bei dem die Werkseinstellung gilt
  sets.<code>.monitors : Pin -> {uv, ov, outputs} (Fenster AM PIN, in V)
  sets.<code>.requires : weitere Bestellschlüssel-Optionen, für die der Satz gilt
  sets.<code>.watchdog : Fenster und Fehlerausgänge (nur als ERKANNT berichtet)

Die anliegende Spannung kommt wie im `pin_range_check` aus der Spannungsebene bzw. der
Teiler-Erkennung (`pin_range_check.voltage_at`); unbekannt -> HINWEIS, kein Rateschluss.
"""
from checklib import pins_named, is_gnd_net, is_rail_net, fmt_ohm
from eseries import nearest_e
from findings import make_finding, OK
from netname_volt import format_v
import pin_range_check

CHECKER = "monitor_threshold_check"

# Abstand der Pin-Spannung zur nächsten Schwelle, relativ zur Pin-Spannung, unter dem das
# Fenster als knapp gilt (HINWEIS). Deckt Schwellengenauigkeit (±0,5…0,6 % bzw. ±6 mV),
# 1-%-Teiler und die Toleranz der Schiene ab.
MIN_MARGIN = 0.03


def _ic_pins(l1, ic):
    for c in l1.get("components", []):
        if c.get("refdes") == ic:
            return {(p.get("pin_name") or "").upper() for p in c.get("pins", [])}
    return set()


def _is_open(net, model, ic):
    """Pin ohne Netz oder allein am IC (über alle Blätter) — der Eingang hängt frei."""
    if not net:
        return True
    for n in (model or {}).get("nets") or []:
        if n.get("name") == net:
            return not any(nd.get("refdes") and nd.get("refdes") != ic
                           for nd in n.get("nodes") or [])
    return False


def _divider(pin_net, detections, ic):
    for d in detections or ():
        if d.get("ic") == ic and d.get("mid") == pin_net and d.get("ratio"):
            return d
    return None


def _fits(win, v):
    """Liegt v mit Mindestabstand im Fenster?"""
    return win["uv"] <= v <= win["ov"] and min(v - win["uv"], win["ov"] - v) / v >= MIN_MARGIN


def _rails_for(win, levels):
    """Versorgungsschienen mit bekannter Spannung, die direkt ins Fenster passen."""
    out = []
    for net, a in sorted((levels or {}).items()):
        v = (a or {}).get("v_nom")
        if v is not None and is_rail_net(net) and _fits(win, float(v)):
            out.append(f"'{net}' ({format_v(float(v))})")
    return out[:4]


def _suggest(win, d, v_rail, rail, monitors, pin):
    """Abhilfe für eine Schiene außerhalb des Fensters: Teiler neu (Rbot bleibt, Rtop auf
    E96) bzw. direkt anschließen; dazu Kanäle, deren Fenster die Schiene direkt trifft."""
    uv, ov = win["uv"], win["ov"]
    out = []
    if v_rail is not None:
        if _fits(win, v_rail):
            out.append(f"'{rail}' ({format_v(v_rail)}) direkt an {pin} legen (ohne Teiler)")
        elif v_rail < uv:
            out.append(f"'{rail}' ({format_v(v_rail)}) liegt unter dem Fenster von {pin} — an "
                       f"diesem Kanal mit Werkseinstellung nicht überwachbar")
        elif d and d.get("rbot"):
            k = (uv + ov) / 2 / v_rail
            rtop = nearest_e(d["rbot"] * (1 / k - 1), "E96")
            kk = d["rbot"] / (rtop + d["rbot"])
            out.append(f"Teiler auf Rtop = {fmt_ohm(rtop)} bei Rbot = {fmt_ohm(d['rbot'])} "
                       f"(k = {kk:.3f}): Auslösung auf '{rail}' bei {format_v(uv / kk)} / "
                       f"{format_v(ov / kk)}")
        else:
            out.append(f"Teilerverhältnis k ≈ {(uv + ov) / 2 / v_rail:.3f} vorsehen")
        direct = [p for p, w in sorted(monitors.items()) if p != pin and _fits(w, v_rail)]
        if direct:
            out.append(f"direkt passend wären {', '.join(direct)}")
    return "; ".join(out)


def _outputs_txt(win):
    outs = win.get("outputs") or ["NIRQ"]
    return " und ".join(outs)


def check(fs, l1, ic, ordering, declared_modes, detections=None, levels=None, model=None):
    """MON-Beschaltung von `ic` gegen die Werkseinstellung prüfen.
    `ordering` = erkannte Bestellschlüssel-Optionen {name: Wert|None}."""
    fc = fs.get("factory_configs") or {}
    sets = fc.get("sets") or {}
    if not sets:
        return []
    out = []
    mode, when = fc.get("mode"), fc.get("when")
    decl = (declared_modes or {}).get(mode) if mode else when
    code = (ordering or {}).get(fc.get("option"))
    srcs = None

    def emit(level, msg, tag, refs=(ic,), nets=(), ball=None, sources=None):
        out.append(make_finding(CHECKER, level, msg, confidence="hoch", main_ref=ic,
                                main_pin=({"refdes": ic, "pin": ball} if ball else None),
                                main_net=(nets[0] if nets else None), refs=list(refs),
                                nets=list(nets), tag=tag, sources=sources or srcs,
                                justification=fc.get("justification")))

    if decl is not None and str(decl).upper() != str(when).upper():
        emit("INFO", f"{ic}: {mode} = {decl} — Schwellen, Kanalfreigabe und Fehler-Zuordnung "
                     f"schreibt die Firmware; aus dem Schaltplan nicht prüfbar.", tag=mode)
        return out
    if code is None:
        emit("WARNUNG", f"{ic}: Ordering-Code ('{fc.get('option')}') im Bestellschlüssel nicht "
                        f"erkannt — die Werkseinstellung ist unbekannt, die MON-Beschaltung "
                        f"nicht prüfbar.", tag="code")
        return out
    cfg = sets.get(str(code))
    if cfg is None:
        known = ", ".join(sorted(sets))
        emit("WARNUNG", f"{ic}: Ordering-Code {code} ist nicht dokumentiert (bekannt: {known}). "
                        f"{(fc.get('undocumented') or '').strip()} Für eine Schaltung ohne "
                        f"I²C eine dokumentierte Variante wählen oder die Werte des Codes im "
                        f"Factsheet nachtragen.", tag="code")
        return out
    srcs = cfg.get("sources")
    for opt, want in (cfg.get("requires") or {}).items():
        have = (ordering or {}).get(opt)
        if have is not None and str(have) != str(want):
            emit("WARNUNG", f"{ic}: Werkseinstellung {code} ist für {opt} = {want} "
                            f"dokumentiert, das Bauteil hat {opt} = {have}.", tag="code")
            return out

    monitors = {str(p).upper(): w for p, w in (cfg.get("monitors") or {}).items()}
    ic_pins = _ic_pins(l1, ic)
    issues = []                                      # (level, msg, tag, refs, nets, ball)
    for pin, win in sorted(monitors.items()):
        if ic_pins and pin not in ic_pins:
            continue
        hits = pins_named(l1, ic, [pin])
        net, ball = (hits[0] if hits else (None, None))
        uv, ov = win["uv"], win["ov"]
        span = f"UV {format_v(uv)} / OV {format_v(ov)}"
        nrst = "NRST" in (win.get("outputs") or [])
        if _is_open(net, model or l1, ic) or (net and is_gnd_net(net)):
            how = "liegt auf Masse" if net and is_gnd_net(net) else "ist offen"
            assumed = bool(cfg.get("channels_enabled_assumed"))
            may = " voraussichtlich" if assumed else ""
            conseq = (f"NRST ist auf diesen Kanal gemappt und bliebe nach dem Auto-Mask"
                      f"{may} dauerhaft aktiv — der Controller käme nicht aus dem Reset."
                      if nrst else f"NIRQ bliebe{may} dauerhaft gesetzt (gelatcht).")
            why = (" (Kanalfreigabe und UV-Interrupt kommen aus dem OTP und sind nicht "
                   "dokumentiert)" if assumed else "")
            regs = cfg.get("verify_registers") or []
            check_txt = (" Klärung am Muster per I²C (nur lesen): "
                         + ", ".join(f"{r['name']} ({r['addr']})" for r in regs) + "."
                         if assumed and regs else "")
            rails = _rails_for(win, levels)
            hint = (f" Direkt passend wären z.B. {', '.join(rails)}." if rails else "")
            issues.append(("FEHLER" if nrst else "HINWEIS",
                           f"{ic}.{pin} {how}: mit Werkseinstellung {code} ist der Kanal{may} "
                           f"aktiv{why} ({span}) und meldet{may} Unterspannung. {conseq} Eine "
                           f"überwachte Schiene im Fenster anschließen oder den Kanal per I²C "
                           f"abschalten (dann CONFIG_SOURCE = I2C).{hint}{check_txt}",
                           pin, [ic], [net] if net else [], ball))
            continue
        v, src = pin_range_check.voltage_at(net, detections, ic, levels)
        if v is None:
            issues.append(("HINWEIS", f"{ic}.{pin} an '{net}': Spannung unbekannt — gegen die "
                                      f"Werkseinstellung {code} ({span}) nicht prüfbar. "
                                      f"Spannungsebene der Schiene in project.cix angeben.",
                           pin, [ic], [net], ball))
            continue
        d = _divider(net, detections, ic)
        rail = d.get("top") if d else net
        k = float(d["ratio"]) if d else 1.0
        v_rail = v / k
        refs = [ic] + ([r for r in (d.get("refs") or []) if r != ic] if d else [])
        on_rail = (f"; auf '{rail}' bei {format_v(uv / k)} / {format_v(ov / k)}" if d else "")
        base = f"{ic}.{pin} an '{net}': {format_v(v)} ({src})"
        if v < uv or v > ov:
            where = "UNTER" if v < uv else "ÜBER"
            fix = _suggest(win, d, v_rail, rail, monitors, pin)
            issues.append(("FEHLER",
                           f"{base} liegt {where} dem Fenster der Werkseinstellung {code} "
                           f"({span}{on_rail}) — der Kanal meldet dauerhaft "
                           f"{'Unter' if v < uv else 'Über'}spannung an {_outputs_txt(win)}."
                           + (f" Abhilfe: {fix}." if fix else ""),
                           pin, refs, [net], ball))
            continue
        margin = min(v - uv, ov - v) / v
        if margin < MIN_MARGIN:
            issues.append(("HINWEIS", f"{base} liegt im Fenster der Werkseinstellung {code} "
                                      f"({span}{on_rail}), aber nur {margin:.1%} neben einer "
                                      f"Schwelle — Toleranzen von Schiene und Teiler prüfen.",
                           pin, refs, [net], ball))
        else:
            issues.append((OK, f"{base} im Fenster der Werkseinstellung {code} ({span}"
                               f"{on_rail}, Abstand ≥ {margin:.1%}); Fehler an "
                               f"{_outputs_txt(win)}.", pin, refs, [net], ball))

    if decl is None:                                 # kein Intent: nur zusammenfassen
        bad = [i for i in issues if i[0] in ("FEHLER", "WARNUNG")]
        emit("WARNUNG", f"{ic}: {mode} nicht in project.cix deklariert. Mit Werkseinstellung "
                        f"{code} (ohne I²C) passen "
                        + (f"{len(bad)} MON-Kanäle nicht ({', '.join(i[2] for i in bad)})"
                           if bad else "alle beschalteten MON-Kanäle")
                        + f". {mode} = {when} oder I2C bewusst festlegen.", tag=mode)
        return out
    for level, msg, tag, refs, nets, ball in issues:
        emit(level, msg, tag, refs=refs, nets=nets, ball=ball)

    wd = cfg.get("watchdog")
    wde = (declared_modes or {}).get("WATCHDOG_ENABLE")
    if wd and str(wde).upper() != "DISABLED":
        start = (wd.get("startup_multiplier", 0) + 1) * (wd["close_ms"] + wd["open_ms"])
        outs = wd.get("fault_outputs") or []
        emit("INFO", f"{ic}: Watchdog mit Werkseinstellung {code}: WDI-Puls (≥ "
                     f"{wd.get('wdi_min_pulse_us', '?')} µs) frühestens nach "
                     f"{wd['close_ms']} ms, spätestens nach {wd['close_ms'] + wd['open_ms']} ms; "
                     f"Startfenster nach WDE High {start} ms; Fehler nach "
                     f"{wd.get('max_violations', 1)} Verletzung(en) an {', '.join(outs)}"
                     + ("" if "NRST" in outs else " — nicht an NRST: ein Watchdog-Fehler "
                        "resettet den Controller nur über die Beschaltung von WDO/NIRQ")
                     + ".", tag="WATCHDOG")
    return out


# ------------------------------------------------------------------ CLI
