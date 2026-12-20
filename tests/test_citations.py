"""Quellen-Prüfer (capabilities/literature/citations.py) auf einer im Test erzeugten PDF:
Zitat, Tabellen-Beschriftung mit Tabelle, Überschrift, Seitenversatz, Nachbarseite."""
import pymupdf
import pytest

import citations as c


def _table(page, x0, y0, rows, cols, w=80, h=18):
    for i in range(rows + 1):
        page.draw_line((x0, y0 + i * h), (x0 + cols * w, y0 + i * h))
    for j in range(cols + 1):
        page.draw_line((x0 + j * w, y0), (x0 + j * w, y0 + rows * h))
    cells = [["Pin", "Name", "Function"], ["27", "VDDCORE", "Core supply"], ["29", "VSW", "Switch"]]
    for i in range(rows):
        for j in range(cols):
            page.insert_text((x0 + j * w + 4, y0 + i * h + 13), cells[i][j], fontsize=9)


@pytest.fixture
def pdf():
    doc = pymupdf.open()
    doc.new_page()                                   # PDF-Seite 1 = Deckblatt (Versatz 1)
    p = doc.new_page()                               # PDF-Seite 2 = gedruckte Seite 1
    p.insert_text((50, 60), "7.2 Power Supply Considerations", fontsize=14)
    p.insert_text((50, 90), "The device needs a decoupling capacitor on every", fontsize=10)
    p.insert_text((50, 103), "supply pin close to the pack-", fontsize=10)
    p.insert_text((50, 116), "age. Other text follows here.", fontsize=10)
    p.insert_text((50, 160), "Table 7-1. Pin Functions", fontsize=10)
    _table(p, 50, 170, 3, 3)
    p.insert_text((50, 300), "See Table 7-10 for details.", fontsize=10)
    q = doc.new_page()                               # gedruckte Seite 2
    q.insert_text((50, 60), "Figure 3. Block Diagram", fontsize=10)
    q.insert_text((50, 90), "The quick brown fox jumps over the lazy dog.", fontsize=10)
    q.insert_text((50, 200), "Thermal Shutdown and Recovery", fontsize=12)
    q.insert_text((50, 216), "Behaviour", fontsize=12)
    yield doc
    doc.close()


def _src(**at):
    quote = at.pop("quote", None)
    s = {"cite": "X", "at": at}
    if quote:
        s["quote"] = quote
    return s


def test_quote_ueber_zeilenumbruch_und_silbentrennung(pdf):
    res = c.locate(pdf, _src(page=1, quote="decoupling capacitor on every supply pin close to the package"), 1)
    assert res["page_index"] == 1 and res["found"] == "quote" and not res["missing"]
    assert len(res["rects"]) == 3                      # drei Zeilen, je ein Rechteck
    assert c.status_of(res) == c.OK


def test_quote_fehlt(pdf):
    res = c.locate(pdf, _src(page=1, quote="this sentence is not in the document"), 1)
    assert res["missing"] == ["quote"] and c.status_of(res) == c.QUOTE_MISSING


def test_tabelle_mit_bereich_und_nicht_7_10(pdf):
    res = c.locate(pdf, _src(page=1, table="7-1"), 1)
    assert res["found"] == "table"
    x0, y0, x1, y1 = res["rects"][0]
    assert y0 < 160 and y1 >= 170 + 3 * 18 - 1 and x1 >= 50 + 3 * 80 - 1   # Beschriftung + Tabelle
    assert c.locate(pdf, _src(page=1, table="7-10"), 1)["note"]               # nur erwähnt


def test_tabelle_kurzform_und_fehlend(pdf):
    assert c.locate(pdf, _src(page=1, table="7.1"), 1)["found"] == "table"
    res = c.locate(pdf, _src(page=1, table="9-9"), 1)
    assert c.status_of(res) == c.CAPTION_MISSING and res["missing"] == ["table 9-9"]


def test_ueberschrift_nummer_titel(pdf):
    for value in ("7.2", "7.2 Power Supply Considerations", "Power Supply Considerations"):
        assert c.locate(pdf, _src(page=1, section=value), 1)["found"] == "section", value
    assert c.status_of(c.locate(pdf, _src(page=1, section="7.3"), 1)) == c.HEADING_MISSING
    # über zwei Zeilen, Titel in Teilen, Klammerzusatz
    assert c.locate(pdf, _src(page=2, section="Thermal Shutdown and Recovery Behaviour"), 1)["found"] == "section"
    assert c.locate(pdf, _src(page=1, section="Power Supply Considerations, Pin Functions"), 1)["found"] == "section"
    assert c.locate(pdf, _src(page=1, section="Power Supply Considerations (Versorgung)"), 1)["found"] == "section"


def test_abbildung_eine_seite_daneben(pdf):
    res = c.locate(pdf, _src(page=1, figure=3), 1)
    assert res["page_index"] == 2 and res["found"] == "figure"
    assert "eine Seite daneben" in res["note"]


def test_nur_seite_seite_fehlt_ohne_seite(pdf):
    assert c.status_of(c.locate(pdf, _src(page=2), 1)) == c.PAGE_ONLY
    assert c.status_of(c.locate(pdf, _src(page=9), 1)) == c.PAGE_MISSING
    assert c.status_of(c.locate(pdf, _src(), 1)) == c.NO_PAGE
    res = c.locate(pdf, _src(quote="quick brown fox jumps over the lazy dog"), 1)
    assert res["page_index"] == 2 and c.status_of(res) == c.OK   # ganze PDF durchsucht


def test_iter_sources_pfad_und_label():
    fs = {"sources": [{"note": "Kopf"}],
          "power_topology": {"required_parts": [
              {"id": "vdd_cap", "sources": [{"cite": "A", "at": {"page": 3}}]}]},
          "pins": [{"name": "PA00", "x": {"sources": [{"cite": "B"}]}}]}
    got = [(s["path"], s["index"], s["label"]) for s in c.iter_sources(fs)]
    assert got == [("", 0, "Kopf"), ("power_topology.required_parts[0]", 0, "vdd_cap"),
                   ("pins[0].x", 0, "PA00")]
    # Fundstelle des Bondings: Liste für alle Gehäuse bzw. je Gehäuse
    fs = {"bonding_sources": [{"cite": "A"}]}
    assert [(s["path"], s["label"]) for s in c.iter_sources(fs)] == [("bonding_sources", "Bonding")]
    fs = {"bonding_sources": {"DBZ": [{"cite": "A"}, {"cite": "B"}]}}
    assert [(s["path"], s["index"], s["label"]) for s in c.iter_sources(fs)] == [
        ("bonding_sources.DBZ", 0, "Bonding DBZ"), ("bonding_sources.DBZ", 1, "Bonding DBZ")]


def test_describe_fuer_die_statuszeile(pdf):
    res = c.locate(pdf, _src(page=1, table="7-1"), 1)
    assert c.describe(res) == "gefunden: Beschriftung und Tabelle"
    res = c.locate(pdf, _src(page=1, table="9-9"), 1)
    assert c.describe(res).startswith("nicht gefunden: Tab. 9-9 — gezeigt ist die angegebene Seite")
    res = c.locate(pdf, _src(page=1, section="Thermal Shutdown and Recovery Behaviour"), 1)
    assert "gefunden: Überschrift" in c.describe(res) and "eine Seite daneben" in c.describe(res)
    assert c.describe(c.locate(pdf, _src(page=2), 1)).startswith("gefunden: nur die Seite")
    assert c.describe(c.locate(pdf, _src(), 1)) == "keine Seite angegeben"


def test_bezeichnung_aus_gemeinsamer_stelle():
    from factsheet_labels import entry_label
    assert c.entry_label is entry_label              # eine Stelle für Dock und Prüfer
    assert entry_label({"id": "vdd_cap", "role": "Entkopplung"}) == "Entkopplung"
    assert entry_label({"x": 1}) is None and entry_label("text") is None
