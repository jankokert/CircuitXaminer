"""zener_clamp_check.py - Spannungsbegrenzung mit Vorwiderstand und Z-/TVS-Diode.

Erkennt die Topologie „Quelle → Vorwiderstand R_V → Versorgung mit Z-/TVS-Diode gegen
Masse“ und bindet daran die Rechenvorlage `zener_clamp` (capabilities/calc). Gerechnet
wird ausschließlich in der Vorlage; der Checker erkennt, liefert die Werte mit Herkunft
und meldet das Urteil.

Erkennung (nur Topologie und Bauteilklassen, keine Namen):
  Diode     kind SEMI, genau zwei Netze, eines Masse (Potential-Tabelle), das andere eine
            Versorgung; Begrenzungsspannung aus der Bauteil-DB (Z-Spannung bzw. V_BR,min)
            oder dem Spannungscode im Bauteilnamen. Anode an der Versorgung -> keine Klemme.
  R_V       Widerstand zwischen dieser Versorgung und einem Netz, das selbst eine Versorgung
            ist oder nur noch genau eine aktive Quelle trägt (Reglerausgang). Pull-ups
            (Gegenseite = Signal mit mehreren Teilnehmern) fallen so heraus, ebenso eine
            Gegenseite, deren aktive Teilnehmer alle keinen Strom liefern (Pin-Typ aus dem
            Factsheet: Eingang, Open Drain; Gate/Basis eines Transistors) — der Strom muss
            durch R_V zur Diode fließen.

Kleinste und größte Eingangsspannung kommen aus dem Bereich der Spannungsebene der Quelle
(netlevels: `power.rail_voltages` bzw. Nennwert ± `v_tol_default`), als Annahme änderbar.
Der übrige Design-Intent (Laststrom, zulässiger Spannungsabfall) steht nicht im
Schaltplan: Er wird in der Rechnung eingegeben und als Annahme in `project.cix`
(`calculations:`) gespeichert; der Checker wendet ihn an. Fehlt er, meldet der Checker
das (HINWEIS) statt zu raten.
"""
import potentials
import netlevels                                    # Bereich + Herkunft der Spannungsebene
from checklib import PASSIVE_TWO_POLES, nets_by_ref, refs_by_net
from findings import OK, make_finding, sort_refs
from netname_volt import part_vcode

CHECKER = "zener_clamp_check"
TEMPLATE = "zener_clamp"

_ANODE = {"A", "ANODE"}
# Pin-Typen, die keinen Strom ins Netz liefern (Factsheet-Vokabular `pins[].pin_type`):
# Eingang, Takteingang, Open Collector/Drain, Masse, ohne Verbindung.
_NO_SOURCE = {"I", "ICLK", "OCOL", "GND", "NC", "DNC"}

# Eingaben, ohne die die Kernprüfungen (Spannungsabfall, Verlustleistung) nicht rechnen.
_REQUIRED = ("I_L", "ΔV_pass", "V_in,max", "P_tot,R")


def detect(model, clamp_voltage=None, pin_type=None):
    """[{z: [RefDes], r, net, far, src}] — je Vorwiderstand eine Begrenzung.
    clamp_voltage(refdes) -> (V, Herkunft) | None (Bauteil-DB); sonst der Spannungscode
    im Bauteilnamen. pin_type(refdes, pin_name) -> Pin-Typ (Factsheet-Vokabular) | None:
    Der Strom muss von der Gegenseite durch R_V zur Diode fließen — ein Teilnehmer der
    Gegenseite, der keinen Strom liefert (Eingang, Open Drain), ist keine Quelle."""
    pin_type = pin_type or (lambda _rd, _pin: None)
    table = model.get("potentials")
    comps = {c["refdes"]: c for c in model.get("components") or []}
    nets_of, on_net = nets_by_ref(model), refs_by_net(model)
    pin_net = {}
    for n in model.get("nets") or []:
        for nd in n.get("nodes") or []:
            pin_net.setdefault(nd.get("refdes"), []).append(
                ((nd.get("pin_name") or "").upper(), n.get("name")))

    def live(rd):
        c = comps.get(rd)
        return c is not None and not c.get("dnp")

    diodes = {}                                          # Versorgung -> [Diode]
    for rd, c in comps.items():
        if c.get("kind") != "SEMI" or not live(rd) or len(nets_of[rd]) != 2:
            continue
        sig = [n for n in nets_of[rd] if not potentials.is_ground(n, table)]
        if len(sig) != 1 or not potentials.is_supply(sig[0], table):
            continue
        if any(pn in _ANODE and n == sig[0] for pn, n in pin_net.get(rd, [])):
            continue                                     # Anode an der Versorgung: keine Klemme
        if (clamp_voltage and clamp_voltage(rd)) or part_vcode(c.get("part")) is not None:
            diodes.setdefault(sig[0], []).append(rd)

    out = []
    for net, zs in sorted(diodes.items()):
        for r in sort_refs(on_net[net]):
            c = comps.get(r) or {}
            if c.get("kind") != "R" or not live(r) or len(nets_of[r]) != 2:
                continue
            far = next(iter(nets_of[r] - {net}))
            if potentials.is_ground(far, table):
                continue
            others = [x for x in on_net[far] - {r} if live(x)]
            active = [x for x in others if (comps.get(x) or {}).get("kind") not in PASSIVE_TWO_POLES]
            feeding = [x for x in active
                       if any(n == far and pin_type(x, pn) not in _NO_SOURCE
                              for pn, n in pin_net.get(x, []))]
            if active and not feeding:
                continue                                 # nur Eingänge: R_V ist ein Pull-up
            active = feeding
            if potentials.is_supply(far, table):
                src = active[0] if len(active) == 1 else None
            elif len(others) == 1 and len(active) == 1:
                src = active[0]                          # eigener Quellknoten (Reglerausgang)
            else:
                continue                                 # Signal: Pull-up o.ä.
            out.append({"z": sort_refs(zs), "r": r, "net": net, "far": far, "src": src})
    return out


def check(model, part_value=None, clamp_voltage=None, levels=None, saved=None, pin_type=None):
    """part_value(refdes, field) -> (Wert SI, Herkunft oder None) | None: Kennwerte (Belastbarkeit des
    Widerstands, Dauerverlustleistung der Diode). clamp_voltage(refdes) -> (V, Herkunft) |
    None. levels: funktionale Spannungsebene je Netz ({netz: {v_nom}}). saved: Block
    `calculations:` der Projektdatei (Annahmen = Design-Intent). pin_type(refdes, pin_name)
    -> Pin-Typ | None (siehe detect). Liefert {"findings": [...], "calcs": [Rechnungen]}."""
    part_value = part_value or (lambda _rd, _f: None)
    levels = levels or {}
    comps = {c["refdes"]: c for c in model.get("components") or []}
    out, calcs = [], []
    for d in detect(model, clamp_voltage, pin_type):
        out += _one(d, comps, part_value, clamp_voltage, levels, saved or {}, calcs)
    return {"findings": out, "calcs": calcs}


def _vz(z, comps, clamp_voltage):
    """(V_Z, Herkunft) der Diode: Bauteil-DB vor Spannungscode im Namen."""
    got = clamp_voltage(z) if clamp_voltage else None
    if got:
        return got
    v = part_vcode((comps.get(z) or {}).get("part"))
    return v, None


def _one(d, comps, part_value, clamp_voltage, levels, saved, calcs):
    r, zs, net = d["r"], d["z"], d["net"]
    vzs = [(_vz(z, comps, clamp_voltage), z) for z in zs]
    (vz, vz_src), z_min = min(vzs, key=lambda x: float("inf") if x[0][0] is None else x[0][0])
    values = {"R_V": (comps.get(r) or {}).get("value_si"), "V_Z": vz}
    sources = {"R_V": f"{r} · Schaltplan"}
    if vz_src:
        sources["V_Z"] = vz_src
    # Grenzfälle der Eingangsspannung aus dem Bereich der Spannungsebene (erklärt oder
    # Nennwert ± v_tol_default); ohne Bereich zählt der Nennwert als kleinste Spannung.
    guess = False                                        # Eingangsspannung nur vorgeschlagen
    for n in (d["far"], net):                            # Quelle vor der Begrenzung zuerst
        a = levels.get(n) or {}
        lo = a.get("v_min") if a.get("v_min") is not None else a.get("v_nom")
        if lo is None:
            continue
        values["V_in,min"] = lo
        sources["V_in,min"] = netlevels.source_text(n, a, "min" if a.get("v_min") is not None
                                                    else None)
        if a.get("v_max") is not None:
            values["V_in,max"] = a["v_max"]
            sources["V_in,max"] = netlevels.source_text(n, a, "max")
        guess = netlevels.proposed(a)
        break
    for name, rd, field in (("P_tot,R", r, "power_rating"), ("P_tot,Z", z_min, "power_max")):
        got = part_value(rd, field)
        if got:
            values[name] = got[0]
            if got[1]:
                sources[name] = got[1]
    refs = {"R": r, "Z": zs}
    if d["src"]:
        refs["SRC"] = d["src"]
    import calcengine                    # zieht SymPy — erst beim Rechnen, nicht beim App-Start
    inst = calcengine.Instance(TEMPLATE, refs=refs, values=values, sources=sources)
    _soll, annahmen, _err = inst.parse_saved(saved.get(inst.id))
    res = inst.evaluate(annahmen)                        # Design-Intent aus der Projektdatei
    calcs.append(inst.to_dict(res))

    all_refs = [r] + zs + ([d["src"]] if d["src"] else [])
    src_txt = f" hinter {d['src']}" if d["src"] else ""
    sid = f"{TEMPLATE}@{r}"
    q = res.quantities
    guess = guess and not (q["V_in,min"].overridden or q["V_in,max"].overridden)
    out = [make_finding(
        CHECKER, "INFO",
        f"Spannungsbegrenzung erkannt: {r} ({q['R_V'].display}){src_txt} speist {net}, "
        f"{', '.join(zs)} begrenzt auf {q['V_Z'].display}.",
        confidence="mittel", main_ref=r, refs=all_refs, nets=[d["far"], net],
        tag=f"{sid}.DETECT", calc=inst.id)]

    missing = [n for n in _REQUIRED if q[n].value is None]
    if missing:
        out.append(make_finding(
            CHECKER, "HINWEIS",
            f"Begrenzung {r}, {', '.join(zs)} an {net} nicht vollständig berechenbar — ohne "
            f"Wert: {', '.join(missing)}. In der Rechnung eingeben und als Soll übernehmen "
            f"(Bauteilwerte besser in der Bauteil-DB ergänzen).",
            confidence="hoch", main_ref=r, refs=[r] + zs, tag=f"{sid}.MISSING", calc=inst.id))

    for c in res.checks:
        if c.passed is None:
            continue
        lbl = c.check.label
        if c.passed:
            out.append(make_finding(
                CHECKER, OK, f"{r}, {', '.join(zs)}: {lbl} bestanden — {_basis(lbl, q)}.",
                confidence="mittel", main_ref=r, refs=[r] + zs, tag=f"{sid}.{_tag(lbl)}",
                calc=inst.id))
        else:
            out.append(make_finding(
                CHECKER, netlevels.capped(c.check.level, guess),
                f"{r}, {', '.join(zs)}: {lbl} nicht bestanden — {_basis(lbl, q)}."
                + (" Eingangsspannung vorgeschlagen, nicht bestätigt." if guess else ""),
                confidence="mittel", main_ref=r, refs=[r] + zs, nets=[net],
                tag=f"{sid}.{_tag(lbl)}", calc=inst.id))
    return out


# Begründung je Prüfung: die Werte, auf denen das Urteil beruht.
_BASIS = {
    "Prüfung des Spannungsabfalls": "ΔV_R = I_L · R_V = {I_L} · {R_V} = {ΔV_R}, "
                                    "zulässig {ΔV_pass}",
    "Prüfung der Klemmspannung an der Last": "V_C = {V_C}, zulässig {V_L,max}",
    "Prüfung der Verlustleistung des Vorwiderstands":
        "P_R = (V_in,max − V_Z)²/R_V = ({V_in,max} − {V_Z})²/{R_V} = {P_R}, "
        "Nennbelastbarkeit {P_tot,R} (Ausnutzung {k_P})",
    "Prüfung der Verlustleistung der Z-Diode":
        "P_Z = V_C · I_Z,max = {V_C} · {I_Z,max} = {P_Z}, Verlustleistung {P_tot,Z} "
        "(Ausnutzung {k_P})",
}


def _basis(label, q):
    txt = _BASIS.get(label, "")
    for name, r in q.items():
        txt = txt.replace("{" + name + "}", r.display)
    return txt


def _tag(label):
    return {"Prüfung des Spannungsabfalls": "DROP",
            "Prüfung der Klemmspannung an der Last": "V_CLAMP",
            "Prüfung der Verlustleistung des Vorwiderstands": "P_R",
            "Prüfung der Verlustleistung der Z-Diode": "P_Z"}.get(label, "CHECK")
