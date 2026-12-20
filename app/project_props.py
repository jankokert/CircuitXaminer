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

    sp_type = (schematic_source.TYPES.get(inp.get("schematic_type")) or {}).get(
        "label", "Typ fehlt")
    inputs = [ro(f"Schaltplan ({sp_type})", declared(inp.get("schematic")))]
    if inp.get("schematic_type") == "edif" or inp.get("bom_report"):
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
        group("project.power", "Spannungen", [
            Field("v_tol_default", pc.get("v_tol_default"), kind="float",
                  target=_t("power", "v_tol_default"))]
            + [Field(f"rail_voltages · {name}", val, kind="float",
                     target=_t("power", "rail_voltages", name))
               for name, val in (pc.get("rail_voltages") or {}).items()]),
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
