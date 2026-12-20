"""
part_props.py - Eigenschaften eines Bauteils bzw. Funktionsblocks als `Sheet` (ohne Qt).

Abschnitte eines Bauteils, in dieser Reihenfolge und nur mit Inhalt:
Bauteil (Attribute aus dem CAD) · Konfiguration · Steckerbelegung · Datenbank bzw.
Kennwerte (generisch) · Bestellschlüssel (Factsheet) · Pinning · Rechnungen. Konfiguration,
Steckerbelegung und Rechnungen liefert der Aufrufer als fertige Abschnitte (sie hängen am
Projekt); alles andere entsteht hier aus dem Bauteil-Dict und der Teile-Auflösung
(`partmap.resolve_part` -> row, cat, generic).
"""
from __future__ import annotations

from inspector_model import Field, Group, Sheet, Subject, fmt, group, groups, ro
import part_pattern                              # Bestellschlüssel der Factsheets
import partmap

# Felder, die die Liste nur auf Wunsch zeigt - lange URLs, die die schmale
# Parameterliste sonst aufblähen.
URL_FIELDS = ("datasheet_url", "product_url")

# Interner Schalter (Define): URLs in der Eigenschaften-Liste mitzeigen. Standard
# aus; zum Debuggen hier auf True setzen. Bewusst KEIN Menüpunkt/keine Checkbox.
SHOW_URLS = False

# Reihenfolge der Abschnitte eines Bauteils (Group.id).
PART_ORDER = ("part", "config", "connector", "db", "generic", "order_code", "pinning",
              "calcs")

# Bauteilarten mit Pinning-Prüfung (package_check) und Online-Abruf (pinout_fetch)
PINNING_KINDS = ("IC", "SEMI")

_FS_INDEX = None


def _factsheet_index():
    """Bestellschlüssel aller Factsheets (einmal je Sitzung gelesen)."""
    global _FS_INDEX
    if _FS_INDEX is None:
        import project_probe
        from paths import FACTSHEETS
        _FS_INDEX = project_probe.factsheet_index(FACTSHEETS)
    return _FS_INDEX


def pretty_unit(unit: str) -> str:
    """Roh-Einheit -> wissenschaftliches Symbol (degC->°C, Ohm->Ω, uF->µF …).
    Nutzt die Einheiten-Tabelle des Tabellenmodells, damit es nur eine Quelle gibt."""
    try:
        from partsdb_gui.parts_table_model import UNIT_PRETTY
    except Exception:
        UNIT_PRETTY = {}
    for raw, sym in UNIT_PRETTY.items():
        unit = unit.replace(raw, sym)
    return unit


def split_qualifier(name: str) -> tuple[str, str | None]:
    """(Basis, Qualifizierer|None) - trennt ein _min/_max/_typ/... vom Feldnamen,
    damit es im Label als "(max)" statt als Namensteil erscheint."""
    try:
        from partsdb_gui.parts_table_model import FIELD_QUALIFIERS
    except Exception:
        FIELD_QUALIFIERS = ("min", "max", "typ", "nom", "abs", "rms", "pp", "peak")
    for q in FIELD_QUALIFIERS:
        if name.endswith("_" + q):
            return name[: -(len(q) + 1)], q
    return name, None


def _schema_fields(cat) -> dict:
    """Felder des Gruppen-Schemas der Bauteil-DB ({} ohne Gruppe oder ohne Install)."""
    if not cat:
        return {}
    try:
        import partsdb
        return partsdb.get_schema(cat).get("fields", {})
    except Exception:
        return {}


def _param_field(name, value, fields) -> Field | None:
    """DB-/Kennwert-Zeile: Qualifizierer ins Label („(max)“), Einheit hinter den Wert."""
    base, qual = split_qualifier(name)
    label = base.replace("_", " ") + (f" ({qual})" if qual else "")
    unit = (fields.get(name) or {}).get("unit")
    return ro(label, value, unit=pretty_unit(unit) if unit else "")


# ------------------------------------------------------------------ Abschnitte
SIDE_LABEL = {"top": "oben", "bottom": "unten"}


def part_group(comp, cat=None, layout=None) -> Group | None:
    """Die Attribute des Bauteils aus dem CAD (immer vorhanden). ``cat`` ist die
    parts-DB-Gruppe und steht - falls bekannt - direkt unter dem Typ. ``layout`` =
    Eintrag des Bauteils im Layout-Modell (nur mit PCB): Footprint und Seite."""
    layout = layout or {}
    ex_cad = (comp.get("ex_orig") if "ex_live" in comp
              and comp.get("ex_orig") != comp.get("ex_live") else None)
    return group("part", "Bauteil", [
        ro("Typ", comp.get("kind")),
        # Stecker aus Einzel-Pins: so heißt der Pin im CAD (connector_groups)
        ro("CAD-Bezeichnung", comp.get("refdes_cad")),
        ro("Gruppe", cat),
        # Ex-Rolle live (Ex-BOM, gesetzt vom Viewer); daneben der Wert aus dem CAD,
        # wenn er abweicht — die Ex-BOM ist führend, das CAD läuft aus.
        ro("Ex-Rolle", comp.get("ex_live", comp.get("ex"))),
        ro("Ex im CAD", ex_cad),
        ro("Part", comp.get("part")),
        # Zerlegung des Namens nach der Konvention (part_name_regex)
        ro("Bibliothek", comp.get("part_library")),
        ro("Name", comp.get("part_label") if comp.get("part_label") != comp.get("part") else None),
        ro("Bauform (Name)", comp.get("part_package")),
        ro("Footprint", layout.get("footprint")),
        ro("Bestückseite", SIDE_LABEL.get(layout.get("side"))),
        # Artikelnummer der Warenwirtschaft (Attributname je Kunde: erp_number_attr)
        ro("Artikelnummer", comp.get("article_no")),
        ro("Wert", partmap.display_value(comp)),        # Override: 'MPN (Pseudo-Name)'
        # Blattname direkt beim Wert: beim Springen zwischen Blättern ist wichtig, WO
        # das Bauteil sitzt (angeheftet in schematic_view).
        ro("Block", comp.get("block") or comp.get("sheet")),
        ro("Subtyp", comp.get("device_subtype")),
        ro("Pins", len(comp.get("pins") or []) or None),
    ])


def db_group(row, cat, extra=()) -> Group | None:
    """Alle Parameter des DB-Datensatzes in Schema-Reihenfolge; was das Schema nicht
    kennt (oder ohne Schema), hinten angehängt; URLs nur mit SHOW_URLS. ``extra`` =
    Zeilen am Ende (Knopf „Über DigiKey anreichern“) — mit ihnen entsteht der Abschnitt
    auch ohne Datensatz."""
    if not row:
        return group("db", "Datenbank", extra)
    params = row.get("params") or {}
    fields = _schema_fields(cat)
    out = [ro("MPN", row.get("mpn")), ro("Hersteller", row.get("manufacturer")),
           ro("Package", row.get("package"))]
    seen = {"mpn", "manufacturer", "package", "params", "category", *URL_FIELDS}
    for name in fields:                                  # Schema-Reihenfolge
        if name not in seen:
            out.append(_param_field(name, row[name] if name in row else params.get(name),
                                    fields))
            seen.add(name)
    for name, val in list(row.items()) + list(params.items()):
        if name not in seen:
            out.append(_param_field(name, val, fields))
            seen.add(name)
    if SHOW_URLS:
        out += [ro(f.replace("_", " "), row.get(f)) for f in URL_FIELDS]
    return group("db", "Datenbank", out + list(extra))


def enrich_field(mpn=None) -> Field:
    """Knopf „Über DigiKey anreichern“ (Aktion ``part.enrich``, `part_enrich`): mit
    feststehender MPN fragt er sie ab, sonst erst eine Eingabe („…“)."""
    if mpn:
        return Field("Über DigiKey anreichern", kind="button", action="part.enrich",
                     tip=f"{mpn} bei DigiKey abfragen und die Bauteil-DB ergänzen")
    return Field("Über DigiKey anreichern …", kind="button", action="part.enrich",
                 tip="MPN eingeben, bei DigiKey abfragen und das Library-Teil damit verknüpfen")


def generic_group(generic, cat) -> Group | None:
    """Geparste Kennwerte eines generischen Bauteils (Schema-Reihenfolge, Rest hinten)."""
    params = (generic or {}).get("params") or {}
    fields = _schema_fields(cat)
    names = dict.fromkeys(n for n in list(fields) + list(params) if n in params)
    return group("generic", "Kennwerte (generisch)",
                 [_param_field(n, params[n], fields) for n in names])


def factsheet_hit(comp, row):
    """Passendes Factsheet (fs, match, (Quelle, Kandidat)) oder None. Kandidaten wie im
    Assistenten: DB-MPN, Override, Name."""
    return part_pattern.best_factsheet(
        _factsheet_index(), part_pattern.candidates(comp, (row or {}).get("mpn")))


def order_code_group(comp, row, hit=False) -> Group | None:
    """Bestellschlüssel des Bauteils aus dem passenden Factsheet: je Option der erkannte
    Wert mit Bedeutung (sonst „offen“), darunter die übrigen möglichen Werte. ``hit`` =
    schon gesuchter `factsheet_hit` (False: hier suchen)."""
    hit = factsheet_hit(comp, row) if hit is False else hit
    if not hit:
        return None
    fs, m, (src, cand) = hit
    return order_code_from(fs, m, src, cand)


def order_code_from(fs, match, src, cand) -> Group | None:
    """Abschnitt „Bestellschlüssel“ aus einem Factsheet-Treffer (testbar ohne Index)."""
    out = [ro("Schema", fs["part_number"]), ro("erkannt über", f"{src}: {cand}")]
    for o in part_pattern.describe(fs["part_number"], fs["part_options"], match["options"]):
        label = o["name"] + (f" ({o['from']})" if o["from"] else "")
        if o["value"] is None:
            out.append(ro(label, "offen" + (f" — {o['meaning']}" if o["meaning"] else "")))
        else:
            out.append(ro(label, f"{o['value']} = {o['value_meaning'] or '—'}"))
        rest = [f"{k} = {v}" for k, v in o["choices"] if k != o["value"]]
        if o["pattern"]:
            rest.append(f"weitere Codes nach Muster {o['pattern']}")
        if rest:
            out.append(ro("  möglich" if o["value"] is None else "  sonst möglich",
                          " · ".join(rest)))
    return group("order_code", f"Bestellschlüssel · Factsheet {fs['file']}", out)


def pinning_group(comp, hit, mpn) -> Group | None:
    """Abschnitt „Pinning“: woher das Pinning kommt, ohne die Pins selbst (die zeigt das
    Dock „Factsheet“) — das Gehäuse, dessen Bonding das Factsheet nennt, und der Stand im
    Online-Puffer der Bauteil-DB (Bauteile ▸ Pinning online holen …). Nur für Halbleiter
    und Bauteile mit Bonding im Factsheet."""
    bond = None
    if hit:
        import checker_registry
        bond = checker_registry.factsheet_bonding(hit[0], hit[1])
    if comp.get("kind") not in PINNING_KINDS and not bond:
        return None
    if bond:
        n = len(bond["pins"])
        what = (f"Gehäuse {bond['package']} · " if bond["package"] else "") + f"{n} Pins"
        bonding = ro("Bonding (Factsheet)", what, tip="Pin-Liste im Dock „Factsheet“")
    else:
        bonding = ro("Bonding (Factsheet)",
                     "keines für dieses Gehäuse" if hit else "kein Factsheet",
                     tip="Pins mit Bonding übernimmt der Skill pins-uebernehmen ins Factsheet")
    return group("pinning", "Pinning", [bonding, online_field(mpn)])


def online_field(mpn) -> Field | None:
    """Zeile „Online-Puffer“: Stand des abgerufenen Pinnings zur MPN (EasyEDA/LCSC)."""
    if not mpn:
        return ro("Online-Puffer", "keine MPN")
    try:
        import pinout_fetch
        from partsdb import easyeda_pinout
        from partsdb.cli import get_pinouts
        text, known = pinout_fetch.buffer_state(get_pinouts(mpn), easyeda_pinout.SOURCE)
    except Exception:                                  # Bauteil-DB fehlt: Zeile entfällt
        return None
    return ro("Online-Puffer", f"EasyEDA: {text}" if known else "kein Datensatz",
              tip=f"{mpn} · abrufen über Bauteile ▸ Pinning online holen …")


def is_main(calc, refdes) -> bool:
    """Ist das Bauteil das Haupt-Bauteil der Rechnung? (Kennung `<Vorlage>@<RefDes>`)"""
    return bool(refdes) and calc.get("id", "").partition("@")[2] == refdes


def calcs_of(refdes, calcs) -> list:
    """Rechnungen des Laufs, an denen das Bauteil beteiligt ist — die, deren Haupt-
    Bauteil es ist, zuerst."""
    hits = [c for c in calcs or ()
            if any(refdes in (rds or []) for rds in (c.get("refs") or {}).values())]
    return sorted(hits, key=lambda c: not is_main(c, refdes))


def calcs_group(refdes, calcs, saved=None) -> Group | None:
    """Abschnitt „Rechnungen“: je beteiligter Rechnung ein Link, der sie öffnet. Der Wert
    nennt die Rolle des Bauteils darin. Am Haupt-Bauteil trägt der Link das Notizbuch für
    die Begründung (note/rationale im Block `calculations.<Kennung>`; `saved` = der Block
    `calculations:` der Projektdatei)."""
    fields = []
    for c in calcs_of(refdes, calcs):
        roles = [r for r, rds in (c.get("refs") or {}).items() if refdes in (rds or [])]
        main = is_main(c, refdes)
        role = "Haupt-Bauteil" if main else ", ".join(roles)
        block = (saved or {}).get(c.get("id"))
        noted = isinstance(block, dict) and bool(block.get("note") or block.get("rationale"))
        fields.append(Field(c.get("title") or c.get("id"), f"öffnen ({role})", kind="link",
                            action="calc.open", arg=c.get("id"),
                            tip=f"{c.get('id')} · Urteil: {c.get('verdict') or '—'}",
                            note=("calculations", c.get("id")) if main else None,
                            noted=noted))
    return group("calcs", "Rechnungen", fields)


def db_status(row, cat, generic) -> tuple[str, str, str]:
    """Statuszeile der Teile-Auflösung: (Stufe, Kopf, Rest)."""
    if row:
        return "ok", "DB-Treffer:", f"{cat} / {fmt(row.get('mpn'))}"
    if generic:
        return "ok", "Generisch:", f"{cat} — keine MPN, Kennwerte aus dem Bibliotheksnamen"
    if cat:
        return "warn", "Gruppe (geraten):", f"{cat} — kein exakter DB-Treffer"
    return "error", "Kein DB-Bezug", "— nur Bauteil-Attribute (Bauteil nicht in der parts-DB)"


def _badges(comp, placeholder=True):
    out = []
    if comp.get("ex_relevant"):
        out.append(("Ex", "info"))
    if placeholder and comp.get("placeholder"):
        out.append(("Platzhalter", "error"))
    return tuple(out)


# ------------------------------------------------------------------ Sheets
def part_sheet(comp, row=None, cat=None, generic=None, *, config=None, connector=None,
               calcs=None, order_code=None, enrich=False, known_mpn=None,
               layout=None) -> Sheet:
    """Sheet eines Bauteils. ``row, cat, generic`` = `partmap.resolve_part(comp)`;
    ``config``/``connector``/``calcs`` = fertige Abschnitte des Aufrufers (oder None);
    ``layout`` = Eintrag im Layout-Modell (Footprint, Seite) oder None;
    ``order_code`` = Abschnitt Bestellschlüssel (None: über die Factsheets suchen).
    ``enrich``: Knopf „Über DigiKey anreichern“ im Abschnitt Datenbank (nicht bei
    generischen Teilen — die haben bewusst keine MPN); ``known_mpn`` = `partmap.known_mpn`."""
    hit = factsheet_hit(comp, row)
    if order_code is None:
        order_code = order_code_group(comp, row, hit)
    extra = (enrich_field(known_mpn),) if enrich and not (generic and not row) else ()
    found = [part_group(comp, cat, layout), config, connector,
             db_group(row, cat, extra), None if row else generic_group(generic, cat),
             order_code, pinning_group(comp, hit, known_mpn), calcs]
    by_id = {g.id: g for g in groups(*found)}
    return Sheet(Subject("part", comp.get("refdes") or ""), comp.get("refdes") or "?",
                 badges=_badges(comp), status=db_status(row, cat, generic),
                 groups=tuple(by_id[i] for i in PART_ORDER if i in by_id))


def block_sheet(comp) -> Sheet:
    """Sheet eines Funktionsblocks: KEINE parts-DB-Auflösung — ein Block ist kein
    Bauteil. Typ „BLOCK“, darunter nur die Attribute aus dem CAD."""
    return Sheet(Subject("block", comp.get("refdes") or ""), comp.get("refdes") or "?",
                 badges=_badges(comp, placeholder=False),
                 groups=groups(group("part", "Bauteil", [
                     ro("Typ", "BLOCK"),
                     ro("Part", comp.get("part")),
                     ro("Block/Blatt", comp.get("block") or comp.get("sheet")),
                     ro("Pins", len(comp.get("pins") or []) or None)])),
                 footer="Funktionsblock — Doppelklick öffnet das zugehörige Blatt.")
