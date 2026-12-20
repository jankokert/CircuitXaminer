# CircuitXaminer — Einstieg für Entwickler (und Claude Code)

Lies **diese Datei** zum Start. Sie sagt, wo alles liegt und in welche Datei du für ein
Thema springst. Details stehen in `docs/` — dort gezielt nachlesen, nicht auf Verdacht
ganze Ordner einlesen. Benutzersicht (Setup, Start, Bedienung): [`README.md`](README.md).

CircuitXaminer **versteht** Schaltpläne aus dem CAD, **prüft** sie gegen Wissen und
Regeln und macht **Vorschläge**. Der Entwurf selbst bleibt im CAD — CircuitXaminer
schreibt nie dorthin zurück.

## Regeln

- **Python immer aus dem venv:** `.venv\Scripts\python.exe` (angelegt von
  `build\setup.cmd`). Ohne venv fehlen PySide6 und die übrigen Abhängigkeiten.
- **Umlaute echt schreiben** (ä/ö/ü/ß), in Code *und* Doku, nie `ae/oe/ue`.
- **Kein implizites Design-Wissen:** keine hartcodierten RefDes, Netznamen oder
  Library-Begriffe in Prüfschritten. Erkennung läuft über
  `knowledge/customers/<name>_conventions.json` (RefDes-Kennbuchstaben per Verweis auf
  eine Norm in `knowledge/standards/`, z. B. DIN 40719 oder IEEE 315) und
  `knowledge/factsheets/`. Fehlt Wissen → Befund, kein Rateschluss.
  **Masse/Versorgung** beantwortet ausschließlich die zentrale Potential-Tabelle
  `capabilities/schematic/potentials.py` (`potentials.is_ground/is_supply/is_rail`, in
  Prüfschritten `checklib.is_gnd_net`) — nie eine eigene `"GND" in name`-Prüfung.
  Allgemeines Engineering-Wissen (GND, VCC, Spannungscode „6V20“ →
  `netname_volt.part_vcode`) steht zentral im Code, nicht in einer Konvention.
- **Bauteil-DB nur über die API:** Schreiben ausschließlich über
  `capabilities/parts/partsdb/cli.py` (`upsert_records()`), nie per direktem `sqlite3`.
- **Zwischenergebnisse** nach `out/` (gitignored), nicht in den Projektordner.
- **Benutzerzustand nur über `settings.get/put/update`:** jeder Schlüssel der
  settings.json steht mit Bedeutung in `settings.KEYS` (Test `tests/test_settings_keys.py`).
- **Schalter werden gebucht:** Verhaltens-Schalter sind Modul-Konstanten; jeder steht
  zusätzlich im Verzeichnis [`app/options.py`](app/options.py) (Fundstelle, Typ,
  Standardwert, Bedeutung). Daraus entsteht der Einstellungsdialog
  (`app/options_dialog.py`).
- **YAML nur über `yamlio.load`** (`capabilities/schematic/yamlio.py`: libyaml + Cache
  je Datei) — nie `yaml.safe_load(open(…))`.
- **Repo-Wurzel bleibt aufgeräumt:** außer `CircuitXaminer.cmd`, Markdown-Doku und
  `LICENSE` keine Programm- oder Skriptdateien an der Wurzel. Programmcode nach `app/`,
  Build-/Setup-Skripte nach `build/`.
- **Pfade in app/ nur über `paths.py`:** Wurzeln, `knowledge/`, Factsheets und
  Suchpfade aus `app/paths.py`; die Ordner im `xaminer/` aus `project_file.py`. Gegenstück
  für die Prüfschritte: `capabilities/checks/check_paths.py`.
- **Erweiterungen über Plugins:** Ordner `plugins/<name>/` mit `<name>_plugin.py` und
  `PLUGIN`, angemeldet über [`app/plugins.py`](app/plugins.py) (eigene Prüfschritte,
  Docks, Exporter, Runner-Haken). Der Kern importiert kein Plugin-Modul.
- **Ersetzen heißt entfernen:** Löst ein Feature ein altes ab, wird das Alte im selben
  Schritt vollständig ausgebaut — samt aller Aufrufer, ohne Fallback „zur
  Kompatibilität“.
- **In die Tiefe statt in die Breite:** Bestehenden Checker, Factsheet-Abschnitt,
  checklib-Baustein, Bauteilgruppe erweitern, statt Neues anzudocken. Ein Checker je
  Fachfrage (eine weitere Wissensquelle für dieselbe Frage gehört in denselben Checker).
  Jeder Factsheet-Abschnitt steht in [`docs/factsheet-schema.md`](docs/factsheet-schema.md)
  (Wächter `tests/test_factsheet_facts.py`); Factsheets sammeln Datenblatt-Wissen auch
  ohne Checker, Checker-Namen gehören nicht ins Factsheet. Eine Tatsache steht an genau
  einem Ort.
- **RefDes-Listen für Menschen** immer natürlich sortieren (R1, R2, R10): `sort_refs`/
  `refdes_key` aus `capabilities/schematic/refsort.py`, Bereiche (C1-C4) mit
  `compress_refs`. Nie `sorted()` auf RefDes für die Anzeige.
- **Datumseingaben** in der App immer mit Kalender über `app/date_field.py`.
- **Version** kommt ausschließlich aus `app/appinfo.py` (CalVer + Build-Nummer aus git).
- Änderungen in [`CHANGELOG.md`](CHANGELOG.md) unter `## [Unveröffentlicht]` eintragen.

## Repo-Karte

```
CircuitXaminer/
├── CLAUDE.md · README.md · CHANGELOG.md · LICENSE
├── CircuitXaminer.cmd     GUI starten
├── app/                   das Programm (Qt/PySide6): viewer.py = Hauptfenster; Zeichenfläche
│                          schematic_view, Blatt-Index sheet_index, Netzwissen net_info,
│                          Dock „Rechnung“ calc_dock, Dock „Factsheet“ factsheet_dock
│                          (Fakten, Pin-Abdeckung), Dock „Eigenschaften“ inspector_dock +
│                          property_grid (Inhalt = Sheet aus inspector_model); Bestückungsplan
│                          assembly_*; PDF-Betrachter pdf_panel + window_documents (Dokumente
│                          des Projekts, Datenblatt an der Fundstelle: „Quelle öffnen“);
│                          Dialoge, theme, settings.
│                          check_project.py = Runner ohne Oberfläche (Import, Sichten,
│                          Prüfschritte über checker_registry.STEPS mit project_context.py),
│                          report_md.py = Markdown-Report, query.py = Einmal-Fragen
│                          (Pins, Netze, Mux), regress.py = Befunde gegen eine Baseline
├── capabilities/
│   ├── schematic/         Import CAD → L1 + Netzmodell, `build_l2`, Rendern L1 → SVG
│   ├── checks/            deterministische Prüfschritte (je Thema einer) + checklib + findings
│   ├── calc/              Rechenvorlagen (Python-DSL), Engine (SymPy + Pint), E-Reihen
│   ├── parts/             parametrische Bauteil-DB + Suche — eigenständig lauffähig
│   ├── literature/        Datenblatt-Katalog (knowledge/documents.yaml) ↔ Bibliothek außerhalb,
│   │                      Fundstellen der Factsheets am PDF prüfen (citations.py), Pin-Tabellen
│   │                      als Zellen lesen (pin_tables.py)
│   ├── bom/               Stückliste (Excel-Vorlage mit Excel-Namen), Kalkulation
│   ├── pricing/           Lieferantenpreise (DigiKey), Herstellerteile für generische Bauteile
│   └── layout/            Layout → Bestückungsplan (Altium .PcbDoc, KiCad .kicad_pcb, Pulsonix .pcb)
├── knowledge/             factsheets/, pinmux/, standards/, manufacturers/, customers/,
│                          parts/parts_seed.json (Grund-DB), documents.yaml
├── example-projects/      embedded-controller (Altium), esp32-evb (KiCad)
├── tests/                 pytest: reine Funktionen und Prüfschritte auf kleinen künstlichen Netzen
├── docs/                  Konzepte und Formate (Index unten)
└── build/                 setup.cmd (venv), build.cmd + circuitxaminer.spec (Windows-EXE)
```

**Nicht durchsuchen:** `.venv/`, `build/work/`, `build/dist/` (Kopie des Codes),
`out/`, `__pycache__/`, `*.egg-info/`.

## Projekte liegen außerhalb des Repos

**Projekt-Wurzel = ein `xaminer/`-Ordner** an beliebigem Ort:

| | |
|---|---|
| `project.cix` | Projektdatei (YAML): `inputs:` (Schaltplan + Typ, Layout, CubeMX-`.ioc` …), Instanz → Factsheet, Design-Intent (Modi), Konvention, `calculations:` |
| `import_L1/` · `import_L2/` · `renderings/` | erzeugt (L1 je Blatt + Netzmodell, Ausgabe von `build_l2`, SVG je Blatt) |
| `reports/` | Report (Markdown), `<Projekt>_findings.json`, `<Projekt>_calcs.json` |
| `.build.json` | Eingabepfade + Änderungsdatum vom letzten Lauf |

Eingaben werden relativ zum `xaminer/`-Ordner (auch `..`) oder absolut referenziert.

## Datenfluss

```
CAD-Datei ──► L1 (originalgetreu: Symbole, Leitungen, Netze, Koordinaten)
  Pulsonix .sch     build_l1_pulsonix.py   cad_type: pulsonix
  EDIF 2.0.0        build_l1_edif.py       cad_type: pulsonix (Endung .edf)
  Altium .PrjPCB    build_l1_altium.py     cad_type: altium
  KiCad .kicad_pro  build_l1_kicad.py      cad_type: kicad
  (alle Verbraucher lesen über schematic_source.py; das CAD-System aus project.cix
   gilt für Schaltplan, Layout und Library, darin wählt die Endung das Format)
        │
        ├──► render_l1.py ──► SVG       (Aussehen zentral über das Dict STYLE)
        ├──► netmodel.py ──► L1-Konnektivität: globales, hierarchie-flaches Netzmodell
        │       ├──► potentials.py ─► Masse-/Versorgungstabelle
        │       └──► build_l2.py ──► Blocknachbarschaft, galvanische Domänen (L2), Pin-Nähe
        └──► Prüfschritte ──► findings.py (Schema) ──► Report + findings.json
```

Ebenen: **L1 · Zeichnung** (Blätter, Netzmodell, Potentiale) → **L2 · Funktion** (Teiler,
Quarz, Bus, galvanische Domänen … — heute in den Prüfschritten) → **L3 · Design-Intent**
(was gewollt ist, `project.cix`). Wissen steht quer dazu. Code-Namen der alten Leiter
(`import_L2/`, `build_l2.py`) bleiben. Details:
[`docs/zwischenformat-schema.md`](docs/zwischenformat-schema.md).

Jeder Prüfschritt liefert Befunde nach `capabilities/checks/findings.py`. Was er als
**richtig** erkannt hat, liefert er als Bestätigung (`level: findings.OK`) in derselben
Liste; daraus entsteht die Prüfabdeckung. **INFO heißt nur „erkannt“**; ein kleines
Problem ist HINWEIS, ein positives Urteil OK.

**Neuen Prüfschritt verdrahten:** reine `check()`-Funktion im Modul (kennt keinen
Kontext, bleibt testbar) + kleiner Adapter `fn(ctx)` + EINE Zeile `Step(...)` und sein
Anzeigename in `TITLES`, beides in [`app/checker_registry.py`](app/checker_registry.py).
Prüft er Fakten aus einem Factsheet-Abschnitt, nennt er ihn in `Step(..., reads=(…))`
(Dock „Factsheet“: wer prüft welchen Fakt).
Gemeinsame Topologie-Bausteine (Stern am Pin, Zweipol, Teiler, Netz-Index,
Leitfähigkeit der Bauteilklassen) liegen in `capabilities/checks/checklib.py` — erst
dort schauen. Einteilung nach Fachrollen:
[`docs/checker-landscape.md`](docs/checker-landscape.md).

## Befehle

```bat
build\setup.cmd                                          REM .venv + Abhängigkeiten, Grund-DB
CircuitXaminer.cmd [<xaminer-Ordner>]                     REM GUI
.venv\Scripts\python.exe app\check_project.py <xaminer-Ordner>   REM alle Prüfschritte, ein Report
.venv\Scripts\python.exe app\regress.py check [--force]  REM Befunde gegen Baseline
.venv\Scripts\python.exe app\regress.py baseline [<xaminer-Ordner> ...]
.venv\Scripts\python.exe app\query.py pins <xaminer|.edf> U1     REM sheets/parts/pins/net/cross/pinmux
.venv\Scripts\python.exe app\pinout_fetch.py <xaminer-Ordner> [--mpn …] [--refresh]   REM Pinning der Halbleiter online holen (EasyEDA → Puffer); --unreviewed/--show/--reviewed <MPN>; in der App: Bauteile ▸ Pinning online holen …
.venv\Scripts\python.exe capabilities\literature\citations.py [<factsheet.yaml> …] [--all] [--summary]   REM Fundstellen der Factsheets am PDF prüfen
.venv\Scripts\python.exe app\pin_sources.py [<factsheet.yaml> …] [--all] [--summary]   REM Bonding gegen zweite Quellen (Pin-Tabelle, CubeMX, Online-Pinning)
.venv\Scripts\python.exe capabilities\literature\pin_tables.py <pdf> [--offset N]   REM Pin-Tabellen eines Datenblatts als Zellen lesen
.venv\Scripts\python.exe app\library_findings.py knowledge\customers\<kunde>_conventions.json [--project [NAME=]<xaminer-Ordner> ...] [--xlsx <Datei>]   REM Befunde der ganzen Library
.venv\Scripts\python.exe app\bom_export.py <xaminer-Ordner> [--calc]
.venv\Scripts\python.exe app\options.py                   REM alle Schalter + Standardwerte
.venv\Scripts\python.exe -m pytest tests                  REM Tests
.venv\Scripts\partsdb-gui                                 REM nur die Bauteilsuche
build\build.cmd                                           REM Windows-EXE bauen + zippen
```

## Doku-Index

| Datei | Thema |
|---|---|
| [`docs/vision.md`](docs/vision.md) | **Leitdokument**: Stationen, Rückgrat, Leitprinzipien |
| [`docs/l1-schematic-schema.md`](docs/l1-schematic-schema.md) | **L1-Format** — die zentrale Datenstruktur |
| [`docs/zwischenformat-schema.md`](docs/zwischenformat-schema.md) | Ebenen L1/L2/L3: Zeichnung, Funktion, Design-Intent |
| [`docs/layout-schema.md`](docs/layout-schema.md) | Layout-Modell (Bestückungsplan) |
| [`docs/factsheet-schema.md`](docs/factsheet-schema.md) | Factsheet-Schema |
| [`docs/schematic-importer-konzept.md`](docs/schematic-importer-konzept.md) | Importwege, Renderer, `STYLE` |
| [`docs/pulsonix-sch-format.md`](docs/pulsonix-sch-format.md) · [`docs/pulsonix-pcb-format.md`](docs/pulsonix-pcb-format.md) | Pulsonix-Formate |
| [`docs/kicad-sch-format.md`](docs/kicad-sch-format.md) · [`docs/kicad-importer-plan.md`](docs/kicad-importer-plan.md) | KiCad-Import |
| [`docs/checker-landscape.md`](docs/checker-landscape.md) | Prüfschritte nach Fachrollen |
| [`docs/mcu-pin-mapping-check.md`](docs/mcu-pin-mapping-check.md) · [`docs/mcu-pin-multiplexing-check.md`](docs/mcu-pin-multiplexing-check.md) | MCU-Pinbelegung |
| [`docs/divider-check-und-netz-attribute.md`](docs/divider-check-und-netz-attribute.md) | Teiler, Netz-Attribute |
| [`docs/rechnungen-konzept.md`](docs/rechnungen-konzept.md) | Rechnungen, Formelsatz |
| [`docs/rechnungen-vereinheitlichung-plan.md`](docs/rechnungen-vereinheitlichung-plan.md) | ein Weg für Rechnungen (umgesetzt): Rechenvorlagen statt Formel-Dialog, Rechnung am Bauteil anlegen |
| [`docs/footprint-pinning-plan.md`](docs/footprint-pinning-plan.md) | Footprint und Pinning prüfen (Plan) |
| [`docs/pullup-berechnung-konzept.md`](docs/pullup-berechnung-konzept.md) | Pull-up-Berechnung (Plan) |
| [`docs/gui-konzept.md`](docs/gui-konzept.md) · [`docs/eigenschaften-panel-plan.md`](docs/eigenschaften-panel-plan.md) | Oberfläche |
| [`docs/konventionen-editor-plan.md`](docs/konventionen-editor-plan.md) | Editor der Library-Konventionen (Plan) |
| [`docs/bestueckungsplan-konzept.md`](docs/bestueckungsplan-konzept.md) | Bestückungsplan |
| [`docs/literatur-verwaltung-konzept.md`](docs/literatur-verwaltung-konzept.md) | Datenblätter außerhalb des Repos |
| [`docs/quellen-nachweis-plan.md`](docs/quellen-nachweis-plan.md) | Fakten am Datenblatt nachprüfen, Bonding mit zweiter Quelle |
| [`docs/compliance-und-leitprinzipien.md`](docs/compliance-und-leitprinzipien.md) | Datenschutz/Compliance |
| [`docs/auslieferung.md`](docs/auslieferung.md) | EXE bauen und weitergeben |
| [`capabilities/parts/CONTEXT.md`](capabilities/parts/CONTEXT.md) | Bauteil-DB im Detail |

## Begriffe

- **SP** = Schaltplan · **BT** = Bauteil.
- **Blockdiagramm** meint das **TOP-Level-Schematic** eines hierarchischen Schaltplans.
- **L1** Zeichnung · **L2** Funktion · **L3** Design-Intent.
