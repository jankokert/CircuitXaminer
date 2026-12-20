"""
ex_marks.py - Geometrie der Ex-Kennzeichnung im Schaltplan (reines Python, ohne Qt).

Früher zeichnete render_l1 die Ex-Markierung fest ins SVG. Seit der Ex-BOM gibt es
genau EINEN Mechanismus zur Markierung: das Overlay in der App (`app/overlays.py`), das
live aus Ex-BOM und Ex-Interfaces zeichnet. Dieses Modul liefert ihm die Formen — in
Rastereinheiten, unabhängig von der Darstellung:

  ex_circle(c)          Kreis um ein Bauteil (auf den Anschluss-Pins, Mitte auf dem
                        gezeichneten Körper)
  testpoint_circle(tp)  Kreis um einen Testpunkt
  interface_frames(..)  gestrichelte Rahmen um Grenzklemmen, räumlich gebündelt
"""
import math

import render_l1

# Interner Schalter (perspektivisch Programmoption): con-Elemente (Steckverbinder-
# Subpins, con-Testpunkte, benachbarte con-Bauteile) werden zu EINEM gestrichelten
# "Interface"-Rahmen gebündelt, sobald ihr Kante-zu-Kante-Abstand höchstens
# INTERFACE_GROUP_CATCH Rastereinheiten beträgt (Single-Linkage: Ketten benachbarter
# Elemente wachsen zu einem Block zusammen). Größer = fasst weiter auseinander
# liegende Elemente noch zusammen (z.B. APL TP19/TP20, Sensor-Testpunkte TP21..TP32).
INTERFACE_GROUP_CATCH = 40.0
# Interner Schalter: ein ERKLÄRTES Interface (project.cix, intrinsic_safety.interfaces)
# bekommt EINEN Rahmen um alle seine Mitglieder auf dem Blatt, egal wie weit sie
# auseinander liegen (Board A „Sensors": R100 stand sonst außerhalb). Aus = räumlich
# bündeln wie bei den con-Elementen ohne Interface (INTERFACE_GROUP_CATCH).
INTERFACE_FRAME_ALL = True

TP_RADIUS = 2.6             # Kreis um einen Testpunkt (Raster)
TP_HALF = 0.8               # halbe Kantenlänge einer Testpunkt-BBox (für die Rahmen)
FRAME_PAD = 1.8             # Rand um einen Interface-Rahmen (Raster)


def ex_circle(c):
    """(cx, cy, r) des Kreises um ein Bauteil. Der Kreis liegt in der längeren Richtung
    AUF den Anschluss-Pins (nicht auf der Auswahl-BBox, die darüber hinausgeht); sein
    Mittelpunkt soll auf dem gezeichneten Körper sitzen:

    - MOSFET/BJT: Körpermitte aus dem Renderer (render_l1.body_center) — der Körper
      liegt zwischen der Hauptachse und dem Steueranschluss, nicht auf der Achse.
    - Drei Pins sonst (Thyristor u.ä.): Mitte zwischen den beiden äußersten Pins der
      langen Achse — ein seitlicher Steuerpin zöge den Kreis sonst vom Körper weg.
    - Mehrpolige Bauteile (Übertrager, Gleichtaktdrossel, IC): Mitte aller Pins. Früher
      galt auch hier die Achsenregel; die griff zwei Pins DERSELBEN Spalte bzw. Zeile
      heraus und schob den Kreis zur Seite (Z2 nach rechts, Z1 nach unten).

    Ohne Pin-Koordinaten (Platzhalter) die BBox."""
    pg = [q["grid"] for q in (c.get("pins") or []) if q.get("grid")]
    body = render_l1.body_center(c)
    if body:
        bx, by, axis = body
        return bx, by, max(math.hypot(p[0] - bx, p[1] - by) for p in axis)
    if len(pg) >= 2:
        xs = [p[0] for p in pg]
        ys = [p[1] for p in pg]
        spanx, spany = max(xs) - min(xs), max(ys) - min(ys)
        if len(pg) == 3:
            key = (lambda p: p[1]) if spany >= spanx else (lambda p: p[0])
            lo, hi = min(pg, key=key), max(pg, key=key)
            return (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, max(spanx, spany) / 2
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(spanx, spany) / 2
    b = c.get("bbox_grid")
    if not b:
        return None
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, max(b[2] - b[0], b[3] - b[1]) / 2


def testpoint_circle(tp):
    pos = tp.get("pos_grid")
    return (pos[0], pos[1], TP_RADIUS) if pos else None


def testpoint_box(tp):
    tx, ty = tp["pos_grid"]
    return [tx - TP_HALF, ty - TP_HALF, tx + TP_HALF, ty + TP_HALF]


def _bbox_gap(a, b):
    """Kante-zu-Kante-Abstand zweier BBoxen [x0,y0,x1,y1]; 0 bei Überlappung."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def cluster_boxes(boxes, catch):
    """Single-Linkage-Clustering: BBox-Indizes, die sich bis auf `catch` (Kante zu
    Kante) nähern, landen im selben Cluster (transitiv, Union-Find). Gibt eine Liste
    von Index-Listen zurück (Reihenfolge stabil zum ersten Element je Cluster)."""
    n = len(boxes)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i in range(n):
        for j in range(i + 1, n):
            if _bbox_gap(boxes[i], boxes[j]) <= catch:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def interface_frames(items, catch=None, group_all=False):
    """items: [(refdes, bbox)] der Grenzklemmen eines Blatts. Gibt je räumlicher Gruppe
    (bbox_mit_Rand, [refdes…]) — Steckverbinder-Subpins (X1A..X1D) und benachbarte
    Testpunkte werden zu EINEM Rahmen zusammengefasst. `group_all` = alle items in einen
    Rahmen (die Mitglieder EINES erklärten Interfaces)."""
    catch = INTERFACE_GROUP_CATCH if catch is None else catch
    boxes = [b for _, b in items]
    out = []
    groups = [list(range(len(boxes)))] if (group_all and boxes) else cluster_boxes(boxes, catch)
    for grp in groups:
        x0 = min(boxes[i][0] for i in grp) - FRAME_PAD
        y0 = min(boxes[i][1] for i in grp) - FRAME_PAD
        x1 = max(boxes[i][2] for i in grp) + FRAME_PAD
        y1 = max(boxes[i][3] for i in grp) + FRAME_PAD
        out.append(([x0, y0, x1, y1], [items[i][0] for i in grp]))
    return out
