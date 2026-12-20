"""
test_calc.py - Rechen-Gerüst (capabilities/calc): Einheiten, DSL, Engine, Vorlagen.
"""
import pytest
import sympy as sp

import calcengine
import calcsheet
import calcunits
import eseries

pF = 1e-12


# ---------------------------------------------------------------- Einheiten
def test_parse_und_fmt():
    assert calcunits.parse("12", "pF") == pytest.approx(12 * pF)
    assert calcunits.parse("4,7 kΩ", "ohm") == pytest.approx(4700)
    assert calcunits.parse("12 pF", "nF") == pytest.approx(12 * pF)
    assert calcunits.parse("3 V", "pF") is None                 # falsche Dimension
    assert calcunits.parse("", "pF") is None
    assert calcunits.fmt(5.4 * pF, "pF") == "5,4 pF"
    assert calcunits.fmt(None, "pF") == "—"
    assert calcunits.fmt(-42.2345e-6, "ppm") == "-42,23 ppm"


def test_dimension_summe_unvertraeglich():
    a, b = sp.symbols("a b", real=True)
    dims = {a: calcunits.dimension("pF"), b: calcunits.dimension("V")}
    with pytest.raises(calcunits.DimensionError):
        calcunits.dim_of(a + b, dims)
    assert calcunits.dim_of(a * b, dims) == calcunits.dimension("C")   # F·V = As


# ---------------------------------------------------------------- DSL
def _spec(build, roles=None, main=None):
    return calcsheet.TemplateSpec("t", "T", "Test", roles or {}, main, [], build)


def test_vorlage_mit_falscher_einheit_scheitert_beim_bauen():
    def build(s):
        c = s.given("C", "pF", "C")
        u = s.given("U", "V", "U")
        s.eq("Q", c * u, "A", "Ladung")                  # As wäre richtig
    with pytest.raises(calcsheet.TemplateError, match="deklariert"):
        _spec(build).sheet


def test_doppelter_bezeichner_scheitert():
    def build(s):
        s.given("C_L,eff", "pF", "x")
        s.given("C_Leff", "pF", "y")
    with pytest.raises(calcsheet.TemplateError, match="doppelt"):
        _spec(build).sheet


def test_unbekannte_rolle_scheitert():
    with pytest.raises(calcsheet.TemplateError, match="Rolle"):
        _spec(lambda s: s.part("R", "ohm", "R", role="X")).sheet


def test_alle_vorlagen_bauen():
    """Jede registrierte Vorlage besteht Einheiten- und Strukturprüfung."""
    tpls = calcsheet.templates()
    assert "xtal_load" in tpls
    for t in tpls.values():
        assert t.sheet.quantities


# ---------------------------------------------------------------- Quarz-Pilot
def _xtal(**over):
    vals = {"C_L": 4 * pF, "C_pin,in": 3 * pF, "C_pin,out": 3 * pF,
            "C_1": 6.8 * pF, "C_2": 6.8 * pF}
    vals.update(over)
    return calcengine.Instance(
        "xtal_load", refs={"Q": "Z5", "IC": "D1", "C_in": "C40", "C_out": "C41"},
        values=vals, sources={"C_L": "Z5 · Bauteil-DB"})


def test_xtal_effektive_last():
    res = _xtal().evaluate()                              # Pins 3 pF, PCB-Leitung 1 pF je Knoten
    assert res.value("C_stray") == pytest.approx(2.0 * pF)   # (3 + 3)/4 + 1/2
    assert res.value("C_L,eff") == pytest.approx(5.4 * pF)   # 6,8/2 + 2,0 = exakt wie je Knoten
    assert res.verdict == "WARNUNG"


def test_xtal_schluessel_symbol_refdes():
    inst = _xtal()
    res = inst.evaluate()
    assert inst.id == "xtal_load@Z5"
    assert res.quantities["C_L"].key == "C_L_Z5"
    assert res.quantities["C_1"].key == "C_1_C40"
    assert inst.refs_of("C_2") == ["C41"]
    assert res.quantities["C_L"].source == "Z5 · Bauteil-DB"


def test_xtal_freie_eingabe_kippt_urteil():
    inst = _xtal()
    res = inst.evaluate(inst.set_input({}, "C_1", 2.2 * pF))
    assert res.verdict == "OK"
    assert res.quantities["C_2"].value == pytest.approx(2.2 * pF)   # gekoppelt: übernommen
    assert res.quantities["C_1"].overridden
    assert res.quantities["C_1"].base == pytest.approx(6.8 * pF)
    with pytest.raises(KeyError):
        inst.evaluate({"C_L": 5 * pF})                   # gesperrt (Datenblatt)


def test_xtal_vorschlag_loest_rueckwaerts_und_rastet():
    res = _xtal().evaluate()
    sug = res.suggests[0]
    assert sug.value == pytest.approx(4 * pF)            # symmetrisch: 2·C_L − (Pin + PCB)
    assert sug.snapped == pytest.approx(3.9 * pF)        # E12
    assert sug.reached == pytest.approx(3.95 * pF)


def test_xtal_vorschlag_negativ_wenn_parasitaer_zu_gross():
    res = _xtal(**{"C_L": 2 * pF}).evaluate()
    sug = res.suggests[0]
    assert sug.snapped is None and sug.value < 0 and "negativ" in sug.note


def test_vorschlag_nennt_die_fehlende_eingabe():
    vals = {"C_pin,in": 3 * pF, "C_pin,out": 3 * pF, "C_1": 6.8 * pF, "C_2": 6.8 * pF}
    inst = calcengine.Instance("xtal_load", refs={"Q": "Z5", "IC": "D1"}, values=vals)
    sug = inst.evaluate().suggests[0]
    assert sug.value is None and sug.note.startswith("nicht lösbar: es fehlt ")
    assert "(C_L)" in sug.note and "oder" not in sug.note


def test_xtal_optionale_eingabe_fehlt():
    res = _xtal().evaluate()
    assert res.value("Δf/f") is None                     # C_0/C_m nicht bekannt
    res = _xtal(**{"C_0": 1.1 * pF, "C_m": 2e-15}).evaluate()
    assert res.value("Δf/f") < 0                          # mehr Last als C_L -> langsamer


def test_xtal_ohne_lastkapazitaet_nicht_pruefbar():
    inst = calcengine.Instance("xtal_load", values={"C_1": 6.8 * pF, "C_2": 6.8 * pF,
                                                    "C_pin,in": 3 * pF, "C_pin,out": 3 * pF})
    res = inst.evaluate()
    assert res.checks[0].passed is None and res.verdict is None
    assert inst.id == "xtal_load"                         # freier Rechner


# ---------------------------------------------------------------- E-Reihen
@pytest.mark.parametrize("v,series,want", [
    (49.4e3, "E96", 49.9e3), (11.2e-12, "E12", 12e-12), (4.4, "E24", 4.3),
    (0.0985, "E96", 0.0976)])
def test_nearest_e(v, series, want):
    assert eseries.nearest_e(v, series) == pytest.approx(want)


# ---------------------------------------------------------------- Darstellung
def test_seite_und_zustand():
    import calchtml
    inst = _xtal()
    res = inst.evaluate(inst.set_input({}, "C_1", 2.2 * pF))
    html = calchtml.page(inst, res)
    assert html.count('class="in"') == 5                  # C_1, C_2, ΔC_pass, C_PCB, C_stray
    assert "🔗" in html and 'data-on="1"' in html         # Kopplung + Formel-Fassungen
    assert "<math" in html and "Z5" in html
    st = calchtml.state(inst, res)
    assert st["q"]["C_1"]["changed"] and st["q"]["C_1"]["was"] == "geändert (Schaltplan/Standard: 6,8 pF)"
    assert st["q"]["C_2"]["joined"] and st["joints"] == {"C_12": True}
    assert st["any_changed"] and st["vcls"] in ("ok", "warn")
    assert "E12" in st["sugg"][0]["h"] and "C<sub>1,2</sub>" in st["sugg"][0]["h"]


def test_quelle_mit_fundstelle_wird_klickbar():
    """Liefert die Auflösung eine Fundstelle ({cite, at}), trägt die Herkunft sie als
    data-cite — ein Klick öffnet sie im internen Betrachter (calc_dock.open_source)."""
    import calchtml
    inst = _xtal()
    src = {"cite": "X_datasheet", "at": {"table": "59", "page": 167}}
    html = calchtml.page(inst, inst.evaluate(), resolve=lambda s: ("Tab. 59", "", None, src))
    assert 'class="src link"' in html and "data-cite=" in html and "X_datasheet" in html
    assert "data-cite=" not in calchtml.page(inst, inst.evaluate())   # ohne Bibliografie


def test_freier_rechner_alle_eingaben_frei():
    import calchtml
    inst = calcengine.Instance("xtal_load")
    assert inst.free
    assert calchtml.page(inst, inst.evaluate()).count('class="in"') == 10
    res = inst.evaluate({"C_L": 9 * pF})                  # given ist hier frei
    assert res.value("C_L") == pytest.approx(9 * pF)


def test_kopplung_sonderfall_ungleich():
    inst = _xtal()
    over = inst.set_input({}, "C_1", 3.3 * pF)
    over = inst.set_input(over, "C_2", 4.7 * pF)          # gekoppelte Eingabe bleibt änderbar
    res = inst.evaluate(over)
    assert res.value("C_1") == pytest.approx(3.3 * pF)
    assert res.value("C_2") == pytest.approx(4.7 * pF)
    assert inst.joint_equal(res) == {"C_1,2": False}
    over = inst.set_input(over, "C_1", 3.9 * pF)          # erneut C_1: C_2 übernimmt wieder
    assert inst.evaluate(over).value("C_2") == pytest.approx(3.9 * pF)
    assert inst.reset_input(over, "C_1") == {}            # Zurücksetzen nimmt C_2 mit


def test_kopplung_nur_an_vorherige_bauteil_eingabe():
    def build(s):
        a = s.assume("A", "pF", "A", default=1)
        s.part("B", "pF", "B", role="X", couple=a, joint="A,B")
    with pytest.raises(calcsheet.TemplateError, match="gekoppelt"):
        _spec(build, roles={"X": "x"}).sheet


def test_prosa_setzt_symbole():
    import calchtml
    out = calchtml.prose("Lastkapazität {C_L} < 5")
    assert "<math" in out and "&lt; 5" in out and "{" not in out



# ---------------------------------------------------------------- Fundstellen
DOCS = {
    "X_datasheet": {"title": "X Datenblatt", "publisher": "ST", "doc_id": "DS1", "rev": "5",
                    "date": "2025-05", "type": "datasheet", "name": "X-gibt-es-nicht",
                    "source": {"policy": "latest"}},
    "Q_datasheet": {"title": "Quarz Q", "publisher": "Abracon", "date": "2020-07-20",
                    "type": "datasheet", "role": "product", "applies_to": [{"mpn": "Q-107-T"}],
                    "params": {"load_capacitance": {"table": "Std", "page": 2,
                                                    "note": "max. 4,5 pF"}}},
}


def test_param_source_ueber_mpn():
    import bibliography
    src = bibliography.param_source("q-107-t", "load_capacitance", DOCS)
    assert src == {"cite": "Q_datasheet", "at": {"table": "Std", "page": 2}, "note": "max. 4,5 pF"}
    assert bibliography.param_source("q-107-t", "esr", DOCS) == {"cite": "Q_datasheet", "at": {}}
    assert bibliography.param_source("ANDERS", "esr", DOCS) is None


def test_calc_source_anzeige_tooltip():
    import bibliography
    label, tip, url, cite = bibliography.calc_source(
        {"text": "D1 · Factsheet LSE", "note": "C_IO, typisch",
         "sources": [{"cite": "X_datasheet", "at": {"table": "59", "page": 167}}]}, DOCS)
    assert label == "D1 · Factsheet LSE · Tab. 59 · S. 167"
    assert "DS1 · Rev. 5 · 2025-05" in tip and "Fundstelle: Tab. 59 · S. 167" in tip
    assert "X-gibt-es-nicht_Rev-5.pdf (nicht vorhanden)" in tip and "C_IO, typisch" in tip
    assert url is None                                     # Datei fehlt -> kein Link
    assert cite == {"cite": "X_datasheet", "at": {"table": "59", "page": 167}}  # Betrachter
    label, tip, url, cite = bibliography.calc_source(
        {"text": "Z5 · Bauteil-DB", "mpn": "Q-107-T", "param": "load_capacitance",
         "url": "https://example.com/q.pdf"}, DOCS)
    assert label == "Z5 · Bauteil-DB · Tab. Std · S. 2" and "max. 4,5 pF" in tip
    assert url == "https://example.com/q.pdf"              # Datei fehlt -> Hersteller-Link
    assert cite["cite"] == "Q_datasheet"
    assert bibliography.calc_source("Annahme", DOCS) == ("Annahme", "", None, None)


def test_eingabe_gleich_ausgangswert_ist_nicht_geaendert():
    inst = _xtal()
    assert inst.set_input({}, "ΔC_pass", 1 * pF) == {}              # = Standardwert 1 pF
    assert inst.set_input({}, "C_1", 6.8 * pF) == {}               # = Schaltplanwert
    res = inst.evaluate({"ΔC_pass": 1 * pF})                        # auch direkt übergeben
    assert not res.quantities["ΔC_pass"].overridden
    assert inst.set_input({"C_PCB": 2 * pF}, "ΔC_pass", 1 * pF) == {"C_PCB": 2 * pF}


def test_reihenschaltung_als_klammer_hoch_minus_eins():
    import calchtml
    a, b = sp.symbols("C_n1 C_n2", real=True)
    m = calchtml.mathml((1 / a + 1 / b) ** -1)
    assert m.count("<mfrac>") == 2 and "<msup>" in m and "&#8722;" in m  # (1/a + 1/b)^−1
    assert "<msup>" not in calchtml.mathml(1 / a)                          # einfacher Bruch bleibt


# ---------------------------------------------------------------- C_stray: berechnet oder direkt
def test_stray_direkt_eingegeben_ersetzt_rechnung():
    inst = _xtal()
    res = inst.evaluate({"C_stray": 3 * pF})
    assert res.value("C_L,eff") == pytest.approx(6.4 * pF)            # 3,4 + 3
    q = res.quantities["C_stray"]
    assert q.overridden and q.base == pytest.approx(2.0 * pF)         # berechnet wäre 2 pF
    assert res.suggests[0].value == pytest.approx(2 * (4 - 3) * pF)   # C = 2·(C_L − C_stray)
    import calchtml
    assert calchtml.state(inst, res)["q"]["C_stray"]["was"] == "geändert (berechnet: 2 pF)"


def test_stray_gleich_berechnet_ist_keine_aenderung():
    inst = _xtal()
    assert inst.set_input({}, "C_stray", 2.0 * pF) == {}


def test_stray_ohne_pinkapazitaet_nur_direkt():
    vals = {"C_L": 4 * pF, "C_1": 6.8 * pF, "C_2": 6.8 * pF}
    inst = calcengine.Instance("xtal_load", refs={"Q": "Z5"}, values=vals)
    res = inst.evaluate()
    assert res.value("C_stray") is None and res.verdict is None       # nicht prüfbar
    res = inst.evaluate({"C_stray": 2.5 * pF})
    assert res.value("C_L,eff") == pytest.approx(5.9 * pF) and res.verdict == "WARNUNG"


def test_ohne_lastkondensatoren_grenzwert():
    res = _xtal(**{"C_1": 0.0, "C_2": 0.0}).evaluate()
    assert res.value("C_L,eff") == pytest.approx(2.0 * pF)            # nur C_stray



def test_vorfaktor_halb_bleibt_struktur():
    import calchtml
    a, b, c = (sp.Symbol(n, real=True) for n in ("C_PCB", "C_pin,in", "C_pin,out"))
    e = calcsheet.half_of(sp.Add(a, calcsheet.mean_of(b, c), evaluate=False))
    assert sp.lambdify([a, b, c], e)(1, 5, 3) == pytest.approx(2.5)   # ½·(1 + 4)
    m = calchtml.mathml(e)
    assert m.startswith('<math') and "&#183;" in m and m.count("<mfrac>") == 2   # ½ · ( … /2 )


def test_summenreihenfolge_wie_vorlage():
    import calchtml
    import html as h
    import re
    sh = calcengine.Instance("xtal_load").spec.sheet
    q = sh.quantities["C_L,eff"]
    txt = " ".join(h.unescape(re.sub(r"<[^>]+>", " ",
                                     calchtml.formula(sh, sp.Eq(q.symbol, q.expr, evaluate=False)))).split())
    assert txt.index("C 1,2 2 + C stray") >= 0                  # gekoppelt: C_1,2/2 + C_stray
    assert "− 1 + C stray" in txt                               # einzeln: (…)^−1 + C_stray
    a, b = sp.symbols("a b", positive=True)
    assert "<msup>" not in calchtml.mathml(1 / (a + b))        # gewöhnlicher Kehrwert bleibt Bruch


def test_seite_abschnitte_einklappbar():
    """Jeder Abschnitt einklappbar; „Herleitung“ (Prosa) standardmäßig zu, Rest offen."""
    import re
    import calchtml
    inst = calcengine.Instance("xtal_load")
    html_ = calchtml.page(inst, inst.evaluate({}))
    secs = {k: cls for cls, k in re.findall(r'<div class="sec([^"]*)" data-k="([^"]+)"', html_)}
    assert "closed" in secs["Herleitung"]
    assert all("closed" not in v for k, v in secs.items() if k != "Herleitung")
    assert {"Eingaben", "Streukapazität", "Effektive Last"} <= set(secs)
    html_ = calchtml.page(inst, inst.evaluate({}), closed={"Herleitung": False, "Eingaben": True})
    assert 'class="sec" data-k="Herleitung"' in html_
    assert 'class="sec closed" data-k="Eingaben"' in html_
    assert 'type="checkbox"' not in html_                         # kein Herleitung-Schalter mehr
