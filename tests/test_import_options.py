"""Import-Optionen je Projekt (project.cix Block `import:`, schematic_source)."""
import pytest

import schematic_source as ss


def test_defaults():
    assert ss.import_options(None) == {"zero_ohm_short": "l1", "merge_net_ties": False}
    assert ss.import_options({}) == ss.IMPORT_DEFAULTS


def test_values_taken():
    o = ss.import_options({"zero_ohm_short": "off", "merge_net_ties": True})
    assert o == {"zero_ohm_short": "off", "merge_net_ties": True}


@pytest.mark.parametrize("cfg", [{"zero_ohm_short": "ja"}, {"merge_net_ties": "yes"}])
def test_unknown_value_rejected(cfg):
    with pytest.raises(ValueError):
        ss.import_options(cfg)


def test_declared_per_path(tmp_path):
    a, b = str(tmp_path / "a.sch"), str(tmp_path / "b.sch")
    ss.declare_options(a, {"zero_ohm_short": "exbd", "merge_net_ties": True})
    assert ss.zero_ohm_mode(a) == "exbd"
    assert ss.options_of(a)["merge_net_ties"] is True
    assert ss.options_of(b) == ss.IMPORT_DEFAULTS            # nicht deklariert -> Standard


def test_seitennummer_ist_position_im_dokument():
    """L1 `page` = Position des Blatts in der Quelle (wie im PDF), leere Blätter mitgezählt."""
    class Fake(ss._Source):
        def page_names(self):
            return ["TOP", "B1:Page1", "B2:Page1"]

        def _build(self, page, conv=None):
            return {"block": page}

    assert Fake().sheet("B2:Page1") == {"block": "B2:Page1", "page": 3}
