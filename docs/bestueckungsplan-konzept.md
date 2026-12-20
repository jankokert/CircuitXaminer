# Bestückungsplan und Cross-Select

Status: **[P]** Phasen 0 bis 3 umgesetzt (Reader, Layout-Modell, `inputs: layout`,
Anzeige, Cross-Select, eigenes Fenster), aus Phase 5 Drehen und RefDes-Suche, dazu die
Platinenansicht (Oberfläche, Silkscreen); Phase 4, Tooltip und PDF offen.
Stand 2026-11-27: Altium-`.PcbDoc` gelesen (Abschnitt „Altium“); 2026-12-15:
KiCad-`.kicad_pcb` gelesen (Abschnitt „KiCad“).

**Stand:** Die drei Pulsonix-14-Boards (Board A, Board B, Board C) werden
gelesen, Board D (älteres Schema 7212) noch nicht. Format, Prüfergebnisse und Grenzen:
[`pulsonix-pcb-format.md`](pulsonix-pcb-format.md), Modell:
[`layout-schema.md`](layout-schema.md).

CircuitXaminer liest den Bestückungsplan aus der PCB-Datei, zeigt ihn als eigenes
Dokument und koppelt die Bauteilauswahl mit dem Schaltplan in beide Richtungen. Wie beim
Schaltplan wird nie ins CAD zurückgeschrieben.

## Festlegungen

| Thema | Entscheidung |
|---|---|
| Datenquelle | Pulsonix-`.pcb`, Altium-`.PcbDoc` bzw. KiCad-`.kicad_pcb` direkt lesen (kein ODB++-, kein PDF-Weg in der App) |
| Inhalt | fest wie der CAM-Plot „ASSEMBLY PLAN … SIDE“: Platinenkontur, Bauteilumrisse, RefDes (Lagen „Assembly …“ + „Component Name …“); ohne Rahmen, Kopftext, Revision; keine Lagenauswahl |
| Seiten | ein Eintrag; „Flip Board“ wendet die Platine (beide Seiten immer erreichbar). Gezeigt wird, was man sieht: die Unterseite gespiegelt, nie der Blick durch die Platine |
| Navigator | nach dem Schaltplanbaum, vor „Prüfabdeckung“ |
| Kopplung, erste Stufe | Bauteile (keine Pins, keine Netze) |
| Auslösung | im eigenen Fenster automatisch beim normalen Klick; in einer Fläche nur Shift+Klick; zusätzlich Kontextmenü |
| Ansicht | zunächst dieselbe Fläche wie der Schaltplan, wahlweise eigenes Fenster (zweiter Bildschirm) |
| Eigenes Fenster | per Befehl (auch Knopf in der Werkzeugleiste), kein Herausziehen mit der Maus |
| Auswahl im Plan | Fläche und Umriss in der Auswahlfarbe; zuschaltbar entweder Fadenkreuz oder blauer Glow (Standard: beides aus); der Rest bleibt unverändert |
| Zusatzinfos | Pin 1 bzw. Polung (immer sichtbar) und „nicht bestückt“; keine Befund- oder Ex-Einfärbung |
| Ansichtsfunktionen | Werkzeugleiste am Plan (gedockt und im eigenen Fenster), mit Symbolen: RefDes suchen, Drehen um 90°, Flip Board, Fadenkreuz/Glow, PCB-Oberfläche, Silkscreen, eigenes Fenster; später Tooltip (RefDes, Wert, Part, Bestückung) und PDF speichern |
| Platinenansicht | nur aus der `.pcb`, Außenlagen; „PCB-Oberfläche“ und „Silkscreen“ einzeln schaltbar, beide aus = Bestückungsplan. Lackfarbe je Projekt (`pcb: solder_mask:` in `project.cix`, Eigenschaften „Projekt“ ▸ Leiterplatte): Grün (Vorgabe), Rot, Blau, Schwarz, Weiß, Hellblau; der Druck ist auf hellem Lack schwarz, sonst weiß (`render_layout.SOLDER_MASKS`). Cross-Select wie im Plan; keine Netz-Hervorhebung (vorerst). Funde: [`pulsonix-pcb-format.md`](pulsonix-pcb-format.md) |
| PDF | Vektor, ganzes Board wie angezeigt (Drehung, Markierungen, Pin 1, nicht bestückt), ohne Rahmen und Schriftfeld |
| Koordinaten | intern dieselben wie im Pick-and-Place-Report (mm, Ursprung, Winkel, Seite) |

## Pin 1 und Polung

- **Ungepolt** sind nur Bauteile, die technisch vertauschbar sind: Widerstände und
  Kondensatoren. Alle anderen werden markiert, auch Stecker und Drosseln.
- Gepolte Kondensatoren (Elko, Tantal) kommen in den heutigen Designs nicht vor; alle
  Kondensatoren gelten deshalb als ungepolt. Taucht einer auf, ist die Regel zu
  erweitern.
- Die Marke ist einheitlich (Punkt an Pin 1, bei Dioden an der Kathode) und kommt
  zusätzlich zur Grafik des Footprints. Sie ist abschaltbar.
- Die Lage stammt aus den Pads des Footprints in der `.pcb`. Welcher Pin bei Dioden die
  Kathode ist, sagt der Pinname bzw. das Bauteilwissen, nie eine RefDes-Regel im Code.

## Befund aus der Erkundung

- `.pcb` und `.sch` benutzen denselben Container: OLE2, Stream `Contents` als
  MFC-CArchive, Schema 7308; `File_Type` ist `CPcbDocument`. Die Grundbausteine aus
  [`pulsonix-sch-format.md`](pulsonix-sch-format.md) sind damit der Ausgangspunkt.
- Die Datei nennt die Lagen „Assembly Top/Bottom“, „Component Name Top/Bottom“ und die
  CAM-Plots mit ihren Bestandteilen (`CCAMPlot`, `CCAMItemPlot`).
- Die Bauteile (`CComponentArray`) stehen weit hinten (Board C: Offset 616319 von
  735 kB). Der Objektzähler läuft fortlaufend, also muss alles davor gelesen oder an
  Ankern übersprungen werden. Die `.pcb` deklariert viele Klassen, die der
  Schaltplan-Reader nicht kennt. Das ist das Hauptrisiko.
- Vergleichsquellen zum Prüfen des Readers (nur Entwicklung):
  `_DOCS/ASS_MD/ASSEMBLY_PLAN_TOP_*.pdf` (Vektorgrafik, RefDes als Text) und
  `_DOCS/PCB_MD/ODB++/*.tgz` (Bauteillagen, Winkel, Seite, Kontur). Vorhanden für
  Board B und Board C.
- **Koordinatenkontrolle:** `_DOCS/ASS_MD/PnP_*_Pick_and_Place_*.xlsx` nennt je Bauteil
  Footprint, Pinzahl, X, Y (mm), Drehung, Seite und Spiegelung (ab Zeile 8). Der Reader
  muss diese Werte treffen; die App liest den Report nicht.
- **Unterseite:** Auf der Unterseite liegen bei Board C nur 72 Kontaktfinger
  (`KLEMMPAD`), bei Board B nur 15 Testpunkte; doppelseitig bestückt ist nur
  Board A. Mit „Flip Board“ braucht es dafür keine Regel mehr.

## Aufbau

```
.pcb ─► pulsonix_pcb.py ─► build_layout.py ─► import_L1/<Projekt>_layout.json
.PcbDoc ─► altium_pcbdoc.py ─────────┤
.kicad_pcb ─► kicad_pcb.py ──────────┘
                          App: render_layout.py (Seite, Drehung) ─► Ansicht,
                               Trefferflächen, Cross-Select
```

- Neue Capability-Dateien unter `capabilities/layout/`; die Container- und
  CArchive-Grundlagen werden aus `pulsonix_sch.py` in ein gemeinsames Modul gezogen und
  von beiden Readern benutzt (keine Kopie).
- Layout-Format (quellneutral, damit Altium später dieselbe Form füllt): Kontur; je
  Bauteil RefDes, Seite, Lage, Winkel, Footprint, Umrisse, RefDes-Text, Pads (Nummer,
  Lage; für die Pin-1-Marke), Trefferfläche. Längen in mm bezogen auf den Ursprung des
  Pick-and-Place-Reports. Eigene Formatbeschreibung `docs/layout-schema.md`.
- Drehen um 90° wirkt nur auf die Ansicht (und das PDF), nie auf das Layout-Format;
  RefDes bleiben dabei möglichst lesbar. Die Drehung wird je Projekt gemerkt.
- „Nicht bestückt“ kommt aus dem Schaltplan (aktive Variante, `dnp`) und wird grau und
  durchgekreuzt dargestellt.
- `project.cix`: `inputs: layout:` + `layout_type: pulsonix`, ausdrücklich deklariert.
  Assistent und „Projekt-Pfade ändern“ schlagen die gleichnamige `.pcb` vor. Ohne Eintrag
  gibt es keinen Bestückungsplan, sonst ändert sich nichts. `.build.json` führt die Datei
  für den Neu-Import mit.

## Zuordnung Schaltplan ↔ Layout

Ein Modul (ohne Qt, testbar) übersetzt in beide Richtungen:

- Bauteile mit mehreren Gattern: Gatter → `refdes_base` → ein Footprint; vom Footprint
  zurück zum ersten Gatter, weitere Fundstellen als Auswahlmenü.
- Zusammengefasste Stecker (`connector_groups`): Das Layout kennt die Einzel-Pins
  (`refdes_cad`, z.B. X5), der Schaltplan zeigt X3.3.
- Testpunkte: erst in einer späteren Stufe.
- RefDes ohne Gegenstück (Standunterschied `.sch`/`.pcb`): Meldung in der Statuszeile.

## Bedienung

| Aktion | Eigenes Fenster | Eine Fläche |
|---|---|---|
| Klick | Gegenseite markiert und zentriert | nur Auswahl merken |
| Shift+Klick | Gegenseite markiert und zentriert | zur anderen Ansicht wechseln, dort markieren |
| Kontextmenü „Im Bestückungsplan zeigen“ / „Im Schaltplan zeigen“ | wie Shift+Klick | wie Shift+Klick |

- **Verschieben** (Einstellung „Bestückungsplan: Verschieben“, `assembly_view.PAN_MODE`):
  `release` (Standard) — Ziehen mit der linken Taste verschiebt immer, auch auf einem
  Bauteil; Klick und Querauswahl erst beim Loslassen ohne Ziehen. `right` — die rechte
  Taste verschiebt, die linke wählt sofort; Rechtsklick ohne Ziehen öffnet das Kontextmenü.

- In einer Fläche wechselt ein normaler Klick nie die Ansicht, sonst ließe sich im
  Schaltplan nicht arbeiten. Beim Wechsel über den Navigator ist das gewählte Bauteil
  markiert.
- Die automatische Kopplung hängt allein am Fensterzustand: Herausziehen in das eigene
  Fenster schaltet sie ein, Zurückholen schaltet sie aus. Es gibt keinen eigenen Schalter.
- Die Gegenseite wechselt Blatt bzw. Platinenseite selbst. Gezoomt wird nur, wenn das
  Bauteil sonst zu klein oder nicht im Ausschnitt wäre.
- Mehrfachauswahl (Strg+Klick, Rechnung, Befund) wird mit allen Bauteilen markiert.

## Eigenes Fenster

Die Bestückungsansicht samt Werkzeugleiste (`app/assembly_panel.py`) ist ein eigenes
Widget, das entweder in der zentralen Fläche
(Stapel mit der Schaltplanansicht) oder in einem eigenen Fenster sitzt. Öffnen über das
Kontextmenü des Navigator-Eintrags, das Menü Ansicht und das Häkchen
„Eigenes Fenster“ im Konfigurations-Panel (erscheint beim Klick auf den
Navigator-Eintrag). **Vorgabe ist das eigene Fenster:** Es öffnet beim Start und bei
jedem Öffnen des Plans. Schließen per X holt die Ansicht nur vorübergehend zurück — der
Wunsch „eigenes Fenster“ bleibt; aufgegeben wird er nur ausdrücklich („In die
Hauptansicht zurückholen“, Häkchen aus). Lage und Bildschirm werden gemerkt;
„Layout zurücksetzen“ schließt das Fenster und stellt die Vorgabe wieder her.
Es ist ein
eigenständiges Fenster (`app/assembly_window.py`, gemerkt in `settings.json` unter
`assembly_window`), folgt dem hellen bzw. dunklen Design und schließt mit dem
Hauptfenster; beim nächsten Start öffnet es wieder.

## Phasen

| Phase | Inhalt | fertig, wenn |
|---|---|---|
| 0 | Format-Erkundung: Lagen, Kontur, Bauteile, Footprint-Grafik, RefDes-Texte, Pads | Board C und Board B: alle Bauteile mit Lage, Winkel, Seite wie im Pick-and-Place-Report (Gegenprobe ODB++); Überlagerung mit dem PDF passt. Sonst Entscheidung neu vorlegen |
| 1 | Reader, Layout-Format, SVG-Renderer, `inputs: layout` | Sichtprüfung der SVGs; Board A und Board D (älteres Schema 7212) gelesen |
| 2 | Navigator-Eintrag, Ansicht, Cross-Select in einer Fläche, Zielmarker | Auswahl in beide Richtungen, auch Gatter und Stecker-Gruppen |
| 3 | eigenes Fenster | Betrieb auf zwei Bildschirmen, Lage gemerkt |
| 4 | Pin 1/Polung, nicht bestückt | Sichtprüfung an Dioden, ICs, Steckern, Drosseln |
| 5 | Drehen, RefDes-Suche, Tooltip, PDF speichern | PDF entspricht der Ansicht |

Tests: Zuordnung und Reader-Bausteine an künstlichen Daten (keine Kundendaten im Repo).

## Offene Punkte

1. Spiegelung der Unterseite wie im CAM-Plot (Blick auf die Unterseite) bestätigen.

**Fortsetzung:** Markierungen mit Rollen (`assembly_marks.py`), Marken am Pin, Fokus und
Pin-Auswahl sind gebaut. Plugins hängen sich über Einhängepunkte an: eine Seitenleiste mit
eigenen Betriebsarten (`AssemblyPanel.set_side_widget`), Ebenen über der Platine
(`AssemblyView.overlays`, Knopf über `add_overlay_toggle`) und ein Zeichenwerkzeug
(`AssemblyView.editor`).

Nicht Teil dieses Plans: Befund- und Ex-Einfärbung im Plan, Befund „Bauteil nur im
Schaltplan bzw. nur im Layout“, Testpunkte, Pins/Netze.

## Altium (`.PcbDoc`)

[`capabilities/layout/altium_pcbdoc.py`](../capabilities/layout/altium_pcbdoc.py) liest die
Datei direkt in das Layout-Modell (kein Umweg über ein Zwischenformat); `build_layout`
wählt den Reader nach `inputs.layout_type` (`altium`). Geprüft am Demo-Projekt
„Embedded Controller“ (236 Bauteile, alle oben, 4 Lagen, Mehrkanal-Blätter).

- **Container:** OLE wie die SchDoc. Text-Datensätze (`Board6`, `Components6`,
  `Rules6`) und Binär-Datensätze je Primitiv-Art (`Tracks6`, `Arcs6`, `Fills6`, `Pads6`,
  `Vias6`, `Texts6`, `ShapeBasedRegions6`); Koordinaten in 1/10000 mil, y nach oben.
  Ursprung = `ORIGINX/ORIGINY` aus `Board6`, Kontur aus `VX…/VY…`.
- **RefDes und Kanäle:** `SOURCEDESIGNATOR` ist der logische Name des Blatts (in allen
  Kanälen gleich, R14). Den fertigen Bezeichner (R14A) trägt der Text mit Kennzeichen
  „Designator“ — er ist die Quelle und passt zu `altium_prj.channel_name` des
  Schaltplan-Imports; im Demo haben alle 236 Layout-Bauteile ein Symbol.
- **Lagen:** mechanische Lagen über ihren Typ (`LAYER<n>MECHKIND`: AssemblyTop,
  3DBodyTop, CourtyardTop, DesignatorTop …), nie über den Namen. Umriss: erste gefüllte
  Art aus Assembly → 3D Body → Courtyard → Bestückungsdruck (im Demo füllen nur 100 von
  236 Footprints die Assembly-Lage).
- **Oberfläche:** Bahnen/Bögen/Füllungen/Flächen der Außenlagen, Pads (rund, oval,
  Rechteck, abgerundet, Achteck) und Vias; Lötstopp-Öffnung = Kupfer + Ausdehnung (Pad-
  Angabe, sonst Regel `SolderMaskExpansion` mit Scope `All`), abgedeckt nach Pad-Flags
  bzw. Regel. Bestückungsdruck vollständig aus den Overlay-Lagen (`silk_outlines: false`).
- **Grenzen:** keine Netze, keine Innenlagen; Texte ohne Rahmenangabe (alte Dateien)
  stehen am Anker; mechanische Lagen 17–32 nur, wo die Datei sie als `V7_LAYER` nennt
  (Flächen). Unterseiten-Bauteile sind nur künstlich geprüft (Demo ist einseitig).

## KiCad (`.kicad_pcb`)

[`capabilities/layout/kicad_pcb.py`](../capabilities/layout/kicad_pcb.py) liest die Datei
mit dem S-Ausdruck-Leser des Schaltplan-Imports (`kicad_sexpr.py`) direkt in das
Layout-Modell; `build_layout` wählt ihn mit `inputs.layout_type: kicad`. Geprüft am
Beispiel „Olimex ESP32-EVB“ (KiCad 7, 170 Bauteile, 12 davon unten) gegen `kicad-cli`
(Pick-and-Place und IPC-D-356, Ergebnis in
[`kicad-importer-plan.md`](kicad-importer-plan.md) §11).

- **Koordinaten:** mm, y in der Datei nach unten. Ursprung ist der Hilfsachsen-Ursprung
  (`setup/aux_axis_origin`, derselbe wie im Pick-and-Place mit
  `--use-drill-file-origin`), sonst der Raster-Ursprung, sonst 0/0.
- **Footprints:** Kinder in Footprint-Koordinaten (ungedreht, auf der Unterseite in der
  Datei schon gespiegelt); Pads und Texte tragen ihren absoluten Winkel. RefDes aus
  `fp_text reference` bzw. ab KiCad 8 `property "Reference"` — derselbe Bezeichner wie
  im Schaltplan, Cross-Select ohne Übersetzung.
- **Lagen** über die kanonischen Namen (`F.Cu`, `B.Mask`, `F.SilkS`/`F.Silkscreen`,
  `F.Fab`, `F.CrtYd`, `Edge.Cuts`), Innenlagen bleiben weg. Umriss: erste gefüllte
  Lage Fab → Courtyard → Bestückungsdruck. Beschriftung: `${REFERENCE}` auf der
  Fab-Lage, sonst der RefDes-Text, auch wenn er im Druck ausgeblendet ist.
- **Oberfläche:** Leiterbahnen (`segment`, `arc`, mit Netz), gefüllte Zonen
  (`filled_polygon`), Grafik und Texte der Außenlagen, Pads (circle, rect, oval,
  roundrect, trapezoid, chamfered_rect, custom über das größte Polygon), Vias.
  Lötstoppöffnung = Kupfer + Rand (Pad → Footprint → `pad_to_mask_clearance`), nur bei
  Mask-Lage am Pad. Vias abgedeckt, außer `viasonmask` (bis KiCad 8) bzw. `tenting`
  (ab KiCad 9) sagt anders. Bestückungsdruck vollständig (`silk_outlines: false`).
- **Kontur:** alle `Edge.Cuts`-Formen (Platine und Footprints) zu Zügen verbunden, der
  größte ist die Kontur, weitere geschlossene sind Ausschnitte.
- **Grenzen:** Textbreite geschätzt (Stroke-Font), Langlöcher als runde Bohrung der
  kleineren Seite, `text_box` und Bildobjekte fehlen, keine Innenlagen.
