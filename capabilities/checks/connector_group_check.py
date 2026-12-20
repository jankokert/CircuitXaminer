"""connector_group_check.py - Stecker aus Einzel-Pins: bestätigte Gruppen gegen den Schaltplan.

Eine Gruppe (project.cix `connector_groups`, siehe capabilities/schematic/connector_groups.py)
fasst einpolige Stecker-Bauteile zu EINEM Stecker zusammen. Ändert sich danach der
Schaltplan, muss das auffallen:

  - Angabe der Mitglieder nicht lesbar                                  -> WARNUNG
  - Mitglied liegt auf einem anderen Blatt (ein Stecker liegt nie auf
    mehreren Blättern; es bleibt unverändert)                          -> WARNUNG
  - Mitglied fehlt im Schaltplan (oder ist kein einpoliger Stecker mehr) -> HINWEIS
  - neuer einpoliger Stecker gleichen Parts direkt am Rand der Gruppe    -> HINWEIS
  - Gruppe angewandt                                                    -> OK (Bestätigung)
"""
from findings import OK, make_finding, sort_refs
import connector_groups as cg

CHECKER = "connector_group_check"


def check(groups, items):
    """groups: project.cix connector_groups. items: connector_groups.single_pin_items der
    (schon umbenannten) Blatt-L1."""
    findings = []
    by_ref = {it["ref"]: it for it in items or []}
    for base, g in sort_refs_dict(groups):
        g = g or {}
        try:
            members = cg.parse_members(g.get("members"))
        except ValueError as e:
            findings.append(make_finding(
                CHECKER, "WARNUNG", f"Stecker {base} aus Einzel-Pins: {e} — Gruppe nicht "
                f"angewandt.", confidence="hoch", main_ref=base, refs=[base],
                tag="GROUP_SPEC"))
            continue
        sheet = g.get("sheet")
        here = [by_ref[m] for m in members if m in by_ref]
        missing = [m for m in members if m not in by_ref]
        elsewhere = [it for it in here if sheet and it["sheet"] != sheet]
        applied = [it for it in here if it.get("grouped") and it not in elsewhere]
        if elsewhere:
            findings.append(make_finding(
                CHECKER, "WARNUNG",
                f"Stecker {base} aus Einzel-Pins (Blatt {sheet}): "
                f"{', '.join(it['ref'] for it in elsewhere)} liegt auf einem anderen Blatt "
                f"({', '.join(sorted({it['sheet'] for it in elsewhere}))}) und bleibt "
                f"ein eigener Stecker. Gruppe in der Projektdatei anpassen.",
                confidence="hoch", main_ref=elsewhere[0]["refdes"],
                refs=[it["refdes"] for it in elsewhere], tag="MEMBER_OTHER_SHEET"))
        if missing:
            findings.append(make_finding(
                CHECKER, "HINWEIS",
                f"Stecker {base} aus Einzel-Pins: {cg.format_members(missing)} fehlt im "
                f"Schaltplan oder ist kein einpoliger Stecker — Pin(s) "
                f"{', '.join(str(cg.pin_of(base, m)) for m in missing)} bleiben leer.",
                confidence="hoch", main_ref=base, refs=[base], tag="MEMBER_MISSING"))
        nums = [cg.split_ref(m)[1] for m in members]
        prefix = cg.split_ref(base)[0]
        part = (by_ref.get(base) or (here[0] if here else {})).get("part")
        for k in (min(nums) - 1, max(nums) + 1):
            it = by_ref.get(f"{prefix}{k}")
            if it and not it.get("grouped") and it["sheet"] == sheet and it.get("part") == part:
                findings.append(make_finding(
                    CHECKER, "HINWEIS",
                    f"{it['ref']} ({part}) schließt direkt an den Stecker {base} aus "
                    f"Einzel-Pins an, gehört aber nicht dazu — gehört er zum Stecker, die "
                    f"Gruppe erweitern.", confidence="mittel", main_ref=it["refdes"],
                    refs=[it["refdes"]], tag="ADJACENT_CANDIDATE"))
        if applied:
            refs = sort_refs(it["refdes"] for it in applied)
            findings.append(make_finding(
                CHECKER, OK,
                f"Stecker {base} aus {len(applied)} Einzel-Pins zusammengesetzt "
                f"({cg.format_members([it['ref'] for it in applied])}).",
                confidence="hoch", main_ref=refs[0], refs=refs, tag="GROUP_APPLIED"))
    return {"findings": findings}


def sort_refs_dict(groups):
    keys = sort_refs(groups or {})
    return [(k, (groups or {})[k]) for k in keys]
