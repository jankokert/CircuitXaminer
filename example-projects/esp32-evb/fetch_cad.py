r"""
fetch_cad.py - Die KiCad-Originaldaten des Beispiels „Olimex ESP32-EVB“ holen.

Original: github.com/OLIMEX/ESP32-EVB (OLIMEX Ltd.), Repository unter Apache-2.0.
Geladen wird Revision L (KiCad 7): Projekt, Schaltplan, Layout und das PDF des
Herstellers (Referenz für die Selbst-Verifikation, verify_import.py) — fest auf einen
Commit, damit die Befunde des Beispiels reproduzierbar bleiben.

    .venv\Scripts\python.exe example-projects\esp32-evb\fetch_cad.py
    .venv\Scripts\python.exe example-projects\esp32-evb\fetch_cad.py --from <Klon>

Ziel: example-projects/esp32-evb/cad_input/ (nicht versioniert), mit derselben
Ordnerstruktur wie im Original (HARDWARE/REV-L/). `--from` kopiert aus einem schon
vorhandenen Klon statt herunterzuladen.
"""
import argparse
import os
import shutil
import sys
import urllib.parse
import urllib.request

COMMIT = "a3ec2f448109cb8f35ce7cb21a027bb7c837ab61"          # Stand 2026-01-19
BASE = f"https://raw.githubusercontent.com/OLIMEX/ESP32-EVB/{COMMIT}/"
HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "cad_input")
REV = "HARDWARE/REV-L/ESP32-EVB_Rev_L"
FILES = (f"{REV}.kicad_pro", f"{REV}.kicad_sch",
         f"{REV}.kicad_pcb",                       # Layout für den Bestückungsplan
         f"{REV}.pdf",                             # Hersteller-PDF: Referenz der Geometrie
         "LICENSE", "README.md")


def _ssl_context():
    """Firmennetze prüfen TLS oft mit eigener Zertifizierungsstelle: dann den
    Windows-Zertifikatsspeicher nutzen (truststore), nie die Prüfung abschalten."""
    try:
        import ssl
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        return None


def download():
    ctx = _ssl_context()
    for rel in FILES:
        url = BASE + urllib.parse.quote(rel)
        dst = os.path.join(TARGET, *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        print(f"Lade {rel}")
        with urllib.request.urlopen(url, context=ctx, timeout=120) as r, open(dst, "wb") as out:
            shutil.copyfileobj(r, out)


def copy_from(folder):
    for rel in FILES:
        src = os.path.join(folder, *rel.split("/"))
        if os.path.isfile(src):
            dst = os.path.join(TARGET, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--from", dest="src", help="vorhandener Klon statt Download")
    a = ap.parse_args(argv)
    copy_from(a.src) if a.src else download()
    missing = [f for f in FILES if not os.path.isfile(os.path.join(TARGET, *f.split("/")))]
    if missing:
        print("Es fehlen:", ", ".join(missing))
        return 1
    print(f"Fertig: {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
