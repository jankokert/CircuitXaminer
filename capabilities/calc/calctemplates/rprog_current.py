"""
rprog_current.py - Strom über einen Programmierwiderstand (Referenz + Stromspiegel).

Lineare Ladeschaltungen, LED-Treiber und Stromquellen stellen ihren Ausgangsstrom oft über
einen Widerstand R_PROG vom PROG-, ISET- bzw. RSET-Pin nach Masse ein. Der Baustein hält
am Pin eine interne Referenzspannung V_PROG; der Strom durch den Widerstand wird mit einem
festen Verhältnis k_I auf den Ausgang gespiegelt:
    I_PROG = V_PROG / R_PROG,   I_OUT = k_I · I_PROG
Das Stromverhältnis nennen die Datenblätter selten ausdrücklich, wohl aber einen
Bezugspunkt (R_PROG,ref → I_OUT,ref, Tabelle oder Beispiel). Daraus folgt
    k_I = I_OUT,ref · R_PROG,ref / V_PROG.
Alle Eingaben sind so Werte, die wörtlich im Datenblatt stehen; sie kommen aus dem
Factsheet (Abschnitt `analog_config:`), gebunden von `analog_config_check`.
"""
import sympy as sp

from calcsheet import calc

# Zulässige relative Abweichung des Stroms vom Soll (Widerstandstoleranz und Streuung
# von Referenz und Stromverhältnis).
I_TOLERANCE = 10.0


@calc("rprog_current", title="Strom über Programmierwiderstand", chapter="Versorgung",
      roles={"IC": "Baustein", "R_PROG": "Programmierwiderstand"},
      main="IC", result="I_OUT", sources=["Hersteller-Datenblätter: Programming Charge Current, Setting LED Current"])
def rprog_current(s):
    s.text("Der Baustein hält am Programmier-Pin die Referenzspannung {V_PROG}. Der "
           "Widerstand {R_PROG} nach Masse bestimmt damit den Strom {I_PROG} aus dem Pin, "
           "ein Stromspiegel überträgt ihn mit dem Verhältnis {k_I} auf den Ausgang.")
    s.text("Das Stromverhältnis folgt aus dem Bezugspunkt des Datenblatts: der Widerstand "
           "{R_PROG,ref} stellt den Strom {I_OUT,ref} ein.")
    s.text("Geprüft wird gegen den zulässigen Strombereich {I_OUT,min} … {I_OUT,max} des "
           "Datenblatts und gegen den Soll-Strom {I_OUT,soll} mit der zulässigen "
           "Abweichung {δI_pass}.")

    s.section("Eingaben")
    V = s.given("V_PROG", "V", "Referenzspannung am Programmier-Pin", role="IC",
                source="Datenblatt")
    R_ref = s.given("R_PROG,ref", "kΩ", "Programmierwiderstand im Bezugspunkt", role="IC",
                    source="Datenblatt")
    I_ref = s.given("I_OUT,ref", "mA", "Ausgangsstrom im Bezugspunkt", role="IC",
                    source="Datenblatt")
    R = s.part("R_PROG", "kΩ", "Programmierwiderstand", role="R_PROG", series="E96")

    s.section("Stromverhältnis")
    k = s.eq("k_I", I_ref * R_ref / V, "",
             "Stromverhältnis (Strom · Widerstand im Bezugspunkt / Referenzspannung)")

    s.section("Ausgangsstrom")
    I_P = s.eq("I_PROG", V / R, "µA", "Strom aus dem Programmier-Pin (Referenz / Widerstand)")
    I = s.eq("I_OUT", k * I_P, "mA", "Ausgangsstrom (Stromverhältnis · Pinstrom)")
    i_min = s.given("I_OUT,min", "mA", "Kleinster zulässiger Strom", role="IC",
                    source="Datenblatt", optional=True)
    i_max = s.given("I_OUT,max", "mA", "Größter zulässiger Strom", role="IC",
                    source="Datenblatt", optional=True)
    s.check("Prüfung des Stroms gegen den Datenblatt-Bereich",
            sp.And(I >= i_min, I <= i_max), level="FEHLER")

    s.section("Prüfung gegen das Soll")
    i_soll = s.assume("I_OUT,soll", "mA", "Soll-Strom", source="Design-Intent")
    tol = s.assume("δI_pass", "%", "Zulässige relative Abweichung", default=I_TOLERANCE)
    di = s.eq("δI_OUT", (I - i_soll) / i_soll, "%", "Relative Abweichung vom Soll")
    s.check("Prüfung des Stroms gegen das Soll", sp.Abs(di) <= tol, level="WARNUNG")

    s.section("Dimensionierung")
    s.suggest(R, I, i_soll, label="Programmierwiderstand für I_OUT = I_OUT,soll")
