"""
fb_divider.py - Rückkopplungsteiler am Spannungsregler (Ausgangsspannung einstellen).

Genutzt von `voltage_divider_check` (Typ A, Regler-FB): Der Regler hält seinen
Rückkopplungseingang FB auf der Referenzspannung V_FB. Der Teiler aus R_1 (Ausgang → FB)
und R_2 (FB → Masse) legt damit die Ausgangsspannung fest:
    V_out = V_FB · (1 + R_1/R_2)
(Literaturform der Hersteller-Datenblätter, z. B. TI „Setting the Output Voltage“).

Familie Spannungsteiler (`_divider.py`): Hauptrolle ist der obere Widerstand, Kennung
`fb_divider@<R_top>` — ein Doppel-Regler hat zwei FB-Teiler.
"""
import sympy as sp

from calcsheet import calc, ordered

from calctemplates import _divider

# Zulässige relative Abweichung der Ausgangsspannung vom Soll, wenn die Projektdatei nichts
# vorgibt (`power.v_tol_default`). Deckt Widerstandstoleranz und Referenzgenauigkeit ab.
V_TOLERANCE = 10.0


@calc("fb_divider", title="Rückkopplungsteiler am Spannungsregler", chapter=_divider.CHAPTER,
      mode=_divider.FEEDBACK[0], rank=_divider.FEEDBACK[1],
      roles={"R_top": "Widerstand Ausgang–FB", "R_bot": "Widerstand FB–Masse", "IC": "Regler"},
      main=_divider.MAIN, sources=["Hersteller-Datenblätter: Setting the Output Voltage"])
def fb_divider(s):
    s.text("Ein Regler hält seinen Rückkopplungseingang auf der Referenzspannung {V_FB}. "
           "Der Spannungsteiler aus {R_1} zwischen Ausgang und FB und {R_2} zwischen FB "
           "und Masse teilt die Ausgangsspannung {V_out} auf diese Referenz herunter; "
           "umgekehrt legt das Teilerverhältnis {V_out} fest. Der Strom in den FB-Eingang "
           "ist dabei vernachlässigt.")
    s.text("Die Ausgangsspannung wird gegen die Soll-Spannung {V_out,soll} der Versorgung "
           "geprüft. Die zulässige Abweichung {δV_pass} deckt Widerstandstoleranz und "
           "Genauigkeit der Referenz ab.")

    s.section("Eingaben")
    V_FB = s.given("V_FB", "V", "Referenzspannung am FB-Eingang", role="IC",
                   source="Datenblatt")
    R_1, R_2 = _divider.resistors(s, "Widerstand Ausgang–FB", "Widerstand FB–Masse")

    s.section("Ausgangsspannung")
    V_out = s.eq("V_out", V_FB * ordered(1, R_1 / R_2), "V",
                 "Ausgangsspannung (Referenz · Teilerverhältnis)")

    s.section("Prüfung gegen das Soll")
    V_soll = s.assume("V_out,soll", "V", "Soll-Spannung der Versorgung",
                      source="Design-Intent")
    tol = s.assume("δV_pass", "%", "Zulässige relative Abweichung", default=V_TOLERANCE)
    dV = s.eq("δV_out", (V_out - V_soll) / V_soll, "%",
              "Relative Abweichung vom Soll")
    s.check("Prüfung der Ausgangsspannung", sp.Abs(dV) <= tol, level="WARNUNG")
    s.check("Prüfung der Ausgangsspannung auf doppelte Abweichung", sp.Abs(dV) <= 2 * tol,
            level="FEHLER")

    _divider.cross_current(s, V_out, R_1, R_2)

    s.section("Dimensionierung")
    s.suggest(R_1, V_out, V_soll, label="Widerstand Ausgang–FB für V_out = V_out,soll")
