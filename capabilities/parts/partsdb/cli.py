#!/usr/bin/env python3
"""
partsdb/cli.py

Zentrale und EINZIGE Schreib-/Leseschnittstelle zur Bauteildatenbank.
Import-Skills (skills/import/*.py) erzeugen normalisierte Records und
rufen ausschließlich die upsert_*()-Funktionen bzw. diese CLI auf - sie
schreiben NIE direkt per sqlite3 in die Datenbank.

Es gibt zwei Ebenen von Daten:

1. library_parts  - Stammdaten, wie sie aus einer Bauteil-Bibliothek
                     (z.B. Pulsonix-Report) kommen. Hier ist meist NUR
                     eine Kunden-Artikelnummer bekannt, aber (noch) keine
                     Herstellerteilenummer (MPN) und keine elektrischen
                     Parameter.
2. parts / part_params - die eigentliche parametrische Wissensdatenbank,
                     eindeutig über die MPN. Wird befüllt, sobald ein
                     library_part einer echten MPN zugeordnet werden
                     konnte (z.B. via Octopart-Matching oder manuell).

Ein library_part trägt optional eine article_no (die Artikelnummer der
Warenwirtschaft aus der jeweiligen CAD-Quelle). Da dieselbe MPN in mehreren
Libraries unter unterschiedlichem part_name/article_no auftauchen kann, bleibt die
Rückverfolgbarkeit über library_parts.mpn erhalten, sobald ein Part
einer MPN zugeordnet wurde.

Format für upsert_records() (parts/part_params), siehe vorherige Version:

[
  {
    "mpn": "...", "manufacturer": "...", "category": "dcdc_converter",
    "params": {...}, "customer_refs": [...]
  }
]

Format für sync_library_parts() (Abgleich EINES Kunden mit seinem vollständigen
Library-Export: neu / geändert / entfällt):

[
  {
    "part_name": "C_ARRAY_4X_10nF_0508_X7R",
    "partition": "Netzwerke.pal",
    "customer": "ACME",
    "description": "SMD Kondensator Array",
    "family": "RCL_Netze",
    "name_stem": "C",
    "part_type": "Normal",
    "pin_count": 8,
    "footprint": "0508_4line_array",
    "value_raw": "10nF0 0508",
    "article_no": "47110003",
    "last_saved_pulsonix": "08.10.2019 13:16:28"
  }
]

Nutzung:
  python partsdb/cli.py init-db
  python partsdb/cli.py sync-library normalized_library.json --customer KUNDE --source pulsonix [--apply]
  python partsdb/cli.py query-library --customer KUNDE --name-stem D
  python partsdb/cli.py import normalized_parts.json --source octopart
  python partsdb/cli.py query --category dcdc_converter
"""
import argparse
import json
import os
import re
import sqlite3
from collections import Counter
from pathlib import Path
from datetime import date

BASE_DIR = Path(__file__).resolve().parent.parent


def _default_db_path() -> Path:
    """Ort der Bauteil-DB: parts.db im lokalen Benutzerordner dieser Fassung
    (%LOCALAPPDATA%, partsdb.userdirs.local) — nie im Programmordner (in der EXE
    schreibgeschützt und mit jedem Update weg). Private und öffentliche Fassung haben
    getrennte Benutzerordner. Die Umgebungsvariable CIRCUITXAMINER_PARTS_DB legt eine
    andere Datei fest (z. B. eine gemeinsame DB des Teams)."""
    env = os.environ.get("CIRCUITXAMINER_PARTS_DB")
    if env:
        return Path(env).expanduser()
    from partsdb import userdirs
    return userdirs.local(create=False) / "parts.db"


DB_PATH = _default_db_path()
# Früherer Ort im Programmordner: eine DB dort wird beim ersten Zugriff einmal an den
# neuen Ort kopiert (die alte Datei bleibt als Sicherung liegen).
LEGACY_DB_PATH = BASE_DIR / "db" / "parts.db"
# Grund-DB zum Mitliefern: nur parts/part_params (Bauteilwissen je MPN), nie library_parts
# (Library, Artikelnummern) und nie der Lieferstand. Versioniert, damit ein neuer
# Benutzer ohne eigenen DigiKey-Zugang Typ, Gehäuse und Kennwerte bekannter Teile hat.
SEED_PATH = BASE_DIR.parent.parent / "knowledge" / "parts" / "parts_seed.json"
SCHEMA_DIR = BASE_DIR / "schema" / "category_schemas"
FIELDS_DIR = BASE_DIR / "schema" / "fields"

REQUIRED_CORE_FIELDS = {"mpn", "manufacturer", "category"}
REQUIRED_LIBRARY_FIELDS = {"part_name", "customer"}

# Diese Schemafelder bekommen in 'parts' eine eigene Spalte, statt in
# params_json zu landen. Grund: Sie gelten für alle Kategorien und werden
# beim Suchen und Filtern am häufigsten gebraucht - als Spalte ist das
# schnell und indizierbar, als JSON-Feld nicht.
# Sie bleiben trotzdem regulär im Schema definiert (schema/fields/), damit
# Validierung und Vererbung eine einzige Quelle behalten. Import-Skills
# liefern sie einfach in 'params' mit; die Aufteilung passiert hier.
PARTS_COLUMN_FIELDS = (
    "package",
    "mounting_type",
    "operating_temp_min",
    "operating_temp_max",
    "ex_approved",
)

# Rang der Datenquellen für den Merge in upsert_records(). Höher = vertrauens-
# würdiger. Setzt die in CONTEXT.md festgehaltene Regel "manuell > lib > digikey"
# tatsächlich durch: ein niedriger eingestufter Lauf (Digikey) darf höher
# eingestufte, von Hand gepflegte Werte (v.a. die sicherheitskritischen Ex- und
# Isolationsfelder) nicht überschreiben. Unbekannte Quellen gelten als Digikey-Rang.
SOURCE_RANK = {
    "manual": 3, "ex_cert": 3, "datasheet": 3,
    "pulsonix": 2,
    "digikey": 1, "octopart": 1, "lcsc": 1,
    "parts_list": 0.5,                 # grobe Werte aus einer Bauteilliste: unter Digikey
    "backup": 0,
}


def _source_rank(source: str | None) -> int:
    return SOURCE_RANK.get(source or "", 1)


def _merge_field(new_value, old_value, new_wins: bool):
    """Wählt zwischen altem und neuem Wert eines Einzelfelds. Ein None (Feld in
    der Quelle nicht gesetzt) darf einen vorhandenen Wert nie verdrängen -
    deshalb gewinnt der höher eingestufte Wert nur, wenn er auch belegt ist."""
    if new_wins:
        return new_value if new_value is not None else old_value
    return old_value if old_value is not None else new_value

# Spalten aus parts, die in Filterbedingungen verwendet werden dürfen.
# Bewusst eine Positivliste: Feldnamen aus Nutzereingaben landen im
# SQL-Text und dürfen deshalb nie ungeprüft übernommen werden.
QUERY_COLUMNS = {
    "mpn", "type", "category", "manufacturer", "package", "mounting_type",
    "operating_temp_min", "operating_temp_max", "ex_approved", "series",
    "base_product_number", "lifecycle_status", "source", "stock", "stock_checked",
}

# Lebenszyklus-Status (parts.lifecycle_status, Vokabular von Digikey), die als
# „obsolet“ gelten: nicht mehr für neue Entwürfe beschaffbar. Klein geschrieben verglichen.
OBSOLETE_STATUSES = ("obsolete", "discontinued at digi-key", "last time buy")
# Spalten aus library_parts, die in Filterbedingungen verwendet werden dürfen
# (Positivliste wie oben). article_no = Artikelnummer der Warenwirtschaft,
# part_name = Name in der CAD-Library (in der GUI „Library-Referenz“).
LIBRARY_QUERY_COLUMNS = {"article_no", "part_name"}


def _library_condition(field: str, op: str, value: str) -> tuple[str, str]:
    """Bedingung auf eine library_parts-Spalte (Alias lp). Textspalte: der Wert bleibt
    Text (eine Artikelnummer ist keine Zahl), deshalb nur =, != und ~."""
    if op not in ("=", "!=", "~"):
        raise ValueError(f"'{field}' ist Text: nur =, != oder ~")
    if op == "~":
        return f"LOWER(lp.{field}) LIKE ?", f"%{value.lower()}%"
    return f"lp.{field} {op} ?", value


_migrated: set = set()


def _adopt_legacy_db() -> None:
    """Einmaliger Umzug: gibt es am neuen Ort noch keine DB, aber eine am früheren Ort
    im Programmordner, wird sie über die SQLite-Sicherung kopiert. Nur für den
    Standardort — eine umgebogene DB_PATH (Tests, CIRCUITXAMINER_PARTS_DB) bleibt unberührt."""
    if DB_PATH != _default_db_path() or DB_PATH.exists() or not LEGACY_DB_PATH.is_file():
        return
    src = sqlite3.connect(f"file:{LEGACY_DB_PATH.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(DB_PATH)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    print(f"Bauteil-DB übernommen: {LEGACY_DB_PATH} -> {DB_PATH}")


# --------------------------------------------------------------------------
# Schutz der DB: Prüfung beim Öffnen, Sicherung vor dem Schreiben, Wiederherstellen
# --------------------------------------------------------------------------
# Anlass (2026-12-20): Die DB war beschädigt (Seitenverweise hinter das Dateiende) und es
# gab keine Sicherung. Seitdem gilt:
#   - Jeder Prozess prüft die DB beim ersten Öffnen (PRAGMA quick_check). Ist sie
#     beschädigt, bricht jeder Zugriff mit DatabaseCorrupt ab — nie still weiterarbeiten
#     und dabei die Schäden vergrößern; die Meldung nennt die letzte gute Sicherung.
#   - Vor dem ersten Schreiben eines Prozesses entsteht eine Sicherung (SQLite-Online-
#     Sicherung, konsistent auch während anderer Zugriffe), höchstens alle
#     BACKUP_INTERVAL_H Stunden; gesichert wird nur eine geprüfte DB. BACKUP_KEEP
#     Sicherungen bleiben liegen, dazu je Tag die erste (BACKUP_DAYS Tage).
#   - Schreiber warten auf einen gerade schreibenden anderen Prozess (BUSY_TIMEOUT_S)
#     statt abzubrechen.
#   - `cli.py restore-backup` stellt die letzte gute Sicherung wieder her (die defekte
#     Datei wird beiseitegelegt, nie gelöscht).
# Kein WAL-Modus: die DB darf auf einem Netzlaufwerk liegen (CIRCUITXAMINER_PARTS_DB),
# dort ist WAL nicht zulässig.
BACKUP_KEEP = 20                 # jüngste Sicherungen, die immer liegen bleiben
BACKUP_DAYS = 30                 # zusätzlich je Tag die erste Sicherung, so viele Tage
BACKUP_INTERVAL_H = 1.0          # höchstens eine Sicherung je Stunde vor dem Schreiben
BUSY_TIMEOUT_S = 30              # so lange wartet ein Zugriff auf einen anderen Schreiber

_checked: set = set()            # DB-Dateien, die dieser Prozess geprüft hat
_backed_up: set = set()          # DB-Dateien, vor deren Schreiben dieser Prozess gesichert hat


class DatabaseCorrupt(sqlite3.DatabaseError):
    """Die Bauteil-DB ist beschädigt; die Meldung sagt, wie sie wiederhergestellt wird."""


def backup_dir() -> Path:
    return DB_PATH.parent / "parts_backups"


def _integrity(conn) -> str:
    """'ok' oder die ersten Fehlerzeilen von PRAGMA quick_check."""
    try:
        rows = conn.execute("PRAGMA quick_check(5)").fetchall()
    except sqlite3.DatabaseError as e:
        return str(e)
    return "\n".join(r[0] for r in rows)


def list_backups() -> list[Path]:
    """Sicherungen der DB, neueste zuerst (nur die automatischen/manuellen, nicht
    beiseitegelegte defekte Dateien)."""
    d = backup_dir()
    return sorted(d.glob("parts_20*.db"), reverse=True) if d.is_dir() else []


def _corrupt_message(detail: str) -> str:
    good = list_backups()
    hint = (f"Letzte Sicherung: {good[0]}\nWiederherstellen (App vorher schließen):\n"
            f"  python capabilities/parts/partsdb/cli.py restore-backup"
            if good else "Es gibt keine Sicherung — Neuaufbau nach capabilities/parts/CONTEXT.md.")
    return (f"Bauteil-DB beschädigt: {DB_PATH}\n{detail.splitlines()[0] if detail else ''}\n"
            f"Es wird nichts gelesen oder geschrieben, damit der Schaden nicht wächst.\n{hint}")


def _connect(path: Path) -> sqlite3.Connection:
    """Verbindung mit Wartezeit auf andere Schreiber; ist schon der Dateikopf unlesbar,
    DatabaseCorrupt."""
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S)
    try:
        conn.execute("PRAGMA synchronous=FULL")
    except sqlite3.DatabaseError as e:
        conn.close()
        if isinstance(e, sqlite3.OperationalError):        # z.B. gesperrt: kein Schaden
            raise
        raise DatabaseCorrupt(_corrupt_message(str(e))) from e
    return conn


def _prune_backups() -> None:
    """Ältere Sicherungen löschen: es bleiben die BACKUP_KEEP jüngsten und je Tag der
    letzten BACKUP_DAYS Tage die erste."""
    from datetime import datetime, timedelta
    files = list_backups()
    keep = set(files[:BACKUP_KEEP])
    first_of_day: dict = {}
    for f in reversed(files):                              # älteste zuerst
        first_of_day.setdefault(f.name[6:16], f)           # parts_YYYY-MM-DD_HHMMSS.db
    limit = (datetime.now() - timedelta(days=BACKUP_DAYS)).strftime("%Y-%m-%d")
    keep |= {f for day, f in first_of_day.items() if day >= limit}
    for f in files:
        if f not in keep:
            f.unlink(missing_ok=True)


def backup_db(force: bool = False) -> Path | None:
    """Sicherung der DB nach parts_backups/parts_<Datum>_<Zeit>.db (SQLite-Online-
    Sicherung). Ohne `force` nur, wenn die jüngste älter als BACKUP_INTERVAL_H ist.
    Gesichert wird nur eine geprüfte DB (sonst DatabaseCorrupt). Rückgabe: Pfad oder None."""
    import time
    from datetime import datetime
    if not DB_PATH.is_file():
        return None
    newest = list_backups()[:1]
    if not force and newest and time.time() - newest[0].stat().st_mtime < BACKUP_INTERVAL_H * 3600:
        return None
    src = _connect(DB_PATH)
    try:
        detail = _integrity(src)
        if detail != "ok":
            raise DatabaseCorrupt(_corrupt_message(detail))
        backup_dir().mkdir(parents=True, exist_ok=True)
        dst_path = backup_dir() / f"parts_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.db"
        dst = sqlite3.connect(dst_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    _prune_backups()
    return dst_path


def _before_write() -> None:
    """Von jeder schreibenden Funktion zuerst aufgerufen: einmal je Prozess und DB eine
    Sicherung (backup_db, mit Mindestabstand)."""
    if DB_PATH in _backed_up or not DB_PATH.is_file():     # neue DB: noch nichts zu sichern
        return
    backup_db()
    _backed_up.add(DB_PATH)


def restore_backup(path: Path | None = None) -> Path:
    """Sicherung (Standard: die jüngste, die die Prüfung besteht) als DB einsetzen. Die
    bisherige DB wird als parts_backups/defekt_<Zeit>.db beiseitegelegt, nie gelöscht.
    Nur mit geschlossener App aufrufen. Rückgabe: die eingesetzte Sicherung."""
    from datetime import datetime
    candidates = [Path(path)] if path else list_backups()
    for cand in candidates:
        c = sqlite3.connect(f"file:{cand.as_posix()}?mode=ro", uri=True)
        try:
            ok = _integrity(c) == "ok"
        finally:
            c.close()
        if ok:
            break
    else:
        raise FileNotFoundError("Keine heile Sicherung gefunden in " + str(backup_dir()))
    if DB_PATH.is_file():
        backup_dir().mkdir(parents=True, exist_ok=True)
        aside = backup_dir() / f"defekt_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.db"
        DB_PATH.replace(aside)
        for suffix in ("-journal", "-wal", "-shm"):        # Reste gehören zur alten Datei
            extra = DB_PATH.with_name(DB_PATH.name + suffix)
            if extra.is_file():
                extra.replace(aside.with_name(aside.name + suffix))
    src = sqlite3.connect(f"file:{cand.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(DB_PATH)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    _checked.discard(DB_PATH)
    return cand


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _adopt_legacy_db()
    conn = _connect(DB_PATH)
    if DB_PATH not in _checked:                  # einmal je Prozess und DB-Datei
        detail = _integrity(conn)
        if detail != "ok":
            conn.close()
            raise DatabaseCorrupt(_corrupt_message(detail))
        _checked.add(DB_PATH)
    if DB_PATH not in _migrated:                 # einmal je Prozess und DB-Datei
        _migrated.add(DB_PATH)
        migrate_schema(conn)
        conn.commit()
    return conn


def init_db() -> None:
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS parts (
            mpn TEXT PRIMARY KEY,
            type TEXT,
            category TEXT NOT NULL,
            manufacturer TEXT NOT NULL,
            description TEXT,
            package TEXT,
            mounting_type TEXT,
            operating_temp_min REAL,
            operating_temp_max REAL,
            ex_approved INTEGER,
            series TEXT,
            base_product_number TEXT,
            datasheet_url TEXT,
            product_url TEXT,
            lifecycle_status TEXT,
            stock INTEGER,
            stock_checked TEXT,
            source TEXT,
            first_seen TEXT,
            last_verified TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_parts_category ON parts(category);
        CREATE INDEX IF NOT EXISTS idx_parts_type ON parts(type);
        CREATE INDEX IF NOT EXISTS idx_parts_package ON parts(package);
        CREATE INDEX IF NOT EXISTS idx_parts_base_product ON parts(base_product_number);

        CREATE TABLE IF NOT EXISTS part_params (
            mpn TEXT PRIMARY KEY REFERENCES parts(mpn),
            category_schema_version TEXT,
            params_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS library_parts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            part_name TEXT NOT NULL,
            partition TEXT,
            customer TEXT NOT NULL,
            description TEXT,
            family TEXT,
            name_stem TEXT,
            part_type TEXT,
            pin_count INTEGER,
            footprint TEXT,
            value_raw TEXT,
            article_no TEXT,
            mpn TEXT,
            last_saved_pulsonix TEXT,
            match_status TEXT,
            match_note TEXT,
            match_checked TEXT,
            generic_category TEXT,
            generic_params_json TEXT,
            pins_json TEXT,
            source TEXT,
            first_seen TEXT,
            last_verified TEXT,
            UNIQUE (customer, partition, part_name)
        );
        """
    )
    # Erst nachrüsten, dann indizieren: bei einer bereits bestehenden
    # library_parts-Tabelle gibt es die Spalte vorher noch nicht.
    migrate_schema(conn)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_match_status ON library_parts(match_status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_parts_ex_approved ON parts(ex_approved)")
    conn.commit()
    conn.close()
    print(f"DB initialisiert unter {DB_PATH}")


def migrate_schema(conn: sqlite3.Connection) -> None:
    """Ergänzt fehlende Spalten in bestehenden Tabellen.

    CREATE TABLE IF NOT EXISTS lässt vorhandene Tabellen unangetastet, neue
    Felder kämen also nie an. ALTER TABLE ADD COLUMN ist verlustfrei - im
    Gegensatz zu einem Neuaufbau, der importierte CAD-Daten zerstören würde."""
    added = []
    # Umbenennungen (alt -> neu): library_parts.part_number hieß wie der
    # Bestellschlüssel der Factsheets, ist aber die Artikelnummer; library_file ist die
    # Partition der Library (so heißt der Teil einer Library in Xpedition; in Pulsonix
    # die .pal-Datei).
    for table, old, new in (("library_parts", "part_number", "article_no"),
                            ("library_parts", "library_file", "partition")):
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if old in existing and new not in existing:
            conn.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")
            added.append(f"{table}.{old} -> {new}")
    for table, column, ddl in (
        ("library_parts", "match_status", "TEXT"),
        ("library_parts", "match_note", "TEXT"),
        ("library_parts", "match_checked", "TEXT"),
        # Generisches Teil (Kennwerte nur im Namen): Gruppe + Kennwerte, abgeleitet
        # aus der Library-Konvention (set_library_generic)
        ("library_parts", "generic_category", "TEXT"),
        ("library_parts", "generic_params_json", "TEXT"),
        # Gate-Tabelle des Library-Teils: [[Gate, Symbol, Symbol-Pin, Footprint-Pin(s),
        # Logic Name], …] (Pulsonix-Report „Part Details“)
        ("library_parts", "pins_json", "TEXT"),
        ("parts", "ex_approved", "INTEGER"),
        # Lieferstand beim Lieferanten (set_availability): Bestand + Abfragedatum
        ("parts", "stock", "INTEGER"),
        ("parts", "stock_checked", "TEXT"),
        # Puffer der Online-Pinnings: Prüfsumme des Stands, der ins Factsheet übernommen
        # (bzw. mit ihm abgeglichen) ist; weicht `checksum` ab, ist der Stand ungeprüft
        ("part_pinouts", "reviewed_checksum", "TEXT"),
        ("part_pinouts", "reviewed", "TEXT"),
    ):
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if existing and column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            added.append(f"{table}.{column}")
    # Pinning aus Online-Quellen (EasyEDA …): Rohdaten je MPN und Quelle, nicht in der
    # Grund-DB (Lizenz der Quelle); status "ok" oder "not_found" (kein erneuter Abruf)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS part_pinouts (
            mpn TEXT NOT NULL,
            source TEXT NOT NULL,
            status TEXT NOT NULL,
            source_id TEXT,
            source_name TEXT,
            package TEXT,
            pins_json TEXT,
            pads_json TEXT,
            datasheet_url TEXT,
            checksum TEXT,
            fetched TEXT NOT NULL,
            reviewed_checksum TEXT,
            reviewed TEXT,
            PRIMARY KEY (mpn, source)
        )""")
    if added:
        print(f"Schema ergänzt: {', '.join(added)}")


def reset_parts() -> None:
    """Verwirft parts/part_params und legt sie neu an.

    Gedacht für Strukturänderungen an 'parts': Die Daten dort stammen
    vollständig aus dem Enrichment und lassen sich per API neu holen.
    library_parts bleibt unangetastet - dort stecken die importierten
    CAD-Daten, die nicht ohne Weiteres reproduzierbar sind. Die
    MPN-Verknüpfungen in library_parts.mpn werden mit zurückgesetzt,
    damit keine Verweise auf gelöschte parts stehen bleiben."""
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    # Vor dem Löschen sichern. Ein Neuaufbau über die API ist nicht garantiert
    # möglich (Tageskontingent), und manuell nachgepflegte Werte sind ohnehin
    # nicht reproduzierbar. Die Sicherung lässt sich mit
    # 'import <datei> --source backup' zurückspielen.
    rows = [dict(r) for r in cur.execute(
        "SELECT p.*, pp.category_schema_version, pp.params_json "
        "FROM parts p LEFT JOIN part_params pp ON p.mpn = pp.mpn"
    )]
    count = len(rows)

    if rows:
        for r in rows:
            r["params"] = json.loads(r.pop("params_json") or "{}")
            r["schema_version"] = r.pop("category_schema_version", None)
            # Spaltenwerte zurück in params legen, damit die Sicherung wieder
            # dem Eingabeformat von upsert_records() entspricht.
            for field in PARTS_COLUMN_FIELDS:
                value = r.pop(field, None)
                if value is not None:
                    r["params"][field] = value
        backup_dir = DB_PATH.parent / "parts_backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = backup_dir / f"parts_{date.today().isoformat()}.json"
        backup_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Sicherung von {count} parts: {backup_path}")

    conn.executescript(
        """
        DROP TABLE IF EXISTS part_params;
        DROP TABLE IF EXISTS parts;
        UPDATE library_parts SET mpn = NULL;
        """
    )
    conn.commit()
    conn.close()
    print(f"{count} parts verworfen, MPN-Verknüpfungen zurückgesetzt.")
    init_db()


# --------------------------------------------------------------------------
# parts / part_params  (parametrische Ebene, MPN-basiert)
# --------------------------------------------------------------------------

def load_field_library() -> dict:
    """Lädt alle wiederverwendbaren Feld-Definitionen aus schema/fields/*.json.
    Keys sind '<dateiname>.<feldname>', z.B. 'power.output_current_max'."""
    library = {}
    for f in sorted(FIELDS_DIR.glob("*.json")):
        for name, spec in json.loads(f.read_text(encoding="utf-8")).items():
            library[f"{f.stem}.{name}"] = spec
    return library


def load_category_schema(category: str) -> dict:
    """Lädt ein Kategorie-Schema und löst dessen 'inherit'-Liste gegen die
    Feld-Bibliothek (schema/fields/) auf. Pro geerbtem Feld kann 'overrides'
    einzelne Eigenschaften (z.B. 'required' oder eine präzisierte
    'description') überschreiben. Lokale 'fields' haben immer Vorrang."""
    schema_file = SCHEMA_DIR / f"{category}.json"
    if not schema_file.exists():
        raise ValueError(
            f"Kein Schema gefunden für Kategorie '{category}' (erwartet: {schema_file})"
        )
    schema = json.loads(schema_file.read_text(encoding="utf-8"))

    field_library = load_field_library()
    overrides = schema.get("overrides", {})
    fields = {}
    for ref in schema.get("inherit", []):
        if ref not in field_library:
            raise ValueError(f"Schema '{category}': unbekannte Feldreferenz '{ref}' in 'inherit'")
        name = ref.split(".", 1)[1]
        spec = dict(field_library[ref])
        spec.update(overrides.get(ref, {}))
        fields[name] = spec

    fields.update(schema.get("fields", {}))
    schema["fields"] = fields
    return schema


def validate_params(category: str, params: dict, available=None) -> list[str]:
    """Prüft params gegen das Kategorie-Schema.

    `available` (optional): Menge der Feldnamen, die im ZUSAMMENGEFÜHRTEN Record
    vorhanden sind. Für partielle Overlays (manuelle Ebene über einem bereits
    angereicherten Datensatz): ein Pflichtfeld darf aus dem vorhandenen Stand
    stammen und muss nicht im Overlay selbst stehen. Typ-/Enum-Prüfung betrifft
    weiterhin nur die in `params` tatsächlich gesetzten Felder. Ohne Angabe wird
    der Record standalone geprüft (available = params) - bisheriges Verhalten."""
    schema = load_category_schema(category)
    type_map = {"number": (int, float), "string": str, "boolean": bool, "array": list}
    present = params if available is None else available
    errors = []
    for field, spec in schema.get("fields", {}).items():
        if spec.get("required") and field not in present:
            errors.append(f"Pflichtfeld fehlt: {field}")
            continue
        if field in params and spec.get("type") in type_map:
            if not isinstance(params[field], type_map[spec["type"]]):
                errors.append(
                    f"Feld '{field}' hat falschen Typ "
                    f"(erwartet {spec['type']}, bekommen {type(params[field]).__name__})"
                )
        # Enum nur bei Skalaren prüfen (nicht bei Listen).
        if field in params and "enum" in spec and not isinstance(params[field], list) \
                and params[field] not in spec["enum"]:
            errors.append(f"Feld '{field}' hat ungültigen Wert '{params[field]}'")
    return errors


def upsert_records(records: list[dict], source: str, dry_run: bool = False) -> dict:
    """Schreibt parts/part_params. Liefert neben der Anzahl auch die Liste der
    tatsächlich geschriebenen MPNs, damit Aufrufer Folgeaktionen (z.B. das
    Verknüpfen von library_parts) nur für erfolgreiche Datensätze ausführen.

    `dry_run`: validiert + merged wie sonst, schreibt aber nichts. Für Vorschau/
    --dry-run; imported_mpns enthält dann die Records, die geschrieben WÜRDEN."""
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    today = date.today().isoformat()
    imported, errors, imported_mpns = 0, [], []

    for rec in records:
        missing = REQUIRED_CORE_FIELDS - rec.keys()
        if missing:
            errors.append(f"{rec.get('mpn', '<unbekannt>')}: fehlende Kernfelder {missing}")
            continue

        params = dict(rec.get("params", {}))
        schema = load_category_schema(rec["category"])

        # Allgemeingültige Felder aus params herauslösen - sie werden zu
        # eigenen Spalten und dürfen nicht doppelt in params_json stehen.
        columns = {field: params.pop(field, None) for field in PARTS_COLUMN_FIELDS}

        # Bisherigen Stand lesen und quellenabhängig mergen statt blind
        # überschreiben. Sonst würde z.B. ein Digikey-Lauf die manuell
        # gepflegten, sicherheitskritischen Ex-/Isolationsfelder eines bereits
        # vorhandenen Datensatzes löschen. Regel: SOURCE_RANK entscheidet, wer
        # bei einem Feldkonflikt gewinnt; ein nicht gesetztes Feld verdrängt nie.
        existing = cur.execute(
            "SELECT source, type, category, manufacturer, description, package, "
            "mounting_type, operating_temp_min, operating_temp_max, ex_approved, "
            "series, base_product_number, datasheet_url, product_url, lifecycle_status "
            "FROM parts WHERE mpn=?", (rec["mpn"],)).fetchone()
        prow = cur.execute(
            "SELECT params_json FROM part_params WHERE mpn=?", (rec["mpn"],)).fetchone()
        existing_params = json.loads(prow["params_json"]) if prow and prow["params_json"] else {}

        new_wins = existing is None or _source_rank(source) >= _source_rank(existing["source"])

        merged_params = {**existing_params, **params} if new_wins else {**params, **existing_params}

        def keep(new_value, name):
            return _merge_field(new_value, existing[name] if existing else None, new_wins)

        winning_source = source if new_wins else existing["source"]
        merged_category = rec["category"] if new_wins else existing["category"]
        merged_type = schema.get("type") if new_wins else existing["type"]
        merged_columns = {name: keep(columns[name], name) for name in PARTS_COLUMN_FIELDS}

        # Validierung gegen den ZUSAMMENGEFÜHRTEN Record: ein Pflichtfeld darf aus
        # dem bereits vorhandenen (z.B. per Digikey angereicherten) Stand stammen,
        # sodass ein reiner Overlay nur die Nicht-Basis-Felder tragen muss. Typ-/
        # Enum-geprüft wird nur, was DIESER Record setzt. Spaltenfelder (package,
        # ...) sind ebenfalls Schemafelder und zählen zum Vorhandensein.
        available = set(merged_params) | {n for n, v in merged_columns.items() if v is not None}
        provided = {**params, **{n: v for n, v in columns.items() if v is not None}}
        param_errors = validate_params(merged_category, provided, available=available)
        if param_errors:
            errors.append(f"{rec['mpn']}: {param_errors}")
            continue

        if dry_run:
            imported += 1
            imported_mpns.append(rec["mpn"])
            continue

        cur.execute(
            """
            INSERT INTO parts (mpn, type, category, manufacturer, description,
                                package, mounting_type, operating_temp_min, operating_temp_max,
                                ex_approved, series, base_product_number, datasheet_url, product_url,
                                lifecycle_status, source, first_seen, last_verified)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(mpn) DO UPDATE SET
                type=excluded.type,
                category=excluded.category,
                manufacturer=excluded.manufacturer,
                description=excluded.description,
                package=excluded.package,
                mounting_type=excluded.mounting_type,
                operating_temp_min=excluded.operating_temp_min,
                operating_temp_max=excluded.operating_temp_max,
                ex_approved=excluded.ex_approved,
                series=excluded.series,
                base_product_number=excluded.base_product_number,
                datasheet_url=excluded.datasheet_url,
                product_url=excluded.product_url,
                lifecycle_status=excluded.lifecycle_status,
                source=excluded.source,
                last_verified=excluded.last_verified
            """,
            (
                rec["mpn"], merged_type, merged_category,
                keep(rec["manufacturer"], "manufacturer"),
                keep(rec.get("description"), "description"),
                merged_columns["package"],
                merged_columns["mounting_type"],
                merged_columns["operating_temp_min"],
                merged_columns["operating_temp_max"],
                merged_columns["ex_approved"],
                keep(rec.get("series"), "series"),
                keep(rec.get("base_product_number"), "base_product_number"),
                keep(rec.get("datasheet_url"), "datasheet_url"),
                keep(rec.get("product_url"), "product_url"),
                keep(rec.get("lifecycle_status"), "lifecycle_status"),
                winning_source, today, today,
            ),
        )

        cur.execute(
            """
            INSERT INTO part_params (mpn, category_schema_version, params_json)
            VALUES (?, ?, ?)
            ON CONFLICT(mpn) DO UPDATE SET
                category_schema_version=excluded.category_schema_version,
                params_json=excluded.params_json
            """,
            (
                rec["mpn"],
                rec.get("schema_version") or schema.get("version", "1.0"),
                json.dumps(merged_params, ensure_ascii=False),
            ),
        )
        imported += 1
        imported_mpns.append(rec["mpn"])

    conn.commit()
    conn.close()
    return {"imported": imported, "errors": errors, "imported_mpns": imported_mpns}


# --------------------------------------------------------------------------
# library_parts  (Stammdaten-Ebene, noch ohne MPN)
# --------------------------------------------------------------------------

# Stammdatenfelder, die ein Library-Abgleich vergleicht und überschreibt.
LIBRARY_SYNC_FIELDS = ("description", "family", "name_stem", "part_type", "pin_count",
                       "footprint", "value_raw", "article_no", "last_saved_pulsonix",
                       "pins_json")
# Ändert sich eines davon, stimmt die bisherige MPN-Zuordnung womöglich nicht mehr:
# Verknüpfung lösen, damit der nächste Anreicherungslauf sie neu prüft.
LIBRARY_RELINK_FIELDS = ("value_raw", "article_no")


def sync_library_parts(records: list[dict], customer: str, source: str, apply: bool = False,
                       allow_missing_libraries: bool = False) -> dict:
    """Gleicht die library_parts EINES Kunden mit einem vollständigen Library-Export ab.

    Der Export ist die Wahrheit: neue Teile kommen dazu, geänderte werden
    aktualisiert, Teile, die im Export fehlen, werden entfernt (die parts-Zeilen
    mit den Digikey-Daten bleiben - sie hängen an der MPN, nicht an der Library).
    Ändern sich Wert oder Artikelnummer, wird die MPN-Verknüpfung gelöst
    (LIBRARY_RELINK_FIELDS); eine von Hand gesetzte (match_status 'manual_…')
    bleibt und wird nur gemeldet.

    Schutz gegen unvollständige Exporte: Fehlt eine ganze .pal, die bisher da
    war (typisch: in Pulsonix 'include subfolders' vergessen), wird ohne
    allow_missing_libraries nichts geschrieben (blocked).

    Ohne apply nur Probelauf. Rückgabe (immer gleich aufgebaut):
      added    [{part_name, partition}]
      changed  [{part_name, partition, fields: {feld: (alt, neu)}, relink, manual}]
      removed  [{part_name, partition, mpn, match_status}]
      unchanged, missing_libraries, new_libraries, errors, blocked, applied
    """
    errors, incoming = [], {}
    for rec in records:
        missing = REQUIRED_LIBRARY_FIELDS - rec.keys()
        if missing:
            errors.append(f"{rec.get('part_name', '<unbekannt>')}: fehlende Kernfelder {missing}")
            continue
        incoming[(rec.get("partition"), rec["part_name"])] = {**rec, "customer": customer}

    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    existing = {(r["partition"], r["part_name"]): dict(r) for r in conn.execute(
        "SELECT * FROM library_parts WHERE customer = ?", (customer,))}

    old_libs = {k[0] for k in existing}
    new_libs = {k[0] for k in incoming}
    result = {
        "added": [], "changed": [], "removed": [], "unchanged": 0, "errors": errors,
        "missing_libraries": sorted(old_libs - new_libs, key=str),
        "new_libraries": sorted(new_libs - old_libs, key=str),
        "blocked": None, "applied": False,
    }
    for key, rec in incoming.items():
        old = existing.get(key)
        if old is None:
            result["added"].append({"part_name": key[1], "partition": key[0]})
            continue
        diff = {f: (old[f], rec.get(f)) for f in LIBRARY_SYNC_FIELDS
                if (old[f] if old[f] != "" else None) != (rec.get(f) if rec.get(f) != "" else None)}
        if not diff:
            result["unchanged"] += 1
            continue
        relink = bool(old["mpn"] or old["match_status"]) and any(f in diff for f in LIBRARY_RELINK_FIELDS)
        result["changed"].append({
            "part_name": key[1], "partition": key[0], "fields": diff, "relink": relink,
            "manual": (old["match_status"] or "").startswith("manual_")})
    for key, old in existing.items():
        if key not in incoming:
            result["removed"].append({"part_name": key[1], "partition": key[0],
                                      "mpn": old["mpn"], "match_status": old["match_status"]})

    if result["missing_libraries"] and not allow_missing_libraries:
        result["blocked"] = ("Im Export fehlen ganze Libraries, die bisher da waren: "
                             + ", ".join(map(str, result["missing_libraries"]))
                             + ". Unvollständiger Export? (Pulsonix: 'include subfolders')")
    if not apply or result["blocked"]:
        conn.close()
        return result

    today = date.today().isoformat()
    with conn:
        for item in result["added"]:
            rec = incoming[(item["partition"], item["part_name"])]
            conn.execute(
                "INSERT INTO library_parts (part_name, partition, customer, "
                + ", ".join(LIBRARY_SYNC_FIELDS)
                + ", source, first_seen, last_verified) VALUES ("
                + ", ".join("?" * (3 + len(LIBRARY_SYNC_FIELDS) + 3)) + ")",
                (rec["part_name"], rec.get("partition"), customer,
                 *(rec.get(f) for f in LIBRARY_SYNC_FIELDS), source, today, today))
        for item in result["changed"]:
            rec = incoming[(item["partition"], item["part_name"])]
            sets = [f"{f}=?" for f in LIBRARY_SYNC_FIELDS] + ["source=?", "last_verified=?"]
            if item["relink"] and not item["manual"]:
                sets += ["mpn=NULL", "match_status=NULL", "match_note=NULL", "match_checked=NULL"]
            conn.execute(
                f"UPDATE library_parts SET {', '.join(sets)} "
                "WHERE customer=? AND partition IS ? AND part_name=?",
                (*(rec.get(f) for f in LIBRARY_SYNC_FIELDS), source, today,
                 customer, item["partition"], item["part_name"]))
        for item in result["removed"]:
            conn.execute("DELETE FROM library_parts WHERE customer=? AND partition IS ? AND part_name=?",
                         (customer, item["partition"], item["part_name"]))
        # Der Export ist die Wahrheit: jede Zeile des Kunden stammt jetzt aus dieser Quelle
        conn.execute("UPDATE library_parts SET source=? WHERE customer=?", (source, customer))
    conn.close()
    result["applied"] = True
    return result


def format_sync_result(result: dict, limit: int | None = 15) -> str:
    """Lesbare Zusammenfassung eines sync_library_parts-Ergebnisses (Konsole/Dialog)."""
    def names(items, fmt):
        shown = items if limit is None else items[:limit]
        lines = [f"    {fmt(i)}" for i in shown]
        if len(items) > len(shown):
            lines.append(f"    … und {len(items) - len(shown)} weitere")
        return lines

    stamp_only = [c for c in result["changed"] if set(c["fields"]) == {"last_saved_pulsonix"}]
    real = [c for c in result["changed"] if c not in stamp_only]
    out = [f"Neu: {len(result['added'])}   geändert: {len(real)} (+{len(stamp_only)} nur Speicherstempel)   "
           f"entfällt: {len(result['removed'])}   unverändert: {result['unchanged']}"]
    if result["new_libraries"]:
        out.append(f"  neue Libraries: {', '.join(map(str, result['new_libraries']))}")
    if result["missing_libraries"]:
        out.append(f"  FEHLENDE Libraries: {', '.join(map(str, result['missing_libraries']))}")
    if result["added"]:
        out.append("  neu:")
        out += names(result["added"], lambda i: f"{i['part_name']}  [{i['partition']}]")
    if real:
        out.append("  geändert:")

        def fmt_changed(c):
            fields = ", ".join(f"{f}: {a!r} -> {b!r}" for f, (a, b) in c["fields"].items()
                               if f != "last_saved_pulsonix")
            note = ("  => Zuordnung neu prüfen" if c["relink"] and not c["manual"]
                    else "  => manuelle Zuordnung bleibt, bitte prüfen" if c["relink"] else "")
            return f"{c['part_name']}  [{c['partition']}]  {fields}{note}"
        out += names(real, fmt_changed)
    if result["removed"]:
        out.append("  entfällt:")
        out += names(result["removed"], lambda i: f"{i['part_name']}  [{i['partition']}]"
                     + (f"  (war verknüpft: {i['mpn']})" if i["mpn"] else ""))
    for err in result["errors"]:
        out.append(f"  FEHLER: {err}")
    if result["blocked"]:
        out.append(f"\nNICHT übernommen: {result['blocked']}")
    elif result["applied"]:
        out.append("\nÜbernommen.")
    return "\n".join(out)


# Prüfergebnisse der Zuordnung library_part -> MPN.
# Die Trennung ist wichtig, weil sie über die Zuständigkeit entscheidet:
# 'no_hit' und 'ambiguous' deuten auf einen Fehler in der CAD-Library und
# gehören dem Library-Verantwortlichen gemeldet. 'no_group' ist dagegen eine
# Lücke in UNSEREM Schema und darf nie in einem Fehlerbericht an ihn landen.
MATCH_STATUS_LIBRARY_ISSUE = ("no_hit", "ambiguous")
MATCH_STATUS_OWN_GAP = ("no_group",)


def set_library_part_match_status(library_part_id: int, status: str, note: str | None = None) -> None:
    """Hält fest, warum ein library_part nicht (sauber) zugeordnet werden
    konnte, damit Folgeläufe nicht erneut darüber stolpern.

    Von Hand gesetzte Status ('manual_...') werden nie überschrieben - eine
    menschliche Beurteilung wiegt schwerer als ein automatischer Lauf."""
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT match_status FROM library_parts WHERE id=?", (library_part_id,))
    row = cur.fetchone()
    if row and (row[0] or "").startswith("manual_"):
        conn.close()
        return
    conn.execute(
        "UPDATE library_parts SET match_status=?, match_note=?, match_checked=? WHERE id=?",
        (status, note, date.today().isoformat(), library_part_id),
    )
    conn.commit()
    conn.close()


def link_library_part_to_mpn(library_part_id: int, mpn: str) -> None:
    """Hinterlegt die zugeordnete MPN an einem library_part.

    Das ist die Brücke zwischen CAD-Ebene (library_parts) und der
    parametrischen Ebene (parts): dieselbe MPN kann an mehreren
    library_parts aus verschiedenen Libraries hängen, dadurch
    bleibt nachvollziehbar, woher ein Bauteil ursprünglich kam."""
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    cur = conn.cursor()
    # Eine manuelle Beurteilung bleibt unangetastet. Ein automatisch
    # gesetzter Vermerk wird dagegen zurückgesetzt: er stammt aus einem
    # früheren Lauf und gilt nur, wenn der aktuelle Lauf denselben
    # Widerspruch erneut feststellt - der schreibt ihn danach neu.
    cur.execute("SELECT match_status FROM library_parts WHERE id=?", (library_part_id,))
    row = cur.fetchone()
    if row and (row[0] or "").startswith("manual_"):
        conn.execute(
            "UPDATE library_parts SET mpn=?, last_verified=? WHERE id=?",
            (mpn, date.today().isoformat(), library_part_id),
        )
    else:
        conn.execute(
            "UPDATE library_parts SET mpn=?, last_verified=?, "
            "match_status='ok', match_note=NULL, match_checked=? WHERE id=?",
            (mpn, date.today().isoformat(), date.today().isoformat(), library_part_id),
        )
    conn.commit()
    conn.close()


# --------------------------------------------------------------------------
# Lieferstand (Bestand + Lebenszyklus beim Lieferanten)
# --------------------------------------------------------------------------

def library_mpns(customer: str | None = None) -> list[str]:
    """MPNs der angereicherten Library-Teile (mit parts-Zeile), optional eines Kunden;
    sortiert, ohne Doppel. Grundlage für das Aktualisieren der Lieferstände."""
    conn = get_connection()
    sql = ("SELECT DISTINCT lp.mpn FROM library_parts lp JOIN parts p ON p.mpn = lp.mpn "
           "WHERE lp.mpn IS NOT NULL" + (" AND lp.customer = ?" if customer else "")
           + " ORDER BY lp.mpn")
    rows = conn.execute(sql, (customer,) if customer else ()).fetchall()
    conn.close()
    return [r[0] for r in rows]


def set_availability(items: dict[str, dict], checked: str | None = None) -> int:
    """Lieferstand vorhandener parts setzen: {mpn: {"stock": int, "lifecycle_status":
    str|None}}. Der Lieferstand ist eine Momentaufnahme des Lieferanten und gilt
    unabhängig von SOURCE_RANK (der Lebenszyklus eines Teils ist keine Handangabe);
    ein fehlender Status lässt den bisherigen stehen. `checked` = Abfragedatum
    (Standard heute). Rückgabe: Zahl der geänderten Zeilen; unbekannte MPNs zählen nicht."""
    checked = checked or date.today().isoformat()
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    changed = 0
    for mpn, info in items.items():
        stock = info.get("stock")
        cur = conn.execute(
            "UPDATE parts SET stock = ?, stock_checked = ?, "
            "lifecycle_status = COALESCE(?, lifecycle_status) WHERE mpn = ?",
            (None if stock is None else int(stock), checked,
             info.get("lifecycle_status") or None, mpn))
        changed += cur.rowcount
    conn.commit()
    conn.close()
    return changed


def set_pinout(mpn: str, source: str, record: dict | None, fetched: str | None = None) -> None:
    """Pinning einer Online-Quelle zur MPN ablegen (ersetzt den alten Stand dieser Quelle).
    record: {source_id, source_name, package, pins: {Pin-Nummer: Name}, pads: [{num, pos:
    [x, y] mm von oben, size}], datasheet_url} oder None = bei der Quelle nicht gefunden.
    Die Prüfsumme über Pins und Pads zeigt später, ob sich die Quelle geändert hat; der
    Prüfvermerk (`reviewed_checksum`, mark_pinout_reviewed) bleibt beim Neuabruf stehen."""
    import hashlib
    fetched = fetched or date.today().isoformat()
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    old = conn.execute("SELECT reviewed_checksum, reviewed FROM part_pinouts "
                       "WHERE mpn = ? AND source = ?", (mpn, source)).fetchone() or (None, None)
    if record is None:
        conn.execute("INSERT OR REPLACE INTO part_pinouts (mpn, source, status, fetched, "
                     "reviewed_checksum, reviewed) VALUES (?, ?, 'not_found', ?, ?, ?)",
                     (mpn, source, fetched, *old))
    else:
        pins = json.dumps(record.get("pins") or {}, ensure_ascii=False, sort_keys=True)
        pads = json.dumps(record.get("pads") or [], ensure_ascii=False, sort_keys=True)
        conn.execute(
            "INSERT OR REPLACE INTO part_pinouts (mpn, source, status, source_id, source_name, "
            "package, pins_json, pads_json, datasheet_url, checksum, fetched, "
            "reviewed_checksum, reviewed) VALUES (?, ?, 'ok', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mpn, source, record.get("source_id"), record.get("source_name"),
             record.get("package"), pins, pads, record.get("datasheet_url"),
             hashlib.sha256((pins + pads).encode()).hexdigest()[:16], fetched, *old))
    conn.commit()
    conn.close()


def mark_pinout_reviewed(mpn: str, source: str, reviewed: str | None = None) -> bool:
    """Den abgelegten Stand einer Quelle als geprüft vermerken: er ist ins Factsheet
    übernommen bzw. mit dessen Pins abgeglichen (Prüfsumme + Datum). False, wenn es für
    MPN und Quelle keinen Stand gibt."""
    reviewed = reviewed or date.today().isoformat()
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    cur = conn.execute("UPDATE part_pinouts SET reviewed_checksum = checksum, reviewed = ? "
                       "WHERE mpn = ? AND source = ? AND status = 'ok'", (reviewed, mpn, source))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


def pinout_unreviewed(rec: dict) -> bool:
    """Liegt ein abgelegter Stand vor, der noch nicht (oder in anderer Fassung) geprüft ist?"""
    return rec.get("status") == "ok" and rec.get("reviewed_checksum") != rec.get("checksum")


def get_pinouts(mpn: str | None) -> list[dict]:
    """Alle abgelegten Online-Pinnings einer MPN (auch "not_found"), Pins/Pads ausgepackt;
    mpn None = der ganze Puffer."""
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    if mpn is None:
        rows = conn.execute("SELECT * FROM part_pinouts ORDER BY mpn, source").fetchall()
    else:
        rows = conn.execute("SELECT * FROM part_pinouts WHERE mpn = ? ORDER BY source",
                            (mpn,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["pins"] = json.loads(d.pop("pins_json") or "{}")
        d["pads"] = json.loads(d.pop("pads_json") or "[]")
        out.append(d)
    return out


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def export_seed(path: Path = SEED_PATH) -> int:
    """parts + part_params als Grund-DB-Datei schreiben (sortiert, diff-freundlich).
    Felder wie beim Import (`params` enthält die Spaltenfelder wieder), dazu `source`.
    Lieferstand (stock, stock_checked) und Zeitstempel bleiben draußen."""
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT p.*, pp.params_json, pp.category_schema_version FROM parts p "
        "LEFT JOIN part_params pp ON pp.mpn = p.mpn ORDER BY p.mpn").fetchall()
    out = []
    for r in rows:
        params = json.loads(r["params_json"]) if r["params_json"] else {}
        for f in PARTS_COLUMN_FIELDS:
            if r[f] is not None:
                params[f] = bool(r[f]) if f == "ex_approved" else r[f]   # SQLite speichert 0/1
        rec = {k: r[k] for k in ("mpn", "manufacturer", "category", "description", "series",
                                 "base_product_number", "datasheet_url", "product_url",
                                 "lifecycle_status", "source") if r[k] is not None}
        rec["schema_version"] = r["category_schema_version"]
        rec["params"] = dict(sorted(params.items()))
        out.append(rec)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(out)


def import_seed(path: Path = SEED_PATH, only_missing: bool = False) -> dict:
    """Grund-DB einspielen — über upsert_records je Quelle, also mit dem normalen
    Quellen-Rang: eigene, höher eingestufte Daten werden nicht überschrieben.
    `only_missing`: nur Bauteile, deren MPN die DB noch nicht kennt (Start der App:
    eine leere DB wird ganz gefüllt, eine bestehende bekommt die neuen Bauteile einer
    neueren Grund-DB; vorhandene Bauteile bleiben unberührt)."""
    if not path.is_file():
        return {"imported": 0, "errors": [f"keine Grund-DB: {path}"]}
    known: set = set()
    if only_missing:
        init_db()
        known = {m for (m,) in get_connection().execute("SELECT mpn FROM parts")}
    groups: dict[str, list] = {}
    skipped = 0
    for rec in json.loads(path.read_text(encoding="utf-8")):
        if rec["mpn"] in known:
            skipped += 1
            continue
        rec = dict(rec)
        groups.setdefault(rec.pop("source", None) or "digikey", []).append(rec)
    if not groups:
        return {"imported": 0, "errors": [], "skipped": skipped}
    total, errors = 0, []
    for source, recs in groups.items():
        res = upsert_records(recs, source=source)
        total += res.get("imported", 0)
        errors += res.get("errors", [])
    return {"imported": total, "errors": errors, "skipped": skipped}


def cmd_import(args: argparse.Namespace) -> None:
    records = json.loads(Path(args.file).read_text(encoding="utf-8"))
    result = upsert_records(records, source=args.source)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def cmd_sync_library(args: argparse.Namespace) -> None:
    records = json.loads(Path(args.file).read_text(encoding="utf-8"))
    result = sync_library_parts(records, args.customer, source=args.source, apply=args.apply,
                                allow_missing_libraries=args.allow_missing_libraries)
    print(format_sync_result(result, limit=None))


def list_categories() -> list[str]:
    return sorted(p.stem for p in SCHEMA_DIR.glob("*.json"))


def db_stats() -> dict:
    """Kennzahlen der Bauteil-DB für Anzeigen (nur Zahlen, keine Namen):
    parts = Bauteile (MPN), categories = belegte Gruppen,
    library = Library-Teile, linked = davon mit MPN, libraries = Zahl der Libraries.
    Eine noch nicht angelegte DB liefert {}."""
    con = get_connection()
    one = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
    if not one("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('parts', 'library_parts')") == 2:
        return {}
    return {
        "parts": one("SELECT COUNT(*) FROM parts"),
        "categories": one("SELECT COUNT(DISTINCT category) FROM parts"),
        "library": one("SELECT COUNT(*) FROM library_parts"),
        "linked": one("SELECT COUNT(*) FROM library_parts WHERE mpn IS NOT NULL"),
        "libraries": one("SELECT COUNT(DISTINCT customer || '|' || COALESCE(partition, '')) "
                         "FROM library_parts"),
    }


def known_param_fields(category: str | None = None) -> dict:
    """Alle in params_json möglichen Felder, aus den Schemas gelesen.

    Felder aus PARTS_COLUMN_FIELDS sind ausgenommen - die liegen als Spalte
    in parts und werden dort abgefragt."""
    fields: dict = {}
    for c in ([category] if category else list_categories()):
        for name, spec in load_category_schema(c)["fields"].items():
            if name not in PARTS_COLUMN_FIELDS:
                fields.setdefault(name, spec)
    return fields


CONDITION_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(>=|<=|!=|~|=|>|<)\s*(.+?)\s*$")


def build_condition(expr: str, param_fields: dict, library: bool = False) -> tuple[str, list]:
    """Übersetzt 'supply_voltage_max>=24' in eine SQL-Bedingung.

    Feldnamen werden gegen Spalten und Schemafelder geprüft und nie direkt
    in den SQL-Text übernommen; Pfad und Wert gehen als Parameter hinein.

    library=True: Bedingung auf ein Library-Teil ohne angereicherte MPN (Alias lp).
    Gruppe und Kennwerte kennt es nur, wenn es generisch ist (generic_category,
    generic_params_json); alle übrigen parts-Spalten sind unbekannt (NULL).

    Hinweis zur Semantik: Fehlt der Parameter bei einem Bauteil, liefert
    json_extract NULL und die Bedingung ist nicht erfüllt - auch bei '!='.
    Ein unbekannter Wert kann eine Anforderung weder erfüllen noch
    widerlegen, deshalb fällt das Bauteil aus der Treffermenge."""
    m = CONDITION_RE.match(expr)
    if not m:
        raise ValueError(f"Bedingung '{expr}' nicht verstanden. Erwartet: feld>=wert, feld=wert, feld~text")
    field, op, value = m.group(1), m.group(2), m.group(3)

    if field in LIBRARY_QUERY_COLUMNS:
        cond, val = _library_condition(field, op, value)
        if library:
            return cond, [val]
        # Steht in library_parts (je Kunde/Library), nicht in parts: erfüllt, wenn EIN
        # mit der MPN verknüpftes Library-Teil sie erfüllt.
        return f"EXISTS (SELECT 1 FROM library_parts lp WHERE lp.mpn = p.mpn AND {cond})", [val]
    if library:
        if field == "category":
            lhs, sql_params = "lp.generic_category", []
        elif field in param_fields or field in PARTS_COLUMN_FIELDS or field == "manufacturer":
            lhs, sql_params = "json_extract(lp.generic_params_json, ?)", [f"$.{field}"]
        elif field in QUERY_COLUMNS:
            lhs, sql_params = "NULL", []
        else:
            raise ValueError(
                f"Unbekanntes Feld '{field}'. Verfügbare Felder zeigt: python partsdb/cli.py fields")
    elif field in QUERY_COLUMNS:
        lhs, sql_params = f"p.{field}", []
    elif field in param_fields:
        lhs, sql_params = "json_extract(pp.params_json, ?)", [f"$.{field}"]
    else:
        raise ValueError(
            f"Unbekanntes Feld '{field}'. Verfügbare Felder zeigt: python partsdb/cli.py fields"
        )

    if op == "~":
        return f"LOWER(CAST({lhs} AS TEXT)) LIKE ?", sql_params + [f"%{value.lower()}%"]

    try:
        typed: float | str = float(value.replace(",", "."))
    except ValueError:
        typed = value
        if op in (">=", "<=", ">", "<"):
            raise ValueError(f"'{op}' braucht eine Zahl, '{value}' ist keine")

    return f"{lhs} {op} ?", sql_params + [typed]


# --------------------------------------------------------------------------
# Öffentliche Such-API (headless, Qt-frei)
#
# Diese drei Funktionen plus list_categories() sind der Vertrag mit anderen
# Konsumenten (Qt-GUI, spätere Web-Oberfläche, CircuitXaminer-Agent). Sie
# geben Daten zurück und geben nichts aus. Alles dahinter (Schema, DB-Struktur,
# Anreicherung) ist frei veränderbar; diese Signaturen sind stabil zu halten.
# --------------------------------------------------------------------------

# Stringfelder, die in Wahrheit kommagetrennte Listen sind. Für die Facetten
# werden sie in Einzel-Tokens zerlegt (sinnvolle Checkbox-Werte), statt die
# vielen Kombinationen als je eigenen Wert zu zählen.
TOKEN_LIST_FIELDS = {
    "protection_features", "control_features", "features",
    "interface", "protocol", "input_type", "reference_source",
}


def get_schema(category: str) -> dict:
    """Aufgelöstes Schema einer Gruppe (Felder mit Typ, Einheit, Enum,
    Beschreibung, required). Basis für den dynamischen Aufbau eines
    Filterpanels. Alias auf load_category_schema als Teil der stabilen API."""
    return load_category_schema(category)


def query(category: str | None = None, type: str | None = None,
          where: list[str] | None = None, package: str | None = None,
          manufacturer: str | None = None, any_of: dict[str, list] | None = None,
          text: list[str] | None = None, sort: str | None = None,
          desc: bool = False, limit: int | None = None,
          include_unlinked: bool = False, obsolete: bool | None = None,
          in_stock: bool = False) -> list[dict]:
    """Parametrische Suche über parts/part_params.

    'where' ist eine Liste von Bedingungen wie in der CLI:
    'supply_voltage_max>=24', 'topology=buck', 'protocol~rs485'. Alle
    'where'-Bedingungen werden mit UND verknüpft.

    'any_of' erlaubt Mehrfachauswahl je Feld (ODER innerhalb eines Feldes,
    UND zwischen Feldern): {"topology": ["buck", "boost"]}. Für Token-Listen-
    Felder (kommagetrennte Strings wie protection_features) gilt "enthält",
    sonst Gleichheit. Das ist der Weg, wie das Filterpanel Enum-Checkboxen
    einer Gruppe abbildet - die where-Liste allein könnte nur UND.

    'text' sind Freitext-Suchbegriffe (UND-verknüpft): jeder steckt in der MPN
    ODER in Artikelnummer bzw. Namen eines verknüpften Library-Teils (enthält,
    ohne Groß-/Kleinschreibung) - die Suche, wenn man eine Nummer in der Hand hat.

    'include_unlinked' nimmt Library-Teile ohne angereicherte MPN dazu (noch nicht
    angereichert, kein Digikey-Treffer, mehrdeutig …), hinter den angereicherten
    Treffern. Bekannt sind von ihnen die Library-Daten (article_no, part_name) und,
    wenn sie generisch sind, Gruppe und Kennwerte aus dem Namen (set_library_generic).
    Alles andere ist unbekannt und erfüllt keine Bedingung (wie oben): ein nicht
    generisches Teil fällt also bei jeder Gruppe/Parameterbedingung heraus. 'sort'
    ordnet nur die angereicherten Treffer.

    Lieferbarkeit (Stand der letzten Abfrage, set_availability): 'obsolete' True nur
    obsolete Teile (OBSOLETE_STATUSES), False nur nicht obsolete (ein unbekannter Status
    zählt als nicht obsolet), None beides; 'in_stock' nur Teile mit Bestand > 0. Beide
    Filter lassen Library-Teile ohne MPN weg (ihr Lieferstand ist unbekannt).

    Liefert je Treffer ein flaches Dict (parts-Spalten) plus 'params' (das
    aufgelöste params_json als Dict) und 'enriched' (False = nur Library-Daten,
    dann zusätzlich generic, match_status/match_note/description/value_raw/footprint).
    Wirft ValueError bei ungültigem Feld/Operator - der Aufrufer entscheidet, wie er
    das meldet."""
    param_fields = known_param_fields(category)
    clauses, sql_params = _query_clauses(param_fields, category, type, manufacturer, package,
                                         where, any_of, text, library=False)
    if obsolete is not None:
        marks = ",".join("?" * len(OBSOLETE_STATUSES))
        clauses.append(f"LOWER(COALESCE(p.lifecycle_status, '')) {'' if obsolete else 'NOT '}"
                       f"IN ({marks})")
        sql_params.extend(OBSOLETE_STATUSES)
    if in_stock:
        clauses.append("p.stock > 0")

    sql = ("SELECT p.mpn, p.type, p.category, p.manufacturer, p.package, p.mounting_type, "
           "p.operating_temp_min, p.operating_temp_max, p.ex_approved, p.series, p.base_product_number, "
           "p.datasheet_url, p.product_url, p.lifecycle_status, p.stock, p.stock_checked, pp.params_json "
           f"FROM parts p JOIN part_params pp ON p.mpn = pp.mpn WHERE {' AND '.join(clauses)}")

    if sort:
        if sort in QUERY_COLUMNS:
            sort_expr, sort_params = f"p.{sort}", []
        elif sort in param_fields:
            sort_expr, sort_params = "json_extract(pp.params_json, ?)", [f"$.{sort}"]
        else:
            raise ValueError(f"unbekanntes Sortierfeld '{sort}'")
        # Bauteile ohne Wert ans Ende (SQLite sortiert NULL sonst nach vorn).
        sql += f" ORDER BY ({sort_expr} IS NULL), {sort_expr}"
        sql_params.extend(sort_params + sort_params)
        sql += " DESC" if desc else " ASC"
    else:
        sql += " ORDER BY p.category, p.mpn"

    if limit is not None:
        sql += " LIMIT ?"
        sql_params.append(limit)

    conn = get_connection()
    conn.row_factory = sqlite3.Row
    rows = conn.execute(sql, sql_params).fetchall()

    out = []
    for r in rows:
        d = dict(r)
        d["params"] = json.loads(d.pop("params_json"))
        out.append(d)
    # Library-Referenzen (CAD-Symbolname + Partition) je MPN anhängen. Reine
    # Anzeige-Info aus library_parts, ohne das parts-Schema zu erweitern: ein Part
    # (MPN) kann in mehreren Libraries/Kunden unter verschiedenem part_name stehen
    # (z.B. eine generische '..._ADJ'-Familie statt der konkreten Bestellnummer).
    refs = _library_refs_for(conn, [d["mpn"] for d in out if d.get("mpn")])
    for d in out:
        rl = refs.get(d["mpn"], [])
        d["enriched"] = True
        d["library_refs"] = rl
        d["library_ref"] = ", ".join(dict.fromkeys(x["part_name"] for x in rl if x["part_name"]))
        d["partition"] = ", ".join(dict.fromkeys(x["partition"] for x in rl if x["partition"]))
        d["article_no"] = ", ".join(dict.fromkeys(x["article_no"] for x in rl if x["article_no"]))
    if include_unlinked and obsolete is None and not in_stock \
            and (limit is None or len(out) < limit):
        out += _unlinked_library_rows(conn, param_fields, category, type, manufacturer, package,
                                      where, any_of, text,
                                      None if limit is None else limit - len(out))
    conn.close()
    return out


def _query_clauses(param_fields, category, type, manufacturer, package, where, any_of, text,
                   library) -> tuple[list[str], list]:
    """WHERE-Teile von query() - für parts (library=False) oder für Library-Teile ohne
    angereicherte MPN (library=True, siehe build_condition)."""
    clauses, sql_params = ["1=1"], []

    def add(expr):
        fragment, params = build_condition(expr, param_fields, library)
        clauses.append(fragment)
        sql_params.extend(params)

    if category:
        add(f"category={category}")
    if type:
        if library:                                    # Typ einer generischen Gruppe: Schema
            cats = [c for c in list_categories() if load_category_schema(c).get("type") == type]
            clauses.append(f"lp.generic_category IN ({','.join('?' * len(cats))})" if cats else "0")
            sql_params.extend(cats)
        else:
            add(f"type={type}")
    if manufacturer:
        add(f"manufacturer={manufacturer}")
    if package:
        add(f"package~{package}")
    for expr in where or []:
        add(expr)
    for term in text or []:
        frags = [build_condition(f"{f}~{term}", param_fields, library)
                 for f in ("mpn", "article_no", "part_name")]
        clauses.append("(" + " OR ".join(f for f, _ in frags) + ")")
        sql_params.extend(v for _, pv in frags for v in pv)

    # any_of: je Feld eine ODER-Gruppe akzeptierter Werte. Innerhalb des
    # Feldes ODER, die Gruppe selbst wird per UND angehängt. Token-Listen-
    # Felder vergleichen mit "enthält" (~), alle anderen mit Gleichheit (=).
    for field, values in (any_of or {}).items():
        vals = [v for v in (values or []) if v not in (None, "")]
        if not vals:
            continue
        op = "~" if field in TOKEN_LIST_FIELDS else "="
        or_frags, or_params = [], []
        for v in vals:
            fragment, params = build_condition(f"{field}{op}{v}", param_fields, library)
            or_frags.append(fragment)
            or_params.extend(params)
        clauses.append("(" + " OR ".join(or_frags) + ")")
        sql_params.extend(or_params)
    return clauses, sql_params


UNLINKED_COLUMNS = ("part_name", "partition", "customer", "article_no", "description",
                    "value_raw", "footprint", "match_status", "match_note",
                    "generic_category", "generic_params_json")


def _unlinked_library_rows(conn, param_fields, category, type, manufacturer, package,
                           where, any_of, text, limit) -> list[dict]:
    """Library-Teile ohne angereicherte MPN als Treffer-Dicts im Format von query().
    Generische Teile tragen Gruppe und Kennwerte aus dem Library-Namen (generic=True)."""
    clauses, sql_params = _query_clauses(param_fields, category, type, manufacturer, package,
                                         where, any_of, text, library=True)
    clauses.append("(lp.mpn IS NULL OR lp.mpn NOT IN (SELECT mpn FROM parts))")
    sql = (f"SELECT {', '.join('lp.' + c for c in UNLINKED_COLUMNS)} FROM library_parts lp "
           f"WHERE {' AND '.join(clauses)} "
           "ORDER BY lp.generic_category IS NULL, lp.generic_category, lp.part_name, lp.partition")
    if limit is not None:
        sql += " LIMIT ?"
        sql_params.append(limit)
    types: dict[str, str | None] = {}
    out = []
    for r in conn.execute(sql, sql_params).fetchall():
        d = dict(zip(UNLINKED_COLUMNS, r))
        cat = d.pop("generic_category")
        params = json.loads(d.pop("generic_params_json") or "{}") if cat else {}
        if cat and cat not in types:
            types[cat] = load_category_schema(cat).get("type")
        out.append({
            "mpn": None, "type": types.get(cat), "category": cat,
            "manufacturer": params.get("manufacturer"), "package": params.get("package"),
            "datasheet_url": None, "product_url": None, "params": params,
            "enriched": False, "generic": bool(cat),
            "library_refs": [{k: d[k] for k in ("part_name", "partition", "customer", "article_no")}],
            "library_ref": d.pop("part_name"), **d})
    return out


def library_generic_inputs(customer: str) -> list[dict]:
    """library_parts eines Kunden mit den Angaben, aus denen sich ein generisches Teil
    erkennen lässt (part_name, partition, name_stem) plus der bisherigen Zuordnung
    (generic_category, generic_params). Nur lesend."""
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute(
        "SELECT part_name, partition, name_stem, generic_category, generic_params_json "
        "FROM library_parts WHERE customer = ?", (customer,))]
    conn.close()
    for r in rows:
        r["generic_params"] = json.loads(r.pop("generic_params_json") or "null")
    return rows


def set_library_generic(customer: str, generic: dict) -> int:
    """Schreibt die Zuordnung „generisches Teil“ der library_parts EINES Kunden:
    generic = {(partition, part_name): (gruppe, {feld: wert}) | None}. Was nicht im
    Dict steht, wird zurückgesetzt (die Zuordnung ist vollständig abgeleitet, aus der
    Library-Konvention). Schreibt nur geänderte Zeilen; Rückgabe: deren Anzahl."""
    changed = 0
    current = {(r["partition"], r["part_name"]): (r["generic_category"], r["generic_params"])
               for r in library_generic_inputs(customer)}
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    with conn:
        for key, old in current.items():
            new = generic.get(key)
            new = (new[0], new[1]) if new else (None, None)
            if (old[0], old[1] if old[0] else None) == (new[0], new[1] if new[0] else None):
                continue
            conn.execute(
                "UPDATE library_parts SET generic_category = ?, generic_params_json = ? "
                "WHERE customer = ? AND partition IS ? AND part_name = ?",
                (new[0], json.dumps(new[1], ensure_ascii=False) if new[0] else None,
                 customer, key[0], key[1]))
            changed += 1
    conn.close()
    return changed


def _library_refs_for(conn, mpns: list[str]) -> dict[str, list[dict]]:
    """{mpn -> [{part_name, partition, customer, article_no}, …]} für die gegebenen MPNs.
    Ein Part kann in mehreren Libraries/Partitionen unter verschiedenem
    Symbolnamen verknüpft sein - hier alle sammeln (für die Anzeige im BT-Agent)."""
    mpns = [m for m in dict.fromkeys(mpns) if m]
    if not mpns:
        return {}
    placeholders = ",".join("?" * len(mpns))
    rows = conn.execute(
        f"SELECT mpn, part_name, partition, customer, article_no FROM library_parts "
        f"WHERE mpn IN ({placeholders}) ORDER BY partition, part_name", mpns).fetchall()
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["mpn"], []).append(
            {"part_name": r["part_name"], "partition": r["partition"],
             "customer": r["customer"], "article_no": r["article_no"]})
    return out


_PARTS_SELECT = (
    "SELECT p.mpn, p.type, p.category, p.manufacturer, p.package, p.mounting_type, "
    "p.operating_temp_min, p.operating_temp_max, p.ex_approved, p.series, p.base_product_number, "
    "p.datasheet_url, p.product_url, p.lifecycle_status, p.stock, p.stock_checked, pp.params_json "
    "FROM parts p JOIN part_params pp ON p.mpn = pp.mpn WHERE p.mpn = ?"
)

_LIBRARY_META = ("customer", "partition", "family", "name_stem", "part_type",
                 "pin_count", "footprint", "value_raw", "article_no", "description")


def library_part_names(customer: str | None = None) -> list[tuple[str, str, str | None]]:
    """(part_name, partition, article_no) aller library_parts, optional eines Kunden
    (nur lesend). Grundlage für den Abgleich Schaltplan <-> Library (library_check)."""
    conn = get_connection()
    sql = "SELECT part_name, partition, article_no FROM library_parts"
    rows = (conn.execute(sql + " WHERE customer = ?", (customer,)) if customer
            else conn.execute(sql)).fetchall()
    conn.close()
    return [(r[0], r[1], r[2]) for r in rows]


LIBRARY_RECORD_FIELDS = ("part_name", "partition", "article_no", "value_raw", "footprint",
                         "description", "family", "name_stem", "pin_count", "mpn", "pins_json")


def library_records(customer: str) -> list[dict]:
    """Stammdaten aller library_parts eines Kunden (nur lesend): die Felder aus
    LIBRARY_RECORD_FIELDS, `pins_json` gelesen als `pins` ([Gate, Symbol, Symbol-Pin,
    Footprint-Pin(s), Logic Name] je Symbol-Pin, leer ohne Gate-Tabelle), `mpn` = verknüpfte
    Hersteller-MPN oder None. Grundlage für library_check und das Library-Audit."""
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute(
        f"SELECT {', '.join(LIBRARY_RECORD_FIELDS)} FROM library_parts WHERE customer = ? "
        f"ORDER BY partition, part_name", (customer,))]
    conn.close()
    for r in rows:
        r["pins"] = json.loads(r.pop("pins_json") or "[]")
    return rows


def resolve_library_part(part_name: str, customer: str | None = None) -> dict | None:
    """Löst einen Library-/CAD-Part-Namen (library_parts.part_name = die eindeutige
    Bibliotheks-ID, z.B. 'D_BAT46GW_SOD123') auf die verknüpfte
    parts-Zeile auf. Das ist der deterministische Weg für Konsumenten wie
    CircuitXaminer, die einen Bauteil-Namen aus dem Schaltplan haben (statt über
    unzuverlässige MPN-Heuristik zu raten).

    Rückgabe:
      - None, wenn der part_name nicht in library_parts steht.
      - sonst ein Dict:
          part_name, mpn (evtl. None), match_status,
          library = {…Stammdaten aus library_parts…},
          row     = parts-Zeile im query()-Format (mpn/category/datasheet_url/
                    product_url/params …) ODER None, wenn (noch) keine MPN
                    verknüpft ist bzw. die parts-Zeile fehlt.
    Bei mehreren Library-Einträgen gleichen Namens (verschiedene customer/
    partition) gewinnt ein bereits gematchter (mpn gesetzt); mit `customer`
    lässt sich gezielt einschränken."""
    conn = get_connection()
    conn.row_factory = sqlite3.Row

    # Exakt bevorzugt, sonst case-insensitiv: CAD-Exporte schreiben denselben
    # Part-Namen mal groß, mal gemischt (z.B. '..._TRANSCEIVER' im EDF/CSV gegen
    # '..._Transceiver' in der Library). Ohne diesen Fallback fällt der Konsument
    # sonst auf die unzuverlässige Rate-Heuristik zurück (COLLATE NOCASE faltet ASCII).
    def _fetch(collate: str) -> list:
        if customer:
            return conn.execute(
                f"SELECT * FROM library_parts WHERE part_name = ?{collate} AND customer = ?",
                (part_name, customer)).fetchall()
        return conn.execute(
            f"SELECT * FROM library_parts WHERE part_name = ?{collate}", (part_name,)).fetchall()

    libs = _fetch("") or _fetch(" COLLATE NOCASE")
    if not libs:
        conn.close()
        return None
    lib = sorted(libs, key=lambda r: 0 if r["mpn"] else 1)[0]   # gematchter zuerst
    result = {
        "part_name": lib["part_name"],
        "mpn": lib["mpn"],
        "match_status": lib["match_status"],
        "library": {k: lib[k] for k in _LIBRARY_META if k in lib.keys()},
        "row": None,
    }
    if lib["mpn"]:
        pr = conn.execute(_PARTS_SELECT, (lib["mpn"],)).fetchone()
        if pr:
            d = dict(pr)
            d["params"] = json.loads(d.pop("params_json") or "{}")
            result["row"] = d
    conn.close()
    return result


def _field_value(row: dict, name: str):
    """Feldwert eines query()-Treffers - egal ob feste Spalte oder in params."""
    return row[name] if name in row else row["params"].get(name)


def facets(category: str, where: list[str] | None = None,
           any_of: dict[str, list] | None = None, obsolete: bool | None = None,
           in_stock: bool = False) -> dict:
    """Wertebereiche je Feld einer Gruppe - die Basis für Slider und Checkboxen
    (DigiKeys linke Spalte). Optional bereits durch 'where'/'any_of' vorgefiltert
    (gleiche Bedeutung wie in query(), ebenso 'obsolete'/'in_stock'), damit sich die
    Facetten - vor allem die
    Trefferzahlen der Checkboxen - mit der Auswahl aktualisieren.

    Rückgabe je Feldname:
      number : {"kind":"number","min":..,"max":..,"unit":..,"count":N}
      enum   : {"kind":"enum","unit":..,"values":[[wert, anzahl], ...]}
      boolean: {"kind":"boolean","values":[[true, n],[false, m]]}
    'count'/Anzahl zählen nur Bauteile, die für dieses Feld einen Wert tragen -
    fehlende Werte sind bewusst nicht mitgezählt (siehe Filtersemantik).
    Generische Library-Teile der Gruppe zählen mit (query include_unlinked), damit
    Panel und Trefferliste dieselbe Menge beschreiben."""
    schema = load_category_schema(category)
    rows = query(category=category, where=where, any_of=any_of, include_unlinked=True,
                 obsolete=obsolete, in_stock=in_stock)
    result: dict = {}

    for name, spec in schema["fields"].items():
        present = [v for v in (_field_value(r, name) for r in rows) if v is not None]
        ftype = spec.get("type")

        if ftype == "number":
            nums = [v for v in present if isinstance(v, (int, float)) and not isinstance(v, bool)]
            result[name] = {
                "kind": "number",
                "min": min(nums) if nums else None,
                "max": max(nums) if nums else None,
                "unit": spec.get("unit"),
                "count": len(nums),
            }
        elif ftype == "boolean":
            counts = Counter(present)
            result[name] = {"kind": "boolean",
                            "values": [[k, n] for k, n in counts.most_common()]}
        else:  # string / enum
            counts: Counter = Counter()
            for v in present:
                if name in TOKEN_LIST_FIELDS and not spec.get("enum"):
                    for tok in str(v).split(","):
                        tok = tok.strip()
                        if tok:
                            counts[tok] += 1
                else:
                    counts[str(v)] += 1
            result[name] = {"kind": "enum", "unit": spec.get("unit"),
                            "values": counts.most_common()}

    return result


def cmd_query(args: argparse.Namespace) -> None:
    # Reine Präsentationsschicht über der headless query()-Funktion.
    try:
        rows = query(category=args.category, type=args.type, where=args.where,
                     package=args.package, manufacturer=args.manufacturer,
                     sort=args.sort, desc=args.desc, limit=args.limit)
    except ValueError as e:
        raise SystemExit(f"Fehler: {e}")

    # Welche Zusatzspalten anzeigen: die gefilterten Felder plus --fields.
    shown_fields: list[str] = []
    for expr in args.where or []:
        name = CONDITION_RE.match(expr).group(1)
        if name not in shown_fields:
            shown_fields.append(name)
    for name in (args.fields or "").split(","):
        name = name.strip()
        if name and name not in shown_fields:
            shown_fields.append(name)

    if args.format == "json":
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return

    if not rows:
        print("Keine Treffer.")
        return

    header = ["mpn", "category", "manufacturer", "package"] + shown_fields
    table = [header]
    for r in rows:
        line = [str(r["mpn"]), str(r["category"]), str(r["manufacturer"] or "")[:24],
                str(r["package"] or "")]
        for f in shown_fields:
            value = _field_value(r, f)
            line.append("-" if value is None else str(value))
        table.append(line)

    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    for i, row in enumerate(table):
        print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip())
        if i == 0:
            print("  ".join("-" * w for w in widths))
    print(f"\n{len(rows)} Treffer" + (f" (Anzeige auf {args.limit} begrenzt)" if len(rows) == args.limit else ""))


def cmd_fields(args: argparse.Namespace) -> None:
    """Zeigt, wonach gesucht werden kann - ohne das ist --where Raten."""
    print("Feste Spalten in parts (immer verfügbar):")
    for name in sorted(QUERY_COLUMNS):
        print(f"  {name}")

    cats = [args.category] if args.category else list_categories()
    for c in cats:
        schema = load_category_schema(c)
        print(f"\nGruppe '{c}' (v{schema['version']}, type={schema['type']}):")
        for name, spec in schema["fields"].items():
            if name in PARTS_COLUMN_FIELDS:
                continue
            unit = f" [{spec['unit']}]" if spec.get("unit") else ""
            enum = f" {spec['enum']}" if spec.get("enum") else ""
            print(f"  {name}{unit}{enum}")
            if args.verbose and spec.get("description"):
                print(f"      {spec['description']}")


def cmd_query_library(args: argparse.Namespace) -> None:
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    sql = "SELECT * FROM library_parts WHERE 1=1"
    params: list[str] = []
    if args.customer:
        sql += " AND customer = ?"
        params.append(args.customer)
    if args.name_stem:
        sql += " AND name_stem = ?"
        params.append(args.name_stem)
    for row in cur.execute(sql, params):
        print(json.dumps(dict(row), indent=2, ensure_ascii=False))
    conn.close()


def remove_parts(mpns: list[str], reason: str | None = None) -> dict:
    """Entfernt einzelne parts und löst die zugehörigen Verknüpfungen.

    Gedacht für Fehlzuordnungen, die erst nach dem Import auffallen. Die
    betroffenen library_parts werden wieder freigegeben und mit einem
    Vermerk versehen, damit ein Folgelauf sie nicht blind erneut zieht."""
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    cur = conn.cursor()
    entfernt, geloest = 0, 0
    for mpn in mpns:
        cur.execute("SELECT COUNT(*) FROM parts WHERE mpn=?", (mpn,))
        if not cur.fetchone()[0]:
            continue
        cur.execute(
            "UPDATE library_parts SET mpn=NULL, match_status='ambiguous', "
            "match_note=COALESCE(?, match_note), match_checked=? WHERE mpn=?",
            (reason, date.today().isoformat(), mpn),
        )
        geloest += cur.rowcount
        cur.execute("DELETE FROM part_params WHERE mpn=?", (mpn,))
        cur.execute("DELETE FROM parts WHERE mpn=?", (mpn,))
        entfernt += 1
    conn.commit()
    conn.close()
    return {"entfernt": entfernt, "verknuepfungen_geloest": geloest}


def rename_category(old: str, new: str, mpns: list[str] | None = None) -> dict:
    """Teile einer Gruppe einer anderen Gruppe zuordnen — alle (Gruppe umbenennen) oder nur
    die übergebenen MPNs (Gruppe aufteilen). Die neue Gruppe braucht ein Schema; die
    Parameter jedes Teils werden dagegen geprüft, ein Teil mit Fehlern bleibt in der alten
    Gruppe und wird gemeldet. Generische library_parts der alten Gruppe ziehen bei einer
    vollständigen Umbenennung mit."""
    schema = load_category_schema(new)
    _before_write()                              # Sicherung vor dem Schreiben
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cols = ", ".join(f"p.{c}" for c in PARTS_COLUMN_FIELDS)
    sql = (f"SELECT p.mpn, pp.params_json, {cols} FROM parts p "
           "LEFT JOIN part_params pp ON pp.mpn=p.mpn WHERE p.category=?")
    rows = cur.execute(sql, (old,)).fetchall()
    wanted = {m.upper() for m in mpns} if mpns is not None else None
    moved, failed = [], {}
    for row in rows:
        mpn = row["mpn"]
        if wanted is not None and mpn.upper() not in wanted:
            continue
        params = json.loads(row["params_json"] or "{}")
        available = set(params) | {c for c in PARTS_COLUMN_FIELDS if row[c] is not None}
        errors = validate_params(new, params, available=available)   # Spaltenfelder zählen mit
        if errors:
            failed[mpn] = errors
            continue
        cur.execute("UPDATE parts SET category=?, type=? WHERE mpn=?",
                    (new, schema.get("type"), mpn))
        cur.execute("UPDATE part_params SET category_schema_version=? WHERE mpn=?",
                    (schema.get("version"), mpn))
        moved.append(mpn)
    generic = 0
    if mpns is None:
        cur.execute("UPDATE library_parts SET generic_category=? WHERE generic_category=?", (new, old))
        generic = cur.rowcount
    conn.commit()
    conn.close()
    return {"verschoben": len(moved), "fehler": failed, "generisch": generic}


def cmd_rename_category(args: argparse.Namespace) -> None:
    result = rename_category(args.old, args.new, args.mpn)
    print(f"{result['verschoben']} Teile {args.old} -> {args.new}, "
          f"{result['generisch']} generische Library-Teile.")
    for mpn, errors in result["fehler"].items():
        print(f"  nicht verschoben {mpn}: {'; '.join(errors)}")


def cmd_remove_parts(args: argparse.Namespace) -> None:
    result = remove_parts(args.mpn, args.reason)
    print(f"{result['entfernt']} parts entfernt, "
          f"{result['verknuepfungen_geloest']} Verknüpfungen gelöst.")


def cmd_library_issues(args: argparse.Namespace) -> None:
    """Listet auffällige library_parts, getrennt nach Zuständigkeit."""
    conn = get_connection()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    def fetch(statuses: tuple) -> list:
        sql = (f"SELECT partition, part_name, article_no, value_raw, mpn, "
               f"match_status, match_note, match_checked FROM library_parts "
               f"WHERE match_status IN ({','.join('?' * len(statuses))})")
        params = list(statuses)
        if args.library:
            sql += " AND partition = ?"
            params.append(args.library)
        return list(cur.execute(sql + " ORDER BY partition, part_name", params))

    library_issues = fetch(MATCH_STATUS_LIBRARY_ISSUE)
    own_gaps = fetch(MATCH_STATUS_OWN_GAP)

    if args.format == "csv":
        # Zum Weiterreichen an den Library-Verantwortlichen. Bewusst nur die
        # Library-Probleme - unsere eigenen Schemalücken gehen ihn nichts an.
        print("partition;part_name;artikelnummer;value;befund;geprüft")
        for r in library_issues:
            note = (r["match_note"] or "").replace(";", ",")
            print(f"{r['partition']};{r['part_name']};{r['article_no'] or ''};"
                  f"{r['value_raw'] or ''};{note};{r['match_checked'] or ''}")
        conn.close()
        return

    print("=" * 100)
    print(f"AN DEN LIBRARY-VERANTWORTLICHEN: {len(library_issues)} auffällige Bauteile")
    print("=" * 100)
    if not library_issues:
        print("  Keine.")
    current = None
    for r in library_issues:
        if r["partition"] != current:
            current = r["partition"]
            print(f"\n  {current}")
        art = f" (Art.-Nr. {r['article_no']})" if r["article_no"] else ""
        print(f"    [{r['match_status']}] {r['part_name']}{art}")
        print(f"        {r['match_note']}")

    print("\n" + "=" * 100)
    print(f"EIGENE SCHEMALÜCKEN (nicht weitergeben): {len(own_gaps)} Bauteile ohne passende Gruppe")
    print("=" * 100)
    gaps = {}
    for r in own_gaps:
        gaps.setdefault(r["match_note"] or "unbekannt", []).append(r["part_name"])
    for note, names in sorted(gaps.items(), key=lambda kv: -len(kv[1])):
        print(f"  {len(names):3d}x  {note}")
        if args.verbose:
            for n in names:
                print(f"          {n}")
    if own_gaps:
        print("\n  Nach dem Anlegen einer neuen Gruppe erneut prüfen mit:")
        print("    python skills/enrich/digikey_enrich.py --library <datei> --only-missing --retry-failed")
    conn.close()


COVERAGE_BASELINE = BASE_DIR / "db" / "coverage_baseline.json"   # Entwickler-Werkzeug, beim Repo


def _generic_detector():
    """Funktion (customer, name_stem, part_name) -> bool: rein generisches Bibliotheks-
    Teil laut Library-Konvention (generic_parts, z.B. Kunden-Passive '100K_0402_1%00_…')?
    Nutzt capabilities/schematic/conventions.py aus dem Monorepo; fehlt es (Parts-
    Capability allein installiert), zählt nichts als generisch."""
    import sys
    sch = BASE_DIR.parent / "schematic"
    try:
        if str(sch) not in sys.path:
            sys.path.insert(0, str(sch))
        import conventions
    except ImportError:
        return lambda *_: False
    cache: dict = {}

    def conv_of(customer):
        key = (customer or "").lower()
        if key not in cache:
            try:
                cache[key] = conventions.load(
                    str(Path(conventions.CUSTOMERS_DIR) / f"{key}_conventions.json"))
            except (OSError, ValueError):
                cache[key] = None
        return cache[key]

    def detect(customer, stem, part_name):
        c = conv_of(customer)
        if not c or not stem:
            return False
        return c.parse_generic(c.kind_of(f"{stem}1"), part_name) is not None
    return detect


def coverage() -> dict:
    """Kennzahlen der Library-Abdeckung (nur lesend): wie viele library_parts sind
    mit einer MPN verknüpft, wie verteilen sich die match_status, je Partition und
    je Gruppe. Macht Anreicherungsläufe MESSBAR: vorher speichern, nachher vergleichen
    (cmd_coverage), statt Erfolg aus Einzelmeldungen zu schätzen."""
    conn = get_connection()
    st = Counter()
    by_lib: dict = {}
    is_generic = _generic_detector()
    for lib, status, mpn, stem, name, cust in conn.execute(
            "SELECT partition, match_status, mpn, name_stem, part_name, customer "
            "FROM library_parts"):
        if not mpn and not status and is_generic(cust, stem, name):
            status = "generisch"                  # braucht keine MPN (Kennwerte im Namen)
        st[status or "offen"] += 1
        e = by_lib.setdefault(lib or "?", [0, 0, 0])   # gesamt, verknüpft, generisch
        e[0] += 1
        e[1] += 1 if mpn else 0
        e[2] += 1 if status == "generisch" else 0
    by_cat = Counter(dict(conn.execute("SELECT category, COUNT(*) FROM parts GROUP BY category")))
    conn.close()
    total = sum(st.values())
    linked = sum(v[1] for v in by_lib.values())
    generic = sum(v[2] for v in by_lib.values())
    return {"date": date.today().isoformat(), "library_parts": total, "linked": linked,
            "generic": generic,
            "status": dict(st), "by_library": by_lib, "parts_by_category": dict(by_cat)}


def cmd_coverage(args: argparse.Namespace) -> None:
    cur = coverage()
    base = None
    if args.compare:
        try:
            base = json.loads(Path(args.compare).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print(f"Keine Baseline unter {args.compare} - erst 'coverage --save' laufen lassen.")

    def delta(new, old):
        return "" if old is None or new == old else f"  ({new - old:+d})"

    pct = 100.0 * cur["linked"] / cur["library_parts"] if cur["library_parts"] else 0.0
    print(f"library_parts: {cur['library_parts']}, mit MPN verknüpft: {cur['linked']} "
          f"({pct:.1f} %){delta(cur['linked'], base and base['linked'])}")
    res = cur["linked"] + cur.get("generic", 0)
    print(f"aufgelöst (verknüpft + generisch): {res} "
          f"({100.0 * res / max(cur['library_parts'], 1):.1f} %)")
    print("match_status:")
    for k in sorted(set(cur["status"]) | set((base or {}).get("status", {}))):
        n, o = cur["status"].get(k, 0), (base or {}).get("status", {}).get(k) if base else None
        print(f"  {k:12s} {n:5d}{delta(n, o if base else None) if base else ''}")
    print("je Library (verknüpft+generisch / gesamt), Änderungen und die 10 größten Lücken:")
    rows = []
    for lib, (tot, ln, gen) in cur["by_library"].items():
        old = (base or {}).get("by_library", {}).get(lib)
        rows.append((lib, tot, ln + gen, None if old is None else ln - old[1]))
    changed = [r for r in rows if r[3]]
    gaps = sorted((r for r in rows if not r[3] and r[1] > r[2]), key=lambda r: -(r[1] - r[2]))[:10]
    for lib, tot, ok, d in changed + gaps:
        print(f"  {lib:34s} {ok:4d}/{tot:<4d}" + (f"  ({d:+d} verknüpft)" if d else ""))
    print("parts je Gruppe:" + ("" if not base else " (nur Änderungen)"))
    for cat, n in sorted(cur["parts_by_category"].items()):
        o = (base or {}).get("parts_by_category", {}).get(cat, 0)
        if not base or n != o:
            print(f"  {cat:24s} {n:4d}" + (f"  ({n - o:+d})" if base else ""))
    if args.save:
        Path(args.save).write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nBaseline gespeichert: {args.save}")


def cmd_check_db() -> None:
    """DB prüfen und die Sicherungen nennen (ohne get_connection: auch eine beschädigte
    DB lässt sich so ansehen)."""
    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    try:
        detail = _integrity(conn)
    finally:
        conn.close()
    print(f"{DB_PATH}: {'in Ordnung' if detail == 'ok' else 'BESCHÄDIGT'}")
    if detail != "ok":
        print(detail)
    for f in list_backups():
        print(f"  Sicherung {f.name}  {f.stat().st_size // 1024} KB")


def main() -> None:
    parser = argparse.ArgumentParser(description="Bauteildatenbank CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="Legt die SQLite-DB inkl. Tabellen an")
    sub.add_parser("reset-parts", help="Verwirft parts/part_params (library_parts bleibt) und legt sie neu an")
    sub.add_parser("check-db", help="Bauteil-DB prüfen (quick_check) und Sicherungen auflisten")
    sub.add_parser("backup", help="Sicherung der Bauteil-DB jetzt anlegen (parts_backups/)")
    p_restore = sub.add_parser("restore-backup",
                               help="jüngste heile Sicherung einsetzen (App vorher schließen)")
    p_restore.add_argument("--file", help="bestimmte Sicherung statt der jüngsten")

    p_seed_x = sub.add_parser("export-seed", help="Grund-DB (parts/part_params, ohne Library) schreiben")
    p_seed_x.add_argument("file", nargs="?", default=str(SEED_PATH))
    p_seed_i = sub.add_parser("import-seed", help="Grund-DB einspielen (Quellen-Rang bleibt)")
    p_seed_i.add_argument("file", nargs="?", default=str(SEED_PATH))
    p_import = sub.add_parser("import", help="Normalisierte parts/part_params-Records importieren")
    p_import.add_argument("file")
    p_import.add_argument("--source", required=True)

    p_sync_lib = sub.add_parser(
        "sync-library",
        help="library_parts eines Kunden mit normalisierten Records abgleichen (neu/geändert/entfällt)")
    p_sync_lib.add_argument("file")
    p_sync_lib.add_argument("--customer", required=True)
    p_sync_lib.add_argument("--source", required=True)
    p_sync_lib.add_argument("--apply", action="store_true", help="schreiben (sonst Probelauf)")
    p_sync_lib.add_argument("--allow-missing-libraries", action="store_true",
                            help="Teile ganzer, im Export fehlender .pal entfernen")

    p_query = sub.add_parser(
        "query",
        help="Parametrische Suche über parts/part_params",
        epilog="Beispiel: query --category dcdc_converter --where topology=buck "
               "--where supply_voltage_max>=24 --where output_current_max>=1")
    p_query.add_argument("--category")
    p_query.add_argument("--type")
    p_query.add_argument("--package", help="Teilstring, z.B. SOT23")
    p_query.add_argument("--manufacturer")
    p_query.add_argument("--where", action="append", metavar="BEDINGUNG",
                         help="Filter auf ein Feld, mehrfach angebbar. "
                              "Operatoren: >= <= > < = != und ~ (enthält). "
                              "Beispiele: supply_voltage_max>=24, topology=buck, protocol~rs485")
    p_query.add_argument("--fields", help="Zusätzlich anzuzeigende Felder, kommagetrennt")
    p_query.add_argument("--sort", help="Nach diesem Feld sortieren")
    p_query.add_argument("--desc", action="store_true", help="Absteigend sortieren")
    p_query.add_argument("--limit", type=int, default=50)
    p_query.add_argument("--format", choices=("table", "json"), default="table")

    p_remove = sub.add_parser("remove-parts", help="Fehlzugeordnete parts entfernen und Verknüpfungen lösen")
    p_remove.add_argument("--mpn", action="append", required=True, help="MPN (mehrfach angebbar)")
    p_remove.add_argument("--reason", help="Vermerk für die betroffenen library_parts")

    p_rename = sub.add_parser("rename-category",
                              help="Teile einer Gruppe einer anderen Gruppe zuordnen (umbenennen/aufteilen)")
    p_rename.add_argument("old")
    p_rename.add_argument("new")
    p_rename.add_argument("--mpn", action="append", help="nur diese MPN (mehrfach angebbar)")

    p_fields = sub.add_parser("fields", help="Zeigt die durchsuchbaren Felder je Gruppe")
    p_fields.add_argument("--category")
    p_fields.add_argument("--verbose", action="store_true", help="Mit Beschreibung")

    p_query_lib = sub.add_parser("query-library", help="Filterabfrage auf library_parts")
    p_query_lib.add_argument("--customer")
    p_query_lib.add_argument("--name-stem")

    p_issues = sub.add_parser(
        "library-issues",
        help="Auffällige library_parts auflisten, getrennt nach Library-Fehler und eigener Schemalücke")
    p_issues.add_argument("--library", help="Nur diese .pal-Library")
    p_issues.add_argument("--format", choices=("text", "csv"), default="text",
                          help="csv gibt nur die Library-Fehler aus, zum Weiterreichen")
    p_issues.add_argument("--verbose", action="store_true", help="Bei den Schemalücken alle Bauteilnamen zeigen")

    p_cov = sub.add_parser(
        "coverage",
        help="Library-Abdeckung messen (verknüpft/Status/je Library/je Gruppe), optional gegen Baseline",
        epilog="Vor einem Anreicherungslauf: coverage --save; danach: coverage --compare")
    p_cov.add_argument("--save", nargs="?", const=str(COVERAGE_BASELINE), metavar="DATEI",
                       help=f"Stand als Baseline speichern (Standard: {COVERAGE_BASELINE.name})")
    p_cov.add_argument("--compare", nargs="?", const=str(COVERAGE_BASELINE), metavar="DATEI",
                       help="gegen eine gespeicherte Baseline vergleichen (Deltas in Klammern)")

    args = parser.parse_args()
    {
        "coverage": lambda: cmd_coverage(args),
        "init-db": lambda: init_db(),
        "reset-parts": lambda: reset_parts(),
        "check-db": lambda: cmd_check_db(),
        "backup": lambda: print(f"Sicherung: {backup_db(force=True)}"),
        "restore-backup": lambda: print(f"Wiederhergestellt aus {restore_backup(args.file)}"),
        "import": lambda: cmd_import(args),
        "export-seed": lambda: print(f"{export_seed(Path(args.file))} Bauteile -> {args.file}"),
        "import-seed": lambda: print(json.dumps(import_seed(Path(args.file)), indent=2,
                                                ensure_ascii=False)),
        "sync-library": lambda: cmd_sync_library(args),
        "query": lambda: cmd_query(args),
        "fields": lambda: cmd_fields(args),
        "query-library": lambda: cmd_query_library(args),
        "library-issues": lambda: cmd_library_issues(args),
        "remove-parts": lambda: cmd_remove_parts(args),
        "rename-category": lambda: cmd_rename_category(args),
    }[args.command]()


if __name__ == "__main__":
    main()
