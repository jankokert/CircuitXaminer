"""
report_md.py - Der Markdown-Report eines Prüflaufs (`reports/<Projekt>_report.md`).

Schlank: Kopf (Quellen, Datenquellen-Gate, Blätter), Bilanz und je Checker die offenen
Befunde, gruppiert nach Haupt-Bauteil. Die Abschnittsfolge kommt aus der Checker-Liste
(`checker_registry.report_sections`) — ein neuer Checker erscheint hier ohne Änderung.
Detail-Sichten (Domänen, Barrieren, ΣC, Spannungsebenen, Teiler) stehen im Navigator der
App, das Bestätigte im Nachweis (`nachweis_md.py`), maschinenlesbar alles in
`<Projekt>_findings.json`.
"""
import os
import datetime

from refsort import refdes_key
from findings import level_label

SEV_ORDER = {"FEHLER": 0, "WARNUNG": 1, "HINWEIS": 2, "INFO": 3}


def _emit_grouped(L, findings):
    """Befunde nach Haupt-RefDes gruppiert (schlimmster Grad zuerst, dann RefDes; in der
    Gruppe nach Schweregrad). Ein Netz, das nicht schon die Gruppe ist, steht dabei."""
    groups = {}
    for f in findings:
        groups.setdefault(f.get("main_ref") or "—", []).append(f)

    def _worst(fs):
        return min(SEV_ORDER.get(f["level"], 9) for f in fs)
    for ref in sorted(groups, key=lambda r: (_worst(groups[r]), refdes_key(r))):
        L.append(f"**{ref}**")
        for f in sorted(groups[ref], key=lambda x: SEV_ORDER.get(x["level"], 9)):
            net = f.get("main_net")
            loc = f" _(Netz {net})_" if net and net != ref else ""
            L.append(f"- `[{level_label(f['level'])}/{f.get('confidence') or '—'}]`{loc} {f['msg']}")
        L.append("")


def _gate_lines(gate):
    st = gate.get("status")
    if st == "sch":                                   # CAD-Original: Attribute aus dem Schaltplan selbst
        var = (f"Variante {gate['variant']}: {gate.get('n_dnp', 0)} Bauteile unbestückt"
               if gate.get("variant") else "keine Varianten")
        out = [f"- Datenquellen: **{gate['source']}-Schaltplan** ({var}, "
               f"{gate.get('n_tp', 0)} Testpunkt-"
               f"RefDes, {gate.get('n_ex', 0)} Ex-Attribute)"]
    else:
        label = {"ok": "OK", "warn": "WARNUNG", "no_report": "kein Report"}.get(st, st)
        detail = (f", Report rev{gate.get('report_rev')}, {gate.get('n_ex', 0)} Ex-Attribute + "
                  f"{gate.get('n_tp', 0)} Testpunkt-RefDes übernommen"
                  if st != "no_report" else ", kein Attribut-Report")
        out = [f"- Datenquellen (EDF/Report-Gate): **{label}** (EDF rev{gate.get('edf_rev')}{detail})"]
    if gate.get("new_instances"):                     # in diesem Lauf neu angelegt
        out.append("  - Neu konfiguriert (Factsheet erkannt): " + ", ".join(
            f"{n['refdes']} ({n['part']})" for n in gate["new_instances"]))
    if gate.get("ex_marking"):                        # zweite Ex-Quelle: die Zeichnung
        m = gate["ex_marking"]
        out.append(f"  - Grafische Ex-Kennzeichnung ({m['label']}): {m['n_circles']} "
                   f"Markierungen, {m['n_marked']} Bauteile; {m['n_filled']} davon allein "
                   f"aus der Zeichnung als Ex geführt (kein/leeres Attribut)")
    out += [f"  - ⚠ {w}" for w in gate.get("warnings", []) + gate.get("run_warnings", [])]
    out += [f"  - ℹ {i}" for i in gate.get("infos", [])]
    if gate.get("note"):
        out.append(f"  - {gate['note']}")
    return out


def render_report(project, src_path, sheets, n_instances, findings, sections, totals,
                  gate=None, coverage=None):
    """`findings` = alle Befunde des Laufs (ohne Bestätigungen), `sections` = [(checker,
    Überschrift)] in Report-Reihenfolge; Befunde unbekannter Checker folgen am Ende."""
    L = [f"# Projekt-Check: {project}", "",
         f"- Quelle: `{os.path.abspath(src_path)}`",
         f"- Zeitpunkt: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}"]
    if gate is not None:
        L += _gate_lines(gate)
    L.append("- Blätter: " + ", ".join(f"{lbl} ({len(l1['components'])} Bauteile)"
                                       for lbl, l1 in sheets.items()))
    L.append(f"- Instanzen mit Factsheet: {n_instances}")
    L.append("")

    n = {k: totals.get(k, 0) for k in ("FEHLER", "WARNUNG", "HINWEIS", "INFO")}
    L.append(f"**Gesamt: {sum(n.values())} Befund(e) — {n['FEHLER']} FEHLER, {n['WARNUNG']} "
             f"WARNUNG, {n['HINWEIS']} HINWEIS, {n['INFO']} ERKANNT** (über alle Checker; "
             f"Details im FindingsDock).")
    if coverage:
        t = coverage["totals"]
        pct = round(100.0 * t["covered"] / t["counted"]) if t["counted"] else 0
        L.append("")
        L.append(f"**Prüfabdeckung: {t['covered']} von {t['counted']} Bauteilen ({pct} %)** — "
                 f"Factsheet oder von einem Checker als richtig bestätigt; Einzelheiten im "
                 f"Nachweis.")
    L.append("")

    by_checker = {}
    for f in findings:
        by_checker.setdefault(f.get("checker") or "?", []).append(f)
    known = [c for c, _ in sections]
    order = list(sections) + [(c, c) for c in sorted(by_checker) if c not in known]
    for checker, title in order:
        fs = by_checker.get(checker)
        if not fs:
            continue
        cnt = {k: sum(1 for f in fs if f["level"] == k) for k in SEV_ORDER}
        tally = ", ".join(f"{v} {level_label(k)}" for k, v in cnt.items() if v)
        L.append(f"## {title} ({tally})")
        L.append("")
        _emit_grouped(L, fs)
    return "\n".join(L)
