"""print_buildtag.py - druckt "<CALVER>_build<N>" für den ZIP-Dateinamen im
build.cmd (eigene Datei statt Inline-"-c", weil verschachtelte Anführungszeichen
in cmd/batch schnell kaputtgehen)."""
import appinfo                   # liegt als Geschwister im Skriptordner app/

print(f"{appinfo.CALVER}_build{appinfo.BUILD or 0}")
