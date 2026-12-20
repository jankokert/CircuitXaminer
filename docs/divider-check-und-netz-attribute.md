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
