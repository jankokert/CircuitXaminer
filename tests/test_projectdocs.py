"""Dokumente eines Projekts (capabilities/literature/projectdocs.py)."""
import pytest

import doclibrary as lib
import projectdocs as pd


@pytest.fixture(autouse=True)
def _cache_im_tmp(tmp_path):
    lib.configure(str(tmp_path / "_cache"))
    lib.set_team_dirs([])
    yield
    lib.configure(None)
    lib.set_team_dirs([])


def _catalog():
    return {
        "BOARD_SCH": {"name": "BOARD", "title": "Board A Schaltplan", "short": "Schaltplan Board A",
                      "rev": "B", "type": "schematic",
                      "source": {"url": "https://example.com/a.pdf", "policy": "fixed"},
                      "pdf": {"sha256": "0" * 64, "pages": 3}},
        "BOARD_ASM": {"name": "BOARD-ASM", "title": "Board A Bestückungsplan",
                      "type": "assembly_drawing",
                      "source": {"url": "https://example.com/b.pdf", "policy": "fixed"},
                      "pdf": {"sha256": "1" * 64, "pages": 1}},
    }


def test_schluessel_in_reihenfolge_ohne_doppelte_und_ohne_unsinn():
    assert pd.keys({"documents": ["A", "B", "A", "", None, {"x": 1}]}) == ["A", "B"]
    assert pd.keys({"documents": "A"}) == []
    assert pd.keys({}) == [] and pd.keys(None) == []


def test_anzeigename_kurz_vor_titel_mit_revision():
    cat = _catalog()
    assert pd.label("BOARD_SCH", cat["BOARD_SCH"]) == "Schaltplan Board A (Rev. B)"
    assert pd.label("BOARD_ASM", cat["BOARD_ASM"]) == "Board A Bestückungsplan"
    assert pd.label("FEHLT", None) == "FEHLT"


def test_aufloesen_nicht_geladen_und_unbekannt():
    out = pd.resolve({"documents": ["BOARD_SCH", "FEHLT"]}, _catalog())
    sch, unknown = out
    assert sch["known"] and sch["path"] is None and sch["pages"] == 3
    assert sch["url"] == "https://example.com/a.pdf"
    assert not unknown["known"] and unknown["pages"] == 0


def test_seitenzahl_aus_der_lokalen_datei(monkeypatch):
    monkeypatch.setattr(lib, "local_path", lambda doc, root=None: "x.pdf")
    out = pd.resolve({"documents": ["BOARD_ASM"]}, _catalog(), page_count=lambda p: 4)
    assert out[0]["pages"] == 4 and out[0]["path"] == "x.pdf"


WORDS = [(0, 10, 10, 20, 15, "R490"), (0, 30, 10, 40, 15, "R49"),
         (0, 30, 10, 40, 15, "R49"),                    # doppelte Textschicht
         (1, 50, 50, 60, 55, "RM3B"), (1, 70, 50, 80, 55, "RM3"),
         (2, 5, 5, 9, 9, "(U6)"), (2, 5, 20, 9, 25, "10k/R49")]


def test_nur_ganze_woerter_und_gleiche_stelle_einmal():
    assert pd.match_words(WORDS, "R49") == [(0, (30, 10, 40, 15))]
    assert pd.match_words(WORDS, "r490") == [(0, (10, 10, 20, 15))]
    assert pd.match_words(WORDS, "U6") == [(2, (5, 5, 9, 9))]      # Klammern zählen nicht
    assert pd.match_words(WORDS, "") == []


def test_gatter_buchstabe_nach_exaktem_treffer():
    assert pd.match_words(WORDS, "RM3") == [(1, (70, 50, 80, 55)), (1, (50, 50, 60, 55))]


def test_suche_ueber_dokumente_schaltplan_zuerst(monkeypatch):
    entries = [{"key": "ASM", "path": "asm.pdf", "doc": {"type": "assembly_drawing"}},
               {"key": "SCH", "path": "sch.pdf", "doc": {"type": "schematic"}},
               {"key": "LOS", "path": None, "doc": {"type": "schematic"}}]
    pages = {"asm.pdf": [(0, 1, 1, 2, 2, "R49")], "sch.pdf": WORDS}
    monkeypatch.setattr(pd, "words", lambda path: pages[path])
    entry, page, rects = pd.find_refdes(entries, "R49")
    assert entry["key"] == "SCH" and page == 0 and rects == [(30, 10, 40, 15)]
    entry, page, rects = pd.find_refdes(entries, "U6A", base="U6")   # Grundname als Rückfall
    assert entry["key"] == "SCH" and page == 2
    assert pd.find_refdes(entries, "X99") is None
