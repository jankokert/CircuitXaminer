"""monitor_threshold_check: MON-Beschaltung gegen die Werkseinstellung (`factory_configs:`)."""
import monitor_threshold_check as mtc

FS = {"factory_configs": {
    "option": "code", "mode": "CONFIG_SOURCE", "when": "FACTORY_DEFAULT",
    "sets": {"001": {"requires": {"channels": "6"}, "channels_enabled_assumed": True,
                     "monitors": {"MON2": {"uv": 3.0, "ov": 3.6, "outputs": ["NIRQ"]},
                                  "MON5": {"uv": 0.9, "ov": 1.1, "outputs": ["NIRQ"]},
                                  "MON7": {"uv": 2.72, "ov": 3.6, "outputs": ["NIRQ", "NRST"]}}}}}}

LEVELS = {"3V3": {"v_nom": 3.3, "origin": "test"}, "3V0": {"v_nom": 3.0, "origin": "test"}}


def _l1(mon2="3V3", mon5="SV_MON5", mon7="3V3"):
    pins = [("1", "MON2", mon2), ("2", "MON5", mon5), ("3", "MON7", mon7)]
    comps = [{"refdes": "N1", "kind": "IC",
              "pins": [{"pin": p, "pin_name": n} for p, n, _ in pins]},
             {"refdes": "R1", "kind": "R"}, {"refdes": "R2", "kind": "R"}]
    nets = {}
    for p, n, net in pins:
        if net:
            nets.setdefault(net, []).append({"refdes": "N1", "pin": p, "pin_name": n})
    nets.setdefault("SV_MON5", []).extend([{"refdes": "R1", "pin": "1"}, {"refdes": "R2", "pin": "2"}])
    nets.setdefault("3V0", []).append({"refdes": "R1", "pin": "2"})
    nets.setdefault("3V3", []).append({"refdes": "C1", "pin": "1"})
    return {"components": comps, "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}


def _det(rtop, rbot=10e3):
    return [{"ic": "N1", "mid": "SV_MON5", "top": "3V0", "ratio": rbot / (rtop + rbot),
             "rtop": rtop, "rbot": rbot, "refs": ["R1", "R2"]}]


def _run(l1, det, code="001", choice="FACTORY_DEFAULT", channels="6"):
    res = mtc.check(FS, l1, "N1", {"code": code, "channels": channels},
                    {"CONFIG_SOURCE": choice} if choice else {}, detections=det, levels=LEVELS)
    return {(f["tag"], f["level"]) for f in res}


def test_passender_teiler_wird_bestaetigt():
    assert _run(_l1(), _det(20e3)) == {("MON2", "OK"), ("MON5", "OK"), ("MON7", "OK")}


def test_teiler_ausserhalb_des_fensters():
    assert ("MON5", "FEHLER") in _run(_l1(), _det(100e3))


def test_offener_nrst_kanal_ist_fehler():
    got = _run(_l1(mon2=None, mon7=None), _det(20e3))
    assert ("MON7", "FEHLER") in got and ("MON2", "HINWEIS") in got


def test_kundenspezifischer_code():
    assert _run(_l1(), _det(20e3), code="123") == {("code", "WARNUNG")}


def test_falsche_kanalzahl():
    assert _run(_l1(), _det(20e3), channels="4") == {("code", "WARNUNG")}


def test_i2c_konfiguration_nicht_pruefbar():
    assert _run(_l1(), _det(100e3), choice="I2C") == {("CONFIG_SOURCE", "INFO")}


def test_ohne_intent_nur_zusammenfassung():
    assert _run(_l1(), _det(100e3), choice=None) == {("CONFIG_SOURCE", "WARNUNG")}
