"""
calcunits.py - Einheiten der Rechnungen: Pint für Bedeutung, SI-Floats zum Rechnen.

Jede Größe einer Rechnung trägt eine Anzeige-Einheit („pF“, „kΩ“, „mA“). Pint liefert
daraus zwei Dinge:
  - den Faktor nach SI (`to_si`, `from_si`) — gerechnet wird intern in SI-Floats,
    damit das Live-Neurechnen schnell bleibt (lambdify, kein Pint im Rechenpfad);
  - die Dimension (`dimension`) — die Rechen-Engine prüft damit JEDE Gleichung
    einmal beim Anlegen (`dim_of`). Eine dimensionsfalsche Formel ist ein Fehler
    der Vorlage, keine falsche Zahl.

Eingaben wie „12 pF“, „4,7 kΩ“, „0.5“ liest `parse` (deutsches Komma erlaubt).
`fmt` formatiert einen SI-Wert in der Anzeige-Einheit (deutsches Komma).
"""
import functools
import math

import sympy as sp

# Interner Schalter (Define): signifikante Stellen der Zahlenausgabe in Rechnungen.
SIG_DIGITS = 4

# Ohm-Schreibweisen, die Pint nicht kennt (Ω als Zeichen).
_ALIASES = {"Ω": "ohm", "µ": "u", "°C": "degC"}


@functools.lru_cache(maxsize=1)
def ureg():
    """Pint-Registry (einmal je Prozess, ~1 s Ladezeit — daher lazy)."""
    import pint
    return pint.UnitRegistry()


def _pint_unit(unit):
    u = (unit or "").strip()
    for k, v in _ALIASES.items():
        u = u.replace(k, v)
    return u or "dimensionless"


@functools.lru_cache(maxsize=None)
def si_factor(unit):
    """Faktor Anzeige-Einheit -> SI (pF -> 1e-12). Dimensionslos -> 1 (auch %/ppm)."""
    q = ureg().Quantity(1.0, _pint_unit(unit)).to_base_units()
    return float(q.magnitude)


def to_si(value, unit):
    return None if value is None else float(value) * si_factor(unit)


def from_si(value, unit):
    return None if value is None else float(value) / si_factor(unit)


@functools.lru_cache(maxsize=None)
def dimension(unit):
    """Dimension einer Einheit als sortiertes Tupel ((Basisdimension, Exponent), …);
    dimensionslos -> ()."""
    dims = ureg().parse_units(_pint_unit(unit)).dimensionality
    return _norm({k: sp.Rational(v) for k, v in dims.items()})


def _norm(d):
    return tuple(sorted((k, v) for k, v in d.items() if v != 0))


def dim_text(dim):
    """Lesbare Dimension für Fehlermeldungen."""
    if not dim:
        return "dimensionslos"
    return " · ".join(f"{k}^{v}" if v != 1 else k for k, v in dim)


class DimensionError(ValueError):
    """Eine Gleichung der Vorlage passt in den Einheiten nicht zusammen."""


# Funktionen, deren Ergebnis die Dimension ihrer (gleich dimensionierten) Argumente hat.
_SAME_DIM_FUNCS = (sp.Abs, sp.Max, sp.Min, sp.ceiling, sp.floor, sp.sign)


def dim_of(expr, dims_by_symbol):
    """Dimension eines SymPy-Ausdrucks (rekursiv). `dims_by_symbol`: Symbol -> Dimension.
    Wirft DimensionError, wenn Summanden, Vergleiche oder Funktionsargumente nicht
    zusammenpassen. Relationen (<=, ==) sind dimensionslos (Wahrheitswert)."""
    if isinstance(expr, sp.Symbol):
        if expr not in dims_by_symbol:
            raise DimensionError(f"Unbekannte Größe {expr}")
        return dims_by_symbol[expr]
    if expr.is_number:
        return ()
    if isinstance(expr, sp.Mul):
        acc = {}
        for a in expr.args:
            for k, v in dim_of(a, dims_by_symbol):
                acc[k] = acc.get(k, 0) + v
        return _norm(acc)
    if isinstance(expr, sp.Pow):
        base, exp = expr.args
        bd = dim_of(base, dims_by_symbol)
        if exp.is_number:
            return _norm({k: v * sp.nsimplify(exp) for k, v in bd})
        if bd or dim_of(exp, dims_by_symbol):
            raise DimensionError(f"Potenz mit Einheit im Exponenten: {expr}")
        return ()
    if isinstance(expr, (sp.Add, *_SAME_DIM_FUNCS)) or isinstance(expr, sp.Piecewise):
        parts = ([a for a, _c in expr.args] if isinstance(expr, sp.Piecewise)
                 else list(expr.args))
        ds = {dim_of(a, dims_by_symbol) for a in parts if not a.is_number}
        if len(ds) > 1:
            raise DimensionError(
                f"Unverträgliche Einheiten in {expr}: " + " vs. ".join(dim_text(d) for d in ds))
        return ds.pop() if ds else ()
    if isinstance(expr, sp.core.relational.Relational):
        l, r = dim_of(expr.lhs, dims_by_symbol), dim_of(expr.rhs, dims_by_symbol)
        if l != r and not (expr.lhs.is_number or expr.rhs.is_number):
            raise DimensionError(f"Vergleich unverträglicher Einheiten: {expr}")
        return ()
    if isinstance(expr, (sp.And, sp.Or, sp.Not)):
        for a in expr.args:
            dim_of(a, dims_by_symbol)
        return ()
    if isinstance(expr, sp.Function):                 # exp, log, sin …: dimensionslos
        for a in expr.args:
            if dim_of(a, dims_by_symbol):
                raise DimensionError(f"{expr.func} braucht ein dimensionsloses Argument: {expr}")
        return ()
    raise DimensionError(f"Ausdruck nicht prüfbar: {expr}")


def parse(text, unit):
    """Benutzereingabe -> SI-Float. „12 pF“, „12p“, „4,7 kΩ“, „12“ (= Anzeige-Einheit).
    None bei leerer/ungültiger Eingabe."""
    t = str(text or "").strip().replace(",", ".")
    if not t:
        return None
    try:
        return to_si(float(t), unit)                    # nackte Zahl = Anzeige-Einheit
    except ValueError:
        pass
    try:
        q = ureg().Quantity(_pint_unit(t))
        target = ureg().Quantity(1.0, _pint_unit(unit))
        if q.dimensionality != target.dimensionality:
            return None
        return float(q.to_base_units().magnitude)
    except Exception:
        return None


def fmt(value_si, unit, digits=SIG_DIGITS):
    """SI-Wert in der Anzeige-Einheit, signifikant gerundet, deutsches Komma."""
    if value_si is None:
        return "—"
    if isinstance(value_si, bool):
        return "ja" if value_si else "nein"
    v = from_si(value_si, unit)
    if v == 0 or not math.isfinite(v):
        txt = f"{v:g}"
    else:
        mag = math.floor(math.log10(abs(v)))
        dec = max(0, digits - 1 - mag)
        txt = f"{round(v, dec):.{dec}f}"
        if "." in txt:
            txt = txt.rstrip("0").rstrip(".")
    txt = txt.replace(".", ",")
    return f"{txt} {unit}".strip() if unit else txt
