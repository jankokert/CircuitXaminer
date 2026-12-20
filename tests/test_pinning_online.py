"""Ebene 3 von package_check: Pinning des Schaltplans gegen das Bonding im Factsheet
(pinning.py, part_pattern.bonding, footprint_geometry.terminal_map); Online-Pinnings
(partsdb.easyeda_pinout, part_pinouts) nur als Puffer mit Prüfvermerk."""
import pytest

import footprint_geometry as fg
import package_check
import part_pattern
import pinning
from partsdb import cli, easyeda_pinout as ez

# Zelle im Layout: SOT-89 nach Norm (Pads 1-3 unten, Lasche = Pad 4)
CELL_SOT89 = [{"num": "1", "pos": [-1.5, 0]}, {"num": "2", "pos": [0, 0]},
              {"num": "3", "pos": [1.5, 0]}, {"num": "4", "pos": [0, 3.75]}]
# EasyEDA-Footprint: drei Pads, Pad 2 = Lasche samt Mittelbein, Reihe senkrecht
ONLINE_SOT89 = [{"num": "1", "pos": [1.356, -1.5]}, {"num": "3", "pos": [1.356, 1.5]},
                {"num": "2", "pos": [-1.356, 0]}]
# CAD-Anbieter mit eigener Nummerierung: Pad 1 oben (Kollektor), 2 unten links, 3 unten rechts
ONLINE_SOT23_EEC = [{"num": "1", "pos": [0, 1.0]}, {"num": "2", "pos": [-0.95, -1.0]},
                    {"num": "3", "pos": [0.95, -1.0]}]


def test_lasche_und_mittelbein_als_ein_pad():
    assert fg.terminal_map("SOT89", None, ONLINE_SOT89) == {"1": "1", "3": "3", "2": "tab"}


def test_lage_statt_nummer_bei_eigener_zaehlung():
    tm = fg.terminal_map("SOT23", 3, ONLINE_SOT23_EEC)
    assert tm == {"2": "1", "3": "2", "1": "3"}          # Pad 2 sitzt an Pin 1 usw.


def test_symmetrisches_gehaeuse_ohne_normnummern_unbestimmt():
    # SOIC-8, Nummern um 180° verdreht: Pin 1 ist allein aus der Lage nicht bestimmbar
    pads = []
    for k in range(4):
        pads.append({"num": str(5 + k), "pos": [-1.905 + 1.27 * k, -2.7]})
        pads.append({"num": str(4 - k), "pos": [1.905 - 1.27 * k, 2.7]})
    assert fg.terminal_map("SOIC", 8, pads) == {}


def test_namen_und_rollen():
    assert pinning.same_pin("K", "KATHODE")
    assert pinning.same_pin("Gate", "G")
    assert pinning.same_pin("C", "K")                    # C = Kollektor oder Kathode
    assert pinning.same_pin("PA0", "PA0/WKUP")
    assert pinning.same_pin("PB4(NJTRST)", "PB4")             # Datenblatt-Zusatz in Klammern
    assert not pinning.same_pin("G", "K")
    assert not pinning.same_pin("", "K")


def test_vertauscht_nur_mit_beidseitigem_beleg():
    ours = {"1": "K", "2": "A", "3": "G", "tab": "A"}
    theirs = {"1": "G", "2": "A", "3": "K", "tab": "A"}
    res = pinning.compare(ours, theirs)
    assert [s[0] for s in res["swapped"]] == ["1", "3"] and not res["differ"]
    res = pinning.compare({"1": "SCL", "2": "VSS"}, {"1": "CLK", "2": "GND"})
    assert res["same"] == ["2"] and res["differ"] == [("1", "SCL", "CLK")]
    assert pinning.compare({"1": "NC", "2": "X"}, {"1": "VCC", "2": "X"})["differ"] == []


def test_lasche_erbt_namen():
    assert pinning.by_terminal({"1": "1", "3": "3", "2": "tab"}, {"1": "G", "2": "A", "3": "K"},
                               "2") == {"1": "G", "3": "K", "tab": "A", "2": "A"}


def _item(names, bonding=None, pinouts=(), pads=CELL_SOT89):
    return {"refdes": "V1", "sheet": "S", "footprint_name": "SOT89_X", "footprint": None,
            "cell": {"family": "SOT89", "pins": None}, "cell_name": "SOT89_X", "sources": [],
            "part": "TEIL", "pads": pads, "pin_names": names, "pinouts": list(pinouts),
            "bonding": bonding}


# Factsheet: Thyristor im SOT-89, Lasche = Anode (Pin 2)
BOND = {"label": "Factsheet s4x8bs.yaml, Gehäuse V87", "pins": {"1": "K/KATHODE", "2": "A",
                                                                  "3": "G", "TAB": "A"}}
REC = {"source": "easyeda", "status": "ok", "source_id": "C1", "fetched": "2026-12-18",
       "checksum": "abc", "reviewed_checksum": None}


def test_package_check_fehler_bei_vertauschtem_pinning():
    res = package_check.check([_item({"1": "G", "2": "A", "3": "K", "4": "A"}, BOND)])
    f = [x for x in res["findings"] if x["tag"] == "PINNING_MISMATCH"]
    assert len(f) == 1 and f[0]["level"] == "FEHLER" and "s4x8bs.yaml" in f[0]["msg"]
    assert f[0]["confidence"] == "hoch"
    assert not any(x["level"] == "OK" for x in res["findings"])


def test_vertauscht_kurz_benannt():
    """Gegenseitig vertauschtes Paar in einem Satz, sonst „an … statt …“."""
    pair = [("27", "VDDCORE", "VSW", "29"), ("29", "VSW", "VDDCORE", "27")]
    assert pinning.swap_text(pair) == "VDDCORE und VSW vertauscht (Pin 27/29)"
    ring = [("1", "A", "B", "2"), ("2", "B", "C", "3"), ("3", "C", "A", "1")]
    assert pinning.swap_text(ring).startswith("A an Pin 1 statt Pin 2; B an Pin 2 statt Pin 3")


def test_package_check_bestaetigt_passendes_pinning():
    res = package_check.check([_item({"1": "K", "2": "A", "3": "G", "4": "A"}, BOND)])
    ok = [x for x in res["findings"] if x["level"] == "OK"]
    assert len(ok) == 1 and "Pinning passt zum Datenblatt (Factsheet s4x8bs.yaml" in ok[0]["msg"]


def test_ohne_layout_je_pin_nummer():
    it = _item({"1": "G", "2": "A", "3": "K"}, BOND, pads=None)
    it["footprint"] = {"family": "SOT89", "pins": 3}
    f = [x for x in package_check.check([it])["findings"] if x["tag"] == "PINNING_MISMATCH"]
    assert len(f) == 1 and f[0]["confidence"] == "mittel" and "Pin 1" in f[0]["msg"]


def test_online_quelle_wird_nicht_verglichen():
    # die Rohdaten im Puffer urteilen nicht — nur der Hinweis auf den ungeprüften Stand
    res = package_check.check([_item({"1": "G", "2": "A", "3": "K", "4": "A"}, None, [REC])])
    tags = [x["tag"] for x in res["findings"]]
    assert "PINNING_MISMATCH" not in tags and tags.count("PINNING_UNREVIEWED") == 1
    assert "kein Bonding" in next(x["msg"] for x in res["findings"]
                                  if x["tag"] == "PINNING_UNREVIEWED")


def test_hinweis_auf_geaenderte_quelle_blockiert_bestaetigung_nicht():
    rec = dict(REC, reviewed_checksum="alt")
    res = package_check.check([_item({"1": "K", "2": "A", "3": "G", "4": "A"}, BOND, [rec])])
    assert any("geändert" in x["msg"] for x in res["findings"] if x["tag"] == "PINNING_UNREVIEWED")
    assert any(x["level"] == "OK" for x in res["findings"])


def test_bonding_nach_bestellschluessel():
    pattern = "TLV803E<delay><threshold>[<pinout>]<package>[<packing>]"
    pins = [{"name": "GND", "pin_numbers": {"DBZ": ["1"], "RDBZ": ["2"], "DPW": ["4"]}},
            {"name": "VDD", "pin_numbers": {"DBZ": ["3"], "RDBZ": ["3"], "DPW": ["5"]}},
            {"name": "MR", "pin_numbers": {"DPW": ["2"]}},
            {"name": "X", "pin_type": "NC"}]
    found = {"delay": "A", "threshold": "26", "pinout": "R", "package": "DBZ", "packing": "R"}
    key, by = part_pattern.bonding(pattern, pins, found)
    assert key == "RDBZ" and {n: p["name"] for n, p in by.items()} == {"2": "GND", "3": "VDD"}
    key, by = part_pattern.bonding(pattern, pins, dict(found, pinout=None, package="DPW"))
    assert key == "DPW" and by["2"]["name"] == "MR"
    assert part_pattern.bonding(pattern, pins, dict(found, package=None)) is None
    one = [{"name": "A", "pin_numbers": ["1"]}, {"name": "B", "pin_numbers": ["2", "EP"]}]
    assert part_pattern.bonding(pattern, one, {})[1].keys() == {"1", "2", "EP"}


# ── EasyEDA auswerten (ohne Netz) ──────────────────────────────────────────────

def _hit(title, lcsc, package):
    return {"title": title, "lcsc": {"number": lcsc},
            "dataStr": {"head": {"c_para": {"package": package}}}}


def test_treffer_wahl():
    hits = [_hit("SN74LV1T125DCKR", "C1", "SC-70-5_L2.1"), _hit("SN74LV1T125DBVR", "C2", "SOT-23-5_L2.9")]
    assert ez.pick_hit(hits, "SN74LV1T125") is None                     # mehrdeutig
    sc70 = lambda name: name.startswith("SC-70")
    assert ez.pick_hit(hits, "SN74LV1T125", sc70)["lcsc"]["number"] == "C1"
    assert ez.pick_hit([_hit("BZM55B5V1", "C3", "MELF")], "BZM55B5V1-TR")["lcsc"]["number"] == "C3"
    assert ez.pick_hit(hits, "SN74LV1T125DBVR")["lcsc"]["number"] == "C2"   # exakt


def test_easyeda_pins_und_pads():
    res = {"title": "S4X8BSRP", "lcsc": {"number": "C207241"},
           "dataStr": {"head": {"c_para": {"Supplier Part": "C207241"}}, "shape": [
               "P~show~0~1~390~290~180~gge5~0^^390~290^^M 390 290 h 10~#880000^^1~403.7~294~0~G~start^^1~399.5~289~0~1~end",
               "P~show~0~2~390~300~180~gge6~0^^390~300^^M 390 300 h 10~#880000^^0~403.7~304~0~2~start^^1~399.5~299~0~2~end"]},
           "packageDetail": {"title": "SOT-89-3", "dataStr": {"head": {"x": 100, "y": 200}, "shape": [
               "PAD~RECT~110~190~6.2~2.6~1~~1~0~pts~0"]}}}
    rec = ez.parse_component(res)
    assert rec["pins"] == {"1": "G", "2": ""}                          # Name = Nummer entfällt
    assert rec["pads"][0]["num"] == "1"
    assert rec["pads"][0]["pos"] == [pytest.approx(2.54), pytest.approx(2.54)]   # y nach oben


def test_ablage_in_der_bauteil_db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    cli.init_db()
    cli.set_pinout("X1", "easyeda", {"source_id": "C1", "package": "SOT-23", "pins": {"1": "B"},
                                     "pads": [{"num": "1", "pos": [0, 0]}]}, fetched="2026-12-18")
    cli.set_pinout("X2", "easyeda", None)
    (r,) = cli.get_pinouts("X1")
    assert r["status"] == "ok" and r["pins"] == {"1": "B"} and r["checksum"]
    assert cli.get_pinouts("X2")[0]["status"] == "not_found"
    assert cli.pinout_unreviewed(r)
    assert cli.mark_pinout_reviewed("X1", "easyeda", "2026-12-19")
    (r,) = cli.get_pinouts("X1")
    assert not cli.pinout_unreviewed(r) and r["reviewed"] == "2026-12-19"
    cli.set_pinout("X1", "easyeda", {"source_id": "C1", "package": "SOT-23", "pins": {"1": "E"},
                                     "pads": [{"num": "1", "pos": [0, 0]}]})
    (r,) = cli.get_pinouts("X1")                       # Vermerk bleibt, Stand geändert
    assert r["reviewed"] == "2026-12-19" and cli.pinout_unreviewed(r)
    assert not cli.mark_pinout_reviewed("X2", "easyeda")


def test_abruf_haelt_an_und_meldet_stand(tmp_path, monkeypatch):
    """Menü Bauteile ▸ Pinning online holen: Abbruch vor dem nächsten Teil, Stand je MPN."""
    import pinout_fetch as dlg
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "parts.db")
    cli.init_db()
    monkeypatch.setattr(ez, "_session", lambda: None)
    asked = []
    monkeypatch.setattr(ez, "fetch", lambda mpn, s, acc: asked.append(mpn) or (
        {"source_id": "C1", "package": "SOT-23", "pins": {"1": "B"}, "pads": []}
        if mpn == "A" else None))
    res = ez.fetch_many(["A", "B", "C"], log=lambda _t: None, pause=0,
                        stop=lambda: len(asked) >= 2)
    assert asked == ["A", "B"] and res["stopped"]
    assert res["ok"] == ["A"] and res["not_found"] == ["B"]
    assert dlg.buffer_state(cli.get_pinouts("A"), "easyeda") == (
        f"SOT-23, abgerufen {cli.get_pinouts('A')[0]['fetched']} · ungeprüft", True)
    assert dlg.buffer_state(cli.get_pinouts("B"), "easyeda")[0].startswith("nicht gefunden")
    assert dlg.buffer_state(cli.get_pinouts("C"), "easyeda") == ("—", False)
