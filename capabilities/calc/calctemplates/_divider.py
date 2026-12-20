"""
_divider.py - Gemeinsames der Spannungsteiler-Vorlagen (Kapitel „Spannungsteiler“).

Familie: `divider_tap` (Abgriff), `divider_threshold` (Schwelle), `fb_divider`
(Rückkopplung am Regler) — Plan `docs/rechnungen-vereinheitlichung-plan.md` §7. Alle haben dieselben
Rollen und dieselbe Hauptrolle: der obere Widerstand gibt der Rechnung ihre Kennung
(`<vorlage>@<R_top>`), weil ein IC mehrere Teiler tragen kann (Messkanäle, FB + EN).

Kein `@calc` in diesem Modul: der Unterstrich hält es aus der Vorlagenliste heraus, es
wird nur von den Vorlagen importiert.
"""
from calcsheet import ordered

CHAPTER = "Spannungsteiler"
MAIN = "R_top"
# Modi der Familie: Kurzname und Reihenfolge im Navigator „Freie Rechner“
TAP, THRESHOLD, FEEDBACK = ("Abgriff", 1), ("Schwelle", 2), ("Rückkopplung am Regler", 3)


def roles(ic_label):
    """Rollen eines Teilers; ic_label = Rolle des ICs am Abgriff (Regler, ADC …)."""
    return {"R_top": "Widerstand oben", "R_bot": "Widerstand unten", "IC": ic_label}


def resistors(s, top_label, bot_label):
    """Die beiden Teilerwiderstände R_1 (oben) und R_2 (unten), E96."""
    R_1 = s.part("R_1", "kΩ", top_label, role="R_top", series="E96")
    R_2 = s.part("R_2", "kΩ", bot_label, role="R_bot", series="E96")
    return R_1, R_2


def cross_current(s, V_in, R_1, R_2):
    """Abschnitt „Belastung des Teilers“: Querstrom und Verlustleistung (nur Ergebnis)."""
    s.section("Belastung des Teilers")
    s.text("Durch den Teiler fließt dauernd der Querstrom {I_q}; er belastet die Quelle und "
           "setzt im Teiler die Leistung {P_div} um. Der Strom in den Abgriff ist dabei "
           "vernachlässigt.")
    I_q = s.eq("I_q", V_in / ordered(R_1, R_2), "µA", "Querstrom des Teilers")
    s.eq("P_div", V_in * I_q, "mW", "Verlustleistung im Teiler")
    return I_q
