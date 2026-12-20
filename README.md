# CircuitXaminer

CircuitXaminer liest Schaltpläne direkt aus dem CAD-Werkzeug, **versteht** sie (Bauteile,
Netze, Blätter, Hierarchie), **prüft** sie gegen Bauteilwissen und Regeln und macht
**Vorschläge**. Der Entwurf selbst bleibt im CAD: CircuitXaminer liest nur und schreibt
nie zurück.

Gedacht ist es als zweites Paar Augen beim Schaltplan-Review — etwa: Ist jeder
Versorgungspin entkoppelt? Passt der Rückkopplungsteiler zur Spannung im Netznamen? Hat
der I²C-Bus Pull-ups? Stimmt die Pin-Belegung der MCU mit der CubeMX-Konfiguration
überein? Passt die Last am Quarz? Jede Prüfung liefert nachvollziehbare Befunde mit
Sprung zum Bauteil im Schaltplan.

Unterstützte Schaltplanquellen: **Altium** (`.PrjPcb`), **KiCad** (`.kicad_pro`, KiCad 6
bis 10), **Pulsonix** (`.sch`) und **EDIF 2.0.0**. Dazu optional das Layout
(Altium-`.PcbDoc`, KiCad-`.kicad_pcb`, Pulsonix-`.pcb`) als Bestückungsplan und
Platinenansicht.

> **Stand:** Werkzeug aus der Praxis eines Elektronikentwicklers, in aktiver
> Entwicklung. Oberfläche und Doku sind auf Deutsch. Läuft unter Windows.

## Was es kann

- **Schaltplan ansehen:** alle Blätter originalgetreu gezeichnet, Navigator über die
  Hierarchie, Suche nach Bauteilen und Netzen, Netz hervorheben über Blattgrenzen hinweg.
- **Prüfen:** rund zwanzig deterministische Prüfschritte (Pin-Beschaltung und
  Entkopplung, Spannungsteiler und Regler-Rückkopplung, Busse und Pull-ups,
  MCU-Pinbelegung gegen CubeMX und gegen die Mux-Tabelle des Datenblatts, Strap-Pins und
  Betriebsmodi, Taktbeschaltung, Spannungsebenen, Steckerbelegung gegen eine Excel-Liste
  oder einen Standard-Stecker, Gehäuse, Footprint und Pinning gegen das Datenblatt,
  Lieferbarkeit der Bauteile u. a.). Fehlt Wissen, meldet der Prüfschritt das, statt zu
  raten.
- **Nachvollziehen:** Jeder Datenblattwert im Bauteilwissen trägt seine Fundstelle; ein
  Klick öffnet das Datenblatt im eingebauten PDF-Betrachter an der markierten Stelle.
- **Rechnen:** interaktive Rechenvorlagen, an Bauteile gebunden (z. B. Vorwiderstand mit
  Z-Diode), mit Einheiten und E-Reihen.
- **Bauteile:** parametrische Bauteil-Datenbank mit Suche; eine Grund-DB mit rund
  3.300 Bauteilen liegt bei, Anreicherung über einen eigenen DigiKey-Zugang ist möglich.
- **Stückliste und Kalkulation:** Excel-Stückliste aus dem Schaltplan, optional mit
  Lieferantenpreisen je Losgröße.
- **Bestückungsplan:** Layout ansehen, Bauteil zwischen Schaltplan und Plan wechselseitig
  markieren (auch auf einem zweiten Bildschirm).

Alles läuft lokal und deterministisch: keine Cloud, keine Telemetrie, kein KI-Modell zur
Laufzeit (siehe [`docs/compliance-und-leitprinzipien.md`](docs/compliance-und-leitprinzipien.md)).

## Schnellstart

Voraussetzungen: Windows, Python 3.12 oder neuer, Git.

```powershell
git clone https://github.com/jankokert/CircuitXaminer.git
cd CircuitXaminer
build\setup.cmd
```

`setup.cmd` legt die Python-Umgebung `.venv` an, installiert die Abhängigkeiten und
spielt die Grund-DB der Bauteile ein. Danach:

```powershell
CircuitXaminer.cmd
```

### Beispielprojekte

Zwei offene Hardware-Projekte zeigen den Ablauf. Ihre CAD-Daten liegen nicht im Repo;
`fetch_cad.py` lädt sie unverändert vom Original.

| Projekt | CAD | Lizenz der Hardware |
|---|---|---|
| [`example-projects/embedded-controller`](example-projects/embedded-controller/README.md) — Industrie-Steuerung mit STM32G431 | Altium | CERN-OHL-S v2 |
| [`example-projects/esp32-evb`](example-projects/esp32-evb/README.md) — Olimex ESP32-EVB | KiCad 7 | Apache-2.0 |

```powershell
.venv\Scripts\python.exe example-projects\embedded-controller\fetch_cad.py
```

```powershell
CircuitXaminer.cmd example-projects\embedded-controller\xaminer
```

Die Befunde an den Beispielen sind keine Bewertung der Originale.

## Eigenes Projekt

Ein Projekt ist ein Ordner `xaminer/` an beliebigem Ort, typisch neben den CAD-Daten.
Er enthält die Projektdatei `project.cix` (YAML) und die erzeugten Ordner
(`import_L1/`, `import_L2/`, `renderings/`, `reports/`). Die CAD-Dateien bleiben, wo
sie sind, und werden in `project.cix` unter `inputs:` referenziert — relativ zum
`xaminer/`-Ordner oder absolut:

```yaml
inputs:
  schematic: "../Board.PrjPcb"
  cad_type: altium              # altium | kicad | pulsonix — Schaltplan, Layout, Library
  layout: "../Board.PcbDoc"     # optional
```

Angelegt wird ein Projekt in der App über **Datei ▸ Neues Projekt …**: Der Assistent
fragt Schaltplan, Projektort, Library und optional die Pin-Konfiguration des
Mikrocontrollers (STM32CubeMX `.ioc`) ab, schreibt die kommentierte
`project.cix` und startet den ersten Lauf. Fehlt beim Öffnen eine Eingabedatei, fragt
die App nach dem neuen Pfad. Aktualität richtet sich nach dem Änderungsdatum der
Eingaben; eine Revision im Dateinamen ist nicht nötig.

**Datei ▸ .cix-Dateien mit CircuitXaminer öffnen …** verknüpft die Endung für den
eigenen Benutzer (ohne Adminrechte, wieder entfernbar), danach öffnet ein Doppelklick
im Explorer das Projekt.

### Ohne Oberfläche

```powershell
.venv\Scripts\python.exe app\check_project.py <xaminer-Ordner>
```

Liest `project.cix`, importiert alle Blätter, fährt alle Prüfschritte und schreibt
einen Markdown-Report und `<Projekt>_findings.json` nach `<xaminer>\reports\`.
Exit-Code: `0` ohne FEHLER, `1` mindestens ein FEHLER, `2` Eingaben fehlen.

Weitere Kommandozeilen-Werkzeuge:

```powershell
.venv\Scripts\python.exe app\query.py pins <xaminer-Ordner> U1
```

```powershell
.venv\Scripts\python.exe app\bom_export.py <xaminer-Ordner>
```

## Wissen

CircuitXaminer prüft nicht mit Heuristiken über Namen, sondern gegen ausdrücklich
abgelegtes Wissen:

- **Factsheets** (`knowledge/factsheets/*.yaml`): je IC Pins, Pflichtbeschaltung,
  Betriebsmodi, Busse, Oszillatoren — Schema in
  [`docs/factsheet-schema.md`](docs/factsheet-schema.md).
- **Konventionen** (`knowledge/customers/<name>_conventions.json`): wie eine
  Bauteil-Library aufgebaut ist (RefDes-Kennbuchstaben per Verweis auf eine Norm,
  Namensmuster, generische Bauteile). Vorlage: `default_conventions.json`, Beispiel:
  `example_conventions.json`.
- **Pin-Multiplexing** (`knowledge/pinmux/`), **Normtabellen** (`knowledge/standards/`),
  **Herstellerwissen** zu Bestellschlüsseln (`knowledge/manufacturers/`).
- **Bauteil-DB** (`capabilities/parts`, für sich lauffähig mit
  `.venv\Scripts\partsdb-gui`); die Datenbank liegt je Benutzer unter
  `%LOCALAPPDATA%\CircuitXaminer`.

Neue Factsheets und Konventionen sind der einfachste Weg, CircuitXaminer für eigene
Projekte nützlich zu machen.

## Für Entwickler

Einstieg in den Code: [`CLAUDE.md`](CLAUDE.md) — Repo-Karte, Datenfluss, Regeln,
Prüfschritte und Doku-Index (geschrieben für Menschen und für Claude Code).
Leitdokument: [`docs/vision.md`](docs/vision.md).

```
CircuitXaminer/
├── app/            die Qt-Oberfläche (PySide6) und die Kommandozeilen-Werkzeuge
├── capabilities/   schematic (Import, Netzmodell, Rendern), checks (Prüfschritte),
│                   calc, parts, bom, pricing, layout …
├── knowledge/      Factsheets, Konventionen, Normtabellen, Grund-DB
├── example-projects/
├── tests/          pytest
├── docs/           Konzepte und Formatbeschreibungen
└── build/          setup.cmd, build.cmd (Windows-EXE)
```

Ebenen ([`docs/zwischenformat-schema.md`](docs/zwischenformat-schema.md)): CAD-Datei →
**L1 · Zeichnung** (originalgetreu je Blatt samt globalem Netzmodell und Potentialen,
[`docs/l1-schematic-schema.md`](docs/l1-schematic-schema.md)) → **L2 · Funktion**
(erkannte Teiler, Quarze, Busse, galvanische Domänen …) → Abgleich mit **L3 ·
Design-Intent** (was gewollt ist, `project.cix`) → Befunde.

```powershell
.venv\Scripts\python.exe -m pip install -e .[dev]
```

```powershell
.venv\Scripts\python.exe -m pytest tests
```

## Lizenz

Der Programmcode steht unter der **GNU General Public License v3.0** (nur Version 3,
SPDX `GPL-3.0-only`), Volltext in [`LICENSE`](LICENSE). © 2026 Jan Kokert.

Daten mit eigenen Bedingungen:

- **Grund-DB** `knowledge/parts/parts_seed.json`: **CC BY 4.0**, Einzelheiten und
  Herkunft in [`knowledge/parts/LICENSE-DATA.md`](knowledge/parts/LICENSE-DATA.md).
- **Beispielprojekte:** Die CAD-Daten werden nicht mitgeliefert, sondern von
  `fetch_cad.py` vom Herausgeber geladen und stehen unter dessen Lizenz (CERN-OHL-S v2
  bzw. Apache-2.0, siehe README im jeweiligen Ordner).
- **Abhängigkeiten** behalten ihre Lizenzen (u. a. PySide6/Qt: LGPL-3.0,
  PyMuPDF: AGPL-3.0).

Marken- und Produktnamen (Altium, KiCad, Pulsonix, STM32, DigiKey …) gehören ihren
Inhabern und dienen nur der Beschreibung.
