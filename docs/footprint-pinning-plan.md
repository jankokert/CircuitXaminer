# Footprint und Pinning prüfen — Plan

Status: **[K/P]** Etappen 1–3 umgesetzt (2026-12-18; Etappe 3 seit 2026-12-19 gegen das
Bonding im Factsheet, Online-Quelle nur Puffer — siehe Nachtrag 2026-12-19), Etappen 4–5 offen. Erweitert
`package_check`.

## Anlass

Ein Board, drei Crowbar-Thyristoren (Littelfuse S4X8BS, Crowbar einer Versorgung):

| | Befund |
|---|---|
| Library-Name | Typ + `SOT89` + Kennwerte — Gehäuse SOT-89 |
| Footprint im Layout | `SOT89_TO-243-AA`, Pads 1–3 im Raster 1,5 mm, Pad 4 (Lasche) 3,75 mm daneben — **richtiges Gehäuse** |
| Symbol-Pinning | 1 = K, 2/4 = A, 3 = G — **abgeschrieben aus dem Pinning eines anderen Gehäuses** (TO-252, altes Datenblatt S. 10) |
| Datenblatt | Digikey verlinkt unter S4X8BSRP die alte Revision; unter S4X8BS1RP die neue, die auf S. 1 das gespiegelte Pinning SOT-223 ↔ SOT-89 zeigt |

Name und Zelle stimmen, das Pinning nicht — kein heutiger Prüfschritt merkt das. Bei einer
Crowbar-Barriere heißt das: die Schutzfunktion fehlt. Der Fehler ist typisch für alle
Gehäuse, deren Pinning je Hersteller oder Gehäusevariante wechselt (SOT-89/SOT-223/DPAK bei
Thyristoren und Reglern, SOT-23 bei FETs GSD/GDS, LDO-Familien mit Ein-/Ausgang vertauscht).

## Die Kette: drei Ebenen

```
Library-Teil ──► Bauteil (MPN, Bauteil-DB) ──► Gehäuse laut Bestellschlüssel/Digikey
     │                                                   │
     ├─ Footprint-Name ─► (1) Normalisieren ─► kanonisches Gehäuse ◄─┘  Vergleich Familie/Pins/Größe
     │                                                   │
     ├─ Zelle im Layout ─► (2) Geometrie ─► passt die Zelle zum Katalog-Gehäuse?
     │                                       Pad-Nummer ↔ Anschluss-Position im Gehäuse
     │
     └─ Symbol-Pins (Nummer → Name) ─► (3) Pinning ─► Funktion je Anschluss laut Datenblatt
```

Jede Ebene setzt die vorige voraus: ohne kanonisches Gehäuse keine Sollgeometrie, ohne
geprüfte Pad-Nummerierung kein belastbarer Pinning-Vergleich. Scheitert eine Ebene, prüfen
die folgenden nicht und es gibt einen Befund „nicht prüfbar, weil …“ (graceful degradation).

### (1) Normalisieren: Footprint-Name → kanonisches Gehäuse

Heute: `packages.from_footprint` mit den Regeln `footprint_naming` der Konvention, nur für
`kind == IC`, Familien aus `packages.FAMILIES` (ohne SOT-89, DPAK nur als TO252).

Neu:
- **Gehäuse-Katalog** `knowledge/standards/packages.yaml` (Branchenwissen, wie
  `connectors.yaml`): je Gehäuse eine kanonische ID, Synonyme und Normbezug —
  `SOT89-3`: Synonyme SOT-89, SOT89, TO-243AA, TO-243-AA, SC-62, „PK“; JEDEC TO-243 AA;
  IPC-7351-Name `SOT89`. Der Abgleich ignoriert Bindestriche, Groß/klein, Reihenfolge
  der Token (`SOT89_TO-243-AA` = `TO243AA_SOT89`) über eine Token-Normalisierung.
- `packages.FAMILIES` und `_DIGIKEY` wandern in den Katalog (Ersetzen heißt entfernen);
  `packages.py` behält nur die Logik.
- Die Konventions-Regeln `footprint_naming` bleiben für die *hauseigene* Benennung
  (Körpermaß im Namen, Pinzahl); was ein Standardname ist, erkennt der Katalog ohne Regel.
- Geltungsbereich: alle bestückten Bauteile mit Halbleitergehäuse (IC, Transistor,
  Thyristor, Diode, Regler), nicht nur `IC`. Passive Chips (0402 …) später.

Befunde: Footprint-Name nicht lesbar → kein Befund, aber Lücke in der Prüfabdeckung;
Familie/Pinzahl ≠ Bestellschlüssel → WARNUNG (wie heute).

### (2) Geometrie: passt die Zelle zum Gehäuse?

Quelle: Layout-Modell (`components[].pins` mit Nummer und Lage, `surface.pads` mit Form
und Größe). Je Bauteil die Pads in die Zellen-Koordinaten zurückdrehen (Winkel,
Spiegelung bei `bottom`).

Der Katalog nennt je Gehäuse die **Anschlüsse mit Nennlage** (relativ, mm) und deren
Kennung nach Norm/Datenblatt-Zählung: SOT-89 = drei Beine im Raster 1,5 mm, Lasche
gegenüber, mit Pin 2 verbunden. Geprüft wird:
- Anzahl der Pads und Raster (Toleranz z.B. 0,1 mm), Lasche/Exposed Pad vorhanden;
- **Pad-Nummer ↔ Anschluss**: liegt Pad „1“ dort, wo das Gehäuse Pin 1 hat? Ein
  spiegelverkehrt nummerierter Footprint fällt hier auf, nicht erst beim Pinning.
- optional Padgröße gegen IPC-7351-Spanne (HINWEIS, nicht WARNUNG).

Im Anlassfall: **PASS** (Bestätigung OK).

Befunde: Raster/Padzahl falsch → WARNUNG; Nummerierung gespiegelt → FEHLER; ohne Layout
oder ohne Katalog-Geometrie → nicht prüfbar.

### (3) Pinning: Funktion je Anschluss

Vergleich **Symbol-Pin (Nummer → Name/Rolle) ↔ Datenblatt-Pinning des Gehäuses**.
Die Pin-Rollen kennt der Import schon (Thyristor: anode/cathode/gate, Transistor
B/C/E bzw. G/D/S, IC: Pin-Name); verglichen wird über die Rolle, nicht über den
Netznamen oder den Zeichentext.

Datenmodell (Factsheet, neuer Abschnitt `pinouts:`), je Gehäuse-Option:

```yaml
part_number: "S<voltage>X8<type>S[<variant>][RP]"
part_options:
  package: …                      # S = SOT-89 (+ specs)
pinouts:
  SOT89-3:                        # kanonische Gehäuse-ID aus dem Katalog
    when: {package: "S"}          # gilt für diese Optionswerte
    pins: {"1": K, "2": A, "3": G, "tab": A}   # Anschluss laut Gehäuse-Zählung → Rolle
    sources: [{cite: Sxx8xSx_datasheet_RevB, at: {page: 1, figure: "Pin-out"}}]
  SOT223-3: …
```

- Die Schlüssel sind **Anschlüsse des Gehäuses** (Katalog-Zählung), nicht Pad-Nummern
  der Library — die Brücke Pad → Anschluss liefert Ebene 2. Damit ist das Pinning
  unabhängig von der hauseigenen Pad-Nummerierung (Lasche = 4 oder = 2).
- Die heutige Pin-Liste (`pins:` mit `pin_numbers`) ist gehäuseabhängig, ohne es zu
  sagen. Für ICs mit mehreren Gehäusen wird `pin_numbers` je Gehäuse (`pinouts`) geführt;
  `pins:` behält Name, Typ, Beschaltung.
- Für Diskrete reicht ein **schlankes Factsheet** (Kopfdaten + `part_options.package` +
  `pinouts`); die übrigen Abschnitte entfallen.

Befunde: Rolle am Anschluss falsch → **FEHLER** (mit Zitat und Revision); Bauteil ohne
Pinning-Daten → Lücke in der Prüfabdeckung (Dock „Factsheet“: „Pinning ungeprüft“), kein
Befund; widersprüchliche Quellen → WARNUNG mit beiden Zitaten.

## Datenbasis Pinning

| Quelle | Stärke | Schwäche |
|---|---|---|
| Datenblatt (PDF) | maßgeblich, zitierbar mit Revision | Fehler/Mehrdeutigkeit wie im Anlass; Erfassung durch die KI, Mensch bestätigt |
| CAD-Modelle (Ultra Librarian, SamacSys/Component Search Engine, SnapEDA) | maschinenlesbar, Pin-Namen + Pad-Nummern | Konto/API nötig, Lizenz; oft selbst aus dem Datenblatt abgeschrieben (gleicher Fehler) |
| KiCad-Bibliothek (CC-BY-SA) | Gehäuse-Geometrie und Standard-Pinning vieler Diskreter | nicht je MPN |
| Octopart/Nexar | Datenblatt-Links, Gehäuse | kein Pinning |

Vorschlag: **Datenblatt als Quelle der Wahrheit**, erfasst über einen Skill (wie
`bauteile-anreichern`: „Erfasse das Pinning von <MPN>“ → Datenblatt laden, Revision im
Katalog pinnen, `pinouts` mit Seite/Abbildung schreiben, `factsheet_status: KI-erfasst`).
CAD-Anbieter später als **Zweitquelle** zur Gegenprobe; zwei unabhängige Quellen erhöhen
die Konfidenz, Widerspruch wird gemeldet.

## Datenblatt-Revision im Projekt (Nachweis)

Für Safety-Projekte muss nachvollziehbar sein, **welche Revision dem Entwurf zugrunde
lag** und welche der Prüfung — damit sich ein Pinning-Fehler als Datenblattfehler
(„Tippfehler“) belegen lässt.

Vorhanden: Katalog mit Revision + sha256 (`documents.yaml`), Team-Verzeichnis je Projekt
(`inputs: datasheets:`), *Projekt → Team* kopiert Datenblätter dorthin.

Neu:
- **Datenblatt-Stand des Projekts**: je Projekt-Bauteil die verwendete Revision mit
  sha256 festschreiben (Datei im `xaminer/`, versioniert mit dem Projekt), die PDF liegt im
  Team-Verzeichnis. Spätere Revisionen ersetzen nichts, sondern stehen daneben.
- Revisionen eines Dokuments mit **Errata-Vermerk** im Katalog: „Rev. A, S. 10: Pinning
  TO-252 für alle Gehäuse dargestellt; korrigiert in Rev. B, S. 1“ — der Befund nennt beide.
- Nachweis/Report: Pinning-Bestätigung mit Dokument, Revision, Seite.

## Integration in die App

| Ort | Inhalt |
|---|---|
| Report / Befunde-Dock | Befunde je Ebene (`PACKAGE_*`, `FOOTPRINT_GEOMETRY_*`, `PINOUT_*`), Quelle öffnen ▸ Datenblatt auf der Seite |
| Eigenschaften (Abschnitt Bauteil) | Footprint (gibt es) + kanonisches Gehäuse + Ampel je Ebene |
| Dock „Factsheet“ | Abschnitt `pinouts`: Tabelle Anschluss · Symbol-Pin · Rolle laut Datenblatt · Status |
| Bestückungsplan | Ebene „Pinning“: Rolle je Pad (A/K/G, Pin-Namen) an den Pads, falsche rot; Cross-Select zum Symbol-Pin |
| Literatur | Datenblatt-Stand des Projekts, Errata, neue Revision verfügbar |
| Nachweis | Pinning bestätigt mit Revision |

## Etappen

1. **Katalog + Normalisieren** *(umgesetzt 2026-12-18)*: `knowledge/standards/packages.yaml`
   (Familien mit Art `leaded/nolead/tab/array`, `either`, Standardnamen, Digikey-Präfixe),
   `packages.py` liest ihn, `from_standard_name` erkennt Standardnamen in beliebiger
   Token-Reihenfolge; Geltung `IC` + `SEMI`. Familien mit Lasche (SOT-89, SOT-223, DPAK,
   D2PAK) vergleichen keine Pinzahl. Regression: nur neue Bestätigungen für Halbleiter;
   der Anlassfall wird als SOT-89 bestätigt.
   Ergänzt: **Bauteilname als dritte Quelle** — trägt er einen Standardnamen als Token
   (`N25Q064A11E_SO8_NOR`), wird dessen Familie immer gegen Footprint bzw. Zelle
   verglichen (Pinzahl nicht: „DFN3“ = 3 × 3 mm). Wirkt ohne Bauteil-DB-Bezug.
2. **Geometrie** aus dem Layout *(umgesetzt 2026-12-18)*:
   [`footprint_geometry.py`](../capabilities/checks/footprint_geometry.py). Sollage im
   Katalog (`geometry`: `rows` dual/quad, `pitch`, feste `variants` je Pinzahl, `tab`).
   Die Pads werden um die Platzierung zurückgedreht und in acht Lagen (4 Drehungen ×
   gespiegelt) gegen die Sollage gelegt; geprüft werden Padzahl je Reihe und Lage entlang
   der Reihe (±0,12 mm, Lasche ±0,35 mm), quer zur Reihe nicht (Land Pattern verschieden).
   Erst dann die Nummern: passt nur eine gespiegelte Lage → FEHLER spiegelverkehrt (die
   Unterseite gleicht die Spiegelung aus), sonst falsche Nummern → FEHLER; Raster/Lage →
   WARNUNG; Reihen ungleich besetzt bei passendem Raster (ausgesparte Hochvolt-Pins) →
   ERKANNT, nicht geprüft. Die Zelle kommt aus dem Layout (`ctx.layout()`), ihr Name wird
   wie der Library-Footprint gelesen. Ergebnis Pad-Nummer → Anschluss in
   `ctx.data["package_terminals"]` für Etappe 3. Nicht geprüft: Padgrößen, Körpermaß.
3. **Pinning aus Online-Quellen** *(umgesetzt 2026-12-18)*:
   - Abruf in der App über Bauteile ▸ Pinning online holen … ([`app/pinout_fetch_dialog.py`](../app/pinout_fetch_dialog.py):
     Halbleiter des Projekts mit Stand im Puffer, Quelle und Umfang vor dem Abruf genannt,
     Protokoll, Abbrechen) bzw. auf der Kommandozeile. MPN: zuerst die des Bauteils
     (`partmap.instance_mpn`: Schaltplan-Attribut, `part_mpns`, Override), sonst die des
     Library-Teils. Stand je Bauteil im Panel „Eigenschaften“, Abschnitt Pinning
     (`part_props.pinning_group`; die Pin-Liste zeigt nur das Dock „Factsheet“)
     [`app/pinout_fetch.py`](../app/pinout_fetch.py) `<xaminer> [--mpn …] [--refresh]`
     über [`partsdb/easyeda_pinout.py`](../capabilities/parts/partsdb/easyeda_pinout.py):
     Suche MPN → LCSC-Nummer (exakt; sonst Varianten mit gleichem Anfang, gewählt nach der
     Gehäusefamilie des Library-Footprints; Verpackungs-Suffix wird abgeschnitten), dann
     Symbol-Pins und Footprint-Pads (EasyEDA-y nach unten → gespiegelt). Pause 3 s je
     Abruf; HTTP 403 bricht ab, gespeichert ist jeder Abruf einzeln (auch „nicht gefunden“).
   - Ablage Tabelle `part_pinouts` (MPN, Quelle, LCSC-Nummer, Footprint-Name, Pins, Pads,
     Prüfsumme, Abrufdatum) über `set_pinout`/`get_pinouts` — nicht in der Grund-DB: die
     EasyEDA-Bibliothek gehört JLCEDA, wir nutzen sie nur zur Prüfung.
   - Vergleich [`pinning.py`](../capabilities/checks/pinning.py) **je Gehäuse-Anschluss,
     nie je Nummer**: CAD-Anbieter nummerieren abweichend (BC817 bei EE Concierge: Pad 1 =
     Kollektor). Brücke Pad → Anschluss für beide Seiten über die Lage
     (`footprint_geometry.terminal_map`: Normnummern, sonst einzige ungespiegelte Lage;
     symmetrische Gehäuse ohne Normnummern → nicht bestimmbar). SOT-89 mit Lasche und
     Mittelbein als EIN Pad wird erkannt (`tab.same_as`).
   - Namen gleich bei gemeinsamem Wort oder gleicher Rolle (K/KATHODE, G/GATE, C = Kollektor
     oder Kathode, GND/VSS, VCC/VDD). **Vertauscht** (beide Namen sitzen bei der Quelle am
     jeweils anderen Anschluss) → FEHLER `PINNING_MISMATCH`; nur anders benannt → HINWEIS
     `PINNING_NAMES`; zwei Quellen uneinig → WARNUNG `PINNING_SOURCES`; passt → Teil der
     Bestätigung mit Quelle, LCSC-Nummer und Abrufdatum. Quellen mit anderer
     Gehäusefamilie zählen nicht.
   - Ergebnis im Anlassprojekt: V87/V89/V91 FEHLER (Bein 1 K ↔ G vertauscht), 30 Halbleiter
     bestätigt (SOT-23/SC-70/SOT-23-6, SOT-23-5, LQFP-64).
   - Noch nicht: zweipolige Gehäuse (SOD, MELF — symmetrisch, die Kathode erkennt man nur
     an der Markierung) und Familien ohne Katalog-Geometrie (DFN2020-3, SOT-723); Teile
     ohne verknüpfte MPN; das Factsheet-`pinouts:` für geprüfte Korrekturen.
3b. **Wicklungen mehrpoliger Passiver** *(umgesetzt 2026-12-18)*: Factsheet-Abschnitt
   `windings:` (`function`, `coils` mit Pin-Paar und Wicklungsanfang), gefunden über die
   Teilenummer wie der Bestellschlüssel; `package_check.check_windings` prüft
   stromkompensierte Drosseln über die Seite (Netz mit Stecker-Pin). Anlass: Z1
   (CC2824E474R-10) — Symbol nimmt die Wicklungen 1–2/4–3 an, laut Datenblatt Rev. H sind
   es 1–4/2–3; die Wicklung 1–4 liegt zwischen LINE_N und LINE_P → FEHLER auf beiden
   Boards mit dieser Schaltung. Die Wicklungen sind zugleich Gleichstrompfad der
   funktionalen Spannungsebene (`checklib.level_preserving`, umgesetzt 2026-12-18); das
   Ex-Fehlermodell nimmt die Drossel weiter als Ganzes leitend an. Offen: Übertrager.
4. **Skill „Pinning erfassen“** + Datenblatt-Stand im Projekt + Errata im Katalog.
5. Zweitquelle CAD-Anbieter (Konto/API klären), Padgrößen gegen IPC-7351.

## Entscheidungen (2026-12-18)

1. **Ein Checker:** alle drei Ebenen in `package_check` (Titel „Gehäuse, Footprint und
   Pinning“); spätere Ebenen prüfen nur, wenn die vorige passt. Drei Befund-Tag-Familien.
2. **Pinning im Factsheet:** neuer Abschnitt `pinouts:` je Gehäuse-Option; für Diskrete
   ein schlankes Factsheet.
3. **Quellen:** Datenblatt per KI-Skill (Quelle der Wahrheit, Mensch bestätigt) und
   CAD-Anbieter als Zweitquelle zur Gegenprobe. KiCad-Bibliothek und Eingabe in der App
   vorerst nicht.
4. **Datenblatt-Stand im Projekt:** später behandeln (Abschnitt oben bleibt Entwurf).

### Nachtrag 2026-12-18: Online-Dienste als Hauptquelle (ersetzt Punkt 3)

5. **Pinning primär online:** zuerst **EasyEDA/LCSC** (frei, ohne Schlüssel, inoffizielle
   Schnittstelle wie easyeda2kicad; MPN → LCSC-Nummer über deren Suche) und **Nexar
   (Octopart)** (GraphQL, Token; CAD-Modelle über den Marktplatz, Zugang noch einzurichten).
   Beide liefern Symbol-Pins (Nummer → Name) und Footprint-Pads — die Pads dienen
   zugleich als zweite Sollage für Ebene 2.
6. **Ablage:** Rohdaten je MPN in der Bauteil-DB (Quelle, Abrufdatum, Prüfsumme),
   automatisch befüllt; `pinouts:` im Factsheet nur für geprüfte Einträge und
   Korrekturen — es geht vor.
7. **Datenblatt = Bestätigung:** das Online-Pinning prüft automatisch (Befund nennt
   Quelle und Abrufdatum); für den Nachweis bestätigt ein Mensch gegen Datenblatt und
   Revision. Zwei Online-Quellen uneinig → WARNUNG. Achtung: CAD-Anbieter schreiben oft
   aus demselben (ggf. veralteten) Datenblatt ab — Übereinstimmung zweier Quellen ist
   kein Beweis.

Test der Quellen (2026-12-18): EasyEDA deckte 24 von 26 eindeutig verknüpften Teilen ab,
sperrte aber zeitweise nach ~20 schnellen Abrufen. Nexar (Evaluation) erlaubt nur 10 Teile,
`cadModels` (mit Herkunfts-Datenblatt, Datum, Version) ist gesperrt; frei ist nur `cad`
(KiCad-/Altium-Download von EE Concierge, ~5 von 9 Teilen) — als Zweitquelle möglich,
nicht angebunden. Offen: Nutzungsbedingungen der EasyEDA-Schnittstelle.

### Nachtrag 2026-12-19: Factsheet ist die einzige Pin-Quelle (ersetzt 6 und 7)

8. **Prüfung gegen das Factsheet:** Ebene 3 vergleicht die Pin-Namen des Schaltplans mit
   dem Bonding des bestellten Gehäuses (`pins[].pin_numbers`, Schema §4; Auswahl über den
   Bestellschlüssel, `part_pattern.bonding`). Mit Layout je Gehäuse-Anschluss (Lage der
   Pads), ohne Layout bzw. bei einem Gehäuse ohne Sollage je Pin-Nummer (Vertrauen
   „mittel“). Vertauscht → FEHLER, anders benannt → HINWEIS (Name im Symbol prüfen oder
   als Alias ins Factsheet).
9. **Puffer mit Prüfvermerk:** `part_pinouts` hält die Rohdaten (EasyEDA) mit Prüfsumme;
   `reviewed_checksum`/`reviewed` vermerken den Stand, der ins Factsheet übernommen bzw.
   mit ihm abgeglichen ist. Ungeprüft oder seither geändert → HINWEIS
   `PINNING_UNREVIEWED` (blockiert die Bestätigung nicht). Werkzeuge: `app/pinout_fetch.py
   --unreviewed / --show <MPN> / --reviewed <MPN>`, Skill `pins-uebernehmen`.
10. Der Vergleich zweier Online-Quellen untereinander entfällt (keine zweite Quelle
    angebunden; Widersprüche löst die Übernahme ins Factsheet).

## Offene Punkte

- Welcher CAD-Anbieter (Konto/API, Lizenz der Daten) — vor Etappe 5 klären.
- Herkunft der Katalog-Geometrie (JEDEC/IPC-7351 von Hand je Gehäuse), solange keine
  freie Quelle gewählt ist.
- Wie werden Pin-Rollen bei Bauteilen ohne Rollen-Erkennung (ICs: Pin-Name) robust
  verglichen — Namensabgleich mit Synonymen (VIN/IN, GND/EP)?
