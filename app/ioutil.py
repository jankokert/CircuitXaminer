"""ioutil.py - kleine, fehlertolerante I/O-Helfer für die Shell.

Vereinheitlicht das wiederkehrende „JSON einlesen, bei Fehler/fehlender Datei mit
einem Default weiterarbeiten" - inkl. sauberem Schließen des Datei-Handles (`with`).
"""
import json


def read_json(path, default=None):
    """JSON aus `path` lesen; bei fehlender/kaputter Datei -> `default`."""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default
