"""
potential_check.py - Masse- und Versorgungspotentiale gegen ihre Symbole prüfen.

Grundlage ist die zentrale Potential-Tabelle (`model["potentials"]`, siehe
capabilities/schematic/potentials.py) samt der galvanischen Domänen aus L2. Der Mensch
erkennt Masse und Versorgung am SYMBOL — fehlt es, ist der Schaltplan an dieser
Stelle nicht eindeutig lesbar.

Regeln:
  1. Masse ohne GND-Symbol      Netzname deutet auf Masse (GND, AGND, DGND, GND_Meas …),
                                aber nirgends hängt ein GND-Symbol      -> WARNUNG
                                (gerechnet wird trotzdem mit Masse).
  2. Domäne ohne Masse          eine galvanische Domäne hat gar kein Masse-Netz; das
                                Bezugspotential ist nur abgeleitet (_N eines Paars bzw.
                                am Steckverbinder)                     -> WARNUNG
  3. Versorgung ohne Symbol     eine Versorgung mit eigener QUELLE (Spannung im Namen,
                                in project.cix erklärt, Factsheet-Pin, Regler-Ausgang
                                über den FB-Teiler), die auf mehreren Blättern (ohne
                                TOP) oder von mehreren ICs genutzt wird -> WARNUNG
                                KEIN Befund: lokale Hilfsspannungen (nur Puffer-C am
                                eigenen IC, z.B. VDDUSB), geschaltete/gefilterte
                                Schienen (FUNC-Herkunft „propagiert“, z.B. 8V0 hinter
                                einem Schalter) und Netze, die nur am Namen nach
                                Versorgung aussehen (z.B. 'EE_VCC' aus einem MCU-Pin).

Aufruf: aus dem Runner (check(model, levels, detections)).
"""
from collections import defaultdict

from findings import make_finding, sort_refs

CHECKER = "potential_check"

_ORIGIN_TEXT = {"diff_paar": "das _N-Netz des differentiellen Paars",
                "stecker": "das Netz am Steckverbinder mit den meisten Anschlüssen"}


def _fmt_v(v):
    return f"{v:g} V".replace(".", ",") if isinstance(v, (int, float)) else None


def check(model, levels=None, detections=None):
    """Findings zu Masse/Versorgung ohne Symbol. `levels` = FUNC-Ebene
    (net_attrs_functional), `detections` = Teiler-Erkennungen (voltage_divider_check)."""
    table = (model or {}).get("potentials") or {}
    pot = table.get("nets") or {}
    if not pot:
        return {"findings": []}
    levels = levels or {}
    detections = detections or []
    findings = []
    nets = {n["name"]: n for n in model.get("nets") or [] if n.get("name")}
    kind = {c["refdes"]: (c.get("kind") or "").upper() for c in model.get("components") or []}

    # --- 1. Masse ohne GND-Symbol ------------------------------------------------------
    for nm, e in sorted(pot.items()):
        if e["role"] == "ground" and not e["symbol"]:
            findings.append(make_finding(
                CHECKER, "WARNUNG",
                f"Masse-Netz '{nm}' trägt kein GND-Symbol — erkannt nur am Netznamen. Jede "
                f"Masse einer galvanischen Domäne braucht ein GND-Symbol; im CAD ergänzen. "
                f"Geprüft wird bis dahin mit '{nm}' als Masse.",
                confidence="hoch", main_net=nm, nets=[nm], tag="ground"))

    # --- 2. Galvanische Domäne ohne Masse ----------------------------------------------
    # Eine „Domäne“, deren Netze nur Steckerpins erreichen (Signal auf dem Stecker, das auf
    # dieser Platine nirgends hinführt), ist keine Schaltung und braucht keine Masse.
    # Netz -> Domäne aus der Potential-Tabelle (attach_domains, case-insensitiv wie
    # build_l2._norm); daraus die Bauteile je Domäne.
    refs_of = defaultdict(set)
    for nm, n in nets.items():
        dom = (table.get("net_domain") or {}).get(nm.upper())
        refs_of[dom] |= {nd.get("refdes") for nd in n.get("nodes") or [] if nd.get("refdes")}

    def connector_only(d):
        refs = refs_of.get(d.get("domain")) or set()
        return bool(refs) and all(kind.get(r) == "CONN" for r in refs)

    for d in table.get("domains") or []:
        if d.get("grounds") or d.get("grounds_without_symbol") or connector_only(d):
            continue
        ref, origin = d.get("reference"), d.get("reference_origin")
        how = _ORIGIN_TEXT.get(origin)
        tail = (f"Als Bezugspotential gilt '{ref}' ({how})." if ref and how else
                "Ein Bezugspotential ist nicht ableitbar.")
        findings.append(make_finding(
            CHECKER, "WARNUNG",
            f"Galvanische Domäne '{d.get('label') or d.get('domain')}' hat kein Masse-Netz mit GND-Symbol. "
            f"{tail} Im CAD die Masse dieser Domäne mit einem GND-Symbol kennzeichnen.",
            confidence="mittel", main_net=ref, nets=[ref] if ref else [], tag="ground"))

    # --- 3. Versorgung mit Quelle, mehrfach genutzt, ohne Symbol -----------------------
    mids = {d.get("mid") for d in detections if d.get("mid")}
    reg_out = {d.get("top"): d for d in detections
               if d.get("type") == "A" and d.get("top")}
    top_pages = {b.get("page") for b in model.get("blocks") or [] if b.get("block") == "TOP"}
    cands = {nm for nm, a in levels.items() if (a or {}).get("v_nom")} | set(reg_out)
    for nm in sorted(cands):
        e = pot.get(nm) or {}
        if e.get("symbol") or e.get("role") == "ground" or nm in mids or nm not in nets:
            continue
        lv = levels.get(nm) or {}
        origin = lv.get("origin") or ""
        # QUELLE nötig: eigene Spannungsabsicht oder Regler-Ausgang. „propagiert“ heißt
        # geschaltet/gefiltert aus einer anderen Schiene — dafür braucht es kein Symbol.
        if not (nm in reg_out or origin in ("netzname", "deklariert")
                or origin.startswith("factsheet:")):
            continue
        n = nets[nm]
        sheets = [s for s in n.get("sheets") or [] if s not in top_pages]
        ics = sort_refs({nd["refdes"] for nd in n.get("nodes") or []
                         if kind.get(nd["refdes"]) == "IC"})
        if len(sheets) < 2 and len(ics) < 2:
            continue                                       # lokale Hilfsspannung
        v = _fmt_v(lv.get("v_nom"))
        use = (f"auf {len(sheets)} Blättern ({', '.join(sheets)})" if len(sheets) >= 2
               else f"von {len(ics)} ICs ({', '.join(ics)})")
        findings.append(make_finding(
            CHECKER, "WARNUNG",
            f"Versorgung '{nm}'{f' ({v})' if v else ''} wird {use} genutzt, trägt aber kein "
            f"Versorgungssymbol. Eine Schiene, an der weitere Schaltungsteile hängen, sollte "
            f"im CAD ein Power-Symbol bekommen.",
            confidence="mittel", main_net=nm, nets=[nm], refs=ics, tag="supply"))
    return {"findings": findings}
