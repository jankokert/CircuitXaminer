# mcu_pin_multiplexing_check — Pin-Belegung gegen die Fähigkeiten des Datenblatts

Prüft, ob die Pin-Belegung einer MCU **überhaupt möglich und plausibel** ist — ohne
jede Konfigurationsdatei. Grundlage ist die I/O-Multiplexing-Tabelle des Datenblatts.
Das ist der Fall „wir haben die Herstellersoftware nicht": kein CubeMX, kein `.ioc`,
trotzdem prüfbar, weil das Silizium feste Grenzen hat.

## Abgrenzung zu `mcu_pin_mapping_check`

| | `mcu_pin_mapping_check` | `mcu_pin_multiplexing_check` |
|---|---|---|
| Frage | Stimmt der Plan mit einer **vorhandenen Konfiguration**? | Ist der Plan **siliziumseitig möglich**? |
| Quelle | `.ioc` o.ä. (`pinmap/`) — Pflicht | Datenblatt-Mux-Tabelle (`pinmux/`) — immer da |
| Befund | Diff zweier Dokumente (Netzname ≠ erwartet) | Verletzte Hardware-Fähigkeit, fehlende Ressource |
| ohne Konfig | läuft nicht | **das ist sein Fall** |

Gemeinsam ist beiden nur die Port-/Netz-Mechanik: `capabilities/checks/mcupins.py`
(Portnamen normalisieren, Symbol-Ports, Netze je Port, GND-/Kondensator-Sonderfälle).
Beide Checker importieren sie; Hersteller- und Kundenwissen bleibt außerhalb.

## Datenfluss

```
Datenblatt-PDF ──► Extraktor ──► knowledge/pinmux/<familie>.json ──► pinmux/ ──► Checker
 (Tab. 7-1 / 15)   (einmalig,      (versioniert, gegengelesen)      (Modell)   (+ L1)
                    pro Hersteller)
```

Datenblätter liegen in der Literatur-Bibliothek des Benutzers und werden **nicht
versioniert** (Katalog `knowledge/documents.yaml`, `docs/literatur-verwaltung-konzept.md`) —
versioniert ist nur das daraus extrahierte, kleine Wissen.

Zur **Prüfzeit wird nie ein PDF gelesen** — genau wie bei den IEC-Grenzwerttabellen.
Der Extraktor läuft selten (neues Datenblatt, neue Revision), sein Ergebnis wird
einmal gegengelesen und dann versioniert.

### Extraktoren (`capabilities/checks/pinmux/`)

```bat
REM Microchip/Atmel SAM — Tab. 7-1 „PORT Function Multiplexing" + 7-2 „Oscillator Pinout"
.venv\Scripts\python.exe capabilities\checks\pinmux\extract_microchip.py ^
    "input_dev\SAM_L21_Family_DataSheet_DS60001477C.pdf" ^
    knowledge\pinmux\saml21.json --family SAML21 --pages 28-31 --table 7-1 ^
    --part-pattern "ATSAML21" --part-pattern "SAML21"

REM ST — Tab. 15 „pin/ball definition"
.venv\Scripts\python.exe capabilities\checks\pinmux\extract_st.py ^
    "knowledge\datasheets\stm32h573ai.pdf" knowledge\pinmux\stm32h5.json ^
    --family STM32H5 --pages 81-108 --table 15 --part-pattern "STM32H5" ^
    --bonding "UFBGA169 SMPS" --bonding-out out\stm32h573_pins.yaml
```

`--bonding <Spalte>[=<Schlüssel>]` (ST) schreibt zusätzlich die Pinliste eines oder
mehrerer Gehäuse als Vorlage für das Factsheet — alle Pins samt Versorgung, Reset und
BOOT0; die Funktionstexte der Sonderpins kommen von Hand aus dem Datenblatt.

Ein neuer Hersteller = **ein neuer Extraktor** (eigenes „Tabellenprofil"), das Modell
und der Checker bleiben unverändert — dasselbe Muster wie die `pinmap/`-Adapter.

ST-Eigenheit: die Unterstriche der Signalnamen stehen als eigene Glyphenzeile unter
dem Text (`SAI1 CK1, SPI4 SCK,` + `_ _`). Der Extraktor repariert das: der k-te
Unterstrich gehört zum k-ten Leerzeichen, das nicht auf ein Komma folgt.

## Eine Datei je FAMILIE, nur Ports und ihre Funktionen

Das ist der Kern: Die Mux-Tabelle gilt für die ganze Familie und beschreibt, was die
**Firmware** an einem Port einstellen kann. Das **Bonding** — welcher Port auf welchem
Pin/Ball eines Gehäuses liegt, dazu Versorgung, Reset, BOOT0 — ist fest und steht wie bei
jedem IC im Factsheet (`pins[].pin_numbers`, `docs/factsheet-schema.md` §4); geprüft wird
es beim Gehäuse (`package_check`). Die Pin-Nummern-Spalten der Datenblatt-Tabelle
übernimmt die Familien-Datei deshalb nicht:

```jsonc
{
  "schema": "pinmux/1",
  "family": "SAML21", "vendor": "Microchip",
  "source":  {"datasheet": "…pdf", "table": "7-1", "pages": "28-31", "extracted": "2026-09-21"},
  "match":   {"part_patterns": ["ATSAML21", "SAML21"]},   // bindet den Schaltplan-Part
  "peripheral_kinds": {"ADC": "analog_in", "SERCOM": "serial", "GCLK": "clock", …},
  "pins":    {"PA06": {"supply": "VDDANA", "supply_notes": [],
                       "functions": [{"mux": "B", "group": "ADC",
                                      "peripheral": "ADC", "signal": "AIN[6]"}, …]}},
  "fixed_functions": [{"group": "XOSC", "signal": "XIN", "port": "PA14",
                       "supply": "VDDIO", "kind": "clock"}, …],
  "notes":   {"6": "On SAM L21E, VDDIO is electrically connected to the VDDANA domain …"}
}
```

- **`peripheral_kinds`** ist der Grund, warum im Checker kein Herstellerbegriff steht:
  was „analog" heißt, sagen die Daten (`ADC → analog_in`), nicht der Code.
- **`fixed_functions`** sind Pins außerhalb des Port-Mux (Oszillator, Debug,
  Supply-Controller). Bei ST gibt es dafür keine eigene Tabelle — dort werden
  `OSC_IN`/`OSC32_IN`… aus den Zusatzfunktionen abgeleitet.
- **`notes`** sind die Fußnoten der Tabelle. Sie tragen echtes Wissen (siehe unten).

Portnamen werden kanonisiert (`PA0` ≡ `PA00`), CAD- und Datenblatt-Schreibweise
müssen also nicht übereinstimmen.

## Erkennung der MCU

Über `match.part_patterns` gegen den L1-Part. Es braucht **keine** Deklaration im
`project.cix`. Override nur im Sonderfall: `instances.<ic>.pinmux: "saml21.json"`.
Das Gehäuse muss der Checker nicht kennen: er arbeitet über die Port-Namen des Symbols.

## Prüfungen

| # | Tag | Prüfung | Schwere |
|---|---|---|---|
| 1 | `<Port>` | Pin-Name des Symbols ist kein Port der Familie | WARNUNG |
| 2 | `TAKT` | Oszillator-Bauteil (`kind: OSC`) unvollständig an den Oszillator-Pins | WARNUNG |
| 2b | `TAKT` | nur der Eingang belegt = externe Taktquelle (Bypass) | HINWEIS |
| 2c | `TAKT` | Taktbauteil an einem Pin ohne Takt-Funktion | WARNUNG |
| 3 | `DEBUG` | Debug-Pins beschaltet | unvollständig → WARNUNG · gar nicht → HINWEIS |
| 4 | `VERSORGUNG` | Domäne der belegten Ports ↔ vorhandene Versorgungspins (+ Fußnote) | HINWEIS/WARNUNG |
| 5 | `<Port>` | analoges Netz an einem Pin ohne Analogfunktion | **FEHLER** |
| 5b | `BUS` / `<Port>` | Busleitung (Bus aus den Factsheets der Gegenstellen, `bus_interfaces.py`) an einem Port ohne diese Funktion, bzw. Leitungen über verschiedene Peripherien | **FEHLER** · passt → Bestätigung · Familie ohne `bus_signals` → keine Aussage |
| 6 | `FREI` | unbeschaltete Pins mit Analogfunktion | INFO, nur mit `EMIT_FREE_ANALOG` |
| 6b | `<Port>` | belegter Pin mit Referenz-Sonderfunktion (VREFA/VREFB) | HINWEIS |

**Was bewusst still bleibt:** Die Bestätigung „der Quarz sitzt an den richtigen Pins"
wird nicht gemeldet. Oszillator-Pins sind fest verdrahtete Sonderfunktionen — es gibt
keine Alternative, also auch nichts zu entscheiden; gemeldet wird nur, wenn etwas
davon abweicht. Dasselbe gilt für die Kern-Namen-Meldung des
[`mcu_pin_mapping_check`](mcu-pin-mapping-check.md) (`OSC32_IN`, `SWDIO` …): beide
bestätigten bisher dieselbe Sache doppelt. Beide liefern das jetzt als Bestätigung
(level OK, `<Projekt>_confirmations.json`) — für Prüfabdeckung und Nachweis, nicht als Befund.

Prüfung 4 ist mehr wert, als sie klingt: Auf dem SAM L21E weist die Tabelle die Ports
PA08…PA25 der Domäne `VDDIO` zu, das QFN32 hat aber keinen VDDIO-Pin. Der Checker
meldet das **mit der Fußnote im Klartext** — „VDDIO is electrically connected to the
VDDANA domain and supplied through VDDANA" — und damit den Umstand, dass der gesamte
I/O-Strom über die Analogversorgung läuft.

## Woher weiß der Checker, dass ein Netz analog ist?

Nicht vom Netznamen — das wäre implizites Wissen. Sondern vom **Gegenstück**: Ein
Netz ist analog, weil sein anderes Ende es ist. Quelle ist die Signalart in der
Pin-Liste (`pins[].signal`) des Bauteils am anderen Ende; die Pin-Namen des Symbols
sind der Datenblatt-Name und seine `function_aliases`:

```yaml
# knowledge/factsheets/<adc>.yaml
pins:
  - {name: "REFIN1+", pin_type: "I", signal: "analog_ref", function: "Referenz 1 plus"}
  - {name: "AIN0", pin_type: "B", signal: "analog", function: "Analogeingang"}
function_aliases:
  "REFIN1+": ["REFIN1(+)"]
```

Gibt es kein Factsheet am Gegenstück, bleibt das Netz **unklassifiziert und der
Checker sagt dazu nichts** (graceful degradation). Mit `EMIT_UNKNOWN_CLASS` lässt
sich sichtbar machen, wo Wissen fehlt.

> Pin-Namen aus dem CAD sind teils kodiert (Pulsonix: `REFIN1_43_` = `REFIN1+`,
> `RESET_92_` = `RESET\`). Im Factsheet steht, was das **Symbol** trägt.

Für Busse gilt dasselbe Prinzip: welcher Port eine Busleitung führen *kann*, steht als
`bus_signals` in der Familien-Datei (STM32H5: `I2C\d+/I2C\d+_SCL`, `SPI\d+/SPI\d+_MOSI`,
`OCTOSPI\d+/OCTOSPI\d+_IO0` …). Alle Leitungen müssen über **eine** Peripherie laufen.
Wo die Peripherie die Pads umschalten kann, nennt `bus_pinouts` die zulässigen
Kombinationen — beim SAML21 die DOPO-Tabelle der SERCOM-SPI (DS60001477C S. 560: MOSI/SCK
auf PAD 0/1, 2/3, 3/1 oder 0/3, MISO auf einem der übrigen Pads). Ein SPI-CS steht bewusst
nicht in `bus_signals` (Software-NSS: jeder GPIO); beim OCTOSPI dagegen schon (NCS führt die
Peripherie selbst). Der SAML21 hat keinen I²C-Eintrag — SERCOM-I²C geht nur an einem Teil
der SERCOM-Pins (Abschnitt 7.2.4, nicht in der Mux-Tabelle), ein PAD[1] allein bewiese nichts.

## Compile-Schalter

Alle in `app/options.py` verzeichnet: `CHECK_ANALOG_REF`, `EMIT_FREE_ANALOG` (freie Analog-Pins auflisten — Planungssicht,
im täglichen Check Rauschen), `EMIT_UNKNOWN_CLASS`.

## Ausbau (offen)

- **Peripherie-Regeln + Konflikt-Löser (Phase 2).** Die Mux-Tabelle ist zugleich der
  Lösungsraum: Netze zu Interface-Gruppen bündeln und prüfen, ob es überhaupt eine
  legale Peripherie-Zuordnung gibt. Beispiel Board A: PA04/PA05 (UART) können nur
  `SERCOM0/PAD[0..1]`, PA08–PA11 (SPI) `SERCOM0` **oder** `SERCOM2` — auflösbar ist
  nur SPI=SERCOM2 + UART=SERCOM0. Dafür braucht es je Familie einen kleinen
  Regelsatz (`peripheral_rules`: SPI → SCK immer PAD[1], SS PAD[2], DO PAD[0]/[3];
  I2C nur bestimmte Pads; UART über TXPO/RXPO) sowie bei ST die **AF-Nummern**
  aus Tabelle 16 (heute nicht extrahiert — Tab. 15 nennt nur die Namen).
- **`pin_intent`-Adapter (Phase 3).** Ein `pinmap`-Adapter, der einen Block
  `instances.<ic>.pin_intent:` aus `project.cix` als `McuPinConfig` liefert. Damit
  läuft der bestehende `mcu_pin_mapping_check` auch ohne Herstellerwerkzeug.
- **Wizard „Pinning ableiten" (Phase 3).** Navigator ▸ MCU: Pin | Netz | mögliche
  Funktionen | Vorschlag; der Nutzer bestätigt zeilenweise, erst dann wird
  `pin_intent` geschrieben. Nie automatisch — der Design-Intent bleibt menschliche
  Entscheidung (gleiches Prinzip wie `config_pin_check`).
- **Festfunktion ↔ Factsheet koppeln.** Das Datenblatt verlangt z.B. einen Pull-up an
  SWCLK; SWCLK ist aber ein Port-Pin und über den Factsheet-Funktionsnamen heute
  nicht adressierbar. Die `fixed_functions` wären die Brücke.
