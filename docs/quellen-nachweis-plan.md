# Quellen-Nachweis: jeden Fakt am PDF nachprüfen

Status: **Plan** (Stand 2026-12-20). Ziel: Ein Mensch prüft jeden Fakt eines Factsheets mit
einem Klick am Datenblatt — die PDF öffnet an der Stelle, die Stelle ist markiert. Pin-Daten
kommen nur aus Quellen, die sich deterministisch auslesen lassen, und sind gegen eine zweite
Quelle abgeglichen.

## Anlass

Das Factsheet der SAM-L21E-MCU hatte VDDCORE und VSW (Pin 27/29) vertauscht. Die Port-Pins
stammten aus einer Tabelle des Datenblatts (Tab. 7-1), die Versorgungs-Pins aber aus dem
**Text der Pinout-Grafik**: pymupdf gibt die Beschriftungen einer Pin-Reihe in zufälliger
Reihenfolge aus. Eine zweite Quelle gab es nicht (kein Online-Pinning im Puffer). Die
Gehäuse-Prüfung hat daraus einen falschen FEHLER „Pins vertauscht“ gegen die richtige
Library gemacht. Zwei Lehren:

1. Bonding nur aus Tabellen oder maschinenlesbaren Herstellerdateien, immer mit zweiter Quelle.
2. Ein Mensch muss eine Behauptung des Factsheets schnell am PDF nachsehen können.

## Der ursprüngliche Plan (2026-08-07)

Quell-Hinweise in Report und App sollen anklickbar sein und das Datenblatt an der Stelle
öffnen, „wie Mendeley oder LaTeX-Editoren (Bereich zeigen in PDF)“. Die Fundstelle wird so
gespeichert, wie ein Mensch sie versteht (Tabelle x / Abb. y / Kapitel 1.23 / Seite 42),
Pixel-Koordinaten höchstens als Ergänzung. Revisionen sind fest (Revision im Dateinamen
bzw. im Katalog), Seiten verrutschen also nicht. „Nicht zu viel Aufwand — es wird keine
Doktorarbeit.“ Weiter ausgeführt in `literatur-verwaltung-konzept.md` (Zitat-Prüfung
`citation_check`, Klick auf fehlende Datei → laden).

## Stand (gemessen 2026-12-20)

| Baustein | Stand |
|---|---|
| Fundstellen strukturiert `{cite, at: {section, table, figure, page}, quote}` | umgesetzt: 509 Quellen in 35 Factsheets, 472 mit Seite, 13 mit wörtlichem Zitat |
| Literatur-Katalog, PDF im Cache, Seitenversatz | umgesetzt (`documents.yaml`, `doclibrary`, `bibliography.py`) |
| Report/Nachweis: Link auf die PDF-Seite | umgesetzt (Markdown, `file:///…#page=N`) |
| Befundliste: „Quelle öffnen“ | umgesetzt (E2): interner Betrachter mit Markierung; extern als „Im PDF-Programm öffnen“ |
| Interner PDF-Betrachter mit Markierung | umgesetzt (E2): Projekt-Dokumente und Datenblätter des Katalogs (`window_documents.show_source`) |
| Dock „Factsheet“: Quelle je Fakt | umgesetzt (E2): Blatt-Icon am Eintrag (Tooltip = Fundstelle, Klick öffnet), Doppelklick/Kontextmenü |
| Pins: Fundstelle | umgesetzt (E4): `bonding_sources` in allen 29 Factsheets mit Bonding, Ausnahmen als `sources` am Pin (SAM L21 Versorgung/RESET/Lasche, ESP32 P_GND, LAN8710A Lasche); alle „belegt“ (`citations.py`), Dock zeigt sie je Pin |
| Pins: Beschreibung | alle 573 haben `function`, aber 177 nur „Port“ (MCU-Ports), etwa 70 weitere nur ein, zwei Wörter (oft genügt das: „Masse“, „Anode“) |
| Bereich im PDF (Position) | gesucht aus der Fundstelle: `citations.locate` (E1), markiert im Betrachter (E2) |
| Zitat-Prüfung (steht das auf der Seite?) | umgesetzt (E1): `citations.py --all`, Ergebnis unten |
| Bonding gegen zweite Quelle | umgesetzt (E3): `app/pin_sources.py` — Pin-Tabelle des Datenblatts als Zellen, CubeMX-Datenbank (ST), Online-Pinning im Puffer; Ergebnis unten |

## Teil A — Pin-Daten deterministisch und doppelt

**A1 Rangfolge der Quellen für das Bonding**

1. Maschinenlesbare Herstellerdatei: Microchip Device Family Pack (`.atpack`, darin die
   ATDF-Datei mit `<pinouts>` je Gehäuse: Position → Pad, auch Versorgungs-Pins),
   ST CubeMX-Datenbank (schon genutzt: `extract_st.py --bonding`).
2. Pin-Tabelle des Datenblatts, als **Zellen** gelesen (`page.find_tables()` über die
   Linien der Tabelle), mit Tabellennummer und Seite als Fundstelle. TI, ADI, Microchip
   (Pin Functions / Pin Descriptions) haben solche Tabellen.
3. Bibliotheken Dritter als Gegenprobe: EasyEDA/LCSC (Puffer `part_pinouts`), KiCad-Symbole
   (Leser `kicad_sexpr` ist da), IBIS-Modelle des Herstellers (Abschnitt `[Pin]`: Nummer,
   Signal, auch Versorgung).
4. Grafik (Pinout-Bild, Gehäusezeichnung) nur, wenn es nichts davon gibt — als Bild
   angesehen, im Factsheet mit „aus der Grafik“ vermerkt, im Dock erkennbar.

**A2 Abgleich.** Ein Werkzeug `pin_sources.py <factsheet>` liest die Quellen 1–3, die es
für das Bauteil gibt, und vergleicht je Gehäuse Pin-Nummer ↔ Name (Namensvergleich wie
`pinning.same_pin`). Ergebnis: gleich / Widerspruch / nur eine Quelle. Widerspruch → kein
Eintrag, Meldung an den User. Ruft der Skill `factsheet-anlegen` bei jedem Bonding auf.

**A3 Fundstelle der Pins im Factsheet.** Eine Quelle je Gehäuse genügt (die Pin-Tabelle),
nicht je Pin. *Zur Freigabe:* Feld `sources` an `pins` je Gehäuse bzw. am Bonding, z. B.
`bonding_sources: {M: [{cite: SAML21_datasheet, at: {table: "7-1", page: 28}},
{cite: SAML21_DFP, at: {file: "ATSAML21E17B.atdf"}}]}`. Daraus zeigt das Dock je Pin
„Pin 27 · VDDCORE — Tab. 7-1, S. 28“ und springt dorthin.

**A4 Nachprüfen des Bestands.** Alle 29 Factsheets mit Bonding durch `pin_sources.py`;
zuerst die, deren Bonding aus einem Pinout-Kapitel mit Grafik stammt (MCUs, Module).

**A5 Pin-Beschreibung.** Für MCU-Ports zeigt das Dock die Funktionen aus der Mux-Tabelle
(`knowledge/pinmux/`, „PA08: SERCOM0/2, ADC16, TC0 …“) — ein Fakt an einem Ort, nichts
ins Factsheet kopiert. Die übrigen knappen Beschreibungen einmal gegen die Pin-Tabelle
lesen und, wo sie mehr sagt, ergänzen.

## Teil B — Fakten am PDF nachprüfen

**B1 Datenblatt im internen Betrachter.** `pdf_panel` öffnet auch Dokumente des
Literatur-Katalogs (nicht nur Projekt-Dokumente): Seite anspringen (Seitenversatz aus dem
Katalog), Bereich markieren. Fehlt die Datei → „Dokument X (2,3 MB) laden?“. Der externe
Viewer bleibt als „Im PDF-Programm öffnen“.

**B2 Bereich finden, nicht speichern.** Die Fundstelle bleibt menschenlesbar; der Bereich
wird beim Öffnen aus ihr gesucht:
- `quote` → `page.search_for(quote)` → Rechtecke des Satzes;
- `table`/`figure` → Beschriftung „Table 7-1“ / „Figure 51-1“ auf der Seite, dazu die
  Tabelle unter ihr (`find_tables`) bzw. der Bildbereich;
- `section` → Überschrift auf der Seite;
- sonst nur die Seite.
Keine Koordinaten in den YAML-Dateien (Wunsch 2026-08-07: Pixel höchstens als Ergänzung).

**B3 Anklicken.** Überall, wo eine Quelle steht, führt ein Klick dorthin:
Dock „Factsheet“ (Blatt-Icon am Eintrag bzw. Kontextmenü je Fakt und Pin), Befundliste
(„Quelle öffnen“ → interner Betrachter), Rechnung (Datenblatt-Konstanten unter `given`),
Tooltip mit Locator und Zitat.

**B4 Quellen-Prüfer.** Ein Werkzeug (kein Checker; Skill und Test rufen es auf) prüft jede
Fundstelle: Seite existiert, Tabellen-/Abbildungsbeschriftung oder Überschrift steht auf der
Seite, `quote` wird gefunden. Ergebnis je Factsheet: belegt / Seite falsch / Zitat nicht
gefunden. Später dasselbe als Umzugshilfe bei neuer Revision (literatur-verwaltung-konzept).
Ob daraus ein Checker mit Prüfabdeckung des Wissens wird (`citation_check`), entscheidet der
User später.

## Etappen

| | Inhalt | Ergebnis |
|---|---|---|
| E1 | Quellen-Prüfer (B4) und Bereich finden (B2) als reine Funktionen mit Tests | Liste aller 509 Fundstellen: belegt / nicht gefunden |
| E2 | Datenblatt im internen Betrachter mit Markierung (B1), Klick aus Befundliste und Dock „Factsheet“ (B3) | Fakt anklicken → PDF an der Stelle |
| E3 | Pin-Quellen: Tabellen-Leser (`find_tables`) + `pin_sources.py` (A1, A2), Skill angepasst | Bonding nur noch mit zweiter Quelle |
| E4 | Bestand nachprüfen (A4), Fundstelle der Pins (A3, nach Freigabe des Felds) | alle 29 Factsheets mit belegtem Bonding — **erledigt** (Ergebnis E4) |
| E5 | Herstellerdateien als Quelle: Microchip-DFP (ATDF) in den Katalog, Leser; Port-Funktionen im Dock (A5) | SAM L21 mit maschinenlesbarem Bonding |

## Ergebnis E1 (2026-12-20)

Gebaut: `capabilities/literature/citations.py` (Tests `tests/test_citations.py` auf einer im
Test erzeugten PDF). Reine Funktionen:

- `iter_sources(fs)` → jede Quelle mit Ort im YAML (`power_topology.required_parts[3]`),
  Index in ihrer Liste und Bezeichnung des Eintrags (id/name/role …).
- `locate(pdf, src, page_offset=0, cache=None)` → `{page_index, rects, found, missing, note}`
  (B2): Zitat im Zeichenstrom der Seite (Leerraum, Umbruch, Trennstrich, Ligaturen egal;
  notfalls Teilstücke zu sechs Wörtern), Beschriftung am Zeilenanfang (`Table`/`Tab.`/
  `Tabelle`, `Figure`/`Fig.`/`Abb.`; „7-1“ = „7.1“, aber nie „7-10“) plus Tabelle darunter
  (`find_tables`) bzw. Grafik daneben (Bilder und Zeichnungen), Überschrift über Nummer
  und/oder Titel (auch über zwei Zeilen, Titel in Komma-Teilen, Klammerzusatz). Erst die
  angegebene Seite, dann ±1 („eine Seite daneben: PDF-Seite 16 statt 17“), ohne Seite das
  ganze Dokument. PDF-Seite = gedruckte Seite + `page_offset` (wie `bibliography`).
- `status_of(res)`, `check(factsheet)` → je Quelle ein Zustand; CLI
  `citations.py [<factsheet.yaml> …] [--all] [--summary] [--library <Ordner>]`, 509 Quellen
  in etwa 12 s.

„Belegt“ heißt: der Locator (Zitat, Beschriftung, Überschrift) steht auf der Seite — nicht,
dass der Fakt stimmt. Das bleibt der Blick des Menschen (E2).

| Factsheet | Quellen | belegt | nur Seite | nicht gefunden | Dokument fehlt | ohne Schlüssel/Seite |
|---|--:|--:|--:|--:|--:|--:|
| `24aa64f.yaml` | 10 | 8 | – | – | – | 2 |
| `acp3225.yaml` | 2 | 2 | – | – | – | – |
| `ad7124-8.yaml` | 20 | 19 | – | – | – | 1 |
| `adin1100.yaml` | 91 | 90 | – | – | – | 1 |
| `at24c32.yaml` | 7 | 5 | – | – | – | 2 |
| `atsaml21e17b.yaml` | 21 | 19 | – | 1 | – | 1 |
| `bgm220s.yaml` | 13 | 12 | – | – | – | 1 |
| `cc2824.yaml` | 2 | – | – | 2 | – | – |
| `ch340x.yaml` | 7 | 6 | – | – | – | 1 |
| `ds3231m.yaml` | 8 | 7 | – | – | – | 1 |
| `esp32-wroom-32e.yaml` | 11 | 10 | – | – | – | 1 |
| `ina226.yaml` | 11 | 9 | 1 | – | – | 1 |
| `iso1540.yaml` | 9 | 2 | 6 | – | – | 1 |
| `iso7021.yaml` | 5 | 4 | – | – | – | 1 |
| `lan8710a.yaml` | 14 | 13 | – | – | – | 1 |
| `lt8440.yaml` | 64 | 62 | – | – | 1 | 1 |
| `mic2860.yaml` | 8 | 7 | – | – | – | 1 |
| `ncp781.yaml` | 7 | 6 | – | – | – | 1 |
| `s25fl064l.yaml` | 19 | 17 | – | 1 | – | 1 |
| `sit1050t.yaml` | 5 | 2 | – | 1 | – | 2 |
| `srf0602.yaml` | 2 | – | – | – | 2 | – |
| `srf0905.yaml` | 2 | – | – | – | 2 | – |
| `stm32_base_power.yaml` | 16 | 4 | 8 | 1 | – | 3 |
| `stm32g431.yaml` | 14 | 14 | – | – | – | – |
| `stm32h573.yaml` | 14 | 8 | 4 | 2 | – | – |
| `stm32u535.yaml` | 21 | 20 | – | – | – | 1 |
| `sxx8bs.yaml` | 5 | 4 | – | – | – | 1 |
| `tlv803e.yaml` | 17 | 16 | – | – | – | 1 |
| `tmux1119.yaml` | 10 | 9 | – | – | – | 1 |
| `tp4054.yaml` | 9 | 7 | – | 1 | – | 1 |
| `tps388c06-q1.yaml` | 21 | 20 | – | – | – | 1 |
| `tps54061.yaml` | 24 | 22 | 1 | – | – | 1 |
| `tps62a02a.yaml` | 7 | 6 | – | – | – | 1 |
| `tps783.yaml` | 6 | 5 | – | – | – | 1 |
| `tps7b81.yaml` | 7 | 6 | – | – | – | 1 |
| **Summe** | **509** | **441** | **20** | **9** | **5** | **34** |

Gründe, häufigste zuerst:

1. **Kopfquelle ohne Zitierschlüssel (33):** die Quelle des ganzen Factsheets ist Klartext
   (`{note: …}` bzw. `{type, reference}`), dazu drei „allgemeine Praxis“-Vermerke. Kein
   Fehler; der Klartext ließe sich durch `{cite: <Schlüssel>}` ersetzen.
2. **Nur Seite (20):** Fundstelle ohne Locator (ISO1540 6, AN5711/MB1677 8, STM32H573 4) —
   prüfbar ist nur, dass es die Seite gibt. Mit `table`/`section` nachrüsten, sobald jemand
   die Stellen ohnehin ansieht.
3. **Eine Seite daneben (19, gezählt als belegt):** meist steht die Überschrift auf der
   Vorseite und der Fakt auf der angegebenen (LT8440 „Current Shunt Loop“ 8×, „Operation“ 2×),
   selten ist die Seite um eins falsch (TP4054 „Thermal“ S. 6 → 7).
4. **Beschriftung nicht gefunden (6):**
   - SAML21 `oscillators[0]`: Tab. 46-44/46-45 auf S. 1067 — Tab. 46-44 ist „Digital Clock
     Characteristics“ auf S. 1066; vermutlich ist nur 46-45 gemeint.
   - STM32H573 LSE/HSE: Tab. 42/44 auf S. 157 bzw. 41/43 auf S. 156 — Tab. 41/42 stehen auf
     S. 153–155 (externer Takt), auf der angegebenen Seite nur 43/44. Seite gilt nur für
     eine der beiden Tabellen.
   - S25FL064L `required_parts[1]`: `table: CR2NV` ist ein Registername, keine Tabelle
     (Überschrift „Configuration Register 2 Non-volatile (CR2NV)“ S. 36); besser
     `section`.
   - CC2824 (2×): „Electrical Specification“ steht nicht als Text in der PDF (Tabelle als
     Grafik) — nur am Bild prüfbar.
5. **Dokument fehlt (5):** SRF0602/SRF0905 (je 2, PDF nicht im Cache) und das
   Referenz-Schaltbild AD-ETHERNETAPLDEVICE-SL PCB1 (LT8440) — nicht geladen, nur gemeldet.
6. **Überschrift nicht gefunden (2):** SIT1050 `section: Kennwerte` (deutsche Übersetzung,
   das Datenblatt ist chinesisch: als `table`/`figure` oder Originaltitel angeben), TP4054
   `section: R_PROG ↔ I_BAT` (Beschreibung einer Tabelle ohne Beschriftung).
7. **Seite fehlt (1):** `stm32_base_power.yaml` `mode_straps[0]`: AN5711 `page: 0`
   (Tab. 21/22/23 stehen auf S. 40/41/43).
8. **Ohne Seite (1):** MB1677 `ref: C95/C116` ohne Seite.

Nicht abgedeckt: **Pins** haben keine Fundstelle (A3), der Fall VDDCORE/VSW wäre hier also
nicht aufgefallen — das ist Teil A (E3/E4).

**Für E2** (Betrachter) ist die Schnittstelle `locate(pdf, src, page_offset, cache)` mit
`pdf = pymupdf.open(doclibrary.local_path(doc))` und `page_offset = doc["page_offset"]`;
Rechtecke in PDF-Punkten der Seite `page_index` (0-basiert), ohne Rotation. Offen: Bereich
bei Tabellen über zwei Seiten („continued“), Grafikbereich nur grob (Bilder/Zeichnungen
ohne große Lücke an der Beschriftung), `ref`/`equation` werden noch nicht gesucht (nur
Seite).

## Ergebnis E2 (2026-12-20)

Gebaut: Fundstelle anklicken → Datenblatt im internen Betrachter an der Stelle.

- `window_documents.show_source(src)` (Mixin des Hauptfensters): Dokument aus dem Katalog,
  PDF im Betrachter der zentralen Fläche (Schlüssel `lit:<cite>`, derselbe `pdf_panel` wie
  für Projekt-Dokumente), `citations.locate` auf der offenen PDF (Seiten-Cache je PDF),
  Seite zeigen, Rechtecke markieren; ein großer Bereich wird ganz eingepasst
  (`pdf_panel.REVEAL_MARGIN`). Statuszeile: `source_label` + `citations.describe(res)`
  („gefunden: Beschriftung und Tabelle; eine Seite daneben …“). Fehlt die PDF: Rückfrage
  mit Größe aus dem Katalog, Laden über `docfetch.fetch` (wie Navigator ▸ Herunterladen);
  ohne Online-Quelle eine Meldung mit dem erwarteten Ort.
- Aufrufer: Dock „Factsheet“ (Blatt-Icon mit Tooltip über `bibliography.source_label`,
  Doppelklick, Kontextmenü intern/extern, Untermenü bei mehreren Quellen), Befundliste
  („Quelle öffnen“ intern, „Im PDF-Programm öffnen“ extern), Rechnung
  (`calc_source` liefert als viertes die Fundstelle, `calchtml` legt sie als `data-cite`
  an, Brücke `open_source`), Bauteil-Kontextmenü „Dokumente“ (ganzes Dokument).
- `factsheet_facts`: jeder Fakt trägt `sources` (alle im Eintrag, auch tiefer; ohne eigene
  die des Blocks), Einträge der Pin-Übersicht tragen `pin`, Pin-Zeilen `sources` aus ihrem
  Eintrag in `pins:`. Bezeichnung eines Eintrags an EINER Stelle:
  `capabilities/schematic/factsheet_labels.py` (Dock und Quellen-Prüfer; keine Capability
  hängt von der anderen ab).
- Praxisprobe (offscreen, Katalog und Bibliothek des Benutzers): TPS54061 „Pin Functions“
  S. 3 → Rechteck (52, 255)–(560, 515) pt; SAML21 Tab. 51-1 S. 1123 → PDF-Seite 1122
  („eine Seite daneben“), Tab. 46-45 S. 1067 → (35, 71)–(577, 345); Demo-Projekt, U9
  (STM32G431): Doppelklick auf „Tab. 17 · S. 71“ → Seite 71, Tabelle markiert.

Offen:
- **Pins ohne Quelle** bis E4: die Spalte ist leer. Sobald die Fundstelle des Bondings
  steht (A3), kommt sie in `summarize` an die Pin-Zeile (`p["sources"]`) — entweder als
  `sources` am Pin-Eintrag (fließt heute schon durch) oder aus `bonding_sources[<Gehäuse>]`
  des bestellten Gehäuses (dann in `summarize` zusätzlich zum Eintrag einsetzen).
- Rechnung: geöffnet wird die erste Fundstelle einer Größe; mehrere stehen nur im Tooltip.
- Laden scheitert bei Herstellern, die nur Browser-Downloads zulassen — dann über den
  Literatur-Dialog laden (Browser-Engine).
- Tooltip „Zitat“ im Betrachter selbst fehlt (steht im Tooltip der Spalte und der Befundliste).

## Ergebnis E3 (2026-12-20)

Gebaut:

- `capabilities/literature/pin_tables.py` — Pin-Tabellen deterministisch lesen:
  `read(pdf, page_offset, pages)` → je Tabelle `{at: {table, page}, caption, pages,
  columns: [{number, name, pins: {Nummer: Name}}]}` plus `notes` (warum eine Tabelle nicht
  gelesen wurde). `find_tables()` nur auf Seiten mit Pin-Überschrift/-Kopf; Kopf über bis
  zu vier Zeilen, verbundene Zellen über ihre Lage (`merged_rows`: senkrecht = derselbe
  Pin mit zweitem Namen, „PG | OUT“; waagerecht über die Nummern = Lasche ohne Nummer);
  Nummern-Spalten über „Pin/No./Number/Ball“ oder als Gehäuse-Spalte daneben, Spalte mit
  der *Anzahl* Pins („NUM PINS“) ausgeschlossen; Nummern „2, 4“, „10–12“, „C3“, „9 (EP)“;
  nebeneinander wiederholte Spaltengruppen; Fortsetzung über Seiten (gleicher Kopf ohne neue
  Tabellennummer, „continued“, Kopf fehlt); Unterstrich-Zeilen („RF 2G4“ + „_“) und
  Fußnoten-Marken (kleinere Schrift: „IO16³“, „(1)“) entfernt; Beschriftung „Table 4-1“,
  „TABLE 2-1:“, „Table 3:“, Pin-Titel ohne Nummer, gedrehte ST-Seiten; chinesische Köpfe
  (引脚序号/引脚名称). CLI `pin_tables.py <pdf> [--offset N] [--pages 3-5]`.
- `app/pin_sources.py` — Abgleich je Factsheet und Gehäuse, Quellen-Leser austauschbar
  (`READERS`, je Art eine Funktion `(Context) → ([Quelle], [Vermerk])`): `read_cubemx`
  (db/mcu/<RefName>.xml, Dateiname gegen den Bestellschlüssel, Gehäuse über
  `part_pattern.bonding`), `read_datasheet` (Pin-Tabelle, Spalte ↔ Gehäuse über den Kopf:
  Werte des Bestellschlüssels „DBZ (R PINOUT)“, Gehäusefamilie/Pinzahl aus `specs`
  „SOT563-6“/„8 SO“, Bauteilname „SAML21E“/„—ISO1541“; sonst nach Inhalt, so markiert),
  `read_easyeda` (Puffer `part_pinouts`, nur gelesen, Pads über ihre Lage). Vergleich
  `compare_pins` mit `pinning.same_pin`, `function_aliases`, abgesetztem Index („V CC1“),
  Lasche „EP“ ↔ „Thermal Pad“/„9 (EP)“; Vertauschung als „VDDCORE und VSW vertauscht
  (Pin 27/29)“. CLI `pin_sources.py <factsheet.yaml> … | --all [--summary] [--only …]
  [--cubemx <db/mcu>]`, Exit 1 bei Widerspruch. 29 Factsheets in etwa 30 s.
- Tests `tests/test_pin_sources.py` (im Test erzeugte PDFs: Linien, zwei Gehäuse-Spalten,
  Fortsetzung auf Seite 2, Fußnote, verbundene Zelle; künstliche Factsheets, CubeMX-Datei).
- Skills `factsheet-anlegen` (Schritt 3/6, Nachprüfen) und `pins-uebernehmen`:
  `pin_sources.py` aufrufen, Widerspruch → nicht eintragen, User fragen;
  `docs/factsheet-schema.md` (Handlungsanweisung, Regel 1).

Lauf `pin_sources.py --all` (je Gehäuse; „ohne“ = ohne zweite Quelle). Factsheets wurden
**nicht** geändert (E4).

| Factsheet | Gehäuse | Quellen (Fundstelle) | gleich | Widerspruch | ohne |
|---|---|---|--:|--:|--:|
| `24aa64f.yaml` | P, SN, ST, MS, MNY, OT | Datenblatt Tab. 2-1, S. 5 (P nach Inhalt: „PDIP“ fehlt im Gehäuse-Katalog) | 45 | – | – |
| `ad7124-8.yaml` | – | keine lesbare Tabelle (1) | – | – | 33 |
| `adin1100.yaml` | – | keine lesbare Tabelle (1) | – | – | 41 |
| `at24c32.yaml` | – | keine (2) | – | – | 8 |
| `atsaml21e17b.yaml` | A, M | Tab. 7-1, S. 28–29 (nur Ports) | 50 | – | 15 (3) |
| `bgm220s.yaml` | – | Tab. 6.1, S. 26 + S. 27 (nach Inhalt) | 44 | – | – |
| `ch340x.yaml` | – | keine (4) | – | – | 10 |
| `ds3231m.yaml` | Z, (16 SO) | Pin Description, S. 7–8 | 24 | – | – |
| `esp32-wroom-32e.yaml` | – | Tab. 3, S. 11–12 | 38 | – | 1 (P_GND, Pin 39) |
| `ina226.yaml` | – | Tab. 4-1, S. 3 | 10 | – | – |
| `iso1540.yaml` | – | Tab. 5-1, S. 4 (Tab. 5-2 = ISO1541 ausgeschlossen) | 8 | – | – |
| `iso7021.yaml` | – | Tabelle ohne Beschriftung, S. 3 | 8 | – | – |
| `lan8710a.yaml` | – | Tab. 2.8, S. 17 | 32 | – | 1 (EP = VSS) |
| `lt8440.yaml` | – | Tab. 3, S. 7 | 9 | – | – |
| `mic2860.yaml` | – | Tab. 3-1, S. 8 | 6 | – | – |
| `ncp781.yaml` | – | Tab. 1, S. 3 | 7 | – | – |
| `s25fl064l.yaml` | N | keine (2) | – | – | 8 |
| `sit1050t.yaml` | – | 引脚定义, S. 2 | 8 | – | – |
| `stm32h573.yaml` | – (UFBGA169, Q) | CubeMX STM32H573AIIxQ; Tab. 15, S. 81–108 (nach Inhalt) | 169 | – | – |
| `stm32u535.yaml` | RT, RTQ | CubeMX STM32U535R·Tx/·TxQ; Tab. 26, S. 97–113 (nach Inhalt) | 128 | – | – |
| `sxx8bs.yaml` | – | keine (2) | – | – | 4 |
| `tlv803e.yaml` | DCK, DBZ, RDBZ, VDBZ, DPW | Tab. 6-1, S. 5 | 17 | – | – |
| `tmux1119.yaml` | – | Tab. 4-1, S. 2 | 6 | – | – |
| `tp4054.yaml` | – | Tabelle ohne Beschriftung, S. 3 | 5 | – | – |
| `tps388c06-q1.yaml` | – | Tab. 5-1, S. 5 (Spalte nach Inhalt) | 16 | 1 | – |
| `tps54061.yaml` | – | Pin Functions, S. 3 | 9 | – | – |
| `tps62a02a.yaml` | DRL, NDRL, PDDC | Tab. 5-1, S. 3 | 18 | – | – |
| `tps783.yaml` | – | Pin Functions, S. 3 | 5 | – | – |
| `tps7b81.yaml` | DGN, DRV | Pin Functions, S. 3 | 16 | – | – |
| **Summe** | | | **678** | **1** | **121** |

(1) ADI-Tabellen ohne Zeilenlinien: `find_tables` liefert je Block eine Zelle mit allen
Nummern untereinander, der Kopf steht außerhalb — Nummer ↔ Name nicht sicher zuzuordnen.
(2) Keine Pin-Tabelle mit Nummern: AT24C32 nur „Pin Name | Function“, S25FL064L nur
„Signal list“ (Tab. 2), SxX8BS gar keine; die Nummern stehen nur in Gehäusezeichnungen.
(3) Versorgung (VDDANA 9, GND 10/28, VDDCORE 27, VSW 29, VDDIN 30), RESET 26, beim QFN
(M) die Lasche: Tab. 7-1 führt nur Ports — erwartet, Quelle kommt mit E5 (ATDF).
(4) CH340: Spaltenköpfe „Pin No.“ ohne Tabellenlinien (S. 3), als Zellen nicht lesbar.

**Widerspruch (einer), gegengeprüft an den Zellen der Tabelle:**

- `tps388c06-q1.yaml`, Pin 17: Factsheet „ExP“, Datenblatt Tab. 5-1, S. 5: „GND“ (beide
  Namensspalten C06/C04), Beschreibung „Exposed power ground pad“. Kein Vertauschen, nur
  der Name: **das Datenblatt hat recht**; das Factsheet führt das Pad unter eigenem Namen
  (mit `require_same_net: [ExP, GND]`). E4: Namen angleichen oder Datenblatt-Name als
  Alias.

Während des Laufs gefundene Lesefehler des Werkzeugs (behoben, keine Factsheet-Fehler):
ESP32 Pin 27 „IO163“ = „IO16“ mit Fußnote ³ (jetzt über die Schriftgröße entfernt);
TPS62A02 Pin 6 „PG“ gegen „OUT“ der N-Variante — die Nummernzelle ist mit der Zeile „OUT“
verbunden (jetzt „PG | OUT“, beide richtig).

Nicht verfügbar: der Puffer der Online-Pinnings war leer (die Bauteil-DB war zur Zeit des
Laufs defekt und wurde ersetzt) — EasyEDA lieferte keine Quelle; der Leser meldet eine
unlesbare DB als Vermerk.

**Vorschlag für E4 (Fundstelle der Pins):** `bonding_sources` je Gehäuse, wie in A3
vorgeschlagen — `bonding_sources: {<Gehäuse>: [{cite, at: {table, page}}]}` (bei einem
Bonding für alle Gehäuse als Liste), dazu `sources` am Pin-Eintrag nur für Ausnahmen
(SAM L21: Ports aus Tab. 7-1, Versorgung aus der ATDF). Gründe: Eine Tabelle belegt das
Bonding eines ganzen Gehäuses — dieselbe Fundstelle an 30 Pins zu wiederholen verletzt
„eine Tatsache an einem Ort“; `pin_sources.py` kennt die Fundstelle je Gehäuse schon und
kann sie schreiben bzw. prüfen; `citations.py` findet „Tab. 7-1“ samt Tabelle. Kosten:
ein neuer Schlüssel (Schema §4, Wächter `tests/test_factsheet_facts.py`) und in
`factsheet_facts.summarize` die Fundstelle des bestellten Gehäuses an die Pin-Zeile
(`sources` am Pin-Eintrag geht vor). `sources` je Pin allein bräuchte keinen Code, wäre
aber 573-fach dieselbe Angabe.

## Ergebnis E4 (2026-12-20)

Gebaut:

- Factsheet-Feld **`bonding_sources`** (Schema §4): Fundstelle der Pin-Tabelle einmal
  neben `pins:` — Liste = alle Gehäuse, Zuordnung je Gehäuse nur bei verschiedenen Stellen;
  `sources` am Pin nur für Ausnahmen (ersetzt dann die des Bondings). Auswahl je Gehäuse
  an EINER Stelle: `part_pattern.bonding_sources(fs, key)`.
- Dock „Factsheet“: Pin-Zeilen tragen die Fundstelle (`factsheet_facts.summarize(…,
  package=)`, Gehäuse aus dem Bestellschlüssel über `window_factsheet._ordered_package`).
- `pin_sources.py`: Spalte „Fundstelle“ je Gehäuse — belegt (gelesene Tabelle = Fundstelle:
  Dokument, Seite im Bereich der Tabelle, Tabellen-/Abschnittsname) / andere Tabelle / fehlt
  (mit Vorschlag zum Eintragen) / nicht gelesen (keine Tabelle als Zellen lesbar).
- `citations.iter_sources` prüft `bonding_sources` mit; alle 30 Fundstellen des Bondings und
  alle 9 Pin-Fundstellen „belegt“ (S25FL064L Abb. 4: S. 9 statt 8 korrigiert).
- Skill `factsheet-anlegen` (Schritt 4/6) und Schema-Handlungsanweisung (Regel 1).

Lauf `pin_sources.py --all` jetzt mit dem Online-Pinning (EasyEDA, 45 Teile im Puffer):

| | vorher (E3, ohne EasyEDA) | mit EasyEDA, vor E4 | nachher |
|---|--:|--:|--:|
| bestätigt | 678 | 755 | 756 |
| Widerspruch | 1 | 5 | 4 (alle EasyEDA) |
| ohne zweite Quelle | 121 | 40 | 40 |
| Fundstelle belegt | – | – | 38 von 44 Gehäusen (6 „nicht gelesen“: keine Tabelle als Zellen lesbar) |

EasyEDA bestätigt neu u. a. AD7124-8 (30 von 33), ADIN1100 (40 von 41), SxX8BS (2 von 4).

**Widersprüche, gegengelesen an den Zellen der Tabelle:**

- `tps388c06-q1.yaml` Pin 17: Datenblatt Tab. 5-1, S. 5 „GND“ — **Factsheet angeglichen**:
  Pin 17 gehört zum Eintrag GND (`pin_numbers: ["6", "17"]`, wie TPS783 GND 2/4), Symbolname
  „ExP“ als `function_aliases`, Regel `require_same_net: [ExP, GND]` → `require_single_net:
  GND` (Kennung GND_ALL). Befunde unverändert, neu die Bestätigung „GND: alle 2 Pins (ExP, GND)
  auf GND“.
- `ad7124-8.yaml` Pin 12/13: EasyEDA „REFIN+/REFIN−“, Datenblatt Tab. 7, S. 15
  „REFIN1(+)/REFIN1(−)“ — **Factsheet richtig**, EasyEDA kürzt den Namen (kein Vertauschen).
- `atsaml21e17b.yaml` (QFN, M) Pin 27/29: EasyEDA „PA28“/„VDDCORE“ — **Factsheet richtig**
  (VDDCORE 27, VSW 29): Tab. 7-1 führt für den SAM L21E kein PA28; im Pinout-Bild Kap. 5.4
  (S. 25) steht VDDCORE über der 27 und VSW über der 29 (Lage der Wörter auf der Seite). Das
  EasyEDA-Symbol trägt das Pinout des SAM D21E.

**Ohne zweite Quelle** (40 Pins), Fundstelle eingetragen, aber nicht als Zellen prüfbar:

| Factsheet | Fundstelle | ohne zweite Quelle |
|---|---|--:|
| `ad7124-8.yaml` | Tab. 7, S. 15 (ADI ohne Zeilenlinien) | 1 (Lasche; EasyEDA bestätigt 30) |
| `adin1100.yaml` | Tab. 8, S. 10 (ADI ohne Zeilenlinien) | 1 (Lasche; EasyEDA bestätigt 40) |
| `at24c32.yaml` | Pin Configurations, S. 1 (Abbildung) | 8 |
| `atsaml21e17b.yaml` | Tab. 7-1, S. 28 (Ports); Versorgung, RESET: Kap. 5.4, S. 25 (Bild); Lasche: Kap. 51.2.2, S. 1123 | 7 (A) bzw. 1 (M, Lasche) |
| `ch340x.yaml` | 3 Package, S. 2 (Gehäusebild; Pin-Tabelle S. 3 ohne MSOP-10-Spalte) | 10 |
| `esp32-wroom-32e.yaml` | Tab. 3, S. 11; P_GND: Abb. 9, S. 39 | 1 |
| `lan8710a.yaml` | Tab. 2.8, S. 17; Lasche VSS: Tab. 2.7, S. 16 | 1 |
| `s25fl064l.yaml` | Abb. 3, S. 8 (USON) und Abb. 4, S. 9 (WSON) | 8 |
| `sxx8bs.yaml` | SOT-89, S. 10 (Gehäusezeichnung, JEDEC-Nummerierung) | 2 |

Offen für E5:
- SAM L21: Versorgung/RESET/Lasche aus der ATDF (Microchip-DFP, Freigabe Punkt 2).
- AT24C32, S25FL064L, CH340, SxX8BS haben keine Pin-Tabelle mit Nummern — zweite Quelle
  nur über Herstellerdateien (IBIS `[Pin]`, KiCad-Symbole) oder EasyEDA (dort noch nicht
  im Puffer).
- ADI-Tabellen ohne Zeilenlinien (AD7124-8, ADIN1100): Leser über Wortlage statt Linien.
- Der Puffer `part_pinouts` war im Lauf nur in der Sicherung der Bauteil-DB vom 20.12.,
  20:35 gefüllt (45 Pinnings); die aktive DB (Stand 16:11) hatte keine — gelesen wurde eine
  Kopie der Sicherung (`CIRCUITXAMINER_PARTS_DB`), die DB selbst nicht angefasst.

## Zur Freigabe

1. ~~Feld für die Fundstelle des Bondings (A3) — Name und Ort.~~ Freigegeben 2026-12-20
   (`bonding_sources`), umgesetzt in E4.
2. Download der Microchip-Packs (`.atpack`, je Familie einige MB) als Herstellerquelle.
3. ~~Interner Betrachter als Standard für Datenblätter, externer nur auf Wunsch (B1).~~
   Freigegeben 2026-12-20, umgesetzt in E2.
4. Reihenfolge der Etappen (Vorschlag: E1 → E2 → E3/E4 → E5).
