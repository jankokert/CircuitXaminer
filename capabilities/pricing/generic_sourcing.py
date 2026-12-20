"""
generic_sourcing.py - Herstellerteile für generische Bauteile finden.

Ein generisches Bauteil (Kennwerte im Bibliotheksnamen, keine MPN) wird beim Lieferanten
über seine Kennwerte gesucht: Keyword-Suche, dann jedes Ergebnis gegen die Kennwerte
geprüft. Welcher Kennwert wie streng passen muss, steht in
knowledge/bom/generic_sourcing.yaml (allgemeines Wissen, je Gruppe).

  keywords(rule, params)                 Suchtext
  matches(rule, params, product)         passt ein Digikey-Treffer zu den Kennwerten?
  candidates(rule, params, products)     passende Treffer als Preis-Ergebnisse (pricing.py)
  pick(results, need, limit)             je Hersteller das günstigste Teil, die `limit`
                                         günstigsten Hersteller

Reine Funktionen bis auf `fetch` (ein Abruf beim Lieferanten).
"""
import json

from partsdb.digikey_client import deepest_category, digikey_params, extract_products
from partsdb.digikey_values import parse_value

import digikey_prices
import pricing

EQUAL_TOLERANCE = 0.01                 # Regel `equal`: relative Abweichung
BOUND_TOLERANCE = 0.02                 # Regeln `min`/`max`: Rundung der Angabe (0,063 W = 1/16 W)
SEARCH_LIMIT = 50                      # Treffer je Abfrage (Höchstwert der API)
# Nur lagernde Teile des Lieferanten selbst (kein Marktplatz)
SEARCH_FILTERS = {"SearchOptions": ["InStock"], "MarketPlaceFilter": "ExcludeMarketPlace"}


def key(category, params):
    """Schlüssel eines generischen Bauteils (Zwischenspeicher): Gruppe + Kennwerte."""
    return f"{category}|" + json.dumps(params or {}, sort_keys=True, ensure_ascii=False)


def _keyword(value, spec):
    si = float(value) * float(spec.get("si") or 1)
    for threshold, divisor, unit in spec.get("keyword") or ():
        if si >= float(threshold):
            number = f"{float(f'{si / float(divisor):.6g}'):f}".rstrip("0").rstrip(".")
            return f"{number}{unit}"                 # ohne Exponent: 10000 pF, 0.033uF
    return str(value)


def _variants(value, spec):
    """Werte, mit denen ein Kennwert in den Suchtext geht: der geforderte und, bei einer
    Mindestanforderung mit Normreihe (`steps`, `steps_up`), die nächsthöheren Stufen —
    ein 0603-Widerstand mit 0,15 W findet sich auch unter 0,2 W und 0,25 W."""
    if not isinstance(value, (int, float)):
        return [value]
    higher = [s for s in spec.get("steps") or () if float(s) > float(value) * 1.001]
    return [value] + higher[:int(spec.get("steps_up") or 0)]


def keywords(rule, params):
    """Suchtexte aus den Vorlagen `digikey.keywords`, in Reihenfolge und ohne
    Wiederholung; Kennwerte, die dem Bauteil fehlen, fallen weg. Nennt eine Vorlage
    einen Kennwert mit Normreihe (`steps`), entsteht je Stufe ein Suchtext."""
    fields = rule.get("fields") or {}
    templates = (rule.get("digikey") or {}).get("keywords") or []
    out = []
    for template in [templates] if isinstance(templates, str) else templates:
        texts = [template]
        for name, spec in fields.items():
            value = params.get(name)
            if "{" + name + "}" not in template:
                continue
            words = [""] if value in (None, "") else [
                _keyword(v, spec) if isinstance(v, (int, float)) else str(v)
                for v in _variants(value, spec)]
            texts = [t.replace("{" + name + "}", w) for t in texts for w in words]
        for text in texts:
            text = " ".join(text.split())
            if text and text not in out:
                out.append(text)
    return out


def searchable(rule, params):
    """Trägt das Bauteil alle Kennwerte, ohne die nicht gesucht wird (`required`)?"""
    return all(params.get(f) not in (None, "") for f in rule.get("required") or ())


def _ignored(rule, params):
    """Kennwerte, die nicht geprüft werden, weil ein anderer 0 ist (`zero_ignores`)."""
    out = set()
    for field, others in (rule.get("zero_ignores") or {}).items():
        if params.get(field) == 0:
            out.update(others)
    return out


def _field_ok(spec, wanted, text):
    mode = spec.get("rule")
    if mode in ("starts", "contains"):
        wanted = str((spec.get("alias") or {}).get(str(wanted).upper(), wanted)).casefold()
        have = str(text or "").casefold()
        return have.startswith(wanted) if mode == "starts" else wanted in have
    have = parse_value(text)
    if have is None:
        return False
    want = float(wanted) * float(spec.get("si") or 1)
    if mode == "equal":
        return abs(have - want) <= EQUAL_TOLERANCE * abs(want)
    if mode == "max":
        return abs(have) <= abs(want) * (1 + BOUND_TOLERANCE)
    if mode == "min":
        return abs(have) >= abs(want) * (1 - BOUND_TOLERANCE)
    return False


def matches(rule, params, product):
    """Passt der Digikey-Treffer? Kategorie, lieferbarer Status und jeder Kennwert, den
    das Bauteil trägt."""
    dk = rule.get("digikey") or {}
    if deepest_category(product.get("Category")) != dk.get("category"):
        return False
    if product.get("Discontinued") or product.get("EndOfLife"):
        return False
    if ((product.get("ProductStatus") or {}).get("Status") or "Active") != "Active":
        return False
    have = digikey_params(product)
    ignored = _ignored(rule, params)
    for name, spec in (rule.get("fields") or {}).items():
        wanted = params.get(name)
        if wanted in (None, "") or name in ignored:
            continue
        if not _field_ok(spec, wanted, have.get(spec.get("parameter"))):
            return False
    return True


def candidates(rule, params, products):
    """Passende Treffer als Preis-Ergebnisse {found, exact, mpn, manufacturer, offers},
    nur solche mit Preis; je MPN einmal."""
    out, seen = [], set()
    for p in products:
        mpn = p.get("ManufacturerProductNumber") or ""
        if not mpn or mpn in seen or not matches(rule, params, p):
            continue
        offers = digikey_prices.offers_of(p)
        if offers:
            seen.add(mpn)
            out.append({"found": True, "exact": True, "mpn": mpn,
                        "manufacturer": (p.get("Manufacturer") or {}).get("Name") or "",
                        "offers": offers})
    return out


def pick(results, need, limit):
    """Bis zu `limit` Alternativen verschiedener Hersteller für den Bedarf `need`: je
    Hersteller das günstigste Teil, davon die günstigsten Hersteller. Teile, deren
    Mindestmenge der Bedarf erreicht, gehen vor."""
    best = {}
    for r in results or ():
        q = pricing.quote(r.get("offers"), need)
        if q is None:
            continue
        rank = (q["below_moq"], q["price"], r.get("mpn") or "")
        maker = r.get("manufacturer") or r.get("mpn")
        if maker not in best or rank < best[maker][0]:
            best[maker] = (rank, r)
    return [r for _rank, r in sorted(best.values(), key=lambda b: b[0])[:max(0, int(limit))]]


def fetch(client, rule, params, enough=3):
    """Kandidaten zu einem generischen Bauteil bei Digikey suchen: die Suchtexte der
    Reihe nach, bis `enough` verschiedene Hersteller gefunden sind. None bei einem
    HTTP-Fehler ohne jedes Ergebnis (nicht zwischenspeichern), [] wenn nichts passt."""
    if not searchable(rule, params):
        return []
    found, answered = {}, False
    for text in keywords(rule, params):
        response = client.search(text, limit=SEARCH_LIMIT, filters=SEARCH_FILTERS)
        if not response:
            continue
        answered = True
        for r in candidates(rule, params, extract_products(response)):
            found.setdefault(r["mpn"], r)
        if len({r["manufacturer"] for r in found.values()}) >= enough:
            break
    return list(found.values()) if answered else None
