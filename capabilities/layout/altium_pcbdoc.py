"""
altium_pcbdoc.py - Reader für das Altium-Layout (.PcbDoc) -> Layout-Modell.

Gegenstück zu pulsonix_pcb.py + build_layout/build_surface: liest die Datei und liefert
DASSELBE quellneutrale Modell (docs/layout-schema.md), damit Bestückungsplan, Platinen-
ansicht und Cross-Select für Altium-Projekte ohne Sonderweg laufen.

Format
------
Eine .PcbDoc ist wie die .SchDoc ein OLE-Compound-File (olefile). Je Objektart ein
Speicher ``<Art>6/Data``:

- Text-Datensätze (``Board6``, ``Components6``, ``Rules6``): ``[u32 Länge]`` +
  ``|KEY=VALUE|…`` (Latin-1), Längen als Text mit Einheit (``1751.9685mil``).
- Binär-Datensätze (``Tracks6``, ``Arcs6``, ``Fills6``, ``Pads6``, ``Vias6``,
  ``Texts6``, ``ShapeBasedRegions6``): ``[u8 Typ]`` und je Art eine feste Zahl von
  Unterdatensätzen ``[u32 Länge][Nutzdaten]``. Koordinaten als int32 in 1/10000 mil
  (``UNIT_MM``), y nach oben, Winkel in Grad gegen den Uhrzeigersinn.

Bauteil-Primitive tragen den Index ihres Bauteils in ``Components6`` (0xFFFF = frei).
Mechanische Lagen werden über ihren Altium-Lagentyp (``MECHKIND``: AssemblyTop,
3DBodyTop, CourtyardTop, DesignatorTop …) erkannt, nie über den frei wählbaren Namen.

RefDes: Altium führt im Layout den fertigen Bezeichner eines Kanals (U7A, R14_2) als
Text mit Kennzeichen „Designator“; ``SOURCEDESIGNATOR`` ist nur der logische Name des
Schaltplanblatts (in jedem Kanal derselbe). Der Text ist deshalb die Quelle; er passt
zur RefDes des Schaltplan-Imports (altium_prj.channel_name), sonst geht Cross-Select
nicht.

    python altium_pcbdoc.py <datei.PcbDoc> [<ausgabe.json>]
"""
from __future__ import annotations

import json
import math
import os
import re
import struct
import sys

import olefile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "schematic"))
from refsort import refdes_key                                  # noqa: E402

from layout_geometry import arc_points, chain_segments, dist, grow  # noqa: E402

SCHEMA = "layout/1"
UNIT_MM = 2.54e-6                     # 1 interne Einheit = 1/10000 mil
MIL_MM = 0.0254
NONE16 = 0xFFFF                       # kein Bauteil / kein Polygon

# Lagen (Altium-Lagennummern bis 82; mechanische 17…32 über MECH_BASE)
TOP, BOTTOM = 1, 32
OVERLAY = {33: "top", 34: "bottom"}
SOLDER = {37: "top", 38: "bottom"}
COPPER = {TOP: "top", BOTTOM: "bottom"}
KEEPOUT, MULTI = 56, 74
MECH_LEGACY = 56                      # Mechanical n (1…16) = 56 + n
MECH_BASE = 1000                      # Mechanical n (17…32) = 1000 + n
# Lagennamen der Flächen (V7_LAYER) -> Lagennummer
V7_LAYERS = {"TOP": TOP, "BOTTOM": BOTTOM, "TOPOVERLAY": 33, "BOTTOMOVERLAY": 34,
             "TOPPASTE": 35, "BOTTOMPASTE": 36, "TOPSOLDER": 37, "BOTTOMSOLDER": 38,
             "KEEPOUT": KEEPOUT, "MULTILAYER": MULTI}
# Umriss eines Bauteils im Bestückungsplan: je Bauteil die erste Lagenart mit Grafik;
# der Bestückungsdruck nur, wenn der Footprint keine der mechanischen Lagen füllt
OUTLINE_KINDS = ("Assembly", "3DBody", "Courtyard", "Overlay")
# Lagenarten, deren Texte die Beschriftung des Plans sind (RefDes-Kopie „.Designator“)
LABEL_KINDS = ("Designator", "Assembly")
# Pad-Formen (Altium) -> Modell; 9 = abgerundetes Rechteck (nur in der Formtabelle)
SHAPE_ROUND, SHAPE_RECT, SHAPE_OCTAGON, SHAPE_ROUNDRECT = 1, 2, 3, 9

# Datensatz-Arten: Speicher -> Zahl der Unterdatensätze
SUBRECORDS = {"Tracks6": 1, "Arcs6": 1, "Fills6": 1, "Vias6": 1, "Texts6": 2,
              "Pads6": 6, "ShapeBasedRegions6": 1}


class FormatError(Exception):
    """Die Datei ist keine lesbare .PcbDoc."""


# ===================================================================== Grundbausteine
def parse_props(raw: bytes) -> dict:
    """``|KEY=VALUE|…`` -> Dict (Schlüssel unverändert, erster Wert gewinnt nicht:
    der letzte, wie bei Altium)."""
    text = raw.split(b"\0", 1)[0].decode("latin-1")
    out = {}
    for kv in text.split("|"):
        if "=" in kv:
            k, v = kv.split("=", 1)
            out[k] = v
    return out


def length_mm(value, default=0.0) -> float:
    """Längenangabe der Text-Datensätze (``393.7008mil``, ``0.2mm``, ``12``= mil) -> mm."""
    if value is None:
        return default
    m = re.fullmatch(r"\s*(-?[\d.]+(?:[eE][-+]?\d+)?)\s*(mil|mm)?\s*", str(value))
    if not m:
        return default
    v = float(m.group(1))
    return v if m.group(2) == "mm" else v * MIL_MM


def text_records(data: bytes) -> list[dict]:
    """``[u32 Länge][|KEY=VALUE|…]`` hintereinander -> Liste der Dicts."""
    out, i = [], 0
    while i + 4 <= len(data):
        n = struct.unpack_from("<I", data, i)[0]
        out.append(parse_props(data[i + 4:i + 4 + n]))
        i += 4 + n
    return out


def binary_records(data: bytes, subrecords: int) -> list[tuple[int, list[bytes]]]:
    """``[u8 Typ]([u32 Länge][Nutzdaten])×subrecords`` hintereinander -> [(Typ, [Teile])]."""
    out, i = [], 0
    while i < len(data):
        kind, i = data[i], i + 1
        parts = []
        for _ in range(subrecords):
            if i + 4 > len(data):
                raise FormatError("Datensatz abgeschnitten")
            n = struct.unpack_from("<I", data, i)[0]
            parts.append(data[i + 4:i + 4 + n])
            i += 4 + n
        out.append((kind, parts))
    return out


def _pt(buf, off):
    x, y = struct.unpack_from("<ii", buf, off)
    return x * UNIT_MM, y * UNIT_MM


def _len(buf, off):
    return struct.unpack_from("<i", buf, off)[0] * UNIT_MM


def _u16(buf, off):
    return struct.unpack_from("<H", buf, off)[0]


def _f64(buf, off):
    return struct.unpack_from("<d", buf, off)[0]


# ===================================================================== Primitive
def track(b: bytes) -> dict:
    return {"layer": b[0], "keepout": b[2] == 2, "net": _u16(b, 3), "polygon": _u16(b, 5),
            "comp": _u16(b, 7), "a": _pt(b, 13), "b": _pt(b, 21), "w": _len(b, 29)}


def arc(b: bytes) -> dict:
    return {"layer": b[0], "keepout": b[2] == 2, "net": _u16(b, 3), "polygon": _u16(b, 5),
            "comp": _u16(b, 7), "c": _pt(b, 13), "r": _len(b, 21),
            "start": _f64(b, 25), "end": _f64(b, 33), "w": _len(b, 41)}


def fill(b: bytes) -> dict:
    return {"layer": b[0], "keepout": b[2] == 2, "comp": _u16(b, 7),
            "a": _pt(b, 13), "b": _pt(b, 21), "rot": _f64(b, 29)}


def via(b: bytes) -> dict:
    return {"tent_top": bool(b[1] & 0x20), "tent_bottom": bool(b[1] & 0x40),
            "p": _pt(b, 13), "d": _len(b, 21), "drill": _len(b, 25),
            "from": b[29], "to": b[30]}


def text(parts: list[bytes]) -> dict:
    """Text: Lage, Bauteil, Anker, Höhe, Drehung, Kennzeichen; der Rahmen
    (Breite/Höhe der Textfläche) erst ab 123 Byte."""
    b, s = parts[0], parts[1]
    out = {"layer": b[0], "comp": _u16(b, 7), "p": _pt(b, 13), "h": _len(b, 21),
           "rot": _f64(b, 27), "mirror": bool(b[35]),
           "comment": bool(b[40]) if len(b) > 41 else False,
           "designator": bool(b[41]) if len(b) > 41 else False,
           "box": None, "text": s[1:1 + s[0]].decode("latin-1") if s else ""}
    if len(b) >= 132:
        bw, bh = _len(b, 124), _len(b, 128)
        if bw > 0 and bh > 0:
            out["box"] = (bw, bh)
    return out


def pad(parts: list[bytes]) -> dict:
    """Pad: Name im ersten Teil, Geometrie im fünften, Formtabelle im sechsten."""
    name = parts[0][1:1 + parts[0][0]].decode("latin-1") if parts[0] else ""
    b = parts[4]
    out = {"name": name, "layer": b[0], "tent_top": bool(b[1] & 0x20),
           "tent_bottom": bool(b[1] & 0x40), "comp": _u16(b, 7), "p": _pt(b, 13),
           "size": {"top": _pt(b, 21), "bottom": _pt(b, 37)}, "drill": _len(b, 45),
           "shape": {"top": b[49], "bottom": b[51]}, "rot": _f64(b, 52),
           "mask_manual": _len(b, 90) if b[102] == 2 else None,
           "radius": {"top": None, "bottom": None}}
    t = parts[5] if len(parts) > 5 else b""
    if len(t) >= 596:                                    # Formtabelle je Lage (32 Lagen)
        for side, k in (("top", 0), ("bottom", 31)):
            if t[532 + k] == SHAPE_ROUNDRECT:
                out["shape"][side] = SHAPE_ROUNDRECT
                out["radius"][side] = t[564 + k]          # Prozent der halben Seite
    return out


def region(b: bytes) -> dict:
    """Fläche (ShapeBasedRegions6): Kopf, Eigenschaften, Umriss mit Bögen, Ausschnitte."""
    holes = _u16(b, 14)
    n = struct.unpack_from("<I", b, 18)[0]
    props = parse_props(b[22:22 + n])
    i = 22 + n
    count = struct.unpack_from("<I", b, i)[0] + 1        # mit schließendem Punkt
    i += 4
    outline = []
    for _ in range(count):
        is_round = b[i]
        p, c, r = _pt(b, i + 1), _pt(b, i + 9), _len(b, i + 17)
        a1, a2 = _f64(b, i + 21), _f64(b, i + 29)
        i += 37
        if is_round and r > 0:
            pts = arc_points(c, r, a1, a2)
            if outline and dist(pts[-1], outline[-1]) < dist(pts[0], outline[-1]):
                pts.reverse()
            outline += pts
        outline.append(p)
    cut = []
    for _ in range(holes):
        m = struct.unpack_from("<I", b, i)[0]
        i += 4
        cut.append([(x * UNIT_MM, y * UNIT_MM)
                    for x, y in struct.iter_unpack("<dd", b[i:i + 16 * m])])
        i += 16 * m
    layer = V7_LAYERS.get(props.get("V7_LAYER", ""), None)
    if layer is None:
        layer = mech_layer(props.get("V7_LAYER", "")) or b[0]
    return {"layer": layer, "keepout": b[2] == 2, "polygon": _u16(b, 5),
            "comp": _u16(b, 7), "kind": props.get("KIND", "0"),
            "cutout": props.get("ISBOARDCUTOUT") == "TRUE", "pts": outline, "holes": cut}


def mech_layer(name: str):
    """``MECHANICAL19`` -> Lagennummer (bis 16 die alte Zählung, darüber MECH_BASE)."""
    m = re.fullmatch(r"MECHANICAL(\d+)", name or "")
    if not m:
        return None
    n = int(m.group(1))
    return MECH_LEGACY + n if n <= 16 else MECH_BASE + n


# ===================================================================== Geometrie
def text_centre(t: dict):
    """Mitte der Textfläche: der Anker ist ihre linke untere Ecke (gespiegelt die rechte),
    gedreht um `rot`. Ohne Rahmenangabe bleibt der Anker."""
    if not t.get("box"):
        return t["p"]
    bw, bh = t["box"]
    dx = -bw / 2 if t["mirror"] else bw / 2
    a = math.radians(t["rot"])
    return (t["p"][0] + dx * math.cos(a) - bh / 2 * math.sin(a),
            t["p"][1] + dx * math.sin(a) + bh / 2 * math.cos(a))


def pad_geometry(shape: int, w: float, h: float, radius_pct=None) -> dict:
    """Pad-Form nach Altium -> Modell (`s`, `w`, `h`, `r`, `pts`); w entlang x bei 0°."""
    if shape == SHAPE_ROUND:
        if abs(w - h) < 1e-9:
            return {"s": "round", "w": w, "h": w}
        return {"s": "rect", "w": w, "h": h, "r": min(w, h) / 2}
    if shape == SHAPE_OCTAGON:
        c = min(w, h) / 4
        x, y = w / 2, h / 2
        return {"s": "poly", "w": w, "h": h,
                "pts": [[x - c, -y], [x, -y + c], [x, y - c], [x - c, y],
                        [-x + c, y], [-x, y - c], [-x, -y + c], [-x + c, -y]]}
    if shape == SHAPE_ROUNDRECT and radius_pct:
        return {"s": "rect", "w": w, "h": h, "r": min(w, h) / 2 * radius_pct / 100}
    return {"s": "rect", "w": w, "h": h}


# ===================================================================== Dokument
class PcbDoc:
    """Rohdaten einer .PcbDoc (Längen in mm, noch nicht auf den Ursprung bezogen)."""

    def __init__(self, path: str):
        if not olefile.isOleFile(path):
            raise FormatError(f"{os.path.basename(path)} ist keine Altium-.PcbDoc "
                              "(kein OLE-Container)")
        ole = olefile.OleFileIO(path)
        try:
            def stream(name):
                key = f"{name}/Data"
                return ole.openstream(key).read() if ole.exists(key) else b""

            boards = text_records(stream("Board6"))
            if not boards:
                raise FormatError("Board6 fehlt: keine Altium-.PcbDoc")
            self.board = boards[0]
            self.components = text_records(stream("Components6"))
            self.nets = [r.get("NAME") for r in text_records(stream("Nets6"))]
            self.rules = _rules(stream("Rules6"))
            raw = {name: binary_records(stream(name), n) for name, n in SUBRECORDS.items()}
        finally:
            ole.close()
        self.tracks = [track(p[0]) for _, p in raw["Tracks6"]]
        self.arcs = [arc(p[0]) for _, p in raw["Arcs6"]]
        self.fills = [fill(p[0]) for _, p in raw["Fills6"]]
        self.vias = [via(p[0]) for _, p in raw["Vias6"]]
        self.texts = [text(p) for _, p in raw["Texts6"]]
        self.pads = [pad(p) for _, p in raw["Pads6"]]
        self.regions = [region(p[0]) for _, p in raw["ShapeBasedRegions6"]]
        self.origin = (length_mm(self.board.get("ORIGINX")),
                       length_mm(self.board.get("ORIGINY")))
        self.mech_kind = {}                              # Lagennummer -> MECHKIND
        for k, v in self.board.items():
            m = re.fullmatch(r"LAYER(\d+)MECHKIND", k)
            if m:
                self.mech_kind[int(m.group(1))] = v
            m = re.fullmatch(r"LAYERV7_(\d+)MECHKIND", k)
            if m:
                self.mech_kind[MECH_BASE + 17 + int(m.group(1))] = v

    def layer_kind(self, layer: int):
        """MECHKIND einer mechanischen Lage (``AssemblyTop`` …) oder None."""
        return self.mech_kind.get(layer)

    def board_outline(self) -> list:
        """Kontur aus Board6 (``VX0``/``VY0``…; ``KIND1`` = Bogen um ``CX``/``CY``)."""
        out, k = [], 0
        while f"VX{k}" in self.board:
            p = (length_mm(self.board[f"VX{k}"]), length_mm(self.board[f"VY{k}"]))
            if self.board.get(f"KIND{k}") == "1" and out:
                c = (length_mm(self.board.get(f"CX{k}")), length_mm(self.board.get(f"CY{k}")))
                r = length_mm(self.board.get(f"R{k}"))
                pts = arc_points(c, r, float(self.board.get(f"SA{k}", 0)),
                                 float(self.board.get(f"EA{k}", 0)))
                if dist(pts[-1], out[-1]) < dist(pts[0], out[-1]):
                    pts.reverse()
                out += pts[1:-1]
            out.append(p)
            k += 1
        if len(out) > 1 and dist(out[0], out[-1]) < 1e-6:
            out.pop()
        return out

    def mask_expansion(self, side: str) -> tuple[float, bool]:
        """Lötstopp-Regel für alles (Ausdehnung in mm, Vias abgedeckt?)."""
        r = self.rules.get("SolderMaskExpansion") or {}
        tented = r.get("ISTENTINGTOP" if side == "top" else "ISTENTINGBOTTOM") == "TRUE"
        return length_mm(r.get("EXPANSION"), 0.1016), tented


def _rules(data: bytes) -> dict:
    """Rules6: ``[u16][u32 Länge][|KEY=VALUE|…]`` -> Regelart -> Regel für ``All``
    (bei mehreren die mit der niedrigsten Priorität, also die allgemeinste)."""
    out, i = {}, 0
    while i + 6 <= len(data):
        n = struct.unpack_from("<I", data, i + 2)[0]
        p = parse_props(data[i + 6:i + 6 + n])
        i += 6 + n
        kind = p.get("RULEKIND")
        if not kind or p.get("ENABLED") == "FALSE" or p.get("SCOPE1EXPRESSION") != "All":
            continue
        if kind not in out or int(p.get("PRIORITY", 0)) > int(out[kind].get("PRIORITY", 0)):
            out[kind] = p
    return out


# ===================================================================== Modell
class _Builder:
    def __init__(self, doc: PcbDoc):
        self.doc = doc
        self.by_comp = {}                                # Bauteilindex -> [Primitive]
        for kind, items in (("track", doc.tracks), ("arc", doc.arcs), ("fill", doc.fills),
                            ("text", doc.texts), ("pad", doc.pads), ("region", doc.regions)):
            for o in items:
                if o["comp"] != NONE16:
                    self.by_comp.setdefault(o["comp"], []).append((kind, o))
        self.designators = {}                            # Bauteilindex -> RefDes, Kommentar
        self.comments = {}
        for t in doc.texts:
            if t["comp"] == NONE16 or t["text"].startswith("."):
                continue
            if t["designator"]:
                self.designators.setdefault(t["comp"], t["text"])
            elif t["comment"]:
                self.comments.setdefault(t["comp"], t["text"])

    # ------------------------------------------------------------ Grundformen
    def mm(self, p) -> list:
        ox, oy = self.doc.origin
        return [round(p[0] - ox, 4), round(p[1] - oy, 4)]

    def line(self, kind, o) -> list:
        if kind == "track":
            return [self.mm(o["a"]), self.mm(o["b"])]
        if kind == "arc":
            return [self.mm(p) for p in arc_points(o["c"], o["r"], o["start"], o["end"])]
        if kind == "fill":
            return self.fill_pts(o)
        return [self.mm(p) for p in o["pts"]]

    def fill_pts(self, f) -> list:
        (x0, y0), (x1, y1) = f["a"], f["b"]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        a = math.radians(f["rot"])
        c, s = math.cos(a), math.sin(a)
        return [self.mm((cx + x * c - y * s, cy + x * s + y * c))
                for x, y in ((x0 - cx, y0 - cy), (x1 - cx, y0 - cy),
                             (x1 - cx, y1 - cy), (x0 - cx, y1 - cy))]

    def area(self, kind, o) -> dict:
        """Geschlossene Fläche (Füllung, Region) bzw. Linie (Bahn, Bogen) als Form."""
        if kind in ("fill", "region"):
            out = {"pts": self.line(kind, o), "closed": True, "w": 0}
            if kind == "region" and o["holes"]:
                out["holes"] = [[self.mm(p) for p in h] for h in o["holes"]]
            return out
        return {"pts": self.line(kind, o), "closed": False, "w": round(o["w"], 4)}

    def text(self, t, value=None) -> dict:
        return {"text": t["text"] if value is None else value,
                "pos": self.mm(text_centre(t)), "angle": round(t["rot"], 3),
                "height": round(t["h"], 3), "valign": "middle"}

    def evaluate(self, t):
        """Sonderzeichenketten der Bauteiltexte auflösen; unbekannte -> None."""
        s = t["text"]
        if not s.startswith("."):
            return s
        key = s.lower()
        if key == ".designator":
            return self.designators.get(t["comp"]) or self.source_designator(t["comp"])
        if key == ".comment":
            return self.comments.get(t["comp"])
        return None

    def source_designator(self, idx):
        comps = self.doc.components
        return comps[idx].get("SOURCEDESIGNATOR") if 0 <= idx < len(comps) else None

    def side_kind(self, layer, side) -> str | None:
        """Lagenart ohne Seite (``Assembly``), wenn die Lage zur Seite `side` gehört; der
        Bestückungsdruck heißt ``Overlay``."""
        if OVERLAY.get(layer) == side:
            return "Overlay"
        kind = self.doc.layer_kind(layer) or ""
        suffix = "Top" if side == "top" else "Bottom"
        return kind[:-len(suffix)] if kind.endswith(suffix) else None

    # ------------------------------------------------------------ Bauteile
    def component(self, idx, comp) -> dict:
        side = "bottom" if comp.get("LAYER", "TOP").upper() == "BOTTOM" else "top"
        prims = self.by_comp.get(idx, [])
        graphic = [(k, o) for k, o in prims if k in ("track", "arc", "fill", "region")]
        outline = []
        for wanted in OUTLINE_KINDS:
            chosen = [(k, o) for k, o in graphic if self.side_kind(o["layer"], side) == wanted]
            if chosen:
                lines = [self.line(k, o) for k, o in chosen if k in ("track", "arc")]
                outline = chain_segments(lines)
                outline += [{"pts": self.line(k, o), "closed": True}
                            for k, o in chosen if k in ("fill", "region")]
                break
        refdes = self.designators.get(idx) or comp.get("SOURCEDESIGNATOR") or f"?{idx}"
        label, texts = None, []
        for wanted in LABEL_KINDS:
            for k, t in prims:
                if k != "text" or self.side_kind(t["layer"], side) != wanted:
                    continue
                value = self.evaluate(t)
                if not value:
                    continue
                if t["text"].lower() == ".designator" and label is None:
                    label = self.text(t, refdes)
                elif t["text"].lower() != ".designator":
                    texts.append(self.text(t, value))
            if label:
                break
        if label is None:                                # sonst der RefDes im Druck
            for k, t in prims:
                if k == "text" and t["designator"] and t["layer"] in OVERLAY:
                    label = self.text(t, refdes)
                    break
        pins = [{"num": o["name"], "pos": self.mm(o["p"])} for k, o in prims if k == "pad"]
        return {"refdes": refdes, "side": side,
                "pos": self.mm((length_mm(comp.get("X")), length_mm(comp.get("Y")))),
                "angle": round(float(comp.get("ROTATION") or 0), 3) % 360,
                "footprint": comp.get("PATTERN"), "outline": outline, "label": label,
                "texts": texts, "pins": pins}

    # ------------------------------------------------------------ Oberfläche
    def surface(self) -> dict:
        out = {s: {"areas": [], "tracks": [], "pads": [], "copper_texts": [], "mask": [],
                   "mask_texts": [], "silk": [], "silk_texts": []} for s in ("top", "bottom")}
        shapes = ([("track", o) for o in self.doc.tracks] + [("arc", o) for o in self.doc.arcs]
                  + [("fill", o) for o in self.doc.fills]
                  + [("region", o) for o in self.doc.regions
                     if o["kind"] == "0" and not o["cutout"]])
        for kind, o in shapes:
            if o.get("keepout"):
                continue
            layer = o["layer"]
            if layer in COPPER:
                side = COPPER[layer]
                target = "tracks" if kind in ("track", "arc") else "areas"
                shape = self.area(kind, o)
                if target == "tracks":
                    net = o.get("net")
                    name = self.doc.nets[net] if net is not None and net < len(self.doc.nets) else None
                    shape = {"pts": shape["pts"], "w": shape["w"], **({"net": name} if name else {})}
                out[side][target].append(shape)
            elif layer in SOLDER:
                out[SOLDER[layer]]["mask"].append(self.area(kind, o))
            elif layer in OVERLAY:
                out[OVERLAY[layer]]["silk"].append(self.area(kind, o))
        comps = self.doc.components
        for t in self.doc.texts:
            target = {**{k: (s, "copper_texts") for k, s in COPPER.items()},
                      **{k: (s, "mask_texts") for k, s in SOLDER.items()},
                      **{k: (s, "silk_texts") for k, s in OVERLAY.items()}}.get(t["layer"])
            if not target:
                continue
            if t["comp"] != NONE16 and 0 <= t["comp"] < len(comps):
                c = comps[t["comp"]]
                if (t["designator"] and c.get("NAMEON") == "FALSE") or \
                        (t["comment"] and c.get("COMMENTON") == "FALSE"):
                    continue                             # ausgeblendet
            value = self.evaluate(t)
            if value:
                out[target[0]][target[1]].append(self.text(t, value))
        self.pads(out)
        return out

    def pads(self, out):
        doc = self.doc
        for p in doc.pads:
            if p["layer"] == MULTI:
                sides = ("top", "bottom")
            elif p["layer"] in COPPER:
                sides = (COPPER[p["layer"]],)
            else:
                continue
            drill = round(p["drill"], 4)
            for side in sides:
                w, h = p["size"][side]
                copper = pad_geometry(p["shape"][side], round(w, 4), round(h, 4),
                                      p["radius"][side])
                expansion, _ = doc.mask_expansion(side)
                if p["mask_manual"] is not None:
                    expansion = p["mask_manual"]
                opening = None if p[f"tent_{side}"] else grow(copper, round(expansion, 4))
                out[side]["pads"].append(self.pad_entry(p["p"], p["rot"], copper, drill,
                                                        opening))
        for v in doc.vias:
            for side, layer in (("top", TOP), ("bottom", BOTTOM)):
                if layer not in (v["from"], v["to"]):    # blind/vergraben: nicht außen
                    continue
                expansion, tented = doc.mask_expansion(side)
                copper = {"s": "round", "w": round(v["d"], 4), "h": round(v["d"], 4)}
                closed = tented or v[f"tent_{side}"]
                out[side]["pads"].append(self.pad_entry(
                    v["p"], 0, copper, round(v["drill"], 4),
                    None if closed else grow(copper, round(expansion, 4))))

    def pad_entry(self, p, rot, copper, drill, opening) -> dict:
        out = {"p": self.mm(p), "a": round(rot, 3) % 360, **copper}
        if drill > 0:
            out["drill"] = drill
            if drill >= max(copper["w"], copper["h"]):
                out["bare"] = True                       # Bohrung ohne Kupferring
        out["open"] = opening if opening and opening["w"] > 0 and opening["h"] > 0 else None
        return out

    # ------------------------------------------------------------ Ganzes
    def build(self) -> dict:
        comps = sorted((self.component(i, c) for i, c in enumerate(self.doc.components)),
                       key=lambda c: refdes_key(c["refdes"]))
        if not comps:
            raise FormatError("keine Bauteile gelesen")
        board = [{"pts": [self.mm(p) for p in self.doc.board_outline()], "closed": True}]
        board += [{"pts": [self.mm(p) for p in r["pts"]], "closed": True}
                  for r in self.doc.regions if r["cutout"]]
        free = []
        for t in self.doc.texts:
            if t["comp"] != NONE16 or t["text"].startswith("."):
                continue
            for side in ("top", "bottom"):
                if self.side_kind(t["layer"], side) in LABEL_KINDS:
                    free.append({"side": side, **self.text(t)})
        return {"schema": SCHEMA, "units": "mm", "board": board, "components": comps,
                "texts": free, "silk_outlines": False, "surface": self.surface()}


def load(path: str) -> PcbDoc:
    return PcbDoc(path)


def build(path: str) -> dict:
    """.PcbDoc lesen -> Layout-Modell (docs/layout-schema.md, ohne `source`)."""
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
