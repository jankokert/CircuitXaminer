# -*- mode: python ; coding: utf-8 -*-
"""
circuitxaminer.spec - PyInstaller-Bauplan für die Windows-EXE (onedir).

Liegt bewusst unter build/, nicht an der Repo-Wurzel (die soll bis auf
CircuitXaminer.cmd + Markdown-Doku aufgeräumt bleiben). Gebaut wird am einfachsten
über build\\build.cmd (Doppelklick) - das ruft PyInstaller MIT Arbeitsverzeichnis
Repo-Wurzel auf, darum sind alle Pfade hier unten (Analysis-Skript, Icon,
datas-Quellen) repo-root-relativ, nicht build-relativ.

Manueller Aufruf (aus der Repo-Wurzel, .venv mit pyinstaller installiert):
    .venv\\Scripts\\python app\\write_buildinfo.py
    .venv\\Scripts\\pyinstaller build\\circuitxaminer.spec --noconfirm ^
        --workpath build\\work --distpath build\\dist

Ergebnis: build\\dist\\CircuitXaminer\\CircuitXaminer.exe (+ _internal\\).

WICHTIG - Pfad-Modell des Bundles:
Die "flach importierten" Module in capabilities/checks/, capabilities/schematic/
und capabilities/parts/ (partsdb, partsdb_gui) werden NICHT über PyInstallers
Modul-Erkennung (pathex/hiddenimports) eingesammelt, sondern bewusst als lose
Dateien (datas) UNTER IHRER ECHTEN REPO-RELATIVEN PFADTIEFE ins Bundle kopiert.
Grund: diese Module nutzen __file__-Arithmetik (_HERE = dirname(__file__), teils
zwei Ebenen hoch zu REPO), um Geschwisterordner zu finden. Würde PyInstaller sie
stattdessen in die PYZ-Archiv-Bytecode-Bundle kompilieren, wäre ihr __file__ ein
künstlicher, auf Bundle-Wurzel abgeflachter Pfad (Ebenen-Info futsch) - die
__file__-Arithmetik ergäbe dann falsche Verzeichnisse. Als lose Datei auf der
Platte (onedir!) bleibt __file__ ein echter, korrekt verschachtelter Pfad, exakt
wie im Entwicklungsbaum. sys.path bekommt die nötigen Verzeichnisse zur Laufzeit
bereits vom bestehenden Code selbst (REPO/_MEIPASS-bewusst, s. app/viewer.py und
app/check_project.py) - hier im Spec daher bewusst KEIN pathex für diese Ordner.
Die Module in app/ sind davon NICHT betroffen: sie liegen neben dem Analysis-Skript
viewer.py, werden also regulär erkannt und dürfen ins PYZ (sie rechnen nicht über
__file__ auf Geschwisterordner - app/check_project.py fängt den Fall über _MEIPASS ab).

ZU DEN WARNUNGEN in build/work/circuitxaminer/warn-circuitxaminer.txt (Stand
2026-09-22: 98 Stück, alle geprüft und harmlos - nicht erneut jagen):
  * ~29 sind UNSERE Module (edif, power_check, ex_*, render_l1, pinmap …). Genau das
    ist der Plan von oben: sie stehen bewusst nicht auf pathex, damit PyInstaller sie
    nicht ins PYZ zieht. Zur Laufzeit findet sie sys.path als lose Dateien.
  * ~50 sind optionale Fremd-Abhängigkeiten, die eine Bibliothek nur PROBEWEISE
    importiert und selbst abfängt - erkennbar am Vermerk (optional)/(delayed)/
    (conditional): sympy sucht numpy/scipy/lxml, superqt sucht cmap/pint/pyconify,
    pymupdf sucht fontTools/pymupdf_fonts.
  * der Rest sind POSIX-Module, die es unter Windows schlicht nicht gibt
    (termios, pwd, grp, fcntl, resource, readline).
Eine echte Fehlstelle sähe anders aus: top-level importiert, ohne Fallback.
"""
import os

# SPECPATH ist der Ordner der .spec-Datei selbst (build/); Repo-Wurzel liegt
# eine Ebene darüber.
ROOT = os.path.dirname(os.path.abspath(SPECPATH))
# Windows-Versionsressource: privates Branding, wenn vorhanden, sonst die neutrale.
_VERSION_INFO = os.path.join(ROOT, "app", "assets", "branding", "version_info.txt")
if not os.path.isfile(_VERSION_INFO):
    _VERSION_INFO = os.path.join(ROOT, "app", "version_info.txt")


def collect_dir(src_rel, dest_rel=None, exclude_dirs=("__pycache__",), exclude_exts=(".pyc",),
                 exclude_files=()):
    """Kopiert ein Quellverzeichnis 1:1 (rekursiv) als datas-Tupel-Liste, unter
    Beibehaltung der relativen Verschachtelung (dest_rel default = src_rel).
    exclude_files: Pfade relativ zu src_rel (mit '/'), die trotzdem übersprungen
    werden (z.B. eine einzelne große Datei mitten in einem sonst gewollten Baum)."""
    dest_rel = src_rel if dest_rel is None else dest_rel
    src_abs = os.path.join(ROOT, src_rel)
    exclude_files = {os.path.normpath(f) for f in exclude_files}
    out = []
    for dirpath, dirnames, filenames in os.walk(src_abs):
        dirnames[:] = [d for d in dirnames if d not in exclude_dirs
                       and not d.endswith(".egg-info")]
        rel_dir = os.path.relpath(dirpath, src_abs)
        dest_dir = dest_rel if rel_dir == "." else os.path.join(dest_rel, rel_dir)
        for fn in filenames:
            if os.path.splitext(fn)[1] in exclude_exts:
                continue
            rel_file = fn if rel_dir == "." else os.path.join(rel_dir, fn)
            if os.path.normpath(rel_file) in exclude_files:
                continue
            out.append((os.path.join(dirpath, fn), dest_dir))
    return out


datas = []
# PDFs liegen nicht im Repo, sondern in der Literatur-Bibliothek des Benutzers
# (capabilities/literature, docs/literatur-verwaltung-konzept.md) und werden bei Bedarf
# vom Hersteller geladen. literature/ (eigene Notizen fürs Wissen-Nacharbeiten) braucht
# der Check-Betrieb nicht.
datas += collect_dir("knowledge", exclude_dirs=("__pycache__", "literature"), exclude_exts=(".pyc", ".pdf"))
# (Library-Konventionen + Normtabellen liegen unter knowledge/customers, knowledge/standards)
datas += collect_dir(os.path.join("app", "assets"), exclude_dirs=("__pycache__", "input_dev"))

# "flach importierte" Module (s. Modul-Docstring oben) - lose, echte Verschachtelung.
datas += collect_dir(os.path.join("capabilities", "checks"))
# Plugins (app/plugins.py): jeder vorhandene Ordner unter plugins/ ohne Tests; fehlt
# plugins/ (öffentliche Fassung), entsteht eine EXE ohne Erweiterungen.
if os.path.isdir(os.path.join(ROOT, "plugins")):
    datas += collect_dir("plugins", exclude_dirs=("__pycache__", "tests"),
                         exclude_files=("ex/knowledge/iec60079-11/ex_massnahmen_katalog.md",))
datas += collect_dir(os.path.join("capabilities", "calc"))
datas += collect_dir(os.path.join("capabilities", "literature"))   # Katalog/Bibliothek (PDFs liegen außerhalb)
datas += collect_dir(os.path.join("capabilities", "bom"))          # Stückliste (Zeilen + Excel)
datas += collect_dir(os.path.join("capabilities", "pricing"))      # Lieferantenpreise (Kalkulation)
datas += collect_dir(os.path.join("capabilities", "layout"))       # Layout/Bestückungsplan (.pcb)
datas += collect_dir(os.path.join("capabilities", "schematic"))
datas += collect_dir(os.path.join("capabilities", "parts", "partsdb"))
datas += collect_dir(os.path.join("capabilities", "parts", "partsdb_gui"))
datas += collect_dir(os.path.join("capabilities", "parts", "schema"))
# Anreicherung einzelner Bauteile über DigiKey (app/part_enrich.py lädt das Skript per Pfad)
datas += collect_dir(os.path.join("capabilities", "parts", "skills", "enrich"))
# Bauteil-DB: die Grund-DB (knowledge/parts/parts_seed.json) kommt mit knowledge/ und füllt
# beim ersten Start eine leere DB (viewer._seed_parts_db). Die lokale Entwickler-DB nur auf
# ausdrücklichen Wunsch beilegen (enthält library_parts = Library!); sie liegt dann am
# früheren Ort und wird beim ersten Start nach %LOCALAPPDATA%\CircuitXaminer übernommen:
#   set CX_BUNDLE_PARTS_DB=1 vor build\build.cmd
if os.environ.get("CX_BUNDLE_PARTS_DB") == "1":
    datas += [(os.path.join(ROOT, "capabilities", "parts", "db", "parts.db"),
               os.path.join("capabilities", "parts", "db"))]

# Compliance-/Änderungsdokumentation (Layout erhalten); der Runner (app/check_project.py)
# kommt über die normale Modul-Erkennung mit, er liegt neben viewer.py.
datas += [(os.path.join(ROOT, "CHANGELOG.md"), ".")]
datas += [(os.path.join(ROOT, "LICENSE"), ".")]
datas += [(os.path.join(ROOT, "docs", "compliance-und-leitprinzipien.md"), "docs")]

hiddenimports = [
    "yaml",
    "fitz", "pymupdf",
    "sympy",
    "pint",
    "olefile",
    "openpyxl",
    "requests", "truststore",        # Lieferanten-API (partsdb/digikey_client.py, Kalkulation)
    "superqt",
    # Messgeräte: pyvisa lädt das Backend pyvisa-py dynamisch, pyvisa-py die Sitzungen je
    # Schnittstelle — ohne diese Einträge findet die EXE kein Backend.
    "pyvisa", "pyvisa_py", "pyvisa_py.serial", "pyvisa_py.sessions", "pyvisa_py.highlevel",
    "serial", "serial.tools.list_ports", "serial.tools.list_ports_windows",
    "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore", "PySide6.QtWebChannel",
    "PySide6.QtPrintSupport", "PySide6.QtSvg", "PySide6.QtSvgWidgets",
]

# QtWebEngine ist Pflicht (Dock „Rechnung“, calc_dock.py) - zieht QtQuick/QtQml/
# QtNetwork/QtPositioning zwangsläufig mit; die bleiben. Alles andere, was die
# App nicht nutzt, fliegt raus (spart Größe/Startzeit).
excludes = [
    "tkinter",
    "PyQt5", "PyQt6",
    # Pillow (~13 MB) braucht zur Laufzeit niemand: einziger Nutzer ist
    # app/assets/build_icon.py, das Entwickler-Werkzeug zum Neubauen des Icons.
    # pymupdf/superqt fragen PIL nur optional ab und kommen ohne aus.
    "PIL",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic", "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras",
    "PySide6.QtBluetooth", "PySide6.QtNfc",
    "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtSerialBus",
    "PySide6.QtTest", "PySide6.QtHelp",
    "PySide6.QtDesigner", "PySide6.QtUiTools",
    "PySide6.QtRemoteObjects",
    "PySide6.QtQuick3D",
]

block_cipher = None

a = Analysis(
    [os.path.join(ROOT, "app", "start.py")],          # Ladebildschirm vor den schweren Importen
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# --- Ballast aus dem Qt-Bündel werfen -------------------------------------------
# Der PySide6-Hook kopiert QtWebEngine komplett mit. Darin steckt Material, das eine
# ausgelieferte, deutschsprachige App nie anfasst. Gemessen am Bündel vom 2026-09-22:
#   *.debug.pak / *.debug.bin  ~77 MB  Debug-Varianten; daneben liegen jeweils die
#                                      Release-Dateien, und unser Qt6WebEngineCore
#                                      ist ein Release-Build - die Debug-Fassungen
#                                      werden nie geladen.
#   qtwebengine_devtools_*     ~11 MB  Chromium-DevTools (Remote-Inspektion). Die App
#                                      öffnet nirgends DevTools.
#   translations/              ~50 MB  Qt liefert ~157 .qm und 53 WebEngine-Locales.
#                                      Behalten: Deutsch + Englisch.
# Ob QtWebEngine danach noch rendert, prüft build/rauchtest_webengine.py (läuft am Ende
# jedes build.cmd) - wer hier etwas wegfiltert, sieht es dort, nicht erst beim Kollegen.
# NICHT entfernt, obwohl groß: opengl32sw.dll (20 MB, Software-OpenGL). Ohne GPU-
# Treiber - Remote-Desktop, VM, abgespeckter Firmenrechner - ist das die einzige Art,
# wie QtWebEngine überhaupt rendert. 20 MB sind das Risiko nicht wert.
KEEP_LOCALES = ("de.pak", "en-us.pak")          # qtwebengine_locales/
KEEP_QM_SUFFIX = ("_de.qm", "_en.qm")           # translations/*.qm


def _is_ballast(dest):
    """Soll dieser Bündel-Eintrag raus? dest = Zielpfad IM Bündel."""
    p = dest.replace("\\", "/").lower()
    if not p.startswith("pyside6/"):
        return False
    if p.endswith((".debug.pak", ".debug.bin")):
        return True
    if "/qtwebengine_devtools_resources" in p:
        return True
    if "/translations/qtwebengine_locales/" in p:
        return not p.endswith(KEEP_LOCALES)
    if "/translations/" in p and p.endswith(".qm"):
        return not p.endswith(KEEP_QM_SUFFIX)
    return False


_vorher = len(a.datas)
_weg = [e for e in a.datas if _is_ballast(e[0])]
a.datas = TOC([e for e in a.datas if not _is_ballast(e[0])])
_bytes = sum(os.path.getsize(e[1]) for e in _weg if os.path.isfile(e[1]))
print(f"[circuitxaminer.spec] Qt-Ballast entfernt: {len(_weg)} von {_vorher} Dateien, "
      f"{_bytes / 1048576:.0f} MB")

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CircuitXaminer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ROOT, "app", "assets", "icon.ico"),
    version=_VERSION_INFO,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="CircuitXaminer",
)
