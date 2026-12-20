"""
project_probe.py - Schnell-Probe einer Schaltplan-Quelle für den Neu-Projekt-Assistenten.

Der volle Lauf (`check_project.run`) baut L1 je Blatt, rendert, leitet L2/ExBD ab und
fährt alle Checker — das dauert bei großen Projekten spürbar und braucht bereits eine
fertige project.cix. Für die Rückmeldung *im Assistenten* ("was steckt da drin?")
genügt ein Bruchteil davon:

  * den Schaltplan EINMAL lesen - Pulsonix-.sch oder EDIF, derselbe Leser wie im
    Runner (keine zweite Wahrheit),
  * Seiten zählen und benennen,
  * Instanzen je Seite einsammeln (RefDes + Zell-/Part-Name, über `build_symbols`),
  * Bauteile gegen die Bestellschlüssel der Factsheets (`knowledge/factsheets/*.yaml`,
    `part_number` + `part_options`, part_pattern.py) abgleichen -> das sind die Bauteile,
    für die Wissen hinterlegt ist und für die sich ein `instances:`-Eintrag (Design-
    Intent) lohnt; mit den daraus erkannten Optionen,
  * MCU-Kandidaten über portartige Pin-Namen (PA1, PC11 …) erkennen -> nur dann macht
    die Abfrage nach einer CubeMX-`.ioc` Sinn.

Kein Rendern, keine Netz-/Rasterauswertung, keine Checker. Die Probe ist bewusst
FEHLERTOLERANT: was nicht gelesen werden kann, führt zu `error` bzw. leeren Listen —
der Assistent läuft trotzdem weiter und legt das Projekt an.
"""
import os
import re
import sys

import paths  # noqa: F401  (Suchpfade: refsort, check_project)
from refsort import refdes_key                    # natürliche RefDes-Ordnung  # noqa: E402
import part_pattern                               # Bestellschlüssel der Factsheets  # noqa: E402

# Portartiger Pin-Name eines Mikrocontrollers: PA1, PC11, PB12_… (CubeMX-Notation).
# Genau dieselbe Form, die `mcu_pin_mapping_check` für die MCU-Erkennung nutzt.
_PORT_RE = re.compile(r"^P[A-Z]\d{1,2}(?:[_\W]|$)")
MCU_MIN_PORTS = 8            # ab so vielen Portpins gilt ein IC als MCU-Kandidat


def factsheet_index(factsheet_dir=None):
    """Alle Factsheets einlesen -> [{file, part_number, part_options, category, description,
    n_modes, n_straps, n_analog}]. Basis-Factsheets ohne `part_number` (z.B.
    stm32_base_power.yaml, nur zum Erben) fallen heraus."""
    import yamlio
    if factsheet_dir is None:
        import check_project
        factsheet_dir = check_project.FACTSHEETS
    out = []
    try:
        names = sorted(os.listdir(factsheet_dir))
    except OSError:
        return out
    for fn in names:
        if not fn.lower().endswith((".yaml", ".yml")):
            continue
        try:
            fs = yamlio.load(os.path.join(factsheet_dir, fn)) or {}
        except Exception:                                  # defektes Factsheet nie fatal
            continue
        pn = fs.get("part_number")
        if not pn:                                         # reines Basis-/Vererbungs-Factsheet
            continue
        try:                                               # Herstellerwissen einsetzen
            opts = part_pattern.resolve_options(fs.get("part_options"))
        except part_pattern.PatternError as e:
            print(f"Factsheet {fn}: {e}")
            opts = fs.get("part_options") or {}
        out.append({"file": fn, "part_number": str(pn),
                    "part_options": opts,
                    "category": fs.get("category") or "",
                    "description": (fs.get("short_description") or "").strip(),
                    "n_modes": len(fs.get("modes") or []),
                    "n_straps": len(fs.get("mode_straps") or []),
                    "n_analog": len(fs.get("analog_config") or [])})
    return out


def _db_mpn(part):
    """Volle bestellbare MPN des Library-Teils aus der Bauteil-DB (Bauteilagent), sonst
    None — sie verrät meist mehr Optionen als der Library-Name."""
    if not part:
        return None
    try:
        import partsdb
        res = partsdb.resolve_library_part(part)
    except Exception:                                      # DB fehlt/kaputt: nie fatal
        return None
    return ((res or {}).get("row") or {}).get("mpn")


def match_part(part, mpn_override, index):
    """Bestes Factsheet zu einem Bauteil über seinen Bestellschlüssel (part_pattern):
    Kandidaten in der Reihenfolge Bauteil-DB-MPN, Kunden-Override, Library-Name.
    Rückgabe (factsheet, match, (Quelle, Kandidat)) oder None."""
    comp = {"part": part, "mpn_override": mpn_override}
    return part_pattern.best_factsheet(index, part_pattern.candidates(comp, _db_mpn(part)))


def _empty(path):
    return {"source": path, "sheets": [], "n_sheets": 0, "n_components": 0,
            "n_ics": 0, "hits": [], "mcus": [], "connectors": [], "connector_candidates": [],
            "error": None,
            "ex_marker_label": None, "n_ex_markers": 0}


def _evaluate(res, pages, conv, index):
    """Gemeinsame Auswertung aller Quellen. `pages`: [(Blattname, [(RefDes, Part,
    [Pinnamen], MPN)])] - nur echte Bauteile (keine Flags/Ports/Testpunkte). MPN ist die
    Hersteller-Nummer, die der Import kennt (Altium-Parameter, Kunden-Override)."""
    seen = set()                                           # RefDes nur einmal werten
    for pname, parts in pages:
        n_here = 0
        for refdes, part, pin_names, mpn in parts:
            if conv.is_ignored(part) or conv.is_net_tie(part):
                continue
            n_here += 1
            if not refdes or refdes in seen:
                continue
            seen.add(refdes)
            kind = conv.kind_of(refdes, part)
            n_ports = sum(1 for nm in pin_names if _PORT_RE.match((nm or "").upper()))
            if kind == "IC" or n_ports >= MCU_MIN_PORTS:   # SEMI = Transistor/Diode, kein IC
                res["n_ics"] += 1
            hit = match_part(part, mpn, index)
            if hit:
                fs, m, (src, cand) = hit
                res["hits"].append({"refdes": refdes, "part": part, "sheet": pname,
                                    "factsheet": fs["file"], "part_number": fs["part_number"],
                                    "category": fs["category"], "description": fs["description"],
                                    "n_modes": fs["n_modes"], "n_straps": fs["n_straps"],
                                    "n_analog": fs["n_analog"],
                                    # Bestellschlüssel: woran erkannt, welche Optionen
                                    "matched_by": src, "matched_pn": cand,
                                    "options": part_pattern.describe(
                                        fs["part_number"], fs["part_options"], m["options"])})
            if n_ports >= MCU_MIN_PORTS:
                res["mcus"].append({"refdes": refdes, "part": part, "sheet": pname,
                                    "n_ports": n_ports})
        res["sheets"].append({"name": pname, "n_components": n_here})
        res["n_components"] += n_here
    res["n_sheets"] = len(res["sheets"])
    res["hits"].sort(key=lambda h: (refdes_key(h["sheet"] or ""), refdes_key(h["refdes"])))
    res["mcus"].sort(key=lambda m: -m["n_ports"])


def _connector_candidates(connectors, conv):
    """Vorschläge „Stecker aus Einzel-Pins“ (connector_groups.candidates) aus den
    einpoligen Steckern der Probe."""
    import connector_groups
    items = [{"ref": c["refdes"], "part": c["part"], "sheet": c.get("sheet")}
             for c in connectors if c["n_pins"] == 1]
    return connector_groups.candidates(items, conv.is_single_pin_connector)


def probe_sch(sch_path, conv_path=None, factsheet_dir=None, progress=None):
    """Pulsonix-Schaltplan (.sch) überfliegen - derselbe Reader wie im Runner
    (pulsonix_sch). Rückgabe wie probe_edif."""
    import conventions
    import pulsonix_sch
    import build_l1_pulsonix

    def _p(msg, frac=None):
        if progress:
            progress(msg, frac)

    res = _empty(sch_path)
    try:
        _p("Schaltplan wird gelesen …", 0.05)
        doc = pulsonix_sch.load(sch_path)
        conv = conventions.load(conv_path)
        index = factsheet_index(factsheet_dir)
        marker = conv.ex_marker() or {}
        res["ex_marker_label"] = marker.get("label")
        _p("Bauteile werden gezählt …", 0.70)
        insts = doc.of_class("SymbolInstance")
        pages = []
        for page in doc.pages():
            parts = []
            for si in insts:
                comp = doc.get(si.get("component"))
                if si.get("page") != page["_i"] or not comp or comp["_c"] != "Component":
                    continue                               # Masse/Versorgung/Ports/Rahmen
                part = doc.get(comp.get("part")) or {}
                body = doc.get(part.get("body")) or {}
                pins = [pp["s"][0] for rep in ((body.get("reps") or {}).get("items") or [])
                        for g in ((rep.get("gates") or {}).get("items") or [])
                        for pp in ((g.get("pins") or {}).get("items") or [])]
                parts.append((comp["refdes"], part.get("name"), pins,
                              conv.mpn_override(part.get("name"))))
            res["n_ex_markers"] += len(build_l1_pulsonix.marker_circles(doc, page["_i"], marker))
            pages.append((doc.page_name(page), parts))
        _evaluate(res, pages, conv, index)
        conns = {}
        for comp in doc.of_class("Component"):
            pname = (doc.get(comp.get("part")) or {}).get("name")
            if conv.kind_of(comp["refdes"], pname) != "CONN" or conv.is_ignored(pname):
                continue
            part = doc.get(comp.get("part")) or {}
            reps = (((doc.get(part.get("body")) or {}).get("reps") or {}).get("items") or [])
            n = sum(len((rep.get("pins") or {}).get("items") or []) for rep in reps[:1]) or                 sum(len((g.get("pins") or {}).get("items") or [])
                    for rep in reps[:1] for g in ((rep.get("gates") or {}).get("items") or []))
            insts = (comp.get("instances") or {}).get("items") or []
            pg = doc.get(insts[0].get("page")) if insts else None
            conns[comp["refdes"]] = {"refdes": comp["refdes"], "part": part.get("name"),
                                     "n_pins": n, "sheet": doc.page_name(pg) if pg else None}
        res["connectors"] = [conns[k] for k in sorted(conns, key=refdes_key)]
        res["connector_candidates"] = _connector_candidates(res["connectors"], conv)
        _p("Fertig.", 1.0)
    except Exception as e:                                 # nie fatal — der Assistent läuft weiter
        res["error"] = f"{type(e).__name__}: {e}"
    return res


def probe_edif(edif_path, conv_path=None, factsheet_dir=None, progress=None):
    """EDIF überfliegen. Rückgabe-dict:
       {source, sheets[{name,n_components}], n_sheets, n_components, n_ics,
        hits[{refdes,part,sheet,factsheet,part_number,category,description,
              n_modes,n_straps,n_analog}],
        mcus[{refdes,part,sheet,n_ports}], error}
    `progress(msg, frac)` ist optional (GUI-Fortschritt)."""
    import edif
    import build_l1_edif
    import conventions

    def _p(msg, frac=None):
        if progress:
            progress(msg, frac)

    res = _empty(edif_path)
    try:
        _p("Schaltplan wird gelesen …", 0.05)
        tree = edif.parse_file(edif_path)
        _p("Symbole werden ausgewertet …", 0.45)
        cells = build_l1_edif.build_symbols(tree)
        conv = conventions.load(conv_path)
        index = factsheet_index(factsheet_dir)

        # cellRef der Instanz ('&STM32…') gegen den cells-Schlüssel normalisieren —
        # exakt wie in build_l1_edif.build().
        def cid_norm(cid):
            return (cid or "").lstrip("&").upper()
        cells_norm = {cid_norm(k): v for k, v in cells.items()}

        # Grafische Ex-Kennzeichnung der Library (z.B. z. B. gestrichelter Kreis).
        # Hier nur ZÄHLEN — die Zuordnung Kennzeichnung -> Bauteil macht der volle Import.
        marker = conv.ex_marker() or {}
        res["ex_marker_label"] = marker.get("label")

        _p("Bauteile werden gezählt …", 0.70)
        pages, conns = [], {}
        for page in edif.find_all(tree, "page"):
            res["n_ex_markers"] += len(build_l1_edif.marker_circles(page, marker))
            parts = []
            for inst in edif.kids(page, "instance"):
                refdes, cellid, _o, _pt = build_l1_edif.instance_info(inst)
                sym = cells_norm.get(cid_norm(cellid), {})
                if build_l1_edif.cell_role(cellid, sym.get("prefix")) != "component":
                    continue                               # Flags/Ports/Testpunkte zählen nicht
                parts.append((refdes, sym.get("part") or cellid,
                              list((sym.get("ports") or {}).keys()),
                              conv.mpn_override(sym.get("part") or cellid)))
                if refdes and conv.kind_of(refdes, sym.get("part") or cellid) == "CONN":
                    base = build_l1_edif.refdes_base(inst, refdes)
                    e = conns.setdefault(base, {"refdes": base, "part": sym.get("part") or cellid,
                                                "n_pins": 0, "sheet": edif.name_of(page)})
                    e["n_pins"] += len(sym.get("ports") or {}) or 1
            pages.append((edif.name_of(page), parts))
        _evaluate(res, pages, conv, index)
        res["connectors"] = [conns[k] for k in sorted(conns, key=refdes_key)]
        res["connector_candidates"] = _connector_candidates(res["connectors"], conv)
        _p("Fertig.", 1.0)
    except Exception as e:                                 # nie fatal — der Assistent läuft weiter
        res["error"] = f"{type(e).__name__}: {e}"
    return res


def probe_project(source_kind, path, conv_path=None, factsheet_dir=None, progress=None):
    """Mehrblättriges CAD-Projekt (Altium .PrjPCB, KiCad .kicad_pro) überfliegen -
    derselbe Import wie im Runner über schematic_source (L1 je Blattinstanz, Kanäle
    einzeln). Rückgabe wie probe_edif."""
    import conventions
    import schematic_source

    def _p(msg, frac=None):
        if progress:
            progress(msg, frac)

    res = _empty(path)
    try:
        _p("Projekt und Blätter werden gelesen …", 0.05)
        schematic_source.declare_type(path, source_kind)
        src = schematic_source.open_source(path)
        conv = conventions.load(conv_path)
        index = factsheet_index(factsheet_dir)
        _p("Bauteile werden gezählt …", 0.70)
        pages, conns = [], {}
        for page in src.page_names():
            l1 = src.sheet(page, conv)
            parts = []
            for c in l1["components"]:
                if c.get("sheet_block"):
                    continue                               # Blocksymbol, kein Bauteil
                parts.append((c["refdes_base"], c["part"], [q["pin_name"] for q in c["pins"]],
                              c.get("mpn_override")))
                if c["kind"] == "CONN":
                    e = conns.setdefault(c["refdes_base"], {
                        "refdes": c["refdes_base"], "part": c["part"], "n_pins": 0,
                        "sheet": page})
                    e["n_pins"] += len(c["pins"])
            pages.append((page, parts))
        _evaluate(res, pages, conv, index)
        res["connectors"] = [conns[k] for k in sorted(conns, key=refdes_key)]
        res["connector_candidates"] = _connector_candidates(res["connectors"], conv)
        _p("Fertig.", 1.0)
    except Exception as e:                                 # nie fatal — der Assistent läuft weiter
        res["error"] = f"{type(e).__name__}: {e}"
    return res


def probe(source_kind, path, conv_path=None, factsheet_dir=None, progress=None):
    """Einstieg je Schaltplan-Typ (schematic_source.TYPES): 'pulsonix', 'edif',
    'altium' und 'kicad'. Die übrigen Typen liefern eine leere Probe mit Hinweis (der
    Assistent graut sie aus)."""
    if source_kind == "pulsonix":
        return probe_sch(path, conv_path, factsheet_dir, progress)
    if source_kind == "edif":
        return probe_edif(path, conv_path, factsheet_dir, progress)
    if source_kind in ("altium", "kicad"):
        return probe_project(source_kind, path, conv_path, factsheet_dir, progress)
    res = _empty(path)
    res["error"] = f"Import für '{source_kind}' ist noch nicht verfügbar."
    return res


if __name__ == "__main__":                                 # kleine CLI zum Gegenprüfen
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    import schematic_source
    kind = schematic_source.type_from_ext(sys.argv[1])          # CLI: Typ aus der Endung
    r = probe(kind, sys.argv[1], progress=lambda m, f=None: print(f"  … {m}"))
    print(f"\nQuelle: {r['source']}")
    if r["error"]:
        print(f"FEHLER: {r['error']}")
    print(f"{r['n_sheets']} Blätter · {r['n_components']} Bauteile · {r['n_ics']} ICs")
    for s in r["sheets"]:
        print(f"  - {s['name']}: {s['n_components']}")
    print(f"Factsheet-Treffer: {len(r['hits'])}")
    for h in r["hits"]:
        opts = ", ".join(f"{o['name']}={o['value'] if o['value'] is not None else '?'}"
                         for o in h["options"])
        print(f"  - {h['refdes']:6} {h['part']:32} -> {h['factsheet']}"
              + (f"  [{opts}] via {h['matched_by']}" if opts else ""))
    if r["ex_marker_label"]:
        print(f"Ex-Kennzeichnung ({r['ex_marker_label']}): {r['n_ex_markers']}")
    print(f"MCU-Kandidaten: {len(r['mcus'])}")
    for m in r["mcus"]:
        print(f"  - {m['refdes']:6} {m['part']:32} ({m['n_ports']} Portpins)")
