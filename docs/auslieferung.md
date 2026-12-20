# Auslieferung: EXE bauen und weitergeben

Status: **K/P** — Bauen und Weitergeben funktionieren; Update-Mechanismus ist Plan.

CircuitXaminer geht als portables Windows-Programm an die Kollegen: ein ZIP, entpacken,
`CircuitXaminer.exe` starten. Kein Installer, kein Python auf dem Zielrechner nötig.
Einstellungen landen pro Benutzer unter `%APPDATA%\CircuitXaminer\`, Bauteil-DB und Literatur
unter `%LOCALAPPDATA%\CircuitXaminer\`, nie neben der EXE — die darf also auch auf einem
schreibgeschützten Laufwerk liegen. Die private Fassung nutzt eigene Ordner (Name aus der
Branding-Datei, `capabilities/parts/partsdb/userdirs.py`).

## Bauen

```bat
build\setup.cmd      REM einmalig: .venv + beide Teile editable installieren
build\build.cmd      REM Doppelklick genügt
```

`build.cmd` schreibt die Build-Kennung (`app/write_buildinfo.py`, die EXE kennt kein git),
baut mit PyInstaller nach `build\dist\CircuitXaminer\`, packt
`build\dist\CircuitXaminer_<CalVer>_build<N>.zip` und lässt zum Schluss
`build/rauchtest_webengine.py` laufen: Der prüft, ob QtWebEngine mit dem verschlankten
Bündel noch Formeln rendert. Ein Fehlschlag dort ist eine Warnung, kein Abbruch.

Alle technischen Details — warum die Capability-Module als lose Dateien gebündelt
werden, was aus dem Qt-Bündel fliegt, warum die Meldungen in
`build\work\circuitxaminer\warn-circuitxaminer.txt` harmlos sind — stehen im Kopf von
[`build/circuitxaminer.spec`](../build/circuitxaminer.spec). Dort nachlesen, bevor man
daran dreht.

**Größe** (Stand 2026-09-22): ~476 MB entpackt, ~199 MB als ZIP. Fast alles davon ist
QtWebEngine, das für den Formel-Dialog gebraucht wird. Bewusst **nicht** mitgeliefert:
`knowledge/datasheets`, `literature`, `reference schematics` (Nachschlagewerke, ~51 MB)
und Pillow (nur für `app/assets/build_icon.py`, ein Entwickler-Werkzeug).

**Alte ZIPs** bleiben in `build\dist\` liegen — ausgelieferte Stände lassen sich nicht
exakt nachbauen. Aufräumen macht der Entwickler selbst; `build.cmd` weist am Ende darauf
hin, wenn sich mehrere angesammelt haben.

## Weitergeben

Das ZIP über einen internen Kanal weitergeben, nicht die entpackte EXE aufs Netzlaufwerk.

## Erledigt

- **Test auf einem sauberen Rechner ohne Python/venv** (2026-09-27): läuft — und zwar
  **ohne Windows-Warnung** (kein SmartScreen-Hinweis).
- **Formel-Dialog in der verschlankten EXE** angesehen (2026-09-27): in Ordnung.

## Offen

- **Code-Signing** — derzeit nicht nötig, da keine Warnung erscheint. Falls SmartScreen
  doch anschlägt (andere Rechner, andere Richtlinien): nur ein Authenticode-Zertifikat
  auf den Herausgeber beseitigt das dauerhaft (EV sofort, OV erst über Reputation) —
  kostenpflichtig. Bis dahin: ZIP vor dem Entpacken unter
  *Eigenschaften* auf „Zulassen" setzen.
- **Update-Mechanismus** — Plan: eine `latest.json` (Version, URL, SHA-256) auf dem
  Home-Server oder als Release beim Git-Hoster; die App bietet dann „Neue Version" an.
  Eine CI-Pipeline als Build-Automat wäre optional und später.
- **Offsite-Zweitkopie des Repos** per `git bundle` auf den Home-Server (das
  Remote-Repo `origin` ist die erste Sicherung).
