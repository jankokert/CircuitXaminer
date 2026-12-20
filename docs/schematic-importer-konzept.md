# CircuitXaminer – Schaltplan-Importer & Schaltplan-Verständnis (Teilprojekt 1)

## Ziel

Aus einem CAD-Export – **Netzliste + PDF** – eine Repräsentation aufbauen, die den Schaltplan so erfasst, wie ihn ein erfahrener Entwickler versteht: nicht nur *welcher Pin an welchem Netz hängt*, sondern auch *wie gruppiert wurde, was nah beieinander steht, welcher Block welche Aufgabe hat und warum er so beschaltet ist*.

Ergebnis eines Imports:

1. **L1 – Importformat** (`l1-schematic-schema.md`): originalgetreu, Symbole/Wires/Junctions/Netze/Attribute, Raster-Koordinaten.
2. **Netzmodell** (Konnektivität, Teil von L1) und **L2 · Funktion** (`zwischenformat-schema.md`): Netzmodell und Potentiale bzw. erkannte Funktionsgruppen und galvanische Domänen; dazu **L3 · Design-Intent** in `project.cix`. Das hier ursprünglich geplante Block-/Interface-Modell mit KI-Verständnis wurde so nicht gebaut.
3. **Verständnis-Artefakt** (grafisch + textuell): an dem der Mensch prüft, ob der Schaltplan korrekt verstanden wurde, **bevor** ein Check läuft.

## Datenquellen und ihre Rollen

- **Netzliste = Ground Truth für Konnektivität und BOM-Attribute.** Für eigene Designs praktisch immer verfügbar (Pulsonix-Export als ACCEL-ASCII `.net` oder PADS `.asc`). Liefert Pin↔Netz und pro Bauteil Artikelnummer, Hersteller, `Zulassungsrelevant` (Ex-Relevanz) u. a. Konnektivität wird **nicht** aus PDF-Geometrie rekonstruiert, wenn eine Netzliste vorliegt.
- **PDF = Wahrnehmung, Attribute, Kontext.** Liefert Platzierung, Gruppierung, Nähe-Beziehungen, freistehende Kommentare und – bei CAD-Exporten – eingebettete Bauteil-Attribute (im Viewer als klickbares Menü Components/Attributes/Variants; im PDF als Attribut-/Textebene extrahierbar).
- **Degraded-Fall: nur PDF** (Application Notes, Fremdquellen ohne Netzliste). Dann Konnektivität aus der Geometrie mit expliziten Junctions bzw. multimodal, mit Konfidenz markiert. Für Kunden-/Referenzdesigns ist oft das komplette Design (z. B. Altium) herunterladbar und die Netzliste daraus generierbar.

## Bauteile zuerst, Leitungen als Rest – werkzeugunabhängig

Grundhaltung für die PDF-Auswertung: **Bauteile werden zuerst identifiziert, nicht Leitungen.** Jedes Bauteil hat einen **Refdes** (`R55`, `C60`, `N5`…) – das ist tool- und stil-**unabhängig** und der verlässlichste Anker. Refdes + Wert + Pin-Marken definieren Bauteil und Pins; die Leitungen sind der verbindende Rest zwischen bekannten Pin-Punkten.

Merkmale wie Strichstärke, gezeichnete Verbindungspunkte (Dots) oder Bus-Dicke sind **nur weiche Hinweise zur Klassifizierung**, nie alleiniges Kriterium – ein anderer CAD-Stil oder Altium druckt die kleinen Connections evtl. gar nicht. Wo weder Netzliste noch saubere Geometrie tragen (Raster-PDF, Fremdquelle), übernimmt die **multimodale KI-Wahrnehmung** ("wie ein Mensch") als Auffangnetz.

## CAD-Adapter

Pro CAD-Tool ein schlanker, austauschbarer **Adapter**, der die tool-spezifische Kodierung auf das gemeinsame L1-Modell abbildet. Der Pulsonix-Adapter nutzt bevorzugt die eingebetteten PDF-Attribute (Refdes, Wert, Part-Nr., Pin-Marken mit Position, beim IC die Pin-Tabelle Nr→Name) plus die Netzliste. Ein Altium-Adapter oder der Degraded-Fall stützt sich stärker auf Geometrie/KI. Erster Rechercheschritt pro Tool: an einem echten Beispiel-Export prüfen, wie Attribute und `Block`-Feld tatsächlich kodiert sind.

## Voraussetzung im CAD-Tool: Block-Attribut pro Bauteil

Damit die Blockbildung robust ist, sollte die Blockzugehörigkeit hinterlegt sein:

- Per CAD-internem Userscript: Bauteile markieren → Attribut `Block=<Name>` setzen (z. B. `Block=DCDC_5V`).
- Alternativ aus dem Schaltplanseiten-Titel / einer großen Überschrift ableiten (häufig gilt: eine Seite = ein Funktionsblock).
- Fehlt beides, greift die visuelle Gruppierung als Fallback (mit niedrigerer Konfidenz).

## Schaltplan-Konventionen (Style-Guide) und handlungsleitende Findings

Grundhaltung: Mehrdeutigkeiten werden **nicht erraten**, sondern der Entwickler kennzeichnet sie im Schaltplan. Fehlt die Kennzeichnung, gibt das Werkzeug eine **handlungsleitende** Meldung im Stil „Kennzeichne X mit Y im Schaltplan" – das erzwingt die Korrektur in Pulsonix und hält L1/L2 sauber. Konventionen (aktuell Pulsonix; Darstellung je Tool adaptierbar):

- **Gruppierungsrahmen gestrichelt.** Eine Funktionsgruppe („SMPS additional circuit", „External Flash" …) wird durch einen **gestrichelten** Rahmen markiert; solide Rechtecke gelten als Symbolgrafik. → `groups`. Fehlt ein gestrichelter Rahmen: Finding „Funktionsgruppen gestrichelt kennzeichnen".
- **Ex-relevante Bauteile: gestrichelter Kreis.** Ein Bauteil im Ex-/eigensicheren Bereich (IEC 60079) wird durch einen **gestrichelten Kreis** um das Symbol markiert. Erkennung (`detect_ex_circles`): quadratische bbox, alle Segment-Endpunkte auf einem gemeinsamen Radius, regelmäßige Lücken (gestrichelt) — unterscheidet zuverlässig vom durchgezogenen Kreis-Symbol. → `ex_circles_pt` + `components[].ex_relevant` (Bauteil-Mittelpunkt im Kreis). Im Viewer-SVG blau nachgezeichnet (Blau = Konvention eigensicherer Stromkreise). Grundlage für spätere Ex-Prüfungen (Kriechstrecke, Bauteil-Zulassung, Grenzwerte).
- **Dummy-/Platzhalter-Bauteile kennzeichnen** (Attribut `Dummy=Yes`). Sonst Finding „platziert, aber ohne Netz – als Dummy kennzeichnen oder beschalten" (statt fälschlich als Revisions-Mismatch gewertet).
- **Off-Sheet-Signale sind Ports, keine Bauteile.** Pulsonix kodiert im versteckten Textlayer Sonderzeichen als `XZ<hex>`: `.`→`XZ2E`, `_`→`XZ5F`. Eine echte Pin-Marke ist `<refdes>.<pin>` (= `<refdes>XZ2E<pin>`); ein Signalname wie `N12_I2C_SCL` erscheint als `N12XZ5F…` und darf **nicht** als Bauteil-Pin gewertet werden. (Dieser Fehler hat anfangs ein Phantom-Bauteil erzeugt.)
- **Constraints im Schaltplan** (ESD, Strom, Kriechstrecke/Ex) als Attribut/Notiz hinterlegen, exportierbar → `nets[].constraints` (Phase 4b).

Konsistenz (`verdict`) meldet nur echten Revisions-Skew (PDF-Refdes fehlt in der Netzliste); alles Kennzeichnungsbezogene läuft als `style_findings` mit konkretem Handlungshinweis.

## Verarbeitungspipeline

1. **Netzliste parsen** (ACCEL-ASCII oder PADS) → Bauteile mit Attributen + Netze (Pin↔Netz). Rastereinheit aus `fileUnits`.
2. **PDF laden**: Vektorprimitive + Text mit Koordinaten + eingebettete Attribute extrahieren **und** Seiten rendern (für multimodale Analyse).
3. **Bauteilerkennung** (Bauteile zuerst): Refdes-Anker + Wert + Pin-Marken; `kind` aus Refdes-Präfix/Wert; Symbolcluster zuordnen.
4. **Merge** Netzliste ↔ PDF über Refdes: Netzliste liefert Konnektivität + BOM, PDF liefert Platzierung/Kontext/Kommentare.
5. **Wires & Junctions** aus der Geometrie ableiten (orthogonale Segmentzüge, explizite Junctions) – als Kreuzcheck gegen die Netzliste; Abweichung = Finding.
6. **Werte normalisieren** (RKM → `value_si`).
7. **L1 schreiben** (`l1-schematic-schema.md`).
8. **L2 ableiten**: geplant waren Blöcke, Interface/Ports, Nähe, Signalfluss, Blockklassifikation; umgesetzt sind Blocknachbarschaft, galvanische Domänen und Pin-Nähe (`zwischenformat-schema.md`).
9. **Verständnis-Artefakt** erzeugen und Verifikations-Schleife starten.

## Verständnis-Verifikation (Kernschritt, nicht optional)

Bevor ein Check läuft, spiegelt der Agent sein Verständnis pro Block grafisch **und** textuell zurück:

- **Textuell**, z. B.: *"Block PHY = 10BASE-T1L-Ethernet um N5 (ADIN1100). MDI-Seite TXP/TXN/RXP/RXN zum ETH-Bus (Port zum Top-Level). AVDD_H mit C60 (100nF) direkt am Pin, C65 (10nF) dahinter. Oszillator Z4 25 MHz. Offene Frage laut Kommentar: 18pF-Load-Caps an Z4, obwohl Oszillator (kein Quarz)."*
- **Grafisch**: im CircuitXaminer-Viewer – der frame-freie L1→SVG-Render des Blocks (erkannte Netze/Pins, unsichere Stellen markiert) plus, für den Überblick, ein aus L2 abgeleitetes Mermaid-Blockdiagramm.

Der Mensch bestätigt/korrigiert; die **bestätigte Blockklassifikation wird persistiert** (`human_confirmed`), damit sie ab dem zweiten Lauf ein Faktum ist und das Review reproduzierbar bleibt.

## Debug-/Export-Ansichten: der CircuitXaminer-Viewer

Darstellung und Interaktion laufen über einen **eigenen Viewer** (Details in der Vision):

- **Renderer L1 → SVG** (Eigenbau, keine schwere Abhängigkeit): rendert Blockausschnitte frame-frei; ein Codepfad für Bildschirm und Doku-Export (SVG/PNG/PDF).
- **Interaktive Shell** (PySide6/Qt, `QGraphicsView` + `QDockWidget`): klickbare Blöcke → Schaltung/Berechnung/Factsheet/HDD im Seitenpanel; zugleich GUI-Basis für den Blockdiagramm-Editor (Phase 5).
- **Mermaid** für die grobe Block-Hierarchie, **LTSpice `.asc`** optional als leichter Re-Zeichnen-Export.

KiCad wird wegen der schweren Abhängigkeit nicht für den Kern gesetzt. Das L1/L2-Format bleibt die Wahrheit; alle Ansichten sind abgeleitet.

## Netz-Constraints & Design-Entscheidungs-Log

Über die reine Konnektivität hinaus tragen Netze Anforderungen (ESD, Stromtragfähigkeit, Kriechstrecken/Ex) und Bauteile implizites Entscheidungswissen (warum dieses Teil, welche Alternativen, auch pragmatische Gründe). Beides wird im L1-Format am Netz bzw. als `design_decisions` hinterlegt (Schema dort). Ein Teil der Constraints lässt sich automatisch vorschlagen (Netz am Steckverbinder → ESD-Flag), der Rest kommt aus Requirements oder manuell. Der Entscheidungs-Log ist die Basis für den späteren HDD-Export (Vision Phase 4c).

## Application-Note / Fremd-PDF (Degraded)

Dieselbe Pipeline mit schwächeren Eingaben: keine Netzliste, keine Attribute – alles aus der visuellen Schicht mit niedriger, klar markierter Konfidenz. Nutzen: qualitatives Erfassen von Standardbeschaltungen zur Anreicherung der Factsheets, nicht als strukturelle Wahrheit über ein reales Projekt.

## Implementierungs-Erkenntnisse (Stand Teilprojekt 1, an Phy- und MCU-Blatt validiert)

**Pulsonix-Textlayer-Kodierung.** Sonderzeichen als `XZ<hex>`: `.`=`XZ2E`, `_`=`XZ5F`. Echte Pin-Marke = `<refdes>.<pin>` (= `<refdes>XZ2E<pin>`) mit Position; der BGA-Ball steht als `<pin>`. Off-Sheet-Signalnamen (`…XZ5F…`, z. B. `N12_I2C_SCL`) sind **keine** Bauteile – sonst entstehen Phantom-Bauteile.

**Ausschnitt/Clip – gelöst (automatisch).** Der Analyse-Bereich wird jetzt inhaltsgetrieben bestimmt (`build_l1.auto_content_clip`): Hüllbox aus Verbindungspunkten + Bauteil-Pin-Marken (liegen garantiert nur im Schaltungsteil, nie im Zeichnungsrahmen/Titelblock) plus kleiner Rand. Damit fällt der Rahmen zuverlässig weg, ohne feste Koordinaten pro Blatt. Ein manueller Clip (8 CLI-Argumente) bleibt als Override möglich. Der erkannte Rahmen (`frame_pt`) und best-effort Blatt-Metadaten (`sheet`) werden im L1 nur als Kontext/für Fehlermeldungen mitgeführt. Frühere Falle (zu enger Clip schnitt N11-Pins/MCU-Busse ab) ist damit erledigt; Randnahe Busse jenseits der Inhalts-Hüllbox können knapp wegfallen – für die Konnektivitätsprüfung unerheblich (Netze kommen aus der Netzliste).

**Netz-/Power-/Signal-References.** Erkennung über die **Pfeilspitze**: der Scheitel (gemeinsamer Endpunkt zweier ~45°-Diagonalen) zeigt vom Schaltkreis weg, Richtung Scheitel→Basis = zum Schaltkreis (Orientierung). Zwei Scheitel = bidirektional (z. B. VCAP). Ein Label **ohne** Pfeil/Dreieck (reine IC-Pin-Beschriftung wie VDD/VSS direkt am Pin) ist **kein** Flag → herausfiltern.

**Busse vs. Seitenrahmen.** Beide sind dick (3,6 pt). Der Seitenrahmen bildet ein geschlossenes Rechteck an den Blattkanten; ein Bus ist ein einzelnes Segment mit Bus-Namen; der Bus-Name am äußeren Ende = Block-Port.

**Gruppenrahmen – gelöst.** PyMuPDF meldet die Strichelung **nicht** als Attribut (`dashes` ist immer `[] 0`); ein gestrichelter Rahmen liegt beim Export als viele kurze Liniensegmente vor. Zuverlässiges Merkmal: ein Drawing, dessen ≥ 6 Liniensegmente **alle** (> 60 %, alle vier Kanten belegt) auf den Kanten seiner **eigenen BBox** liegen, ist ein gestricheltes Rechteck — im Gegensatz zu einer durchgezogenen Symbolgrafik (1 `re`-Item oder 4 lange Linien) und zu Leitungen (bilden keine geschlossene Rechteck-Hülle). Größenfilter (40 … 150 000 pt²) hält Symbol- und Seitenrahmen fern; Mittelpunkt-im-Clip statt vollständiger Enthaltung, weil Rahmen leicht über einen knappen manuellen Clip ragen dürfen. An rev64 verifiziert: 8/8 Funktionsgruppen exakt, kein Fehltreffer, Phy-Blatt 0. Kür (offen): Gruppen-Label („PROGRAMM INTERFACE" …) aus dem Text im Rahmen ableiten.

**Render (Viewer).** Bewusst **synthetische** kind-Symbole statt der PDF-Geometrie, weil der Textlayer unsichtbaren Riesentext enthält (z. B. „D1" mit 355 pt, Render-Modus 3), der einen treuen Geometrie-Render verunstaltet. Konventionen: **GND blau, VDD/Power rot, RefDes dunkelblau**; C = zwei Platten, R = weißer Kasten, L = gefüllter Kasten, Leads außerhalb des Körpers; IC-Körper eingerückt, Pins zeigen nach außen. RKM-Werte auf 6 signifikante Stellen gerundet.

## Zwei Import-Wege → dasselbe L1 (EDIF ist Standard)

L1 kann aus **zwei Quellen** erzeugt werden. Beide schreiben **dasselbe L1-Schema**, daher laufen `render_l1.py` und die Checker in beiden Fällen unverändert.

- **EDIF 2.0.0 (`build_l1_edif.py`) – STANDARD.** OrCAD-EDIF-Export aus Pulsonix. Das Format trägt die Schaltplan-Struktur **explizit**: Instanz-Orientierung (`orientation R90/R270/MX…`), Wire-Segmente **pro Netz** (`figure WIRE`), Pin-Koordinaten (`connectLocation dot`), Konnektivität (`net/joined/portRef`). Ports/GND/Power/Testpunkte sind eigene Zell-Instanzen (`portImplementation` mit `DGND`/`VCC`/`SIGNAL`/`INPUT`/`TESTPUNKT`), Bus-Terminals sind `cellType RIPPER` (45°), Gruppen sind `commentGraphics`-Polygone mit `GROUPS`-Property + `annotate`-Titel, Ex-Kreise sind `DASHED`-Kreise. → korrekte Rotation, vollständige Leitungen, keine Heuristik. Eine Datei enthält **alle Blätter**; Blatt per Seitenname oder Refdes wählen. Parser: `edif.py` (schlanker S-Expr-Parser; EDIF nutzt **kein** Backslash-Escape). **Y-Flip** nötig (EDIF Y-up → SVG Y-down).

```
capabilities\schematic\build_l1_edif.py            "<edif>"  out\x_L1.json  D1                 # EDIF (Standard)
capabilities\schematic\render_l1.py               out\x_L1.json  out\x.svg                       # gemeinsamer Renderer
```

## Altium-Projekt (.PrjPCB) → L1

Ein Altium-Schaltplan ist ein **Projekt** aus mehreren `.SchDoc`; `inputs.schematic`
nennt die `.PrjPCB` (`cad_type: altium`), der Build-Stempel erfasst zusätzlich
jedes Blatt (`schematic_source.dependent_files`). Ein einzelnes `.SchDoc` ohne Projekt
(etwa ein in Altium gezeichnetes ExBD) geht als Ein-Blatt-Projekt ohne Varianten und
Kanäle. Drei Schichten:

| Modul | Aufgabe |
|---|---|
| `altium_schdoc.py` | EIN Blatt: OLE-Stream `FileHeader`, Records, Bauteile/Pins (nur das gezeigte Teil eines mehrteiligen Bauteils: `CurrentPartId`, `DisplayMode`), Blocksymbole + Einträge, Ports, Power-Ports, Net-Labels; geometrische Konnektivität je Blatt (`SchDoc.connectivity`) |
| `altium_prj.py` | das Projekt: Blattliste, Varianten, Kanal-Format, Hierarchie ab dem Wurzelblatt, hierarchische Netzauflösung mit EINEM projektweit eindeutigen Namen je Netz |
| `build_l1_altium.py` | eine Blattinstanz → L1 (dasselbe Schema wie Pulsonix/EDIF) |

**Seiten.** Je Blattinstanz eine L1-Seite: Wurzel = Dateiname (`Thermostat`), Unterblatt
`<Block>:<Datei>` (`U_AFE:AFE`). Ein mehrfach eingebundenes Blatt (mehrere Blocksymbole
auf dieselbe Datei oder `Repeat(Name,1,4)`) ist ein **Kanal**: je Kanal eine Seite und ein
Block (`U_TEC_driver_1`), RefDes nach `ChannelDesignatorFormatString` der `.PrjPCB`
(`$Component_$ChannelIndex` → `R51_1`). Der Teilbuchstabe eines mehrteiligen Bauteils
sitzt wie in Altium vor dem Kanal (`IC18A_1`, `refdes_base` `IC18_1`, `gate` `A`).
Kanalindex bei zwei Blocksymbolen gleichen Namens = Reihenfolge im Wurzelblatt. Nur
mehrfach eingebundene Blätter sind Kanäle; ein einmal eingebundenes Blatt hat kein Suffix
(`U6A` auf einem solchen Blatt ist das Gatter A eines zweiteiligen Symbols).

**Kanäle als Vorlage prüfen** (Stand 2026-11-26). Befund am Demo: `refdes_base` war schon
richtig (Gatter ab, Kanal bleibt: `U6A` → `U6`, `U7B` → `U7B`), es fehlte aber jede
Kennzeichnung des Kanals. Umsetzung:
1. L1 trägt den Kanal ausdrücklich (`channel` an Seite und Bauteil, `refdes_tpl`,
   `refdes_base_tpl`, `name_tpl` am Netz; l1-schematic-schema.md „Kanäle“).
2. Befunde: `findings.fold_channels` in `ProjectContext.add` (jeder Prüfschritt, kein
   Checker): Befund in die Vorlage umschreiben (Kanal-RefDes/-Netze → Vorlagenname); ist
   er in JEDEM Kanal gleich, bleibt einer mit `template` = {Vorlage, Kanäle, RefDes}.
   Sammelbefunde (Null-Leitungen) fassen VOR dem Sammeln zusammen (`ctx.fold`).
3. Instanzen: `find_new_instances` legt Kanal-Bauteile unter `refdes_base_tpl` an (`U7`),
   `channels.expand_instances` verteilt sie im Kontext auf die Kanäle; ein einzeln
   eingetragener Kanal (`U7B`) geht vor.
4. Blatteinträge an einem Kanal-Blocksymbol benennen ein Netz DES Kanals und tragen sein
   Suffix (`RELAY_NC` an `U_RELAY2B` → `RELAY_NCB`); vorher hießen die Netze aller Kanäle
   gleich und der Import meldete „Zwei getrennte Netze heißen …“.
5. Einheit statt Namensvergleich: `checklib.unit_of`/`unit_parts` sammeln die Gatter
   einer Einheit (Beschaltung, Bus); `check_project.refdes_sheet_index` ordnet Einheiten
   ihrem Blatt zu.
Offen: Nachweis und Coverage zählen weiter je Kanal; ein Repeat-Blocksymbol
(`Repeat(Name,1,4)`) mit gemeinsamen Einträgen bleibt ein Netz für alle Kanäle.

**Konnektivität im Blatt.** Drähte mit gemeinsamem Punkt oder T-Stoß (Eckpunkt auf
Segment) sind verbunden, eine Kreuzung nur mit Junction. Pin-Spitze (`Location +
PinLength·Richtung`), Net-Label, Power-Port, beide Port-Enden und Blatteinträge hängen an
jedem Draht, den sie berühren, und an jedem Objekt am selben Punkt (Power-Port direkt am
Pin). Lage der Blatteinträge: `10·DistanceFromTop + DistanceFromTop_Frac1/100000`.

**Netze über die Hierarchie.** Port im Unterblatt ↔ Blatteintrag gleichen Namens am
Blocksymbol; Power-Ports und versteckte Pins (`HiddenNetName`) global; Net-Labels und
Ports gleichen Namens nur innerhalb ihrer Blattinstanz. Name (Altium „Net Identifier“):
Net-Label vor Power-Port (`PowerPortNamesTakePriority` dreht das), dann Blatteintrag
(`AllowSheetEntryNetNames`), dann Port (`AllowPortNetNames`); bei gleichem Rang die
höhere Ebene. Labels im Kanal tragen den Kanalindex (`CurrentSet_2`). Ohne Bezeichner
`Net<RefDes>_<Pin>` (Bauteil, nicht Teil: `NetIC9_123`). Zwei getrennte Netze gleichen
Namens: der stärkere behält ihn, der andere bekommt `_<Block>` + Importer-Befund. Weil
`netmodel.py` nach NAMEN vereinigt, ist diese Eindeutigkeit Pflicht.

**Bauteile.** `part` = Library-Bauteil (`DesignItemId`), `symbol` = `LibReference`, Wert
aus `Comment` (Verweis `=Value` aufgelöst) über `rkm.parse_value` (Ingenieursschreibweise
`10k`, `2.2uF`, `220R@100MHz`), MPN aus dem Parameter, den die Konvention nennt
(`mpn_attr`), `dnp` nach `CurrentVariant` (`Kind=1`, erkannt über den UniqueId-Pfad
Blocksymbol-IDs + Bauteil-ID, also je Kanal). Einpolige Testpunkt-Bauteile (kind
TESTPOINT) werden `test_points`. Power-Ports: Masse-Formen (Power/Signal Ground, Earth)
sind `gnd`; ein Balken/Kreis mit Masse-Namen ebenfalls (zentrale Namensregel der
Potential-Tabelle), sonst `power`.

**Koordinaten.** Altium-Einheit 10 mil = 1000 EDIF-Einheiten, dann `UNIT_PT` (50 mil),
Y gespiegelt, NICHT auf ein Raster gerundet (Blatteinträge liegen auf 50 mil zwischen
100-mil-Pins).

**Noch nicht.** Busse, Bus-Einträge und Harnesses verbindet der Import nicht
(Importer-Befund `altium_unsupported`); Off-Sheet-Connectors und flache Projekte ohne
Ports sind ungetestet. Freie Grafik bleibt draußen. Erprobt an Sinara Thermostat 2.2.2
(8 Blattinstanzen, 2 Kanäle, 300 Netze): RefDes deckungsgleich mit dem PDF des Projekts.

```
capabilities\schematic\altium_prj.py      "<projekt.PrjPCB>"                              # Übersicht
capabilities\schematic\build_l1_altium.py "<projekt.PrjPCB>" out\x_L1.json U_AFE:AFE       # eine Seite
capabilities\schematic\altium_schdoc.py   "<blatt.SchDoc>"                                # Record-Statistik
```

## Zentrale Stil-Definition (`render_l1.STYLE`)

Es gibt **keine separate Style-Datei** — der Stil ist das Dict **`STYLE` in `capabilities/schematic/render_l1.py`** (nahe dem Dateikopf), gemeinsam für beide Import-Wege. Grundgedanke: **eine einzige Stelle** für Farben, Füllungen, Umschalter und Schriftgrößen, statt magischer Zahlen im Zeichencode. Enthält u. a. `diode_fill` (Halbleiter-Körper gefüllt ↔ Kontur), `hide_2way_junctions` (kein Punkt an reinen Durchführungen), Farben (`symbol`/`wire`/`ic_fill`/`ic_stroke`/`refdes`/`value`/`ex`/`gnd`/`power`/`wire_off_grid`) und Schriftgrößen (`refdes_size`/`value_size`/`port_size`). Wer das Aussehen ändern will, ändert nur `STYLE`.

## Werkzeuge (`capabilities/schematic/`)

`edif.py` (EDIF-S-Expr-Parser), `build_l1_edif.py` (EDIF→L1, **Standard**), `altium_schdoc.py` + `altium_prj.py` + `build_l1_altium.py` (Altium-Projekt→L1), `rkm.py` (RKM↔SI, `parse_value` für Ingenieursschreibweise), `render_l1.py` (SVG-Render + `STYLE`), `build_l2.py` (L2); die Checker liegen in `capabilities/checks/` (Übersicht: [`CLAUDE.md`](../CLAUDE.md)). Ausgaben im Projekt unter `<xaminer>/import_L1/`, `import_L2/`, `renderings/`; Scratch nach `out/`.

## Nächste Stoßrichtungen (Roadmap)

1. **Mehrblättrige Hierarchie.** Das EDIF enthält alle 9 Seiten (B1–B8 + TOP). Off-Sheet-Signale/Bus-Ports über Blattgrenzen verbinden (TOP-Blatt = Blockverdrahtung) → projektweite Netzsicht statt Einzelblatt.
2. **L2-Ableitung aus EDIF-L1.** Blöcke/Interfaces/Ports + Klassifikation direkt aus der reichen EDIF-Struktur — so nicht umgesetzt, Ist-Stand und offene Idee „Funktionsmodell“ in `zwischenformat-schema.md`.
3. **Kennzeichnungen nutzen.** `ex_relevant` + `ex_circles` sind da → Prüfungen auf gekennzeichnete Bauteile (Kriechstrecken/Trennabstände) als Erweiterung.
4. **Review-Notizen als Findings.** Datierte Entwickler-Kommentare im Schaltplan (`annotate`, z. B. „andere Diode", „Typo", „C_load = 6.6uF") als handlungsleitende Aufgabenliste extrahieren.
5. **Bus-Signalauflösung.** Über die Ripper (`&2` = Signalseite) die einzelnen Signale eines Busses auflisten (welche Netze laufen im RMII-/ETH-Bus).
6. **CAD-Adapter/Profil.** CAD-spezifische EDIF-Konstanten (RIPPER-Zelle, `GROUPS`/`DASHED`-Property, `orientation`-Konvention, Zell-Namensprefixe DGND/VCC/…) in ein Profil bündeln → andere EDIF-2.0.0-Exporteure (Altium etc.) andocken.
7. **Label-Entzerrung.** In sehr dichten Pin-Zonen (obere MCU-Kante, DISPLAY-Block) überlappen einzelne Netznamen-Texte noch — kollisionsbewusste Platzierung (rein kosmetisch).

## Aufgaben für Claude Code (Reihenfolge)

1. Netzlisten-Parser: ACCEL-ASCII (`.net`) und PADS (`.asc`) → Bauteile + Netze + Attribute.
2. PDF-Lade-/Render-Modul (Vektor + Text + eingebettete Attribute + Seiten-Rendering).
3. Pulsonix-Adapter (eingebettete Attribute; Abbildung auf L1).
4. Bauteilerkennung (Refdes-Anker, `kind`, Pin-Marken) + Merge mit Netzliste über Refdes.
5. Wires/Junctions aus Geometrie + Kreuzcheck gegen Netzliste; Wert-Normalisierung (RKM).
6. L1-Writer (`l1-schematic-schema.md`).
7. L2-Ableitung (Blöcke, Ports/Bus, Nähe, Klassifikation) → `zwischenformat-schema.md` (nur Nähe umgesetzt).
8. Verständnis-Artefakt (Mermaid + PDF-Overlay) + Verifikations-/Persistierungs-Schleife.
9. Testen an: (a) Board A (Pulsonix-PDF + `.net` + `.asc`), (b) einem Altium-Export, (c) einer Application-Note-PDF im Degraded-Fall.
