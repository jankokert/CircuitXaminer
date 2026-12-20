"""
check_paths.py - Wo die Prüf-Capability ihr Wissen und ihre Nachbarn findet: EINE Stelle.

Gegenstück zu app/paths.py, aber ohne app/: die Checker laufen auch einzeln
(`python capabilities/checks/<checker>.py …`). Der Import legt
capabilities/schematic auf den Suchpfad (potentials, refsort, netname_volt …), dazu
capabilities/calc (Rechen-Engine, E-Reihen);
`KNOWLEDGE` ist die globale Wissensbasis. Kein Checker rechnet selbst über `__file__`.

Wurzel: capabilities/checks/../.. — im Entwicklungsbaum die Repo-Wurzel, in der
eingefrorenen EXE das entpackte Bundle (gleiches Layout).
"""
import os
import sys

CHECKS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(CHECKS))
SCHEMATIC = os.path.join(REPO, "capabilities", "schematic")
CALC = os.path.join(REPO, "capabilities", "calc")
KNOWLEDGE = os.path.join(REPO, "knowledge")

for _p in (SCHEMATIC, CALC):
    if _p not in sys.path:
        sys.path.append(_p)
