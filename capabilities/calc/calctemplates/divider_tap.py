"""
divider_tap.py - Spannungsteiler, Modus „Abgriff“: Spannung am Mittelabgriff.

Genutzt von `voltage_divider_check` (Typ B, Mess-/Monitor-Teiler mit bekannter
Eingangsspannung): Der Teiler aus R_1 (Eingang → Abgriff) und R_2 (Abgriff → Masse)
setzt die Eingangsspannung auf die Abgriffspannung herab (unbelasteter Teiler):
    V_mid = V_in · R_2/(R_1 + R_2)
Familie Spannungsteiler (`_divider.py`): Hauptrolle ist der obere Widerstand, Kennung
`divider_tap@<R_top>`.
"""
import sympy as sp

from calcsheet import calc, ordered

from calctemplates import _divider

# Zulässige relative Abweichung der Abgriffspannung vom Soll, wenn die Projektdatei nichts
# vorgibt (`power.v_tol_default`) — wie beim Rückkopplungsteiler.
V_TOLERANCE = 10.0


@calc("divider_tap", title="Spannungsteiler mit Abgriff", chapter=_divider.CHAPTER,
      mode=_divider.TAP[0], rank=_divider.TAP[1],
      roles={"R_top": "Widerstand Eingang–Abgriff", "R_bot": "Widerstand Abgriff–Masse",
             "IC": "Eingang am Abgriff"},
      main=_divider.MAIN, sources=["Tietze/Schenk, Halbleiter-Schaltungstechnik: Spannungsteiler"])
def divider_tap(s):
    s.text("Der Spannungsteiler aus {R_1} zwischen Eingang und Abgriff und {R_2} zwischen "
           "Abgriff und Masse setzt die Eingangsspannung {V_in} auf die Abgriffspannung "
           "{V_mid} herab. Der Strom in den Abgriff ist gegenüber dem Querstrom "
           "vernachlässigt (unbelasteter Teiler).")
    s.text("Die Abgriffspannung wird gegen ihr Soll {V_mid,soll} geprüft. Die zulässige "
           "Abweichung {δV_pass} deckt die Widerstandstoleranz ab.")

    s.section("Eingaben")
    V_in = s.assume("V_in", "V", "Eingangsspannung", source="Design-Intent")
    R_1, R_2 = _divider.resistors(s, "Widerstand Eingang–Abgriff", "Widerstand Abgriff–Masse")

    s.section("Abgriffspannung")
    V_mid = s.eq("V_mid", V_in * R_2 / ordered(R_1, R_2), "V",
                 "Abgriffspannung (Eingangsspannung · Teilerverhältnis)")

    s.section("Prüfung gegen das Soll")
    V_soll = s.assume("V_mid,soll", "V", "Soll-Spannung am Abgriff", source="Design-Intent")
    tol = s.assume("δV_pass", "%", "Zulässige relative Abweichung", default=V_TOLERANCE)
    dV = s.eq("δV_mid", (V_mid - V_soll) / V_soll, "%", "Relative Abweichung vom Soll")
    s.check("Prüfung der Abgriffspannung", sp.Abs(dV) <= tol, level="WARNUNG")

    _divider.cross_current(s, V_in, R_1, R_2)

    s.section("Dimensionierung")
    s.suggest(R_2, V_mid, V_soll, label="Widerstand Abgriff–Masse für V_mid = V_mid,soll")
