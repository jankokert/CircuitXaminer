"""report_md: schlanker Report — Abschnitte je Checker in Registry-Reihenfolge."""
import checker_registry
import report_md


def _f(checker, level, ref, msg, net=None):
    return {"checker": checker, "level": level, "confidence": "hoch", "main_ref": ref,
            "main_net": net, "msg": msg}


def test_abschnitte_folgen_der_registry():
    secs = checker_registry.report_sections()
    checkers = [c for c, _ in secs]
    assert len(checkers) == len(set(checkers))                    # jeder Checker einmal
    assert checkers.index("voltage_divider_check") < checkers.index("pin_circuit_check")
    assert dict(secs)["import"] == "Import-Befunde"               # erster Schritt gibt den Namen


def test_report_gruppiert_und_haengt_unbekannte_an():
    findings = [_f("pin_circuit_check", "HINWEIS", "U1", "b"),
                _f("pin_circuit_check", "FEHLER", "U2", "a", net="VDD"),
                _f("zzz_neu", "INFO", "R1", "c")]
    md = report_md.render_report("P", "x.edf", {"B1": {"components": []}}, 1, findings,
                                 [("pin_circuit_check", "Pin-Beschaltung")],
                                 {"FEHLER": 1, "HINWEIS": 1, "INFO": 1})
    assert "## Pin-Beschaltung (1 FEHLER, 1 HINWEIS)" in md
    assert md.index("**U2**") < md.index("**U1**")                # schlimmster Befund zuerst
    assert "_(Netz VDD)_ a" in md
    assert md.index("## Pin-Beschaltung") < md.index("## zzz_neu")
