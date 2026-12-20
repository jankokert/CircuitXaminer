"""KiCad-Import (kicad_sexpr, kicad_sch, kicad_prj, build_l1_kicad) an kleinen
handgeschriebenen Schaltplänen — je Regel ein Test (docs/kicad-importer-plan.md §4.4).

Die Regeln selbst sind gegen die Netzliste von kicad-cli am ESP32-EVB und an den
KiCad-Demos geprüft (example-projects/esp32-evb/verify_import.py); diese Tests halten
sie ohne CAD-Daten und ohne KiCad fest.
"""
import build_l1_kicad
import kicad_prj
import kicad_sch
import kicad_sexpr as S

LIB = """
  (lib_symbols
    (symbol "T:R" (pin_numbers hide) (in_bom yes) (on_board yes)
      (property "Reference" "R" (at 0 0 0) (effects (font (size 1.27 1.27))))
      (symbol "R_0_1" (rectangle (start -2.54 -1.016) (end 2.54 1.016)))
      (symbol "R_1_1"
        (pin passive line (at -3.81 0 0) (length 1.27) (name "~") (number "1"))
        (pin passive line (at 3.81 0 180) (length 1.27) (name "~") (number "2"))))
    (symbol "T:Q" (in_bom yes) (on_board yes)
      (symbol "Q_1_1"
        (pin input line (at -5.08 0 0) (length 2.54) (name "B") (number "1"))
        (pin passive line (at 2.54 5.08 270) (length 2.54) (name "C") (number "2"))
        (pin passive line (at 2.54 -5.08 90) (length 2.54) (name "E") (number "3"))))
    (symbol "T:GND" (power) (in_bom yes) (on_board yes)
      (property "Reference" "#PWR" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
      (symbol "GND_1_1" (pin power_in line (at 0 0 270) (length 0) hide (name "GND") (number "1"))))
    (symbol "T:FLAG" (power) (in_bom yes) (on_board yes)
      (symbol "FLAG_1_1" (pin power_out line (at 0 0 90) (length 0) hide (name "pwr") (number "1"))))
    (symbol "T:HID" (in_bom yes) (on_board yes)
      (symbol "HID_1_1"
        (pin power_in line (at 0 5.08 270) (length 2.54) hide (name "VCC") (number "8"))
        (pin input line (at -5.08 0 0) (length 2.54) (name "IN") (number "1"))))
    (symbol "T:DUAL" (in_bom yes) (on_board yes)
      (symbol "DUAL_1_1" (pin passive line (at 0 0 0) (length 2.54) (name "K") (number "1")))
      (symbol "DUAL_2_1" (pin passive line (at 0 0 0) (length 2.54) (name "K") (number "2")))))
"""


def sym(lib_id, ref, x, y, angle=0, mirror=None, value="v", unit=1):
    m = f"(mirror {mirror})" if mirror else ""
    return (f'(symbol (lib_id "{lib_id}") (at {x} {y} {angle}) {m} (unit {unit}) (in_bom yes) '
            f'(on_board yes) (uuid "u-{ref}-{unit}") '
            f'(property "Reference" "{ref}" (at {x} {y} 0)) (property "Value" "{value}" (at {x} {y} 0)) '
            f'(instances (project "p" (path "/root" (reference "{ref}") (unit {unit})))))')


def wire(x0, y0, x1, y1):
    return f"(wire (pts (xy {x0} {y0}) (xy {x1} {y1})))"


def sheet(tmp_path, *items, name="t"):
    text = (f'(kicad_sch (version 20230121) (generator eeschema) (uuid "root") (paper "A4")'
            f'{LIB}\n' + "\n".join(items) + '\n(sheet_instances (path "/" (page "1"))))')
    p = tmp_path / f"{name}.kicad_sch"
    p.write_text(text, encoding="utf-8")
    return str(p)


def nets(path):
    return {n["kicad_name"]: sorted((d["refdes"], d["pin"]) for d in n["nodes"])
            for n in kicad_prj.load(path).netlist()}


# --- Leser ---------------------------------------------------------------------------

def test_sexpr_escapes_and_flags():
    t = S.parse(r'(a "x \"y\" \\z" (hide yes) old (b (hide)) (c (hide no)))')
    assert S.arg(t) == 'x "y" \\z'
    assert S.flag(t, "hide") is True
    assert S.flag(t, "old") is True
    assert S.flag(S.kid(t, "b"), "hide") is True
    assert S.flag(S.kid(t, "c"), "hide") is False
    assert S.flag(t, "nix") is None


def test_label_unescape():
    assert kicad_sch.unescape("GPIO3{slash}U0RXD") == "GPIO3/U0RXD"


def test_unit_letter():
    assert [kicad_sch.unit_letter(u) for u in (1, 2, 26, 27)] == ["A", "B", "Z", "AA"]


def test_pin_transform_rotation_and_mirror(tmp_path):
    """Lib-Y zeigt nach oben; Drehung gegen den Uhrzeigersinn auf dem Bildschirm, dann
    Spiegelung. Pin C (Lib 2.54/5.08) liegt ungedreht OBEN rechts vom Ursprung."""
    p = sheet(tmp_path, sym("T:Q", "Q1", 100, 100), sym("T:Q", "Q2", 100, 100, 90),
              sym("T:Q", "Q3", 100, 100, 0, "x"), sym("T:Q", "Q4", 100, 100, 0, "y"))
    pos = {s["reference"]: {pp["name"]: tuple(round(v, 3) for v in pp["pos"]) for pp in s["pins"]}
           for s in kicad_sch.load(p).symbols}
    assert pos["Q1"]["C"] == (102.54, 94.92)
    assert pos["Q2"]["C"] == (94.92, 97.46)          # 90°: oben rechts -> oben links
    assert pos["Q3"]["C"] == (102.54, 105.08)        # mirror x: an der X-Achse
    assert pos["Q4"]["C"] == (97.46, 94.92)          # mirror y: an der Y-Achse
    assert pos["Q1"]["B"] == (94.92, 100.0)


# --- Konnektivität -------------------------------------------------------------------

def test_pin_and_label_on_wire_middle_connect(tmp_path):
    # R1 Pin 2 bei (103.81, 100); der Draht läuft bis 120. R2 um 90° gedreht: Pin 1 bei
    # (113.81, 100) auf der Drahtmitte, das Label MID ebenfalls auf der Mitte.
    p = sheet(tmp_path, sym("T:R", "R1", 100, 100), wire(103.81, 100, 120, 100),
              sym("T:R", "R2", 113.81, 96.19, 90), '(label "MID" (at 110 100 0))')
    assert nets(p)["/MID"] == [("R1", "2"), ("R2", "1")]


def test_crossing_wires_need_junction(tmp_path):
    # waagerecht: R1.2 bei (100, 100) bis 120; senkrecht: R2 um 270° gedreht, R2.2 bei
    # (110, 90) bis 110 — die Drähte kreuzen sich bei (110, 100)
    base = [sym("T:R", "R1", 96.19, 100), wire(100, 100, 120, 100),
            sym("T:R", "R2", 110, 86.19, 270), wire(110, 90, 110, 110)]
    p = sheet(tmp_path, *base, name="a")
    pins = {s["reference"]: [tuple(round(v, 2) for v in pp["pos"]) for pp in s["pins"]]
            for s in kicad_sch.load(p).symbols}
    assert pins["R1"][1] == (100.0, 100.0) and pins["R2"][1] == (110.0, 90.0)
    assert nets(p)["Net-(R1-Pad2)"] == [("R1", "2")]
    p2 = sheet(tmp_path, *base, "(junction (at 110 100))", name="b")
    assert nets(p2)["Net-(R1-Pad2)"] == [("R1", "2"), ("R2", "2")]


def test_local_labels_join_and_name(tmp_path):
    p = sheet(tmp_path, sym("T:R", "R1", 100, 100), '(label "SIG" (at 103.81 100 0))',
              sym("T:R", "R2", 150, 100), '(label "SIG" (at 146.19 100 0))')
    assert nets(p)["/SIG"] == [("R1", "2"), ("R2", "1")]


def test_power_symbol_global_but_pwr_flag_not(tmp_path):
    p = sheet(tmp_path,
              sym("T:R", "R1", 100, 100), sym("T:GND", "#PWR01", 103.81, 100, value="GND"),
              sym("T:R", "R2", 150, 100), sym("T:GND", "#PWR02", 153.81, 100, value="GND"),
              sym("T:R", "R3", 200, 100), sym("T:FLAG", "#FLG01", 203.81, 100, value="PWR_FLAG"),
              sym("T:R", "R4", 250, 100), sym("T:FLAG", "#FLG02", 253.81, 100, value="PWR_FLAG"))
    n = nets(p)
    assert n["GND"] == [("R1", "2"), ("R2", "2")]
    assert "PWR_FLAG" not in n                         # PWR_FLAG vereint keine Netze
    assert n["Net-(R3-Pad2)"] == [("R3", "2")]


def test_hidden_power_pin_joins_global_net(tmp_path):
    p = sheet(tmp_path, sym("T:HID", "U1", 100, 100),
              sym("T:R", "R1", 150, 100), sym("T:GND", "#PWR1", 153.81, 100, value="VCC"))
    assert nets(p)["VCC"] == [("R1", "2"), ("U1", "8")]


def test_driver_priority_power_over_local_label(tmp_path):
    p = sheet(tmp_path, sym("T:R", "R1", 100, 100), '(label "ZZ" (at 103.81 100 0))',
              sym("T:GND", "#PWR1", 103.81, 100, value="+3V3"))
    assert "+3V3" in nets(p) and "/ZZ" not in nets(p)


def test_unnamed_net_names(tmp_path):
    p = sheet(tmp_path,
              sym("T:R", "R2", 100, 100), wire(103.81, 100, 110.16, 100),
              sym("T:Q", "Q1", 115.24, 100),           # B bei (110.16, 100)
              sym("T:R", "R9", 200, 100))
    n = nets(p)
    assert n["Net-(Q1-B)"] == [("Q1", "1"), ("R2", "2")]   # benannter Pin vor „Pad“
    assert "unconnected-(R9-Pad1)" in n                    # einzelner Pin
    assert "unconnected-(Q1-C-Pad2)" in n                  # einzeln: Name und Pad


def test_multi_unit_ref_in_names_and_l1(tmp_path):
    p = sheet(tmp_path, sym("T:DUAL", "D1", 100, 100, unit=1), sym("T:DUAL", "D1", 150, 100, unit=2))
    n = nets(p)
    assert "unconnected-(D1A-K-Pad1)" in n and "unconnected-(D1B-K-Pad2)" in n
    l1 = build_l1_kicad.build(p)
    refs = {c["refdes"]: c["refdes_base"] for c in l1["components"]}
    assert refs == {"D1A": "D1", "D1B": "D1"}


def test_l1_net_name_and_flags(tmp_path):
    p = sheet(tmp_path, sym("T:R", "R1", 100, 100), '(label "SIG" (at 103.81 100 0))',
              sym("T:GND", "#PWR1", 96.19, 100, value="GND"),
              '(no_connect (at 200 100))', sym("T:R", "R5", 203.81, 100))
    l1 = build_l1_kicad.build(p)
    names = {n["name"]: n for n in l1["nets"]}
    assert "SIG" in names and names["SIG"]["kicad_name"] == "/SIG"
    assert names["GND"]["is_port"]
    assert [s["name"] for s in l1["signal_refs"]] == ["GND"]
    assert {c["refdes"] for c in l1["components"]} == {"R1", "R5"}   # Power-Symbol kein Bauteil
    r5 = next(c for c in l1["components"] if c["refdes"] == "R5")
    assert r5["pins"][0].get("no_connect") is True
