"""
project_file.py - Name und Dateityp der Projektdatei an EINER Stelle.

Die Projektdatei heißt `project.cix` und liegt im `xaminer/`-Ordner (= Projekt-Wurzel).
Inhalt ist weiterhin YAML — die eigene Endung existiert nur, damit Windows das Projekt
dem Programm zuordnen kann: Doppelklick auf die `.cix` öffnet CircuitXaminer mit genau
diesem Projekt (Registrierung: `app/register_filetype.py`).

Die frühere `project.yaml` wird **nicht** mehr gelesen (bewusster Schnitt, damit es nur
EINEN gültigen Zustand gibt). Bestehende Projekte werden einmal von Hand umbenannt; der
Inhalt bleibt unverändert. Die Liste der zuletzt geöffneten Projekte in
`%APPDATA%\\CircuitXaminer\\settings.json` merkt sich ORDNER, nicht Dateinamen, und
übersteht die Umbenennung deshalb ohne Zutun.

Alles, was den Namen oder die Endung braucht, importiert hier — kein zweiter Ort mit
`"project.yaml"` im Code.
"""
import json
import os

PROJECT_FILE = "project.cix"          # Dateiname im xaminer-Ordner
EXT = ".cix"                          # Endung (Kleinschreibung, für Vergleiche)
PROGID = "CircuitXaminer.Project"     # Windows-ProgID der Dateityp-Registrierung
TYPE_NAME = "CircuitXaminer-Projekt"  # Anzeigename im Explorer

# Projekt-Innenstruktur (der xaminer-Ordner = Projekt-Wurzel). Alle folgenden
# Unterordner sind GENERIERT (Runner-Ausgabe); die Inputs (EDIF/BOM/IOC) liegen
# außerhalb und werden nur über project.cix (inputs:) referenziert.
IMPORT_L1 = "import_L1"    # generierte L1-Dumps je Blatt
IMPORT_L2 = "import_L2"    # generierter L2-Graph (Block-Nachbarschaft + galvanische Domänen)
RENDERINGS = "renderings"  # generierte SVG je Blatt (+ PNG bei WRITE_PNG)
REPORTS = "reports"        # generierte Checker-Reports
BUILD_STAMP = ".build.json"  # Input-Pfade + mtime/size vom letzten Lauf (Regen-Entscheidung)


def manifest_path(xaminer_dir):
    """Pfad der Projektdatei in einem xaminer-Ordner (ohne Existenzprüfung)."""
    return os.path.join(xaminer_dir, PROJECT_FILE)


def is_ex(manifest):
    """Ex-Projekt? Genau dann, wenn die Projektdatei einen Block `intrinsic_safety:`
    trägt (der Projekt-Assistent legt ihn nur bei „Ex-relevant“ an). Ohne ihn ruhen alle
    Ex-Funktionen: Ex-Analyse, ExBD/Blocksicht, Ex-Kennzeichnung, Ex-BOM-Abfragen und
    der Ex-Navigator. EINE Stelle für diese Entscheidung — Runner, Prüfschritte und App
    fragen hier."""
    return bool((manifest or {}).get("intrinsic_safety"))


def has_project(xaminer_dir):
    """Liegt in diesem Ordner eine Projektdatei?"""
    return os.path.isfile(manifest_path(xaminer_dir))


def is_project_file(path):
    """Zeigt der Pfad auf eine Projektdatei (Endung .cix)?"""
    return bool(path) and os.path.splitext(str(path))[1].lower() == EXT


def load_sheets(xaminer_dir):
    """Blatt-L1 des letzten Imports: {Blatt-Label: L1} — nur die Schaltplanblätter laut
    Blatt-Index des Build-Stempels (nicht die ExBD-/Sicht-Dumps im selben Ordner)."""
    try:
        with open(os.path.join(xaminer_dir, BUILD_STAMP), encoding="utf-8") as fh:
            index = json.load(fh).get("sheets") or []
    except (OSError, ValueError):
        return {}
    out = {}
    for e in index:
        try:
            with open(os.path.join(xaminer_dir, IMPORT_L1, e["base"] + "_L1.json"),
                      encoding="utf-8") as fh:
                out[e["label"]] = json.load(fh)
        except (OSError, ValueError, KeyError):
            continue
    return out
