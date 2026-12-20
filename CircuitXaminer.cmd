@echo off
REM CircuitXaminer starten - öffnet automatisch das zuletzt geöffnete Projekt.
REM Ist noch kein Projekt bekannt (erster Start), erscheint die Startseite.
REM Optional: einen xaminer-Ordner ODER eine project.cix als Argument übergeben, um
REM das Projekt direkt zu öffnen (denselben Weg nutzt die Explorer-Verknüpfung,
REM siehe app\register_filetype.py).
REM Gestartet wird ohne Konsole (pythonw.exe): app\start.py zeigt sofort den
REM Ladebildschirm; Startfehler meldet ein Dialog (Log: %APPDATA%\CircuitXaminer\start_fehler.log).
REM Für Ausgaben in der Konsole: .venv\Scripts\python.exe app\start.py
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Die Python-Umgebung fehlt noch ^(.venv^).
    echo Einmalig einrichten: build\setup.cmd ausführen ^(braucht Python 3.12+ und Internet^).
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "app\start.py" %*
