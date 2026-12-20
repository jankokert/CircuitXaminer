"""
package_check.py - Gehäuse des Bauteils gegen den Footprint der Library.

Der Footprint (Part-Details-Report der Library, `library_parts.footprint` und
`pin_count`) muss zum bestellten Gehäuse passen. Zwei Bezugsquellen, beste zuerst:
  1. der Bestellschlüssel: das Factsheet erkennt die Teilenummer, die Herstellerdatei
     bzw. das Factsheet nennt je Code die Kennwerte (`specs`: TI DCK = SC70, ADI CP =
     LFCSP, ST A = 169 Balls …);
  2. das Gehäuse der in der Bauteil-DB verknüpften MPN (Digikey-Text, z.B.
     „32-LFCSP (5x5)“) — für alle ICs, auch ohne Factsheet. Für jedes Merkmal, das der
     Bestellschlüssel schon nennt, zählt er; Digikey füllt nur Lücken.

Verglichen werden Familie, Pinzahl, Körpergröße und Exposed Pad, und nur, was beide
Seiten nennen (packages.compare). Schwere: andere Familie oder Pinzahl = WARNUNG (das
Bauteil passt nicht auf die Platine), Größe oder Exposed Pad = HINWEIS (aus dem Namen
gelesen, also unsicherer). Bei Digikey kann statt des Footprints auch die Verknüpfung in
der Bauteil-DB falsch sein (eine Variante mit anderem Gehäuse) — die Meldung nennt beides.
Passt alles Verglichene, gibt es eine Bestätigung (OK). Ohne lesbaren Footprint oder ohne
Bezugsangabe: kein Befund (kein Rateschluss).
"""
from findings import make_finding

import packages

CHECKER = "package_check"
SEVERE = {"family", "pins"}                     # Bauteil passt mechanisch nicht


def _desc(spec):
    bits = []
    if spec.get("family"):
        bits.append(spec["family"])
    if spec.get("pins"):
        bits.append(f"{spec['pins']} Pins")
    if spec.get("body"):
        bits.append(packages.fmt_body(spec["body"]))
    if spec.get("ep") is not None:
        bits.append("mit Exposed Pad" if spec["ep"] else "ohne Exposed Pad")
    return ", ".join(bits)


def check(items):
    """items: [{refdes, sheet, footprint_name, footprint: Gehäuse|None,
    sources: [(Quelle, Beschreibung, Gehäuse, Hinweis)]}] — Quelle „Bestellschlüssel“ vor
    „Digikey“. Rückgabe {"findings": [...]}."""
    out = []
    for it in items:
        fp = it.get("footprint")
        srcs = [s for s in it.get("sources") or [] if s[2]]
        if not fp or not srcs:
            continue
        rd, name = it["refdes"], it["footprint_name"]
        covered, diffs, compared, used = set(), [], set(), []
        for label, desc, spec, advice in srcs:
            part = {k: v for k, v in spec.items() if k not in covered}
            fields = packages.compared_fields(fp, part)
            if not fields:
                continue
            used.append((label, desc, advice))
            compared |= set(fields)
            for field, text in packages.compare(fp, part):
                diffs.append((field, text, label, desc, advice))
            covered |= {k for k in ("family", "pins", "body", "ep") if spec.get(k) is not None}
        if not compared:
            continue
        sheet = it.get("sheet")
        if diffs:
            level = "WARNUNG" if any(d[0] in SEVERE for d in diffs) else "HINWEIS"
            by_src = {}
            for field, text, label, desc, advice in diffs:
                by_src.setdefault((label, desc, advice), []).append(text)
            parts = [f"laut {label} ({desc}): {'; '.join(t)}" for (label, desc, _a), t in by_src.items()]
            advice = " ".join(dict.fromkeys(a for (_l, _d, a) in by_src if a))
            out.append(make_finding(
                CHECKER, level,
                f"Footprint {name} ({_desc(fp)}) passt nicht zum Gehäuse — "
                + " · ".join(parts) + ". " + advice,
                confidence="hoch" if all(l == "Bestellschlüssel" for (l, _d, _a) in by_src) else "mittel",
                main_ref=rd, refs=[rd], sheet=sheet, tag="PACKAGE_MISMATCH"))
        else:
            src = " und ".join(f"{label} ({desc})" for label, desc, _a in used)
            out.append(make_finding(
                CHECKER, "OK",
                f"Footprint {name} passt zum Gehäuse laut {src} — "
                f"{', '.join(_FIELD[f] for f in ('family', 'pins', 'body', 'ep') if f in compared)} "
                f"verglichen.",
                confidence="hoch", main_ref=rd, refs=[rd], sheet=sheet, tag="PACKAGE_OK"))
    return {"findings": out}


_FIELD = {"family": "Familie", "pins": "Pinzahl", "body": "Größe", "ep": "Exposed Pad"}
