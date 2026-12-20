"""
netlevels.py - funktionale Spannungsebene der Netze (FUNC) über das globale Netzmodell.

WAS: Welche Spannung liegt an einem Netz im SOLLZUSTAND an? Heute weiß das nur, wer
den Netznamen liest — und das endet, sobald eine Schiene hinter einem Lastschalter,
einem Ferrit oder einer Sicherung weiterläuft und dort anders heißt. Genau daran
scheitert z.B. die Prüfung eines Monitor-Eingangs an 'DVDD'.

ABGRENZUNG zur Ex-Ebene (Ex-Analyse) — beide nutzen `checklib.propagate`, aber mit
GEGENSÄTZLICHEM Modell, und das ist kein Zufall:

                    FUNC (hier)                    EX (Ex-Analyse)
  Frage             Sollzustand                    Fehlerfall
  Verknüpfung       muss übereinstimmen            Maximum (Worst Case)
  durchlässig       nur NIVEAUERHALTEND            alles Leitende
  Widerstand        NEIN (könnte ein Teiler sein)  JA (Spannung steht dahinter)
  Begrenzer         Regler ERZEUGT neues Niveau    Z-/TVS-Klemme KAPPT

Ein Widerstand ist der Lackmustest: im Fehlerfall steht die Spannung hinter ihm, im
Sollzustand womöglich ein Teilerwert. Deshalb hier bewusst KONSERVATIV — lieber ein
Netz ohne Aussage als ein falscher Wert (graceful degradation).

WAS PROPAGIERT WIRD: der DESIGN-INTENT, nicht der gerechnete Istwert. Heißt die
Schiene '3V0', trägt sie 3,0 V weiter — auch wenn der FB-Teiler des Reglers 2,992 V
ergibt. Grund: alle nachgelagerten Prüfungen sollen gegen DIESELBE Bezugsgröße laufen,
die der Entwickler gemeint hat. Weicht der gerechnete Wert davon ab, ist das ein
eigener Befund, und den meldet `voltage_divider_check` bereits ("berechnete Vout
weicht x % vom Soll"). Würde hier der Istwert weitergereicht, verschöbe eine
Reglerabweichung stillschweigend jede Zahl stromab, statt EINMAL an der Quelle
gemeldet zu werden.

STARTWERTE (Vorrang absteigend; `origin` hält fest, woher der Wert kommt):
  deklariert      project.cix -> power.rail_voltages             Intent, ausdrücklich
  netzname        '3V3' -> 3,3 V                                 Intent, per Konvention
  factsheet:R.P   ein Pin ERZEUGT ein Niveau (`provides_rail:`)  Intent, aus dem Datenblatt
  vorschlag:…     aus Bauteilwissen GERATEN (`proposals`):       Vorschlag, nicht bestätigt
                  Festspannungsregler, Batterie, Standard-Stecker
  propagiert:…    über niveauerhaltende Bauteile weitergereicht; dazu gerichtet über eine
                  geschaltete Versorgung (`feeds`: Lastschalter-IC, Versorgung aus einem
                  GPIO) und in beide Richtungen über eine Steckbrücke (gesteckt?) — was so
                  weitergereicht wird, ist ebenfalls ein Vorschlag
  fb_teiler:R     Regler-Ausgang, aus Vref + Teiler GERECHNET    Istwert — NUR wenn das Netz
                                                                 sonst GAR KEIN Indiz hat,
                                                                 auch kein weitergereichtes
                                                                 (zweiter Lauf, `build`)

`netzname` und `factsheet` sind GLEICHRANGIG: sagt der Name 3V3 und das Datenblatt
1,2 V für denselben Pin, ist das ein Widerspruch zweier Absichten — ein Befund, keine
Rangfrage.

KONFLIKTE sind ein BEFUND, keine Vorrangfrage: hängen zwei Netze mit verschiedenen
Werten an einem Bauteil, das das Niveau erhalten müsste, stimmt etwas nicht — genau
danach sucht man. Der Vorrang regelt nur, welcher Wert weiterpropagiert wird.

INTENT: `intent` sagt, ob der Wert (auch weitergereicht) aus einem Design-Intent stammt;
False = gerechneter Istwert oder Vorschlag, den erst eine Erklärung in rail_voltages zum
Soll macht. `confirmed` False heißt zusätzlich: geraten (Vorschlag), nicht gerechnet —
Rechnungen benutzen den Wert, ein Urteil darauf ist höchstens HINWEIS.

BEREICH: Jedes Netz trägt neben dem Nennwert `v_nom` den Bereich `v_min`/`v_max`.
`power.rail_voltages` darf ihn erklären — Kurzform `3V3: 3.3` (nur Nennwert) oder
`Vin: {nom: 12, min: 9.6, max: 15}`; eine umschaltbare Schiene nennt nur `min`/`max`
(dann ist `v_nom` None). Ohne erklärten Bereich gilt Nennwert ± `power.v_tol_default`
(`range`: "toleranz"), sonst `range`: "deklariert". Der Bereich wandert mit dem Wert
weiter. Rechnungen nehmen daraus ihre Grenzfälle (kleinste/größte Eingangsspannung).
"""
import os
import re

import potentials
from checklib import propagate, mode_matches, pin_index, pins_named, level_preserving
from findings import make_finding
from netname_volt import parse_voltage, parse_range, part_vcode

CHECKER = "netlevels"
EMIT_LEVELS = False              # jedes abgeleitete Netz als INFO ausgeben (Default aus)
CONFLICT_TOL = 0.01              # relative Abweichung, ab der zwei Werte als Konflikt gelten

# Vorrang der Startwerte: Intent vor Istwert (s. Modul-Doc). Propagiertes steht UNTER
# jedem eigenen Startwert: ein Netz mit eigener Aussage wird nie von einem Nachbarn
# überschrieben — die Abweichung wird stattdessen gemeldet.
_RANK = {"deklariert": 5, "netzname": 4, "factsheet": 4, "fb_teiler": 3, "vorschlag": 2,
         "propagiert": 1}
# Konfidenz folgt der Herkunft. Der Netzname ist Intent, aber nur per Konvention
# gelesen — daher "mittel"; der gerechnete Regler-Ausgang ist zuverlässig gerechnet,
# aber eben ein Istwert und kein Intent — ebenfalls "mittel".
_CONF = {5: "hoch", 4: "mittel", 3: "mittel", 2: "niedrig", 1: None}   # 1 = erbt vom Startwert
# Ab diesem Rang ist ein Startwert Design-Intent (erklärt, Netzname, Datenblatt). Darunter
# (gerechneter Regler-Ausgang) ist er ein Istwert: `intent` False, auch weitergereicht —
# solche Werte bietet die App zum Übernehmen als Soll an.
_INTENT_RANK = 4
# Grund einer gerichteten Kante über eine geschaltete Versorgung (Lastschalter, GPIO).
_FEED = "vorschlag:"
_BACK = "gegenrichtung"
# Grund einer Kante über eine Steckbrücke: beide Richtungen, als Vorschlag (gesteckt?).
JUMPER = f"{_FEED}steckbrücke"


def confidence(origin):
    """Konfidenz AUS der Herkunft ableiten (nicht als eigenes Feld speichern).
    Rang und Konfidenz sind nicht dasselbe: `factsheet` steht im Rang neben dem
    Netznamen (beides Intent), ist aber als Datenblattwert belastbarer."""
    head = (origin or "").split(":", 1)[0]
    if head == "factsheet":
        return "hoch"
    return _CONF.get(_RANK.get(head, 0)) or "mittel"


def _rank(origin):
    return _RANK.get((origin or "").split(":", 1)[0], 0)


def _adjacency(model, conv):
    """{netz: [(nachbarnetz, (refdes, grund))]} — nur über niveauerhaltende Pfade."""
    comp = {c["refdes"]: c for c in model.get("components", [])}
    pins = pin_index(model)
    by_ref = {}
    for (rd, pin), (net, pname) in pins.items():
        by_ref.setdefault(rd, []).append((pin, pname, net))
    adj, seen = {}, set()
    for rd, plist in by_ref.items():
        c = comp.get(rd)
        if not c:
            continue
        for i, (pa, na, neta) in enumerate(plist):
            for pb, nb, netb in plist[i + 1:]:
                if not neta or not netb or neta == netb:
                    continue
                why = level_preserving(c, na, nb, conv, len(plist), nums=(pa, pb))
                if not why:
                    continue
                key = (rd, min(neta, netb), max(neta, netb))
                if key in seen:
                    continue
                seen.add(key)
                adj.setdefault(neta, []).append((netb, (rd, why)))
                adj.setdefault(netb, []).append((neta, (rd, why)))
    # Steckbrücke: zweipolig, oft als zwei einpolige Gatter gezeichnet (J10.1, J10.2) —
    # daher über den Basis-RefDes. Ob sie im Betrieb gesteckt ist, sagt der Schaltplan
    # nicht: das Niveau wandert in beide Richtungen, aber nur als Vorschlag.
    jumpers = {}
    for (rd, _pin), (net, _pname) in pins.items():
        c = comp.get(rd)
        if c and c.get("device_subtype") == "jumper" and not c.get("dnp") and net:
            jumpers.setdefault(c.get("refdes_base") or rd, []).append(net)
    for base, jnets in jumpers.items():
        if len(jnets) == 2 and jnets[0] != jnets[1]:
            a, b = jnets
            adj.setdefault(a, []).append((b, (base, JUMPER)))
            adj.setdefault(b, []).append((a, (base, JUMPER)))
    return adj


def rail_entry(value):
    """Eintrag aus `power.rail_voltages` -> ({nom, min, max} oder None, Fehlertext oder None).
    Kurzform Zahl = Nennwert; Abbildung mit `nom`/`min`/`max` (mindestens `nom` oder
    beide Grenzen)."""
    def num(x):
        return None if x is None else float(x)
    try:
        if isinstance(value, dict):
            unknown = set(value) - {"nom", "min", "max"}
            if unknown:
                return None, f"unbekannte Schlüssel {', '.join(sorted(map(str, unknown)))}"
            e = {"nom": num(value.get("nom")), "min": num(value.get("min")),
                 "max": num(value.get("max"))}
        else:
            e = {"nom": num(value), "min": None, "max": None}
    except (TypeError, ValueError):
        return None, f"keine Zahl ({value!r})"
    if e["nom"] is None and (e["min"] is None or e["max"] is None):
        return None, "weder Nennwert noch beide Grenzen"
    if e["min"] is not None and e["max"] is not None and e["min"] > e["max"]:
        return None, f"min {e['min']:g} V > max {e['max']:g} V"
    if e["nom"] is not None and ((e["min"] is not None and e["nom"] < e["min"])
                                 or (e["max"] is not None and e["nom"] > e["max"])):
        return None, f"Nennwert {e['nom']:g} V liegt außerhalb des Bereichs"
    return e, None


def _differs(a, b):
    if a is None or b is None:
        return a is not b
    return abs(a - b) > CONFLICT_TOL * max(abs(a), abs(b), 1e-9)


def seeds(model, rail_voltages=None, pin_sources=None, proposals=None):
    """Startwerte je Netz -> ({netz: {v, lo, hi, origin}}, findings für Doppelbelegungen
    und unlesbare Einträge). lo/hi nur bei erklärtem Bereich, sonst None.
    proposals: [{net, v, lo?, hi?, origin: "vorschlag:…"}] (Vorschläge, s. Modul-Doc)."""
    out, findings = {}, []

    def put(net, v, origin, lo=None, hi=None):
        if not net or (v is None and lo is None):
            return
        old = out.get(net)
        new = {"v": None if v is None else float(v), "lo": lo, "hi": hi, "origin": origin}
        if old is None or _rank(origin) > _rank(old["origin"]):
            out[net] = new
        elif _rank(origin) == _rank(old["origin"]) and _differs(old["v"], new["v"]):
            findings.append(make_finding(
                CHECKER, "WARNUNG",
                f"Netz '{net}': zwei gleichrangige Angaben widersprechen sich — "
                f"{_vtxt(old)} ({old['origin']}) gegen {_vtxt(new)} ({origin}).",
                confidence="hoch", main_net=net, nets=[net], tag="KONFLIKT"))

    for net, value in (rail_voltages or {}).items():      # S2, stärkster Startwert
        e, err = rail_entry(value)
        if err:
            findings.append(make_finding(
                CHECKER, "HINWEIS",
                f"power.rail_voltages · {net}: Eintrag nicht lesbar — {err}. Kurzform "
                f"'{net}: 3.3' oder '{net}: {{nom: 12, min: 9.6, max: 15}}'.",
                confidence="hoch", main_net=net, nets=[net], tag="RAIL",
                justification="project.cix"))
            continue
        put(net, e["nom"], "deklariert", e["min"], e["max"])
    for (rd, pin), v in (pin_sources or {}).items():      # S3
        hit = pins_named(model, rd, pin)
        put(hit[0][0] if hit else None, v, f"factsheet:{rd}.{pin}")
    for p in (proposals or ()):                            # S5, geraten
        put(p.get("net"), p.get("v"), p["origin"], p.get("lo"), p.get("hi"))
    for n in model.get("nets", []):                       # S1, schwächster
        nm = n.get("name") or ""
        lo, _hi = parse_range(nm)
        if lo is not None:
            continue          # '..._UVLO_1V18_1V23' kodiert die interne SCHWELLE des
                              # Bausteins, nicht die Spannung am Netz (Namensrichtlinie
                              # in docs/divider-check-und-netz-attribute.md).
        v = parse_voltage(nm).value
        if v is not None:
            put(nm, v, "netzname")
    for p in (proposals or ()):                           # Vorschlag gegen stärkere Aussage
        have = out.get(p.get("net"))
        if have and have["origin"] != p["origin"] and p.get("v") is not None \
                and have["v"] is not None and _differs(have["v"], float(p["v"])):
            findings.append(make_finding(
                CHECKER, "HINWEIS",
                f"Netz '{p['net']}': {have['v']:g} V ({origin_text(have['origin'])}), "
                f"das Bauteil spricht für {float(p['v']):g} V ({origin_text(p['origin'])}).",
                confidence="mittel", main_net=p["net"], nets=[p["net"]], tag="VORSCHLAG"))
    return out, findings


def pin_sources(instances, load_factsheet, factsheet_dir):
    """S3: `provides_rail:` der Factsheets -> {(refdes, pin_name): volt}.

    Ein Pin ERZEUGT ein Spannungsniveau (Regler-Ausgang, interner LDO/SMPS an VCAP).
    Anders als die drei übrigen Quellen steht das im Datenblatt, nicht im Schaltplan.

    `when_mode` gattert genauso wie in `power_topology`: hängt der Wert an einem
    Betriebsmodus (Voltage-Scaling einer MCU, Ausgangsoption eines Reglers) und ist
    dieser im project.cix nicht erklärt, gibt es KEINEN Startwert — lieber keine
    Aussage als eine geratene."""
    out = {}
    for ic, spec in (instances or {}).items():
        name = (spec or {}).get("factsheet")
        if not name:
            continue
        path = os.path.join(factsheet_dir, name)
        if not os.path.exists(path):
            continue
        try:
            fs = load_factsheet(path)
        except Exception:
            continue
        declared = {k: (v.get("choice") if isinstance(v, dict) else v)
                    for k, v in ((spec or {}).get("modes", {}) or {}).items()}
        for entry in (fs.get("provides_rail") or []):
            if not mode_matches(entry.get("when_mode"), declared, entry.get("unless_mode")):
                continue
            v = entry.get("v_nom")
            if v is not None and entry.get("pin"):
                out[(ic, str(entry["pin"]).upper())] = float(v)
    return out


# ------------------------------------------------------------------ Vorschläge (S5)
# Allgemeines Wissen über Pin-Namen (wie GND/VCC, nicht kundenspezifisch): Ein- und
# Ausgang eines Reglers bzw. Lastschalters, Port-Pins einer MCU und ihre IO-Versorgung.
_OUT_PINS = {"OUT", "VOUT", "VO"}
_IN_PINS = {"IN", "VIN", "VI"}
_GPIO = re.compile(r"^(P[A-Z]\d{1,2}|P\d{1,2}[._]\d{1,2}|GPIO_?\d{1,3}|IO\d{1,3})$")
_IO_SUPPLY = ("VDDIO", "IOVDD", "VDD", "DVDD", "VCC", "VIO")     # Vorrang absteigend
# Pin-Typen (Factsheet), die keine Versorgung treiben können.
_NO_DRIVE = {"I", "ICLK", "OCOL", "GND", "NC", "DNC", "PWR"}
# Gruppen der Bauteil-DB: Festspannungsregler bzw. Lastschalter.
REGULATOR_GROUPS = {"ldo", "dcdc_converter", "dcdc_module", "voltage_reference"}
LOAD_SWITCH_GROUPS = {"load_switch"}
BATTERY_GROUPS = {"battery"}


def _pins_by_ref(model):
    out = {}
    for (rd, pin), (net, pname) in pin_index(model).items():
        out.setdefault(rd, []).append((pin, (pname or "").upper(), net))
    return out


def _live(model):
    return {c["refdes"]: c for c in model.get("components") or [] if not c.get("dnp")}


def proposals(model, part_info=None, connectors=None, standards=None):
    """S5: geratene Startwerte -> [{net, v, lo, hi, origin}] (origin "vorschlag:<art>:…").

    Festspannungsregler  IC/Halbleiter mit Eingangs- und genau einem Ausgangsnetz
                         (Pin-Namen IN/VIN, OUT/VOUT); Spannung aus der Bauteil-DB
                         (`output_voltage_fixed` einer Regler-Gruppe), ohne DB-Eintrag
                         aus dem Spannungscode im Bauteilnamen. Kennt die DB das Bauteil
                         als etwas anderes, ist es kein Regler.
    Batterie             Stromversorgung (kind SUPPLY) mit zwei Netzen, eines Masse;
                         Nennspannung aus der Bauteil-DB (Gruppe battery,
                         `rated_voltage`), ohne DB-Eintrag aus dem Spannungscode im
                         Bauteilnamen. Kennt die DB das Bauteil als etwas anderes, ist es
                         keine Batterie.
    Standard-Stecker     `connectors:` mit `standard:` und `supply: input`: der
                         Versorgungs-Pin (`supply_out`, `voltage_v` in connectors.yaml).

    part_info(refdes) -> {category, params} | None (Bauteil-DB)."""
    part_info = part_info or (lambda _rd: None)
    table = model.get("potentials")
    comps, by_ref, out = _live(model), _pins_by_ref(model), []
    for rd, c in comps.items():
        kind, pins = c.get("kind"), by_ref.get(rd, [])
        if kind in ("IC", "SEMI"):
            outs = {n for _p, pn, n in pins if pn in _OUT_PINS and n
                    and not potentials.is_ground(n, table)}
            if len(outs) != 1 or not any(pn in _IN_PINS for _p, pn, _n in pins):
                continue
            info = part_info(rd)
            if info:
                v = (info.get("params") or {}).get("output_voltage_fixed")
                if info.get("category") not in REGULATOR_GROUPS or not v:
                    continue
                how = "Bauteil-DB"
            else:
                v, how = part_vcode(c.get("part")), "Spannungscode im Bauteilnamen"
            if v:
                out.append({"net": next(iter(outs)), "v": float(v),
                            "origin": f"vorschlag:regler:{rd}:{how}"})
        elif kind == "SUPPLY":
            nets = {n for _p, _pn, n in pins if n}
            sig = [n for n in nets if not potentials.is_ground(n, table)]
            if len(nets) != 2 or len(sig) != 1:
                continue
            info = part_info(rd)
            if info:
                v = (info.get("params") or {}).get("rated_voltage")
                if info.get("category") not in BATTERY_GROUPS or not v:
                    continue
                how = "Bauteil-DB"
            else:
                v, how = part_vcode(c.get("part")), "Spannungscode im Bauteilnamen"
            if v:
                out.append({"net": sig[0], "v": float(v),
                            "origin": f"vorschlag:batterie:{rd}:{how}"})
    known = (standards or {}).get("standards") or {}
    for x, cfg in (connectors or {}).items():
        cfg = cfg or {}
        std = known.get(cfg.get("standard"))
        if not std or cfg.get("supply") != "input":
            continue
        for pin, spec in (std.get("pins") or {}).items():
            if (spec or {}).get("role") != "supply_out" or spec.get("voltage_v") is None:
                continue
            nets = {n for rd, c in comps.items() if (c.get("refdes_base") or rd) == str(x)
                    for p, _pn, n in by_ref.get(rd, []) if p == str(pin) and n}
            if len(nets) == 1:
                out.append({"net": next(iter(nets)), "v": float(spec["voltage_v"]),
                            "origin": f"vorschlag:stecker:{x}.{spec.get('name') or pin}:"
                                      f"{std.get('label') or cfg['standard']}"})
    return out


def feeds(model, part_info=None, pin_type=None):
    """Geschaltete Versorgungen -> [(Quellnetz, Zielnetz, RefDes, Grund)].

    Lastschalter-IC   Bauteil-DB-Gruppe Lastschalter: Eingang (IN/VIN) -> Ausgang (OUT/VOUT).
    GPIO-Versorgung   eine Versorgung (Potential-Tabelle), an der genau ein Port-Pin einer
                      MCU hängt (PA0, P0.1, GPIO5, IO12; nicht Eingang laut Factsheet):
                      Quelle ist die IO-Versorgung des Bausteins (VDDIO vor VDD …), nur
                      wenn sie eindeutig ist.

    pin_type(refdes, pin_name) -> Pin-Typ (Factsheet) | None."""
    part_info = part_info or (lambda _rd: None)
    pin_type = pin_type or (lambda _rd, _pn: None)
    table = model.get("potentials")
    comps, by_ref, out = _live(model), _pins_by_ref(model), []
    drivers = {}                                          # Versorgung -> [(RefDes, Pin-Name)]
    for rd, c in comps.items():
        pins = by_ref.get(rd, [])
        if (part_info(rd) or {}).get("category") in LOAD_SWITCH_GROUPS:
            ins = {n for _p, pn, n in pins if pn in _IN_PINS and n}
            outs = {n for _p, pn, n in pins if pn in _OUT_PINS and n}
            if len(ins) == 1 and len(outs) == 1 and ins != outs:
                out.append((next(iter(ins)), next(iter(outs)), rd, f"lastschalter:{rd}"))
            continue
        if c.get("kind") != "IC":
            continue
        for _p, pn, n in pins:
            if n and _GPIO.match(pn) and potentials.is_supply(n, table) \
                    and pin_type(rd, pn) not in _NO_DRIVE:
                drivers.setdefault(n, []).append((rd, pn))
    for net, ds in sorted(drivers.items()):
        if len(ds) != 1:
            continue
        rd, pn = ds[0]
        pins = by_ref.get(rd, [])
        for name in _IO_SUPPLY:
            src = {n for _p, p, n in pins if p == name and n}
            if src:
                if len(src) == 1 and src != {net}:
                    out.append((next(iter(src)), net, rd, f"gpio:{rd}.{pn}"))
                break
    return out


def _vtxt(s):
    """Wert eines Startwerts für Meldungen: '3.3 V' bzw. '2.1…3.3 V' (nur Bereich)."""
    if s.get("v") is not None:
        return f"{s['v']:g} V"
    return f"{s['lo']:g}…{s['hi']:g} V"


# Herkunft einer Spannungsaussage in Klartext. Die Kürzel stehen im Modell (`origin`),
# gelesen werden soll es von Menschen (Eigenschaften, Herkunft in Rechnungen).
_ORIGIN_TEXT = {"deklariert": "im Projekt erklärt", "netzname": "aus dem Netznamen"}


def origin_text(origin):
    o = origin or ""
    head, _, rest = o.partition(":")
    if head in _ORIGIN_TEXT:
        return _ORIGIN_TEXT[head]
    if head == "propagiert":
        return "über " + rest.replace(">", " → ")
    if head == "fb_teiler":
        return f"gerechnet am Regler {rest}"
    if head == "factsheet":
        return f"Datenblatt {rest}"
    if head == "domäne":
        return f"Domäne {rest}"
    if head == "vorschlag":
        art, _, rest = rest.partition(":")
        who, _, how = rest.partition(":")
        what = _PROPOSAL_TEXT.get(art, art)
        return f"{what} {who}" + (f" ({how})" if how else "")
    return o or "?"


_PROPOSAL_TEXT = {"regler": "Festspannungsregler", "batterie": "Batterie",
                  "stecker": "Standard-Stecker"}


def proposed(attr):
    """Ist der Wert nur vorgeschlagen (geraten, weder erklärt noch gerechnet)?"""
    return (attr or {}).get("confirmed") is False


def capped(level, unconfirmed):
    """Urteil auf einem nur vorgeschlagenen Wert: höchstens HINWEIS (OK bleibt OK, die
    Herkunft nennt „nicht bestätigt“)."""
    return "HINWEIS" if unconfirmed and level in ("FEHLER", "WARNUNG") else level


def source_text(net, attr, bound=None):
    """Herkunft eines Werts der Spannungsebene für Rechnungen: 'Vin · Spannungsebene
    (im Projekt erklärt)'; bound = 'min'/'max' nennt bei einem Bereich aus der Toleranz
    die Toleranz mit."""
    return f"{net} · Spannungsebene ({how_text(attr, bound)})"


def how_text(attr, bound=None):
    """Herkunft eines Werts der Spannungsebene in Klartext, ein Vorschlag mit „nicht
    bestätigt“; bound wie bei source_text."""
    how = origin_text(attr.get("origin"))
    if bound and attr.get("range") == "toleranz":
        sign = "−" if bound == "min" else "+"
        how += f", Nennwert {sign} {attr.get('tol', 0) * 100:g} % (power.v_tol_default)"
    if proposed(attr):
        own = str(attr.get("origin") or "").startswith("vorschlag:")
        how = f"Vorschlag: {how}, nicht bestätigt" if own else f"{how}, vorgeschlagen, nicht bestätigt"
    return how


def build(model, rail_voltages=None, detections=None, pin_sources=None, conv=None, tol=None,
          proposals=None, feeds=None):
    """Funktionale Spannungsebene -> ({netz: {v_nom, v_min, v_max, range, origin, intent,
    confirmed}}, findings). tol = power.v_tol_default: Bereich der Netze ohne erklärten
    Bereich (Nennwert ± tol); ohne tol bleibt der Bereich dort offen (v_min/v_max None).
    proposals: geratene Startwerte (`proposals()`); feeds: [(Quellnetz, Zielnetz, RefDes,
    Grund)] geschaltete Versorgungen, nur in dieser Richtung (`feeds()`)."""
    seed_map, findings = seeds(model, rail_voltages, pin_sources, proposals)
    adj = _adjacency(model, conv)
    for src, dst, rd, why in feeds or ():
        # `propagate` zieht vom Nachbarn: das Ziel liest die Quelle; der Rückweg löst nur
        # das Neu-Einreihen des Ziels aus und lässt nichts durch.
        adj.setdefault(dst, []).append((src, (rd, f"{_FEED}{why}")))
        adj.setdefault(src, []).append((dst, (rd, _BACK)))
    nets = [n.get("name") for n in model.get("nets", []) if n.get("name")]

    def seed(nm):
        s = seed_map.get(nm)
        return dict(s, rank=_rank(s["origin"]), src=nm, hops=(),
                    intent=_rank(s["origin"]) >= _INTENT_RANK,
                    confirmed=_rank(s["origin"]) != _RANK["vorschlag"]) if s else None

    def better(new, old):
        if new is None:
            return False
        if old is None:
            return True
        if new["rank"] != old["rank"]:
            return new["rank"] > old["rank"]
        # Gleicher Rang: kürzerer Weg gewinnt, damit das Ergebnis reihenfolgeunabhängig
        # (und damit reproduzierbar) ist.
        return len(new["hops"]) < len(old["hops"])

    def transfer(v, edge, frm, to):
        if v is None:
            return None
        rd, why = edge
        if rd in v["hops"] or why == _BACK:               # kein Rundlauf, keine Gegenrichtung
            return None
        fed = why.startswith(_FEED)                       # geschaltet: nur ein Vorschlag
        return {"v": v["v"], "lo": v["lo"], "hi": v["hi"], "origin": "propagiert",
                "rank": _RANK["propagiert"], "src": v["src"], "hops": v["hops"] + (rd,),
                "intent": v["intent"] and not fed, "confirmed": v["confirmed"] and not fed}

    V = propagate(nets, adj, seed, better, transfer=transfer)
    # Der gerechnete Regler-Ausgang füllt nur Lücken: erreicht ein Netz schon ein anderes
    # Indiz (eigener Startwert oder weitergereicht, z.B. über eine Steckbrücke von der
    # benannten Schiene), bleibt es dabei.
    gaps = [d for d in detections or () if d.get("type") == "A" and d.get("vout") is not None
            and d.get("top") and V.get(d["top"]) is None]
    if gaps:
        for d in gaps:
            seed_map.setdefault(d["top"], {"v": float(d["vout"]), "lo": None, "hi": None,
                                           "origin": f"fb_teiler:{d.get('ic')}"})
        V = propagate(nets, adj, seed, better, transfer=transfer)

    def rnd(x):
        return None if x is None else round(x, 6)

    out = {}
    for nm, v in V.items():
        if v is None:
            continue
        origin = v["origin"]
        if origin == "propagiert":
            origin = f"propagiert:{v['src']}>{'>'.join(v['hops'])}"
        a = {"v_nom": rnd(v["v"]), "v_min": rnd(v["lo"]), "v_max": rnd(v["hi"]),
             "origin": origin, "intent": v["intent"], "confirmed": v["confirmed"]}
        if v["lo"] is not None or v["hi"] is not None:
            a["range"] = "deklariert"
            if tol is not None and v["v"] is not None:     # nur eine Grenze erklärt
                a["v_min"] = a["v_min"] if a["v_min"] is not None else rnd(v["v"] * (1 - tol))
                a["v_max"] = a["v_max"] if a["v_max"] is not None else rnd(v["v"] * (1 + tol))
        elif tol is not None:
            a.update(v_min=rnd(v["v"] * (1 - tol)), v_max=rnd(v["v"] * (1 + tol)),
                     range="toleranz", tol=float(tol))
        out[nm] = a

    findings += _conflicts(adj, out)
    if EMIT_LEVELS:
        for nm in sorted(out):
            a = out[nm]
            findings.append(make_finding(
                CHECKER, "INFO", f"Netz '{nm}': {level_text(a)} ({a['origin']}).",
                confidence=confidence(a["origin"]), main_net=nm, nets=[nm], tag="PEGEL"))
    return out, findings


def level_text(a):
    """Spannungsebene eines Netzes für Menschen: '3,3 V' bzw. '2,1…3,3 V' (nur Bereich)."""
    def v(x):
        return f"{x:g}".replace(".", ",")
    if a.get("v_nom") is not None:
        return f"{v(a['v_nom'])} V"
    return f"{v(a['v_min'])}…{v(a['v_max'])} V"


def _conflicts(adj, levels):
    """Zwei verschiedene Niveaus an einem Bauteil, das das Niveau erhalten müsste."""
    out, seen = [], set()
    for a, nb in adj.items():
        for b, (rd, why) in nb:
            if why.startswith(_FEED) or why == _BACK:
                continue                                  # geschaltet: kein Niveau-Versprechen
            key = (rd, min(a, b), max(a, b))
            if key in seen:
                continue
            seen.add(key)
            va, vb = levels.get(a), levels.get(b)
            if not va or not vb or va["v_nom"] is None or vb["v_nom"] is None:
                continue
            if abs(va["v_nom"] - vb["v_nom"]) <= CONFLICT_TOL * max(
                    abs(va["v_nom"]), abs(vb["v_nom"]), 1e-9):
                continue
            # Ein propagierter Wert hat den Konflikt nur geerbt — melden gehört an die
            # Stelle, an der zwei EIGENE Aussagen aufeinandertreffen.
            if va["origin"].startswith("propagiert") and vb["origin"].startswith("propagiert"):
                continue
            out.append(make_finding(
                CHECKER, "WARNUNG",
                f"{rd} ({why}) verbindet '{a}' = {va['v_nom']:g} V ({va['origin']}) mit "
                f"'{b}' = {vb['v_nom']:g} V ({vb['origin']}) — ein niveauerhaltendes "
                f"Bauteil, also müssten beide Seiten dieselbe Spannung führen.",
                confidence="hoch", main_ref=rd, main_net=a, refs=[rd], nets=[a, b],
                tag="KONFLIKT"))
    return out


def check_against_ex(functional, ex, tol=CONFLICT_TOL):
    """Querprüfung der beiden Ebenen: liegt die SOLLspannung eines Netzes über seiner
    Ex-GRENZE (Ulim, Worst Case im Fehlerfall)?

    Das darf nicht sein. Ulim ist die höchste Spannung, die im FEHLERFALL auftreten kann —
    liegt schon der NORMALBETRIEB darüber, stimmt eines von beiden nicht: entweder leitet
    die begrenzende Z-/TVS-Klemme bereits im Sollzustand (zu niedrig gewählt), oder das
    Ex-Modell ordnet die Klemme dem falschen Netz zu bzw. der Sollwert ist falsch
    erklärt. Beides sieht man sonst erst am Prüfstand."""
    out = []
    for nm, f in sorted((functional or {}).items()):
        e = (ex or {}).get(nm)
        # Umschaltbare Schiene ohne Nennwert: ihr oberes Ende zählt.
        v = f.get("v_nom") if f.get("v_nom") is not None else f.get("v_max")
        if not e or e.get("ulim") is None or v is None:
            continue
        v, u = float(v), float(e["ulim"])
        if v > u * (1.0 + tol):
            out.append(make_finding(
                CHECKER, "WARNUNG",
                f"Netz '{nm}': Sollspannung {v:g} V ({f.get('origin')}) liegt ÜBER der "
                f"Ex-Grenze Ulim = {u:g} V ({e.get('origin')}). Im Normalbetrieb darf "
                f"nicht mehr anliegen als im Fehlerfall — entweder leitet die begrenzende "
                f"Klemme schon im Sollzustand, oder Ex-Modell bzw. Sollwert stimmen nicht.",
                confidence=confidence(f.get("origin")), main_net=nm, nets=[nm],
                tag="FUNC>EX"))
    return out


# ------------------------------------------------------------------ CLI
