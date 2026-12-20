"""library_check.py - Bauteile des Schaltplans, die in der Library fehlen.

Jedes Bauteil eines Schaltplans sollte aus der gepflegten Library stammen
(Pulsonix-.pal, in die Bauteil-DB abgeglichen über „Bauteile ▸ Library neu
laden“). Ein Teil, dessen Name dort nicht vorkommt, ist meist
  - ein im Design lokal angelegtes oder umbenanntes Teil (Quick-and-dirty),
  - ein veraltetes Teil, das in der Library inzwischen anders heißt, oder
  - ein Tippfehler bzw. ein Leerzeichen am Ende des Namens.
Für die Fertigung (Artikelnummer, BOM) und für die Bauteil-Zuordnung fehlt dann die
Grundlage.

Der Vergleich ist unabhängig von Groß-/Kleinschreibung (EDIF schreibt Namen oft groß),
aber exakt in Leerzeichen: ein Leerzeichen am Namensende gehört zum Library-Namen.
Verstößt ein Bauteilname gegen die Namensregeln der Konvention (part_name_forbidden,
z. B. keine Leerzeichen), gibt es dafür einen eigenen HINWEIS — auch wenn das Teil so
in der Library steht.
Nicht geprüft: Hierarchie-Blöcke (sheet_block), Platzhalter, Netzbrücken (net_tie)
und Teile, die die Library-Konvention ignoriert (ignore_part_regex). Schwere: HINWEIS —
die Schaltung ist dadurch nicht falsch, es fehlt die Library-Grundlage. Ein
mpn_override aus der Konvention wird in der Meldung genannt (Lücke bekannt und
überbrückt).

Trägt ein Bauteil im Schaltplan eine andere Artikelnummer (article_no, Attributname
je Kunde) als sein Library-Teil, gibt es einen HINWEIS je Artikelnummer — typisch ein
umbenanntes Teil, dessen altes Attribut stehen geblieben ist. Fehlt die Nummer auf
einer Seite (z.B. EDIF-Import), wird nicht verglichen.

Steht ein verwendetes Teil in der Library, laufen dazu die Stammdaten-Regeln des
Library-Audits (library_audit.py: Artikelnummer an verschiedenen Teilen, Gehäuse im Namen
≠ Footprint, Value ≠ Name, Widerspruch zum Footprint, Dublette, Polarität gepolter
Zweipole). Regeln mit Schweregrad „hoch“ oder „mittel“ geben eine WARNUNG (falsche
Bestückung oder Bestellung möglich), „niedrig“ einen HINWEIS; Kennung (tag) = Regel des
Audits. Das Pinning gegen das Factsheet prüft im Projekt package_check.

Keine Bestätigungen (level OK): Library-Zugehörigkeit sagt nichts über die
Richtigkeit der Schaltung und darf die Prüfabdeckung nicht aufblähen.
"""
import difflib

import library_audit
from findings import make_finding, sort_refs

CHECKER = "library_check"


def _article(a):
    """Artikelnummer zum Titel, wo der Befund von ihr handelt (in der Excel-Liste eine Spalte)."""
    return (f" {a['article_no']}" if a["rule"] in ("ARTICLE_SHARED", "PART_DUPLICATE")
            and a.get("article_no") else "")


NEAR_CUTOFF = 0.85                      # Ähnlichkeit für „meinten Sie …“ (difflib-Ratio)


def _skip(c, conv):
    part = c.get("part")
    return (not part or c.get("sheet_block") or c.get("placeholder") or c.get("net_tie")
            or (conv is not None and conv.is_ignored(part)))


def check(sheets, library, conv=None, customer=None):
    """sheets: {Blatt: L1}. library: Stammdaten der Library (partsdb.library_records,
    Dicts mit part_name, partition, article_no …). conv: Library-Konvention
    (ignore/mpn_override/Namensregeln), optional. Ohne Library-Einträge kein Abgleich,
    sondern ein einzelner HINWEIS."""
    if not library:
        return {"findings": [make_finding(
            CHECKER, "HINWEIS",
            f"Library{f' ({customer})' if customer else ''} ist nicht in der "
            f"Bauteil-DB — Abgleich Schaltplan ↔ Library übersprungen. "
            f"Bauteile ▸ Library neu laden …", confidence="hoch", tag="NO_LIBRARY")]}

    index = {}
    for rec in library:
        index.setdefault(rec["part_name"].casefold(),
                         (rec["part_name"], rec.get("partition"), rec.get("article_no")))
    folded = list(index)

    used = {}                                           # part -> {refs, sheet}
    for sheet, l1 in sheets.items():
        for c in l1.get("components", []):
            if _skip(c, conv):
                continue
            entry = used.setdefault(c["part"], {"refs": set(), "sheet": sheet, "articles": {}})
            if c.get("refdes"):
                entry["refs"].add(c["refdes"])
                if c.get("article_no"):
                    entry["articles"].setdefault(c["article_no"], set()).add(c["refdes"])

    audit = library_audit.audit(library, conv, {p.casefold(): {"Projekt"} for p in used})
    findings = []
    for part, info in used.items():
        refs = sort_refs(info["refs"])
        broken = library_audit.rule_name(conv, {"part_name": part})
        if broken:
            findings.append(make_finding(
                CHECKER, "HINWEIS",
                f"'{part}' ({', '.join(refs)}): {broken[:-1]} — widerspricht der "
                f"Namenskonvention{f' ({customer})' if customer else ''}.",
                confidence="hoch", main_ref=refs[0] if refs else None, refs=refs,
                tag="PART_NAME_CONVENTION", sheet=info["sheet"]))
        key = part.casefold()
        if key in index:
            # Ein Name kann mehrfach in der Library stehen (Partitionen, Schreibweise):
            # je Regel ein Befund, der gleichnamige Eintrag zuerst.
            seen = set()
            hits = sorted(library_audit.for_part(audit, part), key=lambda a: a["part_name"] != part)
            for a in hits:
                if a["rule"] == "NAME_CONVENTION" or a["rule"] in seen:   # Name: schon oben
                    continue
                seen.add(a["rule"])
                level = ("HINWEIS" if library_audit.RULES[a["rule"]][0] == "niedrig"
                         else "WARNUNG")
                findings.append(make_finding(
                    CHECKER, level, f"'{part}' ({', '.join(refs)}), Library – {a['title']}"
                                    f"{_article(a)}: {a['msg']} {a['todo']}",
                    confidence="hoch", main_ref=refs[0] if refs else None, refs=refs,
                    tag=a["rule"], sheet=info["sheet"]))
            name, lib, article = index[key]
            for design, arefs in sorted(info["articles"].items()):
                if article and design != article:
                    arefs = sort_refs(arefs)
                    findings.append(make_finding(
                        CHECKER, "HINWEIS",
                        f"'{part}' ({', '.join(arefs)}): Artikelnummer im Schaltplan {design}, "
                        f"in der Library ({lib}) {article}.",
                        confidence="hoch", main_ref=arefs[0], refs=arefs,
                        tag="ARTICLE_NO_MISMATCH", sheet=info["sheet"]))
            continue
        hint = ""
        if part != part.strip() and part.strip().casefold() in index:
            name, lib, _ = index[part.strip().casefold()]
            hint = f" Der Name hat Leerzeichen am Anfang/Ende; ohne sie: '{name}' ({lib})."
        else:
            near = difflib.get_close_matches(key, folded, n=1, cutoff=NEAR_CUTOFF)
            if near:
                name, lib, _ = index[near[0]]
                hint = f" Ähnlich in der Library: '{name}' ({lib}) — veraltet oder Tippfehler?"
        override = conv.mpn_override(part) if conv is not None else None
        tail = (f" MPN per mpn_override: {override}." if override else "")
        findings.append(make_finding(
            CHECKER, "HINWEIS",
            f"'{part}' ({', '.join(refs)}) steht in keiner Library"
            f"{f' ({customer})' if customer else ''}.{hint}{tail}",
            confidence="hoch", main_ref=refs[0] if refs else None, refs=refs,
            tag="NOT_IN_LIBRARY", sheet=info["sheet"]))
    return {"findings": findings}
