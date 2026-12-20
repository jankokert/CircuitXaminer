"""
nachweis_md.py - Der Nachweis (Entwicklungs-Doku): was CircuitXaminer geprüft und als
RICHTIG bestätigt hat — Gegenstück zum Report, der die Befunde sammelt.

Inhalt: nur Positives. Je IC-Instanz der erklärte Design-Intent (Modi, Parameter aus
project.cix), das Factsheet mit seiner Datenblatt-Quelle und die Bestätigungen der
Checker (level OK, findings.py): „SWCLK: R78 = 1 kΩ nach VDDIN — passt“, „BOOT =
USER_FLASH verifiziert“. Offene Befunde stehen bewusst NICHT darin.

Gliederung nach der Block-Reihenfolge des Top-Schematics: zuerst das TOP-Blatt, dann
die Blöcke in natürlicher Ordnung (B1, B2, …), verschachtelte Blöcke unter ihrem
Elternblock. Je Blatt die Instanzen, deren Bauteil dort liegt; eine Bestätigung gehört
zur Instanz, für die ihr Checker lief (`instance`), auch wenn das bestätigte Passiv auf
einem anderen Blatt liegt. Bestätigungen ohne Instanz stehen beim Blatt ihres Bauteils.

Reine Funktion (`render_nachweis`), der Runner schreibt reports/<Projekt>_nachweis.md.
"""
import datetime

from bibliography import format_sources
from findings import sort_refs
from refsort import refdes_key
from build_l1_edif import TOP_BLOCK
import part_pattern                                 # Familienname aus dem Bestellschlüssel
import checker_registry                             # Anzeigename + Reihenfolge je Checker



def _block(label):
    return (label or "").split(":")[0]


def sheet_order(sheets):
    """Blätter in der Reihenfolge des Top-Schematics: TOP, dann seine Blöcke natürlich
    sortiert, jeder Block mit seinen Seiten und darunter seinen eigenen Blöcken.
    Rückgabe: [(Blatt-Label, Blocktitel)], Blätter ohne Bezug am Ende."""
    by_block = {}
    for lbl in sheets:
        by_block.setdefault(_block(lbl), []).append(lbl)
    tops = [lbl for lbl, l1 in sheets.items() if (l1.get("block") or "") == TOP_BLOCK]
    out, seen = [], set()

    def visit(lbl, title):
        if lbl in seen:
            return
        seen.add(lbl)
        out.append((lbl, title))
        blocks = [c for c in sheets[lbl].get("components", []) if c.get("sheet_block")]
        for c in sorted(blocks, key=lambda c: refdes_key(c["refdes"])):
            for sub in sorted(by_block.get(c["refdes"], []), key=refdes_key):
                visit(sub, c.get("value_display") or c.get("part") or "")

    for t in sorted(tops, key=refdes_key):
        visit(t, "Top-Schematic")
    for lbl in sorted(sheets, key=refdes_key):          # nicht über TOP erreichbar
        visit(lbl, "")
    return out


def _instance_of(f, instances):
    """Instanz einer Bestätigung: die des Checker-Laufs, sonst ein Bezug, der selbst
    Instanz ist (Teiler am Regler N10, Mux-Prüfung an D1)."""
    if f.get("instance") in instances:
        return f["instance"]
    for r in [f.get("main_ref")] + list(f.get("refs") or []):
        if r in instances:
            return r
    return None


def _mode_lines(spec, fs, calcs=None):
    """Erklärter Design-Intent: Modi (mit Notiz) aus project.cix und die Rechnungen der
    Instanz (`calcs` = {Kennung: Block aus `calculations:`}) mit Annahmen und Begründung."""
    out = []
    fs_modes = {m.get("mode_id"): m for m in ((fs or {}).get("modes") or [])
                if isinstance(m, dict)}
    for name, v in ((spec or {}).get("modes") or {}).items():
        if isinstance(v, dict):
            choice = v.get("choice")
            note = "; ".join(x for x in (v.get("rationale"), v.get("note")) if x)
        else:
            choice, note = v, None
        desc = _first_sentence((fs_modes.get(name) or {}).get("description"))
        line = f"- Modus **{name}** = `{choice}`"
        if desc:
            line += f" — {desc}"
        if note:
            line += f" — *Begründung:* {note}"
        out.append(line)
    for cid, block in sorted((calcs or {}).items()):
        block = block if isinstance(block, dict) else {}
        vals = {**(block.get("soll") or {}), **(block.get("annahmen") or {})}
        why = "; ".join(x for x in (block.get("rationale"), block.get("note")) if x)
        if not vals and not why:
            continue
        line = f"- Rechnung `{cid}`" + (": " + ", ".join(f"{k} = {v}" for k, v in vals.items())
                                        if vals else "")
        out.append(line + (f" — *Begründung:* {why}" if why else ""))
    return out


def _first_sentence(text):
    """Erster Satz einer Factsheet-Beschreibung (Rest steht im Factsheet)."""
    t = " ".join((text or "").split())
    for end in (". ", ": "):
        i = t.find(end)
        if 0 < i < 160:
            return t[:i + 1].rstrip(":") if end == ": " else t[:i + 1]
    return t if len(t) <= 160 else t[:157].rstrip() + " …"


def _confirmation_lines(fs, docs):
    """Bestätigungen nach Checker gruppiert, je Gruppe nach Tag (Pin) sortiert."""
    L = []
    groups = {}
    for f in fs:
        groups.setdefault(f.get("checker"), []).append(f)
    order = {c: i for i, c in enumerate(checker_registry.checker_order())}
    for checker in sorted(groups, key=lambda c: (order.get(c, 99), c or "")):
        L.append(f"*{checker_registry.title(checker)}*")
        L.append("")
        for f in sorted(groups[checker], key=lambda f: (refdes_key(f.get("tag") or ""),
                                                         f.get("msg") or "")):
            src = format_sources(f.get("sources"), docs) if f.get("sources") else ""
            L.append(f"- ✓ {f['msg']}" + (f" — {src}" if src else ""))
        L.append("")
    return L


def render_nachweis(project, sheets, instances, factsheet, confirmations, coverage,
                    refdes_sheet, docs, version="", inputs=None, calculations=None):
    """Markdown des Nachweises. `instances` = project.cix instances, `factsheet(ic)` ->
    geladenes Factsheet oder None, `refdes_sheet` = {RefDes: Blatt-Label},
    `calculations` = Block `calculations:` (Soll/Annahmen/Begründung je Rechnung)."""
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    inst = {ic for ic in instances if factsheet(ic)}
    by_inst, loose = {}, {}
    for f in confirmations or ():
        ic = _instance_of(f, inst)
        if ic:
            by_inst.setdefault(ic, []).append(f)
        else:
            sheet = refdes_sheet.get(f.get("main_ref")) or f.get("sheet")
            loose.setdefault(sheet, []).append(f)

    L = [f"# Nachweis — {project}", ""]
    L.append(f"- Stand: {now}" + (f" · CircuitXaminer {version}" if version else ""))
    sp = (inputs or {}).get("schematic") or {}
    if sp.get("path"):
        mt = datetime.datetime.fromtimestamp(sp["mtime"]).strftime("%Y-%m-%d %H:%M") \
            if sp.get("mtime") else "?"
        L.append(f"- Schaltplan: `{sp['path']}` (Stand {mt})")
    t = (coverage or {}).get("totals") or {}
    if t.get("counted"):
        pct = round(100.0 * t["covered"] / t["counted"])
        L.append(f"- Prüfabdeckung: {t['covered']} von {t['counted']} Bauteilen ({pct} %) — "
                 f"mit Factsheet oder von einem Checker bestätigt")
    L.append(f"- Bestätigungen: {len(confirmations or ())}, an {len(by_inst)} Instanzen")
    L.append("")
    L.append("Dieser Nachweis hält fest, was geprüft und als richtig bestätigt wurde: "
             "je Instanz der erklärte Design-Intent und die bestätigte Beschaltung. "
             "Reihenfolge wie im Top-Schematic.")
    L.append("")

    if not inst:
        L += ["_Noch keine Instanz mit Factsheet erklärt (project.cix `instances:`) — "
              "deshalb gibt es noch nichts zu bestätigen._", ""]
    by_sheet_cov = (coverage or {}).get("by_sheet") or {}
    for lbl, title in sheet_order(sheets):
        ics = sort_refs(ic for ic in inst if refdes_sheet.get(ic) == lbl)
        rest = loose.get(lbl) or []
        if not ics and not rest:
            continue
        head = f"## {_block(lbl)}" + (f" — {title}" if title else "")
        if _block(lbl) != lbl:
            head += f" ({lbl})"
        L += [head, ""]
        sc = by_sheet_cov.get(lbl)
        if sc and sc.get("total"):
            L += [f"Abdeckung auf diesem Blatt: {sc['covered']}/{sc['total']} Bauteile.", ""]
        for ic in ics:
            fs = factsheet(ic) or {}
            name = " ".join(x for x in (fs.get("manufacturer"),
                                        part_pattern.display(fs.get("part_number"))) if x)
            L += [f"### {ic} — {name or (instances.get(ic) or {}).get('factsheet', '')}", ""]
            spec = instances.get(ic) or {}
            ds = fs.get("datasheet")                     # Zitierschlüssel im Literatur-Katalog
            dd = docs.get(ds) or {}
            rev = " · ".join(x for x in (dd.get("doc_id"), f"Rev. {dd['rev']}" if dd.get("rev") else None,
                                         dd.get("date")) if x)
            L.append(f"- Factsheet: `{spec.get('factsheet')}`"
                     + (f" · Datenblatt `{ds}`" if ds else "")
                     + (f" ({rev})" if rev else ""))
            L += _mode_lines(spec, fs, {cid: b for cid, b in (calculations or {}).items()
                                        if cid.partition("@")[2] == ic})
            L.append("")
            conf = by_inst.get(ic) or []
            if conf:
                L += _confirmation_lines(conf, docs)
            else:
                L += ["_Noch keine Bestätigung — die Instanz ist über ihr Factsheet erfasst._", ""]
        if rest:
            L += ["### Weitere Bestätigungen auf diesem Blatt", ""]
            L += _confirmation_lines(rest, docs)
    return "\n".join(L).rstrip() + "\n"
