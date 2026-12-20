"""potential_check: Domänen, die nur Steckerpins erreichen, brauchen keine Masse."""
import potential_check


def _model(domain_nets, nodes):
    return {"potentials": {"nets": {"GND": {"role": "ground", "symbol": True}},
                           "net_domain": {n.upper(): n for n in domain_nets},
                           "domains": [{"domain": n, "grounds": [], "grounds_without_symbol": [],
                                        "reference": n, "reference_origin": "stecker"}
                                       for n in domain_nets]},
            "components": [{"refdes": "X18.5", "kind": "CONN"}, {"refdes": "X18.6", "kind": "CONN"},
                           {"refdes": "R1", "kind": "R"}],
            "nets": [{"name": n, "nodes": [{"refdes": r} for r in refs]} for n, refs in nodes]}


def test_connector_only_domain_is_skipped():
    m = _model(["PF2", "Sig"], [("PF2", ["X18.5"]), ("Sig", ["X18.6", "R1"])])
    f = [x for x in potential_check.check(m)["findings"] if "Galvanische Domäne" in x["msg"]]
    assert [x["main_net"] for x in f] == ["Sig"]
