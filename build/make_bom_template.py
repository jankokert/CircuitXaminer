"""
make_bom_template.py - Die neutrale Stücklisten-Vorlage knowledge/bom/bom_template.xlsx
erzeugen: eigener, schlichter Entwurf (kein Logo, keine Firmenangaben, keine
Freigabefelder; Metadaten nur „CircuitXaminer“).

    .venv\\Scripts\\python.exe build\\make_bom_template.py [<Ziel.xlsx>]

Aufbau, den capabilities/bom/bom_xlsx.py erwartet: Kopfdaten als Excel-Namen (Werte aus
bom_export: Project_Name, Project_Customer, PCBA, Variant, SCH_Version, SCH_Engineer,
Data_Source, Report_Date, Report_Time), darunter die Platzhalter `<HEADER>` (Stil der
Kopfzeile) und `<CONTENT>` (Stil der Zeilen). Namen, die eine Vorlage nicht kennt, bleiben
ungefüllt. Eine eigene Vorlage (z. B. mit Logo) legt man als
app/assets/branding/bom_template.xlsx ab; die App nimmt sie dann statt dieser.
"""
import datetime
import os
import sys

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.workbook.defined_name import DefinedName

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT = os.path.join(REPO, "knowledge", "bom", "bom_template.xlsx")
SHEET = "Stückliste"
FONT = "Calibri"
ACCENT = "FF2F5597"                    # Titel und Linie
SHADE = "FFEEF2F8"                     # Kopfzeile der Tabelle

# Kopfdaten in zwei Spaltenpaaren: (Zeile, Spalte Beschriftung, Beschriftung, Excel-Name);
# der Wert steht zwei Spalten rechts der Beschriftung.
FIELDS = [
    (4, "A", "Baugruppe", "PCBA"),
    (5, "A", "Variante", "Variant"),
    (6, "A", "Kunde", "Project_Customer"),
    (4, "F", "Schaltplan-Stand", "SCH_Version"),
    (5, "F", "Quelle", "Data_Source"),
    (6, "F", "Entwickler", "SCH_Engineer"),
    (7, "F", "Erzeugt am", "Report_Date"),
    (8, "F", "um", "Report_Time"),
]
HEAD_ROW = 10


def _col(letter, offset):
    return chr(ord(letter) + offset)


def build(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = SHEET
    names = wb.defined_names

    ws["A1"] = "Stückliste"
    ws["A1"].font = Font(name=FONT, size=18, bold=True, color=ACCENT)
    ws["A2"].font = Font(name=FONT, size=13, bold=True)          # Projektname
    names["Project_Name"] = DefinedName("Project_Name", attr_text=f"'{SHEET}'!$A$2")
    line = Side(style="medium", color=ACCENT)
    for c in "ABCDEFGHIJ":
        ws[f"{c}2"].border = Border(bottom=line)

    label_font = Font(name=FONT, size=9, color="FF595959")
    value_font = Font(name=FONT, size=10)
    for row, col, label, name in FIELDS:
        ws[f"{col}{row}"] = label
        ws[f"{col}{row}"].font = label_font
        val = f"{_col(col, 2)}{row}"
        ws[val].font = value_font
        ws[val].alignment = Alignment(horizontal="left")
        names[name] = DefinedName(name, attr_text=f"'{SHEET}'!${_col(col, 2)}${row}")

    thin = Side(style="thin", color="FFA6A6A6")
    head = ws[f"A{HEAD_ROW}"]
    head.value = "<HEADER>"
    head.font = Font(name=FONT, size=10, bold=True)
    head.fill = PatternFill("solid", fgColor=SHADE)
    head.border = Border(top=thin, bottom=thin)
    head.alignment = Alignment(vertical="center", wrap_text=True)
    body = ws[f"A{HEAD_ROW + 1}"]
    body.value = "<CONTENT>"
    body.font = Font(name=FONT, size=10)
    body.border = Border(bottom=Side(style="hair", color="FFD9D9D9"))
    body.alignment = Alignment(vertical="top", wrap_text=True)

    ws.sheet_view.showGridLines = False
    ws.freeze_panes = f"A{HEAD_ROW + 1}"
    ws.print_title_rows = f"{HEAD_ROW}:{HEAD_ROW}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.oddFooter.left.text = "&A"
    ws.oddFooter.right.text = "Seite &P / &N"

    p = wb.properties
    p.creator = p.lastModifiedBy = "CircuitXaminer"
    p.title = "Stückliste"
    p.created = p.modified = datetime.datetime(2026, 1, 1)
    wb.save(path)
    return path


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else DEFAULT))
