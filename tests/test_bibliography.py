"""Quellen-Beschriftung und -Verweise (app/bibliography.py)."""
import bibliography as bib
import doclibrary


DOCS = {"S25FL064L_datasheet": {"type": "datasheet", "name": "S25FL064L", "rev": "*H", "page_offset": 0,
                                "source": {"url": "https://example.com/s25.pdf", "policy": "latest"}},
        "AN5711": {"type": "application_note", "rev": "5", "short": "ST AN5711", "page_offset": 2,
                   "source": {"policy": "manual"}}}


def test_section_und_chapter_werden_paragraf():
    s = {"cite": "S25FL064L_datasheet", "at": {"section": "11.5", "page": 144}}
    assert bib.source_label(s, DOCS) == "S25FL064L Datenblatt · §11.5 · S. 144"
    c = {"cite": "AN5711", "at": {"chapter": "2.4", "figure": 5}}
    assert bib.source_label(c, DOCS) == "ST AN5711 · §2.4 · Fig. 5"


def test_unbekannter_schluessel_bleibt_lesbar():
    assert bib.source_label({"cite": "XYZ"}, DOCS) == "XYZ"
    assert bib.source_url({"cite": "XYZ", "at": {"page": 3}}, DOCS) is None


def test_url_bibliothek_vor_hersteller(tmp_path):
    doclibrary.configure(str(tmp_path))
    try:
        s = {"cite": "S25FL064L_datasheet", "at": {"page": 144}}
        assert bib.source_url(s, DOCS) == "https://example.com/s25.pdf#page=144"   # fehlt lokal
        assert bib.source_url({"cite": "AN5711", "at": {"page": 1}}, DOCS) is None  # manual
        p = doclibrary.expected_path(DOCS["S25FL064L_datasheet"])
        (tmp_path / "datasheets").mkdir()
        open(p, "wb").close()
        url = bib.source_url(s, DOCS)
        assert url.startswith("file:///") and url.endswith("/datasheets/S25FL064L_Rev-H.pdf#page=144")
        assert "S25FL064L_Rev-H.pdf" in bib.source_tooltip(s, DOCS)
    finally:
        doclibrary.configure(None)


def test_report_chip_mit_zitat(tmp_path):
    doclibrary.configure(str(tmp_path))
    try:
        s = {"cite": "S25FL064L_datasheet", "at": {"section": "11.5", "page": 144},
             "quote": "CS# must follow the voltage applied on VCC"}
        chip = bib.format_sources([s], DOCS)
        assert chip.startswith("[S25FL064L Datenblatt · §11.5 · S. 144](https://example.com/s25.pdf")
        assert "#page=144)" in chip
        assert chip.endswith("„CS# must follow the voltage applied on VCC“")
        assert not bib.format_sources([{"cite": "AN5711"}], DOCS).startswith("[")
    finally:
        doclibrary.configure(None)


def test_quelle_oeffnen_nur_mit_katalogeintrag():
    s = {"cite": "S25FL064L_datasheet", "at": {"table": "7-1", "page": 28}}
    assert bib.openable(s, DOCS) and not bib.openable({"cite": "XYZ"}, DOCS)
    assert not bib.openable({"note": "Klartext"}, DOCS)
