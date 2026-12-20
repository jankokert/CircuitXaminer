"""
packages.py - Gehäuse als vergleichbare Kennwerte: Familie, Pinzahl, Körpergröße,
Exposed Pad.

Das Branchenwissen (Familien, Standardnamen, Gehäuse-Schema von Digikey wie
„32-LFCSP (5x5)“, „8-SOIC-EP“, „SC-70-6“) steht im Gehäuse-Katalog
`knowledge/standards/packages.yaml`; hier nur Lesen und Vergleichen. Ein Footprint-Name
wird zuerst nach den Regeln der Library-Konvention gelesen (`footprint_naming`, die
hauseigene Benennung mit Maßen und Pinzahl), sonst an einem Standardnamen des Katalogs
(„SOT89_TO-243-AA“). Die Codes im Bestellschlüssel (TI DCK, ADI CP …) liefern die
Herstellerdateien (`specs` je Optionswert).

Ein Gehäuse ist ein Dict {family, pins, body, ep}; jedes Feld darf fehlen (None):
  family  kanonischer Familienname (Katalog) — „NOLEAD“ heißt QFN oder DFN, unbestimmt
          (ADI-LFCSP, ein Footprint „QFN10_…_VSON“)
  pins    Anschlüsse OHNE Exposed Pad; bei Familien mit Lasche (SOT-89, DPAK) None,
          weil Hersteller und Digikey die Lasche mal mitzählen, mal nicht
  body    Körpergröße in mm: (a, b) sortiert, oder (None, max) wenn nur die größere
          Kante bekannt ist (Footprint „Q5FN32“ = 5 mm)
  ep      Exposed Pad vorhanden (True/False)
"""
from __future__ import annotations

import os
import re
from functools import lru_cache

from check_paths import KNOWLEDGE  # legt capabilities/schematic auf den Suchpfad
import yamlio

CATALOG = os.path.join(KNOWLEDGE, "standards", "packages.yaml")

BODY_TOL = 0.15                                     # mm, Rundung der Datenblätter


def _flat(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


@lru_cache(maxsize=None)
def catalog() -> dict:
    """Familien des Katalogs: {Familie: Eintrag} (`knowledge/standards/packages.yaml`)."""
    return (yamlio.load(CATALOG) or {}).get("families") or {}


def leads(family: str | None) -> str | None:
    """Art der Anschlüsse: leaded / nolead / tab / array (None = unbekannt)."""
    return (catalog().get(family) or {}).get("leads") if family else None


@lru_cache(maxsize=None)
def _digikey_prefixes():
    """[(Präfix, exakt, Familie, Exposed Pad implizit)], längster Präfix zuerst."""
    out = []
    for fam, e in catalog().items():
        for d in e.get("digikey") or []:
            name, ep = (d.get("name"), d.get("ep")) if isinstance(d, dict) else (d, None)
            exact = str(name).startswith("=")
            out.append((_flat(name), exact, fam, ep))
    out.sort(key=lambda a: -len(a[0]))
    return out


@lru_cache(maxsize=None)
def _name_patterns():
    """[(Regex, Familie)] für Standardnamen: Trenner zwischen Buchstaben- und
    Zifferngruppen optional; endet der Name auf eine Ziffer, braucht eine angehängte
    Pinzahl den Bindestrich („SOT23-5“, nicht „SOT235“)."""
    out = []
    for fam, e in catalog().items():
        for name in e.get("names") or []:
            groups = re.findall(r"[A-Z]+|[0-9]+", _flat(name))
            core = r"[-\s]?".join(groups)
            sep = "-" if groups[-1].isdigit() else "-?"
            out.append((re.compile(rf"^{core}(?:{sep}(?P<pins>\d+))?$", re.I), fam,
                        len(_flat(name))))
    out.sort(key=lambda a: -a[2])
    return [(rx, fam) for rx, fam, _n in out]


def _finish(fam, pins, body, ep, text):
    """Gehäuse-Dict mit den Vorgaben der Familie (feste Pinzahl, Pad nach Art)."""
    e = catalog().get(fam) or {}
    kind = e.get("leads")
    if kind == "tab":
        pins, ep = None, None                       # Lasche: Zählweise uneinheitlich
    elif pins is None:
        pins = e.get("pins")
    return {"family": fam, "pins": pins, "body": body, "ep": ep, "text": text}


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
    flat = _flat(name)
    for a, exact, fam, ep_impl in _digikey_prefixes():
        if (flat == a) if exact else flat.startswith(a):
            if ep is None:
                ep = ep_impl
            if ep is None and leads(fam) == "leaded":   # Digikey nennt ein Pad mit „-EP“
                ep = False
            return _finish(fam, pins, body, ep, str(text).strip())
    return None


def compile_footprint_rules(rules) -> list:
    """Regeln der Library-Konvention (`footprint_naming.rules`) vorbereiten."""
    out = []
    for r in rules or []:
        if isinstance(r, dict) and r.get("regex"):
            out.append((re.compile(r["regex"], re.I), r))
    return out


def _ep_by(fam, pins, pin_count):
    """Exposed Pad: hat das Library-Teil mehr Pins als das Gehäuse, ist das Pad ein
    eigener Pin; sonst nach der Art (ohne Beinchen: mit Pad, mit Beinchen: ohne)."""
    kind = leads(fam)
    if kind in ("array", "tab"):
        return None
    if pins and pin_count:
        return int(pin_count) > pins
    if kind == "nolead":
        return True
    if kind == "leaded":
        return False
    return None


def from_standard_name(name: str | None, pin_count: int | None = None) -> dict | None:
    """Gehäuse aus einem Standardnamen im Footprint-Namen (Katalog `names`): jedes Token
    (Trenner „_“, Leerzeichen) wird gegen die Standardnamen geprüft; nennen zwei Token
    verschiedene Familien, ist der Name mehrdeutig (None)."""
    if not name:
        return None
    found = {}
    for tok in re.split(r"[_\s]+", str(name).strip()):
        for rx, fam in _name_patterns():
            m = rx.match(tok)
            if m:
                found.setdefault(fam, int(m.group("pins")) if m.group("pins") else None)
                break
    if len(found) != 1:
        return None
    (fam, pins), = found.items()
    pkg = _finish(fam, pins, None, None, name)
    pkg["ep"] = _ep_by(fam, pkg["pins"], pin_count)
    return pkg


def from_footprint(name: str | None, pin_count: int | None, rules) -> dict | None:
    """Gehäuse aus dem Footprint-Namen: zuerst nach den Regeln der Library-Konvention
    (erste passende gewinnt), sonst an einem Standardnamen des Katalogs
    (`from_standard_name`). Benannte Gruppen der Regeln: pins, body (größere Kante),
    bx/by (beide Kanten), body4 („3030“ = 3,0 × 3,0 mm). Exposed Pad über `pin_count`
    (Part-Details-Report) bzw. die Art der Familie (`_ep_by`). None, wenn nichts passt."""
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
        pkg = _finish(fam, pins, body, None, name)
        pkg["ep"] = _ep_by(fam, pkg["pins"], pin_count)
        return pkg
    return from_standard_name(name, pin_count)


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
    """Gleiche Familie, oder eine nennt die andere unter `either` (NOLEAD = QFN/DFN)."""
    if a is None or b is None or a == b:
        return True
    cat = catalog()
    return (b in ((cat.get(a) or {}).get("either") or ())
            or a in ((cat.get(b) or {}).get("either") or ()))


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
