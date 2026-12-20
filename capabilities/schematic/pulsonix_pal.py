"""
pulsonix_pal.py - Bauteile aus einer Pulsonix-Part-Library (.pal) lesen.

Die .pal ist eine OLE-Datei (`\\x05File_Type` = „CPartLibrary“). Jedes Bauteil steht in
einem eigenen Speicher `[N]` mit drei Strömen:

  <Name>          Attribute und Kopf: `CAttributeArray` (Name, Wert je Attribut, darunter
                  „<Part Family>=“ = die Familie), danach der Teilname, Zeit und
                  Benutzer des letzten Speicherns. Der Strom heißt wie das Bauteil, ab
                  32 Zeichen `@@<Prüfsumme>` - dann gilt der Name aus dem Kopf.
  [\\x01Part Body] Gatter (`CGate`, Symbol aus `CLibItemRef`/`CLibItem`), Pins
                  (`CPartPin`: logischer Name, Pads, Symbol-Pin), Beschreibung, die
                  Footprints (`CPartRep`, der erste ist die Vorgabe), Kennbuchstabe,
                  Pinzahl und Typ (Normal/Connector/PCB Only).
  [\\x01Part Info] Verwaltung, nicht gelesen.

Wie bei Symbolen (pulsonix_ssl.py) und Footprints (capabilities/layout/pulsonix_pfl.py)
werden die Datensätze an ihrer Gestalt erkannt, nicht das ganze Dokument. Klassen werden
beim ersten Auftreten erklärt (`ff ff <Stand u16> <Länge u16> <Name>`), weitere
Objekte derselben Klasse beginnen mit `<Tag> 80 <Besitzer u16>` und 10 Nullbytes.
Strings sind ab Stand 7008 `ff fe ff <Länge> UTF-16`, davor `<Länge>` + 8-Bit-Text;
Länge 0xff kündigt eine 16-Bit-Länge an.

Ergebnis je Bauteil: dieselben Felder wie die Library-Tabelle der Bauteil-DB
(`partsdb.cli.LIBRARY_SYNC_FIELDS`); Pins wie dort `[Gatter, Symbol, Symbol-Pin,
Pads, logischer Name]`.

    python pulsonix_pal.py <datei.pal | Ordner> … [--part Bauteil]
    python pulsonix_pal.py <Ordner> … --sync <konvention.json> [--apply]   (Bauteil-DB)
"""
from __future__ import annotations

import collections
import datetime as _dt
import glob
import json
import os
import re
import struct
import sys

NEW_STRINGS = 7008                                    # ab diesem Stand UTF-16-Strings
_STR = b"\xff\xfe\xff"
_EMPTY = {True: _STR + b"\x00", False: b"\x00"}
# Attribut: Name, Nummer (u32), 03 00 00 00, Kennung (u32), [leerer String], 03 00 bzw.
# 00 00, Wert
_ATTR = re.compile(rb"\x03\x00\x00\x00[\x00-\xff]{4}(?:\x00|\xff\xfe\xff\x00)?(?:\x03|\x00)\x00",
                   re.S)
PART_TYPES = {0: "Normal", 1: "Connector", 2: "PCB Only"}
FAMILY_ATTR = "<Part Family>"


def _schema(b: bytes) -> int:
    i = b.find(b"\xff\xff")
    return struct.unpack_from("<H", b, i + 2)[0] if i >= 0 else 0


def _str(b: bytes, p: int, new: bool):
    """String ab `p` -> (Text, Ende) oder None."""
    if p < 0 or p >= len(b):
        return None
    if new:
        if b[p:p + 3] != _STR or p + 4 > len(b):
            return None
        n, q = b[p + 3], p + 4
        if n == 0xFF:
            n, q = struct.unpack_from("<H", b, q)[0], q + 2
        return (b[q:q + 2 * n].decode("utf-16-le", "replace"), q + 2 * n) \
            if q + 2 * n <= len(b) else None
    n, q = b[p], p + 1
    if n == 0xFF and q + 2 <= len(b):
        n, q = struct.unpack_from("<H", b, q)[0], q + 2
    return (b[q:q + n].decode("cp1252", "replace"), q + n) if q + n <= len(b) else None


def _str_before(b: bytes, end: int, new: bool):
    """String, der genau bei `end` endet -> (Text, Anfang) oder None."""
    for n in range(0, 256):
        s = end - (2 * n + 4 if new else n + 1)
        if s < 0:
            break
        if new and b[s:s + 3] == _STR and b[s + 3] == n:
            return b[s + 4:end].decode("utf-16-le", "replace"), s
        if not new and n and b[s] == n and all(c >= 0x20 for c in b[s + 1:end]):
            return b[s + 1:end].decode("cp1252", "replace"), s
    return None


def _decl(b: bytes, name: str, start: int = 0) -> int:
    """Ende der Klassen-Erklärung `name` (dort steht der Besitzer) oder -1."""
    m = re.compile(rb"\xff\xff..%s\x00%s" % (bytes([len(name)]), re.escape(name.encode())),
                   re.S).search(b, start)
    return m.end() if m else -1


def _records(b: bytes, cls: str, n: int, new: bool, window: int = 400, stop: int = 0):
    """Objekte einer Klasse mit je `n` Strings -> ([[Strings]], Ende). Das erste folgt
    der Klassen-Erklärung, jedes weitere `<Tag> 80 <Besitzer>` + 10 Nullen; dazwischen
    können eingebettete Objekte liegen (Pin-Typ). Nichts ab `stop` (0 = Stromende)."""
    stop = stop or len(b)
    p = _decl(b, cls)
    if p < 0:
        return [], -1
    owner, p, tag, out = b[p:p + 2], p + 12, None, []
    while True:
        vals = []
        for _ in range(n):
            r = _str(b, p, new)
            if r is None or r[1] > stop:
                return out, p
            vals.append(r[0])
            p = r[1]
        out.append(vals)
        for q in range(p, min(stop - 14, p + window)):
            if b[q + 1] == 0x80 and b[q + 2:q + 4] == owner and b[q + 4:q + 14] == bytes(10) \
                    and (tag is None or b[q] == tag) and _str(b, q + 14, new) is not None:
                tag, p = b[q], q + 14
                break
        else:
            return out, p


def _first(b: bytes, cls: str, new: bool):
    p = _decl(b, cls)
    r = _str(b, p + 12, new) if p >= 0 else None
    return r[0] if r else None


def _time(t: bytes) -> str | None:
    """Zeit des Speicherns -> 'TT.MM.JJJJ hh:mm:ss' wie im Pulsonix-Report: FILETIME
    (8 Byte, UTC) in Ortszeit; time_t (4 Byte, alte Stände) rechnet Pulsonix zweimal in
    Ortszeit um - der Report zeigt sie so, also hier ebenso."""
    try:
        if len(t) == 8:
            secs = struct.unpack("<Q", t)[0] / 1e7 - 11644473600
        else:
            secs = struct.unpack("<I", t)[0]
        if secs <= 0:
            return None
        local = _dt.datetime.fromtimestamp(secs)
        if len(t) == 4:
            local += local.astimezone().utcoffset()
        return local.strftime("%d.%m.%Y %H:%M:%S")
    except (OverflowError, OSError, ValueError, struct.error):
        return None


def _user(b: bytes, p: int, new: bool):
    r = _str(b, p, new)                                # Benutzername, darf leer sein
    return r if r and len(r[0]) <= 40 and r[0].isprintable() else None


def _plausible(t: bytes) -> bool:
    """Zeit zwischen 1995 und 2100 (FILETIME bzw. time_t)."""
    v = int.from_bytes(t, "little")
    secs = v / 1e7 - 11644473600 if len(t) == 8 else v
    return 788_918_400 < secs < 4_102_444_800


def read_head(a: bytes) -> dict:
    """Namens-Strom -> {name, attributes, saved, saved_by}."""
    new = _schema(a) >= NEW_STRINGS
    attrs = {}
    for m in _ATTR.finditer(a):
        name = _str_before(a, m.start() - 4, new)
        val = _str(a, m.end(), new)
        if name and name[0] and val is not None \
                and "\x00" not in val[0]:
            attrs.setdefault(name[0], val[0])
    head = {"name": None, "attributes": attrs, "saved": None, "saved_by": None}
    # Kopf: Name, '', Zeit, Benutzer, Benutzer, '', Zeit (die erste Zeit = gespeichert)
    empty = _EMPTY[new]
    start = max(0, _decl(a, "CAttributeNameArray"))
    for m in re.compile(re.escape(empty)).finditer(a, start):
        p = m.end()
        for tlen in (8, 4):
            if not _plausible(a[p:p + tlen]):
                continue
            u1 = _user(a, p + tlen, new)
            u2 = u1 and _user(a, u1[1], new)
            if not u2 or a[u2[1]:u2[1] + len(empty)] != empty:
                continue
            name = _str_before(a, m.start(), new)
            if name and name[0]:
                head.update(name=name[0], saved=_time(a[p:p + tlen]), saved_by=u1[0] or None)
                return head
    return head


def _classes(b: bytes) -> list[tuple[str, int, int]]:
    """Klassen-Erklärungen in Reihenfolge -> [(Name, Anfang, Ende)]."""
    sch = b[2:4]
    out = []
    for m in re.finditer(rb"\xff\xff" + re.escape(sch) + rb"([\x01-\x40])\x00", b):
        n = m.group(1)[0]
        name = b[m.end():m.end() + n]
        if re.fullmatch(rb"C[A-Za-z]+", name):
            out.append((name.decode(), m.start(), m.end() + n))
    return out


def _gates(b: bytes, new: bool, stop: int, rep) -> list[tuple]:
    """Gatter -> [(Name, Symbol, [[logischer Name, Pads, '', Symbol-Pin, Pads], …])].

    Objekte einer schon erklärten Klasse beginnen mit `<Kennung> 80 <Feld>`; eine neue
    Liste samt erstem Eintrag mit zwei Kennungen und demselben Feld, gefolgt von 10
    Nullbytes. Die Kennungen der Symbol-Liste eines Gatters sind die der Footprint-Liste
    (`rep`: dieselben Klassen `CLibItemRefList`/`CLibItemRef`, alt `CLibItemList`/
    `CLibItem`). Ein Gatter beginnt darum mit der Erklärung der Liste (erstes Gatter)
    oder diesem Paar; sein Name ist der String davor. Weitere Symbole im selben Gatter
    (Alternativen) tragen nur die Eintrags-Kennung. Die Kennung der Pins steht an den
    Pins selbst (fünf Strings: logischer Name, Pads, Pin-Name, Symbol-Pin, …). Eine Pin-Liste
    mit dem Feld der Gatter gehört keinem Gatter (Pins nur im Footprint) und beendet sie."""
    cls = {name: (a, e) for name, a, e in _classes(b)}
    lst = "CLibItemRefList" if "CLibItemRefList" in cls else "CLibItemList"
    if "CGate" not in cls or lst not in cls:
        return []
    g_end = cls["CGate"][1]
    gfield = b[g_end:g_end + 2]

    def pin_at(p):
        vals = []
        for _ in range(5):
            r = _str(b, p, new)
            if r is None or r[1] > stop:
                return None
            vals.append(r[0])
            p = r[1]
        ok = vals[1] and all(
            c >= " " or c in "\r\n" for v in vals for c in v)
        return vals if ok else None

    first = cls["CPartPin"][1] + 12 if "CPartPin" in cls else None
    tags = collections.Counter()
    for m in re.finditer(rb"([\x01-\x7f])\x80(..)\x00{10}", b[g_end:stop], re.S):
        if (not rep or m.group(1)[0] not in rep) and pin_at(g_end + m.end()):
            tags[m.group(1)[0]] += 1
    pin_tag = tags.most_common(1)[0][0] if tags else None
    if pin_tag is not None:                            # Pins nur im Footprint
        q = re.compile(rb"[\x01-\x7f]\x80" + re.escape(gfield) + bytes([pin_tag, 0x80])
                       + re.escape(gfield) + rb"\x00{10}", re.S).search(b, g_end, stop)
        if q:
            stop = q.start()
    starts = [(cls[lst][0], None)]
    if rep:
        pair = re.compile(re.escape(bytes([rep[0], 0x80])) + rb"(..)"
                          + re.escape(bytes([rep[1], 0x80])) + rb"\1\x00{10}", re.S)
        starts += [(m.start(), m.end()) for m in pair.finditer(b, cls[lst][1], stop)]
    out = []
    for (a, sym_at), (e, _) in zip(starts, starts[1:] + [(stop, None)]):
        if sym_at is None:                             # erstes Gatter: erklärte Klassen
            item = lst[:-4]
            sym_at = cls[item][1] + 12 if item in cls else -1
        r = _str(b, sym_at, new)
        name = _str_before(b, a, new)
        pins = [v for v in [pin_at(first)] if v] if first is not None and a <= first < e else []
        if pin_tag is not None:
            for m in re.finditer(re.escape(bytes([pin_tag, 0x80])) + rb"..\x00{10}", b[a:e], re.S):
                v = pin_at(a + m.end())
                if v:
                    pins.append(v)
        out.append((name[0] if name else None, r[0] if r else None, pins))
    return out


def read_body(b: bytes) -> dict:
    """Part-Body-Strom -> {schema, gates, pins, description, footprints, name_stem,
    pin_count, part_type}."""
    sch = _schema(b)
    new = sch >= NEW_STRINGS
    # Footprint-Liste: <Tag> 80 <Feld> (Liste), <Tag> 80 <Feld> + 10 Nullen (erster
    # Footprint); Feld wie bei der Erklärung von CPartRepList. Sie folgt den Gattern und
    # begrenzt sie - dahinter kann der Strom Reste einer älteren Fassung tragen.
    p = _decl(b, "CPartRepList")
    m = None
    if p > 0:
        o = re.escape(b[p:p + 2])
        m = re.compile(rb"[\x01-\x7f]\x80" + o + rb"([\x01-\x7f])\x80" + o + rb"\x00{10}",
                       re.S).search(b, max(_decl(b, "CGate"), 0))
    gates = _gates(b, new, m.start() if m else len(b),
                   (b[m.start()], m.group(1)[0]) if m else None)
    out = {"schema": sch, "gates": [g[0] for g in gates],
           "pins": [[g, sym, v[3], v[1], v[0]] for g, sym, pins in gates for v in pins],
           "description": None, "footprints": [], "name_stem": None, "pin_count": None,
           "part_type": None}
    if m:
        d = _str_before(b, m.start(), new)
        out["description"] = d[0] if d else None
        p, item = m.start() + 4, re.escape(m.group(1) + b"\x80" + b[m.start() + 2:m.start() + 4]
                                            + bytes(10))
        last = None
        end = b.find(b"\xff\xff", p)                  # nächste Klasse: Ende des Bauteils
        for mm in re.finditer(item, b[p:end if end > 0 else len(b)]):
            r = _str(b, p + mm.end(), new)
            if r is None:
                break
            out["footprints"].append(r[0])
            last = r[1]
    else:                                              # ohne Gatter (PCB Only)
        p = _decl(b, "CLibItemList")
        if p > 0:
            d = _str_before(b, b.rfind(b"\xff\xff", 0, p), new)
            out["description"] = d[0] if d else None
            fp, _ = _records(b, "CLibItem", 1, new)
            out["footprints"] = [f[0] for f in fp]
            last = _records(b, "CLibItem", 1, new)[1]
        else:
            last = None
    if last is not None:
        # Kennbuchstabe: erster nicht leerer String nach den Footprints
        q = last
        while q < min(len(b), last + 80):
            r = _str(b, q, new)
            if r and r[0] and r[0].isprintable():
                out["name_stem"] = r[0]
                q = r[1]
                break
            q += 1
        else:
            q = None
        if q is not None and q + 9 <= len(b):
            out["pin_count"] = struct.unpack_from("<I", b, q)[0]
            t = b[q + 8] if sch >= 7107 else b[q + 4]
            out["part_type"] = PART_TYPES.get(t)
    if not gates:                                      # ohne Gatter kein Symbol
        out["part_type"] = "PCB Only"
    return out


def read_part(streams: dict[str, bytes]) -> dict | None:
    """Ströme eines Bauteil-Speichers -> Bauteil oder None (kein Bauteil)."""
    names = [n for n in streams if not n.startswith("[\x01")]
    if not names:
        return None
    head = read_head(streams[names[0]])
    # Im Stromnamen steht „/“ als Tabulator; ab 32 Zeichen gilt der Name aus dem Kopf
    name = names[0].replace("\t", "/") if not names[0].startswith("@@") else head["name"]
    if not name:
        return None
    part = {"part_name": name, "attributes": head["attributes"],
            "family": head["attributes"].get(FAMILY_ATTR) or None,
            "value_raw": head["attributes"].get("Value") or None,
            "last_saved_pulsonix": head["saved"], "saved_by": head["saved_by"]}
    body = streams.get("[\x01Part Body]")
    if body is None:
        part["no_body"] = True
        return part
    part.update(read_body(body))
    return part


def read_library(path: str) -> list[dict]:
    """Alle Bauteile einer .pal; `partition` = Dateiname. Steht ein Name mehrfach in der
    Datei (ältere Fassungen bleiben als eigene Speicher liegen), gilt die zuletzt
    gespeicherte; `older_copies` zählt die übrigen."""
    import olefile
    parts: dict[str, dict[str, bytes]] = {}
    with olefile.OleFileIO(path) as ole:
        for entry in ole.listdir():
            if len(entry) == 2:
                parts.setdefault(entry[0], {})[entry[1]] = ole.openstream(entry).read()
    by_name: dict[str, dict] = {}
    for streams in parts.values():
        p = read_part(streams)
        if p is None:
            continue
        p["partition"] = os.path.basename(path)
        old = by_name.get(p["part_name"])
        if old is not None:
            newer, older = sorted((old, p), key=_rank, reverse=True)
            newer["older_copies"] = old.get("older_copies", 0) + 1
            p = newer
        by_name[p["part_name"]] = p
    return list(by_name.values())


def _rank(p: dict):
    """Rang einer Fassung: mit Body vor ohne, dann die zuletzt gespeicherte."""
    return (not p.get("no_body"), _sort_key(p.get("last_saved_pulsonix")))


def library_files(folders) -> list[str]:
    return [p for f in folders for p in sorted(glob.glob(os.path.join(f, "*.pal")))]


def records(folders, customer: str, article_no=None) -> tuple[dict, list[dict]]:
    """Alle .pal der Ordner -> (meta, Datensätze für `sync_library_parts`). Ein Bauteil
    ohne Body (nur der Name ist gespeichert) wird übersprungen und gezählt, ebenso
    ältere Fassungen eines Namens (`older_copies`). `article_no(attribute)` liefert die
    Artikelnummer (Konvention, `conventions.erp_number`); mehrzeilig zählt die erste
    Zeile."""
    meta = {"library_paths": list(folders), "libraries": [],
            "parts": 0, "skipped": [], "older_copies": 0, "newest_saved": None}
    out, newest = [], ""
    for path in library_files(folders):
        meta["libraries"].append(os.path.basename(path))
        for p in read_library(path):
            meta["older_copies"] += p.get("older_copies", 0)
            if p.get("no_body"):
                meta["skipped"].append(f"{p['partition']}: {p['part_name']}")
                continue
            fps = p.get("footprints") or []
            out.append({
                "part_name": p["part_name"], "partition": p["partition"],
                "customer": customer, "description": p.get("description") or None,
                "family": p.get("family"), "name_stem": p.get("name_stem"),
                "part_type": p.get("part_type"), "pin_count": p.get("pin_count"),
                "footprint": fps[0] if fps else None, "value_raw": p.get("value_raw"),
                "article_no": _first_line(article_no(p["attributes"])) if article_no else None,
                "mpn": None, "last_saved_pulsonix": p.get("last_saved_pulsonix"),
                "pins_json": json.dumps(p["pins"], ensure_ascii=False) if p.get("pins") else None,
            })
            key = _sort_key(p.get("last_saved_pulsonix"))
            if key > newest:
                newest, meta["newest_saved"] = key, p.get("last_saved_pulsonix")
    meta["parts"] = len(out)
    return meta, out


def _first_line(v: str | None) -> str | None:
    """Mehrzeiliges Attribut (Zeilen mit CR/LF) -> erste nicht leere Zeile."""
    return next((x.strip() for x in (v or "").splitlines() if x.strip()), None)


def _sort_key(stamp: str | None) -> str:
    m = re.match(r"(\d\d)\.(\d\d)\.(\d{4})\s*(.*)", stamp or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)} {m.group(4)}" if m else ""


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Pulsonix-Part-Libraries (.pal) lesen.")
    ap.add_argument("paths", nargs="+", help=".pal-Dateien oder Ordner")
    ap.add_argument("--part", help="nur dieses Bauteil ausgeben")
    ap.add_argument("--sync", metavar="KONVENTION",
                    help="mit der Bauteil-DB abgleichen (Kunde + Artikelnummer aus der "
                         "Konvention); ohne --apply nur Probelauf")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--allow-missing-libraries", action="store_true")
    args = ap.parse_args(argv)
    folders = [p for p in args.paths if os.path.isdir(p)]
    if args.sync:
        import conventions
        from partsdb import cli
        customer = conventions.customer_of(args.sync)
        meta, recs = records(folders, customer, conventions.load(args.sync).erp_number)
        res = cli.sync_library_parts(recs, customer, source="pulsonix", apply=args.apply,
                                     allow_missing_libraries=args.allow_missing_libraries)
        print(f"{meta['parts']} Teile in {len(meta['libraries'])} Libraries, neuester "
              f"Speicherstempel {meta['newest_saved']}")
        print(cli.format_sync_result(res, limit=None))
        return 0 if res["applied"] or not args.apply else 1
    files = library_files(folders) + [p for p in args.paths if os.path.isfile(p)]
    n = 0
    for path in files:
        for p in read_library(path):
            if args.part and p["part_name"] != args.part:
                continue
            n += 1
            if args.part:
                print(json.dumps(p, ensure_ascii=False, indent=1))
    print(f"{n} Bauteile in {len(files)} Libraries")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
