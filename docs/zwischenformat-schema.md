# CircuitXaminer – Ebenen L1, L2, L3: Zeichnung, Verbindung, Funktion

> **Stand 2026-12-14.** Die Schaltplan-Repräsentation ist eine Leiter aus drei Ebenen.
> L1 und L2 sind gebaut; L3 wird heute in den Checkern erkannt, aber noch nicht als
> eigenes Modell abgelegt. Das früher hier beschriebene Block-/Interface-Modell wurde nie
> gebaut; es steht als Historie am Ende (Abschnitt 4).

## Die Ebenen-Leiter

Jede Ebene beantwortet eine eigene Frage; auf dem Weg nach oben fällt jeweils ein Detail
weg (wie im Chipentwurf Layout → Netzliste → RTL).

| Ebene | Frage | fällt weg | Wo | Stand |
|---|---|---|---|---|
| **CAD-Original** | Was liegt im CAD? | – | Pulsonix `.sch`, Altium `.PrjPCB`, KiCad `.kicad_pro`, EDIF | Eingabe |
| **L1 · Zeichnung** | Wie ist es gezeichnet? | das Werkzeug | `import_L1/` je Blatt ([`l1-schematic-schema.md`](l1-schematic-schema.md)) | gebaut |
| **L2 · Verbindung** | Was hängt elektrisch zusammen? | Geometrie und Blätter | `netmodel.py` (hierarchie-flach), `potentials.py` (Masse/Versorgung), Netz-Index in `checklib`, `build_l2.py` (Blockgraph, galvanische Domänen) — Abschnitt 1 | gebaut |
| **L3 · Funktion** | Was tut die Schaltung? | das einzelne Bauteil | erkannte Topologien in den Checkern (Teiler, Klemme, Quarz, Bus, Straps …) — Abschnitt 2 | erkannt, nicht abgelegt |

Quer zur Leiter, **keine** Ebenen:

- **Wissen** (`knowledge/`: Factsheets, Bauteil-DB, Normtabellen, Konvention) hilft, L2
  und L3 abzuleiten, und liefert den Checkern die Regeln.
- **Design-Intent** (`project.cix`: `instances:` mit `modes:`, `calculations:`): was der
  Mensch *will*. Gegen ihn wird vor allem L3 geprüft.
- **Befunde** (`findings.py`) sind der Abgleich: Ist (L1–L3) gegen Soll (Intent) mit
  Wissen. Entscheiden und im CAD ändern tut der Mensch.

### Checker je Ebene (Schwerpunkt)

| Ebene | Checker |
|---|---|
| L1 | `zero_wire_pin_connection_check`, `import_findings`, `connector_net_check`, `connector_group_check`, `library_check`, `package_check`; Pin-Nähe im `pin_circuit_check` |
| L2 | `potential_check`, `netlevels`, `pin_range_check`, `connector_pinout_check`, `mcu_pin_mapping_check` |
| L3 | `pin_circuit_check` (Pflichtbeschaltung), `voltage_divider_check`, `zener_clamp_check`, `oscillator_check`, `interface_check`, `config_pin_check`, `led_output_check`, `monitor_threshold_check`, `analog_config_check`, `mcu_pin_multiplexing_check` |

Die Zuordnung ist ein Schwerpunkt, keine Schnittstelle: Checker lesen heute die
L1-Blätter, das Netzmodell und die Factsheets über den `ProjectContext`, nicht eine
Ebenen-Datei.

## 1. L2 · Verbindung

L2 ist hierarchie-flach und geometriefrei: welches Netz welche Pins verbindet
(`netmodel.py`, blattübergreifend), was Masse und Versorgung ist (Potential-Tabelle
`potentials.py`), der Netz-Index für schnelle Abfragen (`checklib`) und die Aufbereitung
aus `build_l2.py`, die dieser Abschnitt im Detail beschreibt.

`build_l2.build(src, conv, model, sheets)` läuft im Runner nach dem Netzmodell und schreibt
`<xaminer>/import_L2/<Projekt>_L2.json` (dient vor allem als Cache für den nächsten Lauf).

```json
{
  "level": "L2-Ist-Graph (Block-Ebene; Nachbarschaft/Gewicht + galvanische Domänen)",
  "source": {"schematic": "<Pfad>"},
  "nodes": {
    "B4":      {"id": "B4", "type": "block", "cell": "…", "n_components": 42,
                "ex_relevant": true, "collapsed": false, "domain": "GND"},
    "IF_LINE": {"id": "IF_LINE", "type": "interface", "nets": ["LINE_N", "LINE_P"],
                "testpoints": ["X1", "X2"], "ex_relevant": true, "collapsed": false}
  },
  "edges":    [{"a": "B4", "b": "B5", "weight": 7, "nets": ["…"]}],
  "galvanic": {"domains": [], "barriers": [], "net_domain": {}, "comp_domain": {},
               "case_variants": [], "isolated": false, "findings": []},
  "layout":   {"proximity": {}},
  "stats":    {"n_nodes": 0, "n_blocks": 0, "n_interfaces": 0, "n_edges": 0,
               "n_domains": 0, "n_barriers": 0}
}
```

### 1.1 Blocknachbarschaft (`nodes`, `edges`)

- **Blöcke** = die Blätter unter dem TOP-Level-Schematic (`model["blocks"]`, ohne `TOP`).
  `ex_relevant`: Block hat ein Ex-Bauteil (ja/con/docu) oder einen Ex-Testpunkt;
  Ex-lose Blöcke sind `collapsed` (im ExBD als IC-Box gezeichnet).
- **Interfaces** = Ex-Grenzklemmen (`ex: con`), nach Netz-Basisnamen gruppiert
  (`LINE_P/LINE_N` → `IF_LINE`, Bus-Index und führendes `/` entfernt).
- **Kanten**: Gewicht = Zahl der geteilten Nicht-Power-Netze (`netmodel.is_power_net`
  zählt nicht – Versorgungen würden alles mit allem verbinden).
- Keine Positionen. Verbraucher: Blockdiagramm-Layouts ordnen stark gekoppelte
  Einheiten nah an.

### 1.2 Galvanische Domänen (`galvanic`)

`build_l2.galvanic_domains(model)` – der meistgenutzte Teil, meist direkt als Funktion
aufgerufen statt aus der JSON gelesen:

- Union-Find über die Netze, verbunden nur durch galvanisch leitende Bauteile.
  Trennbauteile (Isolator/Optokoppler/Übertrager, erkannt am Bauteilnamen über
  `BARRIER_PATTERNS`; Kondensator über zwei Massen) und Kondensatoren allgemein bilden
  keine Kante.
- Domäne = Zusammenhangskomponente mit Masse (Name: Masse mit GND-Symbol vor anderen).
  Teile ohne Masse bekommen ein abgeleitetes Bezugspotential
  (`potentials.derive_reference`: `_N` eines Paars, sonst Stecker-Netz). Kapazitiv
  angebundene Inseln werden der Domäne zugeschlagen, an die sie koppeln.
- Ausgaben: `domains`, `barriers` (mit Evidenz), `net_domain`/`comp_domain`,
  `case_variants` (Netznamen, die sich nur in Groß/Klein unterscheiden).
- Verbraucher: `potentials.attach_domains` (Domäne je Netz in der Potential-Tabelle),
  `potential_check` und Plugins.

### 1.3 Pin-Nähe (`layout.proximity`)

`build_l2.pin_proximity` (Grundlage `capabilities/schematic/wire_graph.py`) – das einzige
Stück des ursprünglichen Entwurfs, das so umgesetzt ist; projektweit je IC statt je Block:

```json
"layout": {"proximity": {
  "N11": {"sheets": ["B4:Page1"], "n_pins": 9,
          "pins": {"8": [{"refdes": "C37", "value_display": "100NF", "path": 34.0, "rank": 1}]}}
}}
```

„Nah“ heißt **mit einer gezeichneten Leitung am Pin**: Der Weg folgt den Segmenten (Endpunkt
und T-Stoß verbinden, Kreuzungen nicht), Netzlabels und Fähnchen unterbrechen ihn. `path` ist die
Weglänge in Rastereinheiten, `rank` die Reihenfolge. Pins ohne Treffer fehlen. `n_pins` ist die
Symbolgröße, summiert über Teilsymbole. Erfasst werden heute Kondensatoren an ICs.
Verbraucher: `pin_circuit_check` (HINWEIS „besser zeichnen“ unterhalb `GROUP_DECOUPLING_MIN_PINS`).
Streng genommen ist die Pin-Nähe eine Aussage über die Zeichnung (L1); sie wird nur
zusammen mit dem L2-Graph berechnet und abgelegt.

## 2. L3 · Funktion

L3 beantwortet „was tut die Schaltung?“: Funktionsgruppen statt Einzelbauteile – „Teiler
R12/R13 am FB von U3, Vout = 3,3 V“, „Quarz Y1 an OSC_IN/OSC_OUT von U9 mit C5/C6“,
„I²C-Bus SCL/SDA mit Pull-ups R7/R8“. Diese Erkennung gibt es heute schon, aber verteilt:
Jeder Checker erkennt seine Topologie bei jedem Lauf neu und zeigt sie nur als Befund
bzw. Bestätigung (`level: OK`, `refs`, daraus die Prüfabdeckung `coverage.py`).

### 2.1 Funktionsmodell (Plan, keine Zusage)

Checker geben ihre erkannten Topologien zusätzlich als **Funktionsgruppe** ab: Typ,
Anker (IC/Pin), Bauteile, Netze nach außen, Kennwerte, erkennender Checker. Gesammelt
ergibt das L3 als eigenes, abgeleitetes Modell (je Lauf neu erzeugt, wie L1/L2). Nutzen:

- Bauteile ohne Funktionsgruppe als „nicht verstanden“ – Abdeckung von unten.
- Prüfschritt-Vorschläge für die Inbetriebnahme je Funktionsgruppe.
- Rechnungen an Funktionen statt an RefDes binden.
- Revisionsvergleich auf Funktionsebene („Teiler an U3: Vout 3,3 → 3,0 V“).
- Abgleich mit Anforderungen bzw. einem Blockdiagramm aus dem Pflichtenheft.

### 2.2 Wohin die Ideen des alten Entwurfs gewandert sind

| Idee im Entwurf (Abschnitt 4) | Heute |
|---|---|
| Klassifikation „was ist dieser Block“ | `instances:` in `project.cix` → Factsheet je IC-Instanz (IC-zentriert, kein Block mit Grenze) |
| `mode_selection`, `human_confirmed` | **Design-Intent**: `modes:` (`choice` + `note`) und `calculations:` (Soll) in `project.cix`, gepflegt im Eigenschaften-Panel |
| Erkannte Topologie (Teiler, Klemme, Bus, Quarz, Entkopplung, Barriere …) | L3, heute in den einzelnen Checkern (Abschnitt 2) |
| Hierarchie, Blöcke | Blatt-Index + Navigator, Kanäle (`channels.py`), `instance` in Befunden, Nachweis in TOP-Block-Reihenfolge |
| Ports / Interfaces | Netzmodell (hierarchie-flach); Ex-Grenzklemmen als Interface-Knoten (1.1) |
| Räumliche Schicht | `layout.proximity` (1.3); Signalfluss und Gruppen nicht umgesetzt |
| `confidence`, KI-Verständnis | bewusst ersetzt: deterministisch, fehlendes Wissen → Befund (graceful degradation) |
| `value_si` je Bauteil | steht in L1 (`components[].value_si`) |
| Mermaid-Verständnis-Artefakt | nicht gebaut; Überblick über Schaltplan, Navigator, ExBD-Blockdiagramm |

## 3. Offen

- **L3 ablegen** (2.1).
- **Trennbauteile am Bauteilnamen** (`BARRIER_PATTERNS`): besser über die Bauteilklasse
  der Bauteil-DB statt über Muster im Namen.
- **Meldungstext** in `galvanic_domains` „Kein GND-Netz über die Namensheuristik
  ('GND' im Namen)“ ist veraltet – die Masse-Erkennung läuft über die Potential-Tabelle.
- **Ablage:** L2 liegt heute verteilt (`netmodel`/ExBD-Netzmodell in `import_L1/`,
  `<Projekt>_L2.json` in `import_L2/`). Beim Bau von L3 Ordner und Dateinamen der Ebenen
  ordnen (ersetzen heißt entfernen).

## 4. Historie: ursprünglicher Entwurf (nicht umgesetzt)

Der folgende Entwurf stammt aus der Anfangszeit (Import aus Netzliste + PDF, KI-gestütztes
Verständnis). Er ist nicht gültig, bleibt aber als Ideensammlung stehen.

### Zweck (Entwurf)

Ein werkzeugunabhängiges Zwischenformat, das einen Schaltplan so abbildet, wie ihn ein
erfahrener Entwickler versteht – hierarchisch in Blöcke mit Interface, angereichert um die
räumliche Wahrnehmung (Nähe, Gruppierung, Signalfluss) und um das verstandene
Kontextwissen (welcher Blocktyp, warum so beschaltet). Gedacht als Ausgabe des Importers,
Eingabe aller Checker, wiederverwendbares Block-Bibliotheksformat und langfristig als
Format für den Abgleich mit einem grafischen Pflichtenheft/Blockdiagramm.

### Grundmodell (Entwurf): rekursive Blöcke mit Interface

Alles ist ein Block. Der Schaltplan ist der Wurzel-Block, darin Kind-Blöcke, ganz unten
Blöcke mit Bauteilen. Netze, die nur block-interne Pins verbinden, bleiben im Block; ein
Netz über die Blockgrenze wird als **Port** exponiert und eine Ebene höher verschaltet.
Netz-Mitglieder sind entweder ein Bauteil-Pin `{refdes, pin, pin_name}` oder ein Port
eines Kind-Blocks `{block_ref, port}`.

```yaml
block_id: "DCDC_5V"
name: "5V-Abwärtswandler"
source_ref: "PROJEKT_X"            # Herkunft (Projekt/Bibliothek), für Re-Use
classification:
  block_type: "buck_converter"     # wachsendes Vokabular
  main_ic: "U3"
  confidence: 0.9
  human_confirmed: false
  rationale: >
    U3 ist ein DC/DC-IC (Factsheet vorhanden). SW->L1->VOUT-Topologie erkannt,
    FB-Teiler R1/R2 am FB-Pin, Bootstrap-Cap an BST.
  mode_selection:
    - { mode_id: "POWER_ARCHITECTURE", choice: "SMPS", source: "decision_log" }
ports:
  - { name: "VIN",  direction: "in",  role: "power" }
  - { name: "VOUT", direction: "out", role: "power" }
  - { name: "GND",  role: "gnd" }
components:
  - refdes: "C1"
    value_display: "100nF"
    value_si: 1.0e-7
    unit: "F"
    placement: { sheet: 1, x: 812.5, y: 344.0 }
    pins:
      - { pin: "1", net: "VOUT" }
      - { pin: "2", net: "GND" }
nets:
  - name: "SW"
    port: null                     # rein intern
    source: "visual"               # netlist | smart_pdf | visual
    confidence: 0.8
    pins:
      - { refdes: "U3", pin: "2", pin_name: "SW" }
      - { refdes: "L1", pin: "1" }
  - name: "VOUT"
    port: "VOUT"                   # an das Interface exponiert
    pins:
      - { refdes: "L1", pin: "2" }
layout:
  signal_flow_order: ["VIN", "U3", "L1", "VOUT"]
  proximity:
    - anchor: { refdes: "U3", pin_name: "VDD" }
      ranked:
        - { refdes: "C1", value_display: "100nF", rank: 1 }
  groups:
    - { members: ["R1", "R2"], note: "FB-Teiler, eng gruppiert" }
comments:
  - { text: "Layout: C1 so nah wie möglich an U3", attached_to: "C1", source: "smart_pdf" }
children: []
```

Geplante Feld-Konventionen: `value_si` neben `value_display` (heute in L1 umgesetzt);
`source`/`confidence` je Verbindung; `placement` bleibt erhalten; `human_confirmed` trennt
Vermutung von Faktum. Geplantes Verständnis-Artefakt: Mermaid-Blockdiagramm
(`flowchart LR` mit `subgraph`) plus Textzusammenfassung je Block.
