"""
pulsonix_sch.py - Reader für native Pulsonix-Schaltpläne (.sch).

Analog zu altium_schdoc.py: liest die Rohstruktur verlustarm als Objektgraph, KEINE
L1-Semantik (die baut build_l1_pulsonix.py). Formatbeschreibung, Klassen und offene
Punkte: docs/pulsonix-sch-format.md.

Format (Kurzfassung)
--------------------
OLE2-Compound-File; der Stream ``Contents`` ist eine MFC-CArchive-Serialisierung:

* String ``FF FE FF <n:u8>`` (bei 0xFF ``<n:u16>``) + UTF-16LE.
* Neue Klasse ``FF FF <schema:u16> <len:u16> <Name>``; Klassen-Tag ``0x8000|Index``;
  Rückverweis = Index (u16); 0 = Null. Klassen und Objekte teilen einen Zähler.
* Index 1 = Dokument, 2-4 = Journal-Klassen/-Objekt, dann N Undo-Einträge, dann 66
  eingebaute, im Stream namenlose Klassen (``BUILTIN``), danach die benannten.
* Objekte werden beim ersten Verweis eingebettet (Tiefensuche): ein Netz zieht seine
  Knoten, ein Pin seine Symbolinstanz, die Symbolinstanz ihr Bauteil.
* Längen int32 in 10 nm, Winkel int32 in 1/100000 Grad, y wächst nach oben.

Einige Einstellungsblöcke (Defaults, Designregeln, CAM-Plots, Farben, Ursprünge)
werden nicht feldweise gelesen. Der Objektzähler wird dahinter an Ankern aus den
Daten neu bestimmt (``_calibrate``); ihre Inhalte fehlen im Ergebnis.

Aufruf: pulsonix_sch.py <datei.sch> [--json <out.json>]
"""
from __future__ import annotations

import collections
import json
import os
import re
import struct
import sys

import olefile

UNIT_M = 1e-8            # interne Längeneinheit: 10 nm
ANGLE_UNIT = 1e-5        # Winkel in 1/100000 Grad
N_BUILTIN = 66           # eingebaute Klassen nach dem Journal (Pulsonix 14, Schema 7308)

# Eingebaute Klassen: Code (Index - Basis) -> Name. Nur die erkannten; der Rest heißt
# "B<code>" und hat keinen Leser.
BUILTIN = {
    0x00: "Origin", 0x03: "Part", 0x04: "LineStyle", 0x06: "TestPoint", 0x09: "SymbolDef",
    0x0C: "Shape", 0x10: "Node", 0x11: "ErrorMarker", 0x14: "SymbolInstance",
    0x16: "BlockInstance", 0x18: "Connection", 0x19: "AttrPos", 0x1A: "TextStyle",
    0x1B: "Net", 0x20: "AttrName", 0x21: "BlockDesign", 0x27: "Text", 0x2C: "Group",
    0x2E: "Page", 0x2F: "PadStyle", 0x30: "Bus", 0x32: "TrackStyle", 0x33: "NetClass",
    0x35: "Pad", 0x36: "Component",
}

# Pin-Types nach ihrer festen Nummer (CPinTypeName.id) -> L1-Begriff
PIN_TYPES = {1: "output", 2: "input", 3: "bidirectional", 4: "open_collector",
             5: "or_tieable", 6: "tri_state", 7: "terminator", 8: "power", 9: "ground",
             10: "open_emitter", 11: "no_connect", 12: "passive", 14: "pcb_connect",
             15: "mounting_hole", 16: "ancillary_pad"}
# Formen der Pin-Styles (PadStyle.shape); beobachtet, weitere Werte unbekannt
PAD_SHAPES = {1: "round", 2: "square", 10: "cross"}

_STR = b"\xff\xfe\xff"
_DOC_REF = struct.pack("<H", 1)               # Verweis auf das Dokument


class FormatError(Exception):
    """Datei passt nicht zum bekannten Format (Version, Struktur)."""


def read_contents(path: str, expected: str = "CScmDocument") -> bytes:
    if not olefile.isOleFile(path):
        raise FormatError(f"{path}: kein OLE2-Compound-File")
    with olefile.OleFileIO(path) as ole:
        # Streamnamen tragen teils ein Steuerzeichen-Präfix (\x05)
        streams = {"/".join(e).lstrip("\x01\x05"): e for e in ole.listdir()}
        if "Contents" not in streams:
            raise FormatError(f"{path}: kein Contents-Stream")
        ftype = (ole.openstream(streams["File_Type"]).read().decode("ascii", "replace").strip()
                 if "File_Type" in streams else "")
        if ftype != expected:
            raise FormatError(f"{path}: File_Type {ftype!r}, erwartet {expected}")
        return ole.openstream(streams["Contents"]).read()


# ======================================================================= Archiv
class _Archive:
    """CArchive-Strom. `readers` (Klasse -> Leser) und `sym_body` (gemeinsamer Teil der
    Symbole) tauscht der Layout-Leser aus (capabilities/layout/pulsonix_pcb.py)."""

    def __init__(self, data: bytes, schema: int, readers: dict | None = None, sym_body=None):
        self.readers = _READERS if readers is None else readers
        self.sym_body = sym_body or _sym_body
        self.d = data
        self.p = 0
        self.schema = schema
        self.old = schema < 7308                       # älterer Stand (Board D: 7212)
        self.decl = b"\xff\xff" + struct.pack("<H", schema)
        self.map: list = [None]
        self.unread: list = []                          # (Start, Ende) nicht gelesener Bereiche

    # --- Grundtypen
    def u8(self):
        v = self.d[self.p]; self.p += 1; return v

    def u16(self):
        v = struct.unpack_from("<H", self.d, self.p)[0]; self.p += 2; return v

    def u32(self):
        v = struct.unpack_from("<I", self.d, self.p)[0]; self.p += 4; return v

    def i32(self):
        v = struct.unpack_from("<i", self.d, self.p)[0]; self.p += 4; return v

    def f64(self):
        v = struct.unpack_from("<d", self.d, self.p)[0]; self.p += 8; return v

    def raw(self, n):
        self.p += n

    def s(self):
        d, i = self.d, self.p
        if d[i:i + 3] != _STR:
            raise FormatError(f"String erwartet bei {i:#x}")
        n, b = d[i + 3], i + 4
        if n == 0xFF:
            n, b = struct.unpack_from("<H", d, b)[0], b + 2
        self.p = b + 2 * n
        return d[b:b + 2 * n].decode("utf-16-le", "replace")

    # --- Objekte
    def _class_decl(self):
        self.u16()                                      # Schema
        n = self.u16()
        name = self.d[self.p:self.p + n].decode("ascii")
        self.p += n
        self.map.append(("class", name))
        return name

    def obj(self):
        pos = self.p
        w = self.u16()
        if w == 0:
            return None
        if w == 0xFFFF:
            cls = self._class_decl()
        elif w == 0x7FFF:
            raise FormatError(f"32-Bit-Objektindex bei {pos:#x} nicht unterstützt")
        elif w & 0x8000:
            ci = w & 0x7FFF
            if ci >= len(self.map) or not isinstance(self.map[ci], tuple):
                raise FormatError(f"Klassen-Tag {w:#x} ohne Klasse bei {pos:#x}")
            cls = self.map[ci][1]
        else:
            if w >= len(self.map) or isinstance(self.map[w], tuple):
                raise FormatError(f"Rückverweis {w:#x} ungültig bei {pos:#x}")
            return self.map[w]
        o = {"_c": cls, "_i": len(self.map), "_p": pos}
        self.map.append(o)
        reader = self.readers.get(cls)
        if reader is None:
            raise FormatError(f"Klasse {cls} bei {pos:#x} wird nicht gelesen")
        reader(self, o)
        return o

    def ref(self):
        """Objektfeld, das meist ein Rückverweis ist -> Index (oder None)."""
        o = self.obj()
        return o["_i"] if isinstance(o, dict) else None

    def items(self):
        out = []
        while (o := self.obj()) is not None:
            out.append(o)
        return out

    def read_class(self):
        """WriteClass ohne Objekt (Segmentlisten): Deklaration oder Klassen-Tag."""
        w = self.u16()
        if w == 0xFFFF:
            return self._class_decl()
        if w & 0x8000 and isinstance(self.map[w & 0x7FFF], tuple):
            return self.map[w & 0x7FFF][1]
        raise FormatError(f"Klasse erwartet bei {self.p - 2:#x}")

    def segments(self, track=False):
        """Punktliste von Formen/Leitungen/Bussen: n, Segmentklasse, n Punkte inline.
        Punkt: Besitzer, u32, x, y, Typ (0 Gerade, 1 Bogen + Richtung/Winkel); bei
        Leiterbahnen danach der Stil des Segments. Bogen: Richtung:u8 (1 = gegen den
        Uhrzeigersinn, 0 = im Uhrzeigersinn), u8 (immer 1), Winkel:i32."""
        n = self.u32()
        pts = []
        if n:
            self.read_class()
            for _ in range(n):
                self.u16(); self.u32()
                x, y, kind = self.i32(), self.i32(), self.u8()
                pt = {"x": x, "y": y}
                if kind == 1:
                    pt["arc_dir"] = self.u8(); self.u8(); pt["arc"] = round(self.i32() * ANGLE_UNIT, 5)
                elif kind != 0:
                    raise FormatError(f"Segmenttyp {kind} bei {self.p:#x}")
                if track and (style := self.u16()):
                    pt["style"] = style           # Segment mit eigenem Stil (Breite)
                pts.append(pt)
        return pts


# ======================================================================= Leser
_READERS: dict = {}


def _reader(*names):
    def deco(f):
        for n in names:
            _READERS[n] = f
        return f
    return deco


def _head(a, o):
    """Besitzer + 10 Byte: Kopf der meisten Design-Objekte."""
    o["owner"] = a.ref(); a.raw(10)


@_reader("CAttributeNameArray", "CNetNameList", "CPinTypeNameList", "CNetClassArray",
         "CPadStyleArray", "CHatchStyleList", "CLineStyleArray", "CTextStyleArray",
         "CTrackStyleArray", "CGroupArray", "CSymbolArray", "CTextArray", "CAttributePosList",
         "CDocShapeList", "CPartBodyList", "CPartRepList", "CGateArray", "CLibItemRefList",
         "CPartPinList", "CPartList", "CBlockItemList", "CPageList", "CConstructionLineList",
         "CNetArray", "CNodeArray", "CConnectionArray", "CTrackTerminalList", "CDesignList",
         "CBusTerminalArray", "CSymbolInstanceArray", "CCallOutList",
         "CComponentArray", "CBlockInstanceArray", "CErrorArray", "CBusArray", "CDibList", "CDibInstanceList")
def _r_list(a, o):
    o["owner"] = a.ref(); o["items"] = a.items()


@_reader("CControlledShapeList")
def _r_controlled_shapes(a, o):
    """Gesteuerte Formen (Splines) - reine Zeichnung, letzter Block des Streams. Ihr
    Layout ist nicht entschlüsselt; der Rest wird als nicht gelesen vermerkt."""
    o["owner"] = a.ref(); o["items"] = []
    a.unread.append((a.p, len(a.d))); a.p = len(a.d)


@_reader("CAttributeArray")
def _r_attr_array(a, o):
    o["owner"] = a.ref(); o["items"] = a.items(); a.ref()      # Verweis auf die Namenstabelle


@_reader("CAttribute")
def _r_attr(a, o):
    _head(a, o); o["name"] = a.u16(); o["value"] = a.s(); a.u16()


@_reader("AttrName")
def _r_attr_name(a, o):
    _head(a, o); o["name"] = a.s(); a.raw(12); a.s(); o["applies"] = a.u16()


@_reader("NetClass")
def _r_netclass(a, o):
    _head(a, o); o["name"] = a.s(); o["colour"] = a.u32(); a.u32()
    o["rules"] = a.obj(); a.raw(6)


@_reader("CNetName")
def _r_netname(a, o):
    _head(a, o); o["name"] = a.s(); o["netclass"] = a.ref()
    a.raw(10); o["colour"] = a.u32(); o["id"] = a.u32()


@_reader("CRuleDefList")
def _r_ruledeflist(a, o):
    o["owner"] = a.ref(); o["items"] = [a.obj()]


@_reader("CRuleDef")
def _r_ruledef(a, o):
    _head(a, o); o["spacing"] = a.obj()


@_reader("CClassSpacingRules")
def _r_classspacing(a, o):
    _head(a, o); a.raw(5); o["name"] = a.s()
    n = a.u16(); o["pairs"] = [(a.u16(), a.u16(), a.u32()) for _ in range(n)]
    a.raw(4 if a.old else 8); o["target"] = a.obj()


@_reader("CRuleTarget")
def _r_ruletarget(a, o):
    _head(a, o); a.u16(); o["name"] = a.s(); a.raw(10)


@_reader("CPinTypeName")
def _r_pintype(a, o):
    """Pin-Type (elektrische Pin-Funktion) der Technologie; `id` ist die feste Nummer
    hinter dem (umbenennbaren) Namen, siehe PIN_TYPES."""
    _head(a, o); o["name"] = a.s(); o["id"] = a.u32(); a.u8()


@_reader("PadStyle")
def _r_padstyle(a, o):
    """Pin-Style („Pad Style“ im Schaltplan): Form (PAD_SHAPES) und Größe der Pin-Marke.
    Kein Besitzer-Feld: das erste Wort ist die Form (1 Round, 2 Square, 10 Cross)."""
    o["shape"] = a.u16(); a.u16(); o["w"] = a.i32(); o["h"] = a.i32()
    a.raw(37); o["name"] = a.s(); a.raw(17)


@_reader("CHatchStyle")
def _r_hatch(a, o):
    _head(a, o); o["name"] = a.s(); a.raw(5); o["angle"] = a.u32() * ANGLE_UNIT
    a.f64(); a.f64(); a.raw(8 if a.old else 16)


@_reader("LineStyle")
def _r_linestyle(a, o):
    """Linienstil: Breite und Strichmuster (Strich, Lücke, …) in 10 nm."""
    _head(a, o); o["name"] = a.s(); a.u32(); o["width"] = a.i32()
    o["dash"] = [a.i32(), a.i32(), a.i32()]


@_reader("TextStyle")
def _r_textstyle(a, o):
    _head(a, o); o["name"] = a.s(); a.raw(4); o["height"] = a.i32(); o["width"] = a.i32()
    o["font"] = a.obj(); a.raw(3); a.s()


@_reader("CTypeFont")
def _r_typefont(a, o):
    _head(a, o); a.raw(28); o["face"] = a.s(); a.s(); a.s()


@_reader("TrackStyle")
def _r_trackstyle(a, o):
    _head(a, o); o["name"] = a.s(); a.u32(); o["width"] = a.i32(); a.u32()


@_reader("Group")
def _r_group(a, o):
    _head(a, o); a.u32(); o["name"] = a.s(); a.raw(8)


@_reader("CVariantList")
def _r_variant_list(a, o):
    """Variantenliste: die des Dokuments (alle Varianten) oder die eines Bauteils (die
    Varianten, in denen es NICHT bestückt ist). Hinter der Dokumentliste steht der
    Verweis auf die aktive Variante (u32) - als Feld des Dokuments, darum hier nur das
    Listenende gemerkt (`PulsonixDoc.current_variant`)."""
    o["owner"] = a.ref(); o["items"] = a.items(); o["end"] = a.p


@_reader("CVariant")
def _r_variant(a, o):
    _head(a, o); o["name"] = a.s(); o["desc"] = a.s()


def _sym_body(a, o):
    """Gemeinsamer Teil von Symboldefinition, Symbolinstanz und Blockinstanz:
    Attributpositionen, Grafik, Texte, Callouts, Pads/Pins."""
    o["attrpos"] = a.obj(); a.raw(10); o["shapes"] = a.obj(); a.raw(2)
    o["texts"] = a.obj(); a.raw(4); o["callouts"] = a.obj(); a.raw(2)
    # Meist leer (Null); an einer Blockinstanz steht hier eine eigene CNetArray
    # (Board B B4, Stand 2026-10-19) - Bedeutung noch offen, nur gelesen.
    o["local_nets"] = a.obj()
    o["pads"] = a.obj(); a.raw(2)


def _lib_header(a, o):
    """Bibliothekskopf: Name, Bibliothekspfad, Zeitstempel, Benutzer …, Lizenztext
    (der Lizenztext fehlt im älteren Stand)."""
    o["name"] = a.s(); o["lib"] = a.s(); a.raw(8); a.s(); o["user"] = a.s(); a.s()
    a.raw(32); a.s()
    if not a.old:
        a.s()


@_reader("SymbolDef")
def _r_symdef(a, o):
    a.i32(); a.i32(); a.raw(8); a.u32(); o["self"] = a.u16(); a.raw(10)
    _lib_header(a, o)
    a.u16(); o["attrs"] = a.obj()
    a.sym_body(a, o)


@_reader("CPadArray")
def _r_padarray(a, o):
    a.u8(); a.s(); o["owner"] = a.ref(); o["items"] = a.items()


@_reader("Pad")
def _r_pad(a, o):
    """Pin: in der Symboldefinition ein Symbol-Pin, im Design ein Bauteilpin mit Netz.
    `num` ist die Pad-Nummer des SYMBOLS (die Part-Pinnummer liefert das Gatter)."""
    o["owner"] = a.ref(); o["attrs"] = a.obj(); o["attrpos"] = a.obj(); a.raw(4)
    o["padref"] = a.ref(); o["x"] = a.i32(); o["y"] = a.i32(); a.u8(); o["style"] = a.u16()
    o["netname"] = a.ref(); o["rot"] = round(a.i32() * ANGLE_UNIT, 5); a.u16(); o["testpoint"] = a.obj()
    # Lage des Pads (Layout: Seite „<Top Side>“/„<Bottom Side>“, sonst 0)
    a.raw(2); o["starpoint"] = a.obj(); a.raw(4); o["layer"] = a.u16(); o["num"] = a.s()
    # Pin-Type der Instanz („Override“ im Pin-Dialog), 0 = vom Part-Pin
    a.u8(); o["pin_type"] = a.u16()


@_reader("TestPoint")
def _r_testpoint(a, o):
    a.u8(); o["name"] = a.s(); a.raw(12)


@_reader("CStarPoint")
def _r_starpoint(a, o):
    _head(a, o); o["id"] = a.u32(); o["name"] = a.s(); a.raw(2)


@_reader("AttrPos")
def _r_attrpos(a, o):
    """Position einer Attributanzeige (Name, Wert, RefDes …)."""
    o["visible"] = a.u8(); o["name"] = a.u16(); a.u8(); o["owner"] = a.ref(); a.raw(10)
    o["style"] = a.u16(); a.u8(); o["x"] = a.i32(); o["y"] = a.i32(); a.raw(6)
    a.u32(); o["justify"] = a.u32(); a.u16()


@_reader("Shape")
def _r_shape(a, o):
    a.u8(); o["style"] = a.u16(); a.raw(16)
    # ein Füllbyte fehlt, wenn die Form Attribute trägt (einziger Fall in Board D):
    # der Besitzer (Dokument = 1) folgt dann direkt
    if a.d[a.p:a.p + 2] != _DOC_REF:
        a.raw(1)
    o["owner"] = a.ref(); o["attrs"] = a.obj(); o["attrpos"] = a.obj(); a.raw(6)
    o["pts"] = a.segments(); a.raw(5); o["page"] = a.ref()


@_reader("Text")
def _r_text(a, o):
    o["text"] = a.s(); o["page"] = a.ref(); a.raw(6); o["owner"] = a.ref(); a.raw(10)
    o["style"] = a.u16(); a.u8(); o["x"] = a.i32(); o["y"] = a.i32(); a.raw(6)
    a.u32(); o["justify"] = a.u32(); a.u16()


@_reader("CPartBody")
def _r_partbody(a, o):
    _head(a, o); o["reps"] = a.obj(); a.raw(4); o["name"] = a.s(); o["footprints"] = a.obj()
    o["prefix"] = a.s(); a.u32(); a.u32(); a.u8(); a.s(); a.u16(); a.u16(); a.u32()


@_reader("CPartRep")
def _r_partrep(a, o):
    _head(a, o); o["name"] = a.s(); o["gates"] = a.obj(); o["pins"] = a.obj()


@_reader("CGate")
def _r_gate(a, o):
    _head(a, o); o["name"] = a.s(); o["symbols"] = a.obj(); o["pins"] = a.obj(); a.raw(8)


@_reader("CLibItemRef")
def _r_libitemref(a, o):
    _head(a, o); o["name"] = a.s(); a.s(); a.raw(32); a.s()


@_reader("CPartPin")
def _r_partpin(a, o):
    """Pin eines Parts/Gatters bzw. Port eines Blocks:
    s[0] Name, s[1] Pinnummer, s[3] Symbol-Pad (leer = frei zuordenbar);
    `pin_type` = Verweis auf CPinTypeName (0 = keiner)."""
    _head(a, o); o["s"] = [a.s() for _ in range(5)]; o["pin_type"] = a.u16(); a.raw(4)


@_reader("Part")
def _r_part(a, o):
    a.u32(); a.u8(); n = a.u32(); a.raw(4 * (n + 1))      # Versionsliste
    a.u16(); o["attrs"] = a.obj(); a.raw(8)
    _lib_header(a, o)
    o["body"] = a.ref(); a.u16()


@_reader("CAreaArray")
def _r_areaarray(a, o):
    o["owner"] = a.ref(); a.raw(4); o["shapes"] = a.obj(); a.raw(2)


@_reader("Page")
def _r_page(a, o):
    o["owner"] = a.ref(); o["attrs"] = a.obj(); o["attrpos"] = a.obj(); a.raw(6)
    o["name"] = a.s(); a.u32(); a.u8(); o["block"] = a.obj()
    a.u32(); o["self"] = a.u16(); a.raw(18); o["w"] = a.u16(); o["h"] = a.u16(); a.raw(14)


def _placement(a, o):
    o["x"] = a.i32(); o["y"] = a.i32(); o["symdef"] = a.ref(); o["angle"] = round(a.i32() * ANGLE_UNIT, 5)
    a.i32(); o["mirror"] = bool(a.u8()); o["scale"] = a.f64(); a.u32(); o["page"] = a.ref()


@_reader("BlockInstance")
def _r_blockinst(a, o):
    o["name"] = a.s(); o["design"] = a.obj(); a.raw(6); _placement(a, o)
    a.u16(); a.raw(9); a.u16(); o["component"] = a.ref(); o["attrs"] = a.obj()
    a.sym_body(a, o)


@_reader("BlockDesign")
def _r_blockdesign(a, o):
    o["owner"] = a.ref(); o["attrs"] = a.obj(); a.raw(8); o["self"] = a.u16(); a.raw(10)
    _lib_header(a, o); a.raw(12)
    _lib_header(a, {})
    o["desc"] = a.s(); o["prefix"] = a.s(); o["ports"] = a.obj()
    a.u8(); o["items_a"] = a.obj(); o["items_b"] = a.obj(); o["items_c"] = a.obj()


@_reader("CBlockNetItem", "CBlockSymInstItem")
def _r_blockitem(a, o):
    _head(a, o); a.u32(); a.u32(); o["name"] = a.s(); a.u32()


@_reader("Component")
def _r_component(a, o):
    """Logisches Bauteil: RefDes, Instanzattribute, Part, Symbolinstanzen (Gatter),
    Varianten."""
    o["owner"] = a.ref(); o["attrs"] = a.obj(); a.raw(8); o["part"] = a.ref(); a.u16()
    o["refdes"] = a.s(); a.raw(2); o["instances"] = a.obj(); a.raw(10); o["variants"] = a.obj()


@_reader("SymbolInstance")
def _r_syminst(a, o):
    """Symbol auf einem Blatt: Gatter eines Bauteils oder reines Symbol (Masse,
    Versorgung, Port, Rahmen) - dann ist `component` das Dokument."""
    _placement(a, o); a.u16(); a.raw(9); a.u16(); o["component"] = a.ref(); o["attrs"] = a.obj()
    a.sym_body(a, o)


@_reader("CCompVariantParams")
def _r_compvariant(a, o):
    """Varianten eines Bauteils: Liste der Varianten, in denen es (nicht) bestückt ist."""
    _head(a, o); o["name"] = a.s(); a.raw(6); o["list"] = a.obj()


@_reader("Net")
def _r_net(a, o):
    _head(a, o); o["netname"] = a.ref(); o["conns_a"] = a.obj(); o["nodes"] = a.obj(); a.raw(7)
    o["conns"] = a.obj()
    # Sub-Netz einer Blockinstanz (Besitzer = Blockinstanz, nicht das Dokument):
    # 4 Byte mehr im Nachlauf (Board B B4, Stand 2026-10-19)
    a.raw(9 if o["owner"] == 1 else 13)


@_reader("Node")
def _r_node(a, o):
    """Netzknoten (Verbindungspunkt von Leitungen)."""
    o["owner"] = a.ref(); o["attrs"] = a.obj(); o["attrpos"] = a.obj(); a.raw(6)
    o["x"] = a.i32(); o["y"] = a.i32(); a.u8(); a.u16(); o["netname"] = a.ref()
    a.raw(4); o["page"] = a.ref(); a.raw(10)


@_reader("Connection")
def _r_connection(a, o):
    """Leitung eines Netzes: Polylinie auf einem Blatt, Enden an Pins/Knoten."""
    _head(a, o); o["pts"] = a.segments(track=True); a.raw(5); o["page"] = a.ref()
    o["end_a"] = a.ref(); o["end_b"] = a.ref(); o["style"] = a.u16(); o["terminals"] = a.obj()
    a.raw(6)


@_reader("Bus")
def _r_bus(a, o):
    o["owner"] = a.ref(); o["attrs"] = a.obj(); o["attrpos"] = a.obj(); a.raw(6)
    o["pts"] = a.segments(); a.raw(5); o["page"] = a.ref(); o["end_a"] = a.ref()
    o["end_b"] = a.ref(); o["style"] = a.u16(); o["nets"] = a.obj(); o["terminals"] = a.obj()
    o["name"] = a.s(); a.raw(4)


@_reader("CBusTerminal")
def _r_busterm(a, o):
    o["owner"] = a.ref(); o["attrs"] = a.obj(); o["attrpos"] = a.obj(); a.raw(4); a.ref()
    o["x"] = a.i32(); o["y"] = a.i32(); a.u8(); a.u16(); o["netname"] = a.ref()
    o["rot"] = a.i32() * ANGLE_UNIT; a.raw(12); o["x2"] = a.i32(); o["y2"] = a.i32()


@_reader("ErrorMarker")
def _r_error(a, o):
    a.u8(); a.raw(5); o["x"] = a.i32(); o["y"] = a.i32(); a.i32(); a.i32()
    o["page"] = a.ref(); o["message"] = a.s()
    for _ in range(4):
        a.s()
    a.raw(43)


# ======================================================================= Dokument
def open_archive(data: bytes, builtin: dict | None = None, **kw) -> tuple[_Archive, int]:
    """Archiv mit den Einträgen, die im Strom keinen Namen tragen (Dokument, Journal,
    eingebaute Klassen) -> (Archiv, Zahl der Journal-Einträge). `builtin` = Namen der
    eingebauten Klassen, weitere Argumente an `_Archive`."""
    names = BUILTIN if builtin is None else builtin
    # Journal-Kopf: Pulsonix 14 "CJournal", älterer Stand (Schema 7212) "CJournalList"
    m = re.compile(rb"\xff\xff(..)..(CJournal(?:List)?)\x01\x00(..)", re.S).search(data, 0, 0x400)
    if not m:
        raise FormatError("Journal-Kopf nicht gefunden (andere Pulsonix-Version?)")
    n = int.from_bytes(m.group(3), "little")
    a = _Archive(data, int.from_bytes(m.group(1), "little"), **kw)
    a.map = [None, {"_c": "Document", "_i": 1}, ("class", "CJournal"),
             {"_c": "CJournal", "_i": 3}, ("class", "CJournal::CEntry")]
    a.map += [{"_c": "JournalEntry", "_i": 5 + k} for k in range(n)]
    a.map += [("class", names.get(k, f"B{k:02x}")) for k in range(N_BUILTIN)]
    return a, n


class PulsonixDoc:
    """Geparster Schaltplan. `objects` ist die Objekttabelle (Index -> dict)."""

    def __init__(self, data: bytes):
        a, self.journal_entries = open_archive(data)
        self.schema = a.schema
        self.unparsed: list[tuple[int, int]] = []     # übersprungene Bereiche (Start, Ende)
        self._a = a
        self._parse()
        self.unparsed += a.unread
        self.objects = a.map
        self._names = {o["_i"]: o["name"] for o in self.of_class("AttrName")}

    # --- Parsen
    def _decl_pos(self, name: str, start: int = 0) -> int:
        nm = name.encode("ascii")
        return self._a.d.find(self._a.decl + struct.pack("<H", len(nm)) + nm, start)

    def _calibrate(self) -> dict[int, tuple[int, int]]:
        """Übersprungene Bereiche: Start -> (Ende, Objektzähler am Ende), aus Ankern
        in den Daten bestimmt (nicht aus festen Offsets)."""
        d = self._a.d
        out = {}
        defaults = self._decl_pos("CDefaults")
        variants = self._decl_pos("CVariantList")
        namerules = self._decl_pos("CNameRuleList")
        symbols = self._decl_pos("CSymbolArray")
        if min(defaults, variants, namerules, symbols) < 0:
            raise FormatError("Einstellungsblöcke nicht gefunden")
        # Zähler am CSymbolArray: das erste Symbol trägt seinen eigenen Index
        p = symbols + 6 + len("CSymbolArray") + 2 + 2 + 20
        c_symbols = struct.unpack_from("<H", d, p)[0] - 2
        # Zähler am CNameRuleList: Klassen-Tag der Font-Parameter (Klasse bei +4)
        fp = self._decl_pos("CSpFontParams", namerules)
        tags = collections.Counter(
            m.group(1) for m in re.finditer(rb"(..)\x01\x00\x00{10}\xff\xfe\xff",
                                            d[fp + 20:symbols], re.S)
            if m.group(1)[1] & 0x80)
        if fp < 0 or not tags:
            raise FormatError("Anker CSpFontParams nicht gefunden")
        c_namerules = (int.from_bytes(tags.most_common(1)[0][0], "little") & 0x7FFF) - 4
        # Zähler am CVariantList: Klasse + Liste + Variantenklasse + Varianten
        n_var, q = 0, variants + 6 + len("CVariantList") + 2
        while struct.unpack_from("<H", d, q)[0] != 0:
            if struct.unpack_from("<H", d, q)[0] == 0xFFFF:
                q += 6 + struct.unpack_from("<H", d, q + 4)[0]
            else:
                q += 2
            q += 12                                     # Besitzer + 10 Byte
            for _ in range(2):                          # Name, Beschreibung
                q += 4 + 2 * d[q + 3]
            n_var += 1
        out[defaults] = (variants, c_namerules - 3 - n_var)
        out[namerules] = (symbols, c_symbols)
        # Ursprünge: Zähler am CNetArray aus dem Besitzer der ersten Knotenliste
        origins, nets = self._decl_pos("COriginList"), self._decl_pos("CNetArray")
        if origins < 0:
            raise FormatError("Netzliste nicht gefunden")
        if nets < origins:
            # Klasse schon vorher deklariert (Sub-Netz einer Blockinstanz): die Netzliste
            # des Dokuments trägt dann nur den Klassen-Tag -> beim Lesen bestimmen
            out[origins] = None
            return out
        nodes = self._decl_pos("CNodeArray", nets)
        if nodes < 0:
            raise FormatError("Netzliste nicht gefunden")
        net0 = struct.unpack_from("<H", d, nodes + 6 + len("CNodeArray"))[0]
        out[origins] = (nets, net0 - 2)
        return out

    def _skip_origins_by_tag(self, origins: int) -> tuple[int, int]:
        """Wie in _calibrate, aber für Netz-/Knotenliste in Tag-Form (Klassen bereits
        deklariert): Tag der Klasse + Besitzer Dokument (Verweis 1)."""
        a, d = self._a, self._a.d
        def tag(name):
            ci = next((i for i, m in enumerate(a.map)
                       if isinstance(m, tuple) and m[1] == name), None)
            if ci is None:
                raise FormatError(f"Klasse {name} nicht deklariert")
            return struct.pack("<H", 0x8000 | ci)
        nets = d.find(tag("CNetArray") + _DOC_REF, origins)
        nodes = d.find(tag("CNodeArray"), nets) if nets >= 0 else -1
        if min(nets, nodes) < 0:
            raise FormatError("Netzliste nicht gefunden")
        net0 = struct.unpack_from("<H", d, nodes + 2)[0]
        return nets, net0 - 1                           # ohne Klasseneintrag: einer weniger

    def _is_obj_start(self, p: int) -> bool:
        a = self._a
        w = struct.unpack_from("<H", a.d, p)[0]
        if w == 0xFFFF:
            return a.d[p:p + 4] == a.decl
        return bool(w & 0x8000) and (w & 0x7FFF) < len(a.map) and isinstance(a.map[w & 0x7FFF], tuple)

    def _doc_fields(self):
        """Felder des Dokuments, die wie ein Objektanfang aussehen können: vor CDibList
        stehen 8 Byte (u32 null, u32 Zähler). Null-Byte + Zähler ergibt je nach Zählerstand
        zufällig ein gültiges Klassen-Tag."""
        dib = self._decl_pos("CDibList")
        return range(dib - 8, dib) if dib >= 8 else range(0)

    def _parse(self):
        a = self._a
        skip = self._calibrate()
        fields = self._doc_fields()
        a.p = self._decl_pos("CAttributeNameArray")
        if a.p < 0:
            raise FormatError("Attributnamen-Tabelle nicht gefunden")
        end = len(a.d) - 2
        while a.p < end:
            # Felder des Dokuments selbst (zwischen seinen Objekten) überspringen
            while a.p < end and (a.p in fields or not self._is_obj_start(a.p)):
                a.p += 1
            if a.p >= end:
                break
            if a.p in skip:
                if skip[a.p] is None:
                    skip[a.p] = self._skip_origins_by_tag(a.p)
                stop, count = skip[a.p]
                self.unparsed.append((a.p, stop))
                a.p = stop
                while len(a.map) < count:
                    a.map.append({"_c": "?", "_i": len(a.map)})
                continue
            a.obj()

    # --- Zugriff
    def get(self, idx):
        if idx is None or idx >= len(self.objects):
            return None
        o = self.objects[idx]
        return o if isinstance(o, dict) else None

    def of_class(self, cls: str) -> list[dict]:
        return [o for o in self.objects if isinstance(o, dict) and o["_c"] == cls]

    def attrs(self, arr) -> dict[str, str]:
        """CAttributeArray -> {Attributname: Wert}."""
        if not arr:
            return {}
        return {self._names.get(x["name"], f"#{x['name']:x}"): x["value"] for x in arr["items"]}

    def design_attributes(self) -> dict[str, str]:
        """Vom Benutzer gesetzte Attribute am Dokument (Besitzer = Dokument, Index 1)
        -> {Attributname: Wert}; System-Attribute (<…>) und leere Werte nicht."""
        out = {}
        for a in self.of_class("CAttribute"):
            name = self._names.get(a.get("name"))
            if a.get("owner") == 1 and name and not name.startswith("<") and a.get("value"):
                out[name] = a["value"]
        return out

    def pin_type(self, idx) -> str | None:
        """Verweis auf einen Pin-Type -> L1-Begriff (PIN_TYPES), None ohne Typ."""
        o = self.get(idx) if idx else None
        if not o or o["_c"] != "CPinTypeName":
            return None
        return PIN_TYPES.get(o["id"], o["name"].lower().replace(" ", "_").replace("-", "_"))

    def name_of(self, idx) -> str | None:
        o = self.get(idx)
        return o.get("name") if o else None

    def current_variant(self) -> str | None:
        """Name der aktiven Variante, nach der Pulsonix Stückliste und Reports ausgibt
        (None ohne Varianten). Die Bauteil-Variantenlisten hängen an CCompVariantParams."""
        for vl in self.of_class("CVariantList"):
            if (self.get(vl.get("owner")) or {}).get("_c") == "CCompVariantParams" or not vl["items"]:
                continue
            cur = self.get(struct.unpack_from("<I", self._a.d, vl["end"])[0])
            return cur["name"] if cur and cur["_c"] == "CVariant" else None
        return None

    def naming(self) -> dict | None:
        """Trennzeichen aus „Design Settings ▸ Naming“, mit denen Pulsonix die Symbole
        eines Bauteils benennt: `gate_sep` zwischen Bauteil und Gattername (C21-a),
        `conn_pin_sep` zwischen Stecker und Pinname bei frei zuordenbaren Stecker-Gattern
        (X18.1). Der Block liegt im übersprungenen CNameRuleList-Bereich: Schema-Nummer,
        6 Flag-Bytes, dann je Trennzeichen 2 Flag-Bytes + String. Die Zuordnung der
        beiden ersten Strings folgt der Dialog-Reihenfolge der Pulsonix-Doku und ist an
        C21-a/X18.1 (Board B) bestätigt. None, wenn der Block nicht passt."""
        d = self._a.d
        lo, hi = self._decl_pos("CNameRuleList"), self._decl_pos("CSymbolArray")
        if min(lo, hi) < 0:
            return None
        marker = struct.pack("<I", self.schema)
        p = d.find(marker, lo, hi)
        while p >= 0:
            a = _Archive(d, self.schema)
            a.p = p + 4 + 6
            try:
                seps = []
                for _ in range(2):
                    if d[a.p] > 1 or d[a.p + 1] > 1:       # Flag-Bytes sind 0/1
                        raise FormatError("kein Naming-Block")
                    a.p += 2
                    seps.append(a.s())
                return {"gate_sep": seps[0], "conn_pin_sep": seps[1]}
            except (FormatError, IndexError):
                p = d.find(marker, p + 1, hi)
        return None

    def pages(self) -> list[dict]:
        """Blätter in der Reihenfolge der CPageList."""
        pl = self.of_class("CPageList")
        return [p for p in (pl[0]["items"] if pl else []) if p["_c"] == "Page"]

    def page_name(self, page: dict) -> str:
        """EDIF-gleicher Blattname: '<Block>:<Blatt>' für Blockblätter, sonst der Name."""
        blk = page.get("block")
        return f"{blk['name']}:{page['name']}" if blk else page["name"]

    def summary(self) -> dict:
        cnt = collections.Counter(o["_c"] for o in self.objects if isinstance(o, dict))
        return {
            "schema": self.schema, "journal_entries": self.journal_entries,
            "objects": len(self.objects), "pages": [self.page_name(p) for p in self.pages()],
            "components": cnt["Component"], "symbol_instances": cnt["SymbolInstance"],
            "nets": cnt["Net"], "connections": cnt["Connection"], "parts": cnt["Part"],
            "symbols": cnt["SymbolDef"], "variants": [v["name"] for v in self.of_class("CVariant")],
            "current_variant": self.current_variant(),
            "net_classes": sorted({o["name"] for o in self.of_class("NetClass")}),
            "unparsed_bytes": sum(e - s for s, e in self.unparsed),
        }


def load(path: str) -> PulsonixDoc:
    return PulsonixDoc(read_contents(path))


_DOC_INFO_CACHE: dict = {}                    # (Pfad, mtime) -> document_info


def document_info(path: str) -> dict:
    """Dokument-Eigenschaften aus der OLE-SummaryInformation (Pulsonix: Datei ▸
    Eigenschaften): {title, author, last_saved_by, saved (datetime)} — nur gesetzte —
    und `attributes`: die vom Benutzer gesetzten Design-Attribute (am Dokument, z.B.
    Kunde 'PCBA' = Artikelnummer der Flachbaugruppe). Die System-Design-Attribute
    (<Design Revision> …) und die Felder im Zeichnungsrahmen trägt die .sch nur leer
    bzw. als Platzhaltertexte. Gecacht je Datei und Änderungszeit (liest die ganze .sch)."""
    if not olefile.isOleFile(path):
        return {}
    key = (os.path.abspath(path), os.path.getmtime(path))
    if key not in _DOC_INFO_CACHE:
        _DOC_INFO_CACHE[key] = _document_info(path)
    return _DOC_INFO_CACHE[key]


def _document_info(path):
    with olefile.OleFileIO(path) as ole:
        meta = ole.get_metadata()
    cp = f"cp{meta.codepage}" if meta.codepage else "cp1252"

    def text(v):
        if isinstance(v, bytes):
            v = v.decode(cp, "replace")
        return (v or "").strip()
    out = {"title": text(meta.title), "author": text(meta.author),
           "last_saved_by": text(meta.last_saved_by), "saved": meta.last_saved_time}
    try:
        out["attributes"] = load(path).design_attributes()
    except FormatError:
        pass
    return {k: v for k, v in out.items() if v}


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    summ = load(argv[1]).summary()
    if len(argv) >= 4 and argv[2] == "--json":
        with open(argv[3], "w", encoding="utf-8") as f:
            json.dump(summ, f, indent=1, ensure_ascii=False)
        print(f"geschrieben: {argv[3]}")
    else:
        for k, v in summ.items():
            print(f"{k:18} {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
