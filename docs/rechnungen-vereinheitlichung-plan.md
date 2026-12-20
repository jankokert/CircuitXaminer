# Rechnungen vereinheitlichen — Plan

Status: **[K/P]** Etappen 1–7 umgesetzt (2026-12-16); offen §7 Spannungsteiler-Familie
(entschieden 2026-12-17, Umsetzung offen). Maßgeblich
für den heutigen Stand ist [`rechnungen-konzept.md`](rechnungen-konzept.md); dieses Dokument
bleibt als Begründung und Aufräumliste.

Es gibt heute zwei Wege, eine Rechnung zu einem Bauteil zu zeigen. Ziel dieses Plans: EIN
Weg — die Rechenvorlagen (`capabilities/calc`, Dock „Rechnung“). Der ältere Weg wird
nach der Regel „Ersetzen heißt entfernen“ samt Aufrufern ausgebaut. Dazu gehört die
Frage, warum der FB-Teiler am Regler U2 im Beispiel ESP32-EVB nicht als Rechnung
erscheint, und wie man in einem neuen Projekt eine Rechnung anlegt.

Grundlage: [`rechnungen-konzept.md`](rechnungen-konzept.md) (Phase 5 nennt diese
Zusammenführung bereits); die früheren Dokumente `analog-config-check.md` und
`formula-engine.md` sind mit Etappe 3/4 entfallen.

## 1. Ist-Stand

### Ansatz A — Formel-Dialog (älter)

| Teil | Datei | Rolle |
|---|---|---|
| Wissen | `knowledge/formulas.yaml` | drei Gleichungen (`rt_freq_powerlaw`, `rc_charge_time`, `r_sets_current`), nur die erste wird genutzt |
| Factsheet | `knowledge/factsheets/tps54061.yaml`, Abschnitt `analog_config:` | einziges Factsheet mit dem Abschnitt: R_T am Pin RT → f_SW, Konstanten A, b, Bereich 50…1100 kHz |
| Engine | `capabilities/checks/formula.py` (`Relation`) | SymPy, Gleichung nach beliebiger Größe lösen |
| Prüfung | `capabilities/checks/analog_config_check.py` | sucht das Passiv am Pin (`checklib.passive_at_pin`), rechnet Ist, vergleicht mit dem Soll, Vorschlag über `eseries.nearest_e` |
| Verdrahtung | `app/checker_registry.py` (`_analog_config`, Step, `TITLES`) | `ctx.instances_with("analog_config")` |
| Soll | `project.cix` `instances.<IC>.params.<P>` (`value`/`range`/`tol` + `note`/`rationale`) | gelesen auch von `app/nachweis_md.py` |
| Panel | `app/config_props.py` (`param_fields`), `app/inspector_model.py` (`Field.formula`), `app/property_grid.py` (`_formula_icon`, Aktion `"formula"`) | Zahlenfeld je Parameter im Abschnitt „Konfiguration“ des Eigenschaften-Panels, mit **ƒ-Icon** |
| Dialog | `app/window_config.py` (`_analog_status`, `ist_of`, `_analog_entry`, `_show_formula`) → `app/formula_dialog.py` → `app/math_view.py` | zeigt die Gleichung in beide Richtungen und die eingesetzten Zahlen — **nicht interaktiv** |
| Sonstige | `app/project_probe.py` (`n_analog`), `app/check_project.py` (Build-Stempel über `formulas.yaml`), `app/options.py` (`gui.math_engine` → `math_view._MATH_ENGINE`), `build/rauchtest_webengine.py` + `build/build.cmd` + `build/circuitxaminer.spec` (Rauchtest rendert `MathView`), `pyproject.toml` (Kommentar zu SymPy) | |

Datenfluss: Factsheet `analog_config:` + L1 des Blatts → `analog_config_check` rechnet
selbst → Finding mit `tag` = Parameter → das Panel zeigt Ampel und Soll-Feld, das ƒ-Icon
öffnet den Dialog. Im Einsatz nur in einem privaten Projekt (Regler N10, R_T → f_SW;
dort steht `params.F_SW` mit `rationale`, aber ohne Wert).

### Ansatz B — Rechenvorlagen (neu)

| Teil | Datei | Rolle |
|---|---|---|
| DSL + Engine | `capabilities/calc/calcsheet.py`, `calcengine.py`, `calcunits.py`, `eseries.py` | Vorlage als Python-Funktion, SymPy + Pint, Live-Rechnen, Vorschlag, E-Reihe, Urteil |
| Vorlagen | `capabilities/calc/calctemplates/xtal_load.py`, `zener_clamp.py` | allgemeines Wissen, keine RefDes |
| Bindung | `oscillator_check`, `zener_clamp_check` | erkennen die Topologie und erzeugen `calcengine.Instance(...)`; `ctx.add_calcs` → `reports/<Projekt>_calcs.json` |
| Soll | `project.cix` `calculations.<vorlage>@<RefDes>` (`soll`, `annahmen`) | `calc_soll_check` vergleicht Soll ↔ Schaltplan |
| Oberfläche | `app/calc_dock.py` + `capabilities/calc/calchtml.py`; Navigator-Tab „Rechnungen“ (`navigator_dock.CalcNavigatorDock`: „Im Projekt“, „Freie Rechner“); Abschnitt „Rechnungen“ im Eigenschaften-Panel (`part_props.calcs_group`); Finding → „Rechnung öffnen“ | interaktiv, Soll übernehmen/löschen |

Datenfluss: Checker erkennt → Instanz mit Rollen (`refs`) und Werten (`values`,
`sources`) → `_calcs.json` → Dock rechnet live in Python. Eine Rechnung entsteht **nur**,
wenn ein Prüfschritt sie erzeugt; der freie Rechner hat keine Bindung.

### Vergleich

A kann, was B auch kann (Formel beidseitig lösen, Vorschlag mit E-Reihe), aber ohne
Live-Eingabe, ohne Einheitenprüfung, ohne Herleitung und mit eigener Soll-Ablage. B fehlt
nur die Bindung aus dem Factsheet und das manuelle Anlegen. Die Formel existiert in A
zweimal (formulas.yaml + Konstanten im Factsheet), in B einmal (Vorlage).

## 2. Ursache beim ESP32-EVB, Regler U2

Die Erkennung funktioniert: `voltage_divider_check` meldet im letzten Lauf

- ERKANNT: FB-Netzwerk an U2, V_FB = 0,6 V, R_oben = 180 kΩ (R73), R_unten = 40,2 kΩ (R75),
  V_out = 3,287 V an `+3.3V`;
- OK (Bestätigung): V_out passt zu 3,3 V (±10 %).

Der KiCad-Import liefert den Pin-Namen `FB` (Typ-A-Erkennung über `FB_PINS`), die
Widerstandswerte stimmen, V_FB kommt aus der Bauteil-DB (`fb_ref_voltage` = 0,6 V für
TPS62A02ADRLR, auch in der Grund-DB `knowledge/parts/parts_seed.json`). Factsheet und
Zuordnung in `project.cix` sind in Ordnung.

**Ursache:** `voltage_divider_check` ist ein reiner Befund-Checker. Er rechnet selbst und
erzeugt **keine Rechnung** (`ESP32-EVB_calcs.json` ist leer). Deshalb gibt es

- im Navigator „Rechnungen → Im Projekt“ keinen Eintrag,
- im Eigenschaften-Panel von U2 keinen Abschnitt „Rechnungen“ (der kommt nur aus
  `_calcs.json`) und keinen Abschnitt „Konfiguration“ (das Factsheet hat weder `modes`
  noch `analog_config`),
- keine Stelle, an der man R73/R75 ändern und V_out live sehen könnte.

Für den Anwender sieht das aus wie „nicht erkannt“. Der Befund steht nur in der
Befundliste. Dasselbe gilt für jedes Projekt: alle FB-Teiler sind heute nur Befunde.

Nebenbefund: das Ausgangs-Soll stammt aus dem Netznamen (`+3.3V`) bzw.
`power.rail_voltages`, die Toleranz aus `power.v_tol_default` (sonst ±10 %). Das ist das
„grüne Fenster“, das die Rechnung zeigen soll.

## 3. Zielbild

1. **Ein Weg:** jede Rechnung ist eine Vorlage in `capabilities/calc/calctemplates/`.
   Gebunden wird sie von einem Prüfschritt (erkannt) oder vom Anwender (angelegt).
   Angezeigt wird sie nur im Dock „Rechnung“. Kein Formel-Dialog, keine zweite Engine.
2. **FB-Teiler als Rechnung:** neue Vorlage `fb_divider` (Kapitel „Versorgung“):
   `given` V_FB (Bauteil-DB, Fundstelle), `part` R_oben/R_unten (E96), `assume`
   V_out,soll (Vorgabe aus Netzname/`rail_voltages`, Quelle genannt) und Toleranz,
   `eq` V_out, `check` |V_out − V_out,soll| ≤ tol·V_out,soll, `suggest` R_oben für
   V_out = V_out,soll. `voltage_divider_check` erzeugt die Instanz `fb_divider@<Regler>`
   für jeden Typ-A-Teiler und leitet sein Urteil aus der Rechnung ab, statt selbst zu
   rechnen (Muster `oscillator_check`). Reihen-/Parallelketten (`resistor_legs`) gehen als
   Ersatzwert ein; die beteiligten Widerstände stehen als Rolle. Sense-Teiler (Typ B)
   bleiben vorerst Befund.
3. **Analoge Konfiguration als Rechnung (Entscheidung 2026-12-16):** `analog_config_check`
   bleibt Prüfschritt, rechnet aber nicht mehr selbst. Der Factsheet-Abschnitt
   `analog_config:` nennt künftig die Vorlage, das Passiv am Pin und die Konstanten:

   ```yaml
   analog_config:
     - calc: rt_freq_powerlaw          # Vorlage in calctemplates/
       component: {kind: R, pin: RT, to: GND, role: R_T}
       given: {A: 71657, b: 1.039, f_min: 50 kHz, f_max: 1100 kHz}
       sources: [{cite: …, at: {equation: 5, page: 13}}]
   ```

   Der Schritt findet das Passiv (`passive_at_pin`), erzeugt `rt_freq_powerlaw@<IC>` und
   meldet fehlendes/mehrdeutiges Passiv wie bisher. Neue Vorlagen dafür:
   `rt_freq_powerlaw` (R_T ↔ f_SW, Potenzgesetz mit gerätespezifischem A, b), später
   `r_sets_current` (z. B. PROG-Widerstand eines Laderreglers → Ladestrom, Kandidat U1 im
   ESP32-EVB) und `rc_charge_time`. Die Konstanten sind `given` mit Fundstelle aus dem
   Factsheet.
4. **Soll nur in `calculations:` (Entscheidung 2026-12-16):** `instances.<IC>.params`
   entfällt. Ein gewolltes f_SW ist eine Annahme im Block `calculations.<id>`; neu ist ein
   Feld `note` (und `rationale`) je Block, damit die Begründung mitzieht. Das private
   Projekt wird einmalig migriert (`params.F_SW.rationale` → `calculations.rt_freq_powerlaw@N10.rationale`).
   `nachweis_md` liest die Begründung dort.
5. **Rechnung anlegen (Entscheidung 2026-12-16):** Kontextmenü am Bauteil „Rechnung
   anlegen …“ → Vorlage wählen → Rollen mit Bauteilen belegen (Vorschlag aus der
   Nachbarschaft: Bauteile am selben Netz bzw. am Pin) → gespeichert als
   `calculations.<vorlage>@<RefDes>.refs`. Der Lauf behandelt eine angelegte Bindung wie
   eine erkannte (Werte aus dem Schaltplan, `calc_soll_check` vergleicht). Erkennt ein
   Prüfschritt dieselbe Kennung, gewinnt die Erkennung und die gespeicherte Bindung wird
   mit HINWEIS gemeldet (doppelt). Der Eintrag „Rechnung öffnen ▸“ im selben Menü listet
   die vorhandenen.
6. **Eigenschaften-Panel:** der Abschnitt „Konfiguration“ zeigt nur noch Betriebsmodi;
   Rechnungen stehen im Abschnitt „Rechnungen“ (gibt es schon). Kein ƒ-Icon mehr.

Ergebnis für ein neues Projekt: FB-Teiler werden ohne Factsheet erkannt (Pin-Name +
Bauteil-DB), Frequenz-Widerstände mit Factsheet; alles andere lässt sich über das
Kontextmenü anlegen und sofort interaktiv ansehen.

## 4. Etappen

| # | Inhalt | Aufwand |
|---|---|---|
| 1 ✔ | Vorlage `fb_divider` + Tests (`tests/test_calc.py`-Muster), Gestaltungsregeln aus `rechnungen-konzept.md` | ½ Tag |
| 2 ✔ | `voltage_divider_check` erzeugt die Rechnung für Typ A, Urteil aus der Engine; Adapter `_dividers` legt sie mit `ctx.add_calcs` ab; Regression (`regress.py check`), gewollte Textänderungen als Baseline | 1 Tag |
| 3 ✔ | Vorlage `rt_freq_powerlaw`; `analog_config_check` auf Vorlage + `given` umbauen; `tps54061.yaml` umstellen; Soll-Migration `params` → `calculations` (inkl. `note`/`rationale` im Block, `calcengine.parse_saved`/`to_saved`, `nachweis_md`) | 1 Tag |
| 4 ✔ | Ausbau Ansatz A (Liste §5, Abschnitt A): Dialog, MathView, ƒ-Icon, `Field.formula`, `param_fields`, `formula.py`, `formulas.yaml`, Optionseintrag, Build-Stempel, Rauchtest auf `calchtml`/`calc_dock` umstellen, Doku | ½ Tag |
| 5 ✔ | Kontextmenü „Rechnung anlegen …“: Dialog Vorlage + Rollen, Ablage `refs` in `calculations:`, Lauf liest angelegte Bindungen (gemeinsamer Helfer neben `ctx.add_calcs`) | 1–1½ Tage |
| 6 ✔ | Aufräumen Debug-CLIs (Liste §5, Abschnitt B) mit Ersatz-Tests, wo der Selbsttest Wert hat | ½ Tag |
| 7 ✔ | Doku: `rechnungen-konzept.md` (Phase 5 ✔, Bindung durch Anwender), `factsheet-schema.md` (`analog_config:` neu), `checker-landscape.md`, CLAUDE.md-Tabelle, CHANGELOG; danach `export_public.py --check` | ½ Tag |

Reihenfolge 1 → 2 löst das ESP32-EVB-Problem zuerst und ist allein lieferbar.
**Erledigt 2026-12-17:** T1–T4 der Spannungsteiler-Familie (§7): Helfer `_divider.py`,
`fb_divider` am oberen Widerstand, `divider_tap` (Mess-Teiler), `divider_threshold` mit
Pull-up- und Hysteresestrom (allgemeine TI-Form, I_pu/I_hys = 0 für Komparatoren), Pilot TPS54061-EN;
Navigator „Freie Rechner“ zeigt die Familie als Modi (`@calc(mode=, rank=)`).
**Erledigt 2026-12-16:** Etappe 1 und 2 (`calctemplates/fb_divider.py`,
`tests/test_fb_divider.py`); V_out,soll ist Annahme (offene Frage 1 so entschieden). Im
ESP32-EVB entsteht `fb_divider@U2` mit Urteil OK.
**Erledigt 2026-12-16:** Etappe 6 — `__main__`-Aufrufe und „Aufruf:“-Zeilen aus `calcengine` und
den Checkern der Liste §5 B entfernt; Selbsttest von `refsort` als `tests/test_refsort.py`, der von
`netname_volt` war schon in `tests/test_notation.py`.
**Erledigt 2026-12-16:** Etappe 5 — „Rechnung anlegen …“ am Bauteil, `calc_soll_check.bind_saved`
baut angelegte Bindungen nach (Abschnitt in `rechnungen-konzept.md`); dazu der rechte Rand,
der der Auswahl folgt (Schalter `gui.calc_follows_selection`, 2026-12-19 wieder entfernt).
**Erledigt 2026-12-16:** Etappe 3 und 4 zusammen (Regel „Ersetzen heißt entfernen“: das neue
Factsheet-Format hätte den Formel-Dialog gebrochen). Vorlage `rt_freq_powerlaw`,
`analog_config_check` bindet sie, Soll und Begründung in `calculations:` (Notizbuch am Link
der Rechnung im Eigenschaften-Panel, bleibt beim Übernehmen/Löschen des Solls erhalten,
Nachweis zeigt sie), zwei private Projekte migriert; Liste §5 A abgearbeitet. Abweichend
vom alten Weg: ein Soll-Bereich (`range:`) entfällt, Soll-Abweichung ist WARNUNG,
außerhalb des Datenblatt-Bereichs FEHLER.

## 5. Aufräumliste

### A. Ansatz A — fällt mit Etappe 3/4 (erledigt 2026-12-16)

| Fundstelle | was |
|---|---|
| `app/formula_dialog.py` | ganze Datei |
| `app/math_view.py` | ganze Datei (einziger Nutzer: Formel-Dialog und Rauchtest) |
| `app/window_config.py` | `_analog_status`, `ist_of` in `_config_group`, `_analog_entry`, `_show_formula`, Aktion `"formula"` in `_on_panel_action`, Sonderfall `field.formula` in `_write_project` |
| `app/config_props.py` | `param_fields`, Parameter-Teil von `config_group`, Modul-Doc |
| `app/inspector_model.py:62` | `Field.formula` |
| `app/property_grid.py:105`, `:249`, `:261` | `_formula_icon` und seine Verwendung |
| `app/options.py:398` | Option `gui.math_engine` |
| `app/project_probe.py:72` | `n_analog` (zählt dann Rechnungsbindungen oder entfällt) |
| `app/check_project.py:561` | `formulas.yaml` im Build-Stempel |
| `app/nachweis_md.py:89` | liest `params` → künftig aus `calculations` |
| `capabilities/checks/formula.py` | ganze Datei |
| `knowledge/formulas.yaml` | ganze Datei (zwei der drei Einträge nie genutzt) |
| `capabilities/checks/analog_config_check.py` | eigene Rechnung, `_UNIT`-Tabelle, `_guidance`, `_fmt`/`_cfmt`, `relation_for`, `ist_for`; CLI mit Vorgabe-RefDes „N10“ |
| `capabilities/calc/eseries.py` | Doc-Verweis „auch für analog_config_check“ |
| `capabilities/checks/checklib.py:523`, `pin_circuit_check.py:65` | Kommentare zu `analog_config` prüfen |
| `build/rauchtest_webengine.py`, `build/build.cmd:71–76`, `build/circuitxaminer.spec:144`, `:193` | Rauchtest rendert `MathView` und spricht vom „Formel-Dialog“ → auf `calchtml` (Seite des Docks) umstellen, Texte anpassen |
| `pyproject.toml:27` | Kommentar „SymPy für analog_config_check“ → Rechenvorlagen |
| `tests/test_inspector.py:170–184` | Test des Parameter-Felds mit `formula` |
| `tests/test_registry.py:49–54` | nutzt `analog_config` als Beispielschlüssel (bleibt gültig, ggf. Schlüssel neutralisieren) |
| `docs/analog-config-check.md`, `docs/formula-engine.md`, `docs/math-rendering.md` | ersetzen bzw. entfernen; Inhalt, der bleibt, nach `rechnungen-konzept.md` |
| `docs/pullup-berechnung-konzept.md:133–135` | plant Formeln in `formulas.yaml` + Formel-Dialog → auf Rechenvorlage umschreiben |
| `docs/kicad-importer-plan.md:38` | PROG-Widerstand „über analog_config_check (Formel)“ → Vorlage `r_sets_current` |
| `docs/checker-landscape.md:165–219`, `docs/zwischenformat-schema.md:35`, `docs/factsheet-schema.md`, `docs/eigenschaften-panel-plan.md` | Beschreibung des alten Wegs |
| `CLAUDE.md`, `public/CLAUDE.md` | Checker-Tabelle, Doku-Index (drei Dokumente), Repo-Karte |
| private Plugins | zwei Verweise „Muster wie math_view.py“ (Kommentar, Plugin-Doku) |

### B. Entwicklungs- und Debugspuren — Etappe 6 (erledigt 2026-12-16)

| Fundstelle | was |
|---|---|
| `capabilities/calc/calcengine.py:385–424` | „Debug-CLI“ `_cli` + `__main__`; Verweis in `rechnungen-konzept.md` („Debug: …“) |
| `capabilities/checks/voltage_divider_check.py` (Kopf „Selbsttest je Blatt-L1“, `__main__`) | CLI |
| `capabilities/checks/config_pin_check.py`, `pin_range_check.py`, `pin_circuit_check.py`, `mcu_pin_mapping_check.py`, `mcu_pin_multiplexing_check.py`, `netlevels.py`, `interface_check.py`, `monitor_threshold_check.py`, `pinmap/cubemx_ioc.py` | je ein `__main__`-Aufruf |
| `capabilities/schematic/refsort.py:72`, `netname_volt.py:24` | „Selbsttest“ im Modul → pytest (`tests/test_netlevels.py` u. a. decken schon viel ab) |
| `CLAUDE.md` „Einzelschritte zum Debuggen“ | bleibt (Importer/Renderer sind keine Checker-CLIs); nur prüfen, dass kein entfernter Aufruf genannt ist |

Nicht betroffen: `capabilities/checks/pinmux/extract_*.py` sind Werkzeuge zum Erzeugen der
Mux-Tabellen, keine Debugspur. `config_pin_check.py:244` („Selbsttest des Factsheets“)
ist eine echte Prüfung, nur das Wort ist missverständlich.

## 6. Offene Fragen

Beantwortet am 2026-12-16 (siehe §3): Bindung über umgebauten `analog_config_check`;
Soll nur in `calculations:`; Anlegen über Kontextmenü am Bauteil; Debug-CLIs entfernen,
Ersatz durch Tests.

Noch offen, in der Umsetzung zu klären:

1. ~~**V_out,soll im FB-Teiler:**~~ entschieden: `assume` mit Vorgabe aus dem Netznamen.
2. ~~**Typ-B-Teiler (Sense/Monitor):**~~ entschieden 2026-12-17 → §7 (Vorlagen-Familie).
3. ~~**Kennung bei mehreren Teilern an einem Regler:**~~ entschieden 2026-12-17 → §7.2
   (Hauptrolle oberer Widerstand für alle Teiler, auch `fb_divider`).

## 7. Spannungsteiler-Familie (entschieden 2026-12-17)

Heute rechnet nur der Regler-FB (`fb_divider`). Teiler an Mess- und Schwell-Eingängen
(„Typ B“ in `voltage_divider_check`) stehen nur als Meldungstext da; `pin_range_check`
und `monitor_threshold_check` lesen die Erkennungen (`detections`) und rechnen das
Verhältnis selbst. Ziel: EIN allgemeiner Spannungsteiler-Rechner, dessen **Modus die
Zielgröße** festlegt — derselbe als freier Rechner und als gebundene Rechnung.

### 7.1 Form: Vorlagen-Familie

Je Modus eine Vorlage im Kapitel **„Spannungsteiler“**, ein gemeinsamer Helfer
(`calctemplates/_divider.py`: Teilerverhältnis, Querstrom, Verlustleistung, Prosa-
Bausteine), keine Änderung an der DSL. Der Modus steht fest, sobald der Checker den
Teiler erkennt; im Navigator „Freie Rechner“ ein Knoten „Spannungsteiler“ mit den Modi.

| Modus | Vorlage | bekannt | Ziel | Prüfungen | Vorschlag |
|---|---|---|---|---|---|
| Abgriff | `divider_tap` | V_in (Netzname / Spannungsebene), R_1, R_2 | V_mid = V_in · R_2/(R_1 + R_2) | V_mid ↔ Soll (Annahme, Vorgabe aus dem Abgriff-Netznamen); optional V_mid im Pin-Fenster (given aus `pin_voltage_ranges`) | R_2 für V_mid = Soll |
| Schwelle | `divider_threshold` | Pin-Schwelle V_th (Factsheet), R_1, R_2 | Schaltspannung V_in,th = V_th · (1 + R_1/R_2) | V_in,th ↔ Soll-Schaltspannung (Annahme) | R_1 für V_in,th = Soll |
| Regler-FB | `fb_divider` | V_FB, R_1, R_2 | V_out = V_FB · (1 + R_1/R_2) | wie heute | wie heute |

Gemeinsam in allen: Querstrom I_q = V_in/(R_1 + R_2) und Verlustleistung des Teilers
als Ergebnis (keine Prüfung). Gestaltungsregeln aus `rechnungen-konzept.md` gelten.

**Hysterese (in der ersten Stufe, nur `divider_threshold`):** zwei Datenblatt-Formen,
beide als optionale given — die jeweils fehlende Form entfällt:

- getrennte Schwellen V_th,rise / V_th,fall (Komparator, Supervisor):
  V_in,on = V_th,rise · (1 + R_1/R_2), V_in,off = V_th,fall · (1 + R_1/R_2);
- Hysteresestrom I_hys aus dem Pin (TI-EN-Pins): V_in,off = V_in,on − I_hys · R_1
  (Grundform mit einem Hysteresestrom). Manche Datenblätter haben zusätzlich einen
  dauernden Pull-up-Strom I_1 am EN-Pin (z. B. TI „Adjusting the Undervoltage Lockout“:
  I_1 + I_2); dann gilt deren erweiterte Form — vor der Umsetzung am Pilot-Datenblatt
  festlegen, welche Form die Vorlage abbildet (I_1 als optionales given, Vorgabe 0).

Prüfungen dann gegen V_in,on,soll und V_in,off,soll; Vorschlag R_1 und R_2 gemeinsam ist
bei I_hys analytisch lösbar (zwei Gleichungen) — sonst Vorschlag nur R_1.

Nicht in der ersten Stufe (entschieden): Toleranz-Worst-Case (t_R → min/max) und Last am
Abgriff (Eingangsstrom/-widerstand, Quellimpedanz R_1‖R_2 gegen die zulässige
ADC-Quellimpedanz). Beides passt später als Abschnitt in dieselben Vorlagen.

### 7.2 Kennung: oberer Widerstand

Hauptrolle aller Teiler-Vorlagen ist **R_top** (bei einer Reihenkette deren erstes Glied in
natürlicher Sortierung): `divider_tap@R12`, `divider_threshold@R7`, `fb_divider@R3`. Grund:
ein ADC/MCU hat viele Messteiler, ein Doppel-Regler zwei FB-Teiler, ein Regler daneben
EN-/PG-Teiler — am IC wäre die Kennung nicht eindeutig. Gleiches Muster wie
`zener_clamp@R20` (Vorwiderstand), kein neues Kennungsformat. `fb_divider` wechselt von
`@<Regler>` auf `@<R_top>`; gespeicherte `fb_divider`-Blöcke gibt es noch keine, eine
Übernahme ist nicht nötig. Folge für die Oberfläche: die Rechnung hängt nicht mehr am IC —
mit „Rechnung folgt der Auswahl“ zeigt sie jeder Beteiligte, also auch der Regler.

### 7.3 Bindung durch `voltage_divider_check`

- **Typ A (Regler-FB):** unverändert, nur die Kennung (7.2).
- **Typ B mit bekannter Eingangsspannung** (Netzname der oberen Schiene bzw. Spannungsebene):
  `divider_tap`; das heutige INFO/WARNUNG/OK aus der Namens-Gegenprobe kommt aus der
  Rechnung (Soll = Abgriff-Netzname, als Annahme änderbar).
- **Typ B an einem Pin mit Schwelle im Factsheet:** `divider_threshold`. Das Factsheet
  sagt es im vorhandenen Abschnitt `analog_config:` mit einem Teiler statt eines
  Einzel-Passivs:
  ```yaml
  analog_config:
    - calc: "divider_threshold"
      component: {kind: "divider", pin: "EN"}      # Abgriff am Pin, Teiler aus der Erkennung
      given: {V_th,rise: "1,21 V", I_hys: "3,4 µA"}
      sources: [{cite: "…_datasheet", at: {section: "Enable and Adjusting UVLO"}}]
  ```
  `analog_config_check` findet den Teiler über die Erkennungen von `voltage_divider_check`
  (`ctx.data`), nicht selbst — die Teiler-Erkennung bleibt an EINER Stelle.
- **Typ B ohne beides:** wie heute nur ERKANNT; Rechnung per Kontextmenü „Rechnung
  anlegen …“ (Etappe 5), Modus = Vorlage.
- `pin_range_check`/`monitor_threshold_check` lesen weiter die Erkennungen; sie auf die
  Rechnungen umzustellen ist ein eigener späterer Schritt (eine Rechenstelle statt drei).

### 7.4 Etappen

| # | Inhalt |
|---|---|
| T1 ✔ | Helfer `_divider.py`; `fb_divider` auf Hauptrolle R_top (Kennung, Tests, Regression: neue Kennungen) |
| T2 ✔ | `divider_tap` + Bindung Typ B mit bekannter V_in; Namens-Gegenprobe aus der Rechnung |
| T3 ✔ | `divider_threshold` mit Hysterese; `analog_config` mit `kind: divider`; ein Factsheet mit EN-/UVLO-Schwelle als Pilot |
| T4 ✔ | Navigator „Freie Rechner“: Knoten „Spannungsteiler“ mit den Modi; Doku (`rechnungen-konzept.md`, `factsheet-schema.md` §5, Checker-Tabelle) |
