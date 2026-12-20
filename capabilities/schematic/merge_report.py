"""
merge_report.py - EDF (führend) mit Pulsonix-Attribut-Report (CSV) zusammenführen.

Nur der EDIF-Weg braucht das: die Pulsonix-.sch trägt Bestückung (aktive Variante),
Testpunkt-RefDes und das Attribut `Ex` selbst (build_l1_pulsonix.py); der Runner liest
neben einer .sch keinen Report.

Der grafische EDF-Export ist unvollständig (nur SICHTBARE Attribute; Testpunkte ganz
ohne). Ein tabellarischer Pulsonix-Report exportiert dagegen ALLE Attribute — inkl.
der Testpunkt-Attribute (Ex=con) und der Testpunkt-RefDes (TP19/TP20…). Dieser Report
ist die verlässliche Attribut-Quelle; der EDF bleibt für Geometrie/Konnektivität führend.

CSV-Format (Header-basiert, Spaltenreihenfolge egal):
  Component Name, Part-ID, Ex, Value, Description, Footprint
  - Component Name = RefDes (Arrays/Stecker als Basis: 'C21', 'X1'); Testpunkte 'TP<n>'
  - Ex            = ja | con | docu | (leer)
  - Value         = Wert; bei Testpunkten der NETZNAME (z.B. LINE_P, /RESET_SENSOR)

Zwei Bausteine:
  check_sources() - strenges Konsistenz-Gate: Bauteil-RefDes müssen 100 % deckungs-
                    gleich zum EDF sein (Basis-Normalisierung; Testpunkte ausgenommen).
  apply_to_l1()   - setzt components[].ex aus dem Report und ordnet Testpunkten ihre
                    RefDes + Ex zu (über den Netznamen).
"""
import os
import re
import csv

import build_l1_edif        # apply_ex_marking: grafische Kennzeichnung nach dem Merge erhalten


def load(csv_path):
    """CSV header-basiert einlesen -> Liste von dict-Zeilen (utf-8 mit/ohne BOM)."""
    with open(csv_path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _base_refdes(r):
    """Auf Basis-RefDes normalisieren: 'C21A'/'C21-a'/'C21.1' -> 'C21'; 'X6N' -> 'X6'.

    Der Gatter-/Teilbuchstabe läuft bei vielpoligen Steckern über 'D' hinaus (Board D:
    X6E…X6N). Früher endete die Normalisierung bei A–D — die übrigen Gatter fanden im
    Report keine Zeile und galten damit als NICHT BESTÜCKT. Das blieb folgenlos, solange
    das dnp-Flag nirgends ankam; seit die Ex-Analysen daran die Parameter-Domänen trennen,
    würde daraus ein offener Stecker. Darum ein Buchstabe A–Z. Mehrbuchstabige Endungen
    bleiben unangetastet — das wäre ein eigener RefDes."""
    if not r:
        return None
    r = r.strip().upper()
    r = re.sub(r"[-.]([A-Z0-9])$", "", r)              # C21-a / X1.1 -> Basis
    r = re.sub(r"^([A-Z]+\d+)[A-Z]$", r"\1", r)         # C21A -> C21, X6N -> X6
    return r


BLOCK_RE = re.compile(r"^B[1-8]$")
TP_RE = re.compile(r"^TP\d+$", re.IGNORECASE)


def report_index(rows):
    """Report -> {'comp': {base_refdes: row}, 'tp': [row…]} (getrennt nach Bauteil/TP)."""
    comp, tp = {}, []
    for r in rows:
        name = (r.get("Component Name") or "").strip()
        if not name:
            continue
        if TP_RE.match(name):
            tp.append(r)
        else:
            b = _base_refdes(name)
            if b and not BLOCK_RE.match(b):
                comp[b] = r
    return {"comp": comp, "tp": tp}


def _ex_of(row):
    v = (row.get("Ex") or "").strip().lower()
    return v or None


def _norm_net(name):
    """Netznamen vergleichbar machen (Großbuchstaben). Der EDIF-Import liefert den
    Klartext des Herstellers, der Report seine eigene Schreibweise — verglichen wird
    ohne Rücksicht auf Gross-/Kleinschreibung."""
    return (name or "").upper()


def edf_components(refdes):
    """Basis-RefDes der Bauteile (ohne Gatter-Suffix, ohne Blocksymbole) aus den
    Designatoren der Schaltplan-Quelle (schematic_source.component_refdes)."""
    refs = set()
    for r in refdes:
        b = _base_refdes(r) if r else None
        if b and not BLOCK_RE.match(b):
            refs.add(b)
    return refs


def _rev_of(path):
    m = re.search(r"_rev(\d+)", os.path.basename(path or ""), re.IGNORECASE)
    return m.group(1) if m else None


def check_sources(edf_path, csv_path=None):
    """Konsistenz-Gate EDF <-> Report. STRENG: Bauteil-RefDes 100 % deckungsgleich
    (Basis-normalisiert; Testpunkte ausgenommen, da im EDF nicht als Bauteil).
    Ohne Report: status 'no_report'."""
    import schematic_source
    src = schematic_source.open_source(edf_path)
    res = {"status": "ok", "warnings": [], "edf_rev": _rev_of(edf_path)}
    if not csv_path or not os.path.exists(csv_path):
        return {**res, "status": "no_report",
                "note": "Kein Attribut-Report (CSV) gleicher Revision — EDF allein."}
    res["report_rev"] = _rev_of(csv_path)
    idx = report_index(load(csv_path))
    warns = []
    if res["edf_rev"] and res["report_rev"] and res["edf_rev"] != res["report_rev"]:
        warns.append(f"Revision im Dateinamen unterschiedlich: EDF rev{res['edf_rev']} "
                     f"vs Report rev{res['report_rev']}.")
    e, c = edf_components(src.component_refdes()), set(idx["comp"])
    res["n_refdes"] = len(e)
    only_e, only_c = sorted(e - c), sorted(c - e)
    infos = []
    # Richtung unterscheiden: der EDF ist variantenneutral (alle BT), der Report ist die
    # BESTÜCKTE Variante. 'nur-EDF' = im Schaltplan, aber nicht bestückt -> vermutlich DNP
    # (Hinweis). 'nur-Report' = Report kennt Bauteile ohne Schaltplan-Pendant -> Fehler.
    if only_c:
        warns.append(f"Report referenziert Bauteile OHNE Schaltplan-Pendant: {only_c[:20]} "
                     f"(EDF {len(e)}, Report {len(c)}).")
    if only_e:
        res["dnp_candidates"] = only_e
        msg = f"nur im EDF, nicht im (bestückten) Report — vermutlich NICHT bestückt (DNP): {only_e[:20]}"
        if len(only_e) > 15:                           # auffällig viele -> eher falsche Variante/alter Report
            warns.append(msg + " — auffällig viele, evtl. falsche Variante/alter Report.")
        else:
            infos.append(msg)
    res["warnings"], res["infos"] = warns, infos
    res["status"] = "warn" if warns else "ok"
    return res


def apply_to_l1(l1, idx):
    """Attribute aus dem Report in eine Blatt-L1 übernehmen (Report = Ex-Wahrheit):
      - components[].ex  <- Report (per Basis-RefDes), inkl. ex_relevant neu setzen.
      - test_points[]    <- RefDes (TP<n>) + ex über den Netznamen (Value im Report).
    Rückgabe (n_comp_ex, n_tp)."""
    comp, tp_rows = idx["comp"], idx["tp"]
    n_ex = 0
    for c in l1.get("components", []):
        if c.get("net_tie"):                           # NetTie: Kupfer im Layout, nie in der
            c["dnp"] = False                           # Stückliste, nie „unbestückt“
            continue
        row = comp.get(c["refdes_base"].upper())
        # Report = BESTÜCKTE Variante: Bauteil OHNE Report-Zeile = nicht bestückt (DNP).
        # (Die EDIF trägt kein DNP-Attribut; die BOM-Abwesenheit ist das einzige Signal.)
        c["dnp"] = row is None
        if row is not None:
            c["ex"] = _ex_of(row)
            c["ex_source"] = "report" if c["ex"] else None
            c["ex_relevant"] = (c["ex"] == "ja")
            n_ex += 1
    # Testpunkte: Report-Zeilen nach Netz gruppieren, dann den EDF-Testpunkten
    # (per Netzname) zuordnen. Duplikate desselben Netzes werden der Reihe nach vergeben.
    from collections import defaultdict
    by_net = defaultdict(list)
    for r in tp_rows:
        by_net[_norm_net(r.get("Value"))].append(r)
    used = defaultdict(int)
    n_tp = 0
    for tp in l1.get("test_points", []):
        key = _norm_net(tp.get("net") or tp.get("refdes"))
        cand = by_net.get(key)
        if cand:
            i = min(used[key], len(cand) - 1)
            used[key] += 1
            r = cand[i]
            tp.setdefault("net", tp["refdes"])
            tp["refdes"] = (r.get("Component Name") or "").strip()
            tp["ex"] = _ex_of(r)
            n_tp += 1
    # Der Merge oben überschreibt `ex` mit dem Report-Wert — auch auf LEER. Die im
    # Schaltplan GEZEICHNETE Kennzeichnung (ex_marked, gestrichelter Kreis) überlebt das
    # in ihrem eigenen Feld und wird hier sofort wieder angewandt: sie setzt 'ja', wo der
    # Report nichts deklariert. Ohne diesen Schritt sähe jeder Nachnutzer der Blatt-L1
    # (ExBD, ExBD-Layout, Blockdiagramm) nur die im Report deklarierten Ex-Bauteile.
    build_l1_edif.apply_ex_marking(l1)
    return n_ex, n_tp


def apply(sheets, csv_path):
    """Deklarierten Attribut-Report (project.cix inputs.bom_report) auf alle Blatt-L1
    anwenden. KEIN Glob/Fallback: der Pfad MUSS existieren, sonst FileNotFoundError —
    ohne den Report sind die Ex-Attribute (inkl. Testpunkt-con) unvollständig und das
    Projekt darf nicht geladen werden. Gemeinsam genutzt von check_project, build_exbd
    und Plugins, damit alle dieselben vollständigen Attribute sehen.
    Rückgabe (n_ex, n_tp)."""
    if not csv_path or not os.path.exists(csv_path):
        raise FileNotFoundError(
            f"Attribut-Report (inputs.bom_report) nicht gefunden: {csv_path!r}")
    idx = report_index(load(csv_path))
    ne = nt = 0
    for l1 in sheets.values():
        a, b = apply_to_l1(l1, idx)
        ne += a; nt += b
    return ne, nt


if __name__ == "__main__":
    import sys
    edf = sys.argv[1]
    csvf = sys.argv[2] if len(sys.argv) > 2 else None
    r = check_sources(edf, csvf)
    print(f"Report-Gate: {r['status'].upper()} (EDF rev{r.get('edf_rev')}, "
          f"Report rev{r.get('report_rev')}, {r.get('n_refdes','?')} RefDes)")
    for w in r.get("warnings", []):
        print("  ! " + w)
    if r.get("note"):
        print("  " + r["note"])
