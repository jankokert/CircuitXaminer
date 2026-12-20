"""
pricing.py - Staffelpreise: welcher Stückpreis gilt bei welchem Bedarf.

Reine Funktionen, ohne Netz und ohne Dateien. Ein Lieferant bietet ein Bauteil in
mehreren Verpackungen an (Gurtabschnitt, Rolle …), jede mit eigener Mindestmenge und
eigener Preisstaffel. Ein **Angebot** ist ein dict

    {"sku": Bestellnummer des Lieferanten, "packaging": "Cut Tape (CT)",
     "moq": Mindestmenge, "stock": Bestand, "breaks": [[ab Menge, Stückpreis], …]}

Das Ergebnis einer Preisabfrage je MPN (`price_sources.lookup`) ist

    {"found": bool, "mpn": MPN beim Lieferanten, "manufacturer": …, "exact": bool
     (False = nur der Anfang der MPN stimmt überein), "offers": [Angebot, …]}

Preislogik (Staffelpreis): Bedarf = Menge je Platine × Losgröße; es gilt der Preis der
höchsten Staffel, die der Bedarf erreicht. Unter den Verpackungen gewinnt die mit dem
kleinsten Stückpreis, deren Mindestmenge der Bedarf erreicht. Erreicht er keine, gilt die
kleinste Staffel der Verpackung mit der kleinsten Mindestmenge — gekennzeichnet
(`below_moq`), weil dann mehr gekauft werden muss, als gebraucht wird.
"""


def clean_breaks(breaks):
    """Staffel als aufsteigende Liste [(ab Menge, Stückpreis)], ohne unbrauchbare Einträge."""
    out = []
    for entry in breaks or ():
        try:
            qty, price = int(entry[0]), float(entry[1])
        except (TypeError, ValueError, IndexError):
            continue
        if qty > 0 and price >= 0:
            out.append((qty, price))
    return sorted(out)


def unit_price(breaks, qty):
    """Stückpreis bei Abnahme von `qty`: Preis der höchsten Staffel ≤ qty; None, wenn
    `qty` die kleinste Staffel nicht erreicht (oder es keine Staffel gibt)."""
    price = None
    for q, p in clean_breaks(breaks):
        if q > qty:
            break
        price = p
    return price


def min_quantity(offer):
    """Kleinste bestellbare Menge eines Angebots: Mindestmenge, mindestens die erste Staffel."""
    breaks = clean_breaks(offer.get("breaks"))
    first = breaks[0][0] if breaks else 0
    return max(int(offer.get("moq") or 0), first)


def quote(offers, need):
    """Günstigstes Angebot für den Bedarf `need`.
    Rückgabe {price, offer, below_moq} oder None (kein Angebot mit Preis)."""
    priced = [o for o in offers or () if clean_breaks(o.get("breaks"))]
    if not priced or need <= 0:
        return None
    best = None
    for o in priced:
        if need < min_quantity(o):
            continue
        p = unit_price(o["breaks"], need)
        if p is not None and (best is None or p < best["price"]):
            best = {"price": p, "offer": o, "below_moq": False}
    if best:
        return best
    o = min(priced, key=min_quantity)
    return {"price": clean_breaks(o["breaks"])[0][1], "offer": o, "below_moq": True}
