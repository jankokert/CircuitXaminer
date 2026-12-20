"""
yamlio.py - YAML-Dateien schnell und einmal lesen: EINE Stelle für Factsheets,
Projektdatei, Formeln, Herstellerwissen.

Zwei Hebel, gemessen 2026-10-20 (Board A, Neu-Check mit Cache): von 12,5 s gingen
8,7 s ins YAML-Parsen — die elf Factsheets wurden je Lauf ~140-mal neu gelesen, und das
mit dem reinen Python-Parser.

- libyaml (`CSafeLoader`, ~6x schneller), sonst der reine Python-Parser — gleiches
  Ergebnis (`safe_load`-Semantik).
- Cache je Datei, Schlüssel (Pfad, mtime, Größe): eine geänderte Datei wird beim
  nächsten Zugriff neu gelesen, eine unveränderte nie. Der Aufrufer bekommt eine
  Kopie — er darf das Ergebnis verändern, ohne den Cache zu verderben.
"""
import copy
import os

import yaml

_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_CACHE = {}                    # Pfad -> ((mtime_ns, size), Daten)


def loads(text):
    """YAML-Text parsen (wie `yaml.safe_load`, aber über libyaml)."""
    return yaml.load(text, Loader=_LOADER)


def load(path):
    """YAML-Datei lesen (wie `yaml.safe_load(open(path))`), gecacht über mtime+Größe.
    Leere Datei -> None. Fehlt die Datei oder ist sie defekt, fliegt die Ausnahme
    (OSError bzw. yaml.YAMLError) wie beim direkten Lesen."""
    key = os.path.abspath(path)
    st = os.stat(key)
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _CACHE.get(key)
    if hit is None or hit[0] != stamp:
        with open(key, encoding="utf-8") as fh:
            hit = (stamp, yaml.load(fh, Loader=_LOADER))
        _CACHE[key] = hit
    return copy.deepcopy(hit[1])
