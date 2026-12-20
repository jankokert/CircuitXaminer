"""pinout_table.py - Steckerbelegung aus einer Tabelle (Excel) lesen.

Eine projektspezifische Belegung (z.B. das Pin-Mapping eines Steckmoduls) steht als
Excel-Liste neben dem Projekt und ist führend. Welche Spalten Pinnummer und Netzname
tragen, sagt die Projektdatei (`pinouts:` in project.cix) — hier wird nichts geraten:

    pinouts:
      MODUL:
        source: "../../30_PinMapping/Board C_Pinmapping.xlsx"
        sheet: "Modul-Belegung"        # ohne Angabe: erstes Tabellenblatt
        header_row: 1                 # ohne Angabe: 1
        columns:
          pin: "Pin"                  # Spaltenkopf (Text) oder Spaltennummer ab 1
          net: "Netzname"
          function: "Funktion / Peripherie"   # optional, z.B. UART4_RX

Ergebnis: Pin -> Netzname, Pin -> Funktion, dazu die Probleme der Tabelle (Datei/Blatt/Spalte fehlt,
Pin doppelt). Ein leeres Netzfeld heißt „keine Vorgabe“ und bleibt draußen; der
Netzname `-` (NO_CONNECT) heißt „an diesem Pin darf nichts angeschlossen sein“.
"""
import os

NO_CONNECT = "-"


def _cell_text(v):
    """Zellwert als Text: 1 und 1.0 -> '1', Text getrimmt, leer -> ''."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _column(spec, header):
    """Spaltenangabe -> Index ab 0 (None, wenn es sie nicht gibt). Zahl = Spaltennummer
    ab 1, Text = Spaltenkopf (ohne Rücksicht auf Groß-/Kleinschreibung)."""
    if isinstance(spec, int) and not isinstance(spec, bool):
        return spec - 1 if spec >= 1 else None
    want = _cell_text(spec).casefold()
    for i, h in enumerate(header):
        if want and _cell_text(h).casefold() == want:
            return i
    return None


def from_rows(rows, columns, header_row=1):
    """Tabellenzeilen (Listen von Zellwerten, Zeile 1 zuerst) -> {"pins": {Pin: Netz},
    "functions": {Pin: Funktion}, "problems": [Text, …]}. Rein, ohne Datei — die Excel-Hülle ist `load`."""
    rows = list(rows)
    problems = []
    if len(rows) < header_row:
        return {"pins": {}, "problems": [f"Kopfzeile {header_row} fehlt (Tabelle hat "
                                         f"{len(rows)} Zeilen)."]}
    header = list(rows[header_row - 1])
    idx = {}
    for role in ("pin", "net"):
        spec = (columns or {}).get(role)
        i = _column(spec, header) if spec is not None else None
        if i is None:
            problems.append(f"Spalte '{role}' ({spec!r}) nicht in Kopfzeile {header_row} "
                            f"gefunden.")
        idx[role] = i
    if None in idx.values():
        return {"pins": {}, "problems": problems}
    fn_spec = (columns or {}).get("function")
    fn_col = _column(fn_spec, header) if fn_spec is not None else None
    if fn_spec is not None and fn_col is None:
        problems.append(f"Spalte 'function' ({fn_spec!r}) nicht in Kopfzeile {header_row} "
                        f"gefunden.")
    pins, functions, dups = {}, {}, []
    for row in rows[header_row:]:
        row = list(row)
        pin = _cell_text(row[idx["pin"]] if idx["pin"] < len(row) else None)
        net = _cell_text(row[idx["net"]] if idx["net"] < len(row) else None)
        if not pin or not net:
            continue
        if pin in pins and pins[pin] != net:
            dups.append(pin)
        pins.setdefault(pin, net)
        fn = _cell_text(row[fn_col] if fn_col is not None and fn_col < len(row) else None)
        if fn:
            functions.setdefault(pin, fn)
    if dups:
        problems.append(f"Pin mehrfach mit verschiedenen Netzen belegt: {', '.join(dups)} "
                        f"(erster Eintrag gilt).")
    return {"pins": pins, "functions": functions, "problems": problems}


def peek(path, sheet=None, header_row=1):
    """Für die Auswahl in der App: {"sheets": [Namen], "sheet": gewähltes Blatt,
    "header": [Zellwerte der Kopfzeile], "error": Text|None}."""
    out = {"sheets": [], "sheet": None, "header": [], "error": None}
    if not path or not os.path.isfile(path):
        out["error"] = "Datei nicht gefunden."
        return out
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        out["error"] = f"Datei nicht lesbar ({e})."
        return out
    try:
        out["sheets"] = list(wb.sheetnames)
        name = sheet if sheet in wb.sheetnames else wb.sheetnames[0]
        out["sheet"] = name
        for i, row in enumerate(wb[name].iter_rows(values_only=True), start=1):
            if i == header_row:
                out["header"] = [_cell_text(v) for v in row]
                break
    finally:
        wb.close()
    return out


def load(path, columns, sheet=None, header_row=1):
    """Excel-Datei (.xlsx/.xlsm) lesen -> wie `from_rows`. Formeln zählen mit ihrem
    zuletzt gespeicherten Wert."""
    if not path or not os.path.isfile(path):
        return {"pins": {}, "problems": [f"Datei nicht gefunden: {path}"]}
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:                               # kaputte/gesperrte Datei
        return {"pins": {}, "problems": [f"Datei nicht lesbar: {path} ({e})"]}
    try:
        if sheet is None:
            ws = wb.worksheets[0]
        elif sheet in wb.sheetnames:
            ws = wb[sheet]
        else:
            return {"pins": {}, "problems": [
                f"Tabellenblatt '{sheet}' fehlt (vorhanden: {', '.join(wb.sheetnames)})."]}
        return from_rows(ws.iter_rows(values_only=True), columns, header_row)
    finally:
        wb.close()
