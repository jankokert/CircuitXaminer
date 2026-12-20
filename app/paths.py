"""
paths.py - Wo die App liegt und wo sie ihre Module sucht: EINE Stelle für app/.

Die Module von CircuitXaminer werden flach importiert (`import pin_circuit_check`,
`import potentials`, `import partsdb`): neben app/ müssen dafür capabilities/checks,
capabilities/calc, capabilities/schematic, capabilities/literature, capabilities/bom,
capabilities/pricing, capabilities/layout
und capabilities/parts
auf dem Suchpfad liegen.

    import paths        # erster App-Import eines Einstiegsskripts: setzt die Suchpfade

Plugins (app/plugins.py) liegen je als Ordner unter plugins/; jeder vorhandene
Plugin-Ordner kommt flach mit auf den Suchpfad (`plugin_dirs`).

Der Import selbst richtet die Pfade ein (idempotent). Danach sind `paths.REPO`,
`paths.KNOWLEDGE` und `paths.FACTSHEETS` die einzigen Wurzeln, aus denen die App
Pfade baut — kein Modul in app/ rechnet mehr selbst über `__file__` oder
`sys._MEIPASS`.

Wurzel: im Entwicklungsbaum die Repo-Wurzel (app/..), in der eingefrorenen EXE das
von PyInstaller entpackte Bundle (sys._MEIPASS) — dort liegen knowledge/,
capabilities/ und app/ im selben Layout.

Die Capabilities selbst kennen app/ nicht und setzen für ihren Einzelbetrieb
(`python capabilities/checks/<checker>.py …`) weiterhin ihre eigenen Pfade.
"""
import os
import sys

REPO = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(REPO, "app")
KNOWLEDGE = os.path.join(REPO, "knowledge")              # global, projektübergreifend
FACTSHEETS = os.path.join(KNOWLEDGE, "factsheets")
PLUGINS = os.path.join(REPO, "plugins")                  # Erweiterungen (app/plugins.py)


def plugin_dirs():
    """Ordner der vorhandenen Plugins: je Unterordner von plugins/ mit `<name>_plugin.py`.
    Fehlt plugins/ (öffentliche Fassung ohne Erweiterungen), ist die Liste leer."""
    if not os.path.isdir(PLUGINS):
        return []
    return [d for d in (os.path.join(PLUGINS, n) for n in sorted(os.listdir(PLUGINS)))
            if os.path.isfile(os.path.join(d, os.path.basename(d) + "_plugin.py"))]

# Suchpfade für die flachen Importe, in Nachschlage-Reihenfolge.
SEARCH = (APP,
          os.path.join(REPO, "capabilities", "schematic"),   # Import, Netzmodell, Potentiale
          os.path.join(REPO, "capabilities", "checks"),      # Checker + checklib/findings
          os.path.join(REPO, "capabilities", "calc"),        # Rechnungen (Engine + Vorlagen)
          os.path.join(REPO, "capabilities", "literature"),  # Literatur-Katalog + Bibliothek
          os.path.join(REPO, "capabilities", "bom"),         # Stückliste (Zeilen + Excel)
          os.path.join(REPO, "capabilities", "pricing"),     # Lieferantenpreise (Kalkulation)
          os.path.join(REPO, "capabilities", "layout"),      # Layout/Bestückungsplan (.pcb, .PcbDoc)
          os.path.join(REPO, "capabilities", "parts"),       # partsdb, partsdb_gui
          *plugin_dirs())                                    # je Plugin sein Ordner (flach)


def setup():
    """Suchpfade einrichten (mehrfacher Aufruf schadet nicht)."""
    for p in reversed(SEARCH):
        if p not in sys.path:
            sys.path.insert(0, p)


setup()
