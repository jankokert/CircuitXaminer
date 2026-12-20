"""Kanäle (wiederholte Blätter) vs. Gatter: Identität, Zusammenfassen der Befunde,
Instanzen aus der Vorlage. Künstliche L1: Vorlage „Eingang“ zweimal (Kanal A/B) mit IC U7
und Diode D4, dazu ein mehrteiliges IC U6 (Gatter U6A/U6B) auf einem normalen Blatt."""
import channels
import checklib
import findings as fl


def _chan(label, idx):
    return {"block": f"U_IN{idx}{label}:Eingang",
            "channel": {"template": "Eingang", "label": label, "index": idx,
                        "block": f"U_IN{idx}{label}"},
            "components": [
                {"refdes": f"U7{label}", "refdes_base": f"U7{label}", "channel": label,
                 "refdes_tpl": "U7", "refdes_base_tpl": "U7", "part": "ISO_X"},
                {"refdes": f"D4{label}", "refdes_base": f"D4{label}", "channel": label,
                 "refdes_tpl": "D4", "refdes_base_tpl": "D4", "part": "DIODE"}],
            "nets": [{"name": f"SENSE{label}", "name_tpl": "SENSE",
                      "nodes": [{"refdes": f"U7{label}", "pin": "1", "pin_name": "IN"}]},
                     {"name": "GND", "nodes": [{"refdes": f"U7{label}", "pin": "2",
                                                "pin_name": "GND"}]}]}


SHEETS = {
    "U_IN1A:Eingang": _chan("A", 1),
    "U_IN2B:Eingang": _chan("B", 2),
    "Main": {"block": "Main", "components": [
        {"refdes": "U6A", "refdes_base": "U6", "gate": "A", "part": "RTC"},
        {"refdes": "U6B", "refdes_base": "U6", "gate": "B", "part": "RTC"}],
        "nets": [{"name": "3V3", "nodes": [{"refdes": "U6A", "pin": "1", "pin_name": "VCC"},
                                           {"refdes": "U6B", "pin": "9", "pin_name": "VBAT"}]}]},
}


def _f(msg, ref, nets=(), level="HINWEIS"):
    return fl.make_finding("x_check", level, msg, main_ref=ref, refs=[ref], nets=nets)


# ------------------------------------------------------------------ Identität
def test_gatter_sind_eine_einheit_kanaele_nicht():
    comps = [c for l1 in SHEETS.values() for c in l1["components"]]
    assert checklib.unit_parts(comps, "U6") == {"U6", "U6A", "U6B"}
    assert checklib.unit_parts(comps, "U7A") == {"U7A"}         # Kanal B bleibt draußen
    assert checklib.unit_parts(comps, "U7") == {"U7"}           # Vorlage ist kein Bauteil


def test_build_index_fasst_gatter_zusammen():
    *_, func_nets, _ = checklib.build_index(SHEETS["Main"], "U6")
    assert func_nets["VCC"] == {"3V3"} and func_nets["VBAT"] == {"3V3"}


def test_kanal_index():
    idx = channels.index(SHEETS)
    assert idx.labels == {"Eingang": ["A", "B"]}
    assert idx.ref["D4B"] == ("Eingang", "B", "D4")
    assert idx.net["SENSEA"] == ("Eingang", "A", "SENSE") and "GND" not in idx.net
    assert idx.unit["U7"] == ["U7A", "U7B"]
    assert not channels.index({"Main": SHEETS["Main"]})


# ------------------------------------------------------------------ Befunde
def test_gleicher_befund_in_allen_kanaelen_wird_einer():
    idx = channels.index(SHEETS)
    out = fl.fold_channels([
        _f("D4A liegt direkt am Pin", "D4A"),
        _f("U6 ohne Entkopplung", "U6"),
        _f("D4B liegt direkt am Pin", "D4B")], idx)
    assert len(out) == 2
    f = out[0]
    assert f["msg"] == "D4 liegt direkt am Pin (Blatt-Vorlage Eingang, Kanäle A, B)"
    assert f["template"] == {"sheet": "Eingang", "channels": ["A", "B"], "main_ref": "D4"}
    assert f["main_ref"] == "D4A" and f["refs"] == ["D4A", "D4B"]   # Sprung: erster Kanal
    assert out[1]["msg"] == "U6 ohne Entkopplung"


def test_kanal_netze_werden_zur_vorlage():
    idx = channels.index(SHEETS)
    out = fl.fold_channels([_f("SENSEA offen an U7A", "U7A", nets=["SENSEA", "GND"]),
                            _f("SENSEB offen an U7B", "U7B", nets=["SENSEB", "GND"])], idx)
    assert [f["msg"] for f in out] == [
        "SENSE offen an U7 (Blatt-Vorlage Eingang, Kanäle A, B)"]
    assert out[0]["nets"] == ["SENSEA", "GND", "SENSEB"]


def test_befund_nur_in_einem_kanal_bleibt():
    idx = channels.index(SHEETS)
    fs = [_f("D4A liegt direkt am Pin", "D4A"), _f("U7B ohne Last", "U7B")]
    assert fl.fold_channels(fs, idx) == fs


def test_unterschiedliche_stufe_wird_nicht_zusammengefasst():
    idx = channels.index(SHEETS)
    fs = [_f("D4A x", "D4A"), _f("D4B x", "D4B", level="WARNUNG")]
    assert fl.fold_channels(fs, idx) == fs


def test_befund_ueber_zwei_kanaele_bleibt():
    idx = channels.index(SHEETS)
    f = fl.make_finding("x_check", "HINWEIS", "U7A an U7B", refs=["U7A", "U7B"])
    assert fl.fold_channels([f], idx) == [f]


def test_ohne_kanaele_unveraendert():
    fs = [_f("D4A x", "D4A")]
    assert fl.fold_channels(fs, channels.index({"Main": SHEETS["Main"]})) == fs


# ------------------------------------------------------------------ Instanzen
def test_instanz_der_vorlage_gilt_fuer_jeden_kanal():
    inst = channels.expand_instances({"U7": {"factsheet": "iso.yaml"}, "U6": {}}, SHEETS)
    assert inst == {"U7A": {"factsheet": "iso.yaml"}, "U7B": {"factsheet": "iso.yaml"},
                    "U6": {}}


def test_eingetragener_kanal_geht_vor():
    inst = channels.expand_instances({"U7": {"factsheet": "a.yaml"},
                                      "U7B": {"factsheet": "b.yaml"}}, SHEETS)
    assert inst == {"U7A": {"factsheet": "a.yaml"}, "U7B": {"factsheet": "b.yaml"}}


def test_neue_instanz_unter_vorlagen_refdes(monkeypatch):
    import check_project
    import project_probe
    monkeypatch.setattr(project_probe, "factsheet_index", lambda _d: [])
    monkeypatch.setattr(project_probe, "match_part",
                        lambda part, _mpn, _ix: [{"file": "iso.yaml", "part_number": "ISO_X"}]
                        if part in ("ISO_X", "RTC") else None)
    new = check_project.find_new_instances(SHEETS, {"instances": {}})
    assert [n["refdes"] for n in new] == ["U6", "U7"]           # nie U7A/U7B, nie U6A
    have = check_project.find_new_instances(SHEETS, {"instances": {"U7B": {}}})
    assert [n["refdes"] for n in have] == ["U6"]                # Kanal schon eingetragen
