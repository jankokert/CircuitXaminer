"""
part_pattern.py - Bestellschlüssel (Hersteller-Teilenummer) eines Factsheets lesen und
mit einer Schaltplan-Teilenummer abgleichen.

Ein Factsheet beschreibt eine Teilefamilie. Sein `part_number` ist ein Muster:

    TPS388C06<code>[RTE][R][-Q1]

  Literal     muss so dastehen (Groß/klein und Trennzeichen - _ / # . Leerzeichen
              zählen nicht: „-Q1“ passt auf „Q1“).
  <name>      eine Option; ihre erlaubten Werte stehen im Block `part_options` des
              Factsheets (`values`: Wert -> Bedeutung, optional `pattern`: Regex für
              Codes mit vielen Werten). Ohne Eintrag dort ist das Muster ungültig.
              Der Wert "" steht für „kein Buchstabe“ (DS3231M+ = 16 SO neben
              DS3231MZ+ = 8 SO); er gilt nur, wenn danach noch etwas folgt.
  [ … ]       optional, verschachtelbar: `[#[TR[M]]PBF]`.

Herstellerwissen: Codes, die ein Hersteller über viele Bauteile gleich verwendet
(TI-Gehäuse DCK/DBV, Rolle R/T, ADI-Endung -RL7 …), stehen EINMAL in
knowledge/manufacturers/<hersteller>.yaml. Eine Option holt sie mit
`values_from: ti.package` (Datei ti.yaml, Option package), `only: [...]` schränkt auf die
Werte dieses Bauteils ein, eigene `values` ergänzen bzw. ersetzen die zentrale Bedeutung
(`resolve_options`).

Abgleich (`match`): am ANFANG der Kandidaten-Teilenummer verankert. Eine Kandidatin darf
vor dem Ende des Musters aufhören — eine Library heißt oft nur `TPS388C06001`, die
fehlenden Optionen bleiben dann offen (None). Nach dem vollständigen Muster darf
noch etwas folgen (unbekannte Endungen). Der feste Anfang des Musters (bis zur ersten
Option/Gruppe) muss vollständig dastehen, sonst kein Treffer.
"""
from __future__ import annotations

import os
import re

from check_paths import KNOWLEDGE
import yamlio

MANUFACTURERS = os.path.join(KNOWLEDGE, "manufacturers")

_SEP = re.compile(r"[^A-Z0-9]")


def norm(s: str | None) -> str:
    """Vergleichsform: Großbuchstaben, nur Buchstaben und Ziffern."""
    return _SEP.sub("", (s or "").upper())


class PatternError(ValueError):
    pass


def parse(pattern: str) -> list:
    """Muster -> Tokenliste: ('lit', 'A') | ('opt', name) | ('grp', [tokens])."""
    pos = 0

    def seq(end=None):
        nonlocal pos
        out = []
        while pos < len(pattern):
            ch = pattern[pos]
            if ch == end:
                pos += 1
                return out
            if ch == "]":
                raise PatternError(f"']' ohne '[' in {pattern!r}")
            if ch == "[":
                pos += 1
                out.append(("grp", seq("]")))
            elif ch == "<":
                close = pattern.find(">", pos)
                if close < 0:
                    raise PatternError(f"'<' ohne '>' in {pattern!r}")
                name = pattern[pos + 1:close].strip()
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                    raise PatternError(f"Optionsname {name!r} ungültig in {pattern!r}")
                out.append(("opt", name))
                pos = close + 1
            else:
                for c in norm(ch):                     # Trennzeichen fallen weg
                    out.append(("lit", c))
                pos += 1
        if end:
            raise PatternError(f"'[' ohne ']' in {pattern!r}")
        return out

    return seq()


_CODES = {}


def manufacturer_codes(directory=None) -> dict:
    """Herstellerwissen {Schlüssel: Datei-Inhalt} aus knowledge/manufacturers/*.yaml;
    Schlüssel = Dateiname ohne Endung (ti, adi, …). Je Verzeichnis einmal gelesen."""
    directory = directory or MANUFACTURERS
    if directory not in _CODES:
        out = {}
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            names = []
        for fn in names:
            if fn.lower().endswith((".yaml", ".yml")):
                out[os.path.splitext(fn)[0].lower()] = yamlio.load(os.path.join(directory, fn)) or {}
        _CODES[directory] = out
    return _CODES[directory]


def resolve_options(options: dict | None, codes: dict | None = None) -> dict:
    """part_options mit aufgelöstem `values_from` (siehe Modulkopf). Zentrale Werte
    (eingeschränkt auf `only`), darüber die eigenen `values`; Bedeutung und Muster aus
    der Herstellerdatei, wenn die Option keine eigenen hat; Quellen beider Seiten.
    `from` merkt sich die Herkunft (Anzeige). Unbekannter Verweis -> PatternError."""
    codes = manufacturer_codes() if codes is None else codes
    out = {}
    for name, spec in (options or {}).items():
        spec = dict(spec or {})
        ref = spec.pop("values_from", None)
        if not ref:
            out[name] = spec
            continue
        mfr, _, opt = str(ref).partition(".")
        central = ((codes.get(mfr.lower()) or {}).get("options") or {}).get(opt)
        if central is None:
            raise PatternError(f"part_options.{name}: values_from {ref!r} unbekannt "
                               f"(knowledge/manufacturers/{mfr}.yaml, Option {opt!r})")
        cvals = {str(k): v for k, v in (central.get("values") or {}).items()}
        own = {str(k): v for k, v in (spec.get("values") or {}).items()}
        only = [str(k) for k in spec.pop("only", None) or cvals]
        missing = [k for k in only if k not in cvals and k not in own]
        if missing:
            raise PatternError(f"part_options.{name}: {', '.join(missing)} weder in "
                               f"{ref} noch in values")
        vals = {k: cvals[k] for k in only if k in cvals}
        vals.update(own)
        spec["values"] = vals
        spec.setdefault("meaning", central.get("meaning") or "")
        if central.get("pattern") and not spec.get("pattern"):
            spec["pattern"] = central["pattern"]
        spec["sources"] = list(spec.get("sources") or []) + list(central.get("sources") or [])
        own_specs = {str(k): v for k, v in (spec.get("specs") or {}).items()}
        specs = {k: dict(v) for k, v in ((central.get("specs") or {}).items()) if str(k) in vals}
        for k, v in own_specs.items():                     # Gehäuse-Kennwerte: eigene gehen vor
            specs[k] = {**specs.get(k, {}), **(v or {})}
        if specs:
            spec["specs"] = specs
        spec["from"] = (codes.get(mfr.lower()) or {}).get("manufacturer") or mfr
        out[name] = spec
    return out


def option_names(tokens) -> list[str]:
    """Optionsnamen in Reihenfolge des Musters."""
    out = []
    for t in tokens:
        if t[0] == "opt" and t[1] not in out:
            out.append(t[1])
        elif t[0] == "grp":
            out += [n for n in option_names(t[1]) if n not in out]
    return out


def stem(tokens) -> str:
    """Fester Anfang des Musters (Literale bis zur ersten Option/Gruppe)."""
    out = ""
    for t in tokens:
        if t[0] != "lit":
            break
        out += t[1]
    return out


def validate(pattern: str, options: dict | None) -> list[str]:
    """Fehlerliste: Syntax, Optionen ohne Definition, definierte aber unbenutzte."""
    try:
        toks = parse(pattern)
    except PatternError as e:
        return [str(e)]
    used, defined = option_names(toks), set(options or {})
    errs = [f"Option <{n}> nicht in part_options definiert" for n in used if n not in defined]
    errs += [f"part_options.{n} kommt im Muster nicht vor" for n in sorted(defined - set(used))]
    for n in used:
        spec = (options or {}).get(n) or {}
        if spec.get("values_from"):
            errs.append(f"part_options.{n}: values_from nicht aufgelöst (resolve_options)")
        elif not spec.get("values") and not spec.get("pattern"):
            errs.append(f"part_options.{n}: weder values noch pattern")
    return errs


def _value_alts(spec):
    """[(normierter Wert, Originalschlüssel)] längste zuerst (Backtracking probiert alle).
    Ein leerer Schlüssel ("") ist der Wert ohne Buchstaben; `match` prüft ihn nur, solange
    der Kandidat weitergeht (am Ende bleibt die Option offen)."""
    vals = [(norm(str(k)), str(k)) for k in (spec.get("values") or {})]
    return sorted((v for v in vals if v[0] or v[1] == ""), key=lambda v: -len(v[0]))


def match(pattern: str, options: dict | None, candidate: str):
    """Kandidat gegen das Muster. None ohne Treffer, sonst
    {matched: Anzahl erkannter Zeichen, complete: Muster ganz durchlaufen,
     options: {name: Wert|None}} (Originalschreibweise des Werts aus `values`;
    bei `pattern`-Optionen der erkannte Text)."""
    toks = parse(pattern)
    s = norm(candidate)
    st = stem(toks)
    if len(s) < len(st) or not s.startswith(st):
        return None
    options = options or {}
    best = None

    def run(seq, p, caps):
        nonlocal best
        if p == len(s) or not seq:                     # Kandidat zu Ende / Muster zu Ende
            res = (p, not seq, caps)
            if best is None or (res[0], res[1]) > (best[0], best[1]):
                best = res
            if p == len(s):
                return
            if not seq:
                return
        tok, rest = seq[0], seq[1:]
        if tok[0] == "lit":
            if s[p] == tok[1]:
                run(rest, p + 1, caps)
        elif tok[0] == "opt":
            spec = options.get(tok[1]) or {}
            if spec.get("pattern"):
                m = re.compile(spec["pattern"], re.I).match(s, p)
                if m and m.end() > p:
                    run(rest, m.end(), {**caps, tok[1]: m.group(0)})
            for v, orig in _value_alts(spec):
                if s.startswith(v, p) and not spec.get("pattern"):
                    run(rest, p + len(v), {**caps, tok[1]: orig})
        else:                                          # optionale Gruppe: mit / ohne
            run(list(tok[1]) + rest, p, caps)
            run(rest, p, caps)

    run(toks, 0, {})
    if best is None or best[0] < len(st):
        return None
    p, complete, caps = best
    return {"matched": p, "complete": complete,
            "options": {n: caps.get(n) for n in option_names(toks)}}


def describe(pattern: str, options: dict | None, found: dict | None) -> list[dict]:
    """Je Option: {name, meaning, from, value, value_meaning, choices: [(Wert, Bedeutung)],
    pattern} (from = Hersteller, wenn die Werte aus knowledge/manufacturers kommen) — für Anzeige (Eigenschaften-Panel, Assistent). `found` = match()['options']."""
    out = []
    for n in option_names(parse(pattern)):
        spec = (options or {}).get(n) or {}
        vals = {str(k): v for k, v in (spec.get("values") or {}).items()}
        v = (found or {}).get(n)
        out.append({"name": n, "meaning": spec.get("meaning") or "",
                    "from": spec.get("from"),                  # Herstellerwissen
                    "value": v, "value_meaning": vals.get(v) if v is not None else None,
                    "choices": list(vals.items()), "pattern": spec.get("pattern")})
    return out


def value_specs(pattern: str, options: dict | None, found: dict | None) -> list[dict]:
    """`specs` der erkannten Optionswerte in Musterreihenfolge (Gehäuse-Kennwerte wie
    {family, pins, body, ep} je Code, siehe packages.from_specs)."""
    out = []
    for n in option_names(parse(pattern)):
        v = (found or {}).get(n)
        sp = (((options or {}).get(n) or {}).get("specs") or {}).get(v) if v is not None else None
        if sp:
            out.append(dict(sp, _option=n, _value=v))
    return out


def bonding(pattern: str, pins: list | None, found: dict | None):
    """Bonding des bestellten Gehäuses aus den Factsheet-Pins (`pins[].pin_numbers`):
    (Schlüssel, {Pin-Nummer: Pin-Eintrag}) oder None. Eine Liste gilt für jedes Gehäuse
    (Schlüssel ""); eine Abbildung je Gehäuse wählt den längsten Schlüssel, der aus
    erkannten Optionswerten in Musterreihenfolge besteht (TLV803E…RDBZ: Pinout R +
    Gehäuse DBZ → „RDBZ“ vor „DBZ“). Kein passender Schlüssel → None (kein Rateschluss)."""
    pins = [p for p in pins or [] if isinstance(p, dict) and p.get("pin_numbers")]
    if not pins:
        return None
    vals = [str(found[n]) for n in option_names(parse(pattern))
            if (found or {}).get(n) is not None]
    keys = set()
    for p in pins:
        if isinstance(p["pin_numbers"], dict):
            keys |= set(map(str, p["pin_numbers"]))
    key = ""
    if keys:
        combos = {"".join(v for i, v in enumerate(vals) if mask >> i & 1)
                  for mask in range(1, 1 << len(vals))}
        hits = sorted(keys & combos, key=len)
        if not hits:
            return None
        key = hits[-1]
    out = {}
    for p in pins:
        nums = p["pin_numbers"]
        nums = nums.get(key) if isinstance(nums, dict) else nums
        for n in nums or []:
            out[str(n)] = p
    return (key, out) if out else None


def bonding_sources(fs, key=None) -> list:
    """Fundstelle des Bondings (`bonding_sources` im Factsheet) für den Gehäuse-Schlüssel
    `key` (wie `bonding` ihn liefert): eine Liste gilt für jedes Gehäuse, eine Abbildung
    je Gehäuse. Ohne bekanntes Gehäuse (`key` None) alle Fundstellen, doppelte einmal."""
    val = (fs or {}).get("bonding_sources")
    if isinstance(val, list):
        lists = [val]
    elif isinstance(val, dict):
        lists = [val.get(key) or []] if key is not None else list(val.values())
    else:
        return []
    out = []
    for lst in lists:
        for s in lst or []:
            if isinstance(s, dict) and s not in out:
                out.append(s)
    return out


def candidates(comp, db_mpn=None) -> list[tuple[str, str]]:
    """Kandidaten-Teilenummern einer Schaltplan-Komponente, beste zuerst:
    (Quelle, Text) — volle MPN aus der Bauteil-DB, Kunden-Override (Pseudoname),
    erstes Token des Library-Namens (z. B. HTN vorn, dann _Gehäuse_Funktion). KiCad nennt
    das Symbol „Bibliothek:Name“, oft mit Gehäuse in Klammern — es zählt der Name davor."""
    out = []
    if db_mpn:
        out.append(("Bauteil-DB", db_mpn))
    if comp.get("mpn_override"):
        out.append(("Override", comp["mpn_override"]))
    part = (comp.get("part") or "").strip()
    if part:
        out.append(("Library", re.split(r"[\s_(]+", part.rsplit(":", 1)[-1])[0]))
    return out


def best_factsheet(index, cands):
    """Bestes Factsheet zu den Kandidaten. index = [{file, part_number, part_options,
    …}]. Bewertung: zuerst die Reihenfolge der Kandidaten (DB-MPN vor Library-Name),
    dann die meisten erkannten Zeichen, dann der längste feste Anfang.
    Rückgabe (factsheet, match, (Quelle, Kandidat)) oder None."""
    for src, cand in cands:
        best = None
        for fs in index:
            try:
                m = match(fs["part_number"], fs.get("part_options"), cand)
            except PatternError:
                continue
            if not m:
                continue
            key = (m["matched"], len(stem(parse(fs["part_number"]))))
            if best is None or key > best[0]:
                best = (key, fs, m)
        if best:
            return best[1], best[2], (src, cand)
    return None


def display(pattern: str | None) -> str:
    """Kurzname der Familie für Anzeige/Markdown/HTML: optionale Teile weg, Optionen als
    {name} — 'TPS388C06<code>[RTE][R][-Q1]' -> 'TPS388C06{code}'. Spitze Klammern
    verschwänden in HTML/Markdown sonst als Tag."""
    if not pattern:
        return ""
    out, depth, i = "", 0, 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        elif depth == 0:
            if ch == "<":
                j = pattern.find(">", i)
                out += "{" + pattern[i + 1:j] + "}"
                i = j
            else:
                out += ch
        i += 1
    return out
