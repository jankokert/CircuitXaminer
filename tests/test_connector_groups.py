"""connector_groups + connector_group_check: Stecker aus Einzel-Pins."""
import pytest

import connector_groups as cg
import connector_group_check as cgc
import connector_group_config as cgcfg
from findings import OK


def _pad(ref, part="TESTPAD_1MM0"):
    return {"refdes": f"{ref}.1", "refdes_base": ref, "kind": "CONN", "part": part,
            "pins": [{"pin": "1", "pin_name": "1", "grid": [0, 0]}]}


def _sheets():
    """Beispiel des Users: X3, X4, X5 und der 2-polige X8 (X8.1, X8.2) auf B7,
    X6, X7 auf TOP; dazu eine Laborbuchse X20 (anderer Part)."""
    b7 = {"block": "B7", "naming": {"conn_pin_sep": "."},
          "components": [_pad("X3"), _pad("X4"), _pad("X5"),
                         {"refdes": "X8.1", "refdes_base": "X8", "kind": "CONN", "part": "P2",
                          "pins": [{"pin": "1"}]},
                         {"refdes": "X8.2", "refdes_base": "X8", "kind": "CONN", "part": "P2",
                          "pins": [{"pin": "2"}]},
                         _pad("X20", part="LABORBUCHSE")],
          "nets": [{"name": "KL1", "nodes": [{"refdes": "X3.1", "pin": "1"}, {"refdes": "R1", "pin": "1"}]},
                   {"name": "KL3", "nodes": [{"refdes": "X5.1", "pin": "1", "pin_name": "1"}]}],
          "zero_wire_pin_connections": [{"refdes": "X4.1", "pin": "1", "pin_name": "1"}]}
    top = {"block": "TOP", "components": [_pad("X6"), _pad("X7")], "nets": []}
    return {"B7": b7, "TOP": top}


def test_members_parse_format():
    assert cg.parse_members("X1-X3, X7") == ["X1", "X2", "X3", "X7"]
    assert cg.format_members(["X7", "X2", "X1", "X3"]) == "X1-X3, X7"
    assert cg.pin_of("X3", "X5") == 3
    with pytest.raises(ValueError):
        cg.parse_members("X1-Y3")


def test_candidates_example():
    items = cg.single_pin_items(_sheets())
    assert {it["ref"] for it in items} == {"X3", "X4", "X5", "X6", "X7", "X20"}    # X8: 2 Pins
    c = cg.candidates(items, lambda part: part.startswith("TESTPAD"))
    assert [(x["base"], x["members"], x["sheet"], x["preselected"]) for x in c] == [
        ("X3", ["X3", "X4", "X5"], "B7", True), ("X6", ["X6", "X7"], "TOP", True)]


def test_apply_renames_components_nets_zero_wires():
    sh = _sheets()
    groups = {"X3": {"members": "X3-X5", "sheet": "B7"}, "X6": {"members": "X6-X7", "sheet": "TOP"}}
    mapping = cg.apply(sh, groups)
    assert mapping == {"X3.1": "X3.1", "X4.1": "X3.2", "X5.1": "X3.3", "X6.1": "X6.1", "X7.1": "X6.2"}
    x5 = next(c for c in sh["B7"]["components"] if c.get("refdes_cad") == "X5.1")
    assert (x5["refdes"], x5["refdes_base"], x5["pins"][0]["pin"], x5["refdes_base_cad"]) == \
        ("X3.3", "X3", "3", "X5")
    assert sh["B7"]["nets"][1]["nodes"][0] == {"refdes": "X3.3", "pin": "3", "pin_name": "3"}
    assert sh["B7"]["zero_wire_pin_connections"][0]["refdes"] == "X3.2"
    assert {c["refdes"] for c in sh["B7"]["components"]} >= {"X8.1", "X8.2", "X20.1"}
    assert cg.apply(sh, groups) == {}                                   # idempotent


def test_apply_skips_other_sheet_and_gap_pins():
    sh = _sheets()
    cg.apply(sh, {"X3": {"members": "X3-X7", "sheet": "B7"}})          # X6/X7 liegen auf TOP
    assert {c["refdes"] for c in sh["TOP"]["components"]} == {"X6.1", "X7.1"}
    f = cgc.check({"X3": {"members": "X3-X7", "sheet": "B7"}}, cg.single_pin_items(sh))["findings"]
    tags = {x["tag"]: x for x in f}
    assert set(tags) == {"MEMBER_OTHER_SHEET", "GROUP_APPLIED"}
    assert tags["GROUP_APPLIED"]["level"] == OK and tags["GROUP_APPLIED"]["refs"] == ["X3.1", "X3.2", "X3.3"]


def test_check_missing_and_adjacent():
    sh = _sheets()
    groups = {"X3": {"members": "X3-X4", "sheet": "B7"}, "X10": {"members": "X10-X11", "sheet": "B7"}}
    cg.apply(sh, groups)
    f = cgc.check(groups, cg.single_pin_items(sh))["findings"]
    by = sorted((x["tag"], x["level"]) for x in f)
    assert ("ADJACENT_CANDIDATE", "HINWEIS") in by                     # X5 schließt an X3-X4 an
    assert ("MEMBER_MISSING", "HINWEIS") in by                         # X10, X11 gibt es nicht
    assert cgc.check({"X1": {"members": "X1-Y"}}, [])["findings"][0]["tag"] == "GROUP_SPEC"


def test_target_and_rename_references(tmp_path):
    x = tmp_path / "xaminer"
    x.mkdir()
    (x / "project.cix").write_text(
        'project: "T"\nintrinsic_safety:\n  interfaces:\n    - name: S\n      members:\n'
        '        - X4.1\n        - X5.1\n        - X5.10\n# Notiz zu X4.1\n'
        'connector_groups:\n  X3:\n    members: X3-X5\n', encoding="utf-8")
    (x / "ex_bom.csv").write_text("RefDes,Ex,Bemerkung\nX5.1,ja,\nR1,ja,\n", encoding="utf-8-sig")
    items = cg.single_pin_items(_sheets())
    target = cg.target_refdes(items, {"X3": {"members": "X3-X5", "sheet": "B7"}})
    assert target["X5"] == "X3.3" and target["X6"] == "X6.1"
    cgcfg.rename_references(str(x), {"X4.1": "X3.2", "X5.1": "X3.3"})
    text = (x / "project.cix").read_text(encoding="utf-8")
    assert "- X3.2" in text and "- X3.3" in text and "- X5.10" in text and "zu X3.2" in text
    assert "members: X3-X5" in text                                     # Gruppenblock unberührt
    assert "X3.3,ja" in (x / "ex_bom.csv").read_text(encoding="utf-8-sig")


def test_groups_value_base_is_smallest():
    assert cgcfg.groups_value([{"members": "X5, X3-X4", "sheet": "B7"}, {"members": "X9"}]) == \
        {"X3": {"members": "X3-X5", "sheet": "B7"}}
    with pytest.raises(ValueError):
        cgcfg.groups_value([{"members": "X2-X9"}, {"members": "X8-X9"}])
