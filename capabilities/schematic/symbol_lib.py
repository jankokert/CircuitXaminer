"""
symbol_lib.py - externe, editierbare Symbolbibliothek (Stufe 1: 2-Pol).

Die generischen Symbolformen (R, C, L, Diode, ...) liegen als kleine, EDITIERBARE
SVG-Dateien unter capabilities/schematic/symbols/ statt im Quellcode. Jedes SVG ist
im KANONISCHEN Rasterrahmen gezeichnet (2-Pol: Pin oben (0,0), Pin unten (0,8),
8er-Rasterabstand). Pin-Anker sind als `<g class="pin" data-name="...">` mit einem
dünnen Kreuz (zwei Diagonalen, Altium-Konvention) markiert.

Beim Rendern:
  1. Bauteil -> Symbol über das Manifest symbols.yaml (`applies_when`).
     Die L1-Koordinaten stehen in einer FESTEN physikalischen Einheit (50 Mil, siehe
     build_l1_edif.UNIT_PT), nicht im Platzierungsraster des CAD-Blatts — sonst passte
     die Spannweiten-Prüfung nur bei Projekten, die zufällig dasselbe Raster benutzen.
  2. Drehung + Verschiebung bilden die Mitte der zwei kanonischen Pin-Anker auf die
     Mitte der REALEN Pins ab. Der Körper behält bei jedem Pinabstand seine Größe
     (ein Grundsymbol: ein Widerstand ist überall gleich lang und breit); nur die
     Anschlussbeine — Linien, die an einem Pin-Anker enden — wachsen oder schrumpfen
     bis zum realen Pin. Reicht der Abstand nicht für Körper + MIN_LEAD je Seite, wird
     der Körper gleichmäßig verkleinert (nie gedehnt).
  3. Das Pin-Kreuz wird entfernt, sobald dort eine Leitung angeschlossen ist
     (unverbundene Pins behalten das Kreuz als Hinweis).

Labels (Refdes/Wert) bleiben vorerst GLOBAL (render_l1) — die im SVG optional
vorbereiteten Label-Anker werden noch nicht ausgewertet.
"""
import os
import re
import math
import xml.etree.ElementTree as ET

import yamlio

_HERE = os.path.dirname(os.path.abspath(__file__))
SYMBOL_DIR = os.path.join(_HERE, "symbols")
MANIFEST = os.path.join(SYMBOL_DIR, "symbols.yaml")
_NS = "http://www.w3.org/2000/svg"

_cache = None


def _ser(el):
    """Element ohne XML-Namespace-Prefixe serialisieren (schlankes Inline-SVG)."""
    s = ET.tostring(el, encoding="unicode")
    s = s.replace(f' xmlns="{_NS}"', "")
    s = re.sub(r"\bns\d+:", "", s)
    return s.strip()


ANCHOR_EPS = 1e-3    # Linienende gilt als „am Pin-Anker“ (Anschlussbein)


def _parse_svg(path):
    """SVG lesen -> {pins:{name:{c:(x,y), svg:str}}, body_svg:str (alles außer Pins,
    für die Übersicht), core_svg:str (ohne Anschlussbeine), leads:[{ends, attrs}]}.
    Anschlussbein = <line>, deren eines oder beide Enden auf einem Pin-Anker liegen;
    `ends` je Ende (Pin-Name oder None, (x, y))."""
    root = ET.parse(path).getroot()
    kids = list(root)
    pins = {}
    for child in kids:
        if "pin" in (child.get("class") or "").split():
            name = child.get("data-name") or str(len(pins) + 1)
            pts = []
            for ln in child.iter(f"{{{_NS}}}line"):
                pts += [(float(ln.get("x1")), float(ln.get("y1"))),
                        (float(ln.get("x2")), float(ln.get("y2")))]
            if pts:
                cx = sum(p[0] for p in pts) / len(pts)
                cy = sum(p[1] for p in pts) / len(pts)
                pins[name] = {"c": (cx, cy), "svg": _ser(child)}

    def anchor(pt):
        return next((nm for nm, p in pins.items() if math.dist(p["c"], pt) < ANCHOR_EPS), None)

    body, core, leads = [], [], []
    for child in kids:
        if "pin" in (child.get("class") or "").split():
            continue
        body.append(_ser(child))
        if child.tag == f"{{{_NS}}}line":
            ends = [(float(child.get("x1")), float(child.get("y1"))),
                    (float(child.get("x2")), float(child.get("y2")))]
            names = [anchor(e) for e in ends]
            if any(names):
                attrs = {k: v for k, v in child.attrib.items()
                         if k not in ("x1", "y1", "x2", "y2")}
                leads.append({"ends": list(zip(names, ends)), "attrs": attrs})
                continue
        core.append(_ser(child))
    return {"pins": pins, "body_svg": "".join(body), "core_svg": "".join(core),
            "leads": leads}


def load():
    """Manifest + SVGs laden (gecacht). Liste von Symbol-Dicts."""
    global _cache
    if _cache is not None:
        return _cache
    out = []
    try:
        man = yamlio.load(MANIFEST) or {}
    except OSError:
        man = {}
    for e in man.get("symbols", []):
        try:
            out.append({**e, **_parse_svg(os.path.join(SYMBOL_DIR, e["file"]))})
        except (OSError, ET.ParseError):
            continue                                   # defektes SVG überspringen (Fallback greift)
    _cache = out
    return out


MIN_LEAD = 0.3       # kürzestes Anschlussbein je Seite, bevor der Körper schrumpft


def match(comp):
    """Erstes Symbol, dessen `applies_when` auf das Bauteil passt (oder None).
    `device` matcht `comp['device_subtype']` (bzw. `device`, alter PDF-Pfad); ein
    Symbol OHNE `device`-Regel ist der Fallback und trifft jeden Subtyp. `closed`
    (true/false) prüft, ob die Lötbrücke laut L1 `jumper_closed` gebrückt ist.
    Der Pinabstand spielt keine Rolle: place() passt die Anschlussbeine an."""
    dev = comp.get("device_subtype") or comp.get("device")
    for s in load():
        w = s.get("applies_when", {})
        if w.get("kind") and comp.get("kind") != w["kind"]:
            continue
        if w.get("pins") is not None and len(comp.get("pins") or []) != w["pins"]:
            continue
        if w.get("device") and dev != w["device"]:
            continue                                   # Subtyp-Symbol nur bei passendem device
        if "closed" in w and bool(comp.get("jumper_closed")) != bool(w["closed"]):
            continue
        if len(s.get("pins", {})) != len(comp.get("pins") or []):
            continue                                   # Pin-Zahl muss zum SVG passen
        return s
    return None


def _role_grid(comp, role):
    return next((p["grid"] for p in comp["pins"] if p.get("role") == role), None)


def _targets(comp, sym):
    """SVG-Pin-Name -> reale Grid-Koordinate. Polar (Diode) per Rolle, sonst per
    Reihenfolge. None, wenn nicht eindeutig abbildbar."""
    names = list(sym["pins"])
    if len(names) != len(comp["pins"]):
        return None
    polar = sym.get("polar")
    if polar and all(_role_grid(comp, polar.get(nm)) for nm in names):
        return {nm: _role_grid(comp, polar[nm]) for nm in names}
    return {nm: comp["pins"][i]["grid"] for i, nm in enumerate(names)}   # Reihenfolge


def _similarity(cA, cB, pA, pB):
    """Matrix (a,b,c,d,e,f), die die Richtung cA->cB auf pA->pB dreht und cA auf pA
    legt (Drehung + Verschiebung, KEINE Skalierung)."""
    ux, uy = cB[0] - cA[0], cB[1] - cA[1]
    wx, wy = pB[0] - pA[0], pB[1] - pA[1]
    lu = math.hypot(ux, uy) or 1.0
    lw = math.hypot(wx, wy) or 1.0
    ux, uy, wx, wy = ux / lu, uy / lu, wx / lw, wy / lw
    cos, sin = ux * wx + uy * wy, ux * wy - uy * wx     # Rotation u -> w
    a, b, c, d = cos, sin, -sin, cos
    e = pA[0] - (a * cA[0] + c * cA[1])
    f = pA[1] - (b * cA[0] + d * cA[1])
    return a, b, c, d, e, f


def _fmt(v):
    return f"{v:.4f}".rstrip("0").rstrip(".")


LINE_W = 0.3                    # Strichstärke der Leitung (render_l1 STYLE line_w)


def _keep_strokes(svg, k):
    """Strichstärken im verkleinerten Körper (Faktor k): Linien bis Leitungsstärke
    bleiben so dick wie die Leitung (ausgeglichen), kräftigere Striche (Platten,
    Balken) schrumpfen mit dem Körper, nie unter Leitungsstärke."""
    def fix(m):
        w = float(m.group(1))
        return f'stroke-width="{_fmt((w if w <= LINE_W else max(LINE_W, w * k)) / k)}"'
    return re.sub(r'stroke-width="([\d.]+)"', fix, svg)


def place(comp, connected=None, show_pins=False, scale=1.0):
    """Platziertes Symbol-SVG (String) für ein Bauteil oder None (kein Match).
    `connected`: Menge belegter Grid-Punkte (Tupel); an belegten Pins wird das
    Kreuz weggelassen. `show_pins=True`: alle Kreuze zeigen (Übersicht).
    `scale`: Symbolmaßstab des Projekts (≤ 1: Bibliothek zeichnet enger, s.
    render_l1.project_symbol_scale) — der Körper wird so verkleinert, die Beine
    reichen weiter bis zum Pin."""
    sym = match(comp)
    if not sym:
        return None
    tgt = _targets(comp, sym)
    if not tgt:
        return None
    names = list(sym["pins"])
    pA, pB = tgt[names[0]], tgt[names[1]]
    cA, cB = sym["pins"][names[0]]["c"], sym["pins"][names[1]]["c"]
    Lc = math.dist(cA, cB) or 1.0
    L = math.dist(pA, pB)
    cm = ((cA[0] + cB[0]) / 2, (cA[1] + cB[1]) / 2)    # Körpermitte (kanonisch)
    st = L / Lc                                        # Anker rücken auf den realen Abstand
    anc = {nm: (cm[0] + (sym["pins"][nm]["c"][0] - cm[0]) * st,
                cm[1] + (sym["pins"][nm]["c"][1] - cm[1]) * st) for nm in names}
    ux, uy = (cB[0] - cA[0]) / Lc, (cB[1] - cA[1]) / Lc
    half = max([abs((pt[0] - cm[0]) * ux + (pt[1] - cm[1]) * uy)
                for ld in sym["leads"] for nm, pt in ld["ends"] if nm is None] or [0.0])
    k = scale if half <= 0 else max(0.2, min(scale, (L / 2 - MIN_LEAD) / half))

    def inner(pt):                                     # Körperpunkt nach der Verkleinerung
        return cm[0] + (pt[0] - cm[0]) * k, cm[1] + (pt[1] - cm[1]) * k

    m = _similarity(anc[names[0]], anc[names[1]], pA, pB)
    parts = [f'<g transform="matrix({" ".join(_fmt(v) for v in m)})">']
    if k < 1.0:
        parts.append(f'<g transform="matrix({_fmt(k)} 0 0 {_fmt(k)} '
                     f'{_fmt(cm[0] * (1 - k))} {_fmt(cm[1] * (1 - k))})">'
                     f'{_keep_strokes(sym["core_svg"], k)}</g>')
    else:
        parts.append(sym["core_svg"])
    for ld in sym["leads"]:                            # Anschlussbeine: Pin -> Körper
        (n1, e1), (n2, e2) = ld["ends"]
        a = anc[n1] if n1 in anc else inner(e1)
        b = anc[n2] if n2 in anc else inner(e2)
        attrs = "".join(f' {k_}="{v}"' for k_, v in ld["attrs"].items())
        parts.append(f'<line x1="{_fmt(a[0])}" y1="{_fmt(a[1])}" x2="{_fmt(b[0])}" '
                     f'y2="{_fmt(b[1])}"{attrs}/>')
    for nm in names:                                   # Pin-Kreuze: nur unverbunden (oder Übersicht)
        conn = connected is not None and tuple(tgt[nm]) in connected
        if show_pins or not conn:
            dx, dy = anc[nm][0] - sym["pins"][nm]["c"][0], anc[nm][1] - sym["pins"][nm]["c"][1]
            parts.append(f'<g transform="translate({_fmt(dx)} {_fmt(dy)})">'
                         f'{sym["pins"][nm]["svg"]}</g>')
    parts.append("</g>")
    return "".join(parts)
