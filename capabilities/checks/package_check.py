"""
package_check.py - Gehäuse des Bauteils gegen den Footprint der Library und die Zelle
im Layout (Plan: docs/footprint-pinning-plan.md, Ebenen 1 und 2).

Ebene 2 (mit Layout): die Pads der Zelle gegen die Sollage des Gehäuses aus dem Katalog
(footprint_geometry.evaluate) — Lage/Raster falsch = WARNUNG, Nummerierung spiegelverkehrt
oder vertauscht = FEHLER; nur, wenn Familie und Pinzahl laut Ebene 1 nicht widersprechen.
Bei Erfolg liefert sie die Zuordnung Pad-Nummer → Anschluss (`terminals`) für die
Pinning-Prüfung. Passt alles Geprüfte, gibt es EINE Bestätigung je Bauteil.

Ebene 3 (Factsheet mit Bonding, `pins[].pin_numbers` des bestellten Gehäuses): die
Pin-Namen des Schaltplans gegen die Pins des Datenblatts (pinning.py). Mit Layout je
Gehäuse-Anschluss (Brücke über die Lage der Pads, die Nummern der Library zählen nicht),
ohne Layout bzw. bei einem Gehäuse ohne Sollage je Pin-Nummer (unsicherer: setzt die
Nummerierung des Footprints nach Datenblatt voraus). Vertauscht = FEHLER, nur anders
benannt = HINWEIS; passt es, steht das Factsheet in der Bestätigung.
Online-Pinnings der Bauteil-DB (`part_pinouts`, EasyEDA …) sind nur Rohdaten: liegt ein
ungeprüfter Stand vor, meldet ein HINWEIS, dass er ins Factsheet zu übernehmen bzw. mit
ihm abzugleichen ist (app/pinout_fetch.py --show/--reviewed).

Ebene 1:

Der Footprint (Part-Details-Report der Library, `library_parts.footprint` und
`pin_count`) muss zum bestellten Gehäuse passen. Zwei Bezugsquellen, beste zuerst:
  1. der Bestellschlüssel: das Factsheet erkennt die Teilenummer, die Herstellerdatei
     bzw. das Factsheet nennt je Code die Kennwerte (`specs`: TI DCK = SC70, ADI CP =
     LFCSP, ST A = 169 Balls …);
  2. das Gehäuse der in der Bauteil-DB verknüpften MPN (Digikey-Text, z.B.
     „32-LFCSP (5x5)“) — für alle ICs, auch ohne Factsheet. Für jedes Merkmal, das der
     Bestellschlüssel schon nennt, zählt er; Digikey füllt nur Lücken.
  3. der Bauteilname, wenn er einen Standard-Gehäusenamen als Token trägt
     („N25Q064A11E_SO8_NOR“): nur die Familie, immer verglichen (eigene Aussage, auch
     neben 1/2) — ohne Library-Teil gegen die Zelle im Layout.

Verglichen werden Familie, Pinzahl, Körpergröße und Exposed Pad, und nur, was beide
Seiten nennen (packages.compare). Schwere: andere Familie oder Pinzahl = WARNUNG (das
Bauteil passt nicht auf die Platine), Größe oder Exposed Pad = HINWEIS (aus dem Namen
gelesen, also unsicherer). Bei Digikey kann statt des Footprints auch die Verknüpfung in
der Bauteil-DB falsch sein (eine Variante mit anderem Gehäuse) — die Meldung nennt beides.
Passt alles Verglichene, gibt es eine Bestätigung (OK). Ohne lesbaren Footprint oder ohne
Bezugsangabe: kein Befund (kein Rateschluss).
"""
from findings import make_finding

import footprint_geometry
import packages
import pinning
import potentials

CHECKER = "package_check"
SEVERE = {"family", "pins"}                     # Bauteil passt mechanisch nicht


def _desc(spec):
    bits = []
    if spec.get("family"):
        bits.append(spec["family"])
    if spec.get("pins"):
        bits.append(f"{spec['pins']} Pins")
    if spec.get("body"):
        bits.append(packages.fmt_body(spec["body"]))
    if spec.get("ep") is not None:
        bits.append("mit Exposed Pad" if spec["ep"] else "ohne Exposed Pad")
    return ", ".join(bits)


def check(items):
    """items: [{refdes, sheet, footprint_name, footprint: Gehäuse|None,
    sources: [(Quelle, Beschreibung, Gehäuse, Hinweis)], part, name_package, pads, side,
    angle, pin_names, bonding, pinouts}] — Quelle „Bestellschlüssel“ vor „Digikey“; `name_package` = Gehäuse aus einem
    Standardnamen im Bauteilnamen (packages.from_standard_name); `pads` (Layout,
    `components[].pins`) fehlt ohne Layout; `pin_names` = {Pin-Nummer: Name} aus dem
    Schaltplan, `bonding` = {label, pins: {Pin-Nummer: Namen}} aus dem Factsheet (None ohne
    Bonding), `pinouts` = ungeprüfte Online-Pinnings der MPN (partsdb.pinout_unreviewed),
    nur für den Hinweis. Rückgabe {"findings": [...], "terminals": {RefDes: {Pad-Nummer: Anschluss}}}."""
    out, terminals = [], {}
    for it in items:
        fp, cell = it.get("footprint"), it.get("cell") or it.get("footprint")
        rd, name, sheet = it["refdes"], it["footprint_name"], it.get("sheet")
        out += _buffer(it)
        if not fp and not cell:
            if it.get("bonding"):
                pin_ok, pin_findings = _pinning_by_number(it)
                out += pin_findings
                if pin_ok:
                    out.append(make_finding(
                        CHECKER, "OK", "; ".join(pin_ok) + ".", confidence="mittel",
                        main_ref=rd, refs=[rd], sheet=sheet, tag="PINNING_OK"))
            continue
        ok_bits, severe = [], False
        # Ebene 1: Footprint-Name ↔ Gehäuse laut Bestellschlüssel/Digikey
        covered, diffs, compared, used = set(), [], set(), []
        for label, desc, spec, advice in [s for s in it.get("sources") or [] if s[2] and fp]:
            part = {k: v for k, v in spec.items() if k not in covered}
            fields = packages.compared_fields(fp, part)
            if not fields:
                continue
            used.append((label, desc, advice))
            compared |= set(fields)
            for field, text in packages.compare(fp, part):
                diffs.append((field, text, label, desc, advice))
            covered |= {k for k in ("family", "pins", "body", "ep") if spec.get(k) is not None}
        # Bauteilname: eigene Aussage, immer gegen den Footprint (bzw. die Zelle) — nur die
        # Familie; eine Zahl hinter dem Namen ist dort oft keine Pinzahl („DFN3“ = 3 × 3 mm)
        npk, ref = it.get("name_package"), fp or cell
        if npk and npk.get("family") and ref and ref.get("family"):
            label, desc = "Bauteilname", f"{it.get('part')}: {npk['family']}"
            advice = "Bauteilname oder Footprint prüfen."
            used.append((label, desc, advice))
            compared.add("family")
            for field, text in packages.compare(ref, {"family": npk["family"]}):
                diffs.append((field, text, label, desc, advice))
        if diffs:
            severe = any(d[0] in SEVERE for d in diffs)
            by_src = {}
            for field, text, label, desc, advice in diffs:
                by_src.setdefault((label, desc, advice), []).append(text)
            parts = [f"laut {label} ({desc}): {'; '.join(t)}" for (label, desc, _a), t in by_src.items()]
            advice = " ".join(dict.fromkeys(a for (_l, _d, a) in by_src if a))
            out.append(make_finding(
                CHECKER, "WARNUNG" if severe else "HINWEIS",
                f"Footprint {name} ({_desc(ref)}) passt nicht zum Gehäuse — "
                + " · ".join(parts) + ". " + advice,
                confidence="hoch" if all(l == "Bestellschlüssel" for (l, _d, _a) in by_src) else "mittel",
                main_ref=rd, refs=[rd], sheet=sheet, tag="PACKAGE_MISMATCH"))
        elif compared:
            src = " und ".join(f"{label} ({desc})" for label, desc, _a in used)
            ok_bits.append(
                f"Name passt zum Gehäuse laut {src} — "
                f"{', '.join(_FIELD[f] for f in ('family', 'pins', 'body', 'ep') if f in compared)} "
                f"verglichen")
        # Ebene 2: Zelle im Layout ↔ Sollage des Gehäuses (nur wenn Familie/Pinzahl stimmen)
        if it.get("pads") and cell and not severe:
            geo = footprint_geometry.evaluate(cell.get("family"), cell.get("pins"), it["pads"],
                                              it.get("side") or "top", it.get("angle") or 0.0)
            st = geo["status"]
            cname = it.get("cell_name") or name
            if st == "ok":
                terminals[rd] = geo["terminals"]
                ok_bits.append(geo["text"] if cname == name else f"{geo['text']} (Zelle {cname})")
                # Ebene 3: Pinning des Schaltplans ↔ Bonding im Factsheet, je Anschluss
                pin_ok, pin_findings = _pinning(it, cell, geo["terminals"])
                ok_bits += pin_ok
                out += pin_findings
            elif st == "unknown":
                pin_ok, pin_findings = _pinning_by_number(it)
                ok_bits += pin_ok
                out += pin_findings
            else:
                level, tag = _GEO[st]
                out.append(make_finding(
                    CHECKER, level, f"Footprint {cname}: {geo['text']}."
                    + ("" if level == "INFO" else " Zelle in der Library prüfen."),
                    confidence="hoch", main_ref=rd, refs=[rd], sheet=sheet, tag=tag))
        elif not it.get("pads") and not severe:
            pin_ok, pin_findings = _pinning_by_number(it)
            ok_bits += pin_ok
            out += pin_findings
        if ok_bits and not diffs and not any(f["main_ref"] == rd and f["level"] != "INFO"
                                             and f.get("tag") != "PINNING_UNREVIEWED"
                                             for f in out):
            out.append(make_finding(
                CHECKER, "OK", f"Footprint {name}: " + "; ".join(ok_bits) + ".",
                confidence="hoch", main_ref=rd, refs=[rd], sheet=sheet, tag="PACKAGE_OK"))
    return {"findings": out, "terminals": terminals}


SOURCES = {"easyeda": "EasyEDA"}                # Anzeigename je Quelle (part_pinouts.source)


def _src(rec):
    sid = f"LCSC {rec['source_id']}, " if rec.get("source") == "easyeda" and rec.get("source_id") else ""
    return (f"{SOURCES.get(rec.get('source'), rec.get('source'))} "
            f"({sid}abgerufen {rec.get('fetched')})")


def _buffer(it):
    """Ungeprüfter Stand im Puffer der Online-Pinnings → HINWEIS."""
    recs = it.get("pinouts") or []
    if not recs:
        return []
    rd = it["refdes"]
    srcs = " und ".join(_src(r) for r in recs)
    changed = any(r.get("reviewed_checksum") for r in recs)
    if changed:
        text = (f"Online-Pinning {srcs} hat sich seit dem Abgleich geändert — "
                f"gegen die Pins im Factsheet prüfen.")
    elif it.get("bonding"):
        text = f"Online-Pinning {srcs} ist noch nicht mit den Pins im Factsheet abgeglichen."
    else:
        text = (f"Pinning nicht geprüft: das Factsheet nennt kein Bonding für dieses Gehäuse; "
                f"Online-Pinning {srcs} liegt ungeprüft in der Bauteil-DB — ins Factsheet "
                f"übernehmen.")
    return [make_finding(CHECKER, "HINWEIS", text, confidence="mittel", main_ref=rd,
                         refs=[rd], sheet=it.get("sheet"), tag="PINNING_UNREVIEWED")]


def _theirs(it, numbers=False):
    """{Anschluss bzw. Pin-Nummer: Namen} aus dem Bonding; das Exposed Pad ist kein
    Anschluss des Katalogs, die Lasche heißt dort „tab“."""
    out = {}
    for num, names in ((it.get("bonding") or {}).get("pins") or {}).items():
        num = str(num)
        if num.upper() == "EP":
            continue
        if num.upper() == "TAB":
            num = "TAB" if numbers else "tab"
        out[num] = names
    return out


def _judge(it, ours, theirs, label, how):
    """Vergleich {Anschluss: Name} Schaltplan ↔ Factsheet -> ([OK-Teil], [Befunde])."""
    if len(ours) < 2 or len(theirs) < 2:
        return [], []
    rd, sheet, src = it["refdes"], it.get("sheet"), it["bonding"]["label"]
    cmp = pinning.compare(ours, theirs)
    conf = "hoch" if how == "terminal" else "mittel"
    short = lambda n: str(n).split("/")[0]
    if cmp["swapped"]:
        return [], [make_finding(
            CHECKER, "FEHLER",
            f"Pins {pinning.swap_text(cmp['swapped'], label)} – Quelle {src}. "
            "Pin-Zuordnung in der Library korrigieren.",
            confidence=conf, main_ref=rd, refs=[rd], sheet=sheet, tag="PINNING_MISMATCH")]
    if cmp["differ"]:
        bits = [f"{label(t)}: {a} / {short(b)}" for t, a, b in cmp["differ"][:6]]
        return [], [make_finding(
            CHECKER, "HINWEIS",
            f"Pin-Namen weichen vom Datenblatt ab ({src}, nicht zuzuordnen): " + "; ".join(bits)
            + (" …" if len(cmp["differ"]) > 6 else "")
            + ". Pin-Namen im Symbol prüfen oder als Alias ins Factsheet.",
            confidence="mittel", main_ref=rd, refs=[rd], sheet=sheet, tag="PINNING_NAMES")]
    if not cmp["same"]:
        return [], []
    what = "Anschlüsse" if how == "terminal" else "Pin-Nummern"
    return [f"Pinning passt zum Datenblatt ({src}; {len(cmp['same'])} {what})"], []


def _pinning(it, cell, terms):
    """Ebene 3 mit Layout: je Gehäuse-Anschluss (Lage der Pads der Zelle)."""
    if not it.get("bonding"):
        return [], []
    fam = cell.get("family")
    same_as = str((((packages.catalog().get(fam) or {}).get("geometry") or {}).get("tab")
                   or {}).get("same_as") or "") or None
    ours = pinning.by_terminal(terms, {str(k): v for k, v in (it.get("pin_names") or {}).items()},
                               same_as)
    theirs = _theirs(it)
    if same_as:                                        # Lasche = Pin (SOT-89, DPAK)
        if "tab" in theirs and same_as not in theirs:
            theirs[same_as] = theirs["tab"]
        elif same_as in theirs and "tab" not in theirs:
            theirs["tab"] = theirs[same_as]
    return _judge(it, ours, theirs, pinning.term_label, "terminal")


def _pinning_by_number(it):
    """Ebene 3 ohne Lage: je Pin-Nummer (Footprint nach Datenblatt nummeriert)."""
    if not it.get("bonding"):
        return [], []
    ours = {str(k): v for k, v in (it.get("pin_names") or {}).items()}
    return _judge(it, ours, _theirs(it, numbers=True), lambda t: f"Pin {t}", "number")


# ── Wicklungen (Factsheet `windings:`) ─────────────────────────────────────────

def _winding_shorts(a, b, it):
    """Verbindet eine Wicklung von Netz a nach b, was nie in Reihe in EINER Leitung
    liegt? Die beiden Leitungen eines Paars (LINE_P/LINE_N, CAN_H/CAN_L), Masse gegen
    Versorgung (Potential-Tabelle) oder zwei verschiedene bekannte Spannungen."""
    if a == b:
        return False
    if potentials.diff_pair(a, b):
        return True
    roles = it.get("roles") or {}
    if {roles.get(a), roles.get(b)} == {"ground", "supply"}:
        return True
    va, vb = (it.get("levels") or {}).get(a), (it.get("levels") or {}).get(b)
    return va is not None and vb is not None and abs(va - vb) > max(0.1, 0.05 * max(abs(va), abs(vb)))


def check_windings(items):
    """Passive mit Wicklungen gegen den Schaltplan. items: [{refdes, sheet, part, label
    (Bauteil + Datenblatt-Stand), function, coils: [{pins, dot}], nets: {Pin: Netz},
    conn_nets: {Netze mit Stecker-Pin}, roles: {Netz: ground|supply}, levels: {Netz: V}}].

    Stromkompensierte Drossel (`function: common_mode`): jede Wicklung liegt in Reihe in
    einer Leitung. Pinning falsch (FEHLER), wenn eine Wicklung zwei Leitungen verbindet:
    - mit Stecker: eine Wicklung mit beiden Enden am Stecker, eine andere ganz dahinter;
    - ohne Stecker (`_winding_shorts`): die Enden einer Wicklung sind die beiden
      Leitungen eines Paars, Masse gegen Versorgung oder zwei verschiedene Spannungen.
    Die Seite eines Netzes ist nur mit Stecker-Pin bekannt; liegen die Wicklungen dort
    richtig, aber die Anfänge auf verschiedenen Seiten → WARNUNG. Ohne Merkmal kein
    Urteil. Übertrager (`transformer`): hier noch keine Prüfung."""
    out = []
    for it in items:
        if it.get("function") != "common_mode":
            continue
        rd, sheet, nets = it["refdes"], it.get("sheet"), it.get("nets") or {}
        coils = [c for c in it.get("coils") or [] if len(c.get("pins") or ()) == 2]
        if len(coils) < 2 or any(nets.get(str(p)) is None for c in coils for p in c["pins"]):
            continue
        side = lambda p: "conn" if nets[str(p)] in it.get("conn_nets", ()) else "inner"
        desc = lambda c: (f"{'–'.join(map(str, c['pins']))} verbindet "
                          f"{nets[str(c['pins'][0])]} mit {nets[str(c['pins'][1])]}")
        sides = [{side(p) for p in c["pins"]} for c in coils]
        if ({"conn"} in sides and {"inner"} in sides) or any(
                _winding_shorts(nets[str(c["pins"][0])], nets[str(c["pins"][1])], it)
                for c in coils):
            out.append(make_finding(
                CHECKER, "FEHLER",
                f"Pinning falsch ({it['label']}): "
                + "; ".join(f"Wicklung {desc(c)}" for c in coils) + ".",
                confidence="hoch", main_ref=rd, refs=[rd], sheet=sheet,
                nets=sorted({nets[str(p)] for c in coils for p in c["pins"]}),
                tag="WINDING_CROSSED"))
            continue
        if not all(s == {"conn", "inner"} for s in sides):
            continue                                   # Seiten nicht bestimmbar
        dot_sides = {side(c["dot"]) for c in coils if c.get("dot")}
        if len(dot_sides) > 1:
            out.append(make_finding(
                CHECKER, "WARNUNG",
                f"Wicklungsanfänge auf verschiedenen Seiten ({it['label']}): "
                + ", ".join(f"Punkt an Pin {c['dot']}: {nets[str(c['dot'])]}" for c in coils)
                + " — Gegentakt statt stromkompensiert.",
                confidence="mittel", main_ref=rd, refs=[rd], sheet=sheet, tag="WINDING_DOTS"))
            continue
        out.append(make_finding(
            CHECKER, "OK",
            f"Wicklungen passen ({it['label']}): "
            + "; ".join(desc(c) for c in coils) + ".",
            confidence="hoch", main_ref=rd, refs=[rd], sheet=sheet, tag="WINDING_OK"))
    return out


_GEO = {"irregular": ("INFO", "FOOTPRINT_IRREGULAR"),
        "geometry": ("WARNUNG", "FOOTPRINT_GEOMETRY"),
        "mirrored": ("FEHLER", "FOOTPRINT_MIRRORED"),
        "numbering": ("FEHLER", "FOOTPRINT_NUMBERING")}


_FIELD = {"family": "Familie", "pins": "Pinzahl", "body": "Größe", "ep": "Exposed Pad"}
