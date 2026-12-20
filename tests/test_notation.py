"""Allgemeine Engineering-Notation: RKM-Werte (rkm.py) und Spannungscodes (netname_volt.py)."""
import pytest

from rkm import parse_rkm, rkm_value
from netname_volt import parse_voltage, parse_range, part_vcode, format_v


# ------------------------------------------------------------------ RKM -> SI
@pytest.mark.parametrize("text, value, unit", [
    ("1K20", 1200.0, "Ω"), ("26R7", 26.7, "Ω"), ("0R00", 0.0, "Ω"),
    ("49K9", 49900.0, "Ω"), ("499K", 499000.0, "Ω"), ("R47", 0.47, "Ω"),
    ("100nF", 1e-7, "F"), ("18pF0", 1.8e-11, "F"), ("1uF00", 1e-6, "F"),
    ("4u7H", 4.7e-6, "H"), ("220nH", 2.2e-7, "H"), ("10uH0", 1e-5, "H"), ("4u7F", 4.7e-6, "F"),
    ("4MHZ00", 4e6, "Hz"), ("25MHZ", 2.5e7, "Hz"), ("32KHZ768", 32768.0, "Hz"),
])
def test_parse_rkm(text, value, unit):
    v, u = parse_rkm(text)
    assert u == unit
    assert v == pytest.approx(value)


@pytest.mark.parametrize("text", ["", None, "LT8440", "N02214", "10%"])
def test_parse_rkm_unbekannt(text):
    assert parse_rkm(text) == (None, None)


# ------------------------------------------------------------------ SI -> RKM-Anzeige
@pytest.mark.parametrize("si, kind, disp, out", [
    (1e-7, "C", "100nF", "100n"), (1e-11, "C", "10pF", "10p"), (4.7e-6, "C", "4u7F", "4u7"),
    (5000.0, "R", "5K00", "5k0"), (0.0, "R", "0R00", "0R"), (2.2e-4, "L", "220uH", "220u"),
    (None, "R", "DNP", "DNP"),                  # ohne SI-Wert: Anzeige unverändert
    (32768.0, "OSC", "32KHZ768", "32KHZ768"),   # Frequenz bleibt wie gezeichnet
])
def test_rkm_value(si, kind, disp, out):
    assert rkm_value(si, kind, disp) == out


# ------------------------------------------------------------------ Spannung im Netznamen
@pytest.mark.parametrize("name, volt", [
    ("3V3", 3.3), ("3V0", 3.0), ("8V", 8.0), ("1V2", 1.2), ("12V", 12.0),
    ("P5V0", 5.0), ("N5V0", -5.0), ("N19_Vref_1V2", 1.2), ("3V30", 3.3), ("0V8", 0.8),
    ("3.3V", 3.3), ("1.8V", 1.8), ("24.0V", 24.0), ("Supply3.3V", 3.3), ("3.3V_SW", 3.3),
])
def test_parse_voltage(name, volt):
    assert parse_voltage(name).value == pytest.approx(volt)


@pytest.mark.parametrize("name", ["N02214", "N02368", "Vin", "VCC", "GND", "LINE_P", "", None])
def test_parse_voltage_keine_spannung(name):
    """Pulsonix-Zählnetze (N0xxxx) und Namen ohne Ziffern-Kern sind KEINE Spannung."""
    assert parse_voltage(name).value is None


def test_parse_range():
    assert parse_range("U5_UVLO_1V18_1V23") == pytest.approx((1.18, 1.23))


@pytest.mark.parametrize("part, volt", [
    ("5V60_BZX584C_SOD523", 5.6), ("6V20", 6.2), ("40V0", 40.0),
    ("9V00_TPD1E10B09_X1SON", 9.0),
    ("100V_MUH1PB-M3/89A_MICROSMP_1A00", None),   # Sperrspannung ohne Nachkomma: kein Klemmwert
    ("10K0_0805_1%00", None), (None, None),
])
def test_part_vcode(part, volt):
    got = part_vcode(part)
    assert (got is None) if volt is None else got == pytest.approx(volt)


def test_format_v():
    assert format_v(3.3) == "3,3 V"
    assert format_v(None) == "?"


# ---------------------------------------------- DIN-40719-„Z“: Quarz oder Drossel
@pytest.mark.parametrize("part, kind", [
    ("CC2824 _470UH_A700_R200_LAIRD", "L"),            # stromkompensierte Drossel
    ("TRAFO_SN6501_760390015_475UH_2:1_WÜRTH", "L"),   # Übertrager
    ("25MHZ_ECS2520S_15PPM_15PF0_ECS", "OSC"),         # Quarz bleibt Oszillator
    ("4MHZ00_CSTCR_0%50_39pF", "OSC"),                 # Resonator (Lastkapazität ist Nebenwert)
])
def test_z_teil_mit_henry_ist_drossel(part, kind):
    from build_l1_edif import refine_kind
    assert refine_kind(part, "OSC") == kind
    assert refine_kind(part, "R") == "R"               # nur die Z-Klasse wird verfeinert
