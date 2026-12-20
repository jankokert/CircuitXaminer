"""import_findings.py - Importer-Fakten als kanonische Findings (Runner-Adapter).

Der Importer (build_l1_edif/pdf) schreibt seine Erkenntnisse als Rohdaten ins L1:
`style_findings` = Darstellungs-/Vollständigkeitsmängel (z.B. fehlende Symbol-
geometrie → Platzhalter gezeichnet). Dieser Adapter hebt sie in den EINEN
kanonischen Finding-Strom (findings.py) und damit in findings.json + FindingsDock
(gruppierbar, klickbar). Er analysiert nichts neu: Fakten entstehen im Importer/L1,
die Bewertung (Schema, Level, Locus) entsteht hier in der checks-Ebene.

Level HINWEIS: Import-/Platzhalter-Hinweise betreffen die Vollständigkeit der
Darstellung, nicht die elektrische Prüfung. AUSNAHME: eine 0-Ω-Brücke, die zwei
Pins DESSELBEN Bauteils verbindet, ist keine Darstellungsfrage — sie schließt den
Pfad durch dieses Bauteil kurz (siehe `_LEVEL_OF_KIND`).
"""
from findings import make_finding

CHECKER = "import"

# Compile-Schalter: jede 0-Ω-Brücke über zwei Pins DESSELBEN Bauteils generisch als
# WARNUNG melden. STANDARD AUS, weil die Bauform meistens gewollt ist — gemessen an
# Board A und Board D sind 4 von 5 Treffern legitim: Strap eines GPIO nach GND (R42/R43/
# R45 an D6) und die HF-Verbindung zwischen RF-Ausgang und Antenneneingang desselben
# Moduls (R48 an D23). Ob eine Brücke schädlich ist, hängt vom BAUTEIL ab und gehört
# deshalb ins Factsheet: `require_different_net: [D, S1]` (TMUX1119) meldet genau den
# schädlichen Fall als FEHLER, ohne die legitimen mitzunehmen.
# Der FAKT („überbrückt X (a<->b)") steht unabhängig davon immer im Befundtext.
WARN_ZERO_OHM_BRIDGES_PART = False

# Compile-Schalter: „Pin-Koordinaten fehlen im EDIF-Symbol → Pins aus den Netz-
# Leitungsenden abgeleitet“ (kind pins_from_wires) melden. STANDARD AUS: die
# Rekonstruktion ist zuverlässig (Pulsonix-Multi-Pin-Stecker), der Befund nur Rauschen.
REPORT_PINS_FROM_WIRES = False


def _level(sf):
    if sf.get("kind") == "zero_ohm_bridges_part" and WARN_ZERO_OHM_BRIDGES_PART:
        # Zwei POWER-Netze zusammenlegen (zwei Massepins, VDDIN<->VDDANA) ist auch
        # dann die übliche Bauform und bleibt HINWEIS.
        return "HINWEIS" if sf.get("power_tie") else "WARNUNG"
    return "HINWEIS"


def layout_finding(message):
    """Layout (Bestückungsplan) nicht lesbar -> WARNUNG: der Import ging weiter, aber
    Bestückungsplan und Platinenansicht fehlen."""
    return make_finding(
        CHECKER, "WARNUNG", message, confidence="hoch", tag="LAYOUT",
        justification="Der Schaltplan ist importiert und geprüft; ohne lesbares Layout "
                      "gibt es keinen Bestückungsplan. Layout-Datei und -Typ unter "
                      "Datei ▸ Projekt-Pfade ändern prüfen.")


def check(sheets, label_to_base=None):
    """sheets: {Blatt-Label: L1-Dict}. label_to_base: Blatt-Label -> SVG-Dateibasis
    (für main_pos.sheet, wo eine Position vorliegt)."""
    label_to_base = label_to_base or {}
    findings = []
    for label, l1 in sheets.items():
        base = label_to_base.get(label, label)
        for sf in l1.get("style_findings", []):
            if sf.get("kind") == "pins_from_wires" and not REPORT_PINS_FROM_WIRES:
                continue
            refdes = sf.get("refdes")
            issue = sf.get("issue") or "Import-Hinweis"
            pos = sf.get("pos_grid")
            main_pos = {"sheet": base, "grid": list(pos)} if pos else None
            refs = [refdes] if refdes else []
            hint = sf.get("hint")
            if sf.get("kind") == "zero_ohm_bridges_part":
                bridged = sf.get("bridged") or []
                refs += [b["refdes"] for b in bridged if b.get("refdes")]
                hint = (
                    "Die 0-Ω-Brücke liegt über zwei Pins desselben Bauteils (%s) und "
                    "schließt dessen Pfad kurz — das Bauteil ist damit wirkungslos. "
                    "Häufige Ursache: die Brücke ist als Bestückungsoption gedacht, das "
                    "'nicht bestückt' steht aber nur als Text im Schaltplan und fehlt als "
                    "Attribut, sodass sie im Export bestückt erscheint. Prüfen und im CAD "
                    "korrigieren.%s" % (
                        ", ".join("%s %s<->%s" % (b["refdes"], b["pin_a"], b["pin_b"])
                                  for b in bridged),
                        "" if not hint else " — " + hint))
            findings.append(make_finding(
                CHECKER, _level(sf), issue, confidence="hoch",
                main_ref=refdes, main_pos=main_pos,
                refs=refs,
                copyables=sf.get("copyables"),           # z.B. beibehaltener Netzname (NetTie)
                tag="IMPORT", justification=hint, sheet=label))
    return {"findings": findings}
