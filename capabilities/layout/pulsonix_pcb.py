"""
pulsonix_pcb.py - Reader für das native Pulsonix-Layout (.pcb).

Die .pcb ist wie die .sch eine MFC-CArchive-Serialisierung (`File_Type`
``CPcbDocument``). Grundbausteine und die gemeinsamen Datensätze (Symboldefinition,
Bauteil, Pin, Netzname, Form …) liest ``pulsonix_sch``; hier stehen die Datensätze, die
das Layout anders oder zusätzlich hat. Format: docs/pulsonix-pcb-format.md.

Gelesen wird sequentiell, in vier Abschnitten; dazwischen liegen Bereiche, die
übersprungen werden und deren Objektzähler aus den Daten bestimmt wird:

  1. Attributnamen, Netznamen, Pin-Types
  2. Textstile bis zur Lagentabelle (Lagen werden gezählt, nicht feldweise gelesen)
  3. Bibliothek (Footprints), Netze mit Leiterbahnen, Flächen und Bauteilen
  4. Platinenkontur und die Netze dahinter

Zeichnungsbemaßungen, Ansichten und die Bohrtabelle werden nicht gelesen.

    python pulsonix_pcb.py <datei.pcb>
"""
from __future__ import annotations

import collections
import os
import re
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "schematic"))

import pulsonix_sch as sch                                     # noqa: E402
from pulsonix_sch import FormatError, _head, _r_list           # noqa: E402

# Eingebaute Klassen, die nur das Layout benutzt (Code wie in pulsonix_sch.BUILTIN)
BUILTIN = {**sch.BUILTIN, 0x07: "Copper", 0x08: "CopperFill", 0x0B: "Ratline",
           0x12: "OpenConnection",
           0x13: "BoardShape", 0x15: "MountingHole", 0x23: "Junction", 0x24: "Area",
           0x26: "ViaPin", 0x29: "Layer", 0x40: "Circle"}
LAYER_CODE = 0x29
PAD_STYLE_CODE = 0x2F
LINE_STYLE_CODE = 0x04
NET_CODE = 0x1B
CHECKED_SCHEMA = 7308      # an diesem Stand sind die Datensatzlängen ermittelt

READERS = dict(sch._READERS)


def _reader(*names):
    def deco(f):
        for n in names:
            READERS[n] = f
        return f
    return deco


for _name in ("CCopperArray", "CAreaArray", "CCopperTerminalArray", "CMountingHoleList",
              "CBoardArray", "CBondPadList"):
    READERS[_name] = _r_list


class _EndOfDesign(Exception):
    """Ab hier folgt nur noch Zeichnung, die nicht gelesen wird."""


# ======================================================================= Hilfen
def _class_at(a, p) -> str | None:
    """Klassenname, wenn bei `p` ein Klassen-Tag einer bekannten Klasse steht."""
    w = struct.unpack_from("<H", a.d, p)[0]
    if w & 0x8000 and w != 0xFFFF and (w & 0x7FFF) < len(a.map) \
            and isinstance(a.map[w & 0x7FFF], tuple):
        return a.map[w & 0x7FFF][1]
    return None


def _optional(a):
    """Feld, das leer oder eine weitere Liste ist."""
    return a.obj() if _class_at(a, a.p) else (a.u16(), None)[1]


def _name_class(a, cls: str):
    """Klassen-Tag auf eine Klasse, die in einem übersprungenen Bereich deklariert
    wurde: den Namen gibt das Feld vor, in dem sie steht."""
    w = struct.unpack_from("<H", a.d, a.p)[0]
    i = w & 0x7FFF
    if w & 0x8000 and w != 0xFFFF and i < len(a.map) \
            and isinstance(a.map[i], dict) and a.map[i]["_c"] == "?":
        a.map[i] = ("class", cls)


# ======================================================================= Leser
def _sym_body(a, o):
    """Gemeinsamer Teil von Footprint-Definition und platziertem Bauteil."""
    o["attrpos"] = a.obj(); a.raw(6); o["areas"] = a.obj(); o["copper"] = a.obj()
    o["shapes"] = a.obj(); o["holes"] = a.obj(); o["texts"] = a.obj(); a.raw(4)
    # Konstruktionslinien des Footprints (meist leer), dann die eigenen Netze
    o["callouts"] = a.obj(); o["construction"] = a.obj(); o["local_nets"] = a.obj()
    # platziertes Bauteil mit eigenen Netzen: teils 4 Byte vor den Pins
    if o["local_nets"] and o["_c"] == "SymbolInstance" and a.d[a.p:a.p + 4] == bytes(4) \
            and a.d[a.p + 5] & 0x80:
        a.raw(4)
    o["pads"] = a.obj(); o["bondpads"] = a.obj()


@_reader("Shape", "CDesignCutout")
def _r_shape(a, o):
    a.u8(); o["style"] = a.u16(); a.raw(16)
    if a.d[a.p:a.p + 2] != sch._DOC_REF:
        a.raw(1)
    o["owner"] = a.ref(); o["attrs"] = a.obj(); o["attrpos"] = a.obj(); a.raw(6)
    o["pts"] = a.segments(); o["closed"] = bool(a.u8())
    o["cutouts"] = a.items(); o["layer"] = a.u16(); a.raw(2)


@_reader("BoardShape")
def _r_boardshape(a, o):
    a.u8(); o["style"] = a.u16(); a.raw(17); o["owner"] = a.ref()
    o["attrs"] = a.obj(); o["attrpos"] = a.obj(); a.raw(6)
    o["pts"] = a.segments(); o["closed"] = bool(a.u8())
    o["cutouts"] = a.items(); o["layer"] = a.u16(); a.raw(2)


@_reader("Copper")
def _r_copper(a, o):
    _r_shape(a, o)
    o["netname"] = a.ref(); o["terminals"] = a.obj(); o["fill"] = a.obj(); a.raw(1)


@_reader("CopperFill")
def _r_copperfill(a, o):
    """Füllfläche. Als Fläche eines Leiterbahn-Anschlusses trägt sie zusätzlich Netz und
    eigene Anschlüsse - erkennbar daran, dass ein Netzname folgt."""
    _r_shape(a, o)
    i = struct.unpack_from("<H", a.d, a.p + 1)[0]
    net = a.map[i] if i < len(a.map) else None
    designs = a.p + 3                       # leer oder eine Design-Liste
    follows = a.p + 5
    if a.d[designs:follows] != bytes(2) and _class_at(a, designs) == "CDesignList":
        follows = None                      # Länge erst nach dem Lesen bekannt
    list_follows = follows is None or (struct.unpack_from("<H", a.d, follows)[0] == 0xFFFF
                                       or _class_at(a, follows) == "CCopperTerminalArray")
    # Netzname gelesen; mit Design-Liste auch aus einem übersprungenen Bereich („?“)
    known = ("CNetName", "?") if follows is None else ("CNetName",)
    if a.d[a.p] == 1 and isinstance(net, dict) and net["_c"] in known \
            and (follows is None or a.d[designs:follows] == bytes(2)) and list_follows:
        a.u8(); o["netname"] = a.ref(); o["designs"] = a.obj(); o["terminals"] = a.obj()
        o["copper"] = _optional(a)               # eigenes Kupfer (meist leer)
        a.raw(0 if a.old else 3)                 # 3 Byte gibt es erst ab Schema 7308


@_reader("Area")
def _r_area(a, o):
    _r_shape(a, o); a.raw(4); o["name"] = a.s(); a.raw(2)


@_reader("AttrPos")
def _r_attrpos(a, o):
    """Anzeige eines Attributs, u.a. die RefDes auf der Lage „Component Name“."""
    o["visible"] = a.u8(); o["name"] = a.u16(); a.u8(); o["owner"] = a.ref(); a.raw(10)
    o["style"] = a.u16(); a.u8(); o["x"] = a.i32(); o["y"] = a.i32()
    o["angle"] = round(a.i32() * sch.ANGLE_UNIT, 5); o["layer"] = a.u16()
    a.u32(); o["justify"] = a.u32(); a.u16()


@_reader("Text")
def _r_text(a, o):
    o["text"] = a.s(); a.ref(); a.raw(6); o["owner"] = a.ref(); a.raw(10)
    o["style"] = a.u16(); a.u8(); o["x"] = a.i32(); o["y"] = a.i32()
    o["angle"] = round(a.i32() * sch.ANGLE_UNIT, 5); o["layer"] = a.u16()
    a.u32(); o["justify"] = a.u32(); a.u16()


@_reader("CNetName")
def _r_netname(a, o):
    """Netzname wie im Schaltplan. Bettet er sein Netz als Besitzer ein, ist dessen
    Nachlauf nicht immer gleich lang (Board A: Netz mit Pad am Knoten): dann steht der
    Name früher, davor nur Null-Byte."""
    o["owner"] = a.ref()
    d, p = a.d, a.p
    if d[p + 10:p + 13] != sch._STR:
        q = d.find(sch._STR, p, p + 10)
        if q >= 0 and not any(d[p:q]):
            a.p = q - 10
    a.raw(10); o["name"] = a.s(); o["netclass"] = a.ref()
    a.raw(10); o["colour"] = a.u32(); o["id"] = a.u32()


@_reader("TrackStyle")
def _r_trackstyle(a, o):
    _head(a, o); o["name"] = a.s(); a.u32(); o["width"] = a.i32()


@_reader("SymbolDef")
def _r_symdef(a, o):
    sch._READERS["SymbolDef"](a, o)


@_reader("CCompVariantParams")
def _r_compvariant(a, o):
    _head(a, o); o["name"] = a.s(); a.raw(6)
    _name_class(a, "CVariantList"); o["list"] = a.obj()


@_reader("Net")
def _r_net(a, o):
    _head(a, o); o["netname"] = a.ref(); o["conns_a"] = a.obj(); o["nodes"] = a.obj(); a.raw(1)
    o["designs"] = a.obj(); a.raw(4); o["conns"] = a.obj()
    _optional(a); _optional(a); a.raw(5)


@_reader("CCopperTerminal", "CTrackTerminal")
def _r_copperterminal(a, o):
    _head(a, o); o["x"] = a.i32(); o["y"] = a.i32(); a.raw(3); o["netname"] = a.ref(); a.raw(16)


@_reader("ViaPin")
def _r_viapin(a, o):
    """Via: Ort, Pad-Style (Pad und Bohrung) und Lagenpaar."""
    o["owner"] = a.ref(); a.raw(10); o["x"] = a.i32(); o["y"] = a.i32(); a.u8()
    o["style"] = a.u16(); a.raw(18); o["span"] = a.u16()


@_reader("Connection")
def _r_connection(a, o):
    """Leiterbahn: Polylinie auf einer Lage; `style` gibt die Breite, ein Segment mit
    eigenem Stil („extra“) hat eine andere."""
    _head(a, o); o["pts"] = a.segments(track=True); a.raw(3); o["layer"] = a.u16()
    a.ref(); o["end_a"] = a.ref(); o["end_b"] = a.ref(); o["style"] = a.u16()
    o["terminals"] = a.obj(); a.raw(6)


@_reader("Junction")
def _r_junction(a, o):
    o["owner"] = a.ref(); a.raw(10); o["x"] = a.i32(); o["y"] = a.i32(); a.u8()
    o["style"] = a.u16(); o["netname"] = a.ref(); a.raw(16); o["layer"] = a.u16(); a.s(); a.raw(3)
    # Pad am Knoten (meist leer); mit Pad stehen dahinter 4 statt 2 Byte (Board A)
    o["pad"] = a.obj(); a.raw(4 if o["pad"] is not None else 2)


@_reader("Ratline")
def _r_ratline(a, o):
    _head(a, o); o["pts"] = a.segments(); a.raw(3); o["layer"] = a.u16(); a.raw(2)
    o["end_a"] = a.ref(); o["end_b"] = a.ref(); o["style"] = a.u16(); a.raw(1)


@_reader("Circle")
def _r_circle(a, o):
    """Kreisförmige Fläche: Form, dahinter Mittelpunkt und Name."""
    _r_shape(a, o); a.raw(8); o["x"] = a.i32(); o["y"] = a.i32(); o["name"] = a.s()


@_reader("OpenConnection")
def _r_openconnection(a, o):
    """Angefangene Leiterbahn: nur an einem Ende angeschlossen."""
    _head(a, o); o["pts"] = a.segments(); a.raw(3); o["layer"] = a.u16()
    o["style"] = a.u16(); o["end_a"] = a.ref()


@_reader("MountingHole")
def _r_hole(a, o):
    _head(a, o); o["x"] = a.i32(); o["y"] = a.i32(); a.u8(); o["style"] = a.u16(); a.raw(29)


@_reader("CStarPoint")
def _r_starpoint(a, o):
    _head(a, o); o["id"] = a.u32(); o["name"] = a.s(); o["nodes"] = a.obj()


@_reader("CStarPointNode")
def _r_starpointnode(a, o):
    o["owner"] = a.ref(); o["attrs"] = a.obj(); o["attrpos"] = a.obj(); a.raw(6)
    o["x"] = a.i32(); o["y"] = a.i32(); a.raw(3); o["netname"] = a.ref(); a.raw(16)


@_reader("CDrillIdPad")
def _r_drilltable(a, o):
    """Bohrtabelle - reine Zeichnung am Ende des Stroms, ihr Aufbau ist nicht
    entschlüsselt, das Lesen endet hier."""
    a.unread.append((a.p, len(a.d)))
    raise _EndOfDesign


# ======================================================================= Dokument
class PcbDoc(sch.PulsonixDoc):
    """Geparstes Layout. `objects` ist die Objekttabelle, `layers` {Index: Lagenname}
    der Lagen aus der Lagentabelle, `origin` der Koordinatenursprung (10 nm),
    `pad_styles` {Index: Pad-Style}, `line_widths` {Index eines Linienstils: Breite}, `side_layers` {Index: Name} der Lagen, die erst dort
    erklärt werden (Lötstopp, „<Top Side>“ …), `via_sides` {Index eines Lagenpaars: erreichte
    Außenseiten}."""

    def __init__(self, data: bytes):                    # noqa: D107 - eigener Ablauf
        a, self.journal_entries = sch.open_archive(data, BUILTIN, readers=READERS,
                                                   sym_body=_sym_body)
        self.schema = a.schema
        self.unparsed: list[tuple[int, int]] = []
        self.layers: dict[int, str] = {}
        self._layer_base = 5 + self.journal_entries + LAYER_CODE
        self._net_class = 5 + self.journal_entries + NET_CODE
        self._a = a
        self.objects = a.map
        self.origin = self._read_origin()
        try:
            self.pad_styles = self._read_pad_styles()
            self._parse()
        except (FormatError, struct.error, IndexError) as e:
            # über das Dateiende gelesen = Format nicht verstanden; Schema nennen: der
            # Leser ist an 7308 ermittelt, andere sind offen
            msg = str(e) if isinstance(e, FormatError) else f"Datensatz nicht verstanden ({e})"
            if a.schema != CHECKED_SCHEMA:
                msg += f" (Schema {a.schema}; der Leser ist an {CHECKED_SCHEMA} geprüft)"
            raise FormatError(msg) from e
        self.unparsed += a.unread
        self._names = {o["_i"]: o["name"] for o in self.of_class("AttrName")}

    # --- Ablauf
    def _need(self, name: str, start: int = 0) -> int:
        p = self._decl_pos(name, start)
        if p < 0:
            raise FormatError(f"{name} nicht gefunden")
        return p

    def _calibrate(self, count: int):
        """Objektzähler hinter einem übersprungenen Bereich setzen."""
        a = self._a
        del a.map[count:]
        while len(a.map) < count:
            a.map.append({"_c": "?", "_i": len(a.map)})

    def _read(self, start: int, end: int):
        """Objekte ab `start` bis `end` lesen; Felder des Dokuments dazwischen
        überspringen."""
        a, d = self._a, self._a.d
        self.unparsed.append((a.p, start))
        a.p = start
        while a.p < min(end, len(d) - 8):
            u = struct.unpack_from("<4H", d, a.p)
            if u[0] > 255 and u == tuple(range(u[0], u[0] + 4)):      # Verweisliste
                n = 0
                while struct.unpack_from("<H", d, a.p + 2 * n)[0] == u[0] + n:
                    n += 1
                a.p += 2 * n
            elif self._is_obj_start(a.p):
                try:
                    o = a.obj()
                except _EndOfDesign:
                    return
                if isinstance(o, dict):
                    self._skip_back_refs(o["_c"])
            else:
                a.p += 1

    def _skip_back_refs(self, cls: str):
        """Hinter einem Objekt einer Liste: weitere Einträge, die nur auf schon gelesene
        Objekte derselben Klasse verweisen (z.B. Symbole, die ein Netz vorher eingebettet
        hat). Ohne diesen Schritt läse der Scanner sie byteweise und träfe zufällig ein
        Klassen-Tag. Nur dieselbe Klasse: ein Feld dahinter sieht sonst leicht wie ein
        Verweis aus."""
        a, d = self._a, self._a.d
        while a.p + 2 <= len(d):
            w = struct.unpack_from("<H", d, a.p)[0]
            o = a.map[w] if 0 < w < len(a.map) else None
            if not isinstance(o, dict) or o["_c"] != cls:
                return
            a.p += 2

    def _parse(self):
        a = self._a
        a.p = self._need("CAttributeNameArray")
        self._read(a.p, self._need("CLayerClassList"))
        self._read_styles_and_layers()
        # --- Bibliothek, Netze: der erste Footprint nennt seinen eigenen Index
        sym = self._need("CSymbolArray")
        first = sym + 6 + len("CSymbolArray") + 2 + 2 + 20
        self._calibrate(struct.unpack_from("<H", a.d, first)[0] - 2)
        board = self._decl_pos("CBoardArray")           # fehlt ohne Platinenkontur
        origin = self._need("COriginList")
        dims = self._decl_pos("CDimensionList")
        end = board if board >= 0 else origin
        self._read(sym, dims if 0 <= dims < end else end)
        # --- Kontur: die erste Punktliste nennt den Index ihrer Form
        if board >= 0 and (a.p <= board or 0 <= dims < board):
            self._calibrate(self._first_owner(board) - 2)
            self._read(board, self._need("COriginList"))
        # --- Netze hinter den Board-Daten
        resume = (self._resume_nets(self._need("COriginList"))
                  or self._resume_components(self._need("COriginList")))
        if resume:
            start, count = resume
            self._calibrate(count)
            # Ende: Fehlerliste, ohne sie die Änderungsliste (beides nicht gelesen)
            ends = [p for p in (self._decl_pos(n, start) for n in ("CErrorArray",
                                                                   "CChangeItemList")) if p >= 0]
            self._read(start, min(ends) if ends else len(a.d))

    def _read_pad_styles(self) -> dict:
        """Pad-Styles mit ihren Ausnahmen je Lage (z.B. Lötstoppöffnung eines Vias) ->
        {Objektindex: Style}. Der Bereich wird nicht feldweise gelesen: Jedes Objekt darin
        wird an seinem Klassen-Tag erkannt und gezählt, daraus folgt sein Index. Den
        Zähler liefert die erste Ausnahmeliste, die ihren Style nennt; jede weitere prüft
        ihn."""
        d, decl = self._a.d, self._a.decl
        start = self._need("CPadStyleArray")
        end = self._need("CHatchStyleList", start)

        def find_all(pattern):
            return [start + m.start() for m in re.finditer(pattern, d[start:end], re.S)]

        def tag(index):
            return re.escape(struct.pack("<H", 0x8000 | index))

        def builtin(code):
            return tag(5 + self.journal_entries + code)

        declared = {}                                   # Klasse -> Position hinter dem Namen
        for name in ("CPadStyleExceptionList", "CPadStyleException", "CSegment",
                     "CDrillException", "CPadShapeList", "CPadShape"):
            p = d.find(decl + struct.pack("<H", len(name)) + name.encode(), start, end)
            if p >= 0:
                declared[name] = p + 6 + len(name)
        styles_at = find_all(builtin(PAD_STYLE_CODE) + rb"[\x00-\x0f]\x00\x00\x00")
        layers_at = find_all(builtin(LAYER_CODE) + re.escape(sch._DOC_REF)
                             + rb"\x00{10}\xff\xfe\xff")
        first = declared.get("CPadStyleExceptionList")
        if first is None or not styles_at:
            raise FormatError("Pad-Styles: kein Anker für den Objektindex")
        # vor der ersten Liste stehen nur die Klasse und das Feld selbst (2) und Styles
        anchor = struct.unpack_from("<H", d, first)[0]
        base = anchor - (2 + sum(q < first for q in styles_at) - 1)
        events = [(q, "style") for q in styles_at] + [(q, "layer") for q in layers_at]
        index_of = {}                                   # deklarierte Klasse -> ihr Index
        for name, q in sorted(declared.items(), key=lambda kv: kv[1]):
            events.append((q - 6 - len(name), "class " + name))
        styles, layer_names, pending = {}, {}, []
        rel, current = 2, None
        queue = sorted(events)
        i = 0
        while i < len(queue):
            p, kind = queue[i]
            i += 1
            if kind.startswith("class "):
                name = kind[6:]
                index_of[name] = base + rel
                rel += 1
                if name == "CSegment":                  # nur Klasse, Punkte stehen inline
                    continue
                kind, p = name, declared[name]
                more = {"CPadStyleExceptionList": rb"(?=..)",
                        "CPadStyleException": rb"[\x00-\x0f]\x00\x00\x00",
                        "CDrillException": rb"(?=..)",
                        # zusammengesetzte Pad-Form: Liste der Teilformen (nur gezählt)
                        "CPadShapeList": rb"(?=..)",
                        "CPadShape": rb"[\x00-\x0f]\x00\x00\x00"}[name]
                queue += [(q, name) for q in find_all(tag(index_of[name]) + more) if q > p]
                queue[i:] = sorted((q + (2 if k == name and q > p else 0), k)
                                   for q, k in queue[i:])
            if kind == "style":
                current = self._pad_geometry(p + 2)
                n = current.pop("_end") + 4
                current["name"] = self._string(n + 3)
                e = n + 4 + 2 * d[n + 3]
                current["flags"], current["drill"] = struct.unpack_from("<4xIi", d, e)
                current["exceptions"] = {}
                styles[base + rel] = current
            elif kind == "layer":
                layer_names[base + rel] = self._string(p + 2 + 2 + 10 + 3)
            elif kind == "CPadStyleExceptionList":
                if struct.unpack_from("<H", d, p)[0] != max(styles):
                    raise FormatError("Pad-Styles: Zählung passt nicht zu den Verweisen")
            elif kind == "CPadStyleException":
                exc = self._pad_geometry(p)
                pending.append((current, exc.pop("_end") + 8, exc))
            rel += 1
        for style, q, exc in pending:                   # Lage: hier erklärt oder Verweis
            w = struct.unpack_from("<H", d, q)[0]
            name = self._string(q + 2 + 2 + 10 + 3) if w & 0x8000 else layer_names.get(w)
            style["exceptions"][name] = exc
        self.side_layers = layer_names
        return styles

    def _pad_geometry(self, p: int) -> dict:
        """Form eines Pad-Styles bzw. einer Ausnahme ab `p`; „_end“ = Position dahinter."""
        d = self._a.d
        shape, w, h, radius, off_x = struct.unpack_from("<H2x4i", d, p)
        at = p + 41
        pts = []
        # freie Form (Form 0): Punktzahl und Punkte; sonst steht hier ein anderer Wert
        n = struct.unpack_from("<I", d, at)[0] if shape == 0 else 0
        if n:
            q = at + 4
            if struct.unpack_from("<H", d, q)[0] == 0xFFFF:
                q += 6 + struct.unpack_from("<H", d, q + 4)[0]
            else:
                q += 2
            for _ in range(n):
                x, y, kind = struct.unpack_from("<6xiiB", d, q)
                q += 15
                pt = {"x": x, "y": y}
                if kind == 1:
                    pt["arc_dir"] = d[q]                # 1 = gegen den Uhrzeigersinn
                    pt["arc"] = round(struct.unpack_from("<i", d, q + 2)[0] * sch.ANGLE_UNIT, 5)
                    q += 6
                pts.append(pt)
            end = q + 7                     # dahinter 7 Byte mehr als ohne Punkte
        else:
            end = p + 45
        return {"shape": shape, "w": w, "h": h, "radius": radius, "off_x": off_x, "pts": pts,
                "_end": end}

    def _read_styles_and_layers(self):
        """Textstile bis zur Lagentabelle. Zähler: Das erste Schriftfeld nach der
        Deklaration der Schriftklasse verweist auf diese Klasse."""
        a, d = self._a, self._a.d
        styles, font = self._need("CTextStyleArray"), self._need("CTypeFont")
        tag = d[styles + 6 + len("CTextStyleArray") + 2:][:2]
        n_before = d[styles:font].count(tag + sch._DOC_REF)
        pat = re.compile(rb"(.[\x80-\x8f])\x01\x00\x00{10}", re.S)
        m = next((m for m in pat.finditer(d, font, font + 2500) if m.group(1) != tag), None)
        if not m:
            raise FormatError("Schriftverweis der Textstile nicht gefunden")
        cls = struct.unpack("<H", m.group(1))[0] & 0x7FFF
        self._calibrate(cls - 2 - n_before)
        self.line_widths = self._read_line_widths(styles, len(a.map))
        layers = self._need("CLayerArray")
        self._read(styles, layers)
        self._count_layers(layers, self._after_layers(layers))
        self.via_sides = self._read_layer_spans(self._need("CLayerSpanList", layers))

    def _after_layers(self, start: int) -> int:
        """Ende der Lagentabelle samt Lagenpaaren: die Gruppen, ohne Gruppen (Platine nur
        mit Footprints, z.B. zur Bibliothekspflege) die Attribut-Vorgaben."""
        for name in ("CGroupArray", "CAttributeDefaultList"):
            p = self._decl_pos(name, start)
            if p >= 0:
                return p
        raise FormatError("Ende der Lagentabelle nicht gefunden")

    def _read_line_widths(self, end: int, next_index: int) -> dict:
        """Linienstile („Component Outlines“, Thermal-Stege …) -> {Objektindex: Breite}.
        Sie stehen unmittelbar vor den Textstilen, deren Zähler bekannt ist."""
        d = self._a.d
        start = self._need("CLineStyleArray")
        tag = struct.pack("<H", 0x8000 | (5 + self.journal_entries + LINE_STYLE_CODE))
        pat = re.escape(tag + sch._DOC_REF) + rb"\x00{10}\xff\xfe\xff"
        found = [start + m.end() - 3 for m in re.finditer(pat, d[start:end], re.S)]
        first = next_index - len(found)
        out = {}
        for k, p in enumerate(found):
            out[first + k] = struct.unpack_from("<i", d, p + 4 + 2 * d[p + 3] + 4)[0]
        return out

    def _read_layer_spans(self, start: int) -> dict:
        """Lagenpaare der Vias („Layer Spans“) -> {Objektindex: Seiten, die der Via
        erreicht}. Sie folgen auf die Lagentabelle (Klasse, Liste, Klasse der Einträge);
        ein zusammengesetztes Paar bringt als weiteres Objekt seine Teilliste mit. Das
        erste Paar ist die Durchkontaktierung und nennt damit die beiden Außenseiten."""
        d = self._a.d
        end = self._after_layers(start)
        found =[m.end() for m in re.finditer(re.escape(b"\x24\x00\x00\x00\xff\xff\xff\xff"), d[start:end])]
        index, spans, sides = max(self.layers) + 4, {}, None
        for pos in found:
            first, last, composite = struct.unpack_from("<3H", d, start + pos)
            if sides is None:
                sides = {first: "top", last: "bottom"}
            spans[index] = {sides[x] for x in (first, last) if x in sides}
            index += 2 if composite else 1
        return spans

    def _count_layers(self, start: int, end: int):
        """Lagentabelle: Jede neue Lage ist ein Objekt, ein neues Material ein weiteres
        (beim ersten samt Klassendeklaration). Bereits früher gelesene Lagen stehen nur
        als Verweis da und zählen nicht."""
        d = self._a.d
        index = len(self._a.map) + 2                    # hinter Klasse und Liste
        body = re.escape(sch._DOC_REF) + rb"\x00{10}\xff\xfe\xff(.)"
        layer_tag = re.escape(struct.pack("<H", 0x8000 | self._layer_base))
        events = [(m.start(), "layer", m) for m in re.finditer(layer_tag + body, d[start:end], re.S)]
        decl = d.find(self._a.decl + struct.pack("<H", 9) + b"CMaterial", start, end) - start
        if decl >= 0:
            events.append((decl, "decl", None))
        material = None
        for pos, kind, m in sorted(events, key=lambda e: e[0]):
            if kind == "decl":
                material = index                        # Klasse, dann das erste Material
                index += 2
                more = re.escape(struct.pack("<H", 0x8000 | material)) + body
                for mm in re.finditer(more, d[start + pos:end], re.S):
                    events.append((pos + mm.start(), "material", mm))
                break
            self.layers[index] = self._string(start + m.end() - 1)
            index += 1
        if material is None:
            return
        for pos, kind, m in sorted((e for e in events if e[0] > decl), key=lambda e: e[0]):
            if kind == "layer":
                self.layers[index] = self._string(start + m.end() - 1)
            index += 1

    def _string(self, length_pos: int) -> str:
        n = self._a.d[length_pos]
        return self._a.d[length_pos + 1:length_pos + 1 + 2 * n].decode("utf-16-le", "replace")

    def _first_owner(self, start: int) -> int:
        """Besitzer der ersten Punktliste hinter `start` (= Index der Form)."""
        m = re.compile(rb"[\x02-\xff]\x00\x00\x00..(..)\x00\x00\x00\x00",
                       re.S).search(self._a.d, start + 17, start + 400)
        if not m:
            raise FormatError("Platinenkontur nicht gefunden")
        return struct.unpack("<H", m.group(1))[0]

    def _resume_nets(self, after: int):
        """Fortsetzung der Netze hinter den Board-Daten -> (Position, Zähler). Anker ist
        das erste Netz: Seine erste Kindliste nennt als Besitzer das Netz selbst."""
        net_tag = re.escape(struct.pack("<H", 0x8000 | (self._net_class))) + re.escape(sch._DOC_REF)
        pat = re.compile(net_tag + rb"\x00{10}.[\x00-\x7f](?:\x00\x00){0,3}?.[\x80-\xfe](..)", re.S)
        m = pat.search(self._a.d, after)
        if not m:
            return None
        return m.start(), struct.unpack("<H", m.group(1))[0]

    def _resume_components(self, after: int):
        """Ohne Netze (Platine nur mit Footprints): Fortsetzung an der Bauteilliste ->
        (Position, Zähler). Anker ist das erste Bauteil: Seine Symbolliste nennt es als
        Besitzer; davor liegen die Klasse der Bauteilliste und die Liste selbst."""
        d, name = self._a.d, "CComponentArray"
        comp = self._decl_pos(name, after)
        inst = self._decl_pos("CSymbolInstanceArray", comp) if comp >= 0 else -1
        first = comp + 6 + len(name) + 2                # hinter Klasse und Besitzer
        component_tag = 0x8000 | (5 + self.journal_entries + 0x36)
        if comp < 0 or not 0 < inst - comp < 300 \
                or struct.unpack_from("<H", d, first)[0] != component_tag:
            return None
        owner = struct.unpack_from("<H", d, inst + 6 + len("CSymbolInstanceArray"))[0]
        return comp, owner - 2

    def _read_origin(self) -> tuple[int, int]:
        p = self._need("COriginList") + 6 + len("COriginList")
        return struct.unpack_from("<ii", self._a.d, p + 2 + 2 + 2 + 10)

    # --- Zugriff
    def components(self) -> list[tuple[dict, dict]]:
        """[(Component, platzierte Instanz)] aller Bauteile."""
        out = []
        for c in self.of_class("Component"):
            for i in (c.get("instances") or {}).get("items", []):
                if i.get("_c") == "SymbolInstance" and "x" in i:
                    out.append((c, i))
                    break
        return out

    def free_instances(self) -> list[dict]:
        """Platzierte Symbole ohne Bauteil: Testpunkte, Sternpunkte, Logos, Zeichnungs-
        köpfe. Ihr `component` verweist auf die Design-Wurzel statt auf ein Bauteil."""
        return [i for i in self.of_class("SymbolInstance")
                if "x" in i and (self.get(i.get("component")) or {}).get("_c") != "Component"
                and (self.get(i.get("owner")) or {}).get("_c") != "SymbolDef"]

    def board_shapes(self) -> list[dict]:
        return self.of_class("BoardShape")

    def attr_name(self, idx) -> str | None:
        return self._names.get(idx)

    def summary(self) -> dict:
        cnt = collections.Counter(o["_c"] for o in self.objects if isinstance(o, dict))
        return {"schema": self.schema, "objects": len(self.objects),
                "components": len(self.components()), "footprints": cnt["SymbolDef"],
                "nets": cnt["Net"], "layers": len(self.layers),
                "origin_mm": tuple(v * sch.UNIT_M * 1000 for v in self.origin)}


def load(path: str) -> PcbDoc:
    return PcbDoc(sch.read_contents(path, "CPcbDocument"))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    for k, v in load(argv[1]).summary().items():
        print(f"{k:12} {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
