# Konventionen-Editor — Plan

Status: **[P] Plan** · Stand 2026-12-15 · umgesetzt: Etappe 0 (Build-Stempel, §7).

Wie ein Kunde seine Bauteile benennt — RefDes-Kennbuchstaben, Bauteilklasse aus dem
Bibliotheksnamen, Subtypen (LED, Lötbrücke …), Kurzname, DNP-Kennzeichnung,
Auto-Netznamen, MPN-Overrides —, steht in einer JSON-Datei je Kunde
(`knowledge/customers/<kunde>_conventions.json`, gelesen von
`capabilities/schematic/conventions.py`). Heute lässt sie sich nur von Hand im
Texteditor ändern: ohne Liste der gültigen Schlüssel, ohne Prüfung der Muster und ohne
zu sehen, welche Bauteile eine Regel trifft. Dieser Plan beschreibt einen Editor in der
App, der genau das liefert — vor allem die **Live-Vorschau** gegen das offene Projekt.

Leitgedanke: Der Editor entsteht aus einem **Verzeichnis der Konventionsschlüssel**
(wie `settings.KEYS` und `app/options.py`), nicht aus handgeschriebenen Formularen.
Wer einen Schlüssel einführt, bucht ihn dort — dann kennt ihn der Editor, die Prüfung
und der Test.

---

## 1. Ist-Stand

### 1.1 Wer liest die Konvention

| Leser | liest | Bemerkung |
|---|---|---|
| `Conventions.__init__` (`conventions.py`) | alle unten gelisteten Schlüssel | einzige vorgesehene Stelle |
| `app/check_project.py` `knowledge_stamps` | `refdes_standard` (roh per `json.load`) | für den Wissensstempel |
| `capabilities/parts/skills/enrich/digikey_enrich.py` | `mpn_overrides` (roh, alle Dateien in `knowledge/customers/`) | Anreicherung der Bauteil-DB |
| `app/new_project.py` | `name`, `description` | Auswahlliste „Library-Konvention“ |
| `conventions.customer_of` | **Dateiname** `<kunde>_conventions.json` | Kunde der Bauteil-DB |

Die zwei rohen Leser außerhalb von `Conventions` umgehen jede künftige Prüfung; sie
werden in Etappe 1 auf `conventions.load(…)` umgestellt (Ersetzen heißt entfernen:
kein zweiter Weg bleibt stehen).

### 1.2 Schlüssel heute (Stand `conventions.py`)

| Schlüssel | Form | Wirkung | Stufe |
|---|---|---|---|
| `name`, `description` | Text | Anzeige, Auswahlliste | – |
| `refdes_standard` | Name einer Norm in `knowledge/standards/` (`din40719`, `ieee315`) | Kennbuchstabe → Bauteilklasse | Import |
| `refdes_kind` | Map Präfix → Klasse | Ergänzungen/Abweichungen zur Norm | Import |
| `part_kind` | Regel-Liste `{part_regex, kind}` | Klasse aus dem Bauteilnamen, vor dem Präfix | Import |
| `device_subtype` | Regel-Liste `{part_regex, subtype, kind?}` | Feinklasse (nmos, led, solder_jumper …) | Import |
| `jumper_closed_regex` | Regex, Gruppen `a`/`b` (optional) | gebrückte Pins einer Lötbrücke aus dem Bauteilnamen | Import |
| `pin_roles` | Map Rolle → Pin-Namen | ergänzt die allgemeinen Pin-Rollen | Import |
| `pin_number_roles` | Regel-Liste `{part_regex, roles: {Nummer: Rolle}}` | Rolle unbenannter Pins aus der Pin-Nummer (sparsam) | Import |
| `part_label_regex` | Regex mit Gruppe `label` | Kurzname (Anzeige, MPN-Suche) | Import |
| `ignore_part_regex` | Regex | Bauteil gar nicht importieren | Import |
| `net_tie_part_regex` (+ Altschlüssel `starpoint_part_regex`) | Regex | NetTie/Sternpunkt erkennen | Import |
| `dnp_value_regex` | Regex mit Gruppe `value` | unbestückt über den Wert | Import |
| `auto_net_regex` | Regex | automatisch vergebene Netznamen | Import + Prüfung |
| `single_pin_connector_parts` | Regex | Vorauswahl „Stecker aus Einzel-Pins“ | App |
| `mpn_attr` | Attributname | MPN aus CAD-Attributen | Import |
| `erp_number_attr` | Attributname | Artikelnummer | Import |
| `project_info_attrs` | Map Projektdaten-Feld → Attributname | Projektdaten aus Design-Attributen | Import |
| `mpn_overrides` | Map Bauteilname → MPN bzw. `{mpn, …}` | Pseudo-Namen → echte MPN | Import + Bauteil-DB |
| `generic_parts` | Block je Klasse (Regel oder Varianten-Liste mit `tokens`) | generische Bauteile ohne MPN | Bauteil-DB, App |
| `package_from_name` | Regel-Liste `{regex, format, standard?}` | Bauform-Text aus dem Namen | Prüfung, Stückliste |
| `footprint_naming` | Block `{rules: [{regex, family, …}]}` | Footprint-Namen lesen | Prüfung |
| `part_name_forbidden` | Regel-Liste `{regex, what}` | verbotene Namensbestandteile | Prüfung |
| `ex_marker` | Block `{label, shape, source, edif_styles, …}` | grafische Ex-Kennzeichnung | Import |
| `_…_note` | Text | Erklärung zum Nachbarschlüssel, vom Code ignoriert | – |

Dazu kommt die **Zerlegung des Bauteilnamens** in Bibliothek/Partition, Name und Bauform
(L1-Felder `part_label` und Bauform), die gerade in einer anderen Sitzung entsteht — siehe §6.

### 1.3 Lücken, die der Editor schließen muss

1. **Kein Verzeichnis:** welche Schlüssel es gibt, steht nur im Code. Ein Tippfehler
   (`dnp_valu_regex`) wird still ignoriert.
2. **Keine Prüfung:** ein kaputtes Muster wirft erst beim Import (`re.error`), eine
   fehlende benannte Gruppe (`label`, `value`) fällt gar nicht auf.
3. **Build-Stempel:** `check_project.input_stamps` merkte sich unter `"conventions"` nur
   den **Pfad** aus `project.cix`, eine geänderte Konvention löste deshalb keinen
   Neu-Import aus. **Behoben in Etappe 0** (§7).
4. **Schreibschutz:** `knowledge/customers/` liegt im Repo bzw. im EXE-Bündel.
5. **Pfadauflösung:** `conventions.resolve_path` löst relative Pfade gegen die
   **Repo-Wurzel** auf, nicht gegen den `xaminer/`-Ordner.

---

## 2. Baustein A — Verzeichnis der Schlüssel (`conventions.KEYS`)

In `capabilities/schematic/conventions.py`, direkt über `class Conventions`:

```python
# key      Schlüssel in der JSON-Datei
# group    Abschnitt im Editor
# type     text | attr | standard | regex | map | rules | block
# label    kurzer Text in der Oberfläche
# help     ein bis zwei Sätze: was passiert, wenn man ihn setzt
# example  Beispielwert (Olimex bzw. neutral) — Platzhalter im leeren Feld
# stage    import | checks | parts | app   (wann er wirkt; „import“ = Neu-Import nötig)
# groups   bei regex: Pflicht-/Kann-Gruppen {"label": True}  (True = Pflicht)
# columns  bei rules/map: Spalten [(feld, typ, Pflicht)]
ConvKey = namedtuple("ConvKey", "key group type label help example stage groups columns",
                     defaults=(None, None))

KEYS = [
    ConvKey("refdes_standard", "Bauteilklasse", "standard", "RefDes-Norm", "…", "ieee315", "import"),
    ConvKey("part_label_regex", "Bauteilname", "regex", "Kurzname", "…",
            r"^[^:]*:(?P<label>[^(]+)", "import", groups={"label": True}),
    ConvKey("part_kind", "Bauteilklasse", "rules", "Klasse aus dem Bauteilnamen", "…",
            [{"part_regex": "^LIB_Jumpers:", "kind": "MECH"}], "import",
            columns=[("part_regex", "regex", True), ("kind", "kind", True)]),
    …
]
```

**Gruppen** (Reihenfolge im Editor):

| Gruppe | Schlüssel |
|---|---|
| Allgemein | `name`, `description` |
| Bauteilklasse | `refdes_standard`, `refdes_kind`, `part_kind`, `device_subtype`, `pin_roles` |
| Bauteilname | Zerlegung (§6), `part_label_regex`, `part_name_forbidden`, `package_from_name` |
| Bestückung | `dnp_value_regex`, `ignore_part_regex` |
| Netze und Sonderbauteile | `auto_net_regex`, `net_tie_part_regex`, `single_pin_connector_parts` |
| Attribute | `mpn_attr`, `erp_number_attr`, `project_info_attrs` |
| Bauteil-DB | `mpn_overrides`, `generic_parts` |
| Gehäuse | `footprint_naming` |
| Ex | `ex_marker` (nur sichtbar, wenn ein Plugin die Ex-Prüfung bereitstellt — der Schlüssel selbst bleibt im Kern, er ist eine erlaubte Ex-*Spur*) |

**Typen** bestimmen das Eingabefeld:

| Typ | Feld | Prüfung |
|---|---|---|
| `text` | Zeile | – |
| `attr` | Zeile + Auswahl aus den Attributnamen des offenen Projekts | Attribut kommt im Projekt vor (sonst HINWEIS, kein Fehler) |
| `standard` | Auswahl aus `knowledge/standards/*.json` mit `letters` | Datei vorhanden |
| `regex` | Zeile mit Sofortprüfung (§4.2) | kompiliert, Pflicht-Gruppen vorhanden, keine unbekannten Gruppen |
| `map` | zweispaltige Tabelle | Schlüssel eindeutig; bei `refdes_kind` Wert ∈ Bauteilklassen |
| `rules` | Tabelle, eine Zeile je Regel, Spalten aus `columns` | je Zelle nach Spaltentyp (`regex`, `kind`, `subtype`, Text) |
| `block` | geprüfter JSON-Text (§5) | JSON gültig + Blockprüfung aus `validate` |

**Prüffunktion** `conventions.validate(data) -> [(key, level, text)]` — dieselbe für
Editor, Test und Runner. `level` ist FEHLER (Muster kompiliert nicht, Pflichtgruppe fehlt),
WARNUNG (unbekannter Schlüssel, ungültige Klasse) oder HINWEIS (Notiz ohne Schlüssel).
Der Runner meldet Probleme der Projekt-Konvention über `import_findings` als Finding,
statt am `re.error` abzubrechen — graceful degradation.

Die Liste der **Bauteilklassen** (`R`, `C`, `SEMI`, `CONN`, `MECH` …) und der
**Subtypen** (`nmos`, `led`, `solder_jumper` …) gibt es heute nicht zentral. Sie kommt
als `KINDS`/`SUBTYPES` neben `KEYS` (Bedeutung je Eintrag), damit der Editor Auswahllisten
statt Freitext zeigt; Quelle sind die Werte, die Importer, Renderer (`render_l1.py`,
Symbolwahl) und `checklib` heute tatsächlich auswerten.

**Test** `tests/test_conventions_keys.py`:

1. Jeder Schlüssel, den `Conventions.__init__` liest (statisch: `data.get("…")` im
   Quelltext), steht in `KEYS` — analog `tests/test_settings_keys.py`.
2. Jede Datei unter `knowledge/customers/` hat keinen Schlüssel außerhalb von `KEYS`
   (Notizen `_…` ausgenommen) und `validate` liefert keinen FEHLER.
3. Jede Notiz `_x_note` gehört zu einem vorhandenen Schlüssel (Zuordnung §4.4).

**Altschlüssel `starpoint_part_regex`:** in den betroffenen Dateien in
`net_tie_part_regex` überführen und den Lesezweig in `Conventions.__init__` entfernen —
der Editor soll keinen zweiten Schlüssel für dasselbe anbieten.

---

## 3. Baustein B — eine Klassifizierung für Import und Vorschau

Die Vorschau muss **genau** das rechnen, was der Import rechnet. Heute steht die Folge
`is_ignored → kind_of → refine_kind → is_net_tie → part_label → subtype_of → dnp_value`
viermal fast gleich in `build_l1_pulsonix/edif/altium/kicad.py` (Altium prüft zusätzlich
`lib_ref`, KiCad zusätzlich `value`). Das wird eine Funktion:

```python
def classify(conv, refdes, part, value=None, pins=(), alt_names=()) -> dict:
    """{ignored, kind, net_tie, part_label, device_subtype, dnp, value, …} eines Bauteils."""
```

Die vier Importer rufen sie auf (die Kopien fallen weg); der Editor ruft sie mit einem
`Conventions` aus dem **ungespeicherten** Editorstand auf (`Conventions(data)` nimmt schon
heute ein Dict). Sonderwege der Formate (Altium `lib_ref`, KiCad Wert als zweiter Name)
gehen über `alt_names`.

Damit die Vorschau ohne Neu-Import auskommt, braucht sie die **Rohdaten** jedes Bauteils:

- L1 trägt heute `part` (roh), aber den Wert nur nach der DNP-Zerlegung
  (`value_display`). Neu: `value_raw` je Bauteil, wo die Quelle einen hat.
- Ignorierte Bauteile fehlen im L1 ganz. Neu: `ignored_parts: [{refdes, part, sheet}]`
  je Blatt im L1, damit die Vorschau auch „würde nicht mehr ignoriert“ zeigen kann.
- `L1_FORMAT` hochzählen → ein einmaliger Neu-Import aller Projekte; danach
  `regress.py check --force` und Baseline unverändert (reine Verschiebung).

---

## 4. Baustein C — Dialog „Konvention bearbeiten“

### 4.1 Aufruf und Aufbau

Aufruf aus den Projekt-Eigenschaften (`app/project_props.py`, Gruppe „Projektdaten“):
neben dem Auswahlfeld „Library-Konvention“ ein Knopf **„Konvention bearbeiten …“**
(`Field(kind="button", action="conventions.edit")`, gleiche Mechanik wie
„Stecker zuordnen …“). Zweiter Zugang: Menü Bauteile ▸ Konvention bearbeiten.
Nicht-modal, damit man im Schaltplan nebenher klicken kann.

```
┌ Konvention bearbeiten — Olimex (knowledge/customers/olimex_conventions.json) ──────────┐
│ ┌──────────────┐ ┌ Bauteilklasse ─────────────────────────────────────────────────┐ │
│ │ Allgemein    │ │ RefDes-Norm        [ ieee315            ▾]                      │ │
│ │▸Bauteilklasse│ │ Kennbuchstaben     ┌──────┬────────┐  Sprechende Präfixe:     │ │
│ │ Bauteilname 2│ │  (Ergänzungen)     │ BUT  │ SWITCH │  BUT/RST = Taster, …     │ │
│ │ Bestückung   │ │                    │ FET  │ SEMI   │  (Notiz _refdes_note)    │ │
│ │ Netze      ⚠ │ │                    └──────┴────────┘                          │ │
│ │ Attribute    │ │ Klasse aus Name    ┌────────────────┬──────┬────────┐         │ │
│ │ Bauteil-DB   │ │  (erste gewinnt)   │ ^OLIMEX_Jumpers│ MECH │ trifft 7│        │ │
│ │ Gehäuse      │ │                    └────────────────┴──────┴────────┘         │ │
│ └──────────────┘ └────────────────────────────────────────────────────────────────┘ │
│ ┌ Vorschau gegen das offene Projekt ──── [x] nur Änderungen  [x] nur markierte Regel ┐ │
│ │ RefDes   Bauteilname                 Klasse      Subtyp          Kurzname          │ │
│ │ CAN_T1   OLIMEX_Jumpers:SJ           CONN → MECH — → solder_jumper SJ             │ │
│ │ LED1     OLIMEX_Diodes:LED(0603)     SEMI        — → led          LED              │ │
│ └───────────────────────────────────────── 2 von 143 Bauteilen ändern sich ─────────┘ │
│ Wirkt beim nächsten Neu-Import.     [Unterschiede …] [Speichern] [Speichern + Import] │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

- **Links** die Gruppen aus `KEYS`, mit Zähler der Probleme aus `validate` (⚠ / Zahl).
- **Rechts** die Felder der Gruppe, typisiert nach `KEYS.type`. Einfache Felder (`text`,
  `attr`, `standard`, `regex`) laufen über das vorhandene **Property-Grid**
  (`app/property_grid.py`), Tabellen (`map`, `rules`) als eigene Zeilen-Widgets darunter.
- **Unten** die Live-Vorschau (§4.3), per Teiler verkleinerbar.

### 4.2 Regex-Feld

- Prüfung bei jeder Eingabe (kurz entprellt): kompiliert es? Rahmen rot und Fehlertext
  von `re.error` mit Position darunter; Speichern gesperrt, solange ein FEHLER steht.
- Benannte Gruppen gegen `KEYS.groups`: fehlende Pflichtgruppe (`label` bei
  `part_label_regex`) → FEHLER; unbekannte Gruppe → WARNUNG. Legende der erlaubten Gruppen
  als Tooltip.
- Flags wie im Code: `part_kind`, `device_subtype`, `ignore_part_regex` … laufen dort mit
  `re.I`, `auto_net_regex`, `dnp_value_regex`, `part_label_regex` ohne. Das Flag gehört
  deshalb in `KEYS` (Spalte `flags`) und wird im Feld angezeigt („Groß/klein egal“), damit
  Vorschau und Import gleich rechnen.
- `match` vs. `search` ebenso aus `KEYS` (`auto_net_regex`/`dnp_value_regex` verankern am
  Anfang, die übrigen suchen) — sichtbar als Hinweis am Feld.
- Kleines Probierfeld „Beispiel:“ zeigt Treffer und Gruppenwerte für einen eingetippten
  Namen — nützlich, solange kein Projekt offen ist.

### 4.3 Live-Vorschau (Kernnutzen)

Quelle: die L1-Bauteile des offenen Projekts (`import_L1/`, alle Blätter, gelesen über
`schematic_source`), je Bauteil einmal `classify` mit der **gespeicherten** und mit der
**bearbeiteten** Konvention.

- Spalten: RefDes (natürlich sortiert, `refsort.sort_refs`), Bauteilname, Klasse,
  Subtyp, Kurzname, Bauform (§6), DNP, Sonderrolle (ignoriert/NetTie). Geänderte Zellen
  als „alt → neu“, hervorgehoben.
- **Regel markieren → Treffer filtern:** Zeile in einer Regel-Tabelle anwählen zeigt nur
  die Bauteile, die diese Regel trifft. Je Regel ein Zähler „trifft N“.
- **Erste Regel gewinnt** (`part_kind`, `device_subtype`, `package_from_name`): Regeln,
  die nie greifen, weil eine frühere alles abfängt, bekommen „überdeckt von Regel k“;
  Regeln ohne jeden Treffer „trifft nichts im Projekt“ (nur HINWEIS — die Konvention gilt
  für viele Projekte).
- **Netze:** für `auto_net_regex` eine zweite Liste der Netznamen mit Treffer ja/nein und
  den Zahlen „N automatisch, M benannt“.
- **Attribute:** für `mpn_attr`/`erp_number_attr`/`project_info_attrs` die gefundenen
  Werte je Bauteil bzw. die Projektdaten vorher → nachher.
- Klick auf eine Zeile springt zum Bauteil im Schaltplan (vorhandener Sprung über
  `sheet_index`, wie aus dem Befund-Dock).
- Ohne offenes Projekt bleibt nur das Probierfeld; der Dialog funktioniert trotzdem.
- Was erst der Import sichtbar macht (NetTies verschmelzen, ignorierte Bauteile fallen
  aus den Netzen, Ex-Kennzeichnung über Geometrie), zeigt die Vorschau als Klasse/Rolle,
  nicht als neue Netze — mit dem Satz „wirkt beim nächsten Neu-Import“.

### 4.4 Notizen `_…_note`

Heute frei benannt (`_refdes_note` steht bei `refdes_kind`, `_auto_net_note` bei
`auto_net_regex`). Regel für den Editor: Notiz gehört zum **Schlüssel davor** in der
Datei; der Editor zeigt sie als mehrzeiliges Erklärfeld unter dem Feld und schreibt sie
beim Speichern direkt hinter den Schlüssel. Neue Notizen heißen `_<schlüssel>_note`.
Der Test (§2, Punkt 3) sichert, dass keine Notiz verwaist.

### 4.5 Speichern als lesbares JSON

Eigener Schreiber `conventions.dump(data) -> str`, kein `json.dump(indent=2)` über alles:

- Reihenfolge der Schlüssel wie gelesen; neue Schlüssel in `KEYS`-Reihenfolge ans Ende
  ihrer Gruppe; Notiz direkt hinter ihrem Schlüssel.
- `rules`-Listen: **eine Regel je Zeile** (`{"part_regex": "…", "kind": "MECH"},`),
  `map`: ein Eintrag je Zeile, `block`: eingerückt mit 2 Leerzeichen.
- `ensure_ascii=False` (Umlaute und Ω bleiben lesbar), Zeilenende LF, abschließender
  Zeilenumbruch.
- Atomar schreiben (Temp-Datei + `os.replace`, wie `settings.py`).

**Rundreise-Test:** `dump(json.load(f))` ergibt für jede Datei unter
`knowledge/customers/` denselben Text. Die vorhandenen Dateien werden einmal mit dem
Schreiber normalisiert (eigener Commit), danach ist jede Editor-Änderung als kleiner Diff
lesbar.

Nach dem Speichern: Statusmeldung, Import-Ampel im Navigator auf „veraltet“
(kommt mit §7 von selbst), Knopf **„Speichern + Neu importieren“** für den direkten Weg.
**„Unterschiede …“** zeigt den Text-Diff gegen die gespeicherte Datei (bzw. gegen das
Original bei einer Projektkopie, §8).

---

## 5. Komplexe Blöcke zuerst als geprüfter JSON-Text

`generic_parts`, `footprint_naming`, `package_from_name`, `ex_marker`, `pin_roles`
haben verschachtelte Formen (Varianten-Listen, `tokens` mit `as`/`map`/`scale`,
`standard`-Bedingungen). Etappe 1 des Editors zeigt sie als **JSON-Textfeld je Block**:

- Prüfung bei jeder Eingabe: JSON gültig? Dann Blockprüfung aus `validate` (Pflichtfelder,
  Muster kompilieren, `as` ∈ {str, int, float, milliunit, vcode, size_imperial}, Ziel-
  `category` ist eine Gruppe der Bauteil-DB).
- Fehler mit Zeile/Spalte unter dem Feld; Speichern gesperrt bei FEHLER.
- **Vorschau trotzdem:** `package_from_name` → Spalte „Bauform“; `generic_parts` →
  geparste Kennwerte je Bauteil (`parse_generic`) und die BT-Agent-Filter
  (`conditions`); `pin_roles` → Pins mit Rolle bei den Halbleitern; `footprint_naming` →
  gelesene Familie/Größe der Footprints aus `library_parts` (Bauteil-DB) des Kunden;
  `ex_marker` ohne Vorschau (braucht Geometrie), nur die Zahl markierter Bauteile nach dem
  letzten Import.
- Eigene Formulare für diese Blöcke erst später (Etappe 7), wenn sich zeigt, welche
  oft bearbeitet werden. `package_from_name` ist ein Kandidat für eine `rules`-Tabelle
  mit Spalte `standard` als JSON-Zelle.

---

## 6. Zerlegung des Bauteilnamens (Bibliothek, Name, Bauform)

Eine parallele Arbeit erweitert die Konvention um eine Zerlegung des Bauteilnamens per
Regex in **Bibliothek/Partition**, **Name** und **Bauform** (L1: `part_label` und ein
Bauform-Feld). Für den Editor heißt das:

- Der neue Schlüssel (Name und Gruppen so, wie die andere Arbeit sie festlegt — der Plan
  übernimmt, nicht umgekehrt) bekommt seinen `KEYS`-Eintrag in Gruppe „Bauteilname“ mit
  `groups` (z. B. `lib`, `label`, `package`; welche Pflicht ist, legt die Umsetzung fest).
  Ersetzt er `part_label_regex`, fällt dessen Eintrag weg.
- Regex-Feld wie §4.2, dazu eine **Zerlegungs-Vorschau**: je Bauteil Bibliothek | Name |
  Bauform farbig aus dem Originalnamen markiert
  (`OLIMEX_IC:`**`LAN8710A-EZC`**`(QFN32)`), darunter die Liste „passt nicht — ganzer Name
  gilt“ mit Zähler. Das ist der häufigste Grund, den Editor zu öffnen.
- Gleiche Namen mit verschiedenen Bauformen (`R_0402`/`R_0603` → beides „R“) zeigt die
  Vorschau gruppiert, damit man sieht, ob der Kurzname zu grob wird.
- `package_from_name` und die neue Bauform-Gruppe überschneiden sich fachlich. Ob
  `package_from_name` danach in der Zerlegung aufgeht, entscheidet die andere Arbeit;
  der Editor folgt (kein Doppelweg, „Ersetzen heißt entfernen“).

---

## 7. Build-Stempel: geänderte Konvention ⇒ Neu-Import — **umgesetzt 2026-12-15**

Etappe 0, unabhängig vom Editor.

Vorher stand in `app/check_project.py` `input_stamps` unter `"conventions"` nur der
Pfad aus `project.cix`. Jetzt:

```python
"conventions": conventions.fingerprint(manifest.get("conventions"))
# -> {"path": "<wie in project.cix>", "sha1": "<SHA1 über die Daten ohne _…-Notizen
#     und name/description, plus die Norm-Tabelle aus refdes_standard>"}
```

- Inhalt statt `mtime/size`: Eine reine Notiz- oder Beschreibungsänderung löst keinen
  Neu-Import aus, ein `svn update`/`git checkout` mit gleichem Inhalt auch nicht. Die
  Norm-Datei gehört dazu, weil sie die Kennbuchstaben liefert.
- Der Pfad bleibt so, wie er in `project.cix` steht (nicht aufgelöst), weil die Wurzel
  des EXE-Bündels wechseln kann. Mit der Projektkopie (§8) bekommt `fingerprint` den
  `xaminer/`-Ordner als zweites Argument.
- `needs_rebuild` und `project_state` vergleichen `inputs` vollständig; der Grund
  „Import-Optionen oder Konvention geändert“ (`_without_options`) passt unverändert.
- Alte Stempel (nur Pfad) galten einmalig als veraltet → ein Neu-Import je Projekt.
- Test `tests/test_conventions_fingerprint.py`: Regel und Norm ändern den Stempel,
  Notiz, Beschreibung und Formatierung nicht.

---

## 8. Speicherort — offene Entscheidung

`knowledge/customers/` ist im Entwicklerbetrieb versioniert, in der EXE Teil des
schreibgeschützten Bündels. Optionen:

| | A: Kopie im `xaminer/`-Ordner | B: Datei direkt ändern | C: Benutzerordner |
|---|---|---|---|
| Ablauf | Beim ersten Bearbeiten `<kunde>_conventions.json` nach `xaminer/` kopieren, `project.cix` `conventions:` auf die Kopie umstellen | Datei in `knowledge/customers/` überschreiben | Kopie nach `%APPDATA%\CircuitXaminer\customers\`, überlagert die mitgelieferte |
| Entwicklerbetrieb | möglich | **naheliegend** (Diff im Repo) | möglich |
| EXE | **geht** | geht nicht | geht |
| Wirkung | nur dieses Projekt | alle Projekte des Kunden | alle Projekte dieses Benutzers |
| versioniert mit | dem Projekt (SVN/Git des Boards) | dem CircuitXaminer-Repo | nichts |
| Rückführung ins Repo | „Unterschiede zum Original“ + Übernehmen von Hand | – | dto. |

**Vorschlag:** B im Entwicklerbetrieb (erkannt wie heute bei den Nur-Entwickler-Menüs,
z. B. „Library neu laden“), A in der EXE. Die Kopie vermerkt ihre Herkunft
(`"derived_from": {"path": …, "sha1": …, "date": …}`), damit „Unterschiede zum Original“
und ein Hinweis „Original seither geändert“ möglich sind.

Was A an Code nach sich zieht:
- `conventions.resolve_path(path, xaminer_dir)`: relativ zum `xaminer/`-Ordner, wenn die
  Datei dort liegt; die Auflösung gegen die Repo-Wurzel bleibt für `knowledge/…`-Pfade.
  Alle Aufrufer (Runner, `bom_export`, `checker_registry`, `window_project`,
  `project_info`, `partmap.use_conventions`) reichen den Ordner durch.
- `customer_of` hängt am Dateinamen → die Kopie behält ihn; besser ein Schlüssel
  `customer` in der Datei (Vorgabe: aus dem Dateinamen), damit die Bauteil-DB den Kunden
  auch für eine umbenannte Kopie kennt.
- `digikey_enrich` (`mpn_overrides`) liest heute nur `knowledge/customers/`. Projektkopien sieht die Anreicherung damit
  nicht — für MPN-Overrides relevant. Entweder dort die Projekt-Konvention übergeben
  oder `mpn_overrides` bewusst nur in der Repo-Fassung pflegen.
- Auswahlliste „Library-Konvention“ (`project_props`, `new_project`) zeigt die Projektkopie
  zusätzlich, als „<Name> (Projektkopie)“.

---

## 9. Wiederverwendbare Bausteine

| Baustein | Fundstelle | Nutzen im Editor |
|---|---|---|
| Property-Grid | `app/property_grid.py` | einfache Felder, Abschnitte, Suche, fett bei Abweichung, „Standard“ |
| Datenmodell Sheet/Group/Field/Target | `app/inspector_model.py` | Felder aus `KEYS` erzeugen, Ziel = Pfad im Editor-Dict |
| Dialog-Muster OK/Übernehmen | `app/options_dialog.py` | Verzeichnis → Felder → Übernehmen; Vorlage für Aufbau und Tooltips (Fundstelle, Standard) |
| Verzeichnis-Muster + Test | `app/options.py`, `settings.KEYS`, `tests/test_settings_keys.py` | Form von `KEYS` und dem Schlüssel-Test |
| Knopf im Eigenschaften-Panel | `project_props.py` (`pinout.edit`) | Aufruf des Dialogs |
| Natürliche Sortierung | `capabilities/schematic/refsort.py` | Vorschau-Tabelle |
| Sprung zum Bauteil | `app/sheet_index.py` | Klick in der Vorschau |
| Atomar schreiben | `app/settings.py` | Speichern |
| Konventionen-Liste | `app/new_project.py` (`libraries()`) | Auswahl/Projektkopie |

Neu im Property-Grid: eine Feldart `regex` (Zeile mit Prüf-Rückmeldung) — klein und
auch für andere Stellen brauchbar (Pinout-Spalten, `connector_groups`). Tabellen für
`map`/`rules` gehören nicht ins Grid, sondern als eigenes Widget
(`app/rule_table.py`: Spalten aus `KEYS.columns`, Zellen-Editoren je Spaltentyp,
Zeilen verschieben — die Reihenfolge zählt).

---

## 10. Etappen und Aufwand

Zeilen grob (Code + Tests), Sitzung = eine konzentrierte Claude-Code-Sitzung.

| Etappe | Inhalt | Zeilen | Sitzungen | hängt ab von |
|---|---|---|---|---|
| **0** ✓ | Build-Stempel über den Konventionsinhalt (§7) + Test — umgesetzt 2026-12-15 | ~90 | 0,5 | – |
| **1** | `KEYS`, `KINDS`/`SUBTYPES`, `validate`, Schlüssel-Test; rohe Leser auf `conventions.load` umstellen; `starpoint_part_regex` überführen; Validierungsfehler als Finding | ~350 | 1 | – |
| **2** | `classify` aus den vier Importern herauslösen; L1 `value_raw` + `ignored_parts`; `L1_FORMAT` hoch; `regress.py check --force` ohne Abweichung | ~200 | 1 | – |
| **3** | Schreiber `dump` + Rundreise-Test; vorhandene Dateien einmal normalisieren | ~150 | 0,5 | 1 |
| **4** | Dialog-Gerüst: Gruppen, Property-Grid-Felder, Regex-Feld, Regel-/Map-Tabellen, Notizen, JSON-Blöcke, Speichern, Aufruf aus den Projekt-Eigenschaften | ~700 | 2 | 1, 3 |
| **5** | Live-Vorschau: vorher/nachher, Regel-Filter, Überdeckung, Netze, Attribute, Sprung; Zerlegungs-Vorschau (§6) | ~450 | 1–2 | 2, 4 |
| **6** | Speicherort nach Entscheidung (§8): Projektkopie, `resolve_path` mit Ordner, `customer`, Unterschiede zum Original | ~200 | 1 | 4, Entscheidung |
| **7** | (später) Formulare für `generic_parts`, `package_from_name`, `footprint_naming` | je ~200 | je 1 | 5 |

Summe ohne Etappe 7: rund **2 100 Zeilen, 7–8 Sitzungen**. Etappen 0, 1 und 2 sind
voneinander unabhängig und lassen sich parallel oder einzeln vorziehen; Etappe 0 lohnt
sich auch ohne Editor.

Abnahme je Etappe: Unit-Tests (`pytest tests`), ab Etappe 2 `regress.py check --force`
ohne Abweichung, ab Etappe 4 Sichtprüfung des Dialogs durch den User an der Olimex-Demo
(`example-projects/esp32-evb`) und einem Kundenprojekt.

---

## 11. Offene Fragen an den User

1. **Speicherort** (§8): Vorschlag „direkt ändern im Entwicklerbetrieb, Projektkopie in
   der EXE“ — einverstanden, oder immer Projektkopie (dann auch im Entwicklerbetrieb
   bewusst zurückführen)?
2. **Zielgruppe:** Editor nur im Entwicklerbetrieb (wie „Library neu laden“) oder
   auch für Anwender der EXE?
3. **Neue Konvention anlegen** gehört in den Editor („Neu aus Vorgabe …“ kopiert
   `default_conventions.json`)? Heute geht das nur von Hand.
4. **Kunde der Bauteil-DB:** weiter aus dem Dateinamen oder Schlüssel `customer` in der
   Datei (nötig für umbenannte Projektkopien)?
5. **MPN-Overrides in Projektkopien:** sollen sie in die Bauteil-DB-Anreicherung
   einfließen, oder bleibt `mpn_overrides` der Repo-Fassung vorbehalten?
6. **Normalisieren der vorhandenen Dateien** (Etappe 3) als eigener Commit vorab — ok,
   auch wenn der Diff einmal groß ist?
