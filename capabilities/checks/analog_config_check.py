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
                 `role` = Rolle der Vorlage, deren Bauteilwert (part) es liefert
  - given      : {Größe: Wert} – gerätespezifische Datenblattwerte der Vorlage (Zahl in der
                 Einheit der Größe oder Text mit Einheit, „71657 kΩ“)
  - sources    : Fundstellen dieser Werte (Zitat aus knowledge/documents.yaml)

Das Soll (Design-Intent, z. B. f_SW,soll) ist eine Annahme der Rechnung: eingegeben im Dock
„Rechnung“, gespeichert in project.cix `calculations.<vorlage>@<IC>`, angewandt hier.
Kennung der Rechnung: <vorlage>@<IC>.
"""
from checklib import passive_at_pin
from findings import make_finding, OK

CHECKER = "analog_config_check"

# Fundstellen-Schlüssel (Factsheet `at:`) -> Kurzform im Herkunftstext
_AT = {"equation": "Gl.", "table": "Tab.", "figure": "Abb.", "section": "Abschn.",
       "page": "S."}


def _source_text(ic, sources):
    """Herkunft der Factsheet-Werte: „N10 · Factsheet (Datenblatt Gl. 5, S. 13)“."""
    cites = []
    for s in sources or ():
        at = ", ".join(f"{_AT.get(k, k)} {v}" for k, v in (s.get("at") or {}).items())
        cites.append(" ".join(x for x in (s.get("cite"), at) if x))
    return f"{ic} · Factsheet" + (f" ({'; '.join(cites)})" if cites else "")


def _given_si(q, raw):
    """Factsheet-Wert einer Größe -> SI (Zahl = in der Einheit der Größe)."""
    import calcunits
    if isinstance(raw, (int, float)):
        return calcunits.to_si(raw, q.unit)
    return calcunits.parse(str(raw), q.unit)


def check(fs, l1, ic, saved=None):
    """analog_config-Einträge einer IC-Instanz: Passiv erkennen, Rechnung binden.
    saved: Block `calculations:` der Projektdatei. -> {"findings": [...], "calcs": [...]}."""
    out, calcs = [], []
    for entry in fs.get("analog_config") or []:
        out += _one(entry, l1, ic, saved or {}, calcs)
    return {"findings": out, "calcs": calcs}


def _one(entry, l1, ic, saved, calcs):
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
    sid = f"{tid}@{ic}"
    part_q = next((q for q in sh.quantities.values()
                   if q.kind == "part" and q.role == spec.get("role")), None)
    if part_q is None:
        return [make_finding(CHECKER, "WARNUNG",
                             f"{ic}: analog_config — Vorlage {tid} hat keinen Bauteilwert der "
                             f"Rolle {spec.get('role')!r}.", main_ref=ic, refs=[ic],
                             tag=f"{sid}.TEMPLATE")]

    hits, ball, pin_net = passive_at_pin(l1, ic, spec)
    main_pin = {"refdes": ic, "pin": ball} if ball else None
    what = f"{spec.get('kind', 'R')} an {ic}.{spec.get('pin')} (gegen {spec.get('to', 'GND')})"
    if not hits:
        return [make_finding(CHECKER, "WARNUNG",
                             f"{tpl.title}: kein {what} gefunden — nicht gesetzt bzw. nicht "
                             f"prüfbar.", main_ref=ic, main_pin=main_pin, refs=[ic],
                             tag=f"{sid}.MISSING")]
    if len(hits) > 1:
        rds = [rd for rd, _v in hits]
        return [make_finding(CHECKER, "WARNUNG",
                             f"{tpl.title}: mehrere {what} ({', '.join(rds)}) — eindeutige "
                             f"Beschaltung nötig.", main_ref=ic, main_pin=main_pin,
                             refs=[ic] + rds, tag=f"{sid}.AMBIGUOUS")]
    rd, value_si = hits[0]

    src = _source_text(ic, entry.get("sources"))
    values, sources = {part_q.name: value_si}, {part_q.name: f"{rd} · Schaltplan"}
    for name, raw in (entry.get("given") or {}).items():
        q = sh.quantities.get(name)
        v = _given_si(q, raw) if q is not None and q.kind == "given" else None
        if v is None:
            out.append(make_finding(CHECKER, "WARNUNG",
                                    f"{ic}: analog_config — given.{name} = {raw!r} passt zu "
                                    f"keiner Datenblatt-Größe der Vorlage {tid}.",
                                    main_ref=ic, refs=[ic], tag=f"{sid}.GIVEN"))
            continue
        values[name], sources[name] = v, src
    inst = calcengine.Instance(tid, refs={"IC": ic, spec.get("role"): rd},
                               values=values, sources=sources)
    _soll, annahmen, _err = inst.parse_saved(saved.get(inst.id))
    res = inst.evaluate(annahmen)
    calcs.append(inst.to_dict(res))

    refs, nets = [ic, rd], [pin_net] if pin_net else []
    q = res.quantities
    result = next((r for r in q.values() if r.q.kind == "eq"), None)
    got = f"{result.q.name} = {result.display} aus " if result else ""
    out.append(make_finding(CHECKER, "INFO",
                            f"{tpl.title}: {got}{rd} = {q[part_q.name].display}.",
                            confidence="hoch", main_ref=ic, main_pin=main_pin, refs=refs,
                            nets=nets, tag=f"{sid}.DETECT", calc=inst.id))
    missing = [r.q.name for r in q.values()
               if r.q.kind == "assume" and r.value is None]
    if missing:
        out.append(make_finding(CHECKER, "WARNUNG",
                                f"{tpl.title} an {ic}: ohne {', '.join(missing)} nicht gegen "
                                f"das Soll prüfbar — in der Rechnung eingeben und als Soll "
                                f"übernehmen.", confidence="hoch", main_ref=ic,
                                main_pin=main_pin, refs=refs, nets=nets, tag=f"{sid}.SOLL",
                                calc=inst.id))
    hint = _suggestion(res, sh)
    for i, c in enumerate(res.checks):
        if c.passed is None:
            continue
        lvl = OK if c.passed else c.check.level
        state = "bestanden" if c.passed else "nicht bestanden"
        out.append(make_finding(CHECKER, lvl, f"{ic}, {rd}: {c.check.label} {state} — "
                                f"{got}{rd} = {q[part_q.name].display}."
                                f"{'' if c.passed else hint}",
                                confidence="hoch", main_ref=ic, main_pin=main_pin,
                                refs=[rd] if c.passed else refs, nets=nets,
                                tag=f"{sid}.CHECK{i}", calc=inst.id))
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
