"""
availability.py - Lieferstand (Bestand + Lebenszyklus) der Library-Bauteile aktualisieren.

Nutzt denselben Abruf wie die Kalkulation der Stückliste (price_sources.lookup, mit dem
Zwischenspeicher je Benutzer): ein Preis-Ergebnis trägt je Treffer `status` (Active,
Obsolete, …) und `stock`. Geschrieben wird ausschließlich über die Bauteil-DB-API
(partsdb.cli.set_availability).

  records(results)             Preis-Ergebnisse -> {MPN: {stock, lifecycle_status}}
  refresh_library(…)           alle angereicherten Library-Teile abfragen und eintragen

Nur exakte Treffer zählen: ein Treffer, der lediglich mit der MPN beginnt (andere
Verpackung/Variante), sagt über den Lieferstand der gesuchten Nummer nichts sicher aus.
"""
from partsdb import cli as partsdb_cli

import price_sources


def records(results):
    """{MPN: {stock, lifecycle_status}} aus den Ergebnissen von price_sources.lookup.
    Nicht gefunden → Bestand 0, Status unverändert; Vorsilben-Treffer → übergangen."""
    out = {}
    for mpn, res in (results or {}).items():
        if not res or not res.get("found"):
            out[mpn] = {"stock": 0, "lifecycle_status": None}
        elif res.get("exact") and "stock" in res:
            out[mpn] = {"stock": int(res.get("stock") or 0),
                        "lifecycle_status": res.get("status") or None}
    return out


def refresh_library(supplier="digikey", customer=None, refresh=False, progress=None):
    """Lieferstand aller angereicherten Library-Teile holen und in die Bauteil-DB
    schreiben. Rückgabe = Ergebnis von price_sources.lookup ohne `results`, dazu
    `parts` (abgefragte MPNs), `updated` (geschriebene Zeilen), `obsolete` und
    `no_stock` (MPN-Listen nach dem neuen Stand). `progress(i, n, Text)` wie bei lookup;
    partsdb.config.CredentialsMissing, wenn abgerufen werden muss und Zugangsdaten fehlen."""
    mpns = partsdb_cli.library_mpns(customer)
    res = price_sources.lookup(supplier, mpns, refresh=refresh, progress=progress)
    recs = records(res.pop("results"))
    res["parts"] = len(mpns)
    res["updated"] = partsdb_cli.set_availability(recs)
    res["obsolete"] = sorted(m for m, r in recs.items()
                             if (r["lifecycle_status"] or "").lower()
                             in partsdb_cli.OBSOLETE_STATUSES)
    res["no_stock"] = sorted(m for m, r in recs.items() if not r["stock"])
    return res


def summary(res):
    """Ergebnis von refresh_library als Textzeilen für eine Meldung."""
    lines = [f"{res['updated']} von {res['parts']} Library-Bauteilen aktualisiert "
             f"({res['fetched']} abgefragt, {res['cached']} aus dem Zwischenspeicher)."]
    if res["obsolete"]:
        lines.append(f"Obsolet: {len(res['obsolete'])}")
    if res["no_stock"]:
        lines.append(f"Ohne Bestand: {len(res['no_stock'])}")
    if res["failed"]:
        lines.append(f"Abfrage fehlgeschlagen: {', '.join(res['failed'][:10])}"
                     + (" …" if len(res["failed"]) > 10 else ""))
    if res["stopped"]:
        lines.append(f"Abgebrochen: {res['stopped']} — der Rest folgt beim nächsten Lauf.")
    return lines
