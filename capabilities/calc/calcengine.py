"""
calcengine.py - Rechnungen ausführen: Vorlage + Bindung + Werte -> Ergebnis.

Eine **Instanz** ist eine Vorlage (`calcsheet`), gebunden an den Schaltplan:
  refs     Rolle -> RefDes oder Liste        {"Q": "X1", "C_in": ["C7"], …}
  values   Größe -> SI-Wert (given/part)     {"C_L": 9e-12, "C_1": 8.2e-12, …}
  sources  Größe -> Herkunft im Klartext     {"C_L": "X1 · Bauteil-DB"}
Erzeugt wird sie von einem Checker (der die Topologie erkennt und die Werte kennt) oder
frei vom Benutzer (Rechner ohne Bindung). `evaluate(overrides)` rechnet mit freien
Eingaben (Größe -> SI) neu — schnell genug fürs Live-Neurechnen (lambdify, ein Durchlauf in µs).

Ergebnis (`Result`): je Größe Wert/Herkunft/Zustand, je Prüfung das Urteil, je Vorschlag
der gelöste Wert samt nächstem Normwert. Fehlt eine optionale Eingabe, sind alle davon
abhängigen Größen „nicht berechenbar“ und die Prüfung „nicht prüfbar“ (kein Rateschluss).
"""
import math
from dataclasses import dataclass, field

import sympy as sp

import calcsheet
import calcunits
import eseries

OK = "OK"


@dataclass
class QResult:
    q: calcsheet.Quantity
    value: float | None           # SI; None = fehlt/nicht berechenbar
    key: str                      # symbol_refdes
    source: str
    overridden: bool = False      # freie Eingabe statt Schaltplan-/Standardwert
    base: float | None = None     # Wert ohne freie Eingabe (Schaltplan/Standard), SI

    @property
    def display(self):
        return calcunits.fmt(self.value, self.q.unit)


@dataclass
class CheckResult:
    check: calcsheet.Check
    passed: bool | None           # None = nicht prüfbar

    @property
    def verdict(self):
        if self.passed is None:
            return None
        return OK if self.passed else self.check.level


@dataclass
class SuggestResult:
    suggest: calcsheet.Suggest
    value: float | None           # SI, exakt gelöst
    snapped: float | None         # auf die E-Reihe gerastet (sonst = value)
    series: str | None
    goal: float | None            # Zielwert (SI)
    reached: float | None         # Ergebnisgröße mit dem gerasteten Wert (SI)
    note: str = ""
    solution: object = None       # gewählte symbolische Lösung (Eq var = Ausdruck) für die Anzeige


@dataclass
class Result:
    instance: "Instance"
    quantities: dict = field(default_factory=dict)   # name -> QResult
    checks: list = field(default_factory=list)
    suggests: list = field(default_factory=list)

    @property
    def verdict(self):
        """Schlimmstes Urteil der Prüfungen; OK wenn alle bestanden; None ohne Urteil."""
        vs = [c.verdict for c in self.checks if c.verdict is not None]
        if not vs:
            return None
        bad = [v for v in vs if v != OK]
        return max(bad, key=calcsheet.LEVELS.index) if bad else OK

    def value(self, name):
        return self.quantities[name].value


class Instance:
    def __init__(self, tid, refs=None, values=None, sources=None, manual=False):
        """manual=True: vom Anwender angelegte Bindung (`calculations.<id>.refs`) — kein
        Prüfschritt liefert die Datenblattwerte, deshalb sind auch `given` frei eingebbar
        (gespeichert unter `annahmen`)."""
        self.spec = calcsheet.template(tid)
        self.manual = bool(manual)
        self.refs = {r: _as_list(v) for r, v in (refs or {}).items() if _as_list(v)}
        self.values = dict(values or {})
        self.sources = dict(sources or {})
        sh = self.spec.sheet
        unknown = set(self.values) - set(sh.quantities)
        if unknown:
            raise KeyError(f"{tid}: unbekannte Größen {sorted(unknown)}")
        _compile(self.spec)

    @property
    def free(self):
        """Freier Rechner (ohne Bindung an den Schaltplan): alle Eingaben sind frei."""
        return not self.refs

    def editable(self, q):
        return q.editable or ((self.free or self.manual) and q.kind == "given")

    @property
    def id(self):
        """Stabile Kennung: vorlage@RefDes der Hauptrolle (freier Rechner: nur vorlage)."""
        main = self.refs.get(self.spec.main) if self.spec.main else None
        return f"{self.spec.id}@{main[0]}" if main else self.spec.id

    def key(self, q):
        """Schlüssel symbol_refdes: erstes Bauteil der Rolle der Größe, sonst der Hauptrolle."""
        rds = self.refs.get(q.role or self.spec.main) or []
        return f"{q.ident}_{rds[0]}" if rds else q.ident

    def refs_of(self, name):
        """Bauteile, an die eine Größe gebunden ist (leer: keine Bindung)."""
        q = self.spec.sheet.quantities[name]
        return list(self.refs.get(q.role) or []) if q.role else []

    def all_refs(self):
        return [rd for rds in self.refs.values() for rd in rds]

    # ------------------------------------------------------------------ freie Eingaben
    def set_input(self, overrides, name, value):
        """Freie Eingabe setzen (SI); gekoppelte Eingaben übernehmen den Wert (Kopie —
        danach bleiben sie selbst änderbar). Gibt die neuen Overrides zurück."""
        sh = self.spec.sheet
        out = dict(overrides)
        for n in [name] + [f.name for f in sh.followers(sh.quantities[name].symbol)]:
            if same(value, self.base(n, out)):
                out.pop(n, None)                     # gleich Schaltplan/Standard: keine Änderung
            else:
                out[n] = value
        return out

    def base(self, name, overrides=None):
        """Ausgangswert ohne freie Eingabe: Schaltplan-/Datenblatt- bzw. Standardwert (SI);
        bei einer überschreibbaren Rechengröße der berechnete Wert. None wenn unbekannt."""
        q = self.spec.sheet.quantities[name]
        if q.kind == "eq":
            rest = {k: v for k, v in (overrides or {}).items() if k != name}
            return self.evaluate(rest).value(name)
        return self.values.get(name, q.default)

    def reset_input(self, overrides, name):
        """Freie Eingabe zurück auf Schaltplan-/Standardwert, gekoppelte mit."""
        sh = self.spec.sheet
        out = dict(overrides)
        out.pop(name, None)
        for f in sh.followers(sh.quantities[name].symbol):
            out.pop(f.name, None)
        return out

    def joint_equal(self, result):
        """{gemeinsamer Name: True, wenn alle gekoppelten Eingaben gleich sind}."""
        out = {}
        for joint, qs in self.spec.sheet.joints().items():
            vs = [result.quantities[q.name].value for q in qs]
            out[joint] = (None not in vs and
                          max(vs) - min(vs) <= 1e-9 * max(abs(v) for v in vs) + 1e-30)
        return out

    # ------------------------------------------------------------------ Soll (project.cix)
    def parse_saved(self, block):
        """Gespeicherten Block aus project.cix (`calculations.<id>`) lesen:
        {soll: {Größe: „2,2 pF“}, annahmen: {…}} -> (soll, annahmen, fehler) mit SI-Werten.
        soll = Bauteilwerte (part), annahmen = alles andere Freie (assume, vorgegebene
        Rechengrößen). Unbekannte Größen/unlesbare Werte landen in `fehler` (Klartext)."""
        sh = self.spec.sheet
        out, errors = ({}, {}), []
        for i, key in enumerate(("soll", "annahmen")):
            for name, text in ((block or {}).get(key) or {}).items():
                q = sh.quantities.get(name)
                if q is None or not self.editable(q):
                    errors.append(f"{key}.{name}: keine freie Eingabe dieser Rechnung")
                    continue
                v = calcunits.parse(text, q.unit)
                if v is None:
                    errors.append(f"{key}.{name}: Wert „{text}“ nicht lesbar (Einheit {q.unit})")
                    continue
                out[i][name] = v
        return out[0], out[1], errors

    def to_saved(self, overrides):
        """Freie Eingaben -> Block für project.cix ({soll, annahmen}, Werte mit Einheit).
        Nur echte Abweichungen vom Ausgangswert; leere Teile entfallen."""
        sh = self.spec.sheet
        soll, ann = {}, {}
        for name, v in overrides.items():
            q = sh.quantities[name]
            if same(v, self.base(name, overrides)):
                continue
            (soll if q.kind == "part" else ann)[name] = calcunits.fmt(v, q.unit, digits=6)
        return {k: d for k, d in (("soll", soll), ("annahmen", ann)) if d}

    # ------------------------------------------------------------------ Ablage
    def to_dict(self, result=None):
        """Für `reports/<Projekt>_calcs.json`: alles, um die Rechnung im Dock neu
        aufzubauen (Vorlage, Bindung, Werte in SI, Herkunft) + Urteil zur Übersicht."""
        res = result or self.evaluate()
        return {"id": self.id, "template": self.spec.id, "title": self.spec.title,
                "chapter": self.spec.chapter, "refs": self.refs,
                "values": {k: v for k, v in self.values.items() if v is not None},
                "sources": self.sources, "verdict": res.verdict,
                **({"manual": True} if self.manual else {})}

    @classmethod
    def from_dict(cls, d):
        return cls(d["template"], refs=d.get("refs"), values=d.get("values"),
                   sources=d.get("sources"), manual=d.get("manual", False))

    # ------------------------------------------------------------------ rechnen
    def evaluate(self, overrides=None) -> Result:
        sh = self.spec.sheet
        comp = self.spec._compiled
        overrides = {k: v for k, v in (overrides or {}).items() if v is not None}
        bad = [k for k in overrides if not sh.quantities.get(k)
               or not self.editable(sh.quantities[k])]
        if bad:
            raise KeyError(f"{self.spec.id}: keine freie Eingabe für {bad}")
        res = Result(self)
        env = {}                                         # Symbol -> SI-Wert
        for name, q in sh.quantities.items():
            if q.kind == "eq":
                args = comp["eq"][name]
                v = _eval(args[1], [env.get(a) for a in args[0]])
                if name in overrides:                    # direkt eingegeben statt berechnet
                    over = overrides[name]
                    env[q.symbol] = over
                    res.quantities[name] = QResult(
                        q, over, self.key(q), "freie Eingabe",
                        overridden=not same(over, v), base=v)
                    continue
                env[q.symbol] = v
                res.quantities[name] = QResult(q, v, self.key(q), "berechnet", base=v)
                continue
            base = self.values.get(name, q.default)
            v = overrides.get(name, base)
            env[q.symbol] = v
            src = self.sources.get(name) or q.source
            res.quantities[name] = QResult(q, v, self.key(q), src if v is not None else "",
                                           overridden=name in overrides and not same(v, base),
                                           base=base)
        for chk, (args, fn) in zip(sh.checks, comp["check"]):
            vals = [env.get(a) for a in args]
            passed = None
            if None not in vals:
                try:
                    passed = bool(fn(*vals))
                except (ZeroDivisionError, ValueError):
                    passed = None
            res.checks.append(CheckResult(chk, passed))
        for sug, solver in zip(sh.suggests, comp["suggest"]):
            res.suggests.append(_solve(self, sug, solver, env))
        return res


def _eval(fn, vals):
    """Rechengröße numerisch. Teilt eine Formel durch eine Null-Eingabe (z.B. kein
    Lastkondensator in (1/C_1 + 1/C_2)^-1), gilt der Grenzwert: die Null wird winzig
    angenähert. None, wenn eine Eingabe fehlt oder auch der Grenzwert nicht existiert."""
    if None in vals:
        return None
    try:
        return float(fn(*vals))
    except ZeroDivisionError:
        try:
            return float(fn(*[1e-30 if v == 0 else v for v in vals]))
        except (ZeroDivisionError, ValueError, OverflowError):
            return None
    except (ValueError, OverflowError):
        return None


def same(a, b, rel=1e-9):
    """Zwei Werte gleich (relativ, für SI-Floats aus Eingabe und Schaltplan)?"""
    if a is None or b is None:
        return a is b
    return abs(a - b) <= rel * max(abs(a), abs(b)) + 1e-30


def _as_list(v):
    if not v:
        return []
    return [v] if isinstance(v, str) else [x for x in v if x]


# ====================================================================== Übersetzen
def _compile(spec):
    """Einmal je Vorlage: Gleichungen/Prüfungen zu Python-Funktionen, Vorschläge
    symbolisch umstellen (gecacht am Spec)."""
    if getattr(spec, "_compiled", None) is not None:
        return
    sh = spec.sheet
    out = {"eq": {}, "check": [], "suggest": []}
    for name, q in sh.quantities.items():
        if q.kind == "eq":
            args = sorted(q.expr.free_symbols, key=lambda s: s.name)
            out["eq"][name] = (args, sp.lambdify(args, q.expr, modules="math"))
    for c in sh.checks:
        args = sorted(c.cond.free_symbols, key=lambda s: s.name)
        out["check"].append((args, sp.lambdify(args, c.cond, modules="math")))
    for s in sh.suggests:
        out["suggest"].append(_prepare_suggest(sh, s))
    spec._compiled = out


def expand_inputs(sh, expr):
    """Ausdruck vollständig in Eingaben (given/part/assume) ausdrücken. Überschreibbare
    Rechengrößen bleiben als Eingabe stehen (ihr Wert kann direkt eingegeben sein)."""
    defs = {q.symbol: q.expr for q in sh.quantities.values()
            if q.kind == "eq" and not q.overridable}
    for _ in range(len(defs) + 1):
        hit = expr.free_symbols & set(defs)
        if not hit:
            return expr
        expr = expr.xreplace({s: defs[s] for s in hit})
    raise calcsheet.TemplateError("Zirkuläre Gleichungen")


def _prepare_suggest(sh, s):
    """Symbolische Umstellung: Ergebnisgröße(Eingaben) = Ziel, nach var aufgelöst."""
    lhs = expand_inputs(sh, s.expr).xreplace({t: s.var for t in s.tie})
    goal = expand_inputs(sh, s.goal).xreplace({t: s.var for t in s.tie})
    sols = sp.solve(sp.Eq(lhs, goal), s.var)
    fns = []
    for sol in sols:
        args = sorted(sol.free_symbols, key=lambda x: x.name)
        fns.append((args, sp.lambdify(args, sol, modules="cmath")))
    expr_args = sorted(lhs.free_symbols, key=lambda x: x.name)
    goal_args = sorted(goal.free_symbols, key=lambda x: x.name)
    return {"solutions": sols, "fns": fns,
            "expr": (expr_args, sp.lambdify(expr_args, lhs, modules="math")),
            "goal": (goal_args, sp.lambdify(goal_args, goal, modules="math"))}


def _call(pair, env):
    args, fn = pair
    vals = [env.get(a) for a in args]
    if None in vals:
        return None
    try:
        return fn(*vals)
    except (ZeroDivisionError, ValueError, OverflowError):
        return None


def _solve(inst, sug, solver, env):
    sh = inst.spec.sheet
    q = sh.q(sug.var)
    goal = _call(solver["goal"], env)
    missing = sorted({a for args, _ in solver["fns"] for a in args if env.get(a) is None}
                     | {a for a in solver["goal"][0] if env.get(a) is None},
                     key=lambda a: a.name)
    if missing:
        names = ", ".join(f"{sh.q(a).label} ({a.name})" for a in missing)
        return SuggestResult(sug, None, None, q.series, goal, None,
                             note=f"nicht lösbar: es fehlt {names}")
    if not solver["fns"]:
        return SuggestResult(sug, None, None, q.series, goal, None,
                             note="nicht lösbar: die Gleichung lässt sich nicht nach "
                                  f"{sug.var.name} umstellen")
    cands = []                                           # (Wert, Index der Lösung)
    failed = False
    for i, pair in enumerate(solver["fns"]):
        v = _call(pair, env)
        if v is None:
            failed = True
            continue
        v = complex(v)
        if abs(v.imag) <= 1e-9 * (abs(v.real) + 1e-30):
            cands.append((v.real, i))
    pos = [c for c in cands if c[0] > 0]
    if not cands:
        note = ("nicht lösbar: die Rechnung teilt mit diesen Eingaben durch null"
                if failed else "nicht lösbar: mit diesen Eingaben gibt es keine reelle Lösung")
        return SuggestResult(sug, None, None, q.series, goal, None, note=note)
    if not pos:
        return SuggestResult(sug, max(cands)[0], None, q.series, goal, None,
                             note="nur mit negativem Wert erreichbar — Ziel ohne dieses "
                                  "Bauteil schon überschritten")
    cur = env.get(sug.var)
    exact, idx = min(pos, key=lambda c: abs(math.log(c[0] / cur)) if cur and cur > 0 else c[0])
    snapped = eseries.nearest_e(exact, q.series) if q.series else exact
    env2 = dict(env)
    env2[sug.var] = snapped
    for t in sug.tie:
        env2[t] = snapped
    reached = _call(solver["expr"], env2)
    return SuggestResult(sug, exact, snapped, q.series, goal, reached,
                         solution=sp.Eq(sug.var, solver["solutions"][idx]))
