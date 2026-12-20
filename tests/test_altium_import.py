"""Altium-Import: Blatt-Konnektivität (altium_schdoc), Projekt-Hierarchie mit Kanälen,
Netznamen und Varianten (altium_prj), L1-Abbildung (build_l1_altium) und die
Wert-Erkennung in Ingenieursschreibweise (rkm.parse_value) - auf kleinen künstlichen
Blättern aus Records, ohne CAD-Dateien."""
import pytest

import altium_prj
import altium_schdoc as asch
import build_l1_altium
import conventions
from rkm import parse_value


# ------------------------------------------------------------------ Bausteine
def comp(refdes, x=0, y=0, parts=1, part_id=1, uid=None, **params):
    """Bauteil-Record + Designator + Parameter (Liste, Owner = erster Eintrag)."""
    return {"RECORD": "1", "LibReference": params.pop("lib", "Resistor"),
            "DesignItemId": params.pop("item", None), "Location.X": str(x),
            "Location.Y": str(y), "PartCount": str(parts + 1), "CurrentPartId": str(part_id),
            "UniqueID": uid or refdes, "_refdes": refdes, "_params": params}


def pin(designator, x, y, length=10, rot=0, part=1, name=None):
    return {"RECORD": "2", "Designator": designator, "Name": name or designator,
            "Location.X": str(x), "Location.Y": str(y), "PinLength": str(length),
            "PinConglomerate": str(rot), "OwnerPartId": str(part)}


def wire(*pts):
    r = {"RECORD": "27", "LocationCount": str(len(pts))}
    for i, (x, y) in enumerate(pts, 1):
        r[f"X{i}"], r[f"Y{i}"] = str(x), str(y)
    return r


def power(text, x, y, style=2):
    return {"RECORD": "17", "Text": text, "Location.X": str(x), "Location.Y": str(y),
            "Style": str(style)}


def label(text, x, y):
    return {"RECORD": "25", "Text": text, "Location.X": str(x), "Location.Y": str(y)}


def port(name, x, y, width=50):
    return {"RECORD": "18", "Name": name, "Location.X": str(x), "Location.Y": str(y),
            "Width": str(width), "Style": "3"}


def sheet_symbol(name, fname, x, y, w, h, entries, uid):
    """Blocksymbol mit Einträgen [(Name, Seite, DistanceFromTop)]."""
    return {"RECORD": "15", "Location.X": str(x), "Location.Y": str(y), "XSize": str(w),
            "YSize": str(h), "UniqueID": uid, "_name": name, "_file": fname,
            "_entries": entries}


def doc(name, *items):
    """Records eines Blatts aus Bausteinen; Kinder (Pins, Designator, Parameter,
    Blatteinträge) folgen ihrem Besitzer mit OwnerIndex."""
    recs = []
    owner = None
    for it in items:
        it = dict(it)
        if it["RECORD"] == "1":
            owner = len(recs)
            rd, params = it.pop("_refdes"), it.pop("_params")
            recs.append(it)
            recs.append({"RECORD": "34", "OwnerIndex": str(owner), "Name": "Designator",
                         "Text": rd})
            for k, v in params.items():
                recs.append({"RECORD": "41", "OwnerIndex": str(owner), "Name": k, "Text": v})
        elif it["RECORD"] == "2":
            recs.append(dict(it, OwnerIndex=str(owner)))
        elif it["RECORD"] == "15":
            nm, fn, entries = it.pop("_name"), it.pop("_file"), it.pop("_entries")
            o = len(recs)
            recs.append(it)
            recs.append({"RECORD": "32", "OwnerIndex": str(o), "Text": nm})
            recs.append({"RECORD": "33", "OwnerIndex": str(o), "Text": fn})
            for en, side, dft in entries:
                recs.append({"RECORD": "16", "OwnerIndex": str(o), "Name": en,
                             "Side": str(side), "DistanceFromTop": str(dft)})
        else:
            recs.append(it)
    return asch.SchDoc(f"{name}.SchDoc", records=recs)


def group_names(d, g):
    rd = {c["index"]: c["refdes"] for c in d.components}
    by = {p["index"]: p for p in d.pins}
    return sorted(f"{rd[by[i]['owner_index']]}.{by[i]['designator']}" for i in g["pins"])


# ------------------------------------------------------------------ Blatt
def test_multipart_only_current_part_pins():
    d = doc("S", comp("U1", parts=2, part_id=2),
            pin("1", 0, 0, part=1), pin("2", 0, 10, part=2), pin("3", 0, 20, part=0))
    assert sorted(p["designator"] for p in d.pins) == ["2", "3"]   # Teil 2 + gemeinsame


def test_power_port_directly_on_pin_connects():
    d = doc("S", comp("R1"), pin("1", 0, 0), pin("2", 30, 0, rot=2), power("GND", 10, 0))
    g = [g for g in d.connectivity() if g["power"]][0]
    assert group_names(d, g) == ["R1.1"]


def test_t_joint_connects_but_crossing_needs_junction():
    d = doc("S", comp("R1"), pin("1", -10, 0), comp("R2"), pin("1", 50, -20, rot=1),
            comp("R3"), pin("1", 100, 30, rot=3),
            wire((0, 0), (100, 0)),            # waagrecht
            wire((50, -10), (50, 0)),          # T-Stoß von unten (Eckpunkt auf Segment)
            wire((80, 20), (80, -20)),         # kreuzt ohne Junction
            wire((100, 20), (80, 20)))
    groups = [group_names(d, g) for g in d.connectivity() if g["pins"]]
    assert ["R1.1", "R2.1"] in groups
    assert ["R3.1"] in groups                  # Kreuzung ohne Junction: getrennt


def test_crossing_with_junction_connects():
    d = doc("S", comp("R1"), pin("1", -10, 0), comp("R3"), pin("1", 100, 30, rot=3),
            wire((0, 0), (100, 0)), wire((80, 20), (80, -20)), wire((100, 20), (80, 20)),
            {"RECORD": "29", "Location.X": "80", "Location.Y": "0"})
    groups = [group_names(d, g) for g in d.connectivity() if g["pins"]]
    assert ["R1.1", "R3.1"] in groups


def test_sheet_entry_position_with_fraction():
    d = doc("S", sheet_symbol("U_A", "A.SchDoc", 100, 500, 150, 100, [("X", 1, 3)], "S1"))
    rec = [r for r in d.records if r["RECORD"] == "16"][0]
    rec["DistanceFromTop_Frac1"] = "500000"   # +5 Einheiten
    d = asch.SchDoc("S.SchDoc", records=[{k: v for k, v in r.items() if k != "_index"}
                                         for r in d.records])
    assert d.sheet_symbols[0]["entries"][0]["pos"] == (250.0, 465.0)


def test_overbar_names():
    assert asch.plain_name("\\S\\H\\D\\NR") == "SHDNR"
    assert asch.pin_label("R\\E\\S\\E\\T\\") == "RESET\\"
    assert asch.pin_label("VDD") == "VDD"


# ------------------------------------------------------------------ Projekt
PRJ = """[Design]
ChannelDesignatorFormatString=$Component_$ChannelIndex
AllowSheetEntryNetNames=1
AllowPortNetNames=0
CurrentVariant=Lite

[Document1]
DocumentPath=Top.SchDoc

[Document2]
DocumentPath=Ch.SchDoc

[ProjectVariant1]
Description=Lite
VariationCount=1
Variation1=Designator=R10|UniqueId=\\SYM2\\R10ID|Kind=1|AlternatePart=
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Wurzel mit zwei Blocksymbolen auf dasselbe Kanal-Blatt. Im Kanal: R10 zwischen
    Port IN und einem Label LOC; die Wurzel verbindet beide IN über das Label SIG."""
    top = doc("Top",
              sheet_symbol("U_CH", "Ch.SchDoc", 100, 500, 100, 100, [("IN", 0, 2)], "SYM1"),
              sheet_symbol("U_CH", "Ch.SchDoc", 300, 500, 100, 100, [("IN", 0, 2)], "SYM2"),
              wire((100, 480), (60, 480)), wire((300, 480), (260, 480)),
              label("SIG", 60, 480), label("SIG", 260, 480),
              comp("C1"), pin("1", 60, 470, rot=1), pin("2", 60, 440, rot=3),
              wire((60, 470), (60, 480)), power("GND", 60, 430))
    ch = doc("Ch",
             port("IN", 0, 0), wire((50, 0), (90, 0)),
             comp("R10", uid="R10ID"), pin("1", 100, 0, rot=2), pin("2", 140, 0),
             wire((150, 0), (170, 0)), label("LOC", 170, 0))
    docs = {"top.schdoc": top, "ch.schdoc": ch}
    for f in ("Top.SchDoc", "Ch.SchDoc"):
        (tmp_path / f).write_bytes(b"")
    monkeypatch.setattr(altium_prj.asch, "SchDoc",
                        lambda p: docs[p.replace("\\", "/").split("/")[-1].lower()])
    path = tmp_path / "T.PrjPCB"
    path.write_text(PRJ, encoding="utf-8")
    return altium_prj.Project(str(path))


def test_channels_pages_and_refdes(project):
    assert [i.page for i in project.instances] == ["Top", "U_CH_1:Ch", "U_CH_2:Ch"]
    ch2 = project.by_page["U_CH_2:Ch"]
    assert project.comp_refdes(ch2, ch2.doc.components[0]) == "R10_2"


def test_hierarchical_nets_and_names(project):
    l1 = build_l1_altium.build(project.path, "U_CH_2:Ch", conventions.load(), prj=project)
    nets = {n["name"]: n for n in l1["nets"]}
    # Port IN hängt über den Blatteintrag am Wurzel-Label SIG (höhere Ebene gewinnt)
    assert [nd["refdes"] for nd in nets["SIG"]["nodes"]] == ["R10_2"]
    # Label im Kanal trägt den Kanalindex wie die RefDes
    assert "LOC_2" in nets
    other = build_l1_altium.build(project.path, "U_CH_1:Ch", conventions.load(), prj=project)
    assert "LOC_1" in {n["name"] for n in other["nets"]}
    assert not any(f["kind"].startswith("altium_") for f in project.findings)


def test_variant_not_fitted_per_channel(project):
    l1 = {pg: build_l1_altium.build(project.path, pg, conventions.load(), prj=project)
          for pg in ("U_CH_1:Ch", "U_CH_2:Ch")}
    assert l1["U_CH_1:Ch"]["components"][0]["dnp"] is False
    assert l1["U_CH_2:Ch"]["components"][0]["dnp"] is True
    assert l1["U_CH_2:Ch"]["components"][0]["variants"] == ["Lite"]


def test_auto_net_name_and_blocks_on_top(project):
    top = build_l1_altium.build(project.path, "Top", conventions.load(), prj=project)
    blocks = sorted(c["refdes"] for c in top["components"] if c.get("sheet_block"))
    assert blocks == ["U_CH_1", "U_CH_2"]
    names = {n["name"] for n in top["nets"]}
    assert "GND" in names and "SIG" in names
    gnd = [s for s in top["signal_refs"] if s["name"] == "GND"][0]
    assert gnd["kind"] == "gnd"                # Balken-Symbol: Rolle aus dem Namen


def test_single_sheet_is_its_own_project(tmp_path):
    f = tmp_path / "ExBD.SchDoc"
    assert altium_prj.is_single_sheet(str(f))
    assert altium_prj.sheet_files(str(f)) == [str(f)]


def test_channel_name_tokens():
    assert altium_prj.channel_name("$Component_$ChannelIndex", "R51", 2) == "R51_2"
    assert altium_prj.channel_name("$Component$ChannelAlpha", "R51", 3) == "R51C"


# ------------------------------------------------------------------ Werte
@pytest.mark.parametrize("text,unit,si", [
    ("33", "Ω", 33.0), ("10k", "Ω", 1e4), ("5k11", "Ω", 5110.0), ("0R1", "Ω", 0.1),
    ("2.2uF", "F", 2.2e-6), ("100n", "F", 1e-7), ("4u7", "F", 4.7e-6),
    ("6.8uH", "H", 6.8e-6), ("1uF/50V", "F", 1e-6), ("8MHz", "Hz", 8e6),
    ("220R@100MHz", "H", 220.0), ("Q50MHz/25ppm/3V/4P/5x3.2mm", "Hz", 50e6),
    ("XO 32.768kHz", "Hz", 32768.0)])
def test_parse_value(text, unit, si):
    assert parse_value(text, unit)[0] == pytest.approx(si)


def test_parse_value_ferrite_keeps_ohm_and_rejects_text():
    assert parse_value("220R@100MHz", "H")[1] == "Ω"   # Impedanz, keine Henry
    assert parse_value("Undefined", "F") == (None, None)
    assert parse_value("Q50MHz/25ppm", "F") == (None, None)       # Frequenz-Suche nur für Takt
