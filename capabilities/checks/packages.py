"""
packages.py - Gehäuse als vergleichbare Kennwerte: Familie, Pinzahl, Körpergröße,
Exposed Pad.

Allgemeines Branchenwissen, deshalb zentral im Code (wie GND/VCC): die Familiennamen und
ihre Synonyme, das Gehäuse-Schema von Digikey (herstellerübergreifend gleich, z.B.
„32-LFCSP (5x5)“, „8-SOIC-EP“, „SC-70-6“) und der Vergleich zweier Angaben.
Kundenspezifisch ist nur die Benennung der Footprints — die Regeln dafür stehen in der
Library-Konvention (`footprint_naming`, `from_footprint`). Die Codes im Bestellschlüssel
(TI DCK, ADI CP …) liefern die Herstellerdateien (`specs` je Optionswert).

Ein Gehäuse ist ein Dict {family, pins, body, ep}; jedes Feld darf fehlen (None):
  family  kanonischer Familienname (FAMILIES) — „NOLEAD“ heißt QFN oder DFN, unbestimmt
          (ADI-LFCSP, ein Footprint „QFN10_…_VSON“)
  pins    Anschlüsse OHNE Exposed Pad
  body    Körpergröße in mm: (a, b) sortiert, oder (None, max) wenn nur die größere
          Kante bekannt ist (Footprint „Q5FN32“ = 5 mm)
  ep      Exposed Pad vorhanden (True/False)
"""
from __future__ import annotations

import re

# Kanonische Familien. Gleiche Familie = gleiche Lötflächen-Art; Pinzahl und Größe
# unterscheiden sich innerhalb. TQFP/LQFP (nur die Bauhöhe verschieden) sind eine.
FAMILIES = ("SOT23", "SC70", "SOT583", "SOT223", "SOIC", "SSOP", "TSSOP", "MSOP", "QFP",
            "QFN", "DFN", "NOLEAD", "BGA", "TO252", "TO263")
NOLEAD = {"QFN", "DFN", "NOLEAD"}                  # ohne Beinchen, Pads unter dem Körper
LEADED = {"SOT23", "SC70", "SOT583", "SOT223", "SOIC", "SSOP", "TSSOP", "MSOP", "QFP"}

# Digikey-Gehäusename (ohne Pinzahl/Maße, Bindestriche entfernt, groß) -> (Familie,
# Exposed Pad implizit). Längster Präfix gewinnt; `=` vorn verlangt exakte Gleichheit.
_DIGIKEY = [
    ("SOT23", "SOT23", None), ("TSOT23", "SOT23", None),
    ("SC70", "SC70", None), ("SOT323", "SC70", None), ("SOT363", "SC70", None),
    ("SOT583", "SOT583", None), ("SOT223", "SOT223", None),
    ("SOIC", "SOIC", None), ("=SO", "SOIC", None),
    ("SSOP", "SSOP", None), ("QSOP", "SSOP", None),
    ("TSSOP", "TSSOP", None), ("HTSSOP", "TSSOP", True),
    ("MSOP", "MSOP", None), ("VSSOP", "MSOP", None), ("HVSSOP", "MSOP", True),
    ("TQFP", "QFP", None), ("LQFP", "QFP", None), ("=QFP", "QFP", None),
    ("QFN", "QFN", None), ("WQFN", "QFN", None), ("VQFN", "QFN", None),
    ("UQFN", "QFN", None), ("TQFN", "QFN", None), ("UFQFPN", "QFN", None),
    ("VFQFPN", "QFN", None), ("X2QFN", "QFN", None),
    ("DFN", "DFN", None), ("TDFN", "DFN", None), ("UDFN", "DFN", None),
    ("WDFN", "DFN", None), ("UFDFPN", "DFN", None), ("UDFPN", "DFN", None),
    ("SON", "DFN", None), ("VSON", "DFN", None), ("WSON", "DFN", None),
    ("USON", "DFN", None), ("X2SON", "DFN", None),
    ("LFCSP", "NOLEAD", None),
    ("BGA", "BGA", None), ("UFBGA", "BGA", None), ("TFBGA", "BGA", None),
    ("FBGA", "BGA", None), ("LFBGA", "BGA", None), ("WFBGA", "BGA", None),
    ("CSPBGA", "BGA", None), ("DSBGA", "BGA", None), ("WLCSP", "BGA", None),
    ("TO252", "TO252", None), ("TO263", "TO263", None), ("D2PAK", "TO263", None),
]
_DIGIKEY.sort(key=lambda a: -len(a[0].lstrip("=")))

BODY_TOL = 0.15                                     # mm, Rundung der Datenblätter


def _num(s):
    return float(s) if s not in (None, "") else None


def _body(a, b=None):
    """(a, b) -> sortiertes Paar; nur a -> (None, a) = nur die größere Kante."""
    a, b = _num(a), _num(b)
    if a is None:
        return None
    if b is None:
        return (None, a)
    return tuple(sorted((a, b)))


def from_digikey(text: str | None) -> dict | None:
    """Gehäuse aus dem Digikey-Text der Bauteil-DB („32-LFCSP (5x5)“, „8-SOIC-EP“,
    „SC-70-6“, „16-SOT-23-THIN“). None, wenn die Familie unbekannt ist (Module, DIP,
    Herstellernamen) — dann sagt auch die Pinzahl nichts Belastbares."""
    if not text:
        return None
    s = str(text).strip()
    body = None
    m = re.search(r"\((\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\)", s)
    if m:
        body = _body(m.group(1), m.group(2))
        s = (s[:m.start()] + s[m.end():]).strip()
    pins = None
    m = re.match(r"^(\d+)-(.+)$", s)
    if m:
        pins, s = int(m.group(1)), m.group(2)
    name = s.upper()
    ep = None
    if re.search(r"-EP\b|EXPOSED", name):
        ep = True
        name = re.sub(r"-EP\b", "", name)
    if pins is None:                                # „SC-70-6“, „TO-252-3“: Pinzahl hinten
        m = re.match(r"^((?:T?SOT|SC|TO)-\d+|D2PAK)-(\d+)$", name)
        if m:
            name, pins = m.group(1), int(m.group(2))
    flat = re.sub(r"[^A-Z0-9]", "", name)
    for alias, fam, ep_impl in _DIGIKEY:
        exact = alias.startswith("=")
        a = alias.lstrip("=")
        if (flat == a) if exact else flat.startswith(a):
            if ep is None:
                ep = ep_impl
            if ep is None and fam in LEADED:        # Digikey nennt ein Pad mit „-EP“
                ep = False
            return {"family": fam, "pins": pins, "body": body, "ep": ep,
                    "text": str(text).strip()}
    return None


def compile_footprint_rules(rules) -> list:
    """Regeln der Library-Konvention (`footprint_naming.rules`) vorbereiten."""
    out = []
    for r in rules or []:
        if isinstance(r, dict) and r.get("regex"):
            out.append((re.compile(r["regex"], re.I), r))
    return out


def from_footprint(name: str | None, pin_count: int | None, rules) -> dict | None:
    """Gehäuse aus dem Footprint-Namen nach den Regeln der Library-Konvention (erste
    passende gewinnt). Benannte Gruppen: pins, body (größere Kante), bx/by (beide
    Kanten), body4 („3030“ = 3,0 × 3,0 mm). Exposed Pad: hat das Library-Teil mehr Pins
    (`pin_count`, Part-Details-Report) als der Footprint-Name, ist das Pad ein eigener
    Pin; sonst nach der Familie (ohne Beinchen: mit Pad, mit Beinchen: ohne). None,
    wenn keine Regel passt."""
    if not name:
        return None
    for rx, r in rules or []:
        m = rx.search(name)
        if not m:
            continue
        g = m.groupdict()
        fam = r.get("family")
        pins = int(g["pins"]) if g.get("pins") else r.get("pins")
        if g.get("body4"):
            b4 = g["body4"]
            body = _body(int(b4[:2]) / 10, int(b4[2:]) / 10)
        elif g.get("bx"):
            body = _body(g["bx"], g.get("by"))
        else:
            b = g.get("body")
            lim = r.get("body_tenths_above")         # „D25FN10“ = 2,5 mm
            if b and lim and "." not in b and float(b) > lim:
                b = str(float(b) / 10)
            body = _body(b)
        ep = None
        if fam != "BGA":
            if pins and pin_count:
                ep = int(pin_count) > pins
            elif fam in NOLEAD:
                ep = True
            elif fam in LEADED:
                ep = False
        return {"family": fam, "pins": pins, "body": body, "ep": ep, "text": name}
    return None


def from_specs(specs: list[dict]) -> dict | None:
    """Gehäuse aus den `specs` der erkannten Optionswerte eines Bestellschlüssels
    (Herstellerdatei/Factsheet): spätere Angaben ergänzen frühere."""
    out = {}
    for sp in specs:
        for k in ("family", "pins", "ep"):
            if sp.get(k) is not None:
                out[k] = sp[k]
        if sp.get("body"):
            parts = re.split(r"\s*[x×]\s*", str(sp["body"]))
            out["body"] = _body(*parts[:2])
    return out or None


def family_compatible(a, b) -> bool:
    if a is None or b is None or a == b:
        return True
    return "NOLEAD" in (a, b) and {a, b} <= NOLEAD


def body_compatible(a, b) -> bool:
    if not a or not b:
        return True
    if a[0] is None or b[0] is None:                # nur die größere Kante vergleichen
        return abs(a[1] - b[1]) <= BODY_TOL
    return all(abs(x - y) <= BODY_TOL for x, y in zip(a, b))


def fmt_body(b) -> str:
    if not b:
        return "—"
    f = lambda v: f"{v:g}".replace(".", ",")
    return f"{f(b[1])} mm" if b[0] is None else f"{f(b[0])} × {f(b[1])} mm"


def compare(footprint: dict, ref: dict) -> list[tuple[str, str]]:
    """Widersprüche Footprint ↔ Bezugsangabe: [(Merkmal, Text)] mit Merkmal in
    family/pins/body/ep. Verglichen wird nur, was beide Seiten nennen."""
    out = []
    if not family_compatible(footprint.get("family"), ref.get("family")):
        out.append(("family", f"Familie {footprint['family']} ≠ {ref['family']}"))
    if footprint.get("pins") and ref.get("pins") and footprint["pins"] != ref["pins"]:
        out.append(("pins", f"Pinzahl {footprint['pins']} ≠ {ref['pins']}"))
    if not body_compatible(footprint.get("body"), ref.get("body")):
        out.append(("body", f"Größe {fmt_body(footprint['body'])} ≠ {fmt_body(ref['body'])}"))
    if (footprint.get("ep") is not None and ref.get("ep") is not None
            and footprint["ep"] != ref["ep"]):
        out.append(("ep", "Exposed Pad " + ("im Footprint, nicht am Bauteil"
                                            if footprint["ep"] else
                                            "am Bauteil, nicht im Footprint")))
    return out


def compared_fields(footprint: dict, ref: dict) -> list[str]:
    """Merkmale, die beide Seiten nennen (für die Bestätigung)."""
    return [k for k in ("family", "pins", "body", "ep")
            if footprint.get(k) is not None and ref.get(k) is not None]
