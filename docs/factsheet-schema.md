# CircuitXaminer – Factsheet-Schema (Bauteil-Steckbrief-Vorlage)

## Bezug zu bestehenden Standards

Kein existierender Standard deckt das ab, was hier gebraucht wird. IEC 61360/IPC-2501 (Component Data Dictionary, in ECAD-Bibliotheken verbreitet) liefert nur statische parametrische Kennwerte. Das KiCad-nahe Community-Format "electronic-package-descriptor" definiert ein brauchbares Pin-Typ-Vokabular (PWR, GND, DNC, I, O, B, OCOL, OEMT, O3, ICLK, OCLK …) plus funktionale Pin-Gruppen – das wird hier als Basis für das Feld `pin_type` übernommen. Beide Standards kennen aber keine Betriebsmodi, keine Freiheitsgrade/Kritikalität und keine Formelsektion – das ist der eigentliche Mehrwert dieses Schemas.

## Grundprinzip: Modi zuerst, dann Pins, dann Kritikalität

Die zentrale Erkenntnis aus der Diskussion: Ein Datenblatt beschreibt alle Betriebsmodi gleichzeitig, ein realer Schaltplan entscheidet sich für einen. Deshalb werden Modi als eigener Abschnitt VOR der Pin-Liste definiert, und jeder Pin-Eintrag referenziert, in welchem Modus er gilt. Zusätzlich bekommt jeder Wert/jede Beschaltungsvorgabe ein explizites Kritikalitäts-Feld – das ist der Mechanismus, der die "menschliche Erfahrung" (wo sind Kompromisse erlaubt, wo nicht) strukturell abbildbar macht.

## Kritikalitäts-Enum (zentrales Konzept, gilt für jeden Wert im Schema)

- **FIX** – exakter Wert/exaktes Bauteil laut Datenblatt gefordert, keine Abweichung zulässig (Beispiel: ein spezifischer Bootstrap-Kondensator mit X7R/50V)
- **RANGE** – Bereich mit Minimum/Maximum, ein Empfehlungswert als Default (Beispiel: I2C-Pullup 2,2–10 kΩ, Empfehlung 4,7 kΩ)
- **FLEXIBEL** – mehrere gleichwertige Optionen, Serie/Rundung unkritisch (Beispiel: Reset-Pullup, jeder Wert 1–100 kΩ funktioniert, E24 statt E96 völlig ausreichend)

Jeder Eintrag mit diesem Feld sollte zusätzlich eine kurze Begründung/Quelle tragen (Datenblatt-Seite, App Note, oder "gelernt aus Beispiel X").

## Schema-Abschnitte

### 1. Kopfdaten
```yaml
part_number: ""           # Bestellschlüssel der Familie als Muster (siehe unten)
part_options: {}          # Definition jeder <option> aus part_number
manufacturer: ""
category: ""              # z.B. "Buck-Regler", "I2C-IO-Expander", "RS485-Transceiver"
datasheet: ""             # Zitierschlüssel des Datenblatts in knowledge/documents.yaml
                          # (Revision, Datum, Bezugsquelle und Prüfsumme stehen dort)
short_description: ""     # 1-3 Sätze, was der Chip macht
factsheet_status: ""      # z.B. "KI-recherchiert, ungeprüft" / "human-reviewed"
scope: ""                 # was das Factsheet abdeckt und was bewusst nicht
family: ""                # gemeinsame Basis mehrerer Familien (z.B. STM32-Versorgung),
                          # von anderen Factsheets per `extends` eingebunden
```
Ein Factsheet beschreibt eine **Teilefamilie**. Ihr Bestellschlüssel (Hersteller-Teilenummer) steht in `part_number` als Muster, abgeschrieben aus der „Ordering Information“/„Device Nomenclature“ des Datenblatts:

```yaml
part_number: "TPS388C0<channels><code>[RTE][R][-Q1]"
part_options:
  channels:
    meaning: "Anzahl der Spannungs-Monitorkanäle"
    values:                       # Wert -> Bedeutung (abschließend)
      "6": "6 Kanäle (MON2 … MON7)"
      "4": "4 Kanäle; Pin 2/11 Remote-Sense statt MON6/MON7"
    sources: [{cite: TPS388C0_datasheet, at: {figure: "4-1", page: 3}}]
  code:
    meaning: "Ordering-Code: OTP-Schwellen"
    pattern: "[0-9]{3}"           # Codes mit vielen Werten: Regex; values = die bekannten
    values: {"001": "Schwellensatz 001 (Tab. 9-1)"}
```

- **Literal** muss so dastehen; Groß/klein und Trennzeichen (`- _ / # .`) zählen nicht.
- **`<name>`** ist eine Option. Jede braucht einen Eintrag in `part_options` mit `values` (und/oder `pattern`), Bedeutung und Belegstelle — „xxx“ ist nie „alles“, sondern eine definierte Wahl. Diese Liste ist auch die Grundlage der möglichen Konfigurationen.
- **`[…]`** ist optional und verschachtelbar (`[#[<packing>]<material>]`). Alternativen gibt es nur über Optionen, nie als `|` in der Zeile.
- Auch Verpackung, Umweltkennung und Qualifikation sind Optionen (nicht Literal), damit Assistent und Eigenschaften-Panel sie erklären.

**Feste Optionsnamen.** Was es bei vielen Bauteilen gibt, heißt überall gleich, damit spätere Prüfschritte die Optionen ohne Sonderfall je Factsheet lesen:

| Name | Bedeutung | Beispiele |
|---|---|---|
| `package` | Gehäuse | TI `DCK`, ADI `CP`, LT `S8E`, ST `I` |
| `packing` | Verpackung (Rolle, Tube, Tray) | TI `R`/`T`, ADI `RL7`, LT `TR`, ST `TR` |
| `material` | Umwelt-/Lieferkennung (RoHS, bleifrei, halogenfrei) | ADI `Z`, LT `PBF`, TI `G4` |
| `qual` | Qualifikation (AEC-Q100 …) | TI `Q1`, ADI `W` |
| `temp` | Temperaturbereich | ST `3`, ADI `B`/`C` (ADIN1100), LT `R` |
| `grade` | Güteklasse, Bedeutung je Bauteil (nicht nur Temperatur) | ADI `B`/`BB` (AD7124-8) |
| `pins` | Pinzahl | ST `A` = 169 Balls |
| `flash` | Flash-Größe | ST `I` = 2 MByte, Microchip `17` |
| `pinout` | Pinout-Variante bei gleichem Gehäuse | TI `R`/`V` (TLV803E), ST `Q` |
| `revision` | Device-Variante/Freigabestand | Microchip `B` |

Bauteilspezifische Optionen (`channels`, `threshold`, `delay`, `code`, `sub` …) heißen frei.

**Herstellerwissen** (`knowledge/manufacturers/<hersteller>.yaml`: `ti`, `adi`, `linear`, `st`, `microchip`): Codes, die ein Hersteller über viele Bauteile gleich verwendet, stehen dort EINMAL mit Bedeutung und Beleg. Eine Option holt sie:

```yaml
part_options:
  package:
    values_from: ti.package     # Datei ti.yaml, Option package
    only: ["DCK", "DBV"]        # nur diese gibt es bei diesem Bauteil (ohne: alle)
    values: {"DCK": "SC70-6"}   # bauteilgenau ergänzen/ersetzen (Pinzahl, Stückzahl)
  material:
    values_from: ti.material
```

**Gehäuse-Kennwerte** je Code (`specs`, für `package_check`): `{family, pins, body, ep}` —
Familie aus dem Gehäuse-Katalog `knowledge/standards/packages.yaml` (SOT23, SC70, SOT89, SOT223, SOIC, MSOP, TSSOP, SSOP, QFP, QFN, DFN, NOLEAD = QFN
oder DFN unbestimmt, BGA …), Pinzahl ohne Exposed Pad, Körpergröße `"5x5"` in mm, Exposed Pad
`true/false`. Sie stehen an jeder Option, deren Wert etwas über das Gehäuse sagt (ST: `pins`
liefert die Pinzahl, `package` die Familie), und werden über die erkannten Werte
zusammengeführt (`part_pattern.value_specs` → `packages.from_specs`):

```yaml
  package:
    values_from: ti.package
    specs: {"DCK": {pins: 6}}   # ergänzt ti.yaml (DCK: family SC70)
```

Bedeutung, Muster und Quellen kommen aus der Herstellerdatei, eigene Angaben gehen vor (`part_pattern.resolve_options`, aufgelöst beim Einlesen in `project_probe.factsheet_index`). Ein Verweis auf eine fehlende Datei/Option oder ein `only`-Wert, den weder die Herstellerdatei noch `values` kennt, ist ein Fehler (Test `test_alle_factsheets_haben_gueltiges_muster`). Die Herstellerdatei enthält nur belegte Werte und wächst mit den Factsheets; Bedeutungen, die je Bauteil verschieden sind (ADI-Grade, LT-Temperaturklasse, Rollen-Stückzahl, Pinzahl eines TI-Gehäuses), bleiben im Factsheet.
- Ändert eine Option die Beschaltung grundlegend (anderes Pinout), gehört sie nicht in diese Familie: dann steht der gemeinsame Teil fest im Muster (Beispiel STM32H5: nur das SMPS-Pinout `Q`).

Abgleich (`capabilities/checks/part_pattern.py`): am **Anfang** verankert gegen die volle MPN aus der Bauteil-DB, dann den Kunden-`mpn_override`, dann das erste Token des Library-Namens. Endet der Kandidat vor dem Muster (Library `TPS388C06001`), bleiben die übrigen Optionen **offen**; der feste Anfang bis zur ersten Option muss vollständig dastehen. Erkannte und mögliche Optionen zeigen der Assistent (Erkennung) und das Eigenschaften-Panel; Prüfschritte werten sie noch nicht aus. Jeder Prüflauf legt für passende Bauteile ohne Instanz die Instanz selbst an (`check_project.find_new_instances`, Schalter `AUTO_INSTANCES`) und meldet das kurz; beim Öffnen stößt ein solcher Fund den Lauf an. Für Anzeige in Markdown/HTML liefert `part_pattern.display()` den Kurznamen (`TPS388C0{channels}{code}`). `factsheet_status` **muss bis in den Report durchschlagen**: Ein Vervollständigungsvorschlag auf Basis eines ungeprüften KI-Factsheets ist im Output sichtbar als solcher zu markieren.

### 2. Betriebsmodi (VOR der Pin-Liste)
Jeder Modus, der die Beschaltung beeinflusst (Kommunikationsprotokoll, Sync/Async, Continuous/Discontinuous, Spannungsoptionen, Package-Varianten).
```yaml
modes:
  - mode_id: "COMM_INTERFACE"
    description: "Wahl zwischen I2C und SPI"
    selection_mechanism: "Pin-Strapping am MODE-Pin (siehe Pin-Liste)"
    options: ["I2C", "SPI"]
  - mode_id: "RECTIFICATION"
    description: "Synchron- vs. Asynchron-Gleichrichtung"
    selection_mechanism: "Package-/Ordercode-Variante"
    options: ["SYNC", "ASYNC"]
  - mode_id: "IO_MODE"
    mode_type: "spi_io"               # allgemeiner Typ (capabilities/checks/mode_types.py)
    options: ["SPI", "DUAL-SPI", "QUAD-SPI"]   # optional: Teilmenge, die das Teil kann
```

**Allgemeine Modus-Typen (`mode_type`).** Was kein Bauteil-Eigenheit ist, sondern ein
allgemeiner Begriff, steht EINMAL zentral in `mode_types.MODE_TYPES` und wird nur
referenziert — Werte, Anzeigename und Beschreibung kommen von dort (Hardware-Sicht:
gleiche Verdrahtung = ein Wert). Heute: `spi_io` = SPI-Datenbreite `SPI` · `DUAL-SPI` ·
`QUAD-SPI` (auch QPI) · `OCTO-SPI`; `led_wiring` = LED-Beschaltung `NONE` · `TO_GND` ·
`TO_SUPPLY` · `TRANSISTOR` · `TO_HOST` · `OFF_BOARD` (Abschnitt 6k). Eigene `options` müssen Werte des Typs sein.

**Funktionstabelle (`truth_table:`)** — wie die „Truth Table“ des Datenblatts: Pegel eines
Steuer-Pins → geschaltete Verbindungen (Multiplexer, Schalter).
```yaml
truth_table:
  control_pin: "SEL"
  rows:
    - {SEL: 0, connected: "S1 ↔ D", open: "S2 (HI-Z)"}
    - {SEL: 1, connected: "S2 ↔ D", open: "S1 (HI-Z)"}
```

### 3. Pflicht-Beschaltung der Pins (`power_topology.required_parts`) — Checker `pin_circuit_check`
EIN Format für jedes Bauteil, das an einem Pin hängen muss: Entkopplung/Bulk, Pull-up,
RC am Reset, Ex-Vorwiderstand. Gesucht wird blattübergreifend; das Urteil ist
„vorhanden und richtig angeschlossen“ (Bestätigung), „Wert außerhalb“, „falsches
Zielnetz“ oder „nicht vorhanden“.
```yaml
power_topology:
  applies_in_mode: "ALL"
  required_parts:
    - id: "vcap_bulk"               # eindeutig; Merge-Schlüssel bei `extends`
      on_pin: "VCAP"                # Pin-FUNKTION (function_aliases gelten)
      kind: "C"                     # R | C | L
      value_display: "4.7uF"
      value_si: 4.7e-6              # Bereich: tol bzw. value_si_min/max (s. unten)
      to_net: "GND"                 # Zielnetz als Funktion/Rail; "any" = nur Existenz + Wert
      per: "net"                    # net = einmal je Netz | pin = je Pin der Funktion
      count_min: 1
      criticality: "FIX"
      requirement: "…"              # optional: Klartext, wird bei „fehlt“ mitgemeldet
      when_mode: {POWER_ARCHITECTURE: "SMPS"}   # optional (auch unless_mode)
      justification: "Datenblatt S. 12 …"
      sources: [...]
```
Bus-Pull-ups gehören in `bus_interfaces` (6h), Kodierwiderstände in `value_straps` (6e).

**Betriebsbereich der Versorgung** (`power_topology.supply_ranges`) — Checker
`pin_range_check`: dasselbe Format wie `pin_voltage_ranges` (6f), aber für die
Versorgungs-Pins; die anliegende Spannung kommt aus der Spannungsebene des Netzes.
Bypass-Empfehlungen sind `required_parts`, Hinweise zum Hochlauf (UVLO, Sequencing)
stehen in der Begründung.
```yaml
power_topology:
  supply_ranges:
    - pins: ["VDD"]
      min_v: 2.6
      max_v: 5.5
      criticality: "FIX"
      justification: "Tab. 6.3: VDD 2,6 … 5,5 V; UVLO steigend 2,67 … 2,81 V."
```

#### Wert-Toleranz (Bauteilwerte relativ erfassen)
Datenblätter nennen meist einen **konkreten** Wert; oft funktionieren aber
andere. Deshalb speichert das Factsheet den **Nominal-/Literaturwert** (`value_si`)
und leitet den akzeptierten Bereich **relativ** ab (`checklib.val_match`):

```yaml
value_si: 0.68e-6          # Nominal = Datenblatt-Wert (immer erhalten; Anzeige/HDD)
tol: {down: 1.3, up: 8}    # relative FAKTOREN, asymmetrisch: min=value/down, max=value*up
# tol: 1.25                # Skalar = symmetrisch (beide Seiten /*1.25)
value_si_min: 1000.0       # optional: HARTE absolute Grenzen (klemmen zusätzlich)
value_si_max: 5.0e-6       #   z.B. ein im Datenblatt genannter Max-Cap-Wert
```

Ohne `tol`/Grenzen gilt der Default-Faktor **1.3** (E-Reihe + Bauteiltoleranz).
Praktisch gibt es nur **zwei Klassen** (Elektronikentwickler-Sicht):

| Klasse | Beispiele | `tol` | Logik |
|---|---|---|---|
| **Bypass** | Entkopplung, LDO-Ausgang, Bulk/Reservoir | `{down: 1.3, up: 3}` | Wert unkritisch; weniger knapp (E-Reihe), mehr nur mäßig — LDO ab ~5µF ggf. instabil |
| **Compensation** | DC/DC-FB-Netzwerk, Quarz-Last-Caps | `{down: 1.25, up: 1.25}` | muss eng stimmen (z.B. 12pF; 10/15pF ausnahmsweise) |

Toleranz nur dort setzen, wo sie gebraucht wird (nicht flächendeckend); ohne `tol`
greift der Default 1.3. `value_display` bleibt der Nominalwert (im Report angezeigt);
der Bereich dient nur dem Abgleich.

### 4. Pins: Die und Bonding (`pins:`)

**Reihenfolge in der Datei** (wie ein Datenblatt): Kopfdaten (Kurzbeschreibung) →
Bestellschlüssel (`part_number`, `part_options`) → **Pins** → Betriebsmodi → Themen:
Versorgung (`power_topology`), Schnittstellen (`interfaces`, `bus_interfaces`), Signale
und Analog (`pin_voltage_ranges`, `analog_config`, Straps, Oszillatoren …) → Erfahrung →
Quellen.

**Die und Gehäuse.** Ein Factsheet beschreibt das **Die**, den eigentlichen Chip: welche
Anschlüsse er hat und was sie tun. Das Gehäuse verbindet sie über das **Bonding** mit
seinen Pins, je Gehäuse anders. Die Pin-Liste deckt beides ab:

- `name`, `pin_type`, `signal`, `function` gehören zum Die und gelten in jedem Gehäuse.
- `pin_numbers` ist das Bonding: bei einem Gehäuse eine Liste, bei mehreren eine
  Zuordnung Gehäusecode → Liste. Die Codes sind die Werte von `part_options.package`;
  so wählt der Bestellschlüssel im Schaltplan das Bonding. Bestimmt eine weitere
  Option das Bonding mit, ist der Schlüssel die Folge ihrer Werte wie in der
  Bestellnummer (TLV803E…**R**DBZ → `RDBZ`). Ohne Datenblatt bleibt `pin_numbers` weg.
- Pins ohne Funktion gibt es nur im Gehäuse: `pin_type: "NC"` (ohne Verbindung, darf
  beliebig beschaltet werden) bzw. `"DNC"` (nicht anschließen). Sie stehen als eigener
  Eintrag mit ihren Nummern; ein Die-Anschluss, den ein Gehäuse nicht herausführt,
  fehlt in dessen `pin_numbers`.
- Das Exposed Pad hat die Nummer `EP`. Ist es laut Datenblatt Teil eines Anschlusses
  (LT8440: „Pin 9 (EP) is RTN“), steht `EP` in dessen Nummern; ist es ein eigenes Pad,
  ist es ein eigener Eintrag, und womit es zu verbinden ist, sagt `connectivity_rules`.
  Eine Kühllasche heißt `TAB` und steht in den Nummern des Anschlusses, an dem sie hängt.
- Gehäusewissen, das nicht am Bauteil hängt (Geometrie, Standardnamen, Herstellercodes
  wie TI „DBV“ = SOT-23), steht in `knowledge/standards/packages.yaml` bzw.
  `knowledge/manufacturers/`, nicht im Factsheet.

Die Pin-Liste trägt nur, was zum Pin selbst gehört. **Werte stehen nicht hier**, sondern
im Thema, zu dem sie gehören: der Betriebsbereich einer Versorgung in
`power_topology.supply_ranges`, das Arbeitsfenster eines Signal-Pins in
`pin_voltage_ranges`, eine Schwelle (EN/UVLO) in `analog_config`, ein Pull-up in
`required_parts` bzw. `bus_interfaces`.

```yaml
pins:
  - {name: "VIN", pin_type: "PWR", function: "Eingangsspannung", pin_numbers: ["2"]}
  - {name: "VSENSE", pin_type: "I", signal: "analog",
     function: "Rückkopplung des Fehlerverstärkers", pin_numbers: ["5"]}
  - {name: "GND", pin_type: "GND", function: "Masse", pin_numbers: ["4"]}
  - {name: "PAD", pin_type: "GND", function: "Exposed Pad, mit GND verbinden", pin_numbers: ["EP"]}
```

Mehrere Gehäuse mit anderem Bonding (Codes aus `part_options.package`):

```yaml
pins:
  - {name: "G", pin_type: "I", signal: "analog", function: "Gate",
     pin_numbers: {E: ["2"], B: ["3"]}}
  - {name: "NC", pin_type: "NC", function: "ohne Verbindung", pin_numbers: {B: ["4"]}}
```

**Fundstelle des Bondings (`bonding_sources`).** Eine Pin-Tabelle belegt das Bonding
eines ganzen Gehäuses — deshalb steht die Fundstelle einmal neben `pins:`, nicht an jedem
Pin. Eine Liste gilt für jedes Gehäuse (auch, wenn eine Tabelle mehrere Gehäuse-Spalten
hat); eine Zuordnung Gehäusecode → Liste nur, wenn die Gehäuse aus verschiedenen Stellen
kommen. Form wie `sources` (§7). `sources` am einzelnen Pin nur für Ausnahmen — ein Pin,
den die Tabelle nicht führt (Versorgung, Exposed Pad aus einer Abbildung oder einem
anderen Kapitel); er ersetzt dann die Fundstelle des Bondings. Das Dock „Factsheet“ zeigt
je Pin die eigene Fundstelle, sonst die des bestellten Gehäuses; `app/pin_sources.py`
prüft, ob die gelesene Pin-Tabelle zur Fundstelle passt, `capabilities/literature/citations.py`,
ob sie im PDF steht.

```yaml
bonding_sources:                     # alle Gehäuse: Ports aus Tab. 7-1
  - {cite: SAML21_datasheet, at: {table: "7-1", page: 28}}
pins:
  - {name: "PA00", pin_type: "B", function: "Port", pin_numbers: ["1"]}
  - {name: "VDDCORE", pin_type: "OPWR", function: "Kernspannung", pin_numbers: ["27"],
     sources: [{cite: SAML21_datasheet, at: {section: "5.4", page: 25}}]}   # nicht in Tab. 7-1
```

Je Gehäuse verschieden:

```yaml
bonding_sources:
  DBZ: [{cite: X_datasheet, at: {table: "6-1", page: 5}}]
  DPW: [{cite: X_datasheet, at: {figure: "6-3", page: 6}}]
```

`pin_type` nach dem Vokabular des electronic-package-descriptor: PWR, GND, NC, DNC, I, O,
B, ICLK, OCLK, O3, OCOL, OEMT, OPWR, CONFIG. `signal` (analog | analog_ref | digital, nur
Signal-Pins) sagt, welche Art Leitung an den Pin gehört; am Gegenstück eines MCU-Ports
wird daraus `analog_in` bzw. `analog_out`.

**Mikrocontroller** führen Pins und Bonding wie jedes IC im Factsheet — alle Pins des
Gehäuses, auch Versorgung, Reset und BOOT. Die Mux-Tabelle `knowledge/pinmux/<familie>.json`
beschreibt nur, welche Funktionen die Firmware an einem Port wählen kann (je Port, ohne
Pin-Nummern). Port-Pins heißen im Factsheet wie im Datenblatt (`PA00`, `PC14-OSC32_IN`);
der ST-Extraktor liefert die Pinliste eines Gehäuses als Vorlage (`extract_st.py --bonding`).

**Quelle der Pin-Daten** ist das Datenblatt. Online-Pinnings (EasyEDA, in der Bauteil-DB
`part_pinouts`) sind nur ein Zwischenspeicher: sie werden wie ein Datenblatt ausgewertet
und ins Factsheet übernommen (Skill `pins-uebernehmen`, `app/pinout_fetch.py --show`),
danach als geprüft vermerkt (`--reviewed`, Prüfsumme des Stands); geprüft wird immer gegen
das Factsheet. Das Bonding des bestellten Gehäuses wählt `part_pattern.bonding` über den
Bestellschlüssel.

### 5. Analoge Konfiguration (`analog_config:`) — Checker `analog_config_check`
Ein externes Passiv stellt über eine Datenblatt-Beziehung einen stufenlosen Parameter ein
(R_T → Schaltfrequenz, PROG-Widerstand → Ladestrom). Gerechnet wird in einer Rechenvorlage
(`capabilities/calc/calctemplates/`, siehe [rechnungen-konzept.md](rechnungen-konzept.md));
das Factsheet sagt nur, welche Vorlage, welches Passiv an welchem Pin und welche
gerätespezifischen Datenblattwerte. Der Checker findet das Passiv und bindet die Rechnung
`<vorlage>@<IC>`; das Soll (z. B. `f_SW,soll`) ist eine Annahme der Rechnung in
`project.cix` `calculations:`.
```yaml
analog_config:
  - calc: "rt_freq_powerlaw"           # Vorlage: R_T = A · (f_0/f_SW)^b
    component: {kind: "R", pin: "RT", to: "GND", role: "R_T"}   # role = Rolle der Vorlage
    given:                             # Größen der Vorlage vom Typ given (Datenblatt)
      A: "71657 kΩ"                    # Text mit Einheit oder Zahl in der Einheit der Größe
      b: 1.039
      f_0: "1 kHz"
      "f_SW,min": "50 kHz"
      "f_SW,max": "1100 kHz"
    sources: [{cite: "TPS54061_datasheet", at: {equation: 5, page: 13}}]
```
**Je Wert genau ein Nachweis:** `sources` am Eintrag ist die Fundstelle aller Werte ohne
eigene (eine Quelle genügt). Steht ein Wert woanders, trägt er sie selbst als
`{value: …, sources: [{cite, at}]}`; `sources: []` = bewusst ohne Fundstelle (Platzhalter
wie eine fehlende Untergrenze). Unter `given` nur Werte, die wörtlich im Datenblatt stehen —
nie eine ausgerechnete Konstante. Die Rechnung zeigt je Wert die eine Fundstelle, ein
Klick öffnet das Datenblatt an der Stelle.
```yaml
    given:
      V_PROG: {value: "1.27 V", sources: [{cite: MIC2860_datasheet, at: {table: "3-1", page: 8}}]}
      "R_PROG,ref": "9.53 kΩ"          # ohne eigene: Fundstelle des Eintrags (Tab. 4-1)
      "I_OUT,ref": "30.2 mA"
    sources: [{cite: MIC2860_datasheet, at: {table: "4-1", page: 9}}]
```
Kein bzw. mehr als ein Passiv am Pin → WARNUNG ohne Rechnung. Ein Wert unter `given`, den die
Vorlage nicht als Datenblatt-Größe kennt, → WARNUNG. Liegt das Passiv zwischen zwei Pins
desselben ICs (Shunt zwischen IN+ und IN−, Vorlage `shunt_fullscale`), steht als Gegenbein
`to: {pin: "IN-"}`. Pin-Namen werden über `function_aliases` aufgelöst. Rückkopplungsteiler am Regler stehen
NICHT hier: die erkennt `voltage_divider_check` über den FB-Pin und bindet `fb_divider`.

**Teiler an einem Schwell-Pin** (EN/UVLO, Komparator): `component: {kind: divider, pin: …}`.
Den Teiler sucht nicht `analog_config_check`, er nimmt ihn aus den Erkennungen von
`voltage_divider_check` (der an diesem Pin dann keine Abgriff-Rechnung bindet und den Teiler
auch ohne bekannte Versorgung oben erkennt). Kennung am oberen Widerstand.
```yaml
analog_config:
  - calc: "divider_threshold"          # V_in,on/off = V_th · (1 + R_1/R_2) − Pin-Ströme · R_1
    component: {kind: "divider", pin: "EN"}
    given: {"V_th,rise": "1,23 V", "V_th,fall": "1,18 V", I_pu: "1,2 µA", I_hys: "3,5 µA"}
    sources: [{cite: "TPS54061_datasheet", at: {section: "Electrical Characteristics, EN pin", page: 5}}]
```

### 6. Freiheitsgrad-/Erfahrungsnotizen (Lernabschnitt)
Freitext-Wissen, das nicht direkt im Datenblatt steht, sondern aus Application Notes, Referenzdesigns oder Erfahrung gelernt wird. Wird iterativ ergänzt, wenn Claude Code weitere App Notes zu diesem oder ähnlichen Bauteilen verarbeitet.
```yaml
experience_notes:
  - topic: "I2C-Pullups generell"
    note: "Bei kurzen Bus-Leitungen (<10cm) und wenigen Teilnehmern ist die Empfehlung eher unkritisch im oberen Rangebereich; bei langen Bussen/vielen Teilnehmern eher am unteren Rand wählen"
    source: "gelernt aus App Note XY / mehreren Referenzdesigns"
```

### 6b. Schnittstellen-Passiva (`interfaces:`) — Checker `interface_check`
Passive Bauteile, die stimmen müssen, damit eine **Schnittstelle** funktioniert:
Terminierungs-/Hybrid-Netzwerke (z.B. ADIN1100-MDI, Fig. 15), diff. Abschlüsse,
Bus-Pull-ups (I2C/MDIO). Geprüft rein mechanisch gegen die L1-Netzliste durch
`capabilities/checks/interface_check.py` (Schwester von `pin_circuit_check`, teilt die
Grundbausteine in `checklib.Circuit`). Ein Eintrag je Interface:

```yaml
interfaces:
  - id: "MDI_HYBRID"
    description: "…"
    when_mode: {MAC_INTERFACE: "RMII"}   # optional: nur in diesem Modus prüfen
    nodes:                               # virtuelle (Nicht-Pin-)Knoten, TOPOLOGISCH aufgelöst
      LINE_P: {anchor_pin: "RXN", kind: "R",
               exclude_pins: ["TXN","RXN","RXP","TXP"], exclude_gnd: true}
      # = das Netz, das von RXN über GENAU EIN R erreichbar ist und NICHT zu einem
      #   der exclude_pins/GND führt. Mehrdeutig -> HINWEIS statt Fehlalarm.
    elements:                            # je Element ein Bauteil (kind) zwischen 2 Endpunkten
      - id: "R5"                         # Endpunkt = {pin: X} | {net: NAME} | {node: NAME} | {gnd: true}
        role: "Hybrid-Cross TXN<->RXP"
        kind: "R"
        between: [{pin: "TXN"}, {pin: "RXP"}]
        value_display: "10k"
        value_si: 10000.0
        value_si_min: 9000.0             # Wert-Match wie überall (val_match): tol / min-max / Default
        value_si_max: 11000.0
        criticality: "FIX"               # FIX->FEHLER, RANGE->WARNUNG, FLEXIBEL->HINWEIS
        justification: "…"
        sources: [{cite: ADIN1100_datasheet, at: {figure: 15, page: 20}}]
      - id: "R1"
        role: "Terminierung TXN -> Line+"
        kind: "R"
        series: true                     # Summenwert einer 2-Terminal-KETTE (Serien-Split zulässig)
        between: [{pin: "TXN"}, {node: "LINE_P"}]
        value_si: 49.9
        tol: {down: 1.1, up: 1.1}
        criticality: "RANGE"
      - id: "C1"                         # Koppel-C: Kette mit OFFENEM Ende
        kind: "C"
        series: true                     # Ersatzwert: R/L addiert, C reziprok (1/C = Σ 1/Cᵢ)
        from: {node: "LINE_P"}           # statt `between`: läuft über C-Glieder bis zur ersten
                                         # Verzweigung/fremden Bauteilart (C nach GND zählt nicht)
        when_mode: {MDI_COUPLING: "POWER_COUPLING"}   # optional auch je Element
        value_si: 220.0e-9
        value_si_min: 200.0e-9
        value_si_max: 500.0e-9
        criticality: "FIX"
        series_count:                    # optional: Mindestzahl Glieder aus einem Modus
          by_mode: "MDI_BLOCKING_CAPS"   # Modus nicht deklariert -> HINWEIS mit Ist-Anzahl
          map: {SINGLE: 1, DOUBLE: 2, TRIPLE: 3}
          criticality: "FIX"
        rated_voltage_min: 60.0          # optional: Spannungsfestigkeit der KETTE bzw. des Einzelteils [V]; je Glied aus
        rated_voltage_criticality: "RANGE"      # dem part_name (generic_parts: rated_voltage).
                                         # Serie: Summe, bei ungleichen C min(U_i·C_i)/C_ges
      - id: "R_ESR"                      # offene Kette mit ENDKRITERIUM
        kind: "R"
        series: true
        from: {node: "RECT_P"}
        end_with: {kind: "C", to: {pin: "RTP"}}  # nur Ketten, an deren Endnetz ein C nach
                                         # RTP hängt (Dämpfungs-R vor der Lastkapazität,
                                         # LT8440 Fig. 32) — trennt sie von den übrigen
                                         # R am Startknoten (Vorwiderstände zum IC)
    relations:                           # Beziehungen ÜBER Elemente hinweg
      - {id: "sym_bridge", equal: ["R5","R6"], tol: 0.05, criticality: "RANGE"}
      - {id: "r5_2x_r3",  ratio: ["R5","R3"], factor: 2.0, tol: 0.15, criticality: "FIX",
         justification: "R5 = 2 × R3 — Kern der Hybrid-Balance."}
```
`optional: true` an einem Element: fehlt das Bauteil, ist das zulässig (kein Befund) — nur ein
vorhandenes wird bewertet (LT8440: Widerstand an SHUNT, Fig. 32 ohne). Liegen beide Endpunkte auf
EINEM Netz, gilt das Element als fehlend.

`value_any: true` an einem `between`-Element: nur die Topologie wird geprüft, der Wert ist
designabhängig und wird nicht bewertet (muss aber lesbar sein, sonst WARNUNG). Die Bestätigung
sagt das ausdrücklich. Beispiel: TPS54061-Kompensation an COMP (R_COMP/C_COMP/C_POLE), deren
Werte aus V_OUT, C_OUT, I_OUT und f_SW folgen.

Element-Status: `ok` (Wert passt) · `badval` (Bauteil da, Wert falsch) · `missing`
(kein passendes Bauteil zwischen den Endpunkten) · `skip` (Endpunkt-Funktion im
Design nicht vorhanden -> stumm, keine Fehlalarme in fremden Designs). `relations`
prüfen Symmetrie (`equal`) und Verhältnis (`ratio`, A = factor × B ± tol) über die
gematchten Werte. Fehlt der Abschnitt, meldet `interface_check` 0 Befunde.

Der Runner prüft Interfaces über das **globale Netzmodell** (alle Blätter), weil
Interface-Teile auf anderen Blättern liegen können (Board A: Koppel-C im Power-Blatt,
Hybrid im PHY-Blatt). Befunde an einer Kette zeigen mit `main_ref` auf deren erstes
Glied.

### 6c. Konnektivitäts-Regeln (`power_topology.connectivity_rules`) — Checker `pin_circuit_check`

Deklarative Regeln über kanonische Funktionsnamen (nie Pin-Nummern). Jede Regel trägt
`id`, `criticality` (FIX→FEHLER, RANGE→WARNUNG, FLEXIBEL→HINWEIS), `justification`,
optional `sources` und `when_mode` (nur in diesem Betriebsmodus prüfen).

| Regel | Bedeutung |
|---|---|
| `require_same_net: [A, B]` | A und B müssen auf demselben Netz liegen |
| `require_same_rail: [A, B]` + `via_kinds: [L, R]` | dieselbe Versorgung, **ein Filterglied dazwischen erlaubt** (Ferrit/Drossel vor der Analogschiene) |
| `require_different_net: [A, B]` | A und B dürfen nicht auf demselben Netz liegen — verschiedene Spannungsdomänen, aber auch Signalpfade, die nie gleichzeitig verbunden sein dürfen (z.B. `D`/`S1` eines Analogschalters, siehe `tmux1119.yaml`) |
| `require_single_net: A` | alle A-Pins auf EIN Netz (z.B. VCAP) — und alle angeschlossen: mit der Symbol-Pinliste (L1-Blatt) fällt auch ein offener A-Pin auf. Durchnummerierte Mehrfach-Pins (RTN, RTN_1, RTN_2) fasst ein Muster-Alias zusammen: `function_aliases: {RTN: ["RTN_*"]}` |
| `require_connected: A` | Pin muss beschaltet sein (z.B. VSW im Schaltbetrieb) |
| `require_unconnected: A` | Pin muss offen bleiben (z.B. VSW im Linearbetrieb) |
| `require_peer: {pin: A, peer_pin: B}` | am Netz von A hängt Pin B einer **anderen Instanz desselben Bauteils** (gleicher Library-Part) — Serienstufen verketten (LT8440: RTN ← RTP der Vorstufe) |
| `forbid_peer: {pin: A, peer_pin: B}` | Gegenstück: dort darf keine weitere Instanz hängen (erste/letzte Stufe) |

`require_connected`/`require_unconnected` sind nötig, weil `required_parts` an einem
**unbeschalteten** Pin nichts prüfen kann — sie machen die Abwesenheit selbst prüfbar.
Auch `required_parts` kennt `when_mode` und wird dann nur im gewählten Modus geprüft.

**Modus-Gatter** (für Regeln, Pflichtbauteile, Interface-Elemente und `provides_rail`, ausgewertet
von `checklib.mode_matches`):

| Feld | gilt … | nicht erklärter Modus |
|---|---|---|
| `when_mode: {MODUS: WERT}` oder `{MODUS: [W1, W2]}` | nur, wenn der Modus einen der Werte hat | Regel entfällt (keine Aussage) |
| `unless_mode: {MODUS: WERT}` oder `{MODUS: [W1, W2]}` | außer, der Modus hat einen der Werte | Regel bleibt aktiv (sicherer Default) |

`unless_mode` ist für Entlastungen gedacht: „Entkopplung an VDDA — außer bei `ANALOG_SUPPLY: NONE`"
prüft weiter wie bisher, bis jemand `NONE` erklärt.

#### Gegenprobe Modus ↔ Umsetzung (`mode_forbids:`) — Checker `config_pin_check`

Ein erklärter Modus schließt Funktionen aus. Taucht eine davon trotzdem auf, ist das ein Befund:

```yaml
mode_forbids:
  - id: "analog_none"
    mode: "ANALOG_SUPPLY"
    when: "NONE"                       # Wert oder Liste
    functions: ["ADC*", "DAC*", "VREFBUF*"]   # Glob, groß/klein egal
    label: "ADC, DAC und VREFBUF"
    criticality: "RANGE"
```

Gesucht wird in der Pin-Konfiguration (`.ioc`: aktivierte Peripherie und Pin-Signale) und im
blattübergreifenden Netzmodell (Netze am IC, deren Name passt — mit den übrigen Bauteilen am Netz,
z.B. einem Messteiler). Nur bei erklärtem Modus. Merge über `id` wie `required_parts`.

#### Gegenprobe Modus ↔ Modus (`mode_requires:`) — Checker `config_pin_check`

Ein erklärter Modus verlangt einen bestimmten anderen (ADIN1100: 50-MHz-RMII-Takt nur mit
`MAC_INTERFACE: RMII`):

```yaml
mode_requires:
  - id: "CLK_RMII_NEEDS_RMII"
    if:   {CLOCK_INPUT: ["RMII_CLK_VS_1V8", "RMII_CLK_VS_2V5"]}   # Bedingung (mode_matches)
    then: {MAC_INTERFACE: "RMII"}                               # Wert oder Liste
    criticality: "FIX"
```

Geurteilt wird nur, wenn alle Modi aus `if` und `then` erklärt sind. Passt es, gibt es eine
Bestätigung, sonst einen Befund nach `criticality`. Merge über `id` wie `mode_forbids`.

`on_pin` nennt eine Pin-**Funktion** (VDDIN, VCAP, RESET). Heißt der Symbol-Pin nach dem Port
(„PA30“), findet der Checker ihn trotzdem, sofern die Funktion in der Pinmux-Tabelle der
Familie eine **Festfunktion** an genau einem Port ist (`fixed_functions`, z.B. SAML21
SWCLK → PA30, XIN → PA14; `pinmux.function_aliases`). Mux-Funktionen (PA03 *kann* VREFA
sein) werden nicht übersetzt — der Pin könnte anders genutzt sein.

`required_parts` werden **blattübergreifend** gesucht (globales Netzmodell): ein Pull-up auf
einem anderen Blatt als der IC zählt, der Befund nennt das Blatt als HINWEIS. Hat ein Bauteil
den richtigen Wert, hängt aber an einer **anderen Versorgungsschiene** als `to_net`, entscheidet
deren Sollspannung (funktionale Ebene, `netlevels`): passt sie, ist das ein HINWEIS („andere
Schiene — gewollt?“), sonst gilt die Kritikalität der Regel. Das Fenster ist standardmäßig
±10 % um die Soll-Schiene (`pin_circuit_check.OTHER_RAIL_TOL`); eine Regel kann es festlegen:

```yaml
    other_rail:
      min_ratio: 0.6     # Untergrenze relativ zur Soll-Schiene (z.B. Logik-High > 0,6·VDD)
      max: 6.0           # Obergrenze absolut in V (z.B. abs. max. des Pins)
      note: >            # optional, wird an den Hinweis angehängt
        Folge einer abweichenden Schiene (z.B. NRST_MISMATCH beim TPS388).
```

### 6e. Straps (`mode_straps:`, `value_straps:`) — Checker `config_pin_check`

#### Digitale Straps (`mode_straps:`)

Pegel an einem oder mehreren Pins wählen einen Betriebsmodus; der Soll steht unter
`instances[ic].modes[<mode>].choice`. Je Eintrag: `sets_mode`, `straps` (logischer Strap →
mögliche Pin-Namen), `encoding` (Option → {Strap: `high`|`low`|`driven`}), optional
`default` (Option bei offenem Pin), `float_level`, `presence: required` (offen = FEHLER),
`link: ETH`, `criticality`. Haben die Straps verschiedene interne Pulls, ist `float_level`
ein Dict je Strap (`{GPIO0: high, GPIO2: low}`). Als Pegel ist außerdem **`pin:<Name>`**
erlaubt: der Strap liegt an einem anderen Pin desselben ICs, direkt oder über einen
Widerstand (INA226 A0 an SDA, CH340X Pin 6 über 4,7 kΩ an Pin 5); das geht vor dem Pegel
des Netzes. Strap-Pins werden über `function_aliases` gesucht (Symbol „GPIO0/ADC2_CH1/…“).
Ein ohne Widerstand fest verdrahteter Strap wird bei passendem Soll ebenfalls bestätigt.
**`pin_kind: level`** kennzeichnet einen Steuereingang, der
kein Strap ist: sein Pegel wirkt dauerhaft, er liegt topologisch fest auf High/Low oder kommt
vom Controller (TPS388 WDE) — geprüft wird gleich, die Meldung spricht vom „Pegel an
<Pin>“. **`driven`** heißt: der Pin hängt direkt oder über einen Serienwiderstand an einem
aktiven Bauteil, das ihn zur Laufzeit setzt. Die zugehörige Option ist Design-Intent und
steht so nicht im Datenblatt (TPS388: `HOST_CONTROLLED`); gesucht wird blattübergreifend
und nur in Einträgen, die `driven` verwenden. `strap_hints:` (auf Factsheet-Ebene, {high/low/driven: Text}) präzisiert die
Soll-Beschaltung im Meldungstext.

```yaml
mode_straps:
  - sets_mode: "WATCHDOG_ENABLE"
    pin_kind: "level"                # kein Strap: Pegel fest oder vom Controller
    presence: "required"
    straps: {EN: ["WDE"]}
    encoding:
      ENABLED:         {EN: high}
      DISABLED:        {EN: low}
      HOST_CONTROLLED: {EN: driven}  # Design-Intent: WDE am Controller-Port
    criticality: "FIX"
```

#### Wertkodierte Straps (`value_straps:`)

Ein **Kodierwiderstand**: EIN Passiv, dessen Wert eine von N festen Stützstellen trifft
und damit einen Betriebsmodus wählt (I²C-Adresse, Strombegrenzung, Timing-Stufe). Das ist
eine **eigene Toleranzklasse** — weder ein Bereich (`RANGE`) noch ein Einzelwert (`FIX`),
sondern eine Tabelle mit je einem Fenster. Der Soll steht wie bei `mode_straps:` unter
`instances[ic].modes[<mode>].choice`.

```yaml
value_straps:
  - sets_mode: "I2C_ADDRESS"
    component: {kind: "R", pin: "ADDR", to: "GND"}   # wie bei analog_config.component
    tol: 1.05                       # Fenster je Stützstelle als FAKTOR
                                    # (min = Wert/1.05, max = Wert*1.05); Default 1.05
    criticality: "FIX"
    encoding:
      "0x30": {value_si: 5360.0,  value_display: "5k36"}
      "0x31": {value_si: 16200.0, value_display: "16k2"}
```

Je Eintrag sind zusätzlich `tol`, `value_si_min` und `value_si_max` erlaubt (dieselbe
Semantik wie in `required_parts`, ausgewertet von `checklib.val_match`).

| Ist | Meldung |
|---|---|
| trifft **keine** Stützstelle | **FEHLER** — der Wert liegt zwischen zwei Fenstern, der Zustand ist undefiniert |
| trifft genau eine, ≠ `choice` | `criticality` — Ist/Soll mit dem passenden Wert für den Soll |
| trifft genau eine, = `choice` | Bestätigung (level OK, kein Befund) |
| trifft **mehrere** | WARNUNG — die Fenster im Factsheet überlappen |
| kein/mehrere Passiva am Pin | `criticality` bzw. WARNUNG |
| kein `choice` deklariert | WARNUNG — Ist melden, bewusst festlegen |

Der Checker prüft die Tabelle zusätzlich **gegen sich selbst**: überlappende Fenster
ergeben eine WARNUNG, denn dann ist die Zuordnung nicht eindeutig. Deshalb die Toleranz
nicht großzügig wählen — die Stützstellen liegen oft dicht beieinander.

### 6f. Pin-Spannungsbereiche (`pin_voltage_ranges:`) — Checker `pin_range_check`

In welchem Fenster muss die Spannung an einem Signal-Eingang liegen, damit er tut, was er
soll? (Für Versorgungs-Pins: `power_topology.supply_ranges`, §3.)

```yaml
pin_voltage_ranges:
  - pins: ["MON*"]              # Pin-Namen des Symbols, Glob erlaubt
    min_v: 0.2
    max_v: 5.5
    criticality: "FIX"
    justification: "Tab. 6.5: V_MONX 0,2 V … 5,5 V."
```

Die anliegende Spannung holt der Checker (a) aus der Teiler-Erkennung von
`voltage_divider_check` (`detections[].vmid`) oder (b) aus einem Netznamen mit
Spannungsangabe (`3V3` → 3,3 V). Ist beides unbekannt — etwa weil das Netz hinter einem
Lastschalter liegt —, **schweigt** er.

Der Nutzen liegt gerade bei Verletzungen, die man nicht sieht: ein Monitor-Eingang unter
seiner Untergrenze meldet keinen Fehler, sondern wertet die Schiene als abgeschaltet.

### 6g. Pins, die ein Niveau erzeugen (`provides_rail:`) — Checker `netlevels`

Gegenstück zu `pin_voltage_ranges:` (6f): dort *verträgt* ein Pin eine Spannung, hier
**erzeugt** er eine. Typisch der Ausgang eines internen Reglers — beim STM32H5 liegt
die Kernspannung an `VCAP`, erzeugt vom internen SMPS bzw. LDO.

```yaml
provides_rail:
  - pin: "VCAP"
    v_nom: 1.2
    when_mode: {VOLTAGE_SCALING: "VOS1"}     # optional, gattert wie in power_topology
    justification: "Datenblatt S. 32: VOS1 (VCORE = 1,2 V)."
```

`when_mode` ist hier besonders wichtig: hängt der Wert an einer Firmware-Entscheidung
(Voltage-Scaling, Ausgangsoption per Register), ist er aus dem Schaltplan **nicht**
ableitbar. Ohne passende Angabe unter `instances[ic].modes` greift der Eintrag nicht —
das Netz bleibt dann ohne Spannungsaussage, statt eine geratene zu tragen.

### 6h. Bus-Anschlüsse (`bus_interfaces:`) — Erkennung `bus_interfaces.py`, Prüfung `interface_check`

Sagt, dass Pins dieses Bausteins ein Datenbus sind. **Nur hierüber** werden Busse erkannt —
nicht über Netznamen, nicht über die Mux-Tabelle der MCU und nicht über die `.ioc`. Jeder
Teilnehmer (Sensor, Speicher, Supervisor, ADC …) trägt seinen Bus-Anschluss im eigenen
Factsheet; die MCU erscheint als weiterer Teilnehmer, weil sie auf denselben Netzen liegt.

Hängt der Bus an einem Modus (SPI oder Quad-SPI je nach `IO_MODE`), steht die Bedingung
als `when_mode`, nicht als `unless_mode`: ohne gewählten Modus wird dann **kein** Bus
angenommen, und `interface_check` meldet das als HINWEIS (`BUS_MODE_UNDECIDED`) — statt
eine Verdrahtung zu unterstellen, die niemand erklärt hat.

```yaml
bus_interfaces:
  - protocol: "spi"                  # i2c | spi | qspi (bus_interfaces.PROTOCOLS)
    role: "target"                   # target | controller
    when_mode: {IO_MODE: [SPI, DUAL-SPI]}   # optional: when_mode/unless_mode wie überall
    pins: {SCK: "SCK", MOSI: "IO0", MISO: "IO1", CS: "CS"}
                                     # Leitung -> Pin-FUNKTION (function_aliases gelten)
    pullup:                          # optional: Pull-up an den pullup_lines des Protokolls
      value_si_min: 3300.0           # Ohm — Zahlen ausschreiben: PyYAML liest 1.0e3 als Text
      value_si_max: 200000.0
      to_pin: "VCC"                  # optional: Schiene = Netz dieses eigenen Pins
      optional: true                 # optional: fehlt er, nur Empfehlung (HINWEIS)
      criticality: "FIX"             # fehlt / außerhalb / falsche Schiene -> SEV
      justification: "…"
```

Leitungen je Protokoll (allgemeines Wissen, zentral in `PROTOCOLS`):

| Protokoll | Leitungen | je Target eigen | Pull-up an | ohne Pull-up |
|---|---|---|---|---|
| `i2c` | SCL, SDA | — | SCL, SDA (Open Drain) | FEHLER |
| `spi` | SCK, MOSI, MISO, CS | CS | CS | Kritikalität des Factsheets, sonst HINWEIS |
| `qspi` | CLK, CS, IO0…IO3 | CS | CS | wie SPI |

MOSI/MISO sind aus Sicht des Controllers benannt: beim Target ist MOSI sein Dateneingang.
Teilnehmer auf denselben gemeinsamen Netzen bilden **einen** Bus; geprüft wird je Bus, nicht
je Baustein (zwei I²C-Targets fordern die Pull-ups nicht doppelt, zwei SPI-Targets haben je
ihren CS):

| Prüfung | Checker | Ergebnis |
|---|---|---|
| Bus erkannt (Leitungen, Teilnehmer, CS je Target) | `interface_check` | ERKANNT |
| Pull-up nach einer Versorgung, Parallelwert im Fenster (Schnittmenge der Teilnehmer) | `interface_check` | Bestätigung · fehlt → s. Tabelle oben · außerhalb → `criticality` |
| Pull-up an der Schiene `to_pin` | `interface_check` | gleiche Spannung → HINWEIS, sonst `criticality` |
| alle I²C-Pull-ups an derselben Schiene | `interface_check` | sonst HINWEIS |
| gemeinsame Leitungen enden beim selben Baustein | `interface_check` | Leitung ohne Gegenstelle / verschiedene Gegenstellen → WARNUNG |
| zwei Targets am selben CS | `interface_check` | FEHLER |
| erklärter Pin nicht angeschlossen, Bus aber schon | `interface_check` | WARNUNG |
| MCU-Port kann die Leitung führen, eine Peripherie für alle Leitungen, zulässige Pad-Kombination | `mcu_pin_multiplexing_check` | Bestätigung · sicher falsch → FEHLER · Familie ohne `bus_signals` → keine Aussage |
| Netzname nennt die Leitung (I²C: SCL/SDA) | `connector_net_check` | sonst HINWEIS |

Der Bus steht im Nachweis beim Controller (erklärt, sonst die MCU-Instanz auf den Leitungen).
Ein Pull-up, den der Bus-Check bewertet, gehört nicht zusätzlich in `required_parts`
(ein Urteil, ein Checker).

### 6i. Takt-Oszillatoren (`oscillators:`) — Checker `oscillator_check`

Je Oszillator der MCU ein Eintrag (ST: HSE/LSE, Microchip: XOSC/XOSC32K). Die Physik ist
herstellerunabhängig (Pierce-Oszillator); das Factsheet liefert nur die Zahlen. Werte in
SI, Exponenten mit Vorzeichen schreiben (`4.0e+6`; PyYAML liest `4.0e6` als Text).

```yaml
oscillators:
  - id: "LSE"
    label: "LSE (32,768 kHz)"
    in: "OSC32_IN"                   # Pin-FUNKTION: Token im Pin-Namen ('PC14-OSC32_IN')
    out: "OSC32_OUT"
    freq_min: 32768                  # Hz, für Quarz/Resonator
    freq_max: 32768
    pin_capacitance:                 # parasitär je Pin (F), Pin des Oszillator-ICs (nicht C0!)
      in: 5.0e-12
      out: 5.0e-12
      note: "C_IO, typisch"          # optional: was genau der Wert ist
      sources: [{cite: STM32H573_datasheet, at: {table: "59", page: 167}}]   # Fundstelle des Werts
    series_resistor: "forbidden"     # forbidden | allowed (Rext in Reihe zum Quarz)
    gm_crit_max:                     # ST: je Treiberstufe, aufsteigend (A/V)
      - {stage: "LSEDRV Low (00)", value: 0.5e-6}
      - {stage: "LSEDRV Medium Low (01)", value: 0.75e-6}
    # esr_max:                       # Microchip: ESR-Maximum je Frequenzbereich (Ω)
    #   - {freq_max: 4.0e+6, value: 243}
    bypass: {input: "OSC32_IN", freq_max: 1.0e+6}   # externer Takt (aktiver Oszillator)
    supply: ["VBAT", "VDD"]          # Pin-Funktionen; Pegel, den ein externer Takt treffen muss
    justification: "…"
    sources: [{cite: …, at: {table: "44", page: 157}}]
```

| Prüfung | Stufe |
|---|---|
| Frequenz im Bereich des Oszillators bzw. des Bypass-Eingangs | sonst FEHLER |
| Quarz: effektive Last `C_in·C_out/(C_in+C_out)` (je Knoten Kondensator + Pin + Leiterplatte) ↔ Lastkapazität aus der Bauteil-DB, mit passendem Kondensatorwert | Bestätigung · sonst WARNUNG |
| Quarz: `gm_crit = 4·(ESR+Rext)·(2πf)²·(C0+CL)²` ↔ `gm_crit_max`; nennt die nötige Treiberstufe | niedrigste Stufe reicht → Bestätigung · höhere → HINWEIS · keine → WARNUNG |
| Quarz: ESR ↔ `esr_max` | Bestätigung · sonst WARNUNG |
| Serienwiderstand bei `series_resistor: forbidden`; Fremdlasten am Knoten; unsymmetrische Kondensatoren | FEHLER · WARNUNG · HINWEIS |
| Resonator mit eingebauten Kondensatoren (drei Anschlüsse, Mitte an Masse): keine externen | Bestätigung · sonst HINWEIS |
| Aktiver Oszillator (ein Pin an einer Versorgung): treibt `bypass.input`, Taktpegel = Versorgung der MCU (gleiches Netz oder `netlevels`) | Bestätigung · sonst FEHLER/WARNUNG |

Quarzdaten (CL, ESR, C0, C1) kommen aus der Bauteil-DB (Gruppen `crystal`, `oscillator`,
`resonator`), nur über die Library-Verknüpfung bzw. `mpn_overrides` — fehlen sie, gibt es
einen HINWEIS. Fehlt C0, rechnet der Checker mit einer genannten, konservativen Annahme.

### 6j. Werkseinstellungen (`factory_configs:`) — Checker `monitor_threshold_check`

Für konfigurierbare Bausteine, deren Verhalten ohne Bus-Zugriff aus dem OTP kommt
(Supervisor TPS388C0x-Q1: Schwellen, Kanalfreigabe, Zuordnung der Fehler zu NIRQ/NRST,
Watchdog-Fenster). Ein Satz je Wert einer Bestellschlüssel-Option (`option`); geprüft
wird nur, wenn der Design-Intent `mode` in `project.cix` auf `when` steht. Dokumentiert
sind meist nur wenige Codes — andere sind kundenspezifisch programmiert und werden als
„nicht dokumentiert“ gemeldet (`undocumented:` erklärt, warum).

```yaml
factory_configs:
  option: "code"                     # Bestellschlüssel-Option, die den Satz wählt
  mode: "CONFIG_SOURCE"              # Design-Intent (modes:) …
  when: "FACTORY_DEFAULT"            # … bei dem die Werkseinstellung gilt
  undocumented: "Andere Codes sind kundenspezifisch …"
  sets:
    "001":
      requires: {channels: "6"}      # weitere Optionen, für die der Satz gilt
      channels_enabled_assumed: true # Kanalfreigabe nicht im Datenblatt -> als Annahme kennzeichnen
      evidence: ["7.4.2: Auto-Mask nur bis SEQ_TOUT …"]   # Belege für die Annahme (Prosa)
      verify_registers:              # was am Muster zu lesen ist, um die Annahme zu klären
        - {name: "MON_CH_EN", addr: "0x1E", klärt: "welche Kanäle überwacht werden"}
      monitors:                      # Fenster AM PIN in V; outputs = welche Ausgänge ein Fehler zieht
        MON2: {uv: 3.00, ov: 3.60, outputs: [NIRQ]}
        MON7: {uv: 2.72, ov: 3.60, outputs: [NIRQ, NRST]}
      watchdog: {close_ms: 10, open_ms: 188, startup_multiplier: 0,
                 max_violations: 1, fault_outputs: [WDO, NIRQ], wdi_min_pulse_us: 32}
      sources: [{cite: TPS388C0_datasheet, at: {table: "9-1", page: 67}}]
```

| Ist | Meldung |
|---|---|
| Pin-Spannung (Spannungsebene/Teiler) im Fenster | Bestätigung, mit den Auslösepunkten auf der Schiene |
| im Fenster, aber näher als `MIN_MARGIN` (3 %) an einer Schwelle | HINWEIS „knapp“ |
| außerhalb | FEHLER — mit Abhilfe (Teiler auf E96 bei gleichem Rbot, direkt anschließen, passende Kanäle) |
| Pin offen oder auf Masse | FEHLER, wenn ein Fehler NRST zieht (Controller bleibt im Reset), sonst HINWEIS; passende Schienen genannt. Mit `channels_enabled_assumed` heißt es „voraussichtlich“, und die Meldung nennt `verify_registers` |
| Spannung unbekannt | HINWEIS — nicht prüfbar |
| Code nicht erkannt / nicht dokumentiert / `requires` verletzt | WARNUNG |
| `mode` ≠ `when` (z.B. I2C) | ERKANNT — Konfiguration per Firmware, nicht prüfbar |
| `mode` nicht deklariert | eine WARNUNG mit der Zahl der unpassenden Kanäle |

Der Watchdog-Satz wird als ERKANNT berichtet (WDI-Fenster, Startfenster, Fehlerausgänge),
damit die Firmware-Anforderung im Report steht.

### 6k. Status-LEDs (`led_outputs:`) — Checker `led_output_check`

Pins, die eine Status-LED treiben (PHY-Link/Aktivität, Statusausgänge). Je LED ein
Beschaltungs-Modus vom Typ `led_wiring` (Design-Intent in project.cix) und optional ein
Modus für die gedachte Anzeige:

```yaml
led_outputs:
  - id: "LED_1"
    pins: ["LED_1"]                   # mögliche Pin-Namen im Symbol
    wiring_mode: "LED_1"              # Modus mit mode_type: led_wiring
    function_mode: "LED_1_FUNCTION"   # optional: was die LED anzeigt (Optionen im Modus)
    default_function: "TXRX_ACTIVITY" # Werkseinstellung
    default_enabled: false            # ab Werk aus -> HINWEIS Firmware (enable_hint)
    enable_hint: "DIGIO_LED1_PINMUX = 000 setzen"
    function_register: "LED1_FUNCTION (LED_CNTRL[12:8])"   # für eine andere Funktion
    polarity: "autosense"             # autosense | active_high | active_low
    polarity_hint: "…"                # Register für die umgekehrte Polarität
    fixed_function: "Link-Status"     # statt function_mode: feste Bedeutung
    shared_strap: "PHY_ADDRESS"       # Pin ist zugleich Strap (nur Dokumentation)
```

Die Beschaltung liest der Checker ohne Bauteilwissen aus dem Netz: höchstens zwei Zweipole
weit nach Masse/Versorgung (Potential-Tabelle), an Stecker, Transistor (Halbleiter mit mehr
als zwei Pins) oder ein anderes IC. Ob dort wirklich eine LED sitzt, prüft er noch nicht.

| Lage | Urteil |
|---|---|
| beschaltet, Modus nicht erklärt | WARNUNG |
| erklärt, Pin offen / `NONE`, Pin beschaltet / Beschaltung weicht ab | WARNUNG |
| Netzname nennt eine andere LED desselben Bausteins | HINWEIS (Pin vertauscht?) |
| ab Werk aus, andere Funktion, umgekehrte Polarität; Funktion nicht erklärt | HINWEIS |
| wie erklärt | OK |

### 6l. Wicklungen (`windings:`) — Checker `package_check`
Passive mit innerem Aufbau (stromkompensierte Drossel, Übertrager, Doppelspule) bekommen
ein schlankes Factsheet: Kopf wie gehabt (`part_number` als Muster, `datasheet` mit
Revision im Literatur-Katalog), dazu die Wicklungen. Welche Pins intern verbunden sind und
wo eine Wicklung beginnt, steht nur im Datenblatt — im Symbol ist es bloß Grafik.
```yaml
windings:
  function: common_mode        # common_mode (stromkompensiert) | transformer
  coils:
    - {pins: ["1", "4"], dot: "1"}   # intern verbundenes Pin-Paar, dot = Wicklungsanfang
    - {pins: ["2", "3"], dot: "2"}
  sources: [{cite: CC2824E474R-10_datasheet, at: {page: 1, table: "Electrical Specification"}}]
```
Gefunden wird das Factsheet über die Teilenummer (MPN aus der Bauteil-DB, sonst der
Library-Name), für jedes Bauteil mit mindestens drei Pins, das kein Stecker ist.
`common_mode`: jede Wicklung soll in Reihe in einer Leitung liegen. „Pinning falsch“
(FEHLER), wenn eine Wicklung zwei Leitungen verbindet — mit Stecker: eine Wicklung mit
beiden Enden am Stecker, eine andere ganz dahinter; ohne Stecker: die Enden einer Wicklung
sind die beiden Leitungen eines Paars (Name gleich bis auf P/N, H/L, +/− am Ende,
`potentials.diff_pair`), Masse gegen Versorgung (Potential-Tabelle) oder zwei verschiedene
Spannungen aus eigener Quelle (nicht weitergereicht). Die Seite eines Netzes kennt die
Prüfung nur über einen Stecker-Pin: liegen die Wicklungen richtig, aber die Anfänge auf
verschiedenen Seiten → WARNUNG; passt → OK. Ohne eines dieser Merkmale kein Urteil.
`transformer`: noch keine Prüfung.

Dieselben Wicklungen nutzt das Netzmodell: der Prüfschritt hängt sie als `windings`
(Pin-Paare) an das Bauteil, `checklib.level_preserving` wertet jede Wicklung als
Gleichstrompfad zwischen ihren Pins — die funktionale Spannungsebene (`netlevels`) läuft
also durch die Drossel, nie quer zwischen den Wicklungen. Das Ex-Fehlermodell bleibt
bewusst dabei, eine mehrpolige Drossel als Ganzes leitend anzunehmen: die Isolation
zwischen den Wicklungen ist keine nachgewiesene Trennung.

### 7. Quellenangaben
```yaml
sources:
  - type: "datasheet"
    reference: ""
  - type: "application_note"
    reference: ""
last_updated: ""
```

**Quellen je Regel** (`sources:` an einer Regel/einem Element/Pin) sind strukturiert und
landen unverändert im Befund. Der Zitierschlüssel steht in `knowledge/documents.yaml`
(Literatur-Katalog, `capabilities/literature`, Anzeige über `app/bibliography.py`):

```yaml
sources:
  - cite: S25FL064L_datasheet          # Schlüssel in knowledge/documents.yaml
    at: {section: "11.5", page: 144}   # section|chapter -> „§“, figure, table, ref, page (gedruckt)
    quote: "CS# must follow the voltage applied on VCC"   # optional: wörtlicher Satz
    note: "…"                          # optional: Anmerkung in Klammern
```

Anzeige: „S25FL064L Datenblatt · §11.5 · S. 144“. Der Dokumentname kommt aus `short:` in
documents.yaml, sonst aus dem Schlüssel (`_datasheet` → „Datenblatt“). Im Report steht dahinter das
Zitat. In der App erscheint die Quelle als Tooltip-Zeile des Befunds und im Kontextmenü
**Quelle öffnen ▸ …**, mit dem Zitat als Tooltip; geöffnet wird das PDF aus der Literatur-Bibliothek (sonst der Hersteller-Link)
auf der Seite (`#page=N`, falls der Viewer das unterstützt). `quote` kurz halten (ein Satz), wörtlich
aus dem Dokument; es ist zugleich der Suchtext für eine spätere Markierung im PDF.

## Handlungsanweisung: Factsheet aus dem Datenblatt befüllen

Quelle ist das Datenblatt im Literatur-Katalog (`datasheet:` in den Kopfdaten), jeder
Wert mit Fundstelle (`sources` mit Seite, §7). Nur die Abschnitte dieses Schemas, in der
Reihenfolge aus §4; Datenblatt-Wissen gehört hinein, auch wenn es noch kein Checker
prüft. Fehlt für eine Tatsache ein Abschnitt: erst fragen, welcher bestehende ein Feld
dazubekommt. Kommentare kurz und fachlich, keine Checker-Namen.

**Wo im Datenblatt steht was** (Kapitelnamen wie bei TI/ADI/ST, sinngemäß bei anderen):

| Datenblatt | Abschnitt im Factsheet |
|---|---|
| Deckblatt, Description, Features | Kopfdaten, `short_description` |
| Ordering Information, Package Option Addendum, Device Comparison, Part Numbering | `part_number`, `part_options` (Herstellercodes in `knowledge/manufacturers/`, §1) |
| Pin Configuration and Functions (Tabelle; die Gehäusezeichnung nur, wenn es keine Tabelle gibt) | `pins` mit Bonding und `bonding_sources` (§4), gegen eine zweite Quelle abgeglichen; Symbolnamen der Projekte als `function_aliases` |
| Recommended Operating Conditions | `power_topology.supply_ranges` (Versorgung), `pin_voltage_ranges` (Signal-Eingänge, 6f) |
| Typical Application, Power Supply Recommendations, Layout | `required_parts` (Entkopplung, Bulk, Bootstrap, Pull-ups), `connectivity_rules` (Exposed Pad, unbenutzte Pins, gleiche Schiene) |
| Feature Description: Enable/UVLO, Frequenz-Widerstand, Programmier-Widerstand (Lade-/Ausgangsstrom), Soft-Start — alles, was ein externes Bauteil „einstellt“ | `analog_config` mit Rechenvorlage (§5); fehlt die Vorlage, Vorschlag an den User |
| Device Functional Modes, Konfigurations-Pins | `modes`, `mode_straps`, `value_straps` (6e) |
| Interface (I²C, SPI, UART …) | `bus_interfaces` (6h); Terminierung, MDI `interfaces` (6b) |
| Takt, Quarz, Oszillator | `oscillators` (6i) |
| Interner Regler, Referenzausgang | `provides_rail` (6g) |
| Werkseitig programmierte Varianten | `factory_configs` (6j) |
| LED-Ausgänge | `led_outputs` (6k) |
| Application Notes, Errata | `experience_notes` (§6), nur mit echter Quelle |

Regeln beim Befüllen:

1. Pins vollständig aus der Pin-Tabelle: je Pin `name`, `pin_type`, bei Signal-Pins
   `signal`, Bonding je Gehäuse. `function` ist die Pin-Beschreibung des Datenblatts,
   sinngemäß auf Deutsch und möglichst vollständig übernommen, samt Beschaltungshinweis
   („nicht offen lassen“, „mit VCC oder VSS verbinden“); fehlt eine Beschreibung (STM32:
   nur Typ und Zusatzfunktionen), das Kapitel zur Funktion des Pins. Zahlen darin sind
   Text — als Fakt mit Grenze stehen sie in ihrem Themenblock (keine Felder mit Werten in
   der Pin-Liste). Ohne Nummern im Datenblatt gilt die Norm-Nummerierung des Gehäuses
   (Kommentar). Das Bonding kommt aus der Pin-Tabelle als Zellen
   (`capabilities/literature/pin_tables.py`) oder einer Herstellerdatei, nie aus dem Text
   einer Pinout-Grafik; danach `app/pin_sources.py <factsheet>`: ein Widerspruch zu einer
   zweiten Quelle (Tabelle, CubeMX, Online-Pinning) wird nicht eingetragen, sondern dem
   User vorgelegt. Die Fundstelle der Tabelle kommt nach `bonding_sources` (§4;
   `pin_sources.py` schlägt sie vor), Pins außerhalb der Tabelle bekommen eigene `sources`.
2. Jeder Wert mit Beschaltungsvorgabe bekommt eine Kritikalität (FIX/RANGE/FLEXIBEL)
   mit Begründung: prüfen, ob das Datenblatt selbst einen Bereich oder gleichwertige
   Optionen nennt, nicht den ersten gefundenen Wert übernehmen.
3. Formeln stehen in einer Rechenvorlage (`capabilities/calc`), das Factsheet verweist
   nur darauf; das Sprachmodell rechnet nicht selbst.
4. `factsheet_status`: „aus dem Datenblatt erfasst (<Dokument, Rev.>), ungeprüft“, bis
   ein Mensch gegengeprüft hat; ohne Datenblatt „KI-recherchiert, ungeprüft“ und kein
   Bonding.
