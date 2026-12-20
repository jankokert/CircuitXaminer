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
  fb_teiler:R     Regler-Ausgang, aus Vref + Teiler GERECHNET    Istwert — NUR als Lücken-
                                                                 füller, wenn kein Intent
                                                                 bekannt ist
  propagiert:…    über niveauerhaltende Bauteile weitergereicht

`netzname` und `factsheet` sind GLEICHRANGIG: sagt der Name 3V3 und das Datenblatt
1,2 V für denselben Pin, ist das ein Widerspruch zweier Absichten — ein Befund, keine
Rangfrage.

KONFLIKTE sind ein BEFUND, keine Vorrangfrage: hängen zwei Netze mit verschiedenen
Werten an einem Bauteil, das das Niveau erhalten müsste, stimmt etwas nicht — genau
danach sucht man. Der Vorrang regelt nur, welcher Wert weiterpropagiert wird.
"""
import os

from checklib import propagate, mode_matches, pin_index, pins_named, level_preserving
from findings import make_finding
from netname_volt import parse_voltage, parse_range

CHECKER = "netlevels"
EMIT_LEVELS = False              # jedes abgeleitete Netz als INFO ausgeben (Default aus)
CONFLICT_TOL = 0.01              # relative Abweichung, ab der zwei Werte als Konflikt gelten

# Vorrang der Startwerte: Intent vor Istwert (s. Modul-Doc). Propagiertes steht UNTER
# jedem eigenen Startwert: ein Netz mit eigener Aussage wird nie von einem Nachbarn
# überschrieben — die Abweichung wird stattdessen gemeldet.
_RANK = {"deklariert": 5, "netzname": 4, "factsheet": 4, "fb_teiler": 2, "propagiert": 1}
# Konfidenz folgt der Herkunft. Der Netzname ist Intent, aber nur per Konvention
# gelesen — daher "mittel"; der gerechnete Regler-Ausgang ist zuverlässig gerechnet,
# aber eben ein Istwert und kein Intent — ebenfalls "mittel".
_CONF = {5: "hoch", 4: "mittel", 2: "mittel", 1: None}   # 1 = erbt vom Startwert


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
                why = level_preserving(c, na, nb, conv, len(plist))
                if not why:
                    continue
                key = (rd, min(neta, netb), max(neta, netb))
                if key in seen:
                    continue
                seen.add(key)
                adj.setdefault(neta, []).append((netb, (rd, why)))
                adj.setdefault(netb, []).append((neta, (rd, why)))
    return adj


def seeds(model, rail_voltages=None, detections=None, pin_sources=None):
    """Startwerte je Netz -> ({netz: {v, origin}}, findings für Doppelbelegungen)."""
    out, findings = {}, []

    def put(net, v, origin):
        if not net or v is None:
            return
        old = out.get(net)
        if old is None or _rank(origin) > _rank(old["origin"]):
            out[net] = {"v": float(v), "origin": origin}
        elif _rank(origin) == _rank(old["origin"]) and abs(old["v"] - float(v)) > CONFLICT_TOL * max(
                abs(old["v"]), abs(float(v)), 1e-9):
            findings.append(make_finding(
                CHECKER, "WARNUNG",
                f"Netz '{net}': zwei gleichrangige Angaben widersprechen sich — "
                f"{old['v']:g} V ({old['origin']}) gegen {float(v):g} V ({origin}).",
                confidence="hoch", main_net=net, nets=[net], tag="KONFLIKT"))

    for net, v in (rail_voltages or {}).items():          # S2, stärkster Startwert
        put(net, v, "deklariert")
    for (rd, pin), v in (pin_sources or {}).items():      # S3
        hit = pins_named(model, rd, pin)
        put(hit[0][0] if hit else None, v, f"factsheet:{rd}.{pin}")
    for d in (detections or ()):                          # S4
        if d.get("type") == "A" and d.get("vout") is not None:
            put(d.get("top"), d["vout"], f"fb_teiler:{d.get('ic')}")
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


def build(model, rail_voltages=None, detections=None, pin_sources=None, conv=None):
    """Funktionale Spannungsebene -> ({netz: {v_nom, origin}}, findings)."""
    seed_map, findings = seeds(model, rail_voltages, detections, pin_sources)
    adj = _adjacency(model, conv)
    nets = [n.get("name") for n in model.get("nets", []) if n.get("name")]

    def seed(nm):
        s = seed_map.get(nm)
        return dict(s, rank=_rank(s["origin"]), src=nm, hops=()) if s else None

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
        rd, _why = edge
        if rd in v["hops"]:                               # kein Rundlauf
            return None
        return {"v": v["v"], "origin": "propagiert", "rank": _RANK["propagiert"],
                "src": v["src"], "hops": v["hops"] + (rd,)}

    V = propagate(nets, adj, seed, better, transfer=transfer)

    out = {}
    for nm, v in V.items():
        if v is None:
            continue
        origin = v["origin"]
        if origin == "propagiert":
            origin = f"propagiert:{v['src']}>{'>'.join(v['hops'])}"
        out[nm] = {"v_nom": round(v["v"], 6), "origin": origin}

    findings += _conflicts(adj, out)
    if EMIT_LEVELS:
        for nm in sorted(out):
            a = out[nm]
            findings.append(make_finding(
                CHECKER, "INFO", f"Netz '{nm}': {a['v_nom']:g} V ({a['origin']}).",
                confidence=confidence(a["origin"]), main_net=nm, nets=[nm], tag="PEGEL"))
    return out, findings


def _conflicts(adj, levels):
    """Zwei verschiedene Niveaus an einem Bauteil, das das Niveau erhalten müsste."""
    out, seen = [], set()
    for a, nb in adj.items():
        for b, (rd, why) in nb:
            key = (rd, min(a, b), max(a, b))
            if key in seen:
                continue
            seen.add(key)
            va, vb = levels.get(a), levels.get(b)
            if not va or not vb:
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
        if not e or e.get("ulim") is None or f.get("v_nom") is None:
            continue
        v, u = float(f["v_nom"]), float(e["ulim"])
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
