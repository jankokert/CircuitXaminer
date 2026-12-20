"""rauchtest_webengine.py - rendert QtWebEngine noch mit dem verschlankten Bündel?

circuitxaminer.spec wirft aus dem Qt-Bündel Debug-Paks, DevTools und fast alle
Übersetzungen (~140 MB). Ob QtWebEngine danach noch hochkommt, sieht man der EXE nicht an:
sie startet auch ohne, WebEngine wird erst im Dock „Rechnung“ gebraucht. "Prozess läuft"
ist also kein Beweis.

Dieser Test rendert eine echte Rechnungsseite (capabilities/calc/calchtml, Vorlage
fb_divider) in einer QWebEngineView, zeigt QtWebEngine per
QTWEBENGINE_RESOURCES_PATH / QTWEBENGINE_LOCALES_PATH aber NUR die Ressourcen aus dem
gebauten Bündel und liest per JavaScript zurück, ob die Seite MathML enthält.

Grenze: Die Qt-DLLs kommen aus dem venv, nicht aus dem Bündel - geprüft wird genau das,
was die .spec wegfiltert (Ressourcen + Locales), nicht die Binärdateien selbst.

Aufruf (build.cmd macht das nach jedem Build automatisch):
    .venv\\Scripts\\python.exe build\\rauchtest_webengine.py
Exit 0 = rendert, 1 = rendert nicht / Bündel fehlt.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLE_QT = os.path.join(REPO, "build", "dist", "CircuitXaminer", "_internal", "PySide6")
RESSOURCEN = os.path.join(BUNDLE_QT, "resources")
LOCALES = os.path.join(BUNDLE_QT, "translations", "qtwebengine_locales")

if not os.path.isdir(RESSOURCEN):
    print(f"Rauchtest WebEngine: FEHLT - kein gebautes Bündel unter {BUNDLE_QT}")
    sys.exit(1)

os.environ["QTWEBENGINE_RESOURCES_PATH"] = RESSOURCEN
os.environ["QTWEBENGINE_LOCALES_PATH"] = LOCALES
# Ohne GPU und mit leisem Chromium-Log: geprüft werden die Ressourcen, nicht das Rendering.
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu --log-level=3"

sys.path.insert(0, os.path.join(REPO, "app"))

import paths                                                    # noqa: E402,F401  Suchpfade
from PySide6.QtCore import QTimer                               # noqa: E402
from PySide6.QtWidgets import QApplication                      # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView           # noqa: E402
import calcengine                                               # noqa: E402
import calchtml                                                 # noqa: E402

app = QApplication([])
inst = calcengine.Instance("fb_divider", values={"V_FB": 0.6, "R_1": 180e3, "R_2": 40.2e3,
                                                 "V_out,soll": 3.3})
wv = QWebEngineView()
wv.resize(600, 400)
wv.setHtml(calchtml.page(inst, inst.evaluate()))
wv.show()

ergebnis = {}


def pruefen():
    def zurueck(wert):
        ergebnis["text"] = wert
        app.quit()

    wv.page().runJavaScript(
        "(document.body ? document.body.innerText.trim().length : -1)"
        " + '|' + (document.querySelector('math') ? 'mathml' : 'kein-mathml')",
        zurueck)


QTimer.singleShot(4000, pruefen)
QTimer.singleShot(15000, app.quit)          # Notbremse, falls WebEngine gar nicht antwortet
app.exec()

if ergebnis.get("fehler"):
    print("Rauchtest WebEngine: FEHLGESCHLAGEN -", ergebnis["fehler"])
    sys.exit(1)
text = ergebnis.get("text")
if not text:
    print("Rauchtest WebEngine: FEHLGESCHLAGEN - keine Antwort der Seite "
          "(WebEngine mit den Bündel-Ressourcen nicht hochgekommen?)")
    sys.exit(1)
laenge, mathml = text.split("|")
if int(laenge) > 0 and mathml == "mathml":
    print(f"Rauchtest WebEngine: ok - MathML gerendert ({laenge} Zeichen Seiteninhalt)")
    sys.exit(0)
print(f"Rauchtest WebEngine: FEHLGESCHLAGEN - Seite leer oder ohne MathML ({text})")
sys.exit(1)
