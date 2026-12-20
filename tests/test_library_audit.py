"""library_audit: Stammdaten-Regeln über die ganze Library, Schweregrad."""
import library_audit


class _Conv:
    def __init__(self, audit=None):
        self.library_audit = audit or {}

    def part_name_violations(self, part):
        return ["Leerzeichen"] if " " in part else []

    def kind_of(self, refdes, part=None):
        return {"R": "R", "C": "C", "L": "L"}.get(refdes[0])

    def footprint_rules(self):
        return [{"regex": "^TQFP(?P<pins>\\d+)", "family": "QFP"},
                {"regex": "^BUCHL", "family": None}]


def _rec(name, partition="A.pal", article=None, **kw):
    return {"part_name": name, "partition": partition, "article_no": article, **kw}


def _rules(findings):
    return sorted((f["rule"], f["part_name"]) for f in findings)


def test_article_shared_vs_duplicate():
    recs = [_rec("1uF00_0402", "C.pal", "100"), _rec("RELAIS_24V", "K.pal", "100"),
            _rec("100nF_0402_AVX", "C.pal", "200"), _rec("100NF_0402_AVX", "Neu.pal", "200"),
            _rec("10K0_0402", "R.pal", "300"), _rec("10K0_0402", "Neu.pal", "300")]
    f = library_audit.audit(recs, _Conv())
    assert _rules(f) == [("ARTICLE_SHARED", "1uF00_0402"), ("ARTICLE_SHARED", "RELAIS_24V"),
                         ("PART_DUPLICATE", "100NF_0402_AVX"), ("PART_DUPLICATE", "100nF_0402_AVX"),
                         ("PART_DUPLICATE", "10K0_0402"), ("PART_DUPLICATE", "10K0_0402")]


def test_placeholder_article_ignored():
    recs = [_rec("A", article="????"), _rec("B", article="????"), _rec("C")]
    assert library_audit.audit(recs, _Conv()) == []


def test_value_name_and_package_rules():
    recs = [_rec("2K10_0805", name_stem="R", value_raw="1K50"),
            _rec("1K20_0603", name_stem="R", value_raw="1K20 0,5%"),
            _rec("XXXX_0603_OHNE_WERT", name_stem="R", value_raw="ohne Wert"),
            _rec("MCU_QFN100", footprint="TQFP100_X", pin_count=100),
            _rec("MCU_LQFP100", footprint="TQFP100_X", pin_count=100),
            _rec("DIODE 1A")]
    f = library_audit.audit(recs, _Conv())
    assert _rules(f) == [("NAME_CONVENTION", "DIODE 1A"), ("PACKAGE_NAME", "MCU_QFN100"),
                         ("VALUE_MISMATCH", "2K10_0805")]


def test_contradiction_from_convention():
    conv = _Conv({"contradictions": [{"what": "Stiftleiste mit Buchsenleisten-Footprint",
                                      "part": "STIFTL|Stecker_M", "footprint": "BUCHSE"}]})
    recs = [_rec("40PLG_2REI", "Stecker_M.pal", footprint="40PLG_BUCHSE"),
            _rec("40PLG_2REI_B", "Stecker_F.pal", footprint="40PLG_BUCHSE")]
    f = library_audit.audit(recs, conv)
    assert _rules(f) == [("CONTRADICTION", "40PLG_2REI")]
    assert "Buchsenleisten" in f[0]["msg"]


def test_priority_independent_of_use_and_order():
    conv = _Conv({"skip_partitions": ["Dummy.pal"]})
    recs = [_rec("A B"), _rec("C D", "Dummy.pal"), _rec("E F", "Dummy.pal"), _rec("G H"),
            _rec("2K10_0805", name_stem="R", value_raw="1K50"),
            _rec("4K70_0805", name_stem="R", value_raw="1K00"),
            _rec("MCU_QFN100", footprint="TQFP100_X", pin_count=100)]
    usage = {"e f": {"P2"}, "g h": {"P1", "P2"}, "4k70_0805": {"P2"}, "2k10_0805": {"P1"}}
    f = library_audit.audit(recs, conv, usage, project_order=["P2", "P1"])
    got = [(x["part_name"], x["priority"]) for x in f]
    # Gruppe P2 (Value), Gruppe P1 (Value), unbenutzt (Gehäuse), Namen ganz am Ende
    assert got == [("4K70_0805", "niedrig"), ("2K10_0805", "niedrig"), ("MCU_QFN100", "mittel"),
                   ("G H", "niedrig"), ("E F", "niedrig"), ("A B", "niedrig")]


def test_staging_partition_not_a_duplicate():
    conv = _Conv({"staging_partitions": ["Neu.pal"]})
    recs = [_rec("10K0_0402", "R.pal", "300"), _rec("10K0_0402", "Neu.pal", "300"),
            _rec("X_1", "A.pal", "400"), _rec("Y_2", "Neu.pal", "400")]
    assert library_audit.audit(recs, conv) == []


def test_mounting_hole_with_pad_style():
    """Bohrung mit dem Stil eines Pads = vermutlich ein Anschluss; eigener Stil = Befestigung."""
    fps = {"STECKER_1": {"pads": [{"name": "1", "x": 0.0, "y": 0.0, "style": 7}],
                         "holes": [{"x": 0.0, "y": 5.08, "style": 7}]},
           "BUCHSE_2": {"pads": [{"name": "1", "x": 0.0, "y": 0.0, "style": 7},
                                 {"name": "2", "x": 2.54, "y": 0.0, "style": 7}],
                        "holes": [{"x": 1.27, "y": 6.0, "style": 9}]}}
    recs = [_rec("FLACHSTECKER", footprint="STECKER_1"), _rec("BUCHSE", footprint="BUCHSE_2"),
            _rec("OHNE_FP", footprint="FEHLT")]
    f = library_audit.audit(recs, _Conv(), footprints=fps)
    assert _rules(f) == [("FOOTPRINT_HOLE", "FLACHSTECKER")]
    assert f[0]["priority"] == "mittel"
    assert "5,08 mm neben Pad 1" in f[0]["msg"]
    assert library_audit.audit(recs, _Conv()) == []          # ohne Footprints keine Regel


def test_windings_symbol_vs_factsheet():
    """Wicklungen im Symbol über die Gate-Tabelle auf Footprint-Pins, gegen das Factsheet."""
    symbols = {"DROSSEL": {"windings": [["1", "2"], ["3", "4"]]}}
    gate = [["A", "DROSSEL", "1", "1", ""], ["A", "DROSSEL", "2", "2", ""],
            ["A", "DROSSEL", "3", "3", ""], ["A", "DROSSEL", "4", "4", ""]]
    swapped = [["A", "DROSSEL", "1", "1", ""], ["A", "DROSSEL", "2", "4", ""],
               ["A", "DROSSEL", "3", "3", ""], ["A", "DROSSEL", "4", "2", ""]]
    specs = {n: {"label": "Factsheet x.yaml", "coils": [["1", "4"], ["2", "3"]]}
             for n in ("FALSCH", "RICHTIG")}
    recs = [_rec("FALSCH", pins=gate), _rec("RICHTIG", pins=swapped),
            _rec("OHNE_FACTSHEET", pins=gate)]
    f = library_audit.audit(recs, _Conv(), symbols=symbols, windings=specs)
    assert _rules(f) == [("WINDING", "FALSCH")]
    assert f[0]["priority"] == "hoch"
    assert f[0]["msg"] == "Symbol DROSSEL: 1–2, 3–4, Datenblatt: 1–4, 2–3."


def test_pinning_against_factsheet_bonding():
    """Logic Names der Footprint-Pins gegen das Bonding: vertauscht -> PINNING (hoch),
    nur anders benannt -> PIN_NAMES (niedrig), Exposed Pad unter anderem Namen -> nichts."""
    bond = {"label": "Factsheet t.yaml", "pins": {"1": "G", "2": "A", "3": "K"}}
    swapped = [["a", "T", "1", "1", "K"], ["a", "T", "2", "2", "A"], ["a", "T", "3", "3", "G"]]
    named = [["a", "T", "1", "1", "G"], ["a", "T", "2", "2", "A"], ["a", "T", "3", "3", "XY"]]
    ic = {"label": "Factsheet u.yaml", "pins": {"1": "VIN", "2": "GND", "9": "Thermal Pad"}}
    ic_pins = [["a", "U", "1", "1", "VIN"], ["a", "U", "2", "2", "GND"], ["a", "U", "9", "9", "ExP"]]
    recs = [_rec("THY", pins=swapped), _rec("THY2", pins=named), _rec("IC", pins=ic_pins)]
    f = library_audit.audit(recs, _Conv(), bondings={"THY": bond, "THY2": bond, "IC": ic})
    assert _rules(f) == [("PINNING", "THY"), ("PIN_NAMES", "THY2")]
    assert f[0]["msg"] == "K und G vertauscht (Pin 1/3)."


def test_polarity_on_shared_footprint():
    """Gepolte Zweipole: Kathode auf demselben Footprint an verschiedenen Pads ->
    POLARITY_MIXED für die Minderheit; Kathode nicht an Pad 1 -> CATHODE_PAD; Teile mit
    mehr Pads (SOT-23) bleiben ohne Urteil."""
    k1 = [["a", "LED1", "1", "1", "K"], ["a", "LED1", "2", "2", "A"]]
    k2 = [["a", "LED1", "1", "1", "A"], ["a", "LED1", "2", "2", "K"]]
    sot = [["a", "D", "1", "1", "A"], ["a", "D", "2", "3", "K"]]
    recs = [_rec("LED_ROT", footprint="0603", pin_count=2, pins=k1),
            _rec("LED_GRUEN", footprint="0603", pin_count=2, pins=k2),
            _rec("LED_BLAU", footprint="0603", pin_count=2, pins=k2),
            _rec("DIODE_THT", footprint="AXIAL", pin_count=2, pins=k2),
            _rec("BAS16", footprint="SOT23", pin_count=3, pins=sot)]
    f = library_audit.audit(recs, _Conv())
    assert _rules(f) == [("CATHODE_PAD", "DIODE_THT"), ("CATHODE_PAD", "LED_BLAU"),
                         ("CATHODE_PAD", "LED_GRUEN"), ("POLARITY_MIXED", "LED_ROT")]
    mixed = next(x for x in f if x["rule"] == "POLARITY_MIXED")
    assert mixed["priority"] == "hoch" and mixed["msg"] == ("Footprint 0603: Kathode an Pad 1, "
                                                       "bei „LED_BLAU“, „LED_GRUEN“ an Pad 2.")
