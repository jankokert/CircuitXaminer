"""Einstiegspunkt der Qt-Suchoberfläche.

Start:  python -m partsdb_gui        (oder das Skript ``partsdb-gui``)

Hält die Qt-Abhängigkeit strikt hier und in den Widget-Modulen. Der Such-Kern
in ``partsdb`` bleibt Qt-frei - diese GUI ist nur eine dünne Sicht darauf.
"""
from __future__ import annotations

import sys


def main() -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        sys.stderr.write(
            "PySide6 ist nicht installiert. Die GUI benötigt das [gui]-Extra:\n"
            "  pip install -e .[gui]\n"
        )
        return 1

    from partsdb_gui.search_window import SearchWindow

    app = QApplication(sys.argv)
    from PySide6.QtCore import QTranslator, QLibraryInfo   # Ja/Nein statt Yes/No
    tr = QTranslator(app)
    if tr.load("qtbase_de", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(tr)
    window = SearchWindow()
    # Das Filter-Panel schaltet ein Toolbar-Button im Fenster selbst (kein Menü mehr).
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
