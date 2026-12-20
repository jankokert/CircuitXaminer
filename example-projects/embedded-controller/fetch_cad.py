r"""
fetch_cad.py - Die Altium-Originaldaten des Demo-Projekts „Embedded Controller“ holen.

Original: github.com/DarcyJProjects/embedded-controller (Darcy Johnson), Hardware unter
CERN-OHL-S v2. Geladen werden nur die Dateien, die CircuitXaminer liest (Altium-Projekt,
16 Schaltplanblätter, CubeMX-Konfiguration) — fest auf einen Commit, damit die Befunde
des Demos reproduzierbar bleiben.

    .venv\Scripts\python.exe example-projects\embedded-controller\fetch_cad.py
    .venv\Scripts\python.exe example-projects\embedded-controller\fetch_cad.py --from <Klon>

Ziel: example-projects/embedded-controller/cad_input/ (nicht versioniert), mit derselben
Ordnerstruktur wie im Original (Hardware/, Firmware/). `--from` kopiert aus einem schon
vorhandenen Klon statt herunterzuladen.
"""
import argparse
import os
import shutil
import sys
import urllib.parse
import urllib.request

COMMIT = "b1885055035afc1717a5c7924db6746dd222b1df"          # Stand 2026-10-08
BASE = f"https://raw.githubusercontent.com/DarcyJProjects/embedded-controller/{COMMIT}/"
HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "cad_input")
SHEETS = ("Main", "Power_Supply", "STM32_MCU", "RS485", "SPI_SD", "I2C_Isolator",
          "I2C_RTC_DS3231", "I2C_EEPROM_AT24C32", "I2C_Display", "I2C_PowerMonitor_INA226",
          "AIn_Isolator", "AOut_Isolator", "DIn_Isolator", "DOut_Isolator", "DOut_Relay",
          "BTN2_FactoryReset")
FILES = (["Hardware/stm32-plc.PrjPcb"] + [f"Hardware/{s}.SchDoc" for s in SHEETS]
         + ["Hardware/Main.PcbDoc",                 # Layout für den Bestückungsplan
            "Firmware/PLC Project.ioc", "LICENCE-CERN-OHL-S-2.0.txt"])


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
