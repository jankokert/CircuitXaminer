"""
pulsonix_ssl.py - Pins und Wicklungen aus einer Pulsonix-Symbol-Library (.ssl).

Die .ssl ist eine OLE-Datei; jedes Symbol steht in einem eigenen Strom als kleines
Schaltplan-Dokument (`CScmSymDesign`) im Schema-Stand des letzten Speicherns. Wie bei den
Footprints (capabilities/layout/pulsonix_pfl.py) werden nur einzelne Datensätze an ihrer
Gestalt erkannt, nicht das ganze Dokument:

  Pin     x, y (i32, 10 nm), 0, Stil (u16), GAP[Stand] Byte, Pin-Name. Der Name ist ein
          Pulsonix-String (Kennung, Länge, UTF-16) oder in alten Ständen Länge + 8-Bit-
          Text. Die Klasse des Datensatzes (Tag vor dem Besitzer) muss die der Pins sein.
  Punkt   einer Linie oder eines Bogens (`CShapeSegment`): [Tag] Besitzer (u16, die Form),
          4 Byte 0, x, y, dann Bogenangaben. Die Punkte einer Form tragen denselben
          Besitzer.

Wicklungen: Formen, die einen Punkt teilen, hängen zusammen; ein Pin hängt an einer
Form, wenn ein Punkt auf seinem Anschluss liegt. Ein Zusammenhang mit genau zwei Pins ist
eine Verbindung im Symbol - bei Drosseln und Übertragern die Wicklung. `windings` ist
nur gesetzt, wenn jeder Pin in genau einer solchen Verbindung liegt (sonst ist das
Symbol nicht eindeutig: Mittelanzapfung, Linie knapp neben dem Pin).

    python pulsonix_ssl.py <datei.ssl | Ordner> [Symbol]
"""
from __future__ import annotations

import collections
import glob
import os
import re
import struct
import sys

GAP = {5765: 12, 5803: 12, 5852: 12, 5916: 14, 6055: 16,
       7008: 20, 7056: 20, 7107: 20, 7212: 20}     # an diesen Ständen geprüft
_STRING = b"\xff\xfe\xff"
_NEW_NAME = re.compile(rb"\xff\xfe\xff([\x01-\x40])((?:[\x20-\x7e]\x00)+)", re.S)
_OWNED = re.compile(rb"([\x01-\xff])\x80\x03\x00", re.S)      # Klassen-Tag + Besitzer Dokument
_POINT = re.compile(rb"(?=([\x04-\xff][\x00-\x7f])\x00\x00\x00\x00(.{4})(.{4}))", re.S)
_COORD_MAX = 200_000_000


def _name(d: bytes) -> str:
    p = d.find(_STRING, 20)
    return d[p + 4:p + 4 + 2 * d[p + 3]].decode("utf-16-le", "replace") if p > 0 else ""


def _name_candidates(d: bytes, start: int):
    """(Position des Strings, Text) ab `start`: neue Strings, sonst alte 8-Bit-Strings."""
    out = []
    for m in _NEW_NAME.finditer(d, start):
        n = m.group(1)[0]
        if len(m.group(2)) >= 2 * n:
            out.append((m.start(), m.group(2)[:2 * n].decode("utf-16-le")))
    if out:
        return out
    for i in range(start, len(d) - 1):
        n = d[i]
        if 1 <= n <= 64 and i + 1 + n <= len(d) and all(0x20 <= c < 0x7F for c in d[i + 1:i + 1 + n]):
            out.append((i, d[i + 1:i + 1 + n].decode("latin-1")))
    return out


def _pins(d: bytes, gap: int) -> list[dict]:
    p0 = d.find(b"CPadArray")
    if p0 < 0:
        return []
    m0 = _OWNED.search(d, p0, p0 + 60)
    tags = {m0.group(1)[0]} if m0 else {0x3D, 0x3E}
    out = []
    for h, name in _name_candidates(d, p0):
        st = h - gap - 2                                 # Stil
        if st < 9 or d[st - 1] != 0:
            continue
        style = struct.unpack_from("<H", d, st)[0]
        x, y = struct.unpack_from("<ii", d, st - 9)
        if not (0 < style < 0x8000 and abs(x) < _COORD_MAX and abs(y) < _COORD_MAX) \
                or (x, y) == (0, 0):
            continue
        owned = list(_OWNED.finditer(d, max(0, st - 9 - 160), st - 9))
        if owned and owned[-1].group(1)[0] in tags:
            out.append({"name": name, "x": x, "y": y})
    return out


def _shapes(d: bytes) -> dict[int, list[tuple[int, int]]]:
    """{Besitzer: [Punkte]} der Linien und Bögen."""
    a = max(d.find(b"CShapeSegment"), d.find(b"CSegment"))
    if a < 0:
        return {}
    b = d.find(b"CPadArray", a)
    by = collections.defaultdict(list)
    for m in _POINT.finditer(d, a, b if b > a else len(d)):
        x, y = struct.unpack("<ii", m.group(2) + m.group(3))
        if (x, y) != (0, 0) and abs(x) < _COORD_MAX and abs(y) < _COORD_MAX:
            by[struct.unpack("<H", m.group(1))[0]].append((x, y))
    return {o: pts for o, pts in by.items() if len(pts) >= 2}


def connections(pins: list[dict], shapes: dict) -> list[set[str]]:
    """Pin-Gruppen, die über Formen zusammenhängen (nur Gruppen mit Pins)."""
    parent = {}

    def find(a):
        while parent.setdefault(a, a) != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for owner, pts in shapes.items():
        for pt in pts:
            parent[find(("s", owner))] = find(("p", pt))
    groups = collections.defaultdict(set)
    for p in pins:
        key = ("p", (p["x"], p["y"]))
        if key in parent:
            groups[find(key)].add(p["name"])
    return list(groups.values())


def read_symbol(data: bytes) -> dict | None:
    """Ein Symbol-Strom -> {name, schema, pins, windings} (windings = [[Pin, Pin] …] oder
    None, wenn das Symbol keine eindeutigen Zweipol-Verbindungen hat); {name, schema,
    unread} für einen nicht geprüften Stand; None, wenn der Strom kein Symbol ist."""
    if data[10:23] != b"CScmSymDesign":
        return None
    schema = struct.unpack_from("<H", data, 6)[0]
    name = _name(data)
    if schema not in GAP:
        return {"name": name, "schema": schema, "unread": True}
    pins = _pins(data, GAP[schema])
    groups = connections(pins, _shapes(data))
    names = [p["name"] for p in pins]
    two = [sorted(g) for g in groups if len(g) == 2]
    complete = bool(two) and sorted(n for g in two for n in g) == sorted(names) \
        and len(set(names)) == len(names)
    return {"name": name, "schema": schema,
            "pins": [{"name": p["name"], "x": p["x"] * 1e-5, "y": p["y"] * 1e-5} for p in pins],
            "windings": sorted(two) if complete else None}


def read_library(path: str) -> dict[str, dict]:
    """{Symbolname: Symbol} einer .ssl."""
    import olefile
    out = {}
    with olefile.OleFileIO(path) as ole:
        for entry in ole.listdir():
            if len(entry) != 1 or entry[0][:1] < " ":
                continue
            sym = read_symbol(ole.openstream(entry).read())
            if sym is not None:
                sym["library"] = os.path.basename(path)
                out[sym["name"] or entry[0]] = sym
    return out


def read_folders(folders) -> dict[str, dict]:
    """Alle .ssl der Ordner; ein Name, der mehrfach vorkommt, gilt aus der ersten Datei."""
    out = {}
    for folder in folders:
        for path in sorted(glob.glob(os.path.join(folder, "*.ssl"))):
            for name, sym in read_library(path).items():
                out.setdefault(name, sym)
    return out


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    lib = read_folders([argv[0]]) if os.path.isdir(argv[0]) else read_library(argv[0])
    names = [argv[1]] if len(argv) > 1 else sorted(lib)
    for n in names:
        s = lib.get(n)
        if s is None:
            print(f"{n}: nicht gefunden")
        elif s.get("unread"):
            print(f"{n}: Schema {s['schema']} nicht gelesen")
        elif s["windings"] or len(names) == 1:
            w = ", ".join("–".join(p) for p in s["windings"] or []) or "—"
            print(f"{n}: {len(s['pins'])} Pins, Verbindungen {w}")
    print(f"{len(lib)} Symbole, {sum(1 for s in lib.values() if s.get('windings'))} mit "
          f"eindeutigen Zweipol-Verbindungen")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
