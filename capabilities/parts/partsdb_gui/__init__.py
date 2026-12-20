"""partsdb_gui - dünne Qt-Suchoberfläche über der headless partsdb-API.

Optionales GUI-Paket von BauteilAgent (Stufe 2 des GUI-Konzepts). Enthält
KEINE Suchlogik und KEINEN Datenbankzugriff - alles läuft über ``partsdb``.
Dasselbe Widget wird später als QDockWidget in die CircuitXaminer-Shell
eingehängt (Stufe 4).

Start eigenständig:  python -m partsdb_gui
"""
