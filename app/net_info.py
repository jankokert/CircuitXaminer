"""
net_info.py - Was das Projekt über ein Netz weiß, in Klartext (ohne Qt).

Quelle sind die Erzeugnisse des Runners: das ExBD-Netzmodell
(`import_L1/<Projekt>_ExBD.json`: Netze, FUNC-/EX-Ebene, Potential-Tabelle) und die
Ex-Domänen (`import_L2/<Projekt>_ExDomains.json`). `NetInfo` lädt beides einmal und
liefert daraus den Tooltip (`tooltip`) und die Eigenschaften (`net_sheet`, ein `Sheet`).
Im Ex-Blockdiagramm steht die Ex-Ebene vorn, im Schaltplan die funktionale.
"""
import os
import glob

import ioutil
import potentials                                 # Masse-/Versorgungstabelle (Rolle je Netz)
from refsort import refdes_key
from project_file import IMPORT_L1, IMPORT_L2   # Ordner im xaminer/
from inspector_model import Field, Sheet, Subject, group, groups, ro

# Herkunft einer Spannungsaussage in Klartext. Die Kürzel stehen im Modell (`origin`),
# gelesen werden soll es von Menschen.
_ORIGIN_TEXT = {"deklariert": "im Projekt erklärt", "netzname": "aus dem Netznamen"}
_ROLE_TEXT = {"ground": "Masse", "supply": "Versorgung"}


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
    return o or "?"


def volt(v):
    return f"{v:g} V".replace(".", ",")


def potential_text(p):
    """Rolle eines Netzes mit Beleg in Klartext, z.B. 'Masse  (Symbol)'."""
    if not p.get("role"):
        return None
    kinds = {e.get("kind") for e in p.get("evidence") or ()}
    how = ("Symbol" if p.get("symbol") else
           "Spannungsebene, kein Symbol" if "func" in kinds else "nur Netzname, kein Symbol")
    return f"{_ROLE_TEXT.get(p['role'], p['role'])}  ({how})"


def _limit(d, k, unit):
    v = (d or {}).get(k)
    return f"{v:g} {unit}" if isinstance(v, (int, float)) else "— (noch nicht beziffert)"


class NetInfo:
    def __init__(self, proj_dir):
        self.proj_dir = proj_dir
        self.reload()

    def reload(self):
        """Modelle sind neu auf der Platte: beim nächsten Zugriff frisch laden."""
        self._model = self._exdom = None

    def model(self):
        """ExBD-Modell (einmal geladen). Aktiviert dabei die Potential-Tabelle für die App."""
        if self._model is None:
            cands = glob.glob(os.path.join(self.proj_dir, IMPORT_L1, "*_ExBD.json"))
            self._model = ioutil.read_json(max(cands, key=os.path.getmtime), {}) if cands else {}
            potentials.activate(self._model.get("potentials"))   # ohne: Namenswissen
        return self._model

    def exdomains(self):
        """Ex-Domänen + Barrieren (einmal geladen)."""
        if self._exdom is None:
            cands = glob.glob(os.path.join(self.proj_dir, IMPORT_L2, "*_ExDomains.json"))
            self._exdom = ioutil.read_json(max(cands, key=os.path.getmtime), {}) if cands else {}
        return self._exdom

    def facts(self, net):
        """Alles, was das Modell über ein Netz weiß: funktionale Ebene, Ex-Ebene, die
        Ex-Domäne samt Barrieren, die Potential-Rolle und die Topologie."""
        m = self.model() or {}
        xd = self.exdomains() or {}
        return {
            "f": (m.get("net_attrs_functional") or {}).get(net) or {},
            "e": (m.get("net_attrs_ex") or {}).get(net) or {},
            "net": next((n for n in (m.get("nets") or []) if n.get("name") == net), None),
            "dom": next((d for d in (xd.get("domains") or []) if net in (d.get("nets") or [])), None),
            "bars": [b for b in (xd.get("barriers") or []) if net in (b.get("nets") or [])],
            "pot": potentials.info(net, m),
        }

    def tooltip(self, net, ex_view=False):
        """Tooltip zu einem Netz: im Schaltplan Potential + Sollspannung, im Ex-Block-
        diagramm zuerst die Ex-Ebene (Ulim, Bezug). None, wenn das Modell nichts weiß."""
        fx = self.facts(net)
        f, e, dom = fx["f"], fx["e"], fx["dom"]
        func = ([f"Soll  {volt(f['v_nom'])}   ({origin_text(f.get('origin'))})"]
                if f.get("v_nom") is not None else [])
        ex = []
        if e.get("ulim") is not None:
            ex.append(f"Ex    Ulim {volt(e['ulim'])}   ({origin_text(e.get('origin'))})")
        if dom and dom.get("gnd"):
            ex.append(f"      Bezug {dom['gnd']}")
        pt = potential_text(fx["pot"])
        func = ([pt] if pt else []) + func
        lines = (ex + func) if ex_view else func
        return "\n".join([f"Netz {net}"] + lines) if lines else None

    def net_sheet(self, net, ex_view=False):
        """ALLE Netz-Eigenschaften fürs Eigenschaften-Panel als `Sheet`. Im Ex-Block-
        diagramm steht der Abschnitt Ex vor dem funktionalen."""
        fx = self.facts(net)
        f, e, dom, mn, bars = fx["f"], fx["e"], fx["dom"], fx["net"], fx["bars"]
        func = group("net.func", "Funktional", [
            Field("Sollspannung", f"{volt(f['v_nom'])}  ({origin_text(f.get('origin'))})"
                  if f.get("v_nom") is not None else "— (nicht bekannt)")])
        ex = [Field("Ulim (Netz)", f"{volt(e['ulim'])}  ({origin_text(e.get('origin'))})"
                    if e.get("ulim") is not None else "— (kein Ex-Netz)")]
        if dom:
            ex += [ro("Ex-Domäne", dom.get("id")),
                   Field("Bezugspotenzial", dom.get("gnd") or "— (keine Masse zuordenbar)"),
                   Field("Ilim (Domäne)", _limit(dom, "Ilim", "A")),
                   Field("Plim (Domäne)", _limit(dom, "Plim", "W")),
                   Field("Clim (Domäne)", _limit(dom, "Clim", "nF")),
                   Field("Llim (Domäne)", _limit(dom, "Llim", "µH"))]
        ex.append(Field("Barrieren",
                        ", ".join(f"{b['id']} ({b.get('short')})" for b in bars) or "—"))
        ex = group("net.ex", "Ex", ex)
        nodes = (mn or {}).get("nodes") or []
        pins = sorted({f"{nd['refdes']}.{nd.get('pin')}" for nd in nodes},
                      key=lambda t: (refdes_key(t.split(".", 1)[0]), t))
        topo = group("net.topology", "Topologie", [
            Field("Blätter", ", ".join((mn or {}).get("sheets") or []) or "—"),
            Field("Anschlüsse", f"{len(pins)}: " + ", ".join(pins) if pins
                  else "— (keine Bauteilpins)")])
        p = fx["pot"]
        pot = group("net.potential", "Potential", [
            Field("Rolle", potential_text(p) or "— (Signal)"),
            Field("Galvanische Domäne", p.get("domain") or "—")])
        first = (ex, func) if ex_view else (func, ex)
        return Sheet(Subject("net", net), f"Netz {net}", groups=groups(*first, pot, topo))

    def domain_reference(self, rn, members):
        """Abgeleitetes Bezugspotenzial einer Klemme: der Bezug DER Ex-Domäne, in der ihre
        Netze liegen (Inselmasse bzw. propagierter Rückleiter). `rn` = {RefDes: [Netz]}."""
        nets = {n for rd in (members or []) for n in rn.get(rd, [])}
        if not nets:
            return None
        for d in (self.exdomains().get("domains") or []):
            if nets & set(d.get("nets") or []):
                return d.get("gnd")
        return None
