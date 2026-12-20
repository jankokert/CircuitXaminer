"""write_buildinfo.py - erzeugt app/_buildinfo.py aus dem aktuellen Git-Stand.

Im Build-Skript VOR PyInstaller aufrufen, damit die ausgelieferte EXE eine feste
Build-Kennung mitbringt (in der EXE ist kein git verfügbar). Die erzeugte Datei ist
gitignored und wird im Entwicklungsbaum NICHT gebraucht (dort liest appinfo live git).

    .venv\\Scripts\\python app\\write_buildinfo.py
"""
import datetime
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))


def _git(args):
    try:
        r = subprocess.run(["git", "-C", HERE, *args],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def main():
    date = _git(["show", "-s", "--format=%cd", "--date=format:%Y.%m.%d", "HEAD"]) \
        or datetime.date.today().strftime("%Y.%m.%d")
    count = _git(["rev-list", "--count", "HEAD"]) or "0"
    commit = "g" + (_git(["rev-parse", "--short=8", "HEAD"]) or "unknown")
    dirty = bool((_git(["status", "--porcelain", "--untracked-files=no"]) or "").strip())
    with open(os.path.join(HERE, "_buildinfo.py"), "w", encoding="utf-8") as f:
        f.write('"""Automatisch erzeugt von write_buildinfo.py - NICHT versionieren."""\n')
        f.write(f"BUILD_DATE = {date!r}\n")
        f.write(f"BUILD_COUNT = {count!r}\n")
        f.write(f"BUILD_COMMIT = {commit!r}\n")
        f.write(f"BUILD_DIRTY = {dirty!r}\n")
    print(f"app/_buildinfo.py: {date}  Build {count}  {commit}"
          + ("  (lokal geändert)" if dirty else ""))


if __name__ == "__main__":
    main()
