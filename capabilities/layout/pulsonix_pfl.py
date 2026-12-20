"""
pulsonix_pfl.py - Pads und Befestigungsbohrungen aus einer Pulsonix-Footprint-Library (.pfl).

Die .pfl ist eine OLE-Datei; jeder Footprint steht in einem eigenen Strom als kleines
Layout-Dokument (`CPcbSymDesign`), in dem Schema-Stand, mit dem er zuletzt gespeichert
wurde. Der Layout-Leser (pulsonix_pcb.py) liest die Dokumente nicht: Kopf und
Einstellungsblöcke unterscheiden sich je Stand. Gelesen werden deshalb nur zwei
Datensätze, jeder an seiner eigenen Gestalt erkannt:

  Pad        x, y (i32, 10 nm), 0, Pad-Stil (u16), 18 Byte (Drehung …), u16,
             Padname (Pulsonix-String). Gesucht über den Padnamen: der ist mit Lage und
             Stil davor eindeutig. Die Klasse des Datensatzes (Tag vor dem Besitzer) muss
             die der Pads sein - Attribute haben dieselbe Gestalt. Pads stehen in der
             Padliste oder, wenn sie zu einem Netz des Footprints gehören, schon vorher
             (die Padliste verweist dann nur auf sie), deshalb wird der ganze Strom
             durchsucht.
  Bohrung    in der Liste `CMountingHoleList`: Klassen-Tag, Besitzer, 10 Byte, x, y,
             0, Stil (u16).

Der Pad-Stil ist ein Objektverweis (Index), nicht entschlüsselt: gleicher Index = gleicher
Stil. Geprüft an den Ständen in SCHEMAS (Pinzahl der Library-Teile gegen die gelesenen
Pads); ältere Stände liefern `unread`.

    python pulsonix_pfl.py <datei.pfl | Ordner> [Footprint]
"""
from __future__ import annotations

import glob
import os
import re
import struct
import sys

UNIT_MM = 1e-5                       # 10 nm
SCHEMAS = (7056, 7107, 7212)         # an diesen Ständen geprüft
_STYLE_GAP = 18                      # Byte zwischen Pad-Stil und dem Feld vor dem Namen
_STRING = b"\xff\xfe\xff"            # Kennung eines Pulsonix-Strings (dann Länge, UTF-16)
_NAME = re.compile(rb"\xff\xfe\xff([\x01-\x40])((?:[\x20-\x7e]\x00)+)", re.S)
_OWNED = re.compile(rb"([\x01-\xff])\x80\x03\x00", re.S)   # Klassen-Tag + Besitzer Dokument
_COORD_MAX = 200_000_000             # 2 m: größer ist keine Lage


def _string_at(d: bytes, p: int) -> str:
    """Pulsonix-String ab `p` (Kennung, Länge, UTF-16) - leer, wenn keiner dasteht."""
    if d[p:p + 3] != _STRING:
        return ""
    n = d[p + 3]
    return d[p + 4:p + 4 + 2 * n].decode("utf-16-le", "replace")


def _decl(d: bytes, name: str) -> int:
    """Position hinter dem Klassennamen einer Deklaration, -1 wenn er fehlt."""
    p = d.find(name.encode("ascii"))
    return -1 if p < 0 else p + len(name)


def _pad_tags(d: bytes) -> set[int]:
    """Klassen-Tag der Pads: der erste Eintrag der Padliste, wenn er dort steht; sonst die
    beiden Werte, die die Stände dafür benutzen (nur Verweise in der Liste)."""
    p = _decl(d, "CPadArray")
    m = _OWNED.search(d, p, p + 60) if p >= 0 else None
    return {m.group(1)[0]} if m else {0x3D, 0x3E}


def _pads(d: bytes) -> list[dict]:
    tags = _pad_tags(d)
    out = []
    for m in _NAME.finditer(d):
        n = m.group(1)[0]
        if len(m.group(2)) < 2 * n:
            continue
        h = m.start()                                  # Kennung des Strings
        if d[h - 2:h] == b"\x00\x00":
            continue
        st = h - 2 - _STYLE_GAP - 2                     # Pad-Stil
        if st < 9 or d[st - 1] != 0:
            continue
        style = struct.unpack_from("<H", d, st)[0]
        x, y = struct.unpack_from("<ii", d, st - 9)
        if not (0 < style < 0x8000 and abs(x) < _COORD_MAX and abs(y) < _COORD_MAX):
            continue
        owned = list(_OWNED.finditer(d, max(0, st - 9 - 120), st - 9))
        if not owned or owned[-1].group(1)[0] not in tags:
            continue
        out.append({"name": m.group(2)[:2 * n].decode("utf-16-le"),
                    "x": round(x * UNIT_MM, 4), "y": round(y * UNIT_MM, 4), "style": style})
    return out


def _holes(d: bytes, schema: int) -> list[dict]:
    p = _decl(d, "CMountingHoleList")
    if p < 0:
        return []
    m = re.compile(rb"[\x01-\xff]\x80\x03\x00\x00{10}", re.S).search(d, p, p + 60)
    if not m:
        return []                                       # leere Liste
    end = d.find(b"\xff\xff" + struct.pack("<H", schema), p)
    end = end if end > 0 else len(d)
    out = []
    for mm in re.finditer(re.escape(m.group(0)), d[p:end]):
        q = p + mm.start() + 14
        x, y = struct.unpack_from("<ii", d, q)
        out.append({"x": round(x * UNIT_MM, 4), "y": round(y * UNIT_MM, 4),
                    "style": struct.unpack_from("<H", d, q + 9)[0]})
    return out


def read_footprint(data: bytes) -> dict | None:
    """Ein Footprint-Strom -> {name, schema, pads, holes} bzw. {name, schema, unread} für
    einen nicht geprüften Stand; None, wenn der Strom kein Footprint ist."""
    if data[10:23] != b"CPcbSymDesign":
        return None
    schema = struct.unpack_from("<H", data, 6)[0]
    name = _string_at(data, data.find(_STRING, 20))
    if schema not in SCHEMAS:
        return {"name": name, "schema": schema, "unread": True}
    return {"name": name, "schema": schema, "pads": _pads(data),
            "holes": _holes(data, schema)}


def read_library(path: str) -> dict[str, dict]:
    """{Footprint-Name: Footprint} einer .pfl."""
    import olefile
    out = {}
    with olefile.OleFileIO(path) as ole:
        for entry in ole.listdir():
            if len(entry) != 1 or entry[0][:1] < " ":    # \x05SummaryInformation …
                continue
            fp = read_footprint(ole.openstream(entry).read())
            if fp is not None:
                fp["library"] = os.path.basename(path)
                out[fp["name"] or entry[0]] = fp
    return out


def read_folders(folders) -> dict[str, dict]:
    """Alle .pfl der Ordner; ein Name, der mehrfach vorkommt, gilt aus der ersten Datei."""
    out = {}
    for folder in folders:
        for path in sorted(glob.glob(os.path.join(folder, "*.pfl"))):
            for name, fp in read_library(path).items():
                out.setdefault(name, fp)
    return out


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    lib = (read_folders([argv[0]]) if os.path.isdir(argv[0]) else read_library(argv[0]))
    names = [argv[1]] if len(argv) > 1 else sorted(lib)
    unread = sum(1 for f in lib.values() if f.get("unread"))
    for n in names:
        fp = lib.get(n)
        if fp is None:
            print(f"{n}: nicht gefunden")
        elif fp.get("unread"):
            print(f"{n}: Schema {fp['schema']} nicht gelesen")
        else:
            print(f"{n}: {len(fp['pads'])} Pads, {len(fp['holes'])} Bohrungen")
            if len(names) == 1:
                for p in fp["pads"]:
                    print(f"  Pad {p['name']:>5}  {p['x']:9.4f} {p['y']:9.4f}  Stil {p['style']}")
                for h in fp["holes"]:
                    print(f"  Bohrung {h['x']:9.4f} {h['y']:9.4f}  Stil {h['style']}")
    print(f"{len(lib)} Footprints, {unread} in nicht geprüftem Stand")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
