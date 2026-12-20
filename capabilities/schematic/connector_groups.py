"""connector_groups.py - Stecker aus Einzel-Pins (lose einpolige Bauteile -> EIN Stecker).

Manche Libraries legen einen Stecker nicht als Part mit vielen Gattern an, sondern als
viele einpolige Bauteile (z. B. 144 × TESTPAD_1MM0 für die Kontakte eines Randsteckers, je
Bauteil X1 … X144 mit dem einen Pin „.1“). Für die App ist das EIN Stecker. Bestätigte
Gruppen stehen in project.cix (von der App verwaltet):

    connector_groups:
      X1: {members: "X1-X144", sheet: "TOP"}

Nach dem Import benennt `apply` die Mitglieder um: X5 (L1 „X5.1“) in der Gruppe X3 wird
zu X3.3 — Pin = RefDes-Nummer − Basisnummer + 1, Basis = kleinster RefDes der Gruppe.
Die CAD-Bezeichnung bleibt als `refdes_cad` (X5.1) und `refdes_base_cad` (X5) am Bauteil.
Ein Stecker liegt nie auf mehreren Blättern: Mitglieder auf einem anderen Blatt als dem
der Gruppe bleiben unverändert (der Checker meldet sie).

`candidates` schlägt Gruppen vor — aus den Fakten des Imports, ohne Namenswissen:
einpolige Bauteile der Art CONN mit demselben Part-Namen auf EINEM Blatt mit fortlaufender
RefDes-Nummer; jede Lücke trennt. Die Library-Konvention (`single_pin_connector_parts`)
hakt Treffer nur vor — bestätigt wird je Gruppe vom Menschen.
"""
import re

_REF = re.compile(r"^([A-Za-z]+)(\d+)$")


def split_ref(ref):
    """'X12' -> ('X', 12); kein Präfix+Zahl -> None."""
    m = _REF.match(str(ref or ""))
    return (m.group(1), int(m.group(2))) if m else None


def parse_members(spec):
    """'X1-X144, X150' (oder Liste) -> Liste der RefDes in Reihenfolge. Ein Bereich
    braucht dasselbe Präfix an beiden Enden."""
    parts = spec if isinstance(spec, (list, tuple)) else str(spec or "").split(",")
    out = []
    for p in parts:
        p = str(p).strip()
        if not p:
            continue
        if "-" in p:
            a, b = (s.strip() for s in p.split("-", 1))
            sa, sb = split_ref(a), split_ref(b)
            if not sa or not sb or sa[0] != sb[0]:
                raise ValueError(f"Bereich '{p}' nicht lesbar (z.B. X1-X144)")
            lo, hi = sorted((sa[1], sb[1]))
            out += [f"{sa[0]}{k}" for k in range(lo, hi + 1)]
        else:
            if not split_ref(p):
                raise ValueError(f"RefDes '{p}' nicht lesbar")
            out.append(p)
    return list(dict.fromkeys(out))


def format_members(refs):
    """Liste -> kompakte Bereichsangabe ('X1-X3, X7')."""
    by = sorted((split_ref(r) for r in refs if split_ref(r)), key=lambda t: (t[0], t[1]))
    out, i = [], 0
    while i < len(by):
        j = i
        while j + 1 < len(by) and by[j + 1][0] == by[i][0] and by[j + 1][1] == by[j][1] + 1:
            j += 1
        a, b = by[i], by[j]
        out.append(f"{a[0]}{a[1]}" if i == j else f"{a[0]}{a[1]}-{b[0]}{b[1]}")
        i = j + 1
    return ", ".join(out)


def pin_of(base, member):
    """Pinnummer eines Mitglieds: RefDes-Nummer − Basisnummer + 1."""
    return split_ref(member)[1] - split_ref(base)[1] + 1


# ---------------------------------------------------------------- Fakten aus L1
def single_pin_items(sheets):
    """Einpolige Stecker-Bauteile aller Blätter: [{ref (CAD-Bauteil), refdes (im L1),
    refdes_cad (L1-Name vor der Gruppe), sep (Stecker-Pin-Trennzeichen), part, sheet,
    grouped (schon umbenannt)}]. Ein Bauteil mit mehreren Gattern/Pins zählt nicht."""
    acc = {}
    for label, l1 in (sheets or {}).items():
        for c in l1.get("components") or []:
            if c.get("kind") != "CONN":
                continue
            ref = c.get("refdes_base_cad") or c.get("refdes_base") or c["refdes"]
            e = acc.setdefault(ref, {"ref": ref, "refdes": c["refdes"], "part": c.get("part"),
                                     "refdes_cad": c.get("refdes_cad") or c["refdes"],
                                     "sep": _sep(l1), "sheet": label, "n_pins": 0,
                                     "grouped": "refdes_cad" in c, "sheets": set()})
            e["n_pins"] += len(c.get("pins") or [])
            e["sheets"].add(label)
    return [{k: v for k, v in e.items() if k != "sheets"}
            for e in acc.values() if e["n_pins"] == 1 and len(e["sheets"]) == 1]


def candidates(items, is_preferred=None, groups=None):
    """Vorschläge aus einpoligen Stecker-Bauteilen (`single_pin_items` oder die Probe des
    Assistenten: {ref, part, sheet}). Rückgabe [{base, members [RefDes], sheet, part,
    preselected}] — fortlaufende Läufe ab 2 Mitgliedern, natürlich sortiert. Bereits
    bestätigte Gruppen (`groups`) erscheinen mit ihren Mitgliedern und vorab angehakt."""
    taken = {}
    for base, g in (groups or {}).items():
        for m in parse_members((g or {}).get("members")):
            taken[m] = base
    runs = {}
    for it in items or []:
        s = split_ref(it["ref"])
        if not s or it["ref"] in taken:
            continue
        runs.setdefault((it["sheet"], it.get("part"), s[0]), []).append(s[1])
    out = []
    for (sheet, part, prefix), nums in runs.items():
        nums = sorted(set(nums))
        i = 0
        while i < len(nums):
            j = i
            while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
                j += 1
            if j > i:
                members = [f"{prefix}{k}" for k in nums[i:j + 1]]
                out.append({"base": members[0], "members": members, "sheet": sheet,
                            "part": part, "confirmed": False,
                            "preselected": bool(is_preferred and is_preferred(part))})
            i = j + 1
    by_ref = {it["ref"]: it for it in items or []}
    for base, g in (groups or {}).items():
        members = parse_members((g or {}).get("members"))
        out.append({"base": base, "members": members, "sheet": (g or {}).get("sheet"),
                    "part": (by_ref.get(base) or {}).get("part"), "confirmed": True,
                    "preselected": True})
    from refsort import refdes_key
    return sorted(out, key=lambda c: (refdes_key(c["sheet"] or ""), refdes_key(c["base"])))


# ---------------------------------------------------------------- Anwenden
def _sep(l1):
    return ((l1.get("naming") or {}).get("conn_pin_sep")) or "."


def new_refdes(l1, base, member):
    return f"{base}{_sep(l1)}{pin_of(base, member)}"


def apply(sheets, groups):
    """Bestätigte Gruppen auf die Blatt-L1 anwenden (idempotent: schon umbenannte Bauteile
    bleiben). Rückgabe {alter RefDes: neuer RefDes}."""
    mapping = {}
    for base, g in (groups or {}).items():
        g = g or {}
        try:
            members = set(parse_members(g.get("members")))
        except ValueError:
            continue
        sheet = g.get("sheet")
        if not split_ref(base):
            continue
        for label, l1 in (sheets or {}).items():
            if sheet and label != sheet:
                continue
            ren = {}
            counts = {}
            for c in l1.get("components") or []:
                counts[c.get("refdes_base")] = counts.get(c.get("refdes_base"), 0) + len(c.get("pins") or [])
            for c in l1.get("components") or []:
                cad = c.get("refdes_base")
                if ("refdes_cad" in c or cad not in members or c.get("kind") != "CONN"
                        or counts.get(cad) != 1):
                    continue
                pin = str(pin_of(base, cad))
                old_ref, old_pin = c["refdes"], str(c["pins"][0]["pin"])
                c["refdes_cad"], c["refdes_base_cad"] = old_ref, cad
                c["refdes"], c["refdes_base"] = new_refdes(l1, base, cad), base
                c["pins"][0]["pin"] = pin
                c["pins"][0]["pin_name"] = pin
                ren[(old_ref, old_pin)] = (c["refdes"], pin)
                mapping[old_ref] = c["refdes"]
            if not ren:
                continue
            for n in l1.get("nets") or []:
                for nd in n.get("nodes") or []:
                    hit = ren.get((nd.get("refdes"), str(nd.get("pin"))))
                    if hit:
                        nd["refdes"], nd["pin"] = hit
                        if "pin_name" in nd:
                            nd["pin_name"] = hit[1]
            for z in l1.get("zero_wire_pin_connections") or []:
                hit = ren.get((z.get("refdes"), str(z.get("pin"))))
                if hit:
                    z["refdes"], z["pin"] = hit
                    z["pin_name"] = hit[1]
    return mapping


def target_refdes(items, groups):
    """Je Bauteil der Name, den es mit `groups` im L1 trägt: {ref: refdes} (ohne Gruppe
    der CAD-Name). Grundlage, um Verweise beim Bestätigen/Aufheben umzuschreiben."""
    out = {it["ref"]: it["refdes_cad"] for it in items or []}
    by_ref = {it["ref"]: it for it in items or []}
    for base, g in (groups or {}).items():
        g = g or {}
        try:
            members = parse_members(g.get("members"))
        except ValueError:
            continue
        for m in members:
            it = by_ref.get(m)
            if it and (not g.get("sheet") or it["sheet"] == g.get("sheet")):
                out[m] = f"{base}{it['sep']}{pin_of(base, m)}"
    return out


def fingerprint(groups):
    """Stabile Darstellung der Gruppen für den Build-Stempel (Neu-Import bei Änderung)."""
    return sorted([str(b), str((g or {}).get("members")), str((g or {}).get("sheet"))]
                  for b, g in (groups or {}).items())
