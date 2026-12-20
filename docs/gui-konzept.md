# GUI-Konzept – Parametersuche & Zusammenwachsen mit BauteilAgent

Planungsdokument für den ersten GUI-Schritt. Es stammt aus der Zeit, als
**BauteilAgent** (parametrische Bauteil-Datenbank + Such-Engine) und
**CircuitXaminer** (Schaltplan-Verständnis, Factsheets, Checker) noch zwei Repos
waren; heute ist die Bauteil-DB `capabilities/parts/` und die Oberfläche liegt in
`app/`. Vollständige Produktvision: [`vision.md`](vision.md).

## 1. Ausgangslage

- CircuitXaminer ist auf **PySide6/Qt** festgelegt (Schaltplan-Viewer via
  `QGraphicsView`, andockbare `QDockWidget`-Panels, Export via `QSvgGenerator`).
  Das ist die zentrale interaktive Shell.
- BauteilAgent besitzt eine wachsende SQLite-Datenbank (`parts` / `part_params`),
  ein vererbendes Schema (`schema/fields/`, `schema/category_schemas/`) und eine
  Query-Engine mit Feldauflösung, Einheitenumrechnung und Filterlogik.
- Die Vision sieht die Verschmelzung bereits vor: **Phase 2** erweitert das
  bestehende BT-Parameter-DB-Schema (keine Parallelstruktur), **Phase 3** macht
  Bauteilvorschläge durch „Abgleich gegen verfügbare Lib-Bauteile" – also durch
  genau diese Such-Engine.

## 2. Technologieentscheidung: Qt, mit headless Kern

Für eine reine Parametersuche wäre Web bequemer. Ausschlaggebend ist aber das
**Zusammenwachsen**: Die Suche ist kein Selbstzweck, sondern wird in Phase 3 aus
einem Schaltplanblock heraus aufgerufen („an diesem DC/DC fehlt die Spule → zeig
passende aus der Lib"). Das lebt in der Qt-Shell, in der der Schaltplan bereits
liegt. Zwei Technologien würden genau die Naht zerschneiden, die die Vision
zusammenführen will.

**Entscheidung: PySide6/Qt** für die interaktive Suche.

**Bedingung (wichtigste Architekturregel): Die Such-Logik bleibt headless** – als
reine Python-Bibliothek in BauteilAgent, ohne jede Qt-Abhängigkeit. Die Qt-GUI
ist nur eine dünne Sicht darauf. Damit bleibt ein späteres Web-Frontend (für
Team-/Remote-Zugriff) möglich, ohne die Kernlogik neu zu schreiben.

## 3. Repo-Grenze und Kopplung

Beide Repos bleiben **getrennt** (zwei eigenständige Arbeitskontexte). BauteilAgent
läuft weiterhin **eigenständig** (schnell etwas suchen). Kopplung:

- **Code-Sharing per Editable-Install:** CircuitXaminer installiert BauteilAgent
  in sein `.venv` mit `pip install -e ../BauteilAgent`. Editable importiert direkt
  aus dem Quellordner → jede Änderung an der Such-Engine ist **sofort** in
  CircuitXaminer live, ohne Rebuild, ohne Versionsnummer, ohne Kopie. Schema-
  Dateien und DB liegen im Quellordner und werden dadurch automatisch mitgenutzt.
  Voraussetzung: beide Ordner liegen nebeneinander unter `C:\Projekte\`.
- **Die Datenbank ist vollständig in BauteilAgent gekapselt.** CircuitXaminer
  greift **nie** direkt per `sqlite3` auf `parts.db` zu, sondern ausschließlich
  über die `partsdb`-API. DB-Pfad, Schema-Auflösung und Filterlogik bleiben damit
  auf einer Seite; CircuitXaminer erbt automatisch jede Verbesserung an den
  Filterfunktionen.
- **Die öffentliche `partsdb`-API ist der Vertrag** zwischen beiden Repos.
  Änderungen an ihren Signaturen sind bewusste, abgestimmte Schritte; alles
  dahinter (Schema, Anreicherung, DB-Struktur) ist frei veränderbar.

```
C:\Projekte\
├── BauteilAgent\          # eigenständig lauffähig
│   ├── partsdb\           # headless Kern + öffentliche API  (Vertrag)
│   ├── partsdb_gui\       # optionales Qt-Suchwidget  ([gui]-Extra)
│   ├── schema\  db\
│   └── pyproject.toml     # macht partsdb pip-installierbar (+ [gui]-Extra)
└── CircuitXaminer\
    └── .venv\             # pip install -e ..\BauteilAgent[gui]
                           # importiert partsdb, dockt partsdb_gui-Widget an
```

## 4. Öffentliche API (der Vertrag)

Headless, Qt-frei, in `partsdb/__init__.py`. Dieselben Funktionen bedienen die
Qt-GUI, ein späteres Web-Frontend **und** den Agenten (Phase-3-Vorschläge).

```python
def list_categories() -> list[str]:
    """Alle verfügbaren Gruppen (dcdc_converter, ldo, diode, ...)."""

def get_schema(category: str) -> dict:
    """Aufgelöstes Schema einer Gruppe: Felder mit Typ, Einheit, Enum,
    Beschreibung, required. Basis für den dynamischen Aufbau des Filterpanels."""

def facets(category: str, where: list[str] | None = None,
           any_of: dict[str, list] | None = None) -> dict:
    """Wertebereiche je Feld für die Filter-Bedienelemente – DigiKeys linke
    Spalte. Optional bereits gefiltert (Facetten aktualisieren sich mit);
    'where'/'any_of' wie in query(). Rückgabe je Feld:
      numerisch: {"kind":"number","min":..,"max":..,"unit":"V","count":N}
      enum/str : {"kind":"enum","unit":..,"values":[["buck",12],["boost",5],...]}
      boolean  : {"kind":"boolean","values":[[true,n],[false,m]]}
    """

def query(category: str | None = None, type: str | None = None,
          where: list[str] | None = None, package: str | None = None,
          manufacturer: str | None = None, any_of: dict[str, list] | None = None,
          sort: str | None = None, desc: bool = False,
          limit: int | None = None) -> list[dict]:
    """Parametrische Suche. 'where' wie in der CLI: 'supply_voltage_max>=24',
    'topology=buck', 'protocol~rs485' (alle mit UND verknüpft). 'any_of' erlaubt
    Mehrfachauswahl je Feld (ODER innerhalb, UND zwischen Feldern):
    {"topology": ["buck","boost"]}. Liefert flache Dicts (Spalten + params)."""
```

`query`/`get_schema` existieren im Kern bereits (CLI); **neu** ist `facets()` und
die Extraktion der reinen Bibliotheksfunktionen aus dem CLI-Code. Der Parameter
`any_of` kam mit Stufe 3 hinzu (Enum-Mehrfachauswahl im Filterpanel).

## 5. Die Such-GUI (DigiKey-artig)

Kernidee: Die DB weiß bereits alles für eine DigiKey-Oberfläche – Felder tragen
Typ, Einheit, Enum-Werte. `facets()` liefert daraus pro Zahlenfeld min/max (für
Slidergrenzen) und pro Enum-Feld die Werte mit Trefferzahl (für Checkboxen).

**Layout (Qt):**
- **Links, `QDockWidget` = Filterpanel.** Oben Kategorie-Auswahl; darunter wird
  das Panel **dynamisch aus dem Schema erzeugt**:
  - Zahlenfeld → Dual-Range-Slider (`superqt.QLabeledRangeSlider`, MIT-Lizenz,
    leichtgewichtig), Grenzen aus `facets()`, mit Einheitenbeschriftung.
    **Log-Skala** für Felder über viele Dekaden (Spannung, Strom, Widerstand).
  - Enum-Feld → Checkbox-Liste mit Trefferzahl je Wert.
  - String-Feld (`protection_features`, `control_features`) → Volltext-Filter
    (`~`-Operator).
  - Pro Filter ein Schalter **„nur mit Angabe"** – sonst verschwinden Bauteile
    ohne diesen Wert stillschweigend (die Filtersemantik ist: fehlender Wert
    fällt aus der Treffermenge; das muss sichtbar bleiben).
- **Mitte, `QTableView`** über `QSortFilterProxyModel` = Ergebnisliste; Spalten
  aus den aktiven Filtern, live sortierbar.
- **Live-Aktualisierung** bei jeder Slider-Bewegung. Bei aktuell einigen hundert
  Teilen trivial; per SQL + Index auch bei Tausenden schnell.

## 6. Stufenplan

Jede Stufe ist einzeln lauffähig und liefert Wert.

**Stand (09.08.2026): Stufen 1–4 erledigt**, Stufe 5 teilweise (best-effort
Vorbefüllung). BauteilAgent ist per Editable-Install in CircuitXaminers `.venv`
eingebunden und als `QDockWidget` angedockt.

1. ✅ **Such-Kern headless** (BauteilAgent). Query aus der CLI zu Bibliotheks-
   funktionen refaktorieren, `facets()` ergänzen, `pyproject.toml` anlegen
   (`partsdb` installierbar, `[gui]`-Extra mit PySide6 + superqt). Rein testbar,
   unabhängig von der Technologiewahl, sofort vom Agenten nutzbar. **Zuerst.**
   → Öffentliche API in `partsdb/__init__.py` (`list_categories`, `get_schema`,
   `facets`, `query`).
2. ✅ **Minimales Qt-Suchfenster** (BauteilAgent, `partsdb_gui`). Kategorie-Dropdown
   + `QTableView` + wenige Filter. Beweist den Stack, macht BauteilAgent
   eigenständig grafisch durchsuchbar.
   → Start: `partsdb-gui` bzw. `python -m partsdb_gui`. Zusätzlich: sortierbare
   Tabelle (fehlende Werte immer unten), Datenblatt/DigiKey-Seite per
   Doppelklick bzw. Rechtsklick.
3. ✅ **Dynamisches Filterpanel** aus dem Schema (Slider/Checkboxen/Volltext),
   Live-Ergebnisse, „nur mit Angabe"-Schalter, Log-Skala.
   → Filterpanel als linkes `QDockWidget`; Enum-Trefferzahlen aktualisieren sich
   faceted (eigenes Feld ausgenommen). **Vertragserweiterung:** `query()` und
   `facets()` haben einen neuen Parameter `any_of` (`{feld: [werte]}`, ODER
   innerhalb / UND zwischen Feldern) für die Enum-Mehrfachauswahl —
   rückwärtskompatibel (Default `None`).
4. ✅ **Einhängen in die CircuitXaminer-Shell** – `partsdb_gui.SearchWindow` als
   `QDockWidget` rechts im Viewer (per Editable-Install `pip install -e
   ..\BauteilAgent[gui]`). Startet verborgen; **Doppelklick** auf ein Bauteil
   holt es hervor. **Rechtsklick** auf die Klickbox → Kontextmenü Datenblatt /
   DigiKey-Produktseite / „in BauteilAgent suchen" (dünn im Viewer via
   `QDesktopServices`, keine BauteilAgent-Änderung). Ansteuerung nur über die
   öffentlichen Widgets (`category_box`/`filter_edit`/`search_btn`). Neue
   CircuitXaminer-Module: `app/partmap.py` (Identität), `app/parts_dock.py`.
5. **Rückrichtung / Naht geschlossen** *(teilweise)*. Doppelklick befüllt Gruppe
   + MPN **best-effort** vor (`partmap.resolve_part`: MPN-Match, sonst Kategorie;
   Haupt-ICs ohne DB-Zeile → nur Gruppe/leer). OFFEN: exakte Identität via
   Factsheet-MPN-Kopplung auf `parts.mpn` (Phase 2) + Constraints-Vorbefüllung
   aus dem Block/Checker für den Phase-3-Vorschlag (dieselbe `query()`).

## 6a. Code-Aufbau des Hauptfensters

Das Hauptfenster ist nach Themen in Module geteilt (Stand 2026-10-05). Reine Logik ohne
Qt ist eigenständig und unter `tests/` getestet, die Qt-Teile sind Mixins von
`viewer.MainWindow`:

| Modul | Inhalt |
|---|---|
| `app/viewer.py` | `MainWindow`: Docks, Menüs, Blattwechsel (`_goto` — einziger Weg, gezeigtes Blatt = `self.sheet`), Auswahl, Sprünge; Programmstart |
| `app/schematic_view.py` | Zeichenfläche `SchematicView` + Klickboxen (Bauteil, Fähnchen), Zoom, Markierung |
| `app/sheet_index.py` | ohne Qt: Blattliste, RefDes/Pin/Fähnchen → Blatt, `locate(finding)` → Sprungziel |
| `app/net_info.py` | ohne Qt: Netzwissen aus dem Modell (Tooltip, Eigenschaften) |
| `app/window_project.py` | Mixin: Ampel/Datenstand, Prüflauf, Projektverwaltung, Berichte, Hilfe |
| `app/window_config.py` | Mixin: Design-Intent (Modi, analoge Parameter, Projekt-/Ex-Konfiguration) |
| `app/window_ex.py` | Mixin: Ex-Interfaces, Ex-BOM |
| `app/window_documents.py` + `app/pdf_panel.py` | Mixin + Betrachter: Projekt-Dokumente (Navigator „Dokumente“, eine PDF-Seite in der zentralen Fläche, *Im Original zeigen*, Mitlaufen) und Datenblätter an der Fundstelle (`show_source`: „Quelle öffnen“ aus Dock „Factsheet“, Befundliste, Rechnung; Stelle markiert, fehlende PDF auf Rückfrage geladen) |

Die Blattauswahl ist ausschließlich der Navigator. Bis 2026-10-05 lebte daneben ein
verstecktes Blatt-Dropdown als Zustandsspeicher weiter (Rest aus der Einführung des
Navigators, 2026-09-10) — er ist entfernt.

## 7. Abgrenzung / bewusst offen

- **Web-Frontend** ist nicht ausgeschlossen, nur zurückgestellt: Der headless
  Kern (Stufe 1) hält es ohne Neuentwicklung offen (FastAPI über dieselbe API),
  falls Team-/Remote-Zugriff nötig wird.
- **Schema-Autorität bleibt bei BauteilAgent.** Neue Gruppen/Felder entstehen dort
  und stehen CircuitXaminer über den Editable-Install automatisch zur Verfügung.
- **Factsheet-Kopplung** (Phase 2, Design-Wissensschicht auf derselben MPN wie
  `parts.mpn`) ist ein eigener Schritt und nicht Teil dieses GUI-Konzepts.
