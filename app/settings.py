"""
settings.py - Benutzer-Einstellungen in settings.json im Benutzerordner dieser Fassung
(%APPDATA%\\<Ordner>, partsdb.userdirs).

Pro Benutzer, überlebt Updates, liegt NIE neben der EXE (die kann auf einem
Netzlaufwerk/Read-only liegen). Was die App sich merkt, steht vollständig in `KEYS`;
zugegriffen wird nur über `get`/`put`/`update` (bzw. die Helfer unten), nie über ein
eigenes load-ändern-save. Alle Lese-/Schreibzugriffe sind fehlertolerant - fehlt oder
blockiert die Datei, verhält sich die App wie beim ersten Start.

Drei Ablagen, nicht verwechseln: **settings.json** = Zustand der Oberfläche je Benutzer
(hier) · **Compile-Schalter** = Verhalten, Standard im Code, Abweichung unter `options`
(app/options.py) · **project.cix** = alles, was zum Projekt gehört (Design-Intent,
Eingaben), versioniert mit dem Projekt.
"""
import os
import json
import base64

from partsdb import userdirs
from project_file import has_project, manifest_path

MAX_RECENT = 10


def _path():
    """settings.json im Benutzerordner dieser Fassung (partsdb.userdirs.roaming)."""
    return str(userdirs.roaming() / "settings.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save(data):
    """Atomar schreiben (Temp-Datei + os.replace): liest ein zweiter Prozess (Runner,
    zweites Fenster) die Datei mitten im Schreiben, sähe er sonst eine halbe Datei,
    `load` gäbe {} zurück — und sein nächstes `save` löschte alle übrigen Schlüssel
    (so verschwand z.B. die gemerkte Bauteil-Einfärbung)."""
    path = _path()
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


# Alle Schlüssel der settings.json mit Eigentümer und Bedeutung — EINE Liste, damit man
# sieht, was die App sich merkt (tests/test_settings_keys.py prüft, dass jeder benutzte
# Schlüssel hier oder in `settings_keys` eines Plugins steht). Projektbezogenes steht als {xaminer-Ordner: …} unter dem Schlüssel.
KEYS = {
    # --- App und Fenster (dieses Modul, theme) ---
    "recent": "zuletzt geöffnete Projekte (xaminer-Ordner, neueste zuerst)",
    "layout": "Fenster-Aufteilung des Hauptfensters (Qt-Geometrie/-Zustand, Version)",
    "assembly_window": "Bestückungsplan im eigenen Fenster gewünscht (Vorgabe ja; nur „In die Hauptansicht zurückholen“ schaltet ab), Lage",
    "dark_mode": "helles/dunkles Design (theme.py)",
    "options": "vom Standard abweichende Compile-Schalter (options.py, Intern ▸ Einstellungen)",
    "library_dir": "Ort der Literatur-Bibliothek; leer = Standardort (doclibrary)",
    # --- Schaltplan-Fenster (viewer, Docks) ---
    "last_sheet": "zuletzt gezeigtes Blatt je Projekt (viewer)",
    "part_tint": "Bauteile einfärben: Abdeckung, Befunde, Glow (viewer)",
    "overlays": "Sichtbarkeit je Overlay-Ebene (viewer, Plugin-Ebenen)",
    "findings_dock": "Gruppierung der Befundliste (findings_dock)",
    "inspector_collapsed": "zugeklappte Abschnitte im Eigenschaften-Panel (property_grid)",
    "calc_closed_sections": "eingeklappte Abschnitte im Dock Rechnung (calc_dock)",
    # --- Bestückungsplan ---
    "assembly_view": "Bestückungsplan: Hervorhebung, Lagen, Pins, Netze, Ebenen der Plugins, Drehung je Projekt",
    "assembly_start": "Plan beim Schließen gezeigt, Betriebsart der Seitenleiste",
}


def get(key, default=None):
    """Wert eines Schlüssels (KEYS); `default`, wenn er fehlt oder den Typ des Standards
    nicht hat (eine von Hand verdorbene Datei bricht so keine Ansicht)."""
    val = load().get(key)
    if val is None or (default is not None and not isinstance(val, type(default))):
        return default
    return val


def put(key, value):
    """Einen Schlüssel setzen (None = entfernen) — lesen, ändern, atomar schreiben."""
    data = load()
    if value is None:
        if data.pop(key, None) is None:
            return
    else:
        data[key] = value
    save(data)


def update(key, **fields):
    """Felder eines Abschnitts (dict) ändern, die übrigen bleiben."""
    put(key, {**get(key, {}), **fields})


def load_options():
    """Vom Standard abweichende Compile-Schalter {key: Wert} (app/options.py)."""
    return get("options", {})


def save_options(values):
    """Abweichungen der Compile-Schalter speichern (leer = alles Standard)."""
    put("options", dict(values) if values else None)


def recent_projects():
    """Zuletzt geöffnete xaminer-Ordner, nur noch existierende (neueste zuerst)."""
    out = []
    for p in get("recent", []):
        if isinstance(p, str) and has_project(p):
            out.append(p)
    return out


def recent_label(xaminer_dir):
    """Anzeigename eines Projekts in „Zuletzt geöffnet“: Dateiname der Schaltplan-Quelle
    (`inputs.schematic`, z.B. Board B.sch) — der Ordnername ist meist bei allen
    gleich (10_ECAD). Ohne lesbare Quelle der Name des Elternordners."""
    try:
        import project_yaml
        sch = (project_yaml.read(manifest_path(xaminer_dir)).get("inputs") or {}).get("schematic")
    except Exception:
        sch = None
    if sch:
        return os.path.basename(str(sch).replace("\\", "/"))
    return os.path.basename(os.path.dirname(os.path.normpath(xaminer_dir))) or xaminer_dir


def last_project():
    r = recent_projects()
    return r[0] if r else None


def library_dir():
    """Ort der Literatur-Bibliothek (PDFs) oder None = Standardort von doclibrary."""
    p = get("library_dir")
    return p if isinstance(p, str) and p.strip() else None


def load_layout(version):
    """Gespeicherte Fenster-Aufteilung: (geometry, state) als bytes, oder (None, None),
    wenn keine da ist oder sie zu einer anderen Layout-Version gehört (dann gilt der
    Standard aus dem Code)."""
    lay = get("layout")
    if not isinstance(lay, dict) or lay.get("version") != version:
        return None, None
    try:
        return (base64.b64decode(lay.get("geometry") or ""),
                base64.b64decode(lay.get("state") or ""))
    except (ValueError, TypeError):
        return None, None


def save_layout(version, geometry, state):
    """Fenster-Aufteilung merken (Qt-Blobs aus saveGeometry/saveState, base64)."""
    put("layout", {"version": version,
                   "geometry": base64.b64encode(bytes(geometry)).decode("ascii"),
                   "state": base64.b64encode(bytes(state)).decode("ascii")})


def clear_layout():
    """Gespeicherte Aufteilung verwerfen (Ansicht -> Layout zurücksetzen)."""
    put("layout", None)


def load_assembly_window():
    """Fenster des Bestückungsplans: (im eigenen Fenster gewünscht, geometry als bytes oder
    None). Ohne Eintrag: eigenes Fenster (Vorgabe)."""
    win = get("assembly_window")
    if not isinstance(win, dict):
        return True, None
    try:
        geometry = base64.b64decode(win.get("geometry") or "") or None
    except (ValueError, TypeError):
        geometry = None
    return bool(win.get("floating", True)), geometry


def save_assembly_window(floating, geometry):
    """Lage, Bildschirm und Wunsch „eigenes Fenster“ des Plans merken."""
    put("assembly_window", {"floating": bool(floating),
                            "geometry": base64.b64encode(bytes(geometry)).decode("ascii")})


def clear_assembly_window():
    put("assembly_window", None)


def push_recent(xaminer_dir):
    """Projekt an die Spitze der Recent-Liste setzen (Duplikate entfernt, gekappt)."""
    xaminer_dir = os.path.abspath(xaminer_dir)
    rec = [p for p in get("recent", [])
           if isinstance(p, str) and os.path.abspath(p) != xaminer_dir]
    put("recent", [xaminer_dir] + rec[:MAX_RECENT - 1])


def remove_recent(xaminer_dir):
    """Projekt aus der Recent-Liste nehmen (Startseite: „Aus der Liste entfernen“)."""
    xaminer_dir = os.path.abspath(xaminer_dir)
    put("recent", [p for p in get("recent", [])
                   if isinstance(p, str) and os.path.abspath(p) != xaminer_dir])
