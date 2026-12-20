"""
schema_overview.py - dynamischer HTML-Bericht über den gesamten Parts-Grammatikbaum.

Erzeugt aus den Schemadateien (schema/category_schemas/*.json + schema/fields/*.json)
eine einklappbare Übersicht:

  BT-Typ (type)  ->  Kategorie (Untergruppe)  ->  Eigenschaften (Felder)

Für jede Kategorie werden ALLE Felder gezeigt, getrennt nach Herkunft: geerbte
Felder (aus einer Feld-Gruppe der Bibliothek, ggf. per ``overrides`` präzisiert)
und lokale Felder. Ein Kompositions-Balken visualisiert je Kategorie, aus welchen
Gruppen sich ihre Felder zusammensetzen (= die Vererbung auf einen Blick). Eine
zweite Ebene listet die Feld-Bibliothek selbst und zeigt, welche Kategorien jedes
wiederverwendbare Feld erben (die Vererbungs-Landkarte).

Nichts ist hartcodiert - der Bericht liest die Schemata bei jedem Aufruf frisch,
neue Kategorien/Felder erscheinen automatisch.

Aufruf:  python -m partsdb.schema_overview [out.html]   (ohne Argument -> stdout)
Im Viewer über „Intern -> Schema-/Typbaum" erreichbar.
"""
from __future__ import annotations

import html
import json
import sys
from collections import defaultdict

from partsdb.cli import SCHEMA_DIR, FIELDS_DIR, list_categories, load_field_library

# type -> (Emoji, Klartext). Fällt auf den rohen type-Namen zurück, wenn unbekannt.
TYPE_META = {
    "ic":         ("🔲", "IC / Halbleiter"),
    "passive":    ("〰️", "Passives Bauteil"),
    "module":     ("📦", "Modul"),
    "isolator":   ("⛓️", "Isolator / Trennglied"),
    "diode":      ("▷│", "Diode"),
    "transistor": ("🔺", "Transistor"),
    "fuse":       ("⚡", "Sicherung"),
    "battery":    ("🔋", "Batterie / Akku"),
}

# Farbe je Feld-Gruppe (deterministisch nach sortiertem Namen vergeben). Kräftige,
# aber mitteltiefe Töne: als Chip mit WEISSER Schrift (siehe CSS) gut lesbar -
# nicht die grellen Vollfarben, aber auch nicht die blassen Pastelltöne.
_PALETTE = ["#4a72b8", "#3f9165", "#b07d1f", "#7b5ea8", "#c0554e", "#3f8f8f",
            "#b0568c", "#77893a", "#bd6f2e", "#5566ad", "#3f9585", "#8a5fa8"]
_LOCAL_COLOR = "#64748b"

# Roh-Einheit -> Symbol (Teilstring-Ersetzung, damit zusammengesetzte Einheiten
# wie ppm/degC oder mOhm automatisch mitlaufen).
UNIT_PRETTY = {"degC": "°C", "Ohm": "Ω", "uA": "µA", "uF": "µF", "uH": "µH",
               "uV": "µV", "uW": "µW", "us": "µs"}


def _punit(unit: str) -> str:
    for raw, sym in UNIT_PRETTY.items():
        unit = unit.replace(raw, sym)
    return unit


def esc(v) -> str:
    return html.escape(str(v))


# --------------------------------------------------------------------- laden
def _raw_categories() -> list[dict]:
    """Roh-Kategorieschemata (mit inherit/overrides/fields - unaufgelöst, damit die
    Herkunft je Feld erhalten bleibt)."""
    out = []
    for name in list_categories():
        out.append(json.loads((SCHEMA_DIR / f"{name}.json").read_text(encoding="utf-8")))
    return out


def _field_groups() -> dict:
    """schema/fields/<gruppe>.json -> {feldname: spec}, in Dateireihenfolge."""
    groups = {}
    for f in sorted(FIELDS_DIR.glob("*.json")):
        groups[f.stem] = json.loads(f.read_text(encoding="utf-8"))
    return groups


def _category_fields(cat: dict, lib: dict) -> list[dict]:
    """Alle Felder einer Kategorie mit Herkunft. group=None => lokales Feld."""
    overrides = cat.get("overrides", {})
    rows = []
    for ref in cat.get("inherit", []):
        grp, name = ref.split(".", 1)
        spec = dict(lib.get(ref, {}))
        ov = overrides.get(ref)
        if ov:
            spec = {**spec, **ov}
        rows.append({"name": name, "group": grp, "spec": spec, "override": ov})
    for name, spec in cat.get("fields", {}).items():
        rows.append({"name": name, "group": None, "spec": spec, "override": None})
    return rows


# ------------------------------------------------------------------- render
def _chip(label: str, color: str, title: str = "") -> str:
    t = f' title="{esc(title)}"' if title else ""
    return (f'<span class="chip" style="--c:{color}"{t}>{esc(label)}</span>')


def _field_table(fields: list[dict], gcolors: dict) -> str:
    rows = []
    for f in fields:
        spec = f["spec"]
        unit = spec.get("unit")
        enum = spec.get("enum")
        src = (_chip(f["group"], gcolors[f["group"]], f'geerbt aus {f["group"]}.json')
               if f["group"] else _chip("lokal", _LOCAL_COLOR, "in dieser Kategorie definiert"))
        badges = src
        if spec.get("required"):
            badges += ' <span class="badge req">required</span>'
        if f["override"]:
            keys = ", ".join(f["override"].keys())
            badges += f' <span class="badge ovr" title="überschrieben: {esc(keys)}">override</span>'
        unit_html = f'<span class="unit">{esc(_punit(unit))}</span>' if unit else '<span class="dim">–</span>'
        if enum:
            enum_html = " ".join(f'<code>{esc(e)}</code>' for e in enum)
        else:
            enum_html = '<span class="dim">–</span>'
        rows.append(
            f'<tr>'
            f'<td class="fname">{esc(f["name"])}</td>'
            f'<td class="ftype">{esc(spec.get("type", ""))}</td>'
            f'<td class="funit">{unit_html}</td>'
            f'<td class="fenum">{enum_html}</td>'
            f'<td class="fsrc">{badges}</td>'
            f'<td class="fdesc">{esc(spec.get("description", ""))}</td>'
            f'</tr>')
    return (
        '<table class="fields"><thead><tr>'
        '<th>Feld</th><th>Typ</th><th>Einheit</th><th>Enum</th>'
        '<th>Herkunft</th><th>Beschreibung</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>')


def _composition_bar(fields: list[dict], gcolors: dict) -> str:
    """Dünner Balken: ein Segment je Feld, gefärbt nach Herkunftsgruppe. Zeigt die
    Zusammensetzung (Vererbung) einer Kategorie auf einen Blick."""
    counts = defaultdict(int)
    for f in fields:
        counts[f["group"]] += 1
    segs = []
    for grp in sorted(counts, key=lambda g: (g is None, g or "")):
        color = _LOCAL_COLOR if grp is None else gcolors[grp]
        n = counts[grp]
        label = f"{grp or 'lokal'}: {n}"
        segs.append(f'<span style="flex:{n};background:{color}" title="{esc(label)}"></span>')
    return f'<div class="compbar">{"".join(segs)}</div>'


def _category_details(cat: dict, lib: dict, gcolors: dict) -> str:
    fields = _category_fields(cat, lib)
    name = cat["category"]
    desc = cat.get("description", "")
    ver = cat.get("version", "")
    n_inh = sum(1 for f in fields if f["group"])
    n_loc = len(fields) - n_inh
    search = " ".join([name, desc] + [f["name"] for f in fields]).lower()
    meta = (f'<span class="count">{len(fields)} Felder</span>'
            f'<span class="dim"> · {n_inh} geerbt, {n_loc} lokal · v{esc(ver)}</span>')
    return (
        f'<details class="cat" data-search="{esc(search)}">'
        f'<summary><span class="cname">{esc(name)}</span> {meta}</summary>'
        f'<div class="catbody">'
        f'<p class="cdesc">{esc(desc)}</p>'
        f'{_composition_bar(fields, gcolors)}'
        f'{_field_table(fields, gcolors)}'
        f'</div></details>')


def _type_details(typ: str, cats: list[dict], lib: dict, gcolors: dict) -> str:
    emoji, label = TYPE_META.get(typ, ("•", typ))
    inner = "".join(_category_details(c, lib, gcolors)
                    for c in sorted(cats, key=lambda c: c["category"]))
    return (
        f'<details class="type" open>'
        f'<summary><span class="temoji">{emoji}</span> '
        f'<span class="tname">{esc(label)}</span> '
        f'<span class="tkey">({esc(typ)})</span> '
        f'<span class="count">{len(cats)} Kategorien</span></summary>'
        f'<div class="typebody">{inner}</div></details>')


def _library_section(groups: dict, cats: list[dict], gcolors: dict) -> str:
    """Feld-Bibliothek: je Gruppe die Felder + welche Kategorien sie erben."""
    usage = defaultdict(list)                       # "grp.field" -> [Kategorie, ...]
    for c in cats:
        for ref in c.get("inherit", []):
            usage[ref].append(c["category"])

    blocks = []
    for grp in sorted(groups):
        color = gcolors[grp]
        fields = groups[grp]
        rows = []
        for fname, spec in fields.items():
            users = usage.get(f"{grp}.{fname}", [])
            chips = " ".join(_chip(u, gcolors[grp]) for u in sorted(users)) \
                or '<span class="dim">– von keiner Kategorie geerbt</span>'
            unit = spec.get("unit")
            unit_html = f' <span class="unit">{esc(_punit(unit))}</span>' if unit else ""
            rows.append(
                f'<div class="libfield">'
                f'<div class="libhead"><code>{esc(fname)}</code>{unit_html} '
                f'<span class="dim">{esc(spec.get("type", ""))}</span> '
                f'<span class="usen">{len(users)}×</span></div>'
                f'<div class="libdesc">{esc(spec.get("description", ""))}</div>'
                f'<div class="libusers">{chips}</div></div>')
        blocks.append(
            f'<details class="grp">'
            f'<summary><span class="chip" style="--c:{color}">{esc(grp)}.json</span> '
            f'<span class="count">{len(fields)} Felder</span></summary>'
            f'<div class="grpbody">{"".join(rows)}</div></details>')
    return "".join(blocks)


def build_html() -> str:
    cats = _raw_categories()
    groups = _field_groups()
    lib = load_field_library()
    gcolors = {g: _PALETTE[i % len(_PALETTE)] for i, g in enumerate(sorted(groups))}

    by_type: dict[str, list] = defaultdict(list)
    for c in cats:
        by_type[c.get("type", "?")].append(c)

    n_fields = sum(len(g) for g in groups.values())
    tree = "".join(
        _type_details(t, by_type[t], lib, gcolors)
        for t in sorted(by_type, key=lambda t: (-len(by_type[t]), t)))
    legend = " ".join(_chip(g, gcolors[g]) for g in sorted(groups)) \
        + " " + _chip("lokal", _LOCAL_COLOR)

    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<title>CircuitXaminer – Typ-/Schemabaum</title>
<style>
  :root {{ --bg:#fafafa; --card:#fff; --line:#e8e8e8; --ink:#1a1a1a; --dim:#8a8a8a; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: Segoe UI, Arial, sans-serif; margin:0; background:var(--bg); color:var(--ink); }}
  header {{ padding:20px 26px 12px; border-bottom:1px solid var(--line); background:var(--card); }}
  h1 {{ font-size:20px; margin:0 0 4px; }}
  .sub {{ color:var(--dim); font-size:13px; }}
  .toolbar {{ position:sticky; top:0; z-index:5; display:flex; gap:8px; align-items:center;
             flex-wrap:wrap; padding:10px 26px; background:var(--card);
             border-bottom:1px solid var(--line); }}
  .toolbar input {{ flex:1; min-width:180px; padding:7px 10px; border:1px solid var(--line);
                    border-radius:7px; font-size:13px; }}
  button {{ padding:6px 12px; border:1px solid var(--line); background:#fff; border-radius:7px;
            font-size:13px; cursor:pointer; }}
  button:hover {{ background:#f0f0f0; }}
  main {{ padding:18px 26px 60px; }}
  .legend {{ font-size:12px; color:var(--dim); margin:2px 0 16px; }}
  details {{ margin:0; }}
  details.type {{ margin-bottom:14px; border:1px solid var(--line); border-radius:10px;
                  background:var(--card); overflow:hidden; }}
  details.type > summary {{ font-size:16px; font-weight:600; padding:12px 16px; cursor:pointer;
                            background:linear-gradient(90deg,#f6f8fb,#fff); }}
  .typebody {{ padding:6px 14px 12px; }}
  details.cat {{ border-top:1px solid var(--line); }}
  details.cat > summary {{ padding:10px 6px; cursor:pointer; font-size:14px; }}
  .cname {{ font-weight:600; font-size:15px; }}
  .catbody {{ padding:4px 6px 14px; }}
  .cdesc {{ font-size:13px; color:#444; margin:2px 0 10px; max-width:80ch; }}
  summary {{ list-style:none; }}
  summary::-webkit-details-marker {{ display:none; }}
  summary::before {{ content:"▸"; color:var(--dim); display:inline-block; width:1em;
                     transition:transform .12s; }}
  details[open] > summary::before {{ transform:rotate(90deg); }}
  .temoji {{ margin-right:4px; }}
  .tkey, .dim {{ color:var(--dim); font-weight:400; }}
  .count {{ color:var(--dim); font-size:12px; font-weight:400; margin-left:6px; }}
  .compbar {{ display:flex; height:8px; border-radius:5px; overflow:hidden; margin:0 0 10px;
              border:1px solid var(--line); }}
  .compbar span {{ display:block; }}
  table.fields {{ border-collapse:collapse; width:100%; font-size:12.5px; }}
  table.fields th {{ text-align:left; color:var(--dim); font-weight:600; padding:4px 8px;
                     border-bottom:1px solid var(--line); }}
  table.fields td {{ padding:5px 8px; border-bottom:1px solid #f2f2f2; vertical-align:top; }}
  td.fname {{ font-weight:600; white-space:nowrap; }}
  td.ftype {{ color:#555; }}
  td.fdesc {{ color:#444; }}
  .unit {{ background:#eef4ff; color:#2456b8; padding:1px 6px; border-radius:4px; white-space:nowrap; }}
  code {{ background:#f3f3f3; padding:1px 5px; border-radius:3px; font-size:11.5px; }}
  .chip {{ display:inline-block; font-size:11px; padding:1px 8px; border-radius:20px;
           color:#fff; background:var(--c); white-space:nowrap; }}
  .badge {{ font-size:10px; padding:1px 6px; border-radius:4px; margin-left:3px; color:#fff; }}
  .badge.req {{ background:#c0504a; }}
  .badge.ovr {{ background:#c08a2e; }}
  details.grp {{ border:1px solid var(--line); border-radius:8px; margin-bottom:8px;
                 background:var(--card); }}
  details.grp > summary {{ padding:8px 12px; cursor:pointer; }}
  .grpbody {{ padding:4px 14px 12px; }}
  .libfield {{ padding:8px 0; border-top:1px solid #f2f2f2; }}
  .libhead code {{ font-size:13px; }}
  .usen {{ color:var(--dim); font-size:11px; }}
  .libdesc {{ font-size:12.5px; color:#444; margin:3px 0 5px; max-width:82ch; }}
  .libusers {{ display:flex; flex-wrap:wrap; gap:4px; }}
  h2 {{ font-size:15px; margin:26px 0 10px; }}
</style></head><body>
<header>
  <h1>Typ- &amp; Schemabaum</h1>
  <div class="sub">{len(cats)} Kategorien in {len(by_type)} Typen · {n_fields} wiederverwendbare Felder
  in {len(groups)} Gruppen. Gelesen aus <code>schema/category_schemas/</code> und
  <code>schema/fields/</code> — jede Änderung dort erscheint hier automatisch.</div>
</header>
<div class="toolbar">
  <input id="q" type="search" placeholder="Kategorie / Feld suchen …" oninput="filterCats(this.value)">
  <button onclick="expandAll(true)">Alle aufklappen</button>
  <button onclick="expandAll(false)">Alle zuklappen</button>
</div>
<main>
  <div class="legend">Feld-Gruppen: {legend}</div>
  {tree}
  <h2>Feld-Bibliothek &amp; Vererbung</h2>
  <div class="sub" style="margin-bottom:10px">Die wiederverwendbaren Felder je Gruppe und
  welche Kategorien sie erben.</div>
  {_library_section(groups, cats, gcolors)}
</main>
<script>
  function expandAll(v){{ document.querySelectorAll('details').forEach(d=>d.open=v); }}
  function filterCats(q){{
    q = q.trim().toLowerCase();
    document.querySelectorAll('details.cat').forEach(d=>{{
      const hit = !q || d.dataset.search.includes(q);
      d.style.display = hit ? '' : 'none';
      if (hit && q) d.open = true;
    }});
    document.querySelectorAll('details.type').forEach(t=>{{
      const any = [...t.querySelectorAll('details.cat')].some(c=>c.style.display!=='none');
      t.style.display = any ? '' : 'none';
      if (any && q) t.open = true;
    }});
  }}
</script>
</body></html>"""


def write(path: str) -> str:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(build_html())
    return path


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print("->", write(sys.argv[1]))
    else:
        sys.stdout.write(build_html())
