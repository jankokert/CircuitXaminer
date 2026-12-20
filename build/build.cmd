@echo off
REM build.cmd - baut die auslieferbare Windows-EXE (onedir) und packt sie als ZIP.
REM Einfach per Doppelklick starten. Voraussetzung: build\setup.cmd wurde schon einmal
REM ausgeführt (venv mit CircuitXaminer + capabilities\parts editable installiert).
REM Baut über circuitxaminer.spec - siehe dort für Details/Inhalt des Bundles.
REM
REM Alles zum Bauen liegt in diesem Ordner: die Skripte hier (versioniert), der
REM PyInstaller-Zwischenstand unter build\work\ und das Ergebnis unter build\dist\
REM (beides generiert + gitignored). Gearbeitet wird aber aus der REPO-WURZEL, damit
REM .venv und die Quellordner ohne ..\ erreichbar sind.
setlocal
cd /d "%~dp0\.."

echo === CircuitXaminer - EXE-Build ===
echo.

if not exist ".venv\Scripts\python.exe" (
    echo FEHLER: .venv fehlt. Zuerst build\setup.cmd ausführen.
    pause
    exit /b 1
)

REM Falls die zuletzt gebaute EXE noch läuft, sperrt sie Dateien im Ausgabeordner.
REM Nach dem Beenden gibt Windows die Handles nicht sofort frei (PyInstaller lief
REM sonst in "Zugriff verweigert" auf PySide6\resources\locales), darum kurz warten
REM und den Ausgabeordner gleich selbst wegräumen.
taskkill /F /IM CircuitXaminer.exe >nul 2>&1
timeout /t 3 /nobreak >nul 2>&1
if exist "build\dist\CircuitXaminer" rmdir /s /q "build\dist\CircuitXaminer" >nul 2>&1

".venv\Scripts\python.exe" -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo PyInstaller fehlt im venv - installiere ...
    ".venv\Scripts\python.exe" -m pip install pyinstaller
    if errorlevel 1 (
        echo FEHLER: PyInstaller-Installation fehlgeschlagen.
        pause
        exit /b 1
    )
)

echo.
echo Build-Kennung schreiben (Datum/Build/Commit ohne git in der EXE) ...
".venv\Scripts\python.exe" app\write_buildinfo.py

echo.
echo PyInstaller-Build (dauert einige Minuten) ...
".venv\Scripts\python.exe" -m PyInstaller build\circuitxaminer.spec --noconfirm ^
    --workpath build\work --distpath build\dist
if errorlevel 1 (
    echo FEHLER: PyInstaller-Build fehlgeschlagen - siehe Ausgabe oben.
    pause
    exit /b 1
)

echo.
echo ZIP packen ...
set ZIPTAG=
for /f "delims=" %%v in ('".venv\Scripts\python.exe" app\print_buildtag.py') do set ZIPTAG=%%v
if "%ZIPTAG%"=="" set ZIPTAG=ungetaggt
set ZIPNAME=CircuitXaminer_%ZIPTAG%.zip
if exist "build\dist\%ZIPNAME%" del "build\dist\%ZIPNAME%"
powershell -NoProfile -Command "Compress-Archive -Path 'build\dist\CircuitXaminer\*' -DestinationPath 'build\dist\%ZIPNAME%' -Force"
if errorlevel 1 (
    echo WARNUNG: ZIP-Packen fehlgeschlagen - EXE liegt trotzdem in build\dist\CircuitXaminer\.
    pause
    exit /b 1
)

echo.
echo Rauchtest: rendert QtWebEngine mit dem verschlankten Bündel noch Formeln? ...
REM Nur eine Warnung, kein Abbruch: ein Fehlschlag kann auch an der Umgebung liegen,
REM das fertige ZIP bleibt dann trotzdem liegen. Chromium-Rauschen geht nach nul.
".venv\Scripts\python.exe" build\rauchtest_webengine.py 2>nul
if errorlevel 1 (
    echo WARNUNG: Rauchtest fehlgeschlagen - Dock „Rechnung“ der EXE vor dem Weitergeben prüfen!
)

echo.
echo Fertig.
echo   EXE:  build\dist\CircuitXaminer\CircuitXaminer.exe
echo   ZIP:  build\dist\%ZIPNAME%
echo.
REM Alte ZIPs bleiben absichtlich liegen (ausgelieferte Stände lassen sich nicht
REM nachbauen) - aber sie summieren sich schnell auf Gigabyte, darum der Hinweis.
set ZIPCOUNT=0
for %%z in ("build\dist\CircuitXaminer_*.zip") do set /a ZIPCOUNT+=1
if %ZIPCOUNT% GTR 1 (
    echo Hinweis: %ZIPCOUNT% ZIPs liegen in build\dist - ältere bei Bedarf selbst löschen:
    dir /b /o-d "build\dist\CircuitXaminer_*.zip"
    echo.
)
pause
