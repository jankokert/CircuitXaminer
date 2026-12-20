"""
layout_geometry.py - Gemeinsame Geometrie der Layout-Leser (Altium, KiCad): Bögen als
Polygonzug, Einzelstrecken zu Linienzügen verbinden, Pad-Formen vergrößern.

Längen in mm, y nach oben, Winkel in Grad gegen den Uhrzeigersinn (Layout-Modell,
docs/layout-schema.md).
"""
from __future__ import annotations

import math

ARC_STEP_DEG = 10                     # Bögen als Polygonzug (wie build_layout)


def dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def arc_points(c, r, start, end) -> list:
    """Bogen um `c` mit Radius `r` gegen den Uhrzeigersinn von `start` bis `end` (Grad),
    beide Enden enthalten; gleiche Winkel = Vollkreis."""
    sweep = (end - start) % 360 or 360
    n = max(int(math.ceil(sweep / ARC_STEP_DEG)), 1)
    return [(c[0] + r * math.cos(math.radians(start + sweep * k / n)),
             c[1] + r * math.sin(math.radians(start + sweep * k / n))) for k in range(n + 1)]


def arc_through(a, m, b) -> list:
    """Bogen von `a` über `m` nach `b` (drei Punkte auf dem Kreis, wie KiCad ihn
    speichert), beide Enden enthalten. Liegen die Punkte auf einer Geraden: die Strecke."""
    ax, ay = a
    bx, by = m
    cx, cy = b
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [tuple(a), tuple(b)]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)

    def ang(p):
        return math.degrees(math.atan2(p[1] - uy, p[0] - ux))

    start, mid, end = ang(a), ang(m), ang(b)
    if (mid - start) % 360 <= (end - start) % 360:       # gegen den Uhrzeigersinn
        pts = arc_points((ux, uy), r, start, end)
    else:                                                # im Uhrzeigersinn: umgekehrt
        pts = arc_points((ux, uy), r, end, start)[::-1]
    pts[0], pts[-1] = tuple(a), tuple(b)
    return pts


def chain_segments(segments: list, tol: float = 1e-4) -> list[dict]:
    """Einzelstrecken/Bogenzüge (Punktlisten) zu möglichst langen Linienzügen verbinden;
    ein Zug, der an seinem Anfang endet, ist geschlossen. -> [{"pts", "closed"}]"""
    rest = [list(s) for s in segments if len(s) > 1]
    out = []
    while rest:
        line = rest.pop(0)
        grown = True
        while grown and dist(line[0], line[-1]) > tol:
            grown = False
            for k, s in enumerate(rest):
                if dist(line[-1], s[0]) <= tol:
                    line += s[1:]
                elif dist(line[-1], s[-1]) <= tol:
                    line += s[-2::-1]
                elif dist(line[0], s[-1]) <= tol:
                    line = s[:-1] + line
                elif dist(line[0], s[0]) <= tol:
                    line = s[:0:-1] + line
                else:
                    continue
                rest.pop(k)
                grown = True
                break
        closed = len(line) > 3 and dist(line[0], line[-1]) <= tol
        out.append({"pts": line[:-1] if closed else line, "closed": closed})
    return out


def grow(geometry: dict, by: float) -> dict:
    """Form um `by` nach allen Seiten vergrößert (Lötstoppöffnung)."""
    out = dict(geometry, w=geometry["w"] + 2 * by, h=geometry["h"] + 2 * by)
    if out.get("r"):
        out["r"] = geometry["r"] + by
    if geometry["s"] == "poly" and geometry["w"] and geometry["h"]:
        fx, fy = out["w"] / geometry["w"], out["h"] / geometry["h"]
        out["pts"] = [[x * fx, y * fy] for x, y in geometry["pts"]]
    return out
