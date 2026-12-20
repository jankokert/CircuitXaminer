"""mode_types (allgemeine Modus-Typen) und bus_interfaces.undecided."""
import pytest

import bus_interfaces
import checklib
import interface_check
import mode_types
from check_paths import KNOWLEDGE


def test_apply_fills_options_and_rejects_foreign_values():
    fs = {"modes": [{"mode_id": "IO_MODE", "mode_type": "spi_io"}]}
    mode_types.apply(fs)
    assert fs["modes"][0]["options"] == ["SPI", "DUAL-SPI", "QUAD-SPI", "OCTO-SPI"]
    assert fs["modes"][0]["label"] == "SPI-Datenbreite" and fs["modes"][0]["description"]
    with pytest.raises(mode_types.ModeTypeError):
        mode_types.apply({"modes": [{"mode_id": "X", "mode_type": "spi_io", "options": ["QPI"]}]})
    with pytest.raises(mode_types.ModeTypeError):
        mode_types.apply({"modes": [{"mode_id": "X", "mode_type": "unbekannt"}]})


def test_flash_factsheet_uses_type():
    import os
    fs = checklib.load_factsheet(os.path.join(KNOWLEDGE, "factsheets", "s25fl064l.yaml"))
    io = next(m for m in fs["modes"] if m["mode_id"] == "IO_MODE")
    assert io["options"] == ["SPI", "DUAL-SPI", "QUAD-SPI"]


def test_undecided_bus_without_mode():
    fs = {"N11": {"bus_interfaces": [
        {"protocol": "qspi", "when_mode": {"IO_MODE": ["QUAD-SPI"]}},
        {"protocol": "spi", "when_mode": {"IO_MODE": ["SPI", "DUAL-SPI"]}}]}}
    und = bus_interfaces.undecided(fs, {"N11": {}})
    assert und == [("N11", ["IO_MODE"], ["Quad-SPI", "SPI"])]
    assert bus_interfaces.undecided(fs, {"N11": {"IO_MODE": "QUAD-SPI"}}) == []
    f = interface_check.check_undecided_buses(und)
    assert f[0]["level"] == "HINWEIS" and f[0]["tag"] == "BUS_MODE_UNDECIDED"
