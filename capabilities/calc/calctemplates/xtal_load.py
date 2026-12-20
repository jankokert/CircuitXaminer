"""
xtal_load.py - Lastkapazität am Quarz (Pierce-Oszillator).

Genutzt von `oscillator_check` (ST AN2867 §3.3, Microchip DS60001477 Kap. 46.12): Der
Quarz liegt zwischen Ein- und Ausgang des Inverters; seine Last ist die Reihenschaltung
beider Lastkondensatoren plus die Streukapazität C_stray (AN2867: C_L = C_L1·C_L2/(C_L1+C_L2)
+ C_s). C_stray wird aus Pin- und Leitungskapazität je Knoten berechnet oder direkt
eingegeben.
"""
import sympy as sp

from calcsheet import calc, half_of, mean_of, ordered

# Kapazität der PCB-Leitungen je Oszillatorknoten (Leiterbahn + Pads), zusätzlich zur
# Pinkapazität des Oszillator-ICs, in pF. Erfahrungswert für kurze Leitungen direkt am Pin.
PCB_STRAY_PER_NODE = 1.0

# Zulässige Abweichung der effektiven Last von der Quarz-Lastkapazität, in pF. Die Pin- und
# Streukapazität sind nur typische Werte; enger zu prüfen täuscht Genauigkeit vor.
CL_TOLERANCE = 1.0


@calc("xtal_load", title="Lastkapazität am Quarz", chapter="Takt",
      roles={"Q": "Quarz", "IC": "Oszillator-IC",
             "C_in": "Lastkondensator Eingang", "C_out": "Lastkondensator Ausgang"},
      main="Q", sources=["ST AN2867 §3.3", "Microchip DS60001477 Kap. 46.12"])
def xtal_load(s):
    s.text("Ein Quarz ist nur für eine bestimmte Lastkapazität {C_L} abgeglichen. Die "
           "wirksame Last {C_L,eff} setzt sich aus der Reihenschaltung der Lastkondensatoren "
           "{C_1} und {C_2} und der Streukapazität {C_stray} zusammen. {C_stray} fasst alle "
           "parasitären Kapazitäten zusammen, die parallel zum Quarz wirken: die Pinkapazitäten "
           "des Oszillator-ICs {C_pin,in} und {C_pin,out} sowie die Kapazität der PCB-Leitungen "
           "{C_PCB}. Sie liegen je Knoten gegen Masse; vom Quarz aus gesehen sind beide Knoten "
           "über Masse in Reihe geschaltet und wirken daher nur zur Hälfte. Fehlen die Pinkapazitäten, wird {C_stray} direkt "
           "eingegeben. Beide Lastkondensatoren haben üblicherweise denselben Wert "
           "{C_1} = {C_2} = {C_1,2}.")

    s.section("Eingaben")
    C_L = s.given("C_L", "pF", "Lastkapazität des Quarzes", role="Q", source="Datenblatt")
    C_1 = s.part("C_1", "pF", "Lastkondensator Eingang", role="C_in", series="E12")
    C_2 = s.part("C_2", "pF", "Lastkondensator Ausgang", role="C_out", series="E12",
                 couple=C_1, joint="C_1,2")
    tol = s.assume("ΔC_pass", "pF", "Zulässige Abweichung", default=CL_TOLERANCE)

    s.section("Streukapazität")
    C_pi = s.given("C_pin,in", "pF", "Pinkapazität Eingang", role="IC", source="Factsheet",
                   optional=True)
    C_po = s.given("C_pin,out", "pF", "Pinkapazität Ausgang", role="IC", source="Factsheet",
                   optional=True)
    C_PCB = s.assume("C_PCB", "pF", "Kapazität der PCB-Leitungen", default=PCB_STRAY_PER_NODE,
                     note="je Knoten, ohne Pinkapazität; Erfahrungswert für kurze Leitungen")
    C_s = s.eq("C_stray", half_of(ordered(C_PCB, mean_of(C_pi, C_po))), "pF",
               "Streukapazität parallel zum Quarz", overridable=True,
               note="Knotenkapazität = PCB-Leitung + mittlere Pinkapazität; beide Knoten "
                    "liegen über Masse in Reihe, daher ½ (für gleiche Knoten exakt)")

    s.section("Effektive Last")
    C_eff = s.eq("C_L,eff", ordered((1 / C_1 + 1 / C_2) ** -1, C_s), "pF",
                 "Effektive Last am Quarz (Reihenschaltung + Streukapazität)")
    dC = s.eq("ΔC_L", C_eff - C_L, "pF", "Abweichung (positiv: Takt zu langsam)")
    s.check("Prüfung der effektiven Lastkapazität", sp.Abs(dC) <= tol, level="WARNUNG")

    s.section("Dimensionierung")
    s.suggest(C_1, C_eff, C_L, tie=[C_2], label="Lastkondensatoren für C_L,eff = C_L")

    s.section("Frequenzablage")
    C_0 = s.given("C_0", "pF", "Parallelkapazität des Quarzes", role="Q",
                  source="Datenblatt", optional=True)
    C_m = s.given("C_m", "fF", "Bewegungskapazität des Quarzes", role="Q",
                  source="Datenblatt", optional=True)
    s.eq("Δf/f", C_m / 2 * (1 / (C_0 + C_eff) - 1 / (C_0 + C_L)), "ppm",
         "Frequenzablage durch die Fehllast")
