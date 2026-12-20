"""
checker_registry.py - Die geordnete Liste ALLER Prüfschritte des Runners.

Jeder Schritt ist ein Eintrag in `STEPS`: Name (Fortschritt + Fehlermeldung), Checker
(findings.py-Ursprung), Phase, Voraussetzungen und eine kleine Adapter-Funktion
`fn(ctx) -> Befunde`. Der Adapter übersetzt den Projekt-Kontext
(`project_context.ProjectContext`) in die reine Signatur des Checkers — die Checker
selbst kennen den Kontext nicht und bleiben einzeln testbar.

Ablauf (`run_phase`): je Schritt Voraussetzungen prüfen (fehlt etwas -> still
übersprungen), Adapter rufen, Befunde normalisieren und anhängen. Eine Ausnahme ist
NIE fatal: sie landet als Warnung „<Name> fehlgeschlagen: …“ im Report.

Phasen:
  analysis  Analyse auf Modell + L2 VOR den Sichten (heute nur Schritte aus Plugins)
  checks  alle übrigen Checker, NACH den Sichten

`only_if(ctx)` schränkt einen Schritt auf passende Projekte ein (z. B. ein Plugin auf
Ex-Projekte); ohne läuft er immer.

Plugins (app/plugins.py) tragen eigene Schritte und Anzeigenamen bei; `Step.before`/
`Step.after` ordnet sie neben einen Kern-Schritt ein (sonst ans Ende).

Neuer Checker = reine `check()`-Funktion im Modul + Adapter + EINE Zeile in `STEPS`.
Die Reihenfolge ist die Datenabhängigkeit: wer `ctx.data[x]` liest, steht hinter dem
Schritt, der es schreibt (und nennt es in `needs`).
"""

import os
from dataclasses import dataclass
from typing import Callable

import findings as findingslib
import plugins
from checklib import load_factsheet
from project_context import resolve_input
import potentials
import voltage_divider_check
import netlevels
import pin_circuit_check
import interface_check
import bus_interfaces
import pinmap
import mcu_pin_mapping_check
import mcu_pin_multiplexing_check
import pinmux
import config_pin_check
import led_output_check
import analog_config_check
import potential_check
import pin_range_check
import monitor_threshold_check
import zero_wire_pin_connection_check
import import_findings
import library_check
import package_check
import packages
import connector_net_check
import connector_pinout_check
import connector_group_check
import connector_groups
import pinout_table
import oscillator_check
import zener_clamp_check
import calc_soll_check
import conventions
import part_pattern


@dataclass
class Step:
    name: str                      # Fortschritt + „<name> fehlgeschlagen“
    fn: Callable                   # fn(ctx) -> Liste Befunde (oder None)
    checker: str = None            # Ursprung für findings.normalize (Adapter darf selbst stempeln)
    phase: str = "checks"
    needs: tuple = ()              # "model"/"g2" oder Schlüssel in ctx.data
    progress: float = None         # Balkenstand 0..1 beim Start des Schritts
    label: str = None              # Fortschrittstext (sonst name)
    only_if: Callable = None       # only_if(ctx) -> bool; None = immer
    before: str = None             # Plugin-Schritt: vor diesem Kern-Schritt einordnen
    after: str = None              # Plugin-Schritt: hinter diesem Kern-Schritt einordnen


def _have(ctx, key):
    if key in ("model", "g2"):
        return getattr(ctx, key) is not None
    return ctx.data.get(key) is not None


def run_phase(ctx, phase):
    for st in STEPS:
        if st.phase != phase or not all(_have(ctx, k) for k in st.needs):
            continue
        if st.only_if and not st.only_if(ctx):
            continue
        ctx.progress(st.label or f"{st.name} …", st.progress)
        try:
            ctx.add(st.fn(ctx) or [], st.checker)
        except Exception as e:                              # nie fatal für den Lauf
            ctx.warn(f"{st.name} fehlgeschlagen: {type(e).__name__}: {e}")


# ====================================================================== Phase checks
def _empty_sheets(ctx):
    skipped = ctx.data.get("skipped_sheets") or []
    if not skipped:                                         # leere Blätter sind kein Fehler
        return []
    return [{"level": "INFO", "confidence": "hoch", "tag": "empty_sheet",
             "msg": f"{len(skipped)} Blatt/Blätter ohne Bauteile übersprungen "
                    f"({', '.join(skipped)}) — reine Dokumentationsseiten; weder "
                    f"gezeichnet noch geprüft. Schalter: build_l1_edif.SKIP_EMPTY_SHEETS."}]


def _dividers(ctx):
    """Spannungsteiler & FB-Netzwerke projektweit. Vref aus der Parts-DB (fb_ref_voltage),
    Soll-Vout aus Netznamen; ohne DB nur Verhältnis/Doku. Toleranz aus dem Projekt-Block power:.
    Jeder FB-Teiler wird als Rechnung `fb_divider` gebunden, jeder Mess-Teiler mit bekannter
    Eingangsspannung als `divider_tap` (Annahmen aus `calculations:`)."""
    db_lookup = voltage_divider_check.build_partsdb_lookup()
    d = ctx.data["dividers"] = voltage_divider_check.check(
        ctx.sheets, ctx.manifest.get("power"), db_lookup,
        saved=ctx.manifest.get("calculations") or {})
    for c in d.get("calcs", []):
        ctx.add_calcs([c], sheet=ctx.refdes_sheet.get(c["refs"]["IC"][0]))
    return d.get("findings", [])


def _detections(ctx):
    return (ctx.data.get("dividers") or {}).get("detections") or []


def _netlevels(ctx):
    """Funktionale Spannungsebene je Netz (FUNC), blattübergreifend: Startwerte aus
    project.cix, Factsheet-Pins, gerechneten Regler-Ausgängen und Netznamen, über
    niveauerhaltende Bauteile weitergereicht. Braucht die Teiler-Erkennung; pin_circuit_check
    bewertet damit „andere Schiene“."""
    rails = (ctx.manifest.get("power") or {}).get("rail_voltages") or {}
    psrc = netlevels.pin_sources(ctx.instances, load_factsheet, ctx.factsheet_dir)
    levels, lf = netlevels.build(ctx.model, rails, _detections(ctx), psrc, conv=ctx.conv)
    ctx.data["levels"] = ctx.model["net_attrs_functional"] = levels
    # Querprüfung der beiden Ebenen: Soll über Ex-Grenze ist ein Widerspruch.
    lf += netlevels.check_against_ex(levels, ctx.model.get("net_attrs_ex"))
    ctx.write_model()                                      # Ebene nachvollziehbar auf der Platte
    return lf


def _symbol_comp(ctx, ic):
    """Bauteil-Eintrag der Instanz aus ihrem L1-Blatt (dort mit Pinliste)."""
    return next((c for c in (ctx.sheets.get(ctx.refdes_sheet.get(ic)) or {}).get("components", [])
                 if c.get("refdes") == ic), None)


def _symbol_pins(ctx, ic):
    """Pinliste des Symbols — auch unbeschaltete Pins, die im Netzmodell fehlen."""
    return (_symbol_comp(ctx, ic) or {}).get("pins") or []


def _port_aliases(ctx, ic):
    """{FUNKTION: Pin-Name} der IC-Instanz aus der Pinmux-Tabelle (SWCLK -> PA30), damit
    Factsheet-Regeln an Port-Funktionen den Pin finden. Ohne Mux-Wissen leer."""
    if "pinmux_families" not in ctx.data:
        ctx.data["pinmux_families"] = pinmux.load_all()
    comp = _symbol_comp(ctx, ic)
    if not comp:
        return {}
    fam = pinmux.for_instance(comp.get("part", ""), (ctx.instances.get(ic) or {}).get("pinmux"),
                              ctx.data["pinmux_families"])
    if not fam:
        return {}
    return pinmux.function_aliases(fam, [p.get("pin_name") for p in comp.get("pins", [])])


def _pins_and_interfaces(ctx):
    """Je Instanz: pin_circuit_check (Pflicht-Beschaltung der Pins) und interface_check (Schnittstellen-
    Passiva), beide über das globale Netzmodell — Teile dürfen auf anderen Blättern liegen."""
    out = []
    n = max(1, len(ctx.instances))
    for i, (ic, spec) in enumerate(ctx.instances.items()):
        ctx.progress(f"Prüfe {ic} …", 0.62 + 0.20 * (i / n))
        fs_name = (spec or {}).get("factsheet")
        sheet = ctx.refdes_sheet.get(ic)
        problem = (
            "kein 'factsheet' im Manifest deklariert." if not fs_name else
            f"Factsheet '{fs_name}' nicht in knowledge/factsheets/ gefunden."
            if ctx.factsheet(ic) is None else
            f"Refdes {ic} auf keinem Blatt des Schaltplans gefunden." if sheet is None else None)
        if problem:
            f = findingslib.make_finding(pin_circuit_check.CHECKER, "FEHLER", problem, main_ref=ic,
                                         refs=[ic], tag="instanz", justification="project.cix")
            out.append(f)
            continue
        fs = ctx.factsheet(ic)
        intent = ctx.modes(ic)
        prox = ((ctx.g2 or {}).get("layout") or {}).get("proximity") or {}
        _mode, fnd = pin_circuit_check.check(fs, ctx.net_scope(ic), ic, intent,
                                            levels=ctx.data.get("levels") or {},
                                            sheet_of=ctx.refdes_sheet.get,
                                            proximity=prox.get(ic),
                                            aliases=_port_aliases(ctx, ic),
                                            pins=_symbol_pins(ctx, ic))
        # Interface-Befunde nur mit `interfaces:` im Factsheet; Blatt je Befund = Blatt
        # seines Haupt-Bauteils (Board A: Koppel-C im Power-Blatt, Hybrid im PHY-Blatt).
        _, iface = interface_check.check(fs, ctx.net_scope(ic), ic, intent, conv=ctx.conv)
        for f in iface:
            f["sheet"] = ctx.refdes_sheet.get(f.get("main_ref")) or sheet
        fnd = findingslib.normalize(fnd + iface, pin_circuit_check.CHECKER, sheet=sheet, instance=ic)
        out += fnd
    return out


def _buses(ctx):
    """Busse aus den Factsheets der Teilnehmer (`bus_interfaces:`) erkennen und je Bus
    die Beschaltung prüfen. Die Erkennung bleibt in data['buses'] für die MCU-Gegenprobe
    (Pinmux) und die Netznamen."""
    fs = {ic: f for ic, _spec, f, _sheet in ctx.instances_with("bus_interfaces",
                                                              need_sheet=False)}
    buses = bus_interfaces.detect(ctx.model, fs, ctx.instances,
                                  modes={ic: ctx.modes(ic) for ic in fs})
    ctx.data["buses"] = buses
    out = interface_check.check_buses(buses, ctx.model,
                                      levels=ctx.model.get("net_attrs_functional"))
    out += interface_check.check_undecided_buses(
        bus_interfaces.undecided(fs, modes={ic: ctx.modes(ic) for ic in fs}))
    for f in out:
        f["sheet"] = ctx.refdes_sheet.get(f.get("main_ref"))
    return out


def _pin_mapping(ctx):
    """MCU-Pinning: Konfig (CubeMX .ioc …) <-> Schaltplan-Netze. Dateien aus
    inputs.pin_maps + Instanz-Override instances[<ic>].pin_map (erzwingt die Ziel-MCU)."""
    pin_cfg_by_ic, eth_media, out = {}, None, []
    override_by_path = {}                                  # normpath -> erzwungene Ziel-MCU
    pool = list(ctx.pin_maps)                              # bereits validierte IOCs
    for ic, s in ctx.instances.items():
        pm = (s or {}).get("pin_map")
        if pm:
            ap = resolve_input(ctx.proj_dir, pm)
            override_by_path[os.path.normpath(ap)] = ic
            pool.append(ap)
    # dedupen, Override zuerst, danach neueste zuerst — je MCU gewinnt EINE Datei.
    pool = list(dict.fromkeys(os.path.normpath(p) for p in pool))
    pool = [p for p in pool if os.path.isfile(p)]          # Override-Datei evtl. nicht da
    pool.sort(key=lambda p: (p not in override_by_path, -os.path.getmtime(p)))
    handled = set()
    for path in pool:
        cfg = pinmap.parse(path)
        eth_media = (cfg.peripherals.get("ETH", {}) or {}).get("MediaInterface") or eth_media
        ic, _label, fnd = mcu_pin_mapping_check.analyze(ctx.sheets, cfg, override_by_path.get(path),
                                                        package_of=ctx.package)
        key = ic or path
        if key in handled:                                 # dieselbe MCU aus neuerer Datei
            continue
        handled.add(key)
        if ic:
            pin_cfg_by_ic[ic] = cfg                        # für die Modus-Gegenprobe
        out += findingslib.normalize(fnd, mcu_pin_mapping_check.CHECKER, instance=ic)
    ctx.data["pin_cfg_by_ic"], ctx.data["eth_media"] = pin_cfg_by_ic, eth_media
    return out


def _pinmux(ctx):
    """Belegung gegen die Mux-Tabelle des Datenblatts (knowledge/pinmux/) — ohne
    Konfigurationsdatei. Signalklassen als Evidenz aus den Factsheets der Gegenstücke."""
    net_class = mcu_pin_multiplexing_check.signal_classes(
        ctx.sheets, ctx.instances, load_factsheet, ctx.factsheet_dir)
    return mcu_pin_multiplexing_check.analyze(
        ctx.sheets, ctx.instances, net_class=net_class,
        bus_lines=bus_interfaces.line_nets(ctx.data.get("buses")))


def _config_pins(ctx):
    """Nur Verify. Gegenprobe Modus <-> Umsetzung (`mode_forbids:`, über .ioc und Netz-
    modell) und Modus <-> Modus (`mode_requires:`), dann Straps (digital `mode_straps:` / wertkodiert `value_straps:`) gegen
    den erklärten Modus, inkl. ETH-Ende-Konsistenz MCU-IOC <-> PHY."""
    out = []
    pin_cfg = ctx.data.get("pin_cfg_by_ic") or {}
    for ic, _spec, fs, sheet in ctx.instances_with("mode_forbids", need_sheet=False):
        out += findingslib.normalize(
            config_pin_check.check_mode_usage(fs, ctx.net_scope(ic), ic, ctx.modes(ic),
                                              pin_cfg.get(ic)),
            config_pin_check.CHECKER, sheet=sheet, instance=ic)
    for ic, _spec, fs, sheet in ctx.instances_with("mode_requires", need_sheet=False):
        out += findingslib.normalize(
            config_pin_check.check_mode_requires(fs, ic, ctx.modes(ic)),
            config_pin_check.CHECKER, sheet=sheet, instance=ic)
    for ic, _spec, fs, sheet in ctx.instances_with("mode_straps", "value_straps"):
        out += findingslib.normalize(
            config_pin_check.check(fs, ctx.sheets[sheet], ic, ctx.modes(ic),
                                   link_media=ctx.data.get("eth_media"),
                                   model=ctx.net_scope(ic)),
            config_pin_check.CHECKER, sheet=sheet, instance=ic)
    return out


def _led_outputs(ctx):
    """LED-Ausgänge (Factsheet `led_outputs:`) gegen die erklärte Beschaltung."""
    out = []
    for ic, _spec, fs, sheet in ctx.instances_with("led_outputs"):
        comp = next((c for c in ctx.sheets[sheet].get("components", [])
                     if c.get("refdes") == ic), None)
        ic_pins = ({str(p.get("pin_name") or "").upper() for p in comp.get("pins", [])}
                   if comp else None)
        out += findingslib.normalize(
            led_output_check.check(fs, ctx.net_scope(ic), ic, ctx.modes(ic), ic_pins),
            led_output_check.CHECKER, sheet=sheet, instance=ic)
    return out


def _analog_config(ctx):
    """Passiv stellt über eine Datenblatt-Beziehung einen Parameter ein: Rechnung aus dem
    Factsheet (`analog_config:`) binden; Soll = Annahme in `calculations:`."""
    out = []
    saved = ctx.manifest.get("calculations") or {}
    for ic, _spec, fs, sheet in ctx.instances_with("analog_config"):
        res = analog_config_check.check(fs, ctx.sheets[sheet], ic, saved)
        ctx.add_calcs(res["calcs"], sheet=sheet)
        out += findingslib.normalize(res["findings"], analog_config_check.CHECKER,
                                     sheet=sheet, instance=ic)
    return out


def _potentials(ctx):
    """Masse/Versorgung gegen ihre Symbole. Braucht die galvanischen Domänen (L2), die
    FUNC-Ebene und die Teiler-Erkennung (Mittelpunkte sind keine Versorgung)."""
    dets = _detections(ctx)
    table = ctx.model.get("potentials")
    if ctx.g2 is not None:                                 # Domänen an die Tabelle (auch im Cache-Pfad)
        potentials.attach_domains(table, ctx.g2.get("galvanic"), ctx.model)
    potentials.attach_levels(table, ctx.data.get("levels") or {},
                             exclude={d.get("mid") for d in dets if d.get("mid")})
    ctx.write_model()
    return potential_check.check(ctx.model, ctx.data.get("levels") or {}, dets).get("findings", [])

def _part_rows(ctx, refdes_list):
    """{refdes: {category, params, mpn, datasheet_url}} aus der Bauteil-DB — nur deterministisch: Library-Teil
    mit verknüpfter MPN oder `mpn_override` der Konvention, nie ein geratener MPN-Treffer.
    Ohne Bauteil-DB leer."""
    try:
        import partsdb
    except ImportError:
        return {}
    customer = conventions.customer_of(ctx.manifest.get("conventions"))
    comps = {c["refdes"]: c for c in (ctx.model or {}).get("components") or []}
    out = {}
    for rd in refdes_list:
        part = (comps.get(rd) or {}).get("part")
        if not part:
            continue
        try:
            row = (partsdb.resolve_library_part(part, customer) or {}).get("row")
            mpn = None if row else (ctx.conv.mpn_override(part) if ctx.conv else None)
            if mpn:
                row = next(iter(partsdb.query(where=[f"mpn={mpn}"])), None)
        except Exception:                                  # DB-Problem nie fatal
            row = None
        if row:
            out[rd] = {"category": row.get("category"), "params": row.get("params") or {},
                       "mpn": row.get("mpn"), "datasheet_url": row.get("datasheet_url")}
    return out


def _calc_soll(ctx):
    """Soll der Rechnungen (project.cix `calculations:`) gegen die Schaltplanwerte; vorher
    die vom Anwender angelegten Rechnungen (`refs` im Block) nachbauen."""
    saved = ctx.manifest.get("calculations") or {}
    comps = {c["refdes"]: c for c in (ctx.model or {}).get("components") or []}
    calcs, out = calc_soll_check.bind_saved(saved, comps, {c["id"] for c in ctx.calcs})
    for c in calcs:
        main = c["id"].partition("@")[2]
        ctx.add_calcs([c], sheet=ctx.refdes_sheet.get(main))
    out += calc_soll_check.check(ctx.calcs, saved)
    for f in out:
        f["sheet"] = ctx.refdes_sheet.get(f.get("main_ref"))
    return out


def _oscillators(ctx):
    """Taktbeschaltung: Quarz/Resonator/aktiver Oszillator gegen den Abschnitt
    `oscillators:` im Factsheet der MCU; Quarzdaten (CL, ESR, C0) aus der Bauteil-DB,
    Taktpegel gegen die Spannungsebene (netlevels)."""
    specs = {ic: fs["oscillators"] for ic, _spec, fs, _sheet
             in ctx.instances_with("oscillators", need_sheet=False)}
    fs_ics = [ic for ic, *_ in ctx.instances_with(need_sheet=False)]
    osc = [c["refdes"] for c in ctx.model.get("components") or [] if c.get("kind") == "OSC"]
    rows = _part_rows(ctx, osc)
    res = oscillator_check.check(ctx.model, specs, part_data=rows.get,
                                 levels=ctx.model.get("net_attrs_functional"),
                                 factsheet_ics=fs_ics,
                                 saved=ctx.manifest.get("calculations") or {})
    for c in res.get("calcs", []):
        ctx.add_calcs([c], sheet=ctx.refdes_sheet.get(c["refs"]["Q"][0]))
    out = res.get("findings", [])
    for f in out:
        f["sheet"] = ctx.refdes_sheet.get(f.get("main_ref"))
    return out


def _zener_clamps(ctx):
    """Spannungsbegrenzung Vorwiderstand + Z-/TVS-Diode: Kennwerte aus dem generischen
    Bauteilnamen (Belastbarkeit des Widerstands) bzw. der Bauteil-DB (Z-Spannung,
    V_BR,min, Verlustleistung); Design-Intent aus `calculations:` der Projektdatei."""
    comps = {c["refdes"]: c for c in ctx.model.get("components") or []}
    rows = _part_rows(ctx, [rd for rd, c in comps.items() if c.get("kind") in ("R", "SEMI")])

    def db_src(rd, param):
        row = rows.get(rd) or {}
        return {"text": f"{rd} · Bauteil-DB", "mpn": row.get("mpn"), "param": param,
                "url": row.get("datasheet_url")}

    def clamp_voltage(rd):
        p = (rows.get(rd) or {}).get("params") or {}
        for param in ("zener_voltage", "breakdown_voltage"):
            if p.get(param):
                return p[param], db_src(rd, param)
        return None

    def part_value(rd, field):
        c = comps.get(rd) or {}
        gen = (ctx.conv.parse_generic(c.get("kind"), c.get("part") or "", c.get("value_si"))
               if ctx.conv else None)
        if gen and gen["params"].get(field):
            return gen["params"][field], None
        p = (rows.get(rd) or {}).get("params") or {}
        return (p[field], db_src(rd, field)) if p.get(field) else None

    res = zener_clamp_check.check(ctx.model, part_value=part_value, clamp_voltage=clamp_voltage,
                                  levels=ctx.model.get("net_attrs_functional"),
                                  saved=ctx.manifest.get("calculations") or {})
    for c in res.get("calcs", []):
        ctx.add_calcs([c], sheet=ctx.refdes_sheet.get(c["refs"]["R"][0]))
    out = res.get("findings", [])
    for f in out:
        f["sheet"] = ctx.refdes_sheet.get(f.get("main_ref"))
    return out


def _monitor_thresholds(ctx):
    """MON-Beschaltung gegen die Werkseinstellung der bestellten Variante (`factory_configs:`,
    Satz über den Bestellschlüssel). Spannungen wie beim Pin-Bereichs-Check."""
    out = []
    for ic, _spec, fs, sheet in ctx.instances_with("factory_configs"):
        out += findingslib.normalize(
            monitor_threshold_check.check(fs, ctx.sheets[sheet], ic, ctx.ordering(ic),
                                          ctx.modes(ic), detections=_detections(ctx),
                                          levels=(ctx.model or {}).get("net_attrs_functional"),
                                          model=ctx.net_scope(ic)),
            monitor_threshold_check.CHECKER, sheet=sheet, instance=ic)
    return out


def _pin_ranges(ctx):
    """Anliegende Spannung gegen `pin_voltage_ranges:`. Rechnet nicht selbst (Teiler-
    Erkennung + FUNC-Ebene); ohne bekannte Spannung am Netz schweigt er."""
    out = []
    for ic, _spec, fs, sheet in ctx.instances_with("pin_voltage_ranges"):
        out += findingslib.normalize(
            pin_range_check.check(fs, ctx.sheets[sheet], ic, detections=_detections(ctx),
                                  levels=(ctx.model or {}).get("net_attrs_functional")),
            pin_range_check.CHECKER, sheet=sheet, instance=ic)
    return out


def _zero_wire(ctx):
    fnd = zero_wire_pin_connection_check.check(ctx.sheets, ctx.svg_names()).get("findings", [])
    return zero_wire_pin_connection_check.summarize(ctx.fold(fnd))


def _import_facts(ctx):
    """Importer-Fakten (style_findings: Platzhalter/fehlende Geometrie) -> HINWEIS."""
    return findingslib.normalize(
        import_findings.check(ctx.sheets, ctx.svg_names()).get("findings", []),
        import_findings.CHECKER)


def _library(ctx):
    """Schaltplan-Bauteile gegen die Library in der Bauteil-DB. Der Kunde kommt
    aus der Konvention des Projekts; ohne Bauteil-DB (partsdb fehlt) kein Abgleich."""
    try:
        import partsdb
    except ImportError:
        return []
    customer = conventions.customer_of(ctx.manifest.get("conventions"))
    return library_check.check(ctx.sheets, partsdb.library_part_names(customer),
                               ctx.conv, customer).get("findings", [])


_FS_INDEX = None


def _packages(ctx):
    """Gehäuse jedes ICs gegen den Footprint der Library (Bauteil-DB): Bezug ist
    der Bestellschlüssel (Factsheet + Herstellerwissen), sonst das Digikey-Gehäuse der
    verknüpften MPN. Footprint-Namen liest die Library-Konvention (`footprint_naming`);
    ohne Bauteil-DB oder ohne Regeln kein Abgleich."""
    global _FS_INDEX
    rules = packages.compile_footprint_rules(ctx.conv.footprint_rules() if ctx.conv else [])
    if not rules:
        return []
    try:
        import partsdb
    except ImportError:
        return []
    import project_probe
    if _FS_INDEX is None:
        from paths import FACTSHEETS
        _FS_INDEX = project_probe.factsheet_index(FACTSHEETS)
    customer = conventions.customer_of(ctx.manifest.get("conventions"))
    items, seen = [], set()
    for sheet, l1 in ctx.sheets.items():
        for c in l1.get("components", []):
            rd = c["refdes_base"]
            if (c.get("kind") != "IC" or not rd or rd in seen or c.get("sheet_block")
                    or c.get("net_tie") or not c.get("part")):
                continue
            seen.add(rd)
            try:
                res = partsdb.resolve_library_part(c["part"], customer) or {}
            except Exception:                              # DB-Problem nie fatal
                continue
            lib, row = res.get("library") or {}, res.get("row") or {}
            fp = packages.from_footprint(lib.get("footprint"), lib.get("pin_count"), rules)
            if not fp:
                continue
            sources = []
            hit = part_pattern.best_factsheet(
                _FS_INDEX, part_pattern.candidates(c, row.get("mpn")))
            if hit:
                fs, m, (_src, cand) = hit
                vs = part_pattern.value_specs(fs["part_number"], fs["part_options"], m["options"])
                spec = packages.from_specs(vs)
                if spec:
                    codes = ", ".join(f"{s['_option']} {s['_value']}" for s in vs)
                    sources.append(("Bestellschlüssel", f"{cand}: {codes}", spec,
                                    "Footprint der Library oder Teilenummer prüfen."))
            dk = packages.from_digikey(row.get("package"))
            if dk:
                sources.append(("Digikey", f"{row.get('mpn')}: {dk['text']}", dk,
                                f"Footprint der Library oder die in der Bauteil-DB verknüpfte "
                                f"MPN {row.get('mpn')} prüfen (andere Gehäusevariante?)."))
            items.append({"refdes": rd, "sheet": ctx.refdes_sheet.get(rd) or sheet,
                          "footprint_name": lib.get("footprint"), "footprint": fp,
                          "sources": sources})
    return package_check.check(items).get("findings", [])


def _connector_nets(ctx):
    """Stecker-Pins nur an automatisch benannten Netzen (Muster aus der Konvention);
    Busleitungen ohne SCL/SDA … im Namen."""
    return (connector_net_check.check(ctx.model, ctx.conv).get("findings", [])
            + connector_net_check.check_bus_names(ctx.data.get("buses")).get("findings", []))


def _connector_groups(ctx):
    """Stecker aus Einzel-Pins (project.cix connector_groups) gegen den Schaltplan."""
    groups = ctx.manifest.get("connector_groups")
    if not groups:
        return []
    return connector_group_check.check(
        groups, connector_groups.single_pin_items(ctx.sheets)).get("findings", [])


def _connector_pinouts(ctx):
    """Stecker (project.cix `connectors:`) gegen ihre Belegungsliste (`pinouts:`) und ihren
    Standard (`standard:`): Pins des Steckers (Gatter über refdes_base) mit ihrem Netz aus
    dem Modell. Die Funktionsspalten aller Listen sagen dem Standard, was am anderen Ende
    einer Leitung liegt."""
    conns = ctx.manifest.get("connectors") or {}
    if not conns:
        return []
    import checklib
    defs = ctx.manifest.get("pinouts") or {}
    pin_net = checklib.pin_index(ctx.model)
    refs_of = checklib.refs_by_net(ctx.model)
    base_of = {c["refdes"]: c["refdes_base"] for c in ctx.model.get("components", [])}
    table = ctx.model.get("potentials") or {}
    items, standards, functions = [], [], {}
    for x, cfg in conns.items():
        cfg = cfg or {}
        pins = []
        for l1 in ctx.sheets.values():
            for c in l1.get("components", []):
                if c["refdes_base"] != str(x) or c.get("dnp"):
                    continue
                for p in c["pins"]:
                    net = (pin_net.get((c["refdes"], p["pin"])) or (None,))[0]
                    auto = bool(net and ctx.conv and ctx.conv.is_auto_net(net))
                    floating = net is not None and not potentials.is_rail(net, table) and all(
                        base_of.get(r, r) == str(x) for r in refs_of.get(net, ()))
                    if floating and auto:                # hängt in der Luft -> offen
                        net = None
                    pins.append({"refdes": c["refdes"], "pin": str(p["pin"]), "net": net,
                                 "auto": auto, "cad": c.get("refdes_cad")})
        if cfg.get("standard"):
            standards.append({"connector": str(x), "standard": cfg["standard"],
                              "supply": cfg.get("supply"), "pins": pins})
        name = cfg.get("pinout")
        if not name:
            continue
        d = defs.get(name)
        item = {"connector": str(x), "pinout": name, "not_connected": cfg.get("not_connected"),
                "expected": {}, "problems": [], "pins": pins}
        if d is None:
            item["problems"].append(f"keine Belegung '{name}' unter pinouts: in der "
                                    f"Projektdatei.")
        else:
            src = resolve_input(ctx.proj_dir, d.get("source"))
            item["source"] = os.path.basename(src or "") or None
            t = pinout_table.load(src, d.get("columns"), d.get("sheet"),
                                  int(d.get("header_row") or 1))
            item["expected"], item["problems"] = t["pins"], t["problems"]
            functions.update({(str(x), p): fn for p, fn in (t.get("functions") or {}).items()})
        items.append(item)
    out = connector_pinout_check.check(items).get("findings", [])
    if standards:
        v_tol = (ctx.manifest.get("power") or {}).get("v_tol_default", 0.05)
        out += connector_pinout_check.check_standards(
            standards, ctx.model, connector_pinout_check.load_standards(), functions,
            lambda rd, pin: _ic_pin_functions(ctx, rd, pin),
            ctx.model.get("net_attrs_functional"), v_tol).get("findings", [])
    return out


def _ic_pin_functions(ctx, rd, pin):
    """Funktionstext eines IC-Pins: Pin-Name und alles, was die Mux-Tabelle dem Port erlaubt."""
    comp = _symbol_comp(ctx, rd) or {}
    name = next((p.get("pin_name") for p in comp.get("pins", []) if str(p["pin"]) == str(pin)),
                None)
    aliases = _port_aliases(ctx, rd)
    fam = pinmux.for_instance(comp.get("part", ""), (ctx.instances.get(rd) or {}).get("pinmux"),
                              ctx.data["pinmux_families"])
    port = fam.pin(name) if fam and name else None
    words = [name] + [f.signal for f in (port.functions if port else [])]
    words += [fn for fn, pn in aliases.items() if pn == name]
    return " / ".join(w for w in words if w)


# ====================================================================== die Liste
STEPS = [
    Step("Divider-Check", _dividers, voltage_divider_check.CHECKER, progress=0.60,
         label="Spannungsteiler / FB-Netzwerke …"),
    Step("Spannungsebene", _netlevels, netlevels.CHECKER, needs=("model",), progress=0.61,
         label="Spannungsebene der Netze …"),
    Step("Pin-Beschaltung", _pins_and_interfaces, pin_circuit_check.CHECKER, progress=0.62,
         label="Regel-Checks je IC …"),
    Step("Schnittstellen & Busse", _buses, "interface_check", needs=("model",), progress=0.86,
         label="Datenbusse (I²C …) …"),
    Step("Pin-Mapping-Check", _pin_mapping, mcu_pin_mapping_check.CHECKER, progress=0.87,
         label="MCU-Pinning (Pin-Konfiguration) …"),
    Step("Pin-Multiplexing-Check", _pinmux, mcu_pin_multiplexing_check.CHECKER, progress=0.89,
         label="Pin-Multiplexing (Datenblatt) …"),
    Step("Config-Pin-Check", _config_pins, config_pin_check.CHECKER, progress=0.90,
         label="Config-/Strap-Pins (Betriebsmodus) …"),
    Step("LED-Ausgänge", _led_outputs, led_output_check.CHECKER, progress=0.91,
         label="Status-LEDs (Beschaltung) …"),
    Step("Analog-Config-Check", _analog_config, analog_config_check.CHECKER, progress=0.93,
         label="Analoge Konfiguration (Passiv -> Formel) …"),
    Step("Potential-Check", _potentials, potential_check.CHECKER, needs=("model",)),
    Step("Taktbeschaltung", _oscillators, oscillator_check.CHECKER, needs=("model",),
         label="Quarze und Oszillatoren …"),
    Step("Spannungsbegrenzung", _zener_clamps, zener_clamp_check.CHECKER, needs=("model",),
         label="Spannungsbegrenzung (Vorwiderstand + Z-Diode) …"),
    Step("Pin-Bereichs-Check", _pin_ranges, pin_range_check.CHECKER, progress=0.94,
         label="Pin-Spannungsbereiche …"),
    Step("Überwachungsschwellen", _monitor_thresholds, monitor_threshold_check.CHECKER,
         label="Überwachungsschwellen (Werkseinstellung) …"),
    Step("Null-Leitungs-Check", _zero_wire, zero_wire_pin_connection_check.CHECKER),
    Step("Import-Befunde", _import_facts, import_findings.CHECKER),
    Step("Leere Blätter", _empty_sheets, "import"),
    Step("Library-Abgleich", _library, library_check.CHECKER),
    Step("Gehäuse ↔ Footprint", _packages, package_check.CHECKER,
         label="Gehäuse gegen Footprint …"),
    Step("Stecker-Netznamen", _connector_nets, connector_net_check.CHECKER, needs=("model",)),
    Step("Stecker aus Einzel-Pins", _connector_groups, connector_group_check.CHECKER),
    Step("Steckerbelegung", _connector_pinouts, connector_pinout_check.CHECKER,
         needs=("model",), label="Steckerbelegung gegen die Belegungsliste …"),
    # zuletzt: braucht die Rechnungen aller vorherigen Schritte (ctx.calcs)
    Step("Soll aus Rechnungen", _calc_soll, calc_soll_check.CHECKER,
         label="Soll der Rechnungen gegen den Schaltplan …"),
]


# Anzeigename je Checker — EINE Stelle für Report, Nachweis und Navigator. Die Reihenfolge
# der Anzeige ist überall die der Prüfschritte oben (checker_order). Ein Checker ohne
# Eintrag erscheint mit seinem Rohnamen (tests/test_registry prüft die Vollständigkeit).
TITLES = {
    voltage_divider_check.CHECKER: "Spannungsteiler und Rückkopplung",
    netlevels.CHECKER: "Spannungsebene der Netze",
    pin_circuit_check.CHECKER: "Pin-Beschaltung",
    "interface_check": "Schnittstellen & Busse",
    mcu_pin_mapping_check.CHECKER: "Pinbelegung gegen die MCU-Konfiguration",
    mcu_pin_multiplexing_check.CHECKER: "Pin-Multiplexing laut Datenblatt",
    config_pin_check.CHECKER: "Betriebsmodus über Straps",
    led_output_check.CHECKER: "Status-LEDs",
    analog_config_check.CHECKER: "Analoge Konfiguration",
    potential_check.CHECKER: "Masse und Versorgung",
    oscillator_check.CHECKER: "Taktbeschaltung (Quarz/Oszillator)",
    zener_clamp_check.CHECKER: "Spannungsbegrenzung mit Z-Diode",
    pin_range_check.CHECKER: "Spannung an den Pins",
    monitor_threshold_check.CHECKER: "Überwachungsschwellen (Werkseinstellung)",
    zero_wire_pin_connection_check.CHECKER: "Null-Leitungen am Pin",
    import_findings.CHECKER: "Import-Befunde",
    library_check.CHECKER: "Library-Abgleich",
    package_check.CHECKER: "Gehäuse und Footprint",
    connector_net_check.CHECKER: "Stecker-Netznamen",
    connector_group_check.CHECKER: "Stecker aus Einzel-Pins",
    connector_pinout_check.CHECKER: "Steckerbelegung",
    calc_soll_check.CHECKER: "Soll aus Rechnungen",
}


def _place(steps, extra):
    """Plugin-Schritte neben ihren Anker (`before`/`after` = Schrittname) einordnen;
    ohne bzw. mit unbekanntem Anker ans Ende."""
    out = list(steps)
    for st in extra:
        names = [s.name for s in out]
        if st.before in names:
            out.insert(names.index(st.before), st)
        elif st.after in names:
            out.insert(names.index(st.after) + 1, st)
        else:
            out.append(st)
    return out


for _p in plugins.load():
    STEPS = _place(STEPS, _p.steps)
    TITLES.update(_p.titles)


def title(checker):
    """Anzeigename eines Checkers (Rohname, wenn keiner eingetragen ist)."""
    return TITLES.get(checker, checker)


def checker_order():
    """Checker in der Reihenfolge ihres ersten Prüfschritts."""
    return list(dict.fromkeys(st.checker for st in STEPS if st.checker))


def report_sections():
    """[(checker, Anzeigename)] in Schritt-Reihenfolge — die Gliederung des Reports."""
    return [(c, title(c)) for c in checker_order()]
