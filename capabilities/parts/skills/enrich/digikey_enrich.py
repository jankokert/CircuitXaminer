#!/usr/bin/env python3
"""
skills/enrich/digikey_enrich.py

Enrichment-Skill: reichert library_parts über die Digikey
"Product Information V4"-API zu echten parts/part_params an.

Ablauf pro Kandidat:
1. MPN-Kandidat aus dem library_part ableiten (part_name-Anfang, sonst value_raw).
2. Digikey-Keyword-Suche -> bester Treffer (exakte MPN bevorzugt).
3. Digikey-Kategorie -> unsere Gruppe (category) via schema/digikey_map.json.
4. Digikey-Parameter -> unsere Felder aus schema/fields/, inkl. Einheiten-
   umrechnung (z.B. "500mA" -> 0.5 A, "45mOhm" -> 45 mOhm).
5. Schreiben über partsdb.cli.upsert_records() und Verknüpfung des
   library_part mit der MPN (Rückverfolgbarkeit).

Dieses Skript fasst die Datenbank nie direkt an - alle Schreibzugriffe
laufen über partsdb/cli.py.

Authentifizierung: OAuth2 Client-Credentials (2-legged). Für reine
Produktdaten ist kein User-Login/Redirect nötig. Das Token ist ca. 30
Minuten gültig und wird nur im Speicher gehalten.

Nutzung:
  # 1. Erst ansehen, was gefunden würde (keine API-Calls, kein Schreiben):
  python skills/enrich/digikey_enrich.py --library Referenzen.pal --limit 5 --list-only

  # 2. Testlauf gegen die API, ohne in die DB zu schreiben:
  python skills/enrich/digikey_enrich.py --library Referenzen.pal --limit 5 --dry-run

  # 3. Echter Lauf:
  python skills/enrich/digikey_enrich.py --library Referenzen.pal --limit 5

  # 4. Direkt per HTN, OHNE library_part (projektlokale Teile ohne .pal-Eintrag):
  python skills/enrich/digikey_enrich.py --mpn TPS388C06001 --dry-run
  python skills/enrich/digikey_enrich.py --mpn TPS388C06001

Optionen:
  --part-name NAME   gezielt einzelne library_parts (mehrfach angebbar)
  --library FILE     nur aus dieser .pal-Library
  --mpn HTN          direktes Anreichern per HTN ohne library_part (mehrfach
                     angebbar). Der Datensatz wird unter der angegebenen HTN
                     gespeichert (HTN führend), auch wenn Digikeys orderable MPN
                     abweicht (z.B. TPS388C06001 -> orderable TPS388C06001RTERQ1).
                     Gedacht für die manuelle Ebene: HTN anlegen -> anreichern ->
                     nur noch Spezialfelder als Overlay pflegen (project_parts_manual_layer).
  --limit N          maximale Anzahl Kandidaten (Default 10)
  --list-only        nur Kandidaten + abgeleitete MPN zeigen, keine API-Calls
  --dry-run          API abfragen, Ergebnis zeigen, aber nichts schreiben
  --dump-raw DIR     Roh-JSON der API-Antworten ablegen (zum Verfeinern des Mappings)
"""
import argparse
import json
import re
import sqlite3
import sys
import time
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
from partsdb.cli import (  # noqa: E402
    get_connection,
    link_library_part_to_mpn,
    load_category_schema,
    set_library_part_match_status,
    upsert_records,
)
from partsdb.digikey_values import (  # noqa: E402,F401
    BASE_UNITS,
    SI_PREFIX,
    TARGET_UNIT_FACTOR,
    VALUE_RE,
    parse_value,
    to_target_unit,
)
from partsdb.config import CredentialsMissing  # noqa: E402
from partsdb.digikey_client import (  # noqa: E402
    DigikeyClient,
    RateLimitReached,
    deepest_category,
    digikey_params,
    extract_products,
)

# digikey_map liegt global unter knowledge/ (Monorepo). Fällt auf eine lokale
# Kopie zurück, falls 'parts' eigenständig ohne den Monorepo-Kontext läuft.
_KNOWLEDGE_MAP = BASE_DIR.parent.parent / "knowledge" / "digikey_map.json"
MAP_PATH = _KNOWLEDGE_MAP if _KNOWLEDGE_MAP.exists() else BASE_DIR / "schema" / "digikey_map.json"
CUSTOMERS_DIR = BASE_DIR.parent.parent / "knowledge" / "customers"


def load_mpn_overrides() -> dict[str, dict[str, str]]:
    """Kunden-Overrides Pseudo-Name -> MPN aus knowledge/customers/<kunde>_conventions.json
    (Block 'mpn_overrides', Schlüssel = part_name, ohne Unterschied der Groß-/Klein-
    schreibung). Rückgabe {kunde_klein: {part_name (casefold): mpn}}; fehlende/defekte
    Dateien werden übergangen."""
    out: dict[str, dict[str, str]] = {}
    for f in sorted(CUSTOMERS_DIR.glob("*_conventions.json")):
        try:
            block = json.loads(f.read_text(encoding="utf-8")).get("mpn_overrides") or {}
        except (OSError, ValueError):
            continue
        out[f.name[:-len("_conventions.json")].lower()] = {
            k.casefold(): (v.get("mpn") if isinstance(v, dict) else v)
            for k, v in block.items() if not k.startswith("_")}
    return out


def override_for(row, overrides: dict) -> str | None:
    """Override-MPN eines library_parts-Kandidaten (per customer + part_name) oder None."""
    return (overrides.get(str(row["customer"] or "").lower()) or {}).get(
        str(row["part_name"] or "").casefold())

def load_skip_partitions() -> set[str]:
    """Partitionen der Libraries, die bewusst nicht angereichert werden
    (Platzhalter, als ungültig markierte Bauteile): Liste `enrich_skip_partitions` je
    knowledge/customers/<kunde>_conventions.json, vereinigt."""
    out: set[str] = set()
    for f in sorted(CUSTOMERS_DIR.glob("*_conventions.json")):
        try:
            out |= set(json.loads(f.read_text(encoding="utf-8")).get("enrich_skip_partitions")
                       or ())
        except (OSError, ValueError):
            continue
    return out

# Einheiten, bei denen nur ganze Zahlen sinnvoll sind.
COUNT_UNITS = {None, "", "bit"}

# Speichergröße -> KB. Digikey schreibt sie uneinheitlich, oft mit Byte-Aufbau in
# Klammern ('2MB (2M x 8)', '640K x 8', '512KB'). 1 MB = 1024 KB.
MEM_SIZE_RE = re.compile(r"([\d.]+)\s*([GMK])?B?", re.IGNORECASE)


def parse_mem_kb(raw) -> int | float | None:
    """'2MB (2M x 8)' -> 2048, '640K x 8' -> 640, '512KB' -> 512, 'FLASH (2MB)'
    -> 2048 (Ergebnis in KB). search statt match: die Größe steht nicht immer am
    Anfang (DSPs schreiben 'FLASH (2MB)')."""
    if raw is None:
        return None
    m = MEM_SIZE_RE.search(str(raw).strip())
    if not m or not m.group(1):
        return None
    factor = {"G": 1024 * 1024, "M": 1024, "K": 1, "": 1}[(m.group(2) or "").upper()]
    kb = float(m.group(1)) * factor
    return int(kb) if kb.is_integer() else kb


# --------------------------------------------------------------------------
# Wert-Parsing
# --------------------------------------------------------------------------

def parse_range(text: str) -> tuple[float | None, float | None]:
    """Zerlegt Bereichsangaben wie '-40°C ~ 125°C' oder '3V ~ 17V'.
    Klammerzusätze wie '(TJ)' werden vorher entfernt. Ein Einzelwert mit '(Max)' bzw.
    '(Min)' ist nur die eine Grenze: '150°C (Max)' -> (None, 150)."""
    if not text:
        return None, None
    cleaned = re.sub(r"\([^)]*\)", "", str(text))
    parts = re.split(r"~|\.\.\.|\bto\b", cleaned)
    if len(parts) < 2:
        single = parse_value(cleaned)
        if re.search(r"\(\s*max\s*\)", str(text), re.I):
            return None, single
        if re.search(r"\(\s*min\s*\)", str(text), re.I):
            return single, None
        return single, single
    return parse_value(parts[0]), parse_value(parts[1])


def classify_condition(token: str) -> tuple[str, float] | None:
    """Ordnet einen Bedingungsteil wie '100 mA', '75 V' oder '1MHz' seiner
    physikalischen Größe zu. Reihenfolge: Frequenz (enthält 'hz') vor Strom
    ('a') vor Spannung ('v'), da 'MHz' sonst als Spannung durchginge."""
    v = parse_value(token)
    if v is None:
        return None
    low = token.lower()
    if "hz" in low:
        return "freq", v
    if re.search(r"\d\s*[munpµ]?a\b", low) or low.rstrip().endswith("a"):
        return "current", v
    if "v" in low:
        return "voltage", v
    return None


def split_at(raw) -> tuple[float | None, dict]:
    """Zerlegt 'Wert @ Bedingung[, Bedingung]' in (Hauptwert_SI, {kind: wert}).

    Beispiele:
      '1 V @ 100 mA'      -> (1.0,   {'current': 0.1})
      '5 µA @ 75 V'       -> (5e-6,  {'voltage': 75.0})
      '10pF @ 1V, 1MHz'   -> (1e-11, {'voltage': 1.0, 'freq': 1e6})
      '60pF @ 1MHz'       -> (6e-11, {'freq': 1e6})"""
    parts = str(raw or "").split("@")
    main = parse_value(parts[0]) if parts else None
    conds: dict = {}
    if len(parts) > 1:
        for tok in parts[1].split(","):
            c = classify_condition(tok)
            if c:
                conds.setdefault(c[0], c[1])
    return main, conds


# --------------------------------------------------------------------------
# MPN-Ableitung aus dem library_part
# --------------------------------------------------------------------------

# Gehäuse- und Bauformkürzel, die wie eine Teilenummer aussehen, aber keine
# sind. Ohne diese Bremse würde aus 'LDO_ADP121AUJZ_SOT23-5' das Token
# 'SOT235' als MPN-Kandidat gesucht.
PACKAGE_TOKEN_RE = re.compile(
    r"^(0201|0402|0603|0805|1206|1210|1812|2010|2512|"
    r"SOT\d*|SO\d+|SOIC\d*|SSO\d*|TSSO\w*|MSOP\d*|HVSSOP\d*|QFN\d*|DFN\d*|SON\d*|"
    r"WSON\d*|BGA\d*|CSP\d*|QFP\d*|LQFP\d*|TQFP\d*|DPAK\d*|TO-?\d+|DIP\d*|SIP\d*|"
    r"SC-?70-?\d*|X2QFN\d*|UQFN\d*|VSSOP\d*|VSON\d*|TDFN\d*|LFCSP\d*|PDIP\d*|PLCC\d*)"
    r"(-\d+)?$",                                   # Pinzahl angehängt: 'SOT23-3'
    re.IGNORECASE)


def looks_like_package(token: str) -> bool:
    return bool(PACKAGE_TOKEN_RE.match(token))


# Bauteilart-Präfixe aus der Pulsonix-Namenskonvention. Sie stehen vorne im
# Namen und sind KEINE Teilenummern. Ohne diese Sperre sucht der Importer
# nach 'SPULE' und bekommt von Digikey deutschsprachige Zufallstreffer
# ('SPULEN-KONTAKTENTSTÖRUNG') bzw. bei 'FERRIT' einen beliebigen Ferrit -
# also einen vollständigen, aber falschen Parametersatz.
GENERIC_NAME_PREFIXES = {
    "FERRIT", "FERRITE", "SPULE", "DROSSEL", "TRAFO", "UEBTR", "INDU", "XXXX",
    "CNETZ", "DNETZ", "RNETZ", "LNETZ", "SHLT", "TAST", "EASY", "BALUN",
    "OPTOKOP", "FOTOTRANS",
}


def is_generic_prefix(token: str) -> bool:
    return token.upper() in GENERIC_NAME_PREFIXES


# Leuchtfarben im LED-Namen ('LED_ROT/GRÜN_LSGT77K', 'LED_R+G+B_ASMT-YTB2'), deutsch
# und englisch -> Farbwort, wie es Digikey im Parameter 'Color' führt. Die Farbe ist
# die Identität einer LED: eine grüne und eine rote HSMx-C190 sind verschiedene
# Bauteile. 'GREN' ist ein Tippfehler aus der Library, B/G/R die Kurzform bei RGB.
LED_COLOR_WORDS = {
    "ROT": "red", "RED": "red", "R": "red",
    "GRÜN": "green", "GRUEN": "green", "GREEN": "green", "GREN": "green", "G": "green",
    "BLAU": "blue", "BLUE": "blue", "B": "blue",
    "GELB": "yellow", "YELLOW": "yellow",
    "WEISS": "white", "WEIß": "white", "WHITE": "white",
    "ORANGE": "orange", "AMBER": "amber", "IR": "infrared",
}
LED_TOKEN_RE = re.compile(r"(?:^|[_\s])LED(?=[_\s]|$)", re.IGNORECASE)


def _color_words(token: str) -> set[str] | None:
    """Farben eines Tokens aus Farbwörtern mit '/' oder '+' ('ROT/GRÜN', 'B+G+R',
    'RGB'), sonst None. Einzelbuchstaben zählen nur in einer Kombination."""
    t = token.upper()
    if t == "RGB":
        return {"red", "green", "blue"}
    words = re.split(r"[/+]", t)
    if len(words) == 1 and len(t) == 1:
        return None
    colors = {LED_COLOR_WORDS.get(w) for w in words}
    return None if None in colors else colors


def derive_led_colors(part_name: str) -> set[str] | None:
    """Leuchtfarben aus einem LED-Bauteilnamen ('LED_GREEN_0603_HSMG-C190' ->
    {'green'}); None, wenn der Name keine LED ist oder keine Farbe nennt."""
    if not part_name or not LED_TOKEN_RE.search(part_name):
        return None
    colors = set()
    for tok in re.split(r"[_\s]+", part_name.strip()):
        colors |= _color_words(tok) or set()
    return colors or None


def led_color_matches(colors: set[str], digikey_color) -> bool:
    """Deckt Digikeys 'Color' ('Red, Green', 'Red, Green, Blue (RGB)') alle Farben ab?"""
    text = str(digikey_color or "").lower()
    return all(c in text for c in colors)


# Wert-Token der Pulsonix-Konvention (Buchstabe als Komma): '600R', '2K70',
# 'R800', '10nH0', '1A50', '25%0'. Das sind Bauteilwerte, keine Teilenummern -
# eine Suche danach liefert bestenfalls Zufallstreffer.
# 'R800', '10nH0', '1A50', '25%0'. Zusätzlich Spannungen in der Komma-als-
# Buchstabe-Notation: '10V0', '12V0', '600V', '3V30'. Bei Dioden steht die
# Sperrspannung vorne im Namen ('10V0_BZX384...'); ohne diese Sperre sucht
# der Importer nach '10V0' und findet einen beliebigen Zufallstreffer.
VALUE_TOKEN_RE = re.compile(
    r"^(\d*[RK]\d*|\d*[pnum]H\d*|\d*A\d*|\d+%\d*|\d+[pnum]F\d*|\d+V\d*)$", re.IGNORECASE)


def looks_like_value(token: str) -> bool:
    # Reine Ziffernfolgen sind ausgenommen: '742792693' ist eine echte
    # Würth-Teilenummer und darf nicht als Wert verworfen werden.
    return not token.isdigit() and bool(VALUE_TOKEN_RE.match(token))


# Serienkürzel im Namen einer Magnetik: Buchstaben, dann Ziffern ('LQH3', 'LPS3314',
# 'NLV25T', 'CC2824', 'DO3316P'). Gütefaktor-Angaben ('Q20') sind keine Serie.
SERIES_TOKEN_RE = re.compile(r"^[A-Za-z]{2,}\d+[A-Za-z0-9-]*$")
Q_TOKEN_RE = re.compile(r"^Q\d+$", re.IGNORECASE)


def series_tokens(part_name: str) -> list[str]:
    """Serienkürzel einer Magnetik mit generischem Präfix (SPULE, DROSSEL …) bzw. am
    Namensanfang ('CC2824 _470UH_…'): keine Werte, Gehäuse, Gütefaktoren."""
    tokens = [t for t in re.split(r"[\s_]+", (part_name or "").strip()) if t]
    out = []
    for i, tok in enumerate(tokens):
        if (SERIES_TOKEN_RE.match(tok) and not looks_like_value(tok)
                and not looks_like_package(tok) and not Q_TOKEN_RE.match(tok)
                and not is_generic_prefix(tok)):
            out.append(tok)
    return out


def _value_keyword(value_h: float) -> str:
    """Induktivität als Suchwort, wie Digikey sie schreibt ('470uH', '2.2uH', '10nH')."""
    for unit, f in (("mH", 1e-3), ("uH", 1e-6), ("nH", 1e-9)):
        if value_h >= f * 0.9995:
            return f"{value_h / f:.4g}{unit}"
    return f"{value_h / 1e-12:.4g}pH"


def series_value_keywords(part_name: str) -> list[str]:
    """Suchwörter 'Serie Wert' für Spulen/Drosseln, deren Name nur die Serie nennt."""
    value = derive_passive_value(part_name)
    if not value or value[0] != "inductance":
        return []
    first = re.split(r"[\s_]+", (part_name or "").strip())[0]
    tokens = series_tokens(part_name)
    if not is_generic_prefix(first) and first not in tokens:
        return []
    return [f"{t} {_value_keyword(value[1])}" for t in tokens]


# Strom und DCR im Namen einer Spule: 'A160' = 0,160 A, '2A30' = 2,30 A,
# '12R0' = 12 Ω, 'R082' = 0,082 Ω (Buchstabe als Komma, Pulsonix-Konvention).
CURRENT_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(\d*)A(\d+)(?![A-Za-z0-9])")
DCR_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(\d*)R(\d+)(?![A-Za-z0-9])")


SIZE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(\d{2})(\d{2})(?![A-Za-z0-9])")
TOL_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9,±])(\d*)%(\d*)(?![A-Za-z0-9])")   # '20%0', '%100'
MM_PAIR_RE = re.compile(r"\(([\d.]+)mm x ([\d.]+)mm\)")


def derive_inductor_ratings(part_name: str) -> dict:
    """{'current': A, 'dcr': Ohm, 'size': (a, b), 'makers': {...}} aus dem Namen einer
    Spule — nur, was er nennt. 'size' = die vierstellige Baugröße ('3030', '1008'),
    zu lesen als Zoll-Code (1008 = 0,10" x 0,08") ODER metrisch in Zehntel-mm (3030 =
    3,0 x 3,0 mm); die Library mischt beides. 'makers' = Wörter, die einen Hersteller
    nennen können ('murata', 'Coilcraft', 'Würth')."""
    if derive_passive_value(part_name or "") is None:
        return {}
    out = {}
    m = CURRENT_TOKEN_RE.search(part_name)
    if m:
        out["current"] = _komma(m.group(1), m.group(2))
    m = DCR_TOKEN_RE.search(part_name)
    if m:
        out["dcr"] = _komma(m.group(1), m.group(2))
    m = SIZE_TOKEN_RE.search(part_name)
    if m:
        out["size"] = (int(m.group(1)), int(m.group(2)))
    m = TOL_TOKEN_RE.search(part_name)
    if m and (m.group(1) or m.group(2)):
        out["tolerance"] = _komma(m.group(1), m.group(2))
    makers = {t.casefold() for t in re.split(r"[\s_]+", part_name)
              if t.isalpha() and len(t) >= 3 and not is_generic_prefix(t)}
    if makers:
        out["makers"] = makers
    return out


def _size_matches(size: tuple, product: dict) -> bool | None:
    """Passt die Baugröße aus dem Namen zu Digikeys Abmessung ('3.00mm x 3.00mm')?
    Zoll-Code und metrische Lesart zählen beide; None ohne Abmessung."""
    m = MM_PAIR_RE.search(str(digikey_params(product).get("Size / Dimension") or ""))
    if not m:
        return None
    dims = sorted((float(m.group(1)), float(m.group(2))))
    a, b = size
    for cand in (sorted((a / 10, b / 10)), sorted((a * 0.254, b * 0.254))):
        if all(abs(x - y) <= 0.2 for x, y in zip(cand, dims)):
            return True
    return False


def value_candidate(text: str | None) -> str | None:
    """Der Wert (value_raw) als MPN-Kandidat oder None: erstes Wort ohne Zusätze wie
    'not approved for Assembly-Process' oder ' 3V30'. Kein Kandidat sind Werte
    ('100K'), Bauteilarten ('Trafo EP5 B82804A': sonst würde nach 'Trafo' gesucht und
    ein beliebiger Übertrager importiert), Gehäuse ('PLCC4') und Leuchtfarben
    ('GREEN/RED' bei LEDs)."""
    cleaned = re.split(r"[\s_]+", str(text or "").strip())[0]
    if (len(cleaned) >= 4 and not looks_like_value(cleaned)
            and not is_generic_prefix(cleaned) and not looks_like_package(cleaned)
            and _color_words(cleaned) is None):
        return cleaned
    return None


def looks_like_mpn(token: str) -> bool:
    """Sieht ein Abschnitt eines Werts wie eine Teilenummer aus? JEDEC-Nummer ('1N5822')
    oder Buchstabe vor einer Ziffer und mindestens zwei Buchstaben ('SS34', 'IR333-A');
    nicht Zahl mit Einheit ('6.3V', '25ppm', '47uF') oder Maß ('5x3.2mm'), nicht
    Gehäuse-Kürzel mit einem Buchstaben ('C0805')."""
    t = str(token or "")
    if re.match(r"\d[A-Za-z]\d{3,}", t):              # JEDEC: 1N5822, 2N7002
        return True
    return bool(re.search(r"[A-Za-z].*\d", t)
                and len(re.findall(r"[A-Za-z]", t)) >= 2
                and not re.fullmatch(r"[\d.,]+[A-Za-zµ%]+", t)
                and not re.match(r"\d+(\.\d+)?x\d", t))


def split_bracket(text: str | None) -> list[str]:
    """'X(Y)' -> ['X', 'Y'], sonst [text]: Wert bzw. Name mit einer Angabe in Klammern
    (Bauform, Hersteller-Teilenummer, Bestellnummer) — beide Teile sind Kandidaten."""
    text = str(text or "").strip()
    m = re.match(r"^([^()]+?)\s*\(([^()]+)\)\s*$", text)
    return [m.group(1).strip(), m.group(2).strip()] if m else ([text] if text else [])


# Spannungscode in einer Typnummer (Z-Dioden 'BZX84C4V7', 'BZM55B5V1', 'MM5Z4V3';
# TVS 'SMAJ6.5A', 'SMAJ12A'). Libraries schreiben ihn gern mit fester Nachkommastelle
# wie im Bauteilnamen ('BZM55B5V10', 'BZX384C10V0', 'SMAJ6V50A'), die Hersteller nicht:
# nachgestellte Nullen entfallen, ganze Spannungen stehen ohne 'V' ('BZX384C10'), TVS
# schreiben den Punkt ('SMAJ6.5A'). Vor dem Code steht ein Buchstabe oder Bindestrich,
# danach höchstens zwei Buchstaben ('A' unidirektional, 'C'/'CA' bidirektional).
EMBEDDED_VCODE_RE = re.compile(
    r"^(?P<stem>.*?[A-Za-z-])(?P<whole>\d{1,3})V(?P<frac>\d{1,3})(?P<suffix>[A-Za-z]{0,2})$")
# Vollständige Typnummer vor dem Code: Buchstabe, mindestens vier Ziffern, ein bis zwei
# Buchstaben ('ZM4733A', '1N4733A'). Sie nennt die Spannung schon selbst — ein angehängter
# Code ('ZM4733A5V10') ist dann nur die Library-Schreibweise. Serienkürzel wie 'BZM55B',
# 'BZX84C', 'MM5Z' brauchen den Code dagegen.
FULL_TYPE_RE = re.compile(r"[A-Za-z]\d{4,}[A-Za-z]{1,2}-?$")


def voltage_code_candidates(token: str) -> list[str]:
    """Hersteller-Schreibweisen einer Typnummer mit angehängtem Spannungscode, beste
    zuerst; [] ohne Code. 'BZM55B5V10' -> ['BZM55B5V1'], 'BZX384C10V0' -> ['BZX384C10'],
    'ZM4733A5V10' -> ['ZM4733A'], 'SMAJ6V50A' -> ['SMAJ6V5A', 'SMAJ6.5A'].
    Allgemeines Branchenwissen (wie netname_volt.part_vcode), keine Kunden-Konvention."""
    m = EMBEDDED_VCODE_RE.match(str(token or ""))
    if not m:
        return []
    stem, whole, suffix = m.group("stem"), m.group("whole"), m.group("suffix")
    frac = m.group("frac").rstrip("0")
    if FULL_TYPE_RE.search(stem):
        return [stem.rstrip("-")]
    out = [f"{stem}{whole}V{frac}{suffix}" if frac else f"{stem}{whole}{suffix}"]
    if frac and suffix:                     # Punkt nur bei TVS ('SMAJ6.5A', 'P6KE6.8CA')
        out.append(f"{stem}{whole}.{frac}{suffix}")
    return [c for c in out if c.upper() != token.upper()]


def derive_mpn_candidates(part_name: str, value_raw: str | None,
                          split_name: bool = True) -> list[str]:
    """Liefert MPN-Kandidaten in absteigender Qualität.

    Der erste Token des part_name ist bei dieser Library oft die
    vollständige, bestellbare MPN inkl. Package-Suffix
    (z.B. 'TPS7A4401DGQR ADJ HVSSOP10 LDO' -> 'TPS7A4401DGQR'),
    während value_raw meist nur die Basisnummer enthält ('TPS7A4401').
    `split_name=False`: der Name ist schon zerlegt (Konvention `part_name_regex`) und
    wird nur noch an Leerzeichen getrennt — 'MICRO_SD' bleibt ganz, statt 'MICRO'."""
    candidates = []
    sep = r"[\s_]+" if split_name else r"\s+"

    first_token = re.split(sep, part_name.strip())[0] if part_name else ""
    if len(first_token) >= 4 and not is_generic_prefix(first_token) and not looks_like_value(first_token):
        candidates.append(first_token)

    # Magnetik/Passive mit generischem Namenspräfix (TRAFO, DROSSEL, FERRIT, ...):
    # die eigentliche MPN ist die eingebettete Hersteller-Bestellnummer - eine
    # reine Ziffernfolge (z.B. Würth '760390015'). value_raw nennt dort oft nur
    # den zugehörigen Treiber-Chip ('SN6501'), der in die Irre führt. Solche
    # Bestellnummern deshalb vorrangig, noch vor value_raw, als Kandidat setzen.
    if is_generic_prefix(first_token):
        for tok in re.split(r"[\s_]+", part_name.strip()):
            if tok.isdigit() and len(tok) >= 6:
                candidates.append(tok)

    # Steht nur die Serie im Namen ('SPULE_100uH_3030_A260_1R90_20%0_murata_LQH3'),
    # trifft die Suche nach der Serie allein eine beliebige Auswahl ihrer Varianten.
    # Serie + Wert ('LQH3 100uH') findet bei Digikey die Varianten mit diesem Wert;
    # welche davon gemeint ist, entscheiden danach Strom und DCR aus dem Namen.
    # Ist das erste Token selbst die Serie ('CC2824 _470UH_…'), geht 'Serie Wert' vor.
    keywords = series_value_keywords(part_name)
    if is_generic_prefix(first_token):
        candidates.extend(keywords)
    else:
        candidates[0:0] = keywords

    # Der Wert, bei 'X(Y)' beide Teile ('BH10S(B-D-02x5-LF)'). Zählt der Wert mehrere
    # Angaben auf ('1N5822/SS34/SMA', '600R/2A/UPZ2012E-601-2R0TF', 'TB2 DG306-5.0-2P'),
    # sind auch die einzelnen Abschnitte Kandidaten — Werte, Gehäuse, Farben und
    # Bauteilarten fallen wie beim ganzen Wert heraus.
    for part in split_bracket(value_raw):
        cand = value_candidate(part)
        if cand:
            candidates.append(cand)
        pieces = [t for t in re.split(r"[/\s]+", part) if t]
        if len(pieces) > 1:
            candidates += [c for c in map(value_candidate, pieces) if c and looks_like_mpn(c)]

    # Bei Passiven steht die Herstellernummer am ENDE des Namens, nicht am
    # Anfang: 'FERRIT_2K20_0603_742792693'. Vorne steht
    # dort nur die Bauteilart. Deshalb auch das letzte Token prüfen - aber
    # nach den vorderen Kandidaten, damit die IC-Zuordnung unberührt bleibt.
    tokens = [t for t in re.split(sep, (part_name or "").strip()) if t]
    if len(tokens) > 1:
        last = tokens[-1]
        if (len(last) >= 5 and any(c.isdigit() for c in last)
                and not looks_like_package(last)):
            candidates.append(last)

    # Typnummer mit Spannungscode in Library-Schreibweise ('BZM55B5V10'): die
    # Hersteller-Schreibweisen ('BZM55B5V1') direkt hinter der Library-Fassung.
    for token in list(candidates):
        if " " not in token:
            i = candidates.index(token) + 1
            candidates[i:i] = voltage_code_candidates(token)

    # Letzter Versuch: Basisnummer ohne angehängtes Gehäuse-/Grade-Kürzel.
    # In der Library steht z.B. 'LT8606MSE', bestellbar ist aber 'LT8606EMSE#PBF'
    # - die Suche nach 'LT8606' findet die tatsächlichen Varianten.
    for token in list(candidates):
        if " " in token:                       # 'Serie Wert' ist schon die engste Suche
            continue
        base = re.sub(r"[A-Za-z]+$", "", token).rstrip("-")
        if len(base) >= 4 and base != token and any(c.isdigit() for c in base):
            candidates.append(base)

    seen, unique = set(), []
    for c in candidates:
        if c.upper() not in seen:
            seen.add(c.upper())
            unique.append(c)
    return unique


# Felder eines Bauteils, aus denen MPN-Kandidaten kommen (Reihenfolge = Vorgabe, wenn die
# Konvention keine `mpn_sources` nennt): Name (zerlegt nach der Konvention, sonst der
# ganze Bauteilname), Wert, Angabe in der Klammer des Bauteilnamens (`part_package`).
MPN_SOURCES = ("name", "value", "package")


def mpn_candidates(part_name: str | None, value_raw: str | None = None,
                   name: str | None = None, package: str | None = None,
                   sources=None) -> list[str]:
    """Alle MPN-Kandidaten eines Bauteils in der Reihenfolge der Quellen `sources`
    (Felder aus MPN_SOURCES; Vorgabe MPN_SOURCES). `name` = Name aus der Zerlegung nach
    der Konvention (L1 `part_label`): er wird nicht mehr am '_' getrennt. `package` =
    Klammerangabe des Bauteilnamens (L1 `part_package`): Kandidat nur, wenn sie wie eine
    Teilenummer aussieht (Ziffer enthalten, kein Gehäuse wie 'QFN32'/'SOT23-3')."""
    out = []
    for src in sources or MPN_SOURCES:
        if src == "name":
            if name:
                out += derive_mpn_candidates(name, None, split_name=False)
            elif part_name:
                out += derive_mpn_candidates(part_name, None)
        elif src == "value":
            out += derive_mpn_candidates("", value_raw)
        elif src == "package":
            pkg = str(package or "").strip()
            if (len(pkg) >= 5 and any(c.isdigit() for c in pkg) and " " not in pkg
                    and not looks_like_package(pkg)):
                out.append(pkg)
    seen, unique = set(), []
    for c in out:
        if c.upper() not in seen:
            seen.add(c.upper())
            unique.append(c)
    return unique


DIODE_CONFIGURATIONS = (("common anode", "common_anode"), ("common cathode", "common_cathode"),
                        ("series", "series"), ("independent", "independent"))


def parse_diode_configuration(raw) -> tuple[str | None, int | None]:
    """DigiKey 'Diode Configuration' -> (Verschaltung, Anzahl Dioden):
    '1 Pair Common Anode' -> ('common_anode', 2), '2 Independent' -> ('independent', 2),
    '1 Pair Series Connection' -> ('series', 2). (None, None), wenn unbekannt."""
    text = str(raw or "").strip().lower()
    config = next((v for k, v in DIODE_CONFIGURATIONS if k in text), None)
    m = re.match(r"(\d+)\s*(pairs?)?", text)
    count = None
    if m:
        count = int(m.group(1)) * (2 if m.group(2) else 1)
    return config, count


# --------------------------------------------------------------------------
# Digikey-Antwort -> normalisierter Record
# --------------------------------------------------------------------------

# Kein \b verwenden: der Unterstrich zählt in Regex als Wortzeichen, dadurch
# gäbe es zwischen '_' und '2' in '_2V50_' keine Wortgrenze und das Muster
# würde nie greifen. Deshalb explizit auf "kein Buchstabe/Ziffer" prüfen.
VOLTAGE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(\d{1,2})V(\d{1,3})(?![A-Za-z0-9])", re.IGNORECASE)

# 'ADJ' im Bauteilnamen kennzeichnet die einstellbare Variante. Gleiche
# Fallstricke wie oben: '_ADJ_' hat wegen des Unterstrichs keine Wortgrenze.
ADJ_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])ADJ(?![A-Za-z0-9])", re.IGNORECASE)

# Evaluierungsboards/Kits tragen dieselbe Basisnummer wie der Chip, sind aber
# keine Bauteile - sie dürfen bei der Variantenwahl nicht gewinnen.
NON_PART_RE = re.compile(r"\b(EVM|EVAL|EVB|DEMO|KIT|BRD|BOARD)\b|EVM|EVAL", re.IGNORECASE)


def derive_target_voltage(part_name: str) -> float | None:
    """Liest die Ausgangsspannung aus der Pulsonix-Namenskonvention.

    '..._2V50_SOT235' -> 2.5, '..._3V30_...' -> 3.3, '..._2V048_...' -> 2.048.
    Nötig, weil eine Basis-MPN wie 'ADP121AUJZ' bei Digikey auf viele
    Spannungsvarianten passt und sonst die falsche gewählt wird."""
    if not part_name:
        return None
    m = VOLTAGE_TOKEN_RE.search(part_name)
    if not m:
        return None
    try:
        return float(f"{m.group(1)}.{m.group(2)}")
    except ValueError:
        return None


# SMD-Gehäusekürzel. Werden ZUERST geprüft, weil sie eindeutig sind.
SMD_FOOTPRINT_RE = re.compile(
    r"(SOT|SO\d|SSO|TSSO|MSOP|HVSSOP|QFN|DFN|SON|BGA|CSP|SC-?70|QFP|LGA|"
    r"D-?PAK|D2-?PAK|WSON|Q\dFN|D\dFN|UQ\dFN|X2|SOIC|TSOP|LLP|WLP)", re.IGNORECASE)

# Bedrahtete Gehäuse. Die TO-Nummern sind bewusst einzeln aufgezählt statt
# als TO-\d+: die JEDEC-Nummern der TO-Familie umfassen BEIDE Montagearten -
# TO-236 ist SOT-23 und TO-252 ist DPAK, also SMD. Ein pauschales Muster
# würde diese fälschlich als bedrahtet einstufen.
THT_FOOTPRINT_RE = re.compile(
    r"(?<![A-Z0-9])(P?DIP|SIP|ZIP|THT|RM\d|"
    r"TO-?(3|5|18|39|66|92|126|127|202|218|220|247|248|264)(?![0-9]))",
    re.IGNORECASE)


def derive_expected_mounting(part_name: str, footprint: str | None) -> str | None:
    """Leitet aus Footprint bzw. Bauteilnamen ab, ob SMD oder bedrahtet
    gemeint ist. Nötig, weil viele Bausteine in beiden Varianten existieren
    (z.B. MCP3202 als 8-SOIC und als 8-PDIP) und sich die MPN nur im Suffix
    unterscheidet.

    SMD wird zuerst geprüft: Pulsonix hängt an den Footprintnamen oft die
    JEDEC-Bezeichnung an ('SOT23_TO-236-AB'), und die TO-Nummer darin darf
    nicht als 'bedrahtet' fehlgedeutet werden."""
    text = f"{footprint or ''} {part_name or ''}"
    if SMD_FOOTPRINT_RE.search(text):
        return "SMD"
    if THT_FOOTPRINT_RE.search(text):
        return "THT"
    return None


# Wert-Token der Pulsonix-Konvention, Buchstabe als Komma:
#   Impedanz  '600R' = 600 Ohm, '2K20' = 2200 Ohm, 'R800' = 0,8 Ohm
#   Induktivität '10uH0' = 10 uH, '1nH30' = 1,3 nH, '1mH00' = 1 mH
PASSIVE_OHM_RE = re.compile(r"(?<![A-Za-z0-9])(\d*)([RK])(\d*)(?![A-Za-z0-9])")
PASSIVE_IND_RE = re.compile(r"(?<![A-Za-z0-9])(\d*)([pnum])H(\d*)(?![A-Za-z0-9])", re.IGNORECASE)
IND_PREFIX_FACTOR = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}


def _komma(vor: str, nach: str) -> float:
    return float(f"{vor or '0'}.{nach or '0'}")


def derive_passive_value(part_name: str) -> tuple[str, float] | None:
    """Liest Impedanz bzw. Induktivität aus dem Bauteilnamen.

    Nötig, weil in der Library oft nur die Serie steht ('BLM18EG'), die bei
    Digikey auf Dutzende Varianten mit unterschiedlichen Werten passt. Ohne
    diesen Abgleich würde für 'FERRIT_100R_...' die 220-Ohm-Variante gewählt.

    Liefert ('inductance', Wert in H) oder ('impedance', Wert in Ohm)."""
    if not part_name:
        return None

    # Mehrfachwicklungen werden als '2x10mH' bzw. '2xR550' geschrieben. Der
    # Zähler gehört nicht zum Wert - ohne ihn zu entfernen, greift die
    # Wortgrenze nicht und der Wert bliebe ungeprüft.
    part_name = re.sub(r"(?<![A-Za-z0-9])\d+[xX](?=[\dRK])", "", part_name)

    m = PASSIVE_IND_RE.search(part_name)
    if m:
        faktor = IND_PREFIX_FACTOR.get(m.group(2).lower())
        if faktor:
            return "inductance", _komma(m.group(1), m.group(3)) * faktor

    for m in PASSIVE_OHM_RE.finditer(part_name):
        vor, einheit, nach = m.group(1), m.group(2).upper(), m.group(3)
        if not vor and not nach:
            continue
        wert = _komma(vor, nach) * (1000 if einheit == "K" else 1)
        return "impedance", wert
    return None


def _digikey_inductance(product: dict) -> float | None:
    dk = digikey_params(product)
    if dk.get("Inductance"):
        return parse_value(dk["Inductance"])
    roh = dk.get("Inductance @ Frequency")          # Gleichtaktdrosseln: '470 µH @ 100 kHz'
    return parse_value(str(roh).split("@")[0]) if roh else None


def _digikey_impedance(product: dict) -> float | None:
    roh = digikey_params(product).get("Impedance @ Frequency")
    return parse_value(str(roh).split("@")[0]) if roh else None


def name_voltage_fits(target: float, exact: list, breakdown_min: float | None = None) -> bool | None:
    """Passt die Spannung aus dem Bauteilnamen (`target`, V) zum Bauteil? `exact` = die
    Werte, die der Code genau nennen kann (Ausgangsspannung eines Reglers, Zenerspannung,
    Arbeitsspannung einer TVS-Diode); `breakdown_min` = Mindest-Durchbruchspannung einer
    TVS-Diode, deren Name die Nenn-Durchbruchspannung trägt ('TGL34-6.8CA': 6,8 V nominal,
    6,45 V min; Toleranz bis 10 %). None = das Bauteil nennt keinen Vergleichswert."""
    values = [v for v in exact if v is not None]
    if not values and breakdown_min is None:
        return None
    if any(abs(v - target) < 0.02 for v in values):
        return True
    return breakdown_min is not None and breakdown_min <= target <= breakdown_min * 1.12


def _name_voltage_fits(product: dict, target: float) -> bool | None:
    """`name_voltage_fits` mit den DigiKey-Parametern eines Treffers."""
    dk = digikey_params(product)
    exact = [parse_value(dk.get(k)) for k in ("Voltage - Output (Min/Fixed)",
                                              "Voltage - Zener (Nom) (Vz)",
                                              "Voltage - Reverse Standoff (Typ)")]
    return name_voltage_fits(target, exact, parse_value(dk.get("Voltage - Breakdown (Min)")))


def _digikey_dcr(product: dict) -> float | None:
    dk = digikey_params(product)
    roh = dk.get("DC Resistance (DCR)") or dk.get("DC Resistance (DCR) (Max)")
    return parse_value(str(roh).replace("Max", "").strip()) if roh else None


def _digikey_currents(product: dict) -> list[float]:
    dk = digikey_params(product)
    out = []
    for key in ("Current Rating (Amps)", "Current - Saturation (Isat)", "Current Rating (Max)"):
        v = parse_value(dk.get(key)) if dk.get(key) not in (None, "-") else None
        if v is not None:
            out.append(v)
    return out


def _close(a: float, b: float, rel: float = 0.05) -> bool:
    return abs(a - b) <= max(abs(b) * rel, 1e-12)


def pick_best_match(products: list[dict], mpn: str, **kw) -> dict | None:
    """Die passendste Variante (erste von `rank_matches`)."""
    ranked = rank_matches(products, mpn, **kw)
    return ranked[0][1] if ranked else None


def clone_set(dk_map: dict) -> set[str]:
    """Clone-Hersteller aus der DigiKey-Zuordnung (`clone_manufacturers.names`), klein."""
    return {str(n).casefold() for n in (dk_map.get("clone_manufacturers") or {}).get("names", [])}


def is_clone(product: dict, clone_makers: set[str]) -> bool:
    """Stammt der Treffer von einem Clone-Hersteller?"""
    maker = str((product.get("Manufacturer") or {}).get("Name") or "").casefold().strip()
    return bool(maker) and maker in clone_makers


def rank_matches(products: list[dict], mpn: str,
                 target_voltage: float | None = None,
                 adjustable: bool = False,
                 known_categories: set | None = None,
                 expected_mounting: str | None = None,
                 passive_value: tuple[str, float] | None = None,
                 led_colors: set[str] | None = None,
                 ratings: dict | None = None,
                 clone_makers: set[str] | None = None) -> list[tuple]:
    """Bewertet die Varianten per Punktesystem: [(Punkte, Produkt)], beste zuerst.

    Reine MPN-Gleichheit genügt nicht: Basis-MPNs treffen oft mehrere
    Spannungsvarianten desselben Bausteins und zusätzlich Evaluierungsboards.
    Deshalb fließen die im Bauteilnamen kodierte Ausgangsspannung, das Kürzel
    'ADJ', bei Spulen Strom und DCR (`ratings`) und die Digikey-Kategorie mit ein;
    abgekündigte Varianten zählen weniger, Nachbauten (`clone_makers`, Herstellernamen
    klein geschrieben, aus `clone_set`) deutlich weniger als jedes Original."""
    if not products:
        return []
    # Gesucht als 'Serie Wert': nur Varianten der Serie zählen — eine MPN, die nicht
    # mit der Serie beginnt, ist ein Nachbau eines anderen Herstellers (CTDO3316PF
    # statt Coilcraft DO3316P) oder ein Zufallstreffer der Beschreibung.
    if " " in mpn:
        series = mpn.split()[0].upper().replace("-", "")
        products = [p for p in products if str(p.get("ManufacturerProductNumber") or "")
                    .upper().replace("-", "").startswith(series)]

    def norm(text: str) -> str:
        return re.sub(r"[-+\s]", "", str(text or "").upper())

    target = norm(mpn)

    def score(p: dict) -> tuple:
        raw_pn = str(p.get("ManufacturerProductNumber") or "")
        pn = norm(raw_pn)
        s = 0
        if pn == target:
            s += 100
        elif pn.startswith(target):
            s += 50

        if NON_PART_RE.search(raw_pn):
            s -= 200

        # Nachbau unter der kurzen Grundnummer (Clone-Hersteller): nie vor einem Original,
        # auch wenn seine MPN exakt passt.
        if clone_makers and is_clone(p, clone_makers):
            s -= 150

        # Treffer ganz ohne Parameter sind für uns wertlos (kommt bei sehr
        # neuen Bauteilen vor, die Digikey noch nicht parametrisiert hat).
        if not (p.get("Parameters") or []):
            s -= 150

        # Ein Treffer in einer Kategorie, die wir gar nicht führen, ist fast
        # immer ein Zubehörteil oder ein falsch getroffener Baustein.
        if known_categories is not None:
            if (deepest_category(p.get("Category")) or "") not in known_categories:
                s -= 80

        dk = digikey_params(p)
        otype = str(dk.get("Output Type", "")).strip().lower()

        if target_voltage is not None:
            fits = _name_voltage_fits(p, target_voltage)
            if fits:
                s += 60
            elif fits is not None:
                s -= 30
        if adjustable and otype.startswith("adjustable"):
            s += 40
        elif adjustable and otype == "fixed":
            s -= 20

        # Bei Passiven steht in der Library oft nur die Serie. Der Wert aus
        # dem Bauteilnamen entscheidet dann, welche Variante gemeint ist.
        if passive_value:
            art, soll = passive_value
            ist = _digikey_inductance(p) if art == "inductance" else _digikey_impedance(p)
            if ist is not None:
                if abs(ist - soll) <= max(abs(soll) * 0.02, 1e-15):
                    s += 120
                else:
                    s -= 90

        # Bei LEDs ist die Farbe die Identität (wie der Wert bei Passiven).
        if led_colors and dk.get("Color"):
            s += 120 if led_color_matches(led_colors, dk.get("Color")) else -90

        # Bedrahtet und SMD sind bei gleicher Basisnummer verschiedene
        # Bauteile - eine falsche Montageart ist im Layout unbrauchbar.
        if expected_mounting:
            mount = str(dk.get("Mounting Type", "")).strip().lower()
            if mount:
                is_smd = mount.startswith("surface")
                if (expected_mounting == "SMD") == is_smd:
                    s += 35
                else:
                    s -= 70

        # Spulen: Strom (Nenn- oder Sättigungsstrom) und DCR aus dem Namen trennen die
        # Varianten gleicher Induktivität ('A260_1R90' -> 0,26 A, 1,9 Ω).
        if ratings:
            if "dcr" in ratings:
                dcr = _digikey_dcr(p)
                if dcr is not None:
                    s += 40 if _close(dcr, ratings["dcr"]) else -40
            if "current" in ratings:
                cur = _digikey_currents(p)
                if cur:
                    s += 40 if any(_close(c, ratings["current"]) for c in cur) else -40
            if "size" in ratings:
                fits = _size_matches(ratings["size"], p)
                if fits is not None:
                    s += 30 if fits else -60
            if "tolerance" in ratings:
                tol = parse_value(dk.get("Tolerance")) if dk.get("Tolerance") else None
                if tol is not None:
                    s += 20 if _close(abs(tol), ratings["tolerance"], 0.01) else -20
            maker = str((p.get("Manufacturer") or {}).get("Name") or "").casefold()
            if any(w in maker for w in ratings.get("makers", ())):
                s += 30


        status = str((p.get("ProductStatus") or {}).get("Status") or "").lower()
        if status in ("obsolete", "discontinued at digi-key", "last time buy"):
            s -= 25

        # Bei Gleichstand die kürzere MPN bevorzugen (näher an der Basisnummer).

        return (s, -len(pn))

    seen, ranked = set(), []
    for p in sorted(products, key=score, reverse=True):
        pn = str(p.get("ManufacturerProductNumber") or "")
        if pn not in seen:                   # Digikey liefert Verpackungen doppelt
            seen.add(pn)
            ranked.append((score(p), p))
    return ranked


def resolve_category(product: dict, dk_map: dict) -> tuple[str | None, str | None]:
    """Bestimmt (Digikey-Kategorie, unsere Gruppe). Grundlage ist die 1:1-
    category_map. Wirft Digikey aber mehrere unserer Gruppen in EINE Kategorie
    (z.B. RS485/CAN-Treiber UND Ethernet-PHYs unter 'Drivers, Receivers,
    Transceivers'), verfeinert 'category_refine' anhand eines Parameterwerts:
    die erste passende Regel gewinnt, sonst bleibt es bei category_map."""
    dk_category = deepest_category(product.get("Category"))
    category = dk_map["category_map"].get(dk_category or "")
    rules = dk_map.get("category_refine", {}).get(dk_category or "")
    if isinstance(rules, list):
        dk = digikey_params(product)
        for rule in rules:
            value = str(dk.get(rule["when_param"], "")).lower()
            if rule["contains"].lower() in value:
                category = rule["category"]
                break
    return dk_category, category


def clean_text(value) -> str:
    """Bereinigt Digikey-Textwerte für die Ablage.

    Marken-Symbole (®, ™, ©) sind für die Suche reines Rauschen und führen
    dazu, dass 'TMLF' das Gehäuse '6-TMLF® (2x2)' nicht findet."""
    text = str(value or "")
    for symbol in ("®", "™", "©"):
        text = text.replace(symbol, "")
    return re.sub(r"\s{2,}", " ", text).strip()


def resolve_enum(raw, value_map: dict) -> str | None:
    """Übersetzt einen Digikey-Text über eine Wertetabelle in unser Enum.

    Digikey hängt gerne Zusätze an ('Surface Mount, Wettable Flank',
    'Isolated Module'), deshalb nach der exakten Suche auch prüfen, ob der
    Text mit einem Schlüssel beginnt oder ihn enthält. Längste Schlüssel
    zuerst, damit spezifischere Einträge gewinnen."""
    text = str(raw or "").strip().lower()
    if not text:
        return None
    if text in value_map:
        return value_map[text]
    for key in sorted(value_map, key=len, reverse=True):
        if text.startswith(key) or key in text:
            return value_map[key]
    return None


def resolve_topology(raw, topology_map: dict) -> str | None:
    """Ordnet die Digikey-Topologieangabe unserem Enum zu.

    Digikey schreibt teils 'Step-Up (Boost)' oder 'Step-Down (Buck)'. Deshalb
    erst den Klammerzusatz entfernen und exakt suchen, sonst als Teilstring.
    Die längsten Schlüssel zuerst prüfen, damit 'buck-boost' nicht
    fälschlich als 'buck' erkannt wird."""
    text = re.sub(r"\([^)]*\)", "", str(raw or "")).strip().lower()
    if not text:
        return None
    if text in topology_map:
        return topology_map[text]
    for key in sorted(topology_map, key=len, reverse=True):
        if key in text:
            return topology_map[key]
    return None


def map_parameters(product: dict, category: str, dk_map: dict, schema: dict) -> tuple[dict, list[str]]:
    """Übersetzt die Digikey-Parameterliste in unsere Schemafelder.

    Grundregel: der erste Treffer für ein Feld gewinnt. Die Reihenfolge im
    Mapping ist deshalb nach Datenqualität sortiert - z.B. liefert
    'Current - Quiescent (Iq)' den echten Ruhestrom, 'Current - Supply (Max)'
    nur eine Obergrenze; ersteres darf nicht überschrieben werden."""
    pmaps = dk_map["parameter_map"]
    own = pmaps.get(category, {})
    if isinstance(own, str):                      # Verweis auf einen gemeinsamen Block ("_memory")
        own = pmaps.get(own, {})
    pmap = dict(pmaps.get("_common", {}))
    pmap.update(own)
    field_specs = schema["fields"]
    dk = digikey_params(product)

    params: dict = {}
    unmapped: list[str] = []
    package_fallback: str | None = None

    # Vorab bestimmen, ob der Ausgang fest oder einstellbar ist. Davon hängt
    # ab, wohin 'Voltage - Output (Min/Fixed)' gehört: bei Fixed-Typen ist es
    # die feste Ausgangsspannung, bei einstellbaren die untere Grenze.
    output_type = dk_map["output_type_map"].get(str(dk.get("Output Type", "")).strip().lower())

    # Die Versorgungsspannung heißt je nach Digikey-Kategorie anders. Erste
    # brauchbare Angabe in dieser Reihenfolge gewinnt: Load-Switches ohne
    # eigene Logikversorgung melden 'Voltage - Supply' als "Not Required",
    # dort ist die geschaltete Lastspannung zugleich die Betriebsspannung.
    supply_raw = None
    for key in ("Voltage - Supply (Vcc/Vdd)", "Voltage - Supply, Analog",
                "Voltage - Supply", "Voltage - Input", "Voltage - Load"):
        candidate = dk.get(key)
        text = str(candidate or "").strip().lower()
        if candidate and text != "-" and "not required" not in text:
            supply_raw = candidate
            break

    def set_number(field: str, raw_value, unit_source: str | None = None):
        spec = field_specs.get(field)
        if spec is None or field in params:
            return
        value = to_target_unit(parse_value(raw_value), unit_source or spec.get("unit"))
        if value is None:
            return
        # Zählgrößen (channels, Auflösung in Bit) als Ganzzahl ablegen -
        # '24' ist die richtige Darstellung, nicht '24.0'.
        if spec.get("unit") in COUNT_UNITS and float(value).is_integer():
            value = int(value)
        params[field] = value

    for name, raw in dk.items():
        target = pmap.get(name)
        if target is None:
            unmapped.append(f"{name} = {raw}")
            continue
        if target == "__ignore":
            continue

        if target == "__temp_range":
            tmin, tmax = parse_range(raw)
            if tmin is not None and "operating_temp_min" in field_specs:
                params.setdefault("operating_temp_min", to_target_unit(tmin, "degC"))
            if tmax is not None and "operating_temp_max" in field_specs:
                params.setdefault("operating_temp_max", to_target_unit(tmax, "degC"))

        elif target == "__supply_range":
            # Manche Bausteine geben mehrere Versorgungsfenster an, z.B.
            # '1.71V ~ 1.89V, 2.25V ~ 5.5V' (ISO7021: Low-Voltage-Modus plus
            # regulärer Bereich). parse_range läse nur bis zum ersten '~' und
            # bekäme fälschlich 1.71..1.89. Hier den Gesamtbereich über alle
            # genannten Spannungen bilden (kleinste Min, größte Max).
            supply_nums = [parse_value(t) for t in re.split(r"[,~]|\bto\b", str(supply_raw or ""))]
            supply_nums = [n for n in supply_nums if n is not None]
            vmin = min(supply_nums) if supply_nums else None
            vmax = max(supply_nums) if supply_nums else None
            if vmin is not None and "supply_voltage_min" in field_specs:
                params.setdefault("supply_voltage_min", to_target_unit(vmin, "V"))
            if vmax is not None and "supply_voltage_max" in field_specs:
                params.setdefault("supply_voltage_max", to_target_unit(vmax, "V"))

        elif target == "__impedance_at_freq":
            # Ferrite geben beides in einem Feld an: '220 Ohms @ 100 MHz'.
            # Beide Teile sind für die Suche nötig, denn eine Impedanzangabe
            # ohne die zugehörige Frequenz ist wertlos.
            teile = str(raw or "").split("@")
            wert = parse_value(teile[0]) if teile else None
            if wert is not None and "impedance" in field_specs:
                params.setdefault("impedance", to_target_unit(wert, "Ohm"))
            if len(teile) > 1 and "impedance_freq" in field_specs:
                freq = parse_value(teile[1])
                if freq is not None:
                    params.setdefault("impedance_freq", to_target_unit(freq, "MHz"))

        elif target in ("__uni_channels", "__bi_channels"):
            # Bei TVS sagt schon der Feldname die Richtung: es gibt entweder
            # 'Unidirectional Channels' oder 'Bidirectional Channels'. Der Wert
            # ist die Kanalzahl.
            richtung = "unidirectional" if target == "__uni_channels" else "bidirectional"
            if "tvs_direction" in field_specs:
                params.setdefault("tvs_direction", richtung)
            n = parse_value(raw)
            if n is not None and "channels" in field_specs:
                params.setdefault("channels", int(n) if float(n).is_integer() else n)

        elif target == "__vf_point":
            # Flussspannung mit Arbeitspunkt: '1 V @ 100 mA'. Als Punkt in die
            # Liste vf_points (arbeitspunktabhängige Kennlinie) und zusätzlich
            # flach nach vf/vf_if für die schnelle Suche.
            vf, cond = split_at(raw)
            if vf is not None and "vf_points" in field_specs:
                strom = cond.get("current")
                punkt = {"vf": to_target_unit(vf, "V")}
                if strom is not None:
                    punkt["if"] = to_target_unit(strom, "A")
                params.setdefault("vf_points", []).append(punkt)
                params.setdefault("vf", punkt["vf"])
                if strom is not None:
                    params.setdefault("vf_if", punkt["if"])

        elif target == "__leakage":
            # Sperrstrom mit Sperrspannung: '5 µA @ 75 V'.
            ir, cond = split_at(raw)
            if ir is not None and "reverse_leakage" in field_specs:
                params.setdefault("reverse_leakage", to_target_unit(ir, "uA"))
            if cond.get("voltage") is not None and "reverse_leakage_vr" in field_specs:
                params.setdefault("reverse_leakage_vr", to_target_unit(cond["voltage"], "V"))

        elif target == "__capacitance":
            # Kapazität mit Bedingungen: '10pF @ 1V, 1MHz' (Diode) oder
            # '60pF @ 1MHz' (TVS, ohne Sperrspannung).
            cap, cond = split_at(raw)
            if cap is not None and "capacitance" in field_specs:
                params.setdefault("capacitance", to_target_unit(cap, "pF"))
            if cond.get("voltage") is not None and "capacitance_vr" in field_specs:
                params.setdefault("capacitance_vr", to_target_unit(cond["voltage"], "V"))
            if cond.get("freq") is not None and "capacitance_freq" in field_specs:
                params.setdefault("capacitance_freq", to_target_unit(cond["freq"], "MHz"))

        elif target == "__inductance_at_freq":
            # Gleichtaktdrosseln geben '100 µH @ 10 kHz' an.
            teile = str(raw or "").split("@")
            wert = parse_value(teile[0]) if teile else None
            if wert is not None and "inductance" in field_specs:
                params.setdefault("inductance", to_target_unit(wert, "uH"))
            if len(teile) > 1 and "inductance_freq" in field_specs:
                freq = parse_value(teile[1])
                if freq is not None:
                    params.setdefault("inductance_freq", to_target_unit(freq, "kHz"))

        elif target.startswith("__range:"):
            # Spannungsbereich aus DIESEM Parameter ('1.08V ~ 5.5V') in zwei
            # Felder. Anders als __supply_range, das aus mehreren möglichen
            # Feldern das erste brauchbare wählt.
            _, fmin, fmax = target.split(":")
            lo, hi = parse_range(raw)
            if lo is not None and fmin in field_specs:
                params.setdefault(fmin, to_target_unit(lo, "V"))
            if hi is not None and fmax in field_specs:
                params.setdefault(fmax, to_target_unit(hi, "V"))

        elif target == "__load_range":
            # 'Voltage - Load' ist ein Bereich ('5.5V ~ 40V'); für uns zählt
            # die Obergrenze als maximal schaltbare Ausgangsspannung.
            _, vmax = parse_range(raw)
            if vmax is not None and "output_voltage_max" in field_specs:
                params.setdefault("output_voltage_max", to_target_unit(vmax, "V"))

        elif target == "__topology":
            if "topology" not in params:
                mapped = resolve_topology(raw, dk_map["topology_map"])
                if mapped:
                    params["topology"] = mapped

        elif target == "__threshold":
            # Supervisoren geben die Schwelle entweder als Zahl ('1.8V') oder
            # als 'Adjustable/Selectable' an. Zahl -> feste Schwelle + fixed;
            # Text -> nur threshold_type=adjustable (threshold_voltage bleibt leer).
            val = parse_value(raw)
            if val is not None:
                if "threshold_voltage" in field_specs:
                    params.setdefault("threshold_voltage", to_target_unit(val, "V"))
                if "threshold_type" in field_specs:
                    params.setdefault("threshold_type", "fixed")
            elif "threshold_type" in field_specs:
                params.setdefault("threshold_type", "adjustable")

        elif target == "__output_type":
            if output_type and "output_type" in field_specs:
                params.setdefault("output_type", output_type)

        elif target.startswith("__mem_kb:"):
            # Speichergröße in KB normalisieren: '2MB (2M x 8)' -> 2048,
            # '640K x 8' -> 640, '512KB' -> 512. Zielfeld nach dem Doppelpunkt.
            field = target.split(":", 1)[1]
            kb = parse_mem_kb(raw)
            if kb is not None and field in field_specs:
                params.setdefault(field, kb)

        elif target == "__diode_configuration":
            # Dioden-Arrays: '1 Pair Common Anode', '1 Pair Series Connection',
            # '2 Independent', '4 Independent' -> Verschaltung + Anzahl der Dioden.
            config, count = parse_diode_configuration(raw)
            if config and "configuration" in field_specs:
                params.setdefault("configuration", config)
            if count and "channels" in field_specs:
                params.setdefault("channels", count)

        elif target == "__rf_memory":
            # Funk-ICs geben Flash und RAM zusammen in einem Freitextfeld an
            # ('256kB Flash', '1.5MB Flash, 256kB RAM'). In flash_size/ram_size
            # zerlegen; unbekannte/leere Angaben ('-') werden übersprungen.
            for chunk in str(raw or "").split(","):
                m = re.search(r"([\d.]+\s*[GMK]?B?)\s*(flash|ram)", chunk, re.IGNORECASE)
                if not m:
                    continue
                kb = parse_mem_kb(m.group(1))
                field = "flash_size" if m.group(2).lower() == "flash" else "ram_size"
                if kb is not None and field in field_specs:
                    params.setdefault(field, kb)

        elif target.startswith("__at_value:"):
            # 'Wert @ Bedingung' -> nur der Hauptwert in <feld> mit Zieleinheit
            # <unit>. Für Kenngrößen mit angehängtem Arbeitspunkt: Rds On
            # ('3Ohm @ 500mA, 10V'), Vgs(th) ('1.6V @ 250µA'), Ciss
            # ('27 pF @ 25 V'), Qg ('2.4 nC @ 10 V'). Ohne '@' bleibt der Wert
            # unverändert ('±20V' -> 20).
            _, field, unit = target.split(":")
            main, _ = split_at(raw)
            if main is not None and field in field_specs:
                params.setdefault(field, to_target_unit(main, unit))

        elif target.startswith("__ppm:"):
            # Frequenzgenauigkeit in ppm. Quarze schreiben '±20ppm', Keramik-
            # resonatoren '±0.5%' — Prozent auf ppm umrechnen (0.5 % = 5000 ppm).
            field = target.split(":", 1)[1]
            val = parse_value(raw)
            if val is not None and field in field_specs:
                params.setdefault(field, float(f"{val * (1e4 if '%' in str(raw) else 1):.12g}"))

        elif target.startswith("__enum:"):
            # Generischer Aufzählungswert: '__enum:<feld>' übersetzt den
            # Digikey-Text über value_maps[<feld>] in unser Enum. Damit
            # braucht kein neues Aufzählungsfeld eigenen Code. '__enum:<feld>:<tabelle>'
            # nimmt eine eigene Wertetabelle, wenn Gruppen dasselbe Feld mit
            # verschiedenen Werten führen (function: Transceiver vs. Logik).
            _, field, *table = target.split(":")
            mapped = resolve_enum(raw, dk_map["value_maps"].get(table[0] if table else field, {}))
            # Explizit gegen None prüfen: 'false' ist bei booleschen Feldern
            # wie 'isolated' ein gültiger Wert und darf nicht verworfen werden.
            if mapped is not None and field in field_specs:
                params.setdefault(field, mapped)

        elif target.startswith("__first:"):
            # Digikey nennt hier ein Paar ('1/1' = ein Treiber, ein Empfänger).
            # Für die Kanalzahl zählt der erste Wert - ein 2/2-Baustein bedient
            # zwei Leitungen, nicht vier.
            field = target.split(":", 1)[1]
            values = [v for v in (parse_value(t) for t in re.split(r"[/,]", str(raw or "")))
                      if v is not None]
            if values and field in field_specs:
                first = values[0]
                params.setdefault(field, int(first) if float(first).is_integer() else first)

        elif target.startswith("__max:"):
            # Digikey gibt hier teils mehrere Werte an ('2, 4' = 4 unsymmetrische
            # oder 2 differentielle Eingänge). Für die Suche zählt der größte
            # erreichbare Wert.
            field = target.split(":", 1)[1]
            values = [v for v in (parse_value(t) for t in str(raw or "").split(",")) if v is not None]
            if values and field in field_specs:
                best = max(values)
                params.setdefault(field, int(best) if float(best).is_integer() else best)

        elif target.startswith("__tokens:"):
            # Mehrwertige Freitextlisten ('Over Current, Over Temperature',
            # 'SPI, DSP', 'OCP, OVP, SCP, UVLO') auf ein festes Vokabular
            # normieren und als sortierte, kommagetrennte Liste ablegen -
            # sonst findet eine LIKE-Suche die Abkürzungen nicht.
            # Unbekannte Begriffe werden verworfen: dieselbe Digikey-Spalte
            # 'Features' enthält je nach Kategorie auch Nicht-Passendes.
            field = target.split(":", 1)[1]
            vocabulary = dk_map["token_maps"].get(field, {})
            found = set()
            for token in str(raw or "").split(","):
                token = re.sub(r"\([^)]*\)", "", token).strip().lower()
                if not token:
                    continue
                mapped = resolve_enum(token, vocabulary)
                if mapped:
                    found.add(mapped)
            if found and field in field_specs:
                existing = params.get(field)
                if existing:
                    found.update(existing.split(", "))
                params[field] = ", ".join(sorted(found))

        elif target == "__output_voltage_range":
            # Module geben den Ausgang je nach Typ als festen Wert ('5V')
            # oder als einstellbaren Bereich ('1 ~ 13V') an.
            vmin, vmax = parse_range(raw)
            if vmin is not None and vmax is not None and abs(vmax - vmin) > 1e-9:
                params.setdefault("output_voltage_min", to_target_unit(vmin, "V"))
                params.setdefault("output_voltage_max", to_target_unit(vmax, "V"))
            elif vmin is not None:
                params.setdefault("output_voltage_fixed", to_target_unit(vmin, "V"))

        elif target == "__output_voltage_min_or_fixed":
            field = "output_voltage_fixed" if output_type == "fixed" else "output_voltage_min"
            set_number(field, raw)

        elif target == "__contact_rating":
            # Schaltleistung 'Strom @ Spannung' ('0.05A @ 24VDC'): beide Werte zählen.
            main, conds = split_at(re.sub(r"V[AD]C", "V", str(raw)))
            if main is not None and "current_rating" in field_specs:
                params.setdefault("current_rating", to_target_unit(main, "A"))
            if conds.get("voltage") is not None and "rated_voltage" in field_specs:
                params.setdefault("rated_voltage", to_target_unit(conds["voltage"], "V"))

        elif target == "__package_fallback":
            text = clean_text(raw)
            if text and text != "-":
                package_fallback = text

        else:
            spec = field_specs.get(target)
            if spec is None:
                unmapped.append(f"{name} = {raw} (Feld '{target}' nicht im Schema '{category}')")
                continue
            if spec.get("type") == "number":
                set_number(target, raw)
            elif spec.get("type") == "boolean":
                params.setdefault(target, str(raw).strip().lower() in {"yes", "true", "ja"})
            else:
                text = clean_text(raw)
                if text and text != "-":
                    params.setdefault(target, text)

    # 'Supplier Device Package' ist knapper und näher an unserer Bezeichnung
    # (z.B. '10-HVSSOP'); 'Package / Case' nur nutzen, wenn ersteres fehlt.
    if "package" not in params and package_fallback and "package" in field_specs:
        params["package"] = package_fallback

    # Topologie ist bei DC/DC-Wandlern Pflicht. Wenn Digikey weder 'Topology'
    # noch 'Function' brauchbar liefert, ist der Datensatz unvollständig -
    # das soll auffallen statt still zu fehlen.
    if "topology" in field_specs and field_specs["topology"].get("required") and "topology" not in params:
        unmapped.append("Topologie konnte nicht bestimmt werden (Topology/Function fehlen oder unbekannt)")

    return params, unmapped


def build_record(product: dict, category: str, dk_map: dict) -> tuple[dict, list[str]]:
    schema = load_category_schema(category)
    params, unmapped = map_parameters(product, category, dk_map, schema)

    description = product.get("Description") or {}
    if isinstance(description, dict):
        description = description.get("ProductDescription") or description.get("DetailedDescription")

    manufacturer = product.get("Manufacturer") or {}
    if isinstance(manufacturer, dict):
        manufacturer = manufacturer.get("Name")

    status = product.get("ProductStatus") or {}
    if isinstance(status, dict):
        status = status.get("Status")

    def named(field: str) -> str | None:
        """Digikey liefert Series/BaseProductNumber als {Id, Name}. Ein Name
        '-' bedeutet 'nicht gepflegt' und wird als leer behandelt."""
        value = product.get(field) or {}
        name = value.get("Name") if isinstance(value, dict) else value
        name = clean_text(name)
        return name or None if name not in ("-", "") else None

    record = {
        "mpn": product.get("ManufacturerProductNumber"),
        "manufacturer": manufacturer or "unbekannt",
        "category": category,
        "description": clean_text(description) or None,
        "series": named("Series"),
        "base_product_number": named("BaseProductNumber"),
        "datasheet_url": product.get("DatasheetUrl"),
        "product_url": product.get("ProductUrl"),
        "lifecycle_status": status,
        "schema_version": schema.get("version", "1.0"),
        "params": params,
    }
    return record, unmapped


# --------------------------------------------------------------------------
# Kandidaten aus der DB
# --------------------------------------------------------------------------

def load_candidates(library: str | None, part_names: list[str], limit: int,
                    only_missing: bool = False, retry_failed: bool = False,
                    categories: list[str] | None = None) -> list[sqlite3.Row]:
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    sql = ("SELECT lp.id, lp.part_name, lp.customer, lp.description, lp.value_raw, "
           "lp.partition, lp.footprint FROM library_parts lp WHERE 1=1")
    override_names = sorted({n for m in load_mpn_overrides().values() for n in m})
    args: list = []
    if categories:
        # Nur Bauteile, die bereits einer dieser Gruppen zugeordnet sind.
        # Damit lassen sich nach einer Schemaänderung gezielt die betroffenen
        # Gruppen nachziehen, statt den gesamten Bestand neu abzufragen.
        sql += (f" AND lp.mpn IN (SELECT mpn FROM parts WHERE category IN "
                f"({','.join('?' * len(categories))}))")
        args.extend(categories)
    if only_missing:
        sql += " AND lp.mpn IS NULL"
        # Bereits als aussichtslos erkannte Bauteile nicht bei jedem Lauf
        # erneut abfragen - das kostet nur Kontingent. Mit --retry-failed
        # gezielt wieder einbeziehen, z.B. nachdem eine Gruppe ergänzt wurde
        # oder die MPN-Ableitung verbessert wurde.
        # Teile mit Kunden-Override bleiben Kandidat, auch wenn ein früherer Lauf
        # sie ohne Override als aussichtslos markiert hat.
        if not retry_failed:
            sql += " AND (lp.match_status IS NULL"
            if override_names:
                sql += f" OR lp.part_name IN ({','.join('?' * len(override_names))})"
                args.extend(override_names)
            sql += ")"
    if part_names:
        sql += f" AND lp.part_name IN ({','.join('?' * len(part_names))})"
        args.extend(part_names)
    if library:
        sql += " AND lp.partition = ?"
        args.append(library)
    skip = load_skip_partitions()
    if skip:
        sql += f" AND lp.partition NOT IN ({','.join('?' * len(skip))})"
        args.extend(sorted(skip))
    sql += " ORDER BY lp.part_name LIMIT ?"
    args.append(limit)

    rows = list(cur.execute(sql, args))
    conn.close()
    return rows


# --------------------------------------------------------------------------
# Einzelanreicherung per HTN (Option --mpn und die App: BauteilAgent, Eigenschaften)
# --------------------------------------------------------------------------

def _norm_mpn(text: str) -> str:
    """MPN für den Vergleich: ohne Bindestrich, Plus und Leerzeichen ('SFH 309 FA')."""
    return re.sub(r"[-+\s]", "", str(text or "").upper())


# Ergebnis einer Einzelanreicherung (`enrich_mpn`/`enrich_candidates`, Feld "status").
NEW, UPDATED, NOT_FOUND, NO_GROUP, MISMATCH, FAILED, CHOICE = (
    "neu", "aktualisiert", "nicht gefunden", "Gruppe unbekannt", "abweichend", "Fehler",
    "Auswahl nötig")


def load_map() -> dict:
    """Die DigiKey-Zuordnung (knowledge/digikey_map.json)."""
    return json.loads(MAP_PATH.read_text(encoding="utf-8"))


def mpn_relation(mpn: str, dk_mpn: str) -> str:
    """Wie der DigiKey-Treffer zur gesuchten HTN steht: "gleich", "bestellbar"
    (DigiKey hängt nur eine Bestellendung an, z.B. TPS388C06001 -> …RTERQ1) oder
    "abweichend" (passt nicht offensichtlich)."""
    if _norm_mpn(dk_mpn) == _norm_mpn(mpn):
        return "gleich"
    if _norm_mpn(dk_mpn).startswith(_norm_mpn(mpn)):
        return "bestellbar"
    return "abweichend"


def prepare_product(product: dict, mpn: str, dk_map: dict) -> dict:
    """Einen DigiKey-Treffer als Datensatz unter der HTN `mpn` aufbereiten, OHNE zu
    schreiben. Rückgabe: {mpn, status (None = Datensatz da, sonst NO_GROUP/FAILED),
    record, dk_mpn, dk_category, category, unmapped, note}. Die HTN ist führend: der
    Datensatz trägt `mpn`, auch wenn DigiKeys bestellbare MPN abweicht."""
    res = {"mpn": mpn, "status": None, "record": None, "dk_mpn": None,
           "dk_category": None, "category": None, "unmapped": [], "note": None}
    dk_category, category = resolve_category(product, dk_map)
    res.update(dk_mpn=product.get("ManufacturerProductNumber"), dk_category=dk_category,
               category=category)
    if not category:
        res.update(status=NO_GROUP,
                   note=f"DigiKey-Kategorie '{dk_category}' hat bei uns keine Gruppe.")
        return res
    if not res["dk_mpn"]:
        res.update(status=FAILED, note="DigiKey-Treffer ohne MPN.")
        return res
    record, unmapped = build_record(product, category, dk_map)
    record["mpn"] = mpn                                  # HTN führend
    res.update(record=record, unmapped=unmapped)
    return res


def lookup_mpn(client: "DigikeyClient", mpn: str, dk_map: dict) -> dict:
    """Eine HTN bei DigiKey nachschlagen und als Datensatz aufbereiten, OHNE zu
    schreiben. Ohne Namensheuristik (kein part_name/Footprint) zählt die exakte HTN;
    die Plausibilitätsprüfungen der library-getriebenen Schleife entfallen.
    Rückgabe wie `prepare_product`; ohne Treffer status NOT_FOUND."""
    product = pick_best_match(extract_products(client.search(mpn, limit=10)), mpn,
                              known_categories=set(dk_map["category_map"]),
                              clone_makers=clone_set(dk_map))
    if not product:
        return {"mpn": mpn, "status": NOT_FOUND, "record": None, "dk_mpn": None,
                "dk_category": None, "category": None, "unmapped": [],
                "note": f"Kein DigiKey-Treffer für '{mpn}'."}
    return prepare_product(product, mpn, dk_map)


def search_hits(client: "DigikeyClient", keyword: str, dk_map: dict) -> list[dict]:
    """Eine Stichwortsuche bei DigiKey als Trefferliste für die Auswahl, beste zuerst:
    [{candidate, product, score, dk_mpn, manufacturer, dk_category, category, clone,
    relation, status, description}]. `category` = unsere Gruppe (None = keine)."""
    clones = clone_set(dk_map)
    ranked = rank_matches(extract_products(client.search(keyword, limit=10)), keyword,
                          known_categories=set(dk_map["category_map"]), clone_makers=clones)
    hits = []
    for score, p in ranked:
        dk_category, category = resolve_category(p, dk_map)
        desc = p.get("Description") or {}
        if isinstance(desc, dict):
            desc = desc.get("ProductDescription") or desc.get("DetailedDescription")
        dk_mpn = str(p.get("ManufacturerProductNumber") or "")
        hits.append({
            "candidate": keyword, "product": p, "score": score[0], "dk_mpn": dk_mpn,
            "manufacturer": (p.get("Manufacturer") or {}).get("Name") or "",
            "dk_category": dk_category, "category": category,
            "clone": is_clone(p, clones), "relation": mpn_relation(keyword, dk_mpn),
            "status": str((p.get("ProductStatus") or {}).get("Status") or ""),
            "description": clean_text(desc) or ""})
    return hits


def similar_mpn(candidate: str, dk_mpn: str) -> bool:
    """Ist der Treffer der gesuchten HTN ähnlich genug für die Auswahl? Beginnt mit ihr,
    oder teilt mit ihr einen Abschnitt von mindestens 5 Zeichen, der mindestens 60 % der
    HTN ausmacht ('ESP-WROOM-32' ~ 'ESP32-WROOM-32-N4'). Zufallstreffer der
    Stichwortsuche ('BH10' -> 'EM6HD16EWBH-10IH') fallen weg."""
    a, b = _norm_mpn(candidate), _norm_mpn(dk_mpn)
    if not a or not b:
        return False
    if b.startswith(a):
        return True
    m = SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    return m.size >= 5 and m.size >= 0.6 * len(a)


def exact_hit(hits: list[dict]) -> dict | None:
    """Der Treffer einer Suche, der ohne Rückfrage gilt: der beste Treffer gleich bzw.
    bestellbar zur gesuchten HTN, in einer Kategorie mit eigener Gruppe (sonst ist es
    fast immer Zubehör: 'USB-MINI' -> Adapterkabel), nicht von einem Clone-Hersteller.
    Führt DigiKey die HTN exakt nur bei einem Clone-Hersteller, ist sie meist zu kurz —
    dann gilt keiner."""
    if any(h["clone"] and h["relation"] == "gleich" for h in hits):
        return None
    return next((h for h in hits if h["relation"] != "abweichend" and not h["clone"]
                 and h["category"] and not NON_PART_RE.search(h["dk_mpn"])), None)


def search_candidates(client: "DigikeyClient", candidates: list[str], dk_map: dict) -> dict:
    """Die Kandidaten nacheinander bei DigiKey suchen, bis einer exakt trifft
    (`exact_hit`). Rückgabe {exact: Treffer|None, hits: alle Treffer aller gesuchten
    Kandidaten (je DigiKey-MPN einmal, Reihenfolge der Suche), searched: [Kandidaten]}."""
    out = {"exact": None, "hits": [], "searched": []}
    seen = set()
    for i, cand in enumerate(c for c in candidates if str(c or "").strip()):
        if i:
            time.sleep(0.2)                              # höflich gegenüber der API
        hits = search_hits(client, cand, dk_map)
        out["searched"].append(cand)
        for h in hits:
            if h["dk_mpn"] not in seen:
                seen.add(h["dk_mpn"])
                out["hits"].append(h)
        exact = exact_hit(hits)
        if exact:
            out["exact"] = exact
            break
    return out


def _known_mpns(mpns: list[str]) -> set[str]:
    """Welche dieser MPNs schon in parts stehen (nur lesend)."""
    if not mpns:
        return set()
    conn = get_connection()
    try:
        rows = conn.execute(f"SELECT mpn FROM parts WHERE mpn IN ({','.join('?' * len(mpns))})",
                            mpns).fetchall()
    finally:
        conn.close()
    return {r[0] for r in rows}


def _library_part_ids(part_name: str, partition: str | None = None,
                      customer: str | None = None) -> list[int]:
    """library_parts-IDs zu einem Library-Namen, wahlweise auf Partition/Kunde
    eingeschränkt (nur lesend)."""
    sql, args = "SELECT id FROM library_parts WHERE part_name = ?", [part_name]
    if partition:
        sql += " AND partition = ?"
        args.append(partition)
    if customer:
        sql += " AND customer = ?"
        args.append(customer)
    conn = get_connection()
    try:
        return [r[0] for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def part_candidates(part_name: str | None, value_raw: str | None = None,
                    customer: str | None = None, name: str | None = None,
                    package: str | None = None, sources=None) -> list[str]:
    """MPN-Kandidaten eines Bauteils ohne MPN für die Einzelanreicherung, beste zuerst:
    der Kunden-Override (mpn_overrides der Konvention von `customer`) allein, sonst
    `mpn_candidates` (Name `name`/`part_name`, Wert, Klammerangabe `package` in der
    Reihenfolge `sources`)."""
    if part_name:
        ov = override_for({"part_name": part_name, "customer": customer},
                          load_mpn_overrides())
        if ov:
            return [ov]
    return mpn_candidates(part_name, value_raw, name, package, sources)


def write_result(res: dict, library_part: dict | None = None, dry_run: bool = False) -> dict:
    """Den aufbereiteten Datensatz (`prepare_product`) schreiben (upsert_records, source
    digikey bzw. res["source"] (lcsc): ein manueller Overlay höheren Rangs bleibt) und auf Wunsch das Library-Teil
    `library_part` = {part_name, partition?, customer?} mit der HTN verknüpfen. Setzt
    status NEW/UPDATED/FAILED und linked (Anzahl verknüpfter Library-Teile)."""
    mpn = res["mpn"]
    res.setdefault("linked", 0)
    res["status"] = UPDATED if _known_mpns([mpn]) else NEW
    if dry_run:
        return res
    out = upsert_records([res["record"]], source=res.get("source") or "digikey")
    if out["errors"] or mpn not in out.get("imported_mpns", [mpn]):
        res.update(status=FAILED, note="; ".join(out["errors"]) or "nicht geschrieben")
        return res
    if library_part and library_part.get("part_name"):
        ids = _library_part_ids(library_part["part_name"], library_part.get("partition"),
                                library_part.get("customer"))
        for lp_id in ids:
            link_library_part_to_mpn(lp_id, mpn)
        res["linked"] = len(ids)
    return res


def lcsc_fallback(candidates, dk_map: dict, library_part: dict | None = None,
                  dry_run: bool = False) -> dict | None:
    """Die Kandidaten bei LCSC (lcsc_enrich.enrich_first): asiatische Hersteller und
    Nachbauten, die DigiKey nicht führt. Ergebnis mit Datensatz bzw. LCSC-Nummer, sonst
    None (auch bei Sperre oder Netzfehler — dann gilt das DigiKey-Ergebnis)."""
    try:
        import lcsc_enrich
        return lcsc_enrich.enrich_first(candidates, dk_map=dk_map, library_part=library_part,
                                        dry_run=dry_run)
    except Exception:                                  # LCSC ist Zugabe, nie fatal
        return None


def enrich_mpn(mpn: str, *, client: "DigikeyClient | None" = None, dk_map: dict | None = None,
               library_part: dict | None = None, accept_mismatch: bool = False,
               dry_run: bool = False) -> dict:
    """EIN Bauteil per HTN bei DigiKey anreichern und schreiben (`write_result`).
    Weicht der DigiKey-Treffer offensichtlich von der HTN ab, wird ohne
    `accept_mismatch` nichts geschrieben (Status MISMATCH, der Treffer steht in dk_mpn).
    Ohne `client` entsteht einer: fehlende Zugangsdaten -> CredentialsMissing
    (eine SystemExit-Unterklasse - der Aufrufer fängt sie ausdrücklich); ein
    erschöpftes Tageskontingent -> RateLimitReached.

    Rückgabe wie `lookup_mpn` plus status NEW/UPDATED/MISMATCH/FAILED, relation
    (mpn_relation) und linked (Anzahl verknüpfter Library-Teile)."""
    mpn = str(mpn or "").strip()
    dk_map = dk_map or load_map()
    try:
        client = client or DigikeyClient()
    except CredentialsMissing:                         # ohne DigiKey-Zugang: nur LCSC
        alt = lcsc_fallback([mpn], dk_map, library_part, dry_run)
        if alt:
            return alt
        raise
    res = lookup_mpn(client, mpn, dk_map)
    res.update(relation=None, linked=0)
    if res["status"] == NOT_FOUND:
        return lcsc_fallback([mpn], dk_map, library_part, dry_run) or res
    if res["status"]:
        return res
    res["relation"] = mpn_relation(mpn, res["dk_mpn"])
    if res["relation"] == "abweichend" and not accept_mismatch:
        res.update(status=MISMATCH,
                   note=f"DigiKey-Treffer {res['dk_mpn']} passt nicht offensichtlich zu {mpn} — "
                        "nichts geschrieben; bei Bedarf mit der DigiKey-MPN erneut anreichern.")
        return res
    return write_result(res, library_part, dry_run)


def enrich_product(product: dict, mpn: str | None = None, *, dk_map: dict | None = None,
                   library_part: dict | None = None, dry_run: bool = False) -> dict:
    """Einen schon geholten DigiKey-Treffer (Auswahl aus `search_candidates`) schreiben,
    ohne neue Abfrage. HTN = `mpn`, sonst DigiKeys MPN des Treffers."""
    dk_map = dk_map or load_map()
    mpn = str(mpn or product.get("ManufacturerProductNumber") or "").strip()
    res = prepare_product(product, mpn, dk_map)
    res.update(relation=mpn_relation(mpn, res["dk_mpn"] or ""), linked=0)
    if res["status"]:
        return res
    return write_result(res, library_part, dry_run)


def enrich_candidates(candidates: list[str], *, client: "DigikeyClient | None" = None,
                      dk_map: dict | None = None, library_part: dict | None = None,
                      dry_run: bool = False) -> dict:
    """Ein Bauteil über ALLE MPN-Kandidaten anreichern (`search_candidates`): trifft
    einer exakt, wird dieser Treffer unter dem Kandidaten als HTN geschrieben. Sonst
    status CHOICE mit `hits` (die Treffer zur Auswahl; geschrieben wird erst die Wahl
    über `enrich_product`) bzw. NOT_FOUND, wenn DigiKey keinen Kandidaten kennt —
    dann wird nichts zugeordnet."""
    dk_map = dk_map or load_map()
    cands = [c for c in (str(c or "").strip() for c in candidates) if c]
    try:
        client = client or DigikeyClient()
    except CredentialsMissing:                         # ohne DigiKey-Zugang: nur LCSC
        alt = lcsc_fallback(cands, dk_map, library_part, dry_run)
        if alt:
            return alt
        raise
    found = search_candidates(client, cands, dk_map)
    label = cands[0] if cands else ""
    if found["exact"]:
        hit = found["exact"]
        res = prepare_product(hit["product"], hit["candidate"], dk_map)
        res.update(relation=hit["relation"], linked=0, searched=found["searched"])
        if res["status"]:
            return res
        return write_result(res, library_part, dry_run)
    base = {"mpn": label, "record": None, "dk_mpn": None, "dk_category": None,
            "category": None, "unmapped": [], "relation": None, "linked": 0,
            "searched": found["searched"], "hits": found["hits"]}
    # Zur Auswahl nur Treffer in Kategorien mit eigener Gruppe, deren MPN der gesuchten
    # ähnlich ist; die übrigen sind Zufallstreffer der Stichwortsuche (BH10S ->
    # ARINC-Einsätze, Kabel, Eval-Boards, ein RAM-Baustein ...WBH-10...).
    offered = [h for h in found["hits"]
               if h["category"] and similar_mpn(h["candidate"], h["dk_mpn"])]
    if not offered:
        # DigiKey kennt keinen Kandidaten: LCSC. Nicht bei nur ähnlichen Treffern — dort
        # entscheidet der Anwender (Clone-Hersteller, HTN zu kurz).
        alt = lcsc_fallback(cands, dk_map, library_part, dry_run)
        if alt and alt.get("record") is not None:
            alt["searched"] = found["searched"]
            return alt
        others = sorted({h["dk_category"] for h in found["hits"] if h["dk_category"]})
        base.update(hits=[], status=NOT_FOUND, note=(
            "bei DigiKey nicht geführt (gesucht: " + ", ".join(found["searched"]) + ")"
            + (f"; nur unpassende Treffer ({', '.join(others[:3])})"
               if others else "") + " — nichts zugeordnet."))
        return base
    base["hits"] = offered
    clone_only = any(h["clone"] and h["relation"] == "gleich" for h in offered)
    base.update(status=CHOICE, note=(
        "HTN vermutlich zu kurz: exakt nur bei einem Clone-Hersteller geführt."
        if clone_only else "kein exakter Treffer, nur ähnliche."))
    return base


def describe(res: dict) -> str:
    """Eine Zeile zum Ergebnis einer Einzelanreicherung für Meldungen der App."""
    mpn, status = res.get("mpn"), res.get("status")
    if status in (NEW, UPDATED):
        n = len((res.get("record") or {}).get("params") or {})
        line = f"{mpn}: {status} — Gruppe {res.get('category')}, {n} Kennwerte"
        if res.get("source") == "lcsc":
            line += f" (über LCSC {res.get('lcsc')})"
        elif res.get("relation") == "bestellbar":
            line += f" (DigiKey bestellbar als {res.get('dk_mpn')})"
        if res.get("linked"):
            line += ", mit dem Library-Teil verknüpft"
        return line
    return f"{mpn}: {status} — {res.get('note') or ''}".rstrip(" —")


def run_mpn_mode(mpns: list[str], dk_map: dict, dump_dir: Path | None,
                 dry_run: bool) -> None:
    """Direktes Anreichern einer Liste von HTN ohne library_parts (--mpn)."""
    client = DigikeyClient(dump_dir=dump_dir)
    records = []
    for mpn in mpns:
        try:
            res = lookup_mpn(client, mpn, dk_map)
        except RateLimitReached as e:
            print(f"\n{e}")
            break
        if res["record"] is None:
            print(f"  MISS {mpn:24s} {res['note']}")
            continue
        # HTN <-> Digikey-MPN abgleichen und transparent machen; geschrieben wird
        # hier auch ein abweichender Treffer (unter der HTN, mit Warnung).
        hinweis = {"gleich": "",
                   "bestellbar": f"  (orderable {res['dk_mpn']}, gespeichert unter HTN {mpn})",
                   "abweichend": f"  WARNUNG: Digikey-Treffer {res['dk_mpn']} passt nicht "
                                 f"offensichtlich zur HTN {mpn} - bitte prüfen"}[
            mpn_relation(mpn, res["dk_mpn"])]
        records.append(res["record"])
        print(f"  OK  {mpn:24s} -> [{res['category']}] "
              f"({len(res['record']['params'])} Parameter){hinweis}")
        if res["unmapped"]:
            print(f"       nicht gemappt: {res['unmapped']}")

    if dry_run:
        print("\n--dry-run: es wurde nichts in die Datenbank geschrieben.")
        print(json.dumps(records, indent=2, ensure_ascii=False))
        return
    if not records:
        print("\nKeine importierbaren Datensätze.")
        return

    # source="digikey": ein bereits vorhandener manueller Overlay (höherer Rang)
    # bleibt beim Merge erhalten - Digikey füllt nur fehlende Felder.
    result = upsert_records(records, source="digikey")
    print(f"\nImport: {result['imported']} geschrieben, {len(result['errors'])} Fehler")
    for err in result["errors"]:
        print(f"  FEHLER: {err}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Digikey-Enrichment: library_parts -> parts/part_params")
    parser.add_argument("--library", help="Nur Bauteile aus dieser .pal-Library")
    parser.add_argument("--part-name", action="append", default=[], help="Gezieltes library_part (mehrfach angebbar)")
    parser.add_argument("--mpn", action="append", default=[], metavar="HTN",
                        help="Direktes Anreichern per HTN OHNE library_part (mehrfach angebbar). "
                             "Datensatz wird unter der HTN gespeichert (HTN führend), auch wenn "
                             "Digikeys orderable MPN abweicht. Für projektlokale Teile ohne .pal-Eintrag.")
    parser.add_argument("--limit", type=int, default=10, help="Maximale Anzahl Kandidaten (Default 10)")
    parser.add_argument("--list-only", action="store_true", help="Nur Kandidaten + abgeleitete MPN zeigen, keine API-Calls")
    parser.add_argument("--only-missing", action="store_true",
                        help="Bereits zugeordnete library_parts (mpn gesetzt) überspringen - spart API-Calls bei Wiederholungsläufen")
    parser.add_argument("--only-category", action="append", default=[], metavar="GRUPPE",
                        help="Nur Bauteile, die bereits dieser Gruppe zugeordnet sind (mehrfach angebbar). "
                             "Zum gezielten Nachziehen nach einer Schemaänderung.")
    parser.add_argument("--retry-failed", action="store_true",
                        help="Zusammen mit --only-missing: auch zuvor als problematisch vermerkte Bauteile erneut prüfen")
    parser.add_argument("--dry-run", action="store_true", help="API abfragen, aber nichts in die DB schreiben")
    parser.add_argument("--dump-raw", help="Verzeichnis für Roh-JSON der API-Antworten")
    args = parser.parse_args(argv)

    dk_map = load_map()

    # --mpn: eigener, library-unabhängiger Pfad (keine Kandidaten/Links/Findings).
    if args.mpn:
        run_mpn_mode(args.mpn, dk_map,
                     Path(args.dump_raw) if args.dump_raw else None,
                     args.dry_run)
        return

    candidates = load_candidates(args.library, args.part_name, args.limit,
                                 args.only_missing, args.retry_failed,
                                 args.only_category or None)

    overrides = load_mpn_overrides()

    def mpn_candidates_of(row) -> list[str]:
        """Kunden-Override (Pseudo-Name -> MPN) schlägt jede Ableitung aus dem Namen."""
        ov = override_for(row, overrides)
        return [ov] if ov else derive_mpn_candidates(row["part_name"], row["value_raw"])

    print(f"Kandidaten: {len(candidates)}\n")
    for row in candidates:
        mpns = mpn_candidates_of(row)
        print(f"  [{row['id']:4d}] {row['description']!s:32s} -> MPN-Kandidaten: {mpns}")
    print()

    if args.list_only:
        print("--list-only: es wurden keine API-Calls ausgeführt.")
        return

    client = DigikeyClient(dump_dir=Path(args.dump_raw) if args.dump_raw else None)

    records, links, misses, all_unmapped, suspicious = [], [], [], [], []
    # (library_part_id, status, note) - wird am Ende an library_parts
    # zurückgeschrieben, damit Folgeläufe nicht erneut darüber stolpern.
    findings: list[tuple] = []
    # Zählt Digikey-Kategorien, für die wir noch keine Gruppe haben. Damit
    # zeigt jeder Lauf zugleich, welche Gruppen sich als Nächstes lohnen.
    unmapped_categories = Counter()
    no_hit = 0
    rate_limited = False

    for row in candidates:
        if rate_limited:
            break

        mpn_candidates = mpn_candidates_of(row)
        if not mpn_candidates:
            misses.append((row["part_name"], "keine MPN ableitbar"))
            continue

        # Aus dem Bauteilnamen ableiten, welche Variante gemeint ist:
        # '_2V50_' -> feste 2,5-V-Version, '_ADJ_' -> einstellbare Version.
        target_voltage = derive_target_voltage(row["part_name"])
        adjustable = bool(ADJ_TOKEN_RE.search(row["part_name"]))
        expected_mounting = derive_expected_mounting(row["part_name"], row["footprint"])
        passive_value = derive_passive_value(row["part_name"])
        led_colors = derive_led_colors(row["part_name"])
        ratings = derive_inductor_ratings(row["part_name"])

        product, used_mpn = None, None
        for mpn in mpn_candidates:
            try:
                # 'Serie Wert' trifft alle Varianten dieses Werts; nur wer sie alle
                # sieht, erkennt einen Gleichstand (Digikey: höchstens 50 je Abfrage).
                response = client.search(mpn, limit=50 if " " in mpn else 10)
            except RateLimitReached as e:
                # Sauber aussteigen statt abbrechen: das bereits Geholte wird
                # unten noch geschrieben, damit der Lauf nicht umsonst war.
                print(f"\n{e}")
                rate_limited = True
                break
            ranked = rank_matches(extract_products(response), mpn,
                                  target_voltage=target_voltage,
                                  adjustable=adjustable,
                                  known_categories=set(dk_map["category_map"]),
                                  expected_mounting=expected_mounting,
                                  passive_value=passive_value,
                                  led_colors=led_colors,
                                  ratings=ratings,
                                  clone_makers=clone_set(dk_map))
            if ranked:
                product = ranked[0][1]
                used_mpn = mpn
                break
            time.sleep(0.2)  # höflich gegenüber der API

        if rate_limited:
            break
        # Suche über 'Serie Wert': passen mehrere Varianten gleich gut (gleicher Wert,
        # Strom und DCR, z.B. LQH3NPN/LQH3NPH), legt der Name das Bauteil nicht fest.
        # Dann nichts importieren statt eine Variante zu raten — die MPN gehört als
        # Attribut in den Schaltplan oder als mpn_override in die Konvention.
        # Nur Varianten mit dem richtigen Wert zählen; passt keine, meldet das die
        # Wertprüfung unten.
        value_ok = (passive_value is None or _digikey_inductance(product) is None
                    or _close(_digikey_inductance(product), passive_value[1], 0.02)) \
            if product else False
        if product and value_ok and " " in (used_mpn or ""):
            best = ranked[0][0][0]
            tied = [p.get("ManufacturerProductNumber") for (s, _), p in ranked if s == best]
            if len(tied) > 1:
                note = (f"Suche '{used_mpn}': {len(tied)} Varianten passen gleich gut "
                        f"({', '.join(tied)}) — der Name legt das Bauteil nicht fest. "
                        f"MPN im Schaltplan-Attribut oder als mpn_override angeben.")
                misses.append((row["part_name"], note))
                findings.append((row["id"], "ambiguous", note))
                continue
        if not product:
            note = (f"Kein Digikey-Treffer für {', '.join(mpn_candidates)}. "
                    f"Bauteilname oder Value prüfen (Tippfehler, abgekündigt "
                    f"oder herstellerspezifische Bezeichnung?).")
            misses.append((row["part_name"], note))
            findings.append((row["id"], "no_hit", note))
            no_hit += 1
            continue

        dk_category, category = resolve_category(product, dk_map)
        if not category:
            note = f"Digikey-Kategorie '{dk_category}' hat bei uns noch keine Gruppe"
            misses.append((row["part_name"], note))
            findings.append((row["id"], "no_group", note))
            unmapped_categories[dk_category or "<ohne Kategorie>"] += 1
            continue

        record, unmapped = build_record(product, category, dk_map)
        if not record["mpn"]:
            misses.append((row["part_name"], "Treffer ohne MPN"))
            continue

        # Widerspricht der gewählte Treffer dem, was der Bauteilname vorgibt?
        # Das passiert, wenn Digikey die gesuchte Variante gar nicht führt -
        # dann gewinnt zwangsläufig eine andere. Solche Zuordnungen sind
        # plausibel, aber nicht verlässlich und gehören geprüft.
        chosen = record["params"]
        widerspruch = None

        # Bei Passiven ist der Wert die Identität des Bauteils: eine 22-uH-Spule
        # und eine 15-uH-Spule sind nicht dasselbe Bauteil mit unsicheren
        # Details, sondern verschiedene Bauteile. Weicht der Wert ab, wird der
        # Treffer verworfen statt mit falschen Parametern importiert - anders
        # als bei ICs, wo ein Widerspruch nur eine Unsicherheit markiert.
        #
        # Ausnahme: ein EXAKTER Treffer auf die gesuchte Hersteller-Bestellnummer
        # ist selbst die Identität - dann ist der Wertabgleich überflüssig und
        # teils sogar schädlich. Digikey pflegt die Induktivität nicht bei allen
        # Trafos (SMPS-Übertrager wie 750317829 haben keine µH-Angabe); der
        # Abgleich würde den korrekten, exakt getroffenen Datensatz verwerfen.
        exact_hit = _norm_mpn(record["mpn"]) == _norm_mpn(used_mpn)
        if passive_value and not exact_hit:
            art, soll = passive_value
            ist = chosen.get("inductance") if art == "inductance" else chosen.get("impedance")
            soll_anzeige = soll / 1e-6 if art == "inductance" else soll
            einheit = "µH" if art == "inductance" else "Ohm"
            if ist is None:
                note = (f"Treffer ohne {einheit}-Angabe, Wert aus dem Namen "
                        f"({soll_anzeige:g} {einheit}) nicht überprüfbar")
                misses.append((row["part_name"], note))
                findings.append((row["id"], "ambiguous", note))
                continue
            if abs(ist - soll_anzeige) > max(abs(soll_anzeige) * 0.02, 1e-9):
                note = (f"Name nennt {soll_anzeige:g} {einheit}, bester Digikey-Treffer "
                        f"hat {ist:g} {einheit} ({record['mpn']}). Vermutlich steht im "
                        f"Namen nur die Serie und die passende Variante fehlt bei Digikey. "
                        f"Nicht importiert, um keine falschen Werte abzulegen.")
                misses.append((row["part_name"], note))
                findings.append((row["id"], "ambiguous", note))
                continue

        # LED: Farbe aus dem Namen gegen Digikeys 'Color' - abweichend heißt, die
        # Suche hat nur die Serie getroffen (KP1608 statt KP-1608CGCK). Verwerfen
        # wie bei Passiven; ein exakter Bestellnummer-Treffer ist selbst die Identität.
        if led_colors and not exact_hit:
            ist = chosen.get("color")
            if not ist or not led_color_matches(led_colors, ist):
                soll = "/".join(sorted(led_colors))
                note = (f"Name nennt die Farbe {soll}, bester Digikey-Treffer "
                        f"{record['mpn']} leuchtet {ist or 'ohne Farbangabe'}. "
                        f"Nicht importiert, um keine falschen Werte abzulegen.")
                misses.append((row["part_name"], note))
                findings.append((row["id"], "ambiguous", note))
                continue

        if adjustable and chosen.get("output_type") == "fixed":
            widerspruch = ("Name enthält 'ADJ' (einstellbar), das gefundene Bauteil "
                           "ist aber eine Festspannungsvariante")
        elif target_voltage is not None:
            exact = [chosen.get(f) for f in ("output_voltage_fixed", "zener_voltage",
                                             "standoff_voltage")]
            actual = next((v for v in exact if v is not None), chosen.get("breakdown_voltage"))
            if name_voltage_fits(target_voltage, exact, chosen.get("breakdown_voltage")) is False:
                widerspruch = (f"Name nennt {target_voltage} V, das gefundene Bauteil "
                               f"liefert {actual} V")
        elif expected_mounting and chosen.get("mounting_type") not in (None, expected_mounting):
            widerspruch = (f"Footprint deutet auf {expected_mounting}, das gefundene "
                           f"Bauteil ist {chosen.get('mounting_type')}")

        if widerspruch:
            note = f"{widerspruch} (zugeordnet: {record['mpn']})"
            suspicious.append((row["part_name"], record["mpn"], widerspruch))
            findings.append((row["id"], "ambiguous", note))

        records.append(record)
        links.append((row["id"], record["mpn"]))
        if unmapped:
            all_unmapped.append((record["mpn"], unmapped))

        print(f"  OK  {row['part_name'][:38]:38s} -> {record['mpn']} [{category}] "
              f"({len(record['params'])} Parameter, gesucht als '{used_mpn}')")

    print(f"\nGefunden: {len(records)}, nicht verwertbar: {len(misses)} "
          f"(davon {no_hit} ohne Digikey-Treffer, {sum(unmapped_categories.values())} ohne passende Gruppe)")
    for name, reason in misses:
        print(f"  MISS {name[:44]:44s} {reason}")

    if suspicious:
        print("\nUNSICHERE ZUORDNUNGEN - bitte manuell prüfen:")
        for part_name, mpn, reason in suspicious:
            print(f"  ?  {part_name[:38]:38s} -> {mpn:22s} {reason}")

    if unmapped_categories:
        print("\nFehlende Gruppen - Digikey-Kategorien ohne Zuordnung, nach Häufigkeit:")
        for dk_category, count in unmapped_categories.most_common():
            print(f"  {count:4d}x  {dk_category}")

    if all_unmapped:
        print("\nNicht gemappte Digikey-Parameter (ggf. in schema/digikey_map.json ergänzen):")
        for mpn, entries in all_unmapped:
            print(f"  {mpn}:")
            for e in entries:
                print(f"      {e}")

    if args.dry_run:
        print("\n--dry-run: es wurde nichts in die Datenbank geschrieben.")
        print(json.dumps(records, indent=2, ensure_ascii=False))
        return

    if not records:
        # Befunde auch ohne Import schreiben - gerade dann sind sie wertvoll.
        for library_part_id, status, note in findings:
            set_library_part_match_status(library_part_id, status, note)
        if findings:
            print(f"\nBefunde an library_parts vermerkt: {len(findings)}")
        print("Keine importierbaren Datensätze.")
        return

    result = upsert_records(records, source="digikey")
    print(f"\nImport: {result['imported']} geschrieben, {len(result['errors'])} Fehler")
    for err in result["errors"]:
        print(f"  FEHLER: {err}")

    # Nur für tatsächlich geschriebene parts verknüpfen - ein an der
    # Schemavalidierung gescheiterter Datensatz darf keine MPN-Verknüpfung
    # hinterlassen, die ins Leere zeigt.
    written = set(result.get("imported_mpns", []))
    linked = 0
    for library_part_id, mpn in links:
        if mpn in written:
            link_library_part_to_mpn(library_part_id, mpn)
            linked += 1
    print(f"Verknüpft: {linked} von {len(links)} library_parts mit ihrer MPN")

    # Erst nach dem Verknüpfen: das Verknüpfen setzt den Status auf 'ok' und
    # räumt damit veraltete Vermerke früherer Läufe ab. Ein im AKTUELLEN Lauf
    # festgestellter Widerspruch muss danach kommen, sonst ginge er verloren.
    for library_part_id, status, note in findings:
        set_library_part_match_status(library_part_id, status, note)
    if findings:
        print(f"Befunde an library_parts vermerkt: {len(findings)}")

    if rate_limited:
        offen = len(candidates) - len(records) - len(misses)
        print(f"\nACHTUNG: Lauf wegen Rate-Limit vorzeitig beendet, ca. {offen} Kandidaten "
              f"noch offen.\nSpäter fortsetzen mit denselben Optionen plus --only-missing.")


if __name__ == "__main__":
    main()
