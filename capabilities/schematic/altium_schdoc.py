"""
altium_schdoc.py - Low-Level-Reader für Altium-Schaltpläne (.SchDoc).

Analog zu edif.py / pulsonix_sch.py: dieses Modul liest die Rohstruktur EINES Blatts,
altium_prj.py setzt die Blätter zur Hierarchie zusammen, build_l1_altium.py bildet
daraus das L1-Schema ab. Hier KEINE L1-Semantik und KEINE Netznamen - nur sauberes,
verlustfreies Auslesen plus die geometrische Konnektivität des Blatts.

Format
------
Eine .SchDoc ist ein OLE-Compound-File (olefile). Die Nutzdaten liegen im Stream
``FileHeader`` als Folge längenpräfixierter Records:

    [4 Byte Länge (LE)] [Payload: b"|KEY=VALUE|KEY=VALUE...\\x00"]

Der Payload ist Latin-1, Schlüssel in GEMISCHTER Schreibweise (``OwnerIndex``,
``Location.X`` - NICHT groß). Texte mit Sonderzeichen stehen zusätzlich als
``%UTF8%<Schlüssel>`` (UTF-8-Bytes); die UTF-8-Fassung gewinnt. Jeder Record hat ein
``RECORD=<n>`` (Typ). Über ``OwnerIndex`` (0-basierter Listenindex des Besitzers)
hängen Kinder (Designator, Pins, Parameter, Grafik) an ihrem Bauteil.

Wir traversieren die Längenpräfixe sauber (kein Regex-Split) und erhalten die
Schlüssel unverändert - das vermeidet die Groß-/Kleinschreibungs-Falle, an der der
verbreitete a3ng7n-Parser bei modernen Dateien still scheitert.

Koordinaten
-----------
Interne Altium-Einheit = 10 mil = 0,254 mm (``MIL_PER_UNIT``), Nachkommateil in
``<Schlüssel>_Frac`` (1/100000 Einheit). Y wächst nach OBEN. Der elektrische
Anschlusspunkt eines Pins ist NICHT ``Location`` (das ist das Körper-Ende), sondern
``Location + PinLength · Richtung`` (Richtung aus den unteren zwei Bits von
``PinConglomerate``). Ein Blatteintrag sitzt auf der Kante seines Blocksymbols,
``DistanceFromTop`` in 10 Einheiten (+ ``DistanceFromTop_Frac1`` in 1/100000).

Mehrteilige Bauteile
--------------------
``PartCount`` zählt eins zu viel (ein Einzelteil hat 2). Jede Teil-Instanz ist ein
eigener Component-Record mit ``CurrentPartId``; die Bibliothek legt aber ALLE Pins
und Grafiken aller Teile (und Darstellungsarten, ``DisplayMode``) darunter ab. Gezeigt
und angeschlossen ist nur, was zu ``CurrentPartId``/``DisplayMode`` passt
(``OwnerPartId`` <= 0 = allen Teilen gemeinsam).

Aufruf: altium_schdoc.py <datei.SchDoc> [--summary | --json <out.json>]
"""
from __future__ import annotations

import json
import os
import struct
import sys
from collections import defaultdict

import olefile

MIL_PER_UNIT = 10                      # 1 interne Einheit = 10 mil = 0.254 mm
MM_PER_UNIT = 0.254
FRAC = 100000.0                        # Nachkommateil (_Frac) in 1/100000 Einheit

# Record-Typen (nur die, die wir benennen; alle anderen bleiben numerisch).
REC_COMPONENT = "1"
REC_PIN = "2"
REC_LABEL = "4"
REC_POLYLINE = "6"
REC_LINE = "13"
REC_RECTANGLE = "14"
REC_SHEET_SYMBOL = "15"
REC_SHEET_ENTRY = "16"
REC_POWER_PORT = "17"
REC_PORT = "18"
REC_NET_LABEL = "25"
REC_BUS = "26"
REC_WIRE = "27"
REC_TEXTFRAME = "28"
REC_JUNCTION = "29"
REC_SHEET = "31"
REC_SHEET_NAME = "32"
REC_SHEET_FILE = "33"
REC_DESIGNATOR = "34"
REC_BUS_ENTRY = "37"
REC_PARAMETER = "41"

RECORD_NAMES = {
    "1": "Component", "2": "Pin", "3": "IEEE-Symbol", "4": "Label", "5": "Bezier",
    "6": "Polyline", "7": "Polygon", "8": "Ellipse", "10": "RoundRectangle",
    "11": "EllipticalArc", "12": "Arc", "13": "Line", "14": "Rectangle",
    "15": "SheetSymbol", "16": "SheetEntry", "17": "PowerPort", "18": "Port",
    "22": "NoERC", "25": "NetLabel", "26": "Bus", "27": "Wire", "28": "TextFrame",
    "29": "Junction", "30": "Image", "31": "Sheet", "32": "SheetName",
    "33": "SheetFileName", "34": "Designator", "37": "BusEntry", "39": "TemplateFile",
    "41": "Parameter", "43": "ParameterSet", "44": "ImplementationList",
    "45": "Implementation", "209": "Note", "215": "HarnessConnector",
    "216": "HarnessEntry", "217": "HarnessType", "218": "SignalHarness",
}

# Grafik eines Bauteils (für seinen Umriss): alles, was Punkte hat und kein Pin ist.
GRAPHIC = {"5", "6", "7", "8", "10", "11", "12", "13", "14"}
# Elektrische Objekte, die dieser Reader (noch) nicht verbindet -> Befund im Import.
UNSUPPORTED = {REC_BUS: "Bus", REC_BUS_ENTRY: "Bus-Eintrag", "215": "Harness-Stecker",
               "216": "Harness-Eintrag", "218": "Signal-Harness"}

# Pin-Richtung aus (PinConglomerate & 3): 0=rechts, 1=oben, 2=links, 3=unten (Y+ = oben).
PIN_DIR = {0: (1, 0), 1: (0, 1), 2: (-1, 0), 3: (0, -1)}
PIN_HIDDEN = 0x04                      # PinConglomerate-Bit: Pin ausgeblendet
# Power-Port-Stil (Symbolform): Masse-Formen. Das Symbol entscheidet, nicht der Name.
POWER_GND_STYLES = {4: "power_ground", 5: "signal_ground", 6: "earth"}
POWER_STYLES = {0: "circle", 1: "arrow", 2: "bar", 3: "wave", 7: "gost_arrow",
                8: "gost_power_ground", 9: "gost_earth", 10: "gost_bar"}
# Seite eines Blatteintrags am Blocksymbol
ENTRY_SIDE = {0: "left", 1: "right", 2: "top", 3: "bottom"}


# --------------------------------------------------------------------- lesen
def read_records(path: str) -> dict:
    """Liest die .SchDoc und gibt {'header': {...}, 'records': [ {...}, ... ]}.

    Jeder Record ist ein Dict der rohen KEY=VALUE-Paare plus ``_index`` (0-basierte
    Position in der Record-Liste, Ziel von ``OwnerIndex``). Der Header-Record
    (mit ``HEADER=``) wird herausgezogen und nicht mitgezählt."""
    ole = olefile.OleFileIO(path)
    try:
        data = ole.openstream("FileHeader").read()
    finally:
        ole.close()

    header = {}
    records = []
    off, n = 0, len(data)
    while off + 4 <= n:
        ln = struct.unpack_from("<I", data, off)[0] & 0x00FFFFFF   # oberstes Byte = Typ-Flag
        off += 4
        payload = data[off:off + ln]
        off += ln
        if not payload:
            continue
        d = _parse_payload(payload)
        if not d:
            continue
        if "HEADER" in d:
            header = d
            continue
        d["_index"] = len(records)
        records.append(d)
    return {"header": header, "records": records}


def _parse_payload(payload: bytes) -> dict:
    text = payload.rstrip(b"\x00").decode("latin-1")
    d = {}
    for token in text.split("|"):
        if "=" in token:
            k, v = token.split("=", 1)
            if k:
                d[k] = v
    # UTF-8-Fassungen (%UTF8%Text …) gewinnen über die Latin-1-Felder
    for k in [k for k in d if k.startswith("%UTF8%")]:
        try:
            d[k[6:]] = d[k].encode("latin-1").decode("utf-8")
        except UnicodeError:
            pass
    return d


# --------------------------------------------------------------- Zugriffshelfer
def _num(rec: dict, key: str, default: float = 0.0) -> float:
    try:
        return float(rec.get(key, default))
    except (TypeError, ValueError):
        return default


def _int(rec: dict, key: str, default: int = 0) -> int:
    try:
        return int(rec.get(key, default))
    except (TypeError, ValueError):
        return default


def _coord(rec: dict, key: str) -> float:
    """Koordinate mit Nachkommateil (``Location.X`` + ``Location.X_Frac``)."""
    return _num(rec, key) + _num(rec, key + "_Frac") / FRAC


def _loc(rec: dict, key: str = "Location") -> tuple:
    return (round(_coord(rec, key + ".X"), 5), round(_coord(rec, key + ".Y"), 5))


def _points(rec: dict) -> list:
    """Punktliste eines Wire/Polyline-Records (X1/Y1 … Xn/Yn)."""
    n = _int(rec, "LocationCount")
    pts = []
    for i in range(1, n + 1):
        if ("X" + str(i)) in rec and ("Y" + str(i)) in rec:
            pts.append((round(_coord(rec, "X" + str(i)), 5), round(_coord(rec, "Y" + str(i)), 5)))
    return pts


def plain_name(name):
    """Name ohne Altium-Überstrich-Markierung (Backslash je überstrichenem Zeichen,
    ``R\\E\\S\\E\\T\\`` bzw. ``\\S\\H\\D\\NR``) - so heißt ein Netz."""
    return (name or "").replace("\\", "")


def pin_label(name):
    """Pinname in der Schreibweise der Factsheets: aktiv-low (überstrichen) wird zu
    ``NAME\\`` (nachgestellter Backslash, wie im EDIF-Export)."""
    if name and "\\" in name:
        return plain_name(name) + "\\"
    return name


# ------------------------------------------------------------------ Dokument
class SchDoc:
    """Ein Blatt: Records plus die daraus abgeleiteten Objektlisten (einmal je Datei)."""

    def __init__(self, path: str, records: list = None):
        """`records`: fertige Record-Liste statt der Datei (Tests, ohne OLE-Container);
        `_index` wird dann aus der Position gesetzt."""
        self.path = path
        if records is None:
            doc = read_records(path)
            self.header, self.records = doc["header"], doc["records"]
        else:
            self.header = {}
            self.records = [dict(r, _index=i) for i, r in enumerate(records)]
        self.name = os.path.splitext(os.path.basename(path))[0]
        self._children = defaultdict(list)
        for r in self.records:
            if "OwnerIndex" in r:
                self._children[_int(r, "OwnerIndex", -1)].append(r)
        self.components = self._components()
        self.pins = self._pins()
        self.sheet_symbols = self._sheet_symbols()
        self.ports = self._ports()
        self.power_ports = [
            {"index": r["_index"], "text": r.get("Text") or "", "pos": _loc(r),
             "style": _int(r, "Style"), "orientation": _int(r, "Orientation"),
             "gnd": _int(r, "Style") in POWER_GND_STYLES,
             "style_name": POWER_GND_STYLES.get(_int(r, "Style"))
             or POWER_STYLES.get(_int(r, "Style"), str(_int(r, "Style")))}
            for r in self.records if r.get("RECORD") == REC_POWER_PORT and "OwnerIndex" not in r]
        self.net_labels = [{"index": r["_index"], "text": r.get("Text") or "", "pos": _loc(r),
                            "orientation": _int(r, "Orientation")}
                           for r in self.records if r.get("RECORD") == REC_NET_LABEL]
        self.wires = [{"index": r["_index"], "points": _points(r)}
                      for r in self.records if r.get("RECORD") == REC_WIRE]
        self.junctions = [_loc(r) for r in self.records if r.get("RECORD") == REC_JUNCTION]
        self.unsupported = defaultdict(int)
        for r in self.records:
            if r.get("RECORD") in UNSUPPORTED:
                self.unsupported[UNSUPPORTED[r["RECORD"]]] += 1
        self.free_graphics = sum(1 for r in self.records
                                 if r.get("RECORD") in GRAPHIC and "OwnerIndex" not in r)

    # ---- Bauteile
    def children(self, index: int, *types) -> list:
        return [r for r in self._children.get(index, ()) if not types or r.get("RECORD") in types]

    def _components(self) -> list:
        out = []
        for r in self.records:
            if r.get("RECORD") != REC_COMPONENT:
                continue
            params, designator = {}, None
            for k in self.children(r["_index"], REC_PARAMETER, REC_DESIGNATOR):
                if k.get("RECORD") == REC_DESIGNATOR:
                    designator = k.get("Text")
                elif k.get("Name"):
                    params[k["Name"]] = k.get("Text")
            out.append({
                "index": r["_index"],
                "refdes": designator,
                "lib_ref": r.get("LibReference") or r.get("DesignItemId"),
                "design_item_id": r.get("DesignItemId"),
                "description": r.get("ComponentDescription"),
                "x": _coord(r, "Location.X"), "y": _coord(r, "Location.Y"),
                "orientation": _int(r, "Orientation"),
                "mirrored": r.get("IsMirrored") == "T",
                "n_parts": max(1, _int(r, "PartCount", 2) - 1),
                "part_id": _int(r, "CurrentPartId", 1),
                "display_mode": _int(r, "DisplayMode", 0),
                "unique_id": r.get("UniqueID"),
                "params": params,
            })
        return out

    def _shown(self, rec: dict, comp: dict) -> bool:
        """Gehört das Kind zum gezeigten Teil + zur gezeigten Darstellungsart?"""
        pid = _int(rec, "OwnerPartId", -1)
        if pid > 0 and pid != comp["part_id"]:
            return False
        return _int(rec, "OwnerPartDisplayMode", 0) == comp["display_mode"]

    def _pins(self) -> list:
        """Pins mit ABSOLUTER Geometrie, nur die des gezeigten Teils. ``anchor`` =
        Körper-Ende (Location), ``tip`` = elektrischer Anschlusspunkt."""
        out = []
        for c in self.components:
            for r in self.children(c["index"], REC_PIN):
                if not self._shown(r, c):
                    continue
                x, y = _coord(r, "Location.X"), _coord(r, "Location.Y")
                length = _coord(r, "PinLength")
                conglo = _int(r, "PinConglomerate")
                dx, dy = PIN_DIR[conglo & 3]
                out.append({
                    "index": r["_index"],
                    "owner_index": c["index"],
                    "name": r.get("Name") or "",
                    "designator": r.get("Designator") or "",
                    "electrical": _int(r, "Electrical"),      # 4=Passive, 7=Power, ...
                    "hidden": bool(conglo & PIN_HIDDEN),
                    "hidden_net": r.get("HiddenNetName"),
                    "anchor": (round(x, 5), round(y, 5)),
                    "tip": (round(x + length * dx, 5), round(y + length * dy, 5)),
                    "rotation_deg": (conglo & 3) * 90,
                })
        return out

    def outline(self, comp: dict) -> list:
        """Punkte der gezeigten Symbolgrafik eines Bauteils (für den Umriss)."""
        pts = []
        for r in self.children(comp["index"], *GRAPHIC):
            if not self._shown(r, comp):
                continue
            pts += _points(r)
            if "Location.X" in r:
                x, y = _loc(r)
                rad = _coord(r, "Radius")
                if r.get("RECORD") in ("8", "11", "12") and rad:
                    ry = _coord(r, "SecondaryRadius") or rad
                    pts += [(x - rad, y - ry), (x + rad, y + ry)]
                else:
                    pts.append((x, y))
            if "Corner.X" in r:
                pts.append(_loc(r, "Corner"))
        return pts

    # ---- Hierarchie
    def _sheet_symbols(self) -> list:
        out = []
        for r in self.records:
            if r.get("RECORD") != REC_SHEET_SYMBOL:
                continue
            x, y = _coord(r, "Location.X"), _coord(r, "Location.Y")
            w, h = _coord(r, "XSize"), _coord(r, "YSize")
            name = fname = None
            entries = []
            for k in self.children(r["_index"]):
                t = k.get("RECORD")
                if t == REC_SHEET_NAME:
                    name = k.get("Text")
                elif t == REC_SHEET_FILE:
                    fname = k.get("Text")
                elif t == REC_SHEET_ENTRY:
                    side = _int(k, "Side")
                    d = 10 * _num(k, "DistanceFromTop") + _num(k, "DistanceFromTop_Frac1") / FRAC
                    pos = {0: (x, y - d), 1: (x + w, y - d),
                           2: (x + d, y), 3: (x + d, y - h)}.get(side, (x, y - d))
                    entries.append({"index": k["_index"], "name": k.get("Name") or "",
                                    "side": ENTRY_SIDE.get(side, "left"),
                                    "pos": (round(pos[0], 5), round(pos[1], 5)),
                                    "io_type": _int(k, "IOType")})
            out.append({"index": r["_index"], "name": name, "file": fname,
                        "unique_id": r.get("UniqueID"),
                        "box": (x, y - h, x + w, y), "entries": entries})
        return out

    def _ports(self) -> list:
        """Ports (Blatt-Anschlüsse). Verbunden wird an BEIDEN Enden des Kastens; der
        Stil sagt, ob er waagrecht (0-3) oder senkrecht (4-7) liegt."""
        out = []
        for r in self.records:
            if r.get("RECORD") != REC_PORT:
                continue
            x, y = _loc(r)
            w = _coord(r, "Width")
            vertical = _int(r, "Style") >= 4
            b = (x, round(y - w, 5)) if vertical else (round(x + w, 5), y)
            out.append({"index": r["_index"], "name": r.get("Name") or "",
                        "ends": [(x, y), b], "io_type": _int(r, "IOType"),
                        "vertical": vertical})
        return out

    # ---- Konnektivität
    def connectivity(self) -> list:
        """Elektrische Gruppen des Blatts (geometrisch, ohne Namen).

        Regeln nach Altium-Semantik:
          * Drähte mit gemeinsamem Punkt sind verbunden, auch ein Draht-Eckpunkt auf
            dem Segment eines anderen (T-Stoß).
          * Eine Kreuzung ohne gemeinsamen Eckpunkt verbindet NUR mit Junction.
          * Pin-Spitzen, Net-Labels, Power-Ports, Port-Enden und Blatteinträge hängen
            an jedem Draht, den sie berühren (Eckpunkt oder Segment), und an jedem
            anderen Objekt am selben Punkt (Power-Port direkt am Pin).

        Rückgabe: Liste von {wires, pins, labels, power, ports, entries} (Indizes bzw.
        bei Einträgen (Symbol-Index, Eintrag-Index))."""
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb

        # Segment-Index: senkrechte nach x, waagrechte nach y, schräge als Liste
        vert, horz, diag = defaultdict(list), defaultdict(list), []
        for w in self.wires:
            find(("w", w["index"]))
            p = w["points"]
            for a, b in zip(p, p[1:]):
                if a[0] == b[0]:
                    vert[a[0]].append((w["index"], min(a[1], b[1]), max(a[1], b[1])))
                elif a[1] == b[1]:
                    horz[a[1]].append((w["index"], min(a[0], b[0]), max(a[0], b[0])))
                else:
                    diag.append((w["index"], a, b))

        def wires_at(pt):
            x, y = pt
            hit = {wi for wi, lo, hi in vert.get(x, ()) if lo - 1e-6 <= y <= hi + 1e-6}
            hit |= {wi for wi, lo, hi in horz.get(y, ()) if lo - 1e-6 <= x <= hi + 1e-6}
            for wi, a, b in diag:
                if _on_segment(pt, a, b):
                    hit.add(wi)
            return hit

        for w in self.wires:
            for v in w["points"]:
                for wi in wires_at(v):
                    union(("w", w["index"]), ("w", wi))
        for j in self.junctions:
            hit = sorted(wires_at(j))
            for wi in hit[1:]:
                union(("w", hit[0]), ("w", wi))

        at_point = defaultdict(list)                   # Punkt -> Objekte dort

        def attach(key, pt):
            find(key)
            at_point[pt].append(key)
            for wi in wires_at(pt):
                union(key, ("w", wi))

        for p in self.pins:
            if not p["hidden"]:                        # versteckt: Netz über HiddenNetName
                attach(("pin", p["index"]), p["tip"])
        for nl in self.net_labels:
            attach(("label", nl["index"]), nl["pos"])
        for pp in self.power_ports:
            attach(("power", pp["index"]), pp["pos"])
        for po in self.ports:
            for e in po["ends"]:
                attach(("port", po["index"]), e)
        for s in self.sheet_symbols:
            for e in s["entries"]:
                attach(("entry", s["index"], e["index"]), e["pos"])
        for keys in at_point.values():
            for k in keys[1:]:
                union(keys[0], k)

        groups = defaultdict(lambda: {"wires": [], "pins": [], "labels": [], "power": [],
                                      "ports": [], "entries": []})
        field = {"w": "wires", "pin": "pins", "label": "labels", "power": "power",
                 "port": "ports"}
        for key in list(parent):
            g = groups[find(key)]
            if key[0] == "entry":
                g["entries"].append((key[1], key[2]))
            else:
                g[field[key[0]]].append(key[1])
        out = []
        for g in groups.values():
            for k in g:
                g[k] = sorted(set(g[k]))
            out.append(g)
        out.sort(key=lambda g: (g["pins"] or [10 ** 9])[0])
        return out


def _on_segment(p, a, b, tol=1e-6) -> bool:
    """Liegt Punkt p auf der Strecke a-b (kollinear + innerhalb der Bounding-Box)?"""
    (px, py), (ax, ay), (bx, by) = p, a, b
    cross = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
    if abs(cross) > tol * max(1.0, abs(bx - ax) + abs(by - ay)):
        return False
    return (min(ax, bx) - tol <= px <= max(ax, bx) + tol
            and min(ay, by) - tol <= py <= max(ay, by) + tol)


# ------------------------------------------------------------------- CLI
def _summary(path: str) -> str:
    from collections import Counter
    doc = SchDoc(path)
    hist = Counter(r.get("RECORD") for r in doc.records)
    groups = doc.connectivity()
    pin_by = {p["index"]: p for p in doc.pins}
    rd = {c["index"]: c["refdes"] for c in doc.components}
    lines = [f"Datei: {path}", f"Header: {doc.header.get('HEADER', '?')}",
             f"Records: {len(doc.records)}", "Record-Typen:"]
    for t, c in sorted(hist.items(), key=lambda x: -x[1]):
        lines.append(f"    {RECORD_NAMES.get(t, '?'):<18} (RECORD={t}) x{c}")
    lines.append(f"Bauteile: {len(doc.components)}, Pins (gezeigt): {len(doc.pins)}, "
                 f"Blocksymbole: {len(doc.sheet_symbols)}, Ports: {len(doc.ports)}")
    if doc.unsupported:
        lines.append("NICHT verbunden: " + ", ".join(f"{k} x{v}" for k, v in doc.unsupported.items()))
    with_pins = [g for g in groups if g["pins"]]
    lines.append(f"Gruppen: {len(groups)} ({len(with_pins)} mit Pins)")
    for g in sorted(with_pins, key=lambda g: -len(g["pins"]))[:12]:
        names = [nl["text"] for nl in doc.net_labels if nl["index"] in g["labels"]] + \
                [pp["text"] for pp in doc.power_ports if pp["index"] in g["power"]]
        pins = [f"{rd[pin_by[i]['owner_index']]}.{pin_by[i]['designator']}" for i in g["pins"]]
        lines.append(f"    {(names or ['?'])[0]:<14} {len(pins)} Pins  {', '.join(pins[:8])}"
                     + (" …" if len(pins) > 8 else ""))
    return "\n".join(lines)


def main(argv):
    if not argv:
        sys.stderr.write(__doc__)
        return 2
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    path = argv[0]
    if "--json" in argv:
        out = argv[argv.index("--json") + 1]
        doc = SchDoc(path)
        result = {"header": doc.header, "components": doc.components, "pins": doc.pins,
                  "sheet_symbols": doc.sheet_symbols, "ports": doc.ports,
                  "power_ports": doc.power_ports, "net_labels": doc.net_labels,
                  "wires": doc.wires, "junctions": doc.junctions,
                  "groups": doc.connectivity()}
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2, ensure_ascii=False)
        print("->", out)
    else:
        print(_summary(path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
