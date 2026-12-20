# Demo-Projekt: Embedded Controller

Offene Industrie-Steuerung im Hutschienen-Stil von Darcy Johnson, entworfen in
**Altium**: STM32G431 mit CubeMX-Konfiguration, je vier isolierte Analog- und
Digitaleingänge (0–5 V / 4–20 mA), zwei isolierte Analogausgänge, isolierte
Digitalausgänge, zwei Relais, isoliertes RS-485 (Modbus), RTC, EEPROM, SD-Karte,
Leistungsmessung, Versorgung 7–28 V.

- Original: <https://github.com/DarcyJProjects/embedded-controller>, Commit
  `b1885055035afc1717a5c7924db6746dd222b1df` (2026-10-08).
- Hardware-Lizenz: **CERN Open Hardware Licence v2 – Strongly Reciprocal**
  (CERN-OHL-S v2), Copyright © 2026 Darcy Johnson. Der Lizenztext liegt nach dem
  Abruf in `cad_input/LICENCE-CERN-OHL-S-2.0.txt`.
- Die CAD-Dateien sind **nicht** Teil von CircuitXaminer: `fetch_cad.py` lädt sie
  unverändert vom Original. CircuitXaminer liest sie nur und schreibt nie zurück.
- Laut Autor ein Lern- und Übungsprojekt, nicht nach Industrienormen geprüft oder
  zertifiziert. Die Befunde von CircuitXaminer sind keine Bewertung des Originals.

## Starten

```powershell
.venv\Scripts\python.exe example-projects\embedded-controller\fetch_cad.py
CircuitXaminer.cmd example-projects\embedded-controller\xaminer
```

`fetch_cad.py` lädt Altium-Projekt, die 16 Schaltplanblätter und die CubeMX-Datei nach
`cad_input/` (nicht versioniert); mit `--from <Ordner>` kopiert es aus einem
vorhandenen Klon.

## Inhalt

| | |
|---|---|
| `xaminer/project.cix` | Projektdatei: Altium-Projekt, CubeMX-Konfiguration, Beispiel-Konvention, Factsheet der MCU |
| `fetch_cad.py` | holt die Originaldaten |
| `cad_input/` | Originaldaten (nicht versioniert) |

Die Konvention `knowledge/customers/example_conventions.json` ist zugleich die Vorlage
für eine eigene.
