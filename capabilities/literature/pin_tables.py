"""
pin_tables.py - Pin-Tabellen eines Datenblatts deterministisch lesen (Zellen, keine Grafik).

Plan docs/quellen-nachweis-plan.md, Teil A (A1, Rang 2): Das Bonding eines Factsheets kommt
nur aus Tabellen oder maschinenlesbaren Herstellerdateien. Hier wird die Pin-Tabelle der PDF
über die Linien der Tabelle gelesen (`page.find_tables()`), nie aus dem Fließtext einer
Pinout-Grafik (dort gibt pymupdf die Beschriftungen einer Pin-Reihe in beliebiger
Reihenfolge aus).

Eine Pin-Tabelle hat
- eine Kopfzeile (bis vier Zeilen, verbundene Zellen werden aufgelöst) mit mindestens einer
  **Nummern-Spalte** („Pin“, „No.“, „Number“, „Pin(s)“, „Ball“ — oder ein Gehäuse-/Bauteil-
  name neben einer solchen Spalte, z. B. „PIN | DCK, DBZ | DPW“ oder „Pin | SAML21E |
  SAML21G“) und einer **Namens-Spalte** („Name“, „Symbol“, „Signal“, „I/O pin“);
- Zeilen mit Pin-Nummern (auch „2, 4“, „1–3“, Ball „C3“, „9 (EP)“; „—“ = im Gehäuse nicht
  vorhanden).

Tabellen über mehrere Seiten werden zusammengeführt (gleiche Kopfzeile ohne eigene neue
Tabellennummer, „continued“, oder Fortsetzung ohne Kopfzeile mit gleicher Spaltenzahl).
Nebeneinander wiederholte Spaltengruppen („Pin Name | Pin(s) | … | Pin Name | Pin(s)“)
werden zu einer Zuordnung.

Rein deterministisch: Lässt sich eine Tabelle nicht sicher lesen (Kopfzeile unklar, Zeilen
nicht trennbar), liefert `read` für sie nichts, sondern einen Vermerk mit Grund.

    read(pdf, page_offset=0, pages=None) -> {"tables": [...], "notes": [...]}

Jede Tabelle: {at: {table, page}, caption, pages, page_index, columns: [{number, name,
pins: {Pin-Nummer: Name}}]}; `at` ist eine Fundstelle wie in den Factsheets (gedruckte
Seite = PDF-Seite − page_offset).

    python capabilities/literature/pin_tables.py <pdf> [--offset N] [--pages 3-5]
"""
import argparse
import re
import sys

# Seiten, auf denen eine Pin-Tabelle stehen kann (Überschrift/Kopf); nur dort wird
# find_tables aufgerufen (große Datenblätter haben über tausend Seiten)
_PAGE_HINT = re.compile(
    r"(pin|ball|terminal|signal)s?[\s/-]*(ball[\s/-]*)?(function|description|definition|"
    r"configuration|assignment|out|list|name|number|no\b)|multiplexing|\bpinout\b|引脚|管脚", re.I)
# Kopf einer Nummern-Spalte
_NUM_LABEL = re.compile(r"\b(pins?|no|nos|num|number|nr|ball|pad)\b|\bpin\s*\(s\)|#|序号|编号|引脚号|管脚号",
                        re.I)
# Kopf einer Namens-Spalte
_NAME_LABEL = re.compile(r"\b(name|symbol|signal|i/o\s*pin|mnemonic)\b|名称|符号", re.I)
# Kopf einer Spalte, die nie Nummern oder Namen trägt
_OTHER_LABEL = re.compile(r"\b(type|i/o|description|function|min|max|typ|unit|buffer|"
                          r"level|supply|notes?|default|reset|state)\b", re.I)
# Spaltenkopf einer Pin-Tabelle im Seitentext (Seite ohne Tabellenlinien)
_COLUMN_HEAD = re.compile(r"\bpin\s*(no\.|number|name)\b|引脚序号|引脚名称", re.I)
# Kopf einer Spalte mit der ANZAHL Pins (nicht ihren Nummern)
_COUNT_LABEL = re.compile(r"num\s*pins|pin\s*count|number\s+of\s+pins|\bcount\b", re.I)
# Beschriftung oder Kopf einer Pin-Tabelle (sonst ist es eine andere Tabelle mit Zahlen)
_TABLE_HINT = re.compile(_PAGE_HINT.pattern + r"|\bpin\s*(no|number|num|#)|\bpin\s*\(s\)|"
                         r"\bno\.|^pins?$|\bball\b", re.I)
_CAPTION = re.compile(r"^(?:table|tab\.|tabelle)\s+([A-Z]?\d+(?:[.\-–]\d+)*)\s*[.:–—\-]?\s*(.*)$",
                      re.I)
_CONTINUED = re.compile(r"cont(inued|’d|'d)|fortsetzung", re.I)
_PIN = re.compile(r"^(?:\d{1,3}|[A-Z]{1,2}\d{1,2})$")
_RANGE = re.compile(r"^(\d{1,3})\s*[-–]\s*(\d{1,3})$")
_EMPTY = {"", "—", "–", "-", "N/A", "NA", "NONE"}
_EP = re.compile(r"^(?:EP|EPAD|PAD|THERMAL\s*PAD|EXPOSED\s*PAD|EXPOSED\s*THERMAL\s*PAD|"
                 r"POWERPAD|TAB)$", re.I)
_UNDERLINE = re.compile(r"^[_ ]+$")
_FOOTNOTE = re.compile(r"\s*\(\d{1,2}\)")
_MAX_HEADER = 4


# ---------------------------------------------------------------- Zellen
def repair_cell(cell):
    """Zellentext -> eine Zeile. Manche Hersteller setzen die '_' eines Signalnamens als
    eigene Glyphenzeile unter die Textzeile („RF 2G4“ + „_“ = „RF_2G4“): der k-te Unterstrich
    gehört zum k-ten Leerzeichen, das nicht auf ein Komma folgt."""
    lines = str(cell or "").split("\n")
    out, i = [], 0
    while i < len(lines):
        line = lines[i].rstrip()
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if nxt and _UNDERLINE.fullmatch(nxt):
            n, chars, used, prev = nxt.count("_"), list(line), 0, ""
            for k, ch in enumerate(chars):
                if ch == " " and prev != "," and used < n:
                    chars[k] = "_"
                    used += 1
                prev = ch
            line = "".join(chars)
            i += 1
        out.append(line.strip())
        i += 1
    return re.sub(r"\s+", " ", " ".join(x for x in out if x)).strip()


def pin_numbers(cell):
    """Pin-Nummern einer Zelle -> (Liste, Nummern der Lasche) oder None, wenn die Zelle
    keine Nummern sind. Leere Liste = im Gehäuse nicht vorhanden („—“). „3, 4, 9 (EP)“ ->
    (["3", "4", "9"], ["9"]), „EP“/„Thermal Pad“ -> (["EP"], ["EP"]), „10–12“ -> 10, 11, 12."""
    text = repair_cell(cell)
    if text.upper() in _EMPTY:
        return [], []
    if _EP.match(text):
        return ["EP"], ["EP"]
    nums, ep = [], []
    for item in re.split(r"[,;]\s*|\s+(?=\d)", text):
        item = item.strip()
        if not item:
            continue
        m = re.match(r"^(.+?)\s*\((EP|EPAD|PAD|TAB)\)$", item, re.I)
        if m:
            item = m.group(1).strip()
            ep.append(item)
        r = _RANGE.match(item)
        if r and int(r.group(1)) < int(r.group(2)) <= int(r.group(1)) + 64:
            nums += [str(k) for k in range(int(r.group(1)), int(r.group(2)) + 1)]
        elif _PIN.match(item):
            nums.append(item)
        else:
            return None
    return nums, ep


def is_ep_name(name):
    """Bezeichnet der Text die Lasche (Exposed/Thermal Pad)?"""
    return bool(_EP.match(str(name or "").strip()))


def pin_name(cell):
    """Name aus einer Namenszelle: eine Zeile, ohne Fußnoten-Marken „(1)“."""
    return _FOOTNOTE.sub("", repair_cell(cell)).strip()


def _is_number_cell(cell):
    res = pin_numbers(cell)
    return bool(res and res[0])


# ---------------------------------------------------------------- Kopfzeile
def header_rows(rows):
    """Zahl der Kopfzeilen: Zeilen vor der ersten, die eine Pin-Nummer trägt (höchstens
    vier). 0 = die Tabelle beginnt mit Daten (Fortsetzung ohne Kopf)."""
    for i, r in enumerate(rows[:_MAX_HEADER + 1]):
        if any(c is not None and _is_number_cell(c) for c in r):
            return i
    return -1                                           # keine Datenzeile erkennbar


def labels(head):
    """Spaltenköpfe aus den Kopfzeilen (`merged_rows`): eine senkrecht verbundene Zelle
    hängt nichts an, eine waagerecht verbundene (None) trägt den Text der linken Zelle."""
    ncol = max((len(r) for r in head), default=0)
    out = [[] for _ in range(ncol)]
    for ri, r in enumerate(head):
        row_text = []
        for j in range(ncol):
            c = r[j] if j < len(r) else None
            if isinstance(c, _Up):                       # senkrecht verbunden: schon oben
                txt = ""
            elif c is None:                              # waagerecht verbunden: wie links
                txt = row_text[j - 1] if j else ""
            else:
                txt = repair_cell(c)
            row_text.append(txt)
            if txt and (not out[j] or out[j][-1] != txt):
                out[j].append(txt)
    return [" ".join(x) for x in out]


def _roles(lbls, data, hinted=False):
    """Nummern- und Namensspalten: (nums, names) als Index-Listen. Nummern-Spalten tragen
    „Pin“/„No.“ im Kopf, oder sie stehen als Gehäuse-Spalte neben einer solchen, oder die
    Beschriftung sagt Pin-Tabelle (`hinted`) und der Kopf ist ein Gehäusename („PDIP“)."""
    nums, names = [], []
    ncol = len(lbls)
    col_cells = [[r[j] for r in data if j < len(r) and r[j] is not None and repair_cell(r[j])]
                 for j in range(ncol)]
    numeric = []
    for j in range(ncol):
        cells = col_cells[j]
        parsed = [pin_numbers(c) for c in cells]
        good = sum(1 for p in parsed if p is not None)
        with_pins = sum(1 for p in parsed if p and p[0])
        numeric.append(bool(cells) and with_pins >= 2 and good >= 0.8 * len(cells))
    pinish = [j for j in range(ncol) if numeric[j] and _NUM_LABEL.search(lbls[j])
              and not _NAME_LABEL.search(lbls[j]) and not _COUNT_LABEL.search(lbls[j])]
    for j in range(ncol):
        if not numeric[j] or j not in pinish and (_OTHER_LABEL.search(lbls[j])
                                                  or _COUNT_LABEL.search(lbls[j])):
            continue
        if j in pinish or ((pinish or hinted) and lbls[j] and not _NAME_LABEL.search(lbls[j])):
            nums.append(j)                               # Gehäuse-Spalte neben „Pin“
    for j in range(ncol):
        if j in nums or not _NAME_LABEL.search(lbls[j]):
            continue
        if len(col_cells[j]) >= max(2, 0.5 * len(data)):
            names.append(j)
    return nums, names


def _pairs(lbls, nums, names):
    """(Nummern-Spalte, Namens-Spalte) je Zuordnung, oder None wenn nicht eindeutig."""
    if len(names) == 1:
        return [(n, names[0]) for n in nums]
    if len(nums) == 1:
        return [(nums[0], m) for m in names]
    if len(nums) == len(names):                          # wiederholte Spaltengruppen
        if all(lbls[nums[i]] == lbls[nums[0]] for i in range(len(nums))) and \
           all(lbls[names[i]] == lbls[names[0]] for i in range(len(names))):
            return list(zip(nums, names))
    return None


# ---------------------------------------------------------------- Beschriftung
def caption(page, bbox, reach=60, floor=None):
    """Beschriftung über der Tabelle -> (Nummer oder None, Titel, ganzer Text). Zuerst die
    nächste Textzeile (mit allen Zeilen gleicher Höhe) höchstens `reach` pt darüber, wenn
    sie eine Tabellenbeschriftung („Table 4-1. Pin Functions“) oder ein Pin-Titel („Pin
    Description (continued)“) ist; sonst die nächste Tabellenbeschriftung weiter oben auf
    der Seite (nicht über eine Abbildungsbeschriftung oder die Tabelle davor, `floor`
    hinweg). Eine Abbildungsbeschriftung oder Grafik-Text ist keine. Zuletzt die einzige
    Pin-Tabellenbeschriftung der Seite (gedrehte Seiten, ST: „Table 15. … pin/ball
    definition“). Nichts -> (None, "", "")."""
    y0 = bbox[1]
    lines, every = [], []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            x, _top, _x1, bottom = ln["bbox"]
            txt = "".join(s["text"] for s in ln["spans"]).strip()
            if txt:
                every.append(txt)
                if bottom <= y0 + 2 and (floor is None or bottom > floor):
                    lines.append((bottom, x, txt))

    def parse(text):
        m = _CAPTION.match(text)
        if m:
            return m.group(1).replace("–", "-"), m.group(2).strip(), text
        m = re.search(r"\b(?:table|tab\.)\s+([A-Z]?\d+(?:[.\-–]\d+)*)\s*[.:]?\s*(.*)$", text, re.I)
        if m and not re.match(r"(figure|fig\.|abb)", text, re.I):   # „PIN FUNCTION TABLE  TABLE 2-1:“
            title = (text[:m.start()] + " " + m.group(2)).strip(" :.")
            return m.group(1).replace("–", "-"), title, text
        if re.match(r"(figure|fig\.|abb)", text, re.I):
            return None
        if _PAGE_HINT.search(text) or _CONTINUED.search(text):
            return None, text, text
        return None

    near = [ln for ln in lines if ln[0] >= y0 - reach]
    hit = None
    if near:
        low = max(ln[0] for ln in near)
        row = sorted((ln for ln in near if ln[0] >= low - 3), key=lambda ln: ln[1])
        hit = parse(re.sub(r"\s+", " ", " ".join(ln[2] for ln in row)).strip())
        if hit and hit[0]:
            return hit                                   # nummerierte Beschriftung direkt darüber
    pin_caps = [m for m in (_CAPTION.match(t) for t in every) if m and _PAGE_HINT.search(m.group(2))]
    if len(pin_caps) == 1:
        m = pin_caps[0]
        return m.group(1).replace("–", "-"), m.group(2).strip(), m.group(0)
    if hit:
        return hit                                       # Pin-Titel ohne Nummer
    for _bottom, _x, txt in sorted(lines, reverse=True):
        if re.match(r"(figure|fig\.|abb)", txt, re.I):
            break
        m = _CAPTION.match(txt)
        if m:
            return m.group(1).replace("–", "-"), m.group(2).strip(), txt
    return None, "", ""


# ---------------------------------------------------------------- Lesen
class _Up(str):
    """Zelle, die mit der darüber verbunden ist (leerer Text)."""


class _Row(list):
    """Tabellenzeile mit der Lage ihrer Zellen (`cells`, None ohne Lage)."""
    cells = None


def merged_rows(table):
    """Zeilen der Tabelle wie `extract()`, aber verbundene Zellen unterschieden: eine Zelle,
    deren Ursprungszelle darüber in diese Zeile hineinreicht, wird `_Up("")` (senkrecht
    verbunden); None bleibt nur für waagerecht verbundene (z. B. „Thermal pad“ über alle
    Nummernspalten). Grundlage ist die Lage der Zellen (`table.rows[i].cells`)."""
    rows = [_Row(r) for r in table.extract()]
    try:
        cells = [r.cells for r in table.rows]
    except Exception:                                   # ältere pymupdf: ohne Lage
        return rows
    if len(cells) != len(rows):
        return rows
    origin = {}
    for i, (r, cs) in enumerate(zip(rows, cells)):
        r.cells = cs
        tops = [c[1] for c in cs if c]
        top = min(tops) if tops else None
        for j, c in enumerate(cs):
            if j >= len(r):
                break
            if c is None:
                o = origin.get(j)
                if r[j] is None and o is not None and top is not None and o[3] > top + 1:
                    r[j] = _Up("")
            else:
                origin[j] = c
    return rows


def page_spans(page):
    """Alle Textstücke der Seite: [(Rechteck, Schriftgröße, Text)]."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            for sp in ln["spans"]:
                if sp["text"].strip():
                    out.append((sp["bbox"], sp["size"], sp["text"].strip()))
    return out


def strip_footnotes(name, spans, bbox):
    """Fußnoten-Marken aus einem Zellnamen entfernen, die nur an der kleineren Schrift zu
    erkennen sind („IO16³“ erscheint im Text als „IO163“): Ziffern-Stücke mit weniger als
    höchstens 85 % der größten Schrift in der Zelle, die direkt an einem Wort hängen."""
    if not spans or not bbox:
        return name
    x0, y0, x1, y1 = bbox
    inside = [s for s in spans if x0 <= (s[0][0] + s[0][2]) / 2 <= x1
              and y0 <= (s[0][1] + s[0][3]) / 2 <= y1]
    if not inside:
        return name
    big = max(s[1] for s in inside)
    for _r, size, txt in inside:
        if size <= 0.85 * big and re.fullmatch(r"[\d,*()]+", txt):
            name = re.sub(rf"(?<=[A-Za-z0-9_\])]){re.escape(txt)}(?=[\s/,]|$)", "", name, count=1)
    return name.strip()


def _rows_to_pins(rows, pairs, problems, where, spans=None):
    """Datenzeilen -> {(Nummern-Spalte, Namens-Spalte): {Nummer: Name}}. Ist die
    Nummernzelle mit der darüber verbunden (None), trägt derselbe Pin einen weiteren Namen
    (TPS62A02: Pin 6 = PG bzw. OUT je Variante) -> „PG | OUT“."""
    out = {p: {} for p in pairs}
    last = {p: None for p in pairs}                      # Nummern der Zeile darüber
    for r in rows:
        for (nj, mj) in pairs:
            ncell = r[nj] if nj < len(r) else None
            mcell = r[mj] if mj < len(r) else None
            if ncell is None:                            # Nummernspalte waagerecht überdeckt
                name = pin_name(mcell) if mcell else ""
                if name and _EP.match(name):             # „Thermal pad“ ohne Nummer
                    out[(nj, mj)].setdefault("EP", name)
                last[(nj, mj)] = None
                continue
            if isinstance(ncell, _Up):                   # senkrecht verbunden: derselbe Pin
                name = pin_name(mcell) if mcell is not None else ""
                if name and last[(nj, mj)] and len(last[(nj, mj)]) == 1:
                    n = last[(nj, mj)][0]
                    if name not in out[(nj, mj)].get(n, "").split(" | "):
                        out[(nj, mj)][n] = out[(nj, mj)][n] + " | " + name
                continue
            if mcell is None:
                last[(nj, mj)] = None
                continue
            parsed = pin_numbers(ncell)
            name = pin_name(mcell)
            cells = getattr(r, "cells", None)
            if spans and cells and mj < len(cells):
                name = strip_footnotes(name, spans, cells[mj])
            last[(nj, mj)] = parsed[0] if parsed and parsed[0] and name else None
            if parsed is None:
                problems.append(f"{where}: Nummer „{repair_cell(ncell)[:30]}“ nicht lesbar")
                continue
            nums = ["EP" if n in parsed[1] else n for n in parsed[0]]
            if not nums or not name:
                continue
            if len(nums) == 1:
                out[(nj, mj)][nums[0]] = name
                continue
            parts = [x.strip() for x in re.split(r",\s*", name) if x.strip()]
            if len(parts) == len(nums):                  # „1, 2“ ↔ „LINEA, LINEB“
                out[(nj, mj)].update(zip(nums, parts))
            elif len(parts) == 1 or "\n" not in str(mcell) and "," not in name:
                for n in nums:                           # „2, 4“ ↔ „GND“
                    out[(nj, mj)][n] = name
            else:
                problems.append(f"{where}: Zeile nicht trennbar ({len(nums)} Nummern, "
                                f"Name „{name[:40]}“)")
    return out


def _multi_line(rows, nums):
    """Eine Zelle mit vielen Nummern untereinander: Zeilen ohne Linien, die find_tables
    nicht trennt (ein Block statt je Pin eine Zeile)."""
    for r in rows:
        for j in nums:
            c = r[j] if j < len(r) else None
            if c and str(c).count("\n") >= 3:
                parsed = pin_numbers(c)
                if parsed and len(parsed[0]) >= 4:
                    return True
    return False


def read(pdf, page_offset=0, pages=None):
    """Pin-Tabellen einer offenen PDF (pymupdf). `pages` = PDF-Seitenindizes (0-basiert),
    sonst jede Seite mit Hinweis auf eine Pin-Tabelle (Überschrift/Kopf) und die Seite
    nach einer gefundenen Tabelle (Fortsetzung)."""
    offset = int(page_offset or 0)
    printed = lambda i: i + 1 - offset
    tables, notes = [], []
    open_t = None                                        # Tabelle, die weitergehen kann
    candidates = list(pages) if pages is not None else range(len(pdf))
    for i in candidates:
        pg = pdf[i]
        cont_page = open_t is not None and open_t["last_index"] == i - 1
        if pages is None and not cont_page and not _PAGE_HINT.search(pg.get_text()):
            continue
        try:
            found = pg.find_tables().tables
        except Exception as e:                          # defekte Seite: melden, weiter
            notes.append(f"S. {printed(i)}: Tabellen nicht lesbar ({e})")
            continue
        found = sorted(found, key=lambda t: (t.bbox[1], t.bbox[0]))
        if not found and _COLUMN_HEAD.search(pg.get_text()):
            notes.append(f"S. {printed(i)}: Pin-Spaltenköpfe ohne Tabellenlinien — nicht als "
                         "Zellen lesbar")
        next_open = None
        for k, t in enumerate(found):
            rows = merged_rows(t)
            if not rows:
                continue
            rows = [r for r in rows if not (r and r[0] and _CONTINUED.search(str(r[0]))
                                            and all(c in (None, "") for c in r[1:]))]
            num, title, text = caption(pg, t.bbox, floor=found[k - 1].bbox[3] if k else None)
            nh = header_rows(rows)
            where = f"S. {printed(i)}"
            # Fortsetzung der offenen Tabelle?
            if open_t is not None and k == 0 and cont_page and len(rows[0]) == open_t["ncol"]:
                same_head = nh > 0 and labels(rows[:nh]) == open_t["labels"]
                if (nh == 0 or same_head) and (num is None or num == open_t["num"]
                                               or _CONTINUED.search(text)):
                    data = rows[nh:] if nh > 0 else rows
                    got = _rows_to_pins(data, open_t["pairs"], open_t["problems"], where,
                                        page_spans(pg))
                    for p, d in got.items():
                        open_t["pins"][p].update(d)
                    open_t["pages"].append(printed(i))
                    open_t["last_index"] = i
                    next_open = open_t
                    continue
            name = text[:50] or None
            if nh == 0:                                  # Daten ohne Kopf, keine Fortsetzung
                if _PAGE_HINT.search(text) or (k == 0 and _PAGE_HINT.search(pg.get_text())
                                               and any(_is_number_cell(c) for c in rows[0])):
                    notes.append(f"{where}: Tabelle „{name or repair_cell(rows[0][0])[:30]}“ "
                                 "ohne erkennbare Kopfzeile")
                continue
            if nh < 0:                                   # keine Zeile mit Pin-Nummern
                head_text = " ".join(labels(rows[:1]))
                if _PAGE_HINT.search(text + " " + head_text) and \
                        re.search(r"\bpin|\bball|\bsignal", head_text, re.I):
                    notes.append(f"{where}: Tabelle „{name or head_text[:50]}“ ohne "
                                 f"Pin-Nummern (Kopf: {head_text[:80]})")
                continue
            lbls = labels(rows[:nh])
            head_text = " ".join(lbls)
            data = rows[nh:]
            hinted = bool(_TABLE_HINT.search(text + " " + head_text))
            if not hinted:                               # andere Tabelle mit Zahlen
                continue
            nums, names = _roles(lbls, data, hinted=bool(_TABLE_HINT.search(text)))
            if not nums or not names:
                if nums or names:
                    notes.append(f"{where}: Tabelle „{name or head_text[:50]}“ ohne "
                                 f"{'Namens' if nums else 'Nummern'}-Spalte (Kopf: {head_text[:80]})")
                continue
            if _multi_line(data, nums):
                notes.append(f"{where}: Tabelle „{text[:50] or head_text[:50]}“ — Zeilen ohne "
                             "Trennlinien, Nummern und Namen nicht sicher zuzuordnen")
                continue
            pairs = _pairs(lbls, nums, names)
            if pairs is None:
                notes.append(f"{where}: Tabelle „{text[:50]}“ — Nummern- und Namensspalten "
                             f"nicht eindeutig zuzuordnen (Kopf: {head_text[:80]})")
                continue
            problems = []
            pins = _rows_to_pins(data, pairs, problems, where, page_spans(pg))
            entry = {"num": num, "title": title, "caption": text or None,
                     "labels": lbls, "ncol": len(rows[0]), "pairs": pairs, "pins": pins,
                     "problems": problems, "pages": [printed(i)], "page_index": i,
                     "last_index": i, "bbox": tuple(t.bbox)}
            tables.append(entry)
            next_open = entry                            # letzte Pin-Tabelle der Seite
        open_t = next_open
    out = []
    for t in tables:
        cols, seen = [], {}
        for (nj, mj), d in t["pins"].items():
            key = (t["labels"][nj], t["labels"][mj])
            if key in seen:                              # Spaltengruppen nebeneinander
                seen[key]["pins"].update(d)
                continue
            seen[key] = {"number": key[0], "name": key[1], "pins": dict(d)}
            cols.append(seen[key])
        cols = [c for c in cols if c["pins"]]
        if not cols:
            continue
        at = {"table": t["num"] or t["title"] or None, "page": t["pages"][0]}
        if not at["table"]:
            del at["table"]
        out.append({"at": at, "caption": t["caption"], "pages": t["pages"],
                    "page_index": t["page_index"], "columns": cols,
                    "problems": t["problems"]})
        notes += t["problems"]
    return {"tables": out, "notes": notes}


def at_label(at):
    """„Tab. 4-1, S. 3“ bzw. „Pin Functions, S. 3“."""
    tab = (at or {}).get("table")
    if tab is None:
        return f"S. {at.get('page')}"
    lead = "Tab. " if re.match(r"^[A-Z]?\d", str(tab)) else ""
    return f"{lead}{tab}, S. {at.get('page')}"


# ---------------------------------------------------------------- Kommandozeile
def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    import pymupdf
    ap = argparse.ArgumentParser(description="Pin-Tabellen eines Datenblatts lesen")
    ap.add_argument("pdf")
    ap.add_argument("--offset", type=int, default=0, help="Seitenversatz (Katalog page_offset)")
    ap.add_argument("--pages", help="PDF-Seiten 1-basiert, z. B. 3-5")
    a = ap.parse_args(argv)
    pages = None
    if a.pages:
        lo, _, hi = a.pages.partition("-")
        pages = range(int(lo) - 1, int(hi or lo))
    with pymupdf.open(a.pdf) as pdf:
        res = read(pdf, a.offset, pages)
    for t in res["tables"]:
        print(f"{at_label(t['at'])} ({t['caption'] or 'ohne Beschriftung'}), Seiten "
              f"{', '.join(map(str, t['pages']))}")
        for c in t["columns"]:
            print(f"  Spalte „{c['number']}“ / „{c['name']}“: {len(c['pins'])} Pins")
            for n, nm in sorted(c["pins"].items(), key=lambda x: (len(x[0]), x[0])):
                print(f"    {n:>5}  {nm}")
    for n in res["notes"]:
        print(f"Vermerk: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
