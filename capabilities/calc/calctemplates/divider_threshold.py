"""
divider_threshold.py - Spannungsteiler, Modus „Schwelle“: bei welcher Eingangsspannung
schaltet ein Schwell-Eingang (EN/UVLO, Komparator, Supervisor)?

Der Teiler aus R_1 (Eingang → Pin) und R_2 (Pin → Masse) legt die Eingangsspannung fest,
bei der die Pin-Spannung die Schaltschwelle erreicht. Allgemeine Form mit den beiden
Strömen, die viele Enable-Pins liefern (TI-Datenblätter „Enable and Adjusting
Undervoltage Lockout“):
    V_in,on  = V_th,rise · (1 + R_1/R_2) − I_pu · R_1
    V_in,off = V_th,fall · (1 + R_1/R_2) − (I_pu + I_hys) · R_1
I_pu = Strom, den der Pin dauernd liefert (Pull-up), I_hys = zusätzlicher Hysteresestrom
oberhalb der Schwelle. Ein Komparator ohne Pin-Ströme hat I_pu = I_hys = 0; eine Schwelle
ohne Hysterese V_th,fall = V_th,rise. Familie Spannungsteiler (`_divider.py`): Kennung
`divider_threshold@<R_top>`.
"""
import sympy as sp

from calcsheet import calc, ordered

from calctemplates import _divider

# Zulässige relative Abweichung der Schaltspannungen vom Soll — wie in der Familie.
V_TOLERANCE = 10.0


@calc("divider_threshold", title="Spannungsteiler an einer Schaltschwelle",
      chapter=_divider.CHAPTER, mode=_divider.THRESHOLD[0], rank=_divider.THRESHOLD[1],
      roles={"R_top": "Widerstand Eingang–Pin", "R_bot": "Widerstand Pin–Masse",
             "IC": "Schwell-Eingang"},
      main=_divider.MAIN,
      sources=["Hersteller-Datenblätter: Enable and Adjusting Undervoltage Lockout"])
def divider_threshold(s):
    s.text("Der Spannungsteiler aus {R_1} zwischen Eingang und Pin und {R_2} zwischen Pin und "
           "Masse legt fest, bei welcher Eingangsspannung die Pin-Spannung die Schaltschwelle "
           "erreicht. Steigend schaltet der Eingang bei {V_th,rise} ein, fallend bei "
           "{V_th,fall} aus; der Abstand der beiden ist die Hysterese.")
    s.text("Viele Enable-Pins liefern dauernd den Strom {I_pu} und oberhalb der Schwelle "
           "zusätzlich den Hysteresestrom {I_hys}. Beide fließen über {R_2} nach Masse, "
           "heben die Pin-Spannung an und senken damit die Schaltspannungen um den "
           "Spannungsabfall an {R_1}. Ohne Pin-Ströme sind beide null.")
    s.text("Die Einschaltspannung {V_in,on} und die Ausschaltspannung {V_in,off} werden gegen "
           "ihr Soll geprüft. Zur Dimensionierung folgt {R_1} aus beiden Sollwerten zugleich, "
           "{R_2} danach aus der Ausschaltspannung.")

    s.section("Eingaben")
    V_r = s.given("V_th,rise", "V", "Schaltschwelle steigend", role="IC", source="Datenblatt")
    V_f = s.given("V_th,fall", "V", "Schaltschwelle fallend", role="IC", source="Datenblatt")
    I_pu = s.given("I_pu", "µA", "Dauerstrom aus dem Pin (Pull-up)", role="IC",
                   source="Datenblatt")
    I_hys = s.given("I_hys", "µA", "Hysteresestrom oberhalb der Schwelle", role="IC",
                    source="Datenblatt")
    R_1, R_2 = _divider.resistors(s, "Widerstand Eingang–Pin", "Widerstand Pin–Masse")

    s.section("Schaltspannungen")
    V_on = s.eq("V_in,on", ordered(V_r * ordered(1, R_1 / R_2), -I_pu * R_1), "V",
                "Einschaltspannung (Schwelle · Teilerverhältnis − Abfall durch den Pin-Strom)")
    V_off = s.eq("V_in,off", ordered(V_f * ordered(1, R_1 / R_2), -(I_pu + I_hys) * R_1), "V",
                 "Ausschaltspannung (Schwelle · Teilerverhältnis − Abfall durch die Pin-Ströme)")
    s.eq("ΔV_in", V_on - V_off, "V", "Hysterese der Eingangsspannung")

    s.section("Prüfung gegen das Soll")
    V_on_s = s.assume("V_in,on,soll", "V", "Soll-Einschaltspannung", source="Design-Intent")
    V_off_s = s.assume("V_in,off,soll", "V", "Soll-Ausschaltspannung", source="Design-Intent")
    tol = s.assume("δV_pass", "%", "Zulässige relative Abweichung", default=V_TOLERANCE)
    d_on = s.eq("δV_in,on", (V_on - V_on_s) / V_on_s, "%", "Relative Abweichung der Einschaltspannung")
    d_off = s.eq("δV_in,off", (V_off - V_off_s) / V_off_s, "%",
                 "Relative Abweichung der Ausschaltspannung")
    s.check("Prüfung der Einschaltspannung", sp.Abs(d_on) <= tol, level="WARNUNG")
    s.check("Prüfung der Ausschaltspannung", sp.Abs(d_off) <= tol, level="WARNUNG")

    V_in = s.assume("V_in", "V", "Eingangsspannung im Betrieb", source="Design-Intent")
    _divider.cross_current(s, V_in, R_1, R_2)

    s.section("Dimensionierung")
    # R_1 aus beiden Sollwerten (R_2 eliminiert), R_2 aus der Ausschaltspannung bei gewähltem
    # R_1 — Literaturform der TI-Datenblätter (Gl. „R_UVLO1“, „R_UVLO2“).
    R_1_req = ((V_on_s * V_f / V_r - V_off_s)
               / ordered((I_pu * (1 - V_f / V_r)), I_hys))
    R_2_req = R_1 * V_f / ordered(V_off_s - V_f, (I_pu + I_hys) * R_1)
    s.suggest(R_1, R_1, R_1_req, label="Widerstand Eingang–Pin für beide Sollwerte")
    s.suggest(R_2, R_2, R_2_req, label="Widerstand Pin–Masse für V_in,off = V_in,off,soll")
