# Beispiel: Olimex ESP32-EVB (KiCad)

ESP32-Entwicklungsboard von OLIMEX Ltd., entworfen in **KiCad 7**: ESP32-WROOM-32E,
Ethernet (LAN8710A), USB-Seriell (CH340X), CAN, zwei Relais, Li-Po-Lader, microSD.

- Original: <https://github.com/OLIMEX/ESP32-EVB>, Ordner `HARDWARE/REV-L/`, Commit
  `a3ec2f448109cb8f35ce7cb21a027bb7c837ab61` (2026-01-19).
- Lizenz des Repositorys: **Apache-2.0** (nach dem Abruf in `cad_input/LICENSE`).
- Die CAD-Dateien sind **nicht** Teil von CircuitXaminer: `fetch_cad.py` lädt sie
  unverändert vom Original. CircuitXaminer liest sie nur und schreibt nie zurück.
- Befunde von CircuitXaminer sind keine Bewertung des Originals.

**Stand:** Das Projekt `xaminer/project.cix` ist eingerichtet; CircuitXaminer öffnet
das KiCad-Projekt direkt (`schematic_type: kicad`) und zeigt aus der `.kicad_pcb`
(`layout_type: kicad`) den Bestückungsplan und die Platinenansicht (Kupfer, Pads,
Lötstopp, Bestückungsdruck) mit wechselseitiger Markierung zum Schaltplan.

## Abrufen, öffnen, prüfen

```powershell
.venv\Scripts\python.exe example-projects\esp32-evb\fetch_cad.py
```

```powershell
.\CircuitXaminer.cmd example-projects\esp32-evb\xaminer
```

```powershell
.venv\Scripts\python.exe app\check_project.py example-projects\esp32-evb\xaminer
```

## Projektdatei

| Eintrag | Inhalt |
|---|---|
| `conventions` | `knowledge/customers/olimex_conventions.json`: IEEE-315-Kennbuchstaben plus die sprechenden Olimex-Präfixe (BUT, REL, FET, CON …); Lötbrücken an der Bibliothek `OLIMEX_Jumpers` (`part_kind`), LEDs an `OLIMEX_Diodes:LED…`; unbestückt = Wert `NA(…)` |
| `instances` | Factsheets für U1 TP4054, U2 TPS62A02A, U3 ESP32-WROOM-32E, U4 LAN8710A, U5 CH340X, U6 SIT1050T — jeweils das bestückte Teil laut Feld Value (U1/U5/U6 sind mit dem Symbol eines pinkompatiblen Bausteins gezeichnet) |
| `instances.U6.modes` | Design-Intent CAN_MODE = NORMAL (Pin S fest nach GND) |
| `pcb.solder_mask` | `red`: roter Lötstopplack wie das Original (Platinenansicht) |
| `inputs.layout` | die `.kicad_pcb` des Originals (`layout_type: kicad`): Bestückungsplan, Platinenansicht, Cross-Select |
| `power.rail_voltages` | +3.3VLAN = 3,3 V (hinter dem Schalter FET3; der Netzname nennt keine Spannung) |

## Was CircuitXaminer findet

Stand 2026-12-15 (Baseline von `app\regress.py`): 0 FEHLER, 3 WARNUNG, 9 HINWEIS,
1 ERKANNT, 19 Bestätigungen.

**Bestätigt** (Auszug):

- U2: der FB-Teiler R73/R75 mit V_FB = 0,6 V ergibt 3,287 V am Netz `+3.3V`.
- U3: 22 µF und 100 nF an 3V3, RC-Glied 10 kΩ/1 µF am Chip-Enable EN.
- U4: R39 = 12,1 kΩ an RBIAS, 2,2 µF an VDDCR, 100 nF an VDDIO.
- CR1 (50 MHz) treibt über R36 den Takteingang CLKIN des LAN8710A; Taktpegel und
  PHY-Versorgung liegen beide bei 3,3 V.
- U6: Pin S über R49 nach GND = Normalbetrieb, wie in der Projektdatei erklärt.
- U1: R8 = 2 kΩ an PROG (Ladestrom 500 mA).

Unbestückte Bauteile (`NA(…)`, z. B. C1, C3, R48, U8) bestätigen nichts.

**Befunde** (Auszug):

| Stufe | Befund | Einordnung |
|---|---|---|
| WARNUNG | U4 VDDCR: das Datenblatt nennt 1 µF und 470 pF parallel, gezeichnet sind 2,2 µF und 100 nF | Abweichung vom Datenblatt |
| WARNUNG | Relaisausgänge CON1/CON2 bilden eigene galvanische Domänen ohne GND-Symbol | richtig erkannt: potentialfreie Kontakte |
| HINWEIS | Entkopplung von U3 hängt nur über das Netz `+3.3V` am Modul, nicht am Pin gezeichnet | Zeichenstil |
| HINWEIS | BAT1, CON1/2, LAN1, MICRO_SD1, UEXT1: Stecker-Pins an automatisch vergebenen Netznamen (`Net-(…)`) | Schnittstelle im Schaltplan nicht benannt |
| HINWEIS | Library (OLIMEX) nicht in der Bauteil-DB | Library-Abgleich übersprungen |

Die Befunde sind Hinweise zum Nachprüfen, keine Bewertung des Originals. Die Factsheets
sind KI-recherchiert und noch nicht am Datenblatt gegengeprüft.

## Import selbst prüfen

```powershell
.venv\Scripts\python.exe example-projects\esp32-evb\verify_import.py
```

`verify_import.py` vergleicht den Import mit drei unabhängigen Referenzen:

| | Referenz | prüft |
|---|---|---|
| R1 | Netzliste von `kicad-cli` (KiCad installiert) | Pins je Netz, Netznamen, Bauteile und Werte |
| R2 | Textschicht des Hersteller-PDFs | Lage von RefDes, Werten, Labels und Pinnummern (Drehung/Spiegelung) |
| R3 | `kicad-cli sch upgrade` auf das neueste Format | dasselbe L1 aus beiden Formatversionen |

Ohne KiCad laufen nur R2 und die Unit-Tests (`tests/test_kicad_sch.py`).
`--sch <Datei.kicad_sch>` prüft einen beliebigen anderen Schaltplan gegen R1/R3.
