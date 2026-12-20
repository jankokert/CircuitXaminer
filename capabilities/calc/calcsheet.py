"""
calcsheet.py - Die Beschreibungssprache (DSL) der Rechnungen: Vorlagen bauen.

Eine **Rechenvorlage** ist eine Python-Funktion, die über den Baukasten `Sheet` ihren
Inhalt anlegt — in Lesereihenfolge, wie ein Mathcad-Blatt. Alles andere (Layout,
Formelsatz, Einheiten, Live-Rechnen, Rückwärtsauflösen, E-Reihe, Urteil, Export)
macht das Gerüst EINMAL für alle Vorlagen:

    @calc("xtal_load", title="Lastkapazität am Quarz", chapter="Takt",
          roles={"Q": "Quarz", "C_in": "Lastkondensator Eingang", …}, main="Q")
    def xtal_load(s):
        s.text("Der Quarz sieht beide Knoten in Reihe …")
        C_L  = s.given("C_L", "pF", "Lastkapazität des Quarzes", role="Q")
        C_1  = s.part("C_1", "pF", "Lastkondensator Eingang", role="C_in", series="E12")
        C_PCB = s.assume("C_PCB", "pF", "Streukapazität (PCB)", default=1)
        C_eff = s.eq("C_L,eff", (1 / C_n1 + 1 / C_n2) ** -1, "pF", "Effektive Last")
        s.check("Prüfung der effektiven Lastkapazität", sp.Abs(C_eff - C_L) <= tol)
        s.suggest(C_1, C_eff, C_L, tie=[C_2])

Bausteine (jeder liefert ein SymPy-Symbol, mit dem man normal rechnet):
  given   feste Eingabe von außen (Bauteil-DB, Factsheet, Norm, Projekt) — gesperrt
  part    Bauteilwert aus dem Schaltplan, an eine Rolle gebunden — freie Eingabe,
          Soll übernehmbar, optional mit E-Reihe. `couple=C_1, joint="C_1,2"` koppelt
          die Eingabe an eine andere: sie übernimmt jeden dort eingegebenen Wert, bleibt
          aber selbst änderbar (Sonderfall). Solange beide gleich sind, zeigen die
          Formeln den gemeinsamen Namen `joint` (C_1 = C_2 = C_1,2).
  assume  Annahme mit Standardwert (Erfahrungswert) — freie Eingabe; ohne Standardwert
          (Design-Intent wie der Auslegungsstrom) fehlt sie, bis sie eingegeben ist
  eq      berechnete Größe: Name = Ausdruck (Dimension wird beim Bauen geprüft);
          `overridable=True`: der berechnete Wert lässt sich direkt eingeben (z.B. C_stray,
          wenn die Einzelwerte fehlen) — Folgerechnung und Vorschlag nutzen dann die Eingabe
  check   Prüfbedingung (Relation) -> Urteil OK bzw. `level` (HINWEIS/WARNUNG/FEHLER)
  suggest Dimensionierung: löse `var` so, dass `expr` = `goal` (symbolisch umgestellt)
  ordered(a, b, …)   Summe in dieser Reihenfolge (Formelsatz folgt der Bezeichnung)
  half_of / mean_of   ½·(…) bzw. (a + b)/2 unvereinfacht — die physikalische Struktur
          bleibt in der Formel stehen, statt dass SymPy ausmultipliziert („/4“)
  text / section   erklärende Prosa und Gliederung (nur Darstellung); in `text` setzt
          `{C_L}` ein Symbol als Formelzeichen in den Satz

Die Vorlage kennt KEIN Projekt und keinen Schaltplan: die Werte bringt die Instanz mit
(`calcengine.Instance`). So bleibt jede Vorlage allgemeines Engineering-Wissen und ohne
CAD-Daten testbar. Symbolnamen sind die Anzeigeform („C_L,eff“ = C mit Index „L,eff“);
der Schlüssel im Projekt ist `symbol_refdes` (siehe `Quantity.key`).
"""
import importlib
import pkgutil
import re
from dataclasses import dataclass, field

import sympy as sp

import calcunits

LEVELS = ("HINWEIS", "WARNUNG", "FEHLER")

# Zeichen der Anzeigeform -> Bezeichner (Rest ohne Satzzeichen).
_IDENT_MAP = {"Δ": "d", "δ": "d", "/": "_", "µ": "u", "η": "eta", "ϑ": "T", "τ": "tau"}


class TemplateError(ValueError):
    """Die Vorlage selbst ist fehlerhaft (Dimension, doppelter Name, unbekannte Rolle)."""


@dataclass
class Quantity:
    """Eine benannte Größe der Vorlage (Eingabe oder Ergebnis)."""
    kind: str                     # given | part | assume | eq
    name: str                     # Anzeigeform, zugleich SymPy-Symbolname
    unit: str
    label: str
    symbol: sp.Symbol
    role: str | None = None       # Rolle, an die sie gebunden ist (Refdes-Anteil im Schlüssel)
    source: str = ""              # Herkunft im Klartext (Datenblatt, Factsheet, Norm …)
    default: float | None = None  # SI (assume)
    optional: bool = False        # given: darf fehlen -> Abhängiges „nicht berechenbar“
    series: str | None = None     # part: E-Reihe für Vorschläge
    expr: sp.Expr | None = None   # eq: definierender Ausdruck
    couple: sp.Symbol | None = None   # part: gekoppelt an diese Eingabe (übernimmt ihren Wert)
    joint: str | None = None      # gemeinsamer Name der Kopplung in Formeln („C_1,2“)
    overridable: bool = False     # eq: Ergebnis darf direkt eingegeben werden
    note: str = ""

    @property
    def ident(self):
        """Name als Bezeichner (C_L,eff -> C_Leff, ΔC_L -> dC_L, Δf/f -> df_f) —
        Baustein des Schlüssels symbol_refdes."""
        n = self.name
        for k, v in _IDENT_MAP.items():
            n = n.replace(k, v)
        return re.sub(r"[^0-9A-Za-z_]", "", n)

    @property
    def editable(self):
        return self.kind in ("part", "assume") or (self.kind == "eq" and self.overridable)


@dataclass
class Check:
    label: str
    cond: sp.Basic
    level: str = "WARNUNG"
    note: str = ""


@dataclass
class Suggest:
    var: sp.Symbol                # die freie Größe (part/assume)
    expr: sp.Symbol               # die Ergebnisgröße …
    goal: sp.Expr                 # … die diesen Wert treffen soll
    tie: list = field(default_factory=list)   # Größen, die gleich `var` gesetzt werden
    label: str = ""


@dataclass
class Block:
    """Ein Element in Lesereihenfolge (für die Darstellung)."""
    kind: str                     # text | section | quantity | check | suggest
    ref: object


class Sheet:
    """Baukasten, mit dem eine Vorlagen-Funktion ihren Inhalt anlegt."""

    def __init__(self, spec):
        self.spec = spec
        self.blocks: list[Block] = []
        self.quantities: dict[str, Quantity] = {}
        self.checks: list[Check] = []
        self.suggests: list[Suggest] = []
        self._by_symbol: dict[sp.Symbol, Quantity] = {}

    # ---------------------------------------------------------------- Darstellung
    def text(self, txt):
        self.blocks.append(Block("text", txt))

    def section(self, title):
        self.blocks.append(Block("section", title))

    # ---------------------------------------------------------------- Größen
    def _add(self, q):
        if q.name in self.quantities or any(o.ident == q.ident for o in self.quantities.values()):
            raise TemplateError(f"{self.spec.id}: Größe {q.name!r} doppelt (Bezeichner {q.ident})")
        if q.role is not None and q.role not in self.spec.roles:
            raise TemplateError(f"{self.spec.id}: Rolle {q.role!r} nicht in roles")
        calcunits.dimension(q.unit)                     # Einheit muss Pint kennen
        self.quantities[q.name] = q
        self._by_symbol[q.symbol] = q
        self.blocks.append(Block("quantity", q))
        return q.symbol

    def _sym(self, name):
        return sp.Symbol(name, real=True)

    def given(self, name, unit, label, role=None, source="", optional=False, note=""):
        return self._add(Quantity("given", name, unit, label, self._sym(name), role=role,
                                  source=source, optional=optional, note=note))

    def part(self, name, unit, label, role, series=None, note="", couple=None, joint=None):
        if couple is not None:
            lead = self._by_symbol.get(couple)
            if lead is None or lead.kind != "part" or lead.unit != unit:
                raise TemplateError(f"{self.spec.id}: {name} kann nur an eine vorherige "
                                    f"Bauteil-Eingabe gleicher Einheit gekoppelt werden")
            if not joint:
                raise TemplateError(f"{self.spec.id}: Kopplung {name} braucht `joint`")
            lead.joint = joint
        return self._add(Quantity("part", name, unit, label, self._sym(name), role=role,
                                  source="Schaltplan", series=series, note=note,
                                  couple=couple, joint=joint))

    def followers(self, symbol):
        """Eingaben, die an `symbol` gekoppelt sind."""
        return [q for q in self.quantities.values() if q.couple == symbol]

    def joints(self):
        """Kopplungen: {gemeinsamer Name: [führende Größe, gekoppelte …]}."""
        out = {}
        for q in self.quantities.values():
            if q.couple is not None:
                out.setdefault(q.joint, [self._by_symbol[q.couple]]).append(q)
        return out

    def assume(self, name, unit, label, default=None, role=None, source="Annahme", note=""):
        """default=None: kein Erfahrungswert — die Größe fehlt, bis die Instanz (Checker)
        einen Wert mitbringt oder der Benutzer ihn eingibt (z.B. Design-Intent)."""
        return self._add(Quantity("assume", name, unit, label, self._sym(name), role=role,
                                  source=source, default=calcunits.to_si(default, unit),
                                  note=note))

    def eq(self, name, expr, unit, label, role=None, note="", overridable=False):
        expr = sp.sympify(expr)
        unknown = expr.free_symbols - set(self._by_symbol)
        if unknown:
            raise TemplateError(f"{self.spec.id}: {name} nutzt Unbekanntes {unknown}")
        q = Quantity("eq", name, unit, label, self._sym(name), role=role, expr=expr, note=note,
                     overridable=overridable)
        dims = {s: calcunits.dimension(v.unit) for s, v in self._by_symbol.items()}
        try:
            got = calcunits.dim_of(expr, dims)
        except calcunits.DimensionError as e:
            raise TemplateError(f"{self.spec.id}: {name}: {e}") from None
        if got != calcunits.dimension(unit):
            raise TemplateError(
                f"{self.spec.id}: {name} ergibt {calcunits.dim_text(got)}, "
                f"deklariert ist {unit!r} ({calcunits.dim_text(calcunits.dimension(unit))})")
        return self._add(q)

    # ---------------------------------------------------------------- Urteil
    def check(self, label, cond, level="WARNUNG", note=""):
        if level not in LEVELS:
            raise TemplateError(f"{self.spec.id}: Stufe {level!r} unbekannt ({LEVELS})")
        dims = {s: calcunits.dimension(v.unit) for s, v in self._by_symbol.items()}
        try:
            calcunits.dim_of(cond, dims)
        except calcunits.DimensionError as e:
            raise TemplateError(f"{self.spec.id}: Prüfung {label!r}: {e}") from None
        c = Check(label, cond, level, note)
        self.checks.append(c)
        self.blocks.append(Block("check", c))

    def suggest(self, var, expr, goal, tie=(), label=""):
        q = self._by_symbol.get(var)
        if q is None or not q.editable:
            raise TemplateError(f"{self.spec.id}: Vorschlag nur für part/assume, nicht {var}")
        s = Suggest(var, expr, sp.sympify(goal), list(tie), label)
        self.suggests.append(s)
        self.blocks.append(Block("suggest", s))

    # ---------------------------------------------------------------- Abfragen
    def q(self, symbol_or_name):
        if isinstance(symbol_or_name, sp.Symbol):
            return self._by_symbol[symbol_or_name]
        return self.quantities[symbol_or_name]


@dataclass
class TemplateSpec:
    """Kopf einer Vorlage (aus dem Dekorator) + gebauter Inhalt (lazy)."""
    id: str
    title: str
    chapter: str
    roles: dict
    main: str | None
    sources: list
    build_fn: object
    mode: str = ""                # Kurzname in einer Familie (Navigator „Freie Rechner“)
    rank: int = 0                 # Reihenfolge der Modi im Kapitel
    result: str | None = None     # Hauptergebnis (Name einer eq); sonst die erste eq
    _sheet: Sheet | None = None

    @property
    def sheet(self) -> Sheet:
        if self._sheet is None:
            sh = Sheet(self)
            self.build_fn(sh)
            if self.result is not None and (self.result not in sh.quantities
                                            or sh.quantities[self.result].kind != "eq"):
                raise TemplateError(f"{self.id}: Hauptergebnis {self.result!r} ist keine eq")
            self._sheet = sh
        return self._sheet


_REGISTRY: dict[str, TemplateSpec] = {}


def ordered(*terms):
    """Summe in genau dieser Reihenfolge (unvereinfacht) — so steht sie im Formelsatz,
    z.B. ordered(Reihenschaltung, C_stray) wie in der Literatur und der Bezeichnung."""
    return sp.Add(*terms, evaluate=False)


def half_of(expr):
    """½·(expr) unvereinfacht — so bleibt die physikalische Struktur in der Formel sichtbar
    (Reihenschaltung zweier gleicher Knoten), statt dass SymPy zu „/4“ ausmultipliziert."""
    return sp.Mul(sp.Rational(1, 2), expr, evaluate=False)


def mean_of(a, b):
    """(a + b)/2 unvereinfacht — Mittelwert zweier Größen, als Bruch gesetzt."""
    return sp.Mul(sp.Add(a, b, evaluate=False), sp.Rational(1, 2), evaluate=False)


def calc(id, title, chapter, roles=None, main=None, sources=(), mode="", rank=0, result=None):
    """Dekorator: registriert eine Vorlagen-Funktion `fn(s: Sheet)`. `mode`/`rank`: Kurzname
    und Reihenfolge einer Vorlage in ihrer Familie (z. B. Spannungsteiler: Abgriff, Schwelle,
    Rückkopplung) — der Navigator „Freie Rechner“ zeigt dann den Modus statt des Titels.
    `result`: Name des Hauptergebnisses, wenn es nicht die erste berechnete Größe ist
    (Zwischengrößen davor, z. B. Stromverhältnis und Pinstrom vor dem Ausgangsstrom)."""
    roles = dict(roles or {})
    if main is not None and main not in roles:
        raise TemplateError(f"{id}: Hauptrolle {main!r} nicht in roles")

    def deco(fn):
        if id in _REGISTRY:
            raise TemplateError(f"Vorlage {id!r} doppelt registriert")
        _REGISTRY[id] = TemplateSpec(id, title, chapter, roles, main, list(sources), fn,
                                     mode, rank, result)
        return fn
    return deco


_LOADED = False


def templates() -> dict[str, TemplateSpec]:
    """Alle Vorlagen (lädt einmalig jedes Modul im Paket `calctemplates`)."""
    global _LOADED
    if not _LOADED:
        import calctemplates
        for m in pkgutil.iter_modules(calctemplates.__path__):
            importlib.import_module(f"calctemplates.{m.name}")
        _LOADED = True
    return _REGISTRY


def template(tid) -> TemplateSpec:
    try:
        return templates()[tid]
    except KeyError:
        raise KeyError(f"Unbekannte Rechenvorlage {tid!r}") from None
