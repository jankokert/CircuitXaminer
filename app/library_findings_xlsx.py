"""library_findings_xlsx.py - Übergabeliste der Library-Befunde als Excel, fortgeschrieben.

Die Liste geht an die Library-Verantwortlichen des Kunden und wird bei jedem Lauf
fortgeschrieben, nicht neu erzeugt:
  - Jede Zeile hat eine feste Nummer (L0001 …) und einen Schlüssel (Regel | Partition |
    Bauteilname, Spalte ausgeblendet), über den ein neuer Lauf sie wiederfindet.
  - Status und Kommentar gehören dem Kunden und bleiben erhalten. Ausnahme: Ein als
    korrigiert gemeldeter Befund, der wieder auftaucht, wird „wieder offen“.
  - Ein Befund, der nicht mehr auftaucht, fällt aus der Liste (seine Nummer wird nicht
    wieder vergeben).
  - Schweregrad, Projekt, Artikelnummer, Befund und Abhilfe kommen aus dem aktuellen Lauf.
  - Von Hand eingetragene Zeilen (ohne Schlüssel, z. B. ein Pinning-Fehler aus der
    Inbetriebnahme) bekommen Nummer und Schlüssel „MANUELL|…“ und bleiben, wie sie sind.
Blatt „Befunde“ (eine Zeile je Befund), Blatt „Info“ (Stand, Projekte, Zählung).
"""
import datetime
import os

import library_audit
import openpyxl
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

SHEET = "Befunde"
INFO = "Info"

OPEN, AGAIN, WORKING, FIXED, NO_FAULT = (
    "offen", "wieder offen", "in Arbeit", "korrigiert", "kein Fehler")
STATUSES = (OPEN, AGAIN, WORKING, FIXED, NO_FAULT)

# (Spaltenkopf, Feld, Breite)
COLUMNS = (
    ("Nr.", "id", 8),
    ("Schweregrad", "priority", 12),
    ("Status", "status", 16),
    ("Projekt", "projects", 16),
    ("Library", "partition", 22),
    ("Bauteilname", "part_name", 42),
    ("Artikelnummer", "article_no", 14),
    ("Prüfung", "title", 30),
    ("Befund", "msg", 60),
    ("Was ist zu tun", "todo", 40),
    ("Kommentar", "comment", 40),
    ("Erkannt am", "first_seen", 12),
    ("Zuletzt erkannt", "last_seen", 14),
    ("Schlüssel", "key", 10),
)
FIELDS = [c[1] for c in COLUMNS]
CUSTOMER_FIELDS = ("status", "comment")
PRIO_FILL = {"hoch": "F8CBAD", "mittel": "FFE699", "niedrig": "E2EFDA"}


MANUAL = "MANUELL"


def key_of(f):
    return f"{f['rule']}|{f.get('partition') or ''}|{f['part_name']}"


def manual_key(row):
    return (f"{MANUAL}|{row.get('partition') or ''}|{row['part_name']}|"
            f"{row.get('title') or row.get('msg') or ''}")


def read(path):
    """Zeilen einer vorhandenen Liste als Dicts (Felder aus COLUMNS); [] ohne Datei."""
    if not path or not os.path.exists(path):
        return []
    wb = openpyxl.load_workbook(path)
    if SHEET not in wb.sheetnames:
        return []
    ws = wb[SHEET]
    head = [c.value for c in ws[1]]
    by_head = {h: f for h, f, _ in COLUMNS}
    rows = []
    for values in ws.iter_rows(min_row=2, values_only=True):
        row = {by_head[h]: v for h, v in zip(head, values) if h in by_head}
        if not row.get("key") and row.get("part_name"):        # von Hand eingetragen
            row["key"] = manual_key(row)
        if row.get("key"):
            rows.append(row)
    return rows


def merge(old, findings, today=None):
    """Alte Zeilen + Befunde des Laufs -> neue Zeilen (Reihenfolge: alte zuerst, neue
    hinten, jeweils mit fester Nummer). Alte Zeilen ohne Befund im Lauf entfallen, von
    Hand eingetragene bleiben."""
    today = today or datetime.date.today().isoformat()
    current = {key_of(f): f for f in findings}
    used_nums = [int(r["id"][1:]) for r in old if str(r.get("id") or "")[1:].isdigit()]
    next_num = max(used_nums, default=0) + 1
    out = []
    seen = set()
    for r in old:
        r = dict(r)
        if not str(r.get("id") or "").strip():
            r["id"] = f"L{next_num:04d}"
            next_num += 1
        if r["key"].startswith(MANUAL + "|"):
            r["status"] = r.get("status") or OPEN
            r["first_seen"] = r.get("first_seen") or today
            out.append(r)
            continue
        f = current.get(r["key"])
        if f is None:
            continue
        seen.add(r["key"])
        r.update(_from_finding(f))
        r["last_seen"] = today
        if r.get("status") == FIXED:
            r["status"] = AGAIN
        elif r.get("status") not in STATUSES:
            r["status"] = OPEN
        out.append(r)
    for k, f in current.items():
        if k in seen:
            continue
        r = {"id": f"L{next_num:04d}", "key": k, "status": OPEN, "comment": None,
             "first_seen": today, "last_seen": today}
        r.update(_from_finding(f))
        next_num += 1
        out.append(r)
    return out


def manual(part_name, title, msg, todo, priority="hoch", partition=None, article_no=None,
           projects="", comment=None, today=None):
    """Von Hand erkannter Befund als Zeile (Pinning, Polarität … vor der Automatik)."""
    today = today or datetime.date.today().isoformat()
    row = {"id": None, "priority": priority, "status": OPEN, "projects": projects or "—",
           "partition": partition, "part_name": part_name, "article_no": article_no,
           "title": title, "msg": msg, "todo": todo, "comment": comment,
           "first_seen": today, "last_seen": today}
    row["key"] = manual_key(row)
    return row


def _from_finding(f):
    return {"priority": f["priority"], "projects": ", ".join(f["projects"]) or "—",
            "partition": f.get("partition"), "part_name": f["part_name"],
            "article_no": f.get("article_no"), "title": f["title"], "msg": f["msg"],
            "todo": f["todo"]}


def write(path, rows, info):
    """Liste schreiben. info: [(Bezeichnung, Wert)] für das Blatt „Info“."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = SHEET
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="D9D9D9")
    for col, (head, _, width) in enumerate(COLUMNS, 1):
        c = ws.cell(row=1, column=col, value=head)
        c.font, c.fill = bold, head_fill
        ws.column_dimensions[get_column_letter(col)].width = width
    top = Alignment(vertical="top")              # einzeilig: lange Texte laufen über
    for i, r in enumerate(rows, 2):
        for col, field in enumerate(FIELDS, 1):
            ws.cell(row=i, column=col, value=r.get(field)).alignment = top
    last = get_column_letter(len(COLUMNS))
    n = max(len(rows) + 1, 2)
    ws.freeze_panes = "A2"                       # nur die Kopfzeile
    ws.auto_filter.ref = f"A1:{last}{n}"
    ws.column_dimensions[get_column_letter(FIELDS.index("key") + 1)].hidden = True
    status_col = get_column_letter(FIELDS.index("status") + 1)
    dv = DataValidation(type="list", formula1='"' + ",".join(STATUSES) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"{status_col}2:{status_col}{max(n, 1000)}")
    prio_col = get_column_letter(FIELDS.index("priority") + 1)
    for prio, color in PRIO_FILL.items():
        ws.conditional_formatting.add(
            f"{prio_col}2:{prio_col}{n}",
            FormulaRule(formula=[f'${prio_col}2="{prio}"'],
                        fill=PatternFill("solid", fgColor=color)))

    wi = wb.create_sheet(INFO)
    for i, (label, value) in enumerate(info, 1):
        wi.cell(row=i, column=1, value=label).font = bold
        wi.cell(row=i, column=2, value=value)
    wi.column_dimensions["A"].width = 28
    wi.column_dimensions["B"].width = 80
    wb.save(path)


def sort(rows, project_order):
    """Zeilen in der Reihenfolge des Audits (library_audit.order_key): Projektgruppen in
    der Reihenfolge der Projektliste, unbenutzte Teile danach, Namenskonvention zuletzt.
    Die Nummern bleiben, wie sie sind."""
    def key(r):
        projects = [p for p in str(r.get("projects") or "").split(", ") if p and p != "—"]
        return library_audit.order_key(str(r.get("key") or "").split("|")[0],
                                        r.get("priority"), projects, project_order,
                                        r.get("partition"), r.get("part_name"))
    return sorted(rows, key=key)


def summary(rows):
    """{(Schweregrad, Status): Anzahl} der Zeilen."""
    out = {}
    for r in rows:
        k = (r.get("priority"), r.get("status"))
        out[k] = out.get(k, 0) + 1
    return out
