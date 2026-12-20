"""Stückliste: Zeilen (Summe/Einzel, DNP, Sortierung), Kennwerte je Gruppe, Excel-Writer."""
import os
import zipfile

import openpyxl

import bom
import bom_xlsx
import conventions

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = bom.load_catalog(os.path.join(_REPO, "knowledge", "bom", "bom_columns.yaml"))
TEMPLATE = os.path.join(_REPO, "knowledge", "bom", "bom_template.xlsx")
SHEET = bom_xlsx.find_marks(openpyxl.load_workbook(TEMPLATE))[0].title   # Blatt der Tabelle
UNITS = {"rated_voltage": "V", "power_rating": "W", "tolerance": "%",
         "drain_source_voltage": "V", "drain_current": "A", "power_max": "W"}


def unit_of(_category, field):
    return UNITS.get(field, "")


def _r(ref, value, part="10K0_0402_1%_R", **kw):
    return {"refdes": ref, "refdes_base": ref, "kind": "R", "part": part,
            "value_si": value, "value_display": "10K0", "article_no": "4711", **kw}


GENERIC = (None, "resistor", {"category": "resistor",
                              "params": {"package": "0402", "tolerance": 1.0,
                                         "power_rating": 0.063}})
FET_ROW = {"mpn": "PMV450ENEAR", "manufacturer": "Nexperia", "package": "TO-236AB",
           "category": "mosfet",
           "params": {"drain_source_voltage": 60.0, "drain_current": 0.8, "power_max": 0.323}}


def _resolve(comp):
    if comp["kind"] == "R":
        return GENERIC
    return FET_ROW, "mosfet", None


def _parts():
    return [_r("R10", 1e4), _r("R2", 1e4), _r("R1", 1e4),
            _r("R3", 1e4, dnp=True),
            {"refdes": "V13A", "refdes_base": "V13", "kind": "SEMI", "part": "PMV450ENEA",
             "value_display": "PMV450ENEA"},
            {"refdes": "V13B", "refdes_base": "V13", "kind": "SEMI", "part": "PMV450ENEA",
             "value_display": "PMV450ENEA"},
            {"refdes": "B1", "kind": "SENSOR", "part": "Power", "sheet_block": True},
            {"refdes": "NT1", "kind": "NETTIE", "part": "NETTIE"}]


def test_summenstueckliste_menge_zuerst_und_natuerlich_sortiert():
    t = bom.build(_parts(), _resolve, {}, CATALOG, unit_of)
    assert t["columns"][0]["key"] == "quantity"
    assert [r["refs"] for r in t["rows"]] == [["R1", "R2", "R10"], ["V13"]]
    r = t["rows"][0]["values"]
    assert r["quantity"] == 3 and r["designator"] == "R1, R2, R10"
    assert r["value"] == "10 kΩ" and r["tolerance"] == "1 %" and r["power"] == "63 mW"


def test_generisch_ohne_mpn_halbleiter_mit_kennwerten():
    rows = bom.build(_parts(), _resolve, {}, CATALOG, unit_of)["rows"]
    res, fet = rows[0]["values"], rows[1]["values"]
    assert res["mpn"] == "-" and res["manufacturer"] == "-" and not rows[0]["missing_mpn"]
    assert fet["mpn"] == "PMV450ENEAR" and fet["voltage"] == "60 V"
    assert fet["current"] == "800 mA" and fet["power"] == "323 mW"


def test_einzelstueckliste_und_dnp_option():
    single = bom.build(_parts(), _resolve, {"mode": "single"}, CATALOG, unit_of)["rows"]
    assert [r["refs"] for r in single] == [["R1"], ["R2"], ["R10"], ["V13"]]
    with_dnp = bom.build(_parts(), _resolve, {"include_dnp": True}, CATALOG, unit_of)["rows"]
    assert with_dnp[-1]["refs"] == ["R3"] and with_dnp[-1]["dnp"] and with_dnp[-1]["qty"] == 0


def test_variante_bestimmt_bestueckung():
    parts = [_r("R1", 1e4, variants=["B"]), _r("R2", 1e4)]
    rows = bom.build(parts, _resolve, {"variant": "B"}, CATALOG, unit_of)["rows"]
    assert rows[0]["refs"] == ["R2"]


def test_beschreibung_ist_bibliotheksteil_und_sortiert():
    rows = bom.build(_parts(), _resolve, {"sort": "description"}, CATALOG, unit_of)["rows"]
    assert [r["values"]["description"] for r in rows] == ["10K0_0402_1%_R",
                                                         "PMV450ENEA"]


def test_eigene_attribut_spalte():
    parts = [_r("R1", 1e4, attrs={"Lagerort": "526"})]
    cfg = {"columns": ["designator", {"key": "lager", "header": "Lagerort",
                                      "source": "attr:Lagerort"}]}
    t = bom.build(parts, _resolve, cfg, CATALOG, unit_of)
    assert [c["key"] for c in t["columns"]] == ["quantity", "designator", "lager"]
    assert t["rows"][0]["values"]["lager"] == "526"


def test_fmt_number():
    assert bom.fmt_number(0.063, "W") == "63 mW"
    assert bom.fmt_number(4.7, "uF") == "4,7 µF"
    assert bom.fmt_number(0.1, "%") == "0,1 %"
    assert bom.fmt_number(1000.0, "V") == "1 kV"
    assert bom.fmt_number(5000.0, "ppm") == "0,5 %"
    assert bom.fmt_number(20.0, "ppm") == "20 ppm"


def test_excel_namen_platzhalter_und_formeln(tmp_path):
    head = bom_xlsx.find_marks(openpyxl.load_workbook(TEMPLATE))[1].row
    cfg = {"columns": ["designator", "mpn", "unit_price", "total_price"]}
    t = bom.build(_parts(), _resolve, cfg, CATALOG, unit_of)
    out = tmp_path / "bom.xlsx"
    bom_xlsx.write(TEMPLATE, out, {"Project_Name": "Demo"}, t)
    wb = openpyxl.load_workbook(out)
    ws, cell = bom_xlsx._destination(wb, "Project_Name")
    assert ws[cell].value == "Demo"
    ws = wb[SHEET]
    assert [ws.cell(head, c).value for c in (1, 2)] == ["Anzahl", "Bauteile"]
    assert ws.cell(head + 1, 5).value == f"=D{head + 1}*A{head + 1}"
    assert ws.cell(head + 3, 1).value == f"=SUM(A{head + 1}:A{head + 2})"
    assert {ws.cell(r, c).alignment.horizontal for r in (head, head + 1)
            for c in (1, 2, 3)} == {"left"}
    with zipfile.ZipFile(out) as z:
        assert any(b'numberStoredAsText="1"' in z.read(n) for n in z.namelist()
                   if n.startswith("xl/worksheets/"))


def test_artikelnummer_probleme():
    parts = {"R1": _r("R1", 1e4), "R2": _r("R2", 1e3, part="1K00_0402_1%_R"),
             "R3": _r("R3", 1e4, article_no="4712"), "R4": _r("R4", 1e4, article_no=None),
             "R5": _r("R5", 47.0, part="47R0_0402", article_no="9000")}
    library = {"47r0_0402": ("Widerstände.pal", "9001")}
    issues = bom.article_issues(parts, library)
    assert "Artikelnummer 4711 auch bei 1K00_0402_1%_R" in issues["R1"]
    assert any("mehrere Artikelnummern" in w for w in issues["R3"])
    assert issues["R4"] == ["keine Artikelnummer im Schaltplan"]
    assert issues["R5"] == ["Library (Widerstände.pal): 9001"]


def test_artikelnummer_markierung_nur_mit_option(tmp_path):
    parts = [_r("R1", 1e4), _r("R2", 1e3, part="1K00_0402_1%_R")]
    cfg = {"columns": ["designator", "customer_pn"]}
    assert not any(r["article_issues"] for r in
                   bom.build(parts, _resolve, cfg, CATALOG, unit_of)["rows"])
    t = bom.build(parts, _resolve, {**cfg, "flag_articles": True}, CATALOG, unit_of)
    out = tmp_path / "bom.xlsx"
    bom_xlsx.write(TEMPLATE, out, {}, t)
    ws = openpyxl.load_workbook(out)[SHEET]
    head = bom_xlsx.find_marks(openpyxl.load_workbook(TEMPLATE))[1].row
    cell = ws.cell(head + 1, 3)
    assert cell.value == "4711" and cell.fill.fgColor.rgb == bom_xlsx.ISSUE_FILL.fgColor.rgb
    assert "auch bei" in cell.comment.text


def test_bezeichner_umbruch_und_spaltenbreite():
    refs = [f"R{i}" for i in range(1, 13)]
    assert bom.designator_text(refs, 10) == ("R1, R2, R3, R4, R5, R6, R7, R8, R9, R10,\n"
                                             "R11, R12")
    assert "\n" not in bom.designator_text(refs, 0)
    cols = [{"key": "designator", "header": "Ref. Designator"}]
    rows = [{"values": {"designator": bom.designator_text(refs, 10)}}]
    w = bom_xlsx.column_widths(cols, rows)[0]
    assert w == max(bom_xlsx._text_width("R1, R2, R3, R4, R5, R6, R7, R8, R9, R10,"),
                    bom_xlsx._text_width("Ref. Designator", bold=True))


def test_projektdaten_vorbelegung_und_dateiname():
    import bom_export
    import project_info
    man = {"project": "DEMO", "conventions": "knowledge/customers/sinara_conventions.json",
           "project_info": {"schematic_version": 1}}
    info = project_info.effective(man)
    assert info["customer"] == "SINARA" and info["name"] == "DEMO"
    assert info["schematic_version"] == "1"
    proj = {"manifest": man, "project": "DEMO", "schematic": None}
    assert bom_export.default_output(proj) == \
        "../_DOCS/ASS_MD/BOM_SINARA_DEMO_Bill-of-Materials_Rev-1.xlsx"
    other = {"project": "X", "conventions": "knowledge/customers/sinara_conventions.json"}
    assert bom_export.default_output({"manifest": other, "project": "X", "schematic": None}) \
        .endswith("BOM_SINARA_X_Bill-of-Materials_Rev-XX.xlsx")       # Version fehlt


def test_set_path_unter_leerem_inline_block(tmp_path):
    import project_yaml
    p = tmp_path / "project.cix"
    p.write_text("project: X\nbom:\n  mode: sum\n\nproject_info: {}\n\n", encoding="utf-8")
    project_yaml.set_path(str(p), ["project_info", "customer"], "ACME")
    project_yaml.set_path(str(p), ["project_info", "schematic_version"], "1")
    assert project_yaml.read(str(p))["project_info"] == {"customer": "ACME",
                                                       "schematic_version": "1"}
    project_yaml.set_path(str(p), ["conventions"], "knowledge/customers/sinara_conventions.json")
    assert project_yaml.read(str(p))["bom"] == {"mode": "sum"}


def test_breite_grossbuchstaben_und_feste_zeilenhoehe(tmp_path):
    name = "HEADER_2x2_RM2.54_THT"
    assert bom_xlsx._text_width(name) > bom_xlsx._text_width(name.lower())
    assert bom_xlsx._text_width(name) >= len(name) * 1.1
    t = bom.build(_parts(), _resolve, {"columns": ["designator", "description"]}, CATALOG, unit_of)
    out = tmp_path / "bom.xlsx"
    bom_xlsx.write(TEMPLATE, out, {}, t)
    ws = openpyxl.load_workbook(out)[SHEET]
    head = bom_xlsx.find_marks(openpyxl.load_workbook(TEMPLATE))[1].row
    assert all(ws.row_dimensions[r].height == bom_xlsx.LINE_HEIGHT
               for r in range(head + 1, head + 1 + len(t["rows"]) + 1))


def test_ausgabe_als_formel():
    import bom_export
    import project_info
    man = {"project": "DEMO", "conventions": "knowledge/customers/sinara_conventions.json",
           "project_info": {"schematic_version": "1"}}
    proj = {"manifest": man, "project": "DEMO", "schematic": None}
    assert bom_export.expand_output(proj, "BOM_<Kunde>_<Projekt>") == "BOM_SINARA_DEMO.xlsx"
    assert bom_export.expand_output(proj, "x/<SCH-Version>.xlsx") == "x/1.xlsx"
    assert bom_export.output_path(proj | {"xaminer_dir": "C:/p/xaminer"},
                                  {"output": "../_DOCS/<Projekt>"}).replace("\\", "/")         == "C:/p/_DOCS/DEMO.xlsx"
    import pytest
    with pytest.raises(ValueError, match="SCH-Version"):
        project_info.fill("<SP-Version>", {})


def test_ausnahmen_refdes_und_bibliotheksteil():
    assert bom.parse_exclude(" TESTPAD_1MM0; x5 ;;") == ["TESTPAD_1MM0", "x5"]
    assert bom.parse_exclude(["R1", " "]) == ["R1"]
    part = "10K0_0402_1%_R"
    t = bom.build(_parts(), _resolve, {"exclude": f"{part.lower()}; v13; X99"}, CATALOG, unit_of)
    assert t["rows"] == [] and t["exclude_unmatched"] == ["X99"]
    t = bom.build(_parts(), _resolve, {"exclude": ["R2"]}, CATALOG, unit_of)
    assert t["rows"][0]["refs"] == ["R1", "R10"] and t["exclude_unmatched"] == []


def test_projektdaten_aus_design_attributen():
    conv = conventions.Conventions({"project_info_attrs": {"pcba": "PCBA", "_note": "x"}})
    assert conv.project_info_from({"PCBA": " 14903091 ", "Page ges": "n"}) == {"pcba": "14903091"}
    assert conv.project_info_from({"PCBA": ""}) == {}
    assert conventions.Conventions({}).project_info_from({"PCBA": "1"}) == {}
    import project_info
    assert project_info.fill("BOM_<PCBA>", {"pcba": "14903091"}) == "BOM_14903091"


def test_katalog_ueberlagerung(tmp_path):
    """Eine Überlagerung (privates Branding) ersetzt Kopfzeilen/Titel und ergänzt Spalten."""
    over = tmp_path / "over.yaml"
    over.write_text('titles: {sum: "Total"}\n'
                    'columns:\n'
                    '  quantity: {header: "Qty"}\n'
                    '  extra: {header: "Extra", source: ""}\n', encoding="utf-8")
    cat = bom.load_catalog(os.path.join(_REPO, "knowledge", "bom", "bom_columns.yaml"), str(over))
    assert cat["columns"]["quantity"]["header"] == "Qty"
    assert cat["columns"]["quantity"]["fixed"] is True                 # Rest bleibt
    assert list(cat["columns"])[-1] == "extra"
    assert cat["titles"] == {"dnp": "Nicht bestückt", "sum": "Total"}
