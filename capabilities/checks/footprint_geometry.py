"""
footprint_geometry.py - Passt die Zelle im Layout zum Gehäuse? (Ebene 2 von package_check)

Eingang sind die Pads eines Bauteils aus dem Layout-Modell (`components[].pins`: Nummer
und Lage auf der Platine, von oben gesehen) und die Familie aus dem Footprint-Namen.
Die Sollage der Anschlüsse steht im Gehäuse-Katalog (`geometry` in
`knowledge/standards/packages.yaml`): feste Lagen je Pinzahl (SOT-23, SOT-89 …) oder
Reihen mit Raster (SOIC, QFN …).

Vorgehen: Die Pads werden um die Platzierung zurückgedreht und dann in allen acht Lagen
(vier Drehungen, gespiegelt oder nicht) gegen die Sollage gelegt. Eine Lage passt, wenn
jede Reihe die richtige Zahl Pads im Sollraster trägt (quer zur Reihe ist der Abstand je
Land Pattern verschieden und wird nicht geprüft). Erst dann zählen die Nummern: steht an
jedem Anschluss das Pad mit seiner Nummer, ist die Zelle richtig; gelingt das nur in
einer gespiegelten Lage, ist die Nummerierung spiegelverkehrt. Ein Bauteil auf der
Unterseite erscheint von oben gesehen gespiegelt — das gleicht die Seite aus.

Ergebnis (`evaluate`): {status, text, terminals}
  status    ok · geometry (Pads passen nicht zum Gehäuse) · mirrored · numbering ·
            irregular (Raster stimmt, Reihen ungleich besetzt: ausgesparte Anschlüsse,
            z.B. Hochvolt-DFN — nicht prüfbar) · unknown (keine Sollage, keine Pads)
  terminals bei ok: {Pad-Nummer: Anschluss} — die Brücke für die Pinning-Prüfung
"""
from __future__ import annotations

import math

import packages

ROW_TOL = 0.35          # mm: Pad gehört zur äußeren Reihe, wenn so nah an ihrer Kante
ALONG_TOL = 0.12        # mm: Lage entlang der Reihe (Raster ist im Land Pattern exakt)
TAB_TOL = 0.35          # mm: Lasche (großes Pad, Mitte je Land Pattern verschieden)
PITCH_TOL = 0.03        # mm: gemessenes Raster gegen die Katalogwerte


def _mm(v):
    return f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _rot(p, deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return (p[0] * c - p[1] * s, p[0] * s + p[1] * c)


# ── Sollage ────────────────────────────────────────────────────────────────────

def _dual(n, pitch):
    h = n // 2
    c = (h + 1) / 2
    return {"B": {str(k): (k - c) * pitch for k in range(1, h + 1)},
            "T": {str(h + k): (c - k) * pitch for k in range(1, h + 1)}}


def _quad(n, pitch):
    m = n // 4
    c = (m + 1) / 2
    return {"L": {str(k): (c - k) * pitch for k in range(1, m + 1)},
            "B": {str(m + k): (k - c) * pitch for k in range(1, m + 1)},
            "R": {str(2 * m + k): (k - c) * pitch for k in range(1, m + 1)},
            "T": {str(3 * m + k): (c - k) * pitch for k in range(1, m + 1)}}


def _templates(geo, pins, n_pads):
    """Mögliche Sollagen [(rows, {Seite: {Anschluss: Lage}})] ohne Raster-Wahl; bei
    Reihen mit freiem Raster stehen die Lagen erst nach dem Messen fest (None)."""
    variants = geo.get("variants") or {}
    if variants:
        if pins and pins in variants:
            return _with_merged(variants[pins], geo, n_pads)
        if not pins and len(variants) == 1 and n_pads:
            return _with_merged(next(iter(variants.values())), geo, n_pads)
        if not pins:                               # nach der Padzahl wählen
            for k, v in variants.items():
                if sum(len(s) for s in v.values()) in (n_pads, n_pads - 1, n_pads + 1):
                    return _with_merged(v, geo, n_pads)
    rows = geo.get("rows")
    rows = rows if isinstance(rows, list) else [rows]
    return [(r, None) for r in rows if r in ("dual", "quad")]


def _with_merged(v, geo, n_pads):
    """Sollage einer Variante; hat das Land Pattern ein Pad weniger und ist die Lasche
    mit einem Pin verbunden (`tab.same_as`), auch die Lage, in der Pin und Lasche EIN
    Pad sind (SOT-89 bei manchen Bibliotheken: Pad 2 = Lasche samt Mittelbein)."""
    out = [("dual", v)]
    same = str(((geo.get("tab") or {}).get("same_as")) or "")
    if same and n_pads == sum(len(s) for s in v.values()) - 1:
        merged = {s: {t: p for t, p in terms.items() if t != same} for s, terms in v.items()}
        out.insert(0, ("dual", merged))
    return out


# ── Ist-Lage ───────────────────────────────────────────────────────────────────

def _sides(pts, rows):
    """Pads einer Lage den Seiten zuordnen: {Seite: [(Lage entlang, Nummer)]} und die
    Mittelpads; None, wenn die Zuordnung nicht eindeutig ist."""
    xs, ys = [p[0] for _n, p in pts], [p[1] for _n, p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    out = {s: [] for s in (("B", "T") if rows == "dual" else ("L", "B", "R", "T"))}
    center = []
    if y1 - y0 < 2 * ROW_TOL:
        return None, None
    for num, (x, y) in pts:
        hit = []
        if abs(y - y0) < ROW_TOL:
            hit.append(("B", x))
        if abs(y - y1) < ROW_TOL:
            hit.append(("T", x))
        if rows == "quad":
            if abs(x - x0) < ROW_TOL:
                hit.append(("L", y))
            if abs(x - x1) < ROW_TOL:
                hit.append(("R", y))
        if len(hit) > 1:
            return None, None                      # Ecke: Lage nicht eindeutig
        if hit:
            out[hit[0][0]].append((hit[0][1], num))
        else:
            center.append(num)
    return out, center


def _pitch(side_pts):
    vals = []
    for pts in side_pts.values():
        a = sorted(v for v, _n in pts)
        vals += [b - a_ for a_, b in zip(a, a[1:])]
    if not vals:
        return None
    vals.sort()
    return vals[len(vals) // 2]


def _fit(side_pts, tmpl):
    """Pads der Seiten auf die Sollage legen -> (passt, [(Anschluss, Pad-Nummer)], Grund)."""
    for s, terms in tmpl.items():
        if len(side_pts.get(s) or []) != len(terms):
            return False, [], f"{len(side_pts.get(s) or [])} Pads in einer Reihe statt {len(terms)}"
    for s, pts in side_pts.items():
        if pts and s not in tmpl:
            return False, [], f"{len(pts)} Pads auf einer Seite ohne Anschlüsse"
    # Versatz je Achse: B/T entlang x, L/R entlang y
    pairs, worst = [], 0.0
    for axis in (("B", "T"), ("L", "R")):
        act = [v for s in axis for v, _n in side_pts.get(s) or []]
        soll = [v for s in axis for v in (tmpl.get(s) or {}).values()]
        if not act:
            continue
        off = sum(act) / len(act) - sum(soll) / len(soll)
        for s in axis:
            if s not in tmpl:
                continue
            a = sorted(side_pts[s])
            t = sorted(tmpl[s].items(), key=lambda kv: kv[1])
            for (v, num), (term, pos) in zip(a, t):
                d = abs(v - off - pos)
                if d > (TAB_TOL if term == "tab" else ALONG_TOL):
                    return False, [], f"Pad {num} liegt {_mm(d)} mm neben der Sollage"
                worst = max(worst, d)
                pairs.append((term, num))
    return True, pairs, ""


def _numbering_ok(pairs, tab):
    lead_nums = {t for t, _n in pairs if t != "tab"}
    for term, num in pairs:
        if term == "tab":
            same = (tab or {}).get("same_as")
            if not (str(num) == str(same) or str(num) not in lead_nums):
                return False
        elif str(num) != term:
            return False
    return True


def _fits(family, pins, pads, side, angle):
    """Alle Lagen, in denen die Pads auf die Sollage passen: (geo, [(gespiegelt, [(Anschluss,
    Pad-Nummer)], Mittelpads)], Grund des besten Fehlschlags, ungleich besetzte Reihen)."""
    geo = (packages.catalog().get(family) or {}).get("geometry") if family else None
    pts = [(str(p["num"]), tuple(p["pos"])) for p in pads or [] if p.get("num") not in (None, "")]
    if not geo or len(pts) < 2:
        return None, [], None, None
    cx = sum(p[0] for _n, p in pts) / len(pts)
    cy = sum(p[1] for _n, p in pts) / len(pts)
    base = [(n, (p[0] - cx, p[1] - cy)) for n, p in pts]
    bottom = side == "bottom"
    tmpls = _templates(geo, pins, len(pts))
    if not tmpls:
        return None, [], None, None
    best_reason, fits, irregular = None, [], None
    for a0 in dict.fromkeys((-angle, angle)):
        for k in range(4):
            for mirror in (False, True):
                cur = []
                for n, p in base:
                    q = _rot(_rot(p, a0), 90 * k)
                    cur.append((n, (-q[0], q[1]) if mirror else q))
                for rows, tmpl in tmpls:
                    side_pts, center = _sides(cur, rows)
                    if side_pts is None:
                        continue
                    t = tmpl
                    if t is None:                       # Reihen mit freiem Raster
                        n = sum(len(v) for v in side_pts.values())
                        p = _pitch(side_pts)
                        allowed = geo.get("pitch") or []
                        if p is None:
                            continue
                        if not any(abs(p - a) <= PITCH_TOL for a in allowed):
                            best_reason = best_reason or (
                                f"Raster {_mm(p)} mm (zulässig {' / '.join(_mm(a) for a in allowed)} mm)")
                            continue
                        p = min(allowed, key=lambda a: abs(p - a))
                        counts = [len(v) for v in side_pts.values()]
                        if len(set(counts)) > 1 and (not pins or n == pins):
                            irregular = irregular or "+".join(str(c) for c in counts if c)
                            continue                    # ausgesparte Anschlüsse (Hochvolt)
                        want = pins or n
                        if rows == "quad" and want % 4 or rows == "dual" and want % 2:
                            best_reason = best_reason or f"{n} Pads passen nicht in {rows}-Reihen"
                            continue
                        if pins and n != pins:
                            best_reason = f"{n} Pads im Layout, das Gehäuse hat {pins}"
                            continue
                        t = _dual(want, p) if rows == "dual" else _quad(want, p)
                    ok, pairs, reason = _fit(side_pts, t)
                    if not ok:
                        best_reason = best_reason or reason
                        continue
                    fits.append((mirror != bottom, pairs, center))
    return geo, fits, best_reason, irregular


def terminal_map(family: str | None, pins: int | None, pads: list[dict], side: str = "top",
                 angle: float = 0.0) -> dict:
    """{Pad-Nummer: Anschluss} allein aus der Lage der Pads — auch wenn die Nummern nicht
    der Norm folgen (Bibliotheken von CAD-Anbietern zählen oft anders: BC817 mit Pad 1 =
    Kollektor). Passt die Nummerierung zur Norm, gilt diese Lage; sonst nur, wenn es genau
    EINE ungespiegelte Lage gibt (unsymmetrische Gehäuse wie SOT-23, SOT-89). Bei
    symmetrischen Gehäusen (SOIC, QFN) ist Pin 1 ohne Nummer nicht bestimmbar → {}."""
    geo, fits, _r, _i = _fits(family, pins, pads, side, angle)
    if not fits:
        return {}
    tab = geo.get("tab")
    for mirrored, pairs, _c in fits:
        if not mirrored and _numbering_ok(pairs, tab):
            return {num: term for term, num in pairs}
    maps = {tuple(sorted((num, term) for term, num in pairs))
            for mirrored, pairs, _c in fits if not mirrored}
    return dict(next(iter(maps))) if len(maps) == 1 else {}


def evaluate(family: str | None, pins: int | None, pads: list[dict], side: str = "top",
             angle: float = 0.0) -> dict:
    """Zelle (Pads mit `num`, `pos`) gegen die Sollage der Familie prüfen."""
    geo, fits, best_reason, irregular = _fits(family, pins, pads, side, angle)
    if geo is None:
        return {"status": "unknown", "text": "", "terminals": {}}
    fam = family
    if not fits and irregular:
        return {"status": "irregular",
                "text": f"Zelle mit ungleich besetzten Reihen ({irregular} Anschlüsse im "
                        f"Raster, ausgesparte Anschlüsse?) — Lage nicht gegen das Gehäuse "
                        f"{fam} geprüft", "terminals": {}}
    if not fits:
        return {"status": "geometry",
                "text": f"Zelle passt nicht zum Gehäuse {fam}: {best_reason or 'Lage der Pads'}",
                "terminals": {}}
    tab = geo.get("tab")
    for mirrored, pairs, center in fits:
        if not mirrored and _numbering_ok(pairs, tab):
            n_leads = sum(1 for t, _n in pairs if t != "tab")
            bits = [f"{n_leads} Anschlüsse"]
            if any(t == "tab" for t, _n in pairs):
                bits.append("Lasche")
            if center:
                bits.append("Mittelpad")
            return {"status": "ok", "text": f"Zelle passt zum Gehäuse {fam} ({', '.join(bits)}, "
                                            f"Nummerierung)",
                    "terminals": {num: term for term, num in pairs}}
    for mirrored, pairs, _c in fits:
        if mirrored and _numbering_ok(pairs, tab):
            return {"status": "mirrored",
                    "text": f"Pad-Nummerierung der Zelle ist spiegelverkehrt zum Gehäuse {fam} "
                            f"(von oben gesehen im Uhrzeigersinn gezählt)",
                    "terminals": {}}
    pairs = next((p for m, p, _c in fits if not m), fits[0][1])
    key = lambda x: (len(x[0]), x[0])                  # Pin 2 vor Pin 10
    wrong = [f"Pad {num} an Pin {term}" for term, num in sorted(pairs, key=key)
             if term != "tab" and str(num) != term]
    return {"status": "numbering",
            "text": f"Pad-Nummerierung der Zelle passt nicht zum Gehäuse {fam}: "
                    + ", ".join(wrong[:6]) + (" …" if len(wrong) > 6 else ""),
            "terminals": {}}
