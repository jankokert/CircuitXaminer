"""zero_wire_pin_connection_check.py - Null-Leitungs-Verbindungen als HINWEIS.

Ein Versorgungs-/Signalsymbol (oder ein zweiter Pin) liegt EXAKT auf einem
Bauteilpin, ohne gezeichnete Leitung dazwischen (klassische Altium-/Pulsonix-
Konvention: z.B. das 3V3-Symbol direkt am Pin). Der Importer
(build_l1_edif.detect_zero_wire_pin_connections) legt diese Berührpunkte als
l1['zero_wire_pin_connections'] ab; hier werden sie pin-genau lokalisierbar gemeldet.

Level HINWEIS: ein kleines Zeichenproblem (die Verbindung ist elektrisch da, aber
nicht sichtbar gezeichnet) — INFO bleibt reinen Erkennungen vorbehalten (findings.py).
Jedes Finding trägt
main_pin {refdes,pin} (bevorzugt) und main_pos {sheet,grid} (Koordinaten-Fallback),
sodass der Viewer pin-genau hinzoomt und markiert.

Interner Schalter SUMMARY_ONLY (Standard an): die Einzelbefunde bleiben still,
stattdessen EIN HINWEIS mit der Anzahl und der Liste aller betroffenen RefDes
(`summarize`). Der Adapter fasst VORHER die Kanäle wiederholter Blätter zusammen
(ProjectContext.fold) - so steht in der Liste „D4 (Kanäle A, B, C, D)“ statt D4A … D4D.
"""
from findings import make_finding, sort_refs

CHECKER = "zero_wire_pin_connection_check"

# True = nur EIN Sammel-HINWEIS (Anzahl + RefDes-Liste), keine Einzelbefunde je Pin.
SUMMARY_ONLY = True


def check(sheets, label_to_base=None):
    """sheets: {Blatt-Label: L1-Dict}. label_to_base: Blatt-Label -> SVG-Dateibasis
    (für main_pos.sheet, damit der Viewer das richtige Blatt trifft)."""
    label_to_base = label_to_base or {}
    findings = []
    for label, l1 in sheets.items():
        base = label_to_base.get(label, label)
        for z in l1.get("zero_wire_pin_connections", []):
            refdes, pin = z.get("refdes"), z.get("pin")
            net, kind, pin_name = z.get("net"), z.get("kind"), z.get("pin_name")
            pinlbl = pin_name if (pin_name and str(pin_name) != str(pin)) else pin
            if net:
                msg = (f"Null-Leitungs-Verbindung: {refdes}.{pin} ({pinlbl}) liegt direkt "
                       f"auf Symbol '{net}' ({kind}) — keine gezeichnete Leitung.")
            else:
                msg = (f"Null-Leitungs-Verbindung: {refdes}.{pin} ({pinlbl}) berührt einen "
                       f"weiteren Pin direkt — keine gezeichnete Leitung.")
            findings.append(make_finding(
                CHECKER, "HINWEIS", msg, confidence="hoch",
                main_ref=refdes, main_net=net,
                main_pin={"refdes": refdes, "pin": pin},
                main_pos={"sheet": base, "grid": list(z["pos_grid"])},
                refs=[refdes], nets=[net] if net else (),
                tag="ZEROLEN", sheet=label))
    return {"findings": findings}


def summarize(findings):
    """Einzelbefunde -> EIN Sammel-HINWEIS (Schalter SUMMARY_ONLY), sonst unverändert.
    Ein zur Blatt-Vorlage zusammengefasster Befund (`template`) zählt je Kanal und
    erscheint in der Liste einmal mit seinen Kanälen."""
    if not (SUMMARY_ONLY and findings):
        return findings
    names, refs, n = {}, set(), 0
    for f in findings:
        t = f.get("template")
        n += len(t["channels"]) if t else 1
        refs |= set(f.get("refs") or [f["main_ref"]])
        if t:
            names[t["main_ref"]] = f"{t['main_ref']} (Kanäle {', '.join(t['channels'])})"
        else:
            names.setdefault(f["main_ref"], f["main_ref"])
    shown = [names[k] for k in sort_refs(names)]
    return [make_finding(
        CHECKER, "HINWEIS",
        f"{n} Null-Leitungs-Verbindung(en) an {len(refs)} Bauteil(en) — "
        f"Symbol/Pin liegt direkt am Pin, keine gezeichnete Leitung: {', '.join(shown)}",
        confidence="hoch", refs=refs, tag="ZEROLEN")]
