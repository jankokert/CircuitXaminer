"""
kicad_sch.py - Formatschicht für EIN KiCad-Schaltplanblatt (.kicad_sch, KiCad 6 … 10).

Liest, was CircuitXaminer braucht, in einfache Dicts (Längen in mm, Y nach unten wie im
Blatt). Die Projektschicht (kicad_prj.py) verbindet die Blätter und vergibt Netznamen;
build_l1_kicad.py bildet eine Blattinstanz auf L1 ab.

- `lib`        eingebettete Bibliothekssymbole (`lib_symbols`): Pins je Einheit und
               Body-Style (Einheit/Style 0 = gemeinsam), `power` = Power-Symbol
- `symbols`    Instanzen: Lage, Drehung, Spiegelung, Einheit, Felder, Merkmale
               (in_bom/on_board/dnp), Referenzen je Blattpfad (`instances`) und die
               Pins in Blattkoordinaten (`pins`, Anschlusspunkt = `at` des Lib-Pins)
- `wires`, `buses`, `bus_entries`, `junctions`, `no_connects`
- `labels`     lokal/global/hierarchisch (`kind`), Directive-Labels (`netclass_flag`)
               verbinden nichts und kommen nicht hinein
- `sheets`     Unterblätter mit Blattpins
- `free_graphics` Zähler freier Grafik (Text, Linien, Bilder) — nicht ins L1

Bibliothekssymbole stehen mit Y nach OBEN in der Datei (wie in der .kicad_sym), das
Blatt mit Y nach unten. Abbildung eines Lib-Punkts (x, y) auf das Blatt: Y spiegeln,
dann Drehung (Gegenuhrzeigersinn auf dem Bildschirm), dann Spiegelung der Instanz
(`mirror x` = an der X-Achse, `mirror y` = an der Y-Achse) — geprüft gegen die
Netzliste von kicad-cli und das Hersteller-PDF (docs/kicad-importer-plan.md §2).
"""
from __future__ import annotations

import os

import kicad_sexpr as S

# Koordinaten exakt vergleichen: auf 1e-4 mm (KiCad speichert höchstens 4 Nachkommastellen)
QUANT = 10000


# KiCad maskiert in Netznamen (Labels, Blattpins) Zeichen mit Sonderbedeutung
_ESCAPES = {"{slash}": "/", "{backslash}": "\\", "{lt}": "<", "{gt}": ">", "{colon}": ":",
            "{dblquote}": '"', "{quote}": "'", "{bar}": "|", "{space}": " ", "{tab}": "\t",
            "{return}": "\n", "{dollar}": "$", "{brace}": "{", "{comma}": ","}


def unescape(text: str) -> str:
    """{slash} -> / usw. (KiCad-Maskierung in Label-Texten, ab KiCad 6)."""
    if not text or "{" not in text:
        return text
    for k, v in _ESCAPES.items():
        text = text.replace(k, v)
    return text


def q(x: float, y: float) -> tuple:
    """Blattpunkt (mm) -> ganzzahliger Schlüssel für exakten Vergleich."""
    return round(x * QUANT), round(y * QUANT)


def transform(px: float, py: float, angle: float, mirror: str | None) -> tuple:
    """Lib-Punkt (Y oben) -> Versatz im Blatt (Y unten) für Drehung/Spiegelung."""
    x, y = px, -py
    a = int(round(angle)) % 360
    if a == 90:
        x, y = y, -x
    elif a == 180:
        x, y = -x, -y
    elif a == 270:
        x, y = -y, x
    if mirror == "x":
        y = -y
    elif mirror == "y":
        x = -x
    return x, y


def unit_letter(unit: int) -> str:
    """Einheit 1, 2, … -> A, B, … (KiCad-Vorgabe; nach Z: AA, AB …)."""
    out = ""
    while unit > 0:
        unit, r = divmod(unit - 1, 26)
        out = chr(65 + r) + out
    return out


def _pin_dir(angle: float, rot: float, mirror: str | None) -> tuple:
    """Richtung vom Anschlusspunkt zum Körper (Einheitsvektor im Blatt)."""
    import math
    r = math.radians(angle)
    dx, dy = transform(math.cos(r), math.sin(r), rot, mirror)
    return round(dx), round(dy)


def _props(node) -> dict:
    out = {}
    for p in S.kids(node, "property"):
        name, value = S.arg(p, 0), S.arg(p, 1, "")
        eff = S.kid(p, "effects")
        jus = S.kid(eff, "justify")
        out[name] = {"value": value, "at": S.at(p),
                     "hide": bool(S.flag(p, "hide") or S.flag(eff, "hide")),
                     "justify": [a for a in (jus or [])[1:] if isinstance(a, str)],
                     "size": S.num(S.kid(S.kid(eff, "font"), "size"), 0, 1.27)}
    return out


def field_text(prop: dict, sym: dict):
    """Wie KiCad ein Feld (Reference, Value) eines Symbols zeigt: (Ankerpunkt mm,
    senkrecht?, waagerechte Ausrichtung start/middle/end, senkrechte top/middle/bottom,
    Schriftgröße mm) — oder None, wenn verborgen.

    Die Datei hält den Ankerpunkt absolut, Winkel und Ausrichtung aber im Rahmen des
    Bibliothekssymbols; gezeigt wird der Text mit der Lage des Symbols verrechnet und
    stets lesbar (waagerecht von links, senkrecht von unten). Darum: Laufrichtung und
    „unten“ des Textes im Bibliotheksrahmen durch die Symbol-Transformation schicken
    und gegen die lesbare Lage vergleichen."""
    if not prop or prop.get("hide") or prop.get("at") is None or not prop.get("value"):
        return None
    x, y, ang = prop["at"]
    rot, mir = sym["angle"], sym.get("mirror")
    a = int(round(ang)) % 180                          # 0 = waagerecht, 90 = senkrecht (Bibliothek)
    run, down = ((1, 0), (0, -1)) if a == 0 else ((0, 1), (1, 0))   # Bibliothek: Y oben
    run, down = transform(*run, rot, mir), transform(*down, rot, mir)
    vertical = abs(run[1]) > abs(run[0])
    read = (0, -1) if vertical else (1, 0)             # lesbare Laufrichtung im Blatt (Y unten)
    rdown = (1, 0) if vertical else (0, 1)             # lesbares „unten“
    same = lambda v, w: v[0] * w[0] + v[1] * w[1] > 0
    jus = prop.get("justify") or []
    h = "middle"
    if "left" in jus:
        h = "start" if same(run, read) else "end"
    elif "right" in jus:
        h = "end" if same(run, read) else "start"
    v = "middle"
    if "top" in jus:                                   # Anker an der Oberkante: Text darunter
        v = "top" if same(down, rdown) else "bottom"
    elif "bottom" in jus:
        v = "bottom" if same(down, rdown) else "top"
    return (x, y), vertical, h, v, prop.get("size") or 1.27


def _outline(sub) -> list:
    """Eckpunkte der Körpergrafik einer Symbol-Einheit (für den Klickrahmen)."""
    pts = []
    for r in S.kids(sub, "rectangle"):
        for k in ("start", "end"):
            n = S.kid(r, k)
            if n:
                pts.append((S.num(n, 0, 0.0), S.num(n, 1, 0.0)))
    for pl in S.kids(sub, "polyline") + S.kids(sub, "bezier"):
        pts += S.xy_list(pl)
    for c in S.kids(sub, "circle"):
        cx, cy = S.num(S.kid(c, "center"), 0, 0.0), S.num(S.kid(c, "center"), 1, 0.0)
        r = S.num(S.kid(c, "radius"), 0, 0.0)
        pts += [(cx - r, cy - r), (cx + r, cy + r)]
    for a in S.kids(sub, "arc"):
        for k in ("start", "mid", "end"):
            n = S.kid(a, k)
            if n:
                pts.append((S.num(n, 0, 0.0), S.num(n, 1, 0.0)))
    return pts


def _lib_symbols(root) -> dict:
    """Bibliothekssymbole: Name -> {power, pins: [(unit, style, pin-dict)], props, extends}."""
    out = {}
    lib = S.kid(root, "lib_symbols")
    for sym in S.kids(lib, "symbol") if lib else []:
        name = S.arg(sym)
        pins, body = [], []
        for sub in S.kids(sym, "symbol"):              # Name <Symbol>_<Einheit>_<Style>
            parts = (S.arg(sub) or "").rsplit("_", 2)
            try:
                unit, style = int(parts[-2]), int(parts[-1])
            except (ValueError, IndexError):
                unit, style = 0, 0
            body += [(unit, style, pt) for pt in _outline(sub)]
            for p in S.kids(sub, "pin"):
                x, y, a = S.at(p) or (0.0, 0.0, 0.0)
                pins.append((unit, style, {
                    "number": S.kid_arg(p, "number", 0, ""),
                    "name": S.kid_arg(p, "name", 0, ""),
                    "type": S.arg(p, 0, "passive"),
                    "shape": S.arg(p, 1, "line"),
                    "x": x, "y": y, "angle": a,
                    "length": S.num(S.kid(p, "length"), 0, 0.0),
                    "hidden": bool(S.flag(p, "hide")),
                }))
        out[name] = {"power": S.kid(sym, "power") is not None or "power" in sym[1:],
                     "pins": pins, "body": body, "props": _props(sym),
                     "extends": S.kid_arg(sym, "extends"),
                     "units": len({u for u, _, _ in pins if u}) or 1,
                     "pin_numbers_hidden": bool(S.flag(S.kid(sym, "pin_numbers"), "hide")),
                     "in_bom": S.flag(sym, "in_bom") is not False,
                     "on_board": S.flag(sym, "on_board") is not False}
    for name, s in out.items():                    # extends: Pins vom Eltern-Symbol
        if s["extends"] and not s["pins"]:
            lib_name = name.split(":")[0] + ":" + s["extends"] if ":" in name else s["extends"]
            parent = out.get(lib_name) or out.get(s["extends"])
            if parent:
                s["pins"], s["body"] = parent["pins"], parent["body"]
                s["power"] = s["power"] or parent["power"]
    return out


def _instances(node) -> list:
    """(instances (project P (path "/…" (reference R) (unit U)))) -> [(pfad, ref, unit)]."""
    out = []
    ins = S.kid(node, "instances")
    for prj in S.kids(ins, "project") if ins else []:
        for p in S.kids(prj, "path"):
            out.append((S.arg(p), S.kid_arg(p, "reference"),
                        int(S.num(S.kid(p, "unit"), 0, 1) or 1), S.kid_arg(p, "page")))
    return out


def _symbol(node, lib) -> dict:
    lib_id = S.kid_arg(node, "lib_id")
    lib_name = S.kid_arg(node, "lib_name") or lib_id
    x, y, rot = S.at(node) or (0.0, 0.0, 0.0)
    mirror = S.kid_arg(node, "mirror")
    unit = int(S.num(S.kid(node, "unit"), 0, 1) or 1)
    style = int(S.num(S.kid(node, "body_style") or S.kid(node, "convert"), 0, 1) or 1)
    ls = lib.get(lib_name) or lib.get(lib_id) or {"power": False, "pins": [], "body": [],
                                                   "props": {}}
    props = _props(node)
    pins = []
    for u, st, p in ls["pins"]:
        if u not in (0, unit) or st not in (0, style):
            continue
        dx, dy = transform(p["x"], p["y"], rot, mirror)
        pins.append(dict(p, pos=(x + dx, y + dy), dir=_pin_dir(p["angle"], rot, mirror)))
    outline = []
    for u, st, (px, py) in ls.get("body", ()):
        if u in (0, unit) and st in (0, style):
            dx, dy = transform(px, py, rot, mirror)
            outline.append((x + dx, y + dy))
    return {
        "uuid": S.kid_arg(node, "uuid"), "lib_id": lib_id, "lib_name": lib_name,
        "x": x, "y": y, "angle": rot, "mirror": mirror, "unit": unit, "body_style": style,
        "power": bool(ls["power"]), "units": ls.get("units", 1),
        # globales Netzsymbol nur mit Versorgungs-EINGANG (PWR_FLAG hat power_out)
        "global_power": bool(ls["power"]) and any(p["type"] == "power_in" for p in pins),
        "pin_numbers_hidden": ls.get("pin_numbers_hidden", False),
        "in_bom": S.flag(node, "in_bom") is not False,
        "on_board": S.flag(node, "on_board") is not False,
        "dnp": bool(S.flag(node, "dnp")),
        "exclude_from_sim": bool(S.flag(node, "exclude_from_sim")),
        "props": props, "reference": (props.get("Reference") or {}).get("value", ""),
        "value": (props.get("Value") or {}).get("value", ""),
        "instances": _instances(node), "pins": pins, "outline": outline,
        "lib_found": lib_name in lib or lib_id in lib,
    }


_LABELS = {"label": "local", "global_label": "global", "hierarchical_label": "hier"}


class Sheet:
    """Ein .kicad_sch, gelesen."""

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self.name = os.path.splitext(os.path.basename(path))[0]
        root = S.parse_file(path)
        if S.head(root) != "kicad_sch":
            raise ValueError(f"{path}: kein KiCad-Schaltplan (Kopf {S.head(root)!r})")
        self.version = int(S.kid_arg(root, "version", 0, "0"))
        self.uuid = S.kid_arg(root, "uuid")
        self.paper = S.kid_arg(root, "paper")
        tb = S.kid(root, "title_block")
        self.title = {k: S.kid_arg(tb, k) for k in ("title", "date", "rev", "company")} if tb else {}
        self.lib = _lib_symbols(root)
        self.symbols = [_symbol(s, self.lib) for s in S.kids(root, "symbol")]
        self.wires = [S.xy_list(w) for w in S.kids(root, "wire")]
        self.buses = [S.xy_list(w) for w in S.kids(root, "bus")]
        self.bus_entries = []
        for be in S.kids(root, "bus_entry"):
            x, y, _ = S.at(be)
            sz = S.kid(be, "size")
            self.bus_entries.append(((x, y), (x + S.num(sz, 0, 0.0), y + S.num(sz, 1, 0.0))))
        self.junctions = [S.at(j)[:2] for j in S.kids(root, "junction")]
        self.no_connects = [S.at(j)[:2] for j in S.kids(root, "no_connect")]
        self.labels = []
        for head, kind in _LABELS.items():
            for lb in S.kids(root, head):
                x, y, a = S.at(lb)
                self.labels.append({"kind": kind, "text": unescape(S.arg(lb, 0, "")), "pos": (x, y),
                                    "angle": a, "shape": S.kid_arg(lb, "shape"),
                                    "uuid": S.kid_arg(lb, "uuid")})
        self.sheets = []
        for sh in S.kids(root, "sheet"):
            x, y, _ = S.at(sh)
            sz = S.kid(sh, "size")
            props = _props(sh)
            name = (props.get("Sheetname") or props.get("Sheet name") or {}).get("value", "")
            file = (props.get("Sheetfile") or props.get("Sheet file") or {}).get("value", "")
            pins = [{"name": unescape(S.arg(p, 0, "")), "type": S.arg(p, 1), "pos": S.at(p)[:2]}
                    for p in S.kids(sh, "pin")]
            self.sheets.append({"uuid": S.kid_arg(sh, "uuid"), "name": name, "file": file,
                                "pos": (x, y), "size": (S.num(sz, 0, 0.0), S.num(sz, 1, 0.0)),
                                "pins": pins, "instances": _instances(sh)})
        si = S.kid(root, "sheet_instances")
        self.sheet_instances = {S.arg(p): S.kid_arg(p, "page") for p in S.kids(si, "path")} if si else {}
        si = S.kid(root, "symbol_instances")              # KiCad 6: Referenzen zentral
        self.symbol_instances = {S.arg(p): (S.kid_arg(p, "reference"),
                                            int(S.num(S.kid(p, "unit"), 0, 1) or 1))
                                 for p in S.kids(si, "path")} if si else {}
        self.free_graphics = sum(len(S.kids(root, h)) for h in
                                 ("text", "text_box", "polyline", "rectangle", "circle", "arc",
                                  "image", "bezier"))
        self.netclass_flags = len(S.kids(root, "netclass_flag"))


_CACHE: dict = {}


def load(path: str) -> Sheet:
    key = os.path.abspath(path)
    st = os.stat(key)
    hit = _CACHE.get(key)
    if hit and hit[0] == (st.st_mtime, st.st_size):
        return hit[1]
    sh = Sheet(key)
    _CACHE[key] = ((st.st_mtime, st.st_size), sh)
    return sh
