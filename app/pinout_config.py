"""
pinout_config.py - Steckerbelegungen in der Projektdatei (ohne Qt).

Lesen, Schreiben und Entfernen der Zuordnung Stecker -> Belegungsliste in project.cix,
dazu die Auswahlhilfen für den Dialog (Stecker aus dem letzten Import, Excel-Dateien in
der Nähe des Schaltplans). Der Dialog selbst ist `pinout_dialog.py`.

    pinouts:
      <Name>: {source, sheet, header_row, columns: {pin, net}}
    connectors:
      <Stecker>: {pinout: <Name>, not_connected: [...], standard: <Id>, supply: input}

Ein Stecker kann eine Belegungsliste, einen Standard (knowledge/standards/connectors.yaml)
oder beides haben.
"""
import glob
import json
import os
import re

import paths  # noqa: F401  (Suchpfade: refsort)
import project_yaml
from project_file import IMPORT_L1, manifest_path
from refsort import refdes_key, sort_refs


def connectors_from_l1(xaminer_dir):
    """Stecker (kind CONN) des zuletzt importierten Schaltplans: [{refdes, part, n_pins}],
    Gatter über refdes_base zusammengefasst. Leer, solange noch kein Import da ist."""
    acc = {}
    for f in glob.glob(os.path.join(xaminer_dir, IMPORT_L1, "*_L1.json")):
        try:
            with open(f, encoding="utf-8") as fh:
                l1 = json.load(fh)
        except (OSError, ValueError):
            continue
        for c in l1.get("components") or []:
            if c.get("kind") != "CONN" or "refdes_base" not in c:
                continue
            e = acc.setdefault(c["refdes_base"], {"refdes": c["refdes_base"],
                                                  "part": c.get("part"), "pins": set()})
            e["pins"].update((c["refdes"], str(p["pin"])) for p in c.get("pins") or [])
    return [{"refdes": e["refdes"], "part": e["part"], "n_pins": len(e["pins"])}
            for e in sorted(acc.values(), key=lambda e: refdes_key(e["refdes"]))]


def nearby_tables(start_dir, levels=1, limit=30):
    """Excel-Dateien in der Nähe des Schaltplans (Platinenordner: `levels` Ebenen über
    dem Schaltplan, mit Unterordnern) — Vorschläge für die Dateiauswahl, nichts geraten."""
    if not start_dir:
        return []
    base = os.path.abspath(start_dir)
    for _ in range(levels):
        base = os.path.dirname(base) or base
    out = []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("xaminer",)]
        for n in files:
            if n.lower().endswith((".xlsx", ".xlsm")) and not n.startswith("~$"):
                out.append(os.path.join(root, n))
                if len(out) >= limit:
                    return sorted(out)
    return sorted(out)


def store_path(xaminer_dir, p):
    p = os.path.abspath(p)
    try:
        return os.path.relpath(p, xaminer_dir).replace("\\", "/")
    except ValueError:
        return p.replace("\\", "/")


def name_from_file(path):
    stem = os.path.splitext(os.path.basename(path or ""))[0]
    return re.sub(r"[^\w\-]+", "_", stem).strip("_") or "Belegung"


def manifest_entries(manifest):
    """Zuordnungen aus der Projektdatei: [{connector, name, source, sheet, header_row,
    columns, standard, supply}] (source wie deklariert), natürlich nach Stecker sortiert.
    Ohne Belegungsliste sind name und source None."""
    defs = (manifest or {}).get("pinouts") or {}
    out = []
    for x in sort_refs((manifest or {}).get("connectors") or {}):
        cfg = ((manifest or {}).get("connectors") or {}).get(x) or {}
        name = cfg.get("pinout")
        d = defs.get(name) or {}
        out.append({"connector": str(x), "name": name, "source": d.get("source"),
                    "sheet": d.get("sheet"), "header_row": d.get("header_row") or 1,
                    "columns": d.get("columns") or {}, "standard": cfg.get("standard"),
                    "supply": cfg.get("supply")})
    return out


def entry_text(e):
    """Eine Zuordnung als Text für die Anzeige."""
    parts = []
    if e.get("standard"):
        parts.append(f"Standard {e['standard']}"
                     + (" (versorgt die Platine)" if e.get("supply") == "input" else ""))
    if e.get("name") or not parts:
        parts.append((e.get("source") or "— (Belegung fehlt)")
                     + (f"  [{e['sheet']}]" if e.get("sheet") else ""))
    return " + ".join(parts)


def pinout_block(xaminer_dir, value):
    """Wert für pinouts.<Name> (Pfad relativ zum xaminer-Ordner)."""
    return {"source": store_path(xaminer_dir, value["source"]), "sheet": value["sheet"],
            "header_row": value["header_row"], "columns": dict(value["columns"])}


def free_name(name, block, defs, shared):
    """Name für eine Belegung unter `pinouts:`. Mehrere Stecker teilen sich einen Eintrag
    nur, wenn er gleich ist — dieselbe Datei mit anderem Blatt/anderen Spalten bekommt
    einen eigenen Namen (Name_2, Name_3 …), statt den Eintrag des anderen zu überschreiben.
    `shared`: Namen, die schon ein anderer Stecker nutzt."""
    cand, n = name, 1
    while cand in shared and defs.get(cand) != block:
        n += 1
        cand = f"{name}_{n}"
    return cand


def save_entry(xaminer_dir, value, old_connector=None):
    """Zuordnung in project.cix schreiben (kommentar-erhaltend außerhalb der Blöcke).
    `old_connector`: bisheriger Stecker beim Ändern (wird bei Umbenennung entfernt).
    `value` ohne `source`: keine Belegungsliste; `standard`/`supply`, falls vorhanden, gelten
    wie angegeben. Gibt den verwendeten Belegungsnamen zurück (siehe `free_name`)."""
    yml = manifest_path(xaminer_dir)
    x = value["connector"]
    cfg = dict(((project_yaml.read(yml) or {}).get("connectors") or {}).get(x) or {})
    for old in {old_connector, x} - {None}:              # alte Zuordnung lösen, Belegung
        remove_entry(xaminer_dir, old)                   # bleibt, solange andere sie nutzen
    for key in ("standard", "supply"):
        if key in value:
            cfg.pop(key, None)
            if value[key]:
                cfg[key] = value[key]
    name = None
    if value.get("source"):
        man = project_yaml.read(yml) or {}
        block = pinout_block(xaminer_dir, value)
        shared = {(c or {}).get("pinout") for c in (man.get("connectors") or {}).values()}
        name = free_name(value["name"], block, man.get("pinouts") or {}, shared)
        project_yaml.set_block(yml, ["pinouts", name], block)
        cfg["pinout"] = name                             # not_connected … bleibt
    else:
        cfg.pop("pinout", None)
    project_yaml.set_block(yml, ["connectors", x], cfg)
    return name


def remove_entry(xaminer_dir, connector):
    """Zuordnung entfernen; die Belegung selbst nur, wenn kein Stecker sie mehr nutzt."""
    yml = manifest_path(xaminer_dir)
    man = project_yaml.read(yml) or {}
    conns = man.get("connectors") or {}
    name = (conns.get(connector) or {}).get("pinout")
    project_yaml.remove_block(yml, ["connectors", connector])
    if name and not any((c or {}).get("pinout") == name
                        for k, c in conns.items() if k != connector):
        project_yaml.remove_block(yml, ["pinouts", name])
