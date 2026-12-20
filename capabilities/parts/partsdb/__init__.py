"""partsdb - parametrische Bauteil-Datenbank von BauteilAgent.

Öffentliche, headless (Qt-freie) Such-API. Dies ist der stabile Vertrag mit
anderen Konsumenten - der Qt-GUI, einer späteren Web-Oberfläche und dem
CircuitXaminer-Agenten. Andere Projekte greifen NIE direkt auf die SQLite-DB
zu, sondern ausschließlich über diese Funktionen.

Beispiel:

    import partsdb
    partsdb.list_categories()
    partsdb.get_schema("ldo")
    partsdb.facets("ldo", where=["supply_voltage_max>=30"])
    partsdb.query("ldo", where=["supply_voltage_max>=30", "control_features~enable"],
                  sort="supply_voltage_max", desc=True)
    # any_of: Mehrfachauswahl je Feld (ODER innerhalb, UND zwischen Feldern)
    partsdb.query("ldo", any_of={"output_type": ["fixed", "adjustable"]})

Schreibzugriffe (Import/Anreicherung) laufen weiterhin über partsdb.cli bzw.
die dortigen upsert_*()-Funktionen - sie sind bewusst nicht Teil dieser
Lese-/Such-API.
"""
from partsdb.cli import (
    facets,
    get_pinouts,
    pinout_unreviewed,
    get_schema,
    library_part_names,
    library_records,
    list_categories,
    query,
    resolve_library_part,
)

__all__ = ["query", "facets", "get_schema", "list_categories", "library_part_names",
           "library_records", "resolve_library_part", "get_pinouts",
           "pinout_unreviewed"]
