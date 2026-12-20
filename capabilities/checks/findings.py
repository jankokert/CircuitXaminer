"""
findings.py - Kanonisches Finding-Schema für ALLE Checker (KEIN LLM).

Jeder Checker liefert Befunde mit denselben Feldern, damit Report und die
grafische App (FindingsDock) EINE stabile Datenstruktur konsumieren können.
Pflichtidee: jedes Finding trägt seinen Ursprung (`checker`) und einen
Haupt-Bezug (`main_ref` = Haupt-RefDes ODER `main_net` = Haupt-Netz), plus
optional die beteiligten RefDes/Netze.

Kanonische Keys (immer vorhanden):
  checker, level, confidence, msg,
  main_ref, main_net, refs[], nets[],
  main_pin, main_pos,
  tag, clause, sources, justification, sheet, instance, calc, template

Pin-genaue Lokalisierung (optional, für den Findings-Sprung in der App):
  main_pin = {"refdes": <RefDes>, "pin": <Pin-Nr/-Name>}  -> hierarchisch (bevorzugt)
  main_pos = {"sheet": <SVG-Basis o. Blatt-Label>, "grid": [gx, gy]}  -> rohe Koordinate
  Auflöse-Priorität im Viewer: main_pin -> main_pos -> main_net -> main_ref -> refs.

Stufen — was sie bedeuten:
  FEHLER   verletzt eine Pflicht (Norm, Datenblatt-Muss) — Exit-Code 1
  WARNUNG  wahrscheinlich falsch oder riskant, verlangt eine Entscheidung
  HINWEIS  kleines Problem oder fehlendes Wissen — anschauen, oft harmlos
  INFO     NUR „erkannt/verstanden“ (Teiler erkannt, Variante zugeordnet, Bilanz) — kein
           Problem und kein Urteil. Angezeigt als „ERKANNT“ (`level_label`); der Wert im
           Datenformat bleibt „INFO“.
  OK       Bestätigung: geprüft und richtig (s. unten) — kein Befund.
Ein kleines Problem ist also nie INFO, ein positives Urteil nie INFO (sondern OK).

`instance` = die IC-Instanz, für die der Checker lief (pin_circuit_check für N10 …), auch wenn
`main_ref` ein Passiv ist. Danach gliedert der Nachweis (nachweis_md); ohne Instanz-Lauf
bleibt es None.

`calc` = Kennung der Rechnung (`vorlage@RefDes`, capabilities/calc), die das Urteil trägt —
die App öffnet sie aus dem Befund; abgelegt in `<Projekt>_calcs.json`.

Bestätigungen (level "OK"): „geprüft und richtig“ — z.B. R78 als SWCLK-Pull-up mit
1 kΩ nach VDDIN. Gleiches Schema, Checker liefern sie in derselben Liste wie Befunde.
Der Runner trennt sie zentral ab (`split_confirmations`) und schreibt sie in eine EIGENE
Datei (`<Projekt>_confirmations.json`): Befundliste, Ampel und Bilanz sehen sie nie.
Sie speisen die Prüfabdeckung (coverage.py) und später den Nachweis. Zusatzfeld `scope`
= Prüfbereich der Abdeckung („general“, „ex“, später z.B. „fusa“) — unabhängig von jeder
Befund-Stufe. `refs` nennt die bestätigten Bauteile.

Ex-Bestätigungen: Ein Bauteil gilt im Prüfbereich „ex“ erst als geprüft, wenn eine
Ex-Rechnung es GERECHNET hat (Auslegung für Spannung, Strom, Leistung und Temperatur).
Prüfschritte, die Ex-Strukturen nur erkennen (Präfix `ex_`), liefern KEINE Bestätigungen,
sondern bleiben bei INFO. Bestätigungen einer Ex-Rechnung tragen einen Checker mit Präfix
`exc_` und landen über `confirmation_scope` im Bereich „ex“.

`template` = Befund zu einer Blatt-VORLAGE statt zu einem Kanal (wiederholtes Blatt,
capabilities/schematic/channels.py): {"sheet": Vorlage, "channels": [Kanäle], "main_ref":
RefDes in der Vorlage}. Entsteht nur zentral in `fold_channels` (ProjectContext.add), nie
in einem Checker. `main_ref`/`main_pin`/`sheet` bleiben die des ersten Kanals (Sprung in
der App), `refs`/`nets` nennen alle Kanäle.

Nutzung:
  - Dict-Checker ergänzen an ihren append-Stellen main_ref/main_net/refs/nets und
    rufen am Ende `normalize(findings, "ex_x")` (stampt checker + füllt Lücken).
  - Tupel-Checker bauen Dicts direkt via `make_finding(...)`.
"""

# Die EINE RefDes-Sortierung liegt in capabilities/schematic/refsort.py (unterste Schicht,
# auch vom Import genutzt). Hier eingebunden und weitergereicht, damit jeder Checker sie
# mit `from findings import sort_refs` bekommt, ohne selbst Pfade zu setzen.
import re
from collections import defaultdict

import check_paths  # noqa: E402,F401  (legt capabilities/schematic auf den Suchpfad)
from refsort import sort_refs  # noqa: E402,F401  (Re-Export)

OK = "OK"                                   # Bestätigung, kein Befund (s. oben)

CANON_KEYS = ("checker", "level", "confidence", "msg", "main_ref", "main_net",
              "refs", "nets", "main_pin", "main_pos", "copyables",
              "tag", "clause", "sources", "justification", "sheet", "instance", "calc",
              "template")

# Anzeigenamen der Stufen (App, Report, Nachweis); fehlt eine Stufe, gilt ihr Wert.
LEVEL_LABEL = {"INFO": "ERKANNT", "OK": "BESTÄTIGT"}


def level_label(level):
    """Anzeigename einer Stufe: INFO -> „ERKANNT“ (Bedeutung s. oben)."""
    return LEVEL_LABEL.get(level, level)


def _clean_refs(refs):
    return sort_refs({r for r in (refs or []) if r})


def _clean_nets(nets):
    return [n for n in dict.fromkeys(nets or []) if n]      # Reihenfolge, ohne Dupes/leer


def _clean_copyables(items):
    """Zusatz-Kopierwerte (Label, Wert) für das FindingsDock-Kontextmenü, wenn der
    gewünschte Wert KEIN echtes Netz/RefDes ist (z.B. ein erwarteter Netzname zu
    einem unverbundenen Pin oder eine Pin-Kandidatenliste). Nur Paare mit nicht-
    leerem Wert; Reihenfolge bleibt erhalten."""
    out = []
    for it in items or []:
        try:
            label, value = it
        except (TypeError, ValueError):
            continue
        if value not in (None, ""):
            out.append([str(label), str(value)])
    return out


def make_finding(checker, level, msg, *, confidence="—", main_ref=None, main_net=None,
                 refs=(), nets=(), main_pin=None, main_pos=None, copyables=None, tag=None,
                 clause=None, sources=None, justification=None, sheet=None, instance=None,
                 calc=None):
    """Kanonisches Finding-Dict bauen."""
    return {"checker": checker, "level": level, "confidence": confidence, "msg": msg,
            "main_ref": main_ref, "main_net": main_net,
            "refs": _clean_refs(refs), "nets": _clean_nets(nets),
            "main_pin": main_pin, "main_pos": main_pos,
            "copyables": _clean_copyables(copyables),
            "tag": tag, "clause": clause, "sources": sources,
            "justification": justification, "sheet": sheet, "instance": instance,
            "calc": calc}


def normalize(findings, checker, **defaults):
    """Liste (Dicts) auf das kanonische Schema bringen: `checker` stampfen, fehlende
    Keys mit `defaults` bzw. None/[] füllen. Bestehende Werte bleiben unangetastet."""
    out = []
    for f in findings or []:
        g = dict(f)
        g["checker"] = g.get("checker") or checker
        for k, v in defaults.items():
            if g.get(k) in (None, "", [], ()):
                g[k] = v
        for k in CANON_KEYS:
            g.setdefault(k, None)
        g["refs"] = _clean_refs(g.get("refs"))
        g["nets"] = _clean_nets(g.get("nets"))
        g["copyables"] = _clean_copyables(g.get("copyables"))
        out.append(g)
    return out


def fold_channels(items, idx):
    """Gleiche Befunde aller Kanäle einer Blatt-Vorlage zu EINEM Befund zusammenfassen.

    `idx` = channels.ChannelIndex. Ein Befund gehört zu genau einem Kanal, wenn seine
    Kanal-Bauteile/-Netze (refs, nets, main_ref, main_net, main_pin, instance) alle in
    demselben Kanal liegen; globale Netze (GND) zählen nicht. Er wird zur Vorlage
    umgeschrieben (U7B -> U7, AIN_SENSEB -> AIN_SENSE). Tritt die Vorlagen-Fassung in JEDEM
    Kanal der Vorlage auf, bleibt EIN Befund mit `template`; sonst bleibt alles je Kanal.
    Reihenfolge: der zusammengefasste Befund steht an der Stelle seines ersten Kanals."""
    items = list(items or [])
    if not idx or not items:
        return items

    def where(f):
        pins = [(f.get("main_pin") or {}).get("refdes")]
        refs = list(f.get("refs") or []) + [f.get("main_ref"), f.get("instance")] + pins
        nets = list(f.get("nets") or []) + [f.get("main_net")]
        hits = {idx.ref[r][:2] for r in refs if r in idx.ref}
        hits |= {idx.net[n][:2] for n in nets if n in idx.net}
        return hits.pop() if len(hits) == 1 else None

    def templ(f):
        names = {r: idx.ref[r][2] for r in [f.get("main_ref"), f.get("instance"),
                                            *(f.get("refs") or [])] if r in idx.ref}
        names.update({n: idx.net[n][2] for n in [f.get("main_net"), *(f.get("nets") or [])]
                      if n in idx.net})
        msg = f.get("msg") or ""
        if names:
            rx = re.compile(r"(?<![\w])(" + "|".join(
                re.escape(t) for t in sorted(names, key=len, reverse=True)) + r")(?![\w])")
            msg = rx.sub(lambda m: names[m.group(1)], msg)
        return msg, names.get(f.get("main_ref"), f.get("main_ref"))

    keyed, groups, seen = [], {}, defaultdict(int)
    for i, f in enumerate(items):
        w = where(f) if f.get("level") != OK else None
        if w is None:
            keyed.append(None)
            continue
        msg, ref = templ(f)
        base = (w[0], f.get("checker"), f.get("level"), f.get("tag"), msg, ref,
                f.get("clause"), f.get("calc") and str(f.get("calc")).split("@")[0])
        n = seen[(base, w[1])]
        seen[(base, w[1])] += 1
        key = (base, n)
        keyed.append(key)
        groups.setdefault(key, []).append((i, w[1], msg, ref))
    out, done = [], set()
    for i, f in enumerate(items):
        key = keyed[i]
        if key is None:
            out.append(f)
            continue
        grp = groups[key]
        tpl = key[0][0]
        labels = [lab for _, lab, _, _ in grp]
        if sorted(labels) != sorted(idx.labels.get(tpl, [])) or len(labels) < 2:
            out.append(f)
            continue
        if key in done:
            continue
        done.add(key)
        members = [items[j] for j, *_ in grp]
        _, _, msg, ref = grp[0]
        g = dict(f)
        g["msg"] = f"{msg} (Blatt-Vorlage {tpl}, Kanäle {', '.join(labels)})"
        g["refs"] = _clean_refs(r for m in members for r in (m.get("refs") or []))
        g["nets"] = _clean_nets(n for m in members for n in (m.get("nets") or []))
        g["template"] = {"sheet": tpl, "channels": labels, "main_ref": ref}
        out.append(g)
    return out



EX_CONFIRMING = ("exc_",)                    # Checker, deren Bestätigungen „ex“ abdecken


def confirmation_scope(checker):
    """Prüfbereich einer Bestätigung aus dem Checker: Ex-Rechnung (exc_*) -> „ex“,
    sonst „general“. Erkennende Ex-Prüfschritte (ex_*) bestätigen nicht (s. oben)."""
    return "ex" if str(checker or "").startswith(EX_CONFIRMING) else "general"


def split_confirmations(items):
    """(Befunde, Bestätigungen) — Bestätigungen bekommen ihren `scope`."""
    found, conf = [], []
    for f in items or []:
        if f.get("level") == OK:
            f.setdefault("scope", None)
            f["scope"] = f["scope"] or confirmation_scope(f.get("checker"))
            conf.append(f)
        else:
            found.append(f)
    return found, conf


def finding_id(f, i):
    """Stabile ID für die App: <checker>:<tag>:<main_ref|main_net>:<index>."""
    anchor = f.get("main_ref") or f.get("main_net") or ""
    return f"{f.get('checker') or '?'}:{f.get('tag') or ''}:{anchor}:{i}"


def counts(findings):
    """Zähler je Level (FEHLER/WARNUNG/HINWEIS/INFO)."""
    c = {}
    for f in findings:
        c[f["level"]] = c.get(f["level"], 0) + 1
    return c
