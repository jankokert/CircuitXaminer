"""
bom.py - Stückliste (Bill of Materials) aus den Bauteilen eines Schaltplans.

Reine Funktionen, ohne Qt und ohne Dateizugriff außer dem Katalog: der Aufrufer gibt
die L1-Bauteile aller Blätter, einen Auflöser Bauteil -> Bauteil-DB und die
Konfiguration (Block `bom:` aus project.cix) hinein und bekommt die Spalten und Zeilen
zurück. Das Schreiben in die Excel-Vorlage macht `bom_xlsx.py`.

Katalog: knowledge/bom/bom_columns.yaml (Spalten, Kennwert-Zuordnung je Gruppe).
Allgemeines Wissen — Kundenspezifisches (eigene Attribut-Spalten) steht
in project.cix.

Woher die Werte kommen:
  - Bauteil-DB über den Auflöser (`partmap.PartIndex.resolve`): MPN, Hersteller,
    Gehäuse, Kennwerte (`params`).
  - Generische Bauteile (kein MPN, Kennwerte im Bibliotheksnamen, z.B.
    R_49R9_1206_0.1%): Kennwerte aus dem Namen, MPN und Hersteller "-" —
    es wird keine MPN geraten.
  - Schaltplan: RefDes, Wert, Kunden-Teilenummer (`article_no`), Attribute, Bestückung
    je Variante.
"""
from refsort import compress_refs, refdes_key, sort_refs
import yamlio

MODES = ("sum", "single", "calc")      # Summen-, Einzelstückliste, Kalkulation
CALC = "calc"                          # Kalkulation: Zeilen je MPN, Preise (bom_cost.py)
SORTS = ("refdes", "description")      # Zeilen nach Ref. Designator bzw. Library-Referenz (Bibliotheksteil)
NONE_MARK = "-"                        # bewusst kein Wert (generisches Bauteil ohne MPN)

DEFAULTS = {"mode": "sum", "include_dnp": False, "variant": None, "sort": "refdes",
            "flag_articles": False,      # Artikelnummer mit Problem rot hinterlegen
            "designators_per_line": 10,  # Bezeichner je Zeile, danach Umbruch (0 = nie)
            "designator_ranges": False,  # Bezeichner in Folge als Bereich (C1-C4)
            "freeze_header": False,      # Kopfzeile der Tabelle in Excel fixieren
            "exclude": [],               # RefDes oder Bibliotheksteile, die nicht in die Liste
            "standard_free": False,      # Standardbauteile (Stiftleiste THT RM 2,54) ohne HTN
            "columns": None,
            "calculation": None}         # Einstellungen der Kalkulation (CALC_DEFAULTS)

# Kalkulation (Block `bom: calculation:`): eigene Spaltenauswahl und Ausgabedatei, damit
# sie die Stückliste nicht verstellt bzw. überschreibt.
CALC_DEFAULTS = {"quantity": 1000,            # Zielstückzahl (Platinen)
                 "suppliers": ["digikey"],    # Lieferanten (price_sources.SUPPLIERS)
                 "breaks": [1, 10, 100, 1000],  # Losgrößen der Staffelspalten
                 "generic_alternatives": True,  # generische Bauteile über Herstellerteile bepreisen
                 "flat_prices": False,        # Pauschalpreis für generische Bauteile ohne Preis
                 "columns": None,
                 "output": None}

# Einheit des Bauteilwerts je Gruppe (ein Ferrit der Art L trägt Ohm, kein Henry)
VALUE_UNIT = {"resistor": "Ω", "capacitor": "F", "inductor": "H"}

_PREFIXES = (("G", 1e9), ("M", 1e6), ("k", 1e3), ("", 1.0),
             ("m", 1e-3), ("µ", 1e-6), ("n", 1e-9), ("p", 1e-12))
# Einheiten aus der Feldbibliothek, die schon einen Vorsatz tragen -> Faktor zur SI-Einheit
_UNIT_BASE = {"uF": ("F", 1e-6), "nF": ("F", 1e-9), "pF": ("F", 1e-12),
              "uH": ("H", 1e-6), "nH": ("H", 1e-9), "mA": ("A", 1e-3), "uA": ("A", 1e-6),
              "mW": ("W", 1e-3), "mV": ("V", 1e-3), "kV": ("V", 1e3), "mOhm": ("Ω", 1e-3),
              "Ohm": ("Ω", 1.0), "ohm": ("Ω", 1.0), "kOhm": ("Ω", 1e3)}


def load_catalog(path, overlay=None):
    """Katalog lesen: {columns, ratings, exclude_kinds, titles}. `overlay` (optional, z.B.
    privates Branding): ersetzt je Spalte die genannten Felder (header …), ergänzt neue
    Spalten am Ende und ersetzt `titles`/`generic_note`."""
    cat = yamlio.load(path) or {}
    extra = yamlio.load(overlay) if overlay else None
    if extra:
        cols = cat.setdefault("columns", {})
        for key, col in (extra.get("columns") or {}).items():
            cols[key] = {**cols.get(key, {}), **col}
        cat["titles"] = {**(cat.get("titles") or {}), **(extra.get("titles") or {})}
        if "generic_note" in extra:
            cat["generic_note"] = extra["generic_note"]
    for key, col in (cat.get("columns") or {}).items():
        col["key"] = key
    return cat


def config(cfg):
    """Block `bom:` aus project.cix mit Standardwerten aufgefüllt."""
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (cfg or {}).items() if v is not None})
    if out["mode"] not in MODES:
        out["mode"] = DEFAULTS["mode"]
    if out["sort"] not in SORTS:
        out["sort"] = DEFAULTS["sort"]
    out["exclude"] = parse_exclude(out["exclude"])
    out["calculation"] = calc_config(out["calculation"])
    return out


def calc_config(calc):
    """Block `bom: calculation:` mit Standardwerten aufgefüllt."""
    out = dict(CALC_DEFAULTS)
    out.update({k: v for k, v in (calc or {}).items() if v is not None})
    try:
        out["quantity"] = max(1, int(out["quantity"]))
    except (TypeError, ValueError):
        out["quantity"] = CALC_DEFAULTS["quantity"]
    out["breaks"] = parse_breaks(out["breaks"])
    out["suppliers"] = [str(s) for s in out["suppliers"] or ()]
    return out


def parse_breaks(value):
    """Losgrößen als aufsteigende Liste ganzer Zahlen: nimmt die Liste aus project.cix
    oder den Text aus dem Dialog ('1; 10; 100'); Unlesbares fällt weg."""
    items = value.replace(",", ";").split(";") if isinstance(value, str) else (value or [])
    out = set()
    for e in items:
        try:
            n = int(str(e).strip())
        except ValueError:
            continue
        if n > 0:
            out.add(n)
    return sorted(out)


def parse_exclude(value):
    """Ausnahmen als Liste: nimmt die Liste aus project.cix oder den Text aus dem Dialog
    ('TESTPAD_1MM0; X5'), Einträge durch Semikolon getrennt."""
    items = value.split(";") if isinstance(value, str) else (value or [])
    return [str(e).strip() for e in items if str(e).strip()]


def split_excluded(parts, exclude):
    """Ausnahmen aus `parts` ({RefDes: Bauteil}) nehmen; ein Eintrag trifft RefDes oder
    Bibliotheksteil, ohne Unterschied der Groß-/Kleinschreibung.
    Rückgabe (verbleibende Teile, Einträge ohne Treffer)."""
    wanted = {e.casefold(): e for e in exclude}
    kept, hit = {}, set()
    for ref, comp in parts.items():
        names = {str(n).strip().casefold()
                 for n in (ref, comp.get("refdes"), comp.get("part")) if n}
        match = names & wanted.keys()
        hit |= match
        if not match:
            kept[ref] = comp
    return kept, [e for k, e in wanted.items() if k not in hit]


def default_columns(catalog, calc=False):
    """Schlüssel der Standardauswahl in Katalog-Reihenfolge: `default` für die
    Stückliste, `calc_default` für die Kalkulation."""
    flag = "calc_default" if calc else "default"
    return [k for k, c in catalog["columns"].items() if c.get(flag)]


def selectable_columns(catalog, calc=False):
    """Katalog-Spalten, die zur Wahl stehen: Spalten mit `calc: true` (Staffelpreise)
    gibt es nur in der Kalkulation."""
    return {k: c for k, c in catalog["columns"].items() if calc or not c.get("calc")}


def columns_of(cfg, catalog):
    """Spalten der Ausgabe in Reihenfolge, jede als dict {key, header, source …}.
    Die feste Spalte (Menge) steht immer vorn. Einträge in `cfg["columns"]` (Kalkulation:
    `cfg["calculation"]["columns"]`) sind Katalog-Schlüssel oder eigene Spalten
    {header, source}; unbekannte Schlüssel fallen weg."""
    calc = cfg.get("mode") == CALC
    cols = selectable_columns(catalog, calc)
    if calc:
        chosen = (cfg.get("calculation") or {}).get("columns") or default_columns(catalog, True)
    else:
        chosen = cfg.get("columns") or default_columns(catalog)
    fixed = [dict(c) for c in cols.values() if c.get("fixed")]
    out, seen = list(fixed), {c["key"] for c in fixed}
    for i, entry in enumerate(chosen):
        if isinstance(entry, dict):
            col = {"key": entry.get("key") or f"custom{i}", **entry}
            col.setdefault("header", col["key"])
            col.setdefault("source", "")
        elif entry in cols:
            col = dict(cols[entry])
        else:
            continue
        if col["key"] not in seen:
            seen.add(col["key"])
            out.append(col)
    return out


# --------------------------------------------------------------- Zahlen und Einheiten
def fmt_number(v, unit=""):
    """Wert mit SI-Vorsatz, bis drei signifikante Stellen, Dezimalkomma:
    0.063 W -> '63 mW', 50 V -> '50 V', 4.7e-6 F -> '4,7 µF'. `%` und `ppm` ohne
    Vorsatz; ab 1000 ppm in Prozent (5000 ppm -> '0,5 %')."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    v = float(v)
    base, factor = _UNIT_BASE.get(unit, (unit, 1.0))
    v *= factor
    if base == "ppm":
        if abs(v) >= 1000:
            return fmt_number(v / 1e4, "%")
        return f"{v:.3g}".replace(".", ",") + " ppm"
    if base in ("%", "") or v == 0:
        text = f"{v:.3g}"
        return (text.replace(".", ",") + (f" {base}" if base else "")).strip()
    for p, f in _PREFIXES:
        if abs(v) >= f * 0.9995:
            break
    text = f"{v / f:.3g}"
    if "e" in text:                                  # z.B. 1e+03 -> 1000
        text = f"{v / f:.0f}"
    return f"{text.replace('.', ',')} {p}{base}"


def value_text(comp, category=None, params=None, catalog=None, unit_of=None):
    """Wert für die Spalte Wert: Widerstand/Kondensator/Induktivität mit Einheit aus dem
    SI-Wert, sonst der angezeigte Wert des Schaltplans (z.B. der Typ eines ICs). Gehört
    zum Wert eine Bedingung (`value_conditions` des Katalogs, z.B. die Messfrequenz
    eines Ferrits), wird sie angehängt: '120R@100MHz'."""
    unit = VALUE_UNIT.get(category)
    if unit and comp.get("value_si") is not None:
        text = fmt_number(comp["value_si"], unit)
    else:
        text = comp.get("value_display") or ""
    field = ((catalog or {}).get("value_conditions") or {}).get(category)
    cond = (params or {}).get(field) if field else None
    if text and cond not in (None, ""):
        unit_c = unit_of(category, field) if unit_of else ""
        text += "@" + fmt_number(cond, unit_c).replace(" ", "")
    return text


# --------------------------------------------------------------- ein Bauteil
def _params(row, generic):
    if row:
        p = dict(row.get("params") or {})
        for k in ("operating_temp_min", "operating_temp_max"):
            if row.get(k) is not None:
                p.setdefault(k, row[k])
        return p
    return dict((generic or {}).get("params") or {})


def rating(name, category, params, catalog, unit_of):
    """Kennwert `name` (voltage/current/power/tolerance/material) eines Bauteils der
    Gruppe `category` als Text mit Einheit; '' wenn die Gruppe ihn nicht kennt oder er
    fehlt. Die Felder je Gruppe stehen im Katalog unter `ratings:`."""
    table = (catalog.get("ratings") or {}).get(name) or {}
    fields = table.get(category) if category in table else table.get("*", [])
    for field in fields or ():
        v = params.get(field)
        if v is not None and v != "":
            return fmt_number(v, unit_of(category, field) if unit_of else "")
    return ""


def item(comp, resolved, catalog, unit_of=None, package=None, standard=False):
    """Alles, was ein Bauteil (unabhängig von Menge und Bezeichner) in die Stückliste
    bringt: {category, generic, missing_mpn, params (Kennwerte eines generischen Teils),
    values: {source: Text}}. `resolved` =
    (row, category, generic) des Auflösers; `package` = Bauform aus dem Bauteilnamen
    (Library-Konvention, z.B. 'THT RM2,54 2x3-pol.'), geht dem Gehäuse der DB vor.
    `standard` = Standardbauteil ohne Herstellerbindung (z.B. Stiftleiste THT RM 2,54):
    ohne DB-Eintrag wie ein generisches Teil. Generische Teile bekommen in `notes` den
    Hinweis `generic_note` des Katalogs."""
    row, category, generic = resolved or (None, None, None)
    params = _params(row, generic)
    attrs = comp.get("attrs") or {}
    free = bool(generic) or (standard and not row)    # keine Herstellerbindung
    if row:
        mpn = row.get("mpn") or ""
        manufacturer = row.get("manufacturer") or ""
        footprint = row.get("package") or ""
    elif free:
        mpn = manufacturer = NONE_MARK                 # generisch: bewusst keine MPN
        footprint = str(params.get("package") or "")
    else:
        mpn = comp.get("mpn_override") or ""
        manufacturer = ""
        footprint = ""
    values = {
        "value": value_text(comp, category, params, catalog, unit_of),
        "footprint": package or footprint,
        "notes": (catalog.get("generic_note") or "") if free else "",
        "manufacturer": manufacturer,
        "mpn": mpn,
        "customer_pn": comp.get("article_no") or "",
        "part": comp.get("part") or "",
        "ex": {"ja": "Ex", "docu": "docu"}.get(comp.get("ex"), ""),
    }
    for name in (catalog.get("ratings") or {}):
        values[f"rating:{name}"] = rating(name, category, params, catalog, unit_of)
    for k, v in attrs.items():
        values[f"attr:{k}"] = "" if v is None else str(v)
    return {"category": category, "generic": free, "missing_mpn": not mpn,
            "params": params if generic else {}, "values": values}


# --------------------------------------------------------------- Bestückung
def fitted(comp, variant):
    """Bestückt in `variant`? L1 `variants` = Varianten, in denen das Bauteil NICHT
    bestückt ist; ohne gewählte Variante gilt die DNP-Angabe des Imports."""
    if variant:
        return variant not in (comp.get("variants") or ())
    return not comp.get("dnp")


def unique_parts(components, catalog):
    """Ein Eintrag je Bauteil (Gatter A/B … eines ICs zählen einmal), ohne
    ausgeschlossene Bauteilarten (Netzbrücken) und ohne Blocksymbole der Hierarchie."""
    skip = set(catalog.get("exclude_kinds") or ())
    out = {}
    for comp in components:
        if comp.get("kind") in skip or comp.get("sheet_block"):
            continue
        ref = comp.get("refdes_base") or comp.get("refdes")
        if ref and ref not in out:
            out[ref] = comp
    return out


def article_issues(parts, library=None):
    """Probleme der Artikelnummern (Kunden-Teilenummer) je RefDes -> [Grund].
    `parts` = {RefDes: Bauteil}; `library` = {Bibliotheksteil (casefold): (Library-Datei,
    Artikelnummer)} der Library, optional. Ein Problem ist: keine Nummer, dieselbe
    Nummer an verschiedenen Bibliotheksteilen (mehrdeutig), mehrere Nummern an einem
    Bibliotheksteil, eine andere Nummer als die Library."""
    by_article, by_part = {}, {}
    for ref, comp in parts.items():
        part, art = comp.get("part") or "", comp.get("article_no") or ""
        if art:
            by_article.setdefault(art, set()).add(part)
            by_part.setdefault(part, set()).add(art)
    out = {}
    for ref, comp in parts.items():
        part, art = comp.get("part") or "", comp.get("article_no") or ""
        why = []
        if not art:
            why.append("keine Artikelnummer im Schaltplan")
        else:
            others = sorted(by_article[art] - {part})
            if others:
                why.append(f"Artikelnummer {art} auch bei {', '.join(others)}")
            if len(by_part.get(part, ())) > 1:
                why.append(f"{part}: mehrere Artikelnummern im Schaltplan "
                           f"({', '.join(sorted(by_part[part]))})")
            lib = (library or {}).get(part.casefold())
            if lib and lib[1] and lib[1] != art:
                why.append(f"Library ({lib[0]}): {lib[1]}")
        if why:
            out[ref] = why
    return out


def designator_text(refs, per_line, ranges=False):
    """Bezeichner als Liste, nach `per_line` Einträgen ein Zeilenumbruch (0 = keiner);
    `ranges` fasst aufeinanderfolgende zu Bereichen zusammen (C1-C4, `compress_refs`)."""
    if ranges:
        refs = compress_refs(refs)
    if not per_line or len(refs) <= per_line:
        return ", ".join(refs)
    return ",\n".join(", ".join(refs[i:i + per_line]) for i in range(0, len(refs), per_line))


def build(components, resolve, cfg, catalog, unit_of=None, library=None, package_of=None,
          standard_of=None):
    """Stückliste bauen. Rückgabe {columns, rows, exclude_unmatched}; je Zeile
    {qty, refs, dnp, part, category, mpn (nur eine echte, sonst ''), values:
    {Spalten-Schlüssel: Text|None}, missing_mpn, generic, article_issues: [Grund]}.
    Art `calc` (Kalkulation): nur Bestücktes, eine Zeile je MPN; die Preisspalten füllt
    danach `bom_cost.apply`. `library` wie bei `article_issues`;
    `package_of(part)` = Bauform aus dem Bauteilnamen oder None, `standard_of(part)` =
    Standardbauteil ohne Herstellerbindung (beides Library-Konvention; `standard_of` nur
    mit der Option `standard_free`).
    Formel-Spalten tragen None (die Formel setzt der Writer). Bestückte Zeilen zuerst,
    nicht bestückte (nur mit `include_dnp`) dahinter mit Menge 0."""
    cfg = config(cfg)
    calc = cfg["mode"] == CALC
    if calc:                                         # nur Bestücktes kostet Material
        cfg["include_dnp"] = cfg["flag_articles"] = False
    columns = columns_of(cfg, catalog)
    parts, unmatched = split_excluded(unique_parts(components, catalog), cfg["exclude"])
    issues = article_issues(parts, library) if cfg["flag_articles"] else {}
    groups = {}
    for ref, comp in parts.items():
        is_fitted = fitted(comp, cfg["variant"])
        if not is_fitted and not cfg["include_dnp"]:
            continue
        it = item(comp, resolve(comp), catalog, unit_of,
                  package_of(comp.get("part")) if package_of else None,
                  bool(cfg["standard_free"] and standard_of and standard_of(comp.get("part"))))
        vals = {c["key"]: _cell(c, it["values"]) for c in columns}
        priced = not it["generic"] and not it["missing_mpn"]   # MPN, die ein Lieferant kennt
        if cfg["mode"] == "single":
            key = (ref,)
        elif calc and priced:                        # ein Preis je MPN, egal welches Bibliotheksteil
            key = ("mpn", it["values"]["manufacturer"], it["values"]["mpn"])
        else:                                        # gleiche Werte = eine Zeile
            key = (not is_fitted, comp.get("part") or "",
                   tuple(v for k, v in vals.items() if k not in ("quantity", "designator")))
        g = groups.setdefault(key, {"refs": [], "dnp": not is_fitted, "values": vals,
                                    "part": it["values"]["part"],
                                    "category": it["category"],
                                    "params": it["params"],
                                    "mpn": it["values"]["mpn"] if priced else "",
                                    "missing_mpn": it["missing_mpn"],
                                    "generic": it["generic"], "article_issues": []})
        g["refs"].append(ref)
        for why in issues.get(ref, ()):
            if why not in g["article_issues"]:
                g["article_issues"].append(why)
    rows = []
    for g in groups.values():
        g["refs"] = sort_refs(g["refs"])
        g["qty"] = 0 if g["dnp"] else len(g["refs"])
        if "designator" in g["values"]:
            g["values"]["designator"] = designator_text(
                g["refs"], cfg["designators_per_line"], cfg["designator_ranges"])
        if "quantity" in g["values"]:
            g["values"]["quantity"] = g["qty"]
        rows.append(g)
    rows.sort(key=_sort_key(cfg["sort"]))
    return {"columns": columns, "rows": rows, "exclude_unmatched": unmatched,
            "freeze_header": bool(cfg["freeze_header"]),
            "generic_note": catalog.get("generic_note") or "",
            "titles": catalog.get("titles") or {}}


def _cell(col, values):
    src = col.get("source") or ""
    if src.startswith("formula:"):
        return None
    if src in ("quantity", "designator"):
        return None                                  # setzt build() je Zeile
    if not src:
        return ""
    return values.get(src, "")


def _sort_key(mode):
    def by_ref(r):
        return (r["dnp"], refdes_key(r["refs"][0]) if r["refs"] else ())

    def by_desc(r):
        return (r["dnp"], r["part"].lower(),
                refdes_key(r["refs"][0]) if r["refs"] else ())
    return by_desc if mode == "description" else by_ref


def total_quantity(rows):
    return sum(r["qty"] for r in rows)
