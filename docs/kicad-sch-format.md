# KiCad-Schaltplan: Format, Leser, Import

Status: **[K]** — gebaut und eingehängt (`schematic_type: kicad`). Plan, Phasen und offene
Punkte: [`kicad-importer-plan.md`](kicad-importer-plan.md). Gegenstück zu
[`pulsonix-sch-format.md`](pulsonix-sch-format.md) und dem Altium-Import.

## Eingang

`inputs.schematic` nennt die Projektdatei `.kicad_pro` (oder direkt das Wurzelblatt
`.kicad_sch`); `schematic_type: kicad`. Die Endungen `.kicad_pro`/`.kicad_sch` sind
eindeutig, der Assistent erkennt sie selbst. Unterblätter kommen aus der Hierarchie und
zählen für die Neu-Import-Entscheidung mit (`schematic_source.dependent_files` →
`kicad_prj.sheet_files`).

Gelesen werden die Formate von KiCad 6 bis 10 (`(version 20211123)` … `20260306`).
KiCad 4/5 (`.sch` mit `$Comp` und `-cache.lib`) ist ein anderes Format und nicht
angebunden (Plan K7).

## Module (`capabilities/schematic/`)

| Modul | Aufgabe |
|---|---|
| `kicad_sexpr.py` | S-Ausdrücke mit Backslash-Escape (`\"`, `\\`), Zugriffe `kid`/`kids`/`arg`/`flag`; `flag` versteht `hide` und `(hide yes)` |
| `kicad_sch.py` | EIN Blatt: eingebettete Bibliothekssymbole, Instanzen mit Transformation, Pin-Endpunkte in Blattkoordinaten, Drähte, Busse, Labels (`unescape`: `{slash}` → `/`), Junctions, No-Connect, Blätter |
| `kicad_prj.py` | Projekt: Wurzelblatt (`root_sheet`), Blattinstanzen, RefDes je Instanz, Konnektivität blattübergreifend, Netznamen wie KiCad (`netlist()`) |
| `build_l1_kicad.py` | Blattinstanz → L1-Seite; CLI wie die anderen Importer |
| `schematic_source.KicadSource` | Anschluss an Runner, App und `query.py` |

## Geometrie

- Längen in mm, Y nach unten. L1-Raster: 50 mil = 1,27 mm je Rastereinheit.
- Bibliothekssymbole stehen mit **Y nach oben**. Einsetzen: Y spiegeln, um den Winkel
  der Instanz drehen (gegen den Uhrzeigersinn auf dem Bildschirm), dann `mirror x/y`.
- Feldpositionen (Reference, Value) stehen **absolut** im Blatt. Ob die Transformation
  stimmt, zeigen erst die Pinnummern im Hersteller-PDF (Prüfung R2).

## Konnektivität

1. Verbunden ist, was zusammenfällt: Drahtenden, Pin-Endpunkte, Junctions,
   Label-Anker, Blattpins.
2. Ein Punkt auf der **Mitte** eines Drahts verbindet; zwei sich **kreuzende** Drähte
   nur mit Junction.
3. Lokale Labels verbinden innerhalb einer Blattinstanz, globale Labels und
   Power-Symbole projektweit; `hierarchical_label` ↔ Blattpin gleichen Namens.
4. Ein Power-Symbol benennt und vereint ein Netz nur mit einem `power_in`-Pin;
   **PWR_FLAG** (`power_out`) ist kein globales Netz.
5. **Versteckte `power_in`-Pins** normaler Symbole hängen am globalen Netz ihres
   Pin-Namens UND verbinden an ihrem Anschlusspunkt. In L1 tragen sie `hidden: true`,
   dazu ein `style_finding` (`kicad_hidden_power_pin`): sie gehören sichtbar ins Symbol.
6. `no_connect` verbindet nichts und markiert den Pin (`no_connect: true`).

## Netznamen

Vorrang des Treibers: globales Label > Power-Symbol > lokales Label > hierarchisches
Label > Blattpin > Pin. Lokale Namen tragen den Pfad (`/BUT1`). Unbenannte Netze heißen
wie bei KiCad 10 `Net-(REF-NAME)` — ein benannter Pin geht vor „Pad“, dann alphabetisch;
Mehrteiler mit Einheitenbuchstabe (`Net-(U1A-G)`), ein Pin-Name gleich der Nummer zählt
nicht; ein einzelner Pin ergibt `unconnected-(R9-Pad1)`.

In L1 steht der Name **ohne** führendes `/` (`BUT1`, `Unterblatt/SDA`) — so, wie der
Anwender ihn am Label sieht; `kicad_name` behält das Original. `auto_net_regex` der
Konvention erkennt `Net-(…)`/`unconnected-(…)` als automatisch vergeben.

## Bauteile in L1

- `refdes` = Referenz der Blattinstanz, Mehrteiler mit Einheitenbuchstabe (`REL1A`),
  `refdes_base` = Referenz ohne Buchstabe.
- `kind` über die Konvention (RefDes-Kennbuchstaben, Norm-Verweis) + `refine_kind`.
- `part` = `lib_id`, Wert aus dem Feld `Value` (`value_attr` unverändert), `attrs` = alle
  Felder außer KiCad-internen (`ki_…`) und Simulator-Feldern (`Sim.…`).
- `dnp` = Merkmal `dnp` **oder** Kennzeichnung im Wert nach `dnp_value_regex` der
  Konvention (Olimex: `NA(10k/R0402)`, `NA/R0603`; der Wert in Klammern bleibt als Wert).
- Power-Symbole sind keine Bauteile: sie werden `signal_refs` (Netzname = Wert).
- Zusätze gegenüber EDIF: Bauteil `in_bom`, `on_board`, `footprint`, `gate`; Pin
  `no_connect`, `hidden`; Netz `kicad_name`.

## Prüfung des Imports

`example-projects/esp32-evb/verify_import.py` vergleicht gegen drei unabhängige
Referenzen: R1 Netzliste von `kicad-cli` (Pins je Netz, Namen, Werte), R2 Textschicht
des Hersteller-PDFs (Lage der Texte und Pinnummern), R3 `kicad-cli sch upgrade` (gleiches
L1 aus zwei Formatversionen). Stand ESP32-EVB Rev. L: R1 132/132 Netze, R2 586 Texte und
289 Pinnummern, R3 identisch. Unit-Tests je Regel: `tests/test_kicad_sch.py`.

## Grenzen

- Busse (`bus`, `bus_entry`, Bus-Aliase) werden gelesen, aber noch nicht zu Einzelnetzen
  entfaltet (Plan K3); Demos mit Bussen weichen in R1 noch ab.
- Mehrfach eingebundene Blätter (Kanäle) sind nicht auf das Kanalmodell abgebildet
  (Plan K3, §4.6).
- Netzklassen, Directive-Labels und Textvariablen werden nicht ausgewertet.
- Bestückungsplan aus der `.kicad_pcb` folgt mit Plan K6.
