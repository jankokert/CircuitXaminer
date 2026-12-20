@echo off
REM Einmaliges Setup: venv anlegen und beide Teile editable in DENSELBEN venv
REM installieren - CircuitXaminer (Schaltplan/Checks/Shell, Wurzel) und die
REM Capability 'parts' (früher BauteilAgent) unter capabilities\parts.
REM Liegt bewusst unter build\ (Repo-Wurzel bleibt bis auf CircuitXaminer.cmd +
REM Markdown-Doku leer) - wechselt darum als Erstes ins Repo-Wurzelverzeichnis.
setlocal
cd /d "%~dp0\.."
if not exist ".venv" python -m venv .venv
".venv\Scripts\python.exe" -m pip install -e ".[gui]"
".venv\Scripts\python.exe" -m pip install -e ".\capabilities\parts[gui]"
REM Grund-DB (knowledge\parts\parts_seed.json) in eine noch leere Bauteil-DB einspielen
".venv\Scripts\python.exe" -c "from partsdb import cli; print(cli.import_seed(only_if_empty=True))"
echo.
echo Fertig. Start:  CircuitXaminer.cmd  ^|  partsdb-gui  (nur Bauteilsuche)
pause
