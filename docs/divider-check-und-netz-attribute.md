# Spannungsteiler-/FB-Checker + Netz-Attribut-Konzept

Stand: 2026-09-03. Betrifft `capabilities/checks/voltage_divider_check.py`,
`capabilities/schematic/netname_volt.py`, Parts-DB-Feld `fb_ref_voltage`.

## 1. Was der Checker tut

`voltage_divider_check` erkennt resistive Teiler blattweise und klassifiziert sie:

- **Typ A – Regler-Feedback:** Mittelabgriff am FB-/VSNS-/ADJ-Pin eines
  DC/DC-Wandlers/LDO. Der Regler stellt V(FB)=Vref ein →
  `Vout = Vref · (Rtop + Rbot) / Rbot`.
  Vref kommt aus der Parts-DB (Feld `fb_ref_voltage`, Match über
  `base_product_number`), Soll-Vout aus dem Namen des Ausgangsnetzes.
- **Typ B – Sense/Monitor:** Mittelabgriff an hochohmigem Eingang
  (ADC/OPV/Komparator/Monitor). Vin (oben) aus Netzname →
  `Vmid = Vin · Rbot / (Rtop + Rbot)`. Ohne bekanntes Vin nur das Verhältnis.

Serien-/Parallel-Ketten (E-Reihen-Feinabgleich mit 3 Widerständen) werden über
`checklib.resistor_legs` zu Ersatzwiderständen reduziert. Jede Erkennung ist eine
**Mutmaßung mit Confidence** (hoch/mittel/niedrig) und erscheint als INFO.

Prüfungen: Abweichung berechnete Vout ↔ Ausgangsnetz-Name > Toleranz → WARNUNG
(> 2× → FEHLER). Gegenprobe: Netzname kodiert eine Spannung ≠ Vref/berechnet →
WARNUNG. Toleranz projektweit in `project.cix` (`power.v_tol_default`,
Default ±10 %), per_part/per_instance übersteuerbar.

## 2. Netznamen-Richtlinie für Entwickler

Der Parser `netname_volt.parse_voltage`/`parse_range` liest `<Ganz>V<Nachkomma>`
(`3V3`, `8V0`, `1V2`, `12V`, `P5V0`, eingebettet `..._0V8`) und mehrere Werte in
einem Namen (`..._1V18_1V23` → Bereich 1,18…1,23 V). Angelehnt an das im Board-A-
Design bereits gepflegte Schema (`U5_FB_0V8`, `U7_FB_0V6`, `U5_UVLO_1V18_1V23`,
`SV_MON5`):

| Netzart | Konvention | Beispiel |
|---|---|---|
| Versorgung/Rail (Spannung im Namen) | `[P/N]<Ganz>V<Nachkomma>` | `3V3`, `8V0`, `P12V`, `N5V0` |
| Versorgung ohne Spannung im Namen | sprechender Rail-Name + `rail_voltages` im Projekt | `Vin`, `VCAP` |
| Regler-FB-/ADJ-Abgriff | `<REFDES>_FB_<Uref>` | `U5_FB_0V8`, `U7_FB_0V6` |
| UVLO-/EN-Schwelle (Bereich!) | `<REFDES>_UVLO_<Umin>_<Umax>` | `U5_UVLO_1V18_1V23` |
| Monitor-/Sense-Abgriff | `<SIGNAL>_MON<n>` / `<RAIL>_SNS` | `SV_MON5`, `VIN_SNS` |
| Referenz/Schwelle (Einzelwert) | `<name>_VREF_<U>` | `ADC_VREF_2V5` |

Hinweise:
- Beim **FB-Netz** gehört der **Uref**-Wert in den Namen (nicht die Ausgangs-
  spannung). Der Checker vergleicht den Namenswert gegen die DB-`fb_ref_voltage`
  und meldet Abweichungen (Datenblatt ↔ Name).
- Bei **UVLO/EN** kodiert der Name die **interne Schwelle** (Bereich), nicht die
  Abgriffspannung bei Nenn-Vin — der Checker prüft hier daher keinen Wertvergleich.
- **Erkennung großzügig** (Import): case-insensitiv, Varianten `_FB`/`FB_`/`FEEDBACK`;
  anonyme Zählnetze (`N02214`) nur milder HINWEIS mit Namensvorschlag, nie FEHLER.
- Rails ohne kodierte Spannung (Board-Eingang `Vin`, `VCAP`) werden über
  `project.cix → power.rail_voltages` versorgt, damit absolute Abgriffs-
  spannungen berechnet werden können (z. B. `Vin: 15.0`).

## 3. Finding-Struktur (Ursprung + Haupt-Bezug) und Report-Gruppierung

`voltage_divider_check`-Findings tragen jetzt strukturierte Felder – Grundlage für die
geplante grafische, filterbare Meldungsanzeige in der App (nicht nur Markdown):

| Feld | Bedeutung |
|---|---|
| `checker` | Ursprung der Meldung (`voltage_divider_check`) |
| `main_ref` | Haupt-RefDes (Regler/IC/Referenz), nach dem gruppiert wird |
| `main_net` | Haupt-Netz (Ausgangs- bzw. Abgriffnetz) |
| `refs` | alle beteiligten RefDes (aktiver Baustein + Teilerwiderstände) |
| `nets` | alle beteiligten Netze (Abgriff, oben, unten) |
| `level` / `confidence` / `msg` / `tag` | wie gehabt |

Der Report gruppiert den Abschnitt nach `main_ref` (schwerster Befund zuerst).

**Geplante Verallgemeinerung (noch offen):** `checker` + `main_ref` (mind.) für
JEDES Finding aller Checker (power/interface/ex_*), damit der Gesamt-Report und die
App einheitlich nach Haupt-RefDes gruppieren/filtern können. Heute nur in
`voltage_divider_check` umgesetzt.

## 4. Funktionale vs. Ex-Sicht über Netz-Attribute

**Stand: die funktionale Ebene ist umgesetzt** und liegt je Netz im globalen Netzmodell:
`net_attrs_functional` aus `capabilities/checks/netlevels.py` (Soll, Design-Intent), über den
Fixpunkt-Lauf `checklib.propagate`. Eine zweite Ebene `net_attrs_ex` (Worst Case im
Fehlerfall) kann eine Erweiterung füllen; ist sie da, meldet `netlevels` Netze, deren Soll
über dieser Grenze liegt. Der folgende Abschnitt ist die ursprüngliche Konzeptfassung.

**Kommentar/Vorschlag – noch nicht implementiert.** Ein physisches Netz trägt zwei
*orthogonale* Bedeutungsebenen, die sich absichtlich unterscheiden dürfen:

- **Funktionale Ebene:** `V_nom`, `V_min`, `V_max`, `V_tol` – die im Normalbetrieb
  beabsichtigte Spannung und ihre funktionalen Grenzen. Der FB/Teiler-Checker
  vergleicht Vout gegen diese Ebene (heute: Netzname-Fallback für `V_nom`).
- **Ex-Ebene (Eigensicherheit):** `Ui`/`V_atex_max` (höchste im **Fehlerfall**
  anzunehmende Spannung / Um am Anschluss), `Ci`, `Li`, Netzklasse. Sie stammt aus
  der Worst-Case-/Fehlerbetrachtung und ist deshalb legitim ≠ dem funktionalen
  Wert (z. B. funktional 3,3 V, aber Ex-relevant 15 V, wenn im Fehlerfall eine
  höhere Spannung anliegen kann).

**Trennung der Ebenen:** per Namensraum/Präfix, damit „funktionaler Max" und
„Ex-relevanter Max" nie kollidieren:

```
FUNC.V_nom = 3.3     FUNC.V_max = 3.6            # funktional
EX.Ui     = 15.0    EX.V_max  = 15.0           # Eigensicherheit / Fehlerfall
```

Ein Netz kann beide tragen. Konsequenzen:

- **Checker-Zuordnung:** der FB/Teiler-Checker liest die *funktionale* Ebene;
  Prüfungen der Eigensicherheit lesen die *Ex*-Ebene.
- **Heutiger Speicher:** der Block `intrinsic_safety:` in `<xaminer>/project.cix`
  ist der Ex-Ebenen-Speicher (Ui, Gasgruppe, Netzklassen). Pulsonix-Netzattribute würden Teile davon in den
  Schaltplan verlagern – Design-Entscheidung, Schema noch offen.
- **Migrationsregel:** Netzname → `FUNC.V_nom` bleibt vorerst *abgeleiteter
  Fallback*. Sobald Attribute existieren, gewinnen Attribute; eine Abweichung
  Name ↔ Attribut ist dann selbst ein Lint.

Vorgeschlagene Attribute (nur reservieren, nicht implementieren): `FUNC.V_nom`,
`FUNC.V_min`, `FUNC.V_max`, `FUNC.V_tol`, `EX.Ui`, `EX.V_max`, `EX.Ci`, `EX.Li`.

## 5. Soll-Spannung der Versorgungen: Vorschlag + Bestätigung (umgesetzt)

**Anlass (2026-12-19):** Viele Rechnungen sind „nicht prüfbar“, weil die Spannung ihrer
Versorgung fehlt. Board-Beispiel: 15 Versorgungsnetze laut Potential-Tabelle, nur 4 mit
Spannungsebene (2 aus dem Netznamen, 2 weitergereicht); `power.rail_voltages` leer.
Unbekannt sind vor allem Regler-Ausgänge (VDD_BLE, EE_VCC), geschaltete Schienen
(…_VCCSwitch), die USB-Versorgung (VDD_BUS) und eine umschaltbare Schiene (VDD_2V1/3V3).
Die `zener_clamp`-Rechnungen fehlen zusätzlich Design-Intent ohne Standardwert (I_L,
ΔV_pass, V_in,max) — das löst dieser Plan nur für V_in,min/V_in,max.

**Entscheidungen (User, 2026-12-19):**

1. **Vorschlag wirkt vorläufig.** `netlevels` leitet weiter ab wie heute und nimmt neue
   Quellen dazu (Punkt 4). Ein Wert, der weder deklariert noch aus dem Netznamen stammt
   noch weitergereicht ist, trägt `confirmed: false`; Rechnungen und Checker benutzen ihn,
   ein Urteil darauf ist höchstens HINWEIS („Spannung vorgeschlagen, nicht bestätigt“).
   Netzname und Weitergabe gelten unverändert ohne Bestätigung.
2. **Format `rail_voltages`:** Nennwert, optional Bereich. Kurzform bleibt gültig.

   ```yaml
   power:
     v_tol_default: 0.05
     rail_voltages:
       Supply3.3V: 3.3                          # Nennwert ± v_tol_default
       VDD_BUS: {nom: 5.0, min: 4.4, max: 5.5}
       VDD_2V1/3V3: {min: 2.1, max: 3.3}        # umschaltbar: kein Nennwert
   ```

   `netlevels` trägt dann je Netz `v_nom`, `v_min`, `v_max` (Bereich fehlt → aus
   `v_tol_default`). Ohne Nennwert benutzen die Rechnungen den Grenzfall, den sie brauchen
   (V_in,min/V_in,max); Checker mit nur `v_nom` melden „Bereich, kein Nennwert“.
3. **Bestätigen** an zwei Stellen, beide schreiben über `project_yaml.set_path` nach
   `power.rail_voltages`:
   - Eigenschaften-Panel des Netzes: Feld „Sollspannung“ wird einstellbar, mit Herkunft
     und Knopf „Übernehmen“ für einen Vorschlag.
   - **Navigator ▸ Projekt-Konfiguration ▸ Spannungs-Rails** (Planänderung 2026-12-20,
     statt einer Sammelliste im Projekt-Menü): eigener Eintrag unter
     „Projekt-Konfiguration“; rechts im Eigenschaften-Panel alle Netze mit Rolle `supply`
     aus der Potential-Tabelle, je Rail Bezugspotential (erkannte Masse der galvanischen
     Domäne, `potentials` `domain`),
     erkannte Spannung (Nennwert, Bereich) mit Herkunft, Status und Eingabe zum
     Einstellen; „Übernehmen“ je Rail und für alle markierten. Ersetzt die Zeilen
     `rail_voltages · …` im Abschnitt „Spannungen“ der Projekteigenschaften.
4. **Neue Quellen für Vorschläge** (alle `confirmed: false`, Herkunft im `origin`):
   - **Festspannungsregler:** Ausgangsspannung aus der Bauteil-DB bzw. dem Bestellschlüssel
     (Herstellerwissen `knowledge/manufacturers/`), am Ausgangs-Pin laut Factsheet.
   - **Standard-Stecker:** Versorgungs-Pin aus `knowledge/standards/connectors.yaml`
     (USB VBUS 5 V, Bereich aus der Norm).
   - **Lastschalter/GPIO-Versorgung:** geschaltete Schiene erbt die Spannung der Quelle
     (Lastschalter-FET, Load-Switch-IC, Versorgung über einen Ausgang der MCU).
   - **Batterie:** Nennspannung und Bereich aus der Bauteil-DB.

**Etappen:**

- **E1 Format + Verbraucher — umgesetzt 2026-12-20:** `rail_voltages` mit Bereich
  (`netlevels.rail_entry`, unlesbarer Eintrag → HINWEIS), `v_min`/`v_max`/`range` in
  `net_attrs_functional`; `voltage_divider_check` liest die Schienenspannung aus der
  Spannungsebene (der Runner baut sie dafür vorab ohne gerechnete Regler-Ausgänge,
  `checker_registry._build_levels`), Herkunft „<Netz> · Spannungsebene (…)“;
  `zener_clamp_check` nimmt V_in,min/V_in,max aus dem Bereich. Herkunftstexte zentral in
  `netlevels.origin_text`. Erkannte Grenze: ein Mess-Teiler, dessen obere Schiene nur
  durch einen gerechneten Regler-Ausgang bekannt ist, bekommt keine Abgriff-Rechnung.
- **E2 Vorläufig-Kennzeichen (umgesetzt mit E4):** `confirmed` in `net_attrs_functional`
  (False = Vorschlag, auch weitergereicht; ein Vorschlag ist zugleich `intent: False`, die
  App bietet „Übernehmen“). Herkunftstext „Vorschlag: … , nicht bestätigt“ bzw.
  „…, vorgeschlagen, nicht bestätigt“ (`netlevels.how_text`/`source_text`). Urteil darauf
  höchstens HINWEIS (`netlevels.capped`, OK bleibt OK): im Teiler-Check, in der
  Z-Dioden-Begrenzung (solange die Eingangsspannung nicht als Annahme erklärt ist), in
  `pin_range_check`, `monitor_threshold_check` und bei Versorgungs-Pins von
  Standard-Steckern. Den eigenen Vorschlag eines Steckers prüft der Stecker nicht gegen
  sich selbst (zählt dort als unbekannt). Übrige Verbraucher der Ebene (Pin-Beschaltung,
  Potentiale) unterscheiden nicht.
- **E3 Bestätigen (umgesetzt):** Navigator „Projekt-Konfiguration ▸ Spannungs-Rails“
  listet die Versorgungen je Bezugspotential (Potential-Tabelle, `domain`), dazu Netze mit
  gerechneter Spannung (Regler-Ausgang) und erklärte Einträge ohne Netz im Schaltplan.
  Eingabe „3,3“, „9,6…15“ oder „15 (9,6…15)“ (`project_props.parse_rail_text`), leer =
  Eintrag entfernen; geschrieben kommentar-erhaltend als Flow-Mapping. Dasselbe Feld
  „Sollspannung“ in den Netz-Eigenschaften. „Übernehmen“ gibt es nur für gerechnete
  Istwerte (`intent: False` in `net_attrs_functional`, auch weitergereicht) — ein Wert
  aus Netzname oder Factsheet gilt schon und stünde doppelt. Der Teiler-Check fragt die
  Spannungsebene mit dem globalen Netznamen (lokales `$12` im hierarchischen Blatt =
  `+3V0` oben), damit prüft auch ein FB-Teiler an einem Regler im Unterblatt.
- **E4 Quellen (umgesetzt):** Startwert `vorschlag:<art>:<RefDes>:<wie>` mit Rang 2
  (unter dem gerechneten Regler-Ausgang, der auf 3 rückt; über der Weitergabe),
  `netlevels.proposals`:
  - Festspannungsregler: IC/Halbleiter mit Eingangs-Pin (IN/VIN/VI) und genau einem
    Ausgangsnetz (OUT/VOUT/VO); Spannung aus der Bauteil-DB (`output_voltage_fixed` einer
    Regler-Gruppe), ohne DB-Eintrag aus dem Spannungscode im Bauteilnamen. Kennt die DB
    das Bauteil als etwas anderes (TVS, Lastschalter), ist es kein Regler.
  - Batterie: kind SUPPLY mit zwei Netzen, eines Masse; Nennspannung aus der Bauteil-DB
    (Gruppe `battery`, `rated_voltage`), ohne DB-Eintrag aus dem Spannungscode im
    Bauteilnamen.
  - Standard-Stecker: Versorgungs-Pin (`supply_out`, `voltage_v`) nur mit
    `supply: input`; ein Bereich steht in `connectors.yaml` noch nicht.
  - Geschaltete Versorgung (`netlevels.feeds`, gerichtete Kante, weitergereicht als
    Vorschlag): Lastschalter-IC (DB-Gruppe `load_switch`, Eingang → Ausgang) und
    GPIO-Versorgung (eine Versorgung, an der genau ein Port-Pin einer MCU hängt — PA0,
    P0.1, GPIO5, IO12, nicht Eingang laut Factsheet — erbt die eindeutige IO-Versorgung
    VDDIO vor VDD …). Ein Schalttransistor reichte schon vorher weiter (`level_preserving`).
  Widerspricht ein Vorschlag einer stärkeren Aussage (erklärt, Netzname), meldet die
  Spannungsebene das als HINWEIS. Im Board-Beispiel kommt so die Versorgung hinter einem
  Festspannungsregler (3,3 V aus der Bauteil-DB) und dahinter, über einen Ferrit, die
  Analogversorgung dazu; sechs Versorgungs-Pins sind damit prüfbar.
