# mcu_pin_mapping_check – MCU-Pinning ↔ Schaltplan

Prüft, ob die in einem MCU-Konfigurationswerkzeug (aktuell **STM32CubeMX `.ioc`**)
zugewiesene Peripherie mit den **Netzen am MCU-Bauteil im Schaltplan (L1)**
zusammenpasst. Rein deterministisch, kein LLM.

## Datenfluss (vendor-agnostisch)

```
cad_input/<projekt>.ioc  ──►  pinmap-Adapter  ──►  McuPinConfig  ──►  mcu_pin_mapping_check
   (Hersteller-Format)      (Endung→Parser)     (normalisiert)      (Kern, gegen L1)
```

- **Adapter** (`capabilities/checks/pinmap/`): bilden ein Herstellerformat auf das
  normalisierte `McuPinConfig` ab. Registriert über die Datei-Endung
  (`.ioc → cubemx_ioc`). Ein neues Werkzeug = **nur ein neuer Adapter**, der Kern
  bleibt unverändert.
- **Kern** (`capabilities/checks/mcu_pin_mapping_check.py`): arbeitet ausschließlich auf
  `McuPinConfig` + L1 → kennt kein `.ioc`-Detail.

`McuPinConfig` je Pin: `port` (PA1), `signal` (Standardname, z. B. `I2C1_SCL`),
`label` (user label, optional – überschreibt den Standardnamen), `mode`, `peripheral`;
dazu `device{cpn,name,family,package,vendor}`, `clocks{hse_hz,lse_hz}`.

## MCU-Erkennung (mit Confidence)

Die MCU wird **automatisch** im L1 gefunden: bestes IC nach **Portnamen-Überlappung**
mit der Konfig (`PA1`, `PC11`, …), plus Familie/Package/Name als Zusatzindizien. Es
wird ein HINWEIS ausgegeben, z. B.:

> *MCU **D1** (STM32G431CBT6_LQFP48) der Konfig 'projekt.ioc' zugeordnet
> (automatisch) — Konfidenz **hoch**: 30/32 Portpins, Familie STM32H5, Package UFBGA169.*

Der L1-`pin_name` wird auf den **Basis-Port** normalisiert
(`PA13_40_JTMS_47_SWDIO_41_` → `PA13`, `PC14_45_OSC32_IN` → `PC14`).

**Override** (nur bei Bedarf, z. B. laufender Device-Wechsel STM32H573→H563, bei dem
der Name im Schaltplan noch abweicht) in `project.cix`:

```yaml
instances:
  D1:
    factsheet: "stm32h573.yaml"
    pin_map: "projekt.ioc"   # bindet diese Konfig fest an D1 (statt Auto-Detect)
```

## Erwarteter Netzname

> **erwarteter Netzname = user label, falls gesetzt, sonst Standard-/Signalname.**

CubeMX vergibt für jeden Pin einen Standardnamen (= Signal, z. B. `ETH_MDIO`,
`I2C1_SCL`). Ein *user label* überschreibt ihn nur. Das Schaltplan-Netz am Pin muss
diesem erwarteten Namen entsprechen.

## Prüfungen & Schweregrade

| Prüfung | Schwere |
|---|---|
| Netzname am Pin **≠ erwartet** (label sonst Standardname) | **FEHLER** |
| Package Konfig ≠ Schaltplan (Pinout ungültig) | **FEHLER** |
| Konfigurierter Pin auf **unbenanntem** Netz (`N#####`) | **WARNUNG** |
| Im Schaltplan **angeschlossen, aber nicht konfiguriert** (inkl. Debug/SWD/JTAG, Oszillatoren) | **WARNUNG** |
| **Konfiguriert, aber im Schaltplan nicht angeschlossen** | **WARNUNG** |
| **Doppeltes user label** über verschiedene Signale | **WARNUNG** |
| MCU-Zuordnung (Confidence) | **HINWEIS** |
| Device-Variante weicht ab, aber pinkompatibel (H563/H573, geplanter Wechsel) | **HINWEIS** |

Findings sind kanonisch (`main_ref` = MCU, `main_pin` = {refdes, Ball}, `tag` = Port),
gehen in die Gesamtbilanz, die `findings.json` und den grafischen FindingsDock
(Gruppierung nach MCU, Klick springt zum Pin).

## Bewusst NICHT hier (anderer Pfad)

- **Ohne Konfigurationsdatei** (kein CubeMX/kein `.ioc`, z.B. Microchip SAM) prüft
  [`mcu_pin_multiplexing_check`](mcu-pin-multiplexing-check.md) die Belegung gegen die
  I/O-Multiplexing-Tabelle des Datenblatts — Siliziumfähigkeit statt Konfiguration.
  Die Port-/Netz-Primitiven teilen sich beide Checker in `checks/mcupins.py`.

- **NRST / BOOT0** und andere **feste** Pins sind in CubeMX nicht konfigurierbar und
  fallen (als Nicht-Portpins) automatisch heraus. Ihre Pflichtbeschaltung
  (Pull-up, Kondensator, Boot-Widerstand) prüft **`pin_circuit_check`** über
  `power_topology.required_parts` im Factsheet.
- **Config-/Strap-Pins anderer ICs** (z. B. ADIN1100: Adress-/Modus-Widerstände) —
  gleiches Vorgehen wie `pin_circuit_check`, nur typischerweise **Widerstände statt
  Kondensatoren**: über `required_parts` (`kind: R`) im jeweiligen
  Factsheet abbilden. Eigener, wachsender Strang – nicht Teil dieses Checkers.

## Ausbau (Phase 2, offen)

- **Bus-Vollständigkeit**: I2C = SCL+SDA, UART = TX+RX, OCTOSPI/MII komplett
  konfiguriert **und** verdrahtet.
- **Takt-/Oszillator-Konsistenz**: `RCC.HSE_VALUE`/`LSE_VALUE` gesetzt ↔ Quarz im
  Schaltplan vorhanden (Verschärfung der „nicht konfiguriert"-WARNUNG).
- **TX/RX-Plausibilität**: Signal `UART9_TX` auf Netz `*_RX` → Vertauschung
  (überschneidet sich mit `interface_check`).
- **Weitere Adapter**: Microchip/TI/… – je ein Parser in `pinmap/`.

## Entwickler-Richtlinie (Schaltplan ↔ CubeMX)

- Netznamen am MCU-Pin = CubeMX-**user label** (bevorzugt) **oder** der
  CubeMX-Standardname. Beispiel: statt `I2C2_SCL` im Schaltplan entweder das Netz
  auf `I2C1_SCL` benennen **oder** in CubeMX das user label `I2C2_SCL` vergeben.
- Keine unbenannten Netze (`N#####`) an konfigurierten Pins – sprechenden Namen geben.
- Debug/SWD/JTAG **müssen** in CubeMX konfiguriert werden (SYS-Debug), nicht nur im
  Schaltplan verdrahtet.
- user label je Signal/Netz eindeutig halten.
