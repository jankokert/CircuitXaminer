# Plan: Eigenschaften und Konfiguration in einem Panel

Status: **P** (Plan, offen) · Stand 2026-12-04

## 1 Ausgangslage

Rechts stehen drei Docks als Tabs: **Eigenschaften** (`PropertiesDock`), **Konfiguration**
(`ConfigDock`) und **Rechnung** (`CalcDock`). Die ersten beiden zeigen dasselbe Muster
(Eigenschaft → Wert, gruppiert), sind aber zwei Welten:

| | Eigenschaften | Konfiguration |
|---|---|---|
| Darstellung | ein `QLabel` mit HTML-Tabelle | `PropertyForm` (Grid mit Editoren) |
| Datenform | Listen `(Label, Text)`, Gruppentitel als blanker String | Dicts `{key, label, value, type, …}`, `type: section` als Zwischenüberschrift |
| Einstieg | `fill`, `show_for`, `show_block`, `show_project_props` | `show_component_config`, `show_connector_config`, `show_project_config`, `show_view_options`, `show_interfaces_root`, `show_interface_config`, `clear_config` |
| Rückweg | — | 11 Signale; Zustand über `_cur_ic`/`_project`/`_cur_iface`, Schlüssel als Zeichenketten `"feld::modus"`, `"param::…"`, `"iface::…"`, `"view::…"`, `"pinout::edit::X1"`, die `_on_form_change` wieder zerlegt |

Dieselbe Sache (Projekt, Ex-Spezifikation, Bauteil) wird in **zwei** Docks gleichzeitig
gefüllt (`_show_project_props`, `_show_exc_config`, `_show_component_config`), jeweils mit
eigenem `show()`/`raise_()`.

**Fehlverhalten, das der Nutzer sieht:**

- `_reflect_config` holt die Konfiguration nach vorn, sobald ein Bauteil einen
  Instanz-Eintrag hat (auch mit leeren Modi: „Keine konfigurierbaren Modi/Parameter“) oder
  ein Stecker ist (jeder `CONN`, auch ohne Belegung: „— (nicht zugeordnet)“). Die
  Eigenschaften verschwinden dahinter.
- Ein Doppelklick auf ein Bauteil, das an einer Rechnung beteiligt ist, öffnet sie
  (`_on_activated` → `_open_calc` → `CalcDock.open_calc` → `raise_()`), und der Tab
  „Rechnung“ verdeckt beide anderen.

## 2 Ziel

**Ein** Dock „Eigenschaften“ für alles, was man anklickt (Bauteil, Block, Netz, Stecker,
Projekt, Ex-Spezifikation, Barriere, Interface, Ansicht). Inhalt = **eine Datenstruktur**,
die reine Funktionen erzeugen und ein einziger Renderer zeigt. Bearbeitbares und
Nur-Lesen stehen in derselben Liste. Leere Gruppen gibt es nicht. Nichts holt sich selbst
nach vorn, außer der Nutzer fragt danach.

„Rechnung“ bleibt ein eigener Tab (HTML/MathML, eigene Eingabelogik), öffnet sich aber
nur auf ausdrücklichen Wunsch.

## 3 Datenmodell (`app/inspector_model.py`, ohne Qt)

```python
@dataclass(frozen=True)
class Subject:                 # WAS gezeigt wird – Adresse für Rückmeldungen
    kind: str                  # part | block | net | connector | project | ex_spec |
                               # barrier | interface | interfaces | view
    id: str                    # RefDes, Netzname, Barrieren-ID, Interface-Name, …

@dataclass(frozen=True)
class Field:
    label: str
    value: Any = None
    kind: str = "ro"           # ro | text | int | float | bool | enum | refs | link | button
    unit: str = ""             # Einheit HINTER dem Wert (nur Anzeige)
    options: tuple = ()        # enum: Werte
    labels: Mapping = {}       # enum: Anzeige je Wert
    marked: Any = None         # enum: vom Programm erkannter Eintrag („(erkannt)“)
    status: str = ""           # Ampel-Symbol des Prüfschritts
    tip: str = ""
    target: Target | None = None   # wohin eine Änderung geht (None = nur lesen)
    note: tuple | None = None      # Pfad, unter dem note/rationale stehen (Notizbuch-Icon)
    action: str | None = None      # button/link: Aktionsname (siehe 5)

@dataclass(frozen=True)
class Group:
    id: str                    # stabil, z.B. "config.modes", "schematic", "db" –
                               # Schlüssel für Auf-/Zuklappzustand und Reihenfolge
    title: str
    fields: tuple[Field, ...]

@dataclass(frozen=True)
class Sheet:
    subject: Subject
    title: str                 # „R12“, „Netz +3V3“, „Projekt“
    badges: tuple[str, ...]    # „Ex“, „Platzhalter“
    status: tuple[str, str] | None   # (Ampel, Text): „DB-Treffer: resistor / RC0603…“
    groups: tuple[Group, ...]  # leere Gruppen werden beim Bau verworfen
```

**`Target`** sagt, wohin eine Änderung geschrieben wird – statt Präfixe in Zeichenketten:

```python
@dataclass(frozen=True)
class Target:
    store: str                 # "project" (project.cix) | "interfaces" (Plugin) | "view"
    path: tuple[str, ...]      # ("instances", "U3", "modes", "BOOT", "choice"),
                               # ("import", "zero_ohm_short"), ("power", "rail_voltages", "+5V")
```

Damit wird die Routing-Logik von `_on_project_field_edited` (Präfixliste „full“ → sonst
`power.`), `_on_config_edited`, `_on_param_edited` und den beiden Notizbuch-Handlern zu
**einem** Schreiber: `project_yaml.set_path(target.path, value)` und für Notizen
`set_path(note + ("note",))`/`("rationale",)`. Den Pfad legt der Erzeuger der Zeile fest,
der ihn ohnehin kennt. `set_mode_field` (Kurzform `MODE: CHOICE` → Dict) bleibt als
Sonderfall in `project_yaml.set_path`, falls nötig über eine Regel für Pfade mit
`modes`.

Kleine Hilfen im Modul: `group(id, title, fields)` (verwirft leere Gruppen und Felder mit
Wert `None`/`""` bei `ro`), `ro(label, value, unit="")`, `order(groups, ids)`.

## 4 Erzeuger (reine Funktionen, getestet)

Je Gegenstand eine Funktion `→ Sheet`, die nur Daten liest (Manifest, Bauteil-Dict,
Factsheet-Lader, Teile-Auflösung als Parameter). Kein Qt, kein Fensterzustand.

| Gegenstand | Funktion (Modul) | stammt heute aus |
|---|---|---|
| Bauteil | `part_sheet(comp, resolved, config, calcs)` (`app/part_props.py`) | `PropertiesDock._schematic_rows/_db_rows/_generic_rows/_detail_html`, `order_code_rows`, `_build_modes/_build_params` |
| Block | `block_sheet(comp)` (`part_props.py`) | `PropertiesDock.show_block` |
| Stecker | Gruppe `connector.pinout` in `part_sheet` | `show_connector_config` |
| Netz | `net_sheet(net, ex_view)` (`net_info.py`) | `NetInfo.rows` (Format umstellen, nicht doppeln) |
| Projekt | `project_sheet(man, …)` (`window_config.py` → `app/project_props.py`) | `_show_project_props` (Eigenschaften **und** Konfiguration in einer Liste) |
| Ex-Spezifikation, Interface(s) | Kern bzw. Plugin, Rückgabe `Sheet` | `window_ex`, `show_interface_config` |
| Ansicht (Bestückungsplan) | `view_sheet(options)` (`window_assembly.py`) | `show_view_options` |

**Gruppen eines Bauteils** (Reihenfolge = Bedeutung, jede nur, wenn sie Inhalt hat):

1. **Kopf** – RefDes, Badges, Statuszeile (DB-Treffer / generisch / geraten / kein Bezug).
2. **Bauteil** – die Bauteil-Eigenschaften: Typ, Part, Wert, Block, Ex-Rolle …
   (heißt heute „Schaltplan“; entschieden: oben, Name „Bauteil“).
3. **Konfiguration** – Betriebsmodi, analoge Parameter. *Nur* bei echten Modi oder
   Parametern; ein Instanz-Eintrag ohne beides erzeugt keine Gruppe.
4. **Steckerbelegung** – nur bei Steckern; ohne Zuordnung eine Zeile „Zuordnen …“
   (Knopf), keine eigene Seite mehr.
5. **Datenbank** bzw. **Kennwerte (generisch)**.
6. **Bestellschlüssel** (Factsheet).
7. **Rechnungen** – je beteiligter Rechnung ein Link „Spannungsbegrenzung (R12) öffnen“.

Damit stehen die Bauteil-Eigenschaften immer oben, die Konfiguration direkt darunter,
*wenn* es eine gibt – keine Entscheidung „welcher Tab“ mehr.

## 5 Rückweg: ein Signal, eine Tabelle

Das Dock kennt nur zwei Signale:

```python
edited = Signal(object, object, object)     # Subject, Field, neuer Wert
action = Signal(object, object)             # Subject, Field (button/link/note)
```

Das Fenster verteilt über eine Tabelle statt einer `if`-Kette:

- `edited`: nach `field.target.store` → `project` (ein Schreiber, danach `_refresh_state`),
  `interfaces` (ein Plugin meldet seinen Schreiber über `app/plugins.py` an), `view`
  (Ansichtsoption, nie in die Projektdatei).
- `action`: nach `field.action` → `note` (ein `NoteDialog` für Modi **und** Parameter),
  `pinout.edit`, `pinout.remove`, `calc.open`, `iface.new`, `iface.delete`,
  `iface.member_add`, `iface.member_remove`. Plugins tragen ihre Aktionen ein.

Die Zustände `_cur_ic`/`_project`/`_cur_iface`, `shows_project()` und das Zerlegen der
Schlüssel-Zeichenketten fallen weg; das `Subject` reist mit.

Nach jeder Änderung baut das Fenster das Sheet desselben `Subject` neu
(`inspector.refresh()`): Ampel, Notizbuch-Icon und abgeleitete Werte folgen ohne eigene
Nachzieh-Aufrufe wie `self._show_component_config(ic)`.

## 6 Anzeige: Property-Grid

Ein Widget **`PropertyGrid`** (`app/property_grid.py`), auf `QTreeWidget`:

- Gruppen als oberste Ebene, auf- und zuklappbar; der Zustand je `Group.id` wird gemerkt
  (Einstellungen des Benutzers), damit z.B. „Datenbank“ zugeklappt bleibt.
- Spalte 1 Eigenschaft, Spalte 2 Wert bzw. Editor, schmale Spalte 3 für Icons
  (Notizbuch, Ampel). Nur-Lesen-Werte markier- und kopierbar; lange Werte
  umbrechen.
- Suchfeld oben (filtert Eigenschaft und Wert), mit derselben Normalisierung wie die
  Einstellungen (`_search_text`: Ω → ohm …), dann in ein gemeinsames Modul verschoben.
- Geänderte Werte (Projektdatei ≠ Vorgabe/erkannt) fett, wie in den Einstellungen.

**Gemeinsame Codebasis:** Der Dialog *Intern ▸ Einstellungen* (`options_dialog.py`) ist
dasselbe Muster (Gruppe → Eigenschaft → Wert, Standard-Knopf, Suche). Er wird im selben
Zug auf `PropertyGrid` umgestellt; seine eigene Baumlogik (`_add_row`, `_editor`,
`_filter`) entfällt. `options.OPTIONS` liefert dazu ein `Sheet` (`Target.store =
"options"`).

`PropertyForm` (`property_form.py`) wird durch `PropertyGrid` **ersetzt und entfernt**.

## 7 Wann sich etwas nach vorn holt

| Auslöser | heute | neu |
|---|---|---|
| Klick auf ein Bauteil | Eigenschaften füllen, Konfiguration hervorholen, wenn Instanz/Stecker | Eigenschaften füllen (kein Tab-Wechsel) |
| Doppelklick auf ein Bauteil | Eigenschaften vorn, Konfiguration vorn, Rechnung öffnen + vorn | Eigenschaften vorn; Rechnung öffnen + vorn **nur**, wenn das Bauteil ihr **Haupt-Bauteil** ist (Kennung `<vorlage>@<RefDes>`); sonst nur Links in der Gruppe „Rechnungen“ |
| Navigator: Bauteil/Projekt/Ex-Spezifikation | zwei Docks füllen | ein Sheet |
| Navigator „Rechnungen“, Befund „Rechnung öffnen“, Link in den Eigenschaften | Rechnung vorn | Rechnung vorn (unverändert) |

Ist „Rechnung“ gerade vorn und der Nutzer klickt ein Bauteil, das nicht zur offenen
Rechnung gehört, bleibt der Tab, wo er ist (keine Sprünge), die Eigenschaften werden aber
im Hintergrund gefüllt.

> **Seit 2026-12-16 abgelöst** (Schalter `gui.calc_follows_selection`, Standard an): rechts
> steht nur EIN Panel ohne Tabs; vor dem Navigator „Rechnungen“ zeigt ein Klick auf ein
> Bauteil seine Rechnung, sonst die Eigenschaften, vor anderen Navigatoren nie eine
> Rechnung. Die Tabelle oben gilt nur noch mit ausgeschaltetem Schalter. Maßgeblich:
> [rechnungen-konzept.md](rechnungen-konzept.md), „Oberfläche“.

## 8 Rechnung – was geteilt wird, was nicht

`CalcDock` bleibt ein eigener Tab (QtWebEngine, MathML, Vorschläge, Soll speichern).
Gemeinsam werden nur:

- der **Einstieg**: Link-Felder `action="calc.open"` im Bauteil-Sheet,
- die **Eingaben-Logik** bleibt in `calchtml`; ein Umbau auf `Field` lohnt erst, wenn
  Rechnungen ihre Eingaben außerhalb von HTML zeigen sollen (dann `calchtml` erzeugt aus
  `Field`-Listen). Für jetzt **nicht** anfassen.

## 9 Was entfernt wird (im selben Schritt)

- `ConfigDock`, `PropertiesDock` (beide in `parts_dock.py`), `PropertyForm`
  (`property_form.py`), alle `show_*`-Methoden, `clear_config`, `shows_project`,
  `set_view_option`.
- Die elf Signale des `ConfigDock` und ihre Verdrahtung in `viewer.py` (Zeilen 193–203).
- `_reflect_config`, `_show_component_config`/`_show_connector_config` als Zwei-Dock-
  Steuerung; `_on_config_edited`, `_on_param_edited`, `_on_project_field_edited`,
  `_on_doc_requested`, `_on_param_doc_requested` → ein Schreiber + ein Notiz-Handler.
- Menü-/Leisteneinträge „Konfiguration ein/aus“ (`viewer.py` Ansicht-Menü, Ansicht-Leiste,
  `view_icons.configuration`).
- Auto-Öffnen der Rechnung in `_on_activated`.
- `options_dialog.py`: eigene Baum-/Editorlogik (Phase 5).
- `LAYOUT_VERSION` hochzählen (gespeicherter Dock-Zustand kennt `ConfigDock`).

## 10 Schritte

1. **Datenmodell + Erzeuger Bauteil/Block/Netz** (`inspector_model.py`, `part_props.py`,
   `net_info.net_sheet`) mit pytest auf künstlichen Bauteil-Dicts: Gruppenreihenfolge,
   leere Gruppen fallen weg, Konfiguration nur mit Modi/Parametern, `Target`-Pfade.
2. **Erzeuger Projekt, Stecker, Ansicht**; Erzeuger in Plugins (Spezifikation, Barriere,
   Interface), angemeldet über `app/plugins.py`.
3. **`PropertyGrid` + `InspectorDock`** und Verteiltabelle im Fenster; alle Aufrufer
   umstellen, alte Docks und Handler entfernen (Abschnitt 9), Layout-Version.
4. **Tab-Regeln** (Abschnitt 7), Gruppe „Rechnungen“ mit Links.
5. **Einstellungen-Dialog** auf `PropertyGrid`.
6. Doku: `docs/gui-konzept.md`, Repo-Karte in `CLAUDE.md`, `CHANGELOG.md`.

**Stand 2026-12-04:**
- Schritt 1 erledigt — `inspector_model.py`, `part_props.py`, `NetInfo.net_sheet`.
- Schritt 2 erledigt — `config_props.py` (Konfiguration, Steckerbelegung),
  `project_props.py` (Projekt, Ex-Spezifikation), `ex_interfaces.interface_sheet`/
  `interfaces_sheet`, in Plugins weitere Erzeuger, Ansicht
  in `window_assembly`. Ex-Spezifikation und Interfaces bleiben im Kern (Eingaben =
  Ex-Spuren, keine Algorithmen); ein Plugin-Haken für eigene Ablagen ist darum noch nicht
  nötig. Der Rückweg aus Abschnitt 5 ist gebaut (`edited`/`action`, Verteiler in
  `window_config`), das Formular (`property_form.py`) baut seine Zeilen schon aus `Field`.
  Tests: `tests/test_inspector.py`.
- Schritt 3 erledigt — `property_grid.py` (`PropertyGrid`, `search_text`),
  `inspector_dock.py` (`PropertiesDock`), ein Dock statt zwei; entfernt: `ConfigDock`,
  altes `PropertiesDock`, `property_form.py`, `Sheet.part`, `Field.editable`,
  `view_icons.configuration`, Menüpunkt/Knopf „Konfiguration“; `LAYOUT_VERSION` 6.
  Vorgezogen aus Schritt 4: Klick führt das offene Panel ohne Tab-Wechsel mit, nach vorn
  nur bei Doppelklick/Navigator. Nicht gebaut: „geänderte Werte fett“ (Abschnitt 6) —
  dafür fehlt im Field noch der Vergleichswert.
- Schritt 4 erledigt — Doppelklick öffnet die Rechnung nur für ihr Haupt-Bauteil;
  Abschnitt „Rechnungen“ mit Links (`part_props.calcs_group`, Aktion `calc.open`).
- Schritt 5 erledigt — `options_dialog.py` auf `PropertyGrid` (`option_field`,
  `option_groups`); Grid kann Vergleichswerte (`Field.default`: fett + „Standard“,
  `set_value`, `reset_all`). Damit ist „geänderte Werte fett“ (Abschnitt 6) im Grid da;
  die Erzeuger des Panels setzen noch keinen Vergleichswert.
- Offen: Schritt 6 (Doku `docs/gui-konzept.md`).

Schritte 1–4 gehören in **einen** Commit-Strang ohne Zwischenstand mit zwei Docks
(„Ersetzen heißt entfernen“); 5 kann getrennt folgen. Prüfung: pytest für die Erzeuger,
die Oberfläche sieht sich der Nutzer an. Der Runner ist nicht betroffen.

## 11 Entscheidungen (2026-12-04)

- Reihenfolge im Bauteil: **Bauteil** (Eigenschaften, bisher „Schaltplan“) oben, darunter
  **Konfiguration**, dann Steckerbelegung, Datenbank, Bestellschlüssel, Rechnungen.
- Darstellung: **zuklappbare Abschnitte** mit gemerktem Zustand und Suchfeld, zwei feste
  Spalten wie im Dialog „Einstellungen“ (Abschnitt 6).
- Rechnung beim Doppelklick nur öffnen, wenn das Bauteil ihr **Haupt-Bauteil** ist.
