"""Checker-Liste (checker_registry.py) und Projekt-Kontext (project_context.py)."""
import checker_registry as reg
from checker_registry import Step
from project_context import ProjectContext


def _ctx(instances=None, factsheets=None, model=None, refdes_sheet=None):
    fsd = factsheets or {}
    return ProjectContext(
        proj_dir=".", project="P", manifest={"instances": instances or {}}, conv=None,
        ex_spec={}, exbom=None, schematic_path=None, csv_path=None, pin_maps=[],
        sheets={"B1": {}}, refdes_sheet=refdes_sheet or {}, model=model, g2=None, gate={},
        factsheet_dir="", repo=".", model_path=None,
        load_factsheet=lambda p: fsd[p.split("\\")[-1].split("/")[-1]])


def test_run_phase_fehler_nie_fatal(monkeypatch):
    def kaputt(ctx):
        raise ValueError("defekt")
    monkeypatch.setattr(reg, "STEPS", [
        Step("A", kaputt, "a"),
        Step("B", lambda ctx: [{"level": "INFO", "msg": "b"}], "b"),
    ])
    ctx = _ctx()
    reg.run_phase(ctx, "checks")
    assert [f["checker"] for f in ctx.findings] == ["b"]          # B läuft trotzdem
    assert ctx.gate["run_warnings"] == ["A fehlgeschlagen: ValueError: defekt"]


def test_run_phase_needs_und_phase(monkeypatch):
    seen = []
    monkeypatch.setattr(reg, "STEPS", [
        Step("ohne Modell", lambda ctx: seen.append("m"), needs=("model",)),
        Step("Daten fehlen", lambda ctx: seen.append("d"), needs=("dividers",)),
        Step("andere Phase", lambda ctx: seen.append("x"), phase="analysis"),
        Step("schreibt", lambda ctx: ctx.data.update(dividers={}) or seen.append("w")),
        Step("liest", lambda ctx: seen.append("r"), needs=("dividers",)),
    ])
    reg.run_phase(_ctx(), "checks")
    assert seen == ["w", "r"]                                      # Reihenfolge = Abhängigkeit


def test_instances_with(tmp_path):
    for n in ("a.yaml", "b.yaml"):
        (tmp_path / n).write_text("x")
    ctx = _ctx(instances={"U1": {"factsheet": "a.yaml", "modes": {"PHY": {"choice": "RMII"}}},
                          "U2": {"factsheet": "b.yaml"},
                          "U3": {"factsheet": "fehlt.yaml"}, "U4": {}},
               factsheets={"a.yaml": {"mode_straps": [1]}, "b.yaml": {"analog_config": [1]}},
               refdes_sheet={"U1": "B1"})
    ctx.factsheet_dir = str(tmp_path)
    assert [ic for ic, *_ in ctx.instances_with("mode_straps", "value_straps")] == ["U1"]
    assert [ic for ic, *_ in ctx.instances_with("analog_config")] == []          # U2 ohne Blatt
    assert [ic for ic, *_ in ctx.instances_with("analog_config", need_sheet=False)] == ["U2"]
    assert ctx.factsheet("U3") is None and ctx.factsheet("U4") is None
    assert ctx.modes("U1") == {"PHY": "RMII"}
    assert ctx.net_scope("U1") == {}                               # ohne Modell: Blatt


def test_jeder_checker_hat_genau_einen_anzeigenamen():
    """TITLES ist die eine Namensliste (Report, Nachweis, Navigator): jeder Checker der
    Prüfschritte steht darin, und es steht nichts darin, was kein Schritt meldet."""
    order = reg.checker_order()
    assert set(order) == set(reg.TITLES)
    assert reg.title("unbekannt_check") == "unbekannt_check"


def test_plugin_schritte_neben_ihrem_anker():
    """Plugin-Schritte stehen vor/hinter ihrem Kern-Schritt; ohne bekannten Anker am Ende."""
    core = [Step("A", None), Step("B", None), Step("C", None)]
    extra = [Step("x1", None, before="B"), Step("x2", None, before="B"),
             Step("y", None, after="C"), Step("z", None, after="fehlt")]
    assert [s.name for s in reg._place(core, extra)] == ["A", "x1", "x2", "B", "C", "y", "z"]


def test_only_if_schraenkt_ein(monkeypatch):
    seen = []
    monkeypatch.setattr(reg, "STEPS", [
        Step("nie", lambda ctx: seen.append("nie"), only_if=lambda ctx: False),
        Step("immer", lambda ctx: seen.append("immer"))])
    reg.run_phase(_ctx(), "checks")
    assert seen == ["immer"]
