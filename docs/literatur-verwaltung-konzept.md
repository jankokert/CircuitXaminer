# Literatur-Verwaltung — Datenblätter getrennt von der App

Status: **[K/P]** — Phase 1 (Katalog, Bibliothek, n:m-Zuordnung, PDFs aus dem Repo) und
Phase 2 (Download-Manager, Literaturverzeichnis) umgesetzt 2026-10-16; Revisionsüberwachung
geplant; Phasen 1b, 3–6 offen. Grundsatzentscheidungen am Ende.

## Problem

- `knowledge/datasheets/` + `literature/` + `reference schematics/` sind heute ~42 MB PDFs,
  davon 9 Datenblätter + 3 weitere PDFs versioniert; das Git-Pack ist bereits ~58 MB.
  Jedes neue Factsheet bringt typisch 1–16 MB Datenblatt mit (SAM L21: 16 MB).
- Große PDFs liegen deshalb schon heute „irgendwo“ (`file: "../input_dev/…"`) — das ist
  nicht reproduzierbar: auf einem anderen Rechner ist die Quelle weg.
- Die EXE liefert die PDFs bewusst nicht mit (`build/circuitxaminer.spec`) — dort sind
  alle Zitat-Links tot.
- Die PDFs sind Downloads der Hersteller. Sie zu versionieren und weiterzugeben ist
  überflüssig (und urheberrechtlich heikel); was wir *wirklich* besitzen, ist das
  Wissen darüber: **welches Dokument, welche Revision, wo genau steht ein Wert.**

## Kernidee

Trennen in zwei Dinge:

| | **Katalog** (versioniert, klein) | **Bibliothek** (nicht versioniert, groß) |
|---|---|---|
| Inhalt | je Dokument: Metadaten, Bezugsquelle, Prüfsumme, Seitenversatz, Parameter-Fundstellen | die PDF-Dateien selbst |
| Ort | `knowledge/documents.yaml` (wie heute) | konfigurierbarer Ordner außerhalb des Repos |
| Entsteht | von Hand / Assistent „Dokument aufnehmen“ | per Download-Manager aus dem Katalog — jederzeit neu erzeugbar |

Der Katalog ist die Wahrheit, die Bibliothek ein **Cache mit Gedächtnis**: was im Katalog
steht, kann die App jederzeit wieder beschaffen und per Prüfsumme belegen, dass es exakt
dasselbe Dokument ist, auf das sich die Zitate beziehen.

### Warum die Prüfsumme der Dreh- und Angelpunkt ist

Zitate sind **revisionsgebunden**: `TLV803E_datasheet · Abb. 5-1 · S. 3` stimmt nur für
Rev. J. Die meisten Hersteller-Links zeigen aber immer auf die *neueste* Revision
(`ti.com/lit/ds/symlink/tlv803e.pdf`, `analog.com/…/AD780.pdf`). Ändert TI das PDF,
bleibt der Link „gesund“, aber Seitenzahlen und Tabellennummern können verrutschen.
Deshalb überwacht die App nicht nur „Link erreichbar?“, sondern „**ist es noch dasselbe
Dokument?**“ — und gepinnt wird die Revision, nicht der Link.

## Katalog-Eintrag (Erweiterung von `documents.yaml`)

```yaml
TLV803E_datasheet:
  title: "TLV803E, TLV809E, TLV810E Low Power 250-nA IQ … Supervisors"
  publisher: "Texas Instruments"
  doc_id: "SLVSES2J"
  rev: "J"
  date: "2021-05"
  type: "datasheet"
  role: product                   # NEU — Rolle zum Bauteil (s. „Bauteil ↔ Dokument“)
  applies_to:                     # NEU — ersetzt `mpn:`; n:m, s. unten
    - mpn_glob: "TLV803E*"        # Digikey kennt hier nur base_product „TLV809“ (ohne E)
    - mpn_glob: "TLV809E*"
    - mpn_glob: "TLV810E*"
  params: …                       # wie heute, optional je MPN-Muster eingeschränkt
  page_offset: 0
  source:                         # NEU — woher das Dokument kommt
    url: "https://www.ti.com/lit/ds/symlink/tlv803e.pdf"
    product_page: "https://www.ti.com/product/TLV803E"   # zum Wiederfinden, wenn url stirbt
    policy: latest                # latest = URL liefert stets die neueste Rev. (Normalfall)
                                  # fixed  = URL ist an diese Rev. gebunden (z.B. Microchip DS…C)
                                  # manual = kein Download (lizenziert/intern: Normen, Kundenpläne)
  name: "TLV803E"                 # NEU — Grundname für den Dateinamen (TLV803E_Rev-J.pdf)
  pdf:                            # NEU — Identität der gepinnten Datei
    sha256: "9f3c…"
    size: 2343355
    pages: 33
    retrieved: "2026-10-16"
```

- Für Dokumente mit Online-Quelle entfällt `file:`: der Pfad im Cache wird aus Art,
  Grundname und Revision **abgeleitet**, nie gespeichert.
- `policy: manual` für alles, was man nicht herunterladen darf/kann: lizenzierte Normen,
  Kundenunterlagen (Referenzschaltpläne). Nur diese tragen `file:`
  (relativ zu knowledge/, darf mit `..` nach `input_dev/` zeigen); die Datei liegt lokal und
  nie im Git. Die App prüft per sha256, dass es die richtige Datei ist.
- Eigene Markdown-Zusammenfassungen (`knowledge/literature/*.md`, Normtext-Markdown)
  bleiben im Repo — das ist *unser* Wissen, klein und diff-bar.
- **Archiv-Quellen:** Liefert ein Hersteller ein Dokument nur in einem ZIP (Design-Dateien
  eines Referenzdesigns, z.B. ADI AD-ETHERNETAPLDEVICE-SL), nennt `source.member` den Pfad
  der PDF im Archiv unter `source.url`. `docfetch.store` erkennt das ZIP am Inhalt, legt
  die PDF wie einen normalen Download ab und behält das Archiv eine Stunde
  (`ARCHIVE_MAX_AGE_S`), damit weitere Einträge aus derselben ZIP es nicht erneut laden
  (`from_archive`, auch im Download über die Browser-Engine).
- **Katalog in Teilen:** neben `knowledge/documents.yaml` liest der Lader
  (`doclibrary.catalog_files`) je Plugin `plugins/<name>/knowledge/documents.yaml` (z.B.
  lizenzierte Normen) und je Kunde `knowledge/customers/<kunde>_documents.yaml`
  (Kundenunterlagen). Diese Teile gehen nicht in die öffentliche Fassung; `file:` gilt in
  jedem Teil relativ zu knowledge/.

## Bauteil ↔ Dokument (n:m)

Ein Bauteil hat oft mehrere Dokumente, und ein Dokument gilt oft für viele MPNs:

| Bauteil `ABS06-107-32.768KHZ-T` | Dokument `TLV803E_datasheet` |
|---|---|
| Varianten-Datenblatt `ABS06-107` (product) | gilt für TLV803E/809E/810E in allen Schwellen und Gehäusen |
| Serien-Datenblatt `ABS06` (series) | |
| Gehäuse-/Maßzeichnung (drawing), Gurtung (packaging) | |

Heute ist beides 1:1 (`mpn:` je Katalogeintrag, eine `datasheet_url` je Bauteil) — das
wird ersetzt.

**Rolle (`role:`)**, feste Liste mit Rangfolge für „Datenblatt öffnen“:
`product` (Variante/MPN-genau) → `series` (Familie) → `reference_manual` (MCU-RM) →
`errata` → `drawing` (Gehäuse/Maße/Footprint) → `packaging` → `certificate`
(Ex-Bescheinigung, IECEx/ATEX) → `application_note` → `reference_schematic`.
`type:` (datasheet/standard/…) bleibt die Dokumentart, `role:` sagt, was es *für das
Bauteil* ist.

**Zuordnung (`applies_to:`)** — eine Liste von Selektoren, ein Treffer genügt:

```yaml
applies_to:
  - mpn: "ABS06-107-32.768KHZ-T"     # exakt (normalisiert: Großschrift, ohne Leerzeichen)
  - mpn_glob: "TLV803E*"              # Muster über die Bestellnummern
  - base_product: "TLV803E"           # Digikey base_product_number (steht in der Bauteil-DB)
  - series: "ABS06"                   # Digikey series
```

- Die Zuordnung steht **im Katalog**, nicht in der Bauteil-DB: sie ist kuratiertes
  Wissen (versioniert), die DB ist generierbar. Wer ein Dokument aufnimmt, sagt *einmal*,
  für welche Teile es gilt — neue MPNs derselben Serie hängen automatisch dran.
- Auflösung zentral in `capabilities/literature/doclinks.py`:
  `docs_for_part(mpn, row) → [(key, role, match)]`, sortiert nach Rolle und
  Genauigkeit (`mpn` vor `mpn_glob` vor `base_product` vor `series`). `match` sagt, über
  welchen Selektor es kam — die App zeigt „gilt über Serie ABS06“.
- Umkehrung `parts_for_doc(key)`: alle DB-Bauteile, für die das Dokument gilt (Dock
  Literatur, „wird von 7 Bauteilen genutzt“).
- **Parameter-Fundstellen** (`params:`) suchen künftig über *alle* Dokumente des
  Bauteils in Rollen-Reihenfolge (`bibliography.param_source`): CL steht im
  Varianten-Datenblatt, die Gehäusemaße in der Zeichnung. Ein Eintrag kann auf MPN-Muster
  eingeschränkt werden, wenn das Serien-Datenblatt je Variante andere Tabellen hat:
  `load_capacitance: {table: 3, page: 2, mpn_glob: "ABS06-107*"}`.
- Die Digikey-`datasheet_url` bleibt als **Rohhinweis** in der DB (Importfeld, nicht
  kuratiert). Gibt es keinen Katalog-Treffer, zeigt die App sie als
  „Datenblatt (Digikey, nicht katalogisiert)“ mit Knopf *in Katalog aufnehmen* — der
  Assistent schlägt dann `base_product`/`series` aus der DB-Zeile als Zuordnung vor.
  Zeigen zwei Bauteile auf dieselbe Digikey-URL, ist das der Hinweis auf ein
  gemeinsames Dokument (Aufnahme-Assistent fasst sie zusammen).
- Prüfung der Zuordnung: Dokument ohne einen einzigen Treffer in der Bauteil-DB →
  HINWEIS im Literatur-Dock (verwaist oder Selektor falsch); Bauteil eines Projekts
  mit Factsheet, aber ohne `product`/`series`-Dokument → HINWEIS.

**Im Bauteil-Agent** (Parts-GUI und Bauteil-Panel der App): Abschnitt **Dokumente** je
Bauteil — Liste mit Rolle, Titel, Revision, Status (lokal / fehlt / neue Rev.), über
welchen Selektor zugeordnet; Doppelklick öffnet (lädt bei Bedarf), Kontextmenü „alle
laden“, „Hersteller-Seite“. Das ersetzt die heutigen Einzelaktionen „Datenblatt öffnen“
(`search_window.py`, `parts_dock.URL_FIELDS`) und `partmap.local_datasheet` (Abgleich
über einen Namensbestandteil des Zitierschlüssels — fällt ersatzlos weg).
Damit die eigenständige Parts-GUI das kann, liegt die Auflösung in
`capabilities/literature/` (ohne App-Abhängigkeit), nicht in `app/`.

## Ablage der Dateien

Zwei Orte, entschieden durch die Bezugsquelle (umgesetzt 2026-10-16):

| Dokument | Ort | Pfad |
|---|---|---|
| mit Online-Quelle (`policy: latest/fixed`) | **Cache** des Benutzers (`%LOCALAPPDATA%\CircuitXaminer\library`) | abgeleitet, nie gespeichert |
| ohne Online-Quelle (`policy: manual`: Normen, Kundenunterlagen) | lokal unter `knowledge/` bzw. `input_dev/` (gitignored) | `file:` im Katalog, wie vor der Umstellung |

```
<Cache>\
├── datasheets\
│   ├── TLV803E_Rev-J.pdf                  ← gepinnt (Katalog-sha256)
│   ├── TLV803E_Rev-K.pdf                  ← neuere Revision, beim Prüfen gefunden (noch nicht übernommen)
│   ├── S25FL064L_Rev-H.pdf
│   ├── ABS06-107-32.768kHz-T_2020-07-20.pdf   ← ohne Revision: Datum
│   └── ATSAML21_Rev-C.pdf
├── application_notes\AN5711_Rev-5.pdf
├── reference_schematics\MB1677_Rev-D-01.pdf
└── .library_state.json                    ← Überwachungszustand (Phase 3)

knowledge\reference schematics\<Kundenunterlage>.pdf   ← ohne Online-Quelle (file:)
input_dev\<Norm>.pdf                                  ← lizenziert, ohne Online-Quelle
```

Regeln:

- **Ordner je Dokumentart im Plural** (`datasheets`, `application_notes`,
  `reference_schematics`, `standards`), die PDFs liegen direkt darin.
- **Dateiname = Grundname + Revision:** `<name>_Rev-<rev>.pdf`; Normen `_Ed-<Ausgabe>`,
  ohne Revision das Datum, ohne beides `sha-<8 Zeichen>`. Der Grundname steht als `name:`
  im Katalog (bei Datenblättern der MPN-Grundname: `ATSAML21`, `TPS388C0-Q1`). Grundname +
  Revision halten Dokumente und Revisionen kollisionsfrei nebeneinander; die
  Katalog-Prüfung meldet trotzdem zwei Einträge mit gleichem Dateinamen.
- Die Revision gehört hier *in* den Namen — anders als bei Projekt-Inputs (dort Aktualität
  über mtime): ein Dokument einer Revision ist unveränderlich, und mehrere Revisionen
  müssen nebeneinander liegen können, solange Zitate noch auf die alte zeigen.
- Dateinamen sind nur für Menschen lesbar gemacht — die App identifiziert ausschließlich
  über den Katalog (Schlüssel + sha256). `doclibrary.py adopt <Ordner>` sortiert PDFs mit
  beliebigem Namen per Prüfsumme an ihren Platz.
- Ein Dokument für mehrere MPNs (TLV803E/809E/810E, ADR34xx) liegt **einmal** da.

Ort des Caches: Schlüssel `library_dir` in `settings.json` (Dialog folgt mit dem
Literatur-Dock), Standard `%LOCALAPPDATA%\CircuitXaminer\library` — je Benutzer lokal
(Entscheidung 1); dazu je Projekt das Team-Verzeichnis (unten, Entscheidung 7).

### Team-Verzeichnis im SVN *(umgesetzt 2026-10-19)*

Kollegen, die die App nicht nutzen, legen Datenblätter im Projektarchiv ab (Board A:
`<Projekt>(_Datasheets`). Damit nichts doppelt gepflegt wird, liest die App
dieses Verzeichnis als **Team-Verzeichnis** des Projekts; der lokale Cache ist nur noch
für Dokumente, die dort fehlen.

**Ordnungsschema** (für Menschen im Explorer; die App erkennt die Dateien am Inhalt):

```
50_Datasheets\
├── !info.txt
├── ADC\AD7124-8_Rev-F.pdf
├── CAPACITOR\C0603V102KDRACTU_2026-03-03.pdf, CGA3E3X5R1H684K080AB_2025-03.pdf
├── CMC\CC2824E474R-10_2020-09-08.pdf
├── DCDC_CONVERTER\TPS54061_Rev-E.pdf
├── DIODE\MUH1PB_2012-10-02.pdf
├── DIODE_TVS\SP4020_2024-10-30.pdf
├── DIODE_ZENER\BZD27B_Rev-2.1.pdf
├── ETHERNET_PHY\ADIN1100_Rev-C.pdf
├── FLASH\S25FL064L_Rev-H.pdf
├── INDUCTOR\LPS3314_2021-12-13.pdf
├── MCU\STM32H563_Rev-6.pdf
├── OSCILLATOR\ECS-2520MV_Rev-2022.pdf
├── POWER_MANAGEMENT\LT8440_Rev-0.pdf
├── SUPERVISOR\TLV803E_Rev-J.pdf, TPS388C0-Q1_2025-04.pdf
└── _Archiv\<alter Ordner>\…       ← nicht (mehr) verbaut, Name unverändert
```

- **Ordner = Gruppe des Bauteilagenten in Großbuchstaben** (wie die bisherigen
  SVN-Ordner), ohne den Typ-Ordner darüber, genau eine Ebene. Dafür umbenannt:
  `microcontroller` → `mcu`, `common_mode_choke` → `cmc`, `tvs_diode` → `diode_tvs`,
  `zener_diode` → `diode_zener`; `memory` (24 EEPROMs, 4 Flash, 2 FRAM, 2 RAM) nach
  Speicherart aufgeteilt in `flash`, `eeprom`, `fram`, `ram`
  (`capabilities/parts/CONTEXT.md`, „Gruppen umbenennen oder aufteilen“).
- **Dateiname wie im Cache:** `<Grundname>_Rev-<Rev>.pdf`, ohne Revisionskennung das
  Ausgabedatum. Grundname = MPN-Grundname; bei Passiven, deren Datenblatt nur für eine
  MPN gilt (TDK, KEMET), die volle MPN.
- **`_Archiv\<alter Ordner>\`** für Datenblätter von Bauteilen, die nicht im Schaltplan
  stehen (laut `!info.txt` gehören nur verwendete hinein). Abgleich gegen den
  Board-A-Schaltplan 2026-10-19: MAX17651, DFLS1100, IS25LP032, SN6501 (IC entfallen), der
  Mouser-Produktvergleich, die alten Coilcraft-Drosseln (`DMC\Archiv`) und die
  DMC-Auswahlnotiz. Z4 ist der Oszillator ECS-2520MV (→ `OSCILLATOR`).
- Groß-/Kleinschreibung: Windows unterscheidet sie nicht, eine Umbenennung `mcu` → `MCU`
  braucht einen Zwischennamen.

**Wie die App es nutzt:**

1. **Team-Verzeichnis je Projekt** in `project.cix` unter `inputs: datasheets:`
   (relativ zum xaminer-Ordner oder absolut). Es ist kein Rebuild-Input; das Hauptfenster
   und der Report setzen es über `bibliography.use_project`. Einstellen in der App:
   *Datei ▸ Projekt-Pfade ändern …* (Zeile *Datenblätter (Team-Verzeichnis)*: Ordner
   wählen oder entfernen) bzw. im Assistenten *Neues Projekt* auf der Seite *Projekt*.
2. **Suchreihenfolge** Team-Verzeichnis → Cache bzw. knowledge/ (`doclibrary.find`). Die
   App liest die Gruppenordner (eine Ebene, ohne `_…`) und ordnet jede PDF ihrem
   Katalog-Eintrag zu. Fingerabdrücke (sha256, Text-sha256, Seiten, Kopftext) liegen
   zwischengespeichert in `<Cache>\.fingerprints.json`; erster Lauf über alle PDFs
   einige Sekunden, danach unter 2 s.
3. **Erkennung in drei Stufen** (`doclibrary.same_document`): dieselbe Datei · derselbe
   Text auf allen Seiten (`pdf.text_sha256` im Katalog) · dieselbe Dokumentnummer
   (+ Revision) auf den ersten Seiten bei gleicher Seitenzahl. Gemessen 2026-10-19:
   - **TI** hängt an das Datenblatt einen Anhang mit Gehäuse- und Bestelldaten (TLV803E
     S. 33–38, TPS388C0 S. 76–82), der das Erzeugungsdatum und aktuelle Bestelldaten
     trägt und periodisch neu erzeugt wird — der eigentliche Datenblatt-Text ist gleich.
     Zwei Downloads im Abstand von zwei Tagen waren byte-gleich, Dateien aus
     verschiedenen Monaten nicht. → Stufe 3 („gleiche Revision, anderer Druck“).
   - **Infineon:** Text und Erstellungsdatum gleich, die Datei anders gebaut (andere
     Bezugsquelle). → Stufe 2 („gleicher Inhalt, andere Datei“).
4. **Gruppe eines Katalog-Dokuments** (`doclinks.group_of`) = häufigste Gruppe der
   Bauteile, für die es gilt (`applies_to` → Bauteil-DB); sonst ein explizites `group:`
   im Katalog.
5. **Literaturverzeichnis:** Spalten *Ort* (Team / Cache / lokal) und *Projekt* (✓ = gilt
   für ein Bauteil des geöffneten Projekts, `project_documents` über den Blatt-Index).
   **Ziel: der Cache bleibt klein, die Datenblätter des Projekts liegen ausschließlich im
   Team-Verzeichnis.** Dafür *verschieben* beide Knöpfe (`doclibrary.move_to_team`:
   kopieren, Kopie am Inhalt bestätigen, erst dann die Cache-Datei löschen):
   - *Projekt → Team* — alle Datenblätter (`type: datasheet`, keine
     Applikationsschriften/Referenzpläne) der Projekt-Bauteile, die nur im Cache liegen,
     nach Rückfrage mit Liste der Ziele;
   - *Auswahl ▸ Ins Team-Verzeichnis …* — ein ausgewähltes Dokument, Ordner änderbar.
   Ordner = Gruppe des Bauteilagenten (`doclinks.group_of`, sonst die Gruppe des
   Projekt-Bauteils), GROSS; Standardname. Nie automatisch, nie für Dokumente ohne
   Online-Quelle wie die Norm; committen macht der Benutzer mit TortoiseSVN, die App fasst
   SVN nicht an. Liste *Im Team-Verzeichnis, nicht im Katalog* als Arbeitsliste für den
   Aufnahme-Assistenten.

### Online-Quellen (geprüft 2026-10-16)

| Dokument | Quelle |
|---|---|
| TI (TLV803E, TPS54061, TMUX1119, TPS388C0), ABS06-107, S25FL064L, SAM L21 | direkt (auch per Skript) |
| ADI (AD7124-8, ADIN1100, LT8440), ST (AN5711, STM32H573, MB1677) | nur über eine Browser-Engine (Bot-Schutz auf TLS-Ebene) |
| lizenzierte Normen, Kundenunterlagen | keine → `policy: manual` |

Probelauf mit leerem Cache über die App: alle 13 Dokumente mit Online-Quelle in 23 s
geladen, **jede Prüfsumme gleich der gepinnten Revision**. Die Hersteller liefern also
byte-gleiche Dateien, und die sha256 taugt als Pin. (Die 25 MB von MB1677 in der
HEAD-Antwort waren die komprimierte Übertragungsgröße.)

## Download-Manager *(umgesetzt 2026-10-16)*

- **Kern** `capabilities/literature/docfetch.py` (ohne Qt): `store()` prüft eine geladene
  Datei („%PDF“ am Anfang, sonst „Hinweis- oder Anmeldeseite“), rechnet die sha256 und
  legt sie ab: gleich der gepinnten → an ihren Platz; abweichend → als **Kandidat** nach
  `<Cache>\candidates\<name>_<sha8>.pdf`, der gepinnte Platz bleibt leer. `assign()` ordnet
  eine vorhandene Datei zu (Norm, Kundenunterlage, Browser-Download), gleiche Prüfung.
  `fetch()` lädt per `requests` + `truststore` (Kommandozeile `docfetch.py [--all|<Key>]`);
  ST/ADI melden dort „blockiert“.
- **App** `app/literature_dialog.py`, *Intern ▸ Literaturverzeichnis …*: Tabelle aller
  Katalog-Einträge mit Lampe (grün vorhanden und Prüfsumme gleich · gelb abweichende Datei
  bzw. Kandidat · rot fehlt · blau lädt), Revision, Art, Quelle, Größe, Status. Knöpfe
  *Fehlende laden*, *Projekt → Team*, *Auswahl ▾* (Laden (erneut), Ins Team-Verzeichnis …,
  Datei zuordnen …, Datei öffnen, Quelle öffnen — dasselbe Menü per Rechtsklick auf die
  Zeile), *Prüfen*, *Ordner ▾* (Team-Verzeichnis, Cache), *Abbrechen* (nur während eines
  Downloads). Öffnen < 0,3 s: Projekt-Bauteile über `partmap.PartIndex` (alle DB-Teile EINE
  Abfrage, Abgleich im Speicher), Team-Dateiliste bis *Prüfen* zwischengespeichert,
  Browser-Engine erst beim ersten Download.
  Geladen wird über die **Browser-Engine** (QtWebEngine, flüchtiges Profil, PDF-Anzeige
  aus, damit das PDF als Download ankommt) — ein Weg für alle Hersteller.
- **Startprüfung:** nach dem Öffnen eines Projekts fragt die App einmal je Programmlauf,
  wenn Dokumente fehlen („13 Dokumente mit Online-Quelle (79,5 MB) … 2 ohne Online-Quelle
  … Literaturverzeichnis öffnen?“). Schalter `CHECK_ON_START`, Zeitlimit `WEB_TIMEOUT_S`
  (beide in `app/options.py`). Geprüft wird der ganze Katalog, nicht nur die vom Projekt
  zitierten Dokumente — er ist klein, und die Bauteil-Dokumente gelten projektübergreifend.
- Noch offen: Fallback auf die Digikey-`datasheet_url`, Drag & Drop in die Tabelle.

## Revisionsüberwachung *(Plan)*

Ziel: erkennen, dass ein Hersteller eine **neue Revision** veröffentlicht hat, und sie
**ablegen**, ohne das bestehende Wissen zu verlieren. Das Anpassen der Factsheets an die
neue Revision macht die KI (die App versteht Datenblätter nicht, sie nutzt nur das
extrahierte Wissen) — die App liefert dafür die Arbeitsliste.

### 1. Erkennen: hat sich die Datei beim Hersteller geändert?

Zwei Fälle, je nach `source.policy`:

- **`latest`** (fester Link, Inhalt wechselt — TI, ADI, ST, Infineon, Abracon): die Datei
  hinter der URL neu laden und die sha256 vergleichen. Das ist bei uns *billig* — der
  Probelauf hat alle 13 Dokumente (80 MB) in 23 s geladen —, und es ist der einzige
  verlässliche Weg: `ETag`/`Last-Modified` liefern nicht alle Hersteller, und
  `Content-Length` ist bei komprimierter Übertragung nicht die Dateigröße. Wo
  `Last-Modified`/`ETag` kommen, spart ein vorgeschalteter Conditional Request den
  Download (Zustand in `<Cache>\.library_state.json`, nie im Repo).
- **`fixed`** (Revision steckt in der URL — Microchip `…DS60001477C.pdf`): die alte URL
  bleibt gültig, eine neue Revision bekommt eine *neue* URL. Erkennen über die
  `product_page`: dort PDF-Links mit demselben Dokument-Stamm suchen (`DS60001477` +
  höherer Buchstabe). Gleiches Mittel hilft, wenn ein `latest`-Link stirbt.
- `manual` ist nicht prüfbar (Norm: Ausgaben verfolgt man beim Normenverlag).

### 2. Einordnen: neue Revision oder nur neu erzeugt?

Eine abweichende sha256 heißt noch nicht „neue Revision“ — manche Hersteller erzeugen
PDFs neu (Zeitstempel, Wasserzeichen). Deshalb aus dem Kandidaten lesen (pymupdf ist
schon Abhängigkeit):

- **Revisionskennung** aus Metadaten-Titel und den ersten Seiten/Fußzeilen über ein
  kleines Muster je Herausgeber — TI „(Rev. J)“ bzw. Literaturnummer `SLVSES2J` →
  `SLVSES2K`, ADI „Rev. F“, ST „DS14121 Rev 6“, Infineon „002-12878 Rev. *I“, Microchip
  `DS60001477D`. Das ist allgemeines Branchenwissen → zentral, in einer kleinen Tabelle je
  Herausgeber (z.B. bei den Hersteller-Daten unter `knowledge/`), nicht je Dokument.
- **Textvergleich:** gleiche Revisionskennung und gleicher extrahierter Text → „neu
  erzeugt, inhaltlich gleich“. Dann darf die App die Prüfsumme mit einem Klick
  nachziehen — die Zitate bleiben gültig.
- **Revisionshistorie:** TI/ADI/ST führen im Datenblatt eine „Revision History“ — den
  Abschnitt der neuen Revision ausschneiden und anzeigen. Das ist genau die
  Information, die man (und die KI) zum Nachziehen der Factsheets braucht.

Ergebnis je Dokument: **aktuell** · **neu erzeugt (inhaltlich gleich)** · **neue Revision
K verfügbar** · **verschoben** (Redirect → neue URL vorschlagen) · **nicht erreichbar** ·
**nicht prüfbar** (manual).

### 3. Ablegen über die GUI

Im Literaturverzeichnis Knopf *Auf neue Revisionen prüfen* (lädt alle in `candidates\`,
ordnet ein, Lampe gelb „neue Revision K verfügbar“). Pro Dokument *Neue Revision ablegen …*
zeigt alt ↔ neu (Revision, Datum, Seitenzahl, Auszug der Revisionshistorie) und schreibt
beim Bestätigen:

```yaml
TLV803E_datasheet:
  rev: "J"                       # gepinnt bleibt, worauf das Wissen beruht
  pdf: {sha256: "74ac…", …}
  latest:                        # NEU — beim Hersteller gefunden und abgelegt
    rev: "K"
    date: "2026-11"
    doc_id: "SLVSES2K"
    pdf: {sha256: "…", size: …, pages: …}
    found: "2026-11-03"
```

Die Datei wandert aus `candidates\` nach `datasheets\TLV803E_Rev-K.pdf` — weil die
Revision im Dateinamen steht, liegen J und K kollisionsfrei nebeneinander. Zitate und
Links zeigen weiter auf Rev. J.

**Revision übernehmen** ist ein zweiter, späterer Schritt: wenn die KI die Factsheets
(Werte, Seiten, Tabellennummern) gegen Rev. K nachgezogen hat, wird `latest` zum Pin
(`rev`/`pdf` ersetzt, `latest` entfällt). Bis dahin:

- Literaturverzeichnis und Report melden „Neuere Revision K liegt vor — 16 Zitate in
  tlv803e.yaml gegen Rev. J“ (HINWEIS), mit der Liste der betroffenen Factsheets und
  Zitate als **Arbeitsauftrag für die KI**.
- Die Zitat-Prüfung (unten) hilft beim Umzug: Zitate in Rev. K suchen und die neuen
  Seiten vorschlagen.

### 4. Auslöser und Zustand

- Von Hand: *Auf neue Revisionen prüfen* im Literaturverzeichnis.
- Optional automatisch beim Start, wenn die letzte Prüfung älter als N Tage ist (Schalter
  `REVISION_CHECK_DAYS`, Standard aus).
- Zustand (letzte Prüfung, ETag/Last-Modified, Ergebnis je Dokument) in
  `<Cache>\.library_state.json` — Prüfrauschen erzeugt keine Commits; erst
  *Neue Revision ablegen* ändert den Katalog.
- Kommandozeile `docfetch.py check` für die direkt erreichbaren Hersteller; ST/ADI
  brauchen die App (Browser-Engine).

### 5. Was bewusst nicht dazugehört

- Keine automatische Übernahme einer neuen Revision — Zitate wären sonst unbemerkt falsch.
- Keine Änderungsmitteilungen (PCN) und kein Lebenszyklus — das kann später die
  Digikey-API (Produktstatus) liefern.

### Zitat-Prüfung (Folge-Phase, aber der eigentliche Gewinn)

Die Factsheets tragen bei vielen Quellen schon `quote` (wörtliches Zitat). Mit gepinntem
PDF lässt sich das automatisch belegen: *steht der Satz auf der angegebenen Seite?*
(pymupdf ist bereits Abhängigkeit). Das ergibt

1. einen Checker `citation_check`: Zitat gefunden → OK (Prüfabdeckung des Wissens!),
   nicht gefunden → HINWEIS mit Fundstelle;
2. beim Revisionswechsel eine **automatische Umzugshilfe**: das Zitat in der neuen
   Revision suchen und die neue Seitenzahl vorschlagen.

### Bauteil-DB-Datenblätter (585 Links)

Die `datasheet_url` aus Digikey ist ein anderer Fall: kein zitiertes Wissen, nur
Komfort. Vorschlag: *nicht* katalogisieren, sondern beim Klick „Datenblatt öffnen“
einmalig nach `<Cache>\uncatalogued\<MPN>.pdf` laden (ohne Pinning, beliebig
löschbar, keine Link-Überwachung (Entscheidung 2). Sobald ein Bauteil ein
Factsheet bekommt, wird sein Datenblatt ein normaler Katalog-Eintrag.

## App-Integration

- *(umgesetzt)* `bibliography.py` löst Pfade über die Bibliothek auf
  (`doclibrary.local_path(key, doc)`), ohne lokale Datei auf den Hersteller-Link
  (`source.url`, auch mit `#page=N`). Report/Nachweis verlinken absolut (`file:///`).
  `partmap.local_datasheet` ist durch `partmap.part_documents` (doclinks) ersetzt; das
  Schaltplan-Kontextmenü zeigt **Dokumente ▸** mit allen zugeordneten Dokumenten, ohne
  Katalog-Treffer den Digikey-Link („nicht katalogisiert“).
- *(umgesetzt)* Factsheets verweisen mit `datasheet: <Schlüssel>` auf ihr Datenblatt
  (ersetzt `datasheet_source`/`datasheet_revision`); der Nachweis zeigt doc_id/Rev./Datum
  aus dem Katalog.
- Klick auf eine Quelle, Datei fehlt → „Dokument X (2,3 MB) jetzt laden?“ → lädt →
  öffnet auf der Seite (`#page=N`).
- Neues Dock **Literatur** (Tab neben Bauteile): Tabelle aller Dokumente mit Status,
  Revision, Größe, Anzahl Zitate; Aktionen *laden*, *prüfen*, *Revision übernehmen*,
  *Datei zuordnen*, *Hersteller-Seite öffnen*.
- Assistent **Dokument aufnehmen** (URL oder PDF hineinziehen): sha256, Seitenzahl,
  PDF-Metadaten und erste Seite auslesen → Vorschlag für Schlüssel, Titel, doc_id, Rev.,
  Datum → Eintrag in `documents.yaml` (kommentar-erhaltend wie `project_yaml.set_path`).
- Report/Nachweis: Quellen-Chips zeigen künftig zusätzlich die Revision; der Nachweis
  bekommt ein Literaturverzeichnis (Schlüssel, Titel, Rev., sha256-Kurzform, URL) — damit
  ist er auch ohne beigelegte PDFs eindeutig belegt.

### Dokumente eines Projekts *(umgesetzt 2026-12-15)*

Projektunterlagen — der Original-Schaltplan als PDF, ein Bestückungsplan — sind
Katalog-Einträge wie jedes Datenblatt (Arten `schematic`, `assembly_drawing`; Ablage
`<Cache>/schematics/…`). Das Projekt verknüpft sie über ihre Schlüssel im Block
`documents:` von `project.cix`:

```yaml
documents:
  - ESP32-EVB_Rev_L
```

- `capabilities/literature/projectdocs.py` (ohne Qt): Schlüssel lesen, gegen Katalog und
  Bibliothek auflösen (Anzeigename `short`/`title` + Rev., lokale Datei, Seitenzahl) und
  einen RefDes in der Textschicht der PDFs suchen (PyMuPDF, nur ganze Wörter: R49 findet
  nicht R490; Gatter über den Grundnamen, U6A → U6; Schaltpläne vor Bestückungsplänen).
- Navigator „Schaltplan“: nach den importierten Blättern der Hauptpunkt **Dokumente**,
  darunter je Dokument ein Knoten und je PDF-Seite einer. Nicht geladene Dokumente
  stehen grau da (Rechtsklick ▸ Herunterladen über `docfetch`). Rechtsklick auf
  „Dokumente“: *Dokument verknüpfen …* (Auswahl aus dem Katalog, schreibt `project.cix`
  kommentar-erhaltend), am Dokument *Verknüpfung entfernen*.
- Betrachter `app/pdf_panel.py` in der zentralen Fläche (neben Schaltplan und
  Bestückungsplan): immer genau eine Seite, Mausrad-Zoom, Ziehen, Einpassen, Suchfeld
  für einen RefDes, extern öffnen. Gezeichnet mit PyMuPDF (ganze Seite in mittlerer
  Auflösung, darüber der sichtbare Ausschnitt scharf); Schalter in `app/options.py`
  (Gruppe „Dokumente“). QtPdf wäre ebenfalls verfügbar, rendert aber langsamer und sucht
  nur Teilzeichenketten.
- Sprünge (`app/window_documents.py`): *Im Original zeigen* im Kontextmenü eines Bauteils
  (Schaltplan und Bestückungsplan); ist der Betrachter gezeigt, läuft die Markierung mit
  der Auswahl mit (Bestückungsplan im eigenen Fenster, Suchfeld), und beim Öffnen einer
  Seite wird die aktuelle Auswahl markiert, wenn sie dort steht.

## Auslieferung

- EXE bleibt ohne PDFs (wie heute). Beim ersten Start bzw. bei fehlenden Dokumenten:
  Leiste „Literatur: 13 Dokumente (≈ 45 MB) fehlen — **Alle laden**“.
- Für Rechner ohne Internet: *Literatur ▸ Bibliothek exportieren/importieren* (ZIP mit
  Prüfsummen).

## Repo-Aufräumen

- *(umgesetzt)* `knowledge/datasheets/`, `knowledge/reference schematics/` und die PDFs
  unter `knowledge/literature/` aus dem Repo genommen, `knowledge/**/*.pdf` in
  `.gitignore`, Erstbestand per `doclibrary.py adopt` (sha256) in die Bibliothek
  einsortiert. `input_dev/`-Verweise im Katalog entfallen; die EXE schließt `*.pdf` unter
  knowledge/ aus. Auf einem anderen Rechner: alte PDFs mit `adopt <Ordner>` einsortieren,
  bis der Download-Manager steht.
- Die Git-Historie bleibt unangetastet (Entscheidung 4): die ~58 MB bleiben im Pack, das Repo wächst aber nicht weiter.

## Phasen

1. *(erledigt)* **Katalog + Bibliothek:** Schema `source:`/`pdf:`/`role:`/`applies_to:` in
   `documents.yaml`, alle 15 Einträge nachtragen (URLs, sha256, Zuordnung), `doclibrary.py`
   (Pfad-Ableitung, Einstellung, status/adopt) + `doclinks.py` (n:m-Auflösung), `bibliography`/`partmap`
   umstellen, PDFs aus dem Repo, `.gitignore`. Tests für Pfad-Ableitung und Zuordnung.
1b. **Bauteil-Agent:** Abschnitt „Dokumente“ in Parts-GUI und Bauteil-Panel, alte
   Einzelaktionen „Datenblatt öffnen“ ausbauen.
2. *(erledigt)* **Download-Manager:** `docfetch.py` (Kern + CLI), Literaturverzeichnis
   (Intern-Menü) mit Lampen und Download über die Browser-Engine, Startprüfung. Offen:
   Digikey-Fallback, Drag & Drop.
3. **Revisionsüberwachung** (Plan oben): *Auf neue Revisionen prüfen*, Einordnen
   (Revisionskennung je Herausgeber, Textvergleich, Revisionshistorie),
   `.library_state.json`, *Neue Revision ablegen* (`latest:`), HINWEIS mit Arbeitsliste
   für die KI, später *Revision übernehmen*.
4. **Aufnahme-Assistent:** URL/PDF → Katalog-Eintrag mit Metadaten-Vorschlag.
5. **Zitat-Prüfung:** `citation_check` + Umzugshilfe bei neuer Revision.
6. *(optional)* On-demand-Cache für die Bauteil-DB-Datenblätter, Export/Import-ZIP,
   eingebetteter PDF-Viewer mit markiertem Zitat.

## Entscheidungen (2026-10-16)

1. **Ort der Bibliothek:** nur lokal je Benutzer (`%LOCALAPPDATA%\CircuitXaminer\library`,
   in den Einstellungen änderbar); kein allgemeines Teamlaufwerk — ergänzt durch
   Entscheidung 7.
2. **Bauteil-DB-Datenblätter:** bei Bedarf cachen (`uncatalogued\`), nicht katalogisieren, nicht
   überwachen. Katalog-Eintrag erst, wenn zitiert oder bewusst aufgenommen.
3. **Neue Revision beim Hersteller:** alte Revision bleibt gepinnt; die neue erscheint als
   Kandidat und wird bewusst übernommen (mit Zitat-Umzugshilfe).
4. **Git-Historie:** nicht umschreiben; PDFs nur künftig aus dem Index nehmen
   (`git rm --cached` + `.gitignore`).
6. **Ablage:** Ordner im Plural ohne Unterordner, Dateiname `<Grundname>_Rev-<Rev>.pdf`.
   Dokumente ohne Online-Quelle (Norm, Kundenschaltplan) liegen wie früher lokal unter
   `knowledge/reference schematics/` bzw. `input_dev/` (gitignored).
5. **Bauteil ↔ Dokument ist n:m:** Rolle je Dokument (`role:`), Zuordnung über
   Selektoren (`applies_to:`) im Katalog, Auflösung in `capabilities/literature/doclinks.py`,
   sichtbar im Bauteil-Agent (Abschnitt „Dokumente“).
7. **Team-Verzeichnis je Projekt (2026-10-19):** das Datenblatt-Verzeichnis im Projektarchiv
   wird gelesen und ist vor dem Cache die erste Quelle. Ordner = Gruppe des
   Bauteilagenten in Großbuchstaben (eine Ebene), Dateiname `<Grundname>_Rev-<Rev>.pdf`,
   nicht Verbautes in `_Archiv\<alter Ordner>\`. Die App darf auf Knopfdruck
   hineinkopieren; committen macht der Benutzer. Gruppen dafür umbenannt: `mcu`, `cmc`,
   `diode_tvs`, `diode_zener`; `memory` aufgeteilt in `flash`, `eeprom`, `fram`, `ram`.
