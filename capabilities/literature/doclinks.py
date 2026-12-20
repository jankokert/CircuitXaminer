"""
doclinks.py - Bauteil <-> Dokument (n:m): welche Dokumente gelten für ein Bauteil?

Ein Bauteil hat oft mehrere Dokumente (Varianten-Datenblatt, Serien-Datenblatt,
Gehäusezeichnung, Ex-Bescheinigung …), und ein Dokument gilt oft für viele MPNs
(TLV803E/809E/810E in allen Schwellen und Gehäusen). Die Zuordnung ist kuratiertes Wissen
und steht deshalb im Katalog (`knowledge/documents.yaml`), nicht in der Bauteil-DB:

    role: series                       # was das Dokument FÜR das Bauteil ist (ROLES)
    applies_to:                        # Selektoren, ein Treffer genügt (SELECTORS)
      - mpn: "ABS06-107-32.768KHZ-T"   # exakt (normalisiert: Großschrift, ohne Leerzeichen)
      - mpn_glob: "TLV803E*"           # Muster über die Bestellnummer
      - base_product: "AD7124"         # Digikey base_product_number (Spalte der Bauteil-DB)
      - series: "ABS06"                # Digikey series (Spalte der Bauteil-DB)

`group_of` bestimmt daraus die Gruppe des Bauteilagenten (Ordner im Team-Verzeichnis).
`docs_for_part` liefert die Treffer sortiert nach Rolle (ROLES-Reihenfolge = Rang für
„Datenblatt öffnen“) und Genauigkeit des Selektors; `via` sagt, worüber es kam.
"""
import fnmatch

# Rolle eines Dokuments zum Bauteil, in Rang-Reihenfolge.
ROLES = ("product", "series", "reference_manual", "errata", "drawing", "packaging",
         "certificate", "application_note", "reference_schematic")
ROLE_LABELS = {"product": "Datenblatt", "series": "Serien-Datenblatt",
               "reference_manual": "Referenzhandbuch", "errata": "Errata",
               "drawing": "Zeichnung", "packaging": "Verpackung",
               "certificate": "Bescheinigung", "application_note": "Applikationsschrift",
               "reference_schematic": "Referenzschaltplan"}
# Selektoren, genauester zuerst.
SELECTORS = ("mpn", "mpn_glob", "base_product", "series")
_ROW_FIELD = {"base_product": "base_product_number", "series": "series"}


def norm(text):
    """MPN-/Namensvergleich: Großschrift, ohne Leerzeichen."""
    return "".join(str(text or "").split()).upper()


def _hit(sel, value, mpns, row):
    want = norm(value)
    if not want:
        return False
    if sel == "mpn":
        return want in mpns
    if sel == "mpn_glob":
        return any(fnmatch.fnmatchcase(m, want) for m in mpns)
    return bool(row) and norm(row.get(_ROW_FIELD[sel])) == want


def match(doc, mpns, row=None):
    """Genauester Selektor, über den `doc` für das Bauteil gilt, oder None.
    `mpns`: MPN oder Liste von MPN-Kandidaten; `row`: DB-Zeile (für base_product/series,
    deren `mpn` zählt mit)."""
    if isinstance(mpns, str):
        mpns = [mpns]
    cand = {norm(m) for m in (mpns or []) if norm(m)}
    if row and norm(row.get("mpn")):
        cand.add(norm(row.get("mpn")))
    best = None
    for item in (doc or {}).get("applies_to") or []:
        if not isinstance(item, dict):
            continue
        for sel, value in item.items():
            if sel in SELECTORS and _hit(sel, value, cand, row):
                if best is None or SELECTORS.index(sel) < SELECTORS.index(best):
                    best = sel
    return best


def _rank(role):
    return ROLES.index(role) if role in ROLES else len(ROLES)


def docs_for_part(mpns, row=None, catalog=None):
    """Alle Dokumente eines Bauteils: [{key, doc, role, via}], sortiert nach Rolle, dann
    Genauigkeit des Selektors, dann Schlüssel."""
    out = []
    for key, doc in (catalog or {}).items():
        via = match(doc, mpns, row)
        if via:
            out.append({"key": key, "doc": doc, "role": doc.get("role"), "via": via})
    out.sort(key=lambda d: (_rank(d["role"]), SELECTORS.index(d["via"]), d["key"]))
    return out


def parts_for_doc(doc, rows):
    """Umkehrung: die DB-Zeilen, für die `doc` gilt."""
    return [r for r in rows if match(doc, [], r)]


def validate_entry(doc):
    """Formfehler der Zuordnung eines Katalog-Eintrags (leer = in Ordnung)."""
    out = []
    role, sels = doc.get("role"), doc.get("applies_to")
    if role is not None and role not in ROLES:
        out.append(f"unbekannte role {role!r} (erlaubt: {', '.join(ROLES)})")
    if sels and not role:
        out.append("applies_to ohne role")
    for item in sels or []:
        if not isinstance(item, dict) or not item:
            out.append(f"applies_to-Eintrag {item!r} ist kein Selektor")
            continue
        for sel in item:
            if sel not in SELECTORS:
                out.append(f"unbekannter Selektor {sel!r} (erlaubt: {', '.join(SELECTORS)})")
    for param, at in (doc.get("params") or {}).items():
        if isinstance(at, dict) and "mpn_glob" in at and not sels:
            out.append(f"params.{param}: mpn_glob ohne applies_to")
    return out


def group_of(doc, rows):
    """Gruppe des Bauteilagenten für die Ablage im Team-Verzeichnis: explizites `group:` im
    Katalog, sonst die häufigste Gruppe der DB-Zeilen, für die das Dokument gilt; None,
    wenn keine passt."""
    if doc.get("group"):
        return doc["group"]
    counts = {}
    for r in parts_for_doc(doc, rows):
        if r.get("category"):
            counts[r["category"]] = counts.get(r["category"], 0) + 1
    return max(counts, key=lambda c: (counts[c], c)) if counts else None
