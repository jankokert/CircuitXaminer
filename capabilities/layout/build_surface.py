"""
build_surface.py - Die Platinenoberfläche aus der PCB-Datei: Kupfer, Pads, Vias,
Lötstoppöffnungen, Bohrungen und Bestückungsdruck der beiden Außenseiten.

Ergebnis ist der Abschnitt `surface` des Layout-Modells (docs/layout-schema.md); gezeichnet
wird er von render_layout. Was aus der Datei kommt und was daraus abgeleitet ist:
docs/pulsonix-pcb-format.md, „Platinenoberfläche“.
"""
from __future__ import annotations

import pulsonix_pcb

SIDES = ("top", "bottom")
# Lagennamen der Pulsonix-Vorgabe je Seite: (Kupfer, Lötstopp, Bestückungsdruck)
LAYERS = {"top": ("Layer Top", "Solder Mask Top", "Silkscreen Top"),
          "bottom": ("Layer Bottom", "Solder Mask Bottom", "Silkscreen Bottom")}
# Pad-Formen (Pulsonix); alles andere wird als Rechteck gezeichnet
PAD_SHAPES = {0: "poly", 1: "round", 2: "square", 3: "rect"}


class _Surface:
    def __init__(self, builder):
        self.b, self.doc = builder, builder.doc
        names = {**self.doc.layers, **self.doc.side_layers}
        ids = {n: i for i, n in names.items()}
        self.side_of = {}                                # Lagenindex -> (Seite, Art)
        for side, layers in LAYERS.items():
            for kind, name in zip(("copper", "mask", "silk"), layers):
                if name in ids:
                    self.side_of[ids[name]] = (side, kind)
        # Seite eines SMD-Pads aus seiner Lage; „<Through Board>“ steht nicht darin
        self.pad_side = {ids[n]: side for side, n in (("top", "<Top Side>"),
                                                       ("bottom", "<Bottom Side>"))
                         if n in ids}
        self.pad_side.update({i: side for i, (side, kind) in self.side_of.items()
                              if kind == "copper"})
        self.out = {s: {"areas": [], "tracks": [], "pads": [], "copper_texts": [], "mask": [],
                        "mask_texts": [], "silk": [], "silk_texts": []} for s in SIDES}

    def mm(self, value):
        return round((value or 0) * pulsonix_pcb.sch.UNIT_M * 1000, 4)

    def width(self, style):
        """Breite eines Leiterbahn- oder Linienstils (mm)."""
        w = self.doc.line_widths.get(style)
        return self.mm(w if w is not None else (self.doc.get(style) or {}).get("width"))

    def shape(self, o):
        """Fläche bzw. Linienzug: Punkte, Ausschnitte, Strichbreite."""
        line = self.b.polyline(o)
        holes = [self.b.polyline(c)["pts"] for c in o.get("cutouts") or [] if c.get("pts")]
        out = {"pts": line["pts"], "closed": line["closed"], "w": self.width(o.get("style"))}
        if holes:
            out["holes"] = holes
        return out

    # ---------------------------------------------------------------- Leiterbahnen
    def tracks(self):
        for cls in ("Connection", "OpenConnection"):
            for c in self.doc.of_class(cls):
                side, kind = self.side_of.get(c.get("layer"), (None, None))
                if kind == "copper" and len(c.get("pts") or []) > 1:
                    self._track(self.out[side]["tracks"], c, self.net_name(c))

    def net_name(self, c):
        """Netz einer Leiterbahn: ihr Besitzer ist das Netz."""
        net = self.doc.get(c.get("owner")) or {}
        if net.get("_c") != "Net":
            return None
        return (self.doc.get(net.get("netname")) or {}).get("name")

    def _track(self, out, c, net=None):
        """Linienzug je Breite: ein Segment mit eigenem Stil wird eigens ausgegeben."""
        pts, base = c["pts"], c.get("style")
        run, style = [pts[0]], None
        extra = {"net": net} if net else {}
        for a, b in zip(pts, pts[1:]):
            own = b.get("style") or base
            if style is not None and own != style:
                out.append({"pts": self.b.polyline({"pts": run})["pts"], "w": self.width(style),
                            **extra})
                run = [a]
            run.append(b)
            style = own
        out.append({"pts": self.b.polyline({"pts": run})["pts"], "w": self.width(style), **extra})

    # ---------------------------------------------------------------- Flächen
    def areas(self):
        exposed = set()                                  # (Besitzer, Seite) mit Öffnung
        for cls in ("Shape", "Circle"):
            for s in self.doc.of_class(cls):
                side, kind = self.side_of.get(s.get("layer"), (None, None))
                if kind in ("mask", "silk") and s.get("pts") and not self._library(s):
                    self.out[side][kind].append(self.shape(s))
                    owner = self.doc.get(s.get("owner")) or {}
                    if kind == "mask" and owner.get("_c") == "SymbolInstance":
                        exposed.add((owner["_i"], side))
        for c in self.doc.of_class("Copper"):
            # Teile ohne eigene Lage (Besitzer Füllfläche) stehen nicht auf der Platine
            side, kind = self.side_of.get(c.get("layer"), (None, None))
            if kind != "copper" or not c.get("pts") or self._library(c):
                continue
            area = self.shape(c)
            if (c.get("owner"), side) in exposed:        # Kupfer eines Footprints mit
                area["exposed"] = True                   # eigener Öffnung liegt offen
            self.out[side]["areas"].append(area)

    def _library(self, o):
        """Gehört das Objekt zu einer Footprint-Definition (nicht platziert)?"""
        return (self.doc.get(o.get("owner")) or {}).get("_c") == "SymbolDef"

    def texts(self):
        placed = {i["_i"] for _, i in self.doc.components()}
        for t in self.doc.of_class("Text"):
            side, kind = self.side_of.get(t.get("layer"), (None, None))
            if not kind or not t.get("text") or self._library(t):
                continue
            owner = self.doc.get(t.get("owner")) or {}
            if owner.get("_c") == "SymbolInstance" and owner["_i"] not in placed:
                continue
            self.out[side][f"{kind}_texts"].append(self.b.text(t, t["text"]))

    # ---------------------------------------------------------------- Pads und Vias
    def geometry(self, g, mirror=False):
        shape = PAD_SHAPES.get(g["shape"], "rect")
        w, h = self.mm(g["w"]), self.mm(g["h"])
        if shape in ("round", "square"):
            h = w
        elif shape == "rect":
            w, h = h, w                                  # bei Drehung 0 steht die Länge hochkant
        out = {"s": shape, "w": w, "h": h}
        if g.get("radius") and shape == "rect":
            out["r"] = self.mm(g["radius"])
        if shape == "poly":
            ox, oy = self.doc.origin                     # Punkte relativ zur Pad-Mitte
            moved = [{**p, "x": p["x"] + ox, "y": p["y"] + oy} for p in g["pts"]]
            pts = self.b.polyline({"pts": moved, "closed": True})["pts"]
            out["pts"] = [[-x, y] for x, y in pts] if mirror else pts
        return out

    def pad(self, x, y, angle, style, sides, mirror=False):
        st = self.doc.pad_styles.get(style)
        if not st:
            return
        pos, drill = self.b.mm(x, y), self.mm(st["drill"])
        copper = self.geometry(st, mirror)
        bare = drill >= max(copper["w"], copper["h"])    # Bohrung ohne Kupferring
        for side in sides:
            exc = st["exceptions"].get(LAYERS[side][1])
            opening = self.geometry(exc, mirror) if exc else copper
            self.out[side]["pads"].append({
                "p": pos, "a": angle, **copper, **({"bare": True} if bare else {}),
                **({"drill": drill} if drill > 0 else {}),
                "open": opening if opening["w"] > 0 and opening["h"] > 0 else None})

    def pads(self):
        # Bauteile und freie Symbole (Testpunkte, Sternpunkte) tragen Pads
        placed = [i for _, i in self.doc.components()] + self.doc.free_instances()
        for inst in placed:
            own = "bottom" if inst["mirror"] else "top"
            for p in self.b.items(inst, "pads"):
                if "x" not in p or p.get("style") not in self.doc.pad_styles:
                    continue
                through = self.doc.pad_styles[p["style"]]["drill"] > 0
                # die Lage des Pads gilt vor der Spiegelung: ein Testpunkt kann gespiegelt
                # und trotzdem auf die andere Seite gelegt sein
                side = self.pad_side.get(p.get("layer"), own)
                # die Drehung des platzierten Pads gilt absolut (ohne die des Bauteils)
                self.pad(p["x"], p["y"], p.get("rot") or 0, p["style"],
                         SIDES if through else (side,), inst["mirror"])
        holes = [h for h in self.doc.of_class("MountingHole") if h.get("owner") == 1]
        holes += [h for i in placed for h in self.b.items(i, "holes")]
        for h in holes:                                  # Befestigungsbohrungen: beide Seiten
            self.pad(h["x"], h["y"], 0, h.get("style"), SIDES)
        for v in self.doc.of_class("ViaPin"):
            sides = self.doc.via_sides.get(v.get("span"), set())
            self.pad(v["x"], v["y"], 0, v["style"], [s for s in SIDES if s in sides])

    def build(self):
        self.tracks()
        self.areas()
        self.texts()
        self.pads()
        return self.out


def build(builder) -> dict:
    """Abschnitt `surface` des Modells; `builder` ist der Modellbauer aus build_layout."""
    return _Surface(builder).build()
