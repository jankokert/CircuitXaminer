"""
factsheet_labels.py - Bezeichnung eines Factsheet-Eintrags für Menschen: EINE Stelle.

Ein Eintrag eines Factsheets (Pflicht-Beschaltung, Bus, Strap, Oszillator …) hat keinen
festen Namensschlüssel; angezeigt wird der erste vorhandene aus `LABEL_KEYS`. Das Dock
„Factsheet“ (`capabilities/checks/factsheet_facts.py`) und der Quellen-Prüfer
(`capabilities/literature/citations.py`) benennen Einträge damit gleich. Liegt hier, weil
beide Capabilities capabilities/schematic auf dem Suchpfad haben und keine von der
anderen abhängen soll.
"""

# Reihenfolge = Vorrang: die Rolle („Entkopplung“) sagt mehr als die Kennung („vdd_cap“).
LABEL_KEYS = ("role", "label", "id", "protocol", "signal_class", "sets_mode", "calc",
              "name", "rail_id", "description", "topic")


def entry_label(node, max_len=80):
    """Bezeichnung eines Eintrags (Dict) oder None: der erste nicht leere Wert aus
    `LABEL_KEYS`, Leerraum zusammengefasst, auf `max_len` Zeichen gekürzt."""
    if not isinstance(node, dict):
        return None
    for k in LABEL_KEYS:
        v = node.get(k)
        if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip():
            return " ".join(str(v).split())[:max_len]
    return None
