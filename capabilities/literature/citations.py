"""
citations.py - Fundstellen der Factsheets am PDF nachprüfen und den Bereich finden.

Factsheets nennen ihre Quellen menschenlesbar (`sources: [{cite, at: {page, section|chapter|
table|figure|ref|equation}, quote?, note?}]`, Plan docs/quellen-nachweis-plan.md B2/B4).
Hier wird die Stelle beim Nachsehen aus dieser Angabe GESUCHT, nie als Koordinate
gespeichert:

- `quote`          → der Satz auf der Seite (Leerraum, Zeilenumbruch, Silbentrennung,
                     Ligaturen egal; notfalls in Teilstücken);
- `table`/`figure` → die Beschriftung „Table 7-1“ / „Figure 51-1“ (auch „Tab.“, „Fig.“,
                     „Abb.“, „Tabelle“) bzw. ein Titel; bei Tabellen dazu die Tabelle
                     darunter (`find_tables`), bei Abbildungen die Grafik daneben;
- `section`/`chapter` → die Überschrift (Nummer und/oder Titel);
- sonst nur die Seite.

Gesucht wird zuerst auf der angegebenen Seite, dann eine Seite daneben. Seitenzählung:
`page` ist die gedruckte Seite, PDF-Seite = page + `page_offset` aus dem Katalog
(wie `bibliography._with_page`).

`locate` ist die Funktion für den Betrachter (Etappe E2); `check` und die Kommandozeile
sind der Quellen-Prüfer (B4) — ein Werkzeug, kein Checker:

    python capabilities/literature/citations.py [<factsheet.yaml> …] [--all] [--summary]
                                                [--library <Ordner>]
"""
import argparse
import glob
import os
import re
import sys
import unicodedata

LITERATURE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(LITERATURE))
FACTSHEETS = os.path.join(REPO, "knowledge", "factsheets")
for _p in (LITERATURE, os.path.join(REPO, "capabilities", "schematic")):
    if _p not in sys.path:
        sys.path.append(_p)

import doclibrary                                    # noqa: E402
from factsheet_labels import entry_label            # noqa: E402  (wie Dock „Factsheet“)
import yamlio                                        # noqa: E402

# Ergebnis je Quelle (Reihenfolge = Anzeige in der Übersicht)
OK = "belegt"
PAGE_ONLY = "nur Seite"                  # Seite vorhanden, kein Locator zum Nachsehen
NO_PAGE = "ohne Seite"                   # weder Seite noch Locator
PAGE_MISSING = "Seite fehlt"             # Seite liegt außerhalb der PDF
CAPTION_MISSING = "Beschriftung nicht gefunden"
HEADING_MISSING = "Überschrift nicht gefunden"
QUOTE_MISSING = "Zitat nicht gefunden"
DOC_MISSING = "Dokument fehlt"           # PDF nicht in der Bibliothek
UNKNOWN_CITE = "Schlüssel unbekannt"     # cite steht nicht im Literatur-Katalog
NO_CITE = "ohne Zitierschlüssel"         # Klartext-Quelle ohne cite
STATES = (OK, PAGE_ONLY, NO_PAGE, PAGE_MISSING, CAPTION_MISSING, HEADING_MISSING,
          QUOTE_MISSING, DOC_MISSING, UNKNOWN_CITE, NO_CITE)
NOT_FOUND = (PAGE_MISSING, CAPTION_MISSING, HEADING_MISSING, QUOTE_MISSING)

_KEYWORDS = {"table": ("table", "tab", "tabelle"),
             "figure": ("figure", "fig", "abb", "abbildung", "bild")}
_NUMBER = re.compile(r"^[A-Z]?\d+(?:[.\-–]\d+)*[a-z]?$")


# ---------------------------------------------------------------- Quellen sammeln
def iter_sources(fs):
    """Alle Quellen eines Factsheets (beliebig tief): je Quelle
    {path, index, label, source} — `path` ist der Ort des Eintrags im YAML
    („power_topology.required_parts[3]“, Kopfquellen: „“), `index` die Stelle in seiner
    `sources`-Liste, `label` die Bezeichnung des nächsten Eintrags mit Namen."""
    out = []

    def walk(node, path, label):
        if isinstance(node, dict):
            label = entry_label(node) or label
            for k, v in node.items():
                if k == "sources" and isinstance(v, list):
                    for i, s in enumerate(v):
                        out.append({"path": path, "index": i, "label": label or path or "Kopf",
                                    "source": s if isinstance(s, dict) else {"note": str(s)}})
                elif k == "bonding_sources" and not path:   # Fundstelle des Bondings
                    groups = v.items() if isinstance(v, dict) else [("", v)]
                    for pkg, lst in groups:
                        for i, s in enumerate(lst or []):
                            out.append({"path": f"{k}.{pkg}" if pkg else k, "index": i,
                                        "label": f"Bonding {pkg}".strip(),
                                        "source": s if isinstance(s, dict) else {"note": str(s)}})
                else:
                    walk(v, f"{path}.{k}" if path else str(k), label)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]", label)

    walk(fs or {}, "", None)
    return out


# ---------------------------------------------------------------- Text der Seite
def _norm(text):
    """Vergleichsform: NFKC (Ligaturen, µ), klein, nur Buchstaben und Ziffern."""
    t = unicodedata.normalize("NFKC", str(text)).casefold()
    return "".join(ch for ch in t if ch.isalnum())


class _Page:
    """Wörter und Zeilen einer Seite, einmal gelesen."""

    def __init__(self, page):
        import pymupdf
        pymupdf.no_recommend_layout()                # kein Werbehinweis bei find_tables
        self.page = page
        self.words = [(w[4], tuple(w[:4]), (w[5], w[6])) for w in page.get_text("words")]
        stream, owner = [], []
        for i, (txt, _r, _l) in enumerate(self.words):
            n = _norm(txt)
            stream.append(n)
            owner += [i] * len(n)
        self.stream, self.owner = "".join(stream), owner
        self.lines = []                              # (Text, Rechteck)
        for b in page.get_text("dict")["blocks"]:
            for ln in b.get("lines", ()):
                txt = "".join(s["text"] for s in ln["spans"]).strip()
                if txt:
                    self.lines.append((" ".join(txt.split()), tuple(ln["bbox"])))
        self._tables = None

    def tables(self):
        if self._tables is None:
            try:
                self._tables = [tuple(t.bbox) for t in self.page.find_tables().tables]
            except Exception:                        # find_tables scheitert an manchen Seiten
                self._tables = []
        return self._tables


def _page(pdf, index, cache):
    key = (id(pdf), index)
    if cache is None:
        return _Page(pdf[index])
    if key not in cache:
        cache[key] = _Page(pdf[index])
    return cache[key]


def _union(rects):
    rects = [r for r in rects if r]
    if not rects:
        return None
    return (min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects))


def _word_rects(pg, first, last):
    """Rechtecke der Wörter first..last, je Zeile zu einem vereint."""
    by_line = {}
    for i in range(first, last + 1):
        _t, r, line = pg.words[i]
        by_line.setdefault(line, []).append(r)
    return [_union(rs) for rs in by_line.values()]


# ---------------------------------------------------------------- Suchen
def _find_quote(pg, quote):
    """Rechtecke des Zitats oder None. Ganzes Zitat im Zeichenstrom der Seite (ohne
    Leerraum, Trennstriche, Satzzeichen); sonst in Teilstücken zu je sechs Wörtern —
    dann müssen alle Teilstücke auf der Seite stehen."""
    def hit(text):
        n = _norm(text)
        if len(n) < 4:
            return None
        pos = pg.stream.find(n)
        if pos < 0:
            return None
        return _word_rects(pg, pg.owner[pos], pg.owner[pos + len(n) - 1])

    rects = hit(quote)
    if rects:
        return rects, None
    words = str(quote).split()
    if len(words) < 8:
        return None, None
    parts = [" ".join(words[i:i + 6]) for i in range(0, len(words), 6)]
    if len(parts[-1].split()) < 3:                   # kurzer Rest: an den Vorgänger
        parts[-2:] = [parts[-2] + " " + parts[-1]]
    found = [hit(p) for p in parts]
    if all(found):
        return [r for f in found for r in f], "Zitat in Teilstücken gefunden"
    return None, None


def _num_pattern(num):
    parts = re.split(r"[.\-–‑]", num)
    return r"[.\-–‑]".join(re.escape(p) for p in parts) + r"(?![\d])(?![.\-–‑]\d)"


def _find_caption(pg, kind, value):
    """Beschriftung einer Tabelle/Abbildung -> (Rechteck, Art) oder (None, None).
    Art 'caption' = Zeile beginnt mit der Beschriftung, 'mention' = nur im Text erwähnt,
    'title' = Titel (kein Nummer-Locator) als Zeile gefunden."""
    value = str(value).strip()
    if _NUMBER.match(value):
        kw = "|".join(_KEYWORDS[kind])
        pat = re.compile(rf"\b(?:{kw})\.?\s*{_num_pattern(value)}", re.I)
        start = mention = None
        for txt, r in pg.lines:
            m = pat.search(txt)
            if not m:
                continue
            if m.start() == 0:
                rest = txt[m.end():].lstrip()
                if not rest or rest[0] in ".:–-" or rest[:1].isupper() or rest.startswith("("):
                    return r, "caption"              # „Table 7-1. Pin Functions“
                start = start or r                   # „Table 5 shows …“ am Zeilenanfang
            elif mention is None:
                mention = r
        if start:
            return start, "caption"
        return (mention, "mention") if mention else (None, None)
    r = _find_title(pg, value)
    return (r, "title") if r else (None, None)


def _find_title(pg, title):
    """Zeile, die den Titel trägt: gleich, oder beginnt damit, oder kurz und enthält ihn."""
    t = _norm(title)
    if len(t) < 3:
        return None
    best = None
    for i, (txt, r) in enumerate(pg.lines):
        n = _norm(txt)
        if n == t:
            return r
        if t in n and best is None and (n.startswith(t) or len(n) <= len(t) + 20):
            best = r
        if best is None and i + 1 < len(pg.lines) and len(n) >= 3 and t.startswith(n):
            nxt, r2 = pg.lines[i + 1]                # Überschrift über zwei Zeilen
            if (n + _norm(nxt)).startswith(t):
                best = _union([r, r2])
    return best


def _find_heading(pg, value):
    """Überschrift „9.2.2 Voltage Regulator“, „3.8“ oder „Reference“ -> Rechteck.
    Ein Titel in Teilen („Specifications, Power Requirements“) gilt, wenn jeder Teil als
    Zeile auf der Seite steht; bei einem Zusatz in Klammern genügt der Titel ohne ihn oder
    der Zusatz allein. Eine Überschrift darf über zwei Zeilen laufen."""
    value = " ".join(str(value).split())
    r = _find_heading_1(pg, value)
    if r:
        return r
    paren = re.search(r"\s*\(([^)]*)\)\s*$", value)
    bare = value[:paren.start()] if paren else value
    for alt in ((bare, paren.group(1)) if paren else ()):
        r = alt and _find_heading_1(pg, alt)
        if r:
            return r
    parts = [p for p in re.split(r"\s*,\s*", bare or value) if p]
    if len(parts) > 1:
        found = [_find_heading_1(pg, p) for p in parts]
        if all(found):
            return _union(found)
    return None


def _find_heading_1(pg, value):
    m = re.match(r"^(\d+(?:\.\d+)*)\.?\s*(.*)$", value)
    num, title = (m.group(1), m.group(2)) if m else (None, value)
    if num:
        pat = re.compile(rf"^{re.escape(num)}(?![\d])(?!\.\d)\.?(\s|$)")
        for i, (txt, r) in enumerate(pg.lines):
            if pat.match(txt):
                return r
            if txt == num and title:                 # Nummer und Titel als eigene Zeilen
                nxt = pg.lines[i + 1][0] if i + 1 < len(pg.lines) else ""
                if _norm(title) in _norm(nxt):
                    return _union([r, pg.lines[i + 1][1]])
    if title:
        return _find_title(pg, title)
    return None


def _table_area(pg, cap):
    """Tabelle zur Beschriftung: die nächste darunter (bis 150 pt Abstand), sonst die
    direkt darüber (Beschriftung unter der Tabelle)."""
    below = [t for t in pg.tables() if t[1] >= cap[1] - 2 and t[1] - cap[3] < 150]
    if below:
        return min(below, key=lambda t: t[1])
    above = [t for t in pg.tables() if t[3] <= cap[3] + 2 and cap[1] - t[3] < 60]
    return max(above, key=lambda t: t[3]) if above else None


def _figure_area(pg, cap):
    """Grafik zur Beschriftung: Bilder und Zeichnungen, die ohne große Lücke an die
    Beschriftung anschließen (darüber oder darunter; die größere Seite gewinnt)."""
    width = pg.page.rect.width
    rects = [tuple(i["bbox"]) for i in pg.page.get_image_info()]
    try:
        rects += [tuple(d["rect"]) for d in pg.page.get_drawings()]
    except Exception:
        pass
    rects = [r for r in rects if (r[2] - r[0]) < width * 0.95 or (r[3] - r[1]) > 2]

    def grow(side):
        edge, got = (cap[1], []) if side == "up" else (cap[3], [])
        cand = sorted((r for r in rects if (r[3] <= cap[1] + 2 if side == "up" else r[1] >= cap[3] - 2)),
                      key=lambda r: -r[3] if side == "up" else r[1])
        for r in cand:
            gap = edge - r[3] if side == "up" else r[1] - edge
            if gap > 30:
                break
            got.append(r)
            edge = min(edge, r[1]) if side == "up" else max(edge, r[3])
        return _union(got)

    up, down = grow("up"), grow("down")
    size = lambda r: (r[2] - r[0]) * (r[3] - r[1]) if r else 0   # noqa: E731
    return up if size(up) >= size(down) else down


def pdf_index(at, page_offset):
    """PDF-Seitenindex (0-basiert) der Angabe `page` oder None."""
    p = (at or {}).get("page")
    m = re.match(r"\s*(\d+)", str(p)) if p is not None else None
    return int(m.group(1)) + int(page_offset or 0) - 1 if m else None


def _try_page(pg, src):
    """Alle Locatoren auf einer Seite suchen -> (rects, found, missing, notes)."""
    at = src.get("at") or {}
    rects, found, missing, notes = [], None, [], []
    rank = {"section": 1, "figure": 2, "table": 3, "quote": 4}

    def got(kind, rs):
        nonlocal found
        rects.extend(r for r in rs if r)
        if found is None or rank[kind] > rank[found]:
            found = kind

    for key in ("section", "chapter"):
        if not at.get(key):
            continue
        values = str(at[key]).split("/") if re.fullmatch(r"[\d.]+(/[\d.]+)+", str(at[key])) \
            else [at[key]]                           # „7.1/7.3“ = zwei Abschnitte
        for value in values:
            r = _find_heading(pg, value)
            got("section", [r]) if r else missing.append(f"{key} {value}")
    for kind in ("figure", "table"):
        if not at.get(kind):
            continue
        for value in re.split(r"\s*/\s*", str(at[kind])):
            r, how = _find_caption(pg, kind, value)
            if not r:
                missing.append(f"{kind} {value}")
                continue
            area = _table_area(pg, r) if kind == "table" else _figure_area(pg, r)
            got(kind, [_union([r, area])])
            if how == "mention":
                notes.append(f"{value}: nur im Text erwähnt, keine Beschriftung")
    if src.get("quote"):
        rs, note = _find_quote(pg, src["quote"])
        if rs:
            got("quote", rs)
            if note:
                notes.append(note)
        else:
            missing.append("quote")
    return rects, found, missing, notes


def _wanted(src):
    at = src.get("at") or {}
    return bool(src.get("quote") or any(at.get(k) for k in ("section", "chapter", "table", "figure")))


def locate(pdf, src, page_offset=0, cache=None):
    """Bereich einer Fundstelle in der offenen PDF (pymupdf.Document) suchen.

    -> {page_index, rects: [(x0, y0, x1, y1) …], found, missing, note}
    `page_index` 0-basiert (None: keine Seite), `found` das genaueste Gefundene
    ("quote" | "table" | "figure" | "section" | "page" | None), `missing` die Locatoren,
    die nicht gefunden wurden („table 7-1“, „quote“ …), `note` Hinweise („eine Seite
    daneben …“). Ohne Seitenangabe wird das ganze Dokument durchsucht. `cache` (ein
    Dict) hält gelesene Seiten über mehrere Aufrufe."""
    at = src.get("at") or {}
    want = _wanted(src)
    target = pdf_index(at, page_offset)
    res = {"page_index": target, "rects": [], "found": None, "missing": [], "note": None}
    n = len(pdf)
    if target is None:
        if not want:
            return res
        order, shifted = list(range(n)), "Seite nicht angegeben"
    elif not 0 <= target < n:
        res["note"] = f"PDF hat {n} Seiten, Seite {at.get('page')} gibt es nicht"
        return res
    elif not want:
        res["found"] = "page"
        return res
    else:
        order = [target] + [i for i in (target + 1, target - 1) if 0 <= i < n]
        shifted = "eine Seite daneben"
    first = None
    for i in order:
        rects, found, missing, notes = _try_page(_page(pdf, i, cache), src)
        if first is None:
            first = (missing, notes)
        if found and not missing:
            res.update(page_index=i, rects=rects, found=found, missing=[])
            if i != target:
                notes = [f"{shifted}: PDF-Seite {i + 1}"
                         + (f" statt {target + 1}" if target is not None else "")] + notes
            res["note"] = "; ".join(notes) or None
            return res
    if target is None:                               # nirgends alles gefunden
        res["missing"] = first[0] if first else []
        return res
    rects, found, missing, notes = _try_page(_page(pdf, target, cache), src)
    res.update(rects=rects, found=found or "page", missing=missing,
               note="; ".join(notes) or None)
    return res


def status_of(res):
    """Ergebnis von `locate` -> Zustand (OK, PAGE_ONLY …)."""
    if res["page_index"] is None and not res["found"]:
        return NO_PAGE if not res["missing"] else (
            QUOTE_MISSING if "quote" in res["missing"] else
            CAPTION_MISSING if any(m.startswith(("table", "figure")) for m in res["missing"])
            else HEADING_MISSING)
    if res["found"] is None:
        return PAGE_MISSING
    miss = res["missing"]
    if "quote" in miss:
        return QUOTE_MISSING
    if any(m.startswith(("table", "figure")) for m in miss):
        return CAPTION_MISSING
    if miss:
        return HEADING_MISSING
    return PAGE_ONLY if res["found"] == "page" else OK


_FOUND_TEXT = {"quote": "Zitat", "table": "Beschriftung und Tabelle",
               "figure": "Beschriftung und Abbildung", "section": "Überschrift",
               "page": "nur die Seite (keine Tabelle, Abbildung, Überschrift oder Zitat angegeben)"}
_MISSING_TEXT = {"table": "Tab.", "figure": "Abb.", "section": "Abschnitt", "chapter": "Kapitel"}


def describe(res):
    """Ergebnis von `locate` als Satz für die Statuszeile des Betrachters:
    „gefunden: Beschriftung und Tabelle“, „nicht gefunden: Tab. 7-1; eine Seite daneben …“."""
    bits = []
    if res["found"] and res["found"] != "page" or (res["found"] == "page" and not res["missing"]):
        bits.append(f"gefunden: {_FOUND_TEXT.get(res['found'], res['found'])}")
    elif res["page_index"] is None:
        bits.append("keine Seite angegeben")
    if res["missing"]:
        miss = []
        for m in res["missing"]:
            kind, _sp, value = m.partition(" ")
            miss.append("Zitat" if m == "quote" else f"{_MISSING_TEXT.get(kind, kind)} {value}")
        bits.append("nicht gefunden: " + ", ".join(miss)
                    + (" — gezeigt ist die angegebene Seite" if res["page_index"] is not None
                       and res["found"] == "page" else ""))
    if res["note"]:
        bits.append(res["note"])
    return "; ".join(bits)


# ---------------------------------------------------------------- Prüfen
def check(factsheet_path, catalog=None):
    """Jede Fundstelle eines Factsheets prüfen -> [{path, index, label, source, state,
    detail}]. Eine fehlende PDF wird nur gemeldet, nicht geladen."""
    import pymupdf
    catalog = doclibrary.load_catalog() if catalog is None else catalog
    fs = yamlio.load(factsheet_path) or {}
    out, docs, cache = [], {}, {}
    try:
        for item in iter_sources(fs):
            src = item["source"]
            cite = src.get("cite")
            row = dict(item, state=None, detail=None)
            out.append(row)
            if not cite:
                row["state"] = NO_CITE
                continue
            doc = catalog.get(cite)
            if not doc:
                row["state"] = UNKNOWN_CITE
                continue
            if cite not in docs:
                path = doclibrary.local_path(doc)
                docs[cite] = pymupdf.open(path) if path else None
            pdf = docs[cite]
            if pdf is None:
                row["state"] = DOC_MISSING
                row["detail"] = os.path.basename(doclibrary.expected_path(doc) or cite)
                continue
            res = locate(pdf, src, doc.get("page_offset", 0) or 0, cache)
            row["state"] = status_of(res)
            row["result"] = res
            bits = [f"nicht gefunden: {', '.join(res['missing'])}"] if res["missing"] else []
            if res["note"]:
                bits.append(res["note"])
            row["detail"] = "; ".join(bits) or None
    finally:
        for pdf in docs.values():
            if pdf is not None:
                pdf.close()
    return out


# ---------------------------------------------------------------- Kommandozeile
def _locator(src):
    at = src.get("at") or {}
    parts = [f"{k} {at[k]}" for k in ("section", "chapter", "table", "figure", "ref", "equation")
             if at.get(k)]
    if at.get("page") is not None:
        parts.append(f"S. {at['page']}")
    if src.get("quote"):
        q = str(src["quote"])
        parts.append("„" + (q if len(q) <= 50 else q[:47] + "…") + "“")
    return f"{src.get('cite', '–')}: " + ", ".join(parts) if parts else str(src.get("cite") or src.get("note", ""))[:60]


def _print_file(name, rows, verbose):
    counts = {s: sum(r["state"] == s for r in rows) for s in STATES}
    print(f"{name}: {len(rows)} Quellen · " + " · ".join(f"{c} {s}" for s, c in counts.items() if c))
    if not verbose:
        return
    for r in rows:
        if r["state"] in (OK, PAGE_ONLY) and not r.get("detail"):
            continue
        where = r["path"] or "Kopf"
        print(f"  [{r['state']}] {where} ({r['label']}) — {_locator(r['source'])}"
              + (f" — {r['detail']}" if r.get("detail") else ""))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Fundstellen der Factsheets am PDF prüfen")
    ap.add_argument("factsheets", nargs="*", help="Factsheet-Dateien (.yaml)")
    ap.add_argument("--all", action="store_true", help="alle Factsheets in knowledge/factsheets")
    ap.add_argument("--summary", action="store_true", help="nur eine Zeile je Factsheet + Summe")
    ap.add_argument("--library", help="Ort der Bibliothek (sonst Standardort)")
    args = ap.parse_args(argv)
    if args.library:
        doclibrary.configure(args.library)
    files = list(args.factsheets)
    if args.all:
        files += sorted(glob.glob(os.path.join(FACTSHEETS, "*.yaml")))
    if not files:
        ap.print_help()
        return 2
    catalog = doclibrary.load_catalog()
    total = {s: 0 for s in STATES}
    for f in files:
        rows = check(f, catalog)
        _print_file(os.path.basename(f), rows, not args.summary)
        for r in rows:
            total[r["state"]] += 1
    n = sum(total.values())
    print(f"\nSumme: {n} Quellen · " + " · ".join(f"{c} {s}" for s, c in total.items() if c))
    return 0


if __name__ == "__main__":
    sys.exit(main())
