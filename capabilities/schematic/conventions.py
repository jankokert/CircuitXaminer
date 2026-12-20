"""
conventions.py - Kunden-/Library-spezifische Konventionen als Zwischenschicht.

Die STANDARD-Schaltplan-Elemente (R/C/L/IC/Transistor/Diode/Wire/Bus/
SignalReference/...) sind universell. Wie man sie aus RefDes-Präfix, Part-Name
und Pin-Namen ERKENNT, ist dagegen kunden- bzw. CAD-programm-spezifisch (aber
i.d.R. projektunabhängig bei gleichem Kunden/gleicher Library). Diese Heuristik
ist deshalb aus dem L1-Parser ausgelagert und liegt in einer JSON-Datei
(knowledge/customers/<kunde>_conventions.json), die per project.cix referenziert wird.

Die RefDes-Kennbuchstaben sind meist NICHT kundenspezifisch, sondern genormt: die
Kunden-Datei verweist per 'refdes_standard' auf eine Norm unter knowledge/standards/
(z.B. din40719.json) und trägt in 'refdes_kind' nur Ergänzungen/Abweichungen.

Bietet:
  kind_of(refdes, part)  Bauteilklasse (R/C/L/IC/SEMI/...): zuerst `part_kind` (Muster auf den
                         Bauteil-/Symbolnamen), sonst das RefDes-Präfix
  dnp_value(value)       Wert kennzeichnet „unbestückt“ (NA(…)) -> (True, Wert)
  ex_marker()            grafische Ex-Kennzeichnung (z. B. gestrichelter Kreis) | None
  subtype_of(part, pins, kind) Part-Name (+ Pin-Rollen) -> nmos/pmos/npn/pnp/… | None
  jumper_closed(part, pins) geschlossene Pin-Paare einer Lötbrücke laut Bauteilname | None
  pin_role(pin_name)     Pin-Name -> kanonische Rolle (gate/drain/source/...)
  fill_pin_roles(part, pins) Rollen unbenannter Pins aus der Pin-Nummer (pin_number_roles)

Masse/Versorgung sind KEIN Kundenwissen: siehe potentials.py (Symbol vor Name).
"""
import os
import re
import json
import hashlib

# liegt in capabilities/schematic/ -> drei Ebenen hoch ist die Repo-Wurzel
_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CUSTOMERS_DIR = os.path.join(_REPO, "knowledge", "customers")
STANDARDS_DIR = os.path.join(_REPO, "knowledge", "standards")
DEFAULT_PATH = os.path.join(CUSTOMERS_DIR, "default_conventions.json")   # ohne Kundenbezug



def load_standard(name):
    """Norm-Tabelle knowledge/standards/<name>.json: {Präfix: {kind, standard_type, …}}."""
    with open(os.path.join(STANDARDS_DIR, f"{name}.json"), encoding="utf-8") as f:
        return {k.upper(): v for k, v in (json.load(f).get("letters") or {}).items()}



# Allgemeine Pin-Rollen diskreter Halbleiter (Symbolwahl, Pin-Rollen-Fallback in subtype_of).
PIN_ROLES = {
    "gate": ["GATE", "G"], "drain": ["DRAIN", "D"], "source": ["SOURCE", "S"],
    "base": ["BASE", "B"], "collector": ["COLLECTOR", "C"], "emitter": ["EMITTER", "E"],
    "anode": ["ANODE", "A"], "cathode": ["CATHODE", "K"],
}

# Felder eines Bauteils, aus denen MPN-Kandidaten kommen (Vorgabe-Reihenfolge für
# `mpn_sources`): name = Name aus der Zerlegung (L1 `part_label`), value = Wert,
# package = Klammerangabe des Bauteilnamens (L1 `part_package`). Gleiche Liste wie
# `digikey_enrich.MPN_SOURCES`.
MPN_SOURCE_FIELDS = ("name", "value", "package")

class Conventions:
    def __init__(self, data):
        self.name = data.get("name", "?")
        self.refdes_standard = data.get("refdes_standard")
        self._letters = load_standard(self.refdes_standard) if self.refdes_standard else {}
        self._kind = {k: v["kind"] for k, v in self._letters.items() if v.get("kind")}
        # Kunden-Ergänzungen/-Abweichungen gewinnen über die Norm
        self._kind.update({k.upper(): v for k, v in (data.get("refdes_kind") or {}).items()
                           if not k.startswith("_")})
        # Bauteilklasse aus dem Bauteil-/Symbolnamen, vor dem RefDes-Präfix: für Teile, deren
        # Präfix nichts oder Falsches sagt (Lötbrücke CAN_T1 neben Stecker CAN1).
        self._part_kind = [(re.compile(r["part_regex"], re.I), r["kind"])
                           for r in (data.get("part_kind") or [])
                           if isinstance(r, dict) and r.get("part_regex") and r.get("kind")]
        # Regel ohne "kind" gilt für Halbleiter (SEMI), mit "kind" nur für diese Klasse
        self._sub = [(re.compile(r["part_regex"], re.I), r["subtype"], r.get("kind") or "SEMI")
                     for r in (data.get("device_subtype") or [])]
        # Zustand einer Lötbrücke aus dem Bauteilnamen (z.B. Symbol '…_Closed(1-2)'):
        # benannte Gruppen a/b = gebrückte Pins; ohne Gruppen gilt der Treffer für die
        # einzige Lücke einer zweipoligen Brücke.
        jc = data.get("jumper_closed_regex")
        self._jumper_closed = re.compile(jc, re.I) if jc else None
        # Pin-Rollen der Halbleiter sind Branchenwissen (G/D/S, B/C/E, A/K) und gelten für
        # jede Konvention; `pin_roles` der Konvention ergänzt nur Abweichungen.
        roles = {r: list(n) for r, n in PIN_ROLES.items()}
        for r, names in (data.get("pin_roles") or {}).items():
            roles.setdefault(r, []).extend(names)
        self._role = {n.upper(): role for role, names in roles.items() for n in names}
        # Bibliotheken ohne Pin-Namen (z.B. ein MOSFET mit Pins 1/2/3 ohne G/S/D): Rolle
        # je Pin-Nummer, nur für Pins, denen der Name keine Rolle gibt. Sparsam einsetzen.
        self._num_roles = [(re.compile(r["part_regex"], re.I),
                            {str(k): v for k, v in (r.get("roles") or {}).items()})
                           for r in (data.get("pin_number_roles") or [])
                           if isinstance(r, dict) and r.get("part_regex")]
        an = data.get("auto_net_regex")
        self._autonet = re.compile(an) if an else None
        ig = data.get("ignore_part_regex")
        self._ignore = re.compile(ig, re.I) if ig else None
        self._erp_attr = data.get("erp_number_attr") or None
        self._mpn_attr = data.get("mpn_attr") or None
        self._info_attrs = {k: v for k, v in (data.get("project_info_attrs") or {}).items()
                            if not k.startswith("_") and v}
        self._name_forbidden = [(re.compile(r["regex"]), r.get("what") or r["regex"])
                                for r in (data.get("part_name_forbidden") or [])
                                if isinstance(r, dict) and r.get("regex")]
        self._generic = {k.upper(): v
                         for k, v in (data.get("generic_parts") or {}).items()
                         if not k.startswith("_")}
        self._mpn_over = {k.casefold(): (v if isinstance(v, dict) else {"mpn": v})
                          for k, v in (data.get("mpn_overrides") or {}).items()
                          if not k.startswith("_")}
        self._package_rules = [(re.compile(r["regex"], re.I), r["format"], r.get("standard"))
                               for r in (data.get("package_from_name") or [])
                               if isinstance(r, dict) and r.get("regex") and r.get("format")]
        self._ex_marker = data.get("ex_marker") or None
        # Prüfung der Library ohne Schaltplan (capabilities/checks/library_audit.py):
        # skip_partitions, contradictions
        self.library_audit = data.get("library_audit") or {}
        self._footprint_rules = [r for r in ((data.get("footprint_naming") or {}).get("rules")
                                             or []) if isinstance(r, dict)]
        # Älterer Schlüssel 'starpoint_part_regex' (Sternpunkte hießen früher eigens) zählt
        # mit: Sternpunkt und NetTie sind dasselbe Bauteil.
        nt = "|".join(p for p in (data.get("net_tie_part_regex"),
                                   data.get("starpoint_part_regex")) if p)
        self._net_tie = re.compile(nt, re.I) if nt else None
        dv = data.get("dnp_value_regex")
        self._dnp_value = re.compile(dv) if dv else None
        sp = data.get("single_pin_connector_parts")
        self._single_pin_conn = re.compile(sp, re.I) if sp else None
        # Zerlegung des Bauteilnamens in Bibliothek, Name und Bauform (benannte Gruppen
        # library/name/package), z.B. KiCad 'Lib_IC:LAN8710A-EZC(QFN32)'. Ohne Regel bzw.
        # wenn sie nicht passt, ist der ganze Name der Name.
        pn = data.get("part_name_regex")
        self._part_name = re.compile(pn) if pn else None
        # Woher die MPN-Kandidaten eines Bauteils kommen und in welcher Reihenfolge
        # (Felder name/value/package, siehe MPN_SOURCE_FIELDS), wahlweise je Bauteilname
        # per part_regex; die erste passende Regel gilt.
        self._mpn_sources = [(re.compile(r["part_regex"], re.I) if r.get("part_regex") else None,
                              [f for f in r.get("from") or [] if f in MPN_SOURCE_FIELDS])
                             for r in data.get("mpn_sources") or []]

    def mpn_sources(self, part):
        """Reihenfolge der Felder für die MPN-Kandidaten des Bauteils `part` (Teilmenge
        von MPN_SOURCE_FIELDS) laut `mpn_sources`; ohne passende Regel die Vorgabe
        MPN_SOURCE_FIELDS (Name, Wert, Klammerangabe)."""
        for rx, fields in self._mpn_sources:
            if fields and (rx is None or rx.search(part or "")):
                return list(fields)
        return list(MPN_SOURCE_FIELDS)

    def split_part(self, part):
        """Bauteilname zerlegt nach `part_name_regex` als L1-Felder: `part_label` (Name für
        Anzeige und MPN-Suche), `part_library` (Bibliothek/Partition), `part_package`
        (Bauform aus dem Namen). `part` selbst bleibt CAD-getreu (Identität, Regeln)."""
        out = {"part_label": part, "part_library": None, "part_package": None}
        m = self._part_name.search(part) if part and self._part_name else None
        if m:
            g = {k: (v or "").strip() or None for k, v in m.groupdict().items()}
            out.update(part_label=g.get("name") or part, part_library=g.get("library"),
                       part_package=g.get("package"))
        return out

    def ex_marker(self):
        """Grafische Ex-Kennzeichnung dieses Kunden (oder None, wenn keine definiert ist).
        Dict: {label, shape, source, edif_styles, edif_styles_exclude, means,
        tolerance_grid} — siehe knowledge/customers/<kunde>_conventions.json. Wie ein Bauteil im
        Schaltplan als eigensicherheitsrelevant MARKIERT wird, ist kundenspezifisch
        (z. B. gestrichelter Kreis) — deshalb steht es hier und nicht im Importer.
        Ohne Eintrag findet keine grafische Erkennung statt (kein Rateschluss)."""
        return self._ex_marker

    def footprint_rules(self):
        """Regeln, mit denen die Footprint-Namen dieses Kunden gelesen werden (Block
        `footprint_naming.rules`: regex mit benannten Gruppen + family), für
        packages.from_footprint. Leer = Footprints werden nicht gelesen."""
        return self._footprint_rules

    def is_net_tie(self, part):
        """NetTie (auch Sternpunkt/Star Point: Layout-Brücke, elektrisch ein Punkt, im
        Schaltplan zwei Netznamen)? Erkennung über den Zell-/Part-Namen, weil die
        Benennung kundenspezifisch ist und die Symbole RefDes-los exportiert werden. Ohne
        `net_tie_part_regex` in der conventions.json keine Erkennung — kein Rateschluss."""
        return bool(self._net_tie and part and self._net_tie.search(part))

    def is_single_pin_connector(self, part):
        """Einpoliges Library-Teil, das zu einem Stecker gehört (z. B. KLEMMPAD_…,
        LOETKONT_…)? Nur Vorauswahl für „Stecker aus Einzel-Pins“ — bestätigt wird je
        Gruppe in der App. Ohne `single_pin_connector_parts` keine Vorauswahl."""
        return bool(self._single_pin_conn and part and self._single_pin_conn.search(part))

    def dnp_value(self, value):
        """Kennzeichnet der Wert das Bauteil als unbestückt (Block 'dnp_value_regex', z. B.
        Olimex: 'NA(10k/R0402)', 'NA/R0603')? -> (True, Wert ohne Kennzeichnung | None),
        sonst (False, value). Die benannte Gruppe 'value' des Musters trägt den eigentlichen
        Wert. Ohne Muster in der Konvention wird kein Wert so gelesen — kein Rateschluss."""
        m = self._dnp_value.match(value or "") if self._dnp_value else None
        if not m:
            return False, value
        return True, (m.groupdict().get("value") or None)

    def has_auto_net_rule(self):
        """True, wenn die Konvention ein Muster für automatisch vergebene Netznamen hat."""
        return self._autonet is not None

    def is_auto_net(self, name):
        """Vom CAD automatisch vergebenes, unbenanntes Netz (z.B. 'N01725' / '$1725')?
        Solche Namen weichen beim Zusammenlegen über einen NetTie dem echten Netznamen."""
        return bool(self._autonet and name and self._autonet.match(name))

    def is_ignored(self, part):
        """Kundenspezifisches Bauteil, das GAR NICHT in den Schaltplan/die Analyse gehört
        (z.B. 'PREFORM_*' = Layout-Lötdepot). Wird beim L1-Import früh aussortiert
        (nicht gerendert, keine Netzknoten). Erkennung über den Part-/Zellnamen."""
        return bool(self._ignore and part and self._ignore.search(part))

    def erp_number(self, *attr_dicts):
        """Artikelnummer (Warenwirtschafts-/ERP-Nummer) aus den CAD-Attributen. Wie das
        Attribut heißt, ist kundenspezifisch (`erp_number_attr`, z. B. 'Artikelnummer');
        das erste Dict mit einem Wert gewinnt (Bauteil vor Part). Ohne Schlüssel in der
        Konvention gibt es keine Artikelnummer — kein Raten über Attributnamen."""
        if not self._erp_attr:
            return None
        for attrs in attr_dicts:
            val = str((attrs or {}).get(self._erp_attr) or "").strip()
            if val:
                return val
        return None

    def project_info_from(self, design_attrs):
        """Projektdaten aus den Design-Attributen des Schaltplans (Block
        'project_info_attrs': Feld der Projektdaten -> Attributname, z. B. pcba -> PCBA)
        -> {Feld: Wert}; ohne Zuordnung leer — kein Raten über Attributnamen."""
        return {key: str(design_attrs[attr]).strip()
                for key, attr in self._info_attrs.items()
                if str((design_attrs or {}).get(attr) or "").strip()}

    def mpn_from(self, *attr_dicts):
        """Hersteller-MPN aus den CAD-Attributen (Altium-Datenbank-Library: Parameter
        'Manufacturer Part Number'). Der Attributname ist Library-spezifisch
        (`mpn_attr`); ohne Schlüssel keine MPN aus Attributen — kein Raten."""
        if not self._mpn_attr:
            return None
        for attrs in attr_dicts:
            val = str((attrs or {}).get(self._mpn_attr) or "").strip()
            if val:
                return val
        return None

    def part_name_violations(self, part):
        """Was der Bauteilname gegen die Namensregeln der Konvention verstößt (Block
        'part_name_forbidden': regex + what), als Liste der 'what'-Texte. Leer = keine
        Regel verletzt oder keine Regeln hinterlegt."""
        return [what for rx, what in self._name_forbidden if part and rx.search(part)]

    @staticmethod
    def _prefix(refdes):
        # Kennbuchstaben vor Ziffer, Unterstrich oder Bindestrich: R12, J_AIN1, J-SUPPLY1, J_DFU
        m = re.match(r"^([A-Za-z]+)(?:\d|[_-][A-Za-z0-9])", refdes or "")
        return m.group(1).upper() if m else None

    def kind_of(self, refdes, part=None):
        """Bauteilklasse: erste passende Regel aus `part_kind` (Bauteil-/Symbolname),
        sonst das RefDes-Präfix (Norm + `refdes_kind`), sonst OTHER."""
        for rx, kind in self._part_kind:
            if part and rx.search(part):
                return kind
        return self._kind.get(self._prefix(refdes), "OTHER")

    def package_from_name(self, part):
        """Bauform-Text aus dem Bauteilnamen (Block 'package_from_name': regex mit benannten
        Gruppen + format), z.B. Kunden-Stiftleiste '6PLG_2REI_2RM54_VERTI_THT_…' ->
        'THT RM2,54 2x3-pol.'. Gruppen: pins, rows, pitch_a/pitch_b (Raster in RKM:
        '2RM54' = 2,54), mount; abgeleitet: per_row = pins/rows, pitch mit Dezimalkomma.
        Erste passende Regel gewinnt; sonst None."""
        hit = self._package_rule(part)
        return hit[0] if hit else None

    def is_standard_part(self, part):
        """Standardbauteil ohne Herstellerbindung laut Bauform-Regel ('standard' der
        Regel: 'match' = Regex auf den Namen, übrige Schlüssel = Gruppenwerte), z.B.
        Stiftleiste THT im Raster 2,54. False ohne passende Regel oder Bedingung."""
        hit = self._package_rule(part)
        if not hit or not hit[2]:
            return False
        _, g, std = hit
        if std.get("match") and not re.search(std["match"], part or "", re.I):
            return False
        return all(str(g.get(k, "")).upper() == str(v).upper()
                   for k, v in std.items() if k != "match" and not k.startswith("_"))

    def _package_rule(self, part):
        """(Bauform-Text, Gruppen, standard) der ersten passenden Regel oder None."""
        for rx, fmt, std in self._package_rules:
            m = rx.search(part or "")
            if not m:
                continue
            g = {k: v for k, v in m.groupdict().items() if v is not None}
            if "pins" in g and "rows" in g and int(g["rows"]):
                g["per_row"] = int(g["pins"]) // int(g["rows"])
            if "pitch_a" in g or "pitch_b" in g:
                g["pitch"] = f"{g.get('pitch_a') or '0'},{g.get('pitch_b') or '0'}"
            if "mount" in g:
                g["mount"] = g["mount"].upper()
            try:
                return fmt.format(**g), g, std
            except (KeyError, ValueError):
                continue
        return None

    def mpn_override(self, part):
        """Hersteller-MPN für ein Library-Teil mit Pseudo-Namen (Block 'mpn_overrides',
        Schlüssel = part_name ohne Unterschied der Groß-/Kleinschreibung — Schaltplan und
        Library schreiben denselben Namen teils verschieden: '…_MURATA_LQH3' / '…_murata_LQH3')
        oder None."""
        return (self._mpn_over.get((part or "").casefold()) or {}).get("mpn")

    def pin_role(self, pin_name):
        return self._role.get((pin_name or "").upper())

    def fill_pin_roles(self, part, pins):
        """Setzt `role` der Pins ohne Rolle nach `pin_number_roles` (erste passende Regel
        auf den Bauteilnamen); ändert `pins` an Ort und Stelle und gibt sie zurück."""
        for rx, roles in self._num_roles:
            if rx.search(part or ""):
                for q in pins:
                    if not q.get("role") and str(q.get("pin")) in roles:
                        q["role"] = roles[str(q["pin"])]
                break
        return pins

    def parse_generic(self, kind, part, value_si=None):
        """Rein generisches Bibliotheks-Bauteil ohne MPN? Der part_name kodiert dann
        nur Kennwerte (Wert/Package/Toleranz/...). Gibt bei hinterlegten Regeln für
        diese 'kind' ein Dict zurück, sonst None:

            {"category": <Zielgruppe>,          # z.B. 'resistor'
             "params":   {feld: wert, ...},     # geparste Kennwerte
             "conditions": ["resistance=100000", "package~0402", ...]}  # BT-Agent-Filter

        Der Wert kommt aus dem bereits vom L1-Parser geparsten value_si (in SI),
        umgerechnet in die Feld-Einheit über value_unit_factor. Ist für die 'kind'
        keine Regel hinterlegt, ist das Bauteil NICHT generisch (-> None) und der
        Aufrufer verfährt wie bisher (MPN-Auflösung).

        Je 'kind' ist eine Regel ODER eine Liste von Varianten möglich; es gilt die
        erste, deren 'match'-Regex auf den part_name passt (ohne 'match' = immer).
        Eine Variante mit 'category': null erklärt das Teil ausdrücklich für NICHT
        generisch (z.B. Sicherungshalter, eFuse-IC)."""
        rule = self._generic_rule(kind, part)
        if not rule:
            return None
        params = {}
        vf = rule.get("value_field")
        if vf and value_si is not None:
            # Umrechnung SI -> Feld-Einheit; auf 12 signifikante Stellen runden, damit
            # kein Gleitkomma-Rauschen entsteht (1e-7 F * 1e6 -> 0.1 uF, nicht 0.0999…).
            params[vf] = float(f"{value_si * rule.get('value_unit_factor', 1):.12g}")
        for tok in rule.get("tokens", []):
            m = re.search(tok["regex"], part, re.I)
            if not m:
                continue
            val = _coerce_generic(tok.get("as", "str"), m)
            if isinstance(val, str) and tok.get("map"):
                val = tok["map"].get(val.upper(), val)
            if isinstance(val, (int, float)) and "scale" in tok:
                val = float(f"{val * tok['scale']:.12g}")
            if val is not None:
                params[tok["field"]] = val
        return {"category": rule.get("category"),
                "params": params,
                "conditions": _generic_conditions(params)}

    def _generic_rule(self, kind, part):
        """Passende generic_parts-Regel für kind + part_name, sonst None."""
        entry = self._generic.get((kind or "").upper())
        if not entry or not part:
            return None
        for rule in (entry if isinstance(entry, list) else [entry]):
            if rule.get("match") and not re.search(rule["match"], part, re.I):
                continue
            return rule if rule.get("category") else None
        return None

    def jumper_closed(self, part, pins):
        """Geschlossene Pin-Paare einer Lötbrücke laut `jumper_closed_regex` auf dem
        Bauteilnamen, z.B. [["1", "2"]]. None, wenn die Konvention keine Regel hat oder
        der Name nichts über den Zustand sagt (offen bzw. unbekannt)."""
        if not self._jumper_closed or not part:
            return None
        nums = [str(q.get("pin")) for q in pins or []]
        out = []
        for m in self._jumper_closed.finditer(part):
            g = m.groupdict()
            if g.get("a") and g.get("b"):
                pair = [g["a"], g["b"]]
            elif len(nums) == 2:
                pair = nums
            else:
                continue
            if all(x in nums for x in pair) and pair not in out:
                out.append(pair)
        return out or None

    def subtype_of(self, part, pins, kind):
        """Feinklasse für die Symbolwahl (nmos/pmos/npn/pnp bei 3-Pin,
        tvs_bidir/tvs_uni/... bei 2-Pin-Dioden, solder_jumper …). Zuerst Part-Name-
        Muster (je Regel für ihre Bauteilklasse `kind`, Vorgabe SEMI), dann bei
        Halbleitern Fallback über die Pin-Rollen (nur ab 3 Pins)."""
        pins = pins or []
        for rx, sub, k in self._sub:
            if k == kind and rx.search(part or ""):
                return sub
        if kind != "SEMI" or len(pins) < 3:
            return None
        roles = {self.pin_role(q.get("pin_name")) for q in pins}
        if {"gate", "drain", "source"} <= roles:
            return "nmos"                              # FET erkannt, Kanaltyp unbekannt -> n
        if {"base", "collector", "emitter"} <= roles:
            return "npn"
        return None


def _coerce_generic(as_, m):
    """Wandelt eine Regex-Fanggruppe in den typisierten Kennwert (siehe 'as' im
    generic_parts-Block der conventions.json)."""
    g = m.group(1)
    try:
        if as_ == "float":
            return float(g)
        if as_ == "int":
            return int(g)
        if as_ == "milliunit":                # Ziffern als Tausendstel, z.B. W063 -> 0.063
            return int(g) / 1000.0
        if as_ == "vcode":                     # 'a V b' -> a.b, z.B. 25V0 -> 25.0
            return float(f"{m.group(1)}.{m.group(2)}")
    except (ValueError, IndexError):
        return None
    return g                                    # str / size_imperial: Rohtext (z.B. '0402')


def _generic_conditions(params):
    """BT-Agent-Filterbedingungen aus den geparsten Kennwerten: Zahlen exakt (=),
    Texte per Enthält (~). Ganzzahlige Floats ohne '.0' schreiben."""
    conds = []
    for k, v in params.items():
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            num = int(v) if float(v).is_integer() else v
            conds.append(f"{k}={num}")
        elif v not in (None, ""):
            conds.append(f"{k}~{v}")
    return conds


def resolve_path(path=None):
    """Absoluter Pfad einer Library-Konvention. path relativ zur Repo-Wurzel ODER absolut;
    None = Standard-Konvention (default_conventions.json)."""
    if not path:
        return DEFAULT_PATH
    return path if os.path.isabs(path) else os.path.join(_REPO, path)


def customer_of(path=None):
    """Kunde einer Konvention, wie er in der Bauteil-DB steht (library_parts.customer):
    '<kunde>_conventions.json' -> '<KUNDE>'. None, wenn der Dateiname dem Muster nicht folgt."""
    base = os.path.basename(resolve_path(path))
    return base.split("_conventions")[0].upper() if "_conventions" in base else None


# Schlüssel, die nichts erkennen oder einteilen: ihre Änderung braucht keinen Neu-Import.
# Notizen (`_…`) zählen ebenfalls nicht mit.
_DOC_KEYS = ("name", "description")


def fingerprint(path=None):
    """Stempel der wirksamen Konvention für den Build-Stempel (.build.json):
    {path, sha1} — path wie angegeben (project.cix `conventions:`, nicht aufgelöst: die
    Wurzel des EXE-Bündels wechselt), sha1 über die gelesenen Daten ohne Notizen (`_…`) und ohne
    name/description, dazu die Norm-Tabelle aus `refdes_standard` (sie liefert die
    Kennbuchstaben). Inhalt statt mtime: eine reine Notizänderung oder ein Checkout mit
    gleichem Inhalt löst keinen Neu-Import aus. Fehlt die Datei oder ist sie kein JSON,
    ist sha1 None (zählt auch als Zustand)."""
    full = resolve_path(path)
    try:
        with open(full, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {"path": path, "sha1": None}
    effective = {k: v for k, v in data.items()
                 if not k.startswith("_") and k not in _DOC_KEYS}
    std = data.get("refdes_standard")
    if std:
        try:
            with open(os.path.join(STANDARDS_DIR, f"{std}.json"), encoding="utf-8") as f:
                effective["_standard"] = json.load(f)
        except (OSError, ValueError):
            effective["_standard"] = None
    blob = json.dumps(effective, sort_keys=True, ensure_ascii=False)
    return {"path": path, "sha1": hashlib.sha1(blob.encode("utf-8")).hexdigest()}


def load(path=None):
    """Konventionen laden (siehe resolve_path)."""
    with open(resolve_path(path), encoding="utf-8") as f:
        return Conventions(json.load(f))
