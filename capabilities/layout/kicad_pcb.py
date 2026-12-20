"""
kicad_pcb.py - Reader für das KiCad-Layout (.kicad_pcb) -> Layout-Modell.

Gegenstück zu altium_pcbdoc.py: liest die Datei und liefert DASSELBE quellneutrale Modell
(docs/layout-schema.md), damit Bestückungsplan, Platinenansicht (Kupfer, Pads, Lötstopp,
Bestückungsdruck) und Cross-Select für KiCad-Projekte ohne Sonderweg laufen.

Format
------
Die .kicad_pcb ist ein S-Ausdruck wie der Schaltplan; gelesen wird mit demselben Leser
(capabilities/schematic/kicad_sexpr.py). Längen in mm, y nach UNTEN, Winkel in Grad
gegen den Uhrzeigersinn (wie auf dem Bildschirm gesehen).

- **Ursprung:** der Hilfsachsen-Ursprung (``setup/aux_axis_origin``, Ursprung der
  Fertigungsdaten und des Pick-and-Place), sonst der Raster-Ursprung, sonst 0/0.
  Das Modell rechnet y nach oben: ``y_modell = y_ursprung - y_datei``.
- **Footprints:** ``(footprint "<lib>:<name>" (layer F.Cu|B.Cu) (at x y [winkel]) …)``
  (KiCad 5: ``module``). Alle Kinder stehen in Footprint-Koordinaten (ungedreht); bei
  Footprints auf der Unterseite sind sie in der Datei schon gespiegelt. Pads und Texte
  tragen dagegen ihren ABSOLUTEN Winkel (Footprint-Drehung eingerechnet).
- **RefDes:** ``fp_text reference`` (bis KiCad 7) bzw. ``property "Reference"``
  (ab KiCad 8) — derselbe Bezeichner wie im Schaltplan, also die Brücke fürs
  Cross-Select. Beschriftung im Plan: ``${REFERENCE}`` auf der Fab-Lage, sonst der
  RefDes-Text selbst.
- **Lagen** über ihre kanonischen Namen (``F.Cu``, ``B.Mask``, ``F.SilkS``/
  ``F.Silkscreen``, ``F.Fab``, ``F.CrtYd``, ``Edge.Cuts``); Innenlagen bleiben weg.
- **Umriss** je Bauteil: erste gefüllte Lage aus Fab → Courtyard → Bestückungsdruck.
- **Oberfläche:** Leiterbahnen (``segment``/``arc``, mit Netzname), gefüllte Zonen
  (``filled_polygon``), Pads (Formen circle/rect/oval/roundrect/trapezoid/
  chamfered_rect/custom), Vias, Grafik und Texte der Außenlagen.
  Lötstoppöffnung = Kupfer + Rand (Pad, sonst Footprint, sonst
  ``setup/pad_to_mask_clearance``), nur wenn das Pad die Mask-Lage nennt. Vias sind
  abgedeckt, außer der Plot sagt ``viasonmask yes`` bzw. ab KiCad 9 ``tenting``.

Grenzen: Text-Breite geschätzt (Stroke-Font, kein Messen), Langlöcher als runde Bohrung
(kleinere Seite), Bézierkurven als Polygonzug ihrer Stützpunkte, ``text_box`` fehlt.

    python kicad_pcb.py <datei.kicad_pcb> [<ausgabe.json>]
"""
from __future__ import annotations

import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "schematic"))
import kicad_sexpr as S                                          # noqa: E402
from kicad_sch import unescape                                   # noqa: E402
from refsort import refdes_key                                   # noqa: E402

from layout_geometry import arc_points, arc_through, chain_segments, grow  # noqa: E402

SCHEMA = "layout/1"
SIDES = ("top", "bottom")
PREFIX = {"top": "F.", "bottom": "B."}
# Lagenarten (ohne Seiten-Präfix); KiCad 7 kürzt, KiCad 8+ nennt sie auch ausgeschrieben
KINDS = {"Cu": "copper", "Mask": "mask", "SilkS": "silk", "Silkscreen": "silk",
         "Fab": "fab", "CrtYd": "courtyard", "Courtyard": "courtyard"}
# Umriss eines Bauteils im Bestückungsplan: je Bauteil die erste Lagenart mit Grafik
OUTLINE_KINDS = ("fab", "courtyard", "silk")
REF_VARS = ("${REFERENCE}", "%R")
GRAPHICS = ("line", "arc", "circle", "rect", "poly", "curve")
CHAR_WIDTH = 0.9                      # Stroke-Font: Zeichenvorschub ≈ 0,9 × Breite
LINE_SPACING = 1.62                   # Zeilenabstand mehrzeiliger Texte (KiCad)


class FormatError(Exception):
    """Die Datei ist keine lesbare .kicad_pcb."""


def layer_of(name: str | None):
    """KiCad-Lagenname -> (Seite, Art) für die Außenlagen, sonst (None, None);
    ``Edge.Cuts`` -> (None, "edge")."""
    if not name:
        return None, None
    if name == "Edge.Cuts":
        return None, "edge"
    for side, p in PREFIX.items():
        if name.startswith(p):
            kind = KINDS.get(name[len(p):])
            if kind:
                return side, kind
    return None, None


def net_name(raw) -> str | None:
    """Netzname wie im Schaltplan-Import: Escapes aufgelöst, ohne das führende „/“ des
    Wurzelblatts; unbenannt -> None."""
    if not raw:
        return None
    name = unescape(str(raw))
    return name[1:] if name.startswith("/") else name


def width_of(node) -> float:
    """Strichbreite: ``(stroke (width w))`` (ab KiCad 6) bzw. ``(width w)``."""
    st = S.kid(node, "stroke")
    w = S.num(S.kid(st, "width")) if st else None
    if w is None:
        w = S.num(S.kid(node, "width"))
    return max(w or 0.0, 0.0)


def is_filled(node, default=False) -> bool:
    """``(fill solid|yes)`` bzw. ``(fill (type …))``; fehlt die Angabe: `default`."""
    f = S.kid(node, "fill")
    if f is None:
        return default
    v = S.arg(f) or S.kid_arg(f, "type")
    return v in ("solid", "yes", "outline", "color", "background")


def xy(node, name):
    k = S.kid(node, name)
    return (S.num(k, 0, 0.0), S.num(k, 1, 0.0)) if k else None


def poly_points(node) -> list:
    """``(pts (xy …) (arc (start)(mid)(end)) …)`` -> Punktliste (Bögen aufgelöst)."""
    out = []
    for q in S.kids(S.kid(node, "pts") or [], None):
        if q[0] == "xy":
            out.append((S.num(q, 0, 0.0), S.num(q, 1, 0.0)))
        elif q[0] == "arc":
            pts = arc_through(xy(q, "start"), xy(q, "mid"), xy(q, "end"))
            out += pts if not out else pts[1:] if _same(out[-1], pts[0]) else pts
    return out


def _same(a, b, tol=1e-6):
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def graphic_points(node) -> tuple[list, bool, bool] | None:
    """Grafik (``gr_*``/``fp_*``) in ihren eigenen Koordinaten (y nach unten) ->
    (Punkte, geschlossen, gefüllt); unbekannte Formen -> None."""
    kind = node[0].split("_", 1)[1]
    if kind == "line":
        return [xy(node, "start"), xy(node, "end")], False, False
    if kind == "arc":
        if S.kid(node, "mid"):                           # ab KiCad 6: drei Punkte
            return arc_through(xy(node, "start"), xy(node, "mid"), xy(node, "end")), \
                False, False
        c, a = xy(node, "start"), xy(node, "end")        # KiCad 5: Mitte, Anfang, Winkel
        sweep = S.num(S.kid(node, "angle"), 0, 0.0)
        r = math.hypot(a[0] - c[0], a[1] - c[1])
        start = math.degrees(math.atan2(-(a[1] - c[1]), a[0] - c[0]))
        # Winkel im Uhrzeigersinn auf dem Bildschirm (y nach unten) = gegen ihn bei y oben
        pts = arc_points((c[0], -c[1]), r, start - sweep, start) if sweep > 0 else \
            arc_points((c[0], -c[1]), r, start, start - sweep)
        pts = [(x, -y) for x, y in pts]
        if not _same(pts[0], a):
            pts.reverse()
        return pts, False, False
    if kind == "circle":
        c, e = xy(node, "center"), xy(node, "end")
        r = math.hypot(e[0] - c[0], e[1] - c[1])
        return arc_points(c, r, 0, 360)[:-1], True, is_filled(node)
    if kind == "rect":
        (x0, y0), (x1, y1) = xy(node, "start"), xy(node, "end")
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], True, is_filled(node)
    if kind == "poly":
        return poly_points(node), True, is_filled(node, default=True)
    if kind == "curve":
        return poly_points(node), False, False
    return None


class Transform:
    """Footprint-Koordinaten (y nach unten) -> Datei-Koordinaten (y nach unten)."""

    def __init__(self, x=0.0, y=0.0, angle=0.0):
        self.x, self.y = x, y
        a = math.radians(angle or 0.0)
        self.c, self.s = math.cos(a), math.sin(a)

    def __call__(self, p):
        lx, ly = p
        return (self.x + lx * self.c + ly * self.s, self.y - lx * self.s + ly * self.c)


IDENTITY = Transform()


# ===================================================================== Dokument
class KicadPcb:
    """Rohbaum einer .kicad_pcb mit den Angaben, die alle Teile brauchen."""

    def __init__(self, path: str):
        try:
            self.root = S.parse_file(path)
        except (S.SexprError, UnicodeDecodeError) as e:
            raise FormatError(f"{os.path.basename(path)}: {e}") from e
        if S.head(self.root) != "kicad_pcb":
            raise FormatError(f"{os.path.basename(path)} ist keine KiCad-Leiterplatte "
                              f"(Kopf {S.head(self.root)!r})")
        setup = S.kid(self.root, "setup")
        origin = xy(setup, "aux_axis_origin") if setup else None
        if not origin or origin == (0.0, 0.0):
            origin = (xy(setup, "grid_origin") if setup else None) or origin or (0.0, 0.0)
        self.origin = origin
        self.mask_margin = S.num(S.kid(setup, "pad_to_mask_clearance"), 0, 0.0) \
            if setup else 0.0
        self.via_tented = self._via_tenting(setup)
        self.nets = {}
        for n in S.kids(self.root, "net"):
            if S.arg(n, 1) is not None:
                self.nets[S.arg(n, 0)] = S.arg(n, 1)
        self.footprints = S.kids(self.root, "footprint") + S.kids(self.root, "module")

    @staticmethod
    def _via_tenting(setup) -> dict:
        """Seite -> Via abgedeckt? KiCad 9+: ``(tenting front back)``; davor der Plot-
        Schalter ``viasonmask`` (ja = offen); Vorgabe abgedeckt."""
        t = S.kid(setup, "tenting") if setup else None
        if t is not None:
            atoms = {a for a in t[1:] if not S.is_node(a)}
            return {"top": "front" in atoms or S.flag(t, "front") is True,
                    "bottom": "back" in atoms or S.flag(t, "back") is True}
        plot = S.kid(setup, "pcbplotparams") if setup else None
        on_mask = S.kid_arg(plot, "viasonmask") in ("true", "yes") if plot else False
        return {"top": not on_mask, "bottom": not on_mask}

    def net(self, node) -> str | None:
        """Netz eines Objekts: ``(net 5)`` über die Netztabelle bzw. ``(net "Name")``."""
        n = S.kid(node, "net")
        if n is None:
            return None
        raw = S.arg(n, 1) if S.arg(n, 1) is not None else S.arg(n, 0)
        return net_name(self.nets.get(raw, raw) if raw not in (None, "0") else None)


# ===================================================================== Modell
class _Builder:
    def __init__(self, doc: KicadPcb):
        self.doc = doc

    # ------------------------------------------------------------ Grundformen
    def mm(self, p) -> list:
        ox, oy = self.doc.origin
        return [round(p[0] - ox, 4), round(oy - p[1], 4)]

    def shape(self, node, tf=IDENTITY) -> dict | None:
        """Grafik -> Modellform. Gefüllt = geschlossene Fläche (w = Rand); ungefüllt
        geschlossen = Linienzug mit Endpunkt am Anfang (sonst füllte die Ansicht ihn)."""
        g = graphic_points(node)
        if not g or len(g[0]) < 2 or any(p is None for p in g[0]):
            return None
        pts, closed, filled = g
        out = [self.mm(tf(p)) for p in pts]
        if closed and not filled:
            out.append(out[0])
            closed = False
        return {"pts": out, "closed": closed, "w": round(width_of(node), 4)}

    def text(self, node, value, tf=IDENTITY) -> dict | None:
        """Text -> Modelltext(e) mit der Mitte der Textfläche als Anker; mehrzeilig je
        Zeile ein Text."""
        a = S.at(node)
        if a is None or not value:
            return None
        eff = S.kid(node, "effects")
        size = S.kid(S.kid(eff, "font"), "size") if eff else None
        h = S.num(size, 0, 1.0) if size else 1.0
        w = S.num(size, 1, h) if size else h
        just = S.kid(eff, "justify") if eff else None
        flags = {x for x in (just or [])[1:] if not S.is_node(x)}
        angle = a[2] % 360
        p = tf((a[0], a[1]))
        anchor = complex(*self.mm(p))
        rad = math.radians(angle)
        along = complex(math.cos(rad), math.sin(rad))    # Leserichtung (y oben)
        if "mirror" in flags:                            # von oben gesehen gespiegelt
            along = -along
        up = complex(-math.sin(rad), math.cos(rad))
        lines = str(value).split("\n")
        width = max(len(s) for s in lines) * w * CHAR_WIDTH
        block = h + (len(lines) - 1) * h * LINE_SPACING
        centre = anchor
        if "left" in flags:
            centre += along * width / 2
        elif "right" in flags:
            centre -= along * width / 2
        if "top" in flags:
            centre -= up * block / 2
        elif "bottom" in flags:
            centre += up * block / 2
        out = []
        for i, s in enumerate(lines):
            c = centre + up * (block / 2 - h / 2 - i * h * LINE_SPACING)
            if s.strip():
                out.append({"text": s, "pos": [round(c.real, 4), round(c.imag, 4)],
                            "angle": round(angle, 3), "height": round(h, 3),
                            "valign": "middle"})
        return out or None

    @staticmethod
    def hidden(node) -> bool:
        return bool(S.flag(node, "hide") or S.flag(S.kid(node, "effects"), "hide"))

    # ------------------------------------------------------------ Footprints
    def fp_texts(self, fp):
        """Texte eines Footprints: (Art, Wert, Knoten); Art reference/value/user bzw. der
        Name der Eigenschaft (ab KiCad 8)."""
        for t in S.kids(fp, "fp_text"):
            yield S.arg(t, 0), S.arg(t, 1, ""), t
        for t in S.kids(fp, "property"):
            if S.kid(t, "layer") is not None:
                yield S.arg(t, 0, "").lower(), S.arg(t, 1, ""), t

    @staticmethod
    def refdes(fp) -> str:
        for t in S.kids(fp, "fp_text"):
            if S.arg(t, 0) == "reference":
                return S.arg(t, 1, "")
        for t in S.kids(fp, "property"):
            if S.arg(t, 0) == "Reference":
                return S.arg(t, 1, "")
        return ""

    def component(self, fp) -> dict:
        x, y, angle = S.at(fp) or (0.0, 0.0, 0.0)
        tf = Transform(x, y, angle)
        side = "bottom" if S.kid_arg(fp, "layer") == "B.Cu" else "top"
        refdes = self.refdes(fp)
        by_kind = {}
        for g in fp[1:]:
            if S.head(g) in tuple(f"fp_{k}" for k in GRAPHICS):
                s, kind = layer_of(S.kid_arg(g, "layer"))
                if s == side and kind in OUTLINE_KINDS:
                    by_kind.setdefault(kind, []).append(g)
        outline = []
        for kind in OUTLINE_KINDS:
            if by_kind.get(kind):
                shapes = [s for s in (self.shape(g, tf) for g in by_kind[kind]) if s]
                outline = chain_segments([s["pts"] for s in shapes if not s["closed"]])
                outline += [{"pts": s["pts"], "closed": True} for s in shapes if s["closed"]]
                break
        label = None
        texts = list(self.fp_texts(fp))
        for kind, value, t in texts:                     # ${REFERENCE} auf der Fab-Lage
            s, lk = layer_of(S.kid_arg(t, "layer"))
            if kind == "user" and value in REF_VARS and lk == "fab" and s == side \
                    and not self.hidden(t):
                label = self.text(t, refdes, tf)
                break
        if label is None:                                # sonst der RefDes-Text selbst
            for kind, value, t in texts:
                if kind == "reference":
                    label = self.text(t, refdes, tf)
                    break
        pins = [{"num": S.arg(p, 0), "pos": self.mm(tf(S.at(p)[:2]))}
                for p in S.kids(fp, "pad") if S.arg(p, 0) and S.at(p)]
        footprint = S.arg(fp, 0, "")
        return {"refdes": refdes, "side": side, "pos": self.mm((x, y)),
                "angle": round(angle % 360, 3),
                "footprint": footprint.split(":", 1)[-1], "outline": outline,
                "label": label[0] if label else None, "texts": [], "pins": pins}

    # ------------------------------------------------------------ Oberfläche
    def surface(self) -> dict:
        out = {s: {"areas": [], "tracks": [], "pads": [], "copper_texts": [], "mask": [],
                   "mask_texts": [], "silk": [], "silk_texts": []} for s in SIDES}
        root = self.doc.root
        for node in S.kids(root, None):                  # Leiterbahnen
            if node[0] not in ("segment", "arc"):
                continue
            side, kind = layer_of(S.kid_arg(node, "layer"))
            if kind != "copper":
                continue
            if node[0] == "segment":
                pts = [xy(node, "start"), xy(node, "end")]
            else:
                pts = arc_through(xy(node, "start"), xy(node, "mid"), xy(node, "end"))
            net = self.doc.net(node)
            out[side]["tracks"].append({"pts": [self.mm(p) for p in pts],
                                        "w": round(width_of(node), 4),
                                        **({"net": net} if net else {})})
        for z in S.kids(root, "zone"):                   # gefüllte Zonen
            own = S.kid_arg(z, "layer")
            for fpoly in S.kids(z, "filled_polygon"):
                side, kind = layer_of(S.kid_arg(fpoly, "layer") or own)
                pts = poly_points(fpoly)
                if kind == "copper" and len(pts) > 2:
                    out[side]["areas"].append({"pts": [self.mm(p) for p in pts],
                                               "closed": True, "w": 0})
        for g in S.kids(root, None):                     # Grafik und Texte der Platine
            if g[0] in tuple(f"gr_{k}" for k in GRAPHICS):
                self._graphic(out, g, IDENTITY)
            elif g[0] == "gr_text":
                self._text(out, g, S.arg(g, 0, ""), IDENTITY)
        for fp in self.doc.footprints:                   # Grafik und Texte der Bauteile
            x, y, angle = S.at(fp) or (0.0, 0.0, 0.0)
            tf = Transform(x, y, angle)
            refdes = self.refdes(fp)
            for g in fp[1:]:
                if S.head(g) in tuple(f"fp_{k}" for k in GRAPHICS):
                    self._graphic(out, g, tf)
            for kind, value, t in self.fp_texts(fp):
                if self.hidden(t):
                    continue
                if value in REF_VARS or kind == "reference":
                    value = refdes
                elif value == "${VALUE}":
                    value = next((v for k, v, _ in self.fp_texts(fp) if k == "value"), "")
                self._text(out, t, value, tf)
            self.pads(out, fp, tf)
        self.vias(out)
        return out

    def _graphic(self, out, g, tf):
        side, kind = layer_of(S.kid_arg(g, "layer"))
        if kind not in ("copper", "mask", "silk"):
            return
        s = self.shape(g, tf)
        if not s:
            return
        if kind == "copper" and not s["closed"]:
            out[side]["tracks"].append({"pts": s["pts"], "w": s["w"]})
        else:
            out[side]["areas" if kind == "copper" else kind].append(s)

    def _text(self, out, t, value, tf):
        side, kind = layer_of(S.kid_arg(t, "layer"))
        target = {"copper": "copper_texts", "mask": "mask_texts",
                  "silk": "silk_texts"}.get(kind)
        if target and not self.hidden(t):
            out[side][target] += self.text(t, value, tf) or []

    # ------------------------------------------------------------ Pads und Vias
    @staticmethod
    def pad_geometry(p) -> dict:
        """Pad-Form -> Modell (`s`, `w`, `h`, `r`, `pts`); w entlang x bei 0°, Punkte
        relativ zur Pad-Mitte mit y nach oben."""
        shape = S.arg(p, 2, "rect")
        size = S.kid(p, "size")
        w, h = S.num(size, 0, 0.0), S.num(size, 1, S.num(size, 0, 0.0))
        w, h = round(w, 4), round(h, 4)
        if shape == "circle" or (shape == "oval" and abs(w - h) < 1e-9):
            return {"s": "round", "w": w, "h": w}
        if shape == "oval":
            return {"s": "rect", "w": w, "h": h, "r": round(min(w, h) / 2, 4)}
        if shape == "roundrect":
            ratio = S.num(S.kid(p, "roundrect_rratio"), 0, 0.25)
            return {"s": "rect", "w": w, "h": h, "r": round(min(w, h) * ratio, 4)}
        if shape == "trapezoid":
            d = S.kid(p, "rect_delta")
            dx, dy = (S.num(d, 0, 0.0) / 2, S.num(d, 1, 0.0) / 2) if d else (0.0, 0.0)
            hx, hy = w / 2, h / 2
            pts = [(-hx - dy, hy + dx), (-hx + dy, -hy - dx),
                   (hx - dy, -hy + dx), (hx + dy, hy - dx)]
            return {"s": "poly", "w": w, "h": h,
                    "pts": [[round(x, 4), round(-y, 4)] for x, y in pts]}
        if shape == "chamfered_rect":
            c = min(w, h) * (S.num(S.kid(p, "chamfer_ratio"), 0, 0.2))
            corners = set((S.kid(p, "chamfer") or [])[1:])
            hx, hy = w / 2, h / 2
            pts = []                                     # y nach unten, im Uhrzeigersinn
            for (x, y), name, (ax, ay), (bx, by) in (
                    ((-hx, -hy), "top_left", (0, c), (c, 0)),
                    ((hx, -hy), "top_right", (-c, 0), (0, c)),
                    ((hx, hy), "bottom_right", (0, -c), (-c, 0)),
                    ((-hx, hy), "bottom_left", (c, 0), (0, -c))):
                pts += [(x + ax, y + ay), (x + bx, y + by)] if name in corners else [(x, y)]
            return {"s": "poly", "w": w, "h": h,
                    "pts": [[round(x, 4), round(-y, 4)] for x, y in pts]}
        if shape == "custom":
            polys = [poly_points(g) for g in S.kids(S.kid(p, "primitives") or [], "gr_poly")]
            polys = [q for q in polys if len(q) > 2]
            if polys:
                pts = max(polys, key=len)
                xs, ys = [q[0] for q in pts], [q[1] for q in pts]
                return {"s": "poly", "w": round(max(xs) - min(xs), 4),
                        "h": round(max(ys) - min(ys), 4),
                        "pts": [[round(x, 4), round(-y, 4)] for x, y in pts]}
            anchor = S.kid_arg(S.kid(p, "options"), "anchor", 0, "rect")
            if anchor == "circle":
                return {"s": "round", "w": w, "h": w}
        return {"s": "rect", "w": w, "h": h}

    @staticmethod
    def pad_sides(layers) -> tuple[set, set]:
        """Pad-Lagen -> (Seiten mit Kupfer, Seiten mit Lötstoppöffnung)."""
        copper, mask = set(), set()
        for name in layers:
            if name in ("*.Cu", "F&B.Cu"):
                copper |= set(SIDES)
            elif name == "*.Mask":
                mask |= set(SIDES)
            else:
                side, kind = layer_of(name)
                if kind == "copper":
                    copper.add(side)
                elif kind == "mask":
                    mask.add(side)
        return copper, mask

    def pads(self, out, fp, tf):
        fp_margin = S.num(S.kid(fp, "solder_mask_margin"), 0, None)
        for p in S.kids(fp, "pad"):
            a = S.at(p)
            if a is None:
                continue
            kind = S.arg(p, 1, "smd")
            copper_sides, mask_sides = self.pad_sides((S.kid(p, "layers") or [])[1:])
            drill_node = S.kid(p, "drill")
            nums = [S.num(drill_node, i) for i in range(3)] if drill_node else []
            nums = [n for n in nums if n is not None]
            drill = round(min(nums), 4) if nums else 0.0   # Langloch: kleinere Seite
            copper = self.pad_geometry(p)
            bare = drill > 0 and (not copper_sides or drill >= max(copper["w"], copper["h"]))
            if drill > 0:                                 # Bohrung geht durch beide Seiten
                sides = SIDES
            else:
                sides = tuple(s for s in SIDES if s in copper_sides)
            margin = S.num(S.kid(p, "solder_mask_margin"), 0, None)
            if margin is None:
                margin = fp_margin if fp_margin is not None else self.doc.mask_margin
            for side in sides:
                opening = grow(copper, round(margin, 4)) if side in mask_sides else None
                entry = {"p": self.mm(tf(a[:2])), "a": round(a[2] % 360, 3), **copper}
                if drill > 0:
                    entry["drill"] = drill
                if bare or (kind == "np_thru_hole" and side not in copper_sides):
                    entry["bare"] = True
                entry["open"] = opening if opening and opening["w"] > 0 and opening["h"] > 0 \
                    else None
                out[side]["pads"].append(entry)

    def vias(self, out):
        for v in S.kids(self.doc.root, "via"):
            a = S.at(v)
            if a is None:
                continue
            d = round(S.num(S.kid(v, "size"), 0, 0.0), 4)
            drill = round(S.num(S.kid(v, "drill"), 0, 0.0), 4)
            layers = (S.kid(v, "layers") or [])[1:]
            own = S.kid(v, "tenting")
            for side in SIDES:
                if PREFIX[side] + "Cu" not in layers:   # blind/vergraben: nicht außen
                    continue
                tented = self.doc.via_tented[side]
                if own is not None:                     # eigene Angabe am Via (KiCad 9+)
                    f = S.flag(own, "front" if side == "top" else "back")
                    tented = tented if f is None else f
                copper = {"s": "round", "w": d, "h": d}
                entry = {"p": self.mm(a[:2]), "a": 0, **copper}
                if drill > 0:
                    entry["drill"] = drill
                    if drill >= d:
                        entry["bare"] = True
                entry["open"] = None if tented else grow(copper, round(self.doc.mask_margin, 4))
                out[side]["pads"].append(entry)

    # ------------------------------------------------------------ Kontur
    def board(self) -> list:
        """Kontur aus ``Edge.Cuts`` (Platine und Footprints): verbundene Züge, der größte
        zuerst, weitere geschlossene als Ausschnitte."""
        lines, closed = [], []
        items = [(g, IDENTITY) for g in S.kids(self.doc.root, None)
                 if g[0] in tuple(f"gr_{k}" for k in GRAPHICS)]
        for fp in self.doc.footprints:
            x, y, angle = S.at(fp) or (0.0, 0.0, 0.0)
            tf = Transform(x, y, angle)
            items += [(g, tf) for g in fp[1:] if S.head(g) in tuple(f"fp_{k}" for k in GRAPHICS)]
        for g, tf in items:
            if layer_of(S.kid_arg(g, "layer"))[1] != "edge":
                continue
            gp = graphic_points(g)
            if not gp or len(gp[0]) < 2 or any(p is None for p in gp[0]):
                continue
            pts = [tuple(self.mm(tf(p))) for p in gp[0]]
            (closed if gp[1] else lines).append(pts)
        shapes = [s for s in chain_segments(lines) if s["closed"]]
        shapes += [{"pts": p, "closed": True} for p in closed]

        def extent(s):
            xs, ys = [p[0] for p in s["pts"]], [p[1] for p in s["pts"]]
            return (max(xs) - min(xs)) * (max(ys) - min(ys))

        shapes.sort(key=extent, reverse=True)
        return [{"pts": [list(p) for p in s["pts"]], "closed": True} for s in shapes]

    # ------------------------------------------------------------ Ganzes
    def build(self) -> dict:
        comps = sorted((self.component(fp) for fp in self.doc.footprints),
                       key=lambda c: refdes_key(c["refdes"]))
        if not comps:
            raise FormatError("keine Bauteile (footprint) gelesen")
        free = []
        for t in S.kids(self.doc.root, "gr_text"):      # freie Texte der Fab-Lage
            side, kind = layer_of(S.kid_arg(t, "layer"))
            if kind == "fab" and not self.hidden(t):
                free += [{"side": side, **x} for x in self.text(t, S.arg(t, 0, "")) or []]
        return {"schema": SCHEMA, "units": "mm", "board": self.board(),
                "components": comps, "texts": free, "silk_outlines": False,
                "surface": self.surface()}


def load(path: str) -> KicadPcb:
    return KicadPcb(path)


def build(path: str) -> dict:
    """.kicad_pcb lesen -> Layout-Modell (docs/layout-schema.md, ohne `source`)."""
    return _Builder(load(path)).build()


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    model = build(argv[1])
    sides = [c["side"] for c in model["components"]]
    print(f"{len(sides)} Bauteile (oben {sides.count('top')}, unten {sides.count('bottom')}), "
          f"ohne Umriss: {sum(not c['outline'] for c in model['components'])}, "
          f"ohne RefDes-Text: {sum(not c['label'] for c in model['components'])}")
    if len(argv) > 2:
        with open(argv[2], "w", encoding="utf-8") as f:
            json.dump(model, f, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
