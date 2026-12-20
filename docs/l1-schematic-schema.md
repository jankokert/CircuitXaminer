# CircuitXaminer – L1-Importformat (Schaltplan-Schema) & Einordnung

Konsolidiert die frühere `importformat-schema.md` und `l1-format-einordnung.md`.
Beschreibt das **L1-Importformat** und begründet, warum es eigens gebaut wurde.
Die Ebenen-Leiter (L1 · Zeichnung, L2 · Funktion, L3 · Design-Intent) beschreibt
[`zwischenformat-schema.md`](zwischenformat-schema.md).

## L1 als unterste Ebene

- **L1 · Zeichnung (dieses Dokument):** die *originalgetreue* Ausgabe des
  Importers – Bauteile, Werte, Netze, Symbol-Boxen + Pin-Positionen, Leitungen,
  Junctions, Netz-Flags, Busse, Bus-Abgänge; alle Koordinaten als Raster-Ganzzahlen.
  So nah wie möglich an CAD-Tool und Netzliste. **Deterministisch, prüfbar.**
  Zu L1 gehört auch die daraus abgeleitete **Konnektivität**: das hierarchie-flache
  Netzmodell (`netmodel.py`) und die Potential-Tabelle (Masse/Versorgung).
- **L2 · Funktion:** ohne Einzelbauteil – Funktionsgruppen (Teiler, Quarz, Bus,
  galvanische Domänen …). Was tut die Schaltung? Heute in den Checkern und in
  `build_l2.py` erkannt, noch nicht als Modell abgelegt.
- **L3 · Design-Intent:** was der Mensch will (`project.cix`: Modi, Sollwerte).

**L1 ist die Wahrheit über die Zeichnung.** Die Funktion (L2) liegt darüber, der
Design-Intent (L3) wird eigens erklärt. So bleibt L1 deterministisch und testbar.

Erzeuger/Verbraucher liegen in `capabilities/schematic/` (Import, Netzmodell, L1→SVG, `build_l2`);
Checker unter `capabilities/checks/`; Runner `app/check_project.py`.

---

# L1 – Importformat

## Grundprinzipien

1. **Raster-Ganzzahlen, block-lokal.** Ursprung/Weite werden zentral aus den
   Verbindungspunkten erkannt (hier 50 mil) und einmalig über
   `to_grid()` angewandt. Stil-/Ausrichtungs-Checks werden zu Integer-Vergleichen.
   Ausnahme: frei platzierte Refdes-/Wert-Texte sind nicht rastergebunden.
2. **Refdes ist der Bauteil-Schlüssel**, direkt am Symbol (nicht in einer globalen
   Text-Liste) – so fallen fehlende/verschobene Refdes auf.
3. **Explizite Junctions statt impliziter Kreuzungen.** Verbindung nur an gesetzten
   Punkten; kreuzende Leitungen ohne Punkt sind nicht verbunden.
4. **Konnektivität aus der Netzliste** (Ground Truth); die PDF-Geometrie dient als
   Kreuzcheck. Fehlt die Netzliste, *ist* die Geometrie die Quelle (mit Konfidenz).
5. **Werte normalisiert.** Anzeige-String (`value_display`, RKM) **plus** numerischer
   SI-Wert (`value_si`) – Checker lesen nur `value_si`; String-Parsing genau einmal.
6. **Konsistenz-Cross-Check PDF ↔ Netzliste** ist Teil der Ausgabe (Revisions-Skew
   fällt auf).

## Zwei Erzeuger, ein Schema

- **EDIF 2.0.0 (`build_l1_edif.py`) – STANDARD.** OrCAD-EDIF-Export aus Pulsonix;
  trägt Struktur explizit: Instanz-Orientierung, Wire-Segmente pro Netz,
  Pin-Koordinaten, Konnektivität, typisierte Ports/GND/Power/Testpunkte,
  Bus-Ripper, Gruppen-Polygone, gestrichelte Ex-Kreise. → korrekte Rotation,
  vollständige Leitungen, keine Heuristik. Eine Datei = alle Blätter. Parser:
  `edif.py` (schlanker S-Expr-Parser, kein Backslash-Escape; Y-Flip nötig). Liefert
  zusätzlich `ex_circles_grid`, `buses`, `groups_grid` (optionaler Gruppen-Titel),
  `net_labels: []`.

Beide schreiben **dasselbe Schema**; `render_l1.py` und alle Checker laufen
unverändert auf beiden.

Dazu kommen die Original-Leser der CAD-Programme, ebenfalls mit demselben Schema:
Pulsonix (`build_l1_pulsonix.py`), Altium (`build_l1_altium.py`) und KiCad
(`build_l1_kicad.py`, [`kicad-sch-format.md`](kicad-sch-format.md)). Der KiCad-Import
ergänzt Bauteil `in_bom`/`on_board`/`footprint`/`gate`, Pin `no_connect`/`hidden` und
Netz `kicad_name` (Originalname mit „/“).

## Struktur

```jsonc
{
  "block": "PHY",
  "page": 3,                                    // Seitennummer: Position des Blatts im Dokument
                                                // (1 = erstes, leere Blätter mitgezählt; Pulsonix:
                                                // Reihenfolge der CPageList = Seitenfolge im PDF)
  "level": "L1 (Konnektivität + Geometrie, Raster-Ganzzahlen)",
  "sources": { "netlist": "...", "pdf": "..." },
  "raster": { "pitch_pt": 3.6, "pitch_mil": 50, "origin_pt": [0.43, 3.17] },

  "consistency": {
    "pdf_refdes_not_in_netlist": [],            // im PDF, aber nicht in Netzliste
    "on_sheet_but_unconnected_in_netlist": [],  // auf dem Blatt, netzlistenseitig ohne Netz
    "verdict": "OK"                             // sonst: MISMATCH (Netzliste älter?)
  },

  "components": [
    {
      "refdes": "C61", "kind": "C",             // R|C|L|IC|SEMI|OSC|CONN|SENSOR|...
                                                 // Gatter wie in der Quelle: Pulsonix C21-a
                                                 // (Gattername), X18.1 (Stecker-Pin), EDIF C21A
      "refdes_base": "C61",                      // Bauteil ohne Gatter (C21-a -> C21, X18.1 ->
                                                 // X18); aus der Quelle, nie aus der RefDes geraten.
                                                 // = die EINHEIT (checklib.unit_of): Gatter
                                                 // U6A/U6B -> U6; ein Kanal-Suffix BLEIBT (U7A,
                                                 // U7B sind zwei Bauteile, s. „Kanäle“ unten)
      // nur in einem wiederholten Blatt (Seite mit "channel", s. unten):
      //   "channel": "B"            Kanal-Kennung der Seite
      //   "refdes_tpl": "U7"        RefDes in der Blatt-Vorlage (mit Gatter: "U9A")
      //   "refdes_base_tpl": "U7"   Einheit in der Vorlage (Instanz-Schlüssel in project.cix)
      // Stecker aus Einzel-Pins (project.cix connector_groups): "refdes_cad": "X5.1",
      //   "refdes_base_cad": "X5" — so heißt der Pin im CAD; refdes/refdes_base/pin sind
      //   dann die des zusammengesetzten Steckers (X3.3 / X3 / 3)
      "value_display": "100NF", "value_si": 1e-07,
      "part": "100NF_0402_10%0_",               // originalName aus Netzliste
      "part_label": "LAN8710A-EZC",              // Name für Anzeige/MPN-Suche, zerlegt nach
      "part_library": "Lib_IC",                  // part_name_regex der Konvention (Gruppen name,
      "part_package": "QFN32",                   // library, package); ohne Regel: part_label = part
      "mpn_override": null,                      // echte MPN, falls part ein Kunden-Pseudo-Name
                                                 // ist (mpn_overrides der Konvention); nur Anzeige
      "article_no": null,                        // Artikelnummer (Attribut erp_number_attr der Konvention), sonst null
      "bbox_grid": [100, 98, 102, 108],          // klickbare Symbol-Box (Rastereinh.)
      "pins": [
        { "pin": "1", "grid": [101, 99],  "role": null },
        { "pin": "2", "grid": [101, 107], "role": null }
      ]
      // nur Pulsonix (.sch) je Pin: "pin_style": Name des Pin-Styles ("Pin1", "Cross");
      //   "pin_type" nur, wenn gesetzt (Override am Pin vor Part-Pin): output|input|
      //   bidirectional|open_collector|or_tieable|tri_state|terminator|power|ground|
      //   open_emitter|no_connect|passive|pcb_connect|mounting_hole|ancillary_pad
      // "device": "diode"|"tvs_bidir" (nur SEMI); "ex_relevant": true|false
      // "jumper_closed": [["1", "2"]] — gebrückte Pin-Paare einer Lötbrücke (jumper_closed_regex
      //   der Konvention auf dem Bauteilnamen); null = offen bzw. unbekannt
      // "labels": {"refdes": {...}, "value": {...}} — Beschriftung wie im CAD (heute KiCad):
      //   je Feld {"pos": [x, y] Ankerpunkt, "vertical": bool (von unten lesbar),
      //   "anchor": start|middle|end, "valign": top|middle|bottom, "size": Raster} oder
      //   null = im CAD verborgen. Fehlt der Schlüssel, setzt der Renderer selbst.
      // "sheet_block": true — Blocksymbol (Unterblatt-Container, meist auf TOP): die
      //   Instanz zeigt auf eine Cell mit eigenem Blatt (build_l1_edif.sheet_cells).
      //   Der Renderer zeichnet Blöcke lila, ICs schwarz wie alle Symbole.
    }
    // IC: große bbox_grid + alle Pin-Positionen. role: anode|cathode (Diode),
    // plus|minus (polarer Cap), start (Spule), base|collector|emitter (BJT),
    // gate|source|drain (FET) – aus Symbol/Labels.
  ],

  "nets": [
    {
      "name": "DVDD", "is_port": true,           // is_port: verlässt den Block
      // nur im Kanal, wenn der Kanal den Namen geprägt hat: "name_tpl": "AIN_SENSE"
      //   (Netz AIN_SENSEB) bzw. "NetU7_2" (Auto-Name NetU7B_2); globale Netze (GND) ohne
      "external_refs": ["C14", "C15"],           // Bauteile außerhalb des Blattes
      "nodes": [
        { "refdes": "N5", "pin": "35", "pin_name": "VDDIO" },  // IC-Pins benannt
        { "refdes": "C60", "pin": "2" }
      ]
    }
  ],

  "net_flags":  [ { "name": "GND", "pos_grid": [21, 90] } ],
  "signal_refs":[ { "name": "N12_I2C_SCL", "pos_grid": [143,109], "kind": "signal",
                    "orient": "left", "bidirectional": false } ],  // echte Symbol-Polygone
  "net_labels": [ { "name": "VDD", "pos_grid": [200, 33], "orient": "v",
                    "anchor": "start", "side": "above" } ], // reiner Netzname am Draht;
                    // anchor/side optional (KiCad): Text beginnt am Punkt, steht über der Leitung
  "test_points":[ { "refdes": "TP7", "pos_grid": [33, 148] } ],  // oft NICHT in Netzliste
  "buses":      [ { "name": "ETH", "seg_grid": [69,18,94,18], "port_grid": [69,18],
                    "label_grid": [70,17] } ],   // label_grid nur am ersten Segment eines Busses
  "bus_taps":   [ { "bus": "ETH", "signal": "ETH_N", "pos_grid": [77,22] } ],

  "wires_grid":          [ [[183,90],[193,90]] ],  // orthogonale Segmente (rasterexakt)
  "off_grid_wires_grid": [ [[79,31],[79,54]] ],    // nicht rastertreu -> grau + style_finding
  "junctions_grid":      [ [77,22] ]               // Verbindungspunkte
}
```

## Kanäle (wiederholte Blätter) und Gatter

Zwei Dinge hängen einen Buchstaben an die RefDes und sind streng zu trennen:

| | Beispiel | `refdes` | `refdes_base` | Einheit |
|---|---|---|---|---|
| **Gatter** (Teil eines mehrteiligen Symbols) | IC U6 aus zwei Teilen | `U6A`, `U6B` | `U6` | EIN Bauteil |
| **Kanal** (Blatt mehrfach eingebunden) | Vorlage mit U7, viermal | `U7A` … `U7D` | `U7A` … `U7D` | vier Bauteile |

`refdes_base` streift nur das Gatter ab; das Kanal-Suffix gehört zur Identität. Ein Kanal ist
nur am Feld `channel` der Seite und der Bauteile zu erkennen, nie am Namen:

```jsonc
"channel": { "template": "AIn_Isolator",   // Blatt-Vorlage (Dateiname)
             "label": "B",                 // Kanal-Kennung (Altium-Format, „_1“ -> „1“)
             "index": 2,                   // Kanalindex
             "block": "U_AIN2B" }          // Block der Instanz; null = kein Kanal
```

Bauteile im Kanal tragen zusätzlich `channel`, `refdes_tpl`, `refdes_base_tpl`, kanal-eigene
Netze `name_tpl` (s. oben). Heute erzeugt nur der Altium-Import Kanäle; Pulsonix/EDIF
kennen keine.

Verbraucher (zentral, kein Checker baut das selbst):
- `channels.py` — Index Bauteil/Netz → (Vorlage, Kanal, Name in der Vorlage);
  `expand_instances`: eine Instanz unter dem Vorlagen-RefDes (`U7`) gilt für jeden Kanal.
- `findings.fold_channels` (aufgerufen in `ProjectContext.add`) — derselbe Befund in
  JEDEM Kanal einer Vorlage wird EIN Befund mit `template`; sonst bleibt er je Kanal.
- `checklib.unit_of` / `unit_parts` — Teile einer Einheit (Gatter), Kanäle getrennt.

## Herkunft der Felder

| Feld | Quelle |
|---|---|
| `components` (refdes, value, part, article_no), `nets` | Netzliste (Ground Truth) |
| `bbox_grid`, `pins[].grid` | versteckte Pin-Marken `<refdes>.<pin>` im PDF bzw. EDIF-Koordinaten; Off-Sheet-Signalnamen sind KEINE Pins |
| `pins[].role`, `.device` | Terminal-Rolle/Polung aus Symbol-Labels bzw. Pin-Nummer; Subtyp aus Bauteilname (CA-Suffix = bidir. TVS) |
| `off_grid_wires_grid` | wie `wires_grid`, aber ein Endpunkt nicht rastertreu → separat + `style_finding` |
| `nets[].nodes[].pin_name` (IC) | eingebetteter Pin-Layer (Nr→Name) |
| `signal_refs` | nur echte Symbol-Polygone: Fünfeck (Signal-Ref, Spitze am Anschluss) / Chevron (Power/GND-Flag); `orient` zeigt IMMER vom Anschluss weg |
| `net_labels` | reine Netznamen am Draht OHNE Symbol |
| `net_flags`, `buses`, `bus_taps` | PDF-/EDIF-Geometrie + Text |
| `wires_grid`, `junctions_grid` | Vektorgeometrie, auf Raster gesnappt |

Leitungs-Validierung: rein geometrisch erkannte Segmente werden
**netzlistengestützt** gefiltert (nur behalten, was einen Terminal erreicht) —
**nur für die Darstellung**; Konnektivität kommt aus `nets`.

## Refdes-Präfix → `kind`

Primär aus dem Präfix (projekt-/firmenspezifisch, hier z. B. R/C/L Standard;
V=Halbleiter, N/D=IC, Z=Oszillator, B=Sensor, X/J=Steckverbinder), plausibilisiert
über Partname/Package.

**NetTie** (auch Sternpunkt/Star Point) ist die Ausnahme: im CAD RefDes-los, erkannt
über `net_tie_part_regex` der Library-Konvention (Zellname). Der Import legt ihn als
`kind: "NETTIE"`, `net_tie: true` an, mit Ersatz-RefDes `NetTie<Instanznummer>`
(z.B. `NetTie148` aus Pulsonix-Instanz `I00148`, projektweit eindeutig). Die beiden
Netze bleiben getrennt (Standard); nie DNP. In der
Ex-Analyse leitet er wie eine Leitung — als Domänengrenze nur mit Ex-Attribut.

**Verschmelzen ist Projekt-Einstellung** (`project.cix`, Block `import:`; in der App
unter Projekt-Konfiguration):

```yaml
import:
  zero_ohm_short: l1       # bestückte 0 Ω als Leitung: l1 (überall) | exbd (nur ExBD) | off
  merge_net_ties: false    # true: NetTie-Netze zu EINEM vereinen, Symbol wird Leitung
```

Unbestückte 0 Ω und solche mit Ex-Attribut bleiben immer Bauteil. Die Optionen stehen
im Build-Stempel — eine Änderung erzwingt den Neu-Import.

## Netzlisten-Formate (Ground Truth)

- **ACCEL ASCII (`.net`, Pulsonix)** – S-Expression. `compInst`
  (compRef/originalName + reiche `attr`: Artikel, Hersteller, `Zulassungsrelevant`),
  `net`→`node`. `fileUnits` = Rastereinheit.
- **PADS (`.asc`)** – `*PART*`, `*NET*`-Sektionen; Merge über Refdes.

## Render (Viewer)

Bewusst **synthetische** kind-Symbole statt PDF-Geometrie (der Textlayer enthält
unsichtbaren Riesentext). Konventionen: **GND blau, VDD/Power rot, RefDes
dunkelblau**; C = zwei Platten, R = Kasten, L = gefüllter Kasten, IC-Körper
eingerückt mit außenliegenden Pins. Zentrale Stil-Definition: das Dict
**`STYLE` in `render_l1.py`** (Farben, Füllungen, Schalter wie `hide_2way_junctions`,
Schriftgrößen) — eine einzige Stelle statt magischer Zahlen im Zeichencode.

---

# Warum ein eigenes Format? — Literatur-Einordnung

*Begründung fürs Projekt-Review.*

## Kurzantwort

Ein neues Austausch-*Standard*format wurde **nicht** erfunden – die Eingänge sind
Standards (EDIF 2.0.0, ACCEL-ASCII, PADS). Neu und wichtig ist L1 als
**destilliertes, normalisiertes Zwischen-Artefakt, gebaut als Eingabe für ein
automatisiertes, domänenbewusstes Review**. Kein etabliertes Format
vereint in *einem* Artefakt: (1) Verschmelzung zweier Wahrheiten (Netzliste +
EDIF/PDF-Geometrie) mit **Herkunft und Konfidenz pro Fakt**, (2) **Raster-Ganzzahlen
+ SI-normalisierte Werte** (Checks = Integer-/Zahlenvergleiche), (3) eine
**Konventions-/Review-Schicht** (Ex-Kreise, Gruppenrahmen, Off-Grid-Leitungen,
`Zulassungsrelevant`) und (4) Werkzeugunabhängigkeit + Selbst-Renderbarkeit.

## Die Formatlandschaft – und was sie *nicht* erfasst

- **SPICE-Netzliste** – reine Topologie für Simulation; keine Geometrie/Symbolik/BOM/
  Konfidenz. Kleinster gemeinsamer Nenner, bewusst.
- **EDIF 2.0.0** – klassischer herstellerneutraler Austausch (S-Expr), trägt viel
  explizit (Views, Orientierung, Wires, Pin-Koordinaten). Aber: „beschreibt
  Verbindungen, nicht Verhalten", Auslegung vendorabhängig („Import ohne Nacharbeit
  unwahrscheinlich"), verbos, keine Normalisierung/Konfidenz/Review-Schicht. **Wir
  *lesen* EDIF – L1 ist das Destillat daraus, nicht sein Ersatz.**
- **KiCad `.kicad_sch` (S-Expr)** – vollständig, aber **werkzeugspezifisch** (schwere
  Abhängigkeit, bewusst vermieden).
- **ACCEL-ASCII / PADS** – unsere Eingänge: Konnektivität + reiche Attribute (inkl.
  `Zulassungsrelevant`), aber keine Review-fähige Geometrie, keine Normalisierung.
- **ODB++ / IPC-2581 / Gerber** – Fertigungsebene, andere Abstraktion.
- **OpenAccess / IP-XACT** – mächtig, aber schwergewichtig, IC/IP-zentriert.

**Muster:** jedes Format erfasst eine Teilmenge (Simulation, Austausch, Tool-Native,
Konnektivität+BOM, Fertigung). Keines ist als **Eingabe für einen prüfenden Agenten**
konzipiert.

## Aspekt für Aspekt

| Aspekt | SPICE | EDIF 2.0 | KiCad | ACCEL/PADS | **L1** |
|---|:--:|:--:|:--:|:--:|:--:|
| Konnektivität | ✓ | ✓ | ✓ | ✓ | ✓ |
| BOM-Attribute | – | ○ | ✓ | ✓ | ✓ |
| Geometrie/Koordinaten | – | ✓ | ✓ | – | ✓ (Integer) |
| Wert-Normalisierung (SI) | – | – | – | – | ✓ |
| Herkunft + Konfidenz | – | – | – | – | ✓ |
| Konsistenz-Cross-Check | – | – | – | – | ✓ |
| Konventions-/Review-Schicht | – | – | – | – | ✓ |
| Kennzeichnungen (z. B. Ex-Kreise) | – | – | – | ○ | ✓ |
| Werkzeugunabhängig | ✓ | ○ | – | ○ | ✓ |
| Selbst-renderbar | – | ○ | ✓ | – | ✓ |

✓ ja · ○ teilweise/vendorabhängig · – nein

## Was wirklich neu ist

1. **Zwei Wahrheiten verschmolzen, mit Provenienz.** Netzliste (Konnektivität) +
   EDIF/PDF-Geometrie; jede Angabe trägt `source` und – wo unsicher – `confidence`.
   Unsicheres wird markiert, nicht kaschiert – Kern für vertrauenswürdiges Review.
2. **Deterministisch by design.** Raster-Ganzzahlen + SI-Werte → exakte,
   reproduzierbare, testbare Vergleiche (Golden-Tests).
3. **Review-/Konventions-Schicht erster Klasse.** Ex-Kreise, gestrichelte Gruppen,
   Off-Grid-Leitungen, `Zulassungsrelevant` sind *im Format* – Basis für
   handlungsleitende Findings.
4. **L1 bleibt frei von Interpretation:** Zeichnung-Wahrheit hier, alles Abgeleitete
   (L2 · Funktion) darüber, das Gewollte (L3 · Design-Intent) daneben.
5. **Ein Format, ein Renderer.** L1 trägt die volle Geometrie → speist Bildschirm
   *und* Doku-Export (frame-frei) aus einem Codepfad, ohne das Original-CAD zu berühren.

## Einordnung gegenüber aktueller Forschung (2024–2026)

- Der Trend geht zu **„spatially weighted netlist graphs", die Bauteil-Attribute,
  Konnektivität *und* Geometrie gemeinsam erfassen** – genau die Fusion, die L1
  leistet (weg von reiner Topologie).
- LLM-Ansätze arbeiten meist auf SPICE/Code und stoßen an Grenzen: Designer denken
  in Schaltbildern/Signalpfaden, nicht in Netzlisten-Text (*EEschematic*, *Schemato*).
  L1s explizite Geometrie-/Nähe-Schicht adressiert diese Lücke.
- Bild→Netzliste-Generatoren (*SINA*, *Netlistify*) lösen das inverse Problem;
  L1 nutzt die exakte EDIF-Struktur und braucht Heuristik nur im Degraded-Fall (mit
  markierter Konfidenz).

Fazit: L1 ist kein akademischer Alleingang, sondern eine **pragmatische,
industrienahe Umsetzung** genau des Repräsentations-Trends, den die Literatur als
notwendig beschreibt – zugeschnitten auf reale CAD-Exporte (Pulsonix),
Werkzeugunabhängigkeit und das Review.

## Ehrliche Abgrenzung – was L1 *nicht* ist

- **Kein neuer Netzlisten-Standard**, kein Ersatz für EDIF/SPICE – die Eingänge
  bleiben Standards; L1 ist ein *Zwischen*format.
- **Kein Verhaltens-/Simulationsmodell** (wie EDIF: nur Struktur).
- **Keine Interpretation** – Bedeutung liegt bewusst darüber: L2 · Funktion und
  L3 · Design-Intent ([`zwischenformat-schema.md`](zwischenformat-schema.md)).
- Die Neuheit liegt in **Kombination + Zielrichtung** (Review-Eingabe), nicht in
  einer einzelnen bisher unbekannten Datenstruktur.

## Offene Punkte

- Formale JSON-Schema-Datei (Draft) zur automatischen Hook-Validierung der
  Importer-Ausgabe.
- Dritter Konsistenz-Layer „gezeichnete Verdrahtung == Netzliste?" (`wires_grid` an
  `nets` binden).
- Freistehende Kommentare/Notizen extrahieren (`annotations`).
- Netz-Constraints & Design-Entscheidungs-Log (Phase 4b; Keim: `designs/<name>.yaml`).

## Quellen

- [EDIF – Wikipedia](https://en.wikipedia.org/wiki/EDIF) ·
  [EDIF, TU Wien](https://www.iue.tuwien.ac.at/phd/minixhofer/node53.html) ·
  [EDIF 2 0 0 App Note (Silvaco)](https://silvaco.com/wp-content/uploads/content/appNotes/analog/1-001_EDIF_appnote.pdf)
- [KiCad: Create a Netlist](https://github.com/KiCad/kicad-doc/blob/master/src/eeschema/eeschema_create_a_netlist.adoc) ·
  [KiCad file formats](https://github.com/aklofas/kicad-happy/blob/main/skills/kicad/references/file-formats.md)
- [Schemato – LLM Netlist-to-Schematic (arXiv 2411.13899)](https://arxiv.org/abs/2411.13899) ·
  [EEschematic (arXiv 2510.17002)](https://arxiv.org/pdf/2510.17002)
- [Netlistify (Deep Learning)](https://www.researchgate.net/publication/396395178_Netlistify_Transforming_Circuit_Schematics_into_Netlists_with_Deep_Learning) ·
  [SINA (arXiv 2601.22114)](https://arxiv.org/html/2601.22114) ·
  [PCB Netlists Explained (Flux)](https://www.flux.ai/p/blog/pcb-netlists-explained)
