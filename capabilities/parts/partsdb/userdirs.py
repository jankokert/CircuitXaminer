"""
userdirs.py - Die Benutzerordner der App: EINE Stelle für den Ordnernamen.

Zwei Orte je Benutzer (Windows-Konvention):
- roaming(): %APPDATA%\\<Ordner> — kleine Einstellungen, die einem Benutzer folgen
  (settings.json, Zugangsdaten, Preis-Zwischenspeicher, Messgeräte-Inventar, Log);
- local():   %LOCALAPPDATA%\\<Ordner> — große oder neu erzeugbare Daten, die am Rechner
  bleiben (Bauteil-DB, Literatur-Bibliothek).

Der Ordnername trennt die Fassungen: die öffentliche heißt „CircuitXaminer“, die private
nennt ihren eigenen in der Branding-Datei (app/assets/branding/branding.json, Schlüssel
`user_dir`). So sieht die öffentliche Fassung auf einem Rechner mit beiden Fassungen nie
Einstellungen, Zugangsdaten oder Bauteil-DB der privaten.

Einmaliger Umzug: Nennt das Branding einen eigenen Ordner, den es noch nicht gibt, wird
der bisherige gemeinsame Ordner „CircuitXaminer“ beim ersten Zugriff dorthin umbenannt
(je Ort). Gelingt das nicht (Dateien geöffnet), wird kopiert und gemeldet.

Liegt bei partsdb, weil alle Capabilities (Bauteile, Preise, Literatur, Messgeräte) und die
App sie brauchen und partsdb auch eigenständig läuft; hier nichts Schweres importieren.
"""
import json
import os
import shutil
from pathlib import Path

APP_NAME = "CircuitXaminer"
# partsdb -> parts -> capabilities -> Repo- bzw. Bundle-Wurzel
_ROOT = Path(__file__).resolve().parents[3]
BRANDING = _ROOT / "app" / "assets" / "branding" / "branding.json"

_migrated: set = set()


def folder_name() -> str:
    """Ordnername dieser Fassung: aus der Branding-Datei, sonst „CircuitXaminer“."""
    try:
        name = json.loads(BRANDING.read_text(encoding="utf-8")).get("user_dir")
    except (OSError, ValueError):
        name = None
    return name or APP_NAME


def _base(var: str) -> Path:
    return Path(os.environ.get(var) or os.path.expanduser("~"))


def _adopt(base: Path, name: str) -> None:
    """Bisherigen gemeinsamen Ordner einmal in den eigenen Ordner der Fassung umziehen."""
    key = (str(base), name)
    if name == APP_NAME or key in _migrated:
        return
    _migrated.add(key)
    old, new = base / APP_NAME, base / name
    if new.exists() or not old.is_dir():
        return
    try:
        old.rename(new)
        print(f"Benutzerordner umgezogen: {old} -> {new}")
    except OSError:
        shutil.copytree(old, new)
        print(f"Benutzerordner kopiert: {old} -> {new} (Umbenennen ging nicht, Dateien "
              f"geöffnet?) — den alten Ordner bitte von Hand löschen.")


def _dir(var: str, create: bool) -> Path:
    base, name = _base(var), folder_name()
    _adopt(base, name)
    d = base / name
    if create:
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    return d


def roaming(create: bool = True) -> Path:
    """%APPDATA%\\<Ordner dieser Fassung> (angelegt)."""
    return _dir("APPDATA", create)


def local(create: bool = True) -> Path:
    """%LOCALAPPDATA%\\<Ordner dieser Fassung> (angelegt)."""
    return _dir("LOCALAPPDATA", create)
