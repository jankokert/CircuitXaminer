"""
start.py - Startpunkt der GUI (CircuitXaminer.cmd, EXE, Explorer-Verknüpfung).

Zeigt den Ladebildschirm, BEVOR die schweren Module laden: Das Hauptfenster (viewer.py)
zieht Stückliste, Excel, Runner, PDF und Netzwerk-Bibliotheken nach — kalt sind das
viele Sekunden, in denen sonst nur die schwarze Konsole zu sehen war. Hier lädt nur Qt,
dann steht der Ladebildschirm, dann kommt der Rest.

Läuft ohne Konsole (pythonw.exe bzw. EXE mit console=False). Ein Fehler beim Start geht
deshalb in eine Meldung und nach %APPDATA%\\CircuitXaminer\\start_fehler.log, statt
unsichtbar zu verschwinden.
"""
import os
import sys
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def _user_file(name):
    """Datei im Benutzerordner dieser Fassung (partsdb.userdirs). Scheitert schon dieser
    Import, landet die Meldung im allgemeinen Ordner — Hauptsache, sie geht nicht verloren."""
    try:
        import paths  # noqa: F401  (Suchpfade, damit partsdb gefunden wird)
        from partsdb import userdirs
        return str(userdirs.roaming() / name)
    except Exception:                                      # noqa: BLE001
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "CircuitXaminer", name)


def _log_path():
    return _user_file("start_fehler.log")


def _capture_output():
    """Ohne Konsole (pythonw, EXE) sind sys.stdout/sys.stderr None: Meldungen und die
    Tracebacks von Fehlern in Qt-Slots gingen verloren. Sie landen dann in
    circuitxaminer.log im Benutzerordner (%APPDATA%, bei jedem Start neu)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        path = _user_file("circuitxaminer.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fh = open(path, "w", encoding="utf-8", buffering=1)
    except OSError:
        return
    sys.stdout = sys.stdout or fh
    sys.stderr = sys.stderr or fh


def _report_failure(text):
    """Startfehler sichtbar machen: Logdatei + Meldung (Qt, sonst Windows-Dialog)."""
    path = _log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        path = None
    msg = ("CircuitXaminer konnte nicht starten.\n\n" + text.strip().splitlines()[-1]
           + (f"\n\nDetails: {path}" if path else ""))
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        if QApplication.instance() is None:
            QApplication(sys.argv)
        QMessageBox.critical(None, "CircuitXaminer", msg)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, "CircuitXaminer", 0x10)
        except Exception:
            if sys.stderr:
                print(msg, file=sys.stderr)


def main(argv):
    _capture_output()
    import paths  # noqa: F401  (Suchpfade für die flachen Importe)
    from PySide6.QtCore import Qt, QLoggingCategory
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    # Muss VOR der QApplication gesetzt sein, damit QtWebEngine (Formelanzeige/MathML)
    # den GL-Kontext teilen kann.
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    # Unlesbare Farbprofile (ICC) meldet Qt als Rauschen — ausblenden.
    QLoggingCategory.setFilterRules("qt.gui.icc=false")
    app = QApplication(argv)

    import appinfo
    import theme
    from loading import LoadingScreen
    app.setApplicationName(appinfo.APP_NAME)
    ic = appinfo.icon_path()
    if ic:
        app.setWindowIcon(QIcon(ic))                       # Taskleiste/Fenster-Icon app-weit
    theme.apply(app, theme.load_pref())                    # gemerktes helles/dunkles Design
    import wheel_guard
    wheel_guard.install(app)                               # Mausrad verstellt keine Dropdowns

    splash = LoadingScreen(paths.REPO, mode="splash")
    splash.show()
    splash.report("Programm wird geladen …", 0.01)
    app.processEvents()

    import viewer                                          # die schweren Module
    return viewer.run(app, splash, argv)


if __name__ == "__main__":
    try:
        code = main(sys.argv)
    except SystemExit:
        raise
    except BaseException:
        _report_failure(traceback.format_exc())
        code = 1
    sys.exit(code)
