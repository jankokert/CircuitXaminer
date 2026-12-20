"""
pinmux - Pin-Multiplexing-Wissen aus Datenblättern (vendor-agnostisches Modell).

WAS: Jede MCU-Familie hat im Datenblatt EINE Tabelle „I/O Multiplexing" (Microchip
Tab. 7-1, ST Tab. 15 …). Sie sagt, WELCHE FUNKTION AN WELCHEM PIN ÜBERHAUPT
MÖGLICH ist — unabhängig von jeder Firmware. Das ist hartes Siliziumwissen und
damit prüfbar, auch wenn es KEINE Konfigurationsdatei (.ioc o.ä.) gibt.

ABGRENZUNG (wichtig):
  pinmap/  = KONFIGURATION (was hat der Entwickler eingestellt)  -> mcu_pin_mapping_check
  pinmux/  = FÄHIGKEIT     (was kann das Silizium überhaupt)     -> mcu_pin_multiplexing_check

FAMILIE statt Bauteil: Die Tabelle gilt für die ganze Familie; die Varianten
unterscheiden sich NUR in den Pin-Nummern-Spalten (SAML21E|G|J bzw. LQFP100|
UFBGA169|…). Genau so ist das Modell gebaut: EINE Funktionsliste je Port +
je Variante eine Port->Pin-Nummer-Abbildung.

DATEN: `knowledge/pinmux/<familie>.json`, erzeugt von einem Extraktor
(extract_microchip.py / extract_st.py) und danach EINMAL gegengelesen. Zur
Prüfzeit wird nie ein PDF geparst.

Schema (schema: "pinmux/1"):
  family, vendor, source{datasheet,revision,table,pages,extracted,extractor}
  match{part_patterns[]}               -> bindet Schaltplan-Part an die Familie
  peripheral_kinds{PERIPH: kind}       -> analog_in|analog_out|analog_ref|serial|
                                          timer|clock|interrupt|touch|logic|…
                                          (Bedeutung kommt AUS DEN DATEN, nie aus dem Code)
  variants{<name>: {part_patterns[], pins{PORT: "<nr>"}}}
  pins{<PORT>: {supply, supply_notes[], functions[{mux,group,peripheral,signal}]}}
  bus_signals{<protokoll>: {<Leitung>: "<Regex auf PERIPHERIE/SIGNAL>"}}
                                       -> welche Mux-Funktion eine Busleitung führt
                                          (STM32: I2C1/I2C1_SCL). Fehlt ein Protokoll,
                                          sagt der Checker zur MCU-Seite nichts; fehlt
                                          eine Leitung (SPI-CS = GPIO), nur zu ihr nicht.
  bus_pinouts{<protokoll>: [{<Leitung>: [SIGNAL, …]}]}
                                       -> zulässige Signal-Kombinationen innerhalb EINER
                                          Peripherie (SAML21 SERCOM-SPI: DOPO-Tabelle)
  fixed_functions[{table,title,group,signal,port,supply,kind}]
                                       -> Pins AUSSERHALB des Port-Mux (Oszillator,
                                          Debug, Supply-Controller)
  notes{<nr>: "<Fußnotentext>"}
"""
import json
import os
import re
from dataclasses import dataclass, field

from check_paths import KNOWLEDGE

DATA_DIR = os.path.join(KNOWLEDGE, "pinmux")

_PORT_RE = re.compile(r"^(P[A-Z])(\d{1,2})")


def canon_port(name):
    """Portname -> kanonische Form (Buchstabe + Zahl ohne führende Null).
    'PA00'/'PA0' -> ('PA', 0). Nicht-Port -> None. So passen CAD-Schreibweise und
    Datenblatt-Schreibweise zusammen, ohne dass eine Seite umbenannt werden muss."""
    m = _PORT_RE.match((name or "").upper())
    return (m.group(1), int(m.group(2))) if m else None


@dataclass
class PinFunction:
    """Eine mögliche Funktion an einem Pin (eine Zelle der Mux-Tabelle)."""
    mux: str = ""            # Mux-Spalte: "A".."I" (Microchip) bzw. "AF"/"ADD" (ST)
    group: str = ""          # Spaltenkopf der Tabelle, z.B. "SERCOM-ALT"
    peripheral: str = ""     # Peripherie-Instanz, z.B. "SERCOM0", "ADC", "TCC2"
    signal: str = ""         # Signalname, z.B. "PAD[0]", "AIN[6]", "GCLK_IO[4]"

    @property
    def label(self):
        return f"{self.peripheral}/{self.signal}" if self.signal and self.peripheral not in ("", self.signal) else (self.signal or self.peripheral)


@dataclass
class PinDef:
    port: str
    supply: str = ""                    # Versorgungsdomäne des Pins laut Tabelle
    supply_notes: list = field(default_factory=list)   # Fußnoten-Nummern zur Supply-Spalte
    functions: list = field(default_factory=list)      # list[PinFunction]


@dataclass
class PinMuxFamily:
    family: str
    vendor: str = ""
    source: dict = field(default_factory=dict)
    match: dict = field(default_factory=dict)
    peripheral_kinds: dict = field(default_factory=dict)
    variants: dict = field(default_factory=dict)       # name -> {"pins": {PORT: nr}, "part_patterns": []}
    pins: dict = field(default_factory=dict)           # PORT -> PinDef
    fixed_functions: list = field(default_factory=list)
    bus_signals: dict = field(default_factory=dict)    # protokoll -> {Leitung: Regex}
    bus_pinouts: dict = field(default_factory=dict)    # protokoll -> [{Leitung: [Signal]}]
    notes: dict = field(default_factory=dict)
    path: str = ""

    # ------------------------------------------------------------ Zugriff
    def pin(self, port):
        """PinDef zu einem Portnamen in BELIEBIGER Schreibweise (PA0 == PA00)."""
        key = canon_port(port)
        if key is None:
            return None
        return self._by_canon().get(key)

    def _by_canon(self):
        if not hasattr(self, "_canon_cache"):
            self._canon_cache = {canon_port(p): d for p, d in self.pins.items() if canon_port(p)}
        return self._canon_cache

    def kind_of(self, fn):
        """Bedeutungsklasse einer Funktion — AUS DEN DATEN (peripheral_kinds), nie
        aus dem Code. Unbekannte Peripherie -> "" (keine Aussage, kein Rateschluss)."""
        p = (fn.peripheral or "").upper()
        if p in self.peripheral_kinds:
            return self.peripheral_kinds[p]
        base = re.sub(r"\d+$", "", p)              # SERCOM0 -> SERCOM, ADC1 -> ADC
        return self.peripheral_kinds.get(base, "")

    def functions_of_kind(self, port, kinds):
        """Alle Funktionen eines Pins, deren kind in `kinds` liegt."""
        d = self.pin(port)
        if not d:
            return []
        want = set(kinds)
        return [f for f in d.functions if self.kind_of(f) in want]

    def bus_functions(self, port, protocol, line):
        """Mux-Funktionen eines Pins, die die Busleitung führen können — oder None,
        wenn die Familie für dieses Protokoll bzw. diese Leitung keine Zuordnung hat
        (keine Aussage)."""
        rx = (self.bus_signals.get(protocol.lower()) or {}).get(line.upper())
        if not rx:
            return None
        d = self.pin(port)
        return [f for f in (d.functions if d else [])
                if re.fullmatch(rx, f"{f.peripheral}/{f.signal}", re.I)]

    def fixed_ports(self, kind=None):
        """{kanonischer Port -> Eintrag} der Festfunktions-Pins (optional nach
        `kind` gefiltert, z.B. 'clock' für Oszillator-Pins)."""
        out = {}
        for f in self.fixed_functions:
            if kind and f.get("kind") != kind:
                continue
            k = canon_port(f.get("port"))
            if k:
                out[k] = f
        return out

    def signal_ports(self):
        """{SIGNAL -> Port} der Festfunktionen (`fixed_functions`), die an GENAU EINEM
        Port stehen (SAML21: SWCLK -> PA30, Tab. 7-4). So kann ein Factsheet eine
        Port-Funktion beim Namen nennen, obwohl das CAD-Symbol den Pin „PA30“ heißt.

        Bewusst NUR Festfunktionen: eine Mux-Zelle sagt nur, was ein Pin KANN (PA03 kann
        VREFA sein) — eine Pflichtregel daran träfe auch den PA03, der als GPIO dient.
        Festfunktionen (Debug, Oszillator) gelten unabhängig vom Mux."""
        seen = {}
        for f in self.fixed_functions:
            s, k = str(f.get("signal") or "").strip().upper(), canon_port(f.get("port"))
            if s and k:
                seen.setdefault(s, {})[k] = f.get("port")
        return {s: next(iter(ports.values())) for s, ports in seen.items() if len(ports) == 1}

    # ------------------------------------------------- Varianten-Erkennung
    def detect_variant(self, sym_pins):
        """Package-/Bauteilvariante aus den Symbol-Pins bestimmen.

        `sym_pins`: [(pin_nummer, pin_name)] des IC-Symbols aus L1. Bewertet wird
        rein datengetrieben: (a) stimmen die Pin-NUMMERN der gemeinsamen Ports
        überein, (b) kennt die Variante alle Ports des Symbols. Rückgabe:
        (variant|None, score 0..1, evidence-dict) — analog zur MCU-Erkennung.
        """
        sym = {}
        for nr, nm in sym_pins:
            k = canon_port(nm)
            if k:
                sym[k] = str(nr).strip()
        best = (None, -1.0, {})
        for name, v in self.variants.items():
            vp = {canon_port(p): str(n) for p, n in (v.get("pins") or {}).items() if canon_port(p)}
            common = set(sym) & set(vp)
            if not common:
                continue
            hits = sum(1 for k in common if sym[k] == vp[k])
            unknown = sorted(f"{k[0]}{k[1]:02d}" for k in set(sym) - set(vp))
            # Treffer der Nummern (Hauptindiz) minus Strafe für Ports, die diese
            # Variante gar nicht hat (dann ist es sicher die falsche).
            score = hits / max(1, len(sym)) - 0.5 * (len(unknown) / max(1, len(sym)))
            ev = {"matched": hits, "common": len(common), "sym_ports": len(sym),
                  "unknown_ports": unknown, "variant_ports": len(vp)}
            if score > best[1]:
                best = (name, score, ev)
        return best


# ------------------------------------------------------------------ Laden
def _family_from_dict(d, path=""):
    fam = PinMuxFamily(
        family=d.get("family", ""), vendor=d.get("vendor", ""),
        source=d.get("source", {}) or {}, match=d.get("match", {}) or {},
        peripheral_kinds={k.upper(): v for k, v in (d.get("peripheral_kinds") or {}).items()},
        variants=d.get("variants", {}) or {},
        fixed_functions=d.get("fixed_functions", []) or [],
        bus_signals={k.lower(): {ln.upper(): rx for ln, rx in (v or {}).items()}
                     for k, v in (d.get("bus_signals") or {}).items()},
        bus_pinouts={k.lower(): [{ln.upper(): [str(s).upper() for s in sigs]
                                  for ln, sigs in combo.items()} for combo in (v or [])]
                     for k, v in (d.get("bus_pinouts") or {}).items()},
        notes=d.get("notes", {}) or {}, path=path)
    for port, pd in (d.get("pins") or {}).items():
        fam.pins[port] = PinDef(
            port=port, supply=pd.get("supply", ""),
            supply_notes=pd.get("supply_notes", []) or [],
            functions=[PinFunction(mux=f.get("mux", ""), group=f.get("group", ""),
                                   peripheral=f.get("peripheral", ""), signal=f.get("signal", ""))
                       for f in (pd.get("functions") or [])])
    return fam


def load(path):
    with open(path, encoding="utf-8") as fh:
        return _family_from_dict(json.load(fh), path)


def load_all(data_dir=None):
    """Alle Familien-Dateien aus knowledge/pinmux/. Fehlt der Ordner -> []."""
    d = data_dir or DATA_DIR
    if not os.path.isdir(d):
        return []
    out = []
    for name in sorted(os.listdir(d)):
        if name.endswith(".json"):
            try:
                out.append(load(os.path.join(d, name)))
            except Exception:                     # defekte Datei darf den Lauf nicht kippen
                continue
    return out


def for_part(part, families=None):
    """Schaltplan-Part -> passende Familie (über match.part_patterns der Daten).
    Kein Treffer -> None (der Checker meldet dann fehlendes Wissen, statt zu raten)."""
    pu = (part or "").upper()
    if not pu:
        return None
    for fam in (families if families is not None else load_all()):
        for pat in fam.match.get("part_patterns", []):
            try:
                if re.search(pat, pu):
                    return fam
            except re.error:
                continue
    return None


def for_instance(part, override=None, families=None):
    """Familie einer IC-Instanz: Override aus project.cix (`pinmux: "<datei>.json"`)
    vor der Erkennung über den Part. Kein Treffer -> None."""
    fams = families if families is not None else load_all()
    if override:
        fam = next((f for f in fams if os.path.basename(f.path) == override), None)
        if fam:
            return fam
    return for_part(part, fams)


def function_aliases(fam, pin_names):
    """{SIGNAL -> Pin-Name am Symbol} für die eindeutigen Signale der Familie
    (`signal_ports`), deren Port das Symbol hat — in der CAD-Schreibweise des Symbols
    (PA30 wie PA030). Damit findet ein Factsheet `on_pin: "SWCLK"` den Pin „PA30“."""
    by_canon = {canon_port(n): n for n in pin_names or () if canon_port(n)}
    return {sig: by_canon[canon_port(port)] for sig, port in fam.signal_ports().items()
            if canon_port(port) in by_canon}
