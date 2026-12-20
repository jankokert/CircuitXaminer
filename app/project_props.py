"""
project_props.py - Eigenschaften des Projekts und die Ex-Spezifikation als `Sheet`
(ohne Qt).

Projekt: was die Projektdatei sagt (Eingaben, Wissen, Ausgaben, nur lesen) und was man
dort einstellt (Projektdaten, Import, Spannungen, Steckerbelegungen) in EINER Liste.
Jede bearbeitbare Zeile trägt ihren vollen Pfad in der Projektdatei.

Ex-Spezifikation: der Block `intrinsic_safety:` (Ex-Spur im Kern: die Angaben zum Gerät
sind Eingaben, keine Ex-Algorithmen).
"""
from __future__ import annotations

import os

from inspector_model import Field, Sheet, Subject, Target, group, groups, ro
import pinout_config
import project_info
import render_layout
import schematic_source

PROJECT = "project"                                   # Ablage: die Projektdatei


def _t(*path):
    return Target(PROJECT, tuple(path))


def _rel(proj_dir, p):
    """Absoluten Ausgabepfad -> relativ zu xaminer/."""
    if not p:
        return "—"
    try:
        return os.path.relpath(p, proj_dir).replace("\\", "/")
    except ValueError:
        return p


def project_sheet(man, proj_dir, *, summary=None, input_exists=None, report_path=None,
                  findings_path=None, libraries=(), info=None) -> Sheet:
    """Sheet „Projekt“. `input_exists(deklarierter Pfad) -> bool` prüft eine Eingabe,
    `libraries` = [{rel, name}] der Library-Konventionen, `info` = wirksame Projektdaten
    (`project_info.effective`)."""
    s = summary or {}
    inp = man.get("inputs") or {}
    info = info or {}

    def declared(decl):                               # deklarierter Pfad + Existenz
        if not decl:
            return "— (nicht deklariert)"
        ok = input_exists(decl) if input_exists else None
        return f"{decl}   {'✓' if ok else '✗ FEHLT'}" if ok is not None else decl

    cad = inp.get("cad_type")
    fmt = (schematic_source.format_for(cad, inp.get("schematic"))
           if cad in schematic_source.CAD_TYPES else None)
    sp_type = (schematic_source.TYPES.get(fmt) or {}).get("label", "CAD-System fehlt")
    inputs = [ro(f"Schaltplan ({sp_type})", declared(inp.get("schematic")))]
    if fmt == "edif" or inp.get("bom_report"):
        inputs.append(ro("BOM-Report", declared(inp.get("bom_report"))))
    pms = inp.get("pin_maps") or []
    inputs += ([ro(f"Pin-Map {i + 1}", declared(p)) for i, p in enumerate(pms)]
               or [ro("Pin-Maps", "— (keine deklariert)")])

    isafe = man.get("intrinsic_safety") or {}
    app = isafe.get("apparatus") or {}
    ex_txt = ("— (kein intrinsic_safety-Block)" if not isafe else
              f"{app.get('type', '?')} · {app.get('protection_level', '?')} · "
              f"{app.get('gas_group', '?')}   (intrinsic_safety in der Projektdatei)")

    imp = schematic_source.import_options(man.get("import"))
    pc = man.get("power") or {}
    pinouts = []
    for e in pinout_config.manifest_entries(man):
        x = e["connector"]
        pinouts += [ro(x, pinout_config.entry_text(e)),
                    Field(f"{x} ändern …", kind="button", action="pinout.edit", arg=x),
                    Field(f"{x} entfernen", kind="button", action="pinout.remove", arg=x)]
    pinouts.append(Field("+ Stecker zuordnen …", kind="button", action="pinout.edit", arg=""))

    return Sheet(Subject("project"), man.get("project") or os.path.basename(proj_dir), groups=groups(
        group("project", "Projekt", [
            ro("Beschreibung", man.get("description")),
            ro("Stand", s.get("generated")),
            ro("Bilanz", f"{s.get('n_err', '?')} FEHLER · {s.get('n_warn', '?')} WARNUNG"),
            ro("Projektordner", proj_dir)]),
        group("project.data", "Projektdaten", [
            Field("Library", man.get("conventions"), kind="enum",
                  options=tuple(lib["rel"] for lib in libraries),
                  labels={lib["rel"]: lib["name"] for lib in libraries},
                  tip="Library-Konvention (knowledge/customers): RefDes-Kennbuchstaben, "
                      "generische Teile, MPN-Overrides, Attributnamen. Bestimmt auch die "
                      "Library-Teile der Bauteil-DB. Wirkt beim nächsten Neu-Import.",
                  target=_t("conventions"))]
            + [Field(label, info.get(key), kind="text",
                     target=_t(project_info.INFO_BLOCK, key))
               for key, label in project_info.INFO_FIELDS]),
        group("project.import", "Import (wirkt beim nächsten Neu-Import)", [
            Field("0-Ω-Widerstände verschmelzen", imp["zero_ohm_short"], kind="enum",
                  options=tuple(schematic_source.ZERO_OHM_MODES),
                  labels=dict(schematic_source.ZERO_OHM_MODES),
                  tip="Bestückte 0-Ω-Widerstände durch eine Leitung ersetzen und die beiden "
                      "Netze vereinen. Unbestückte und solche mit Ex-Attribut (erklärte "
                      "Domänengrenze) bleiben Bauteil.",
                  target=_t("import", "zero_ohm_short")),
            Field("NetTies (Sternpunkte) verschmelzen", imp["merge_net_ties"], kind="bool",
                  tip="Aus: der NetTie bleibt Bauteil, die beiden Netznamen bleiben getrennt "
                      "(das ExBD zeigt die Trennstelle). An: die berührten Netze werden zu "
                      "EINEM vereint und das Symbol durch eine Leitung ersetzt.",
                  target=_t("import", "merge_net_ties"))]),
        # Die Spannungen der Schienen stellt der Navigator-Eintrag „Spannungs-Rails“ ein
        # (rails_sheet); hier nur die Toleranz, die für alle gilt.
        group("project.power", "Spannungen", [
            Field("v_tol_default", pc.get("v_tol_default"), kind="float",
                  target=_t("power", "v_tol_default"),
                  tip="Erlaubte relative Abweichung bei Spannungsvergleichen; zugleich der "
                      "Bereich einer Schiene ohne erklärten Bereich (Nennwert ± v_tol_default).")]),
        group("project.pcb", "Leiterplatte", [
            Field("Lötstopplack", (man.get("pcb") or {}).get("solder_mask")
                  or render_layout.SOLDER_MASK_DEFAULT, kind="enum",
                  options=tuple(render_layout.SOLDER_MASKS),
                  labels={k: v["label"] for k, v in render_layout.SOLDER_MASKS.items()},
                  tip="Farbe des Lötstopplacks in der Platinenansicht des Bestückungsplans "
                      "(PCB-Oberfläche); der Bestückungsdruck folgt passend weiß bzw. "
                      "schwarz. Wirkt sofort.",
                  target=_t("pcb", "solder_mask"))] if inp.get("layout") else []),
        group("project.pinouts", "Steckerbelegung", pinouts),
        group("project.inputs", "Eingaben (relativ zu xaminer/)", inputs),
        group("project.knowledge", "Wissen (global)", [
            ro("Konventionen", man.get("conventions")),
            ro("Factsheets", "knowledge/factsheets"),
            ro("Eigensicherheit", ex_txt)]),
        group("project.outputs", "Ausgabe (generiert, unter xaminer/)", [
            ro("Report", _rel(proj_dir, report_path)),
            ro("Findings", _rel(proj_dir, findings_path)),
            ro("Renderings", "renderings/"),
            ro("Import L1 / L2", "import_L1/  ·  import_L2/")])))


def ex_spec_sheet(man) -> Sheet:
    """Sheet „Ex-Spezifikation“: Angaben zum Gerät (bearbeitbar) und die erklärten
    Interfaces (Übersicht). Domänen und Barrieren leitet die Analyse ab (Ex-Navigator)."""
    isafe = man.get("intrinsic_safety") or {}
    app = isafe.get("apparatus") or {}
    ifaces = isafe.get("interfaces") or []

    def apparatus(key, label, kind="enum", options=()):
        return Field(label, app.get(key), kind=kind, options=options,
                     target=_t("intrinsic_safety", "apparatus", key))

    overview = ([ro("intrinsic_safety", "— (kein Block in der Projektdatei)")] if not isafe
                else [ro("Anzahl", len(ifaces))] + [
                    ro(i.get("name") or "?",
                       f"{i.get('direction') or '—'} · {len(i.get('members') or [])} Klemmen"
                       + (f" · Ui {i['Ui']:g} V" if isinstance(i.get("Ui"), (int, float))
                          else "")) for i in ifaces])
    return Sheet(Subject("ex_spec"), "Ex-Spezifikation", groups=groups(
        group("ex.apparatus", "Gerät", [
            apparatus("protection_level", "Schutzniveau", options=("ia", "ib", "ic")),
            apparatus("gas_group", "Gasgruppe", options=("IIC", "IIB", "IIA", "I")),
            apparatus("type", "Typ", options=("eigensicher", "zugehörig")),
            apparatus("standard", "Norm", kind="text")]),
        group("ex.interfaces", "Interfaces", overview)))


# ------------------------------------------------------------------ Spannungs-Rails
RAILS = "rails"                                       # Ablage: power.rail_voltages (je Rail)
RAIL_FORMAT = ("Nennwert „3,3“, Bereich „9,6…15“ (umschaltbare Schiene) oder beides "
               "„15 (9,6…15)“; leer = nicht erklärt (dann gilt, was erkannt ist).")


def _v(x):
    return f"{float(x):g}".replace(".", ",")


def rail_text(value) -> str:
    """Eintrag aus power.rail_voltages -> Eingabetext: '3,3', '9,6…15', '15 (9,6…15)'."""
    if value is None:
        return ""
    if not isinstance(value, dict):
        return _v(value)
    rng = (f"{_v(value['min'])}…{_v(value['max'])}"
           if value.get("min") is not None and value.get("max") is not None else "")
    if value.get("nom") is None:
        return rng
    return f"{_v(value['nom'])} ({rng})" if rng else _v(value["nom"])


def parse_rail_text(text):
    """Eingabetext -> (Wert für power.rail_voltages, Fehlertext). Leer -> (None, None):
    die Erklärung entfällt. Zahlen mit Komma oder Punkt, „V“ darf dabeistehen; Bereich
    mit „…“, „..“ oder „bis“."""
    import re
    import netlevels                                  # Prüfregeln eines Eintrags (eine Stelle)
    t = (text or "").strip()
    if not t:
        return None, None
    t = re.sub(r"\s*[vV]\b", "", t).replace(",", ".")
    t = re.sub(r"\s*(?:…|\.\.\.?|\bbis\b)\s*", "…", t)
    num = r"[-+]?\d+(?:\.\d+)?"
    m = (re.fullmatch(rf"({num})", t) or re.fullmatch(rf"({num})…({num})", t)
         or re.fullmatch(rf"({num})\s*\(\s*({num})…({num})\s*\)", t))
    if not m:
        return None, f"„{text}“ nicht lesbar — {RAIL_FORMAT}"
    g = [float(x) for x in m.groups()]
    value = (g[0] if len(g) == 1 else {"min": g[0], "max": g[1]} if len(g) == 2
             else {"nom": g[0], "min": g[1], "max": g[2]})
    _e, err = netlevels.rail_entry(value)
    return (None, f"„{text}“: {err}") if err else (value, None)


def _level_input(a):
    """Erkannte Spannungsebene als Eingabetext (zum Übernehmen); nur erklärte Bereiche
    gehen mit, ein Bereich aus der Toleranz nicht."""
    if a.get("range") == "deklariert":
        return rail_text({"nom": a.get("v_nom"), "min": a.get("v_min"), "max": a.get("v_max")})
    return _v(a["v_nom"]) if a.get("v_nom") is not None else ""


def rail_field(net, declared, level, label=None) -> Field:
    """Eingabezeile einer Schiene: erklärter Wert, darunter grau das Erkannte, Knopf
    „Übernehmen“ für einen erkannten, noch nicht erklärten Wert. Dieselbe Zeile zeigen
    die Spannungs-Rails und die Eigenschaften des Netzes."""
    import netlevels
    a = level or {}
    recognized = a.get("origin") and a.get("origin") != "deklariert"
    # Übernehmen nur für einen gerechneten Istwert oder einen Vorschlag: Netzname und
    # Datenblatt sind schon Design-Intent, ein Eintrag stünde doppelt.
    adopt = _level_input(a) if recognized and declared is None and a.get("intent") is False \
        else ""
    if declared is not None:
        hint = ""
    elif recognized:
        hint = (f"vorgeschlagen {netlevels.level_text(a)} · "
                f"{netlevels.origin_text(a['origin'])}, nicht bestätigt"
                if netlevels.proposed(a) else
                f"erkannt {netlevels.level_text(a)} · {netlevels.origin_text(a['origin'])}")
    else:
        hint = "unbekannt — Nennwert oder Bereich eingeben"
    rng = ""
    if a.get("v_min") is not None and a.get("v_max") is not None:
        rng = (f"\nBereich {_v(a['v_min'])}…{_v(a['v_max'])} V "
               + ("(erklärt)" if a.get("range") == "deklariert" else "(Nennwert ± v_tol_default)"))
    tip = (("Im Projekt erklärt." if declared is not None else hint) + rng
           + f"\n\n{RAIL_FORMAT}")
    return Field(label or net, rail_text(declared) or None, kind="text", unit="V", hint=hint,
                 tip=tip,
                 target=Target(RAILS, (net,)), action="rails.adopt" if adopt else None,
                 arg=adopt or None, action_label="Übernehmen" if adopt else "")


def rails_sheet(man, model) -> Sheet:
    """Navigator „Spannungs-Rails“: alle Versorgungen der Potential-Tabelle (dazu die
    erklärten) je Bezugspotential, mit erkannter und erklärter Spannung zum Einstellen.
    `model` = Netzmodell des letzten Laufs (None/leer: noch nicht geprüft)."""
    model = model or {}
    declared = ((man.get("power") or {}).get("rail_voltages") or {})
    pots = ((model.get("potentials") or {}).get("nets") or {})
    levels = model.get("net_attrs_functional") or {}
    supplies = {n for n, p in pots.items() if p.get("role") == "supply"}
    # dazu Netze mit gerechneter oder vorgeschlagener Spannung (Regler-Ausgang ohne
    # Netznamen-Spannung)
    computed = {n for n, a in levels.items() if a.get("intent") is False}
    by_ref = {}
    for net in supplies | computed | set(declared):
        ref = (pots.get(net) or {}).get("domain") if net in pots else None
        key = ((f"Bezug {ref}" if ref else "Bezug unbekannt")
               if net in pots or net in levels or not pots else "Nicht im Schaltplan")
        by_ref.setdefault(key, []).append(net)

    adopt_all = {}
    grps = []
    for key in sorted(by_ref, key=lambda k: (k == "Nicht im Schaltplan", k == "Bezug unbekannt",
                                             k.casefold())):
        rows = [rail_field(n, declared.get(n), levels.get(n))
                for n in sorted(by_ref[key], key=str.casefold)]
        adopt_all.update({f.label: f.arg for f in rows if f.action})
        grps.append(group(f"rails.{key}", f"{key} ({len(rows)})", rows))
    if adopt_all:
        grps.insert(0, group("rails.adopt", "Gerechnete und vorgeschlagene Spannungen", [
            Field(f"Alle {len(adopt_all)} übernehmen", kind="button",
                  action="rails.adopt_all", arg=adopt_all,
                  tip="Schreibt die gerechnete bzw. vorgeschlagene Spannung jeder noch nicht "
                      "erklärten Schiene als Soll nach power.rail_voltages: "
                      + ", ".join(sorted(adopt_all, key=str.casefold)))]))

    known = sum(1 for n in supplies if (levels.get(n) or {}).get("origin"))
    if not model:
        status = ("warn", "Noch nicht geprüft:",
                  "Projekt prüfen (Ampel) erkennt die Versorgungen; bis dahin nur die erklärten.")
    else:
        status = ("info" if known == len(supplies) else "warn", "Spannung bekannt:",
                  f"{known} von {len(supplies)} Versorgungen, {len(declared)} im Projekt erklärt")
    return Sheet(Subject("rails"), "Spannungs-Rails", status=status, groups=groups(*grps),
                 footer="Erklärt wird in power.rail_voltages der Projektdatei; die Prüfung "
                        "übernimmt eine Änderung beim nächsten Lauf. " + RAIL_FORMAT)
