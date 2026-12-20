# Bauteil-Wissensdatenbank – Projektkontext

> **Einordnung.** Dieser Teil (früher das eigene Repo *BauteilAgent*) liegt unter
> `capabilities/parts/` im CircuitXaminer-Repo und bleibt eigenständig lauffähig
> (`.venv\Scripts\partsdb-gui`). `digikey_map.json` liegt global in `knowledge/`,
> Library-Konventionen in `knowledge/customers/`. Repo-Einstieg insgesamt:
> [`CLAUDE.md`](../../CLAUDE.md).

## Ziel des Projekts
Aufbau einer zentralen, strukturierten Datenbank für elektronische Bauteile
(gestartet mit DC/DC-Wandlern und LDOs, inzwischen ≈ 30 Klassen von Passiven über
Transistoren bis Mikrocontroller/RF), die aus verschiedenen Quellen befüllt wird
(Pulsonix-Library-Export, Octopart/Nexar-API, herstellerspezifische
Parametric-Search-Exports, manuelle Excel-Listen). Ziel ist eine schnelle,
parametrische Suche für Entwickler ("finde mir einen Buck-Regler mit
Vin 5-40V, Iout > 1A, Package SOT23"), ohne dass jedes Mal manuell
Datenblätter durchsucht werden müssen.

Wir sind Dienstleister für Elektronikentwicklung, haben kein ERP/PLM und
mehrere Kunden mit jeweils eigenen Artikelnummern für dieselben Bauteile.
Daher ist der primäre, eindeutige Schlüssel für ein Bauteil die
**Herstellerteilenummer (MPN)** – nicht eine interne Artikelnummer.

## Grundprinzip (wichtig für Claude Code)
Die KI soll **niemals direkt** Datensätze in die Datenbank schreiben oder
Ad-hoc-SQL gegen die DB fahren. Stattdessen gilt für jede neue Datenquelle:

1. Rohdaten landen in `inbox/`.
2. Prüfen, ob in `skills/import/` bereits ein passender Import-Skill für
   dieses Quellformat existiert.
3. Falls nicht: einen neuen Skill schreiben (Muster: die vorhandenen Skripte in
   `skills/import/`), der die Rohdaten in eine normalisierte JSON-Record-Liste
   überführt (Format siehe unten bei `cli.py`).
4. Der Skill validiert implizit über `partsdb/cli.py`, welches wiederum
   gegen das passende `schema/category_schemas/<category>.json` prüft.
5. Schreiben erfolgt ausschließlich über `partsdb/cli.py import` bzw. die
   Funktion `upsert_records()` darin – das ist die einzige Schreibschnittstelle.
6. Verarbeitete Originaldateien wandern nach `processed/` (Audit-Trail,
   nichts geht verloren, Import ist nachvollziehbar).

Der Sinn dahinter: Ein Import-Skill wird einmal gebaut und ist danach
deterministisch wiederverwendbar (z.B. für den nächsten TI-Parametric-CSV-
Export), statt dass die KI bei jedem Lauf neu "interpretiert", wie Daten
aussehen sollen. Das hält die Datenbasis konsistent, auch wenn sie über
viele Importe hinweg wächst.

## Aktueller Scope (MVP)
**In Scope:**
- `parts` – Kerntabelle (MPN, Hersteller, Kategorie, Beschreibung, etc.)
- `part_params` – kategorie-spezifische Parameter als JSON pro MPN
- `library_parts` – die Kunden-/Pulsonix-Library-Teile (Identität über Kunde + `partition` +
  `part_name`; `partition` = Teil einer Library: Pulsonix-.pal, Xpedition-Partition, leer
  bei Libraries ohne Unterteilung);
  `article_no` = Artikelnummer, `generic_category`/`generic_params_json` = Einordnung
  generischer Teile (Kennwerte aus dem Namen), abgeleitet aus der Library-Konvention und
  von der App über `set_library_generic()` geschrieben (`app/library_generic.py`)
- `customer_xref` – Zuordnung Kunden-Artikelnummer ↔ MPN (n:m, da eine MPN
  bei mehreren Kunden unter unterschiedlichen Nummern vorkommen kann)
- `schema/category_schemas/*.json` – Definition, welche Parameter pro Kategorie
  gültig/pflicht sind (inzwischen ≈ 30 Klassen: `dcdc_converter`, `ldo`, `mosfet`,
  `mcu`, `transformer`, `ethernet_phy`, …)

**Explizit NICHT im aktuellen Scope (später):**
- `projects` (Projekt-Stammdaten)
- `part_usage` (Erfahrungswerte: wo eingesetzt, gut/schlecht, Notizen)

Diese beiden Tabellen bitte noch nicht anlegen oder referenzieren, auch
wenn sie in der Gesamtvision vorkommen.

## Ordnerstruktur (Ist-Stand)
```
capabilities/parts/
├── CONTEXT.md                 # dieses Dokument
├── inbox/                     # neue Rohdaten hier ablegen
├── processed/                 # verarbeitete Originaldateien (Audit-Trail)
├── data/                      # MANUELLE, versionierte Ebene (ex_parts, regulator_params, ...)
├── skills/
│   ├── import/                # ein Skript pro Quellformat (manual_parts, parts_list)
│   ├── enrich/                # API-Anreicherung (digikey_enrich.py)
│   └── verify/                # Prüfskripte (iecex_check.py)
├── schema/
│   ├── fields/                # wiederverwendbare Feldbausteine (power, ex, comm, ...)
│   └── category_schemas/      # je Klasse eine Datei; erbt per `inherit` aus fields/
├── partsdb/                   # cli.py = einzige Schreib-/Leseschnittstelle + config, schema_overview
├── partsdb_gui/               # PySide6-Suchoberfläche (der „BT-Agent“)
└── db/                        # nur noch Entwickler-Werkzeug (coverage_baseline.json); früherer DB-Ort
```
Ein `schema/core_schema.py` gibt es **nicht** — die festen Kernfelder stehen im Code
(`partsdb/cli.py`), die kategoriespezifischen in `schema/`.

## Datenbank
SQLite, Datei je Benutzer `parts.db` im lokalen Benutzerordner der Fassung
(`cli.DB_PATH`, `%LOCALAPPDATA%\<Ordner>`; Ordnername aus `partsdb/userdirs.py`:
öffentlich „CircuitXaminer“, privat laut Branding-Datei — so sieht die öffentliche
Fassung auf demselben Rechner nie die Library der privaten) — nie im Programmordner: der ist in der EXE schreibgeschützt und mit
jedem Update weg. Die Umgebungsvariable `CIRCUITXAMINER_PARTS_DB` legt eine andere
Datei fest (z. B. eine gemeinsame DB des Teams). Eine DB am früheren Ort `db/parts.db`
wird beim ersten Zugriff einmal übernommen (kopiert, die alte bleibt liegen).
Sicherungen vor `rebuild` liegen daneben in `parts_backups/`. Angelegt wird die DB von
`partsdb/cli.py init-db` bzw. beim ersten Zugriff; kein separater DB-Server nötig.

**Schutz der DB** (seit dem Schaden vom 2026-12-20, alles in `partsdb/cli.py`):
- Jeder Prozess prüft die DB beim ersten Öffnen (`PRAGMA quick_check`, ~5 ms). Ist sie
  beschädigt, bricht jeder Zugriff mit `DatabaseCorrupt` ab — die App meldet es beim Start,
  der Runner bricht ab (sonst liefen die Checker still ohne Bauteilwissen weiter).
- Vor dem ersten Schreiben eines Prozesses entsteht eine Sicherung
  `parts_backups/parts_<Datum>_<Zeit>.db` (SQLite-Online-Sicherung, nur von einer geprüften
  DB), höchstens stündlich; es bleiben die 20 jüngsten und je Tag die erste der letzten 30
  Tage (Schalter `BACKUP_*`). Jede schreibende Funktion ruft dafür `_before_write()` —
  neue Schreibfunktion ⇒ diesen Aufruf nicht vergessen.
- Schreiber warten bis zu 30 s auf einen anderen Schreiber (`BUSY_TIMEOUT_S`). Kein
  WAL-Modus, weil die DB auf einem Netzlaufwerk liegen darf.
- `cli.py check-db` prüft und listet die Sicherungen; `cli.py restore-backup [--file …]`
  setzt (bei geschlossener App) die jüngste heile Sicherung ein und legt die defekte Datei
  als `parts_backups/defekt_<Zeit>.db` beiseite.

Die DB ist eine **generierbare Arbeitsdatei** und daher gitignored (`db/*.db`).
Sie wird nie eingecheckt – ihre Inhalte lassen sich aus den versionierten Quellen
neu aufbauen.

## Manuelle Ebene (versioniert) & Neuaufbau
Von Hand gepflegte Werte, die in keiner API stehen (ATEX/IECEx-/Isolationsdaten,
Feedback-Referenzspannungen `fb_ref_voltage` einstellbarer Regler, …), sind die
**versionierte Wahrheit** und liegen als YAML unter `data/`, thematisch getrennt:
- `data/ex_parts.yaml` – Ex-/Isolations-Stammdaten (Ex-Angaben brauchen `ex_reference`).
- `data/regulator_params.yaml` – Regler-Kennwerte (v.a. `fb_ref_voltage`).

Eingespielt werden sie mit `source="manual"` (höchster Merge-Rang, s. `SOURCE_RANK`),
sodass spätere Digikey-Läufe sie nie überschreiben:

```
python skills/import/manual_parts_import.py --all            # ganze data/-Ebene
python skills/import/manual_parts_import.py data/ex_parts.yaml   # einzelne Datei
```

**Reihenfolge eines DB-Neuaufbaus** (manuelle Ebene zuletzt, damit sie gewinnt):
1. `partsdb/cli.py reset-parts` (bzw. `init-db` bei leerer DB),
2. Library abgleichen (`capabilities/schematic/pulsonix_pal.py <Ordner> --sync … --apply`), dann Digikey (`skills/enrich/…`),
3. `skills/import/manual_parts_import.py --all`.

Neue manuelle Werte also IMMER in die passende `data/*.yaml` eintragen (nicht nur
in die DB), sonst gehen sie beim nächsten Neuaufbau verloren.

## Bauteilliste (Grundwissen, Quelle `parts_list`)
`skills/import/parts_list_import.py <Liste.xlsx> [--dry-run]` übernimmt aus einer
Bauteilliste (eine Zeile je Artikel, Spalten Typ/Gruppe/Wert/Bauform/Spannung/Strom …)
nur das Wichtigste, vor allem der Halbleiter: Gruppe, Gehäuse, Montageart,
Temperaturbereich und wenige Kennwerte je Gruppe. Ausgelassen: Sperr-KZ ≠ 1,
unbestückte Teile (999.xxx), Teilenummern mit Platzhaltern oder „n.b.“, Arten ohne
Gruppe (R, C, Stecker …), Zeilen ohne Pflichtfeld und Bauteile, die die DB schon kennt.
Firmen-/Einkaufsspalten werden nie gelesen. Rang unter DigiKey: eine Anreicherung
überschreibt die groben Listenwerte. Die Liste selbst liegt nicht im Repo; das Ergebnis
geht über `export-seed` in die Grund-DB. Für die häufigen Standard-ICs gibt es dafür die
schlanken Gruppen `opamp`, `comparator` und `logic` (noch ohne DigiKey-Zuordnung).
Mit `--library NAME` kommen alle gültigen Artikel der Liste zusätzlich als eigene Library
NAME in die lokale DB (ohne Partition, Artikelnummer wie in der Liste, Teilename = Artikelnummer,
mit der MPN verknüpft, wo die DB das Bauteil kennt) — privat, da die Grund-DB nie
Library-Teile enthält.

Die App ergänzt beim Start fehlende Bauteile aus der Grund-DB (`import_seed(only_missing=True)`):
eine neuere Grund-DB kommt so auch in bestehende Benutzer-DBs, vorhandene Bauteile bleiben unberührt.

## Library abgleichen (Library-Dateien)
Quelle sind die Library-Dateien selbst, gelesen nach dem CAD-System des Projekts
(`inputs.cad_type`; heute Pulsonix `.pal` über `capabilities/schematic/pulsonix_pal.py`,
Format in `docs/pulsonix-sch-format.md`). Gelesen wird je Ordner ohne Unterordner — jeder
Library-Ordner wird einzeln genannt.

```
python ../schematic/pulsonix_pal.py <Ordner> … --sync ../../knowledge/customers/<kunde>_conventions.json          # Probelauf
python ../schematic/pulsonix_pal.py <Ordner> … --sync ../../knowledge/customers/<kunde>_conventions.json --apply  # schreiben
```
In der App dasselbe über **Bauteile ▸ Library neu laden …** (inkl. optionaler
Digikey-Anreicherung der neuen Teile). Geschrieben wird über `cli.sync_library_parts()`:
**Abgleich, kein Ergänzen** — neue Teile kommen dazu, geänderte werden aktualisiert,
Teile, die in den Dateien fehlen, werden entfernt (ihre `parts`-Zeilen bleiben, die hängen an
der MPN). Ändern sich Wert oder Artikelnummer, wird die MPN-Verknüpfung gelöst und beim
nächsten Anreichern neu geprüft; eine manuelle Zuordnung (`manual_…`) bleibt. Fehlt eine
ganze `.pal`, die vorher da war, wird nichts geschrieben (`--allow-missing-libraries`).
Der „neueste Speicherstempel“ im Probelauf zeigt, wie aktuell die Library ist.

**Pseudo-Namen in der Library** (Teil heißt intern anders als die Hersteller-MPN,
z.B. `ADC_X01_QFN32` = AD7124-8): Zuordnung part_name → MPN im Block
`mpn_overrides` von `knowledge/customers/<kunde>_conventions.json`. `digikey_enrich.py`
sucht dann nur diese MPN und verknüpft das Library-Teil — ein Neuaufbau zieht die
Verknüpfung also automatisch mit (`--part-name "<name>"` für einen gezielten Lauf).

## Anreichern: günstig und messbar
Jeder Digikey-Lauf kostet API-Kontingent und Tokens. Deshalb nie „einfach alles“
anreichern, sondern in dieser Reihenfolge:

1. **Stand messen** — `python partsdb/cli.py coverage --save` legt die Kennzahlen als
   Baseline ab (`db/coverage_baseline.json`, gitignored): library_parts gesamt, mit MPN
   verknüpft, **generisch** (Kennwerte im Namen, laut `generic_parts` der
   Library-Konvention — brauchen KEINE MPN), `match_status`-Verteilung, je `.pal` die
   größten Lücken, parts je Gruppe.
2. **Umfang begrenzen, ohne API zu fragen** — `--list-only` zeigt die MPN-Kandidaten
   (inkl. `mpn_overrides`). Dann gezielt: `--part-name "<name>"`, `--library <datei.pal>`,
   `--only-missing` (überspringt bereits Bewertetes), `--only-category <gruppe>` nach
   einer Schemaänderung, `--retry-failed` nur nach neuer Gruppe/Map, `--dry-run` zum
   Prüfen der Zuordnung ohne Schreiben.
3. **Ergebnis messen** — `python partsdb/cli.py coverage --compare` zeigt die Deltas
   gegen die Baseline (verknüpft, je Status, je Library, je Gruppe). Erfolg wird so
   gezählt, nicht aus Einzelmeldungen geschätzt; das Delta gehört in den CHANGELOG.

**Spulen/Drosseln mit Serie im Namen** (`SPULE_…_murata_LQH3`): gesucht wird „Serie
Wert“ (`LQH3 100uH`); Strom, DCR, Toleranz und Baugröße aus dem Namen wählen die
Variante. Passen mehrere gleich gut, bleibt das Teil `ambiguous` (Kandidaten im
Vermerk) — die MPN gehört dann als Attribut an die Instanz (`mpn_attr`) oder als
`mpn_overrides` in die Konvention, nicht geraten.

Wo die Lücken wirklich liegen, zeigt `coverage` direkt: „offen“ ohne „generisch“ sind
die Kandidaten für neue Gruppen, `mpn_overrides` (Pseudo-Namen) oder Library-Befunde
(`library-issues`). Stand 2026-09-25: 3672 library_parts, 570 verknüpft, 1584 generisch
(zusammen 58,7 %), 1415 offen.

## Einzelne Bauteile anreichern (App und `--mpn`)
Für ein einzelnes Bauteil, das gerade gebraucht wird, statt eines Stapellaufs:
`digikey_enrich.enrich_mpn(mpn, library_part=…)` schlägt EINE HTN bei Digikey nach
(`lookup_mpn`: bester Treffer, `resolve_category`, `build_record`), schreibt über
`upsert_records(source="digikey")` und verknüpft auf Wunsch das Library-Teil
(`link_library_part_to_mpn`). Ergebnis-Status: neu / aktualisiert / nicht gefunden /
Gruppe unbekannt / abweichend (Treffer passt nicht offensichtlich zur HTN → nichts
geschrieben) / Fehler; `describe(res)` liefert die Meldezeile.
Dieselbe Funktion nutzt `--mpn` (dort wird auch ein abweichender Treffer unter der
HTN geschrieben, mit Warnung).

Steht die MPN noch nicht fest, gilt `enrich_candidates(kandidaten, …)`: die Kandidaten
(`part_candidates`: Kunden-Override allein, sonst `mpn_candidates` aus Name, Wert und
Klammerangabe des Bauteilnamens in der Reihenfolge `mpn_sources` der Konvention; ein
Wert `X(Y)` liefert beide Teile, ein schon zerlegter Name wird nicht mehr am `_`
getrennt) werden der Reihe nach gesucht (`search_candidates`), bis einer exakt bzw.
bestellbar trifft (`exact_hit`: Kategorie mit eigener Gruppe, kein Clone-Hersteller).
Sonst Status „Auswahl nötig“ mit den ähnlichen Treffern (`similar_mpn`, nur Gruppen,
die wir führen); geschrieben wird erst die Wahl (`enrich_product`, ohne neue Abfrage).
Kennt DigiKey keinen Kandidaten, bleibt es bei „nicht gefunden“ — nichts zugeordnet
(Olimex-eigene Nummern wie bei Wannenstecker, microSD- und Mini-USB-Buchse).

**Clone-Hersteller** (`clone_manufacturers` in `knowledge/digikey_map.json`, z.B.
GOODWORK) bauen bekannte Teile unter der kurzen Grundnummer nach: ihr Treffer liegt in
der Bewertung unter jedem Original (`rank_matches`, `clone_makers`) und zählt nie als
exakt. Führt DigiKey eine HTN exakt nur bei einem Clone-Hersteller, ist sie meist zu
kurz (`BAT54A` statt `BAT54ALT1G`) — die App lässt dann wählen.

**LCSC als Rückfall** (`skills/enrich/lcsc_enrich.py`, Client `partsdb/lcsc_client.py`):
kennt DigiKey keinen Kandidaten (Status „nicht gefunden“, auch ohne DigiKey-Zugang), wird
die HTN bei LCSC gesucht — viele asiatische Hersteller und Nachbauten gibt es nur dort.
MPN → LCSC-Nummer über die EasyEDA-Bauteilsuche (die LCSC-Suche selbst sitzt hinter einer
Bot-Abwehr und wird nicht benutzt), dann ein Abruf der Produktdaten. Block `lcsc` in
`knowledge/digikey_map.json` übersetzt Katalog und Parameter auf das DigiKey-Vokabular,
danach wie DigiKey; Quelle `lcsc` (Rang wie DigiKey). Zwischenspeicher je Benutzer
(`%LOCALAPPDATA%\<App>\lcsc_cache\`), ≥ 3 s zwischen zwei Abrufen, Sperre = Abbruch.
Nicht bei nur ähnlichen DigiKey-Treffern (dort wählt der Anwender). Tests sperren LCSC
(`tests/conftest.py`).
Benennt LCSC ein Teil anders als die HTN (TP4054-42-SOT25-R = LCSC „TP4054“, C382138),
bindet `lcsc_enrich.py <HTN> --lcsc C…` die Nummer ausdrücklich — nie automatisch raten.

In der App (`app/part_enrich.py`, Hintergrund-Thread, Fortschritt in der Statuszeile):
- **BauteilAgent:** Rechtsklick ▸ „Über DigiKey anreichern“ für die gewählten Zeilen
  (`SearchWindow.add_row_action`); Library-Teile ohne MPN bieten ihre Kandidaten an
  (Auswahl oder freie Eingabe, die übrigen werden danach versucht) und werden mit dem
  Ergebnis verknüpft.
- **Eigenschaften:** Knopf im Abschnitt „Datenbank“ (Aktion `part.enrich`); feststehende
  MPN (`partmap.known_mpn`: Instanz bzw. verknüpftes Library-Teil) direkt, sonst die
  Kandidaten wie oben. Ohne Library-Teil (z.B. KiCad-Projekt ohne Library) hält
  die App die HTN in `project.cix` unter `part_mpns:` je Bauteilname fest
  (`partmap.use_part_mpns`, gilt nach dem MPN-Attribut der Instanz und vor
  `mpn_overrides`). Generische Teile bekommen den Knopf nicht (bewusst ohne MPN).
- **Auswahl** (`PickDialog`): Treffer mit Hersteller, Gruppe, DigiKey-Kategorie und
  Status, Clone-Hersteller markiert, Suchfeld für eine weitere Stichwortsuche.
Zugangsdaten fehlen → Meldung mit Verweis auf Bauteile ▸ Lieferanten-Zugänge. Der
Ordner `skills/enrich` geht dafür mit in die EXE (`build/circuitxaminer.spec`).

`parameter_map` kann ein Aufzählungsfeld über eine eigene Wertetabelle führen:
`__enum:<feld>:<tabelle>` (z.B. `function` der Logik über `value_maps.logic_function`,
weil `function` bei Transceivern andere Werte hat).

## Gruppen umbenennen oder aufteilen
Die Gruppennamen sind zugleich die Ordner im Team-Verzeichnis der Datenblätter
(`docs/literatur-verwaltung-konzept.md`), deshalb kurz und sprechend. Umbenennen =
Schema-Datei (`git mv` + Feld `category`), `knowledge/digikey_map.json`
(`category_map`/`category_refine`/`parameter_map`), Schlüsselwörter in `app/partmap.py`
und die DB-Zeilen über `cli.py rename-category <alt> <neu> [--mpn …]`
(`rename_category()`, prüft jedes Teil gegen das neue Schema). Eine Digikey-Kategorie mit
mehreren unserer Gruppen trennt `category_refine` nach einem Parameter (Ethernet-PHY,
Speicher nach „Memory Format“); teilen sich Gruppen ihre Felder, liegen diese als
Baustein unter `schema/fields/` (`memory.json`) und die `parameter_map` verweist per
Blockname darauf (`"flash": "_memory"`). Umbenannt 2026-10-19: `microcontroller` → `mcu`,
`common_mode_choke` → `cmc`, `tvs_diode` → `diode_tvs`, `zener_diode` → `diode_zener`;
`memory` aufgeteilt in `flash`, `eeprom`, `fram` (auch MRAM/EERAM/nvSRAM), `ram`.

## Konfliktregel bei mehreren Quellen für dasselbe Bauteil
Bei widersprüchlichen Werten aus unterschiedlichen Quellen entscheidet
`SOURCE_RANK` in `partsdb/cli.py`: **manual / ex_cert / datasheet (3) >
pulsonix (2) > digikey / octopart (1) > parts_list (0.5) > backup (0)**. Jeder Datensatz trägt
ein `source`-Feld, damit die Herkunft nachvollziehbar bleibt. Bei echten
Widersprüchen lieber im Import-Skript loggen/warnen statt still zu
überschreiben.

## Regeln für Claude Code beim Arbeiten an diesem Projekt
- Schreibzugriffe auf die DB ausschließlich über `partsdb/cli.py` bzw.
  dessen `upsert_records()`-Funktion, nie per direktem `sqlite3`-Aufruf
  in einem Import-Skript.
- Neue kategorie-spezifische Parameter erfordern eine Anpassung/neue
  Version des jeweiligen `category_schemas/*.json` – nicht einfach
  zusätzliche Felder ungeprüft durchreichen.
- Jeder neue Import-Skill bekommt einen Docstring mit einem Beispiel des
  erwarteten Input-Formats und des erzeugten normalisierten Outputs.
- Massenanfragen an externe APIs (z.B. Octopart/Nexar) laufen als
  eigenständiges, wiederholbares Skript (Batch), nicht als Einzelentscheidung
  pro Bauteil im Chat-Kontext.
- Jeder Anreicherungslauf wird mit `coverage --save` / `coverage --compare`
  eingerahmt (siehe „Anreichern: günstig und messbar“).
- `part_usage` und `projects` nicht referenzieren, solange sie nicht
  explizit freigegeben wurden.
