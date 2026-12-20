"""
lcsc_enrich.py - Bauteile über LCSC anreichern, wenn DigiKey sie nicht führt (asiatische
Hersteller, Nachbauten: SIT1050T, CH340X, WPM2015 …).

Ein LCSC-Produkt (partsdb/lcsc_client.py) wird auf das DigiKey-Vokabular übersetzt
(`to_product`, Tabelle `lcsc` in knowledge/digikey_map.json); danach laufen Gruppe,
Kennwerte und Schreiben genau wie bei DigiKey (`prepare_product`, `write_result` mit
source „lcsc“). Ein LCSC-Treffer zählt nur, wenn die MPN exakt bzw. eindeutig zur
gesuchten passt (`lcsc_client.find`) — kein Rateschluss.

    .venv\\Scripts\\python.exe capabilities\\parts\\skills\\enrich\\lcsc_enrich.py <MPN> … [--dry-run]
    … lcsc_enrich.py <HTN> --lcsc C382138     LCSC-Nummer ausdrücklich an die HTN binden
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from partsdb import lcsc_client  # noqa: E402

LIFECYCLE = {"normal": "Active", "notRecommended": "Not For New Designs",
             "discontinued": "Obsolete", "stop_product": "Obsolete"}
_NUM_LIST = re.compile(r"^[-+±]?[\d.]+\s*[a-zA-Zµ°]*(\s*;\s*[-+±]?[\d.]+\s*[a-zA-Zµ°]*)+$")


def _value(text) -> str:
    """LCSC-Schreibweise an DigiKey angleichen: ℃ -> °C, Ω -> Ohm, Bereich mit ' ~ ',
    Aufzählung mit ', '. Eine Liste einzelner Zahlenwerte („3.3V;5V“: zulässige Werte,
    kein Bereich) bleibt leer — daraus keine Grenzen raten."""
    s = str(text or "").strip()
    if _NUM_LIST.match(s):
        return ""
    s = re.sub(r"\s*;\s*", ", ", s)
    s = s.replace("℃", "°C").replace("Ω", "Ohm").replace("～", "~")
    return " ~ ".join(p.strip() for p in s.split("~")) if "~" in s else s


def to_product(lc: dict, lmap: dict) -> dict:
    """LCSC-Produkt -> DigiKey-förmiges Produkt (die Felder, die prepare_product und
    build_record lesen). Unbekannter Katalog: Kategorie = LCSC-Katalog (hat dann keine
    Gruppe -> NO_GROUP)."""
    catalog = lc.get("catalogName") or ""
    pmap = dict((lmap.get("parameters") or {}).get("_common") or {})
    pmap.update((lmap.get("parameters") or {}).get(catalog) or {})
    params = []
    for p in lc.get("paramVOList") or []:
        val = _value(p.get("paramValueEn"))
        if not val or val == "-":
            continue
        for dk_name in pmap.get(p.get("paramNameEn") or "", []):
            params.append({"ParameterText": dk_name, "ValueText": val})
    if lc.get("encapStandard"):
        for dk_name in ("Supplier Device Package", "Package / Case"):
            params.append({"ParameterText": dk_name, "ValueText": lc["encapStandard"]})
    code = lc.get("productCode")
    return {
        "ManufacturerProductNumber": lc.get("productModel"),
        "Manufacturer": {"Name": lc.get("brandNameEn")},
        "Category": {"Name": (lmap.get("catalogs") or {}).get(catalog) or catalog},
        "Description": {"ProductDescription": lc.get("productDescEn") or lc.get("productNameEn")},
        "DatasheetUrl": lc.get("pdfUrl"),
        "ProductUrl": lcsc_client.PRODUCT_URL.format(code=code) if code else None,
        "ProductStatus": {"Status": LIFECYCLE.get(lc.get("productCycle"), lc.get("productCycle"))},
        "Parameters": params,
        "_lcsc": code,
    }


def lookup(mpn: str, dk_map: dict, session=None, code: str | None = None) -> dict:
    """Eine HTN bei LCSC nachschlagen und aufbereiten, OHNE zu schreiben. Rückgabe wie
    digikey_enrich.prepare_product plus source „lcsc“ und lcsc (LCSC-Nummer). `code` =
    vom Anwender gewählte LCSC-Nummer (HTN heißt bei LCSC anders, Suche mehrdeutig)."""
    import digikey_enrich as dk
    code = code or lcsc_client.find(mpn, session)
    lc = lcsc_client.product(code, session) if code else None
    if not lc:
        return {"mpn": mpn, "status": dk.NOT_FOUND, "record": None, "dk_mpn": None,
                "dk_category": None, "category": None, "unmapped": [], "source": "lcsc",
                "lcsc": code, "note": f"Kein LCSC-Treffer für '{mpn}'."}
    res = dk.prepare_product(to_product(lc, dk_map.get("lcsc") or {}), mpn, dk_map)
    res.update(source="lcsc", lcsc=code)
    if res["status"] == dk.NO_GROUP:
        res["note"] = f"LCSC-Katalog '{lc.get('catalogName')}' ({code}) hat bei uns keine Gruppe."
    return res


def enrich(mpn: str, *, dk_map: dict | None = None, library_part: dict | None = None,
           dry_run: bool = False, session=None, code: str | None = None) -> dict:
    """EIN Bauteil über LCSC anreichern und schreiben (status wie digikey_enrich); `code`
    wie bei `lookup`."""
    import digikey_enrich as dk
    dk_map = dk_map or dk.load_map()
    res = lookup(str(mpn or "").strip(), dk_map, session, code)
    res.update(relation=None, linked=0)
    if res["status"]:
        return res
    res["relation"] = dk.mpn_relation(mpn, res["dk_mpn"])
    return dk.write_result(res, library_part, dry_run)


def enrich_first(candidates, **kw) -> dict | None:
    """Die Kandidaten der Reihe nach bei LCSC; das erste Ergebnis mit Datensatz bzw. mit
    bekannter LCSC-Nummer (dann NO_GROUP) gilt, sonst None. Eine Sperre bricht ab (None)."""
    for cand in [c for c in (str(c or "").strip() for c in candidates) if c]:
        try:
            res = enrich(cand, **kw)
        except lcsc_client.Blocked:
            return None
        if res.get("record") is not None or res.get("lcsc"):
            return res
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mpns", nargs="+")
    ap.add_argument("--lcsc", help="LCSC-Nummer (C…) ausdrücklich an die HTN binden "
                    "(nur mit einer MPN), wenn LCSC das Teil anders benennt")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.lcsc and len(a.mpns) != 1:
        ap.error("--lcsc gilt für genau eine MPN")
    import digikey_enrich as dk
    for mpn in a.mpns:
        try:
            res = enrich(mpn, dry_run=a.dry_run, code=a.lcsc)
        except lcsc_client.Blocked as e:
            print(f"{mpn}: {e} — Abbruch, später erneut versuchen")
            return 1
        print(dk.describe(res))
        if res.get("unmapped"):
            print("   nicht abgebildet:", ", ".join(res["unmapped"]))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())
