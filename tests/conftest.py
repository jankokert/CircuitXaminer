"""
conftest.py - gemeinsamer Rahmen der Unit-Tests.

Die Module von CircuitXaminer werden flach importiert (wie im Runner): checks,
schematic und app liegen dafür auf sys.path. Getestet werden nur REINE Funktionen
(ohne CAD-Daten, ohne GUI) — das Projekt-Verhalten sichert `app/regress.py`.

Aufruf:  .venv\\Scripts\\python.exe -m pytest tests
"""
import os
import sys

import pytest

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _sub in (("capabilities", "checks"), ("capabilities", "schematic"),
             ("capabilities", "calc"), ("capabilities", "literature"), ("capabilities", "bom"),
             ("capabilities", "pricing"), ("capabilities", "parts"), ("app",)):
    _p = os.path.join(_REPO, *_sub)
    if _p not in sys.path:
        sys.path.insert(0, _p)


@pytest.fixture(autouse=True)
def _keine_aktive_potential_tabelle():
    """Die Potential-Tabelle ist modulweiter Zustand — jeder Test startet ohne."""
    import potentials
    potentials.activate(None)
    yield
    potentials.activate(None)


@pytest.fixture(autouse=True)
def _standard_konvention_im_partmap():
    """partmap merkt sich die Konvention des Projekts (use_conventions) — jeder Test
    startet mit der Standard-Konvention."""
    import partmap
    partmap._CONV, partmap._CONV_TRIED = None, False
    yield
    partmap._CONV, partmap._CONV_TRIED = None, False


@pytest.fixture(autouse=True)
def _kein_lcsc_abruf(monkeypatch):
    """Tests gehen nie ins Netz: LCSC (Rückfall der DigiKey-Anreicherung) ist gesperrt;
    ein Test, der LCSC prüft, setzt find/product selbst."""
    from partsdb import lcsc_client

    def _gesperrt(*a, **k):
        raise RuntimeError("kein LCSC-Abruf in Tests")
    monkeypatch.setattr(lcsc_client, "find", _gesperrt)
    monkeypatch.setattr(lcsc_client, "product", _gesperrt)
