# Grund-DB der Bauteile — Lizenz und Herkunft

Gilt für `knowledge/parts/parts_seed.json`, die Grund-DB, die CircuitXaminer beim
ersten Start in eine leere Bauteil-Datenbank einspielt.

## Lizenz

© 2026 Jan Kokert. Die Grund-DB steht unter der
**Creative Commons Namensnennung 4.0 International** (CC BY 4.0),
<https://creativecommons.org/licenses/by/4.0/deed.de>.

Bei Weitergabe oder Weiterverwendung genügt als Namensnennung:
„Bauteildaten: CircuitXaminer-Grund-DB, © Jan Kokert, CC BY 4.0“ samt Verweis auf das
Repository.

Der Programmcode steht weiterhin unter der GPL-3.0 (siehe [`LICENSE`](../../LICENSE));
diese Datenlizenz betrifft nur die Grund-DB.

## Herkunft

Jeder Eintrag trägt sein Herkunftsfeld `source`:

| `source` | Anteil | Herkunft |
|---|---|---|
| `parts_list` | rund 2.650 | eigene Bauteilliste: Herstellerteilenummer, Hersteller, Gruppe, Kurzbeschreibung und Kennwerte, von Hand gepflegt |
| `digikey` | rund 620 | Kennwerte, Kurzbeschreibung, Lebenszyklus sowie Datenblatt- und Produkt-URL, abgerufen über die DigiKey-Produkt-API |
| `manual` | rund 20 | Kennwerte von Hand aus den Datenblättern der Hersteller |

Die Einträge aus `digikey` sind technische Fakten (Kennwerte, Gehäuse,
Lebenszyklus) und Verweise; die Rechte an den zugrunde liegenden Herstellerangaben und
Beschreibungstexten bleiben bei den Herstellern bzw. bei DigiKey. Wer die Daten
weiterverwendet, beachtet bitte zusätzlich deren Bedingungen. DigiKey ist eine Marke
der Digi-Key Corporation; CircuitXaminer steht in keiner Verbindung zu DigiKey.

## Ohne Gewähr

Die Daten sind nach bestem Wissen zusammengestellt, aber nicht geprüft oder
freigegeben. Maßgeblich ist immer das aktuelle Datenblatt des Herstellers. Lebenszyklus
und Verfügbarkeit geben den Stand zum Zeitpunkt des Abrufs wieder.

## Aktualisieren

Die Datei entsteht aus einer Bauteil-DB mit
`.venv\Scripts\python.exe capabilities\parts\partsdb\cli.py export-seed` und wird mit
`import-seed` eingespielt.
