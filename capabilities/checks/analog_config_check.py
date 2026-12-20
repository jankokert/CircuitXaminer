"""
analog_config_check.py - Analoge Konfiguration: ein Passiv stellt über eine Datenblatt-
Beziehung einen Betriebsparameter eines ICs ein (KEIN Betriebsmodus, KEIN Regel-Teiler).

Rolle „Analog“: ein externer Widerstand/Kondensator stellt einen stufenlosen Parameter ein —
z. B. R_T → Schaltfrequenz f_SW eines DC/DC-Wandlers, PROG-Widerstand → Ladestrom. Der
Checker ERKENNT nur (welches Passiv liegt am Pin) und bindet daran eine Rechenvorlage aus
`capabilities/calc/calctemplates/`; gerechnet und geurteilt wird ausschließlich dort.

Datengetrieben aus dem Factsheet-Abschnitt `analog_config:` (je Eintrag eine Rechnung):
  - calc       : Kennung der Rechenvorlage (z. B. rt_freq_powerlaw)
  - component  : {kind, pin, to, role} – welches Passiv, an welchem Pin, gegen welches Netz;
                 `role` = Rolle der Vorlage, deren Bauteilwert (part) es liefert.
                 `kind: divider` = Spannungsteiler am Pin (Abgriff = Pin, z. B. EN/UVLO):
                 den Teiler sucht NICHT dieser Checker, er nimmt ihn aus den Erkennungen von
                 voltage_divider_check (Rollen R_top/R_bot, Kennung am oberen Widerstand)
  - given      : {Größe: Wert} – gerätespezifische Datenblattwerte der Vorlage (Zahl in der
                 Einheit der Größe oder Text mit Einheit, „71657 kΩ“); mit eigener Fundstelle
                 als {value: …, sources: [{cite, at}]}
  - sources    : Fundstelle der Werte ohne eigene (Zitat aus knowledge/documents.yaml)
Je Wert geht genau EINE Fundstelle an die Rechnung (die erste der eigenen, sonst die erste
des Eintrags) — im Dock „Rechnung“ anklickbar.

Das Soll (Design-Intent, z. B. f_SW,soll) ist eine Annahme der Rechnung: eingegeben im Dock
„Rechnung“, gespeichert in project.cix `calculations.<Kennung>`, angewandt hier.
Kennung der Rechnung: <vorlage>@<RefDes der Hauptrolle> (Einzel-Passiv: der IC; Teiler: der
obere Widerstand).
"""
from checklib import make_normalizer, passive_at_pin, pins_named
from findings import sort_refs
from findings import make_finding, OK

CHECKER = "analog_config_check"

def _given_source(ic, raw, entry_sources):
    """Herkunft eines Factsheet-Werts für die Rechnung: Kurzform + genau eine Fundstelle
    ({text, sources}, aufgelöst von bibliography.calc_source). Eigene `sources` am Wert gehen
    vor (auch leer = ohne Fundstelle), sonst die des Eintrags."""
    own = raw.get("sources") if isinstance(raw, dict) else None
    cites = [s for s in (entry_sources if own is None else own) or () if isinstance(s, dict)]
    return {"text": f"{ic} · Factsheet", "sources": cites[:1]}


def _given_si(q, raw):
    """Factsheet-Wert einer Größe -> SI (Zahl = in der Einheit der Größe)."""
    import calcunits
    if isinstance(raw, dict):
        raw = raw.get("value")
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return calcunits.to_si(raw, q.unit)
    return calcunits.parse(str(raw), q.unit)


def check(fs, l1, ic, saved=None, detections=()):
    """analog_config-Einträge einer IC-Instanz: Passiv erkennen, Rechnung binden.
    saved: Block `calculations:` der Projektdatei; detections: Teiler-Erkennungen von
    voltage_divider_check (für `kind: divider`). -> {"findings": [...], "calcs": [...]}."""
    out, calcs = [], []
    for entry in fs.get("analog_config") or []:
        out += _one(entry, l1, ic, saved or {}, calcs, detections or (), make_normalizer(fs))
    return {"findings": out, "calcs": calcs}


def divider_pins(fs, ic):
    """{(IC, Pin-Name)} der Teiler-Einträge — dort bindet voltage_divider_check keinen Abgriff."""
    return {(ic, str((e.get("component") or {}).get("pin") or "").upper())
            for e in fs.get("analog_config") or []
            if ((e.get("component") or {}).get("kind") or "").lower() == "divider"}


def _locate_passive(sh, spec, l1, ic, norm=None):
    """Einzel-Passiv am Pin -> (refs, values, sources, beteiligte RefDes, Pin, Netz, Fehler)."""
    part_q = next((q for q in sh.quantities.values()
                   if q.kind == "part" and q.role == spec.get("role")), None)
    if part_q is None:
        return None, None, None, None, None, None, (
            "TEMPLATE", f"Vorlage {sh.spec.id} hat keinen Bauteilwert der Rolle "
                        f"{spec.get('role')!r}")
    hits, ball, pin_net = passive_at_pin(l1, ic, spec, norm)
    to = spec.get('to', 'GND')
    to = f"Pin {to.get('pin')}" if isinstance(to, dict) else to
    what = f"{spec.get('kind', 'R')} an {ic}.{spec.get('pin')} (gegen {to})"
    if not hits:
        return None, None, None, None, ball, pin_net, (
            "MISSING", f"kein {what} gefunden — nicht gesetzt bzw. nicht prüfbar")
    if len(hits) > 1:
        rds = [rd for rd, _v in hits]
        return None, None, None, rds, ball, pin_net, (
            "AMBIGUOUS", f"mehrere {what} ({', '.join(rds)}) — eindeutige Beschaltung nötig")
    rd, value_si = hits[0]
    return ({"IC": ic, spec.get("role"): rd}, {part_q.name: value_si},
            {part_q.name: f"{rd} · Schaltplan"}, [rd], ball, pin_net, None)


def _locate_divider(sh, spec, l1, ic, detections):
    """Teiler am Pin (aus den Erkennungen) -> wie _locate_passive."""
    pins = pins_named(l1, ic, spec.get("pin") or "")
    pin_net, ball = pins[0] if pins else (None, None)
    det = next((d for d in detections
                if d.get("ic") == ic and pin_net and d.get("mid") == pin_net), None)
    if det is None:
        return None, None, None, None, ball, pin_net, (
            "MISSING", f"kein Spannungsteiler an {ic}.{spec.get('pin')} erkannt — nicht "
                       f"gesetzt bzw. nicht prüfbar")
    top, bot = sort_refs(det["rtop_refs"]), sort_refs(det["rbot_refs"])
    chain = " (Ersatzwert)" if len(top) > 1 or len(bot) > 1 else ""
    values = {"R_1": det["rtop"], "R_2": det["rbot"]}
    sources = {"R_1": f"{', '.join(top)} · Schaltplan{chain}",
               "R_2": f"{', '.join(bot)} · Schaltplan{chain}"}
    if det.get("vin") is not None and "V_in" in sh.quantities:
        values["V_in"] = det["vin"]
        sources["V_in"] = det["vin_src"]
    return ({"R_top": top, "R_bot": bot, "IC": ic}, values, sources, top + bot, ball,
            pin_net, None)


def _one(entry, l1, ic, saved, calcs, detections, norm=None):
    import calcengine, calcsheet         # ziehen SymPy — erst beim Rechnen, nicht beim App-Start
    tid = entry.get("calc")
    spec = entry.get("component") or {}
    out = []
    try:
        tpl = calcsheet.template(tid)
    except KeyError as e:
        return [make_finding(CHECKER, "WARNUNG", f"{ic}: analog_config — {e}.", main_ref=ic,
                             refs=[ic], tag=f"{tid}@{ic}.TEMPLATE")]
    sh = tpl.sheet
    divider = (spec.get("kind") or "").lower() == "divider"
    refs_by_role, values, sources, parts, ball, pin_net, err = (
        _locate_divider(sh, spec, l1, ic, detections) if divider
        else _locate_passive(sh, spec, l1, ic, norm))
    main_pin = {"refdes": ic, "pin": ball} if ball else None
    if err:
        tag, text = err
        return [make_finding(CHECKER, "WARNUNG",
                             f"{tpl.title}: {text}." if tag != "TEMPLATE"
                             else f"{ic}: analog_config — {text}.",
                             main_ref=ic, main_pin=main_pin, refs=[ic] + list(parts or []),
                             tag=f"{tid}@{ic}.{tag}")]

    for name, raw in (entry.get("given") or {}).items():
        q = sh.quantities.get(name)
        v = _given_si(q, raw) if q is not None and q.kind == "given" else None
        if v is None:
            out.append(make_finding(CHECKER, "WARNUNG",
                                    f"{ic}: analog_config — given.{name} = {raw!r} passt zu "
                                    f"keiner Datenblatt-Größe der Vorlage {tid}.",
                                    main_ref=ic, refs=[ic], tag=f"{tid}@{ic}.GIVEN"))
            continue
        values[name] = v
        sources[name] = _given_source(ic, raw, entry.get("sources"))
    inst = calcengine.Instance(tid, refs=refs_by_role, values=values, sources=sources)
    sid = inst.id
    _soll, annahmen, _err = inst.parse_saved(saved.get(sid))
    res = inst.evaluate(annahmen)
    calcs.append(inst.to_dict(res))

    refs, nets = [ic] + parts, [pin_net] if pin_net else []
    q = res.quantities
    part_names = [n for n, r in q.items() if r.q.kind == "part"]
    bound = ", ".join(f"{', '.join(inst.refs.get(q[n].q.role) or [])} = {q[n].display}"
                      for n in part_names)
    # Ergebnis = Hauptergebnis der Vorlage (`result`), sonst die erste berechnete Größe
    result = (q.get(tpl.result) if tpl.result
              else next((r for r in q.values() if r.q.kind == "eq"), None))
    got = f"{result.q.name} = {result.display} aus " if result else ""
    out.append(make_finding(CHECKER, "INFO", f"{tpl.title}: {got}{bound}.",
                            confidence="hoch", main_ref=ic, main_pin=main_pin, refs=refs,
                            nets=nets, tag=f"{sid}.DETECT", calc=sid))
    # Nur Annahmen, von denen eine Prüfung abhängt (V_in für den Querstrom ist kein Soll)
    checked = set().union(*(calcengine.expand_inputs(sh, c.cond).free_symbols
                            for c in sh.checks)) if sh.checks else set()
    missing = [r.q.name for r in q.values()
               if r.q.kind == "assume" and r.value is None and r.q.symbol in checked]
    if missing:
        out.append(make_finding(CHECKER, "WARNUNG",
                                f"{tpl.title} an {ic}: ohne {', '.join(missing)} nicht gegen "
                                f"das Soll prüfbar — in der Rechnung eingeben und als Soll "
                                f"übernehmen.", confidence="hoch", main_ref=ic,
                                main_pin=main_pin, refs=refs, nets=nets, tag=f"{sid}.SOLL",
                                calc=sid))
    hint = _suggestion(res, sh)
    who = ", ".join(parts)
    for i, c in enumerate(res.checks):
        if c.passed is None:
            continue
        lvl = OK if c.passed else c.check.level
        state = "bestanden" if c.passed else "nicht bestanden"
        out.append(make_finding(CHECKER, lvl, f"{ic}, {who}: {c.check.label} {state} — "
                                f"{got}{bound}."
                                f"{'' if c.passed else hint}",
                                confidence="hoch", main_ref=ic, main_pin=main_pin,
                                refs=parts if c.passed else refs, nets=nets,
                                tag=f"{sid}.CHECK{i}", calc=sid))
    return out


def _suggestion(res, sh):
    """Dimensionierung der Rechnung als Satz (für nicht bestandene Prüfungen)."""
    import calcunits
    for s in res.suggests:
        if s.value is None:
            continue
        q = sh.q(s.suggest.var)
        snap = f" (nächster {s.series}: {calcunits.fmt(s.snapped, q.unit)})" if s.series else ""
        return f" {s.suggest.label or 'Vorschlag'}: {q.name} ≈ {calcunits.fmt(s.value, q.unit)}{snap}."
    return ""
