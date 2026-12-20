"""
pin_range_check.py - Liegt die anliegende Spannung im zulässigen Bereich des Pins?

Rolle „Analog": ein Eingang hat laut Datenblatt ein Arbeitsfenster (ADC-/Monitor-/
Komparator-/Referenzeingang). Wird es verlassen, ist das oft KEIN sichtbarer Defekt,
sondern eine stille Fehlfunktion — der Kanal misst einfach nicht mehr das, was er
messen soll. Genau deshalb gehört es geprüft.

ARBEITSTEILUNG (bewusst so geschnitten):
  `voltage_divider_check` RECHNET  — er erkennt Teiler und liefert je Erkennung
      {ic, mid, vin, vmid}; er kennt keine Factsheets.
  `pin_range_check`       BEWERTET — er kennt das Factsheet der Instanz und damit
      das erlaubte Fenster; er rechnet nichts neu.

Datengetrieben aus dem Factsheet-Abschnitt `pin_voltage_ranges:` (Signal-Pins) und aus
`power_topology.supply_ranges` (Betriebsbereich der Versorgungs-Pins), beide im Format:
  - pins        : Pin-Namen des Symbols, Glob erlaubt (z.B. ["MON*", "AIN[0-9]"])
  - min_v/max_v : Grenzen des Arbeitsfensters in Volt
  - criticality : FIX/RANGE/FLEXIBEL -> FEHLER/WARNUNG/HINWEIS
  - justification/sources : Begründung + Datenblattstelle

WOHER die anliegende Spannung kommt (in dieser Reihenfolge):
  1. Spannungsebene (`netlevels`): das Netz trägt einen Sollwert — auch, wenn er erst
     über einen Schalter/Ferrit dorthin propagiert ist und das Netz anders heißt.
  2. Teiler-Mittelabgriff: aus der Ebene der oberen Schiene mal Teilerverhältnis.
  3. Teiler-Mittelabgriff mit dem vom Teiler-Checker vorgerechneten `vmid`.
  4. sonst: SCHWEIGEN. Kein Rateschluss, keine Meldung.
"""
import fnmatch

from checklib import SEV, pin_index, fmt_ohm
from findings import make_finding, OK
from netname_volt import parse_voltage, format_v
import netlevels
import voltage_divider_check

CHECKER = "pin_range_check"


def _entries(fs):
    """Fenster der Signal-Pins (`pin_voltage_ranges`) und Betriebsbereiche der Versorgung
    (`power_topology.supply_ranges`) — dasselbe Format, dieselbe Prüfung."""
    return list(fs.get("pin_voltage_ranges") or []) + list(
        (fs.get("power_topology") or {}).get("supply_ranges") or [])


def _ranges_for(fs, pin_name):
    """Alle Fenster-Einträge, deren Glob auf diesen Pin passt."""
    pu = (pin_name or "").upper()
    for entry in _entries(fs):
        pats = entry.get("pins") or []
        if any(fnmatch.fnmatch(pu, str(p).upper()) for p in pats):
            yield entry


def _div_text(d, vtop):
    rt, rb = d.get("rtop"), d.get("rbot")
    if not (rt and rb):
        return "Teiler"
    return (f"Teiler {fmt_ohm(rt)}/"
            f"{fmt_ohm(rb)} an '{d.get('top')}'={format_v(vtop)}")


def voltage_at(pin_net, detections, ic, levels=None):
    """(Spannung, Herkunftstext, nur vorgeschlagen) für ein Netz. „Nur vorgeschlagen“:
    die Spannung (bzw. die obere Schiene eines Teilers) ist geraten und nicht bestätigt —
    ein Urteil darauf ist höchstens HINWEIS (`netlevels.capped`).

    Reihenfolge nach Aussagekraft:
      1. Der Pin hängt DIREKT an einem Netz mit bekannter Spannungsebene (netlevels) —
         das deckt auch Schienen ab, die erst über einen Schalter/Ferrit dorthin
         propagiert sind und deshalb anders heißen.
      2. Teiler-Mittelabgriff, dessen Spannung der Teiler-Checker schon gerechnet hat.
      3. Teiler-Mittelabgriff, dessen obere Schiene ERST durch die Spannungsebene
         bekannt wurde — dann hier nachrechnen (Verhältnis liegt in der Detection).
      4. Netzname (Rückfall für den Standalone-Aufruf ohne Ebene).
    """
    levels = levels or {}
    a = levels.get(pin_net)
    if a and a.get("v_nom") is not None:
        return float(a["v_nom"]), f"Spannungsebene ({netlevels.how_text(a)})", \
            netlevels.proposed(a)

    for d in detections or ():
        if d.get("ic") != ic or d.get("mid") != pin_net:
            continue
        # Die Spannungsebene der oberen Schiene geht VOR dem vorgerechneten vmid: sie
        # trägt den Design-Intent auch dort, wo die Schiene hinter einem Schalter/
        # Ferrit anders heißt und der Teiler-Checker deshalb keine Spannung kannte.
        # Wo beide etwas wissen, stimmen sie überein (beide nehmen den Intent).
        top = levels.get(d.get("top"))
        if top and top.get("v_nom") is not None and d.get("ratio") is not None:
            vtop = float(top["v_nom"])
            return vtop * float(d["ratio"]), (
                f"{_div_text(d, vtop)} [{netlevels.how_text(top)}]"), netlevels.proposed(top)
        if d.get("vmid") is not None:
            return float(d["vmid"]), _div_text(d, d.get("vin")), False

    v = parse_voltage(pin_net)
    if v is not None and v.value is not None:
        return float(v.value), f"Netzname '{pin_net}'", False
    return None, None, False


def check(fs, l1, ic, detections=None, levels=None):
    """`pin_voltage_ranges` und `power_topology.supply_ranges` einer IC-Instanz gegen die
    anliegende Spannung prüfen."""
    out = []
    if not _entries(fs):
        return out
    if detections is None:                       # Standalone: selbst rechnen lassen
        detections = voltage_divider_check.check(l1).get("detections", [])

    pins = {pn.upper(): (pin, net) for (rd, pin), (net, pn) in pin_index(l1).items()
            if rd == ic and pn}                  # Pin-Name (groß) -> (Pin-Nummer, Netz)
    for pin_name, (ball, pin_net) in sorted(pins.items()):
        for entry in _ranges_for(fs, pin_name):
            lo, hi = entry.get("min_v"), entry.get("max_v")
            v, src, guess = voltage_at(pin_net, detections, ic, levels)
            if v is None:                        # keine bekannte Spannung -> schweigen
                continue
            sev = netlevels.capped(SEV.get(entry.get("criticality"), "WARNUNG"), guess)
            span = f"{format_v(lo)}…{format_v(hi)}"
            base = (f"{ic}.{pin_name} an '{pin_net}': {format_v(v)} ({src})")
            f = lambda level, msg: out.append(make_finding(          # noqa: E731
                CHECKER, level, msg, confidence="hoch", main_ref=ic,
                main_pin=({"refdes": ic, "pin": ball} if ball else None),
                main_net=pin_net, refs=[ic], nets=[pin_net], tag=pin_name,
                justification=entry.get("justification"), sources=entry.get("sources")))
            if lo is not None and v < lo:
                f(sev, f"{base} liegt UNTER dem zulässigen Bereich {span}.")
            elif hi is not None and v > hi:
                f(sev, f"{base} liegt ÜBER dem zulässigen Bereich {span}.")
            else:
                f(OK, f"{base} — im zulässigen Bereich {span}.")
    return out


# ------------------------------------------------------------------ CLI
