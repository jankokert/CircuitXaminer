"""
project_info.py - Projektdaten (Kunde, Projektname, Schaltplan-Version, Bearbeiter …).

Sie stehen im Block `project_info:` der Projektdatei und werden unter
Projekt-Konfiguration (Konfig-Panel) gepflegt; Stückliste und spätere Dokumente lesen
sie von hier. Ein leeres Feld übernimmt die Vorbelegung:
  - Projektname: `project:` der Projektdatei,
  - Kunde: die Library-Konvention (`knowledge/customers/<kunde>_conventions.json`),
  - Bearbeiter/Ersteller: der Autor aus den Dokument-Eigenschaften des Schaltplans
    (Pulsonix: Datei ▸ Eigenschaften),
  - weitere Felder aus Design-Attributen des Schaltplans laut Library-Konvention
    (`project_info_attrs`, z. B. FlachBG aus dem Attribut PCBA).
"""
import re

import conventions
import schematic_source

INFO_BLOCK = "project_info"
# (Schlüssel unter project_info:, Bezeichnung in der Oberfläche)
INFO_FIELDS = [
    ("customer", "Kunde"),
    ("name", "Projektname"),
    ("schematic_version", "Schaltplan-Version"),
    ("pcba", "FlachBG / PCB-A"),
    ("engineer", "Bearbeiter"),
    ("author", "Ersteller (Freigabe)"),
    ("reviewer", "Prüfer"),
]


# Platzhalter in Dateinamen-Formeln ('BOM_<Kunde>_<Projekt>_Rev-<SCH-Version>') -> Feld
PLACEHOLDERS = {"Kunde": "customer", "Projekt": "name", "SCH-Version": "schematic_version",
                "PCBA": "pcba",
                "Bearbeiter": "engineer", "Ersteller": "author", "Prüfer": "reviewer"}
MISSING = "XX"                       # Ersatz für ein leeres Feld in einer Formel
_PLACEHOLDER_RE = re.compile(r"<([^<>]+)>")


def fill(template, info):
    """Formel mit Platzhaltern in spitzen Klammern füllen: '<Kunde>' -> info['customer'];
    ein leeres Feld wird MISSING. Unbekannte Platzhalter -> ValueError (nennt die
    erlaubten), damit ein Tippfehler nicht unbemerkt im Dateinamen landet."""
    def one(m):
        key = PLACEHOLDERS.get(m.group(1).strip())
        if key is None:
            raise ValueError(f"Unbekannter Platzhalter <{m.group(1)}> — erlaubt: "
                             + ", ".join(f"<{k}>" for k in PLACEHOLDERS))
        return str(info.get(key) or MISSING).strip()
    return _PLACEHOLDER_RE.sub(one, template or "")


def defaults(manifest, schematic=None, project=None):
    """Vorbelegung je Feld (nur, was sich ableiten lässt). `schematic` = Pfad des
    Schaltplans (Dokument-Eigenschaften), `project` = Projektname."""
    out = {"name": project or (manifest or {}).get("project") or ""}
    customer = conventions.customer_of((manifest or {}).get("conventions"))
    if customer:
        out["customer"] = customer
    doc = schematic_source.document_info(schematic)
    if doc.get("author"):
        out["engineer"] = out["author"] = doc["author"]
    out.update(conventions.load((manifest or {}).get("conventions"))
               .project_info_from(doc.get("attributes")))
    return out


def effective(manifest, schematic=None, project=None):
    """Projektdaten: Eintrag in der Projektdatei, sonst die Vorbelegung."""
    out = defaults(manifest, schematic, project)
    stored = (manifest or {}).get(INFO_BLOCK) or {}
    out.update({k: str(v) for k, v in stored.items() if v not in (None, "")})
    return out
