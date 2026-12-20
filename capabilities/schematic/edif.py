"""
edif.py - Minimaler, robuster EDIF-2.0.0-Parser (S-Expression -> verschachtelte Listen).

EDIF (Electronic Design Interchange Format) ist reiner S-Expression-Text:
Klammern, Atome (Symbole/Zahlen) und "quoted strings". Kein externer Lib-Bedarf
(SpyDrNet o.ä. sind netlist-orientiert und verwerfen die Schaltplan-Geometrie -
Wire-Pfade, Orientierung, Origin -, die wir gerade brauchen).

Ausgabe: geschachtelte Python-Listen; Atome als str, Strings als ("str", wert)
kann man nicht unterscheiden -> Strings behalten wir als eigenes Objekt `Str`,
damit '"1"' (Bezeichner-Text) von `1` (Atom) unterscheidbar bleibt.

Aufruf zum Testen: edif.py <datei.edf>
"""
import re
import sys


class Str(str):
    """Markiert ein aus "..." geparstes String-Literal (vs. blankes Atom)."""
    __slots__ = ()


_PERCENT = re.compile(r"%([0-9 ]+)%")


def unpercent(s):
    """EDIF-2.0.0-Escape INNERHALB eines String-Literals auflösen:
    `%<code> <code>…%` steht für die Zeichen mit diesen Codes. Pulsonix schreibt
    so jedes Zeichen, das im String selbst nicht vorkommen darf oder soll:
    `%37%` = '%' (`1%37%00` ist die Toleranz 1%00), `%34%` = '"' (das Anführungs-
    zeichen würde den String beenden), `%13 10%` = CR LF in mehrzeiligen Texten.
    Ein nackter '%' kann in einem EDIF-String nicht stehen — die Auflösung ist
    darum eindeutig. Codes außerhalb des Unicode-Bereichs bleiben unverändert
    stehen, statt den Import zu sprengen."""
    def sub(m):
        try:
            return "".join(chr(int(c)) for c in m.group(1).split())
        except ValueError:
            return m.group(0)
    return _PERCENT.sub(sub, s)


def tokenize(text):
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "(" or c == ")":
            yield c
            i += 1
        elif c == '"':                                 # String-Literal bis zum nächsten "
            j = i + 1                                  # EDIF 2.0.0 kennt KEIN Backslash-Escape
            while j < n and text[j] != '"':            # (Sonderzeichen als %int%); '\' ist wörtlich
                j += 1
            yield Str(unpercent(text[i + 1:j]))
            i = j + 1
        else:                                          # Atom bis zum nächsten Trenner
            j = i
            while j < n and text[j] not in ' \t\r\n()"':
                j += 1
            yield text[i:j]
            i = j


def read_file(path):
    """EDIF-Datei als Text lesen. Pulsonix exportiert in Windows-1252 (cp1252),
    nicht UTF-8: Sonderzeichen stehen als EINZEL-Byte (² = 0xB2, µ = 0xB5,
    Ü = 0xDC, ± = 0xB1, ä = 0xE4 ...). Früheres utf-8/errors='replace' hat jedes
    davon in U+FFFD ('�') verwandelt (z.B. Gruppentitel 'I²C' -> 'I�C'). cp1252
    ist ein Superset von Latin-1 und bildet jedes Byte verlustfrei ab."""
    return open(path, encoding="cp1252").read()


def parse_file(path):
    """EDIF-Datei lesen (read_file) und parsen."""
    return parse(read_file(path))


def parse(text):
    """Parst den GESAMTEN EDIF-Text in einen verschachtelten Listenbaum."""
    stack = [[]]
    for tok in tokenize(text):
        if tok == "(":
            new = []
            stack[-1].append(new)
            stack.append(new)
        elif tok == ")":
            stack.pop()
        else:
            stack[-1].append(tok)
    return stack[0][0]                                 # äußerstes (EDIF ...)


# ---- Navigations-Helfer -----------------------------------------------------

def head(node):
    """Erstes Element (der Knoten-Typ, z.B. 'instance') oder None."""
    return node[0] if isinstance(node, list) and node and isinstance(node[0], str) else None


def kids(node, name):
    """Alle direkten Kind-Knoten mit gegebenem Kopf-Namen."""
    return [c for c in node if isinstance(c, list) and head(c) == name]


def kid(node, name):
    """Erster direkter Kind-Knoten mit gegebenem Kopf-Namen (oder None)."""
    for c in node:
        if isinstance(c, list) and head(c) == name:
            return c
    return None


def find_all(node, name, out=None):
    """REKURSIV alle Knoten mit gegebenem Kopf-Namen (Tiefensuche)."""
    if out is None:
        out = []
    if isinstance(node, list):
        if head(node) == name:
            out.append(node)
        for c in node:
            if isinstance(c, list):
                find_all(c, name, out)
    return out


def unescape(s):
    """EDIF escapt Bezeichner, die nicht mit einem Buchstaben beginnen (z.B. Ziffer),
    mit vorangestelltem '&': `&3V3` -> `3V3`, `&1` -> `1`. Das '&' ist reine
    EDIF-Syntax und gehört nicht in den Namen. Nur ein FÜHRENDES '&' entfernen."""
    return s[1:] if isinstance(s, str) and s.startswith("&") else s


def display_text(v):
    """Anzeige-Text einer rename-/name-Nutzlast. Der steht entweder als blanker
    String da (`(rename LED_EN "LED_En")`) oder in einem Darstellungs-Knoten
    verpackt, sobald das CAD Position/Ausrichtung der Beschriftung mitgibt:
    `(rename LED_EN (stringDisplay "LED_En" (display ATTRIBUTE ...)))`. Beide
    Formen meinen denselben Namen - Pulsonix mischt sie in EINER Datei."""
    if isinstance(v, str):
        return unescape(v)
    if isinstance(v, list) and head(v) in ("stringDisplay", "name"):
        return display_text(v[1]) if len(v) > 1 else None
    return None


def name_of(node):
    """Bezeichner eines Knotens: (rename ID "Text") -> "Text"; (name X ...) -> X;
    blankes Atom -> Atom. Liefert den ANZEIGE-Namen (den String, falls vorhanden),
    EDIF-'&'-Escape entfernt."""
    if not isinstance(node, list) or len(node) < 2:
        return None
    a = node[1]
    if isinstance(a, list):
        h = head(a)
        if h == "rename":
            txt = display_text(a[2]) if len(a) > 2 else None
            if txt is not None:
                return txt
            return unescape(str(a[1])) if len(a) > 1 and isinstance(a[1], str) else None
        if h in ("name", "stringDisplay"):             # (name X ...) / (stringDisplay "X" ...)
            v = a[1] if len(a) > 1 else None
            if isinstance(v, str):
                return unescape(v)
            if isinstance(v, list):                    # verschachtelt, z.B. (name (stringDisplay "X"))
                return name_of(a)
            return None
        return None
    return unescape(str(a))


def rename_id(node):
    """Der TOKEN-Bezeichner (rename ID "Text") -> ID; sonst wie name_of."""
    if not isinstance(node, list) or len(node) < 2:
        return None
    a = node[1]
    if isinstance(a, list) and head(a) == "rename":
        return str(a[1])
    return name_of(node)


def first_pt(node):
    """Erster (pt X Y) irgendwo im Teilbaum -> (int, int) oder None."""
    if isinstance(node, list):
        if head(node) == "pt":
            return (int(node[1]), int(node[2]))
        for c in node:
            r = first_pt(c)
            if r:
                return r
    return None


if __name__ == "__main__":
    tree = parse_file(sys.argv[1])
    print("root:", head(tree), name_of(tree))
    libs = find_all(tree, "cell")
    print("cells:", len(libs))
    print("pages:", [name_of(p) for p in find_all(tree, "page")])
