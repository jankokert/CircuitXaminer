"""
digikey_prices.py - Preisstaffeln eines Bauteils von Digikey.

Die Keyword-Suche der „Product Information V4“-API (partsdb.digikey_client) liefert je
Treffer die Verpackungen (`ProductVariations`) mit Preisstaffel (`StandardPricing`),
Mindestmenge und Bestand. Preise in EUR (Locale des Clients). Dazu je Treffer der
Lebenszyklus (`status`, z.B. Active/Obsolete) und der Gesamtbestand (`stock`) — daraus
speist availability.py den Lieferstand der Bauteil-DB.

Nicht gewertet werden Digi-Reel (frei konfektionierte Rolle mit Rollengebühr) und
Marktplatz-Angebote fremder Händler.
"""
import re

from partsdb.digikey_client import extract_products

SKIP_PACKAGING = ("digi-reel",)        # Anfang des Verpackungsnamens, klein geschrieben


def norm(mpn):
    """MPN zum Vergleichen: nur Buchstaben und Ziffern, groß."""
    return re.sub(r"[^A-Za-z0-9]", "", str(mpn or "")).upper()


def pick_product(products, mpn):
    """(Treffer, exakt) zur MPN: zuerst die exakt gleiche Herstellernummer, sonst der
    erste Treffer, dessen Nummer mit der gesuchten beginnt (die Bauteil-DB führt
    Bestellschlüssel teils ohne Verpackungs-Endung); (None, False) ohne Treffer."""
    want = norm(mpn)
    if not want:
        return None, False
    prefix = None
    for p in products:
        have = norm(p.get("ManufacturerProductNumber"))
        if have == want:
            return p, True
        if prefix is None and have.startswith(want):
            prefix = p
    return prefix, False


def offers_of(product):
    """Angebote (pricing.py) eines Digikey-Treffers, eine je Verpackung."""
    out = []
    for v in product.get("ProductVariations") or ():
        packaging = ((v.get("PackageType") or {}).get("Name") or "").strip()
        if v.get("MarketPlace") or packaging.lower().startswith(SKIP_PACKAGING):
            continue
        breaks = [[b.get("BreakQuantity"), b.get("UnitPrice")]
                  for b in v.get("StandardPricing") or ()
                  if b.get("BreakQuantity") and b.get("UnitPrice") is not None]
        if not breaks:
            continue
        out.append({"sku": v.get("DigiKeyProductNumber") or "",
                    "packaging": packaging,
                    "moq": v.get("MinimumOrderQuantity") or 0,
                    "stock": v.get("QuantityAvailableforPackageType") or 0,
                    "breaks": breaks})
    return out


def result_of(response, mpn):
    """Ergebnis der Preisabfrage (pricing.py) aus einer Such-Antwort."""
    product, exact = pick_product(extract_products(response), mpn)
    if product is None:
        return {"found": False, "offers": []}
    return {"found": True, "exact": exact,
            "mpn": product.get("ManufacturerProductNumber") or "",
            "manufacturer": (product.get("Manufacturer") or {}).get("Name") or "",
            "status": (product.get("ProductStatus") or {}).get("Status") or "",
            "stock": product.get("QuantityAvailable") or 0,
            "offers": offers_of(product)}


def fetch(client, mpn):
    """Preise zu `mpn` abrufen; None bei einem HTTP-Fehler (nicht zwischenspeichern).
    RateLimitReached reicht der Client durch."""
    response = client.search(mpn, limit=10)
    if not response:
        return None
    return result_of(response, mpn)
