"""
projectdocs.py - Dokumente eines Projekts (Originalschaltplan, Bestückungsplan …), ohne Qt.

Ein Projekt verknüpft Dokumente des Literatur-Katalogs über seine Schlüssel im Block
`documents:` der Projektdatei (project.cix):

    documents:
      - ESP32-EVB_Rev_L

Die Datei selbst verwaltet die Bibliothek (`doclibrary`: Ablage, sha256,
Download über `docfetch`). Die App zeigt die Dokumente im Navigator unter „Dokumente“,
je PDF-Seite ein Knoten, und sucht dort Bauteile per RefDes („Im Original zeigen“).

Die RefDes-Suche liest die Textschicht der PDF (PyMuPDF, je Datei einmal) und nimmt nur
ganze Wörter: R49 findet nicht R490. Gatter (U6A) und zusammengefasste Bauteile werden
über den Grundnamen gefunden (`refdes_candidates`).
"""
import os
import re

import doclibrary

KEY = "documents"                       # Block in project.cix
# Dokumentarten, in denen nach Bauteilen gesucht wird (Reihenfolge = Vorrang)
SEARCH_TYPES = ("schematic", "reference_schematic", "assembly_drawing")


def keys(manifest):
    """Katalogschlüssel der verknüpften Dokumente (Reihenfolge der Projektdatei, ohne
    Doppelte). Kein/kaputter Block -> []."""
    raw = (manifest or {}).get(KEY) or []
    if not isinstance(raw, list):
        return []
    return list(dict.fromkeys(str(k).strip() for k in raw
                              if isinstance(k, (str, int)) and str(k).strip()))


def label(key, doc):
    """Anzeigename: `short`, sonst `title`, sonst der Schlüssel; dazu die Revision."""
    if not doc:
        return str(key)
    name = doc.get("short") or doc.get("title") or str(key)
    return f"{name} (Rev. {doc['rev']})" if doc.get("rev") else str(name)


def resolve(manifest, catalog=None, page_count=None):
    """Verknüpfte Dokumente -> Liste von Dicts {key, doc, label, path, pages, url, known}.
    `path` = lokale Datei oder None (noch nicht geladen), `known` = Schlüssel steht im
    Katalog. `pages`: aus der lokalen Datei (`page_count(path)`), sonst aus `pdf.pages`
    des Katalogs, sonst 0."""
    catalog = doclibrary.load_catalog() if catalog is None else catalog
    out = []
    for key in keys(manifest):
        doc = catalog.get(key)
        path = doclibrary.local_path(doc) if doc else None
        pages = 0
        if path and page_count:
            try:
                pages = int(page_count(path) or 0)
            except Exception:                         # kaputte PDF: Zahl aus dem Katalog
                pages = 0
        if not pages and doc:
            pages = int((doc.get("pdf") or {}).get("pages") or 0)
        out.append({"key": key, "doc": doc, "label": label(key, doc), "path": path,
                    "pages": pages, "known": doc is not None,
                    "url": doclibrary.online_url(doc) if doc else None})
    return out


def searchable(entries):
    """Die Einträge, in denen nach Bauteilen gesucht wird: lokal vorhanden, nach Art
    (`SEARCH_TYPES`) geordnet, sonst in der Reihenfolge der Projektdatei."""
    rank = {t: i for i, t in enumerate(SEARCH_TYPES)}
    have = [e for e in entries if e.get("path")]
    return sorted(have, key=lambda e: rank.get((e.get("doc") or {}).get("type"), len(rank)))


# ---------------------------------------------------------------- RefDes in der PDF
def refdes_candidates(refdes, base=None):
    """Suchwörter für ein Bauteil, bestes zuerst: der RefDes selbst, dann der Grundname
    (Gatter U6A -> U6, zusammengefasster Stecker X3.3 -> X3)."""
    out = [refdes] if refdes else []
    if base and base not in out:
        out.append(base)
    return out


def match_words(words, refdes):
    """Fundstellen von `refdes` in einer Wortliste [(Seite, x0, y0, x1, y1, Text), …]:
    nur ganze Wörter (R49 ≠ R490), Groß-/Kleinschreibung egal; ein Gatter-Buchstabe
    dahinter zählt (Suche „RM3“ findet „RM3B“). Gleiche Stellen nur einmal.
    -> [(Seite, (x0, y0, x1, y1)), …] in Lesereihenfolge."""
    if not refdes:
        return []
    pat = re.compile(re.escape(refdes) + r"[A-Z]?", re.I)
    found, seen = [], set()
    for page, x0, y0, x1, y1, text in words:
        token = text.strip(",;:()[]")
        if not pat.fullmatch(token):
            continue
        spot = (page, round(x0), round(y0))
        if spot in seen:
            continue
        seen.add(spot)
        found.append((token.upper() != refdes.upper(), page, (x0, y0, x1, y1)))
    # exakte Treffer vor Gatter-Treffern, sonst Lesereihenfolge (sort ist stabil)
    return [(page, rect) for _gate, page, rect in sorted(found, key=lambda f: f[0])]


_WORDS = {}                              # Pfad -> (mtime, size, Wörter)


def words(path):
    """Alle Wörter der PDF als [(Seite, x0, y0, x1, y1, Text)], Koordinaten in Punkt
    (Ursprung oben links, wie die Seite gezeichnet wird). Je Datei zwischengespeichert."""
    st = os.stat(path)
    key = os.path.normcase(os.path.abspath(path))
    hit = _WORDS.get(key)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    import pymupdf
    pymupdf.TOOLS.mupdf_display_errors(False)
    out = []
    with pymupdf.open(path) as d:
        for i, page in enumerate(d):
            out += [(i, w[0], w[1], w[2], w[3], w[4]) for w in page.get_text("words")]
    _WORDS[key] = (st.st_mtime_ns, st.st_size, out)
    return out


def page_count(path):
    import pymupdf
    pymupdf.TOOLS.mupdf_display_errors(False)
    with pymupdf.open(path) as d:
        return d.page_count


def find_refdes(entries, refdes, base=None):
    """Bauteil in den Dokumenten suchen -> (Eintrag, Seite, [Rechtecke dieser Seite]) des
    ersten Treffers (Dokumente nach `searchable`, Suchwörter nach `refdes_candidates`)
    oder None."""
    for word in refdes_candidates(refdes, base):
        for e in searchable(entries):
            try:
                hits = match_words(words(e["path"]), word)
            except Exception:                         # Datei weg/kaputt: nächstes Dokument
                continue
            if hits:
                page = hits[0][0]
                return e, page, [r for p, r in hits if p == page]
    return None
