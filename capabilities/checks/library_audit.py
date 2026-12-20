"""library_audit.py - Stammdaten der Library-Teile prüfen, auch ohne Schaltplan.

Grundlage ist der Stand der Library in der Bauteil-DB (`library_parts`, aus den
Library-Dateien über „Library neu laden“): Name, Partition (.pal), Artikelnummer, Value,
Footprint, Beschreibung. Jede Regel ist eine reine Funktion über diese Datensätze.
Dieselben Regeln nutzt `library_check` im Projekt, dort beschränkt auf die verwendeten
Teile und mit RefDes.

Regeln (Kennung = `rule` des Befunds):
  NAME_CONVENTION   Bauteilname verstößt gegen die Namensregeln der Konvention
                    (`part_name_forbidden`, z. B. Leerzeichen).
  ARTICLE_SHARED    Eine Artikelnummer steht an Teilen, die erkennbar verschieden sind
                    (anderer Name): falscher Artikel in BOM und Bestellung, oder eine
                    gewollte Variante, die zu prüfen ist.
  PART_DUPLICATE    Eine Artikelnummer an gleichnamigen Teilen (bis auf Schreibweise
                    oder einen Zusatz): dasselbe Teil mehrfach in der Library.
  VALUE_MISMATCH    Attribut „Value“ nennt einen anderen Wert als der Bauteilname
                    (Widerstand, Kondensator, Spule; Wert über die RKM-Schreibweise).
  PACKAGE_NAME      Gehäuse im Bauteilnamen (Standardname, z. B. QFN100) und Gehäuse des
                    Footprints (Namensregeln `footprint_naming` der Konvention) sind
                    verschiedene Familien oder Pinzahlen (Exposed Pad toleriert).
  CONTRADICTION     Widerspruch zwischen Name/Beschreibung/Partition und Footprint nach
                    den Regeln der Konvention (`library_audit.contradictions`, z. B.
                    Stiftleiste mit Buchsenleisten-Footprint).
  FOOTPRINT_HOLE    Befestigungsbohrung im Footprint mit dem Pad-Stil eines Anschlusses:
                    vermutlich ein Anschluss, der als Bohrung ohne Netz angelegt ist
                    (wird dann womöglich nicht durchkontaktiert). Braucht die Footprints
                    der Library (capabilities/layout/pulsonix_pfl.py).
  WINDING           Wicklungen im Symbol (Verbindungen zwischen zwei Pins, über die
                    Gate-Tabelle auf die Footprint-Pins umgesetzt) ≠ Wicklungen im
                    Factsheet (`windings:`, aus dem Datenblatt). Braucht die Symbole der
                    Library (capabilities/schematic/pulsonix_ssl.py).
  PINNING           Pin-Namen der Footprint-Pins (Logic Name der Gate-Tabelle) gegen das
                    Bonding im Factsheet: ein Name sitzt im Datenblatt an einem anderen
                    Pin (vertauscht). Nur anders benannt -> PIN_NAMES.
  POLARITY_MIXED    Gepolte Zweipole (Logic Names A/K) auf demselben Footprint legen die
                    Kathode an verschiedene Pads: die Kathodenmarkierung im
                    Bestückungsdruck passt nur zu einer Seite.
  CATHODE_PAD       Kathode eines gepolten Zweipols nicht an Pad 1 (IPC-7351: Pin 1 =
                    Kathode): eine Pin-1-Markierung im Bestückungsdruck läge an der Anode
                    und widerspricht dem Kathodenstrich.
  PIN_NAMES         Pin-Namen weichen vom Factsheet ab, ohne zuzuordnen zu sein.

Fehlende Artikelnummern werden bewusst nicht gemeldet (Platzhalter, Mechanik).

Schweregrad (`priority`) hängt nur an der Regel, nicht an der Verwendung:
  hoch     Fehler am Bauteil selbst (Wicklungen, Pinning, Polarität).
  mittel   kann zu falscher Bestückung führen (Gehäuse, Widerspruch zum Footprint).
  niedrig  Unstimmigkeit ohne unmittelbare Folge (Value, Artikelnummer, Dublette, Name).
Reihenfolge (`order_key`): Namenskonvention ganz am Ende; davor zuerst die Teile des
ersten Projekts der Projektliste, dann der weiteren Projekte, dann die unbenutzten; darin
nach Schweregrad und Regel (Reihenfolge von RULES).
Teile in den Partitionen `library_audit.skip_partitions` der Konvention (Platzhalter,
ungültige Teile) werden nur geprüft, wenn ein Projekt sie verwendet. Teile in
`library_audit.staging_partitions` (Austausch-Library zum Anlegen neuer Teile) zählen
nicht für Artikelnummer und Dubletten: dort steht ein Teil absichtlich ein zweites Mal.
"""
import math
import re

import check_paths  # noqa: F401  (Suchpfad capabilities/schematic)
from build_l1_edif import value_of
from rkm import parse_rkm

import packages
import pinning

PRIORITIES = ("hoch", "mittel", "niedrig")

# Regel -> (Schweregrad, Kurztitel, was zu tun ist); die Reihenfolge ist die Sortierung
RULES = {
    "PINNING": ("hoch", "Pinning ≠ Datenblatt", "Pin-Zuordnung nach Datenblatt korrigieren."),
    "POLARITY_MIXED": ("hoch", "Polarität uneinheitlich",
                       "Kathode bei allen Teilen des Footprints an dasselbe Pad legen."),
    "WINDING": ("hoch", "Wicklungen ≠ Datenblatt", "Pin-Zuordnung nach Datenblatt korrigieren."),
    "PACKAGE_NAME": ("mittel", "Gehäuse Name ≠ Footprint", "Footprint oder Name korrigieren."),
    "CONTRADICTION": ("mittel", "Widerspruch zum Footprint", "Footprint oder Bauteil korrigieren."),
    "CATHODE_PAD": ("mittel", "Kathode nicht an Pad 1",
                    "Kathode an Pad 1 legen oder Bestückungsdruck prüfen."),
    "FOOTPRINT_HOLE": ("mittel", "Anschluss als Bohrung",
                       "Als Pad anlegen oder als Befestigung bestätigen."),
    "PIN_NAMES": ("niedrig", "Pin-Namen ≠ Datenblatt", "Pin-Namen im Symbol prüfen."),
    "VALUE_MISMATCH": ("niedrig", "Value ≠ Bauteilname", "Value angleichen."),
    "ARTICLE_SHARED": ("niedrig", "Artikelnummer mehrfach", "Artikelnummer richtigstellen."),
    "PART_DUPLICATE": ("niedrig", "Dublette", "Dubletten zusammenführen."),
    "NAME_CONVENTION": ("niedrig", "Namenskonvention", "Umbenennen, Schaltpläne nachziehen."),
}
_RULE_RANK = {r: i for i, r in enumerate(RULES)}

_UNIT = {"R": "Ω", "C": "F", "L": "H"}


def _norm(name):
    return re.sub(r"\s+", "", (name or "")).casefold()


def _has_article(a):
    return bool(a and re.search(r"\d", a))


def order_key(rule, priority, projects, project_order, partition="", part_name=""):
    """Sortierschlüssel eines Befunds (auch für die Zeilen der Übergabeliste):
    Namenskonvention zuletzt, dann Projektgruppe (erstes Projekt der Liste zuerst,
    unbenutzte Teile danach), Schweregrad, Regel, Partition, Name. Unbekannte Regeln
    (von Hand eingetragen) stehen in ihrer Gruppe vorn."""
    order = list(project_order or [])
    ranks = [order.index(p) for p in projects or () if p in order]
    group = min(ranks) if ranks else len(order)
    prio = PRIORITIES.index(priority) if priority in PRIORITIES else len(PRIORITIES)
    return (rule == "NAME_CONVENTION", group, prio, _RULE_RANK.get(rule, -1),
            partition or "", part_name or "")


def _value_si(text, unit):
    """Erster Wert mit passender Einheit in einem Value-Text ('30K 0,5%', 'MKS2 3uF30')."""
    for tok in re.split(r"[\s_/]+", text or ""):
        si, u = parse_rkm(tok)
        if si is not None and u == unit:
            return si
    return None


def _kind(conv, rec):
    stem = rec.get("name_stem")
    return conv.kind_of(f"{stem}1", rec["part_name"]) if stem and conv is not None else None


def rule_value(conv, rec):
    kind = _kind(conv, rec)
    unit = _UNIT.get(kind)
    if not unit or not rec.get("value_raw"):
        return None
    _, name_si, _ = value_of(rec["part_name"], kind)
    val_si = _value_si(rec["value_raw"], unit)
    if name_si is None or val_si is None:
        return None
    if abs(name_si - val_si) <= 1e-9 * max(abs(name_si), abs(val_si)):
        return None
    return f"Value „{rec['value_raw']}“ ≠ Wert im Namen."


def rule_package(conv, rec, rules):
    """Gehäuse laut Bauteilname gegen Gehäuse laut Footprint (beide nur, wenn lesbar)."""
    name = packages.from_standard_name(rec["part_name"], rec.get("pin_count"))
    fp = packages.from_footprint(rec.get("footprint"), rec.get("pin_count"), rules)
    if not name or not fp:
        return None
    pa, pb = name.get("pins"), fp.get("pins")
    if not packages.family_compatible(name["family"], fp["family"]):
        mine, theirs = name["family"], fp["family"]
    elif pa and pb and min(pa, pb) >= 4 and abs(pa - pb) > 1:   # ±1: Exposed Pad
        mine, theirs = f"{pa} Pins", f"{pb} Pins"
    else:
        return None
    return f"Name {mine}, Footprint {rec['footprint']} {theirs}."


def rule_name(conv, rec):
    broken = conv.part_name_violations(rec["part_name"]) if conv is not None else []
    return f"Bauteilname enthält {', '.join(broken)}." if broken else None


def rule_contradictions(conv, rec):
    """Regeln der Konvention: {what, part (Regex auf Name, Beschreibung, Partition),
    footprint (Regex auf den Footprint)}; beide treffen = Widerspruch."""
    out = []
    for r in _contradictions(conv):
        subject = " | ".join(filter(None, (rec["part_name"], rec.get("description"),
                                           rec.get("partition"))))
        if r["part"].search(subject) and r["footprint"].search(rec.get("footprint") or ""):
            out.append(f"{r['what']} {rec['footprint']}.")
    return out


def _mm(v):
    return f"{v:.2f}".replace(".", ",")


def rule_footprint_holes(rec, footprints):
    """Befestigungsbohrungen mit dem Pad-Stil eines Pads im Footprint des Teils -> Text
    oder None. footprints = {Footprint-Name: {pads, holes}} (pulsonix_pfl)."""
    fp = (footprints or {}).get(rec.get("footprint") or "")
    if not fp or not fp.get("holes"):
        return None
    hits = []
    for h in fp["holes"]:
        same = [p for p in fp.get("pads", []) if p["style"] == h["style"]]
        if same:
            near = min(same, key=lambda p: math.hypot(p["x"] - h["x"], p["y"] - h["y"]))
            hits.append((near["name"], math.hypot(near["x"] - h["x"], near["y"] - h["y"])))
    if not hits:
        return None
    where = ", ".join(f"{_mm(dist)} mm neben Pad {name}" for name, dist in hits[:4])
    more = " …" if len(hits) > 4 else ""
    n = len(hits)
    return (f"Footprint {rec['footprint']}: {n} Bohrung{'en' if n > 1 else ''} im Pad-Stil "
            f"({where}{more}), ohne Netz.")


def _coil_text(coils):
    return ", ".join("–".join(c) for c in coils)


def symbol_coils(rec, symbols):
    """Wicklungen des Teils laut Symbol, umgesetzt auf Footprint-Pins: [[Pin, Pin] …]
    oder None (Symbol ohne eindeutige Wicklungen, Pin mit mehreren Pads). rec["pins"] =
    Gate-Tabelle [Gate, Symbol, Symbol-Pin, Footprint-Pin(s), Logic Name]."""
    by_gate = {}
    for gate, sym, sym_pin, pads, _logic in rec.get("pins") or ():
        by_gate.setdefault((gate, sym), {})[str(sym_pin)] = str(pads or "").strip()
    out = []
    for (_gate, sym), pin_pads in by_gate.items():
        w = ((symbols or {}).get(sym) or {}).get("windings")
        if not w:
            continue
        for a, b in w:
            pa, pb = pin_pads.get(a, ""), pin_pads.get(b, "")
            if not pa or not pb or "," in pa + pb:
                return None
            out.append(sorted((pa, pb), key=_pin_key))
    return sorted(out, key=lambda c: [_pin_key(p) for p in c]) or None


def _pin_key(p):
    return (0, int(p), "") if p.isdigit() else (1, 0, p)


def rule_windings(rec, symbols, specs):
    """Wicklungen laut Symbol ≠ laut Factsheet -> Text oder None. specs = {Bauteilname:
    {label, coils: [[Pin, Pin] …]}} (Factsheet `windings:` des Teils)."""
    spec = (specs or {}).get(rec["part_name"])
    if not spec or not spec.get("coils"):
        return None
    ist = symbol_coils(rec, symbols)
    if ist is None:
        return None
    soll = sorted((sorted(map(str, c), key=_pin_key) for c in spec["coils"]),
                  key=lambda c: [_pin_key(p) for p in c])
    if {frozenset(c) for c in ist} == {frozenset(c) for c in soll}:
        return None
    syms = sorted({sym for _g, sym, *_ in rec.get("pins") or ()
                   if ((symbols or {}).get(sym) or {}).get("windings")})
    return (f"Symbol {', '.join(syms)}: {_coil_text(ist)}, Datenblatt: {_coil_text(soll)}.")


def pad_names(rec):
    """{Footprint-Pin: Logic Name} aus der Gate-Tabelle (ein Symbol-Pin an mehreren Pads
    gibt jedem Pad seinen Namen)."""
    out = {}
    for _g, _sym, _sp, pads, logic in rec.get("pins") or ():
        if not str(logic or "").strip():
            continue
        for pad in str(pads or "").split(","):
            if pad.strip():
                out.setdefault(pad.strip(), str(logic).strip())
    return out


def rule_pinning(rec, bondings):
    """Pin-Namen der Footprint-Pins gegen das Bonding im Factsheet -> (PINNING-Text,
    PIN_NAMES-Text), je None. bondings = {Bauteilname: {label, pins: {Pin: Namen}}}."""
    b = (bondings or {}).get(rec["part_name"])
    if not b:
        return None, None
    ours = pad_names(rec)
    theirs = {str(k): v for k, v in (b.get("pins") or {}).items() if str(k).upper() != "EP"}
    if len(ours) < 2 or len(theirs) < 2:
        return None, None
    cmp = pinning.compare(ours, theirs)
    short = lambda n: str(n).split("/")[0]
    if cmp["swapped"]:
        return pinning.swap_text(cmp["swapped"], lambda t: f"Pin {t}") + ".", None
    if cmp["differ"]:
        bits = [f"Pin {t} {a}, Datenblatt {short(x)}" for t, a, x in cmp["differ"][:6]]
        return None, "; ".join(bits) + (" …" if len(cmp["differ"]) > 6 else "") + "."
    return None, None


def cathode_pad(rec):
    """Pad der Kathode eines gepolten Zweipols (Footprint mit zwei Pads, Logic Names A und
    K) oder None."""
    names = pad_names(rec)
    if (len(rec.get("pins") or ()) != 2 or str(rec.get("pin_count") or "2") != "2"
            or sorted(n.upper() for n in names.values()) != ["A", "K"]):
        return None
    return next(p for p, n in names.items() if n.upper() == "K")


def polarity_groups(records):
    """{Footprint: {Kathoden-Pad: [Bauteilname …]}} der gepolten Zweipole."""
    out = {}
    for rec in records:
        k = cathode_pad(rec)
        if k and rec.get("footprint"):
            out.setdefault(rec["footprint"], {}).setdefault(k, []).append(rec["part_name"])
    return out


def rule_polarity(rec, groups):
    """-> (POLARITY_MIXED-Text, CATHODE_PAD-Text), je None."""
    k = cathode_pad(rec)
    if not k:
        return None, None
    fp = rec.get("footprint")
    by_pad = (groups or {}).get(fp) or {}
    mine = len(by_pad.get(k, ()))
    others = {p: n for p, n in by_pad.items() if p != k}
    if others and mine <= max(len(n) for n in others.values()):
        bits = []
        for p, names in sorted(others.items()):
            ex = ", ".join(f"„{n}“" for n in sorted(names)[:3]) + (" …" if len(names) > 3 else "")
            bits.append(f"bei {ex} an Pad {p}")
        return f"Footprint {fp}: Kathode an Pad {k}, " + "; ".join(bits) + ".", None
    if k != "1":
        return None, f"Footprint {fp}: Kathode an Pad {k}."
    return None, None


def _audit_conf(conv):
    return (getattr(conv, "library_audit", None) or {}) if conv is not None else {}


def _contradictions(conv):
    out = []
    for r in _audit_conf(conv).get("contradictions") or []:
        if isinstance(r, dict) and r.get("part") and r.get("footprint"):
            out.append({"what": r.get("what") or "Widerspruch",
                        "part": re.compile(r["part"], re.I),
                        "footprint": re.compile(r["footprint"], re.I)})
    return out


def _article_groups(records):
    """{Artikelnummer: [Datensätze]} für Nummern an mehr als einem Teil."""
    by = {}
    for r in records:
        if _has_article(r.get("article_no")):
            by.setdefault(r["article_no"].strip(), []).append(r)
    return {a: rs for a, rs in by.items() if len({_norm(r["part_name"]) for r in rs}) > 1
            or len(rs) > 1}


def _same_part(a, b):
    """Dasselbe Teil: Namen gleich bis auf Groß-/Kleinschreibung und Leerzeichen, oder
    der eine Name ist im anderen enthalten (angehängte Nummer, Zusatz)."""
    na, nb = _norm(a["part_name"]), _norm(b["part_name"])
    return na == nb or na in nb or nb in na


def _finding(rule, rec, msg, projects, others=()):
    return {"rule": rule, "title": RULES[rule][1], "todo": RULES[rule][2],
            "priority": RULES[rule][0],
            "part_name": rec["part_name"], "partition": rec.get("partition"),
            "article_no": rec.get("article_no"), "projects": sorted(projects),
            "msg": msg, "others": list(others)}


def audit(records, conv=None, usage=None, project_order=None, footprints=None, symbols=None,
          windings=None, bondings=None):
    """Befunde über alle Library-Datensätze (Dicts wie `library_parts`). usage =
    {Bauteilname casefold: {Projekt …}} für Spalte Projekt und Reihenfolge;
    project_order = Projektnamen in der gewünschten Reihenfolge (sonst alphabetisch);
    footprints = {Footprint-Name: {pads, holes}} für die Footprint-Regeln, symbols =
    {Symbolname: {windings}} und windings = {Bauteilname: {label, coils}} (Factsheet) für
    die Wicklungsregel, bondings = {Bauteilname: {label, pins}} (Factsheet) für die
    Pinning-Regel (ohne: keine).
    Rückgabe: Liste von Befund-Dicts (rule, title, todo, priority, part_name,
    partition, article_no, projects, msg, others), sortiert nach `order_key`."""
    usage = usage or {}
    skip = set(_audit_conf(conv).get("skip_partitions") or [])
    staging = set(_audit_conf(conv).get("staging_partitions") or [])

    def projects_of(rec):
        return set(usage.get(rec["part_name"].casefold(), ()))

    active = [r for r in records if r.get("partition") not in skip or projects_of(r)]
    fp_rules = packages.compile_footprint_rules(conv.footprint_rules()) if conv else []
    groups = polarity_groups(active)
    out = []
    for rec in active:
        pj = projects_of(rec)
        swapped, names = rule_pinning(rec, bondings)
        mixed, pad = rule_polarity(rec, groups)
        for rule, msg in (("NAME_CONVENTION", rule_name(conv, rec)),
                          ("VALUE_MISMATCH", rule_value(conv, rec)),
                          ("PACKAGE_NAME", rule_package(conv, rec, fp_rules)),
                          ("FOOTPRINT_HOLE", rule_footprint_holes(rec, footprints)),
                          ("WINDING", rule_windings(rec, symbols, windings)),
                          ("PINNING", swapped), ("PIN_NAMES", names),
                          ("POLARITY_MIXED", mixed), ("CATHODE_PAD", pad)):
            if msg:
                out.append(_finding(rule, rec, msg, pj))
        for msg in rule_contradictions(conv, rec):
            out.append(_finding("CONTRADICTION", rec, msg, pj))

    for article, recs in _article_groups([r for r in active
                                          if r.get("partition") not in staging]).items():
        for rec in recs:
            others = [o for o in recs if o is not rec]
            alike = [o for o in others if _same_part(rec, o)]
            unlike = [o for o in others if not _same_part(rec, o)]
            pj = projects_of(rec)
            if unlike:
                names = ", ".join(f"„{o['part_name']}“ ({o.get('partition')})" for o in unlike)
                out.append(_finding("ARTICLE_SHARED", rec,
                                    f"Auch an {names}.", pj,
                                    [o["part_name"] for o in unlike]))
            if alike:
                names = ", ".join(f"„{o['part_name']}“ ({o.get('partition')})" for o in alike)
                out.append(_finding("PART_DUPLICATE", rec,
                                    f"Gleich wie {names}.", pj,
                                    [o["part_name"] for o in alike]))
    order = project_order or sorted({p for ps in usage.values() for p in ps})
    out.sort(key=lambda f: order_key(f["rule"], f["priority"], f["projects"], order,
                                     f["partition"], f["part_name"]))
    return out


def for_part(findings, part_name):
    """Befunde eines Teils (Abgleich ohne Groß-/Kleinschreibung)."""
    key = part_name.casefold()
    return [f for f in findings if f["part_name"].casefold() == key]
