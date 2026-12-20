"""
coverage.py - Prüfabdeckung: wie viele Bauteile des Schaltplans hat CircuitXaminer
schon betrachtet?

Ein Bauteil gilt als ABGEDECKT, wenn
  - es eine Instanz mit Factsheet in project.cix ist („factsheet“), oder
  - ein Checker es ausdrücklich als richtig bestätigt hat (Bestätigung, level OK, s.
    findings.py) — z.B. R78 als SWCLK-Pull-up.

Abdeckung und Befund-Stufe sind ZWEI GETRENNTE Merkmale: ein abgedecktes Bauteil kann
zugleich einen offenen Befund haben (Pull-up da, aber auf Blatt B6 statt beim IC). Die
Abdeckung trägt ihren Prüfbereich (`scopes`: „factsheet“, „general“, „ex“, später z.B.
„fusa“), der Befund seine schlimmste Stufe (`worst`).

Nicht gezählt (eigene Zahl): DNP-Bauteile und Netzbrücken (NETTIE) — sie sind kein
Bauteil, das man prüfen müsste.

Reine Funktion, kennt keinen Projekt-Kontext. Ergebnis -> <Projekt>_coverage.json,
Report-Abschnitt, Navigator („Nicht betrachtet“) und später die Färbung im Schaltplan.
"""
from findings import sort_refs          # setzt auch den Pfad zu refsort
from refsort import refdes_key

NOT_COUNTED_KINDS = {"NETTIE"}               # Netzbrücke: Verbindung, kein Bauteil
WORST_LEVELS = ("FEHLER", "WARNUNG", "HINWEIS")   # INFO = erkannt, kein Problem


def compute(sheets, factsheet_refs, confirmations, findings):
    """`sheets` = {Blatt: L1}, `factsheet_refs` = RefDes mit Factsheet-Instanz,
    `confirmations`/`findings` = kanonische Listen (findings.py).

    Rückgabe: {"parts": {RefDes: {...}}, "totals": {...}, "by_kind": {...},
    "by_sheet": {...}, "uncovered": [RefDes …]}"""
    parts = {}
    for sheet, l1 in sheets.items():
        for c in l1.get("components", []):
            rd = c.get("refdes")
            if not rd or rd in parts:
                continue
            kind = c.get("kind") or "?"
            counted = not c.get("dnp") and kind not in NOT_COUNTED_KINDS
            parts[rd] = {"refdes": rd, "kind": kind, "sheet": sheet, "counted": counted,
                         "dnp": bool(c.get("dnp")), "scopes": {}, "worst": None}

    for rd in factsheet_refs or ():
        if rd in parts:
            parts[rd]["scopes"].setdefault("factsheet", []).append("Factsheet")

    for f in confirmations or ():
        what = f"{f.get('checker')}:{f.get('tag') or ''}".rstrip(":")
        for rd in f.get("refs") or ():
            p = parts.get(rd)
            if p is not None:
                lst = p["scopes"].setdefault(f.get("scope") or "general", [])
                if what not in lst:
                    lst.append(what)

    rank = {lv: i for i, lv in enumerate(WORST_LEVELS)}
    for f in findings or ():
        lv = f.get("level")
        if lv not in rank:
            continue
        for rd in set(f.get("refs") or ()) | ({f["main_ref"]} if f.get("main_ref") else set()):
            p = parts.get(rd)
            if p is not None and (p["worst"] is None or rank[lv] < rank[p["worst"]]):
                p["worst"] = lv

    for p in parts.values():
        p["covered"] = bool(p["scopes"])

    def tally(key):
        out = {}
        for p in parts.values():
            if not p["counted"]:
                continue
            t = out.setdefault(p[key], {"total": 0, "covered": 0})
            t["total"] += 1
            t["covered"] += p["covered"]
        return dict(sorted(out.items(), key=lambda kv: refdes_key(kv[0])))

    counted = [p for p in parts.values() if p["counted"]]
    by_scope = {}
    for p in counted:
        for s in p["scopes"]:
            by_scope[s] = by_scope.get(s, 0) + 1
    return {
        "totals": {"counted": len(counted),
                   "covered": sum(p["covered"] for p in counted),
                   "covered_with_finding": sum(1 for p in counted if p["covered"] and p["worst"]),
                   "not_counted": len(parts) - len(counted),
                   "by_scope": dict(sorted(by_scope.items()))},
        "by_kind": tally("kind"),
        "by_sheet": tally("sheet"),
        "uncovered": sort_refs(p["refdes"] for p in counted if not p["covered"]),
        "parts": {rd: parts[rd] for rd in sort_refs(parts)},
    }


def percent(t):
    """Anteil abgedeckt in % (ganzzahlig) aus {"total", "covered"} bzw. totals."""
    total = t.get("total", t.get("counted", 0))
    return round(100.0 * t.get("covered", 0) / total) if total else 0
