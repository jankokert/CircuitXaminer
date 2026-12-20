"""
inspector_model.py - Datenmodell des Eigenschaften-Panels (ohne Qt).

Alles, was das Panel zeigt, ist ein `Sheet`: Gegenstand (`Subject`), Kopf (Titel,
Kennzeichen, Statuszeile) und Abschnitte (`Group`) aus Zeilen (`Field`) „Eigenschaft →
Wert“. Reine Funktionen erzeugen Sheets (`part_props`, `net_info.net_sheet` …), ein
einziger Renderer zeigt sie. Bearbeitbare Zeilen tragen ihr Ziel (`Target`) selbst:
wohin eine Änderung geschrieben wird, legt der Erzeuger fest, nicht das Panel.

Leere Zeilen und leere Abschnitte entstehen nicht: `ro()` gibt für einen leeren Wert
None zurück, `group()` verwirft None-Zeilen und gibt ohne Zeile None zurück,
`groups()` verwirft None-Abschnitte. Plan: docs/eigenschaften-panel-plan.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Art einer Zeile: "ro" nur lesen; Editoren text/int/float/bool/enum; link/button lösen
# `Field.action` aus; "item" = Listeneintrag mit Entfernen-Knopf (`action`, `arg`),
# "pick" = Auswahl aus `options` zum Hinzufügen (`action`, Auswahl als Nutzlast;
# `marked` = Menge der naheliegenden Einträge, fett und vorn).
KINDS = ("ro", "text", "int", "float", "bool", "enum", "link", "button", "item", "pick")
EDITORS = ("text", "int", "float", "bool", "enum")
ACTIONS = ("link", "button", "item", "pick")

# `Field.default` ohne Vergleichswert (None ist ein gültiger Standard).
NO_DEFAULT = object()

# Stufe von Kennzeichen und Statuszeile (der Renderer wählt die Farbe).
LEVELS = ("ok", "info", "warn", "error")


@dataclass(frozen=True)
class Subject:
    """WAS gezeigt wird — Adresse für Rückmeldungen und für den Neuaufbau."""
    kind: str                    # part | block | net | connector | project | ex_spec | …
    id: str = ""                 # RefDes, Netzname, Barrieren-ID …


@dataclass(frozen=True)
class Target:
    """Wohin eine Änderung geht: Ablage + Pfad darin."""
    store: str                   # "project" (project.cix) | "view" | Plugin-Ablage
    path: tuple[str, ...]


@dataclass(frozen=True)
class Field:
    label: str
    value: Any = None
    kind: str = "ro"
    unit: str = ""               # steht HINTER dem Wert (nur Anzeige)
    options: tuple = ()          # enum: mögliche Werte
    labels: dict = field(default_factory=dict)   # enum: Anzeige je Wert
    marked: Any = None           # enum: vom Programm erkannter Eintrag
    status: str = ""             # Ampel-Symbol des Prüfschritts
    tip: str = ""
    target: Target | None = None  # None = nur lesen
    note: tuple | None = None    # Pfad, unter dem note/rationale stehen (Notizbuch-Icon)
    noted: bool = False          # dort steht schon eine Notiz (Icon blau)
    action: str | None = None    # link/button/item/pick: Aktionsname
    arg: Any = None              # Nutzlast der Aktion (Stecker, RefDes …)
    hint: str = ""               # Zusatz im leeren Eingabefeld (z.B. „Ist ≈ 400 kHz“)
    default: Any = NO_DEFAULT    # Vergleichswert: abweichend -> fett, Knopf „Standard“
    action_label: str = ""       # Editor mit `action`: Knopf mit dieser Beschriftung daneben
                                 # (z.B. „Übernehmen“ für einen erkannten Wert)

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"Field-Art {self.kind!r} unbekannt (möglich: {', '.join(KINDS)})")
        if self.kind in EDITORS and self.target is None:
            raise ValueError(f"Editor {self.label!r} ({self.kind}) ohne Ziel")
        if self.kind in ACTIONS and not self.action:
            raise ValueError(f"{self.label!r} ({self.kind}) ohne Aktion")

    @property
    def text(self) -> str:
        """Anzeigetext: Wert hübsch formatiert (Auswahl mit ihrer Erläuterung), Einheit
        dahinter."""
        txt = fmt(self.value)
        if txt and self.labels and self.labels.get(str(self.value)):
            txt = f"{txt} — {self.labels[str(self.value)]}"
        return f"{txt} {self.unit}" if txt and self.unit else txt


@dataclass(frozen=True)
class Group:
    id: str                      # stabil ("part", "config", "db" …): Zuklapp-Zustand
    title: str
    fields: tuple[Field, ...]


@dataclass(frozen=True)
class Sheet:
    subject: Subject
    title: str
    badges: tuple[tuple[str, str], ...] = ()     # (Text, Stufe), z.B. ("Ex", "info")
    status: tuple[str, str, str] | None = None   # (Stufe, Kopf, Rest): „DB-Treffer:“ …
    groups: tuple[Group, ...] = ()
    footer: str = ""             # Satz unter den Abschnitten

    def group(self, gid) -> Group | None:
        return next((g for g in self.groups if g.id == gid), None)


# ------------------------------------------------------------------ Bausteine
def fmt(value) -> str:
    """Rohwert -> Anzeigetext (bool/float/Liste hübsch, None leer)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "ja" if value else "nein"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else f"{value:g}"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return str(value)


def ro(label, value, unit="", tip="") -> Field | None:
    """Nur-Lesen-Zeile; None, wenn der Wert leer ist (die Zeile entfällt)."""
    if fmt(value) == "":
        return None
    return Field(label, value, unit=unit, tip=tip)


def group(gid, title, fields) -> Group | None:
    """Abschnitt aus den vorhandenen Zeilen; None, wenn keine übrig bleibt."""
    kept = tuple(f for f in fields if f is not None)
    return Group(gid, title, kept) if kept else None


def groups(*items) -> tuple[Group, ...]:
    """Abschnitte in der gegebenen Reihenfolge, leere (None) verworfen."""
    return tuple(g for g in items if g is not None)
