# Rechnungen — interaktive Engineering-Rechner, mit dem Schaltplan verwoben

Status: **K/P** — Phasen 0–4 umgesetzt (Engine, DSL, Dock, Navigator, Quarz-Pilot im
`oscillator_check`, Soll in der Projektdatei), Phasen 5–6 offen.
Code: `capabilities/calc/`. Tests: `tests/test_calc.py`.

## Ziel

Viele kleine Rechnungen (Hersteller-Rechner, Excel-Blätter, Nachweisrechnungen), die

- **verständlich** sind: Formel symbolisch gesetzt, Herkunft jeder Zahl sichtbar;
- **interaktiv** sind: Schaltplanwerte sind **freie Eingaben** (Was-wäre-wenn): geändert,
  rechnet das Ergebnis live neu, ein *Vorschlag* löst rückwärts auf den passenden Normwert;
- **an Bauteile gebunden** sind: jede Größe weiß, zu welchem RefDes sie gehört — das
  fehlt Mathcad/Mathematica;
- in der App **einzeln** erscheinen (nie erschlagen) und für Export/Reporting zu
  **Rechendokumenten** (Power-Calc, Takt …) zusammengefügt werden.

## Begriffe

| Begriff | Bedeutung |
|---|---|
| **Vorlage** | allgemeines Wissen: Größen, Gleichungen, Prüfungen, Prosa, Quellen (`calctemplates/<thema>.py`) |
| **Rechnung** (Instanz) | Vorlage + **Bindung** Rolle → RefDes + Werte mit Herkunft; Kennung `vorlage@RefDes` |
| **freie Eingabe** | Eingabe, die der Benutzer ändern darf (Bauteilwert, Annahme); ein geänderter Wert gilt nur in der Sitzung und wird als „geändert“ gegen den Schaltplanwert angezeigt |
| **Soll** | übernommene freie Eingabe, gespeichert in `project.cix` (`calculations:`) |
| **Rechendokument** | Gliederung vieler Rechnungen (Kapitel = `chapter` der Vorlage) für Export |

## Entscheidungen (2026-10-08, vom User bestätigt)

1. **Vorlagen als Python-DSL** (nicht YAML): eine Funktion je Vorlage, SymPy-Ausdrücke
   direkt. Layout, Formelsatz, Einheiten, Live-Rechnen, Rückwärtsauflösen, E-Reihe,
   Urteil und Export macht das Gerüst EINMAL für alle Vorlagen.
2. **Pint** für Einheiten (Abhängigkeit in `pyproject.toml`). Gerechnet wird in SI-Floats;
   Pint liefert SI-Faktoren und Dimensionen. Jede Gleichung wird beim Bauen der Vorlage
   dimensionsgeprüft — eine falsche Formel ist ein Vorlagenfehler, keine falsche Zahl.
3. **Dock „Rechnung“ rechts als Tab** neben Eigenschaften und Konfiguration (die beiden
   sind seitdem ebenfalls Tabs, nicht mehr übereinander). Der Schaltplan bleibt sichtbar.
4. **Soll-Werte in `project.cix`**, neuer Abschnitt `calculations:` (neben `params:`).

## Die DSL in Kürze

```python
@calc("xtal_load", title="Lastkapazität am Quarz", chapter="Takt",
      roles={"Q": "Quarz", "IC": "Oszillator (MCU)",
             "C_in": "Lastkondensator Eingang", "C_out": "Lastkondensator Ausgang"},
      main="Q", sources=["ST AN2867 §3.3"])
def xtal_load(s):
    s.text("Ein Quarz ist nur für eine bestimmte Lastkapazität {C_L} abgeglichen …")
    s.section("Eingaben")                                     # Gliederung
    C_L  = s.given("C_L", "pF", "Lastkapazität des Quarzes", role="Q", source="Datenblatt")
    C_1  = s.part("C_1", "pF", "Lastkondensator Eingang", role="C_in", series="E12")
    C_2  = s.part("C_2", "pF", "Lastkondensator Ausgang", role="C_out", series="E12",
                  couple=C_1, joint="C_1,2")                  # übernimmt C_1, bleibt änderbar
    C_PCB = s.assume("C_PCB", "pF", "Streukapazität (PCB)", default=1.0)
    C_eff = s.eq("C_L,eff", (1 / C_n1 + 1 / C_n2) ** -1, "pF",
                 "Effektive Last am Quarz (Reihenschaltung)")      # gesetzt als (…)^−1
    s.check("Prüfung der effektiven Lastkapazität", sp.Abs(C_eff - C_L) <= tol)
    s.suggest(C_1, C_eff, C_L, tie=[C_2])                     # rückwärts lösen
```

| Baustein | Rolle in der Oberfläche |
|---|---|
| `given` | feste Eingabe (Datenblatt, Factsheet, Norm, Projekt) — gesperrt; `optional=True` darf fehlen |
| `part` | Bauteilwert aus dem Schaltplan, an eine Rolle gebunden — freie Eingabe, Soll, E-Reihe; `couple=…, joint=…` koppelt an eine andere Eingabe (s. unten) |
| `assume` | Annahme mit Standardwert — freie Eingabe |
| `eq` | berechnete Größe, Einheit deklariert und geprüft; `overridable=True`: Ergebnis darf direkt eingegeben werden (Feld grau/kursiv = berechnet, blau = eingegeben, „geändert (berechnet: …)“; Folgerechnung und Vorschlag nutzen die Eingabe) |
| `check` | Prüfbedingung → OK oder HINWEIS/WARNUNG/FEHLER |
| `suggest` | Dimensionierung: `var` (und gleichgesetzte `tie`) so, dass `expr = goal` — symbolisch umgestellt, dann E-Reihe |
| `text`, `section` | Prosa und Gliederung; `{C_L}` im Text setzt ein Formelzeichen |
| `@calc(…, result="I_OUT")` | Hauptergebnis der Vorlage (Name einer `eq`), wenn Zwischengrößen davor stehen; ohne Angabe die erste `eq` — die Erkennungsmeldung eines Checkers nennt es |

Symbolnamen sind die Anzeigeform (`C_L,eff` → C mit Index „L,eff“); der Schlüssel im
Projekt ist `symbol_refdes` (`C_Leff_X1`, `dC_L_X1`). Fehlt eine Eingabe, sind alle
abhängigen Größen „—“ und die Prüfung „nicht prüfbar“ (graceful degradation).
Vorlagen enthalten **kein** Projektwissen (keine RefDes/Netznamen) — die Werte bringt
die Instanz mit.

### Gekoppelte Eingaben

Oft sind zwei Bauteile im Normalfall gleich, dürfen im Sonderfall aber abweichen —
Beispiel `xtal_load`: Lastkondensatoren C_1 = C_2 (Herstellerrechner und Application
Notes gehen davon aus). Die DSL bildet das mit `part(…, couple=C_1, joint="C_1,2")` ab:

- Jede Eingabe in C_1 wird nach C_2 kopiert; C_2 bleibt selbst änderbar (Sonderfall).
  Zurücksetzen von C_1 nimmt C_2 mit (`Instance.set_input`/`reset_input`).
- Solange beide gleich sind, ist das Feld von C_2 grau und trägt „🔗 C₁“; die Formeln
  zeigen den gemeinsamen Namen C_1,2, Vorschläge ebenfalls („C_1,2 = 2 pF“). Sind sie
  verschieden, stehen C_1 und C_2 einzeln da.
- Der Checker übergibt immer die echten Schaltplanwerte beider Bauteile.

### Herkunft und Fundstellen

Jede Eingabe einer Rechnung nennt ihre Herkunft. Der Checker übergibt sie strukturiert
(`sources` der Instanz), die App löst sie über die Bibliografie auf
(`app/bibliography.calc_source`):

| Herkunft | Checker übergibt | Fundstelle kommt aus |
|---|---|---|
| Factsheet (z.B. Pinkapazität) | `{text, sources: [{cite, at}], note}` | Zitat im Factsheet am Wert (`pin_capacitance.sources`) |
| Bauteil-DB (z.B. C_L, C_0) | `{text, mpn, param, url}` | `knowledge/documents.yaml`: die Dokumente des Bauteils (`applies_to`, Rang nach `role`), im ersten mit `params[param]` Seite, Tabelle, Hinweis |
| Schaltplan / Annahme | Klartext | — |

Angezeigt wird die Kurzform mit Locator („D1 · Factsheet LSE · Tab. 59 · S. 167“), im
Tooltip Dokument, Herausgeber, Kennung, Revision, Datum, Fundstelle, Hinweis und Datei;
ein Klick öffnet das PDF auf der Seite (`#page=N`). Fehlt die Fundstelle, steht der
Datenblatt-Link des Herstellers im Tooltip. Perspektive: ein eingebauter PDF-Viewer, der
die Fundstelle markiert.

### Streukapazität am Quarz (Beispiel für `overridable`)

Literatur und Online-Rechner (ST AN2867, nodeloop, ECS) rechnen
C_L = C_L1·C_L2/(C_L1 + C_L2) + C_s mit EINER Streukapazität C_s parallel zum Quarz
(Pin + Leiterplatte). `xtal_load` folgt dieser Form: C_L,eff = (1/C_1 + 1/C_2)⁻¹ + C_stray.
C_stray wird aus Pin- und Leitungskapazität je Knoten berechnet — je Knoten gegen Masse,
über die Reihenschaltung halbiert: C_stray = ½·(C_PCB + (C_pin,in + C_pin,out)/2), also
die halbe mittlere Knotenkapazität (für gleiche Knoten exakt; `half_of`/`mean_of` halten
die Struktur in der Formel, statt sie zu „/4“ auszumultiplizieren) — oder direkt eingegeben, wenn die Pinwerte fehlen. Der Vorschlag
lautet dann wie in den Online-Rechnern C_1,2 = 2·(C_L − C_stray). Achtung beim Vergleich:
5 pF Pinkapazität je Pin entsprechen nur 2,5 pF in C_s.

### Spannungsbegrenzung mit Vorwiderstand und Z-Diode (`zener_clamp`)

Vorwiderstand R_V in der Versorgung, Z-Diode gegen Masse dahinter (Lehrbuchform der
Z-Dioden-Stabilisierung). Zwei Grenzfälle:

- **Kleinste Eingangsspannung mit Volllast:** ΔV_R = I_L · R_V ≤ ΔV_pass → R_V,max.
- **Größte Eingangsspannung im Leerlauf:** der ganze Strom fließt durch die Diode,
  I_Z,max = (V_in,max − V_Z)/R_V, P_R = (V_in,max − V_Z)²/R_V, P_Z = V_C · I_Z,max gegen
  die Nennbelastbarkeit P_tot → R_V,min; Klemmspannung V_C ≤ V_L,max.

Design-Intent (I_L, ΔV_pass, V_in,max) sind Annahmen ohne Standardwert (`assume(…)` ohne
`default`); eingegeben und als Soll übernommen, gelten sie im Checker. V_Z ist der kleinste
Wert (größter Strom); V_C (überschreibbar, Standard = V_Z) zählt für Diode und Last.

### Rückkopplungsteiler am Spannungsregler (`fb_divider`)

Der Regler hält FB auf der Referenzspannung V_FB; R_1 (Ausgang–FB) und R_2 (FB–Masse)
legen V_out = V_FB · (1 + R_1/R_2) fest (Literaturform der Hersteller-Datenblätter).
Gebunden von `voltage_divider_check` für jeden Typ-A-Teiler (Kennung `fb_divider@<R_top>`):
V_FB aus der Bauteil-DB (`fb_ref_voltage`) bzw. dem FB-Netznamen (gesperrt), R_1/R_2 aus
dem Schaltplan (Reihen-/Parallelketten als Ersatzwert), V_out,soll als Annahme mit Vorgabe
aus dem Netznamen bzw. `power.rail_voltages` — ein Netzname ist ein Hinweis auf das Soll,
kein Soll, daher änderbar. δV_pass (Standard 10 %, sonst `power` der Projektdatei). Zwei
Prüfungen: |δV_out| ≤ δV_pass (WARNUNG) und ≤ 2 · δV_pass (FEHLER). Ohne Soll ist die
Rechnung nicht prüfbar; ein in der Rechnung übernommenes Soll gilt im nächsten Lauf.
Ergebnis ohne Prüfung: Querstrom I_q und Verlustleistung P_div des Teilers.

**Familie Spannungsteiler** (Kapitel „Spannungsteiler“, Helfer `calctemplates/_divider.py`:
Rollen, Widerstände R_1/R_2 in E96, Abschnitt „Belastung des Teilers“). Hauptrolle aller
Teiler ist der obere Widerstand — Kennung `<vorlage>@<R_top>`, bei einer Kette das erste
Glied in natürlicher Sortierung —, weil ein IC mehrere Teiler trägt (Messkanäle, FB + EN,
Doppel-Regler). Weiterer Modus `divider_threshold` (Schwelle, Hysterese): Plan
[`rechnungen-vereinheitlichung-plan.md`](rechnungen-vereinheitlichung-plan.md) §7.

### Spannungsteiler mit Abgriff (`divider_tap`)

V_mid = V_in · R_2/(R_1 + R_2) (unbelasteter Teiler). Gebunden von `voltage_divider_check`
für jeden Mess-Teiler (Typ B) mit bekannter Eingangsspannung (Netzname der oberen Schiene
bzw. `power.rail_voltages`), Kennung `divider_tap@<R_top>`. V_in ist eine Annahme (Vorgabe
aus dem Netznamen), V_mid,soll ebenso — Vorgabe ist die Spannung im Namen des Abgriffs, aber
nur an echten Mess-Eingängen (ADC/AIN/MON …); ein EN-/GPIO-Name ist keine Spannungsangabe.
Eine Prüfung |δV_mid| ≤ δV_pass (WARNUNG, Standard 10 %), Vorschlag R_2 in E96, Belastung
des Teilers. Abgriffe mit Schwellbereich im Namen (EN_1V18_1V23) bekommen keine
Abgriff-Rechnung — das ist der Modus Schwelle.

### Spannungsteiler an einer Schaltschwelle (`divider_threshold`)

Bei welcher Eingangsspannung schaltet ein Schwell-Eingang (EN/UVLO, Komparator,
Supervisor)? Allgemeine Form mit den Strömen, die viele Enable-Pins liefern (TI-Datenblätter
„Enable and Adjusting UVLO“):
V_in,on = V_th,rise · (1 + R_1/R_2) − I_pu · R_1 und
V_in,off = V_th,fall · (1 + R_1/R_2) − (I_pu + I_hys) · R_1; ΔV_in = V_in,on − V_in,off.
Ohne Pin-Ströme sind I_pu = I_hys = 0, ohne Hysterese V_th,fall = V_th,rise — alle vier
Datenblattwerte sind Pflicht (given), damit nichts still fehlt. Zwei Prüfungen gegen
V_in,on,soll und V_in,off,soll (WARNUNG, Standard 10 %). Vorschlag R_1 aus beiden
Sollwerten zugleich (R_2 eliminiert), danach R_2 aus der Ausschaltspannung bei gewähltem R_1
— die Literaturform R_UVLO1/R_UVLO2; am TI-Beispiel 7,5 V/6,5 V → 195,9 kΩ wie im
Datenblatt. V_in (Betrieb) nur für die Belastung des Teilers. Gebunden von
`analog_config_check` aus dem Factsheet (`kind: divider`, `factsheet-schema.md` §5), Pilot
TPS54061 (EN). Eine Annahme, von der keine Prüfung abhängt (V_in), fordert kein Soll an.

## Gestaltungsregeln für Rechenvorlagen (verbindlich)

Erarbeitet am Pilot `xtal_load` (2026-10-08/09) mit dem User. **Jede neue Vorlage folgt
diesen Regeln** — sie sind Teil der Abnahme, nicht Geschmackssache. Vorbild ist ein
Elektronik-Lehrbuch: fachlich exakt, allgemein, didaktisch, kompakt.

### Symbole und Bezeichnungen

- **Symbole vor Gebrauch gegen die Hersteller-Konventionen prüfen** (Application Notes,
  Datenblätter). Ist ein Symbol in der Literatur mehrdeutig, ein eindeutiges wählen und
  die Abgrenzung kennen. Beispiel: C_stray = alle Streukapazitäten parallel zum Quarz
  (ST AN2867 C_s: Leiterplatte + Pin); die reine Leiterplatte heißt C_PCB
  („Kapazität der PCB-Leitungen“) — Microchip nennt Letztere C_STRAY.
- **Kein Symbol ohne Index, wenn es mehrdeutig ist** („C“ allein → C_1,2).
- **Grenzwerte mit Index „pass“** (ΔC_pass), nicht „zul“.
- **Schlank und allgemein:** nur so viel Erklärung wie nötig. Keine Hinweise, die nur in
  der aktuellen Lage stimmen („fehlt“, „TVS-Datenblätter nennen oft …“, „R20 ·
  Bauteilname“), keine Anwendungsbeispiele in Prosa und Abschnittstiteln („Fehlerfall“,
  „Linearregler legiert durch“) — die Vorlage beschreibt die Schaltung allgemein
  (z.B. Grenzfälle „kleinste Eingangsspannung mit Volllast“ / „größte im Leerlauf“).
- **Bezeichnungen nennen die Struktur der Formel in ihrer Reihenfolge:** „Effektive Last
  am Quarz (Reihenschaltung + Streukapazität)“ ↔ C_L,eff = (1/C_1 + 1/C_2)⁻¹ + C_stray.
- **Prüfungen heißen „Prüfung der …“** („Prüfung der effektiven Lastkapazität“), Befunde
  „… bestanden“ / „weicht … ab“ — nie umgangssprachlich „passt“.
- Geänderte Eingaben heißen „freie Eingabe“ bzw. „geändert“, nie „Spielwert“.

### Formelsatz

- **Physikalische Struktur zeigen, nicht ausmultiplizieren.** SymPy formt um; die Vorlage
  hält die Struktur mit `ordered(…)`, `half_of(…)`, `mean_of(a, b)` (bzw. `evaluate=False`).
  Beispiel: C_stray = ½ · (C_PCB + (C_pin,in + C_pin,out)/2) — nicht
  (C_pin,in + C_pin,out)/4 + C_PCB/2.
- **Reihenfolge der Summanden = Reihenfolge in Literatur und Bezeichnung** (`ordered`):
  erst die Reihenschaltung, dann C_stray. Der Formelsatz behält sie bei, auch in der
  gekoppelten Fassung (C_1,2/2 + C_stray); nur negative Summanden rücken nach hinten
  (C_L,eff − C_L).
- **Reihen-/Parallelschaltung als (1/a + 1/b)⁻¹** — kleine Einzelbrüche, große Klammer
  mit ⁻¹ (gilt automatisch für jede Summe von Kehrwerten). Andere Kehrwerte bleiben
  Brüche: 1/(C_0 + C_L).
- **Vorfaktor ½ · ( … )** statt eines großen Bruchs über allem (`half_of`).
- Gesetzt in **Cambria Math** (`calc.math_font`): nur eine Mathe-Schrift dehnt Klammern
  mit dem Inhalt. Freistehende Formeln 20 % größer, Brüche in voller Größe.
- Gekoppelte Größen in Formeln mit gemeinsamem Namen (C_1,2), solange sie gleich sind.

### Erklärtext (Prosa)

- Die wichtigsten **Symbole im Text einführen** (`{C_L}` setzt das Formelzeichen).
- **Allgemeine Fachbegriffe** („Oszillator-IC“ statt „MCU“), keine Personifizierung
  („der Quarz sieht …“).
- **Physik begründen, wo sie überrascht:** z.B. warum die Streukapazität nur zur Hälfte
  wirkt (beide Knoten liegen über Masse in Reihe).
- RefDes-Aufzählungen mit Komma („C73, C81“), nie mit „+“.
- **Hinweise (`note`) knapp**: nur, was zum Verständnis der Größe nötig ist; keine
  Literaturdiskussion an der Größe.

### Werte und Herkunft

- **Worst-Case aus dem Datenblatt** (Maximum, z.B. ESR max.), nicht der typische
  Distributor-Wert; typische Werte als solche kennzeichnen.
- **Jeder Wert mit Fundstelle** (Dokument, Revision, Datum, Seite, Tabelle): Factsheet-
  Zitat am Wert bzw. `documents.yaml` (`applies_to` + `params`). Neue Datenblattwerte nur mit
  Fundstelle eintragen. Das richtige Datenblatt der exakten Variante verwenden.
- **Fehlender Wert ist keine 0:** optionale Eingabe + „nicht berechenbar“ bzw. HINWEIS;
  wo sinnvoll eine überschreibbare Rechengröße (`overridable`), damit der Benutzer den
  zusammengefassten Wert direkt eingeben kann (C_stray, wenn Pinwerte fehlen).
- Ergebnisse mit den üblichen Online-Rechnern / Application Notes vergleichbar halten
  (Literaturform; gleichwertige Größe ausweisen).

### Bedienung

- Im Normalfall gleiche Bauteile **koppeln** (`couple`), Sonderfall bleibt eingebbar.
- „Geändert“ nur bei echter Abweichung vom Ausgangswert.
- Vorschläge mehrzeilig, Pfeil am Zeilenanfang (→ E12 … / ⇒ …).

## Architektur

```
capabilities/calc/
  calcunits.py     Pint: SI-Faktor, Dimension, Eingabe parsen, Zahl formatieren
  eseries.py       Normreihen E6…E96, nearest_e (auch für monitor_threshold_check)
  calcsheet.py     DSL: Sheet-Baukasten, @calc-Registry, Dimensionsprüfung beim Bauen
  calcengine.py    Instance(refs, values, sources).evaluate(overrides) -> Result
                   (lambdify für Live-Rechnen, sympy.solve für Vorschläge)
  calctemplates/   je Thema ein Modul mit Vorlagen
```

Prüfen einer Vorlage: als pytest (`tests/test_calc.py`, `tests/test_fb_divider.py` …), nicht über eine Kommandozeile.

### Anbindung der Checker (Phase 3)

Der Checker **erkennt** die Topologie (das kann nur er) und erzeugt die Rechnung, statt
selbst zu rechnen — die Formel existiert dann genau einmal:

```python
inst = calcengine.Instance("xtal_load", refs={"Q": z, "C_in": c1, "C_out": c2, …},
                           values={"C_L": cl, …}, sources={"C_L": f"{z} · Bauteil-DB"})
res = inst.evaluate(soll)            # Soll aus project.cix
findings.append(make_finding(..., calc=inst.id))
```

Die Rechnungen eines Laufs schreibt der Runner nach `reports/<Projekt>_calcs.json`;
das Dock lädt Vorlage + Bindung + Werte und rechnet in-process live weiter. Positive
Urteile werden Bestätigungen (`level: OK`) → Prüfabdeckung.

### Soll und Abweichung (Phase 4)

```yaml
calculations:                 # app-verwaltet (Dock „Rechnung“), Werte mit Einheit
  xtal_load@Z5:
    soll:                     # Bauteilwerte (part) -> Änderungsliste fürs CAD
      C_1: 2,2 pF
      C_2: 2,2 pF
    annahmen:                 # Annahmen + direkt vorgegebene Rechengrößen
      C_stray: 2,5 pF
```

- **Dock:** „Als Soll übernehmen“ schreibt die freien Eingaben (nur echte Abweichungen
  vom Ausgangswert) über `project_yaml.set_block`; „Soll löschen“ entfernt den Block
  (`remove_block`, Kommentare bleiben). Beim Öffnen sind gespeicherte Werte wieder da
  (grün: „Soll (Projektdatei) · Schaltplan: 6,8 pF“); ↺/„Zurücksetzen“ führen aufs Soll
  zurück; weicht eine Eingabe ab: „geändert (Soll: …)“.
- **Prüfschritt `calc_soll_check`** (zuletzt im Lauf): Bauteil ≠ Soll → HINWEIS je
  Bauteil („C73: Soll 2,2 pF, Schaltplan 6,8 pF … — im CAD ändern“); Bauteil = Soll →
  Bestätigung (OK); Eintrag ohne Rechnung oder unlesbar → HINWEIS. Eine Änderungsliste
  fürs CAD, ohne ins CAD zu schreiben.
- **Annahmen gelten auch im Checker:** Der Checker wendet `annahmen` beim Rechnen an
  (z.B. C_stray, wenn die Pinwerte fehlen); `soll` dagegen nicht — der Checker beurteilt
  den Schaltplan, wie er ist.
- Lesen/Schreiben: `Instance.parse_saved(block)` -> (soll, annahmen, fehler),
  `Instance.to_saved(overrides)` -> Block.
- **Begründung** (`note`, `rationale`) steht im selben Block; gepflegt über das Notizbuch
  am Link der Rechnung im Eigenschaften-Panel, bleibt beim Übernehmen/Löschen des Solls.

### Rechnung am Bauteil anlegen (Etappe 5)

Für Schaltungen, die kein Prüfschritt erkennt: Rechtsklick auf ein Bauteil ▸ „Rechnung
anlegen …“ (`app/calc_bind_dialog.py`). Vorlage wählen (passende Hauptrolle vorn, schon
vorhandene Kennungen gesperrt); das angeklickte Bauteil übernimmt die Hauptrolle, die
übrigen Rollen belegt man selbst — Vorschläge: Bauteile am selben Netz zuerst, passende
Bauteilart vorn. Abgelegt als Bindung:

```yaml
calculations:
  rt_freq_powerlaw@U2:
    refs: {IC: [U2], R_T: [R73]}       # angelegt — kein Prüfschritt erkennt sie
    annahmen: {A: 71657 kΩ, b: 1,039, f_0: 1 kHz, f_SW,soll: 500 kHz}
```

Der Prüfschritt `calc_soll_check` baut angelegte Bindungen vor der Soll-Prüfung nach
(`bind_saved`): Bauteilwerte aus dem Schaltplan, Datenblattwerte (`given`) aus den
Annahmen — in einer angelegten Rechnung sind sie frei eingebbar (`Instance.manual`), weil
kein Factsheet sie liefert. Ihre Prüfungen werden Befunde dieses Schritts. Fehlt ein
Bauteil → HINWEIS; erkennt ein Prüfschritt dieselbe Kennung, gilt die erkannte Bindung
(HINWEIS, `refs` kann entfallen). Entfernen: Rechtsklick ▸ „Angelegte Rechnung entfernen“.

## Oberfläche (Phase 2)

- **Dock „Rechnung“** (rechts, Tab neben Eigenschaften/Konfiguration; `app/calc_dock.py`),
  immer EINE Rechnung: Kopf mit Bindung (RefDes-Chips) → Urteilszeile → Blöcke der
  Vorlage. Eingaben gesperrt (🔒) oder frei (Feld; geändert = blau + „geändert
  (Schaltplan/Standard: …)“, ↺ bzw. Esc setzt zurück). Ergebnisse mit Formel (MathML),
  Prüfungen mit Urteil, Vorschläge mit „Einsetzen“. Jeder Abschnitt ist über seine
  Überschrift (▾) einklappbar, standardmäßig offen; die Prosa steht unter „Herleitung“,
  standardmäßig eingeklappt (Zustand je Überschrift gemerkt, für alle Rechnungen).
  „Zurücksetzen“, „Als Soll übernehmen“ und „Soll löschen“ stehen in der Urteilszeile.
  Abdockbar.
- **Seite:** `capabilities/calc/calchtml.py` (ohne Qt) baut die Seite einmal; nach jeder
  Eingabe kommt nur der Zustand zurück (`state`), JS schreibt ihn in die Elemente.
- **Verwebung:** beteiligte Bauteile im Schaltplan hervorgehoben; Hover über eine Größe
  markiert ihr Bauteil; Klick springt hin.
- **Technik:** QtWebEngine + QWebChannel wie ein früherer Prototyp; das HTML
  erzeugt Python aus Vorlage + Ergebnis, JS ist nur Eingabe. Die Engine ist die einzige
  Formelquelle.
- **Rechter Rand:** Eigenschaften und Rechnung als Tabs; Doppelklick auf das
  Haupt-Bauteil öffnet seine Rechnung und holt den Tab nach vorn. Der Tab „Rechnung“ ist
  immer da (ohne Rechnung mit Hinweis, wie man eine öffnet).
- **Nachladen:** SymPy, Engine, Vorlagen und QtWebEngine kosten beim ersten Mal Sekunden.
  Das Dock lädt sie nicht beim Start der App, sondern `WARMUP_DELAY_MS` danach
  (`CalcDock.warm_up`: Module im Hintergrund-Thread, dann die Web-Anzeige) mit
  Ladebalken im Tab; eine vorher gewählte Rechnung startet das Laden sofort und erscheint,
  sobald alles bereit ist. Fehler meldet das Signal `failed` in der Statuszeile.
- Die Kopplung an den Navigator (rechts nur EIN
  Panel, Rechnung nur vor „Rechnungen“; Schalter `gui.calc_follows_selection`) wurde
  2026-12-19 wieder entfernt: in der Praxis verwirrte das automatische Umschalten.
- **Formelsatz:** freistehende Formeln 20 % größer, Brüche in voller Größe
  (`math-style: normal`), positive Summanden zuerst; Vorschläge mehrzeilig mit dem
  Pfeil am Zeilenanfang. Rechts eine feste Spalte Wert | Einheit | Symbol (🔒/↺).
- **Navigator:** Tab „Rechnungen“ (Im Projekt → Kapitel → Rechnung mit Ampel; „Freie
  Rechner“ = alle Vorlagen ohne Bindung, dort sind alle Eingaben frei; Vorlagen einer
  Familie stehen dort mit ihrem Modus statt dem Titel, in fester Reihenfolge — `@calc(…,
  mode=, rank=)`, z. B. Spannungsteiler: Abgriff, Schwelle, Rückkopplung am Regler); am Finding
  Rechtsklick „Rechnung öffnen“; im Eigenschaften-Panel eines Bauteils die Gruppe
  „Rechnungen“ mit je einem Link (Notizbuch am Link = Begründung im Block). Am Bauteil
  Rechtsklick „Rechnung anlegen …“ (siehe „Rechnung am Bauteil anlegen“).

## Phasen

| Phase | Inhalt | Stand |
|---|---|---|
| 0 | dieses Konzept; rechte Docks als Tabs | ✔ |
| 1 | Engine + DSL + Pint + E-Reihen, Pilot `xtal_load`, Tests | ✔ |
| 2 | Dock „Rechnung“ (freie Eingaben live, Vorschlag, SP-Hervorhebung), Navigator-Tab | ✔ |
| 3 | `oscillator_check` rechnet über die Engine, Finding → Rechnung, `_calcs.json` | ✔ |
| 4 | Soll übernehmen (`calculations:`), Abweichungs-Finding (`calc_soll_check`), Annahmen im Checker | ✔ |
| 5 | weitere Vorlagen: `zener_clamp` (Vorwiderstand + Z-Diode, `zener_clamp_check`) ✔; FB-Teiler (`fb_divider`, `voltage_divider_check`) ✔; Schaltfrequenz (`rt_freq_powerlaw`, `analog_config_check` aus dem Factsheet; Formel-Dialog, `formula.py`, `formulas.yaml` entfernt) ✔; Rechnung am Bauteil anlegen (`refs` in `calculations:`) ✔; Ladestrom (`rprog_current`) und Shunt-Messbereich (`shunt_fullscale`) aus dem Factsheet ✔; DC/DC-Spule als freier Rechner, Pull-up-Fenster, Sense-Teiler | offen |
| 6 | Rechendokumente exportieren (`printToPdf`), Anbindung an den Nachweis | offen |

Noch offen in der DSL: Tabellen-Nachschlag (Normtabellen) als eingebaute Funktion, Fallunterscheidung
(`sp.Piecewise` ist dimensionsseitig schon abgedeckt), Platzhalter `{C_L}` in Prosa.
