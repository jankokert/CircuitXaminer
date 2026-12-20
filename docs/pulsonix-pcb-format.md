# Pulsonix-Layout (.pcb) direkt lesen

Status: **[K]** Reader, Layout-Modell, Zeichnung und Projektanbindung umgesetzt; die
Anzeige in der App beschreibt [`bestueckungsplan-konzept.md`](bestueckungsplan-konzept.md).
Stand 2026-11-25, Pulsonix 14 (Schema 7308).

| Datei | Rolle |
|---|---|
| [`capabilities/layout/pulsonix_pcb.py`](../capabilities/layout/pulsonix_pcb.py) | Reader: .pcb → Objektgraph (sequentiell, auf `pulsonix_sch`) |
| [`capabilities/layout/build_layout.py`](../capabilities/layout/build_layout.py) | Objektgraph → Layout-Modell ([`layout-schema.md`](layout-schema.md)) |
| [`capabilities/layout/build_surface.py`](../capabilities/layout/build_surface.py) | Platinenoberfläche: Kupfer, Pads, Vias, Lötstopp, Druck |
| [`capabilities/layout/render_layout.py`](../capabilities/layout/render_layout.py) | Modell → SVG je Seite (Aussehen: Dict `STYLE`) |
| [`tests/test_layout.py`](../tests/test_layout.py) | Modell- und Zeichenfunktionen an künstlichen Daten |

```yaml
inputs:
  cad_type: pulsonix
  layout: "../Board.pcb"
```

Ohne `layout` gibt es keinen Bestückungsplan; ein nicht lesbares Layout meldet der Report
als Warnung, der Lauf geht weiter.

## Geprüfter Stand

| Board | Bauteile | Vergleich |
|---|---|---|
| Board C | 218 | Lage und Seite aller Bauteile wie im ODB++; RefDes-Menge gleich dem Schaltplan |
| Board B | 307 | Lage und Seite wie im ODB++; J13–J17 stehen nicht in der .pcb; X14/X16 ohne Umriss |
| Board A | 296 | 14 Bauteile des Schaltplans stehen nicht in der .pcb (z.B. C47, R103); kein ODB++/PDF zum Gegenprüfen |
| Board A, Stand 2026-12 | 310 | RefDes-Menge gleich dem Schaltplan bis auf J1–J6 (nur im Layout) und die Blöcke B1–B8; Kontur, Texte, Oberfläche gelesen |
| Board B, früher Stand | 300 | Platinenkontur fehlt |
| Board C, Kundenfassung | 225 | gelesen; kein Schaltplan zum Abgleich |
| Board E (Schema 7212) | 348 | RefDes-Menge gleich dem Schaltplan bis auf ein Bauteil, das nur im Layout steht; Kontur und Oberfläche gelesen; kein ODB++ zum Gegenprüfen |
| zwei Footprint-Sammlungen (Bibliothekspflege) | 13 bzw. 1 | ohne Netze, eine ohne Kontur; Bauteilzahl gleich der Zahl der Parts |
| Vorgänger von Board C (Schema 7107) | – | **wird nicht gelesen** (siehe Bekannte Grenzen) |
| Board D (Schema 7212) | – | **wird nicht gelesen**; die Datei lag nicht vor |

Vergleichsstand je Board (Schema, Zusammenfassung, Fingerabdruck des Layout-Modells): vor
jeder Leser-Änderung festhalten und danach vergleichen; ein gelesenes Board darf sein
Modell dabei nicht ändern.

Umrisse (Lage „Assembly Top“) und RefDes-Texte wurden an den Bestückungsplan-PDFs der
beiden EVAL-Boards abgeglichen (Deckung unter 0,05 mm).

## Container

Wie die `.sch` ([`pulsonix-sch-format.md`](pulsonix-sch-format.md)): OLE2, Stream
`Contents` als MFC-CArchive, `File_Type` = `CPcbDocument`. Strings, Klassendeklaration,
Klassen-Tag, Rückverweis, Index-Schema, Längen (10 nm) und Winkel sind gleich, auch die
Codes der eingebauten Klassen. Zusätzliche Codes des Layouts: 07 Kupferfläche, 08
Füllfläche, 0B Luftlinie, 12 angefangene Leiterbahn, 13 Kontur, 15 Befestigungsbohrung,
23 Knoten, 24 Fläche, 26 Via-Anschluss, 29 Lage, 40 Kreisfläche.

## Ablauf des Readers

Übersprungene Bereiche brauchen den Objektzähler, der aus den Daten bestimmt wird:

| Abschnitt | Inhalt | Zähler aus |
|---|---|---|
| Attributnamen … `CLayerClassList` | Namen, Netznamen, Pin-Types | Beginn des Stroms |
| `CTextStyleArray` … `CLayerArray` | Textstile (Texthöhe), Leiterbahnstile | erstem Verweis auf die Schriftklasse |
| `CLayerArray` | Lagen werden nur gezählt (je neue Lage 1 Objekt, je neues Material 1, die Materialklasse 1) | Fortsetzung |
| `CSymbolArray` … Bemaßungen | Footprints, Netze samt Leiterbahnen, Flächen und Bauteilen | Eigenindex des ersten Footprints |
| `CBoardArray` | Platinenkontur | Besitzer der ersten Punktliste |
| Netze hinter `COriginList` | restliche Netze und Bauteile | Besitzer der ersten Kindliste des ersten Netzes |

Der Ursprung (wie im Pick-and-Place-Report) ist der erste Eintrag der `COriginList`.
Nicht gelesen: Einstellungen, Designregeln, CAM-Plots, Bemaßungen, Ansichten,
Bohrtabelle, Fehlermarker.

## Datensätze (Abweichungen vom Schaltplan)

- **Form** (`Shape`): Kopf wie im Schaltplan, dann Punktliste, `closed:u8`,
  Ausschnitte (Liste), Lage:u16, 2 Byte. Ein Bogen gilt von seinem Punkt zum nächsten:
  Richtung:u8 (1 = gegen den Uhrzeigersinn, 0 = im Uhrzeigersinn), u8 (immer 1),
  Winkel:i32. Bei Leiterbahnen folgt der Segmentstil (u16) erst nach den Bogenangaben.
- **Symbolteil** (Footprint und Bauteil): Attributpositionen, 6 Byte, Flächen, Kupfer,
  Formen, Bohrungen, Texte, 4 Byte, Callouts, 2 Byte, eigene Netze, Pins, Bondpads. Hat
  ein platziertes Bauteil eigene Netze, stehen teils 4 Byte vor den Pins.
- **AttrPos / Text**: nach x, y folgen Winkel:i32, Lage:u16, u32, Justierung:u32
  (5 = Mitte, 3 = unten Mitte).
- **Netz**: Netzname, Verbindungen, Knoten, 1 Byte, Designs, 4 Byte, Verbindungen, zwei
  optionale Listen, 5 Byte.
- **Variantenliste eines Bauteils**: Ihre Klasse ist im übersprungenen Vorspann
  deklariert; der Name ergibt sich aus dem Feld.

Feste Byte-Längen ohne bekannte Bedeutung stehen im Reader.

## Platinenoberfläche (Funde, Stand 2026-11-25)

Alles stammt aus der `.pcb`. Die ODB++-Fertigungsdaten der beiden EVAL-Boards dienten nur
als Referenz beim Entschlüsseln (Rasterbild-Vergleich bei 20 Pixel/mm); die App liest sie
nicht. Ursprung und Maße sind mit ODB++ identisch (Versatz 0).

### Pad-Styles (`CPadStyleArray`, im sonst übersprungenen Bereich)

| Offset ab Klassen-Tag + 2 | Inhalt |
|---|---|
| 0 | Form:u16 — 0 freie Form, 1 rund, 2 quadratisch, 3 Rechteck; 2 Byte |
| 4, 8 | Breite, Höhe:i32. Beim Rechteck steht bei Drehung 0 die Breite **senkrecht** |
| 12 | Eckenradius:i32 (25 % der Schmalseite bei den gerundeten) |
| 16 | bei freien Formen ein Versatz:i32 (Bedeutung nicht geprüft, nicht benutzt) |
| 41 | freie Form: Punktzahl:u32, Segmentklasse `CSegment`, Punkte wie in Punktlisten, relativ zur Pad-Mitte; dahinter 7 Byte |
| dahinter + 4 | Name; dann u32, Kennbits:u32, Bohrdurchmesser:i32, 2 Byte, Ausnahmen:u8 |

- **Ausnahmen je Lage** (`CPadStyleExceptionList`/`CPadStyleException`): gleicher Aufbau;
  8 Byte hinter der Form folgt die Lage (hier erklärt oder als Verweis). So steht die
  Lötstoppöffnung eines Vias in der Datei: `VIA_030_070` 0,45 mm, `MicroVia_…` 0 mm
  (abgedeckt). Ohne Ausnahme ist die Öffnung gleich dem Pad (keine Aufweitung).
- Die Lagen „Solder Mask Top/Bottom“ und „<Top Side>“/„<Bottom Side>“ werden erst in
  diesem Bereich erklärt, nicht in der Lagentabelle (`side_layers`).
- Objektindex: Styles, Ausnahmen, Listen, Klassen und inline erklärte Lagen werden
  gezählt; die Ausnahmeliste nennt den Index ihres Styles (Anker und Probe).
- Das Feld `u32` hinter dem Namen und die Kennbits sind nicht gedeutet.

### Weitere Datensätze

| Satz | Fund |
|---|---|
| Linienstile (`CLineStyleArray`) | Name, u32, Breite:i32; stehen direkt vor den Textstilen, daraus ihr Index. Der erste, „<Thermal Relief Spokes>“, ist die Breite der Wärmefallen-Stege (0,2 mm) |
| `Connection` | nach den Punkten 3 Byte, **Lage:u16**; Segmente mit eigenem u16 haben einen eigenen Leiterbahnstil (andere Breite) |
| `OpenConnection` | nach der Lage folgt der Leiterbahnstil:u16 |
| `ViaPin` | 10 Byte, x, y, 1 Byte, **Pad-Style:u16**, 18 Byte, **Lagenpaar:u16** |
| Lagenpaare (`CLayerSpanList`) | je Eintrag hinter `24 00 00 00 ff ff ff ff` zwei Lagenverweise (von, bis) und bei zusammengesetzten eine Teilliste (ein Objekt mehr). Das erste ist die Durchkontaktierung und nennt die Außenseiten. Index des ersten = letzte Lage + 4 |
| `MountingHole` | x, y, 1 Byte, Pad-Style:u16; am Dokument oder im platzierten Footprint. Bohrung ≥ Pad = ohne Kupferring |
| Pad (platziert) | die Drehung `rot` gilt **absolut**, ohne die des Bauteils. Vor der Pin-Nummer steht die **Lage:u16** des Pads: „<Top Side>“ (bzw. „Layer Top“), „<Bottom Side>“, bei Bohrpads „<Through Board>“. Sie bestimmt die Seite eines SMD-Pads; bei Bauteilen folgt sie der Spiegelung, bei Testpunkten nicht immer (gespiegelt und wieder nach oben gelegt; an einer Platine mit solchen Testpunkten gegen ODB++ geprüft) |
| Freies Symbol (`SymbolInstance` ohne Bauteil) | Testpunkte (Footprint `Testpunkt_…`, Pad verweist auf das `TestPoint`-Objekt mit dem Namen TP<n>), Sternpunkte, Logo, Zeichnungskopf: `component` zeigt auf die Design-Wurzel statt auf ein `Component`. Ihre Pads gehören ins Kupfer (`free_instances()`); Seite aus der Lage des Pads |
| `Copper` | am Dokument: Ergebnis der Füllflächen (große Flächen mit Ausschnitten, Netz) und die Stege als offene Linien; im Footprint: eigenes Kupfer (z.B. Kontaktfinger). Stücke mit Lage 0 (Besitzer `CopperFill`) liegen **nicht** auf der Platine |
| Flächenrand | Flächen **und ihre Ausschnitte** sind mit der Stilbreite nachgezogen (ohne den Rand der Ausschnitte fehlen ca. 2 % Kupfer) |
| Lötstopp | Formen auf den Lagen „Solder Mask …“ sind Öffnungen; eigenes Kupfer eines Footprints mit solcher Form liegt offen. Freie Texte dort (Logo, Nummer) ebenfalls |
| Bestückungsdruck | Die Lage „Silkscreen …“ trägt nur freie Linien und Texte. Die Fertigungsdaten beider EVAL-Boards enthalten zusätzlich Umrisse und RefDes der Bauteile; die App zeigt „Silkscreen“ ebenso |
| Freie Texte | Justierung 3 = **unten links** (gemessen am Druck); gewendet dargestellt, bleiben sie in ihrem Feld |

### Übereinstimmung mit ODB++

| Vergleich | Board B | Board C |
|---|---|---|
| Kupfer oben / unten | 98,2 % / 98,4 % | 97,4 % / 98,6 % |
| Durchkontaktierte Bohrungen | 629 von 630 | 65 von 65 |

Der Rest beim Kupfer ist vor allem die Platinenkontur, die die Fertigungslagen mitzeichnen,
und Schrift auf dem Kupfer. Beim Lötstopp fehlen im Rasterbild dieselben Anteile (Kontur,
Texte); ein bereinigter Prozentwert wurde nicht ermittelt. Board A hat keine
Fertigungsdaten und ist **ungeprüft**; seine Datei enthält nur wenig Kupferflächen.

### Offen

- CAM-Plot-Definitionen (`CCAMPlot`) lesen: Sie bestimmen, welche Lagen der Bestückungsdruck
  wirklich enthält.
- Innenlagen (Lagen und Vias sind gelesen, nur nicht ins Modell übernommen); Netznamen je
  Objekt (für Netz-Hervorhebung; `netname` steht an Pads und Kupfer).
- Schrift ist eine Ersatzschrift, nicht der Pulsonix-Strichzeichensatz.

## Footprint-Library (.pfl)

Leser `capabilities/layout/pulsonix_pfl.py` (Pads und Befestigungsbohrungen, für das
Library-Audit). Die .pfl ist eine OLE-Datei mit einem Strom je Footprint; Name des Stroms
ist der Footprint-Name oder bei langen Namen ein Kurzname `@@…` (der echte Name steht als
erster String im Strom). Jeder Strom ist ein eigenes Layout-Dokument `CPcbSymDesign` im
Schema-Stand des letzten Speicherns - in einer Kunden-Library sieben Stände nebeneinander
(7056, 7107, 7212 und vier ältere). Kopf und Einstellungsblöcke weichen je Stand ab
(Journal als `CJournalList` mit Zähler, Einträge eingebettet), deshalb liest der
Layout-Leser sie nicht; `pulsonix_pfl` erkennt nur die zwei Datensätze an ihrer Gestalt:

- **Pad:** `x y` (i32, 10 nm), 1 Byte 0, Pad-Stil (u16, Objektverweis), 18 Byte
  (darin die Drehung), u16, Padname als String. Davor Klassen-Tag + Besitzer `03 00` und
  das Attributfeld (variabel lang, mit Pad-Beschriftung). Die Klasse der Pads ist je
  Footprint `0x3D` oder `0x3E`; Attribute haben dieselbe Gestalt mit anderer Klasse.
  Pads, die zu einem Netz des Footprints gehören (Exposed Pad, mehrbeinige Klemmen),
  stehen vor der Padliste; `CPadArray` enthält dann nur Verweise.
- **Befestigungsbohrung** (`CMountingHoleList`): Klassen-Tag, Besitzer, 10 Byte, `x y`,
  0, Stil (u16).

Geprüft an 1.496 Footprints der Stände 7056/7107/7212: Padzahl = Pinzahl der
Library-Teile bis auf echte Zusatzpads (Schirmlaschen, Exposed Pad ohne Pin). Die
älteren Stände (5765 … 5916) haben eine kürzere Lücke hinter dem Stil und Texte gleicher
Klasse; sie liefern `unread`. Nicht gelesen: Pad-Stile (Form, Bohrung, Durchkontaktierung),
Bestückungsdruck. Padname ist die Padnummer des Footprints; die „Pin Name“-Spalte des
Part-Details-Reports nennt dagegen den Pin des Teils (bei BGAs A1 …) - ohne die
Zuordnungstabelle des Teils (.pal) lassen sich beide nicht vergleichen.

## Bekannte Grenzen

- Die Datensatzlängen sind an drei Boards ermittelt. Ein Layout mit weiteren
  Objektarten bricht mit „Klasse … wird nicht gelesen“ ab (Meldung im Report), statt
  falsche Daten zu liefern. Werkzeug zur Erweiterung ist die Fehlerposition im Strom.
- Gelesen wird jede Version; scheitert das Lesen bei einem anderen Schema als
  `CHECKED_SCHEMA` (7308), nennt die Meldung das Schema. Schema 7212 liest an Board E.
  Gefunden dabei (gelten für beide Schemata):
  - Im Footprint steht hinter den Callouts ein Objektfeld für Konstruktionslinien
    (`CConstructionLineList`, sonst leer) statt 2 fester Byte.
  - In Symbollisten stehen zwischen eingebetteten Symbolen Rückverweise auf schon
    gelesene Symbole derselben Klasse (nicht fortlaufend nummeriert); der Scanner
    überspringt sie (`_skip_back_refs`). Die Segmentklasse heißt in 7212
    `CShapeSegment` statt `CSegment`.
  - `Junction`: hinter dem Text 3 Byte, ein Objektfeld (Pad am Knoten, sonst leer),
    dann 2 Byte — mit Pad 4 Byte.
  - Netzname, der sein Netz als Besitzer einbettet: der Nachlauf des Netzes ist nicht
    immer gleich lang; der Name steht dann früher, davor nur Null-Byte.
  - Kupferfläche am Leiterbahn-Anschluss: hinter dem Netznamen Design-, Anschluss- und
    Kupferliste (sonst leer); in 7308 dahinter 3 Byte, in 7212 keine.
  - Zusammengesetzte Pad-Formen (`CPadShapeList` mit `CPadShape`) im Bereich der
    Pad-Styles werden nur gezählt; gezeichnet wird die Grundform.
  - Platine nur mit Footprints: ohne `CGroupArray` endet die Lagentabelle an den
    Attribut-Vorgaben, ohne `CBoardArray` gibt es keine Kontur, ohne Netze ist das erste
    Bauteil der Anker hinter der Kontur (seine Symbolliste nennt es als Besitzer); ohne
    Fehlerliste endet das Lesen an der Änderungsliste.
- Offen: **Schema 7107.** Punkte von Formen sind dort eigene Objekte (Klassen-Tag je
  Punkt, keine Anzahl davor, Ende `00 00`) statt inline mit Anzahl; das betrifft jede
  Form, den Objektzähler und den gemeinsamen Leser in `pulsonix_sch`. Pad-Styles sind
  sonst gleich aufgebaut.
- Ein nicht lesbares Layout erscheint als WARNUNG unter „Import-Befunde“ im
  Befunde-Dock (`gate["layout_error"]`, `import_findings.layout_finding`).
- Im Bestückungsplan werden freie Board-Texte nur von den Lagen „Assembly“ und
  „Component Name“ übernommen.
  Der CAM-Plot des Board B zeigt zusätzlich Beschriftungen der Lage „Silkscreen Top“
  (Reset, JTAG, SWD+Trace) und die Testpunkte.
- Die Lagen werden über die Pulsonix-Vorgabenamen gefunden (`SIDE_LAYERS`).
