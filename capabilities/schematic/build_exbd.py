"""
build_exbd.py - ExBD Stufe B: Ex-Teilgraph auf dem globalen Netzmodell.

Das Fundament (Stufe 0: hierarchie-flaches Netzmodell über alle Blätter) liegt seit
2026-09-28 in `netmodel.py` - es ist allgemein und hat mit Eigensicherheit nichts zu
tun. Hier bleibt nur, was WIRKLICH Ex ist:

  * erklärte Interface-Klemmen aus `project.cix` als dritte Ex-Quelle übernehmen
    (neben gezeichneter Markierung und Attribut-Report),
  * den Ex-Teilgraphen bilden (welche Bauteile/Netze sind eigensicherheitsrelevant),
  * die Ex-Rollen eines geladenen Modells auffrischen (Cache-Pfad des Runners).

`build()` liefert weiterhin dasselbe Modell wie zuvor - Stufe 0 plus `ex_subgraph` und
die Ex-Kennzahlen. Die allgemeinen Helfer (`block_of_page`, `top_block_cells`) liegen
in `netmodel`, Masse/Versorgung beantwortet `potentials`.

Aufruf: build_exbd.py <datei.edf> <out_exbd.json>
"""
import sys
import json

import ex_bom
import netmodel
import potentials                                  # Masse/Versorgung (Potential-Tabelle)

def declared_terminals(ex_spec):
    """RefDes, die das PROJEKT als Interface-Mitglieder erklärt (project.cix,
    `intrinsic_safety.interfaces[].members`)."""
    return {rd for iface in ((ex_spec or {}).get("interfaces") or [])
            for rd in (iface.get("members") or []) if rd}


def roles_of(components):
    """{'ja': [...], 'con': [...], 'docu': [...]} aus dem Ex-Attribut der Bauteile."""
    out = {"ja": [], "con": [], "docu": []}
    for c in components or ():
        if c.get("ex") in out:
            out[c["ex"]].append(c["refdes"])
    return {k: sorted(v) for k, v in out.items()}


def apply_declared(components, ex_spec):
    """Erklärte Interface-Mitglieder als Grenzklemme markieren — Bauteile ebenso wie
    Testpunkte (s. sheet_testpoints). Gibt zurück, wie viele Einträge sich änderten.

    Auch auf einem GELADENEN Modell aufrufbar (Cache-Pfad des Runners): sonst wirkte
    eine frisch erklärte Klemme erst nach dem nächsten CAD-Import."""
    declared, n = declared_terminals(ex_spec), 0
    for c in components or ():
        rd = c.get("refdes")
        if c.get("ex_source") == "projekt" and rd not in declared:
            # Zuordnung wurde zurückgenommen -> Rolle wieder hergeben. Nur möglich,
            # weil `ex_source` festhält, WOHER die Rolle kam; ein Attribut aus CAD,
            # Report oder Zeichnung bleibt unangetastet.
            c["ex"] = c["ex_source"] = None
            c["ex_relevant"] = False
            n += 1
        elif rd in declared and not c.get("ex"):
            c["ex"], c["ex_source"], c["ex_relevant"] = "con", "projekt", True
            n += 1
    return n



def sheet_testpoints(sheets):
    """Alle Testpunkt-Dicts der Blatt-L1 (für apply_declared).

    Testpunkte sind im Pulsonix-EDIF keine Bauteile, sondern Port-Implementierungen
    wie eine Netzfahne: der Export nennt ihr NETZ, aber nicht ihre Bezeichnung (TP19).
    Die kam bisher nur aus dem Attribut-Report — ohne ihn heißt ein Testpunkt wie sein
    Netz. Damit ein erklärtes Interface-Mitglied trotzdem als Grenzklemme greift, muss
    `apply_declared` auch hier ansetzen, nicht nur an den Bauteilen."""
    return [tp for l1 in (sheets or {}).values() for tp in (l1.get("test_points") or [])]


def build(src_path, conv=None, bom_report=None, ex_spec=None, connector_groups=None):
    """Stufe 0 (netmodel) + Ex-Schicht. `connector_groups`: bestätigte Stecker aus
    Einzel-Pins (project.cix), vor der Ex-BOM angewandt — deren Schlüssel sind schon
    die neuen RefDes."""
    # Ex-BOM (Design-Intent, führend) überstimmt Attribut, Report und Kreis — und
    # muss VOR der 0R-Auflösung greifen, deshalb als Haken in die Stufe-0-Pipeline.
    import connector_groups as cg

    def on_sheets(sh):
        cg.apply(sh, connector_groups)
        ex_bom.apply_to_sheets(sh, ex_spec)
    model = netmodel.build(src_path, conv, bom_report, on_sheets=on_sheets)
    # --- Erklärte Interface-Klemmen (project.cix) --------------------------------
    # DRITTE Ex-Quelle neben der gezeichneten Markierung und dem Attribut-Report: wer
    # ein Bauteil einem Interface zuordnet, sagt damit, dass es eine Grenzklemme ist.
    # Nötig, weil der Schaltplan oft nicht kurzfristig zu ändern ist (Board D: die
    # Stecker tragen kein Ex=con). Ein bereits gesetztes Attribut wird NICHT über-
    # schrieben; die Abweichung meldet eine Ex-Prüfung.
    sheets = model.pop("_sheets")
    apply_declared(model["components"], ex_spec)
    apply_declared(sheet_testpoints(sheets), ex_spec)
    model["ex_subgraph"] = compute_ex_subgraph(model["components"], model["nets"], sheets)
    model["level"] = ("ExBD-0 (globales Netzmodell, hierarchie-flach; "
                      "Konnektivität per Netzname)")
    model["stats"].update(_ex_stats(model["ex_subgraph"]))
    return model


def _ex_stats(sg):
    roles = sg["roles"]
    return {"n_ex": len({r for v in roles.values() for r in v}),
            "n_ex_ja": len(roles["ja"]), "n_ex_con": len(roles["con"]),
            "n_ex_docu": len(roles["docu"]), "n_ex_nets": len(sg["ex_nets"]),
            "n_ex_testpoints": len(sg["ex_testpoints"])}


def refresh_ex_roles(model, sheets, ex_spec):
    """Ex-Rollen eines GELADENEN Modells (Cache-Pfad des Runners) auf den Stand von
    Ex-BOM und erklärten Interfaces bringen und den Ex-Teilgraphen neu rechnen — ohne
    die EDIF erneut zu parsen. `sheets` = die zugehörigen Blatt-L1 (für Testpunkte).
    Gibt True, wenn sich eine Rolle geändert hat."""
    comps = model.get("components") or []
    n = ex_bom.apply_to_items(comps, (ex_spec or {}).get(ex_bom.SPEC_KEY),
                              ex_bom.declared_terminals(ex_spec))
    n += ex_bom.apply_to_sheets(sheets, ex_spec)
    n += apply_declared(comps, ex_spec)
    n += apply_declared(sheet_testpoints(sheets), ex_spec)
    if not n:
        return False
    model["ex_subgraph"] = compute_ex_subgraph(comps, model.get("nets") or [], sheets)
    model.setdefault("stats", {}).update(_ex_stats(model["ex_subgraph"]))
    return True


def compute_ex_subgraph(components, nets, sheets):
    """Ex-Teilgraph (Fundament für das Ex-Blockdiagramm, (B) Stufe 0).
    Maßgeblich ist die Ex-Rolle: ja = eigensicherheitsrelevant, con = Grenz-/
    Interfaceklemme, docu = zum Verständnis behalten (Trafo/Isolator). Zusätzlich
    werden C/L auf Ex-Netzen als Kandidaten geführt (später zusammengefasst -> Ci/Li)."""
    ex_by_role = roles_of(components)
    comp_by_ref = {c["refdes"]: c for c in components}
    ex_refs = {r for v in ex_by_role.values() for r in v}
    ex_nets, passive_refs = [], set()
    for n in nets:
        touch = sorted({nd["refdes"] for nd in n["nodes"]} & ex_refs)
        if not touch:
            continue
        pwr = potentials.is_rail(n["name"])
        ex_nets.append({"name": n["name"], "sheets": n["sheets"], "power": pwr,
                        "ex_refs": touch, "n_nodes": n["n_nodes"], "nodes": n["nodes"]})
        if pwr:
            continue                                   # Power/Ground NICHT als Ex-Pfad wachsen
        for nd in n["nodes"]:                          # C/L auf Signal-Ex-Netzen zum Zusammenfassen
            c = comp_by_ref.get(nd["refdes"])
            if c and nd["refdes"] not in ex_refs and c["kind"] in ("C", "L"):
                passive_refs.add(nd["refdes"])
    # Ex-Testpunkte (con/ja/docu) — im EDF ohne Attribut, aus dem Report gesetzt.
    # con = eigensichere Grenzklemme (z.B. LINE_P/LINE_N = TP19/TP20).
    ex_testpoints = []
    for pn, l1 in sheets.items():
        for tp in l1.get("test_points", []):
            if tp.get("ex") in ("ja", "con", "docu"):
                ex_testpoints.append({"refdes": tp["refdes"], "net": tp.get("net"),
                                      "ex": tp["ex"], "sheet": pn})

    return {
        "roles": ex_by_role,
        "ex_nets": sorted(ex_nets, key=lambda x: (-len(x["sheets"]), x["name"])),
        "passives_on_ex_nets": sorted(passive_refs),
        "ex_testpoints": ex_testpoints,
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    model = build(sys.argv[1])
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        json.dump(model, fh, ensure_ascii=False, indent=1)
    s = model["stats"]
    print(f"{sys.argv[2]}: {s['n_sheets']} Blatt/Blaetter, {s['n_components']} Bauteile, "
          f"{s['n_nets']} Netze ({s['n_cross_sheet_nets']} blattuebergreifend), "
          f"{s['n_ex']} Ex-Bauteile.")
