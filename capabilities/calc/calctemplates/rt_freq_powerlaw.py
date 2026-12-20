"""
rt_freq_powerlaw.py - Schaltfrequenz über einen Timing-Widerstand (Potenzgesetz).

Viele DC/DC-Regler setzen ihre Schaltfrequenz f_SW über einen Widerstand R_T vom RT-Pin
nach Masse. Das Datenblatt gibt dafür eine empirische Näherung in Zahlenwertform an,
z. B. R_T(kΩ) = A / f_SW(kHz)^b. Größengerecht geschrieben, mit der Bezugsfrequenz f_0
der Zahlenwertform (dort 1 kHz) und A als Widerstand:
    R_T = A · (f_0/f_SW)^b   ⇔   f_SW = f_0 · (A/R_T)^(1/b)
A, b, f_0 und der zulässige Frequenzbereich sind gerätespezifisch und kommen aus dem
Factsheet (Abschnitt `analog_config:`); gebunden wird die Vorlage von `analog_config_check`.
"""
import sympy as sp

from calcsheet import calc

# Zulässige relative Abweichung der Schaltfrequenz vom Soll (Widerstandstoleranz und
# Streuung der Näherung).
F_TOLERANCE = 10.0


@calc("rt_freq_powerlaw", title="Schaltfrequenz über Timing-Widerstand", chapter="Versorgung",
      roles={"IC": "Regler", "R_T": "Timing-Widerstand"},
      main="IC", sources=["Hersteller-Datenblätter: Setting the Switching Frequency"])
def rt_freq_powerlaw(s):
    s.text("Der Widerstand {R_T} vom RT-Pin nach Masse stellt die Schaltfrequenz {f_SW} des "
           "Reglers ein. Das Datenblatt beschreibt den Zusammenhang mit einem Potenzgesetz "
           "in Zahlenwertform; größengerecht ist R_T = A · (f_0/f_SW)^b mit dem "
           "Koeffizienten {A}, dem Exponenten {b} und der Bezugsfrequenz {f_0}.")
    s.text("Geprüft wird gegen den zulässigen Frequenzbereich {f_SW,min} … {f_SW,max} des "
           "Datenblatts und gegen die Soll-Frequenz {f_SW,soll} mit der zulässigen "
           "Abweichung {δf_pass}.")

    s.section("Eingaben")
    A = s.given("A", "kΩ", "Koeffizient der Näherung", role="IC", source="Datenblatt")
    b = s.given("b", "", "Exponent der Näherung", role="IC", source="Datenblatt")
    f_0 = s.given("f_0", "kHz", "Bezugsfrequenz der Zahlenwertform", role="IC",
                  source="Datenblatt")
    R_T = s.part("R_T", "kΩ", "Timing-Widerstand", role="R_T", series="E96")

    s.section("Schaltfrequenz")
    f_SW = s.eq("f_SW", f_0 * (A / R_T) ** (1 / b), "kHz",
                "Schaltfrequenz (Bezugsfrequenz · Potenzgesetz)")
    f_min = s.given("f_SW,min", "kHz", "Kleinste zulässige Schaltfrequenz", role="IC",
                    source="Datenblatt", optional=True)
    f_max = s.given("f_SW,max", "kHz", "Größte zulässige Schaltfrequenz", role="IC",
                    source="Datenblatt", optional=True)
    s.check("Prüfung der Schaltfrequenz gegen den Datenblatt-Bereich",
            sp.And(f_SW >= f_min, f_SW <= f_max), level="FEHLER")

    s.section("Prüfung gegen das Soll")
    f_soll = s.assume("f_SW,soll", "kHz", "Soll-Schaltfrequenz", source="Design-Intent")
    tol = s.assume("δf_pass", "%", "Zulässige relative Abweichung", default=F_TOLERANCE)
    df = s.eq("δf_SW", (f_SW - f_soll) / f_soll, "%", "Relative Abweichung vom Soll")
    s.check("Prüfung der Schaltfrequenz gegen das Soll", sp.Abs(df) <= tol, level="WARNUNG")

    s.section("Dimensionierung")
    s.suggest(R_T, f_SW, f_soll, label="Timing-Widerstand für f_SW = f_SW,soll")
