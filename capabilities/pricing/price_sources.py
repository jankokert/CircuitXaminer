"""
price_sources.py - Preise von den Lieferanten holen, mit Zwischenspeicher.

Zwei Einstiege für die Kalkulation (Stückliste, Art „Kalkulation“):

  lookup(supplier, mpns)              Preise zu Herstellernummern
  lookup_generic(supplier, items, …)  Herstellerteile mit Preis zu generischen Bauteilen
                                      (Suche über Kennwerte, generic_sourcing.py)

Je Lieferant ein Eintrag in `SUPPLIERS`; ein neuer Lieferant (Nexar/Octopart) braucht
einen Adapter mit `fetch(client, mpn)` wie digikey_prices und eine Zeile dort.

Zwischenspeicher: %APPDATA%\\CircuitXaminer\\price_cache.json, je Benutzer. Ein Preis
gilt `PRICE_CACHE_DAYS` Tage — ein erneutes Erzeugen der Kalkulation belastet das
Tageskontingent der API nicht. Auch „nicht gefunden“ wird gemerkt, ein HTTP-Fehler nicht.
"""
import json
import os
import time

from partsdb import userdirs
from partsdb.digikey_client import DigikeyClient, RateLimitReached

import digikey_prices
import generic_sourcing

# Interner Schalter: so viele Tage gilt ein zwischengespeicherter Preis.
PRICE_CACHE_DAYS = 7
# Interner Schalter: Pause zwischen zwei Abfragen in Sekunden (höflich gegenüber der API).
REQUEST_PAUSE = 0.2
MAX_MISSES = 3                         # so viele Fehlschläge in Folge beenden den Abruf
# Format der Einträge im Zwischenspeicher; ältere Einträge gelten als abgelaufen.
# Erhöhen, wenn ein Ergebnis neue Felder bekommt (2: status + stock je Treffer).
CACHE_FORMAT = 2

# Lieferant -> (Anzeigename, Client-Klasse, fetch(client, mpn),
#               fetch_generic(client, Regel, Kennwerte, enough) oder None)
SUPPLIERS = {
    "digikey": ("Digikey", DigikeyClient, digikey_prices.fetch, generic_sourcing.fetch),
}


def title(supplier):
    return SUPPLIERS[supplier][0] if supplier in SUPPLIERS else supplier


def cache_path():
    return str(userdirs.roaming() / "price_cache.json")


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, data):
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def _run(supplier, section, keys, fetch_one, label, refresh, progress, path, now):
    """Gemeinsamer Ablauf: Zwischenspeicher lesen, Fehlendes abrufen, speichern.
    `fetch_one(client, key)` liefert das Ergebnis oder None (HTTP-Fehler);
    `label(key)` den Text für den Fortschritt."""
    name, client_cls = SUPPLIERS[supplier][0], SUPPLIERS[supplier][1]
    path = path or cache_path()
    now = time.time() if now is None else now
    cache = _load(path)
    store = cache.setdefault(section, {})
    max_age = PRICE_CACHE_DAYS * 86400
    out = {"results": {}, "fetched": 0, "cached": 0, "failed": [], "stopped": None}
    todo = []
    for k in dict.fromkeys(k for k in keys if k):
        hit = store.get(k)
        if hit and not refresh and hit.get("format") == CACHE_FORMAT \
                and now - float(hit.get("time") or 0) < max_age:
            out["results"][k] = hit["data"]
            out["cached"] += 1
        else:
            todo.append(k)
    if not todo:
        return out
    client = client_cls()
    misses = 0
    try:
        for i, k in enumerate(todo):
            if progress and progress(i, len(todo), label(k)) is False:
                out["stopped"] = "abgebrochen"
                break
            if i:
                time.sleep(REQUEST_PAUSE)
            try:
                data = fetch_one(client, k)
            except RateLimitReached as e:
                out["stopped"] = str(e)
                break
            except OSError:                          # Zeitüberschreitung, Netz kurz weg
                data = None
            if data is None:
                out["failed"].append(label(k))
                misses += 1
                if misses >= MAX_MISSES:
                    out["stopped"] = f"{MAX_MISSES} Abfragen bei {name} in Folge fehlgeschlagen"
                    break
                continue
            misses = 0
            store[k] = {"time": now, "format": CACHE_FORMAT, "data": data}
            out["results"][k] = data
            out["fetched"] += 1
    finally:
        if out["fetched"]:
            _save(path, cache)
    return out


def lookup(supplier, mpns, refresh=False, progress=None, path=None, now=None):
    """Preise zu den MPNs. Rückgabe {results: {MPN: Ergebnis (pricing.py)}, fetched,
    cached, failed: [MPN mit HTTP-Fehler], stopped: Grund oder None (Kontingent
    aufgebraucht bzw. abgebrochen — der Rest fehlt in `results`)}.
    `refresh` übergeht den Zwischenspeicher; `progress(i, n, Text)` meldet den Fortschritt
    und bricht mit der Rückgabe False ab. partsdb.config.CredentialsMissing, wenn
    abgerufen werden muss und die Zugangsdaten fehlen."""
    fetch = SUPPLIERS[supplier][2]
    return _run(supplier, supplier, mpns, fetch, lambda k: k, refresh, progress, path, now)


def lookup_generic(supplier, items, rules, refresh=False, progress=None, path=None, now=None):
    """Herstellerteile zu generischen Bauteilen. `items` = {Schlüssel
    (generic_sourcing.key): (Gruppe, Kennwerte, Anzeigename)}; `rules` =
    knowledge/bom/generic_sourcing.yaml. Rückgabe wie `lookup`, `results` =
    {Schlüssel: [Kandidat (Preis-Ergebnis mit mpn, manufacturer, offers), …]}.
    Bauteile ohne Regel oder ohne die nötigen Kennwerte werden nicht gesucht; ein
    Lieferant ohne Kennwert-Suche liefert nichts."""
    fetch = SUPPLIERS[supplier][3]
    enough = int(rules.get("alternatives") or 3)
    todo = {k: v for k, v in items.items()
            if fetch and isinstance(rules.get(v[0]), dict)
            and generic_sourcing.searchable(rules[v[0]], v[1])}
    return _run(supplier, f"{supplier}:generic", list(todo),
                lambda client, k: fetch(client, rules[todo[k][0]], todo[k][1], enough),
                lambda k: todo[k][2], refresh, progress, path, now)
