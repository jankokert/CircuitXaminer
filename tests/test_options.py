"""Verzeichnis der Compile-Schalter (app/options.py): Speichern, Laden, Auswahllisten."""
import paths  # noqa: F401  (Suchpfade)
import options


def test_auswahllisten_enthalten_den_standard():
    for o in options.OPTIONS:
        if o.choices:
            assert o.type is str and o.default in o.choices, o.key


def test_gespeichert_wird_nur_die_abweichung():
    opt = options.OPTIONS[0]
    other = not opt.default if opt.type is bool else opt.default
    assert options.deviations({opt.key: opt.default, "gibt.es.nicht": 1}) == {}
    if opt.type is bool:
        assert options.deviations({opt.key: other}) == {opt.key: other}


def test_laden_uebergeht_unbekanntes_und_falsche_auswahl(monkeypatch):
    opt = options.Option("t.mode", "Test", "options", "_TEST_MODE", str, "a", False,
                         "Test", "", ("a", "b"))
    monkeypatch.setitem(options.BY_KEY, opt.key, opt)
    monkeypatch.setattr(options, "_TEST_MODE", "a", raising=False)
    skipped = options.apply({opt.key: "c", "gibt.es.nicht": 1})
    assert sorted(skipped) == ["gibt.es.nicht", "t.mode"] and options._TEST_MODE == "a"
    assert options.apply({opt.key: "b"}) == [] and options._TEST_MODE == "b"


def test_verschiebemodus_des_plans_ist_verzeichnet():
    opt = options.BY_KEY["gui.assembly_pan_mode"]
    import ast
    import os
    src = open(os.path.join(paths.REPO, "app", "assembly_view.py"), encoding="utf-8").read()
    consts = {t.id: ast.literal_eval(n.value) for n in ast.parse(src).body
              if isinstance(n, ast.Assign) for t in n.targets
              if isinstance(t, ast.Name) and t.id in ("PAN_MODE", "PAN_MODES")}
    assert set(opt.choices) == set(consts["PAN_MODES"]) and opt.default == consts["PAN_MODE"]


def test_zahl_mit_komma_und_standard_keiner(monkeypatch):
    opt = options.Option("t.band", "Test", "options", "_TEST_BAND", float, None, False,
                         "Test", "")
    monkeypatch.setitem(options.BY_KEY, opt.key, opt)
    monkeypatch.setattr(options, "_TEST_BAND", None, raising=False)
    assert options.set(opt.key, "2,5") == 2.5
    assert options.set(opt.key, None) is None
