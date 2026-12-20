# KiCad-Importer — Plan (mit Beispielprojekt Olimex ESP32-EVB)

Status: **[K/P]** — K0–K2 gebaut (2026-12-04, §9), K4/K5 gebaut (2026-12-05, §10;
Sichtung des Renderings durch den User offen), K6 gebaut (2026-12-15, §11; Sichtprüfung
durch den User offen), K3, K7 und K8 offen. Referenz des Gebauten:
[`kicad-sch-format.md`](kicad-sch-format.md). Gegenstück zu den gebauten Importern Pulsonix
(`pulsonix_sch.py` + `build_l1_pulsonix.py`) und Altium (`altium_schdoc.py` +
`altium_prj.py` + `build_l1_altium.py`). Ziel: KiCad-Schaltpläne (`.kicad_sch`) und
-Layouts (`.kicad_pcb`) lesen, DASSELBE L1-Schema und Layout-Modell schreiben, sodass
Renderer, Netzmodell, Checker und Bestückungsplan unverändert laufen.

Leitplanken (aus `docs/vision.md`, `docs/schematic-importer-konzept.md`):
**keine KiCad-Bibliothek im Kern** — eigener schlanker S-Ausdruck-Leser, reines Python.
`kicad-cli` dient ausschließlich der **Selbst-Verifikation** auf dem Entwicklerrechner
(optional, Tests überspringen ohne). CircuitXaminer schreibt nie ins CAD zurück.

---

## 1. Beispiel- und Referenzprojekt: Olimex ESP32-EVB

| | |
|---|---|
| Quelle | github.com/OLIMEX/ESP32-EVB, Ordner `HARDWARE/REV-L/`, Commit `a3ec2f448109cb8f35ce7cb21a027bb7c837ab61` (2026-01-19) |
| Lizenz | Repository unter **Apache-2.0** (`LICENSE`); Olimex bezeichnet das Board als Open-Source-Hardware. Vor der Veröffentlichung auf der Produktseite gegenprüfen (Hardware-Lizenz kann abweichen, s. §8) |
| Format | `ESP32-EVB_Rev_L.kicad_sch` — KiCad 7 (`version 20230121`), **ein** Blatt A2, 328 Symbole (161 Bauteile + Power-/Flag-Symbole), 724 Drähte, 135 Junctions, 136 lokale Labels, 7 No-Connect, keine Busse, keine Hierarchie; Bibliothekssymbole eingebettet (`lib_symbols`, Olimex-Bibliotheken) → keine externe Library nötig |
| Begleitdaten | `ESP32-EVB_Rev_L.pdf` (Olimex-Export, KiCad 7.0.9, 1 Seite, **Textschicht mit 2065 Wörtern** inkl. RefDes, Werte, Labels, Pinnamen), `ESP32-EVB_Rev_L.kicad_pcb` (3,3 MB), `.kicad_pro`; ältere Revisionen (A … K2) im Format KiCad 4/5 (`.sch` + `.net` + PDF + BOM) |
| Inhalt | ESP32-WROOM-32E, Ethernet-PHY LAN8710A (RMII, 50-MHz-Oszillator), USB-Seriell CH340E mit Auto-Reset-Transistoren, CAN MCP2562/SIT1050T, zwei Relais mit Treibertransistoren, Li-Po-Lader BL4054B, Abwärtsregler TPS62A02A (FB-Teiler), Supervisor BD5230, microSD, IR-Empfänger, UEXT/GPIO-Leisten |

Warum dieses Board statt des zunächst erwogenen
ESP32-PoE-ISO: aktuelles KiCad-7-Format, PDF mit Textschicht als zweite unabhängige
Referenz, Layout dabei, und fachlich ergiebig für die vorhandenen Checker:

- **`config_pin_check`:** ESP32-Strapping-Pins (GPIO0, GPIO2, GPIO12/MTDI = Flash-Spannung,
  GPIO15) und LAN8710A-Straps (PHYAD, MODE, REGOFF über LED-Pins). Die README des
  Originals beschreibt selbst einen Strap-Umbau (R46 brücken, R14 entfernen → BUT1 als
  BOOT-Taster) — ein dokumentierter Fall „Modifikation“, nachvollziehbar im Bestückungsplan.
- **`voltage_divider_check`:** FB-Teiler des TPS62A02A ↔ Netzname `+3.3V`.
- **`analog_config_check`:** PROG-Widerstand des BL4054B → Ladestrom (Rechenvorlage, z. B. `r_sets_current`).
- **`monitor_threshold_check`/Supervisor:** BD5230 (Reset-Schwelle).
- **`oscillator_check`:** 50-MHz-Oszillator am PHY.
- **`interface_check`:** CAN-Transceiver, UEXT-I²C/SPI, USB.
- **`potential_check`:** zwei 3,3-V-Domänen (`+3.3V`, `+3.3VLAN`), `PWR_FLAG`.

Die ESP32-Pinmatrix (fast jede Funktion an fast jedem Pin) macht den
`mcu_pin_multiplexing_check` hier wenig aussagekräftig; RMII-Pins sind fest und lassen
sich prüfen. Eine CubeMX-`.ioc` gibt es nicht — `mcu_pin_mapping_check` entfällt.

---

## 2. Selbst-Verifikation — drei unabhängige Referenzen

Der Import gilt erst als richtig, wenn er gegen Quellen stimmt, die NICHT aus unserem
Leser stammen. Alles läuft über ein Skript `example-projects/esp32-evb/verify_import.py`
(Ausgabe nach `out/`), das im Repo bleibt und vor jeder Änderung am Importer läuft.

| # | Referenz | Herkunft | prüft | Soll |
|---|---|---|---|---|
| R1 | **Netzliste von `kicad-cli`** (`sch export netlist --format kicadxml`) | KiCad 10.0.6 lokal (geprüft: 161 Bauteile, 132 Netze) | Partition der Pins in Netze, Netznamen, Bauteile (RefDes, Wert, Footprint, Felder, DNP), Pin-Namen/-Typen | **100 %**: jede Pin-Menge je Netz identisch; Namen identisch nach der Namensregel §4.5 |
| R2 | **PDF-Textschicht des Herstellers** (`pymupdf`, schon im venv) | Olimex, KiCad 7.0.9 — unabhängig von unserem Leser UND von KiCad 10 | Geometrie: Lage und Drehung von RefDes-/Wert-Feldern, Labels, Pinnummern; Vollständigkeit (jede RefDes, jedes Label einmal) | Seite A2 ↔ Blatt: Maßstab 72/25,4 pt je mm, Ursprung oben links; jede Feldposition auf ±0,3 mm; 0 fehlende/überzählige Texte |
| R3 | **Format-Upgrade** (`kicad-cli sch upgrade`) | dieselbe Schaltung im Format KiCad 10 (`version 20260306`, anderes Layout der Datei) | Robustheit gegen Formatversionen | L1 aus v7- und v10-Datei **identisch** (bis auf Quellpfad/Zeitstempel) |

Ergänzend:

- **Korpus für Hierarchie/Busse/Mehrteiler:** die mit KiCad 10 installierten Demos
  (`share/kicad/demos/complex_hierarchy`, `multichannel`, `video`, `interf_u` …) —
  nur lokal gegen R1, nicht veröffentlicht. Das ESP32-EVB hat keine Hierarchie und
  keine Busse; ohne diesen Korpus wären diese Pfade ungeprüft.
- **Unit-Tests ohne CAD-Daten** (`tests/test_kicad_sch.py`): kleine handgeschriebene
  S-Ausdrücke je Regel (Drehung/Spiegelung, Label-Arten, Junction, Pin auf Drahtmitte,
  versteckter Power-Pin, Mehrteiler, Bus-Vektor). Sie laufen öffentlich und ohne KiCad.
- **Layout:** `kicad-cli pcb export pos` (Position, Drehung, Seite je Bauteil) als
  Referenz für den Bestückungsplan; Pad-Netze des `.kicad_pcb` ↔ Schaltplan-Netzliste
  (fällt eine Abweichung auf, ist das ein Befund, kein Importfehler).
- **Sichtprüfung** (Regel: macht der User): L1-Rendering neben `kicad-cli sch export svg`
  bzw. dem Olimex-PDF. Keine Render-Schleifen; an der visuellen Grenze nachfragen.
- **Regression:** das Beispielprojekt kommt in die Baseline von `app/regress.py`.

R1 und R2 decken sich gegenseitig ab: R1 sagt „verbunden“, aber nichts über Lage; R2
sagt „liegt dort“, aber nichts über Verbindung. Eine Spiegelung, die zufällig dieselben
Netze ergibt (symmetrisches Zweipol-Symbol), fällt erst in R2 auf.

---

## 3. Das Format (was gelesen wird)

S-Ausdrücke; Zeichenketten in `"…"` mit Backslash-Escape (`\"`, `\\`, `\n`) — der
EDIF-Leser (`edif.py`, kein Escape) passt deshalb nicht, ein eigener Tokenizer (~60 Zeilen)
schon. Längen in **mm**, Y nach unten. Versionen am Token `(version JJJJMMTT)`:
KiCad 6 = 20211123, 7 = 20230121, 8 = 20231120, 9 = 2025…, 10 = 20260306.
Unterschiede, die der Leser kennen muss (je Punkt ein Test):

| Element | Inhalt | Versionshinweise |
|---|---|---|
| `lib_symbols` | eingebettete Bibliothekssymbole: Pins (`at x y Winkel`, `length`, Typ, Name, Nummer, `hide`), Einheiten `NAME_U_B` (Einheit, Body-Style/De-Morgan; Einheit 0 = gemeinsam), `(power)` = Power-Symbol, `extends` | Lib-Koordinaten **Y nach oben** (Spiegelung beim Einsetzen) — Hypothese, R1/R2 entscheiden |
| `symbol` (Instanz) | `lib_id`, `at`, `mirror x/y`, `unit`, `convert`/`body_style`, `in_bom`, `on_board`, `dnp`, `exclude_from_sim`, `property` (Reference, Value, Footprint, Datasheet, freie Felder mit Lage/Drehung/`hide`), `pin` (UUID je Pin) | `dnp` ab 7; Referenz je Blattinstanz in `(instances (project … (path … (reference …) (unit …))))` ab 7, in 6 zentral in `symbol_instances` der Wurzel |
| `wire`, `junction`, `no_connect` | Leitungen, Verbindungspunkte, Nicht-verbunden-Marker | — |
| `label`, `global_label`, `hierarchical_label` | Netznamen; global mit `shape` (input/output/bidirectional/tri_state/passive) | `netclass_flag`/Directive-Label ab 7 (keine Verbindung, nur Netzklasse) |
| `bus`, `bus_entry`, `bus_alias` | Busse `D[0..7]`, Gruppen `{SDA SCL}`, Aliase | — |
| `sheet` | Unterblatt: `Sheetname`, `Sheetfile`, `pin` (Blattpins ↔ `hierarchical_label` im Kind) | Mehrfach eingebundene Datei = mehrere Instanzen, RefDes je Instanz (`instances`) |
| `sheet_instances` | Seitennummern der Blattinstanzen | → L1 `page` |
| `text`, `text_box`, `polyline`, `rectangle`, `image` | freie Grafik | nicht ins L1 (Annotation), wie bei Altium |
| `title_block`, `paper` | Titel, Revision, Datum, Blattgröße | → L1-Kopf; Blattgröße für R2 |

Projektdatei `.kicad_pro` (JSON): Wurzelblatt, Netzklassen, Textvariablen
(`${VAR}` in Feldern auflösen). KiCad-4/5-Format (`.sch` mit `$Comp`, externe
`-cache.lib`) ist ein **eigener** Leser und Teil von Phase K7 (optional).

---

## 4. Architektur — Abbildung auf L1

Aufbau wie beim Altium-Import: Formatschicht, Projektschicht, L1-Abbildung.

```
capabilities/schematic/
  kicad_sexpr.py      Tokenizer + Baum (Knoten: Kopf, Argumente, Kinder; Escape; Cache je Datei)
  kicad_sch.py        EIN Blatt: Bibliothekssymbole, Instanzen mit Transformation,
                      Pin-Endpunkte in Blattkoordinaten, Drähte, Labels, Junctions, Blätter
  kicad_prj.py        Projekt: .kicad_pro / Wurzelblatt, Hierarchie (Blattinstanzen, Pfade),
                      RefDes je Instanz, Konnektivität blattübergreifend, Netznamen
  build_l1_kicad.py   Blattinstanz → L1-Seite (Bauteile, Pins, Netze, Geometrie, Felder)
capabilities/layout/
  kicad_pcb.py        .kicad_pcb → Layout-Modell (wie altium_pcbdoc.py)
example-projects/esp32-evb/
  fetch_cad.py        lädt REV-L (Schaltplan, PDF, Layout, Projekt, LICENSE) auf festen Commit
  verify_import.py    R1–R3 + Layout-Referenz, Bericht nach out/
  README.md, xaminer/project.cix
```

### 4.1 Einhängen

- `schematic_source.TYPES["kicad"]`: `ready: True`, `original: True`, Filter
  `KiCad-Projekt (*.kicad_pro);;KiCad-Schaltplan (*.kicad_sch)`. `inputs.schematic`
  nennt die `.kicad_pro` (oder das Wurzelblatt), `dependent_files` alle Unterblätter
  (Build-Stempel). `_EXT_CLI`: `.kicad_pro`/`.kicad_sch` → `kicad` (eindeutig; das
  alte `.sch` bleibt mehrdeutig und nur über `schematic_type`).
- Projekt-Assistent `app/new_project.py`: Kachel KiCad freischalten.
- `build_layout.TYPES` + `layout_type: kicad`.
- Test `tests/test_pulsonix_sch.py` (erwartet heute „KiCad nicht verfügbar“) anpassen.
- README (Importwege), `docs/l1-schematic-schema.md` (dritter Erzeuger),
  neue Formatdoku `docs/kicad-sch-format.md` (wie `pulsonix-sch-format.md`).

### 4.2 Koordinaten

mm → L1-Rastereinheit `UNIT_PT` (50 mil = 1,27 mm): KiCad zeichnet standardmäßig auf
1,27 mm, Olimex-Teile auf 2,54 mm → ganzzahlige Rasterwerte. Y bleibt nach unten
(kein Spiegeln wie bei Altium). Nicht-rastertreue Drähte → `off_grid_wires_grid` +
`style_finding`, nie runden (Lehre aus dem Altium-Import).

### 4.3 Bauteile

- `refdes` = Referenz der Blattinstanz; Mehrteiler: KiCad zeigt `U1A`/`U1B` →
  `refdes` mit Gatterbuchstabe, `refdes_base` = `U1` aus der Referenz + `unit`, nie geraten.
- `kind` über die Konvention (RefDes-Kennbuchstaben, Norm-Verweis) + `refine_kind`,
  Pin-Rollen aus Pin-Namen/-Typ wie bei den anderen Importern.
- Wert: Feld `Value`; Olimex schreibt `100k/R0603`, `100nF/10V/20%/X5R/C0402` →
  Zerlegung über die Konvention (`generic_parts`, `rkm`), nicht im Importer.
- `part` = `lib_id`, `symbol` = Bibliothekssymbol, `attrs` = alle Felder,
  MPN aus dem Feld, das die Konvention nennt (`mpn_attr`; Olimex hat keins → leer).
- `dnp` aus `dnp`; `in_bom no` / `on_board no` (Fiducials, Bohrungen, Logos) als Attribut,
  damit BOM und Checker sie richtig behandeln.
- Power-Symbole (`(power)` in der Bibliothek) und `PWR_FLAG` sind KEINE Bauteile:
  Power-Symbol → `net_flags` + Netzname (Wert = Netzname), Symbol-Vorrang in der
  Potential-Tabelle (`potentials.py`); `PWR_FLAG` → nur ein Merker für `potential_check`.
- Versteckte Power-Pins (`power_in` + `hide`, alte Bibliotheken): implizites globales
  Netz mit dem Pin-Namen → in L1 explizit als Knoten, zusätzlich `style_finding`
  „versteckter Versorgungs-Pin“ (gehört sichtbar ins Symbol).

### 4.4 Konnektivität (Hypothesen, die R1 entscheidet)

1. Verbunden sind Punkte, die zusammenfallen: Drahtenden, Pin-Endpunkte, Junctions,
   Label-Anker, Blattpins.
2. Ein Pin-Endpunkt, Label oder Drahtende auf der **Mitte** eines Drahts verbindet;
   zwei sich **kreuzende** Drähte nur mit Junction.
3. Gleichnamige lokale Labels verbinden innerhalb einer Blattinstanz; globale Labels
   und Power-Symbole projektweit; `hierarchical_label` ↔ Blattpin gleichen Namens im
   Elternblatt.
4. Bus-Labels `A[0..3]` entfalten zu `A0…A3`; `bus_entry` verbindet Bus und Draht über
   den Labelnamen, nicht über Geometrie.
5. `no_connect` verbindet nichts; markiert den Pin (wie der Pulsonix-Import No-Connect
   abbildet — beim Bau prüfen).

Jede Regel bekommt einen synthetischen Test; Abweichung zu R1 = Regel falsch, nicht
„Sonderfall“.

### 4.5 Netznamen

KiCad wählt den Namen eines Netzes nach Treiber-Vorrang (Power-Symbol / globales
Label > Blattpin > hierarchisches Label > lokales Label), lokale Namen mit Pfad
(`/BUT1`, `/Unterblatt/SDA`), unbenannte als `Net-(R1-Pad1)`. Der Leser bildet das nach
und prüft es gegen R1. **Vorschlag für L1:** der KiCad-Name ohne führendes `/` des
Wurzelblatts (`BUT1`, `Unterblatt/SDA`, `+3.3V`), damit Befunde den Namen tragen, den
der Anwender am Label sieht; die Zweitnamen eines Netzes (mehrere Labels) wie beim
Altium-Import mitführen. `auto_net_regex` der Konvention erkennt `Net-(…)`
(steht schon in `default_conventions.json`).

### 4.6 Hierarchie und Kanäle

Eine L1-Seite je Blattinstanz (`<Blattname>:<Datei>` wie bei Altium). Mehrfach
eingebundene Datei → `channel` (Vorlage = Datei, Kennung = Blattname, Index = Reihenfolge).
KiCad nummeriert je Instanz neu (R1 ↔ R101) statt ein Suffix anzuhängen:
`refdes_tpl` ist deshalb **offen** (Vorschlag: Referenz der ersten Instanz; Abbildung
der Bauteile über die Symbol-UUID, die in allen Instanzen gleich ist). Prüfung am Demo
`multichannel`.

---

## 5. Phasen

| Phase | Inhalt | fertig, wenn |
|---|---|---|
| **K0** Referenzen | `example-projects/esp32-evb/fetch_cad.py` (fester Commit, truststore, `--from <Klon>`), `verify_import.py`-Gerüst: Referenz-Netzliste (R1) und PDF-Worttabelle (R2) nach `out/` | beides reproduzierbar erzeugt; ohne `kicad-cli` klare Meldung, R2 läuft trotzdem |
| **K1** Leser | `kicad_sexpr.py`, `kicad_sch.py`: Bibliothekssymbole, Instanzen, Transformation, Pin-Endpunkte, Felder | R2-Geometrie: jedes sichtbare Reference-/Value-Feld des ESP32-EVB an PDF-Position ±0,3 mm (versteckte `#PWR`/`#FLG`-Referenzen ausgenommen) |
| **K2** Konnektivität + L1 | `kicad_prj.py`, `build_l1_kicad.py`, Regeln §4.4, Namen §4.5, Unit-Tests | R1 = 100 % für ESP32-EVB; R3 identisch |
| **K3** Hierarchie/Busse | Blattinstanzen, Kanäle, Busse, versteckte Power-Pins | R1 = 100 % für die KiCad-Demos `complex_hierarchy`, `multichannel`, `video`, `interf_u` |
| **K4** Einbindung | `TYPES` ready, Assistent, Runner, `query.py`, Doku `docs/kicad-sch-format.md`, README, CHANGELOG | `check_project.py` läuft auf dem Beispiel ohne „fehlgeschlagen“; User hat das Rendering gesichtet |
| **K5** Beispielprojekt | `xaminer/project.cix`, Konvention (§6), Factsheets ESP32-WROOM-32E (Straps, Versorgung), LAN8710A (Straps, RMII), TPS62A02A (FB), BL4054B (PROG), BD5230, CH340E, MCP2562; Design-Intent (Boot-Modus, PHY-Adresse); Baseline in `regress.py` | Report mit nachvollziehbaren Befunden; README-Kapitel „Was CircuitXaminer findet“ |
| **K6** Layout | `capabilities/layout/kicad_pcb.py` → Layout-Modell, `layout_type: kicad`, Bestückungsplan + Cross-Select | Positionen/Drehung/Seite = `kicad-cli pcb export pos` für alle Bauteile |
| **K7** (optional) KiCad 4/5 | Leser für `.sch` + `-cache.lib` | ESP32-EVB Rev K2: Netzpartition = mitgelieferte `.net` (Referenz ohne `kicad-cli`!) |
| **K8** Veröffentlichung | Beispiel in den öffentlichen Export, Lizenz/Quellenangabe, Download | `build/export_public.py --check` sauber; frischer Klon: `fetch_cad.py` + Start funktionieren |

Reihenfolge K0 → K2 zuerst (ein Blatt, volle Verifikation), dann K4/K5 (sichtbarer
Nutzen), K3 und K6 danach; K7 nur bei Bedarf (KiCad vor Eagle).

---

## 6. Beispielprojekt und Veröffentlichung

Wie beim Embedded Controller: die CAD-Daten liegen **nicht** im Repo.

- `example-projects/esp32-evb/fetch_cad.py` lädt aus `HARDWARE/REV-L/` nur
  `ESP32-EVB_Rev_L.kicad_pro`, `.kicad_sch`, `.kicad_pcb`, `.pdf` sowie `LICENSE` und
  `README.md` des Originals nach `cad_input/` (nicht versioniert), fest auf den Commit
  aus §1 — die Befunde bleiben reproduzierbar.
- `xaminer/project.cix` mit `schematic_type: kicad`, `layout_type: kicad`, Instanzen →
  Factsheets, Design-Intent; README mit Quelle, Lizenz, Start, Hinweis „Befunde sind
  keine Bewertung des Originals“.
- **Konvention:** Olimex-Eigenheiten (Wert `100k/R0603`, RefDes `BUT`, `REL`, `LED`, `FID`,
  `SD`, `USB`, `PWR` …) als eigene öffentliche Konvention
  `knowledge/customers/olimex_conventions.json` statt die Beispiel-Konvention aufzublähen. Olimex ist ein offener
  Hersteller, kein Kunde — öffentlich unbedenklich (der Export lässt sie durch, nur
  Library-Konventionen stehen in `public_exclude.txt`).
- **Download:** über `fetch_cad.py` im öffentlichen Repo; optional später ein Sammel-
  Skript `build/fetch_examples` für alle Beispiele (Plan §4 „Ablage“).
- `verify_import.py` gehört zum öffentlichen Beispiel: zeigt Interessierten, wie der
  Import gegen KiCad selbst geprüft ist.

---

## 7. Aufwand und Risiken

- **Konnektivität** ist der Kern des Risikos (Regeln §4.4, Namensvorrang §4.5);
  abgefedert durch R1 als harte Referenz und den Demo-Korpus.
- **Formatdrift** zwischen KiCad 6 … 10 (Token umbenannt: `convert` → `body_style`,
  `instances` verschoben, Felder `hide` als Kind statt Flag): R3 + Demos (Format 10) +
  ESP32-EVB (Format 7) decken drei Stände ab; KiCad 6 nur über Unit-Tests.
- **Mehrfach-Instanzen** (`refdes_tpl`) passen nicht 1:1 zum Altium-Kanalmodell (§4.6).
- **Grenze L1:** KiCad-Netzklassen, Directive-Labels, Textvariablen — gelesen, aber nur
  soweit ein Checker sie braucht.

Grobe Größe nach den Altium-Gegenstücken: Leser ~500, Projektschicht ~500,
L1-Abbildung ~350, Layout ~600 Zeilen, dazu Tests und Verifikation.

---

## 8. Offene Punkte (vor K5/K8 klären)

1. **Hardware-Lizenz** des ESP32-EVB auf der Olimex-Produktseite bestätigen (Repo:
   Apache-2.0). Da die Daten nur heruntergeladen, nicht weitergegeben werden, ist das
   unkritisch; für Screenshots/Report-Auszüge im Vortrag aber festhalten.
2. **Netznamen in L1** (§4.5): Vorschlag ohne führendes `/` — bestätigen.
3. **Kanäle bei KiCad-Mehrfachblättern** (§4.6): `refdes_tpl`-Regel festlegen, sobald
   K3 am Demo `multichannel` läuft.
4. **KiCad 4/5 (K7)** wirklich nötig? Viele offene Projekte stehen noch im Altformat.

---

## 9. Stand K0–K2 (2026-12-04)

Gebaut: `capabilities/schematic/kicad_sexpr.py`, `kicad_sch.py`, `kicad_prj.py`,
`build_l1_kicad.py`; `example-projects/esp32-evb/fetch_cad.py` und `verify_import.py`;
Unit-Tests `tests/test_kicad_sch.py` (13, ohne CAD-Daten). Noch NICHT eingehängt
(`schematic_source.TYPES["kicad"]` bleibt `ready: False` bis K4).

**Ergebnis ESP32-EVB Rev. L** (`verify_import.py`, ~5 s):

| | Soll | Ist |
|---|---|---|
| R1 Netzliste | 100 % | 132/132 Netze mit gleicher Pin-Menge **und** gleichem Namen; 161/161 Bauteile mit Wert |
| R2 PDF | alles gefunden, Lage passt | 586 Texte gefunden und an ihrer Stelle; 289 sichtbare Pinnummern an der berechneten Pin-Linie (prüft Drehung/Spiegelung, alle acht Lagen kommen vor) |
| R3 Upgrade | L1 identisch | v7 (20230121) und v10 (20260306) ergeben dasselbe L1; R1 auch auf der v10-Fassung 100 % |

Nicht prüfbar: ein Wert mit kyrillischen Buchstaben (`TB3-3.5ММ…` an CAN1) fehlt in der
PDF-Textschicht.

**KiCad-Demos** (lokal, gegen R1): `complex_hierarchy` (Hierarchie), `ecc83-pp`
(Mehrteiler), `pic_programmer` (versteckte Versorgungs-Pins, zwei Blätter), `StickHub`
= 100 %. Mit Bussen (`video`, `interf_u`, `vme-wren`) noch Abweichungen → K3.

**Beim Bau gelernt** (alles in den Modulen dokumentiert und getestet):

- Lib-Koordinaten Y nach oben bestätigt; Transformation = Y spiegeln, drehen
  (Gegenuhrzeigersinn auf dem Bildschirm), dann `mirror`.
- **Feldpositionen stehen absolut** in der Datei — sie prüfen die Transformation nicht.
  Das leisten erst die Pinnummern im PDF. Die PDF-Textschicht liegt mittig über dem
  Strichtext, aber mit anderer Schriftbreite: quer zur Schrift exakt, längs nur grob.
- **PWR_FLAG** ist ein Power-Symbol mit `power_out`-Pin und KEIN globales Netz; nur
  Power-Symbole mit `power_in`-Pin benennen/vereinen Netze (`global_power`).
- **Versteckte `power_in`-Pins** normaler Symbole hängen am globalen Netz ihres Namens
  UND verbinden an ihrem Anschlusspunkt (Demo `pic_programmer`).
- **Standard-Netznamen** wie KiCad 10: unter den Pins gewinnt ein benannter Pin vor
  „Pad“, dann alphabetisch; Mehrteiler mit Einheitenbuchstabe (`Net-(U1A-G)`); ein
  Pin-Name gleich der Nummer zählt nicht; einzelner Pin `unconnected-(U3-NC-Pad32)`.
- Labels maskieren Zeichen (`GPIO3{slash}U0RXD`) → `kicad_sch.unescape`.
- Pins mit gleicher Nummer (Schirm, mehrfache Kontakte) legt jede KiCad-Version in
  anderer Reihenfolge ab → in L1 nach Nummer und Lage sortiert.
- Olimex markiert unbestückte Teile im **Wert** (`NA(47uF/…)`, `NA(TB2 …)`), nicht mit
  `dnp` → Regel für die Konvention in K5. Ebenso fehlen dort noch die
  Olimex-Kennbuchstaben (57 Bauteile heute `OTHER`: LED, FET, REL, BUT …).
- Offen: Drahtende auf Drahtmitte OHNE Junction verbindet heute (Regel 2); im Korpus
  nur 4 Stellen in `vme-wren` (Busblatt) — Bestätigung mit K3.

**L1-Zusätze dieses Imports:** Pin `no_connect: true` (am No-Connect-Marker),
`hidden: true` (versteckter Versorgungs-Pin, dazu `style_finding`); Bauteil `in_bom`,
`on_board`, `footprint`, `gate`; Netz `kicad_name` (Originalname mit „/“).

---

## 10. Stand K4/K5 (2026-12-05)

**K4 Einbindung:** `schematic_source.TYPES["kicad"]` ist `ready`, `KicadSource` hängt
Runner, App und `query.py` an; `.kicad_pro`/`.kicad_sch` werden im Assistenten erkannt,
`project_probe.probe_project` gilt für Altium und KiCad gemeinsam. Der Runner läuft auf
dem Beispiel in ~3 s ohne „fehlgeschlagen“. Formatdoku: `docs/kicad-sch-format.md`.
Offen aus dem Fertig-Kriterium: Sichtung des Renderings durch den User.

**K5 Beispielprojekt** (`example-projects/esp32-evb/xaminer/project.cix`):

- Konvention `knowledge/customers/olimex_conventions.json`: IEEE 315 plus die
  Olimex-Präfixe; neuer allgemeiner Schlüssel `dnp_value_regex` (Wert kennzeichnet
  „unbestückt“, `Conventions.dnp_value`), für Olimex `NA(…)`/`NA/…`.
- Factsheets für die **bestückten** Teile laut Value statt der Symbolnamen: TP4054
  (Symbol BL4054B), CH340X (Symbol CH340E), SIT1050T (Symbol MCP2562), dazu
  TPS62A02A, ESP32-WROOM-32E, LAN8710A. BD5230 entfällt (U8 ist `NA`, unbestückt).
  Alle `KI-recherchiert, ungeprüft`.
- V_FB = 0,6 V des TPS62A02A in der manuellen Bauteil-Ebene (`regulator_params.yaml`)
  → der Teiler-Checker rechnet 3,287 V.
- Design-Intent: CAN_MODE = NORMAL (U6), `+3.3VLAN` = 3,3 V. Boot-Straps des ESP32 und
  PHY-Adresse des LAN8710A sind noch nicht beschrieben (GPIO0 trägt zur Laufzeit den
  50-MHz-Takt; die Straps brauchen eine Zeitbetrachtung, die es noch nicht gibt).
- Baseline: 0 FEHLER, 3 WARNUNG, 10 HINWEIS, 1 ERKANNT, 19 Bestätigungen.

**Checker-Lücken, die das Beispiel aufgedeckt hat (behoben, mit Tests):**
unbestückte Bauteile erfüllten Pflichtbeschaltungen (`pin_circuit_check`) und zählten als
Strap-Pull (`config_pin_check`); ein aktiver Oszillator hinter einem Serienwiderstand am
Takteingang wurde nicht gefunden, und der Hinweis „Taktgeber ohne Factsheet“ nannte ein
unbestücktes IC (`oscillator_check`).

**Erledigt (2026-12-15):** Taktfrequenz aus dem Olimex-Wert `Q50MHz/…` (`rkm.parse_value`
sucht bei Taktgebern eine Frequenz mit Einheit im ganzen Wert); Lötbrücken (`CAN_T1`,
`PHY_RST1`, `5.0V/3.3V1`, `BAT/BUT1`) über den neuen Konventionsschlüssel `part_kind`
(Bibliothek `OLIMEX_Jumpers` → MECH) statt über das RefDes-Präfix, die zweipoligen mit
Lötbrücken-Symbol bei jedem Pinabstand; LEDs mit LED-Symbol (Subtyp `led`);
`potential_check` nennt Domänen in der Schreibweise des Schaltplans (`label`).

## 11. Stand K6 (2026-12-15)

[`capabilities/layout/kicad_pcb.py`](../capabilities/layout/kicad_pcb.py) liest die
`.kicad_pcb` mit demselben S-Ausdruck-Leser (`kicad_sexpr.py`) in das Layout-Modell
(`layout_type: kicad`, `build_layout.TYPES`; die Endung `.kicad_pcb` schlägt den Typ vor).
Format, Lagen und Grenzen: [`bestueckungsplan-konzept.md`](bestueckungsplan-konzept.md),
Abschnitt „KiCad“. Die gemeinsame Geometrie der Leser (Bögen, auch durch drei Punkte,
Strecken zu Zügen, Lötstopp vergrößern) liegt in `capabilities/layout/layout_geometry.py`
(vorher in `altium_pcbdoc.py`).

**Gegenprobe ESP32-EVB** (Referenzen aus `kicad-cli` 10, nur Entwicklung):

- `kicad-cli pcb export pos --use-drill-file-origin`: alle 168 Bauteile mit Lage, Drehung
  und Seite exakt (±0,001 mm); GND1 und MH1 sind dort ausgeschlossen
  (`exclude_from_pos_files`), stehen im Modell aber mit (170 Bauteile, 12 unten).
- `kicad-cli pcb export ipcd356`: 581 Pads (Lage, Größe, Drehung) und 307 Vias getroffen
  (Rundung der Datei 0,0025 mm).
- Schaltplan ↔ Layout: alle 160 Bauteile des Schaltplans haben einen Footprint gleichen
  RefDes (Cross-Select). Nur im Layout: Logos und Zeichen (Logo-…, Sign-…), MH1, GND1.
  Unten liegen die Lötbrücken 5.0V/3.3V1, BAT/BUT1, CAN_T1, PHY_RST1 und die Logos.

Offen: Sichtprüfung von Bestückungsplan und Platinenansicht durch den User.
