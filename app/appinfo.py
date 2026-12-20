"""
appinfo.py - zentrale, zur Laufzeit lesbare App-Metadaten (EINE Quelle der Wahrheit).

Der About-Dialog, der Fenstertitel und später der EXE-Build (PyInstaller) lesen
ihre Angaben von hier. Diese Datei wird mit der EXE gebündelt und ist damit auch
im ausgelieferten Programm verfügbar - anders als pyproject.toml, das nur zur
Entwicklungszeit existiert.

Versionierung = CalVer (Commit-Datum) + Git-Build-ID, VOLLAUTOMATISCH. Es gibt kein
manuelles major/minor/patch-Bumpen: die "Version" ist eine ehrliche Build-Kennung, die
exakt auf den Quellstand zeigt (Datum, fortlaufende Commit-Nummer, Commit-Hash). Im
Entwicklungsbaum live aus git ermittelt, in der EXE aus app/_buildinfo.py (beim Build
via write_buildinfo.py erzeugt; dort ist kein git vorhanden). Was sich geändert hat,
steht in CHANGELOG.md.
"""
import os

APP_NAME = "CircuitXaminer"
AUTHOR = "Jan Kokert"
YEAR = "2026"


def _branding():
    """Privates Branding (app/assets/branding/branding.json: Firma, Urheberschaftstext);
    die öffentliche Fassung hat keins und zeigt die neutralen Angaben."""
    import json
    import paths
    try:
        with open(os.path.join(paths.APP, "assets", "branding", "branding.json"),
                  encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


_BRAND = _branding()
COMPANY = _BRAND.get("company")         # Firma, der das Werkzeug bereitgestellt wird (optional)
EDITION = _BRAND.get("edition")         # Kennung der privaten Variante im Fenstertitel; öffentlich None
# Lizenzzeile im About-Dialog: die private Fassung bringt ihre eigene (branding.json
# „license“, z. B. „alle Rechte vorbehalten“); die öffentliche verweist auf die Datei
# LICENSE an der Repo-Wurzel.
LICENSE = (_BRAND.get("license") or "© {year} {author} — GNU General Public License v3.0").format(
    year=YEAR, author=AUTHOR)
# Kernaussagen der GPL-3.0 für den About-Dialog (nur öffentlich; die private Fassung hat
# ihre eigene Lizenzzeile und keinen Lizenzkasten). Maßgeblich ist allein LICENSE_DOC.
LICENSE_SUMMARY = None if _BRAND.get("license") else (
    "CircuitXaminer ist freie Software unter der GNU General Public License, Version 3. "
    "Sie dürfen das Programm für jeden Zweck nutzen, untersuchen, verändern und "
    "weitergeben. Wer es weitergibt, verändert oder unverändert, muss den Quelltext "
    "mitliefern oder zugänglich machen und dieselbe Lizenz verwenden. Das Programm "
    "wird ohne jede Gewährleistung bereitgestellt. Daten Dritter (Demo-CAD-Daten, "
    "Bauteil-Kennwerte) haben eigene Bedingungen, siehe README.")
LICENSE_DOC = "LICENSE"


def _git(args):
    """Git-Ausgabe (getrimmt) oder None - im Entwicklungsbaum, nicht in der EXE."""
    try:
        import subprocess
        root = os.path.dirname(os.path.abspath(__file__))
        # Ohne CREATE_NO_WINDOW öffnet jeder git-Aufruf unter pythonw ein eigenes
        # Konsolenfenster (beim Start vier kurz nacheinander).
        r = subprocess.run(["git", "-C", root, *args],
                           capture_output=True, text=True, timeout=3,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def _resolve_build():
    """{calver, build, commit, dirty}: gebackene _buildinfo.py (EXE) bevorzugt, sonst
    live aus git, sonst heutiges Datum als Notnagel."""
    try:
        import _buildinfo as bi                          # beim Build erzeugt (liegt in der EXE)
        return {"calver": bi.BUILD_DATE, "build": str(bi.BUILD_COUNT),
                "commit": bi.BUILD_COMMIT, "dirty": bool(getattr(bi, "BUILD_DIRTY", False))}
    except Exception:
        pass
    date = _git(["show", "-s", "--format=%cd", "--date=format:%Y.%m.%d", "HEAD"])
    count = _git(["rev-list", "--count", "HEAD"])
    commit = _git(["rev-parse", "--short=8", "HEAD"])
    if date and count and commit:
        # dirty = nur verfolgte Änderungen (untracked Dateien anderer Chats/Ausgaben
        # sollen die Build-Kennung nicht als "lokal geändert" markieren).
        return {"calver": date, "build": count, "commit": "g" + commit,
                "dirty": bool(_git(["status", "--porcelain", "--untracked-files=no"]))}
    import datetime
    return {"calver": datetime.date.today().strftime("%Y.%m.%d"),
            "build": None, "commit": None, "dirty": False}


_BI = _resolve_build()
CALVER = _BI["calver"]                  # Commit-Datum, z.B. "2026.09.13"
BUILD = _BI["build"]                    # fortlaufende Commit-Nummer, z.B. "148" (oder None)
COMMIT = _BI["commit"]                  # Commit-Hash, z.B. "g7ff5614" (oder None)
DIRTY = _BI["dirty"]                    # lokal geänderter Baum (nur Entwicklung)?

VERSION = CALVER                        # primäre Anzeige (About-Dialog)
# Fenstertitel/Taskleiste: nur die Build-Nummer, knapp als "v<N>" (auf Wunsch).
BUILD_LABEL = f"v{BUILD}" if BUILD else "Entwicklung"
# About/Splash: Datum + Build + Commit (+ Hinweis bei lokalen Änderungen).
VERSION_FULL = (CALVER + (f" · Build {BUILD}" if BUILD else "")
                + (f" · {COMMIT}" if COMMIT else "")
                + (" · lokal geändert" if DIRTY else ""))

# Untertitel in Splash und About: privat mit Ex-Schwerpunkt (branding.json „tagline“),
# öffentlich ohne — die Ex-Algorithmen sind dort nicht enthalten.
TAGLINE = _BRAND.get("tagline") or "Assistent für das Schaltplan-Review"

DESCRIPTION = (
    "CircuitXaminer versteht Schaltpläne, prüft sie gegen hinterlegtes Wissen und "
    "Regeln und macht Vorschläge. Der Entwurf selbst bleibt im CAD-Werkzeug "
    "(Pulsonix/Altium)."
)

# Kurzfassung des Compliance-Leitprinzips für den About-Dialog. Die vollständige
# Fassung steht in docs/compliance-und-leitprinzipien.md.
COMPLIANCE_SHORT = (
    "Diese Software enthält keinen KI-Code und ruft kein externes KI-Modell auf. "
    "Sie arbeitet rein deterministisch und vollständig lokal (keine Telemetrie, "
    "keine Cloud). Künstliche Intelligenz wirkt ausschließlich in der Entwicklung "
    "des Programms — nie zur Laufzeit und nie an Kundendaten."
)

# Relativer Pfad (ab Repo-/Installationswurzel) zum vollständigen Compliance-Kapitel.
COMPLIANCE_DOC = "docs/compliance-und-leitprinzipien.md"

# Änderungshistorie (Keep a Changelog) - "Was ist neu" im About-Dialog.
CHANGELOG_DOC = "CHANGELOG.md"

# Urheberschaft & Bereitstellung (geistiges Eigentum / kostenfreie Überlassung).
# Kurz halten - Details stehen im Compliance-Kapitel (§6).
OWNERSHIP = _BRAND.get("ownership", "CircuitXaminer ist ein Werkzeug von {author}.").format(
    author=AUTHOR, company=COMPANY, year=YEAR)

OWNERSHIP_SHORT = _BRAND.get("ownership_short", "© {year} {author}").format(
    author=AUTHOR, company=COMPANY, year=YEAR)


def _asset_dir():
    """Verzeichnis der gebündelten Grafik-Assets (Icon/Logo): app/assets im
    Entwicklungsbaum wie im PyInstaller-Bundle (Wurzel aus paths.py)."""
    import paths
    return os.path.join(paths.APP, "assets")


def asset(name):
    """Absoluter Pfad zu einer Asset-Datei (oder None, wenn sie fehlt)."""
    p = os.path.join(_asset_dir(), name)
    return p if os.path.isfile(p) else None


def icon_path():
    """App-Icon für QApplication.setWindowIcon (.ico bevorzugt, sonst .png/.svg)."""
    return asset("icon.ico") or asset("icon.png") or asset("icon.svg")


def logo_path():
    """Firmenlogo aus dem privaten Branding für Splash/About; None ohne Branding."""
    return asset(os.path.join("branding", "logo.png"))
