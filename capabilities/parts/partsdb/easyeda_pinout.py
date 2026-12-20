"""
easyeda_pinout.py - Pinning einer MPN aus der EasyEDA/LCSC-Bibliothek holen.

Quelle ist die (inoffizielle, nicht dokumentierte) Schnittstelle des EasyEDA-Editors, die
auch easyeda2kicad nutzt: Suche MPN → LCSC-Nummer, dann Symbol + Footprint als JSON.
Abgelegt wird über partsdb.cli.set_pinout (Tabelle part_pinouts, nicht in der Grund-DB:
die Bibliothek gehört JLCEDA/EasyEDA und dient hier nur der Prüfung).

Die Schnittstelle sperrt nach einigen Dutzend Abrufen (HTTP 403 für alles). Darum: jeder
Abruf wird abgelegt (auch „nicht gefunden“), zwischen zwei Abrufen liegt eine Pause, und
eine Sperre bricht den Lauf ab (`Blocked`) — erneut versuchen später, nie umgehen.

Ergebnis von `fetch(mpn)`: None (nicht gefunden) oder
  {source_id: LCSC-Nummer, source_name: Titel, package: Footprint-Name,
   pins: {Pin-Nummer: Name} (Namen, die nur die Nummer wiederholen, entfallen),
   pads: [{num, pos: [x, y] mm von oben gesehen, size: [w, h] mm}], datasheet_url}
"""
from __future__ import annotations

import re
import time

SOURCE = "easyeda"
UNIT_MM = 0.254                          # EasyEDA-Einheit = 10 mil
_UID_LCSC = "0819f05c4eef4c71ace90d822a990e87"   # Bibliothek „LCSC“ (offizielle Teile)
_VERSION = "6.4.19.5"
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; CircuitXaminer)",
            "Accept": "application/json"}
PAUSE_S = 3.0


class Blocked(RuntimeError):
    """Die Schnittstelle verweigert den Zugriff (HTTP 403/429) — Lauf abbrechen."""


def _session():
    try:
        import truststore                 # Firmen-TLS-Interception (wie digikey_client)
        truststore.inject_into_ssl()
    except ImportError:
        pass
    import requests
    s = requests.Session()
    s.headers.update(_HEADERS)
    return s


def _flat(s) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


def _json(r):
    if r.status_code in (403, 429):
        raise Blocked(f"EasyEDA: HTTP {r.status_code}")
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        raise Blocked("EasyEDA: keine JSON-Antwort (Sperre?)")


# ── Auswerten (rein, testbar) ──────────────────────────────────────────────────

def hit_package(hit: dict) -> str | None:
    return (((hit.get("dataStr") or {}).get("head") or {}).get("c_para") or {}).get("package")


def pick_hit(hits: list[dict], mpn: str, accept=None) -> dict | None:
    """Treffer der Suche zur MPN: exakt (ohne Satzzeichen), sonst die Varianten, deren
    Titel mit der MPN beginnt (Bestellschlüssel unvollständig: SN74LV1T125 → …DCKR) oder
    die MPN mit dem Titel (Verpackungs-Suffix: BZM55B5V1-TR → BZM55B5V1). Mehrere
    Varianten: `accept(Gehäusename)` wählt die mit dem Gehäuse der Library (gleicher
    Grundtyp, gleiche Gehäusefamilie = gleiches Pinning); ohne `accept` nur ein
    eindeutiger Treffer. Sonst None (kein Rateschluss)."""
    want = _flat(mpn)
    hits = [h for h in hits if (h.get("lcsc") or {}).get("number")]
    exact = [h for h in hits if _flat(h.get("title")) == want]
    if exact:
        return exact[0]
    cand = [h for h in hits if _flat(h.get("title")).startswith(want)
            or (len(_flat(h.get("title"))) >= 5 and want.startswith(_flat(h.get("title"))))]
    if accept is not None:
        cand = [h for h in cand if accept(hit_package(h))]
        cand.sort(key=lambda h: len(_flat(h.get("title"))))
        return cand[0] if cand else None
    return cand[0] if len(cand) == 1 else None


def parse_pins(result: dict) -> dict:
    """{Pin-Nummer: Name} aus den Symbol-Pins (`P~…`, auch mehrteilige Symbole)."""
    shapes = list(((result.get("dataStr") or {}).get("shape")) or [])
    for sub in result.get("subparts") or []:
        shapes += ((sub.get("dataStr") or {}).get("shape")) or []
    pins = {}
    for s in shapes:
        if not s.startswith("P~"):
            continue
        seg = s.split("^^")
        head = seg[0].split("~")
        num = head[3] if len(head) > 3 else ""
        name = seg[3].split("~")[4] if len(seg) > 3 and len(seg[3].split("~")) > 4 else ""
        if num:
            pins[num] = "" if _flat(name) == _flat(num) else name
    return pins


def parse_pads(result: dict) -> tuple[str | None, list[dict]]:
    """(Footprint-Name, Pads) — Lage relativ zum Ursprung des Footprints in mm, y nach
    oben (EasyEDA zählt y nach unten: gespiegelt, sonst wäre jede Zelle spiegelverkehrt)."""
    pk = result.get("packageDetail") or {}
    ds = pk.get("dataStr") or {}
    head = ds.get("head") or {}
    x0, y0 = float(head.get("x") or 0), float(head.get("y") or 0)
    pads = []
    for s in ds.get("shape") or []:
        if not s.startswith("PAD~"):
            continue
        f = s.split("~")
        try:
            x, y, w, h = (float(v) for v in f[2:6])
        except ValueError:
            continue
        pads.append({"num": f[8], "shape": f[1],
                     "pos": [round((x - x0) * UNIT_MM, 4), round(-(y - y0) * UNIT_MM, 4)],
                     "size": [round(w * UNIT_MM, 4), round(h * UNIT_MM, 4)]})
    return pk.get("title") or (head.get("c_para") or {}).get("package"), pads


def parse_component(result: dict) -> dict:
    para = ((result.get("dataStr") or {}).get("head") or {}).get("c_para") or {}
    package, pads = parse_pads(result)
    return {"source_id": (result.get("lcsc") or {}).get("number") or para.get("Supplier Part"),
            "source_name": result.get("title"), "package": package,
            "pins": parse_pins(result), "pads": pads,
            "datasheet_url": para.get("link") or None}


# ── Abruf ──────────────────────────────────────────────────────────────────────

def search(mpn: str, session=None) -> list[dict]:
    s = session or _session()
    d = _json(s.post("https://easyeda.com/api/components/search", timeout=30, data={
        "type": 3, "doctype[]": 2, "uid": _UID_LCSC, "returnListStyle": "classifyarr",
        "wd": mpn, "version": _VERSION}))
    return (((d.get("result") or {}).get("lists")) or {}).get("lcsc") or []


def component(lcsc: str, session=None) -> dict:
    s = session or _session()
    d = _json(s.get(f"https://easyeda.com/api/products/{lcsc}/components",
                    params={"version": _VERSION}, timeout=30))
    return d.get("result") or {}


def fetch(mpn: str, session=None, accept=None) -> dict | None:
    s = session or _session()
    hit = pick_hit(search(mpn, s), mpn, accept)
    base = mpn.rsplit("-", 1)[0] if "-" in mpn else ""
    if not hit and len(_flat(base)) >= 5:          # Suche ohne Verpackungs-Suffix
        time.sleep(PAUSE_S)
        hit = pick_hit(search(base, s), mpn, accept)
    if not hit:
        return None
    time.sleep(PAUSE_S)
    res = component(hit["lcsc"]["number"], s)
    if not res.get("dataStr"):
        return None
    rec = parse_component(res)
    if not rec["pads"] and not rec["pins"]:
        return None
    return rec


def fetch_many(mpns, known=(), log=print, pause=PAUSE_S, accept=None, stop=None) -> dict:
    """Pinnings holen und ablegen; `known` = schon abgelegte MPNs (übersprungen),
    `accept` = {MPN: Funktion(Gehäusename) -> bool} zur Wahl der Variante, `stop` =
    Funktion, die vor jedem Abruf sagt, ob abgebrochen werden soll (App-Dialog).
    Rückgabe {ok, not_found, skipped, blocked: bool, stopped: bool, errors}."""
    from partsdb.cli import set_pinout
    s = _session()
    out = {"ok": [], "not_found": [], "skipped": [], "blocked": False, "stopped": False,
           "errors": []}
    for i, mpn in enumerate(dict.fromkeys(mpns)):
        if mpn in known:
            out["skipped"].append(mpn)
            continue
        if stop and stop():
            out["stopped"] = True
            break
        if i:
            time.sleep(pause)
        try:
            rec = fetch(mpn, s, (accept or {}).get(mpn))
        except Blocked as e:
            log(f"{mpn}: {e} — Abbruch, später erneut versuchen")
            out["blocked"] = True
            break
        except Exception as e:                     # Netz: dieses Teil auslassen
            log(f"{mpn}: {type(e).__name__}: {e}")
            out["errors"].append(mpn)
            continue
        set_pinout(mpn, SOURCE, rec)
        (out["ok"] if rec else out["not_found"]).append(mpn)
        log(f"{mpn}: " + (f"{rec['source_id']} {rec['package']} ({len(rec['pads'])} Pads)"
                          if rec else "nicht gefunden"))
    return out
