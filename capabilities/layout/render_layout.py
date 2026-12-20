"""
render_layout.py - Layout-Modell (build_layout) -> SVG des Bestückungsplans je Seite.

Gezeichnet wird, wie man die Platine sieht - die Unterseite gespiegelt (Blick auf die
gewendete Platine), auf Wunsch in Schritten von 90° gedreht - in einer von zwei Arten:
der Bestückungsplan (Kontur, Bauteilumrisse, RefDes; Texte stehen nie auf dem Kopf) oder
die Platine selbst (`surface`: Lötstopplack, Kupfer darunter, offene Pads, Bohrungen;
`silk`: Bestückungsdruck; beides einzeln). Aussehen zentral über das Dict STYLE, die
Farbe des Lötstopplacks (samt Druck) über SOLDER_MASKS.

    python render_layout.py <layout.json> <ausgabe.svg> [top|bottom] [0|90|180|270]
"""
from __future__ import annotations

import json
import math
import sys
from xml.sax.saxutils import escape, quoteattr

STYLE = {
    "scale": 10.0,                   # SVG-Einheiten je mm
    "margin": 2.0,                   # Rand um die Platine (mm)
    "background": "#ffffff",
    "board": "#000000", "board_width": 0.2,
    "outline": "#000000", "outline_width": 0.08,
    "text": "#000000", "font": "Arial, Helvetica, sans-serif",
    "text_height": 0.6,              # mm, wenn das Layout keine Höhe nennt
    "font_size": 0.9,                # Schriftgrad je Texthöhe (am PDF-Plan gemessen)
    "cap_height": 0.72,              # Versalhöhe je Schriftgrad (Arial)
    "hit_margin": 0.15,              # Trefferfläche eines Bauteils um seinen Umriss (mm)
    "hit_min": 1.0,                  # kleinste Kante ohne Umriss (mm)
    # Platinenoberfläche (unabhängig vom hellen oder dunklen Design); Lack und Druck
    # kommen aus SOLDER_MASKS
    "laminate": "#b9a463",           # offenes Basismaterial
    "pad": "#d9b45a",                # offenes Kupfer / Oberfläche der Pads
    "hole": "#141414",               # Bohrung
    "tented_hole": 0.45,             # abgedeckte Bohrung: Anteil der Lochfarbe im Lack
    "silk_plain": "#000000",         # Bestückungsdruck ohne Platinenoberfläche
    "silk_width": 0.08,              # Strichbreite des Bestückungsdrucks (mm)
    "round_steps": 6,                # Punkte je Viertelkreis gerundeter Pad-Ecken
    "outline_chunk": 4,              # Segmente je Stück eines Flächenrands
}

# Farbe des Lötstopplacks (project.cix `pcb: solder_mask:`): Bezeichnung, Lack ohne Kupfer
# darunter (`mask`), Lack über Kupfer (`mask_copper`, heller) und Bestückungsdruck (`silk`)
SOLDER_MASKS = {
    "green": {"label": "Grün", "mask": "#14562f", "mask_copper": "#3f8a34",
              "silk": "#f2f2ec"},
    "red": {"label": "Rot", "mask": "#8c1c1f", "mask_copper": "#b8362f", "silk": "#f2f2ec"},
    "blue": {"label": "Blau", "mask": "#123f7c", "mask_copper": "#2c62ac", "silk": "#f2f2ec"},
    "black": {"label": "Schwarz", "mask": "#161616", "mask_copper": "#2e2e2e",
              "silk": "#f2f2ec"},
    "white": {"label": "Weiß", "mask": "#e9e8e2", "mask_copper": "#f6f5ef",
              "silk": "#1a1a1a"},
    "light_blue": {"label": "Hellblau", "mask": "#7fb6df", "mask_copper": "#9ccaec",
                   "silk": "#1a1a1a"},
}
SOLDER_MASK_DEFAULT = "green"


def board_colours(solder_mask: str | None = None) -> dict:
    """Farben von Lack und Druck zum Namen aus SOLDER_MASKS; unbekannt/leer = Vorgabe."""
    return SOLDER_MASKS.get(solder_mask or "") or SOLDER_MASKS[SOLDER_MASK_DEFAULT]


def _bounds(model):
    pts = [p for s in model["board"] for p in s["pts"]]
    if not pts:
        pts = [p for c in model["components"] for s in c["outline"] for p in s["pts"]] \
              or [[0, 0]]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


class Projection:
    """Layout-Koordinaten (mm, y nach oben) <-> SVG-Einheiten einer Seite, im
    Uhrzeigersinn um `rotation` Grad (Vielfache von 90) gedreht. Dieselbe Abbildung für
    die Zeichnung und für alles, was darübergelegt wird."""

    def __init__(self, model: dict, side: str, rotation: int = 0):
        self.k, self.margin = STYLE["scale"], STYLE["margin"]
        self.x0, self.y0, self.x1, self.y1 = _bounds(model)
        self.mirror = side == "bottom"
        self.rotation = rotation % 360
        if self.rotation % 90:
            raise ValueError(f"Drehung nur in Schritten von 90°, nicht {rotation}")
        self._w = (self.x1 - self.x0 + 2 * self.margin) * self.k      # ungedreht
        self._h = (self.y1 - self.y0 + 2 * self.margin) * self.k
        turned = self.rotation in (90, 270)
        self.width, self.height = (self._h, self._w) if turned else (self._w, self._h)

    def point(self, p) -> tuple[float, float]:
        x = (self.x1 - p[0]) if self.mirror else (p[0] - self.x0)
        x, y = (x + self.margin) * self.k, (self.y1 - p[1] + self.margin) * self.k
        w, h = self._w, self._h
        return {0: (x, y), 90: (h - y, x), 180: (w - x, h - y), 270: (y, w - x)}[self.rotation]

    def layout_point(self, x, y) -> tuple[float, float]:
        """Umkehrung: SVG-Punkt -> Layout-Koordinaten (mm)."""
        w, h = self._w, self._h
        x, y = {0: (x, y), 90: (y, h - x), 180: (w - x, h - y), 270: (w - y, x)}[self.rotation]
        u = x / self.k - self.margin
        return (self.x1 - u if self.mirror else u + self.x0,
                self.y1 - (y / self.k - self.margin))


def component_areas(model: dict, side: str, rotation: int = 0) -> dict:
    """{RefDes: {"box": (x0, y0, x1, y1), "shapes": [(Punkte, geschlossen), …]}} der
    Bauteile einer Seite in SVG-Einheiten - die Klick- und Markierungsflächen. Ohne
    Umriss ersatzweise ein Rechteck um Pins bzw. Lage."""
    pr = Projection(model, side, rotation)
    pad, least = STYLE["hit_margin"] * pr.k, STYLE["hit_min"] * pr.k
    out = {}
    for c in model["components"]:
        if c["side"] != side:
            continue
        shapes = [([pr.point(p) for p in s["pts"]], s["closed"]) for s in c["outline"]]
        pts = [p for s, _ in shapes for p in s]
        if not pts:
            pts = [pr.point(p["pos"]) for p in c["pins"]] or [pr.point(c["pos"])]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        if not shapes:
            gx, gy = max(least - (x1 - x0), 0) / 2, max(least - (y1 - y0), 0) / 2
            x0, y0, x1, y1 = x0 - gx, y0 - gy, x1 + gx, y1 + gy
            shapes = [([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True)]
        out[c["refdes"]] = {"box": (x0 - pad, y0 - pad, x1 + pad, y1 + pad), "shapes": shapes}
    return out


def pad_outline(pad: dict, shape: dict | None = None) -> list:
    """Eckpunkte (Layout-mm) der Form `shape` (Vorgabe: die des Pads) am Ort und mit der
    Drehung des Pads; runde Pads zeichnet der Aufrufer als Kreis."""
    g = shape or pad
    w, h = g["w"] / 2, g["h"] / 2
    if g["s"] == "poly":
        pts = g["pts"]
    elif g.get("r"):
        r, n = min(g["r"], w, h), STYLE["round_steps"]
        pts = [(cx + r * math.cos(math.radians(a0 + 90 * k / n)),
                cy + r * math.sin(math.radians(a0 + 90 * k / n)))
               for cx, cy, a0 in ((w - r, h - r, 0), (r - w, h - r, 90),
                                  (r - w, r - h, 180), (w - r, r - h, 270))
               for k in range(n + 1)]
    else:
        pts = [(-w, -h), (w, -h), (w, h), (-w, h)]
    a = math.radians(pad["a"])
    c, s = math.cos(a), math.sin(a)
    x0, y0 = pad["p"]
    return [(x0 + x * c - y * s, y0 + x * s + y * c) for x, y in pts]


def _mix(a: str, b: str, t: float) -> str:
    """Farbe zwischen `a` und `b` (#rrggbb), Anteil `t` von `b`."""
    ca, cb = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (a, b))
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def _openings(pads) -> list:
    """Lötstoppöffnungen der Pads einer Seite für `_in_opening`: (Rechteck, Pad, Form,
    Eckpunkte)."""
    out = []
    for p in pads:
        g = p["open"]
        if not g:
            continue
        poly = None if g["s"] == "round" else pad_outline(p, g)
        r = g["w"] / 2 if poly is None else 0
        xs = [q[0] for q in poly] if poly else [p["p"][0] - r, p["p"][0] + r]
        ys = [q[1] for q in poly] if poly else [p["p"][1] - r, p["p"][1] + r]
        out.append(((min(xs), min(ys), max(xs), max(ys)), p, g, poly))
    return out


def _in_opening(point, openings) -> bool:
    """Liegt `point` (Layout-mm) in einer Lötstoppöffnung (aus `_openings`)?"""
    x, y = point
    for (bx0, by0, bx1, by1), p, g, poly in openings:
        if not (bx0 <= x <= bx1 and by0 <= y <= by1):
            continue
        if poly is None:
            if math.dist(point, p["p"]) < g["w"] / 2:
                return True
            continue
        inside = False
        for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
            if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                inside = not inside
        if inside:
            return True
    return False


def _surface(model, side, pr, pt, text, surface, silk, st) -> list:
    """Die Platine von unten nach oben: Lack, Kupfer, Öffnungen im Lack, Bohrungen,
    Bestückungsdruck. `st` = STYLE samt den Farben des Lötstopplacks."""
    k = pr.k
    layer = model["surface"][side]

    def ring(pts):
        return "M" + " L".join(pt(p) for p in pts) + " Z"

    def area(pts, colour, width, holes=()):
        """Fläche mit Ausschnitten; ihre Ränder sind um `width` breit nachgezogen - in
        kurzen Stücken, denn Qt malt lange Umrisse (Füllflächen) sehr langsam."""
        rings = (pts, *holes)
        d = " ".join(ring(r) for r in rings)
        out = [f'<path d="{d}" fill="{colour}" fill-rule="evenodd"/>']
        if width:
            n = st["outline_chunk"]
            for r in rings:
                loop = [*r, r[0]]
                out += [line(loop[i:i + n + 1], colour, width)
                        for i in range(0, len(loop) - 1, n)]
        return out

    def line(pts, colour, width):
        d = "M" + " L".join(pt(p) for p in pts)
        return (f'<path d="{d}" fill="none" stroke="{colour}" stroke-width="{width * k:g}" '
                f'stroke-linecap="round" stroke-linejoin="round"/>')

    def shape(s, colour):
        if s["closed"]:
            return area(s["pts"], colour, s["w"], s.get("holes", ()))
        return [line(s["pts"], colour, s["w"])] if s["w"] else []

    def circle(p, d, colour):
        x, y = pt(p).split(",")
        return f'<circle cx="{x}" cy="{y}" r="{d / 2 * k:.2f}" fill="{colour}"/>'

    def pad(p, geometry, colour):
        if geometry["s"] == "round":
            return circle(p["p"], geometry["w"], colour)
        return area(pad_outline(p, geometry), colour, 0)[0]

    # Bestückungsdruck: die Lage „Silkscreen“ samt Umrissen und RefDes der Bauteile,
    # so wie ihn die Fertigungsdaten führen
    printed = []
    if silk:
        colour = st["silk"] if surface else st["silk_plain"]
        for s in layer["silk"]:
            pts = s["pts"] + (s["pts"][:1] if s["closed"] else [])
            printed.append(line(pts, colour, s["w"] or st["silk_width"]))
        printed += [text(t, colour) for t in layer["silk_texts"]]
        # Umrisse und RefDes der Bauteile gehören nur zum Druck, wenn das Modell sie so
        # führt (Pulsonix); bei Altium stehen sie schon in `silk`/`silk_texts`
        plan = model.get("silk_outlines", True)
        for c in model["components"] if plan else ():
            if c["side"] != side:
                continue
            printed += [line(s["pts"] + (s["pts"][:1] if s["closed"] else []), colour,
                             st["silk_width"]) for s in c["outline"]]
            printed += [text(t, colour) for t in ([c["label"]] if c["label"] else []) + c["texts"]]
        printed += [text(t, colour) for t in model["texts"] if plan and t["side"] == side]
    out = []
    if surface:
        if model["board"]:
            out += area(model["board"][0]["pts"], st["mask"], 0,
                        [s["pts"] for s in model["board"][1:]])
        copper = st["mask_copper"]
        out += [e for a in layer["areas"] for e in shape(a, copper)]
        out += [line(t["pts"], copper, t["w"]) for t in layer["tracks"] if t["w"]]
        out += [pad(p, p, copper) for p in layer["pads"] if not p.get("bare")]
        out += [text(t, copper, False) for t in layer["copper_texts"]]
        # abgedeckte Vias: Bohrung gedämpft unter dem Lack (im Pad zeigt sie sich unten offen)
        openings = _openings(layer["pads"])
        tented = _mix(st["mask_copper"], st["hole"], st["tented_hole"])
        open_drill = [p for p in layer["pads"] if p.get("drill")
                      and (p["open"] or p.get("bare") or _in_opening(p["p"], openings))]
        shown = {id(p) for p in open_drill}
        out += [circle(p["p"], p["drill"], tented) for p in layer["pads"]
                if p.get("drill") and id(p) not in shown]
        out += printed                       # Öffnungen sparen den Druck wieder aus
        out += [e for a in layer["mask"] for e in shape(a, st["laminate"])]
        out += [e for a in layer["areas"] if a.get("exposed") for e in shape(a, st["pad"])]
        for p in layer["pads"]:
            opening = p["open"]
            if not opening:
                continue
            out.append(pad(p, opening, st["laminate"]))
            if not p.get("bare"):                     # offen liegt das Kleinere von beiden
                small = min((p, opening), key=lambda g: g["w"] * g["h"])
                out.append(pad(p, small, st["pad"]))
        out += [text(t, st["pad"], False) for t in layer["mask_texts"]]
        # Bohrungen, soweit der Lack dort offen ist - auch in der Öffnung eines anderen
        # Pads (Via im Pad)
        out += [circle(p["p"], p["drill"], st["hole"]) for p in open_drill]
    else:
        out += [line(s["pts"] + s["pts"][:1], st["board"], st["board_width"])
                for s in model["board"]]
        out += printed
    return out


def render(model: dict, side: str = "top", rotation: int = 0, background: bool = True,
           surface: bool = False, silk: bool = False, solder_mask: str | None = None) -> str:
    """SVG der Seite `side`: mit `surface` und/oder `silk` die Platine (Lackfarbe
    `solder_mask` aus SOLDER_MASKS), sonst der Bestückungsplan (jedes Bauteil eine Gruppe
    mit data-refdes). Ohne `background` bleibt die Fläche durchsichtig."""
    head, elements = render_elements(model, side, rotation, background, surface, silk,
                                     solder_mask)
    return "\n".join([head, *elements, "</svg>"])


def render_elements(model: dict, side: str = "top", rotation: int = 0, background: bool = True,
                    surface: bool = False, silk: bool = False,
                    solder_mask: str | None = None) -> tuple[str, list]:
    """Wie `render`, aber als (SVG-Anfang, Elemente in Malreihenfolge) - jedes Element
    für sich vollständig, damit der Aufrufer die Zeichnung teilen kann."""
    st = {**STYLE, **board_colours(solder_mask)}
    pr = Projection(model, side, rotation)
    k, mirror = pr.k, pr.mirror

    def pt(p):
        x, y = pr.point(p)
        return f"{x:.2f},{y:.2f}"

    def path(shape, colour, width):
        d = "M" + " L".join(pt(p) for p in shape["pts"]) + (" Z" if shape["closed"] else "")
        return (f'<path d="{d}" fill="none" stroke="{colour}" stroke-width="{width * k:g}" '
                f'stroke-linecap="round" stroke-linejoin="round"/>')

    def text(t, colour=None, readable=True):
        size = (t.get("height") or st["text_height"]) * st["font_size"]
        x, y = pt(t["pos"]).split(",")
        angle = t["angle"] % 360
        if mirror:
            angle = (-angle) % 360
        angle = (angle - pr.rotation) % 360        # Drehung der Ansicht
        flipped = readable and 90 < angle <= 270   # im Plan nie auf dem Kopf lesen
        if flipped:
            angle -= 180
        # Grundlinie selbst setzen: Qt (SVG Tiny) kennt dominant-baseline nicht
        cap = size * st["cap_height"] * k
        # gewendet muss ein unten verankerter Text auf derselben Seite des Ankers bleiben
        shift = cap / 2 if t["valign"] == "middle" else cap if flipped else 0
        base = float(y) + shift
        turn = f' transform="rotate({-angle:g} {x} {y})"' if angle % 360 else ""
        anchor = "middle"
        if t.get("halign") == "left":              # gewendet endet der Text am Anker
            anchor = "end" if flipped else "start"
        return (f'<text x="{x}" y="{base:.2f}" text-anchor="{anchor}" '
                f'font-family={quoteattr(st["font"])} '
                f'font-size="{size * k:.2f}" fill="{colour or st["text"]}"{turn}>'
                f'{escape(t["text"])}</text>')

    w, h = pr.width, pr.height
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.2f}" height="{h:.2f}" '
            f'viewBox="0 0 {w:.2f} {h:.2f}">')
    out = []
    if background:
        out.append(f'<rect width="100%" height="100%" fill="{st["background"]}"/>')
    if surface or silk:
        out += _surface(model, side, pr, pt, text, surface, silk, st)
    else:
        out += [path(s, st["board"], st["board_width"]) for s in model["board"]]
        for c in model["components"]:
            if c["side"] != side:
                continue
            group = [path(s, st["outline"], st["outline_width"]) for s in c["outline"]]
            group += [text(t) for t in ([c["label"]] if c["label"] else []) + c["texts"]]
            out.append("\n".join([f'<g data-refdes={quoteattr(c["refdes"])}>', *group, "</g>"]))
        out += [text(t) for t in model["texts"] if t["side"] == side]
    return head, out


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    with open(argv[1], encoding="utf-8") as f:
        model = json.load(f)
    with open(argv[2], "w", encoding="utf-8") as f:
        f.write(render(model, argv[3] if len(argv) > 3 else "top",
                       int(argv[4]) if len(argv) > 4 else 0))
    print(f"geschrieben: {argv[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
