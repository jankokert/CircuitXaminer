"""
lcsc_client.py - Produktdaten von LCSC (Distributor, viele asiatische Hersteller und
Nachbauten, die DigiKey nicht führt).

LCSC hat keine öffentliche Schnittstelle; gelesen wird die JSON-Antwort, die auch die
Produktseite lädt (Abruf vom Anwender freigegeben, 2026-12-19). Die Volltextsuche von LCSC
steht hinter einer Bot-Abwehr und wird nicht benutzt: MPN → LCSC-Nummer geht über die
Bauteilsuche von EasyEDA (`easyeda_pinout.search`, dieselbe Bibliothek), danach EIN Abruf
des Produkts.

Anfragen moderat halten: jede Antwort liegt im Zwischenspeicher je Benutzer
(%LOCALAPPDATA%\\<App>\\lcsc_cache\\, eine Datei je Suche bzw. LCSC-Nummer), zwischen zwei
Abrufen liegen mindestens PAUSE_S, und eine Sperre (HTTP 403/429, HTML statt JSON) bricht
ab (`Blocked`) — erneut versuchen später, nie umgehen.

`find(mpn)` -> LCSC-Nummer oder None, `product(code)` -> Produktdaten (dict, wie LCSC sie
liefert: productModel, brandNameEn, catalogName, encapStandard, paramVOList, pdfUrl …).
"""
from __future__ import annotations

import json
import re
import time

from partsdb import easyeda_pinout as easyeda
from partsdb.easyeda_pinout import Blocked
from partsdb.userdirs import local

SOURCE = "lcsc"
PAUSE_S = 3.0
_DETAIL = "https://wmsc.lcsc.com/ftps/wm/product/detail"
PRODUCT_URL = "https://www.lcsc.com/product-detail/{code}.html"
_last = [0.0]                            # Zeitpunkt des letzten Abrufs (Prozess)


def cache_dir():
    d = local() / "lcsc_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cached(name: str, fetch):
    """Antwort aus dem Zwischenspeicher, sonst `fetch()` mit Pause davor; abgelegt wird
    auch „nicht gefunden“ (None), damit dieselbe Frage nicht wiederholt wird."""
    path = cache_dir() / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    wait = PAUSE_S - (time.monotonic() - _last[0])
    if wait > 0:
        time.sleep(wait)
    try:
        data = fetch()
    finally:
        _last[0] = time.monotonic()
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def find(mpn: str, session=None) -> str | None:
    """LCSC-Nummer (C…) zur MPN über die EasyEDA-Bauteilsuche: exakter Treffer oder eine
    eindeutige Variante (`easyeda_pinout.pick_hit`), sonst None — kein Rateschluss."""
    mpn = str(mpn or "").strip()
    if not mpn:
        return None
    hits = _cached("search_" + mpn, lambda: [
        {"title": h.get("title"), "lcsc": {"number": (h.get("lcsc") or {}).get("number")}}
        for h in easyeda.search(mpn, session)])
    hit = easyeda.pick_hit(hits, mpn)
    return (hit or {}).get("lcsc", {}).get("number")


def product(code: str, session=None) -> dict | None:
    """Produktdaten zur LCSC-Nummer, None ohne Produkt."""
    def fetch():
        s = session or easyeda._session()
        r = s.get(_DETAIL, params={"productCode": code}, timeout=30)
        if r.status_code in (403, 429):
            raise Blocked(f"LCSC: HTTP {r.status_code}")
        r.raise_for_status()
        try:
            d = r.json()
        except ValueError:
            raise Blocked("LCSC: keine JSON-Antwort (Sperre?)")
        return d.get("result") if d.get("code") == 200 else None
    return _cached(code, fetch)
