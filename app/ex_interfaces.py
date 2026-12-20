"""
ex_interfaces.py - Ableitungen für die Interface-Konfiguration (Ex=con als Basis).

Interfaces gruppieren die Ex=con-Grenzklemmen (Testpunkte/Stecker) und ggf. Bauteile
zu externen Schnittstellen (APL, Sensoren, Display …). Die zugehörigen NETZE und der
GND-Bezug werden AUS dem ExBD-Modell abgeleitet (nicht in project.cix gespeichert) —
Quelle der Wahrheit sind die Mitglieder + der Schaltplan.
"""
from refsort import refdes_key                    # natürliche RefDes-Ordnung
from potentials import is_ground as _is_gnd      # EINE Masse-Erkennung (Potential-Tabelle)
from inspector_model import Field, Sheet, Subject, Target, group, groups, ro


# Entity-Parameter nach IEC 60079-11:2023 / IEC 60079-25, wie sie AN EINER KLEMME gelten:
#   Ui/Ii/Pi/Ci/Li  = was das Gerät an dieser Klemme verträgt (Eingangsgrenzwerte)
#   Uo/Io/Po/Co/Lo  = was es dort abgeben kann bzw. extern zulässt (Ausgangsgrenzwerte)
# Ein Interface kann BEIDE Sätze tragen: funktional ist es meist Ein- ODER Ausgang, aus
# Ex-Sicht sind an derselben Klemme aber sowohl ein Ui (von außen anliegend) als auch ein
# Uo (nach außen wirkend) zu betrachten. Nicht verwechseln mit Ulim/Ilim/… — das sind die
# Grenzwerte INNERHALB einer Domäne, nicht an der Klemme.
ENTITY_IN = (("Ui", "V"), ("Ii", "A"), ("Pi", "mW"), ("Ci", "nF"), ("Li", "µH"))
ENTITY_OUT = (("Uo", "V"), ("Io", "A"), ("Po", "mW"), ("Co", "nF"), ("Lo", "µH"))
ENTITY_KEYS = tuple(k for k, _ in ENTITY_IN + ENTITY_OUT)

DIRECTIONS = ("input", "output", "input+output")


def _num(v):
    """'17,5' -> 17.5. Von Hand eingetragene Werte stehen oft mit deutschem Komma in der
    Projektdatei und sind dann YAML-Strings; als Zahl gespeichert rechnet später jeder
    damit. Nicht deutbare Werte bleiben unverändert (statt still zu verschwinden)."""
    if isinstance(v, str):
        try:
            return float(v.strip().replace(",", "."))
        except ValueError:
            return v
    return v


def entity(iface):
    """Entity-Parameter eines Interfaces als {Ui: …, Uo: …}."""
    iface = iface or {}
    return {k: _num(iface.get(k)) for k in ENTITY_KEYS if iface.get(k) is not None}


def is_source(iface):
    """Speist dieses Interface Energie ein? 'input' und 'input+output' tun das."""
    return "input" in str((iface or {}).get("direction") or "").lower()


def con_terminals(model):
    """RefDes aller Ex=con-Grenzklemmen (Stecker X + Testpunkte TP), stabil, dedupliziert."""
    sg = (model or {}).get("ex_subgraph") or {}
    out = list((sg.get("roles") or {}).get("con") or [])
    out += [t.get("refdes") for t in (sg.get("ex_testpoints") or [])
            if t.get("ex") == "con" and t.get("refdes")]
    seen, res = set(), []
    for r in out:
        if r and r not in seen:
            seen.add(r)
            res.append(r)
    return res


def _natkey(rd):
    """Sortierschlüssel für RefDes: X2 vor X10 — die zentrale Ordnung aus refsort."""
    return refdes_key(rd)


def member_candidates(model):
    """Zuweisbare Mitglieder: JEDES Bauteil des Entwurfs — nicht nur die Ex-markierten.

    Ein Interface muss sich auch dann definieren lassen, wenn im CAD (noch) kein
    `Ex=con` am Stecker steht: der Schaltplan gehört oft jemand anderem und ist
    kurzfristig nicht zu ändern. Die Zuordnung hier ist die Aussage des Anwenders —
    das Attribut im CAD ist die zweite, unabhängige Quelle (eine Ex-Prüfung kann
    beide gegeneinander halten).

    Die REIHENFOLGE hilft beim Finden: erklärte Grenzklemmen (Ex=con), dann Stecker,
    dann die übrigen Ex-Bauteile (ja/docu — z.B. eine externe Vergleichsstelle), dann
    alles Weitere. Hervorgehoben werden die ersten beiden Gruppen, siehe
    `highlighted_members`.
    """
    sg = (model or {}).get("ex_subgraph") or {}
    roles = sg.get("roles") or {}
    comps = (model or {}).get("components") or []
    groups = (con_terminals(model),
              sorted(_connectors(model), key=_natkey),
              [r for role in ("ja", "docu") for r in (roles.get(role) or [])],
              sorted([c.get("refdes") for c in comps]
                     + [t.get("refdes") for t in (sg.get("ex_testpoints") or [])],
                     key=_natkey))
    out, seen = [], set()
    for grp in groups:
        for rd in grp:
            if rd and rd not in seen:
                seen.add(rd)
                out.append(rd)
    return out


def _connectors(model):
    """RefDes aller Steckverbinder (Bauteilart CONN aus dem Import)."""
    return {c.get("refdes") for c in ((model or {}).get("components") or [])
            if str(c.get("kind") or "").upper() == "CONN" and c.get("refdes")}


def highlighted_members(model):
    """RefDes, die im Picker hervorgehoben werden: erklärte Grenzklemmen (Ex=con) und
    Steckverbinder. An denen hängt ein Interface fast immer — bei mehreren hundert
    Bauteilen in der Liste ist das der Unterschied zwischen Finden und Suchen."""
    return set(con_terminals(model)) | _connectors(model)


def refdes_nets(model):
    """{refdes: sorted[net]} aus den Netz-Knoten + con-Testpunkten des Modells."""
    m = {}
    for net in (model or {}).get("nets") or []:
        nm = net.get("name")
        if not nm:
            continue
        for nd in net.get("nodes") or []:
            rd = nd.get("refdes")
            if rd:
                m.setdefault(rd, set()).add(nm)
    for t in ((model or {}).get("ex_subgraph") or {}).get("ex_testpoints") or []:
        rd, nm = t.get("refdes"), t.get("net")
        if rd and nm:
            m.setdefault(rd, set()).add(nm)
    return {k: sorted(v) for k, v in m.items()}


def reference(iface):
    """Deklariertes Bezugspotenzial eines Interfaces (Netzname) oder None."""
    return (iface or {}).get("reference") or None


def reference_candidates(model, members):
    """PLAUSIBLE Bezugspotenziale für das Dropdown — nicht die ganze Netzliste.
    Das sind die Netze des Interfaces selbst (bei einem Zweidraht-Loop also die beiden
    Adern) plus die Massenetze des Entwurfs. Mehr kommt als Bezug einer Klemme nicht
    in Frage, und mit typisch drei bis sechs Einträgen bleibt die Liste bedienbar."""
    rn = refdes_nets(model)
    own = sorted({n for rd in (members or []) for n in rn.get(rd, [])})
    gnds = sorted({n["name"] for n in (model or {}).get("nets") or []
                   if n.get("name") and _is_gnd(n["name"])})
    out = list(own)
    out += [g for g in gnds if g not in out]
    return out


def derive(model, members, ref=None, fallback=None):
    """Abgeleitete Felder eines Interfaces: {nets, gnd_ref, reference, ref_present}.

    `ref_present` = LIEGT DAS BEZUGSPOTENZIAL AN DER KLEMME AN? Das ist die Frage, die
    für die Ex-Rechnung zählt: liegt es an, endet die Stromschleife an einem Pin des Interfaces
    und die Widerstände nach außen lassen sich schlicht parallel rechnen. Liegt es NICHT
    an, muss die komplette Schleife gerechnet werden.

    `ref` = deklariert (project.cix), `fallback` = abgeleitet (Bezug der Domäne, in der
    die Klemme liegt). Deklariert schlägt abgeleitet; `declared` sagt, was davon gilt."""
    rn = refdes_nets(model)
    nets = sorted({n for rd in (members or []) for n in rn.get(rd, [])})
    eff = ref or fallback                              # deklariert schlägt abgeleitet
    return {"nets": nets, "gnd_ref": any(_is_gnd(n) for n in nets),
            "reference": eff, "declared": bool(ref), "detected": fallback,
            "ref_present": (eff in nets) if eff else False}


def assigned(interfaces):
    """Alle bereits einem Interface zugewiesenen RefDes (Menge)."""
    return {r for iface in (interfaces or []) for r in (iface.get("members") or [])}


def available(model, interfaces):
    """Zuweisbare Pins/Bauteile, die NOCH KEINEM Interface zugeordnet sind (Picker)."""
    a = assigned(interfaces)
    return [r for r in member_candidates(model) if r not in a]


# ------------------------------------------------------------------ Eigenschaften
# Ablage der Interface-Zeilen: der Fenster-Teil (window_ex) schreibt `path` =
# (Interface-Name, Feld) in `intrinsic_safety.interfaces` der Projektdatei.
STORE = "interfaces"


def interfaces_sheet(names):
    """Sheet „Interfaces“ (Klick auf den Ast): Übersicht + „Neues Interface“."""
    return Sheet(Subject("interfaces"), "Interfaces", groups=groups(group(
        "iface.list", "Definierte Interfaces" if names else "Noch keine Interfaces",
        [ro("·", nm) for nm in names]
        + [Field("+ Neues Interface", kind="button", action="iface.new")])))


def interface_sheet(iface, candidates, derived, ref_options=(), highlight=()):
    """Sheet EINES Interfaces: Name, Richtung, Pins (+/−), Entity-Parameter, Bezug.

    Die Entity-Parameter Ui/Ii/Pi/Ci/Li und Uo/Io/Po/Co/Lo gelten AN DER KLEMME; beide
    Sätze können an derselben Klemme nebeneinander stehen (die Richtung sagt nur, wohin
    die Energie funktional fließt). Reihenfolge des Bezugs: erst die Netze der Klemme
    (woraus sich alles ableitet), dann die Referenz zum Einstellen, dann die Folgefrage."""
    name = iface.get("name") or ""
    members = iface.get("members") or []
    ent = entity(iface)

    def t(fld):
        return Target(STORE, (name, fld))

    def entity_fields(keys):
        return [Field(k, ent.get(k), kind="float", unit=unit, target=t(k)) for k, unit in keys]

    return Sheet(Subject("interface", name), f"Interface · {name or '(neu)'}", groups=groups(
        group("iface", "Interface", [
            Field("Name", name, kind="text", target=t("name")),
            Field("Richtung", iface.get("direction"), kind="enum", options=DIRECTIONS,
                  tip="input speist die Fehlerspannung ein (auch input+output); an reinen "
                      "Output-Klemmen folgt sie aus der Propagation.",
                  target=t("direction"))]),
        group("iface.pins", "Pins",
              [Field(rd, rd, kind="item", action="iface.member_remove", arg=rd,
                     tip="Pin entfernen") for rd in members]
              + [Field("+ Pin hinzufügen …", kind="pick", action="iface.member_add",
                       options=tuple(c for c in (candidates or []) if c not in members),
                       marked=frozenset(highlight or ()))]),
        group("iface.entity_in", "Entity-Parameter — Eingang (was von außen anliegen darf)",
              entity_fields(ENTITY_IN)),
        group("iface.entity_out", "Entity-Parameter — Ausgang (was nach außen wirkt)",
              entity_fields(ENTITY_OUT)),
        # Das Label bleibt neutral; markiert wird der ERKANNTE Eintrag IN der Liste,
        # damit man sieht, was das Programm selbst ermittelt hat. Für die Ex-Rechnung zählt, ob
        # das Bezugspotenzial an DIESER Klemme anliegt: dann endet die Stromschleife an
        # einem Pin des Interfaces, sonst muss die ganze Schleife gerechnet werden.
        group("iface.reference", "Bezugspotenzial", [
            Field("Netze", ", ".join(derived.get("nets") or []) or "—"),
            Field("Referenz", derived.get("reference"), kind="enum",
                  options=tuple(ref_options), marked=derived.get("detected"),
                  tip="Gegen welches Potenzial die Grössen dieser Klemme gelten. Ohne "
                      "Angabe gilt der Bezug der Domäne, in der die Klemme liegt. Zur "
                      "Auswahl stehen die Netze des Interfaces und die Massen — anderes "
                      "kommt als Bezug einer Klemme nicht in Frage.",
                  target=t("reference")),
            Field("Referenz liegt an", "ja" if derived.get("ref_present") else "nein")]),
        group("iface.actions", "Aktionen", [
            Field("Interface löschen", kind="button", action="iface.delete")])))
