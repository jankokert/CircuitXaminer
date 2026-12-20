"""netlevels: funktionale Spannungsebene — Startwert aus dem Netznamen, Weitergabe nur
über niveauerhaltende Bauteile."""
import netlevels


def _c(rd, kind, part="", v=None, **kw):
    return {"refdes": rd, "kind": kind, "part": part, "value_si": v, **kw}


def _n(name, *nodes):
    return {"name": name, "nodes": [{"refdes": r, "pin": p, "pin_name": pn} for r, p, pn in nodes]}


def _levels(comps, nets):
    levels, _ = netlevels.build({"components": comps, "nets": nets})
    return {k: v["v_nom"] for k, v in levels.items()}


def test_weitergabe_ueber_drossel_und_0r():
    lv = _levels([_c("U1", "IC"), _c("L1", "L", "FERRIT"), _c("R5", "R", "0R", 0.0)],
                 [_n("3V3", ("U1", "1", "VOUT"), ("L1", "1", "1")),
                  _n("VA", ("L1", "2", "2"), ("R5", "1", "1")),
                  _n("VB", ("R5", "2", "2"))])
    assert lv == {"3V3": 3.3, "VA": 3.3, "VB": 3.3}


def test_keine_weitergabe_ueber_widerstand_uebertrager_dnp():
    """R ≠ 0 (Teiler oder Pull-up? entscheidet der Strompfad), mehrpolige Drossel/
    Übertrager (getrennte Wicklungen) und nicht bestückte Bauteile reichen nichts weiter."""
    lv = _levels([_c("U1", "IC"), _c("R6", "R", "10K", 1e4), _c("T1", "L", "TRAFO"),
                  _c("R7", "R", "0R", 0.0, dnp=True)],
                 [_n("3V3", ("U1", "1", "VOUT"), ("R6", "1", "1"), ("T1", "1", "1"),
                     ("R7", "1", "1")),
                  _n("VC", ("R6", "2", "2")),
                  _n("VD", ("T1", "2", "2")), _n("VE", ("T1", "3", "3")),
                  _n("VF", ("R7", "2", "2"))])
    assert lv == {"3V3": 3.3}
