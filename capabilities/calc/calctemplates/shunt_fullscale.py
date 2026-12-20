"""
shunt_fullscale.py - Messbereich eines Strommess-Bausteins mit Shunt.

Strom- und Leistungsmonitore messen die Spannung über einem Shunt-Widerstand R_SH, der
zwischen ihren beiden Messeingängen liegt. Der Eingang hat einen festen Vollausschlag
U_SH,FS; damit setzt R_SH den größten messbaren Strom. Größengerecht:
    I_max = U_SH,FS / R_SH   ⇔   R_SH = U_SH,FS / I_max
Im Shunt wird bei diesem Strom P_SH = I_max² · R_SH umgesetzt. U_SH,FS kommt aus dem
Factsheet (Abschnitt `analog_config:`); gebunden wird die Vorlage von `analog_config_check`.
"""
import sympy as sp

from calcsheet import calc


@calc("shunt_fullscale", title="Messbereich über Shunt-Widerstand", chapter="Messung",
      roles={"IC": "Baustein", "R_SH": "Shunt-Widerstand"},
      main="IC", sources=["Hersteller-Datenblätter: Shunt Voltage Input Range"])
def shunt_fullscale(s):
    s.text("Der Shunt-Widerstand {R_SH} liegt zwischen den beiden Messeingängen des "
           "Bausteins. Der Eingang misst die Spannung über dem Shunt bis zum Vollausschlag "
           "{U_SH,FS}; der größte messbare Strom ist damit {I_max} = U_SH,FS / R_SH.")
    s.text("Geprüft wird, ob der größte zu messende Strom {I_soll} im Messbereich liegt. "
           "Die Verlustleistung {P_SH} des Shunts bei Vollausschlag ist mit seiner "
           "Nennleistung zu vergleichen.")

    s.section("Eingaben")
    u_fs = s.given("U_SH,FS", "mV", "Vollausschlag der Shunt-Spannung", role="IC",
                   source="Datenblatt")
    R = s.part("R_SH", "mΩ", "Shunt-Widerstand", role="R_SH", series="E24")

    s.section("Messbereich")
    I = s.eq("I_max", u_fs / R, "mA", "Größter messbarer Strom (Vollausschlag / Shunt)")
    s.eq("P_SH", I ** 2 * R, "mW", "Verlustleistung im Shunt bei Vollausschlag")

    s.section("Prüfung gegen das Soll")
    i_soll = s.assume("I_soll", "mA", "Größter zu messender Strom", source="Design-Intent")
    s.check("Prüfung des Messbereichs gegen den größten zu messenden Strom",
            sp.Ge(I, i_soll), level="WARNUNG")

    s.section("Dimensionierung")
    s.suggest(R, I, i_soll, label="Shunt-Widerstand für I_max = I_soll")
