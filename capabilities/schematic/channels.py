"""
channels.py - Kanäle (mehrfach eingebundene Blätter) über alle L1-Blätter eines Projekts.

Ein wiederholtes Blatt (Altium-Kanal, z. B. vier Analog-Eingänge aus EINER Vorlage) liefert
je Instanz eine L1-Seite mit `channel` = {template, label, index, block}; seine Bauteile
tragen `channel`, `refdes_tpl` (RefDes in der Vorlage, U7) und `refdes_base_tpl`, seine
kanal-eigenen Netze `name_tpl` (s. docs/l1-schematic-schema.md). Pulsonix/EDIF kennen
keine Kanäle - dann ist der Index leer und alles hier wirkt nicht.

Zwei Verbraucher:
  - findings.fold_channels: gleicher Befund in ALLEN Kanälen einer Vorlage -> EIN Befund
  - expand_instances: Factsheet-Instanz unter dem Vorlagen-RefDes (U7) gilt für jeden
    Kanal (U7A … U7D)
"""
from __future__ import annotations

from collections import defaultdict


class ChannelIndex:
    """Wer gehört zu welchem Kanal welcher Vorlage? Leer ohne Kanäle (`bool(idx)`)."""

    def __init__(self, sheets):
        self.ref = {}                      # RefDes -> (Vorlage, Kanal, RefDes in der Vorlage)
        self.unit = defaultdict(list)      # refdes_base_tpl -> [refdes_base je Kanal]
        self.net = {}                      # Netz -> (Vorlage, Kanal, Name in der Vorlage)
        self.labels = defaultdict(list)    # Vorlage -> [Kanal-Kennungen] in Blattfolge
        for l1 in (sheets or {}).values():
            ch = l1.get("channel")
            if not ch:
                continue
            tpl, lab = ch["template"], ch["label"]
            if lab not in self.labels[tpl]:
                self.labels[tpl].append(lab)
            for c in l1.get("components", []):
                if c.get("refdes_tpl"):
                    self.ref[c["refdes"]] = (tpl, lab, c["refdes_tpl"])
                    base = c.get("refdes_base") or c["refdes"]
                    if base not in self.unit[c["refdes_base_tpl"]]:
                        self.unit[c["refdes_base_tpl"]].append(base)
            for n in l1.get("nets", []):
                if n.get("name_tpl"):
                    self.net[n["name"]] = (tpl, lab, n["name_tpl"])

    def __bool__(self):
        return bool(self.labels)


def index(sheets):
    return ChannelIndex(sheets)


def expand_instances(instances, sheets, idx=None):
    """Instanzen aus project.cix auf die Kanäle verteilen: ein Schlüssel, den es als
    Bauteil nicht gibt, der aber der Vorlagen-RefDes eines Kanal-Bauteils ist (U7), gilt für
    jeden Kanal (U7A, U7B, …) mit derselben Spezifikation. Ein ausdrücklich eingetragener
    Kanal (U7B) geht vor. Gibt ein neues Dict zurück, Reihenfolge wie in project.cix."""
    idx = idx if idx is not None else index(sheets)
    if not idx:
        return dict(instances or {})
    present = {rd for l1 in sheets.values() for c in l1.get("components", [])
               for rd in (c["refdes"], c.get("refdes_base"))}
    out = {}
    for key, spec in (instances or {}).items():
        if key in present or key not in idx.unit:
            out.setdefault(key, spec)
            continue
        for unit in idx.unit[key]:
            if unit not in (instances or {}):          # eingetragener Kanal geht vor
                out.setdefault(unit, spec)
    return out
