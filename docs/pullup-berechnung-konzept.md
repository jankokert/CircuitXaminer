# Pull-up-/Pull-down-Berechnung — Konzept

**Status:** [P] Plan (offen). Anlass: N11 (S25FL064L) CS#, wo das zulässige Fenster des
Pull-ups aus Leckstrom und Eingangsschwelle **gerechnet** statt geschätzt wurde
(`knowledge/factsheets/s25fl064l.yaml`, 3,3 k … 200 k).

## Problem

Heute steht an jeder Pull-up-Regel ein fest eingetragenes Wertfenster
(`required_parts[].value_si_min/max`). Das Fenster ist eine
Faustregel des Factsheet-Autors. Es weiß nichts über

- die **anderen Teilnehmer** am Netz (ein Pull-up an CS# trägt auch den Leckstrom des
  STM32-Pins, ein I²C-Pull-up den aller Busteilnehmer),
- die **tatsächliche Versorgung** (2,7 V oder 3,3 V, Toleranz),
- die **Temperaturausführung** (ILI ±2 µA bei −40…85 °C, ±4 µA bei −40…105 °C),
- die **Geschwindigkeit** (Anstiegszeit an einem Open-Drain-Bus).

Ein Wert, der nicht ins Fenster passt, ist deshalb mal ein echter Fehler, mal eine zu
eng gefasste Regel. Die Rechnung macht daraus eine nachvollziehbare Aussage mit Reserve.

## Die Rechnung

Pull-up R von Netz N nach Schiene U (Pull-down spiegelbildlich nach GND).

| Grenze | Bedingung | entsteht aus |
|---|---|---|
| **R_max (DC)** | `U_min − R·(1+tol_R)·Σ I_leak ≥ max VIH_min` | Leckströme ALLER Pins am Netz, schärfste Eingangsschwelle |
| **R_max (AC)** | `0,847·R·(1+tol_R)·Σ C ≤ t_r,max` (10→90 %) | Pin-Kapazitäten + Leitung, gefordertes Tempo (nur Open-Drain/Bus) |
| **R_min (Senke)** | `U_max / (R·(1−tol_R)) ≤ I_OL,max` und dabei `V_OL ≤ min VIL_max` | Treiberfähigkeit des Open-Drain-Ausgangs |
| **R_min (Leistung)** | `U_max² / R ≤ P_max` (optional) | Ruhestrom, wenn der Pin dauerhaft low ist |

Beispiel CS# (heute von Hand gerechnet, ab dann automatisch):

```
U_min = 2,7 V (VCC min Flash; DVDD laut netlevels 3,0 V nominal)
Σ I_leak = 4 µA (N11 ILI, Ausführung V) + 0,2 µA (D1.PC11, STM32 Ilkg) = 4,2 µA
VIH_min = 0,7·VCC = 0,7·2,7 V = 1,89 V   → Abfall darf 0,81 V sein
R_max = 0,81 V / 4,2 µA / 1,01 (1 %-Widerstand) ≈ 191 kΩ
R83 = 100 kΩ: V_high = 2,7 − 100k·1,01·4,2 µA = 2,28 V ≥ 1,89 V  ✓  Reserve 0,39 V
```

Wichtig ist der Worst-Case-Grundsatz: Versorgung **min**, Leckstrom **max** der gewählten
Temperaturausführung, Widerstand **mit Toleranz**. Typwerte gehen nur als Info dazu
(„typisch 2,99 V“).

## Was gespeichert werden muss

### 1. Pin-Elektrik im Factsheet (neu: `pin_electrical:`)

Je Pin-Gruppe (Glob wie bei `pin_voltage_ranges`) die DC-Kenndaten aus der
DC-Characteristics-Tabelle. Schwellen relativ zur Versorgungs**funktion** des ICs, damit
sie mit der realen Schiene mitgehen:

```yaml
pin_electrical:
  - pins: ["CS", "IO*", "SCK"]
    supply: "VCC"                       # Bezug für relative Schwellen
    vih_min: {ratio: 0.7}               # 0,7·VCC   (oder {v: 2.0} absolut)
    vil_max: {ratio: 0.3}
    i_leak_max: {by_grade: {I: 2.0e-6, V: 4.0e-6, M: 4.0e-6}}   # ILI/ILO je Ausführung
    c_in_max: 8.0e-12                   # optional, für die AC-Grenze
    internal_pull: {kind: up, r_min: 4.5e6, holds_only: true}   # optional; holds_only =
                                        #   hält nur, zieht nicht (S25FL §3.9)
    sources: [{cite: S25FL064L_datasheet, at: {table: 49, page: 147}, quote: "Input leakage current"}]
  - pins: ["NIRQ", "NRST", "WDO"]       # Open-Drain-Ausgänge (z.B. TPS388C06)
    output: open_drain
    vol_max: {v: 0.4, at_iol: 3.0e-3}   # VOL bei IOL → R_min-Grenze
    i_leak_max: 1.0e-6
```

- **Temperaturausführung (`by_grade`):** Der Buchstabe ergibt sich aus dem Bestellcode
  (S25FL064L **V**, Tab. 58). Das Factsheet beschreibt einmal, wo er im Code steht
  (`grade_from_part: {regex: "...([IVAMB])$"}`). Ist er nicht ermittelbar, gilt die
  schärfste Ausführung, dazu ein HINWEIS.
- **MCUs:** Die Werte hängen an der IO-Struktur (STM32: FT, FT_f, TT …, Spalte
  „I/O structure“ der Pin-Tabelle). Dafür bekommt `knowledge/pinmux/<familie>.json` je Pin
  ein Feld `io_structure`, gefüllt vom vorhandenen Mux-Extraktor. `pin_electrical` im
  STM32-Factsheet steht dann je Struktur statt je Pin
  (`pins_by_io_structure: ["FT*"]`).

### 2. Was schon da ist und genutzt wird

| Größe | Quelle heute |
|---|---|
| Netz und alle Pins daran | globales Netzmodell (blattübergreifend) |
| Pull-up erkennen (R zwischen Netz und Schiene) | `checklib` (2-Pol zwischen A und B), Potential-Tabelle für „Schiene/GND“ |
| Spannung der Schiene | `netlevels` (`net_attrs_functional.v_nom`) |
| Toleranz des Widerstands | `generic_parts` (`tolerance` aus dem part_name, z.B. `1%00`) |
| Pin-Rolle an MCU (Eingang/Ausgang/Open-Drain) | CubeMX-`.ioc` (`GPIO_Mode`, `GPIO_PuPd`, AF-Signal) |

### 3. Was neu im Projekt steht (Design-Intent, optional)

```yaml
design_limits:
  supply_tolerance: 0.05          # ±5 % auf v_nom, falls keine Min/Max-Angabe der Schiene
  temperature_grade: "V"          # übersteuert die Ausführung, wenn der Bestellcode schweigt
nets:                             # nur wo Tempo zählt (Open-Drain-Busse)
  I2C1_SDA: {rise_time_max: 300e-9, c_trace: 20e-12}   # oder bus: "I2C_FAST" -> Tabelle
```

Busstandards (I²C Standard/Fast/Fast+, MDIO, SMBus) mit `t_r,max` und `I_OL` gehören als
Allgemeinwissen zentral in den Code bzw. `knowledge/standards/`, nicht in das Projekt.

## Der Checker `pullup_check`

**Fachrolle:** Digital/Schnittstellen (in `docs/checker-landscape.md` eintragen).
Verdrahtung wie jeder Checker: reine `check()`-Funktion + Adapter + eine `Step(...)`-Zeile
in `app/checker_registry.py`. `needs=("model", "levels")`.

**Ablauf je Netz:**
1. **Finden:** Netze mit genau einem Widerstand zu einer Versorgungsschiene oder zu GND,
   dessen anderer Pin kein Leistungspfad ist. Teiler (zwei Widerstände) gehören
   `voltage_divider_check`, Serienwiderstände nicht hierher.
2. **Teilnehmer sammeln:** alle IC-Pins am Netz, je Pin `pin_electrical` (Factsheet
   bzw. MCU über `io_structure`), dazu die Pin-Rolle aus `.ioc`.
3. **Rechnen:** die Grenzen oben, Ergebnis = zulässiges Fenster
   `[R_min, R_max]` plus Reserve am gefundenen Wert.
4. **Befunde:**
   - Wert außerhalb des Fensters → Schwere aus der Kritikalität der Pin-Regel
     (FIX → FEHLER). Die Meldung trägt die Rechnung, z.B. „R83 = 499 k: V_high = 2,7 V −
     499k·1,01·4,2 µA = 0,58 V < VIH 1,89 V (ILI N11 4 µA Tab. 49, Ilkg D1.PC11 0,2 µA)“.
   - Reserve knapp (< `PULLUP_MARGIN`, z.B. 10 % der Schwelle) → HINWEIS.
   - Daten fehlen (Pin ohne `pin_electrical`, Schiene ohne Spannung) → HINWEIS
     „nicht berechenbar: Leckstrom von D1.PC11 unbekannt“. Das ist graceful degradation,
     kein Rateschluss.
   - Interner Pull-up vorhanden, externer fehlt, `holds_only: true` → Verweis auf die
     Pflichtregel (die „muss da sein“-Frage bleibt bei `required_parts`, siehe unten).
5. **Ausgabe:** Report-Abschnitt „Pull-up-Rechnung“ (eine Tabelle je Netz: Teilnehmer,
   Σ I_leak, schärfste VIH, Fenster, gefundener Wert, Reserve) und das Fenster als
   Eigenschaft am Widerstand im Bauteil-Panel.

**Rechenkern:** Die Ungleichungen werden eine Rechenvorlage (`capabilities/calc/
calctemplates/`, Prüfungen für DC-High, Anstiegszeit und Senke). Damit zeigt das Dock
„Rechnung“ die Rechnung mit eingesetzten Zahlen, und die Dimensionierung („welches R bei
4 µA?“) ist ein Vorschlag derselben Vorlage.

**Abgrenzung zu `required_parts`:** `required_parts` beantwortet weiter, **ob** ein Pull-up da
sein muss und **wohin** (CS# nach VCC, Pflicht). Die festen `value_si_min/max` entfallen
dort, sobald der Pin `pin_electrical` hat. Das Fenster kommt dann aus `pullup_check`
(„Ersetzen heißt entfernen“: kein Nebeneinander zweier Fenster für denselben Pin). Für
Pins ohne Elektrik-Daten bleibt das feste Fenster, bis sie nachgetragen sind.

**Compile-Schalter** (in `app/options.py` buchen): `PULLUP_MARGIN` (Mindestreserve),
`PULLUP_DEFAULT_GRADE` (schärfste Ausführung, wenn unbekannt), `PULLUP_C_TRACE_DEFAULT`
(Leitungskapazität je Teilnehmer für die AC-Grenze).

## Schritte

1. Schema `pin_electrical` in `docs/factsheet-schema.md`. S25FL064L (Tab. 48–50) und
   TPS388C06 (Open-Drain NIRQ/NRST/WDO) als erste Factsheets füllen.
2. `io_structure` in `knowledge/pinmux/stm32h5.json` (Mux-Extraktor) + STM32-Elektrik je
   Struktur.
3. `pullup_check` mit DC-Grenze (R_max/R_min), Report-Tabelle, Regression.
4. AC-Grenze (Anstiegszeit) für Open-Drain-Busse, Busstandards zentral.
5. Feste Fenster aus `required_parts` entfernen, wo `pin_electrical` greift.

## Offene Fragen

- Leitungskapazität: Pauschalwert je Teilnehmer, oder später aus dem Layout?
- Pull-down und Strap-Pins (Werte, die beim Reset gelesen werden): gleiche Rechnung mit
  VIL, aber zusätzlich der interne Pull des Bausteins als Gegenkraft. Gehört das in denselben
  Checker oder bleibt es bei `config_pin_check` (`value_straps`)?
