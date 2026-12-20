"""
wire_graph.py - Die GEZEICHNETE Verdrahtung eines Blatts als Graph (L1-Geometrie).

Die Netzliste sagt nur „dasselbe Netz"; sie weiß nicht, ob ein Bauteil mit einer Leitung
an einen Pin gezeichnet ist oder nur über ein Netzlabel/Fähnchen daran hängt. Genau das
trägt aber Designabsicht (Entkopplung direkt am Pin, welches Bauteil an welchem
Fähnchen). Dieses Modul läuft die Leitungen ab:

  - Knoten sind Segment-Endpunkte, Pins und Testpunkte; ein Endpunkt, der INNEN auf
    einem anderen Segment liegt, ist ein T-Stoß und verbindet.
  - Kreuzungen ohne Stoß verbinden NICHT (Schaltplan-Konvention).
  - Netzlabels/Fähnchen unterbrechen den Weg (sie sind keine Leitung).

Rückgabe sind Weglängen in Rastereinheiten entlang der Leitung — die Grundlage für
Nähe-Ranking (L2 `layout.proximity`) und für „welche Bauteile hängen an diesem Fähnchen".
"""
import heapq
import math
from collections import defaultdict

_EPS = 1e-6


def on_segment(p, a, b):
    """Liegt Rasterpunkt p auf dem (orthogonalen oder schrägen) Segment a–b?"""
    (px, py), (ax, ay), (bx, by) = p, a, b
    if abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) > _EPS:
        return False
    return (min(ax, bx) - _EPS <= px <= max(ax, bx) + _EPS
            and min(ay, by) - _EPS <= py <= max(ay, by) + _EPS)


class WireGraph:
    """Leitungsgraph EINES Blatt-L1 (`wires_grid` + `off_grid_wires_grid`)."""

    def __init__(self, l1):
        self.segs = [(tuple(a), tuple(b)) for a, b in
                     (l1.get("wires_grid") or []) + (l1.get("off_grid_wires_grid") or [])]
        self.at = defaultdict(list)                     # Rasterpunkt -> [(refdes, pin)]
        for c in l1.get("components", []):
            for p in c.get("pins") or []:
                if p.get("grid"):
                    self.at[tuple(p["grid"])].append((c["refdes"], p.get("pin")))
        for tp in l1.get("test_points", []):
            if tp.get("refdes") and tp.get("pos_grid"):
                self.at[tuple(tp["pos_grid"])].append((tp["refdes"], None))

        # Schnittpunkte je Segment: eigene Enden + jeder Endpunkt/Pin, der darauf liegt.
        # Orthogonale Segmente nur gegen Punkte gleicher x bzw. y prüfen (Raster).
        pts = {p for s in self.segs for p in s} | set(self.at)
        by_x, by_y = defaultdict(list), defaultdict(list)
        for q in pts:
            by_x[q[0]].append(q)
            by_y[q[1]].append(q)
        self.cuts = []
        for a, b in self.segs:
            if a[0] == b[0]:
                cand = by_x[a[0]]
            elif a[1] == b[1]:
                cand = by_y[a[1]]
            else:
                cand = pts
            cut = sorted({q for q in cand if on_segment(q, a, b)} | {a, b},
                         key=lambda q: math.dist(a, q))
            self.cuts.append(cut)
        self.adj = defaultdict(list)
        for cut in self.cuts:
            for u, v in zip(cut, cut[1:]):
                d = math.dist(u, v)
                self.adj[u].append((v, d))
                self.adj[v].append((u, d))

    def _entry(self, pos):
        """Startkanten für einen Punkt, der kein Knoten ist (z.B. Fähnchenspitze INNEN
        auf einer Leitung): die beiden Nachbar-Schnittpunkte jedes Segments darunter."""
        out = []
        for (a, b), cut in zip(self.segs, self.cuts):
            if not on_segment(pos, a, b):
                continue
            da = math.dist(a, pos)
            before = [q for q in cut if math.dist(a, q) <= da]
            after = [q for q in cut if math.dist(a, q) >= da]
            for q in (before[-1:] + after[:1]):
                out.append((q, math.dist(pos, q)))
        return out

    def distances(self, pos):
        """Weglänge entlang der Leitung von `pos` zu jedem erreichbaren Knoten."""
        src = tuple(pos)
        dist = {src: 0.0}
        heap = [(0.0, src)]
        first = self.adj.get(src) or self._entry(src)
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist[u]:
                continue
            for v, w in (first if u == src else self.adj.get(u, ())):
                if d + w < dist.get(v, math.inf):
                    dist[v] = d + w
                    heapq.heappush(heap, (d + w, v))
        return dist

    def reach(self, pos):
        """{refdes: kürzeste Weglänge} aller Pins/Testpunkte, die die gezeichnete Leitung
        ab `pos` berührt (der Pin an `pos` selbst mit 0)."""
        out = {}
        for q, d in self.distances(pos).items():
            for rd, _pin in self.at.get(q, ()):
                if d < out.get(rd, math.inf):
                    out[rd] = d
        return out
