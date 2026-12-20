"""
pin_sources.py - Bonding der Factsheets gegen zweite Quellen abgleichen (Werkzeug, kein Checker).

Plan docs/quellen-nachweis-plan.md, Teil A (A1/A2). Für jedes Factsheet mit Bonding
(`pins[].pin_numbers`) sammelt das Werkzeug je Gehäuse die Quellen, die es für das Bauteil
gibt, und vergleicht je Pin-Nummer den Namen (wie `pinning.same_pin`, dazu die
`function_aliases` des Factsheets):

- gleich        Quelle nennt an der Nummer denselben Pin;
- Widerspruch   Quelle nennt an der Nummer einen anderen Pin;
- nur Factsheet die Quelle kennt die Nummer nicht (z. B. Tab. 7-1 der SAM L21 nur Ports);
- nur Quelle    das Factsheet kennt die Nummer nicht (oft NC/DNC).

Ergebnis je Gehäuse: bestätigt (mindestens eine Quelle gleich, keine widerspricht),
Widerspruch, ohne zweite Quelle. Ein Widerspruch heißt: nicht eintragen, nachsehen.
Dazu die Fundstelle des Bondings im Factsheet (`bonding_sources`) gegen die gelesene
Pin-Tabelle: belegt / andere Tabelle / fehlt (mit Vorschlag) / nicht gelesen.

Quellen-Leser (austauschbar, eine Funktion je Art, Liste `READERS`; Rangfolge A1):
  `cubemx`     ST CubeMX-Datenbank (db/mcu/<RefName>.xml: Position → Pin) — maschinenlesbar;
  `datasheet`  Pin-Tabelle des Datenblatts als Zellen (capabilities/literature/pin_tables.py),
               Fundstelle {table, page};
  `easyeda`    Online-Pinning im Puffer der Bauteil-DB (`part_pinouts`, nur gelesen).
Ein Leser bekommt den Kontext des Factsheets (`Context`) und liefert
`([Quelle], [Vermerk])`; Quelle = {kind, key, label, pins: {Nummer: Name}, at?, cite?,
note?}. Ein weiterer Leser (z. B. Microchip-ATDF, Etappe E5) hängt sich mit einer Zeile ein.

Zuordnung Gehäuse ↔ Tabellenspalte (Datenblatt): über den Kopf — Werte des
Bestellschlüssels („DBZ (R PINOUT)“ = Pinout R + Gehäuse DBZ), Gehäusefamilie und Pinzahl
(`specs` ↔ „SOT563-6“, „8 SO“), Bauteilname („SAML21E“, „…—ISO1541“ schließt aus). Bleibt
es mehrdeutig, entscheidet der Inhalt (meiste Übereinstimmung) — so markiert
(„Spalte nach Inhalt gewählt“), denn dann prüft die Spalte nur Vertauschungen, nicht die Wahl.

    .venv\\Scripts\\python.exe app\\pin_sources.py <factsheet.yaml> … | --all [--summary]
                                [--only datasheet,cubemx,easyeda] [--cubemx <db/mcu-Ordner>]
"""
import argparse
import glob
import os
import re
import sys
from dataclasses import dataclass, field

import paths  # noqa: F401  (Suchpfade, erster App-Import)
from paths import FACTSHEETS

import part_pattern
import pin_tables
import pinning
from checklib import load_factsheet

# Wo die ST CubeMX-Datenbank üblicherweise liegt (Installation je Rechner, nie im Repo)
CUBEMX_DIRS = (
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                 "STMicroelectronics", "STM32Cube", "STM32CubeMX", "db", "mcu"),
    os.path.join(os.path.expanduser("~"), "STM32CubeMX", "db", "mcu"),
)
# Spalte nach Inhalt: mindestens dieser Anteil der Factsheet-Pins muss gleich sein
CONTENT_MIN = 0.5

SAME, CONFLICT, ONLY_FS, ONLY_SRC = "gleich", "Widerspruch", "nur Factsheet", "nur Quelle"


# ---------------------------------------------------------------- Kontext
@dataclass
class Context:
    path: str
    file: str
    fs: dict
    pattern: str
    options: dict
    bonding: dict                       # Schlüssel -> {Nummer: [Name, Alias …]}
    cubemx_dir: str | None = None
    catalog: dict | None = None
    cache: dict = field(default_factory=dict)


def bondings(fs) -> dict:
    """{Gehäuse-Schlüssel: {Pin-Nummer: [Name, Aliase …]}}; "" = eine Liste für jedes Gehäuse."""
    aliases = {str(k).upper(): [str(a) for a in v or []]
               for k, v in (fs.get("function_aliases") or {}).items()}
    pins = [p for p in fs.get("pins") or [] if isinstance(p, dict) and p.get("pin_numbers")]
    keys = sorted({str(k) for p in pins if isinstance(p["pin_numbers"], dict)
                   for k in p["pin_numbers"]}) or [""]
    out = {}
    for p in pins:
        names = [str(p.get("name"))] + aliases.get(str(p.get("name")).upper(), [])
        nums = p["pin_numbers"]                         # eine Liste gilt für jedes Gehäuse
        per_key = nums.items() if isinstance(nums, dict) else [(k, nums) for k in keys]
        for key, lst in per_key:
            d = out.setdefault(str(key), {})
            for n in lst or []:
                d.setdefault(str(n), [])
                d[str(n)] += [x for x in names if x not in d[str(n)]]
    return out


def context(path, catalog=None, cubemx_dir=None) -> Context | None:
    fs = load_factsheet(path) or {}
    bond = bondings(fs)
    if not bond or not fs.get("part_number"):
        return None
    try:
        opts = part_pattern.resolve_options(fs.get("part_options"))
    except part_pattern.PatternError:
        opts = fs.get("part_options") or {}
    return Context(path=path, file=os.path.basename(path), fs=fs, pattern=str(fs["part_number"]),
                   options=opts, bonding=bond, cubemx_dir=cubemx_dir, catalog=catalog)


# ---------------------------------------------------------------- Vergleich
def _same(a, b) -> bool:
    """Pin-Namen gleich (pinning.same_pin), auch wenn das PDF einen Index abgesetzt hat
    („V CC1“ = VCC1)."""
    return pinning.same_pin(a, b) or pinning.same_pin(str(a).replace(" ", ""),
                                                      str(b).replace(" ", ""))


def _same_any(names, b) -> bool:
    return any(_same(a, b) for a in names)


def _is_ep(name) -> bool:
    """Name der Lasche („EP“, „Thermal Pad“, „Exposed Pad“)?"""
    return pinning.same_pin(name, "EP") or bool(pin_tables.is_ep_name(name))


def compare_pins(ours: dict, theirs: dict) -> dict:
    """{Nummer: [Namen]} des Factsheets gegen {Nummer: Name} einer Quelle ->
    {same: [n], conflict: [(n, unser, ihr)], only_fs: [n], only_src: [(n, ihr)], swap: Text}.
    Lasche: nennt die eine Seite „EP“ und die andere eine eigene Nummer mit Namen der Lasche
    („Thermal Pad“) bzw. demselben Namen, gilt diese Nummer als EP."""
    theirs = {str(k): str(v) for k, v in theirs.items()}
    if "EP" in ours and "EP" not in theirs:            # Quelle nummeriert die Lasche
        extra = [n for n, nm in theirs.items() if n not in ours
                 and (_is_ep(nm) or _same_any(ours["EP"], nm))]
        if len(extra) == 1:
            theirs["EP"] = theirs.pop(extra[0])
    elif "EP" in theirs and "EP" not in ours:          # Factsheet nummeriert die Lasche
        extra = [n for n, nm in ours.items() if n not in theirs
                 and (any(_is_ep(x) for x in nm) or _same_any(nm, theirs["EP"]))]
        if len(extra) == 1:
            theirs[extra[0]] = theirs.pop("EP")
    res = {"same": [], "conflict": [], "only_fs": [], "only_src": []}
    for n in sorted(set(ours) | set(theirs), key=_num_key):
        if n not in theirs:
            res["only_fs"].append(n)
        elif n not in ours:
            res["only_src"].append((n, theirs[n]))
        elif _same_any(ours[n], theirs[n]) or n == "EP" and (
                _is_ep(theirs[n]) or any(_is_ep(x) for x in ours[n])):
            res["same"].append(n)                       # Lasche: Name egal („GND“ ~ „Thermal Pad“)
        else:
            res["conflict"].append((n, "/".join(ours[n]), theirs[n]))
    cmp = pinning.compare({n: "/".join(v) for n, v in ours.items()}, theirs)
    res["swap"] = pinning.swap_text(cmp["swapped"]) if cmp["swapped"] else ""
    return res


def _num_key(n):
    m = re.match(r"^([A-Z]*)(\d+)$", str(n))
    return (0, m.group(1), int(m.group(2))) if m else (1, str(n), 0)


# ---------------------------------------------------------------- Gehäuse ↔ Spalte
def key_assignments(pattern, options, key) -> list[dict]:
    """Zerlegungen eines Bonding-Schlüssels in Optionswerte (in Musterreihenfolge):
    „RDBZ“ -> [{pinout: R, package: DBZ}]. Leerer Schlüssel -> [{}] und, wenn es Optionen
    mit leerem Wert gibt, deren Belegung ({package: ""})."""
    names = part_pattern.option_names(part_pattern.parse(pattern))
    vals = {n: [str(v) for v in ((options.get(n) or {}).get("values") or {}) if str(v)]
            for n in names}
    out = []

    def run(i, rest, acc):
        if not rest:
            out.append(dict(acc))
            return
        if i == len(names):
            return
        run(i + 1, rest, acc)                           # Option nicht im Schlüssel
        for v in vals[names[i]]:
            if rest.startswith(v):
                run(i + 1, rest[len(v):], {**acc, names[i]: v})

    run(0, str(key), {})
    if not key:                                         # Gehäuse ohne Kennbuchstaben („16 SO“)
        blank = {n: "" for n in names
                 if "" in [str(v) for v in ((options.get(n) or {}).get("values") or {})]}
        if blank:
            out.append(blank)
    return out or ([{}] if not key else [])


def fixed_options(options) -> dict:
    """Optionen mit genau einem Wert (z. B. `only: ["I"]`): gelten für jedes Gehäuse."""
    out = {}
    for n, spec in (options or {}).items():
        vals = [str(v) for v in (spec or {}).get("values") or {}]
        if len(vals) == 1 and vals[0]:
            out[n] = vals[0]
    return out


def _tokens(text):
    return [t for t in re.split(r"[^A-Z0-9]+", str(text or "").upper()) if t]


def _package_of(label):
    import packages
    pk = packages.from_standard_name(re.sub(r"[(),/]", " ", str(label or ""))) or None
    if pk and pk.get("pins") is None:
        nums = [int(t) for t in re.findall(r"(?<![\w.\-])(\d{1,3})(?![\w.\-])", str(label)) if int(t) > 2]
        if len(nums) == 1:
            pk = dict(pk, pins=nums[0])
    return pk


def _specs_package(options, assign):
    import packages
    specs = []
    for opt, val in assign.items():
        sp = ((options.get(opt) or {}).get("specs") or {}).get(val)
        if sp:
            specs.append(sp)
    return packages.from_specs(specs) if specs else None


def column_verdict(ctx: Context, key: str, text: str, label: str | None = None):
    """Passt eine Spalte (Kopf + Beschriftung `text`) zum Gehäuse `key`? -> (Urteil, Stärke):
    "yes" / "no" / None (der Kopf sagt nichts); Stärke = Zahl der Werte des Schlüssels im
    Kopf („DBZ (R PINOUT)“ für RDBZ: 2, „DCK, DBZ“: 1). Gehäusefamilie und Pinzahl nur aus
    dem Kopf der Nummern-Spalte (`label`), nie aus der Beschriftung („Table 2-1“)."""
    import packages
    toks = _tokens(text)
    stem = part_pattern.norm(part_pattern.stem(part_pattern.parse(ctx.pattern)))
    # Bauteilname im Kopf: „SAML21E“ ⊂ ATSAML21E… ja, „ISO1541“ ≠ ISO1540 nein
    dev = [t for t in toks if len(t) >= 5 and re.search(r"[A-Z]", t) and re.search(r"\d", t)]
    dev_yes = any(t in stem or stem in t for t in dev)
    if any(t not in stem and stem not in t and t[:5] in stem for t in dev):
        return "no", 0
    assigns = key_assignments(ctx.pattern, ctx.options, key) or [{}]
    fixed = fixed_options(ctx.options)
    all_keys = [k for k in ctx.bonding if k]
    key_opts = set()
    for k in all_keys:
        for a in key_assignments(ctx.pattern, ctx.options, k):
            key_opts |= set(a)
    verdicts, strength = [], 0
    for a in assigns:
        assign = {**fixed, **a}
        v = None
        # Werte des Bestellschlüssels im Kopf
        hits, bad = 0, False
        for t in toks:
            owners = [o for o in key_opts
                      if t in [str(x) for x in ((ctx.options.get(o) or {}).get("values") or {})]]
            if not owners:
                continue
            if any(assign.get(o) == t for o in owners):
                hits += 1
            elif not any(o in a for o in owners):
                bad = True                               # Wert einer Option, die der Schlüssel nicht setzt
        if bad:
            v = "no"
        elif hits:
            v = "yes"
            strength = max(strength, hits)
        if v is None:                                    # Gehäusefamilie/Pinzahl
            col, ref = _package_of(label or text), _specs_package(ctx.options, assign)
            if col and ref and col.get("family") and ref.get("family"):
                same_fam = packages.family_compatible(col["family"], ref["family"])
                pins_ok = not (col.get("pins") and ref.get("pins")) or col["pins"] == ref["pins"]
                v = "yes" if same_fam and pins_ok else "no"
                strength = max(strength, 1 if v == "yes" else 0)
        verdicts.append(v)
    if "yes" in verdicts:
        return "yes", strength
    if verdicts and all(v == "no" for v in verdicts):
        return "no", 0
    return ("yes", 1) if dev_yes else (None, 0)


def choose_columns(ctx: Context, key: str, candidates: list[dict]):
    """Spalten der Quelle für ein Gehäuse. candidates = [{text, pins, …}].
    -> ([gewählte Kandidaten], Art der Wahl: "Kopf"/"einzige Spalte"/"nach Inhalt", Vermerk)."""
    ours = ctx.bonding[key]
    verdict = [column_verdict(ctx, key, c["text"], c.get("label")) for c in candidates]
    yes = [dict(c, strength=v[1]) for c, v in zip(candidates, verdict) if v[0] == "yes"]
    open_ = [c for c, v in zip(candidates, verdict) if v[0] is None]

    def score(c):
        r = compare_pins(ours, c["pins"])
        return len(r["same"]) / max(1, len(ours))

    if yes:
        by_table = {}
        for c in yes:
            by_table.setdefault(c["table_id"], []).append(c)
        chosen, how = [], "Kopf"
        for cs in by_table.values():
            top = max(c["strength"] for c in cs)
            cs = [c for c in cs if c["strength"] == top]  # der Kopf nennt mehr vom Schlüssel
            if len(cs) == 1:
                chosen.append(cs[0])
            else:                                        # zwei Spalten derselben Tabelle passen
                chosen.append(max(cs, key=score))
                how = "nach Inhalt"
        return chosen, how, None
    if len(open_) == 1 and len({c["table_id"] for c in candidates}) == 1 and len(candidates) == 1:
        return open_, "einzige Spalte", None
    if open_:
        # je Tabelle die beste Spalte; eine Tabelle zählt, wenn sie mindestens drei Pins
        # bestätigt und zu 80 % übereinstimmt (Pin-Tabelle über zwei Tabellen verteilt)
        picks = {}
        for c in open_:
            r = compare_pins(ours, c["pins"])
            val = (len(r["same"]) - len(r["conflict"]), len(r["same"]), len(r["conflict"]))
            if c["table_id"] not in picks or val > picks[c["table_id"]][0]:
                picks[c["table_id"]] = (val, c)
        good = [c for (val, c) in picks.values() if val[1] >= 3 and val[2] <= 0.2 * (val[1] + val[2])]
        covered = set()
        for c in good:
            covered |= set(compare_pins(ours, c["pins"])["same"])
        if good and len(covered) >= CONTENT_MIN * len(ours):
            single = len(open_) == 1
            return good, ("einzige Spalte" if single else "nach Inhalt"), None
        best = max(open_, key=score)
        return [], None, (f"keine Spalte passt (beste „{best['text'][:40]}“: "
                          f"{score(best):.0%} gleich)")
    return [], None, "keine Spalte passt zum Gehäuse"


# ---------------------------------------------------------------- Quellen-Leser
def read_datasheet(ctx: Context):
    """Pin-Tabelle(n) des Datenblatts (Zitierschlüssel `datasheet:`), als Zellen gelesen."""
    import doclibrary
    import pymupdf
    notes, out = [], []
    cites = ctx.fs.get("datasheet")
    cites = cites if isinstance(cites, list) else [cites] if cites else []
    if not cites:
        return out, ["Datenblatt: kein Zitierschlüssel (`datasheet:`)"]
    catalog = ctx.catalog if ctx.catalog is not None else doclibrary.load_catalog()
    for cite in cites:
        doc = catalog.get(cite)
        if not doc:
            notes.append(f"Datenblatt {cite}: nicht im Literatur-Katalog")
            continue
        path = doclibrary.local_path(doc)
        if not path:
            notes.append(f"Datenblatt {cite}: PDF fehlt in der Bibliothek "
                         f"({os.path.basename(doclibrary.expected_path(doc) or cite)})")
            continue
        res = ctx.cache.get(path)
        if res is None:
            pymupdf.TOOLS.mupdf_display_warnings(False)
            with pymupdf.open(path) as pdf:
                res = ctx.cache[path] = pin_tables.read(pdf, doc.get("page_offset", 0) or 0)
        candidates = []
        for ti, t in enumerate(res["tables"]):
            for c in t["columns"]:
                candidates.append({"table_id": ti, "table": t, "column": c, "pins": c["pins"],
                                   "label": c["number"],
                                   "text": f"{c['number']} | {c['name']} | {t['caption'] or ''}"})
        if not candidates:
            why = "; ".join(res["notes"][:3]) or "keine Seite mit Pin-Tabelle"
            notes.append(f"Datenblatt {cite}: keine lesbare Pin-Tabelle ({why})")
            continue
        for key in ctx.bonding:
            chosen, how, why = choose_columns(ctx, key, candidates)
            if not chosen:
                notes.append(f"Datenblatt {cite}, Gehäuse {key or '–'}: {why}")
                continue
            pins, ats, cols = {}, [], []
            for c in chosen:
                pins.update(c["pins"])
                ats.append(c["table"]["at"])
                cols.append(c["column"]["number"])
            label = "; ".join(dict.fromkeys(pin_tables.at_label(a) for a in ats))
            tables = list({id(c["table"]): {"at": c["table"]["at"], "pages": c["table"]["pages"]}
                           for c in chosen}.values())
            out.append({"kind": "Datenblatt", "key": key, "cite": cite, "at": ats[0],
                        "tables": tables, "label": f"{cite} {label}", "pins": pins,
                        "note": f"Spalte „{' / '.join(dict.fromkeys(cols))}“"
                                + ("" if how == "Kopf" else f", {how}" + (" gewählt" if how == "nach Inhalt" else ""))})
    return out, notes


def _cubemx_dir(ctx):
    for d in ([ctx.cubemx_dir] if ctx.cubemx_dir else []) + list(CUBEMX_DIRS):
        if d and os.path.isdir(d):
            return d
    return None


def _expand(refname):
    """„STM32G431C(6-8-B)Tx“ -> STM32G431C6Tx, …8Tx, …BTx."""
    m = re.search(r"\(([^)]*)\)", refname)
    if not m:
        return [refname]
    return [x for alt in m.group(1).split("-")
            for x in _expand(refname[:m.start()] + alt + refname[m.end():])]


def read_cubemx(ctx: Context):
    """ST CubeMX-Datenbank: je Gehäuse die Pins (Position → Name) aus db/mcu/<RefName>.xml.
    Die Datei gehört zum Gehäuse, wenn ihr Name (Platzhalter x = jeder Wert) zum
    Bestellschlüssel passt; das Gehäuse liefert part_pattern.bonding."""
    import xml.etree.ElementTree as ET
    stem = part_pattern.norm(part_pattern.stem(part_pattern.parse(ctx.pattern)))
    if not stem.startswith("STM32"):
        return [], []
    d = _cubemx_dir(ctx)
    if not d:
        return [], ["CubeMX: Datenbank nicht gefunden (STM32CubeMX installieren oder --cubemx)"]
    required = [t[1] for t in part_pattern.parse(ctx.pattern) if t[0] == "opt"]  # ohne [ ]
    letters = sorted({str(v) for spec in ctx.options.values()
                      for v in (spec or {}).get("values") or {} if len(str(v)) == 1})
    by_key = {}
    for fn in sorted(os.listdir(d)):
        if not fn.upper().startswith(stem) or not fn.endswith(".xml"):
            continue
        ref = fn[:-4]
        key = None
        for cand in _expand(ref):
            subs = [cand.replace("x", v, 1) for v in letters] if "x" in cand else [cand]
            for c in subs:
                m = part_pattern.match(ctx.pattern, ctx.options, c)
                if not m or m["matched"] != len(part_pattern.norm(c)) or \
                        any(m["options"].get(n) is None for n in required):
                    continue
                hit = part_pattern.bonding(ctx.pattern, ctx.fs.get("pins"), m["options"])
                if hit and hit[0] in ctx.bonding:
                    key = hit[0]
                    break
            if key is not None:
                break
        if key is None:
            continue
        root = ET.parse(os.path.join(d, fn)).getroot()
        pins = {}
        for el in root.iter():
            if el.tag.endswith("}Pin") or el.tag == "Pin":
                if el.get("Position") and el.get("Name"):
                    pins[el.get("Position")] = el.get("Name")
        by_key.setdefault(key, []).append((ref, root.get("Package"), pins))
    out, notes = [], []
    for key, files in by_key.items():
        groups = {}
        for ref, pkg, pins in files:
            groups.setdefault(tuple(sorted(pins.items())), []).append((ref, pkg))
        if len(groups) > 1:
            notes.append(f"CubeMX, Gehäuse {key or '–'}: {len(groups)} verschiedene Pinnings "
                         f"({', '.join(r for g in groups.values() for r, _ in g)}) — einzeln verglichen")
        for items, refs in groups.items():
            names = ", ".join(r for r, _ in refs[:3]) + (" …" if len(refs) > 3 else "")
            out.append({"kind": "CubeMX", "key": key, "label": f"CubeMX {names}",
                        "pins": dict(items), "note": f"Gehäuse {refs[0][1]}",
                        "at": {"file": refs[0][0] + ".xml"}})
    return out, notes


def read_easyeda(ctx: Context):
    """Online-Pinnings im Puffer der Bauteil-DB (EasyEDA), deren MPN dieses Factsheet
    erkennt; Pads über ihre Lage auf die Gehäuse-Anschlüsse (wie pinout_fetch --show)."""
    import footprint_geometry
    import packages
    import project_probe
    try:
        from partsdb.cli import get_pinouts
        recs = ctx.cache.get("__pinouts__")
        if recs is None:
            recs = ctx.cache["__pinouts__"] = [r for r in get_pinouts(None) if r.get("status") == "ok"]
    except Exception as e:                              # DB fehlt/defekt: nur melden
        return [], [f"EasyEDA: Puffer der Bauteil-DB nicht lesbar ({e})"]
    index = ctx.cache.get("__index__")
    if index is None:
        index = ctx.cache["__index__"] = project_probe.factsheet_index(FACTSHEETS)
    out = []
    for r in recs:
        hit = part_pattern.best_factsheet(index, [("MPN", r["mpn"])])
        if not hit or hit[0]["file"] != ctx.file:
            continue
        b = part_pattern.bonding(ctx.pattern, ctx.fs.get("pins"), hit[1]["options"])
        if not b or b[0] not in ctx.bonding:
            continue
        pk = packages.from_standard_name(r.get("package")) or {}
        tm = footprint_geometry.terminal_map(pk.get("family"), pk.get("pins"), r.get("pads") or [])
        if tm:
            pins = {("EP" if t == "tab" else t): r["pins"].get(p) for p, t in tm.items()
                    if r["pins"].get(p)}
            note = "Anschlüsse über die Lage der Pads"
        else:
            pins = {p: n for p, n in r["pins"].items() if n}
            note = "Pad-Nummern der Quelle (Lage nicht bestimmbar)"
        out.append({"kind": "EasyEDA", "key": b[0], "label": f"EasyEDA {r['mpn']} ({r.get('package')})",
                    "pins": pins, "note": note})
    return out, []


# Rangfolge A1: maschinenlesbar, Datenblatt-Tabelle, Bibliotheken Dritter
READERS = {"cubemx": read_cubemx, "datasheet": read_datasheet, "easyeda": read_easyeda}


# ---------------------------------------------------------------- Fundstelle im Factsheet
# Zustand der Fundstelle (`bonding_sources`) gegen die gelesene Pin-Tabelle
CITE_OK, CITE_OTHER, CITE_MISSING, CITE_UNREAD = "belegt", "andere Tabelle", "fehlt", "nicht gelesen"


def _loc_key(x):
    """Tabellen-/Abschnittsname zum Vergleich: „Tab. 7-1“ = „7.1“, „Pin Functions“."""
    return re.sub(r"[^0-9a-z]", "", str(x or "").casefold().replace("tab.", "").replace("table", ""))


def _flow(src):
    """Fundstelle als YAML-Fluss für den Vorschlag: {cite: X, at: {table: "7-1", page: 28}}."""
    at = ", ".join(f'{k}: "{v}"' if isinstance(v, str) else f"{k}: {v}"
                   for k, v in (src.get("at") or {}).items())
    return f"{{cite: {src.get('cite')}, at: {{{at}}}}}"


def cite_state(declared, srcs) -> tuple[str, str]:
    """Fundstelle des Bondings im Factsheet gegen die gelesene(n) Pin-Tabelle(n) des
    Datenblatts: (Zustand, Text). Belegt = dasselbe Dokument, Seite im Bereich der Tabelle,
    Tabellen- bzw. Abschnittsname gleich (fehlt er auf einer Seite, genügt die Seite)."""
    read = [(s, t) for s in srcs if s.get("kind") == "Datenblatt" for t in s.get("tables") or ()]
    if not declared:
        hint = "; ".join(dict.fromkeys(_flow({"cite": s["cite"], "at": t["at"]}) for s, t in read))
        return CITE_MISSING, f"Vorschlag: {hint}" if hint else ""
    if not read:
        return CITE_UNREAD, "keine Pin-Tabelle gelesen — Fundstelle nur mit citations.py prüfbar"
    for d in declared:
        at = d.get("at") or {}
        name = at.get("table") or at.get("section")
        for s, t in read:
            if d.get("cite") != s.get("cite") or at.get("page") not in t["pages"]:
                continue
            if not name or not t["at"].get("table") or _loc_key(name) == _loc_key(t["at"]["table"]):
                return CITE_OK, _flow(d)
    got = "; ".join(dict.fromkeys(_flow({"cite": s["cite"], "at": t["at"]}) for s, t in read))
    return CITE_OTHER, f"Factsheet {'; '.join(_flow(d) for d in declared)} — gelesen {got}"


# ---------------------------------------------------------------- Abgleich
def check(path, catalog=None, cubemx_dir=None, only=None, cache=None) -> dict | None:
    """Ein Factsheet gegen alle Quellen -> {file, packages: {key: {pins, sources: [{…, cmp}],
    confirmed, conflicts, unsourced, cite: (Zustand, Text)}}, notes} oder None (kein Bonding);
    `cite` = Fundstelle `bonding_sources` gegen die gelesene Pin-Tabelle (`cite_state`)."""
    ctx = context(path, catalog, cubemx_dir)
    if ctx is None:
        return None
    if cache is not None:
        ctx.cache = cache
    sources, notes = [], []
    for name, fn in READERS.items():
        if only and name not in only:
            continue
        got, nts = fn(ctx)
        sources += got
        notes += nts
    out = {"file": ctx.file, "packages": {}, "notes": notes}
    for key, ours in ctx.bonding.items():
        srcs = []
        for s in sources:
            if s["key"] != key:
                continue
            srcs.append(dict(s, cmp=compare_pins(ours, s["pins"])))
        confirmed, conflicts, unsourced = [], [], []
        for n in sorted(ours, key=_num_key):
            states = [(SAME if n in s["cmp"]["same"] else
                       CONFLICT if any(c[0] == n for c in s["cmp"]["conflict"]) else None)
                      for s in srcs]
            if CONFLICT in states:
                conflicts.append(n)
            elif SAME in states:
                confirmed.append(n)
            else:
                unsourced.append(n)
        cite = cite_state(part_pattern.bonding_sources(ctx.fs, key), srcs)
        out["packages"][key] = {"pins": ours, "sources": srcs, "confirmed": confirmed,
                                "conflicts": conflicts, "unsourced": unsourced, "cite": cite}
    return out


def _fmt_names(ours, nums):
    return ", ".join(f"{n} {ours[n][0]}" for n in nums)


def print_result(res, summary=False):
    if summary:
        for key, p in res["packages"].items():
            kinds = ", ".join(dict.fromkeys(s["kind"] for s in p["sources"])) or "–"
            print(f"{res['file']:24} {key or '–':6} {len(p['pins']):4} Pins · Quellen: {kinds:28} · "
                  f"{len(p['confirmed'])} gleich · {len(p['conflicts'])} Widerspruch · "
                  f"{len(p['unsourced'])} ohne zweite Quelle · Fundstelle {p['cite'][0]}")
        return
    print(f"\n{res['file']}")
    for key, p in res["packages"].items():
        ours = p["pins"]
        print(f"  Gehäuse {key or '(eines)'}: {len(ours)} Pins im Factsheet")
        for s in p["sources"]:
            c = s["cmp"]
            print(f"    {s['label']} ({s.get('note') or ''}): {len(c['same'])} {SAME} · "
                  f"{len(c['conflict'])} {CONFLICT} · {len(c['only_fs'])} {ONLY_FS} · "
                  f"{len(c['only_src'])} {ONLY_SRC}")
            if c["swap"]:
                print(f"      vertauscht: {c['swap']}")
            for n, a, b in c["conflict"]:
                print(f"      {CONFLICT} Pin {n}: Factsheet {a} — Quelle {b}")
            if c["only_src"]:
                print(f"      {ONLY_SRC}: " + ", ".join(f"{n} {nm}" for n, nm in c["only_src"]))
        print(f"    Ergebnis: {len(p['confirmed'])} bestätigt · {len(p['conflicts'])} Widerspruch · "
              f"{len(p['unsourced'])} ohne zweite Quelle"
              + (f" ({_fmt_names(ours, p['unsourced'])})" if p["unsourced"] and len(p["unsourced"]) <= 12 else ""))
        state, text = p["cite"]
        print(f"    Fundstelle (bonding_sources): {state}" + (f" — {text}" if text else ""))
    for n in res["notes"]:
        print(f"  Vermerk: {n}")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Bonding der Factsheets gegen zweite Quellen")
    ap.add_argument("factsheets", nargs="*", help="Factsheet-Dateien (.yaml)")
    ap.add_argument("--all", action="store_true", help="alle Factsheets mit Bonding")
    ap.add_argument("--summary", action="store_true", help="eine Zeile je Factsheet und Gehäuse")
    ap.add_argument("--only", help="nur diese Quellen: " + ",".join(READERS))
    ap.add_argument("--cubemx", help="Ordner db/mcu der STM32CubeMX-Installation")
    a = ap.parse_args(argv)
    files = list(a.factsheets)
    if a.all:
        files += sorted(glob.glob(os.path.join(FACTSHEETS, "*.yaml")))
    if not files:
        ap.print_help()
        return 2
    import doclibrary
    catalog = doclibrary.load_catalog()
    only = set(a.only.split(",")) if a.only else None
    cache, any_conflict, total = {}, False, [0, 0, 0]
    for f in files:
        res = check(f, catalog, a.cubemx, only, cache)
        if res is None:
            if not a.all:
                print(f"{os.path.basename(f)}: kein Bonding (pins[].pin_numbers)")
            continue
        print_result(res, a.summary)
        for p in res["packages"].values():
            total[0] += len(p["confirmed"])
            total[1] += len(p["conflicts"])
            total[2] += len(p["unsourced"])
            any_conflict |= bool(p["conflicts"])
        if a.summary:
            for n in res["notes"]:
                if not n.startswith("EasyEDA"):
                    print(f"{'':24} Vermerk: {n}")
    print(f"\nSumme: {total[0]} bestätigt · {total[1]} Widerspruch · {total[2]} ohne zweite Quelle")
    return 1 if any_conflict else 0


if __name__ == "__main__":
    sys.exit(main())
