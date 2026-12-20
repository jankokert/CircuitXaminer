"""
mcu_pin_mapping_check.py - Pinning-Abgleich MCU-Konfig (z.B. CubeMX) <-> Schaltplan.

Vendor-AGNOSTISCHER Kern: arbeitet auf dem normalisierten `McuPinConfig`
(capabilities/checks/pinmap/) und dem L1-Schaltplan. Der Format-Adapter
(CubeMX `.ioc`, später andere) liegt in `pinmap` — hier steckt nur die Prüf-
Logik, damit weitere Hersteller nur einen neuen Adapter brauchen.

Geprüft wird (Kern):
  1. Netzname am Pin == erwarteter Name (= user label, sonst Standard-/Signalname).
     Abweichung -> FEHLER.  Unbenanntes Netz (N#####) -> WARNUNG.
     Debug-/Oszillator-Pins tragen ihren Kern-Namen (SWDIO, OSC32_IN …) meist ohne
     user label — passt der Kern-Name, ist das kein Befund (Bestätigung, level OK).
  2. Im Schaltplan angeschlossen, aber in der MCU-Konfig NICHT konfiguriert
     (Nicht-Power) -> WARNUNG. Rein kapazitiv beschaltete Pins zählen NICHT als
     angeschlossen: Betriebsmodi/Straps werden über Widerstände realisiert, ein
     Kondensator ist Entkopplung/Reset-Cap bzw. stufenlose Zeitkonstante (kein Modus)
     -> z.B. NJTRST mit nur einem Reset-Cap löst kein WARNUNG mehr aus.
  3. In der MCU-Konfig konfiguriert, aber im Schaltplan nicht angeschlossen -> WARNUNG.
  4. Doppelt vergebenes user label über verschiedene Signale -> WARNUNG.
  5. Device-/Package-Abgleich Konfig<->Schaltplan (Package hart, Variante weich).

MCU-Erkennung: automatisch über Portnamen-Überlappung + Familie/Package/Name,
mit Confidence-HINWEIS. Override (fester RefDes) für Sonderfälle (z.B. laufender
Device-Wechsel STM32H573->H563) möglich.

Power-/Config-Pins (VDD/VSS/VREF/NRST/BOOT0 …) sind KEINE Portpins (P<x><n>) und
fallen damit automatisch heraus — sie gehören in den Factsheet-/pin_circuit_check-Pfad.
"""
import os
import re
from collections import defaultdict

from findings import make_finding, OK

import mcupins                           # geteilte Port-/Netz-Primitiven (mit mcu_pin_multiplexing_check)
from checklib import is_gnd_net as _is_gnd

CHECKER = "mcu_pin_mapping_check"  # Endung "_check" -> FindingsDock zeigt "mcu_pin_mapping"

# Compile-Schalter: Pin im Schaltplan angeschlossen, in der MCU-Konfiguration aber nicht
# konfiguriert -> WARNUNG je Pin. STANDARD AUS: Ein Modul, das jeden Port auf einen
# Stecker führt (Board C: Netz = Portname, PE9 an PE9), konfiguriert die freien
# Pins bewusst nicht — die Meldung wäre dort je Pin Rauschen. Geprüft bleibt alles, was
# konfiguriert ist (Netzname, unbeschaltet, Package).
REPORT_UNCONFIGURED_CONNECTED = False

# Kern-Namen (Define-Liste) für Pins, die in CubeMX üblicherweise KEIN user label
# bekommen (Debug/SWD/JTAG, Oszillator). Trägt das Schaltplan-Netz einen dieser Kerne,
# gilt die Zuordnung als plausibel (HINWEIS statt FEHLER). Fehlt jede Ähnlichkeit ->
# FEHLER (evtl. Leitung vertauscht). Spezifische Namen vor allgemeinen listen.
CORE_NAMES = ["SWDIO", "SWCLK", "SWO", "JTMS", "JTCK", "JTDI", "JTDO", "JTRST",
              "OSC32_IN", "OSC32_OUT", "OSC_IN", "OSC_OUT"]

# Port-/Netz-Primitiven sind mit `mcu_pin_multiplexing_check` geteilt (mcupins.py):
# base_port/is_port/port_index/ic_ports/cap_only_nets. Masse: checklib (Potential-Tabelle).
_UNNAMED = mcupins.UNNAMED                        # CAD-Auto-Netzname (N02368 …)
base_port = mcupins.base_port
is_port = mcupins.is_port
_port_index = mcupins.port_index


_cap_only_nets = mcupins.cap_only_nets
_ic_ports = mcupins.ic_ports


# --------------------------------------------------------------- Erkennung
def detect_mcu(sheets, cfg, override_ic=None):
    """MCU-Instanz zur Konfig finden. Rückgabe: (ic, sheet_label, confidence, evidence).

    Ohne Override: bestes IC nach Portnamen-Überlappung mit der Konfig, plus
    Familie/Package/Name als Zusatzindizien. Mit Override: dieser RefDes wird
    genutzt (Überlappung dennoch berechnet, für den Confidence-Hinweis)."""
    cfg_ports = set(cfg.configured_ports)
    fam = (cfg.device.get("family") or "").upper()
    pkg = (cfg.device.get("package") or "").upper()
    cpn = (cfg.device.get("cpn") or "").upper()

    def evidence(l1, ic):
        ic_ports = _ic_ports(l1, ic)
        inter = cfg_ports & ic_ports
        overlap = len(inter) / max(1, len(cfg_ports))
        part = (next((c for c in l1["components"] if c["refdes"] == ic), {}) or {}).get("part", "") or ""
        pu = part.upper()
        # Familie großzügig: Kern wie 'STM32H5' im Part suchen
        fam_core = fam[:7] if fam.startswith("STM32") else fam
        fam_ok = bool(fam_core) and fam_core in pu
        pkg_ok = bool(pkg) and pkg in pu
        name_ok = bool(cpn) and cpn.split("_")[0] in pu
        return {"matched": len(inter), "cfg_ports": len(cfg_ports), "overlap": overlap,
                "family_ok": fam_ok, "package_ok": pkg_ok, "name_ok": name_ok,
                "part": part, "missing": sorted(cfg_ports - ic_ports)}

    candidates = []                                   # (score, ic, label, ev)
    # Je IC-EINHEIT (refdes_base): ein auf mehrere Teile verteiltes MCU zählt mit allen Ports
    for base, parts in mcupins.ic_units(sheets).items():
        l1, label, _where = mcupins.unit_view(sheets, base, parts)
        ev = evidence(l1, base)
        if ev["matched"] == 0 and base != override_ic:
            continue
        score = ev["overlap"] + 0.1 * ev["family_ok"] + 0.1 * ev["package_ok"] + 0.1 * ev["name_ok"]
        candidates.append((score, base, label, ev))
    candidates.sort(key=lambda x: -x[0])

    if override_ic:
        for _s, ic, label, ev in candidates:
            if ic == override_ic:
                return ic, label, _conf(ev), ev
        return override_ic, None, "niedrig", {"matched": 0, "cfg_ports": len(cfg_ports),
                                              "overlap": 0.0, "family_ok": False,
                                              "package_ok": False, "name_ok": False,
                                              "part": "", "missing": sorted(cfg_ports)}
    if not candidates:
        return None, None, "niedrig", None
    _s, ic, label, ev = candidates[0]
    return ic, label, _conf(ev), ev


def _conf(ev):
    if ev["overlap"] >= 0.8 and (ev["family_ok"] or ev["package_ok"]):
        return "hoch"
    if ev["overlap"] >= 0.8 or (ev["overlap"] >= 0.5 and ev["family_ok"]):
        return "mittel"
    if ev["overlap"] >= 0.5:
        return "mittel"
    return "niedrig"


# ------------------------------------------------------------------ Prüfung
def check(cfg, l1, ic, where=None):
    """Per-Pin-Abgleich für eine bereits aufgelöste IC-Instanz. Kanonische Findings.
    `where` (mcupins.unit_view): Pin-Nummer -> (Teil-RefDes, Blatt) eines mehrteiligen
    Bauteils; der Befund zeigt dann auf das Teil, an dem der Pin sitzt."""
    out = []
    where = where or {}
    port_nets, port_ball = _port_index(l1, ic)
    cap_only = _cap_only_nets(l1, ic)

    def F(level, tag, msg, port=None, nets=(), conf="hoch", copyables=None):
        ball = port_ball.get(port) if port else None
        ref, sheet = where.get(ball, (ic, None))
        main_pin = {"refdes": ref, "pin": ball} if ball else None
        out.append(make_finding(CHECKER, level, msg, confidence=conf, main_ref=ref,
                                main_pin=main_pin, refs=[ref], nets=list(nets), tag=tag,
                                copyables=copyables, sheet=sheet))

    # --- 1./3. Vorwärts: jede Konfig-Zeile gegen den Schaltplan ---------------
    for p in cfg.pins:
        nets = sorted(port_nets.get(p.port, set()))
        exp = p.expected_net
        if not nets:                                  # (3) konfiguriert, aber nicht angeschlossen
            F("WARNUNG", p.port,
              f"{p.port} ist in der MCU-Konfig als {p.signal} konfiguriert, aber an {ic} "
              f"im Schaltplan nicht angeschlossen.", port=p.port,
              copyables=[["Netname (Vorschlag)", p.signal]])   # Netz existiert nicht -> Vorschlag
            continue
        if any(n.upper() == exp.upper() for n in nets):
            F(OK, p.port, f"{p.port}: Netz '{nets[0]}' == {exp}.", port=p.port, nets=nets)
            continue
        unnamed = [n for n in nets if _UNNAMED.match(n)]
        if unnamed and len(nets) == 1:                # (1b) unbenanntes CAD-Netz
            F("WARNUNG", p.port,
              f"{p.port} ({p.signal}) liegt auf unbenanntem Netz '{nets[0]}'. Erwartet wäre "
              f"'{exp}' — sprechenden Netznamen vergeben bzw. user label in der MCU-Konfig setzen.",
              port=p.port, nets=nets, copyables=[["Netname (Vorschlag)", exp]])
            continue
        # (1c) Debug-/Oszillator-Pins (Kern-Name im Signal): hier wird i.d.R. kein user
        # label vergeben. Netz trägt den Kern-Namen -> plausibel (HINWEIS); keinerlei
        # Ähnlichkeit -> FEHLER (evtl. Leitung vertauscht).
        cores = [c for c in CORE_NAMES if c in p.signal.upper()] if not p.label else []
        if cores:
            matched = [c for c in cores if c in nets[0].upper()]
            if matched:
                F(OK, p.port,
                  f"{p.port} ({p.signal}): Netz '{nets[0]}' trägt den Kern-Namen "
                  f"'{matched[0]}' — Zuordnung plausibel. Für Debug-/Oszillator-Pins ist kein "
                  f"user label nötig; optional in der MCU-Konfig setzen für exakte Namensgleichheit.",
                  port=p.port, nets=nets)
            else:
                F("FEHLER", p.port,
                  f"{p.port} ({p.signal}): Netz '{nets[0]}' enthält den erwarteten Kern-Namen "
                  f"'{cores[0]}' nicht — evtl. Leitung vertauscht oder falsches Netz.",
                  port=p.port, nets=nets)
            continue
        # (1a) echter Namens-Mismatch, mit konkretem Handlungshinweis. WARNUNG, kein
        # FEHLER: der Pin ist konfiguriert und angeschlossen, nur die Namen (user label
        # bzw. Standardname vs. Netz) weichen ab — eine Benennungsfrage.
        sev = "WARNUNG"
        if p.label:
            hint = (f"user label '{p.label}' passt nicht zum Netz — label korrigieren "
                    f"oder Netz auf '{p.label}' umbenennen")
            copy = [["Netname (Vorschlag)", exp]]
        else:
            hint = (f"kein user label gesetzt; Standardname '{p.signal}' ≠ Netz — user label "
                    f"'{nets[0]}' in der MCU-Konfig setzen oder Netz auf '{p.signal}' umbenennen")
            # Ohne user label ist der erwartete Name die Pin-Funktion (TIM5_CH4), kein
            # Netzname-Vorschlag; den Netznamen selbst kopiert man über das Netz.
            copy = [["MCU-Funktion", p.signal]]
        F(sev, p.port,
          f"{p.port} ({p.signal}): Schaltplan-Netz '{nets[0]}' ≠ erwartet '{exp}'. {hint}.",
          port=p.port, nets=nets, copyables=copy)

    # --- 2. Rückwärts: im Schaltplan angeschlossen, aber nicht konfiguriert ----
    # GND-Netze und rein kapazitiv beschaltete Pins (nur Entkopplungs-/Reset-Cap, kein
    # Funktions-/Konfig-Signal) zählen NICHT als "angeschlossen" -> kein WARNUNG.
    # Nur mit Schalter REPORT_UNCONFIGURED_CONNECTED (Standard aus).
    if REPORT_UNCONFIGURED_CONNECTED:
        for port, nets in sorted(port_nets.items()):
            if port in cfg.configured_ports:
                continue
            real = [n for n in sorted(nets) if n and not _is_gnd(n) and n not in cap_only]
            if not real:
                continue
            F("WARNUNG", port,
              f"{port} ist im Schaltplan angeschlossen ({', '.join(real)}), aber in der "
              f"MCU-Konfig nicht konfiguriert.",
              port=port, nets=real)

    # --- 4. Doppeltes user label über verschiedene Signale --------------------
    by_label = defaultdict(list)
    for p in cfg.pins:
        if p.label:
            by_label[p.label.upper()].append(p)
    for lbl, ps in sorted(by_label.items()):
        if len(ps) > 1 and len({p.signal for p in ps}) > 1:
            ports = ", ".join(f"{p.port}({p.signal})" for p in ps)
            F("WARNUNG", ps[0].port,
              f"user label '{ps[0].label}' ist mehrfach vergeben: {ports} — je Signal/Netz "
              f"muss das label eindeutig sein.",
              port=ps[0].port)
    return out


# ------------------------------------------------------------------ Device
def _device_findings(cfg, l1, ic, ref=None, package=None):
    """package = Gehäuse laut Bestellschlüssel des Schaltplan-Teils (Factsheet-Muster,
    z. B. „UFQFPN“) oder None, wenn es sich nicht ablesen lässt."""
    out = []
    part = (next((c for c in l1["components"] if c["refdes"] == ic), {}) or {}).get("part", "") or ""
    pu = part.upper()
    pkg = (cfg.device.get("package") or "")
    cpn = (cfg.device.get("cpn") or "")
    pkg_family = re.sub(r"\d+$", "", pkg).upper()          # UFQFPN48 -> UFQFPN
    copy = [["Package (MCU-Konfig)", pkg], ["Part (Schaltplan)", part]]
    if not pkg or not pu or pkg.upper() in pu:
        pass
    elif package:
        if not package.upper().startswith(pkg_family):
            out.append(make_finding(CHECKER, "FEHLER",
                f"Package-Abweichung: MCU-Konfig = {pkg}, Schaltplan-Part = {part} "
                f"(Gehäuse laut Bestellschlüssel: {package}). Pinout ungültig — gleiches "
                f"Gehäuse verwenden.", confidence="hoch", main_ref=ref or ic,
                refs=[ref or ic], tag="DEVICE", copyables=copy))
    else:
        out.append(make_finding(CHECKER, "HINWEIS",
            f"Gehäuse von {part} nicht ablesbar — MCU-Konfig erwartet {pkg}. Factsheet mit "
            f"Bestellschlüssel (part_number) für das Teil ergänzen.", confidence="mittel",
            main_ref=ref or ic, refs=[ref or ic], tag="DEVICE", copyables=copy))
    core = cpn.split("_")[0].upper()
    if core and core not in pu:
        out.append(make_finding(CHECKER, "HINWEIS",
            f"Device-Variante weicht ab: MCU-Konfig = {cpn}, Schaltplan-Part = {part}. Bei laufendem "
            f"Device-Wechsel ok (pinkompatibel prüfen); sonst angleichen.", confidence="mittel",
            main_ref=ref or ic, refs=[ref or ic], tag="DEVICE",
            copyables=[["Part (MCU-Konfig)", cpn], ["Part (Schaltplan)", part]]))
    return out


def analyze(sheets, cfg, override_ic=None, package_of=None):
    """Komplett: MCU erkennen (+ Confidence-Hinweis) und alle Findings liefern.
    package_of(ic) -> Gehäuse laut Bestellschlüssel oder None (siehe _device_findings).
    Rückgabe: (ic, sheet_label, findings)."""
    ic, label, conf, ev = detect_mcu(sheets, cfg, override_ic)
    dev = os.path.basename(cfg.path)
    if not ic:
        return None, None, [make_finding(CHECKER, "WARNUNG",
            f"Keine passende MCU im Schaltplan zur Konfig '{dev}' gefunden "
            f"({len(cfg.configured_ports)} Portpins). Override in project.cix prüfen.",
            confidence="niedrig", tag="DETECT")]

    l1, _label, where = mcupins.unit_view(sheets, ic)
    if l1 is None:                                   # Override auf ein unbekanntes Bauteil
        l1, where = (sheets[label] if label in sheets else next(iter(sheets.values()))), {}
    ref = next(iter(where.values()), (ic,))[0]       # erstes Teil: Sprungziel ohne Pin
    parts = [f"{ev['matched']}/{ev['cfg_ports']} Portpins"]
    if ev.get("family_ok"):
        parts.append(f"Familie {cfg.device.get('family')}")
    if ev.get("package_ok"):
        parts.append(f"Package {cfg.device.get('package')}")
    how = "Override" if override_ic else "automatisch"
    # Sichere Zuordnung = reine Auskunft (INFO); nur eine unsichere verlangt einen Blick.
    findings = [make_finding(CHECKER, "INFO" if conf == "hoch" else "HINWEIS",
        f"MCU {ic} ({ev.get('part') or '?'}) der Konfig '{dev}' zugeordnet ({how}) — "
        f"Konfidenz {conf}: {', '.join(parts)}.", confidence=conf, main_ref=ref, refs=[ref],
        tag="DETECT", sheet=label)]
    findings += _device_findings(cfg, l1, ic, ref,
                                package_of(ic) if package_of else None)
    findings += check(cfg, l1, ic, where)
    for f in findings:                               # Blatt für den Report/Sprung mitgeben
        f.setdefault("sheet", None)
        if f["sheet"] is None:
            f["sheet"] = label
    return ic, label, findings


# ------------------------------------------------------------------ CLI
