"""
build_layout.py - Layout (Bestückungsplan) aus der PCB-Datei -> quellneutrales Modell.

Je Layout-Typ ein Reader: Pulsonix-`.pcb` (pulsonix_pcb + der Modellbau hier und in
build_surface), Altium-`.PcbDoc` (altium_pcbdoc) und KiCad-`.kicad_pcb` (kicad_pcb)
liefern das Modell selbst.

Je Bauteil: RefDes, Seite, Lage, Winkel, Footprint, Umrisse („Assembly“-Lage), Texte
(RefDes und weitere Anzeigen auf der Lage „Component Name“), Pins. Dazu die
Platinenkontur. Längen in mm, bezogen auf den Koordinatenursprung des Layouts (wie der
Pick-and-Place-Report), y nach oben, Winkel in Grad gegen den Uhrzeigersinn. Format:
docs/layout-schema.md.

    python build_layout.py <datei.pcb|datei.PcbDoc|datei.kicad_pcb> <ausgabe.json>
"""
from __future__ import annotations

import json
import math
import os
import sys

import altium_pcbdoc
import build_surface
import kicad_pcb
import pulsonix_pcb
from refsort import refdes_key                       # Suchpfad: pulsonix_pcb

SCHEMA = "layout/1"
TYPES = ("pulsonix", "altium", "kicad")              # inputs.layout_type
# Dateifilter je Typ (Dialog „Projekt-Pfade“); die Endung schlägt den Typ vor
FILTERS = {"pulsonix": "Pulsonix-Layout (*.pcb)", "altium": "Altium-Layout (*.PcbDoc)",
           "kicad": "KiCad-Layout (*.kicad_pcb)"}
# Lagennamen der Pulsonix-Vorgabe je Seite: (Umrisse, Beschriftung)
SIDE_LAYERS = {"top": ("Assembly Top", "Component Name Top"),
               "bottom": ("Assembly Bottom", "Component Name Bottom")}
REFDES_ATTR = "<Component Name>"
MIDDLE = 5          # Justierung „Mitte“; sonst steht der Anker unten Mitte (3)
ARC_STEP_DEG = 10                                    # Bögen als Polygonzug


def _arc_points(a, b, direction, angle):
    """Zwischenpunkte des Bogens von a nach b (ohne a und b); direction 1 = gegen den
    Uhrzeigersinn, 0 = im Uhrzeigersinn (Richtungsbyte der Pulsonix-Datei)."""
    sweep = math.radians(abs(angle))
    chord = b - a
    if not sweep or not abs(chord):
        return []
    sign = 1 if direction == 1 else -1
    half = chord / 2
    centre = a + half if abs(sweep - math.pi) < 1e-6 \
        else a + half + sign * 1j * half / math.tan(sweep / 2)
    n = max(int(abs(angle) / ARC_STEP_DEG), 1)
    return [centre + (a - centre) * complex(math.cos(sign * sweep * k / n),
                                            math.sin(sign * sweep * k / n))
            for k in range(1, n)]


class _Builder:
    def __init__(self, doc):
        self.doc = doc
        self.names = {v: k for k, v in doc.layers.items()}
        missing = [n for n in SIDE_LAYERS["top"] if n not in self.names]
        if missing:
            raise pulsonix_pcb.FormatError(
                f"Lage(n) {', '.join(missing)} nicht vorhanden; vorhanden: "
                f"{', '.join(sorted(set(doc.layers.values())))}")

    def mm(self, x, y):
        ox, oy = self.doc.origin
        scale = pulsonix_pcb.sch.UNIT_M * 1000
        return [round((x - ox) * scale, 4), round((y - oy) * scale, 4)]

    def polyline(self, shape):
        """Punktliste einer Form, Bögen aufgelöst. Ein Bogen an einem Punkt führt zum
        nächsten (bei geschlossenen Formen auch vom letzten zum ersten)."""
        pts, closed = shape["pts"], bool(shape.get("closed"))
        out = []
        for i, p in enumerate(pts):
            out.append(self.mm(p["x"], p["y"]))
            if "arc" in p and (i + 1 < len(pts) or closed):
                q = pts[(i + 1) % len(pts)]
                mids = _arc_points(complex(*out[-1]), complex(*self.mm(q["x"], q["y"])),
                                   p["arc_dir"], p["arc"])
                out += [[round(z.real, 4), round(z.imag, 4)] for z in mids]
        return {"pts": out, "closed": closed and len(out) > 2}

    def height(self, style) -> float | None:
        o = self.doc.get(style)
        h = o.get("height") if o else None
        return round(h * pulsonix_pcb.sch.UNIT_M * 1000, 3) if h else None

    def text(self, o, value):
        out = {"text": value, "pos": self.mm(o["x"], o["y"]), "angle": o["angle"],
               "height": self.height(o["style"]),
               "valign": "middle" if o["justify"] == MIDDLE else "bottom"}
        if o.get("_c") == "Text" and o["justify"] != MIDDLE:   # freier Text: unten links
            out["halign"] = "left"
        return out

    @staticmethod
    def items(o, key):
        return (o.get(key) or {}).get("items", [])

    def component(self, comp, inst):
        side = "bottom" if inst["mirror"] else "top"
        outline, label = (self.names.get(n) for n in SIDE_LAYERS[side])
        attrs = self.doc.attrs(comp.get("attrs"))
        shapes = [s for s in self.items(inst, "shapes") if s.get("pts")]
        texts, refdes_text = [], None
        for a in self.items(inst, "attrpos"):
            if a.get("layer") not in (outline, label) or not a.get("visible"):
                continue
            name = self.doc.attr_name(a["name"])
            if name == REFDES_ATTR:
                refdes_text = self.text(a, comp["refdes"])
            elif attrs.get(name):
                texts.append(self.text(a, attrs[name]))
        texts += [self.text(t, t["text"]) for t in self.items(inst, "texts")
                  if t.get("layer") in (outline, label) and t.get("text")]
        pins = [{"num": p.get("num"), "pos": self.mm(p["x"], p["y"])}
                for p in self.items(inst, "pads") if "x" in p]
        footprint = (self.doc.get(inst["symdef"]) or {}).get("name")
        return {"refdes": comp["refdes"], "side": side, "pos": self.mm(inst["x"], inst["y"]),
                "angle": inst["angle"], "footprint": footprint,
                "outline": [self.polyline(s) for s in shapes if s.get("layer") == outline],
                "label": refdes_text, "texts": texts, "pins": pins}

    def build(self) -> dict:
        comps = sorted((self.component(c, i) for c, i in self.doc.components()),
                       key=lambda c: refdes_key(c["refdes"]))
        if not comps:
            raise pulsonix_pcb.FormatError("keine Bauteile gelesen")
        shapes = self.doc.board_shapes()
        board = [self.polyline(s) for s in shapes[:1]]
        board += [self.polyline(c) for s in shapes[:1] for c in s.get("cutouts", [])
                  if c.get("pts")]
        side_of = {self.names.get(n): side for side, ns in SIDE_LAYERS.items() for n in ns}
        side_of.pop(None, None)
        on_board = {i["_i"] for _, i in self.doc.components()}
        free = []
        for t in self.doc.of_class("Text"):
            side = side_of.get(t.get("layer"))
            if side and t.get("text") and t.get("owner") not in on_board \
                    and (self.doc.get(t.get("owner")) or {}).get("_c") != "SymbolDef":
                free.append({"side": side, **self.text(t, t["text"])})
        return {"schema": SCHEMA, "units": "mm", "board": board,
                "components": comps, "texts": free, "surface": build_surface.build(self)}


def build(path: str, layout_type: str = "pulsonix") -> dict:
    """Layout-Datei lesen -> Modell (docs/layout-schema.md)."""
    if layout_type not in TYPES:
        raise ValueError(f"layout_type {layout_type!r} wird nicht gelesen "
                         f"(möglich: {', '.join(TYPES)})")
    if layout_type == "altium":
        model = altium_pcbdoc.build(path)
    elif layout_type == "kicad":
        model = kicad_pcb.build(path)
    else:
        model = _Builder(pulsonix_pcb.load(path)).build()
    model["source"] = os.path.basename(path)
    return model


def type_for(path: str) -> str:
    """Layout-Typ zur Datei: `.PcbDoc` ist eindeutig Altium, `.kicad_pcb` KiCad, sonst
    Pulsonix."""
    low = str(path).lower()
    if low.endswith(".pcbdoc"):
        return "altium"
    return "kicad" if low.endswith(".kicad_pcb") else "pulsonix"


def model_path(l1_dir: str, project: str) -> str:
    """Das Layout-Modell eines Projekts liegt neben den L1-Blättern; gezeichnet wird es
    erst in der App (render_layout)."""
    return os.path.join(l1_dir, f"{project}_layout.json")


def remove_model(l1_dir: str, project: str):
    path = model_path(l1_dir, project)
    if os.path.isfile(path):
        os.remove(path)


def write_model(path: str, layout_type: str, l1_dir: str, project: str) -> dict:
    """Layout lesen und das Modell schreiben -> Modell. Ein altes Modell wird zuerst
    entfernt (nie ein veralteter Stand)."""
    remove_model(l1_dir, project)
    model = build(path, layout_type)
    os.makedirs(l1_dir, exist_ok=True)
    with open(model_path(l1_dir, project), "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False)
    return model


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    model = build(argv[1], type_for(argv[1]))
    with open(argv[2], "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False)
    sides = [c["side"] for c in model["components"]]
    print(f"{len(sides)} Bauteile (oben {sides.count('top')}, unten {sides.count('bottom')}) "
          f"-> {argv[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
