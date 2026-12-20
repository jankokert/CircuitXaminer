"""
calc_soll_check.py - Soll aus Rechnungen (project.cix `calculations:`) gegen den Schaltplan.

Im Dock „Rechnung“ übernimmt der Entwickler freie Eingaben als Soll; die App schreibt sie
nach `calculations.<vorlage@RefDes>` (soll: Bauteilwerte, annahmen: Annahmen und direkt
vorgegebene Rechengrößen). CircuitXaminer schreibt nie ins CAD — dieser Prüfschritt macht
daraus eine Änderungsliste:

  Bauteilwert ≠ Soll   -> HINWEIS je Bauteil („C73: Soll 2,2 pF, Schaltplan 6,8 pF“)
  Bauteilwert = Soll   -> Bestätigung (OK): das CAD ist nachgezogen
  Eintrag ohne Rechnung (Bauteil umbenannt/entfernt) oder unlesbar -> HINWEIS

Annahmen erzeugen keine Befunde; sie gehen in die Rechnung des jeweiligen Checkers ein.
Reine Funktion `check(calcs, saved)`; den Kontext liest der Adapter in checker_registry.

Angelegte Rechnungen: Hat der Anwender eine Vorlage selbst an Bauteile gebunden
(„Rechnung anlegen …“, Block `calculations.<vorlage@RefDes>.refs: {Rolle: [RefDes]}`),
baut `bind_saved` sie vor der Soll-Prüfung nach — Bauteilwerte aus dem Schaltplan,
Datenblattwerte (`given`) aus den Annahmen des Blocks — und meldet ihre Prüfungen.
Erkennt ein Prüfschritt dieselbe Kennung, gilt die erkannte Rechnung (HINWEIS).
"""
from findings import OK, make_finding

CHECKER = "calc_soll_check"


def bind_instance(cid, block, comps):
    """Angelegte Bindung -> (calcengine.Instance | None, Fehlertexte). comps: {RefDes:
    Bauteil-Dict mit value_si}. Ein Bauteilwert kommt nur aus GENAU einem Bauteil der Rolle."""
    import calcengine                    # zieht SymPy — erst beim Prüfen, nicht beim App-Start
    tid, _, main = cid.partition("@")
    refs = {r: ([rds] if isinstance(rds, str) else list(rds or []))
            for r, rds in ((block or {}).get("refs") or {}).items()}
    errors = [f"{rd} nicht im Schaltplan" for rds in refs.values() for rd in rds
              if rd not in comps]
    try:
        inst = calcengine.Instance(tid, refs=refs, manual=True)
    except KeyError as e:
        return None, [str(e)]
    if inst.id != cid:
        return None, [f"Kennung passt nicht zur Bindung (Hauptrolle → {inst.id})"]
    for name, q in inst.spec.sheet.quantities.items():
        rds = refs.get(q.role) if q.kind == "part" else None
        if rds and len(rds) == 1 and (comps.get(rds[0]) or {}).get("value_si") is not None:
            inst.values[name] = comps[rds[0]]["value_si"]
            inst.sources[name] = f"{rds[0]} · Schaltplan"
    return inst, errors


def bind_saved(saved, comps, detected=()):
    """Alle angelegten Bindungen des Blocks `calculations:` nachbauen.
    detected: Kennungen, die Prüfschritte schon erzeugt haben.
    -> (Rechnungen als to_dict, Finding-Dicts)."""
    calcs, out = [], []
    for cid, block in (saved or {}).items():
        if not isinstance(block, dict) or not block.get("refs"):
            continue
        main = cid.partition("@")[2] or None
        if cid in detected:
            out.append(make_finding(
                CHECKER, "HINWEIS",
                f"Die Rechnung {cid} ist angelegt, wird aber auch erkannt — es gilt die "
                f"erkannte Bindung; „refs“ im Block kann entfallen.",
                confidence="hoch", main_ref=main, tag=f"{cid}.DOUBLE", calc=cid))
            continue
        inst, errors = bind_instance(cid, block, comps)
        for err in errors:
            out.append(make_finding(CHECKER, "HINWEIS", f"Angelegte Rechnung {cid}: {err}.",
                                    confidence="hoch", main_ref=main, tag=f"{cid}.BIND",
                                    calc=cid if inst else None))
        if inst is None:
            continue
        _soll, annahmen, _err = inst.parse_saved(block)
        res = inst.evaluate(annahmen)
        calcs.append(inst.to_dict(res))
        title = inst.spec.title
        for i, c in enumerate(res.checks):
            if c.passed is None:
                continue
            out.append(make_finding(
                CHECKER, OK if c.passed else c.check.level,
                f"{title} ({cid}): {c.check.label} "
                f"{'bestanden' if c.passed else 'nicht bestanden'}.",
                confidence="mittel", main_ref=main, refs=inst.all_refs(),
                tag=f"{cid}.CHECK{i}", calc=cid))
    return calcs, out


def check(calcs, saved):
    """calcs: Rechnungen des Laufs (calcengine.Instance.to_dict); saved: Block
    `calculations:` aus project.cix. Liefert Finding-Dicts."""
    import calcengine, calcunits         # ziehen SymPy — erst beim Prüfen, nicht beim App-Start
    by_id = {c["id"]: c for c in calcs or ()}
    out = []
    for cid, block in (saved or {}).items():
        c = by_id.get(cid)
        if c is None:
            out.append(make_finding(
                CHECKER, "HINWEIS",
                f"Die Projektdatei enthält ein Soll für die Rechnung {cid}, die es in diesem "
                f"Lauf nicht gibt (Bauteil umbenannt oder entfernt?). Eintrag prüfen oder in "
                f"der Rechnung löschen.", confidence="hoch", tag=f"{cid}.STALE"))
            continue
        try:
            inst = calcengine.Instance.from_dict(c)
        except Exception as e:                       # Vorlage geändert/fehlt -> melden
            out.append(make_finding(CHECKER, "HINWEIS", f"Rechnung {cid} nicht ladbar: {e}",
                                    confidence="hoch", tag=f"{cid}.LOAD"))
            continue
        soll, _annahmen, errors = inst.parse_saved(block)
        main = c["id"].partition("@")[2] or None
        for err in errors:
            out.append(make_finding(
                CHECKER, "HINWEIS", f"Soll der Rechnung {cid}: {err}.",
                confidence="hoch", main_ref=main, tag=f"{cid}.INVALID", calc=cid))
        for name, v in soll.items():
            q = inst.spec.sheet.quantities[name]
            refs = inst.refs_of(name)
            actual = (c.get("values") or {}).get(name)
            who = ", ".join(refs) or name
            if calcengine.same(v, actual):
                out.append(make_finding(
                    CHECKER, OK,
                    f"{who}: Schaltplan entspricht dem Soll {calcunits.fmt(v, q.unit)} "
                    f"(Rechnung „{inst.spec.title}“).",
                    confidence="hoch", main_ref=refs[0] if refs else main, refs=refs,
                    tag=f"{cid}.{q.ident}", calc=cid))
            else:
                out.append(make_finding(
                    CHECKER, "HINWEIS",
                    f"{who}: Soll {calcunits.fmt(v, q.unit)}, Schaltplan "
                    f"{calcunits.fmt(actual, q.unit)} (Rechnung „{inst.spec.title}“, {cid}) — "
                    f"im CAD ändern.",
                    confidence="hoch", main_ref=refs[0] if refs else main, refs=refs,
                    tag=f"{cid}.{q.ident}", calc=cid))
    return out
