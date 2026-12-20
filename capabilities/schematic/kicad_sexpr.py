"""
kicad_sexpr.py - S-Ausdrücke der KiCad-Dateien (.kicad_sch, .kicad_pcb, .kicad_sym) lesen.

Ein Knoten ist eine Liste `[kopf, arg1, arg2, …]`; Argumente sind Zeichenketten (Atome
und "…"-Strings gleichermaßen) oder Unterknoten. Anders als im EDIF (edif.py) tragen
KiCad-Strings Backslash-Escapes (\\" \\\\ \\n) — deshalb ein eigener Tokenizer.

Zugriff nur über die kleinen Helfer (`kid`, `kids`, `arg`, `num`, `flag`), damit die
Leser unabhängig vom Layout der Datei bleiben (KiCad 10 schreibt mit Tabulatoren und
anderer Zeilenaufteilung als KiCad 7; der Baum ist derselbe).

Geparst wird je Datei EINMAL (Cache über Pfad + mtime + Größe).
"""
from __future__ import annotations

import os
import re

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)
_ESC = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}
_ESC_RE = re.compile(r"\\(.)", re.S)


class SexprError(ValueError):
    pass


def _unescape(s: str) -> str:
    return _ESC_RE.sub(lambda m: _ESC.get(m.group(1), m.group(1)), s) if "\\" in s else s


def parse(text: str) -> list:
    """Text -> Wurzelknoten (der erste Ausdruck der Datei)."""
    stack: list = [[]]
    pos, n = 0, len(text)
    match = _TOKEN.match
    while pos < n:
        m = match(text, pos)
        if not m:
            if text[pos:].strip():
                raise SexprError(f"unlesbar ab Zeichen {pos}: {text[pos:pos + 40]!r}")
            break
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            if len(stack) < 2:
                raise SexprError(f"überzählige ')' bei Zeichen {pos}")
            node = stack.pop()
            stack[-1].append(node)
        elif m.group(3) is not None:
            stack[-1].append(_unescape(m.group(3)))
        else:
            stack[-1].append(m.group(4))
    if len(stack) != 1:
        raise SexprError("Datei endet mitten in einem Ausdruck (fehlende ')')")
    if not stack[0]:
        raise SexprError("leere Datei")
    return stack[0][0]


_CACHE: dict = {}


def parse_file(path: str) -> list:
    key = os.path.abspath(path)
    st = os.stat(key)
    stamp = (st.st_mtime, st.st_size)
    hit = _CACHE.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    with open(key, encoding="utf-8") as fh:
        tree = parse(fh.read())
    _CACHE[key] = (stamp, tree)
    return tree


# --- Zugriff ------------------------------------------------------------------------

def is_node(x) -> bool:
    return isinstance(x, list) and bool(x)


def head(node) -> str | None:
    return node[0] if is_node(node) else None


def kids(node, name: str | None = None) -> list:
    """Unterknoten (mit Kopf `name`)."""
    return [k for k in node[1:] if is_node(k) and (name is None or k[0] == name)]


def kid(node, name: str):
    """Erster Unterknoten mit Kopf `name`, sonst None."""
    if not node:
        return None
    for k in node[1:]:
        if is_node(k) and k[0] == name:
            return k
    return None


def arg(node, i: int = 0, default=None):
    """i-tes Atom-Argument (Unterknoten übersprungen)."""
    if not node:
        return default
    atoms = [a for a in node[1:] if not is_node(a)]
    return atoms[i] if i < len(atoms) else default


def num(node, i: int = 0, default=None):
    v = arg(node, i)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def kid_arg(node, name: str, i: int = 0, default=None):
    return arg(kid(node, name), i, default)


def flag(node, name: str) -> bool | None:
    """Ja/Nein-Merkmal, in beiden Schreibweisen: altes Atom `hide` bzw. `(hide)` und
    neues `(hide yes|no)`. None = nicht angegeben."""
    if not node:
        return None
    for a in node[1:]:
        if a == name:
            return True
        if is_node(a) and a[0] == name:
            v = arg(a)
            return v is None or v == "yes"
    return None


def at(node):
    """(at x y [winkel]) -> (x, y, winkel) in mm/Grad, sonst None."""
    a = kid(node, "at")
    if a is None:
        return None
    return num(a, 0, 0.0), num(a, 1, 0.0), num(a, 2, 0.0)


def xy_list(node) -> list:
    """(pts (xy x y) …) -> [(x, y), …]."""
    p = kid(node, "pts")
    return [(num(q, 0), num(q, 1)) for q in kids(p, "xy")] if p else []
