"""mode_types.py - allgemeine Modus-Typen für Factsheets (Engineering-Wissen, zentral).

Manche Betriebsarten sind keine Eigenheit eines Bauteils, sondern allgemeine Begriffe —
etwa die Busbreite eines SPI-Bausteins. Damit jedes Factsheet dieselben, lesbaren Werte
benutzt, verweist ein Modus nur auf seinen Typ:

    modes:
      - mode_id: "IO_MODE"
        mode_type: "spi_io"
        options: ["SPI", "DUAL-SPI", "QUAD-SPI"]   # optional: Teilmenge, die das Teil kann

`apply` (aus checklib.load_factsheet) füllt Werte und Beschreibung aus dem Typ; eigene
`options` des Factsheets müssen Werte des Typs sein. Es zählt die Hardware-Sicht: zwei
Protokolle mit derselben Verdrahtung sind EIN Wert (Quad-SPI 1-1-4 und QPI 4-4-4 ->
QUAD-SPI).
"""

MODE_TYPES = {
    "spi_io": {
        "label": "SPI-Datenbreite",
        "options": ["SPI", "DUAL-SPI", "QUAD-SPI", "OCTO-SPI"],
        "description": (
            "Datenbreite des SPI-Anschlusses, nach der Verdrahtung: SPI = 1 Datenleitung je "
            "Richtung (SCK, CS, MOSI/IO0, MISO/IO1), DUAL-SPI = IO0/IO1 bidirektional, "
            "QUAD-SPI = IO0…IO3 (auch QPI), OCTO-SPI = IO0…IO7."),
    },
    "led_wiring": {
        "label": "LED-Beschaltung",
        "options": ["NONE", "TO_GND", "TO_SUPPLY", "TRANSISTOR", "TO_HOST", "OFF_BOARD"],
        "description": (
            "Wie der LED-Ausgang beschaltet ist: NONE = offen, TO_GND = LED vom Pin nach "
            "GND (active high), TO_SUPPLY = LED von der Versorgung zum Pin (active low), "
            "TRANSISTOR = Pin steuert einen Transistor, TO_HOST = an einen GPIO des "
            "Controllers, OFF_BOARD = über einen Stecker auf eine andere Platine."),
    },
}


class ModeTypeError(ValueError):
    pass


def apply(fs):
    """Modi mit `mode_type` vervollständigen (in place). Unbekannter Typ oder fremder Wert
    -> ModeTypeError (Fehler im Factsheet, nicht still übergehen)."""
    for m in fs.get("modes") or []:
        t = m.get("mode_type")
        if not t:
            continue
        spec = MODE_TYPES.get(t)
        if spec is None:
            raise ModeTypeError(f"Modus {m.get('mode_id')}: unbekannter mode_type '{t}' "
                                f"(bekannt: {', '.join(MODE_TYPES)})")
        opts = m.get("options") or list(spec["options"])
        bad = [o for o in opts if o not in spec["options"]]
        if bad:
            raise ModeTypeError(f"Modus {m.get('mode_id')}: {', '.join(bad)} ist kein Wert von "
                                f"'{t}' ({', '.join(spec['options'])})")
        m["options"] = opts
        m.setdefault("label", spec["label"])
        if not m.get("description"):
            m["description"] = spec["description"]
    return fs
