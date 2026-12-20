"""
calchtml.py - Darstellung einer Rechnung als HTML (ein Gerüst für ALLE Vorlagen).

`page(inst, res, colors)` baut die Seite einmal: Kopf (Titel, Bindung als RefDes-Chips),
Urteilszeile, dann die Blöcke der Vorlage in Lesereihenfolge — Eingaben (gesperrt oder
frei), Ergebnisse mit Formel (MathML aus SymPy), Prüfungen, Vorschläge. Jeder Abschnitt
(`section`) ist einklappbar; die Prosa (`text`) steht unter der eigenen Überschrift
„Herleitung“, standardmäßig eingeklappt (`DEFAULT_CLOSED`).

`state(inst, res)` liefert nach jeder Eingabe nur die veränderlichen Teile (Werte,
Urteile, Vorschläge); das JS der Seite schreibt sie in die bestehenden Elemente — so
bleibt der Fokus im Eingabefeld. Gerechnet wird ausschließlich in Python (calcengine);
JS zeigt nur an und meldet Eingaben über QWebChannel (`bridge`).

Kein Qt in diesem Modul: dieselbe Seite dient später dem PDF-Export (Rechendokumente).
"""
import html
import json
import re

import sympy as sp
from sympy.printing.mathml import MathMLPresentationPrinter

import calcunits

# Interner Schalter (Define): Schrift des Formelsatzes. Chromium dehnt Klammern, Wurzeln und
# Bruchstriche nur mit einer OpenType-MATH-Schrift; Cambria Math liegt jedem Windows bei.
MATH_FONT = '"Cambria Math", "STIX Two Math", math'

# Interner Schalter (Define): Multiplikationszeichen im Formelsatz („dot“ = ·, None = Leerraum).
MUL_SYMBOL = "dot"


def _esc(t):
    return html.escape(str(t), quote=True)


def _sum_of_reciprocals(expr):
    """Summe aus Kehrwerten (1/a + 1/b …) — die Form der Reihen-/Parallelschaltung."""
    return isinstance(expr, sp.Add) and all(
        isinstance(t, sp.Pow) and t.exp == -1 for t in expr.args)


class _Printer(MathMLPresentationPrinter):
    """Formelsatz der Rechnungen. Eine Summe von Kehrwerten hoch −1 (Reihenschaltung von
    Kondensatoren, Parallelschaltung von Widerständen) steht als große Klammer mit Exponent
    −1 und kleinen Einzelbrüchen — (1/C_1 + 1/C_2)^−1 statt eines Doppelbruchs. Jeder andere
    Kehrwert bleibt ein Bruch (1/(C_0 + C_L))."""

    def _print_Pow(self, e):
        if e.exp == -1 and _sum_of_reciprocals(e.base):
            sup = self.dom.createElement("msup")
            row = self.dom.createElement("mrow")
            for part in ("(", None, ")"):
                if part is None:
                    row.appendChild(self._print(e.base))
                else:
                    mo = self.dom.createElement("mo")
                    mo.setAttribute("stretchy", "true")      # Klammer wächst mit den Brüchen
                    mo.setAttribute("fence", "true")
                    mo.appendChild(self.dom.createTextNode(part))
                    row.appendChild(mo)
            ex = self.dom.createElement("mrow")
            for tag, txt in (("mo", "\u2212"), ("mn", "1")):
                el = self.dom.createElement(tag)
                el.appendChild(self.dom.createTextNode(txt))
                ex.appendChild(el)
            sup.appendChild(row)
            sup.appendChild(ex)
            return sup
        return super()._print_Pow(e)

    def _print_Add(self, e, *args, **kw):
        """Summanden in der Reihenfolge der Vorlage (didaktisch: „Reihenschaltung +
        Streukapazität“); nur negative Summanden rücken nach hinten (C_L,eff − C_L statt
        −C_L + C_L,eff). Die Vorlage legt die Reihenfolge mit `ordered(…)` fest."""
        terms = list(e.args)
        neg = [t for t in terms if t.could_extract_minus_sign()]
        pos = [t for t in terms if t not in neg]
        if pos + neg != terms:
            e = sp.Add(*(pos + neg), evaluate=False)
        return super()._print_Add(e, *args, **kw)

    def _print_Mul(self, e, *args, **kw):
        """Vorfaktor ½·( … ): steht ein Stammbruch in einem unvereinfachten Produkt VORN
        (Vorlage schreibt `half_of(…)`), wird er als Vorfaktor gesetzt statt den ganzen
        Ausdruck in einen großen Bruch zu ziehen."""
        a = e.args
        if (len(a) == 2 and isinstance(a[0], sp.Rational) and a[0].p == 1 and a[0].q > 1
                and isinstance(a[1], sp.Add)):
            row = self.dom.createElement("mrow")
            row.appendChild(self._print(a[0]))
            dot = self.dom.createElement("mo")
            dot.appendChild(self.dom.createTextNode("·"))
            row.appendChild(dot)
            for part in ("(", None, ")"):
                if part is None:
                    row.appendChild(self._print(a[1]))
                else:
                    mo = self.dom.createElement("mo")
                    mo.setAttribute("stretchy", "true")
                    mo.setAttribute("fence", "true")
                    mo.appendChild(self.dom.createTextNode(part))
                    row.appendChild(mo)
            return row
        return super()._print_Mul(e, *args, **kw)


def mathml(expr, display="inline"):
    inner = _Printer({"mul_symbol": MUL_SYMBOL, "order": "none"}).doprint(expr)
    return (f'<math xmlns="http://www.w3.org/1998/Math/MathML" display="{display}">'
            f"{inner}</math>")


def _jid(joint):
    """Gemeinsamer Name als HTML-taugliche Kennung („C_1,2“ -> „C_12“)."""
    return re.sub(r"[^0-9A-Za-z_]", "", joint)


def prose(txt):
    """Erklärtext; `{C_L}` wird als Formelzeichen gesetzt."""
    parts = re.split(r"\{([^{}]+)\}", str(txt))
    return "".join(mathml(sp.Symbol(p)) if i % 2 else _esc(p) for i, p in enumerate(parts))


def _subs_keep(expr, subs):
    """Ersetzen, ohne die Reihenfolge der Summanden zu verlieren: Summen (und Gleichungen)
    werden Glied für Glied ersetzt und unvereinfacht wieder zusammengesetzt; alles darunter
    darf SymPy vereinfachen ((1/C + 1/C)^-1 -> C/2)."""
    if isinstance(expr, sp.Equality):
        return sp.Eq(_subs_keep(expr.lhs, subs), _subs_keep(expr.rhs, subs), evaluate=False)
    if isinstance(expr, sp.Add):
        return sp.Add(*(_subs_keep(a, subs) for a in expr.args), evaluate=False)
    return expr.xreplace(subs)


def formula(sh, expr):
    """Formel als MathML. Kommen gekoppelte Größen vor (C_1, C_2 mit joint „C_1,2“), gibt
    es zwei Fassungen: mit gemeinsamem Namen (solange die Werte gleich sind) und mit den
    Einzelnamen. Welche sichtbar ist, schaltet das JS über den Zustand `joints`."""
    subs, used = {}, []
    for joint, qs in sh.joints().items():
        if any(q.symbol in expr.free_symbols for q in qs):
            subs.update({q.symbol: sp.Symbol(joint, real=True) for q in qs})
            used.append(_jid(joint))
    if not subs:
        return mathml(expr)
    j = " ".join(used)
    return (f'<span class="jv" data-j="{j}" data-on="1">{mathml(_subs_keep(expr, subs))}</span>'
            f'<span class="jv" data-j="{j}" data-on="0">{mathml(expr)}</span>')


def plain_source(src):
    """Herkunft ohne Bibliografie -> (Anzeige, Tooltip, URL): Klartext bzw. `text`/`note`
    eines Herkunfts-Dicts. Die App ersetzt das durch bibliography.calc_source (Fundstelle,
    Revision, Datei; als viertes die Quelle {cite, at}, die ein Klick im internen
    Betrachter öffnet)."""
    if isinstance(src, dict):
        return str(src.get("text") or ""), str(src.get("note") or ""), src.get("url")
    return str(src or ""), "", None


def _num(value_si, unit):
    """Zahl ohne Einheit für ein Eingabefeld („6,8“)."""
    if value_si is None:
        return ""
    return calcunits.fmt(value_si, unit).rsplit(" ", 1)[0] if unit else calcunits.fmt(value_si, "")


def sym_html(name):
    """Symbolname als HTML mit Index: „C_L,eff“ -> C<sub>L,eff</sub>."""
    base, _, sub = str(name).partition("_")
    return _esc(base) + (f"<sub>{_esc(sub)}</sub>" if sub else "")


def _was(r, soll=None):
    """Vermerk neben einer freien Eingabe: woran sie gemessen „geändert“ ist — am
    gespeicherten Soll, sonst am Schaltplan-/Standard- bzw. berechneten Wert."""
    if soll is not None:
        return f"geändert (Soll: {calcunits.fmt(soll, r.q.unit)})"
    if not r.overridden:
        return ""
    if r.base is None:
        return "eingegeben"
    ref = "berechnet" if r.q.kind == "eq" else "Schaltplan/Standard"
    return f"geändert ({ref}: {calcunits.fmt(r.base, r.q.unit)})"


def _was_saved(r):
    """Vermerk an einem Wert aus dem gespeicherten Soll: Herkunft + Vergleich mit dem
    Schaltplan-/Standard-/Rechenwert."""
    kind = {"part": ("Soll (Projektdatei)", "Schaltplan"),
            "eq": ("vorgegeben (Projektdatei)", "berechnet")}.get(
        r.q.kind, ("Annahme (Projektdatei)", "Standard"))
    import calcengine
    if r.base is None or calcengine.same(r.value, r.base):
        return f"{kind[0]} = {kind[1]}"
    return f"{kind[0]} · {kind[1]}: {calcunits.fmt(r.base, r.q.unit)}"


def _verdict_cls(v):
    return {"OK": "ok", "HINWEIS": "hint", "WARNUNG": "warn", "FEHLER": "fail"}.get(v, "none")


_VERDICT_TEXT = {None: "nicht prüfbar", "OK": "OK"}


# ====================================================================== Zustand
def state(inst, res, bad=(), saved=None):
    """Veränderliche Teile der Seite nach einer Neuberechnung. saved: gespeichertes Soll
    (Größe -> SI) aus der Projektdatei."""
    import calcengine
    sh = inst.spec.sheet
    saved = saved or {}
    q = {}
    for name, r in res.quantities.items():
        is_saved = name in saved and calcengine.same(r.value, saved[name])
        q[r.q.ident] = {"v": r.display, "raw": _num(r.value, r.q.unit),
                        "changed": (r.overridden or name in saved) and not is_saved,
                        "saved": is_saved,
                        "missing": r.value is None,
                        "was": (_was_saved(r) if is_saved else
                                _was(r, saved.get(name)))}
    joints = inst.joint_equal(res)
    for joint, qs in sh.joints().items():
        for f in qs[1:]:
            q[f.ident]["joined"] = joints[joint]
    checks = [{"v": _VERDICT_TEXT.get(c.verdict, c.verdict), "cls": _verdict_cls(c.verdict)}
              for c in res.checks]
    sugg = []
    for s in res.suggests:
        var = sh.q(s.suggest.var)
        group = {var.symbol, *s.suggest.tie}
        joint = next((j for j, qs in sh.joints().items()
                      if group == {q.symbol for q in qs}), None)
        names = sym_html(joint) if joint else " = ".join(
            sym_html(n) for n in [var.name] + [sh.q(t).name for t in s.suggest.tie])
        if s.snapped is None:
            txt = f"{names}: {_esc(s.note or 'nicht lösbar')}"
        else:
            txt = f"{names} = {_esc(calcunits.fmt(s.value, var.unit))}"
            if s.series:
                txt += f"<br>→ {s.series}: {_esc(calcunits.fmt(s.snapped, var.unit))}"
            if s.reached is not None:
                ex = sh.q(s.suggest.expr)
                txt += f"<br>⇒ {sym_html(ex.name)} = {_esc(calcunits.fmt(s.reached, ex.unit))}"
        sugg.append({"h": txt, "ok": s.snapped is not None})
    v = res.verdict
    return {"verdict": _VERDICT_TEXT.get(v, v), "vcls": _verdict_cls(v), "q": q,
            "checks": checks, "sugg": sugg, "bad": list(bad),
            "joints": {_jid(j): eq for j, eq in joints.items()},
            "any_changed": any(d["changed"] for d in q.values()),
            "can_save": not inst.free,
            "dirty": _dirty(inst, res, saved),
            "has_saved": bool(saved)}


def _dirty(inst, res, saved):
    """Weichen die aktuellen Werte vom gespeicherten Soll ab (bzw. gibt es freie Eingaben
    ohne Soll)? Verglichen wird je freier Größe der wirksame Wert."""
    import calcengine
    for name, r in res.quantities.items():
        if not inst.editable(r.q):
            continue
        ref = saved[name] if name in saved else r.base
        if not calcengine.same(r.value, ref):
            return True
    return False


# ====================================================================== Seite
DERIVATION = "Herleitung"            # Überschrift der Prosa-Blöcke (`text`)
DEFAULT_CLOSED = {DERIVATION}        # standardmäßig eingeklappte Abschnitte (Titel)


def _fold(title, inner, closed, sub=False):
    """Einklappbarer Abschnitt: Überschrift mit Dreieck, darunter der Inhalt."""
    shut = closed.get(title, title in DEFAULT_CLOSED)
    return (f'<div class="sec{" sub" if sub else ""}{" closed" if shut else ""}" '
            f'data-k="{_esc(title)}"><h3 class="sh"><span class="tri">▾</span>{_esc(title)}</h3>'
            f'<div class="sb">{"".join(inner)}</div></div>')


def page(inst, res, colors=None, resolve=plain_source, saved=None, closed=None):
    """closed: Titel -> eingeklappt (gemerkter Zustand); fehlt ein Titel, gilt DEFAULT_CLOSED."""
    c = {"fg": "#1a1c1f", "bg": "#ffffff", "muted": "#6b7480", "line": "#d9dee5",
         "accent": "#0b5fbf", "field": "#ffffff"}
    c.update(colors or {})
    sh = inst.spec.sheet
    spec = inst.spec
    closed = closed or {}
    body = [_head(inst, res)]
    sec = None                                   # (Titel, Inhalt) des offenen Abschnitts
    texts = []                                   # aufeinanderfolgende Prosa -> „Herleitung“
    out = body

    def flush_texts():
        if texts:
            out.append(_fold(DERIVATION, texts[:], closed, sub=sec is not None))
            texts.clear()

    i_chk = i_sug = 0
    for b in sh.blocks:
        if b.kind != "text":
            flush_texts()
        if b.kind == "section":
            if sec is not None:
                body.append(_fold(sec[0], sec[1], closed))
            sec = (b.ref, [])
            out = sec[1]
        elif b.kind == "text":
            texts.append(f'<p class="prose">{prose(b.ref)}</p>')
        elif b.kind == "quantity":
            out.append(_quantity_row(inst, res.quantities[b.ref.name], resolve))
        elif b.kind == "check":
            out.append(
                f'<div class="row check"><span class="lbl">{_esc(b.ref.label)}</span>'
                f'<span class="badge" id="c-{i_chk}"></span></div>'
                f'<div class="f">{formula(sh, b.ref.cond)}</div>'
                + (f'<div class="note">{_esc(b.ref.note)}</div>' if b.ref.note else ""))
            i_chk += 1
        elif b.kind == "suggest":
            s = res.suggests[i_sug]
            out.append(
                f'<div class="sugg"><div class="lbl">{_esc(b.ref.label or "Vorschlag")}</div>'
                f'<div class="row"><span id="s-{i_sug}" class="stxt"></span>'
                f'<button class="apply" data-i="{i_sug}" title="Vorschlag als freie Eingabe '
                f'einsetzen">Einsetzen</button></div>'
                + (f'<div class="f">{formula(sh, s.solution)}</div>' if s.solution is not None
                   else "") + "</div>")
            i_sug += 1
    flush_texts()
    if sec is not None:
        body.append(_fold(sec[0], sec[1], closed))
    if spec.sources:
        body.append('<div class="sources">Quellen: '
                    + "; ".join(_esc(x) for x in spec.sources) + "</div>")
    st = json.dumps(state(inst, res, saved=saved), ensure_ascii=False)
    return (_HTML.replace("%CSS%", _css(c)).replace("%BODY%", "\n".join(body))
            .replace("%STATE%", st))


def _head(inst, res):
    spec = inst.spec
    chips = []
    for role, label in spec.roles.items():
        for rd in inst.refs.get(role) or []:
            chips.append(f'<span class="chip" data-refs="{_esc(json.dumps([rd]))}" '
                         f'title="{_esc(label)} — klicken: im Schaltplan zeigen">{_esc(rd)}</span>')
    bind = (" ".join(chips) if chips else
            '<span class="muted">freier Rechner — alle Eingaben frei</span>')
    return (f'<div class="head"><div class="title">{_esc(spec.title)}</div>'
            f'<div class="sub">{_esc(spec.chapter)} · <span class="muted">{_esc(inst.id)}</span></div>'
            f'<div class="bind">{bind}</div></div>'
            f'<div class="vbar"><span id="verdict" class="badge"></span><span class="acts">'
            f'<button id="resetall" title="Alle freien Eingaben auf das gespeicherte Soll bzw. '
            f'den Schaltplan-/Standardwert zurücksetzen">Zurücksetzen</button>'
            f'<button id="savesoll" title="Freie Eingaben als Soll in die Projektdatei '
            f'schreiben (calculations); Abweichungen zum Schaltplan meldet der nächste Lauf">'
            f'Als Soll übernehmen</button>'
            f'<button id="delsoll" title="Gespeichertes Soll aus der Projektdatei entfernen">'
            f'Soll löschen</button></span></div>')


def _quantity_row(inst, r, resolve=plain_source):
    q = r.q
    ident = _esc(q.ident)
    refs = inst.refs_of(q.name)
    data_refs = f' data-refs="{_esc(json.dumps(refs))}"' if refs else ""
    rd = f' <span class="rd">{_esc(", ".join(refs))}</span>' if refs else ""
    sym = mathml(q.symbol)
    unit = f'<span class="unit">{_esc(q.unit)}</span>'
    if q.kind == "eq" and q.overridable:
        return (f'<div class="row inp free calc" id="r-{ident}"{data_refs}>'
                f'<span class="lbl">{sym} {_esc(q.label)}</span>'
                f'<span class="cell"><input class="in" data-q="{_esc(q.name)}" id="i-{ident}" '
                f'autocomplete="off" spellcheck="false" title="berechnet — Wert eintragen, um '
                f'ihn direkt vorzugeben"></span>{unit}'
                f'<span class="ic"><button class="reset" data-q="{_esc(q.name)}" '
                f'title="Zurück auf den berechneten Wert">↺</button></span></div>'
                f'<div class="meta"><span class="src">berechnet oder direkt eingeben</span>'
                f'<span class="was" id="w-{ident}"></span></div>'
                f'<div class="f">{formula(inst.spec.sheet, sp.Eq(q.symbol, q.expr, evaluate=False))}</div>'
                + (f'<div class="note">{_esc(q.note)}</div>' if q.note else ""))
    if q.kind == "eq":
        return (f'<div class="row res" id="r-{ident}"{data_refs}>'
                f'<span class="lbl">{_esc(q.label)}</span>'
                f'<span class="cell val" id="v-{ident}"></span>{unit}'
                f'<span class="ic"></span></div>'
                f'<div class="f">{formula(inst.spec.sheet, sp.Eq(q.symbol, q.expr, evaluate=False))}</div>'
                + (f'<div class="note">{_esc(q.note)}</div>' if q.note else ""))
    label, tip, url, *cite = resolve(r.source)
    cite = cite[0] if cite else None                     # Fundstelle für den Betrachter
    src = (f'<span class="src{" link" if url or cite else ""}"'
           + (f' title="{_esc(tip)}"' if tip else "")
           + (f' data-url="{_esc(url)}"' if url else "")
           + (f' data-cite="{_esc(json.dumps(cite, ensure_ascii=False))}"' if cite else "")
           + f'>{_esc(label)}</span>')
    if inst.editable(q):
        field = (f'<span class="cell"><input class="in" data-q="{_esc(q.name)}" '
                 f'id="i-{ident}" autocomplete="off" spellcheck="false"></span>{unit}'
                 f'<span class="ic"><button class="reset" data-q="{_esc(q.name)}" '
                 f'title="Zurück auf den Schaltplan-/Standardwert">↺</button></span>')
        cls = "row inp free"
        if q.couple is not None:
            lead = inst.spec.sheet.q(q.couple)
            cls += " follower"
            sym += (f' <span class="cpl" title="gekoppelt an {_esc(lead.name)}: übernimmt '
                    f'jeden dort eingegebenen Wert, bleibt aber änderbar">🔗 '
                    f'{sym_html(lead.name)}</span>')
    else:
        field = (f'<span class="cell val" id="v-{ident}"></span>{unit}'
                 f'<span class="ic lock" title="fest (Datenblatt, Factsheet, Norm)">🔒</span>')
        cls = "row inp"
    return (f'<div class="{cls}" id="r-{ident}"{data_refs}>'
            f'<span class="lbl">{sym} {_esc(q.label)}{rd}</span>{field}</div>'
            f'<div class="meta">{src}<span class="was" id="w-{ident}"></span></div>'
            + (f'<div class="note">{_esc(q.note)}</div>' if q.note else ""))


def _css(c):
    return f"""
  :root{{--fg:{c['fg']};--bg:{c['bg']};--muted:{c['muted']};--line:{c['line']};
        --accent:{c['accent']};--field:{c['field']};}}
  body{{margin:0;padding:8px 10px 16px;background:var(--bg);color:var(--fg);
       font-family:"Segoe UI",system-ui,sans-serif;font-size:12.5px}}
  .head .title{{font-size:14px;font-weight:600}}
  .sub,.muted,.src,.rd,.note,.sources{{color:var(--muted)}}
  .sub{{font-size:11px;margin-bottom:4px}}
  .bind{{margin:2px 0 6px}}
  .chip{{display:inline-block;border:1px solid var(--line);border-radius:4px;padding:0 6px;
        margin:0 3px 3px 0;cursor:pointer;font-family:Consolas,monospace}}
  .chip:hover{{border-color:var(--accent);color:var(--accent)}}
  .vbar{{display:flex;gap:8px;align-items:center;padding:6px 0;border-bottom:1px solid var(--line);
        position:sticky;top:0;background:var(--bg);z-index:2}}
  .vbar{{flex-wrap:wrap}}
  .acts{{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}}
  h3{{font-size:12px;font-weight:600;margin:12px 0 2px;border-bottom:1px solid var(--line)}}
  .sh{{cursor:pointer;user-select:none}}
  .sh:hover{{color:var(--accent)}}
  .tri{{display:inline-block;width:12px;font-size:10px;transition:transform .12s}}
  .closed>.sh .tri{{transform:rotate(-90deg)}}
  .closed>.sb{{display:none}}
  .sub>.sh{{font-weight:500;color:var(--muted);border-bottom:none;margin-top:6px}}
  .row{{display:flex;align-items:center;gap:6px;padding:2px 0}}
  .row[data-refs]:hover{{background:rgba(127,127,127,.10)}}
  .lbl{{flex:1;min-width:0}}
  .rd{{font-family:Consolas,monospace;font-size:11px}}
  .cell{{width:72px;flex:none;text-align:right}}
  .val{{font-family:Consolas,monospace;white-space:nowrap}}
  .res .val{{font-weight:600}}
  .in{{width:100%;box-sizing:border-box;font:inherit;font-family:Consolas,monospace;
      text-align:right;color:var(--fg);background:var(--field);border:1px solid var(--line);
      border-radius:3px;padding:1px 4px}}
  .in.bad{{border-color:#c62828;background:rgba(198,40,40,.12)}}
  .changed .in{{border-color:var(--accent);background:rgba(11,95,191,.12)}}
  .unit{{width:30px;flex:none;color:var(--muted)}}
  .ic{{width:16px;flex:none;text-align:center}}
  .reset{{visibility:hidden;border:none;background:none;color:var(--accent);cursor:pointer;padding:0}}
  .changed .reset{{visibility:visible}}
  .cpl{{font-size:10.5px;color:var(--muted);white-space:nowrap}}
  .calc:not(.changed):not(.saved) .in{{background:rgba(127,127,127,.18);font-style:italic}}
  .saved .in{{border-color:#2e9b57;background:rgba(46,155,87,.12)}}
  .saved .was{{color:#2e9b57}}
  .follower.joined .in{{background:rgba(127,127,127,.18);color:var(--muted);
                        border-color:var(--line)}}
  .jv{{display:none}}
  math{{font-family:{MATH_FONT}}}  /* Mathe-Schrift: nur sie dehnt Klammern/Wurzeln */
  .prose math{{font-size:1.1em}}
  .lock{{font-size:10px;opacity:.5}}
  .meta{{font-size:10.5px;padding-left:2px;margin-top:-2px}}
  .was{{color:var(--accent);margin-left:6px}}
  .src[title]{{text-decoration:underline dotted;cursor:help}}
  .src.link{{cursor:pointer}}
  .src.link:hover{{color:var(--accent)}}
  .missing .val,.missing .in{{color:var(--muted)}}
  .f{{padding:1px 0 5px 10px;color:var(--fg)}}
  .f math{{font-size:1.26em;math-style:normal}}  /* +20 %, Brüche in voller Größe */
  .prose{{margin:4px 0}}
  .note{{font-size:11px;padding-left:10px}}
  .sources{{font-size:10.5px;margin-top:12px}}
  .badge{{font-family:Consolas,monospace;font-weight:700;padding:1px 8px;border-radius:4px;
         border:1px solid var(--line)}}
  .badge.ok{{background:rgba(26,122,61,.15);color:#2e9b57;border-color:#2e9b57}}
  .badge.hint{{background:rgba(11,95,191,.12);color:var(--accent);border-color:var(--accent)}}
  .badge.warn{{background:rgba(224,140,0,.16);color:#c77800;border-color:#e08c00}}
  .badge.fail{{background:rgba(198,40,40,.14);color:#c62828;border-color:#c62828}}
  .badge.none{{color:var(--muted)}}
  .sugg{{border:1px dashed var(--line);border-radius:5px;padding:4px 6px;margin:4px 0}}
  .stxt{{flex:1;font-family:Consolas,monospace;line-height:1.5}}
  button{{font:inherit;font-size:11px}}
"""


_HTML = r"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<style>%CSS%</style></head><body>
%BODY%
<script>
var bridge = null;
function $(s, r){ return (r || document).querySelector(s); }
function $$(s){ return Array.prototype.slice.call(document.querySelectorAll(s)); }
function apply(st){
  var vb = $('#verdict'); vb.textContent = st.verdict; vb.className = 'badge ' + st.vcls;
  Object.keys(st.q).forEach(function(id){
    var d = st.q[id], row = document.getElementById('r-' + id);
    var v = document.getElementById('v-' + id), i = document.getElementById('i-' + id);
    var w = document.getElementById('w-' + id);
    if(v) v.textContent = d.missing ? '—' : d.raw;
    if(i && document.activeElement !== i) i.value = d.raw;
    if(w) w.textContent = d.was;
    if(row){ row.classList.toggle('changed', d.changed); row.classList.toggle('missing', d.missing);
             row.classList.toggle('saved', d.saved);
             row.classList.toggle('joined', !!d.joined); }
  });
  $$('.jv').forEach(function(e){
    var all = e.dataset.j.split(' ').every(function(j){ return st.joints[j]; });
    e.style.display = ((e.dataset.on === '1') === all) ? 'inline' : 'none';
  });
  st.checks.forEach(function(c, k){ var e = $('#c-' + k); e.textContent = c.v; e.className = 'badge ' + c.cls; });
  st.sugg.forEach(function(s, k){ var e = $('#s-' + k); e.innerHTML = s.h;
    $('.apply[data-i="' + k + '"]').style.visibility = s.ok ? 'visible' : 'hidden'; });
  $$('.in').forEach(function(i){ i.classList.toggle('bad', st.bad.indexOf(i.dataset.q) >= 0); });
  $('#resetall').style.display = st.any_changed ? '' : 'none';
  $('#savesoll').style.display = st.can_save && st.dirty ? '' : 'none';
  $('#delsoll').style.display = st.can_save && st.has_saved ? '' : 'none';
}
function call(fn, args){
  if(!bridge) return;
  bridge[fn].apply(bridge, args.concat([function(js){ if(js) apply(JSON.parse(js)); }]));
}
apply(%STATE%);
window.addEventListener('DOMContentLoaded', function(){
  if(typeof QWebChannel === 'undefined') return;           // Export/Vorschau ohne Bridge
  new QWebChannel(qt.webChannelTransport, function(ch){ bridge = ch.objects.bridge; });
  $$('.in').forEach(function(i){
    i.addEventListener('input', function(){
      clearTimeout(i._t); i._t = setTimeout(function(){ call('set_input', [i.dataset.q, i.value]); }, 250);
    });
    i.addEventListener('keydown', function(e){
      if(e.key === 'Escape'){ i.blur(); call('reset_input', [i.dataset.q]); }
    });
  });
  $$('.reset').forEach(function(b){ b.addEventListener('click', function(){ call('reset_input', [b.dataset.q]); }); });
  $$('.apply').forEach(function(b){ b.addEventListener('click', function(){ call('apply_suggest', [parseInt(b.dataset.i)]); }); });
  $('#resetall').addEventListener('click', function(){ call('reset_all', []); });
  $('#savesoll').addEventListener('click', function(){ call('save_soll', []); });
  $('#delsoll').addEventListener('click', function(){ call('delete_soll', []); });
  $$('.src.link').forEach(function(e){
    e.addEventListener('click', function(){
      if(!bridge) return;
      if(e.dataset.cite) bridge.open_source(e.dataset.cite); else bridge.open_url(e.dataset.url);
    });
  });
  $$('.sh').forEach(function(h){
    h.addEventListener('click', function(){
      var s = h.parentNode, shut = !s.classList.contains('closed');
      s.classList.toggle('closed', shut);
      if(bridge) bridge.set_closed(s.dataset.k, shut);
    });
  });
  $$('[data-refs]').forEach(function(el){
    el.addEventListener('mouseenter', function(){ if(bridge) bridge.hover(el.dataset.refs); });
    el.addEventListener('mouseleave', function(){ if(bridge) bridge.hover('[]'); });
    if(el.classList.contains('chip'))
      el.addEventListener('click', function(){ if(bridge) bridge.jump(JSON.parse(el.dataset.refs)[0]); });
  });
});
</script></body></html>"""
