"""
symbol_overview.py - Übersicht/Debug der Symbolbibliothek als HTML-Report.

Rendert jedes Symbol aus symbol_lib (symbols/*.svg) im kanonischen Rahmen mit
sichtbaren Pin-Kreuzen und einem hellgrauen RASTER hinterlegt (das Raster ist NUR
in der Vorschau, NICHT in der editierbaren Part-Datei). Rechts daneben Name, Datei,
Klasse und die Zuordnungsregel (`applies_when`). Für Symbole mit `device`-Regel
zusätzlich die zugehörige Erkennungs-Regex (Part-Name-Muster) aus der aktiven
Library-Konvention (knowledge/customers/<kunde>_conventions.json) — so ist debugbar,
WARUM ein Bauteil ein bestimmtes Symbol bekommt.

Aufruf: symbol_overview.py [out.html]   (ohne Argument -> HTML auf stdout)
Im Viewer über den Hauptmenüpunkt „Intern -> Symbolbibliothek" erreichbar.
"""
import sys
import os
import html
import json
import math

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import symbol_lib
import conventions
import render_l1

PX = 15                                              # Pixel je Rastereinheit in der Vorschau


def _subtype_rules():
    """Alle `device_subtype`-Einträge (Regex + optionale Note) der aktiven Konvention
    als Dict {subtype: [{part_regex, note}, ...]}. Leer, wenn keine JSON ladbar."""
    out = {}
    try:
        with open(conventions.DEFAULT_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return out
    for r in data.get("device_subtype") or []:
        out.setdefault(r["subtype"], []).append(
            {"part_regex": r.get("part_regex", ""), "note": r.get("note", "")})
    return out


def _grid(x0, y0, w, h):
    """Hellgraues 1er-Raster über den Vorschaubereich (nicht in der Part-Datei)."""
    out = []
    for gx in range(math.floor(x0), math.ceil(x0 + w) + 1):
        out.append(f'<line x1="{gx}" y1="{y0:.1f}" x2="{gx}" y2="{y0 + h:.1f}" '
                   f'stroke="#e6e6e6" stroke-width="0.05"/>')
    for gy in range(math.floor(y0), math.ceil(y0 + h) + 1):
        out.append(f'<line x1="{x0:.1f}" y1="{gy}" x2="{x0 + w:.1f}" y2="{gy}" '
                   f'stroke="#e6e6e6" stroke-width="0.05"/>')
    return "".join(out)


def _preview_svg(sym):
    """Symbol im kanonischen Rahmen + Raster + sichtbare Pin-Kreuze."""
    cs = [p["c"] for p in sym["pins"].values()] or [(0, 0), (0, 8)]
    ys = [c[1] for c in cs]
    x0, y0, w, h = -3.5, min(ys) - 2, 7, (max(ys) - min(ys)) + 4
    crosses = "".join(p["svg"] for p in sym["pins"].values())
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0} {y0:.1f} {w} {h:.1f}" '
            f'width="{w * PX:.0f}" height="{h * PX:.0f}">'
            f'{_grid(x0, y0, w, h)}{sym["body_svg"]}{crosses}</svg>')


def _detect_html(sym, subtype_rules):
    """Wenn die applies_when-Regel ein `device` fordert, zeige die passenden
    part_regex + note aus conventions.json — damit sichtbar wird, WELCHE
    Bauteilnamen auf dieses Symbol treffen."""
    dev = (sym.get("applies_when") or {}).get("device")
    if not dev:
        return ""
    rules = subtype_rules.get(dev, [])
    if not rules:
        return (f'<div class="kv"><span>Erkennung</span> <em>keine Regel für '
                f'device={html.escape(str(dev))} in conventions.json</em></div>')
    lines = []
    for r in rules:
        note = f' <span class="note">({html.escape(r["note"])})</span>' if r["note"] else ""
        lines.append(f'<div class="regex"><code>{html.escape(r["part_regex"])}</code>{note}</div>')
    return f'<div class="kv"><span>Erkennung</span></div>{"".join(lines)}'


def _row(sym, subtype_rules):
    aw = sym.get("applies_when", {})
    rule = ", ".join(f"{k}={v}" for k, v in aw.items()) or "—"
    pins = ", ".join(f"{n} ({p['c'][0]:.1f}, {p['c'][1]:.1f})" for n, p in sym["pins"].items())
    polar = (f'<div class="kv"><span>polar</span> <code>{html.escape(str(sym["polar"]))}</code></div>'
             if sym.get("polar") else "")
    return f"""    <tr>
      <td class="prev">{_preview_svg(sym)}</td>
      <td class="info">
        <div class="name">{html.escape(sym['name'])}</div>
        <div class="kv"><span>Datei</span> <code>symbols/{html.escape(sym['file'])}</code></div>
        <div class="kv"><span>Klasse</span> {html.escape(sym.get('class', '—'))}</div>
        <div class="kv"><span>Regel</span> <code>{html.escape(rule)}</code></div>
        {polar}
        <div class="kv"><span>Pins</span> {html.escape(pins)}</div>
        {_detect_html(sym, subtype_rules)}
      </td>
    </tr>"""


# --- Prozedurale Symbole (im Code gezeichnet, nicht als SVG-Datei) ----------------
# Nicht jedes Symbol lässt sich als starre SVG-Form ablegen: Transistoren, Trafos und
# IC-Kästen richten sich nach Lage und Zahl ihrer Pins und entstehen deshalb direkt in
# render_l1. Die Vorschau unten ruft GENAU DIESE Funktionen auf — die Übersicht kann
# also nicht veralten, wenn jemand ein Symbol im Code ändert. Neues prozedurales
# Symbol => hier einen Eintrag in _proc_entries() ergänzen.


def _pin(name, role, g):
    return {"pin": name, "pin_name": name, "role": role, "grid": list(g)}


def _comp(pins, **kw):
    """Minimales L1-Bauteil für die Vorschau (leerer Refdes -> kein Label im Bild)."""
    gx = [p["grid"][0] for p in pins]
    gy = [p["grid"][1] for p in pins]
    c = {"refdes": "", "kind": "SEMI", "part": "", "value_display": "", "pins": pins,
         "bbox_grid": [min(gx), min(gy), max(gx), max(gy)]}
    c.update(kw)
    return c


def _jumper_pair(comp):
    """Vorschau des Gatterpaars: beide Gatter wie in render_l1.render()."""
    gates = [_comp([p], kind="MECH", device_subtype="jumper", refdes=f"J1.{p['pin']}",
                   refdes_base="J1", bbox_grid=[p["grid"][0] - 1, -4, p["grid"][0] + 1, 0])
             for p in comp["pins"]]
    mates = render_l1.jumper_mates({"components": gates})
    frag = [e for g in gates for e in render_l1.jumper_symbol(g, mates[g["refdes"]][0], False)]
    b = [g["body_grid"] for g in gates]
    comp["body_grid"] = [min(x[0] for x in b), min(x[1] for x in b),
                         max(x[2] for x in b), max(x[3] for x in b)]
    return frag


def _proc_entries():
    """[(Name, Klasse, Regel, Bauteil, Zeichenfunktion)]. `Regel` beschreibt, wann
    render_l1.render() dieses Symbol wählt; die Pin-Lagen entsprechen dem, was der
    CAD-Export typischerweise liefert (2-Pol-Achse 8 Einheiten, Steuerpin 5 daneben)."""
    ce = [_pin("C", "collector", (0, 0)), _pin("B", "base", (5, 4)),
          _pin("E", "emitter", (0, 8))]
    ds = [_pin("D", "drain", (0, 0)), _pin("G", "gate", (5, 4)),
          _pin("S", "source", (0, 8))]
    ds_side = [_pin("G", "gate", (8, 4)), _pin("S", "source", (0, 4)),
               _pin("D", "drain", (0, 0))]                 # D/S neben dem Kanal, G auf Höhe von S
    ds_pwr = ([_pin("S", "source", (0, y)) for y in (0, 2, 4)] + [_pin("G", "gate", (0, 6))]
              + [_pin("D", "drain", (10, y)) for y in (-2, 0, 2, 4, 6)])   # Leistungs-FET
    tr = [_pin(str(i + 1), None, g) for i, g in
          enumerate([(0, 0), (0, 6), (0, 12), (5, 12), (5, 6), (5, 0)])]
    cmc = [_pin(str(i + 1), None, g) for i, g in
           enumerate([(0, 0), (8, 0), (8, 3), (0, 3)])]
    ak = [_pin("A", "anode", (0, 0)), _pin("G", "gate", (-4, 6)),
          _pin("K", "cathode", (0, 10))]
    ic = [_pin(n, None, g) for n, g in
          [("1", (0, 1)), ("2", (0, 4)), ("3", (0, 7)), ("4", (8, 7)), ("5", (8, 1))]]
    return [
        ("Bipolartransistor NPN", "Halbleiter", "device_subtype = npn",
         _comp(ce, device_subtype="npn"), lambda c: render_l1.bjt_symbol(c, "npn")),
        ("Bipolartransistor PNP", "Halbleiter", "device_subtype = pnp",
         _comp(ce, device_subtype="pnp"), lambda c: render_l1.bjt_symbol(c, "pnp")),
        ("MOSFET n-Kanal", "Halbleiter", "device_subtype = nmos",
         _comp(ds, device_subtype="nmos"), lambda c: render_l1.fet_symbol(c, "nmos")),
        ("MOSFET p-Kanal", "Halbleiter", "device_subtype = pmos",
         _comp(ds, device_subtype="pmos"), lambda c: render_l1.fet_symbol(c, "pmos")),
        ("MOSFET, D/S neben dem Kanal", "Halbleiter",
         "gleiches Grundsymbol bei anderer Pin-Lage der Bibliothek (Gate auf Höhe von S): "
         "Körper fest, die Gate-Zuleitung nimmt den Versatz auf (_TrFrame)",
         _comp(ds_side, device_subtype="nmos"), lambda c: render_l1.fet_symbol(c, "nmos")),
        ("MOSFET, mehrere S-/D-Pins", "Halbleiter",
         "Leistungs-FET: Pins je Rolle laufen auf ihren Schwerpunkt, Gate mit Knick",
         _comp(ds_pwr, device_subtype="nmos"), lambda c: render_l1.fet_symbol(c, "nmos")),
        ("Doppeldiode, gemeinsame Kathode", "Halbleiter",
         "is_dual_diode(): 3 Pins, Rollen 2× anode + 1× cathode (BAT54C, BAV70); "
         "Außen-Pins auf einer Achse, gemeinsamer Pin daneben",
         _comp([_pin("A1", "anode", (0, 0)), _pin("CC", "cathode", (4, 4)),
                _pin("A2", "anode", (8, 0))]), render_l1.dual_diode_symbol),
        ("Doppeldiode, gemeinsame Anode", "Halbleiter",
         "is_dual_diode(): 3 Pins, Rollen 2× cathode + 1× anode (BAT54A, BAW56)",
         _comp([_pin("C1", "cathode", (0, 0)), _pin("CA", "anode", (4, 4)),
                _pin("C2", "cathode", (8, 0))]), render_l1.dual_diode_symbol),
        ("ESD-Array (TVS)", "Halbleiter",
         "is_esd_array(): kind SEMI, Masse-Pin + ≥ 2 Signal-Pins ohne Rollen, Pins auf "
         "zwei Seiten; je I/O eine TVS-Diode zur GND-Schiene",
         _comp([_pin("I/O1", None, (0, 0)), _pin("GND", None, (0, 4)), _pin("I/O2", None, (0, 8)),
                _pin("I/O3", None, (16, 8)), _pin("I/O4", None, (16, 0))]),
         render_l1.esd_array_symbol),
        ("ESD-Array mit VBUS (Lenkdioden)", "Halbleiter",
         "wie oben, dazu ein Versorgungs-Pin (VBUS/VCC …): Lenkdioden je I/O nach VBUS und "
         "von GND, Z-Diode zwischen den Schienen",
         _comp([_pin("I/O1", None, (0, 0)), _pin("GND", None, (0, 6)), _pin("I/O2", None, (0, 12)),
                _pin("I/O3", None, (20, 12)), _pin("VBUS", None, (20, 6)),
                _pin("I/O4", None, (20, 0))]), render_l1.esd_array_symbol),
        ("Thyristor (SCR)", "Halbleiter",
         "is_thyristor(): 3 Pins mit den Rollen anode + cathode + gate",
         _comp(ak, device_subtype="thyristor"), render_l1.thyristor_symbol),
        ("Übertrager", "Passiv",
         "is_transformer(): TRAFO|TRANSF|XFMR|ÜBERTRAGER in Part/Wert",
         _comp(tr, kind="L", part="TRAFO"), render_l1.transformer_symbol),
        ("Stromkompensierte Drossel", "Passiv",
         "is_cmc(): 4 Pins + Induktivitäts-Hinweis (…H, CHOKE, CMC, WE-SL)",
         _comp(cmc, kind="L", value_display="470uH"), render_l1.cmc_symbol),
        ("NetTie", "Verbindung",
         "is_net_tie(): kind NETTIE (Import über net_tie_part_regex der Library-Konvention)",
         _comp([_pin("1", None, (0, 0)), _pin("2", None, (0, 6))], kind="NETTIE",
               net_tie=True), render_l1.net_tie_symbol),
        ("Stecker-Pin", "Verbindung",
         "is_connector_pin(): kind CONN mit genau einem Pin (Gatter X18.1 …); offen zur "
         "Mitte der CAD-Symbolbox",
         _comp([_pin("1", None, (0, 0))], kind="CONN", bbox_grid=[0, -0.6, 4, 0.6]),
         render_l1.connector_pin_symbol),
        ("Steckbrücke", "Verbindung",
         "is_jumper(): device_subtype = jumper, 2 Pins an einem Bauteil",
         _comp([_pin("1", None, (0, 0)), _pin("2", None, (8, 0))], kind="MECH",
               device_subtype="jumper"), render_l1.jumper_symbol),
        ("Steckbrücke aus zwei Gattern", "Verbindung",
         "jumper_mates(): device_subtype = jumper, zwei einpolige Gatter nebeneinander "
         "(J19.1, J19.2); der Bügel zeigt vom Pin weg",
         _comp([_pin("1", None, (0, 0)), _pin("2", None, (3, 0))], kind="MECH",
               device_subtype="jumper"), _jumper_pair),
        ("Lötbrücke, dreipolig", "Verbindung",
         "solder_jumper3_symbol(): device_subtype = solder_jumper, 3 Pins; die beiden "
         "äußersten Pins an die D-Pads, der dritte an das Mittel-Pad",
         _comp([_pin("1", None, (0, 0)), _pin("2", None, (4, 4)), _pin("3", None, (8, 0))],
               kind="MECH", device_subtype="solder_jumper"),
         render_l1.solder_jumper3_symbol),
        ("Lötbrücke, dreipolig, 1-2 gebrückt", "Verbindung",
         "wie oben, jumper_closed = [[1, 2]] (z.B. Symbolname …_Closed(1-2))",
         _comp([_pin("1", None, (0, 0)), _pin("2", None, (4, 4)), _pin("3", None, (8, 0))],
               kind="MECH", device_subtype="solder_jumper", jumper_closed=[["1", "2"]]),
         render_l1.solder_jumper3_symbol),
        ("Zweipol-Kasten", "Rückfall",
         "two_pin_symbol(): 2 Pins ohne Bibliothekssymbol (z.B. Quarz, kind OSC); Kasten "
         "fester Größe, Anschlussbeine variabel",
         _comp([_pin("1", None, (0, 0)), _pin("2", None, (8, 0))], kind="OSC"),
         render_l1.two_pin_symbol),
        ("IC-/Blockkasten", "Rückfall", "alles Übrige (kind=IC, mehrpolig, Blöcke)",
         _comp(ic, kind="IC"), render_l1.ic_symbol),
    ]


def _proc_preview_svg(comp, draw):
    """Vorschau: ECHTE Zeichenfunktion + Raster + Pin-Kreuze (wie bei den SVG-Symbolen)."""
    body = "".join(draw(comp))
    gx = [p["grid"][0] for p in comp["pins"]]
    gy = [p["grid"][1] for p in comp["pins"]]
    if comp.get("body_grid"):                          # Körper kann über die Pins hinausragen
        b = comp["body_grid"]
        gx += [b[0], b[2]]
        gy += [b[1], b[3]]
    pad = 2.5
    x0, y0 = min(gx) - pad, min(gy) - pad
    w, h = (max(gx) - min(gx)) + 2 * pad, (max(gy) - min(gy)) + 2 * pad
    cr = 0.45
    crosses = "".join(
        f'<line x1="{p["grid"][0] - cr}" y1="{p["grid"][1] - cr}" '
        f'x2="{p["grid"][0] + cr}" y2="{p["grid"][1] + cr}" stroke="#188038" stroke-width="0.12"/>'
        f'<line x1="{p["grid"][0] - cr}" y1="{p["grid"][1] + cr}" '
        f'x2="{p["grid"][0] + cr}" y2="{p["grid"][1] - cr}" stroke="#188038" stroke-width="0.12"/>'
        for p in comp["pins"])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'viewBox="{x0:.1f} {y0:.1f} {w:.1f} {h:.1f}" '
            f'width="{w * PX:.0f}" height="{h * PX:.0f}">'
            f'{_grid(x0, y0, w, h)}{body}{crosses}</svg>')


def _proc_row(name, cls, rule, comp, draw, subtype_rules):
    pins = ", ".join(f'{p["pin_name"]} ({p["grid"][0]}, {p["grid"][1]})' for p in comp["pins"])
    dev = comp.get("device_subtype")
    det = _detect_html({"applies_when": {"device": dev}}, subtype_rules) if dev else ""
    return f"""    <tr>
      <td class="prev">{_proc_preview_svg(comp, draw)}</td>
      <td class="info">
        <div class="name">{html.escape(name)}</div>
        <div class="kv"><span>Quelle</span> <code>render_l1.py</code> (im Code gezeichnet)</div>
        <div class="kv"><span>Klasse</span> {html.escape(cls)}</div>
        <div class="kv"><span>Regel</span> <code>{html.escape(rule)}</code></div>
        <div class="kv"><span>Pins</span> {html.escape(pins)}</div>
        {det}
      </td>
    </tr>"""


def build_html():
    render_l1.SYMBOL["scale"] = 1.0                    # Übersicht im Grundmaßstab
    syms = symbol_lib.load()
    subtype_rules = _subtype_rules()
    rows = "\n".join(_row(s, subtype_rules) for s in syms)
    procs = _proc_entries()
    prows = "\n".join(_proc_row(*e, subtype_rules) for e in procs)
    return f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<title>CircuitXaminer – Symbolbibliothek</title>
<style>
  body {{ font-family: Segoe UI, Arial, sans-serif; margin: 24px; color: #1a1a1a; }}
  h1 {{ font-size: 20px; margin: 0 0 4px; }}
  .sub {{ color: #666; margin-bottom: 18px; font-size: 13px; }}
  table {{ border-collapse: collapse; width: 100%; }}
  td {{ border-top: 1px solid #eee; padding: 12px 10px; vertical-align: middle; }}
  td.prev {{ width: 130px; text-align: center; background: #fafafa; }}
  td.prev svg {{ border: 1px solid #eee; background: #fff; }}
  .name {{ font-weight: 600; font-size: 15px; margin-bottom: 6px; }}
  .kv {{ font-size: 13px; margin: 2px 0; }}
  .kv span {{ display: inline-block; width: 66px; color: #888; }}
  code {{ background: #f3f3f3; padding: 1px 5px; border-radius: 3px; font-size: 12px; }}
  .regex {{ font-size: 12px; margin: 2px 0 2px 66px; }}
  .note {{ color: #888; font-style: italic; }}
</style></head><body>
<h1>Symbolbibliothek</h1>
<div class="sub">{len(syms)} Symbol(e) aus <code>capabilities/schematic/symbols/</code>.
Formen sind editierbare SVG (kanonischer 8er-Rasterrahmen); das Raster hier ist nur Vorschau.
Grüne Kreuze = Pin-Anker (werden beim Rendern an angeschlossenen Pins entfernt).</div>
<table>
{rows}
</table>
<h1 style="margin-top:30px">Prozedurale Symbole</h1>
<div class="sub">{len(procs)} Symbol(e), die <code>render_l1.py</code> im Code zeichnet — sie
richten sich nach Lage und Zahl der Pins und lassen sich nicht als starre SVG-Form ablegen.
Die Vorschau ruft genau diese Funktionen auf, kann also nicht veralten. R/C/L/Dioden stehen
oben als SVG-Datei und gelten bei jedem Pinabstand (Körper fest, Anschlussbeine passen sich an).</div>
<table>
{prows}
</table></body></html>"""


def write(path):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(build_html())
    return path


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print("->", write(sys.argv[1]))
    else:
        sys.stdout.write(build_html())
