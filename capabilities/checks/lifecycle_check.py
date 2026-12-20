"""lifecycle_check.py - Lebenszyklus der bestückten Bauteile (obsolet, Last Time Buy).

Grundlage ist der Lieferstand in der Bauteil-DB (parts.lifecycle_status, Vokabular von
Digikey; geholt über Bauteile ▸ Lieferstand aktualisieren, capabilities/pricing/
availability.py). Die MPN eines Bauteils kommt nur auf deterministischem Weg zustande
(Adapter in app/checker_registry.py: CAD-Attribut, Library-Teil, mpn_override,
Artikelnummer) — ohne MPN oder ohne Status kein Befund; die fehlende Library-Grundlage
meldet library_check.

Stufen je Status (STATUS_LEVELS, klein geschrieben verglichen):
  - Obsolete → FEHLER: das Teil wird nicht mehr hergestellt, die Baugruppe ist so
    nicht mehr fertigbar;
  - Last Time Buy, Discontinued at DigiKey → WARNUNG: jetzt noch beschaffbar, Ersatz
    einplanen bzw. bei einem anderen Lieferanten prüfen;
  - Not For New Designs → HINWEIS.
Ein Befund je MPN mit allen Bauteilen, die sie tragen. Nicht bestückte Bauteile (DNP)
werden nicht gekauft und zählen nicht.

Keine Bestätigungen (level OK): Lieferbarkeit sagt nichts über die Richtigkeit der
Schaltung und darf die Prüfabdeckung nicht aufblähen.
"""
from findings import make_finding, sort_refs

CHECKER = "lifecycle_check"

STATUS_LEVELS = {
    "obsolete": ("FEHLER", "OBSOLETE",
                 "wird nicht mehr hergestellt — Ersatzteil wählen."),
    "last time buy": ("WARNUNG", "LAST_TIME_BUY",
                      "letzte Bestellmöglichkeit — Bedarf eindecken oder Ersatzteil wählen."),
    "discontinued at digi-key": ("WARNUNG", "DISCONTINUED_SUPPLIER",
                                 "beim Lieferanten ausgelistet — Bezug bei einem anderen "
                                 "Lieferanten prüfen, sonst Ersatzteil wählen."),
    "not for new designs": ("HINWEIS", "NRND",
                            "nicht für neue Entwürfe empfohlen."),
}


def check(parts, sheet_of=None):
    """parts: {RefDes: {mpn, lifecycle_status, stock_checked, via, part}} der bestückten
    Bauteile (Bauteil-DB). sheet_of(RefDes) -> Blatt, optional."""
    by_mpn = {}
    for rd, p in (parts or {}).items():
        status = (p.get("lifecycle_status") or "").strip()
        if p.get("mpn") and status.casefold() in STATUS_LEVELS:
            e = by_mpn.setdefault(p["mpn"], {"status": status, "refs": [], "via": set(),
                                             "checked": p.get("stock_checked")})
            e["refs"].append(rd)
            if p.get("via") and p["via"] != "Library":
                e["via"].add(p["via"])
    findings = []
    for mpn, e in sorted(by_mpn.items()):
        level, tag, todo = STATUS_LEVELS[e["status"].casefold()]
        refs = sort_refs(e["refs"])
        via = f" (MPN über {', '.join(sorted(e['via']))})" if e["via"] else ""
        when = f", Stand {e['checked']}" if e["checked"] else ""
        findings.append(make_finding(
            CHECKER, level,
            f"{', '.join(refs)}: {mpn}{via} ist „{e['status']}“{when} — {todo}",
            confidence="hoch", main_ref=refs[0], refs=refs, tag=tag,
            sheet=sheet_of(refs[0]) if sheet_of else None))
    return {"findings": findings}
