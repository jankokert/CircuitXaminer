"""oscillator_check.py - Taktbeschaltung: Quarz, Keramikresonator, aktiver Oszillator.

Die Physik ist herstellerunabhängig (Pierce-Oszillator, ST AN2867, Microchip DS60001477
Kap. 46.12): die MCU stellt einen Inverter mit Rückkopplung, der Quarz liegt zwischen
Ein- und Ausgang, je Knoten ein Lastkondensator gegen Masse.

  Lastkapazität  Der Quarz sieht die Reihenschaltung beider Knoten; jeder Knoten ist
                 Lastkondensator + Pinkapazität + PCB-Leitung; zusammengefasst
                     CL_eff = (1/C_1 + 1/C_2)⁻¹ + C_stray  (AN2867: C_s)
                 Weicht CL_eff von der Lastkapazität ab, für die der Quarz abgeglichen
                 ist, läuft er neben seiner Nennfrequenz (zu viel Last -> zu langsam).
                 Gerechnet wird das in der Rechenvorlage `xtal_load` (capabilities/calc);
                 der Checker erkennt die Beschaltung, bindet die Rechnung an die Bauteile
                 und verweist im Befund auf sie (`calc`).
  Anschwingen    gm_crit = 4·(ESR + Rext)·(2πf)²·(C0 + CL)² muss unter dem gm_crit_max
                 der gewählten Treiberstufe bleiben (ST, Gain-Margin 5 schon eingerechnet)
                 bzw. ESR unter dem ESR-Maximum je Frequenz (Microchip).
  Aktiver Osz.   Der Ausgang treibt den Takteingang direkt (Bypass); sein Pegel folgt der
                 Versorgung des Oszillators und muss zur Versorgung der MCU passen.

Wissen kommt ausschließlich aus Daten:
  - MCU-Seite: Factsheet-Abschnitt `oscillators:` (Pins, Frequenzbereich, Pinkapazität,
    gm_crit_max je Stufe oder esr_max je Frequenz, Serienwiderstand, Bypass, Versorgung).
  - Quarz: Bauteil-DB (Gruppe crystal/oscillator/resonator: load_capacitance, esr,
    shunt_capacitance, motional_capacitance, supply_voltage_min/max) über `part_data`.
  - Art des Taktgebers aus der Topologie: Pin an einer Versorgung -> aktiv; drei
    Anschlüsse mit dem dritten an Masse -> Resonator mit eingebauten Kondensatoren.
Fehlt Wissen, sagt der Checker das (HINWEIS), statt zu raten.

Nicht prüfbar aus dem Schaltplan: das Drive Level (braucht die gemessene Amplitude).
"""
import math
import re

import potentials
from findings import OK, make_finding, sort_refs

CHECKER = "oscillator_check"

# Unsymmetrische Lastkondensatoren (größerer / kleinerer Wert) ab diesem Verhältnis.
ASYMMETRY_RATIO = 1.5

# Parallelkapazität C0 des Quarzes, wenn die Bauteil-DB sie nicht kennt (Digikey führt sie
# selten): bewusst am oberen Rand typischer Werte, damit gm_crit nicht zu klein gerechnet
# wird. Uhrenquarze (< 1 MHz) bis 2 pF (Microchip Tab. 46-48), MHz-SMD-Quarze bis 5 pF.
C0_ASSUMED_LF = 2.0e-12
C0_ASSUMED_HF = 5.0e-12
LF_LIMIT = 1.0e6

# Taktpegel des aktiven Oszillators gegen die Versorgung der MCU (relativ).
LEVEL_TOLERANCE = 0.10

_TOKEN_SPLIT = re.compile(r"[^A-Z0-9_]+")


# ====================================================================== Physik
def gm_crit(esr, freq, c0, cl):
    """Kritische Steilheit der Schwingschleife (AN2867 §3.4) in A/V."""
    return 4.0 * esr * (2 * math.pi * freq) ** 2 * (c0 + cl) ** 2


# ====================================================================== Formatierung
def _pf(v):
    return f"{v * 1e12:.1f} pF".replace(".", ",")


def _freq(f):
    if f is None:
        return "?"
    for unit, fac in (("MHz", 1e6), ("kHz", 1e3)):
        if f >= fac:
            return f"{f / fac:.6g} {unit}".replace(".", ",")
    return f"{f:.6g} Hz".replace(".", ",")


def _gm(v):
    return (f"{v * 1e6:.2f} µA/V" if v < 1e-3 else f"{v * 1e3:.2f} mA/V").replace(".", ",")


def _volt(v):
    return f"{v:.2f} V".replace(".", ",")


# ====================================================================== Netz-Index
def _tokens(pin_name):
    return {t for t in _TOKEN_SPLIT.split(str(pin_name or "").upper()) if t}


def _as_list(v):
    return [v] if isinstance(v, str) else list(v or [])


class _Index:
    def __init__(self, model):
        self.table = model.get("potentials") or {}
        self.comps = {c["refdes"]: c for c in model.get("components") or []}
        self.pins = {}                       # refdes -> [(pin, pin_name, net)]
        self.on_net = {}                     # net -> [(refdes, pin)]
        for n in model.get("nets") or []:
            name = n.get("name")
            if not name:
                continue
            for nd in n.get("nodes") or []:
                rd = nd.get("refdes")
                if not rd:
                    continue
                self.pins.setdefault(rd, []).append((nd.get("pin"), nd.get("pin_name"), name))
                self.on_net.setdefault(name, []).append((rd, nd.get("pin")))

    def ic_net(self, ic, functions):
        """Netz des IC-Pins, dessen Name eine der Funktionen als Token trägt."""
        want = {f.upper() for f in _as_list(functions)}
        for pin, pname, net in self.pins.get(ic, []):
            if want & _tokens(pname):
                return net, pin
        return None, None

    def refs(self, net):
        return {rd for rd, _ in self.on_net.get(net, [])}

    def nets_of(self, refdes):
        return {net for _, _, net in self.pins.get(refdes, [])}

    def is_ground(self, net):
        return potentials.is_ground(net, self.table)

    def is_supply(self, net):
        return potentials.is_supply(net, self.table)

    def is_rail(self, net):
        return potentials.is_rail(net, self.table)

    def live(self, refdes):
        c = self.comps.get(refdes)
        return c is not None and not c.get("dnp")


def _classify(idx, z):
    """'active' | 'resonator' | 'crystal' aus der Topologie (Kategorie der DB geht vor)."""
    nets = [net for _, _, net in idx.pins.get(z, [])]
    if any(idx.is_supply(n) for n in nets):
        return "active"
    signal = {n for n in nets if not idx.is_ground(n)}
    grounded = [n for n in nets if idx.is_ground(n)]
    if len(nets) == 3 and len(grounded) == 1 and len(signal) == 2:
        return "resonator"
    return "crystal"


# ====================================================================== Check
def check(model, oscillators, part_data=None, levels=None, factsheet_ics=(), saved=None):
    """model: globales Netzmodell. oscillators: {ic: [Factsheet-Einträge `oscillators:`]}.
    part_data(refdes) -> {category, params} der Bauteil-DB oder None. levels: funktionale
    Spannungsebene je Netz ({netz: {v_nom}}, netlevels). factsheet_ics: Instanzen mit
    Factsheet (für den Hinweis, woran eine Prüfung scheitert). saved: Block `calculations:`
    der Projektdatei — dort gespeicherte Annahmen (z.B. C_stray) gelten auch hier.
    Liefert {"findings": [...],
    "calcs": [Rechnungen (calcengine.Instance.to_dict)]}."""
    idx = _Index(model)
    levels = levels or {}
    part_data = part_data or (lambda _rd: None)
    out, handled, calcs = [], set(), []
    for ic, specs in oscillators.items():
        if not idx.live(ic):
            continue
        for spec in specs or []:
            out += _check_oscillator(idx, ic, spec, part_data, levels, handled, calcs,
                                     saved or {})
    out += _unhandled(idx, set(oscillators) | set(factsheet_ics), handled)
    return {"findings": out, "calcs": calcs}


def _check_oscillator(idx, ic, spec, part_data, levels, handled, calcs, saved):
    n_in, pin_in = idx.ic_net(ic, spec.get("in"))
    n_out, _pin_out = idx.ic_net(ic, spec.get("out"))
    label = spec.get("label") or spec.get("id")
    found = []
    for z in sort_refs(idx.refs(n_in) | idx.refs(n_out) if n_in or n_out else set()):
        c = idx.comps.get(z) or {}
        if c.get("kind") == "OSC" and idx.live(z):
            found.append(z)
    # Quarz hinter einem Serienwiderstand am Ausgang (Rext)
    rext = None
    if n_out:
        for r in sort_refs(idx.refs(n_out)):
            if (idx.comps.get(r) or {}).get("kind") != "R" or not idx.live(r):
                continue
            for far in idx.nets_of(r) - {n_out}:
                zs = [z for z in idx.refs(far) if (idx.comps.get(z) or {}).get("kind") == "OSC"
                      and idx.live(z) and n_in in idx.nets_of(z)]
                if zs:
                    rext = (r, far)
                    found += [z for z in zs if z not in found]
    # Aktiver Oszillator hinter einem Serienwiderstand am Takteingang (Dämpfung)
    via = {}
    n_bp = idx.ic_net(ic, (spec.get("bypass") or {}).get("input"))[0]
    if n_bp:
        for r in sort_refs(idx.refs(n_bp)):
            if (idx.comps.get(r) or {}).get("kind") != "R" or not idx.live(r):
                continue
            for far in idx.nets_of(r) - {n_bp}:
                for z in sort_refs(idx.refs(far)):
                    if ((idx.comps.get(z) or {}).get("kind") == "OSC" and idx.live(z)
                            and z not in found and _classify(idx, z) == "active"):
                        found.append(z)
                        via[z] = r
    out = []
    for z in found:
        handled.add(z)
        data = part_data(z) or {}
        kind = {"oscillator": "active", "resonator": "resonator",
                "crystal": "crystal"}.get(data.get("category")) or _classify(idx, z)
        ctx = dict(ic=ic, spec=spec, label=label, z=z, data=data.get("params") or {}, part=data,
                   n_in=n_in, n_out=n_out, pin_in=pin_in, rext=rext, calcs=calcs,
                   saved=saved, via=via.get(z))
        if kind == "active":
            out += _check_active(idx, ctx, levels)
        elif kind == "resonator":
            out += _check_resonator(idx, ctx)
        else:
            out += _check_crystal(idx, ctx)
    for f in out:
        f["instance"] = ic
    return out


def _freq_of(idx, z, params):
    f = (idx.comps.get(z) or {}).get("value_si")
    if not f and params.get("frequency"):
        f = params["frequency"] * 1e3
    return f


def _freq_range(ctx, freq, lo, hi, what):
    if freq is None or lo is None or hi is None or lo <= freq <= hi:
        return []
    return [make_finding(
        CHECKER, "FEHLER",
        f"{ctx['z']} ({_freq(freq)}) am {ctx['label']} von {ctx['ic']}: {what} "
        f"{_freq(lo)}…{_freq(hi)} — liegt außerhalb.",
        confidence="hoch", main_ref=ctx["z"], refs=[ctx["z"], ctx["ic"]],
        tag=f"{ctx['spec'].get('id')}.FREQ", justification=ctx["spec"].get("justification"))]


def _db_src(ctx, param):
    """Herkunft eines Quarz-Kennwerts aus der Bauteil-DB: MPN + Parameter, damit die App
    die Fundstelle im Datenblatt nachschlagen kann (knowledge/documents.yaml)."""
    part = ctx.get("part") or {}
    return {"text": f"{ctx['z']} · Bauteil-DB", "mpn": part.get("mpn"), "param": param,
            "url": part.get("datasheet_url")}


def _caps_txt(caps, c_caps):
    """Lastkondensator(en) eines Knotens: „C73 6,8 pF“ bzw. „ohne Kondensator“."""
    return f"{', '.join(caps)} {_pf(c_caps)}" if caps else "ohne Kondensator"


def _node_loads(idx, net, allowed):
    """(Summe Lastkondensatoren gegen Masse, [Kondensatoren], [Fremdlasten]) an einem Knoten."""
    total, caps, foreign = 0.0, [], []
    for rd in sort_refs(idx.refs(net)):
        if rd in allowed or not idx.live(rd):
            continue
        c = idx.comps.get(rd) or {}
        other = idx.nets_of(rd) - {net}
        if c.get("kind") == "C" and other and all(idx.is_ground(n) for n in other):
            caps.append(rd)
            total += c.get("value_si") or 0.0
        else:
            foreign.append(rd)
    return total, caps, foreign


def _check_crystal(idx, ctx):
    ic, z, spec, p = ctx["ic"], ctx["z"], ctx["spec"], ctx["data"]
    sid = spec.get("id")
    freq = _freq_of(idx, z, p)
    out = _freq_range(ctx, freq, spec.get("freq_min"), spec.get("freq_max"),
                      "der Oszillator arbeitet mit")
    z_nets = idx.nets_of(z)
    if not (ctx["n_in"] in z_nets and (ctx["n_out"] in z_nets or ctx["rext"])):
        return out + [make_finding(
            CHECKER, "WARNUNG",
            f"{z} hängt nur an einem Pin des {ctx['label']} von {ic} — ein Quarz gehört "
            f"zwischen Ein- und Ausgang des Oszillators.",
            confidence="mittel", main_ref=z, refs=[z, ic], tag=f"{sid}.TOPOLOGY")]

    # Serienwiderstand Rext
    r_ext = 0.0
    node_out = ctx["n_out"]
    if ctx["rext"]:
        r, node_out = ctx["rext"]
        r_ext = (idx.comps.get(r) or {}).get("value_si") or 0.0
        if spec.get("series_resistor") == "forbidden":
            out.append(make_finding(
                CHECKER, "FEHLER",
                f"{r} liegt in Reihe zum Quarz {z} am {ctx['label']} von {ic} — das Datenblatt "
                f"verbietet hier einen externen Widerstand.",
                confidence="hoch", main_ref=r, refs=[r, z, ic], tag=f"{sid}.REXT",
                justification=spec.get("justification")))
        else:
            out.append(make_finding(
                CHECKER, "INFO",
                f"{r} ({r_ext:.0f} Ω) begrenzt das Drive Level von {z} am {ctx['label']}; "
                f"er zählt in gm_crit zum ESR.",
                confidence="hoch", main_ref=r, refs=[r, z], tag=f"{sid}.REXT"))

    # Lasten je Knoten
    allowed = {ic, z} | ({ctx["rext"][0]} if ctx["rext"] else set())
    c_in, caps_in, foreign_in = _node_loads(idx, ctx["n_in"], allowed)
    c_out, caps_out, foreign_out = _node_loads(idx, node_out, allowed)
    foreign = sort_refs(set(foreign_in) | set(foreign_out))
    if foreign:
        out.append(make_finding(
            CHECKER, "WARNUNG",
            f"Am Quarz {z} ({ctx['label']} von {ic}) hängen weitere Bauteile "
            f"({', '.join(foreign)}) — jede Last am Oszillatorknoten verstimmt und dämpft "
            f"den Quarz.",
            confidence="mittel", main_ref=foreign[0], refs=[z] + foreign,
            nets=[ctx["n_in"], node_out], tag=f"{sid}.FOREIGN_LOAD"))
    if caps_in and caps_out and max(c_in, c_out) > ASYMMETRY_RATIO * min(c_in, c_out):
        out.append(make_finding(
            CHECKER, "HINWEIS",
            f"Lastkondensatoren an {z} unsymmetrisch ({', '.join(caps_in)} {_pf(c_in)} / "
            f"{', '.join(caps_out)} {_pf(c_out)}) — üblich sind gleiche Werte.",
            confidence="mittel", main_ref=z, refs=[z] + caps_in + caps_out, tag=f"{sid}.ASYM"))
    elif bool(caps_in) != bool(caps_out):
        caps = caps_in or caps_out
        out.append(make_finding(
            CHECKER, "HINWEIS",
            f"An {z} hat nur ein Knoten einen Lastkondensator ({', '.join(caps)}).",
            confidence="mittel", main_ref=z, refs=[z] + caps, tag=f"{sid}.ASYM"))

    cl = p.get("load_capacitance")
    if not cl:
        return out + [make_finding(
            CHECKER, "HINWEIS",
            f"Für {z} kennt die Bauteil-DB keine Lastkapazität — Lastkondensatoren und "
            f"Anschwingen am {ctx['label']} von {ic} nicht geprüft. Bauteil anreichern.",
            confidence="hoch", main_ref=z, refs=[z], tag=f"{sid}.NO_PART_DATA")]
    cl *= 1e-12
    pc = spec.get("pin_capacitance") or {}
    c0 = p.get("shunt_capacitance")
    c0_note = ""
    if c0:
        c0 *= 1e-12
    else:
        c0 = C0_ASSUMED_LF if (freq or 0) < LF_LIMIT else C0_ASSUMED_HF
        c0_note = f" (C0 nicht in der Bauteil-DB, angenommen {_pf(c0)})"
    c1 = p.get("motional_capacitance")

    # Die Lastrechnung selbst steht EINMAL in der Vorlage xtal_load (capabilities/calc).
    pin_in, pin_out = pc.get("in"), pc.get("out")         # fehlt -> C_stray nicht berechenbar
    pin_src = {"text": f"{ic} · Factsheet {sid}", "sources": pc.get("sources") or [],
               "note": pc.get("note")}
    import calcengine                    # zieht SymPy — erst beim Rechnen, nicht beim App-Start
    inst = calcengine.Instance(
        "xtal_load", refs={"Q": z, "IC": ic, "C_in": caps_in, "C_out": caps_out},
        values={"C_L": cl, "C_pin,in": pin_in, "C_pin,out": pin_out,
                "C_1": c_in, "C_2": c_out, "C_0": c0, "C_m": c1 * 1e-15 if c1 else None},
        sources={"C_L": _db_src(ctx, "load_capacitance"),
                 "C_pin,in": pin_src, "C_pin,out": pin_src,
                 "C_1": f"{', '.join(caps_in) or 'kein Kondensator'} · Schaltplan",
                 "C_2": f"{', '.join(caps_out) or 'kein Kondensator'} · Schaltplan",
                 "C_0": (_db_src(ctx, "shunt_capacitance") if not c0_note else
                         {"text": "angenommen", "note": "C0 nicht in der Bauteil-DB — oberer "
                                                         "Rand typischer Werte"}),
                 "C_m": _db_src(ctx, "motional_capacitance")})
    _soll, annahmen, _err = inst.parse_saved(ctx["saved"].get(inst.id))
    res = inst.evaluate(annahmen)                    # Annahmen aus der Projektdatei gelten
    ctx["calcs"].append(inst.to_dict(res))
    cl_eff = res.value("C_L,eff")
    caps = caps_in + caps_out
    if cl_eff is None:                                   # Pinkapazität fehlt im Factsheet
        return out + [make_finding(
            CHECKER, "HINWEIS",
            f"Für {ic} ({ctx['label']}) nennt das Factsheet keine Pinkapazität — die "
            f"Streukapazität C_stray und damit die effektive Last von {z} sind nicht berechnet. "
            f"In der Rechnung C_stray direkt eingeben (Pin + PCB-Leitungen, typisch 2…5 pF).",
            confidence="hoch", main_ref=z, refs=[z, ic], tag=f"{sid}.NO_PIN_CAP",
            calc=inst.id)]
    stray = res.value("C_stray")
    stray_txt = ("C_stray vorgegeben in der Projektdatei" if "C_stray" in annahmen else
                 f"C_stray aus Pinkapazität {_pf(pin_in)} / {_pf(pin_out)} und PCB-Leitungen "
                 f"{_pf(res.value('C_PCB'))} je Knoten")
    basis = (f"C_L,eff = (1/C_1 + 1/C_2)⁻¹ + C_stray = {_pf(cl_eff - stray)} + "
             f"{_pf(stray)} = {_pf(cl_eff)}; Lastkondensatoren {_caps_txt(caps_in, c_in)} und "
             f"{_caps_txt(caps_out, c_out)}, {stray_txt}")

    if res.checks[0].passed:
        out.append(make_finding(
            CHECKER, OK,
            f"{z}: Prüfung der effektiven Lastkapazität bestanden (Lastkapazität des "
            f"Quarzes {_pf(cl)}) — "
            f"{basis}.",
            confidence="mittel", main_ref=z, refs=[z] + caps, tag=f"{sid}.CL", calc=inst.id,
            sources=pc.get("sources") or None))
    else:
        sug = res.suggests[0]
        if sug.value is None or sug.value <= 0.2e-12:
            advice = (f"Schon die Streukapazität allein ergibt "
                      f"{_pf(stray)} — Kondensatoren weglassen "
                      f"oder einen Quarz mit größerer Lastkapazität wählen.")
        else:
            advice = (f"Passend wären etwa {_pf(sug.value)} je Knoten "
                      f"(nächster {sug.series}-Wert {_pf(sug.snapped)}).")
        shift = "zu langsam" if cl_eff > cl else "zu schnell"
        pull = res.value("Δf/f")
        ppm = f", geschätzt {pull * 1e6:+.0f} ppm" if pull is not None else ""
        tol = p.get("frequency_tolerance")
        tol_txt = f" (Abgleichtoleranz ±{tol:g} ppm gilt nur bei {_pf(cl)})" if tol else ""
        out.append(make_finding(
            CHECKER, "WARNUNG",
            f"{z} ist für CL = {_pf(cl)} abgeglichen, die Schaltung belastet ihn aber mit "
            f"{_pf(cl_eff)} — der Takt läuft {shift}{ppm}{tol_txt}. {basis}. {advice}",
            confidence="mittel", main_ref=z, refs=[z] + caps, nets=[ctx["n_in"], node_out],
            tag=f"{sid}.CL", calc=inst.id, sources=pc.get("sources") or None,
            justification="C_L,eff = (1/C_1 + 1/C_2)^-1 + C_stray, C_stray = "
                          "½·(C_PCB + (C_pin,in + C_pin,out)/2); AN2867 §3.3"))

    out += _startup(ctx, z, sid, freq, p, r_ext, c0, c0_note, cl, cl_eff)
    return out


def _startup(ctx, z, sid, freq, p, r_ext, c0, c0_note, cl, cl_eff):
    """Anschwingsicherheit: gm_crit gegen gm_crit_max je Stufe bzw. ESR gegen esr_max."""
    spec, ic = ctx["spec"], ctx["ic"]
    esr = p.get("esr")
    if not esr or not freq:
        if spec.get("gm_crit_max") or spec.get("esr_max"):
            return [make_finding(
                CHECKER, "HINWEIS",
                f"Für {z} kennt die Bauteil-DB keinen ESR — Anschwingsicherheit am "
                f"{ctx['label']} nicht geprüft.",
                confidence="hoch", main_ref=z, refs=[z], tag=f"{sid}.NO_ESR")]
        return []
    esr_tot = esr + r_ext
    stages = spec.get("gm_crit_max") or []
    if stages:
        g = gm_crit(esr_tot, freq, c0, cl_eff)
        g_nom = gm_crit(esr_tot, freq, c0, cl)
        calc = (f"gm_crit = 4·ESR·(2πf)²·(C0+CL)² = {_gm(g)} bei ESR {esr_tot / 1e3:g} kΩ, "
                f"Last {_pf(cl_eff)}{c0_note}").replace(".", ",")
        ok = next((s for s in stages if g <= s["value"]), None)
        if ok is None:
            return [make_finding(
                CHECKER, "WARNUNG",
                f"{z} schwingt am {ctx['label']} von {ic} nicht sicher an: {calc} — "
                f"über dem Maximum aller Treiberstufen ({_gm(stages[-1]['value'])}).",
                confidence="mittel", main_ref=z, refs=[z, ic], tag=f"{sid}.GM",
                justification=spec.get("justification"))]
        if ok is stages[0]:
            return [make_finding(
                CHECKER, OK,
                f"{z} schwingt sicher an: {calc} ≤ {_gm(ok['value'])} — es genügt "
                f"die Treiberstufe {ok['stage']}.",
                confidence="mittel", main_ref=z, refs=[z, ic], tag=f"{sid}.GM")]
        nominal = ""
        if g_nom <= stages[0]["value"] < g:
            nominal = (f" Mit der richtigen Last {_pf(cl)} ({_gm(g_nom)}) reichte "
                       f"{stages[0]['stage']}.")
        return [make_finding(
            CHECKER, "HINWEIS",
            f"{z} braucht am {ctx['label']} von {ic} mindestens die Treiberstufe "
            f"{ok['stage']}: {calc} > {_gm(stages[0]['value'])} ({stages[0]['stage']})."
            f"{nominal} Stufe in der Firmware setzen.",
            confidence="mittel", main_ref=z, refs=[z, ic], tag=f"{sid}.GM",
            justification=spec.get("justification"))]
    limits = sorted(spec.get("esr_max") or [], key=lambda e: e["freq_max"])
    lim = next((e for e in limits if freq <= e["freq_max"]), None)
    if not lim:
        return []
    txt = f"ESR {esr_tot / 1e3:g} kΩ".replace(".", ",")
    if esr_tot > lim["value"]:
        return [make_finding(
            CHECKER, "WARNUNG",
            f"{z} schwingt am {ctx['label']} von {ic} nicht sicher an: {txt} über dem "
            f"Maximum {lim['value'] / 1e3:g} kΩ für {_freq(freq)}.".replace(".", ","),
            confidence="mittel", main_ref=z, refs=[z, ic], tag=f"{sid}.ESR",
            justification=spec.get("justification"))]
    return [make_finding(
        CHECKER, OK,
        f"{z} schwingt sicher an: {txt} ≤ {lim['value'] / 1e3:g} kΩ (Maximum des "
        f"{ctx['label']} für {_freq(freq)}).".replace(".", ","),
        confidence="mittel", main_ref=z, refs=[z, ic], tag=f"{sid}.ESR")]


def _check_resonator(idx, ctx):
    ic, z, spec = ctx["ic"], ctx["z"], ctx["spec"]
    sid = spec.get("id")
    freq = _freq_of(idx, z, ctx["data"])
    out = _freq_range(ctx, freq, spec.get("freq_min"), spec.get("freq_max"),
                      "der Oszillator arbeitet mit")
    _t, caps_in, _f = _node_loads(idx, ctx["n_in"], {ic, z})
    _t, caps_out, _f = _node_loads(idx, ctx["n_out"], {ic, z})
    if caps_in or caps_out:
        caps = caps_in + caps_out
        out.append(make_finding(
            CHECKER, "HINWEIS",
            f"{z} ist ein Resonator mit eingebauten Lastkondensatoren (Mittelanschluss an "
            f"Masse) — die externen {', '.join(caps)} verstimmen ihn.",
            confidence="mittel", main_ref=caps[0], refs=[z] + caps, tag=f"{sid}.RES_CAPS"))
    else:
        out.append(make_finding(
            CHECKER, OK,
            f"{z}: Resonator mit eingebauten Lastkondensatoren am {ctx['label']} von {ic}, "
            f"Mittelanschluss an Masse, keine externen Kondensatoren ({_freq(freq)}).",
            confidence="mittel", main_ref=z, refs=[z], tag=f"{sid}.RES"))
    return out


def _level(levels, net):
    return ((levels or {}).get(net) or {}).get("v_nom")


def _check_active(idx, ctx, levels):
    ic, z, spec, p = ctx["ic"], ctx["z"], ctx["spec"], ctx["data"]
    sid = spec.get("id")
    freq = _freq_of(idx, z, p)
    bypass = spec.get("bypass")
    z_nets = idx.nets_of(z)
    if not bypass:
        return [make_finding(
            CHECKER, "FEHLER",
            f"Aktiver Oszillator {z} am {ctx['label']} von {ic}: dieser Oszillator hat "
            f"laut Factsheet keinen Eingang für einen externen Takt.",
            confidence="mittel", main_ref=z, refs=[z, ic], tag=f"{sid}.BYPASS")]
    n_bp, pin_bp = idx.ic_net(ic, bypass.get("input"))
    drv = f" über {ctx['via']}" if ctx.get("via") else ""
    if ctx.get("via"):                                 # über einen Serienwiderstand
        z_nets = z_nets | {n_bp}
    if n_bp not in z_nets:
        return [make_finding(
            CHECKER, "FEHLER",
            f"Aktiver Oszillator {z} treibt nicht den Takteingang {bypass.get('input')} von "
            f"{ic} — im Bypass-Betrieb gehört der Takt an diesen Pin.",
            confidence="mittel", main_ref=z, refs=[z, ic], tag=f"{sid}.BYPASS")]
    out = _freq_range(ctx, freq, 0.0, bypass.get("freq_max"), "ein externer Takt darf haben")

    supply = sorted(n for n in z_nets if idx.is_supply(n))
    mcu_nets = [idx.ic_net(ic, f)[0] for f in _as_list(spec.get("supply"))]
    mcu_nets = [n for n in mcu_nets if n]
    v_osc = next((v for v in (_level(levels, n) for n in supply) if v), None)
    mcu = next(((n, _level(levels, n)) for n in mcu_nets if _level(levels, n)),
               (mcu_nets[0], None) if mcu_nets else (None, None))
    main_pin = {"refdes": ic, "pin": pin_bp}
    if supply and mcu[0] in supply:
        out.append(make_finding(
            CHECKER, OK,
            f"{z} ({_freq(freq)}) treibt{drv} {bypass.get('input')} von {ic} und hängt an "
            f"derselben Versorgung {mcu[0]} — Prüfung des Taktpegels bestanden.",
            confidence="hoch", main_ref=z, refs=[z, ic], nets=[n_bp, mcu[0]],
            main_pin=main_pin, tag=f"{sid}.LEVEL"))
    elif v_osc and mcu[1]:
        if abs(v_osc - mcu[1]) <= LEVEL_TOLERANCE * mcu[1]:
            out.append(make_finding(
                CHECKER, OK,
                f"{z} ({_freq(freq)}) treibt{drv} {bypass.get('input')} von {ic}: Taktpegel "
                f"{_volt(v_osc)} ({supply[0]}) entspricht der Versorgung {_volt(mcu[1])} ({mcu[0]}).",
                confidence="hoch", main_ref=z, refs=[z, ic], nets=[n_bp] + supply[:1],
                main_pin=main_pin, tag=f"{sid}.LEVEL"))
        else:
            out.append(make_finding(
                CHECKER, "WARNUNG",
                f"Taktpegel von {z} ({_volt(v_osc)}, Versorgung {supply[0]}) weicht von der "
                f"Versorgung von {ic} ({_volt(mcu[1])}, {mcu[0]}) am Takteingang "
                f"{bypass.get('input')} ab — "
                + ("Überspannung am Eingang." if v_osc > mcu[1] else
                   "der High-Pegel erreicht die Eingangsschwelle womöglich nicht."),
                confidence="mittel", main_ref=z, refs=[z, ic], nets=[n_bp] + supply[:1],
                main_pin=main_pin, tag=f"{sid}.LEVEL"))
    else:
        out.append(make_finding(
            CHECKER, "HINWEIS",
            f"Taktpegel von {z} gegen die Versorgung von {ic} nicht prüfbar — Spannung "
            f"von {supply[0] if supply else 'der Oszillatorversorgung'} bzw. "
            f"{mcu[0] or 'der MCU-Versorgung'} unbekannt.",
            confidence="hoch", main_ref=z, refs=[z, ic], main_pin=main_pin,
            tag=f"{sid}.LEVEL"))
    vmin, vmax = p.get("supply_voltage_min"), p.get("supply_voltage_max")
    if v_osc and vmin is not None and vmax is not None and not vmin <= v_osc <= vmax:
        out.append(make_finding(
            CHECKER, "WARNUNG",
            f"{z} wird mit {_volt(v_osc)} versorgt, zulässig sind {_volt(vmin)}…{_volt(vmax)}.",
            confidence="hoch", main_ref=z, refs=[z], nets=supply[:1], tag=f"{sid}.SUPPLY"))
    return out


def _unhandled(idx, with_factsheet, handled):
    """Taktgeber, die keinem Oszillator eines Factsheets zugeordnet sind."""
    out = []
    for z in sort_refs(rd for rd, c in idx.comps.items()
                       if c.get("kind") == "OSC" and not c.get("dnp") and rd not in handled):
        ics = sort_refs({rd for n in idx.nets_of(z) if not idx.is_rail(n)
                         for rd in idx.refs(n) if (idx.comps.get(rd) or {}).get("kind") == "IC"
                         and not idx.comps[rd].get("dnp")})          # unbestückt: kein Abnehmer
        if not ics:
            continue
        ic = ics[0]
        why = ("hat im Factsheet keinen Abschnitt 'oscillators:'" if ic in with_factsheet else
               "hat kein Factsheet")
        out.append(make_finding(
            CHECKER, "HINWEIS",
            f"Taktgeber {z} an {ic}: {ic} {why} — Taktbeschaltung nicht geprüft.",
            confidence="hoch", main_ref=z, refs=[z, ic], tag="NO_OSC_SPEC"))
    return out
