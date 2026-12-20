"""
zener_clamp.py - Spannungsbegrenzung mit Vorwiderstand und Z-Diode (Querregler).

Vorwiderstand R_V in der Versorgung, Z-Diode gegen Masse dahinter. Ausgelegt wird für die
zwei Grenzfälle der Lehrbuchform (Z-Dioden-Stabilisierung):
  - kleinste Eingangsspannung mit Volllast: Spannungsabfall am Vorwiderstand -> R_V,max;
  - größte Eingangsspannung im Leerlauf: der ganze Strom fließt durch die Diode,
    I_Z,max = (V_in,max − V_Z)/R_V, P_R = (V_in,max − V_Z)²/R_V -> R_V,min.
"""
from calcsheet import calc

# Ausnutzung der Nennbelastbarkeit (1 = Datenblatt-Nennwert).
POWER_UTILIZATION = 1.0


@calc("zener_clamp", title="Spannungsbegrenzung mit Vorwiderstand und Z-Diode",
      chapter="Versorgung",
      roles={"R": "Vorwiderstand", "Z": "Z-Diode", "SRC": "vorgeschaltete Quelle"},
      main="R", sources=["Tietze/Schenk, Halbleiter-Schaltungstechnik: Z-Dioden-Stabilisierung"])
def zener_clamp(s):
    s.text("Ein Vorwiderstand {R_V} und eine Z-Diode gegen Masse begrenzen die Spannung an "
           "einer Last. Ausgelegt wird für zwei Grenzfälle.")
    s.text("Bei kleinster Eingangsspannung {V_in,min} und Volllast {I_L} darf der "
           "Spannungsabfall {ΔV_R} am Vorwiderstand den zulässigen Wert {ΔV_pass} nicht "
           "überschreiten. Daraus folgt der größte Vorwiderstand {R_V,max}.")
    s.text("Bei größter Eingangsspannung {V_in,max} im Leerlauf fließt der ganze Strom "
           "{I_Z,max} durch die Z-Diode. Der kleinste Wert von {V_Z} ergibt den größten Strom; "
           "für die Diode und die Last zählt die Klemmspannung {V_C} bei diesem Strom. "
           "Vorwiderstand und Diode müssen die Verlustleistung dauerhaft tragen. Daraus folgt "
           "der kleinste Vorwiderstand {R_V,min}.")

    s.section("Kleinste Eingangsspannung mit Volllast")
    V_inmin = s.assume("V_in,min", "V", "Kleinste Eingangsspannung")
    I_L = s.assume("I_L", "mA", "Laststrom (Volllast)", source="Design-Intent")
    dV_pass = s.assume("ΔV_pass", "mV", "Zulässiger Spannungsabfall am Vorwiderstand",
                       source="Design-Intent")
    R_V = s.part("R_V", "Ω", "Vorwiderstand", role="R", series="E96")
    dV_R = s.eq("ΔV_R", I_L * R_V, "mV", "Spannungsabfall am Vorwiderstand")
    s.check("Prüfung des Spannungsabfalls", dV_R <= dV_pass, level="WARNUNG")
    s.eq("R_V,max", dV_pass / I_L, "Ω", "Größter Vorwiderstand")
    s.eq("V_L", V_inmin - dV_R, "V", "Spannung an der Last")

    s.section("Größte Eingangsspannung im Leerlauf")
    V_inmax = s.assume("V_in,max", "V", "Größte Eingangsspannung", source="Design-Intent")
    V_Z = s.part("V_Z", "V", "Z-Spannung (kleinster Wert)", role="Z")
    I_Z = s.eq("I_Z,max", (V_inmax - V_Z) / R_V, "mA", "Größter Strom durch die Z-Diode")
    P_R = s.eq("P_R", (V_inmax - V_Z) ** 2 / R_V, "mW", "Verlustleistung des Vorwiderstands")
    V_C = s.eq("V_C", V_Z, "V", "Klemmspannung bei I_Z,max", overridable=True)
    P_Z = s.eq("P_Z", V_C * I_Z, "mW", "Verlustleistung der Z-Diode")
    V_Lmax = s.assume("V_L,max", "V", "Größte zulässige Spannung an der Last",
                      source="Datenblatt der Last")
    s.check("Prüfung der Klemmspannung an der Last", V_C <= V_Lmax, level="FEHLER")

    s.section("Belastbarkeit")
    k_P = s.assume("k_P", "", "Ausnutzung der Nennbelastbarkeit", default=POWER_UTILIZATION)
    P_totR = s.given("P_tot,R", "mW", "Nennbelastbarkeit des Vorwiderstands", role="R",
                     optional=True)
    P_totZ = s.given("P_tot,Z", "mW", "Verlustleistung der Z-Diode (Dauer)", role="Z",
                     source="Datenblatt", optional=True)
    s.check("Prüfung der Verlustleistung des Vorwiderstands", P_R <= k_P * P_totR,
            level="FEHLER")
    s.check("Prüfung der Verlustleistung der Z-Diode", P_Z <= k_P * P_totZ, level="FEHLER")
    s.eq("R_V,min", (V_inmax - V_Z) ** 2 / (k_P * P_totR), "Ω", "Kleinster Vorwiderstand")

    s.section("Dimensionierung")
    s.suggest(R_V, dV_R, dV_pass, label="Vorwiderstand für ΔV_R = ΔV_pass")
