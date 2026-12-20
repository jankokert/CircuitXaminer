"""
partmap.py - best-effort Brücke Schaltplan-Komponente -> BauteilAgent-DB-Zeile.

CircuitXaminer-seitig (kein BauteilAgent-Code): bildet eine L1-`component` auf
eine parts-DB-Kategorie und - wenn möglich - eine konkrete DB-Zeile (mpn) ab.
Bewusst BEST-EFFORT: `value_display` ist oft ein verstümmelter Pulsonix-Name
(`ADC_X01`, `3V30`) und die Haupt-ICs (STM32/ADIN/LT) stehen gar nicht in der
DB. Kein Treffer -> nur Kategorie (Fallback), sonst leer. Die exakte, determini-
stische Identität (Factsheet-MPN-Kopplung auf `parts.mpn`) ist ein späterer
Phase-2-Schritt.

Headless testbar: nutzt nur `partsdb` (Qt-frei) + den Literatur-Katalog (doclinks).
Gibt einfache Strings/Dicts zurück; der Viewer verpackt URLs selbst in QUrl.
"""
from __future__ import annotations

import re

import paths                                  # noqa: F401  (setzt die Suchpfade)
import bibliography
import doclinks
import potentials
from render_l1 import is_cmc                  # Drossel-Erkennung wie im Symbol

_CONV = None
_CONV_TRIED = False


def use_conventions(path):
    """Konvention des geöffneten Projekts (project.cix `conventions:`) für die Generik-
    Erkennung setzen; None = Standard-Konvention. Aufruf beim Öffnen eines Projekts."""
    global _CONV, _CONV_TRIED
    import conventions
    try:
        _CONV = conventions.load(path)
    except Exception:
        _CONV = None
    _CONV_TRIED = True


_PART_MPNS = {}


def use_part_mpns(mapping):
    """MPN je Bauteilname des geöffneten Projekts setzen (project.cix `part_mpns`:
    {part: MPN}, gepflegt von der DigiKey-Anreicherung für Bauteile ohne Library-Teil).
    Aufruf beim Öffnen eines Projekts und nach dem Schreiben eines Eintrags."""
    global _PART_MPNS
    _PART_MPNS = {str(k): str(v).strip() for k, v in (mapping or {}).items()
                  if str(v or "").strip()}


def _conventions():
    """Kunden-/Library-Konventionen (gesetzt über use_conventions, sonst die Standard-
    Konvention, gecacht) für die Generik-Erkennung. None, wenn nicht ladbar - dann
    verhält sich resolve_part wie bisher. Liegt in capabilities/schematic (Suchpfad über paths)."""
    global _CONV, _CONV_TRIED
    if not _CONV_TRIED:
        _CONV_TRIED = True
        try:
            import conventions
            _CONV = conventions.load()
        except Exception:
            _CONV = None
    return _CONV

# Schlüsselwort (in part/value_display, GROSS) -> partsdb-Kategorie. Reihenfolge
# zählt: spezifischer vor allgemeiner. Nur Kategorien, die die DB wirklich führt.
_CATEGORY_KEYWORDS = [
    ("PHY", "ethernet_phy"), ("ETHERNET", "ethernet_phy"),
    ("TRANSCEIVER", "transceiver"),
    ("CHARGER", "battery_charger"),
    ("BATTERIE", "battery"), ("BATTERY", "battery"), ("AKKU", "battery"),
    ("SUPERVISOR", "supervisor"), ("RESET", "supervisor"),
    ("VREF", "voltage_reference"), ("REFERENCE", "voltage_reference"),
    ("ZENER", "diode_zener"),
    ("TVS", "diode_tvs"), ("ESD", "diode_tvs"), ("CA_SUP", "diode_tvs"),
    ("SCHOTTKY", "diode"), ("BAT4", "diode"),
    ("FERRIT", "ferrite_bead"), ("FERRITE", "ferrite_bead"),
    ("CMC", "cmc"), ("CHOKE", "cmc"),
    ("SPULE", "inductor"), ("INDUCT", "inductor"),
    ("DCDC", "dcdc_converter"), ("BUCK", "dcdc_converter"), ("BOOST", "dcdc_converter"),
    ("LDO", "ldo"),
    ("LOADSWITCH", "load_switch"), ("LOAD_SWITCH", "load_switch"),
    ("ANALOG_SWITCH", "analog_switch"),
    ("HALL", "hall_switch"),
    ("TAST", "tactile_switch"),
    ("EEPROM", "eeprom"), ("FRAM", "fram"), ("FLASH", "flash"),
    ("SDRAM", "ram"), ("PSRAM", "ram"),
    ("LED-DRV", "led_driver"), ("LED_DRV", "led_driver"),
    ("MOT-DRV", "motor_driver"), ("MOT_DRV", "motor_driver"),
    ("MODEM", "modem"),
    ("ADC", "adc"), ("DAC", "dac"),
]

# CircuitXaminer-`kind` -> Kategorie, wenn kein Schlüsselwort greift (grob).
_KIND_FALLBACK = {"SEMI": "diode"}


def osc_category(comp) -> str:
    """Taktgeber (kind OSC) an den Pin-Namen einteilen, wie oscillator_check an den
    Netzen: Versorgungs-Pin (VDD/VCC) = aktiver Oszillator, drei Pins mit genau einer
    Masse = Keramikresonator mit eingebauten Kondensatoren, sonst Quarz."""
    names = [q.get("pin_name") or "" for q in comp.get("pins") or []]
    if any(potentials.name_suggests_supply(n) for n in names):
        return "oscillator"
    if len(names) == 3 and sum(potentials.name_suggests_ground(n) for n in names) == 1:
        return "resonator"
    return "crystal"


def _haystack(comp) -> str:
    return f"{comp.get('part') or ''} {comp.get('value_display') or ''}".upper()


def guess_category(comp) -> str | None:
    """Grobe Kategorie aus Teilstrings in part/value_display bzw. dem kind.
    None, wenn nichts passt (z.B. R/C ohne DB-Kategorie)."""
    if comp.get("device_subtype") == "led":       # Subtyp aus der Library-Konvention (wie das Symbol)
        return "led"
    hay = _haystack(comp)
    for kw, cat in _CATEGORY_KEYWORDS:
        if kw in hay:
            return cat
    if comp.get("pins") and is_cmc(comp):
        return "cmc"
    if comp.get("kind") == "OSC":
        return osc_category(comp)
    return _KIND_FALLBACK.get(comp.get("kind"))


def candidate_mpns(comp) -> list[str]:
    """Best-effort MPN-Kandidaten aus value_display/part (nur alnum/-, damit die
    Query-Bedingung `mpn~<cand>` sauber bleibt). Kürzeste zuerst weglassen."""
    raw = [comp.get("value_display"), comp.get("part_label") or comp.get("part")]
    out = []
    for r in raw:
        if not r:
            continue
        c = re.sub(r"[^A-Za-z0-9-]", "", r)
        if len(c) >= 4 and c not in out:                # <4 Zeichen sind kein MPN
            out.append(c)
    return out


def generic_of(comp):
    """Geparste Kennwerte, falls `comp` ein rein generisches Bibliotheks-Bauteil
    ist (kein MPN, nur Parameter im Namen; Regeln in conventions.json), sonst None.
    Rückgabe wie Conventions.parse_generic: {category, params, conditions}."""
    conv = _conventions()
    if not conv:
        return None
    return conv.parse_generic(comp.get("kind"), comp.get("part"), comp.get("value_si"))


def resolve_part(comp):
    """(row|None, category|None, generic|None) für eine L1-Komponente.

    PRIMÄR deterministisch über die eindeutige Library-ID = das `part`-Feld
    (== library_parts.part_name in BauteilAgent) via `partsdb.resolve_library_part`.
    Ist das Bauteil NICHT so verknüpft, aber ein rein generisches Teil (kein MPN,
    nur Kennwerte im Namen -> conventions.json), werden dessen Parameter als
    `generic` zurückgegeben und KEINE MPN geraten (früher lieferte der fuzzy
    `mpn~`-Match Unsinn wie 100K -> LQH32CN100K33L). Erst danach greift für alles
    Übrige (v.a. ICs ohne Library-Eintrag) die best-effort-Heuristik. `partsdb`
    wird verzögert importiert, damit das Modul auch ohne BauteilAgent-Install lädt."""
    try:
        import partsdb
    except ImportError:
        return None, guess_category(comp), None

    row = _override_row(comp, partsdb)                # MPN der Instanz (Override/Attribut)
    if row:
        return row, row.get("category"), None

    part = comp.get("part")
    resolver = getattr(partsdb, "resolve_library_part", None)
    if part and resolver:
        try:
            res = resolver(part)
        except Exception:
            res = None
        if res and res.get("row"):                   # exakter Library->MPN-Treffer
            row = res["row"]
            return row, row.get("category"), None

    generic = generic_of(comp)                        # rein generisch -> kein MPN raten
    if generic:
        return None, generic.get("category"), generic

    row, cat = _resolve_heuristic(comp, partsdb)
    return row, cat, None


# Feinklasse für die Symbolwahl aus der Bauteil-DB (nur Einzeltransistoren mit 3 Pins):
# (Gruppe, Kennwert) -> {Wert: device_subtype}. Duals/Pre-Biased bleiben beim Fallback.
_DB_SUBTYPES = {
    ("bjt", "transistor_type"): {"NPN": "npn", "PNP": "pnp"},
    ("mosfet", "fet_type"): {"n-channel": "nmos", "p-channel": "pmos"},
}


def subtype_from_row(row):
    """device_subtype (npn/pnp/nmos/pmos) aus einer DB-Zeile, sonst None."""
    params = (row or {}).get("params") or {}
    for (cat, field), table in _DB_SUBTYPES.items():
        if row.get("category") == cat:
            return table.get(params.get(field))
    return None


def apply_db_subtypes(sheets):
    """Halbleiter ohne Feinklasse (Konvention/Pin-Namen wussten nichts) über die Bauteil-DB
    einordnen: MPN der Instanz oder verknüpftes Library-Teil — deterministisch, nie die
    Teilstring-Heuristik. Liefert {refdes: subtype} der gesetzten Bauteile."""
    comps = [c for l1 in sheets.values() for c in l1.get("components", [])
             if c.get("kind") == "SEMI" and not c.get("device_subtype")
             and len(c.get("pins") or []) == 3]
    if not comps:
        return {}
    idx = PartIndex()
    out = {}
    for c in comps:
        row = idx.resolve_known(c)
        sub = subtype_from_row(row) if row else None
        if sub:
            c["device_subtype"] = sub
            out[c["refdes"]] = sub
    return out

class PartIndex:
    """Alle DB-Teile einmal geladen, für viele Bauteile auf einmal (Literaturverzeichnis,
    Projektübersichten): `resolve(comp)` folgt denselben Schritten wie `resolve_part` —
    MPN der Instanz, verknüpftes Library-Teil, generisch (keine MPN), Teilstring-Abgleich
    der MPN-Kandidaten in der geratenen Gruppe — aber im Speicher statt mit einer
    DB-Abfrage je Schritt."""

    def __init__(self):
        try:
            import partsdb
            self.rows = partsdb.query()
        except Exception:
            self.rows = []
        self.by_part = {ref["part_name"]: r for r in self.rows
                        for ref in (r.get("library_refs") or [])}
        self.by_part_nocase = {k.upper(): r for k, r in self.by_part.items()}
        self.by_mpn = {str(r.get("mpn") or "").upper(): r for r in self.rows}

    def resolve_known(self, comp):
        """DB-Zeile nur über sichere Wege: MPN der Instanz, verknüpftes Library-Teil
        oder der Bauteilname selbst als MPN. Sonst None (kein Raten)."""
        for key in (instance_mpn(comp), comp.get("part")):
            row = self.by_mpn.get(str(key or "").upper())
            if row:
                return row
        part = comp.get("part") or ""
        return self.by_part.get(part) or self.by_part_nocase.get(part.upper())

    def resolve(self, comp):
        """(row|None, category|None, generic|None) wie `resolve_part`."""
        row = self.by_mpn.get(str(instance_mpn(comp) or "").upper())
        if row:
            return row, row.get("category"), None
        part = comp.get("part") or ""
        row = self.by_part.get(part) or self.by_part_nocase.get(part.upper())   # wie resolve_library_part
        if row:
            return row, row.get("category"), None
        generic = generic_of(comp)
        if generic:
            return None, generic.get("category"), generic
        cat = guess_category(comp)
        for cand in candidate_mpns(comp):
            c = cand.upper()
            for r in self.rows:
                if (not cat or r.get("category") == cat) and c in str(r.get("mpn") or "").upper():
                    return r, r.get("category"), None
        return None, cat, None


def display_value(comp) -> str | None:
    """Wert für Panel/Tooltip/Statuszeile. Bei einem Kunden-Override (Pseudo-Name ->
    MPN) die echte MPN mit dem CAD-Namen in Klammern: 'AD7124-8BCPZ (ADC_X01)'.
    Nimmt das L1-Feld `mpn_override`; ältere Importe ohne das Feld fragen die
    Konvention direkt."""
    val = comp.get("value_display")
    mpn = instance_mpn(comp)
    if not mpn:
        return val
    return f"{mpn} ({val})" if val and val != mpn else mpn


def mpn_sources(part):
    """Reihenfolge der Felder (name/value/package) für die MPN-Kandidaten des Bauteils
    laut Konvention (`mpn_sources`); None ohne Konvention (dann gilt die Vorgabe)."""
    conv = _conventions()
    return conv.mpn_sources(part) if conv else None


def instance_mpn(comp):
    """MPN, die das Bauteil selbst festlegt: L1-Feld `mpn_override` (MPN-Attribut der
    Instanz laut `mpn_attr`, sonst Kunden-Override), sonst die MPN zum Bauteilnamen aus
    project.cix (`part_mpns`, `use_part_mpns`), sonst der aktuelle Override der
    Konvention — ein neuer Eintrag wirkt damit auch ohne Neu-Import."""
    if comp.get("mpn_override"):
        return comp["mpn_override"]
    if _PART_MPNS.get(comp.get("part") or ""):
        return _PART_MPNS[comp["part"]]
    conv = _conventions()
    return conv.mpn_override(comp.get("part")) if conv else None


def known_mpn(comp):
    """MPN, die für das Bauteil sicher feststeht: die der Instanz (`instance_mpn`),
    sonst die des verknüpften Library-Teils. None, wenn erst eine Eingabe sie festlegt
    (geratene Treffer der Heuristik zählen nicht)."""
    mpn = instance_mpn(comp)
    if mpn:
        return mpn
    res = library_part_of(comp)
    return (res or {}).get("mpn")


def library_part_of(comp):
    """Library-Eintrag zum `part` des Bauteils (`partsdb.resolve_library_part`:
    part_name, mpn, library …) oder None."""
    part = comp.get("part")
    if not part:
        return None
    try:
        import partsdb
        return partsdb.resolve_library_part(part)
    except Exception:
        return None


def _override_row(comp, partsdb):
    """parts-Zeile zur MPN der Instanz (`instance_mpn`). Sie geht dem Library-Teil vor:
    nennt der Bibliotheksname nur die Serie, legt erst die Instanz die Variante fest.
    None ohne MPN oder ohne DB-Zeile."""
    mpn = instance_mpn(comp)
    if not mpn:
        return None
    try:
        rows = partsdb.query(where=[f"mpn={mpn}"])
    except Exception:
        return None
    return rows[0] if rows else None


def _resolve_heuristic(comp, partsdb):
    """Fallback für Bauteile, die nicht (oder ohne MPN) in der Library stehen:
    Kategorie raten und fuzzy über `mpn~<Kandidat>` suchen."""
    cat = guess_category(comp)
    search_cats = [cat] if cat else partsdb.list_categories()
    for cand in candidate_mpns(comp):
        for c in search_cats:
            try:
                rows = partsdb.query(category=c, where=[f"mpn~{cand}"])
            except Exception:
                continue
            if rows:
                return rows[0], c
    return None, cat


# --- Dokumente (Literatur-Katalog knowledge/documents.yaml, n:m über doclinks) ------

def part_documents(comp, row=None) -> list[dict]:
    """Alle Dokumente eines Bauteils aus dem Literatur-Katalog, nach Rolle sortiert
    (Datenblatt, Serien-Datenblatt, Zeichnung …): Treffer über die MPN der DB-Zeile
    (dazu deren base_product/series) und – für Teile ohne DB-Zeile, v.a. die Haupt-ICs –
    über die MPN-Kandidaten aus part/value_display. Je Treffer {key, doc, role, via,
    label, url}; url = Datei in der Bibliothek, sonst Hersteller-Link (oder None)."""
    docs = bibliography.load_documents()
    out = []
    for hit in doclinks.docs_for_part(candidate_mpns(comp), row, docs):
        doc = hit["doc"]
        rev = f" (Rev. {doc['rev']})" if doc.get("rev") else ""
        hit["label"] = (f"{doclinks.ROLE_LABELS.get(hit['role'], hit['role'] or 'Dokument')}: "
                        f"{bibliography.doc_name(hit['key'], doc)}{rev}")
        hit["url"] = bibliography.source_url({"cite": hit["key"]}, docs)
        out.append(hit)
    return out
