"""Natürliche RefDes-Sortierung und Bereiche (capabilities/schematic/refsort.py)."""
from refsort import compress_refs, sort_refs


def test_sort_refs_natuerlich():
    assert sort_refs(["R10", "R2", "R1", "R100", "C3"]) == ["C3", "R1", "R2", "R10", "R100"]
    assert sort_refs(["X2A", "X10", "X2", "X1B"]) == ["X1B", "X2", "X2A", "X10"]
    assert sort_refs(["D1.10", "D1.2", None, "d1"]) == [None, "d1", "D1.2", "D1.10"]
    assert sort_refs(["R1", "R01"]) == ["R01", "R1"]            # Gleichstand -> Originaltext


def test_compress_refs_bereiche():
    assert compress_refs(["C3", "C1", "C2", "C4", "C7", "R1", "R2", "X1A", "C8"]) == \
        ["C1-C4", "C7", "C8", "R1", "R2", "X1A"]
