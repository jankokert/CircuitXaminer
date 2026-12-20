"""
register_filetype.py - `.cix` mit CircuitXaminer verknüpfen (Windows, pro Benutzer).

Damit ein Doppelklick auf die Projektdatei das Programm mit genau diesem Projekt
öffnet, muss Windows die Endung kennen. Geschrieben wird ausschließlich unter
**HKEY_CURRENT_USER\\Software\\Classes** — das gilt nur für den angemeldeten Benutzer,
braucht keine Administratorrechte und lässt die systemweite Zuordnung (HKLM) in Ruhe.

Drei Schlüssel, mehr nicht:

    HKCU\\Software\\Classes\\.cix                       -> "CircuitXaminer.Project"
    HKCU\\Software\\Classes\\CircuitXaminer.Project     -> "CircuitXaminer-Projekt"
      …\\DefaultIcon                                   -> <icon>
      …\\shell\\open\\command                         -> "<exe>" "%1"

`unregister()` entfernt genau diese wieder. Was tatsächlich geschrieben würde, liefert
`planned_entries()` vorab als Text — die Oberfläche zeigt es vor dem Schreiben an
(app/viewer.py, Datei-Menü), damit niemand raten muss, was in der Registry landet.

Start-Befehl:
  * eingefrorene EXE  -> `"<CircuitXaminer.exe>" "%1"`
  * Entwicklungsbaum  -> `"<pythonw.exe>" "<…/app/start.py>" "%1"`
Der Viewer nimmt den Pfad als erstes Argument entgegen und löst ihn über
`project_open.find_xaminer` auf (Datei -> deren Ordner).

Aufruf auch ohne GUI (für Build/Installer):
    python app/register_filetype.py --register | --unregister | --status
"""
import os
import sys

from paths import APP
from project_file import EXT, PROGID, TYPE_NAME

CLASSES = r"Software\Classes"


def is_supported():
    """Registrierung ist eine Windows-Sache — anderswo schlicht nicht verfügbar."""
    return sys.platform == "win32"


def launch_command():
    """Der Befehl, den Windows für eine `.cix` ausführen soll (mit `"%1"` am Ende).

    In der eingefrorenen EXE ist `sys.executable` die App selbst. Im Entwicklungsbaum
    ist es der Interpreter — dann muss das Startskript mit auf die Kommandozeile, und
    zwar bevorzugt über `pythonw.exe`, damit kein Konsolenfenster mit aufgeht."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" "%1"'
    exe = sys.executable
    noconsole = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(noconsole):
        exe = noconsole
    return f'"{exe}" "{os.path.join(APP, "start.py")}" "%1"'


def icon_spec():
    """Icon für den Explorer: in der EXE deren erste Ressource, sonst die .ico-Datei."""
    if getattr(sys, "frozen", False):
        return f"{sys.executable},0"
    ico = os.path.join(APP, "assets", "icon.ico")
    return ico if os.path.isfile(ico) else None


def planned_entries():
    """Was geschrieben würde: [(Schlüssel, Wertname, Wert)] — Grundlage der Anzeige
    im Bestätigungsdialog UND des eigentlichen Schreibens (eine Quelle)."""
    out = [(rf"HKCU\{CLASSES}\{EXT}", "(Standard)", PROGID),
           (rf"HKCU\{CLASSES}\{PROGID}", "(Standard)", TYPE_NAME)]
    ico = icon_spec()
    if ico:
        out.append((rf"HKCU\{CLASSES}\{PROGID}\DefaultIcon", "(Standard)", ico))
    out.append((rf"HKCU\{CLASSES}\{PROGID}\shell\open\command", "(Standard)", launch_command()))
    return out


def current_command():
    """Aktuell hinterlegter Öffnen-Befehl (oder None, wenn nicht registriert)."""
    if not is_supported():
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            rf"{CLASSES}\{PROGID}\shell\open\command") as k:
            return winreg.QueryValueEx(k, "")[0]
    except OSError:
        return None


def is_registered():
    """Zeigt die Endung auf unsere ProgID UND gibt es einen Öffnen-Befehl?"""
    if not is_supported():
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{CLASSES}\{EXT}") as k:
            if winreg.QueryValueEx(k, "")[0] != PROGID:
                return False
    except OSError:
        return False
    return bool(current_command())


def _notify_shell():
    """Explorer über die geänderte Zuordnung informieren (sonst greift sie erst nach
    einem Neustart). Schlägt das fehl, ist die Registrierung trotzdem gültig."""
    try:
        import ctypes
        SHCNE_ASSOCCHANGED, SHCNF_IDLIST = 0x08000000, 0x0000
        ctypes.windll.shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)
    except Exception:
        pass


def register():
    """Die Einträge aus `planned_entries()` schreiben. Rückgabe: (True, Meldung)."""
    if not is_supported():
        return False, "Dateityp-Registrierung gibt es nur unter Windows."
    import winreg
    try:
        for key, _name, value in planned_entries():
            sub = key.split("\\", 1)[1]                    # 'HKCU\' abschneiden
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, sub) as k:
                winreg.SetValueEx(k, "", 0, winreg.REG_SZ, value)
    except OSError as e:
        return False, f"Registry-Zugriff fehlgeschlagen: {e}"
    _notify_shell()
    return True, (f"{EXT}-Dateien werden jetzt mit CircuitXaminer geöffnet.\n\n"
                  f"Befehl: {launch_command()}")


def unregister():
    """Die eigenen Einträge wieder entfernen (nur die eigenen — fremde Zuordnungen
    derselben Endung werden nicht angefasst). Rückgabe: (True, Meldung)."""
    if not is_supported():
        return False, "Dateityp-Registrierung gibt es nur unter Windows."
    import winreg
    # Tiefste Schlüssel zuerst: DeleteKey entfernt nur LEERE Schlüssel.
    subkeys = [rf"{CLASSES}\{PROGID}\shell\open\command",
               rf"{CLASSES}\{PROGID}\shell\open",
               rf"{CLASSES}\{PROGID}\shell",
               rf"{CLASSES}\{PROGID}\DefaultIcon",
               rf"{CLASSES}\{PROGID}"]
    removed = 0
    for sub in subkeys:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            removed += 1
        except OSError:
            pass
    try:                                                   # die Endung nur lösen, wenn SIE uns meint
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{CLASSES}\{EXT}") as k:
            mine = winreg.QueryValueEx(k, "")[0] == PROGID
        if mine:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"{CLASSES}\{EXT}")
            removed += 1
    except OSError:
        pass
    _notify_shell()
    if not removed:
        return False, "Es war nichts registriert."
    return True, f"Die Verknüpfung für {EXT} wurde entfernt."


def status_text():
    """Ein Satz für die Oberfläche: registriert (mit Befehl) oder nicht."""
    if not is_supported():
        return "Nur unter Windows verfügbar."
    cmd = current_command()
    if is_registered():
        return f"Aktuell registriert:\n{cmd}"
    if cmd:
        return f"Teilweise registriert (Endung zeigt woanders hin):\n{cmd}"
    return "Derzeit nicht registriert."


def main(argv):
    action = argv[0] if argv else "--status"
    if action == "--register":
        ok, msg = register()
    elif action == "--unregister":
        ok, msg = unregister()
    elif action == "--status":
        ok, msg = True, status_text() + "\n\nGeplante Einträge:\n" + "\n".join(
            f"  {k}  =  {v}" for k, _n, v in planned_entries())
    else:
        print(__doc__)
        return 2
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
