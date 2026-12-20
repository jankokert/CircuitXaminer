"""
bom_xlsx.py - Stückliste in die Excel-Vorlage schreiben.

Die Vorlage (Standard: knowledge/bom/bom_template.xlsx) trägt ihre Kopfdaten als
Excel-Namen (Formeln > Namens-Manager): `Project_Name`, `SCH_Version`, `Variant` …
Jeder Name, für den die Metadaten einen Wert haben, wird befüllt; Namen ohne Wert
bleiben, wie sie sind. So kann eine Vorlage Felder ergänzen oder weglassen, ohne dass
sich der Code ändert.

Der Tabellenblock steht an zwei Platzhaltern: die Zelle mit `<HEADER>` ist die linke
obere Ecke der Kopfzeile und liefert ihren Stil, die Zelle mit `<CONTENT>` den Stil der
Zeilen. Alles ab der Kopfzeile wird aus der Spaltenauswahl erzeugt, linksbündig.

Bilder der Vorlage (Logo) behalten ihre Größe: die Spaltenbreiten der Tabelle würden ein
an Zellen verankertes Bild sonst mitstrecken. Die Warnung „Als Text gespeicherte Zahl“
(Artikelnummern sind Text, damit führende Nullen bleiben) wird für das Blatt
abgeschaltet.
"""
import copy
import math
import posixpath
import re
import shutil
import tempfile
import zipfile

import openpyxl
from openpyxl.drawing.spreadsheet_drawing import OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.comments import Comment
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import pixels_to_EMU

HEADER_MARK = "<HEADER>"
CONTENT_MARK = "<CONTENT>"
MISSING_FILL = PatternFill("solid", fgColor="FFFFC7CE")    # MPN fehlt (nicht generisch)
NOTES_FILL = PatternFill("solid", bgColor="FFFFFF00")      # Wichtige Bemerkung gesetzt
DNP_TITLE = "Nicht bestückt"         # Vorgabe; der Katalog setzt `titles: dnp/sum`
SUM_TITLE = "Summe"
LINE_HEIGHT = 12.75                                        # Punkt je Textzeile (Arial 10)
# Breite je Zeichen in Excel-Zeichen (Einheit = Breite einer Ziffer in Arial 10):
# Großbuchstaben sind breiter, schmale Zeichen schmaler. Ohne diese Abstufung ist eine
# Spalte mit langen Bibliotheksnamen in Großbuchstaben zu schmal, Excel bricht um und
# vergrößert die Zeile.
WIDE_CHARS, WIDE_WIDTH = "MWmw@%", 1.45
UPPER_WIDTH = 1.2
NARROW_CHARS, NARROW_WIDTH = ".,:;'|!ijlIft()[] ", 0.55
BOLD_FACTOR = 1.12                                         # fette Kopfzeile ist breiter
WIDTH_PAD = 2                                              # Rand je Spalte
MIN_WIDTH = 6
ISSUE_FILL = PatternFill("solid", fgColor="FFFF9999")     # Artikelnummer mit Problem
HINT_FILL = PatternFill("solid", fgColor="FFFFF2CC")      # Preis mit Besonderheit (Kommentar)
# Zellenmarken einer Zeile (row["cell_marks"][Spalte] = {kind, comment}), z.B. Kalkulation
MARK_FILLS = {"missing": MISSING_FILL, "note": HINT_FILL}


def _destination(wb, name):
    """(Blatt, Zelle) eines Excel-Namens oder None."""
    dn = wb.defined_names.get(name)
    if dn is None:
        return None
    for sheet, ref in dn.destinations:
        if sheet in wb.sheetnames:
            return wb[sheet], ref.replace("$", "").split(":")[0]
    return None


def template_names(path):
    """Alle Excel-Namen der Vorlage (für den Dialog: welche Kopfdaten sie kennt)."""
    return list(openpyxl.load_workbook(path).defined_names)


def fill_names(wb, meta):
    """Excel-Namen der Vorlage mit den Metadaten befüllen (nur gesetzte Werte)."""
    for name, value in meta.items():
        if value in (None, ""):
            continue
        dest = _destination(wb, name)
        if dest:
            ws, cell = dest
            ws[cell].value = value


def find_marks(wb):
    """(Blatt, <HEADER>-Zelle, <CONTENT>-Zelle) der Vorlage."""
    for ws in wb:
        head = body = None
        for row in ws.iter_rows():
            for c in row:
                if c.value == HEADER_MARK:
                    head = c
                elif c.value == CONTENT_MARK:
                    body = c
        if head is not None:
            return ws, head, body
    raise ValueError(f"Vorlage ohne Platzhalter {HEADER_MARK} (Anfang der Tabelle)")


def _left(style_cell):
    """Stil einer Zelle, horizontal linksbündig."""
    al = copy.copy(style_cell.alignment)
    return Alignment(horizontal="left", vertical=al.vertical or "top",
                     wrap_text=True, indent=al.indent)


def _zip_target(z, rels_of, rid_or_type):
    """Ziel einer Beziehung (Id oder Typ-Endung) aus der .rels-Datei zu `rels_of`."""
    folder, name = rels_of.rsplit("/", 1)
    rels = f"{folder}/_rels/{name}.rels"
    if rels not in z.namelist():
        return None
    for m in re.finditer(r"<Relationship\b[^>]*>", z.read(rels).decode("utf-8")):
        tag = m.group(0)
        if f'Id="{rid_or_type}"' in tag or re.search(rf'Type="[^"]*/{rid_or_type}"', tag):
            target = re.search(r'Target="([^"]+)"', tag).group(1)
            return posixpath.normpath(target.lstrip("/") if target.startswith("/")
                                      else posixpath.join(folder, target))
    return None


def _sheet_part(z, sheet_index):
    """Datei des Blatts Nr. `sheet_index` (Reihenfolge in workbook.xml) im Archiv."""
    rid = re.findall(r'<sheet\s[^>]*r:id="([^"]+)"',
                     z.read("xl/workbook.xml").decode("utf-8"))[sheet_index]
    return _zip_target(z, "xl/workbook.xml", rid)


def image_extents(path, sheet_index):
    """Angezeigte Bildgrößen (cx, cy in EMU) eines Blatts der Vorlage, in der Reihenfolge
    der Bilder (openpyxl liest die Größe einer Zellen-Verankerung nicht mit)."""
    with zipfile.ZipFile(path) as z:
        sheet = _sheet_part(z, sheet_index)
        drawing = sheet and _zip_target(z, sheet, "drawing")
        if not drawing:
            return []
        xml = z.read(drawing).decode("utf-8")
    return [(int(cx), int(cy)) for cx, cy in
            re.findall(r'<a:xfrm\b[^>]*>\s*<a:off\b[^>]*/>\s*<a:ext cx="(\d+)" cy="(\d+)"', xml)]


def _pin_images(ws, extents):
    """An Zellen verankerte Bilder auf ihre Größe in der Vorlage festlegen, bevor die
    Tabelle Spaltenbreiten setzt (ohne Größe: Breite der Vorlage, Seitenverhältnis des
    Bilds)."""
    for i, im in enumerate(ws._images):
        a = im.anchor
        if getattr(a, "to", None) is None:
            continue
        if i < len(extents):
            cx, cy = extents[i]
        else:
            cx = pixels_to_EMU(im.width)
            cy = pixels_to_EMU(im.height)
        im.anchor = OneCellAnchor(_from=a._from, ext=XDRPositiveSize2D(cx, cy))


def _formula(src, col_of, qty_col, row):
    expr = src[len("formula:"):]
    if "{qty}" in expr:
        if not qty_col:
            return None
        expr = expr.replace("{qty}", f"{qty_col}{row}")
    while "{" in expr:
        key = expr[expr.index("{") + 1:expr.index("}")]
        if key not in col_of:
            return None                              # Bezugsspalte nicht gewählt
        expr = expr.replace("{" + key + "}", f"{col_of[key]}{row}")
    return expr


def _lines(value):
    """Textzeilen einer Zelle (Umbrüche stehen im Text, die Spalten sind breit genug)."""
    return 1 if value is None else str(value).count("\n") + 1


def _text_width(value, bold=False):
    """Spaltenbreite (Excel-Zeichen), in die die längste Zeile ohne Umbruch passt."""
    if value is None or str(value).startswith("="):
        return 0
    longest = max(sum(_char_width(ch) for ch in seg) for seg in str(value).split("\n"))
    return math.ceil(longest * (BOLD_FACTOR if bold else 1.0) + WIDTH_PAD)


def _char_width(ch):
    if ch in WIDE_CHARS:
        return WIDE_WIDTH
    if ch in NARROW_CHARS:
        return NARROW_WIDTH
    return UPPER_WIDTH if ch.isupper() else 1.0


def column_widths(columns, rows):
    """Breite je Spalte: längster Kopf- oder Zellentext (Formeln zählen nicht)."""
    out = []
    for col in columns:
        w = max([_text_width(col.get("header") or col["key"], bold=True)]
                + [_text_width(r["values"].get(col["key"])) for r in rows])
        out.append(max(w, MIN_WIDTH))
    return out


def write(template, out_path, meta, table):
    """Stückliste schreiben. `table` = Ergebnis von `bom.build` ({columns, rows}).
    Optional (Kalkulation, `bom_cost.apply`): Spalte mit `number_format`; Zeile mit
    `cell_marks` {Spalte: {kind: missing|note, comment}}; `table["footer"]` = Zeilen unter
    der Summe, je {label, cells: {Spalte: Wert oder Formel mit {sum} = Summenzelle der
    Spalte}, number_format}. Rückgabe: Anzahl der Zeilen."""
    wb = openpyxl.load_workbook(template)
    fill_names(wb, meta)
    ws, head, body = find_marks(wb)
    _pin_images(ws, image_extents(template, wb.sheetnames.index(ws.title)))
    head_row, col0 = head.row, head.column
    head_style = copy.copy(head._style)
    body_cell = body if body is not None else ws.cell(head_row + 1, col0)
    body_style = copy.copy(body_cell._style)
    head_align, body_align = _left(head), _left(body_cell)
    columns, rows = table["columns"], table["rows"]
    titles = table.get("titles") or {}

    # Bereich ab der Kopfzeile leeren (Platzhalter, Musterzeilen der Vorlage)
    for rng in list(ws.merged_cells.ranges):
        if rng.max_row >= head_row and rng.min_col >= col0:
            ws.unmerge_cells(str(rng))
    for r in range(head_row, max(ws.max_row, head_row + 1) + 1):
        ws.row_dimensions[r].height = None
        for c in range(col0, max(ws.max_column, col0 + len(columns)) + 1):
            ws.cell(r, c).value = None

    def put(r, c, value, style, align):
        cell = ws.cell(r, c, value)
        cell._style = copy.copy(style)
        cell.alignment = align
        return cell

    col_of = {col["key"]: get_column_letter(col0 + i) for i, col in enumerate(columns)}
    qty_col = col_of.get("quantity")
    widths = column_widths(columns, rows)

    for i, col in enumerate(columns):
        put(head_row, col0 + i, col.get("header") or col["key"], head_style, head_align)
        ws.column_dimensions[get_column_letter(col0 + i)].width = widths[i]
    ws.row_dimensions[head_row].height = LINE_HEIGHT * max(
        _lines(col.get("header")) for col in columns)

    r = first = head_row + 1
    dnp_started = False
    for row in rows:
        if row["dnp"] and not dnp_started:
            dnp_started = True
            c = put(r, col0, titles.get("dnp", DNP_TITLE), body_style,                       # ragt nach rechts
                    Alignment(horizontal="left", vertical=body_align.vertical))
            c.font = Font(name=c.font.name, size=c.font.sz, bold=True)
            ws.row_dimensions[r].height = LINE_HEIGHT
            r += 1
        n = 1
        for i, col in enumerate(columns):
            src = col.get("source") or ""
            value = (_formula(src, col_of, qty_col, r) if src.startswith("formula:")
                     else row["values"].get(col["key"]))
            if isinstance(value, str) and value.startswith("=") and "{qty}" in value:
                value = value.replace("{qty}", f"{qty_col}{r}")      # Formel der Kalkulation
            c = put(r, col0 + i, value, body_style, body_align)
            if col.get("number_format"):
                c.number_format = col["number_format"]
            mark = (row.get("cell_marks") or {}).get(col["key"])
            if mark:
                if mark.get("kind") in MARK_FILLS:
                    c.fill = MARK_FILLS[mark["kind"]]
                if mark.get("comment"):
                    c.comment = Comment(mark["comment"], "CircuitXaminer", width=360, height=60)
            if col["key"] == "mpn" and row["missing_mpn"] and not row["dnp"]:
                c.fill = MISSING_FILL
            if col["key"] == "customer_pn" and row.get("article_issues"):
                c.fill = ISSUE_FILL
                c.comment = Comment("\n".join(row["article_issues"]), "CircuitXaminer",
                                    width=360, height=30 + 16 * len(row["article_issues"]))
            n = max(n, _lines(value))
        ws.row_dimensions[r].height = LINE_HEIGHT * n       # fest: Excel passt nicht nach
        r += 1
    last = r - 1

    # Summenzeile
    if rows and any(col.get("sum") for col in columns):
        label_col = next((i for i, col in enumerate(columns) if not col.get("sum")), None)
        for i, col in enumerate(columns):
            letter = get_column_letter(col0 + i)
            c = put(r, col0 + i, None, head_style, head_align)
            if col.get("sum"):
                c.value = f"=SUM({letter}{first}:{letter}{last})"
                if col.get("number_format"):
                    c.number_format = col["number_format"]
            elif i == label_col:
                c.value = titles.get("sum", SUM_TITLE)
        ws.row_dimensions[r].height = LINE_HEIGHT
        sum_row = r
        for foot in table.get("footer") or ():
            r += 1
            for i, col in enumerate(columns):
                value = foot["cells"].get(col["key"])
                if isinstance(value, str) and "{sum}" in value:
                    value = value.replace("{sum}", f"{get_column_letter(col0 + i)}{sum_row}")
                c = put(r, col0 + i, value, head_style, head_align)
                if value is not None and foot.get("number_format"):
                    c.number_format = foot["number_format"]
                if i == label_col:                           # ragt nach rechts
                    c.value = foot["label"]
                    c.alignment = Alignment(horizontal="left", vertical=head_align.vertical)
            ws.row_dimensions[r].height = LINE_HEIGHT

    if "notes" in col_of and rows:
        letter = col_of["notes"]
        # gelb nur echte Bemerkungen, nicht der Standard-Hinweis generischer Teile
        note = str(table.get("generic_note") or "").replace('"', '""')
        ws.conditional_formatting.add(
            f"{letter}{first}:{letter}{last}",
            FormulaRule(formula=[f'AND({letter}{first}<>"",{letter}{first}<>"{note}")'],
                        fill=NOTES_FILL))

    # Kopfzeile fixieren nur auf Wunsch (`bom: freeze_header:`); sonst auch eine
    # Fixierung der Vorlage aufheben
    ws.freeze_panes = ws.cell(head_row + 1, col0) if table.get("freeze_header") else None
    ws.print_title_rows = f"{head_row}:{head_row}"
    end = get_column_letter(col0 + len(columns) - 1)
    if rows:
        ws.auto_filter.ref = f"{get_column_letter(col0)}{head_row}:{end}{last}"
    if table.get("extra_sheet"):
        write_extra_sheet(wb, table["extra_sheet"], head_style, body_style)
    wb.save(out_path)
    ignore_text_numbers(out_path, wb.sheetnames.index(ws.title),
                        f"{get_column_letter(col0)}{head_row}:{end}{r}")
    return len(rows)


def write_extra_sheet(wb, sheet, head_style, body_style):
    """Zweites Blatt hinter die Stückliste schreiben (Kalkulation: HTN-Alternativen).
    `sheet` = {title, header: [Text], rows: [[Wert, …]], number_formats: {Spaltenindex:
    Format}}; Kopf in Zeile 1, Daten ab Zeile 2 — darauf verweisen Formeln der Tabelle.
    Stile wie Kopf- und Inhaltszeile der Stückliste."""
    if sheet["title"] in wb.sheetnames:
        del wb[sheet["title"]]
    ws = wb.create_sheet(sheet["title"])
    formats = sheet.get("number_formats") or {}
    left = Alignment(horizontal="left", vertical="top", wrap_text=True)
    for i, text in enumerate(sheet["header"]):
        c = ws.cell(1, i + 1, text)
        c._style = copy.copy(head_style)
        c.alignment = left
        width = max([_text_width(text, bold=True)]
                    + [_text_width(row[i]) for row in sheet["rows"] if i < len(row)])
        ws.column_dimensions[get_column_letter(i + 1)].width = max(width, MIN_WIDTH)
    ws.row_dimensions[1].height = LINE_HEIGHT * max(_lines(t) for t in sheet["header"])
    for r, row in enumerate(sheet["rows"], start=2):
        for i, value in enumerate(row):
            c = ws.cell(r, i + 1, value)
            c._style = copy.copy(body_style)
            c.alignment = left
            if i in formats:
                c.number_format = formats[i]
    return ws


def ignore_text_numbers(path, sheet_index, sqref):
    """Excel-Warnung „Als Text gespeicherte Zahl“ für `sqref` abschalten
    (<ignoredErrors> im Blatt; openpyxl kennt das Element nicht)."""
    with zipfile.ZipFile(path) as z:
        name = _sheet_part(z, sheet_index)
        xml = z.read(name).decode("utf-8")
        items = {i.filename: z.read(i.filename) for i in z.infolist()}
        infos = z.infolist()
    tag = f'<ignoredErrors><ignoredError sqref="{sqref}" numberStoredAsText="1"/></ignoredErrors>'
    # Reihenfolge laut Schema: ignoredErrors vor drawing/legacyDrawing/tableParts/extLst
    m = re.search(r"<(drawing|legacyDrawing|legacyDrawingHF|picture|oleObjects|controls"
                  r"|webPublishItems|tableParts|extLst)\b", xml)
    pos = m.start() if m else xml.rindex("</worksheet>")
    items[name] = (xml[:pos] + tag + xml[pos:]).encode("utf-8")
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
    tmp.close()
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED) as z:
        for info in infos:
            z.writestr(info, items[info.filename])
    shutil.move(tmp.name, path)
