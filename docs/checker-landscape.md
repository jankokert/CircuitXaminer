# Checker-Landschaft — Bestandsaufnahme, Einteilung & Plan

*Einteilungs-Dokument: die Checker so schneiden, wie **verschiedene Fachexperten**
einen Schaltplan gegenlesen.*

> **Status.** Der damals fehlende `config_pin_check` ist gebaut
> (`capabilities/checks/config_pin_check.py`), ebenso der Analog-Checker
> (`analog_config_check`, seit 2026-12-16 als Rechnung, siehe
> [rechnungen-konzept.md](rechnungen-konzept.md)) und die
> Ausgliederung der Strap-/Modus-Prüfung aus `power_check`. Seit 2026-10-08 heißt
> `power_check` **`pin_circuit_check`** (Pin-Beschaltung): `config_pins` ist in
> `power_topology.required_parts` aufgegangen (ein Regelformat). Die Kapitel unten sind damit
> **Begründung der heutigen Aufteilung** (Namen dort Stand der Entstehung); offen sind nur die als *geplant* markierten
> Rollen (EMV, Netznamen-Lint). Aktuelle Checker-Liste: [`CLAUDE.md`](../CLAUDE.md).

## 1. Leitbild: „Mehrere Experten lesen den Schaltplan gegen"

Ein realer Schaltplan-Review verteilt sich auf **Fachrollen** — jede schaut auf
andere Dinge. Genau so sollen die Checker geschnitten sein: jede Rolle bekommt „ihre"
Prüfungen, damit Meldungen dorthin gehören, wo die zuständige Person sie erwartet, und
sich die Checker inhaltlich **möglichst wenig überschneiden**.

| Fachrolle | Schaut vor allem auf | Checker (heute / geplant) |
|---|---|---|
| **Versorgung / Power** | Entkopplung, Bulk, Pull-ups, Reset-RC, Vorwiderstände (jede Pflicht-Beschaltung je Pin), Versorgungs-Domänen (welche Netze müssen gleich/getrennt sein), Regler-Ausgangsspannung | `pin_circuit_check`, `voltage_divider_check` (Regler-FB) |
| **Analog** | Referenzen, Sense-/Monitor-Teiler, Filter, OPV-Rückkopplung, wertgesetzte Parameter (fsw, I-Limit) | `voltage_divider_check` (Sense); *geplant:* Analog-Berechnungen |
| **Digital / Schnittstellen** | Busse, Terminierung, Pull-ups, Schnittstellen-Netzwerke (I²C/UART/SPI/MDI) | `interface_check` |
| **Firmware / Integration** | Stimmt die MCU-Pinbelegung (CubeMX/IOC) mit dem Schaltplan überein? | `mcu_pin_mapping_check` |
| **Inbetriebnahme / Konfiguration** | Betriebsmodi über **Straps/Config-Pins**, BOOT-Auswahl — passt die **gewollte** Betriebsart zur Beschaltung? Status-LEDs wie erklärt beschaltet? | `config_pin_check`, `led_output_check` |
| **EMV / Takt** | ESD/TVS an Steckern, Takt/Oszillator, Entkopplungs-Nähe, Terminierung | `oscillator_check` (Quarzlast, Anschwingen, Taktpegel); *geplant:* ESD/Entkopplungs-Nähe |
| **CAD / Konsistenz** | Zeichnung ↔ Netzliste, Darstellung/Vollständigkeit, Netznamen-Konvention, Steckerbelegung ↔ führende Belegungsliste (Baugruppen-Schnittstelle) und Standard-Stecker (Kabel, SWD/JTAG, USB) | `import`, `zero_wire_pin_connection_check`, `potential_check`, `connector_pinout_check`; *geplant:* Netznamen-Lint |

### Technische Begründung im Hintergrund
Damit die Rollen sich technisch **sauber** trennen (und Checker nicht dasselbe zweimal
prüfen), liegt jeder Prüfung eine andere **topologische Grundfrage** zugrunde — die
Bausteine dafür stehen bereits in `checklib`: „was hängt an *einem* Pin?" (Stern),
„2-Terminal-Bauteil *zwischen A und B*?", „*Kette/Teiler* → Ersatzwert/Verhältnis?",
„Netze *gleich/getrennt*?", „*Zuordnung* Pin↔Netz?", „*globale* Propagation im Graph".
Zwei Prüfungen mit derselben Grundfrage **und** derselben Datenquelle prüfen im Kern
dasselbe → sie gehören zusammen oder klarer abgegrenzt. Diese technische Sicht ist
nachgeordnet; führend ist die Fachrollen-Einteilung oben.

## 2. Bestandsaufnahme (Inventar)

| Checker | Rolle | Datenquelle | Grundfrage | Anmerkung |
|---|---|---|---|---|
| `import` | CAD/Konsistenz | L1 `style_findings` | — | Adapter, keine Analyse |
| `zero_wire_pin_connection_check` | CAD/Konsistenz | L1 Berührpunkte | Pin-Koinzidenz | INFO |
| `potential_check` | CAD/Konsistenz | Potential-Tabelle (`potentials.py`) + L2-Domänen + FUNC | Masse/Versorgung ↔ Symbol | WARNUNG |
| `pin_circuit_check` | Power/Pin-Beschaltung | Factsheet + L1 | Stern **+** Netz-Identität | ein Regelformat `required_parts` (seit 2026-10-08, `config_pins` aufgegangen) |
| `interface_check` | Digital/Schnittstellen | Factsheet + L1 | Netzwerk (nodes/elements/relations) | Terminierung/Hybrid/Bus |
| `voltage_divider_check` | Power/Analog | L1 (+ Parts-DB) | Teiler-Reduktion | Regler-FB (Power) + Sense (Analog) |
| `mcu_pin_mapping_check` | Firmware/Integration | CubeMX-IOC + L1 | Zuordnung Pin↔Netz | liest `ETH.MediaInterface` |
| `zener_clamp_check` | Power | Potential-Tabelle + Bauteil-DB + Bauteilname + FUNC | Diode Versorgung↔Masse, Widerstand zu Quellknoten | Spannungsabfall, Verlustleistung im Leerlauf (Rechnung `zener_clamp`) |
| `oscillator_check` | EMV/Takt | Factsheet `oscillators:` + Bauteil-DB + FUNC | 2-Pol zwischen A und B + Stern je Knoten | Lastkapazität, gm_crit, Bypass-Pegel |
| `config_pin_check` | Inbetriebnahme/Konfig | Factsheet + L1 + project.cix | Strap→Modus | damals: kein Checker prüfte den Modus — inzwischen gebaut |

## 3. Aufräumen im Power-Checker

`power_check` erledigt heute dreierlei: (a) Entkopplung je Versorgungspin,
(b) **Netz-Identität** der Versorgungsdomänen (`require_same/different_net`, z. B.
EP=GND, DVDD≠AVDD), (c) `config_pins` (Reset-C, BOOT0).

- (a) **bleibt** — Kern der Power-Rolle.
- (b) **bleibt ebenfalls im Power-Checker.** Netz-Identitäts-Fragen treten vor allem
  bei der Versorgung auf und gehören fachlich zur Power-Rolle. (Keine eigene
  Baustelle daraus machen.)
- (c) **wird ausgegliedert** in den neuen `config_pin_check` — Betriebsmodus/Straps
  sind die Rolle „Inbetriebnahme/Konfiguration". *Ausnahme:* ein reiner Reset-C gegen
  GND ist Beschaltung, kein Modus → darf im Power-Checker bleiben; **BOOT0** ist ein
  Modus-Strap → wandert mit.

## 4. NEU: `config_pin_check` (Rolle „Inbetriebnahme/Konfiguration")

### Zweck
Prüft **Config-/Strap-Pins**, die den **Betriebsmodus** eines Bauteils festlegen, und
**verifiziert sie gegen den bewusst gewählten Modus in `project.cix`**. Das tut kein
anderer Checker: `project.cix`-Modi werden bislang nur zum **Regel-Gating** benutzt,
nie **überprüft**.

### Nur Verify (kein automatisches Schreiben)
Der Checker **prüft nur** und meldet handlungsleitend. Die gewollte Betriebsart bleibt
eine **bewusste menschliche Entscheidung** und Teil der Entwicklungsdoku („Wir setzen
IC xyz im Modus abc ein"). *Geplant (später):* ein **interaktiver Projekt-Steckbrief**
— pro Bauteil werden **alle** verfügbaren Optionen/Modi als Dropdown angeboten und dort
bewusst umgestellt; die Modus-Liste **wächst mit** (je Bauteil/Factsheet). Danach wird
erneut geprüft. Der Checker schreibt `project.cix` **nie** selbst.

### Beispiel ADIN1100 (aus Datenblatt Rev. C, S. 24–27 — belegt)
Alle HW-Config-Pins haben **interne Pull-downs**; „High" wird per **4,7 kΩ Pull-up**
gesetzt, „Low" per Pull-down, „Float" = Default. Die Strap-Pins sind
**Doppelfunktions-Pins** (im Betrieb MII/RMII-Signale, beim Reset als Strap gelesen):

| Modus | Strap-Pin(s) (geteiltes Signal) | Kodierung | Default |
|---|---|---|---|
| **MAC-Interface** | MACIF_SEL0 (RX_CLK), MACIF_SEL1 (RX_ER) | 00=RMII · 01=RGMII · 10=reserviert · **11=MII** (Tab. 21) | RMII |
| Sendeamplitude | TX2P4_EN (RXD_0) | 0=1,0&2,4 Vpp · 1=nur 1,0 Vpp (Tab. 19) | 1,0&2,4 Vpp |
| PHY-Adresse | PHYAD_0/1/2 (RXD_2/RXD_3/LINK_ST) | 3-Bit, 8 Adressen | 0x0 |
| SW-Power-Down n. Reset | SWPD_EN (RX_DV) | 0=power-down · 1=aktiv (unmanaged: **muss High**) | power-down |
| Leader/Follower | MS_SEL (RXD_1) | 0=follower · 1=leader | follower |
| Media-Converter | MEDIA_CNV (TXD_3) | 0=normal · 1=Converter (nur RMII) | normal |

**Konsequenz für Board A:** MII verlangt **MACIF_SEL0 = MACIF_SEL1 = 1**, also *RX_CLK
**und** RX_ER je 4,7 kΩ nach VDDIO*. Ohne diese Straps ist der ADIN real **RMII**
(interne PDs) — egal was der STM32 (IOC = MII) erwartet. Genau das soll der Checker
fangen.

### Factsheet-Erweiterung (Vorschlag, `config_pins:` v2)
```yaml
config_pins:
  - sets_mode: "MAC_INTERFACE"          # Modus aus dem modes:-Block
    straps: ["MACIF_SEL0", "MACIF_SEL1"] # kanonische Pin-Funktionen (Alias-fähig)
    default: "RMII"                       # bei Float (interne PDs)
    encoding:                             # Option -> Soll-Zustand je Strap
      RMII:  {MACIF_SEL0: low,  MACIF_SEL1: low}
      RGMII: {MACIF_SEL0: high, MACIF_SEL1: low}
      MII:   {MACIF_SEL0: high, MACIF_SEL1: high}
    high: {pull: up,   to_net: "VDDIO", r_display: "4.7k"}
    low:  {pull: down, to_net: "GND"}     # oder interner PD (Float)
    criticality: "FIX"
    sources: [{cite: ADIN1100_datasheet, at: {table: 21, page: 26}}]
```
(BOOT0 analog: `sets_mode: BOOT`, ein Strap, low=Main-Flash/high=System-Bootloader.)

### Prüf-Logik
1. **Ist-Zustand** je Strap aus der Schaltung ableiten: Pull-up/-down (R nach
   VDDIO/GND), Direktverbindung oder **Float** (kein externer R). **Float →
   interner Default** annehmen (interner PD) **und HINWEIS** „Modus nur durch internen
   PD/MCU bestimmt" ausgeben.
2. **Ist-Option** über die `encoding` rückwärts bestimmen.
3. **Soll-Option** = `project.cix` `instances[ic].modes[<mode>].choice`.
4. Vergleich:
   - Ist == Soll → **OK** (optional HINWEIS „Modus verifiziert").
   - **Ist ≠ Soll → FEHLER**: „Strap ergibt **RMII**, project.cix sagt **MII** — angleichen."
   - Strap widersprüchlich/mehrdeutig → **WARNUNG**, handlungsleitend: „Für Soll=MII
     setze RX_CLK **und** RX_ER je 4,7 kΩ nach VDDIO (MACIF_SEL0/1=1)." → so lassen sich
     die Board-A-Straps „nach Anweisung" nachbauen und dann erneut prüfen.
   - Modus im Bauteil vorhanden, aber **nicht in `project.cix` deklariert** →
     **WARNUNG** „intended mode für <Modus> nicht deklariert" (treibt den bewussten
     Entwicklungs-Steckbrief; Ist-Zustand wird mitgemeldet).

**BOOT0 (STM32):** als Modus `BOOT` in `project.cix` (z. B. MAIN_FLASH /
SYSTEM_BOOTLOADER), Factsheet kodiert den BOOT0-Strap (low/high) → verify wie ADIN.
Zusätzlich **Präsenz-Pflicht**: ein **floatendes** BOOT0 (kein definierter Pegel) ist
immer ein Befund (Boot-Verhalten sonst undefiniert).

### ETH-Ende-Konsistenz (dein konkreter Fall)
Der STM32 hat für das MAC-Interface **keinen** Strap — der Modus steht in der IOC
(`ETH.MediaInterface = HAL_ETH_MII_MODE`). Der Checker prüft für ein **Link-Interface**
die **Übereinstimmung beider Enden**: STM32-IOC (via `pin_mapping`-Adapter) ↔
ADIN-Straps/`project.cix`. STM32=MII ↔ ADIN=RMII → **FEHLER**.

### Findings
Kanonisch, `main_ref` = IC, `main_pin` = Strap-Pin, `tag` = Modus, Level je
`criticality`; Meldung immer handlungsleitend.

## 5. Weitere Config-Pin-Beispiele (deine Frage)

- **STM32**: BOOT0 (Boot-Quelle; auf H5 dediziert).
- **PHYs/Transceiver**: MAC-Interface-/Adress-/Duplex-Straps (wie ADIN).
- **I²C-Bausteine**: ADDR0..n (Adresse per Pegel oder Widerstands-Kodierung).
- **Isolatoren/CAN/RS-485**: MODE, Slope/RS, Terminierungs-Enable.
- **Speicher/Flash**: WP/HOLD/Adress-Straps.
- **Referenzen/ADC**: Referenz-Select, Range-Straps.
- **DC/DC (Modus-Straps)**: MODE/SYNC (PWM/PFM) — **wertgesetzte** Parameter (fsw via
  R93, I-Limit) gehören dagegen zur **Analog-Rolle** (s. §6), nicht hierher.
- **Allgemein**: „1-aus-N per Widerstandswert" (ID-/Options-Widerstand).

## 6. Wertgesetzte Parameter (R93/fsw) — bewusst NICHT im Config-Pin-Checker

Ein Widerstand/Kondensator, der über eine **Formel** einen Parameter setzt (R93 →
Schaltfrequenz, R_ILIM → Strombegrenzung, C_SS → Soft-Start-Zeit), ist fachlich **Analog**.
Anders als der Teiler kommt der **Soll aus dem Design-Intent** (`project.cix`), nicht aus
dem Schaltplan → eigener Checker **`analog_config_check`**: er findet das Passiv am Pin
und bindet eine Rechenvorlage aus dem Factsheet (`analog_config:`, siehe
[factsheet-schema.md](factsheet-schema.md) §5); Soll als Annahme in `calculations:`.
Nicht in `config_pin_check`.

## 7. Zukünftige Checker (Roadmap, je Fachrolle)

| Kandidat | Rolle | Quelle/Grundfrage | Nutzen |
|---|---|---|---|
| **Analog-Berechnungen** | Analog | Formel + Werte | OPV-Rückkopplung, fsw (R93), I-Limit, Filter |
| **unused/floating pins** | Firmware/Power | Factsheet + Zuordnung | unbeschaltete Eingänge, DNC verletzt |
| **Bus-Vollständigkeit/Pull-ups** | Digital | Stern + Factsheet | I²C SCL+SDA-Pull-up, TX/RX-Paar, diff. Paare |
| **ESD/TVS an Steckern** | EMV | Stern an externen Netzen | Schutzbeschaltung |
| **Takt/Oszillator** | EMV/Power | Stern/Formel | Load-Caps, HSE/LSE vorhanden+konfiguriert |
| **Netznamen-Lint** | CAD/Konsistenz | Netznamen | Konvention, sprechende Namen |
| **Cross-Domain/Level-Shift** | Digital | Netz-Identität + Domänen | Signal zwischen Domänen ohne Pegelwandler |

## 8. Schaltplan-Review — Abdeckungs-Landkarte

Was ein Review abdecken muss → welche Rolle/welcher Checker: Versorgung & Entkopplung
(Power), Referenzen/Teiler (Power/Analog), **Betriebsmodi/Straps/BOOT (Inbetriebnahme
— neu)**, MCU-Pinbelegung (Firmware), Schnittstellen/Terminierung/Bus-Pull-ups
(Digital), Versorgungs-Domänen (Power), unbenutzte Pins (Firmware/Power), Takt/ESD
(EMV), Reset/Boot (Power/Inbetriebnahme), Namens-/
Darstellungskonvention (CAD). Sichtbare Lücken heute: **Konfiguration/Modus**,
Analog-Berechnungen, unused-pins, Bus-Vollständigkeit, Takt, EMV.

## 9. Umsetzungsreihenfolge

1. **`config_pin_check` v1 — Verify:** diskrete Straps → Modus, Abgleich `project.cix`
   (ADIN MACIF_SEL0/1, TX2P4_EN; **STM32 BOOT0**). Handlungsleitende Meldungen.
2. **ETH-Ende-Konsistenz** (STM32-IOC ↔ ADIN-Modus).
3. **`config_pins` aus `power_check` herauslösen** (BOOT0 → neu; Reset-C bleibt Power).
4. **Factsheet-Schema `config_pins:` v2** dokumentieren + ADIN-Straps eintragen.
5. *(später)* grafischer `project.cix`-Editor; Analog-Berechnungs-Checker (R93 etc.).

## 10. Geklärte Entscheidungen (Stand vor dem Bau)

- **Nur Verify**, kein Auto-Write. Späterer **interaktiver Projekt-Steckbrief**
  (Dropdowns je Bauteil, Modi wachsen mit) — kein YAML-Editor.
- **Float-Strap** → interner Default annehmen **+ HINWEIS**.
- **Nicht deklarierter Modus** (Modus im Bauteil, aber nicht in `project.cix`) →
  **WARNUNG** (Ist-Zustand mitgemeldet).
- **BOOT0** → Modus `BOOT` in `project.cix` **+ Präsenz-Pflicht** (floating = Befund).
- **ETH-Ende-Konsistenz** (STM32-IOC ↔ ADIN-Modus) ist **Teil von v1**.
- `config_pins` aus `power_check` **ausgliedern** (Reset-C bleibt Power).
- **Netz-Identität** bleibt im Power-Checker.
- **R93/wertgesetzte Parameter** vorerst raus → später Analog-Berechnungs-Checker.

**v1-Umfang:** ADIN-Straps (MACIF_SEL0/1, TX2P4_EN, …) + STM32 BOOT0, Verify gegen
`project.cix`, ETH-Ende-Konsistenz, handlungsleitende Meldungen; `config_pins` aus
`power_check` herauslösen; Factsheet-`config_pins:` v2 + ADIN-Straps eintragen.
