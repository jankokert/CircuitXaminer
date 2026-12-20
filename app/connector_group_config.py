"""
connector_group_config.py - Stecker aus Einzel-Pins in der Projektdatei (ohne Qt).

Liest die Kandidaten aus dem letzten Import, schreibt die bestätigten Gruppen nach
project.cix (`connector_groups:`) und zieht dabei alle Verweise auf die betroffenen RefDes
nach: Projektdatei (Interfaces, Steckerbelegung, Instanzen, Notizen) und Ex-BOM. Die
Zuordnung alt -> neu kommt aus dem L1 (aktueller Name) und den neuen Gruppen
(connector_groups.target_refdes). Der Dialog ist `connector_group_dialog.py`.
"""
import json
import os
import re

import paths  # noqa: F401  (Suchpfade: connector_groups, ex_bom, conventions)
import connector_groups as cg
import ex_bom
import project_yaml
from project_file import BUILD_STAMP, IMPORT_L1, manifest_path


def load_sheets(xaminer_dir):
    """Blatt-L1 des letzten Imports: {Blatt-Label: L1} — nur die Schaltplanblätter laut
    Blatt-Index des Build-Stempels (nicht die ExBD-/Sicht-Dumps im selben Ordner)."""
    try:
        with open(os.path.join(xaminer_dir, BUILD_STAMP), encoding="utf-8") as fh:
            index = json.load(fh).get("sheets") or []
    except (OSError, ValueError):
        return {}
    out = {}
    for e in index:
        try:
            with open(os.path.join(xaminer_dir, IMPORT_L1, e["base"] + "_L1.json"),
                      encoding="utf-8") as fh:
                out[e["label"]] = json.load(fh)
        except (OSError, ValueError, KeyError):
            continue
    return out


def proposals(xaminer_dir, conv=None):
    """Kandidaten + bestätigte Gruppen für den Dialog (connector_groups.candidates)."""
    man = project_yaml.read(manifest_path(xaminer_dir)) or {}
    if conv is None:
        import conventions
        conv = conventions.load(man.get("conventions"))
    items = cg.single_pin_items(load_sheets(xaminer_dir))
    return cg.candidates(items, conv.is_single_pin_connector, man.get("connector_groups"))


def groups_value(rows):
    """Angehakte Dialogzeilen [{base, members, sheet}] -> Wert für connector_groups."""
    out, seen = {}, {}
    for r in rows:
        members = cg.parse_members(r["members"])
        if len(members) < 2:
            continue
        twice = [m for m in members if m in seen]
        if twice:
            raise ValueError(f"{cg.format_members(twice)} steht in zwei Gruppen "
                             f"({seen[twice[0]]} und {r['members']}).")
        seen.update({m: r["members"] for m in members})
        base = min(members, key=lambda m: cg.split_ref(m)[1])
        out[base] = {"members": cg.format_members(members), "sheet": r.get("sheet")}
    return out


def save_groups(xaminer_dir, new_groups):
    """Gruppen schreiben und Verweise umbenennen. Rückgabe {alt: neu} (für die Meldung)."""
    yml = manifest_path(xaminer_dir)
    man = project_yaml.read(yml) or {}
    items = cg.single_pin_items(load_sheets(xaminer_dir))
    now = {it["ref"]: it["refdes"] for it in items}
    target = cg.target_refdes(items, new_groups)
    mapping = {now[r]: target[r] for r in now if r in target and now[r] != target[r]}
    if new_groups:
        project_yaml.set_block(yml, ["connector_groups"], new_groups)
    elif man.get("connector_groups") is not None:
        project_yaml.remove_block(yml, ["connector_groups"])
    rename_references(xaminer_dir, mapping)
    return mapping


def _token_re(names):
    alts = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    # ganzer Bezeichner: kein Buchstabe/Ziffer/Punkt davor, keine Ziffer/Punkt+Ziffer danach
    return re.compile(rf"(?<![\w.])({alts})(?!\d|\.\d)")


def rename_references(xaminer_dir, mapping):
    """Alle Verweise gleichzeitig umbenennen (Tausch ohne Zwischenkollision): in der
    Projektdatei außerhalb des Blocks connector_groups (dessen Mitglieder sind CAD-Namen)
    und in der Ex-BOM."""
    if not mapping:
        return
    rx = _token_re(mapping)
    yml = manifest_path(xaminer_dir)
    raw = open(yml, "rb").read()
    crlf = b"\r\n" in raw
    lines = raw.decode("utf-8").replace("\r\n", "\n").split("\n")
    out, in_groups = [], False
    for ln in lines:
        if ln and not ln[0].isspace() and not ln.startswith("#"):
            in_groups = ln.split(":")[0].strip() == "connector_groups"
        out.append(ln if in_groups else rx.sub(lambda m: mapping[m.group(1)], ln))
    text = "\n".join(out)
    with open(yml, "wb") as fh:
        fh.write((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
    bom = ex_bom.load(xaminer_dir)
    if bom and any(k in mapping for k in bom):
        ex_bom.save(xaminer_dir, {mapping.get(k, k): v for k, v in bom.items()})
