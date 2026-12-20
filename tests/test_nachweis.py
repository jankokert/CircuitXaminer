"""nachweis_md: Gliederung nach Top-Schematic, Bestätigung bei ihrer Instanz, nur Positives."""
import nachweis_md
from findings import OK


def _sheets():
    blk = lambda rd, name: {"refdes": rd, "kind": "SENSOR", "part": name, "value_display": name,
                            "sheet_block": True}
    return {
        "B10:Page1": {"block": "B10", "components": [{"refdes": "U3", "kind": "IC"}]},
        "B2:Page1": {"block": "B2", "components": [{"refdes": "U2", "kind": "IC"},
                                                   {"refdes": "R7", "kind": "R"}]},
        "TOP": {"block": "TOP", "components": [blk("B10", "Display"), blk("B2", "Power"),
                                               blk("B1", "Input")]},
        "B1:Page1": {"block": "B1", "components": [{"refdes": "U1", "kind": "IC"}]},
    }


def test_reihenfolge_wie_top_schematic():
    order = [lbl for lbl, _t in nachweis_md.sheet_order(_sheets())]
    assert order == ["TOP", "B1:Page1", "B2:Page1", "B10:Page1"]      # natürlich: B2 vor B10
    assert dict(nachweis_md.sheet_order(_sheets()))["B2:Page1"] == "Power"


def test_bestaetigung_bei_ihrer_instanz():
    sheets = _sheets()
    refdes_sheet = {c["refdes"]: lbl for lbl, l1 in sheets.items() for c in l1["components"]}
    refdes_sheet["C9"] = "B1:Page1"                     # Passiv liegt auf einem anderen Blatt
    instances = {"U1": {"factsheet": "u1.yaml", "modes": {"BOOT": {"choice": "FLASH",
                                                                    "note": "Serie"}}},
                 "U2": {"factsheet": "u2.yaml"}}
    calculations = {"rt_freq_powerlaw@U2": {"annahmen": {"f_SW,soll": "500 kHz"},
                                            "rationale": "Start"},
                    "zener_clamp@R7": {"annahmen": {"I_L": "3 mA"}}}
    fs = {"U1": {"part_number": "MCU1", "modes": [{"mode_id": "BOOT",
                                                   "description": "Boot-Quelle. Lang …"}]},
          "U2": {"part_number": "REG2"}}
    conf = [{"checker": "pin_circuit_check", "level": OK, "msg": "VDD: C9 passt", "refs": ["C9"],
             "main_ref": "C9", "instance": "U2", "tag": "VDD"},
            {"checker": "voltage_divider_check", "level": OK, "msg": "FB passt",
             "refs": ["R7"], "main_ref": "U2", "tag": "FB"},          # Instanz über main_ref
            {"checker": "pin_circuit_check", "level": OK, "msg": "lose", "refs": ["R7"],
             "main_ref": "R7", "tag": "X"}]
    md = nachweis_md.render_nachweis("P", sheets, instances, fs.get, conf, {}, refdes_sheet,
                                     {}, calculations=calculations)
    u2 = md[md.index("### U2"):]
    assert "VDD: C9 passt" in u2 and "FB passt" in u2              # nicht beim Blatt von C9
    assert "Modus **BOOT** = `FLASH` — Boot-Quelle. — *Begründung:* Serie" in md
    assert "Rechnung `rt_freq_powerlaw@U2`: f_SW,soll = 500 kHz — *Begründung:* Start" in u2
    assert "zener_clamp@R7" not in md                              # nur Rechnungen der Instanz
    assert "Weitere Bestätigungen" in md and "✓ lose" in md
    assert md.index("## B1") < md.index("## B2")
