"""Platinen-Grafik im Ladebildschirm (`loading._pcb_scene`): technisch sauber
geroutet — Winkel, Bahnenden auf Pad-/Via-Mitten, Abstand zwischen Netzen."""
import math

import pytest

loading = pytest.importorskip("loading")

SCENE = loading._pcb_scene()
EPS = 1e-9


def _segments():
    for net, w, pts in SCENE["traces"]:
        for a, b in zip(pts, pts[1:]):
            yield net, w, a, b


def test_bahnen_nur_unter_0_45_90_grad():
    for net, _w, (x0, y0), (x1, y1) in _segments():
        ang = math.degrees(math.atan2(y1 - y0, x1 - x0)) % 45
        assert min(ang, 45 - ang) < 1e-6, (net, (x0, y0), (x1, y1))


def _anchors(net):
    pts = [(x, y) for n, x, y, *_ in SCENE["pads"] if n == net]
    pts += [(x, y) for n, x, y in SCENE["vias"] if n == net]
    return pts


def _in_polygon(pt, poly):
    x, y = pt
    inside = False
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


def test_bahnenden_sitzen_auf_pad_oder_via_mitten():
    pour_net, poly = SCENE["pour"]
    for net, _w, pts in SCENE["traces"]:
        for end in (pts[0], pts[-1]):
            on_anchor = any(math.dist(end, a) < EPS for a in _anchors(net))
            on_pour = net == pour_net and _in_polygon(end, poly)
            assert on_anchor or on_pour, (net, end)


def test_jedes_pad_und_via_ist_angeschlossen_oder_bewusst_frei():
    ends = {(net, p) for net, _w, pts in SCENE["traces"] for p in pts}
    pour_net, poly = SCENE["pour"]
    for net, x, y, *_ in SCENE["pads"] + SCENE["vias"]:
        if net.startswith("NC"):
            continue
        ok = (net, (x, y)) in ends or (net == pour_net and _in_polygon((x, y), poly))
        assert ok, (net, x, y)


def _pt_seg(p, a, b):
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    ll = dx * dx + dy * dy
    u = 0.0 if ll == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / ll))
    return math.dist(p, (ax + u * dx, ay + u * dy))


def _seg_seg(a, b, c, d):
    """Abstand zweier sich nicht schneidender Strecken (Schnitt prüft `_cross`)."""
    return min(_pt_seg(a, c, d), _pt_seg(b, c, d), _pt_seg(c, a, b), _pt_seg(d, a, b))


def _cross(a, b, c, d):
    def o(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def _copper_by_net():
    """Kupfer je Netz als Kapseln (Kernstrecke + Radius): Bahn = Strecke mit
    halber Breite, rundes Pad/Via = Punkt mit Radius, Rechteck-Pad = seine
    vier Kanten mit Radius 0 (plus Mittelkreuz, damit ein Inneres zählt)."""
    by = {}
    for net, w, a, b in _segments():
        by.setdefault(net, []).append((a, b, w / 2))
    for net, x, y, b, h, form in SCENE["pads"]:
        if form == "round":
            by.setdefault(net, []).append(((x, y), (x, y), b / 2))
            continue
        c = [(x - b / 2, y - h / 2), (x + b / 2, y - h / 2),
             (x + b / 2, y + h / 2), (x - b / 2, y + h / 2)]
        for p, q in zip(c, c[1:] + c[:1]):
            by.setdefault(net, []).append((p, q, 0.0))
        by[net] += [((x - b / 2, y), (x + b / 2, y), 0.0), ((x, y - h / 2), (x, y + h / 2), 0.0)]
    for net, x, y in SCENE["vias"]:
        by.setdefault(net, []).append(((x, y), (x, y), loading.PCB_VIA))
    return by


def test_abstand_zwischen_netzen():
    cu = _copper_by_net()
    nets = sorted(cu)
    for i, na in enumerate(nets):
        for nb in nets[i + 1:]:
            for a, b, ra in cu[na]:
                for c, d, rb in cu[nb]:
                    assert not _cross(a, b, c, d), (na, nb, a, b, c, d)
                    gap = _seg_seg(a, b, c, d) - ra - rb
                    assert gap >= loading.PCB_CLEAR - 1e-6, (na, nb, a, b, c, d, round(gap, 2))


def test_szene_liegt_im_entwurfsraum():
    for net, w, pts in SCENE["traces"]:
        for x, y in pts:
            assert 0 <= x <= loading.PCB_W and 0 <= y <= loading.PCB_H, (net, x, y)
    for x, y in SCENE["pour"][1]:
        assert 0 <= x <= loading.PCB_W and 0 <= y <= loading.PCB_H
