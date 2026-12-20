"""Pin-Tabellen lesen (capabilities/literature/pin_tables.py) und Bonding gegen zweite
Quellen abgleichen (app/pin_sources.py) — auf im Test erzeugten PDFs und kleinen
künstlichen Factsheets."""
import pymupdf
import pytest

import pin_sources as ps
import pin_tables as pt


def _grid(page, x0, y0, cells, w=70, h=16, sizes=None, span=None):
    """Tabelle mit Linien; cells = Zeilen mit Zelltexten. sizes: {(Zeile, Spalte): [(Text,
    Größe), …]} für Zellen aus Stücken verschiedener Schriftgröße (Fußnote). span: {Zeile:
    n} = die erste Zelle der Zeile reicht über n Spalten (waagerecht verbunden)."""
    rows, cols = len(cells), len(cells[0])
    for i in range(rows + 1):
        page.draw_line((x0, y0 + i * h), (x0 + cols * w, y0 + i * h))
    for j in range(cols + 1):
        for i in range(rows):
            if 0 < j < (span or {}).get(i, 0):
                continue
            page.draw_line((x0 + j * w, y0 + i * h), (x0 + j * w, y0 + (i + 1) * h))
    for i, row in enumerate(cells):
        for j, txt in enumerate(row):
            x, y = x0 + j * w + 4, y0 + i * h + 12
            for piece, size in (sizes or {}).get((i, j), [(txt, 9)]):
                if piece:
                    page.insert_text((x, y - (2 if size < 9 else 0)), piece, fontsize=size)
                    x += pymupdf.get_text_length(piece, fontsize=size)


@pytest.fixture
def pdf():
    """Deckblatt (Seitenversatz 1), Seite 1: Tab. 4-1 mit zwei Gehäuse-Spalten, Seite 2:
    Fortsetzung mit wiederholtem Kopf; daneben eine Kennwert-Tabelle (keine Pin-Tabelle)."""
    doc = pymupdf.open()
    doc.new_page()
    p = doc.new_page()
    p.insert_text((50, 60), "4 Pin Configuration and Functions", fontsize=12)
    p.insert_text((50, 95), "Table 4-1. Pin Functions", fontsize=10)
    _grid(p, 50, 105, [["NAME", "SOT-23", "WSON", "DESCRIPTION"],
                       ["VDD", "1", "4", "Supply"],
                       ["GND", "2", "2, 5", "Ground"],
                       ["OUT", "3", "1", "Output"],
                       ["EN", "-", "3", "Enable"]],
          sizes={(3, 0): [("OUT", 9), ("1", 6)]})       # Fußnote „OUT¹“
    p.insert_text((50, 300), "Table 6-1. Electrical Characteristics", fontsize=10)
    _grid(p, 50, 310, [["PARAMETER", "MIN", "MAX", "UNIT"],
                       ["Supply", "1", "5", "V"], ["Current", "2", "10", "mA"]])
    q = doc.new_page()
    q.insert_text((50, 95), "Table 4-1. Pin Functions (continued)", fontsize=10)
    _grid(q, 50, 105, [["NAME", "SOT-23", "WSON", "DESCRIPTION"],
                       ["NC", "-", "6", "Not connected"],
                       ["Thermal pad", "", "", "Connect to GND"]], span={2: 3})
    yield doc
    doc.close()


# ---------------------------------------------------------------- Zellen
def test_pin_numbers():
    assert pt.pin_numbers("2, 5") == (["2", "5"], [])
    assert pt.pin_numbers("3, 4,\n9 (EP)") == (["3", "4", "9"], ["9"])
    assert pt.pin_numbers("10–12") == (["10", "11", "12"], [])
    assert pt.pin_numbers("—") == ([], [])
    assert pt.pin_numbers("Thermal Pad") == (["EP"], ["EP"])
    assert pt.pin_numbers("C3") == (["C3"], [])
    assert pt.pin_numbers("NAME") is None
    assert pt.pin_numbers("8 SO") is None


def test_repair_cell_underscore():
    assert pt.repair_cell("RF 2G4\n_") == "RF_2G4"
    assert pt.pin_name("VDDIO(1)") == "VDDIO"


def test_labels_merged_header():
    head = [["PIN", None, "I/O"], ["NAME", "NO.", pt._Up("")]]
    assert pt.labels(head) == ["PIN NAME", "PIN NO.", "I/O"]


# ---------------------------------------------------------------- Tabellen-Leser
def test_read_two_packages_and_continuation(pdf):
    res = pt.read(pdf, page_offset=1)
    assert len(res["tables"]) == 1                      # Kennwert-Tabelle fällt heraus
    t = res["tables"][0]
    assert t["at"] == {"table": "4-1", "page": 1}
    assert t["pages"] == [1, 2]
    cols = {c["number"]: c["pins"] for c in t["columns"]}
    assert cols["SOT-23"] == {"1": "VDD", "2": "GND", "3": "OUT", "EP": "Thermal pad"}
    assert cols["WSON"] == {"4": "VDD", "2": "GND", "5": "GND", "1": "OUT", "3": "EN",
                            "6": "NC", "EP": "Thermal pad"}
    assert pt.at_label(t["at"]) == "Tab. 4-1, S. 1"


def test_read_without_number_column_gives_note():
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((50, 95), "Pin Description", fontsize=10)
    _grid(p, 50, 105, [["Pin Name", "Function"], ["SDA", "Serial Data"], ["SCL", "Clock"]])
    res = pt.read(doc)
    assert res["tables"] == []
    assert any("ohne Pin-Nummern" in n for n in res["notes"])


# ---------------------------------------------------------------- Abgleich
def _ctx(pins, pattern="ABC123<package>", options=None, aliases=None):
    fs = {"part_number": pattern, "pins": pins, "function_aliases": aliases or {}}
    opts = options if options is not None else {
        "package": {"values": {"DBV": "SOT-23", "DRV": "WSON"},
                    "specs": {"DBV": {"family": "SOT23", "pins": 3},
                              "DRV": {"family": "DFN", "pins": 6}}}}
    return ps.Context(path="x.yaml", file="x.yaml", fs=fs, pattern=pattern, options=opts,
                      bonding=ps.bondings(fs))


def test_bondings_list_applies_to_every_package():
    fs = {"pins": [{"name": "VDD", "pin_numbers": ["1"]},
                   {"name": "EP", "pin_numbers": {"M": ["EP"]}}],
          "function_aliases": {"VDD": ["VCC"]}}
    assert ps.bondings(fs) == {"M": {"1": ["VDD", "VCC"], "EP": ["EP"]}}


def test_compare_pins_swap_and_ep():
    ours = {"27": ["VDDCORE"], "29": ["VSW"], "1": ["PA00"], "EP": ["GND"]}
    theirs = {"27": "VSW", "29": "VDDCORE", "1": "PA00", "33": "Exposed Pad"}
    r = ps.compare_pins(ours, theirs)
    assert r["same"] == ["1", "EP"]
    assert [c[0] for c in r["conflict"]] == ["27", "29"]
    assert r["swap"] == "VDDCORE und VSW vertauscht (Pin 27/29)"
    assert r["only_src"] == []


def test_compare_pins_subscript_and_alternatives():
    r = ps.compare_pins({"1": ["VCC1"], "6": ["OUT"]}, {"1": "V CC1", "6": "PG | OUT"})
    assert r["same"] == ["1", "6"]


def test_column_choice_by_header(pdf):
    ctx = _ctx([{"name": "VDD", "pin_numbers": {"DBV": ["1"], "DRV": ["4"]}},
                {"name": "GND", "pin_numbers": {"DBV": ["2"], "DRV": ["2", "5"]}},
                {"name": "OUT", "pin_numbers": {"DBV": ["3"], "DRV": ["1"]}},
                {"name": "EN", "pin_numbers": {"DRV": ["3"]}}])
    tables = pt.read(pdf, 1)["tables"]
    cands = [{"table_id": 0, "pins": c["pins"], "label": c["number"],
              "text": f"{c['number']} | {c['name']} | {tables[0]['caption']}"}
             for c in tables[0]["columns"]]
    chosen, how, _ = ps.choose_columns(ctx, "DBV", cands)
    assert how == "Kopf" and chosen[0]["label"] == "SOT-23"
    chosen, how, _ = ps.choose_columns(ctx, "DRV", cands)
    assert how == "Kopf" and chosen[0]["label"] == "WSON"


def test_column_verdict_option_values_and_device():
    opts = {"pinout": {"values": {"R": "", "V": ""}},
            "package": {"values": {"DBZ": "", "DCK": ""}},
            "packing": {"values": {"R": "Rolle"}}}
    ctx = _ctx([{"name": "GND", "pin_numbers": {"DBZ": ["1"], "RDBZ": ["2"], "DCK": ["1"]}}],
               pattern="TLV803E<pinout><package>[<packing>]", options=opts)
    assert ps.column_verdict(ctx, "DBZ", "DBZ (V PINOUT)")[0] == "no"
    assert ps.column_verdict(ctx, "DBZ", "DCK, DBZ")[0] == "yes"
    assert ps.column_verdict(ctx, "RDBZ", "DBZ (R PINOUT)") == ("yes", 2)
    assert ps.column_verdict(ctx, "RDBZ", "DCK, DBZ") == ("yes", 1)
    ctx2 = _ctx([{"name": "VCC1", "pin_numbers": ["1"]}], pattern="ISO1540<package>")
    assert ps.column_verdict(ctx2, "", "PIN NO. | Table 5-2. Pin Functions—ISO1541")[0] == "no"
    assert ps.column_verdict(ctx2, "", "PIN NO. | Table 5-1. Pin Functions—ISO1540")[0] == "yes"


def test_key_assignments():
    opts = {"pinout": {"values": {"R": "", "V": ""}}, "package": {"values": {"DBZ": "", "": "16 SO"}}}
    assert ps.key_assignments("X<pinout><package>", opts, "RDBZ") == [{"pinout": "R", "package": "DBZ"}]
    assert {"package": ""} in ps.key_assignments("X<pinout><package>", opts, "")


def test_easyeda_reader_unreadable_db(monkeypatch):
    import partsdb.cli as cli

    def boom(_mpn):
        raise RuntimeError("database disk image is malformed")
    monkeypatch.setattr(cli, "get_pinouts", boom)
    ctx = _ctx([{"name": "VDD", "pin_numbers": ["1"]}])
    out, notes = ps.read_easyeda(ctx)
    assert out == [] and "nicht lesbar" in notes[0]


def test_cubemx_reader(tmp_path):
    (tmp_path / "STM32X1C(6-8)Tx.xml").write_text(
        '<?xml version="1.0"?><Mcu xmlns="http://mcd.rou.st.com/modules.php?name=mcu" '
        'Package="LQFP48" RefName="STM32X1C(6-8)Tx"><Pin Name="VBAT" Position="1" Type="Power"/>'
        '<Pin Name="PC13" Position="2" Type="I/O"/></Mcu>', encoding="utf-8")
    opts = {"pins": {"values": {"C": "48"}}, "flash": {"values": {"6": "", "8": ""}},
            "package": {"values": {"T": "LQFP"}}, "temp": {"values": {"6": "", "3": ""}}}
    ctx = _ctx([{"name": "VBAT", "pin_numbers": {"CT": ["1"]}},
                {"name": "PC13", "pin_numbers": {"CT": ["2"]}}],
               pattern="STM32X1<pins><flash><package><temp>[<packing>]", options=opts)
    ctx.cubemx_dir = str(tmp_path)
    out, notes = ps.read_cubemx(ctx)
    assert notes == []
    assert len(out) == 1 and out[0]["key"] == "CT"
    assert out[0]["pins"] == {"1": "VBAT", "2": "PC13"}


def test_cite_state_bonding_sources():
    """Fundstelle im Factsheet gegen die gelesene Pin-Tabelle: belegt, andere Tabelle,
    fehlt (mit Vorschlag), nicht gelesen."""
    read = [{"kind": "Datenblatt", "cite": "X_ds",
             "tables": [{"at": {"table": "7-1", "page": 28}, "pages": [28, 29]}]}]
    ok = ps.cite_state([{"cite": "X_ds", "at": {"table": "Tab. 7.1", "page": 29}}], read)
    assert ok[0] == ps.CITE_OK
    other = ps.cite_state([{"cite": "X_ds", "at": {"table": "7-2", "page": 28}}], read)
    assert other[0] == ps.CITE_OTHER and "7-1" in other[1]
    missing = ps.cite_state([], read)
    assert missing == (ps.CITE_MISSING, 'Vorschlag: {cite: X_ds, at: {table: "7-1", page: 28}}')
    assert ps.cite_state([{"cite": "X_ds", "at": {"figure": "3", "page": 8}}], [])[0] == ps.CITE_UNREAD
