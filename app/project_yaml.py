"""
project_yaml.py - Lesen + kommentar-erhaltendes Schreiben von project.cix.

project.cix ist stark kommentiert (Decision-Log). Ohne ruamel würde ein PyYAML-
Dump alle Kommentare vernichten. Darum werden Werte ZEILENBASIERT und einrückungs-
bewusst gesetzt: `set_path(keys, value)` navigiert die Schlüsselkette (je Ebene
2-Space-Einrückung) und ersetzt/fügt genau ein Skalarfeld ein (eine kleine Abbildung
wird als eine Zeile `{a: 1, b: 2}` geschrieben und ersetzt auch eine Blockform). Kommentare,
Reihenfolge und der Rest der Datei bleiben Byte-für-Byte.

Features:
  - Inline-Kommentare am ersetzten Skalar bleiben erhalten.
  - Mehrzeilige Werte werden als Block-Skalar (`|`) geschrieben; ein vorhandener
    mehrzeiliger Block (`>`/`|`) wird beim Ersetzen vollständig entfernt.
  - Fehlende Zwischen-/Blattschlüssel werden minimal angelegt.
  - Listen: Elemente ersetzen (`set_list_item`), anhängen (`append_list_item`,
    legt Schlüssel/Blockform bei Bedarf an) und entfernen (`remove_list_item`).

Beispiele:
  set_mode_field(p, "N5", "MAC_INTERFACE", "choice", "MII")   # instances/N5/modes/MAC_INTERFACE/choice
  set_path(p, ["power", "v_tol_default"], 0.1)
  set_path(p, ["power", "rail_voltages", "Vin"], 15.0)
"""
import re

import yaml

import paths  # noqa: F401  (Suchpfad: yamlio)
import yamlio


def read(path):
    return yamlio.load(path) or {}


def _lead(s):
    return len(s) - len(s.lstrip(" "))


def _key(s):
    """Mapping-Schlüssel einer Zeile (vor dem ersten ':'), Inline-Kommentare egal. Ein
    Schlüssel in Anführungszeichen darf selbst ':' enthalten ("Lib:Bauteil": …)."""
    t = s.strip()
    if not t or t.startswith("#") or ":" not in t:
        return None
    m = re.match(r'^"((?:[^"\\]|\\.)*)"\s*:', t)
    if m:
        return m.group(1).replace('\\"', '"').replace("\\\\", "\\")
    return t.split(":", 1)[0].strip()


def _fmt_key(key):
    """Schlüssel für eine neue Zeile: schlicht, solange er nur aus Buchstaben, Ziffern
    und _ - . besteht, sonst in Anführungszeichen (Bauteilnamen 'Lib:Name(Bauform)')."""
    key = str(key)
    return key if re.fullmatch(r"[A-Za-z0-9_.\-]+", key) else _fmt(key)


def _fmt(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):                  # kleine Abbildung in EINER Zeile: {a: 1, b: 2}
        return "{" + ", ".join(f"{_fmt_key(k)}: {_fmt(v)}" for k, v in value.items()) + "}"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _emit_field(key, value, indent):
    """Feldzeile(n) bauen: mehrzeilig -> Block-Skalar '|', sonst Skalar."""
    if isinstance(value, str) and "\n" in value:
        out = [" " * indent + f"{_fmt_key(key)}: |"]
        for ln in value.split("\n"):
            out.append(" " * (indent + 2) + ln)
        return out
    return [" " * indent + f"{_fmt_key(key)}: {_fmt(value)}"]


def _inline_comment(line):
    """Trailing '# …' einer Skalarzeile (nur wenn außerhalb von Quotes)."""
    in_q = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_q = not in_q
        elif ch == "#" and not in_q and i > 0 and line[i - 1] == " ":
            return line[i:].rstrip()
    return ""


def _write(path, lines):
    text = "\n".join(lines)
    if not text.endswith("\n"):
        text += "\n"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def set_path(path, keys, value):
    """Skalar unter der Schlüsselkette `keys` setzen (2-Space-Ebenen).
    Rückgabe: 'updated' | 'added'."""
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    n = len(lines)

    def block_end(start, indent):
        j = start + 1
        while j < n:
            s = lines[j]
            if s.strip() and not s.lstrip().startswith("#") and _lead(s) <= indent:
                return j
            j += 1
        return n

    lo, hi = 0, n
    for depth, k in enumerate(keys):
        indent = 2 * depth
        idx = next((i for i in range(lo, hi)
                    if _key(lines[i]) == k and _lead(lines[i]) == indent), None)
        if idx is None:                                   # Rest der Kette neu anlegen
            while hi > lo and not lines[hi - 1].strip():  # vor Leerzeilen am Blockende
                hi -= 1
            block = []
            for d, kk in enumerate(keys[depth:-1]):
                block.append(" " * (indent + 2 * d) + f"{_fmt_key(kk)}:")
            block += _emit_field(keys[-1], value, indent + 2 * (len(keys) - 1 - depth))
            lines[hi:hi] = block
            _write(path, lines)
            return "added"
        if depth == len(keys) - 1:                        # Blatt gefunden -> ersetzen
            end = idx + 1
            while end < hi and lines[end].strip() and _lead(lines[end]) > indent:
                end += 1                                   # mehrzeiligen Block mitnehmen
            new = _emit_field(k, value, indent)
            if end == idx + 1 and len(new) == 1:           # Inline-Kommentar retten
                c = _inline_comment(lines[idx])
                if c:
                    new[0] = new[0] + "  " + c
            lines[idx:end] = new
            _write(path, lines)
            return "updated"
        if lines[idx].split("#", 1)[0].strip().endswith(("{}", "[]")):
            lines[idx] = " " * indent + f"{_fmt_key(k)}:"  # leeres Inline-Dict -> Block
        lo, hi = idx + 1, block_end(idx, indent)          # eine Ebene tiefer
    return "updated"


def set_list_item(path, keys, index, value):
    """Das `index`-te '- '-Listenelement unter der Schlüsselkette `keys` ersetzen
    (z.B. inputs/pin_maps). Kommentare, Reihenfolge und Rest bleiben erhalten.
    Rückgabe: 'updated' | 'missing' (Kette/Index nicht gefunden)."""
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    n = len(lines)

    lo, hi = 0, n
    for depth, k in enumerate(keys):                      # zur Listen-Schlüsselzeile navigieren
        indent = 2 * depth
        idx = next((i for i in range(lo, hi)
                    if _key(lines[i]) == k and _lead(lines[i]) == indent), None)
        if idx is None:
            return "missing"
        j = idx + 1                                       # Block dieses Schlüssels eingrenzen
        while j < n and (not lines[j].strip()
                         or lines[j].lstrip().startswith("#")
                         or _lead(lines[j]) > indent):
            j += 1
        lo, hi = idx + 1, j

    items = [i for i in range(lo, hi) if lines[i].lstrip().startswith("- ")]
    if index >= len(items):
        return "missing"
    li = items[index]
    lead = _lead(lines[li])
    new = " " * lead + f"- {_fmt(value)}"
    c = _inline_comment(lines[li])                        # Inline-Kommentar retten
    if c:
        new += "  " + c
    lines[li] = new
    _write(path, lines)
    return "updated"


def _list_span(lines, keys):
    """Zur Listen-Schlüsselzeile navigieren. Rückgabe: (idx der Schlüsselzeile,
    lo, hi des Blocks darunter) oder None, wenn die Kette nicht existiert."""
    n = len(lines)
    lo, hi, idx = 0, n, None
    for depth, k in enumerate(keys):
        indent = 2 * depth
        idx = next((i for i in range(lo, hi)
                    if _key(lines[i]) == k and _lead(lines[i]) == indent), None)
        if idx is None:
            return None
        j = idx + 1                                       # Block dieses Schlüssels eingrenzen
        while j < n and (not lines[j].strip()
                         or lines[j].lstrip().startswith("#")
                         or _lead(lines[j]) > indent):
            j += 1
        lo, hi = idx + 1, j
    return idx, lo, hi


def append_list_item(path, keys, value):
    """Ein '- '-Element an die Liste unter `keys` ANHÄNGEN (z.B. inputs/pin_maps).
    Deckt die drei Fälle ab, die in einer gepflegten project.cix vorkommen:
    Liste mit Einträgen (dahinter einfügen), leere Inline-Liste `[]` (in Blockform
    umschreiben) und fehlender Schlüssel (Kette anlegen). Kommentare bleiben
    erhalten. Rückgabe: 'appended' | 'added'."""
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().split("\n")

    span = _list_span(lines, keys)
    if span is None:                                      # Schlüssel(kette) fehlt -> anlegen
        return set_block(path, keys, [value])

    idx, lo, hi = span
    indent = 2 * (len(keys) - 1)
    items = [i for i in range(lo, hi) if lines[i].lstrip().startswith("- ")]
    if items:                                             # hinter den letzten Eintrag
        lead = _lead(lines[items[-1]])
        lines.insert(items[-1] + 1, " " * lead + f"- {_fmt(value)}")
    else:                                                 # leere Liste: '[]'/leer ersetzen
        c = _inline_comment(lines[idx])
        head = " " * indent + f"{keys[-1]}:" + ("  " + c if c else "")
        lines[idx:idx + 1] = [head, " " * (indent + 2) + f"- {_fmt(value)}"]
    _write(path, lines)
    return "appended"


def remove_list_item(path, keys, index):
    """Das `index`-te '- '-Element unter `keys` entfernen. Bleibt die Liste leer
    zurück, wird sie als `[]` geschrieben (sonst stünde ein Schlüssel ohne Wert da,
    was als null geparst würde). Rückgabe: 'removed' | 'missing'."""
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().split("\n")

    span = _list_span(lines, keys)
    if span is None:
        return "missing"
    idx, lo, hi = span
    items = [i for i in range(lo, hi) if lines[i].lstrip().startswith("- ")]
    if index >= len(items):
        return "missing"
    del lines[items[index]]
    if len(items) == 1:                                   # war der letzte Eintrag
        c = _inline_comment(lines[idx])
        indent = 2 * (len(keys) - 1)
        lines[idx] = " " * indent + f"{keys[-1]}: []" + ("  " + c if c else "")
    _write(path, lines)
    return "removed"


def _block_end(lines, start, indent):
    """Index nach dem Block, der bei `start` beginnt (alle tiefer/leer/Kommentar-
    Zeilen gehören dazu; die erste Zeile mit indent <= `indent` beendet ihn)."""
    j = start + 1
    while j < len(lines):
        s = lines[j]
        if s.strip() and not s.lstrip().startswith("#") and _lead(s) <= indent:
            return j
        j += 1
    return len(lines)


def set_block(path, keys, value):
    """Den GESAMTEN Block unter der Schlüsselkette `keys` durch eine frische YAML-
    Serialisierung von `value` ersetzen — für APP-VERWALTETE Strukturen (Listen/Dicts
    wie intrinsic_safety.interfaces), die nicht von Hand kommentiert werden. Kommentare
    und Zeilen AUSSERHALB des Blocks bleiben erhalten; der Block-Inhalt wird neu
    geschrieben. Rückgabe: 'updated' | 'added'."""
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    n = len(lines)
    key = keys[-1]
    leaf_indent = 2 * (len(keys) - 1)
    if value in ([], {}, None):                           # leer -> kompakt inline
        body = [" " * leaf_indent + f"{key}: " + ("[]" if value == [] else "{}" if value == {} else "")]
        body[0] = body[0].rstrip()
    else:
        dumped = yaml.safe_dump(value, default_flow_style=False, sort_keys=False,
                                allow_unicode=True).rstrip("\n").split("\n")
        body = [" " * leaf_indent + f"{key}:"] + [" " * (leaf_indent + 2) + ln for ln in dumped]

    lo, hi = 0, n
    for depth, k in enumerate(keys):
        indent = 2 * depth
        idx = next((i for i in range(lo, hi)
                    if _key(lines[i]) == k and _lead(lines[i]) == indent), None)
        if idx is None:                                   # Rest der Kette + Block neu anlegen
            block = [" " * (indent + 2 * d) + f"{kk}:" for d, kk in enumerate(keys[depth:-1])]
            block += body
            lines[hi:hi] = block
            _write(path, lines)
            return "added"
        if depth == len(keys) - 1:                        # Ziel-Block gefunden -> ersetzen
            end = _block_end(lines, idx, indent)
            lines[idx:end] = body
            _write(path, lines)
            return "updated"
        lo, hi = idx + 1, _block_end(lines, idx, indent)
    return "updated"


def _content_end(lines, start, end):
    """Blockende ohne die Kommentar-/Leerzeilen am Schluss — die gehören dem, was folgt,
    und bleiben beim Entfernen stehen."""
    while end > start + 1 and (not lines[end - 1].strip()
                               or lines[end - 1].lstrip().startswith("#")):
        end -= 1
    return end


def remove_block(path, keys):
    """Den Block unter der Schlüsselkette `keys` samt Unterzeilen entfernen (für app-
    verwaltete Strukturen wie calculations.<id>). Wird der Elternblock dadurch leer, fällt
    er mit weg. Rückgabe: True, wenn etwas entfernt wurde."""
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    lo, hi, idx, parents = 0, len(lines), None, []
    for depth, k in enumerate(keys):
        indent = 2 * depth
        idx = next((i for i in range(lo, hi)
                    if _key(lines[i]) == k and _lead(lines[i]) == indent), None)
        if idx is None:
            return False
        parents.append((idx, indent))
        lo, hi = idx + 1, _block_end(lines, idx, indent)
    end = _content_end(lines, idx, _block_end(lines, idx, 2 * (len(keys) - 1)))
    del lines[idx:end]
    for pidx, pindent in reversed(parents[:-1]):          # leere Elternblöcke mit entfernen
        pend = _content_end(lines, pidx, _block_end(lines, pidx, pindent))
        if any(ln.strip() and not ln.lstrip().startswith("#") for ln in lines[pidx + 1:pend]):
            break
        del lines[pidx:pend]
    _write(path, lines)
    return True


def set_mode_field(path, ic, mode, field, value):
    """instances[ic].modes[mode].<field> = value (Kommentare bleiben erhalten)."""
    return set_path(path, ["instances", ic, "modes", mode, field], value)

