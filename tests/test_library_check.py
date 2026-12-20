"""library_check: Schaltplan-Bauteile gegen die Library."""
import library_check


class _Conv:
    def is_ignored(self, part):
        return part.startswith("PREFORM")

    def mpn_override(self, part):
        return {"FLASH_X": "S25FL064LABNFV"}.get(part)

    def part_name_violations(self, part):
        return ["Leerzeichen"] if " " in part else []

    library_audit = {}

    def kind_of(self, refdes, part=None):
        return {"R": "R", "C": "C", "L": "L"}.get(refdes[0])

    def footprint_rules(self):
        return []


def _rec(name, partition, article=None, **kw):
    return {"part_name": name, "partition": partition, "article_no": article, **kw}


LIB = [_rec("100nF_0402_X7R_25V0_10%0", "Kondensatoren.pal", "4711006"),
       _rec("DROSSEL_10uH_0805 ", "Spulen.pal"),
       _rec("SPULE_2uH20_1008_2A30_R082_20%0", "Spulen.pal"),
       _rec("FERRIT_120R_0402_A550_R190_25%0_Murata_BLM15AG", "Ferrite.pal"),
       _rec("2K10_0805_1%", "Widerstaende.pal", "4711100", name_stem="R", value_raw="1K50"),
       _rec("47nF0_1206", "Kondensatoren.pal", "4711200"),
       _rec("RELAIS_24V", "Relais.pal", "4711200")]


def _sheets(*comps):
    return {"B1": {"components": [dict(c) for c in comps]}}


def _run(*comps):
    return library_check.check(_sheets(*comps), LIB, _Conv(), "ACME")["findings"]


def test_case_insensitive_match_is_fine():
    assert _run({"refdes": "C1", "part": "100NF_0402_X7R_25V0_10%0"}) == []


def test_skips_blocks_ties_placeholders_ignored():
    assert _run({"refdes": "B1", "part": "PowerMgnt", "sheet_block": True},
                {"refdes": "NetTie1", "part": "STERNPUNKT_2PLG", "net_tie": True},
                {"refdes": "X1", "part": "PREFORM_1"}) == []


def test_trailing_space_and_near_match_and_override():
    f = _run({"refdes": "L3", "part": "SPULE_2UH20_1008_2A30_R082_20%0 "},
             {"refdes": "L5", "part": "FERRIT_120R_0402_A500_R250_25%0_murata_BLM15AG"},
             {"refdes": "L6", "part": "FERRIT_120R_0402_A500_R250_25%0_murata_BLM15AG"},
             {"refdes": "N11", "part": "FLASH_X"},
             {"refdes": "N1", "part": "GANZ_UNBEKANNT"})
    by = {x["main_ref"]: x for x in f}
    assert "Leerzeichen" in by["L3"]["msg"] and by["L3"]["level"] == "HINWEIS"
    assert by["L5"]["refs"] == ["L5", "L6"] and "A550_R190" in by["L5"]["msg"]
    assert by["N11"]["level"] == "HINWEIS" and "S25FL064LABNFV" in by["N11"]["msg"]
    assert by["N1"]["level"] == "HINWEIS" and "Ähnlich" not in by["N1"]["msg"]


def test_space_in_library_name_matches_but_violates_convention():
    f = _run({"refdes": "L7", "part": "DROSSEL_10UH_0805 "})
    assert [x["tag"] for x in f] == ["PART_NAME_CONVENTION"]
    assert "Leerzeichen" in f[0]["msg"] and f[0]["level"] == "HINWEIS"
    # ohne das Leerzeichen ist es ein anderes Teil
    assert "NOT_IN_LIBRARY" in [x["tag"] for x in _run({"refdes": "L8", "part": "DROSSEL_10UH_0805"})]


def test_article_no_mismatch_per_number():
    f = _run({"refdes": "C1", "part": "100nF_0402_X7R_25V0_10%0", "article_no": "4711006"},
             {"refdes": "C2", "part": "100nF_0402_X7R_25V0_10%0", "article_no": "999"},
             {"refdes": "C3", "part": "100nF_0402_X7R_25V0_10%0", "article_no": "999"},
             {"refdes": "C4", "part": "100nF_0402_X7R_25V0_10%0"})
    assert [(x["tag"], x["refs"]) for x in f] == [("ARTICLE_NO_MISMATCH", ["C2", "C3"])]
    assert "999" in f[0]["msg"] and "4711006" in f[0]["msg"]


def test_without_library_single_hint():
    f = library_check.check(_sheets({"refdes": "C1", "part": "X"}), [], None, "ACME")["findings"]
    assert len(f) == 1 and f[0]["tag"] == "NO_LIBRARY"


def test_library_rules_for_used_parts():
    f = _run({"refdes": "R1", "part": "2K10_0805_1%"},
             {"refdes": "C1", "part": "47nF0_1206"})
    by = {x["tag"]: x for x in f}
    assert by["VALUE_MISMATCH"]["level"] == "HINWEIS" and by["VALUE_MISMATCH"]["refs"] == ["R1"]
    assert by["ARTICLE_SHARED"]["level"] == "HINWEIS" and "RELAIS_24V" in by["ARTICLE_SHARED"]["msg"]
    assert by["ARTICLE_SHARED"]["refs"] == ["C1"]
