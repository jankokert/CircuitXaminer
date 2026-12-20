"""
netmodel.py - globales, hierarchie-flaches Netzmodell (Stufe 0).

Der Schaltplan ist hierarchisch: ein TOP-Blatt (Zoom-Out mit Blocksymbolen) plus je ein
Detailblatt pro Funktionsblock. Für JEDE blattübergreifende Frage - Ex-Nachweis,
Spannungs-Propagation, L2-Blockgraph - muss die Konnektivität über ALLE Blätter auf
EINE Ebene gebracht werden. Genau das ist dieses Modul, und sonst nichts:

GRUNDWAHRHEIT (an Board A verifiziert): Die Blocksymbole auf TOP verbinden NICHTS
elektrisch (0 portRef-joins mit instanceRef auf Block-Instanzen). Die Cross-Sheet-
Konnektivität läuft zu 100 % über den NETZNAMEN (Off-Page-/Global-Labels,
case-sensitiv: Netz `Vin`, Symbolport `VIN`). Damit ist Stufe 0 rein deterministisch:

    Globales Netz = Union aller gleichnamigen Blatt-Netze über alle Blätter.

Kein Layout, KEINE Ex-Filterung - das ist das Fundament, auf dem aufsetzen:
  `build_exbd.py`  Ex-Teilgraph + Grenzklemmen (Stufe B)
  `build_l2.py`    Blockgraph + galvanische Domänen
  `netlevels.py`   Spannungs-Propagation (funktionale Ebene)

Historie: bis 2026-09-28 lag dieser Teil in `build_exbd.py` und trug damit einen
Ex-Namen, obwohl fünf seiner dreizehn Konsumenten nur `is_power_net` brauchten.

Aufruf: netmodel.py <datei.edf|.sch> <out_model.json>
"""
import sys
import json
from collections import defaultdict

import conventions
import build_l1_edif
import potentials
import schematic_source


def block_of_page(page_name, tops=()):
    """Blatt-Name -> Block-Kürzel: 'B6:Page1' -> 'B6'. Das Wurzelblatt bekommt das
    kanonische Kürzel TOP, auch wenn es im CAD anders heißt (Board D: '19')."""
    return build_l1_edif.block_of_page(page_name, tops)


def is_power_net(name):
    """Versorgungs-/Masse-Netz? Solche Netze sind global und dürfen die Ex-
    Zugehörigkeit NICHT propagieren (sonst wird jeder Abblock-C über GND
    hineingezogen). Antwort aus der zentralen Potential-Tabelle (Symbol vor Name),
    siehe potentials.py."""
    return potentials.is_rail(name)


def build(src_path, conv=None, bom_report=None, on_sheets=None):
    """`src_path`: Schaltplan-Quelle (.sch nativ oder EDIF, siehe schematic_source)."""
    conv = conv or conventions.load()
    src = schematic_source.open_source(src_path)
    page_names = src.page_names()
    tops = src.top_page_names()                        # Wurzelblatt: Container, keine Schaltung
    block_cells = src.block_cells()                    # Bx -> Funktions-Cell

    # --- Alle Blätter EINMAL zu L1 (vorgeparste Quelle durchreichen) --------------
    sheets = {}
    for pn in page_names:
        sheets[pn] = src.sheet(pn, conv)
    if build_l1_edif.SKIP_EMPTY_SHEETS:                 # Dokumentationsblätter (0 Bauteile)
        for pn in [k for k, l1 in sheets.items() if build_l1_edif.is_empty_sheet(l1)]:
            del sheets[pn]
        page_names = [pn for pn in page_names if pn in sheets]

    # Deklarierten Attribut-Report (project.cix inputs.bom_report) anwenden -> vollständige
    # Ex-Daten (inkl. Testpunkt-con und im EDF unsichtbarer Ex), konsistent zum Runner.
    # KEIN Glob-Fallback: ist ein Pfad angegeben, muss er stimmen (merge_report.apply wirft
    # sonst). Ohne bom_report (Standalone/Debug) wird nicht gemergt.
    if bom_report:
        import merge_report
        merge_report.apply(sheets, bom_report)
    # Haken für Aufsetzer, die die Blatt-L1 noch anfassen müssen, BEVOR die 0R
    # aufgelöst werden: `build_exbd` trägt hier die Ex-BOM ein (Design-Intent,
    # führend). Die Reihenfolge ist zwingend — ein 0 Ω MIT Ex-Attribut ist eine
    # erklärte Domänengrenze und darf nicht zum Short werden. Der Haken hält
    # dieses Ex-Wissen trotzdem aus der Stufe 0 heraus.
    if on_sheets:
        on_sheets(sheets)

    if schematic_source.zero_ohm_mode(src_path) != "off":
        for l1 in sheets.values():                     # bestückte 0R als Short (nach CSV-Merge;
            build_l1_edif.replace_zero_ohm(l1, conv)   # DNP bleibt offen)

    # --- Blöcke (für späteren Kollaps + Layout-Anker) ---------------------------
    blocks = []
    for pn in sorted(page_names):
        blk = block_of_page(pn, tops)
        blocks.append({
            "block": blk,
            "page": pn,
            "cell": block_cells.get(blk),              # None für TOP
            "n_components": len(sheets[pn]["components"]),
        })

    # --- Bauteile global (jedes mit Block/Blatt-Herkunft) --------------------------
    # Block-SYMBOLE (B1..B8) auf TOP sind Container, keine Bauteile -> raus. Erkennung:
    # Refdes ist ein Block-Kürzel mit eigenem Detailblatt.
    block_ids = {b["block"] for b in blocks if b["block"] != build_l1_edif.TOP_BLOCK}
    components = []
    for pn, l1 in sheets.items():
        blk = block_of_page(pn, tops)
        for c in l1["components"]:
            if blk == build_l1_edif.TOP_BLOCK and c["refdes"] in block_ids:
                continue                               # Blocksymbol, kein Bauteil
            components.append({
                "refdes": c["refdes"], "refdes_base": c["refdes_base"],
                "kind": c["kind"], "part": c.get("part"),
                "value_display": c.get("value_display"), "value_si": c.get("value_si"),
                "block": blk, "sheet": pn,
                "ex": c.get("ex"),                     # ja | con | docu | None (maßgeblich)
                "ex_source": c.get("ex_source"),       # exbom | grafik | report | cad | projekt | None
                "ex_orig": c.get("ex_orig", c.get("ex")),               # Wert aus dem CAD
                "ex_orig_source": c.get("ex_orig_source", c.get("ex_source")),
                "ex_relevant": c.get("ex_relevant", False),
                # NICHT BESTÜCKT (kein Eintrag im Attribut-Report) = elektrisch OFFEN.
                # Muss mit ins Modell: die Ex-Analysen trennen
                # daran die Parameter-Domänen. Fehlte das Feld, leitete jedes DNP-Bauteil
                # und zog beide Seiten in dieselbe Netzklasse.
                "dnp": c.get("dnp", False),
                "placeholder": c.get("placeholder", False),
                "net_tie": c.get("net_tie", False),    # NetTie: im ExBD immer gezeichnet
                # Steckbrücke (Subtyp aus der Library-Konvention): die Spannungsebene
                # reicht über sie hinweg ein Niveau als Vorschlag weiter (netlevels).
                "device_subtype": c.get("device_subtype"),
            })

    # --- NETZE global: Union per exaktem Namen über alle Blätter ------------------
    gnets = {}                                          # name -> aggregiert
    for pn, l1 in sheets.items():
        for net in l1["nets"]:
            nm = net["name"]
            if nm is None:
                continue
            g = gnets.setdefault(nm, {"name": nm, "sheets": set(), "nodes": [], "_seen": set()})
            g["sheets"].add(pn)
            for nd in net["nodes"]:
                key = (nd["refdes"], nd.get("pin"))     # ein Bauteil-Pin einmal
                if key in g["_seen"]:
                    continue
                g["_seen"].add(key)
                g["nodes"].append({"refdes": nd["refdes"], "pin": nd.get("pin"),
                                   "pin_name": nd.get("pin_name"), "sheet": pn})

    nets = []
    for nm, g in sorted(gnets.items()):
        sh = sorted(g["sheets"])
        nets.append({
            "name": nm,
            "sheets": sh,
            "is_cross_sheet": len(sh) > 1,             # über Blattgrenze = Interconnect
            "n_nodes": len(g["nodes"]),
            "nodes": g["nodes"],
        })
    net_names = set(gnets)

    # --- Grenzflags (Off-Page-Connectoren) -> Cross-Sheet-Brücken prüfen ----------
    # Jeder Flag-Name sollte ein globaler Netzname sein. Klassifikation gegen die
    # Netznamen, damit nur ECHTE Waisen ein Finding werden (nicht Bus-/Schreibweisen):
    #   resolved  - Flag-Name ist exakt ein Netz (Verbindung ok).
    #   variant   - nur Gross/Klein bzw. Namensvariante (VIN<->Vin, DISPLAY_GPIO<->_GPIO1);
    #               das eigentliche Netz stitcht, das Label ist kosmetisch.
    #   bundle    - Bus-/Buendel-Label mit Member-Netzen (LINE->LINE_P/N, AIN->AIN_0..);
    #               die Konnektivität läuft über die Member.
    #   unresolved- gar kein passendes Netz (z.B. LCD_EN) -> Finding.
    flag_sheets = defaultdict(set)
    for pn, l1 in sheets.items():
        for sr in l1.get("signal_refs", []):
            if sr.get("name"):
                flag_sheets[sr["name"]].add(pn)

    net_names_lc = {n.lower() for n in net_names}

    def classify_flag(name):
        if name in net_names:
            return "resolved"
        lc = name.lower()
        if any(nn.startswith(name + "_") or nn.lower().startswith(lc + "_") for nn in net_names):
            return "bundle"                            # Member-Netze mit Trenner
        if lc in net_names_lc or any(nn.lower().startswith(lc) and nn.lower() != lc
                                     for nn in net_names_lc):
            return "variant"                           # Gross/Klein oder Präfix-Variante
        return "unresolved"

    flag_classes = defaultdict(list)
    for n in sorted(flag_sheets):
        flag_classes[classify_flag(n)].append(n)

    findings = []
    for n in flag_classes["unresolved"]:
        findings.append({
            "kind": "boundary_flag_unresolved",
            "name": n,
            "sheets": sorted(flag_sheets[n]),
            "issue": f"Grenzflag/Off-Page-Label '{n}' ist auf keinem Blatt ein Netzname "
                     f"-> keine Cross-Sheet-Verbindung ableitbar.",
            "hint": "Das Label benennt vermutlich ein Netz mit abweichendem internen Namen "
                    "oder ist unverbunden. Im CAD den Off-Page-Connector prüfen (Netzname "
                    "== Label).",
        })
    # Geometrie-Findings der Blätter durchreichen (Platzhalter/fehlende Pins)
    for pn, l1 in sheets.items():
        for sf in l1.get("style_findings", []):
            findings.append({**sf, "kind": sf.get("kind", "sheet_style"), "sheet": pn})

    cross = [n for n in nets if n["is_cross_sheet"]]

    # Masse-/Versorgungspotentiale: EINE Tabelle für alle (Symbol vor Name). Das zuletzt
    # gebaute Modell ist das aktive — Runner und App aktivieren beim Laden aus dem Cache.
    pot = potentials.activate(potentials.build(nets, sheets))

    return {
        "level": "Netzmodell-0 (global, hierarchie-flach; Konnektivität per Netzname)",
        "source": {"schematic": src_path, "kind": src.kind, "sheets": sorted(page_names)},
        "blocks": blocks,
        "components": components,
        "nets": nets,
        "boundary_flags": {k: flag_classes[k]
                           for k in ("resolved", "variant", "bundle", "unresolved")},
        "findings": findings,
        "potentials": pot,
        # Blatt-L1s als Arbeitsdaten für Aufsetzer (build_exbd braucht sie für den
        # Ex-Teilgraphen). Unterstrich = nicht Teil des Artefakts, die CLI wirft es weg.
        "_sheets": sheets,
        "stats": {
            "n_sheets": len(page_names),
            "n_blocks": len([b for b in blocks if b["block"] != build_l1_edif.TOP_BLOCK]),
            "n_components": len(components),
            "n_nets": len(nets),
            "n_cross_sheet_nets": len(cross),
            "n_unresolved_flags": len(flag_classes["unresolved"]),
        },
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    model = build(sys.argv[1])
    model.pop("_sheets", None)
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        json.dump(model, fh, ensure_ascii=False, indent=1)
    s = model["stats"]
    print(f"{sys.argv[2]}: {s['n_sheets']} Blatt/Blaetter, {s['n_components']} Bauteile, "
          f"{s['n_nets']} Netze ({s['n_cross_sheet_nets']} blattuebergreifend).")
