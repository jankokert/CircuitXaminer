#!/usr/bin/env python3
"""
skills/verify/iecex_check.py

Deterministischer Abgleich der hinterlegten Ex-Zertifikatsnummern gegen das
IECEx On-Line Certificate System (OCS, iecex.com). KEIN Auto-Scrape und keine
KI: der Helfer bestätigt nur den *Fakt* eines Zertifikats bzw. bereitet die
Prüfung vor - Werte werden nie aus dem Web übernommen.

Warum kein automatischer Volltext-Abgleich:
Die OCS-Trefferliste wird client-seitig (JavaScript) gerendert; der Server
liefert im HTML keine durchsuchbaren Ergebnisdaten. Eine "gefunden/nicht
gefunden"-Aussage per HTML-Scrape wäre daher nicht verlässlich. Statt etwas zu
behaupten, erzeugt der Helfer den exakten, klickbaren OCS-Suchlink und stuft die
Nummer ein - der Mensch bestätigt am Zertifikat. Das ist die ehrliche Antwort auf
"wo prüfe ich IECEx verlässlich": es gibt keine belastbare Such-API dafür.

Einstufung je Bauteil:
  - keine Nummer hinterlegt        -> UNBESTÄTIGT (ex_certificate leer)
  - ATEX/UKEX/PTB-Nummer            -> OCS NICHT ZUSTÄNDIG (kein IECEx-Schema)
  - Nummer im IECEx-Format          -> OCS-LINK erzeugt, dort bestätigen

Nutzung:
  python skills/verify/iecex_check.py --all
  python skills/verify/iecex_check.py --mpn ISO7021DR --mpn CNY65EXI
"""
import argparse
import sys
from pathlib import Path
from urllib.parse import urlencode

try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    print("Hinweis: 'truststore' nicht installiert - die OCS-Erreichbarkeitsprüfung "
          "kann im Firmennetz an der TLS-Prüfung scheitern (pip install truststore).")

import requests  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
from partsdb.cli import query  # noqa: E402

OCS_SEARCH = "https://www.iecex.com/search-results/"

# Eine Nummer gilt als IECEx-Nummer, wenn sie mit "IECEx" beginnt. ATEX-/UKEX-/
# PTB-Nummern (z.B. "PTB 03 ATEX 2033 U") deckt das OCS nicht ab - dafür sind die
# nationalen/EU-Systeme der benannten Stellen zuständig.
def classify(cert: str | None, scheme: str | None) -> str:
    cert = (cert or "").strip()
    if not cert:
        return "empty"
    if cert.upper().startswith("IECEX"):
        return "iecex"
    return "other_scheme"


def ocs_reachable() -> bool:
    try:
        r = requests.get(OCS_SEARCH, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        return r.status_code == 200
    except requests.RequestException:
        return False


def ocs_link(cert: str) -> str:
    return OCS_SEARCH + "?" + urlencode({"Search": cert})


def load_parts(mpns: list[str]) -> list[dict]:
    if mpns:
        rows = []
        for m in mpns:
            rows.extend(r for r in query() if r["mpn"] == m)
        return rows
    # --all: alle als Ex gekennzeichneten Bauteile.
    return query(where=["ex_approved=1"])


def main() -> None:
    parser = argparse.ArgumentParser(description="IECEx-Zertifikate der Ex-Bauteile prüfen/vorbereiten")
    parser.add_argument("--mpn", action="append", default=[], help="Gezielt (mehrfach angebbar)")
    parser.add_argument("--all", action="store_true", help="Alle Bauteile mit ex_approved=1")
    args = parser.parse_args()

    if not args.mpn and not args.all:
        parser.error("Bitte --all oder mindestens ein --mpn angeben.")

    parts = load_parts(args.mpn)
    if not parts:
        print("Keine passenden Ex-Bauteile in der DB.")
        return

    reachable = ocs_reachable()
    print(f"IECEx-OCS erreichbar: {'ja' if reachable else 'NEIN (offline/geblockt)'}\n")

    confirmed_missing, needs_check, not_applicable = [], [], []
    for p in parts:
        params = p.get("params", {})
        cert = params.get("ex_certificate")
        scheme = params.get("ex_scheme")
        kind = classify(cert, scheme)
        mpn = p["mpn"]

        if kind == "empty":
            confirmed_missing.append(mpn)
            print(f"  [UNBESTÄTIGT] {mpn:16s} keine Zertifikatsnummer hinterlegt "
                  f"(ex_scheme={scheme or '-'}) -> Nummer aus Datenblatt/Zertifikat nachtragen")
        elif kind == "other_scheme":
            not_applicable.append(mpn)
            print(f"  [OCS N/A]     {mpn:16s} '{cert}' ist kein IECEx-Zertifikat "
                  f"(Schema {scheme or '-'}); OCS deckt nur IECEx ab")
        else:
            needs_check.append(mpn)
            print(f"  [OCS-LINK]    {mpn:16s} '{cert}'")
            print(f"                {ocs_link(cert)}")

    print(f"\nZusammenfassung: {len(needs_check)} per OCS-Link zu bestätigen, "
          f"{len(not_applicable)} nicht IECEx, {len(confirmed_missing)} ohne Nummer.")
    if confirmed_missing:
        print("Ohne Zertifikatsnummer bleibt die Ex-Angabe unbestätigt - bitte in "
              "data/ex_parts.yaml nachtragen und erneut importieren.")


if __name__ == "__main__":
    main()
