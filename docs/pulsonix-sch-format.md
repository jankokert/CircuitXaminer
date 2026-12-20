# Pulsonix-Schaltplan (.sch) direkt lesen

Status: **[K]** Reader, Importer und Pipeline-Anbindung umgesetzt. Stand 2026-10-15,
geprüft an Board A (Pulsonix 14.0, Schema 7308) und Board D (älterer Stand, Schema 7212).

| Datei | Rolle |
|---|---|
| [`capabilities/schematic/pulsonix_sch.py`](../capabilities/schematic/pulsonix_sch.py) | Reader: .sch → Objektgraph (sequentieller CArchive-Parser) |
| [`capabilities/schematic/build_l1_pulsonix.py`](../capabilities/schematic/build_l1_pulsonix.py) | Importer: Objektgraph → L1 je Blatt (gleiches Schema wie `build_l1_edif.py`) |
| [`capabilities/schematic/schematic_source.py`](../capabilities/schematic/schematic_source.py) | eine Schnittstelle für alle Schaltplan-Typen (`TYPES`; der Typ aus `project.cix` wählt den Importer, nicht die Endung) — Blätter, Wurzelblatt, L1, Blocksymbole; Netzmodell, ExBD, Blockdiagramm, Report-Abgleich und Runner lesen nur hierüber |
| [`tests/test_pulsonix_sch.py`](../tests/test_pulsonix_sch.py) | Grundbausteine an synthetischen Bytes, Input-Auflösung |

## Benutzung im Projekt

In `project.cix` die Datei als Schaltplan mit dem Typ `pulsonix` eintragen — der Typ
steht ausdrücklich da, weil `.sch` auch andere CAD-Systeme (z. B. KiCad) benutzen. Eine Datei = alle
Blätter, Aktualität wie bisher über die mtime.

```yaml
inputs:
  schematic: "../Board.sch"
  cad_type: pulsonix
```

Einen Attribut-Report (`bom_report`) braucht dieser Weg nicht; er gehört nur zum
EDIF-Export (`.edf`), beim Original `.sch` liest der Runner ihn nicht (die Datenquellen-Zeile im Report
nennt einen eingetragenen dann als ungenutzt).
Was der Report auf dem EDIF-Weg nachliefert, steht in der .sch selbst:

| Report-Spalte / -Signal | in der .sch | im L1 |
|---|---|---|
| Bestückung (Bauteil fehlt im Report = DNP) | aktive Variante des Dokuments (`PulsonixDoc.current_variant`, u32-Verweis hinter der Variantenliste) + je Bauteil die Varianten, in denen es **nicht** bestückt ist | `components[].dnp`, `components[].variants`, Blatt: `variant {current, all}` |
| Testpunkt-RefDes (`TP<n>`) | Name des Testpunkt-Objekts am Pin | `test_points[].refdes` |
| `Ex` (`ja`/`con`/`docu`) | Instanz- bzw. Part-Attribut `Ex` | `components[].ex`, Testpunkt/Port `ex` |

Abgleich am Board D (Report aus einer Bestückungsvariante, die auch in der .sch aktiv
ist): 94/94 Testpunkt-RefDes gleich, die 7 im Report fehlenden Bauteile (R7, R11–R13,
X5, V200, V201) sind genau die in dieser Variante ausgeschlossenen. Das Attribut `Ex`
ist in beiden Projekten weder in der .sch noch im Report gesetzt; die Ex-Rollen tragen
Ex-BOM, Ex-Interfaces und die grafische Kennzeichnung.

Regression (`regress.py check --force`, Projektkopie mit der .sch) gegen die EDIF-Baseline:
**Board A 63 → 63, Board D 63 → 63 Befunde, keiner neu, keiner weg.** Geändert sind nur
Texte: automatische Netznamen heißen nativ `$2670` statt `N02670`, mehrfach vorhandene
Pinnamen bleiben gleich (`RTN, RTN, RTN` statt `RTN, RTN_1, RTN_2`), Reihenfolgen.
Damit beide Quellen dieselben Domänennummern und Beschriftungen ergeben, sortieren die
Checker Auto-Netze in ihrer EDIF-Form (`checklib.net_sort_key`); `checklib.AUTO_NET`
erkennt beide Schreibweisen.

Die .sch ist das **Original**, das EDIF nur ein Export: alles, was im EDIF steht, steht
auch in der .sch, umgekehrt nicht. Es gibt keine öffentliche Spezifikation und keinen
fremden Parser; das Format wurde gegen den EDIF-Export desselben Stands entschlüsselt.

## Abgleich mit dem EDIF-Pfad

Board D (20 Blätter, älterer Stand): alle 1522 Leitungssegmente und alle gemeinsamen
Pinlagen gleich, Signal-/Port-Symbole auf allen Blättern gleich; Abweichungen nur bei
NetTie-Namen und einem unbeschalteten Stecker-Pin (X6H.8), den das EDIF nicht kennt.

Board A, alle 9 Blätter:

| Größe | EDIF | .sch | gleich |
|---|---|---|---|
| Pins (RefDes, Nummer) | 1007 | 1007 | 1005 (2 = NetTie-Name) |
| Pinlage | | | 983 von 1005 — die 22 übrigen sind **Fehler im EDIF-Pfad** (s.u.) |
| Netzzugehörigkeit der Pins | | | 834/841 (7 = NetTie-Name) |
| Leitungssegmente | 1478 | 1477 | 1475 (Rest: Nullängen im EDIF) |
| Signal-/Port-Symbole, Testpunkte, Busse, Ex-Kreise | | | alle Blätter gleich; Ausrichtung aus der gezeichneten Symbolgrafik (das EDIF rät sie aus den Leitungen und liegt bei Ports am Bus und einigen GND-/Versorgungssymbolen daneben), Portname eines Block-Ports aus `<Block Port Name>` an Symbol oder Pin |
| Gruppenrahmen | 21 | 22 | Gruppe „coding Ernie (D6)“ fehlt im EDIF-Export |

Neu belegte Fehler des EDIF-Pfads:
- **Skalierte Symbole** (Board A: 16 Bauteile mit Skala 0,8): der EDIF-Export kennt keine
  Skalierung, die Pins landen am falschen Ort, die Leitung endet daneben. Aus der .sch
  kommen die Pinlagen absolut und stimmen.
- **Gruppenrahmen ohne GROUPS-Property** gehen im Export verloren.

Bewusste Abweichungen des Importers:
- **Netznamen hierarchie-flach.** Pulsonix führt ein Netz über alle Blätter mit einem
  Namen (z.B. `ERNI_UART_RX`), das EDIF benennt es im Blockblatt nach dem Blockport
  (`D6_UART_RX`). Das L1 trägt den globalen Namen; der Portname steht an `signal_refs[].port`.
- **NetTie-RefDes** aus dem Sternpunkt (`NetTie3` statt EDIF-Instanznummer `NetTie141`).
- **Überstrichene Pinnamen** schreibt Pulsonix `__SYNC__`; der Importer übersetzt sie in
  die EDIF-Form mit nachgestelltem Backslash, auf die die Factsheets ausgelegt sind.

## Format

### Container und Grundbausteine

OLE2-Compound-File mit `\x05File_Type` (`CScmDocument`), `\x05SummaryInformation` und
`Contents` (≈1,3 MB). `Contents` ist eine MFC-CArchive-Serialisierung:

- String: `FF FE FF <n:u8>` (bei 0xFF `<n:u16>`) + UTF-16LE.
- Neue Klasse `FF FF <schema:u16> <len:u16> <Name>`; Klassen-Tag `0x8000|Index`;
  Rückverweis = Index; `0` = Null. Klassen und Objekte teilen einen Zähler.
- **Objekte werden beim ersten Verweis eingebettet** (Tiefensuche). Das erste Netz zieht
  seine Knoten, ein Knoten den Pin, der Pin seine Symbolinstanz, diese ihr Bauteil — fast
  der ganze Schaltplan steckt verschachtelt in der Netzliste.
- Besitzer-Felder sind selbst Objektverweise (meist Rückverweise).
- Längen int32 in 10 nm (EDIF-Einheit 0,254 µm = 25,4 interne), Winkel int32 in
  1/100000 Grad, y nach oben.

### Index-Schema

1 = Dokument, 2 = `CJournal`, 3 = Journal, 4 = `CJournal::CEntry`, 5…N+4 = Undo-Einträge
(N steht im Journal-Kopf), danach **66 eingebaute Klassen ohne Namen im Stream**
(Code = Index − N − 5), dann die benannten Klassen in Reihenfolge ihrer Deklaration.

Eingebaute Klassen (Codes), soweit gelesen: 00 Origin · 03 Part · 04 LineStyle ·
06 TestPoint · 09 SymbolDef · 0C Shape · 10 Node · 11 ErrorMarker · 14 SymbolInstance ·
16 BlockInstance · 18 Connection · 19 AttrPos · 1A TextStyle · 1B Net · 20 AttrName ·
21 BlockDesign · 27 Text · 2C Group · 2E Page · 2F PadStyle · 30 Bus · 32 TrackStyle ·
33 NetClass · 35 Pad · 36 Component.

### Gliederung des Dokuments

Zwischen den Objekten stehen Felder des Dokuments, die der Reader überspringt, bis ein Objektanfang kommt. Die 8 Byte vor der Deklaration von `CDibList` (u32 null, u32 Zähler) sind davon ausgenommen (`_doc_fields`): Null-Byte + Zähler ergibt je nach Zählerstand ein gültiges Klassen-Tag.

| Bereich | Inhalt |
|---|---|
| Kopf, Journal | Lizenz, Rahmen, Undo-Verlauf (Texte leicht verschleiert) |
| Tabellen | Attributnamen, Netznamen + **Netzklassen mit Abstandsregeln**, Pintypen, Pad-, Schraffur-, **Linien-** (mit Strichmuster), Text- und Leiterbahnstile, Gruppen |
| Einstellungen | Defaults, Designregeln, CAM-Plots, Raster, **Varianten**, Font-Parameter, Farben |
| Bibliothek | Symboldefinitionen (Pins, Grafik, Texte), Parts (Darstellungen, Gatter, Pin-Zuordnung, Footprints, Attribute) |
| Design | Blattgrafik (Rahmen, Gruppen, Ex-Kreise), Blätter + Blockinstanzen/-designs, Netze (mit eingebetteten Bauteilen), Bauteilliste, Blockliste, **DRC-Marker**, Busse |

### Wichtige Objekte

- **Component** (logisches Bauteil): RefDes, Instanzattribute, Verweis auf das Part,
  Liste der Symbolinstanzen (Gatter), Variantenliste.
- **SymbolInstance**: Lage, Winkel, Spiegelung, **Skala**, Blatt, Symboldefinition,
  Pins, eigene Grafik. Ohne Bauteil = reines Symbol (Masse, Versorgung, Port, Rahmen).
- **Pad**: absolute Lage, Netz (`CNetName`), Pad-Nummer **des Symbols**, optional
  Testpunkt bzw. Sternpunkt. Die Part-Pinnummer und der Pinname kommen aus dem Gatter
  (`CPartPin`: Name, Nummer, Symbol-Pad); frei zuordenbare Stecker-Gatter (Gatter ohne
  eigene Pins) nehmen den k-ten Pin der Darstellung.
- **Pin-Type** (elektrische Pin-Funktion, `CPinTypeName`: Name + feste Nummer, L1-Begriff
  über `PIN_TYPES`): Vorgabe am `CPartPin` (u16-Verweis hinter den fünf Strings, 0 =
  keiner), Override am **Pad** der Instanz (u8 + u16-Verweis hinter der Pad-Nummer; im
  Pin-Dialog „Override ▸ Pin Type“). Der Override gewinnt.
- **Pin-Style** (`PadStyle`, Pin-Dialog „Pin Style“): Form (`PAD_SHAPES`: 1 Round,
  2 Square, 10 Cross; weitere Werte noch nicht zugeordnet), Breite, Höhe, Name. Jedes Pad verweist
  über sein Feld `style` darauf; die Symboldefinition trägt die Vorgabe, die Instanz
  kann abweichen. Styles mit Ziffer am Ende (`Pin1`, `Junction1`, `Terminals1`, in
  Board D bis `Pin3`) hängen an den Symbolen aus den Firmen-Bibliotheken
  (`DEKLI_Symbol.ssl`, `DocSymbols.sdl`) und weichen in Form oder Größe vom
  gleichnamigen Style des Designs ab. Vermutlich benennt Pulsonix einen
  mitgebrachten Style so um, wenn ein Symbol ins Design kommt und der Name dort
  schon belegt ist. Gegen die Bibliothek selbst ist das nicht geprüft.
- **Gatter-Bezeichnung** wie in Pulsonix: Bauteil + Gatter-Trennzeichen + Gattername
  (`CGate.name`, C21-a), bei frei zuordenbaren Stecker-Gattern Bauteil +
  Stecker-Pin-Trennzeichen + Pinname (X18.1). Die Trennzeichen stehen in „Design
  Settings ▸ Naming“ und liest `PulsonixDoc.naming()` aus dem sonst übersprungenen
  CNameRuleList-Bereich (Schema-Nummer, 6 Flag-Bytes, dann je Trennzeichen 2 Flag-Bytes +
  String). Zuordnung der ersten beiden Strings (`-`, `.`) nach der Dialog-Reihenfolge der
  Doku, bestätigt an C21-a/X18.1; die folgenden (`:`, `.`, `!` …) sind nicht zugeordnet.
  L1 trägt das Bauteil als `refdes_base`.
- **Net**: Name, Knoten (Pins, Leitungsknoten, Bus-Anzapfungen), Leitungen
  (`Connection`: Polylinie je Blatt mit beiden Enden).
- **Page** / **BlockInstance** / **BlockDesign**: Hierarchie; Blockports als
  `CPartPin` des Designs, Ports im Blockblatt tragen `<Block Port Name>`.

### Nicht feldweise gelesen

Drei Bereiche (≈22 kB) werden übersprungen; der Objektzähler wird dahinter an Ankern aus
den Daten bestimmt (erster Symbolindex, Klassen-Tag der Font-Parameter, Anzahl
Varianten, Besitzer der ersten Knotenliste): Defaults/Designregeln/CAM-Plots/Raster,
Font-Parameter/Farben, Ursprünge. Dazu die Spline-Formen am Streamende (reine Zeichnung).

### Älterer Stand (Schema 7212)

Gleiche Klassen und Codes; Unterschiede (Schalter `old` im Reader): Journal heißt
`CJournalList`/`CJournalEntry`, Schraffur- und Abstandsregel-Datensätze sind kürzer, der
Bibliothekskopf hat keinen Lizenztext, die Versionsliste der Parts ist länger. Eine Form
mit eigenen Attributen hat ein Füllbyte weniger.

## Ist L1 mächtig genug? — Bewertung

**Für die heutigen Checker: ja.** Pins, Netze, Leitungen, Symbole, Ports, Busse,
Testpunkte, Gruppen und Ex-Kreise bildet L1 ab; der Importer füllt es vollständig und
an mehreren Stellen genauer als der EDIF-Pfad.

**Was die .sch zusätzlich hat und L1 heute nicht fasst:**

| Inhalt | in der .sch (Board A) | Nutzen für CircuitXaminer | Vorschlag L1 |
|---|---|---|---|
| **Varianten** | 2 Varianten (`1177xxx-Master`, `1177696`, aktiv: 1177696); 9 Bauteile mit Variantenliste | Bestückung ohne Attribut-Report | umgesetzt: Blatt `variant`, Bauteil `variants` + `dnp` (aktive Variante) |
| **Netzklassen + Abstandsregeln** | 10 Klassen C01…C10, Klasse-zu-Klasse-Abstandsmatrix | Kriech-/Luftstrecken (ExDT), Ex-Trennung zwischen Domänen prüfbar | Netz: `net_class`; Dokument: Regelmatrix |
| **Part-Attribute** | `Value` (alle 83), `Artikelnummer`, `<Part Family>` | echter Wert statt Ableitung aus dem Part-Namen | Bauteil: `value_attr` (gefüllt), `attrs` |
| **Instanz-Attribute** | Artikelname, Hersteller, Bestand, Preis, `Zulassungsrelevant`, Index … (71 Bauteile) | Teile des Attribut-Reports entfallen | Bauteil: `attrs` (gefüllt) |
| **Ex-Attribut** | nur 1 Port-Symbol (`con`) — an Bauteilen nicht gesetzt (im Attribut-Report ebenso leer) | gelesen, wo gesetzt; die Rollen tragen Ex-BOM und Ex-Interfaces | Bauteil `ex` (gefüllt) |
| **Linienstile mit Strichmuster** | Breite + Strich/Lücke je Stil | „gestrichelter Kreis“ wird beweisbar statt Namensraten | Grafik: `style` mit Muster |
| **Globale Netze** | ein Netzobjekt über alle Blätter | hierarchie-flaches Netzmodell ohne Namensabgleich | Netz: globale ID |
| **DRC-Marker** | 149 Meldungen (121 „Pin Not On A Net“, „Net only referenced once“ …) | als Import-Findings übernehmen | `drc_markers` |
| **Symbol-Skala, Spiegelung, Winkel** | exakt | richtige Pinlagen | über Pinlagen schon enthalten |
| **Pin-Gatter-Zuordnung, Footprints** | Gatter, Swap-Pins, Footprint je Part | Pin-Tausch, Footprint-Prüfung | Bauteil: `gate`, `footprint` |
| **Bibliotheksherkunft** | Bibliothekspfad, Zeitstempel, Benutzer je Symbol/Part | Library-Check ohne Library-Abgleich | Bauteil: `lib` |
| **Freitexte, Titelblock, Blattgröße** | Texte je Blatt, Rahmenattribute | Notizen/Annotationen (offener L1-Punkt) | `annotations` |

Empfehlung: L1 um **optionale, quellmarkierte Blöcke** erweitern statt das Schema
umzubauen — `document` (Varianten, Netzklassen, Regeln, Titel), je Bauteil `attrs`,
`variants`, `value_attr`, `gate`, `footprint`, je Netz `net_class`, dazu
`annotations` und `drc_markers`. L1 bleibt damit „die Wahrheit über die Zeichnung“;
der EDIF-Pfad lässt die Blöcke leer (graceful degradation).

## Offene Punkte

1. Die übersprungenen Einstellungsblöcke feldweise lesen (Designregeln, CAM, Farben,
   Splines) und die Zusatzdaten in L1 aufnehmen (siehe Bewertung).
2. Die aktive Variante gilt für den ganzen Lauf; eine andere Variante prüfen hieße, sie
   in Pulsonix zu aktivieren. Eine Wahl im Projekt (`project.cix`) gibt es nicht.

## Aufruf

```bat
.venv\Scripts\python.exe capabilities\schematic\pulsonix_sch.py <datei.sch>
.venv\Scripts\python.exe capabilities\schematic\build_l1_pulsonix.py <datei.sch> out\x_L1.json B7:Page1
```

## Part-Library (.pal)

Leser `capabilities/schematic/pulsonix_pal.py` (Bauteil-DB über „Bauteile ▸ Library neu
laden“, ersetzt den Report „Part Details“). OLE-Datei mit einem Speicher `[N]` je Bauteil,
darin zwei Ströme. 56 Bauteile der Kunden-Library sind nur als Name gespeichert (kein
Body) und werden übersprungen.

- **Namensstrom** (Stromname = Bauteilname, „/“ als Tabulator; ab 32 Zeichen `@@<Hash>`,
  der Name steht dann im Kopf): Attribute je `Name, u32, 03 00 00 00, u32, [leerer
  String], 03 00|00 00, Wert` (die Familie ist das Attribut `<Part Family>`), danach Name,
  leerer String, Speicherzeit, zwei Benutzer (dürfen leer sein), leerer String, zweite
  Zeit. Zeit als FILETIME (8 Byte) oder time_t (4 Byte); der Report rechnet time_t zweimal
  in Ortszeit um, der Leser tut es ihm gleich.
- **Body** (`\x01Part Body`): Klassen werden mit `ff ff <Schema> <Länge> <Name>`
  deklariert, Objekte bekannter Klassen beginnen mit `<Tag> 80 <Feld>`; eine neue Liste
  samt erstem Eintrag sind zwei Tags mit demselben Feld, gefolgt von 10 Null-Bytes. Je
  Gatter (`CGate`): Name, Symbol (`CLibItemRef`, ältere Stände `CLibItem`), Pins mit fünf
  Strings (Logik-Name, Pads, Pin-Name, Symbol-Pin, …). Eine Pin-Liste mit dem Feld der
  Gatter-Deklaration trägt Pins nur des Footprints und beendet die Gatter. Es folgen die
  Footprints (`CPartRepList`, Tags wie die der Symbol-Liste), davor die Beschreibung,
  dahinter der Kennbuchstabe, die Pinzahl (u32) und der Typ (Byte +8 ab Schema 7107,
  sonst +4: 0 Normal, 1 Connector; ohne Gatter „PCB Only“).
- Hinter dem Ende kann der Strom Reste einer älteren Fassung tragen: gelesen wird nur bis
  zur nächsten Klassen-Deklaration. Derselbe Name mehrfach in einer Datei = ältere
  Fassungen; es gilt die neueste (`older_copies`).

Geprüft gegen den Report (3.692 Bauteile): Beschreibung, Familie, Kennbuchstabe, Typ,
Pinzahl, Footprint, Wert, Artikelnummer und Speicherzeit gleich (bis auf zwei vom Report
abgeschnittene Leerzeichen am Ende). Pins gleich bei 3.029; die übrigen sind Steckverbinder
(Report ohne Pins), Gatter b … (Report nur Gatter a) und Fehler beim Lesen des Reports
(abgeschnittene Pad-Listen, Zeilenumbrüche im Logik-Namen).

```bat
.venv\Scripts\python.exe capabilities\schematic\pulsonix_pal.py <Ordner|datei.pal> … [--part NAME]
.venv\Scripts\python.exe capabilities\schematic\pulsonix_pal.py <Ordner> … --sync knowledge\customers\<kunde>_conventions.json [--apply]
```

## Symbol-Library (.ssl)

Leser `capabilities/schematic/pulsonix_ssl.py` (Pins und Wicklungen, für das
Library-Audit). Aufbau wie die Footprint-Library (`docs/pulsonix-pcb-format.md`,
Abschnitt „Footprint-Library“): ein OLE-Strom je Symbol, jeder ein eigenes Dokument
`CScmSymDesign` im Schema-Stand des letzten Speicherns (in einer Kunden-Library 5765 …
7212, meist 6055). Erkannt werden nur zwei Datensätze:

- **Pin:** `x y` (i32, 10 nm), 0, Stil (u16), eine je Stand feste Lücke (12 Byte bei
  5765–5852, 14 bei 5916, 16 bei 6055, 20 ab 7008), Pin-Name. Davor Klassen-Tag +
  Besitzer und zwei Textpositionen (Pin-Name, Pin-Nummer).
- **Punkt** einer Linie oder eines Bogens (`CShapeSegment`): [Tag] Besitzer (u16 = die
  Form), 4 Byte 0, `x y`, dann Bogenangaben (Länge je Stand verschieden).

Strings: ab 7008 Pulsonix-String (`ff fe ff`, Länge, UTF-16), davor Länge + 8-Bit-Text.
Einstellige Namen sehen in beiden gleich aus (`01 31 00`) - erst zweistellige Pin-Nummern
zeigen den Unterschied.

Geprüft: Pin-Namen gleich den Symbol-Pins der Gatter der Part-Library bei
427 von 432 verwendeten Symbolen. Wicklungen: Formen, die einen Punkt teilen, hängen
zusammen; ein Pin hängt an einer Form, deren Punkt auf ihm liegt. Eindeutig ist ein
Symbol, wenn jeder Pin in genau einer Verbindung mit einem zweiten Pin liegt (13 Symbole
der Kunden-Library, darunter die Drosseln und Taster); Symbole mit Mittelanzapfung oder
Linien knapp neben dem Pin bleiben ohne Urteil.
