@echo off
REM reset_first_start.cmd - Zustand wie nach einem frischen Download herstellen, um den
REM ersten Start eines neuen Benutzers zu testen. Für die öffentliche Fassung gedacht
REM (CircuitXaminer-public); im privaten Repo nur mit /force.
REM Entfernt in DIESEM Ordner: .venv, out, eine Bauteil-DB am alten Ort (capabilities\parts\db\parts.db),
REM geladene Demo-Daten (example-projects\*\cad_input) und alles, was die App im
REM xaminer-Ordner der Demos erzeugt. Die Benutzerordner der öffentlichen Fassung
REM (%APPDATA%\CircuitXaminer: settings.json, credentials.json, Preis-Zwischenspeicher;
REM %LOCALAPPDATA%\CircuitXaminer: Bauteil-DB, Literatur) werden NICHT gelöscht, sondern
REM umbenannt -> zurückholen durch Rückbenennen. Die private Fassung hat eigene Ordner
REM (Name aus der Branding-Datei) und bleibt unberührt.
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0\.."
if exist "plugins\ex" if /I not "%~1"=="/force" (
    echo Das ist das private Repo ^(plugins\ex vorhanden^). Abbruch, damit die eigene
    echo Bauteil-DB nicht verloren geht. Bewusst trotzdem: build\reset_first_start.cmd /force
    pause
    exit /b 1
)
echo Ordner: %CD%
echo Entfernt: .venv, out, capabilities\parts\db\parts.db, example-projects\*\cad_input,
echo          erzeugte Dateien in example-projects\*\xaminer
echo Benennt um: %APPDATA%\CircuitXaminer  -^>  CircuitXaminer.bak_DATUM
echo             %LOCALAPPDATA%\CircuitXaminer  -^>  CircuitXaminer.bak_DATUM
choice /M "Fortfahren"
if errorlevel 2 exit /b 0

if exist ".venv" rmdir /s /q ".venv"
if exist "out" rmdir /s /q "out"
if exist "capabilities\parts\db\parts.db" del /q "capabilities\parts\db\parts.db"
for /d %%P in ("example-projects\*") do (
    if exist "%%P\cad_input" rmdir /s /q "%%P\cad_input"
    for %%D in (import_L1 import_L2 renderings reports) do (
        if exist "%%P\xaminer\%%D" rmdir /s /q "%%P\xaminer\%%D"
    )
    if exist "%%P\xaminer\.build.json" del /q "%%P\xaminer\.build.json"
)
for /d /r %%D in (__pycache__) do if exist "%%D" rmdir /s /q "%%D"

for /f %%T in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"') do set "STAMP=%%T"
if exist "%APPDATA%\CircuitXaminer" (
    ren "%APPDATA%\CircuitXaminer" "CircuitXaminer.bak_%STAMP%"
    echo Einstellungen gesichert als %APPDATA%\CircuitXaminer.bak_%STAMP%
)
if exist "%LOCALAPPDATA%\CircuitXaminer" (
    ren "%LOCALAPPDATA%\CircuitXaminer" "CircuitXaminer.bak_%STAMP%"
    echo Bauteil-DB und Literatur gesichert als %LOCALAPPDATA%\CircuitXaminer.bak_%STAMP%
)
echo.
echo Fertig. Jetzt wie ein neuer Benutzer: build\setup.cmd, dann CircuitXaminer.cmd
pause
