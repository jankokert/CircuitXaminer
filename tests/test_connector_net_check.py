"""connector_net_check: Stecker-Pins an automatisch vergebenen Netznamen."""
import re

import connector_net_check as cnc
from findings import OK


class _Conv:
    def __init__(self, rule=True):
        self._re = re.compile(r"^N0\d+$") if rule else None

    def has_auto_net_rule(self):
        return self._re is not None

    def is_auto_net(self, name):
        return bool(self._re and self._re.match(name or ""))


def _model(nets, comps=("X1.1", "X1.2", "X1.3"), potentials=None):
    return {"components": [{"refdes": r, "refdes_base": r.split(".")[0], "kind": "CONN"}
                           for r in comps]
            + [{"refdes": "R1", "refdes_base": "R1", "kind": "R"}],
            "nets": [{"name": n, "nodes": [{"refdes": r, "pin": "1"} for r in refs]}
                     for n, refs in nets],
            "potentials": potentials or {}}


def test_auto_net_reported_grouped_by_connector():
    m = _model([("SIG_A", ["X1.1", "R1"]), ("N00227", ["X1.2", "R1"]), ("N00228", ["X1.3", "R1"])])
    f = cnc.check(m, _Conv())["findings"]
    assert len(f) == 1 and f[0]["level"] == "HINWEIS"
    assert f[0]["refs"] == ["X1.2", "X1.3"] and "2 von 3" in f[0]["msg"]
    assert f[0]["main_pin"] == {"refdes": "X1.2", "pin": "1"}


def test_floating_pins_are_skipped_but_rails_count():
    m = _model([("SIG_A", ["X1.1", "R1"]),
                ("N00227", ["X1.2"]),                 # hängt in der Luft -> egal
                ("N00228", ["X1.3", "X1.1"])],         # nur derselbe Stecker -> egal
               )
    f = cnc.check(m, _Conv())["findings"]
    assert len(f) == 1 and f[0]["level"] == OK and f[0]["refs"] == ["X1.1"]
    m = _model([("N00229", ["X1.1"])], comps=("X1.1",),
               potentials={"nets": {"N00229": {"role": "ground"}}})
    assert cnc.check(m, _Conv())["findings"][0]["level"] == "HINWEIS"


def test_all_named_is_confirmed():
    m = _model([("A", ["X1.1", "R1"]), ("B", ["X1.2", "R1"]), ("C", ["X1.3", "R1"])])
    f = cnc.check(m, _Conv())["findings"]
    assert [x["level"] for x in f] == [OK] and f[0]["refs"] == ["X1.1", "X1.2", "X1.3"]


def test_without_rule_single_hint():
    m = _model([("N00227", ["X1.1", "R1"])])
    f = cnc.check(m, _Conv(rule=False))["findings"]
    assert len(f) == 1 and f[0]["tag"] == "NO_AUTONET_RULE"
