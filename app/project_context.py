"""
project_context.py - Der Projekt-Kontext eines Prüflaufs: EIN Objekt statt zwanzig
lokaler Variablen im Runner.

`check_project.run` baut ihn nach dem Import (oder aus dem Cache) und reicht ihn an
jeden Schritt der Checker-Liste (`checker_registry.STEPS`). Darin steht alles, was ein
Checker lesen darf:

  Eingaben     proj_dir, project, manifest, instances, conv, ex_spec, exbom,
               schematic_path, schematic_format, csv_path, pin_maps
  Modell       sheets (L1 je Blatt), refdes_sheet, model (globales Netzmodell, darf
               None sein), g2 (L2-Graph, darf None sein), layout() (Bestückungsplan,
               darf None sein)
  Ergebnisse   data[<Schlüssel>] — Zwischenergebnisse der Schritte, die spätere
               Schritte oder der Report brauchen (dividers, levels, domains …)
  Befunde      findings — kanonisch (findings.py), in Laufreihenfolge
  Kanäle       channels — Index der wiederholten Blätter (channels.py); `instances` ist
               auf die Kanäle verteilt (U7 aus project.cix -> U7A … U7D), `add` fasst
               gleiche Befunde aller Kanäle einer Vorlage zusammen (fold_channels)

Factsheets werden je Instanz EINMAL geladen (`factsheet(ic)`); die Schleife „alle
Instanzen mit Factsheet-Abschnitt X“ steht genau einmal (`instances_with`).
"""

import os
import re
import json

import build_layout
import channels as channelslib
import findings as findingslib
import project_file


def resolve_input(xaminer_dir, p):
    """Deklarierten Input-Pfad -> absoluter Pfad. Relativ wird gegen den
    xaminer-Ordner aufgelöst, absolut unverändert übernommen. Keine SVN-Revision."""
    if not p:
        return None
    p = os.path.expanduser(str(p))
    return os.path.abspath(p if os.path.isabs(p) else os.path.join(xaminer_dir, p))


class ProjectContext:
    def __init__(self, *, proj_dir, project, manifest, conv, ex_spec, exbom, schematic_path,
                 csv_path, pin_maps, sheets, refdes_sheet, model, g2, gate,
                 factsheet_dir, repo, model_path, load_factsheet, progress=None,
                 schematic_format=None):
        self.proj_dir = proj_dir
        self.project = project
        self.manifest = manifest or {}
        self.is_ex = project_file.is_ex(self.manifest)     # Nicht-Ex: Ex-Schritte ruhen
        # Kanäle: Instanz unter dem Vorlagen-RefDes gilt für jeden Kanal (channels.py)
        self.channels = channelslib.index(sheets)
        self.instances = channelslib.expand_instances(
            self.manifest.get("instances", {}) or {}, sheets, self.channels)
        self.conv = conv
        self.ex_spec = ex_spec
        self.exbom = exbom
        self.schematic_path = schematic_path
        self.schematic_format = schematic_format          # schematic_source.TYPES-Schlüssel
        self.csv_path = csv_path
        self.pin_maps = list(pin_maps or [])
        self.sheets = sheets
        self.refdes_sheet = refdes_sheet
        self.model = model
        self.g2 = g2
        self.gate = gate
        self.factsheet_dir = factsheet_dir
        self.repo = repo
        self._model_path = model_path
        self._load_factsheet = load_factsheet
        self._progress = progress
        self._fs_cache = {}
        self.data = {}
        self.findings = []
        self.confirmations = []                   # level OK, getrennt (findings.split_confirmations)
        self.calcs = []                           # Rechnungen (calcengine.Instance.to_dict)

    # ------------------------------------------------------------------ Laufzeit
    def progress(self, msg, frac=None):
        if self._progress:
            self._progress(msg, frac)

    def warn(self, msg):
        """Nicht-fatales Problem eines Prüfschritts: erscheint im Report unter den
        Datenquellen. Eigener Schlüssel `run_warnings` — er gilt nur für DIESEN Lauf und
        geht nicht in den Import-Stempel (sonst stünde ein längst behobener Fehler in
        jedem späteren Lauf aus dem Cache wieder im Report)."""
        self.gate.setdefault("run_warnings", []).append(msg)

    def add(self, items, checker, **defaults):
        """Befunde kanonisch machen und anhängen; Bestätigungen (level OK) landen
        getrennt in `confirmations`. Gleiche Befunde aller Kanäle einer Blatt-Vorlage
        werden hier — zentral, für jeden Schritt — zu einem zusammengefasst. Gibt die
        normalisierten Befunde zurück."""
        found, conf = findingslib.split_confirmations(
            self.fold(findingslib.normalize(items, checker, **defaults)))
        self.findings += found
        self.confirmations += conf
        return found

    def fold(self, items):
        """Befunde wiederholter Blätter zur Vorlage zusammenfassen (findings.fold_channels)."""
        return findingslib.fold_channels(items, self.channels)

    def add_calcs(self, calcs, sheet=None):
        """Rechnungen eines Prüfschritts ablegen (-> reports/<Projekt>_calcs.json). Eine
        Kennung (vorlage@RefDes) gilt einmal; `sheet` = Blatt des Haupt-Bauteils."""
        seen = {c["id"] for c in self.calcs}
        for c in calcs or ():
            if c["id"] not in seen:
                seen.add(c["id"])
                self.calcs.append({**c, "sheet": c.get("sheet") or sheet})

    def layout(self):
        """Layout-Modell des Bestückungsplans (`import_L1/<Projekt>_layout.json`,
        docs/layout-schema.md) oder None ohne Layout — einmal je Lauf gelesen."""
        if "_layout" not in self.__dict__:
            self._layout = None
            if (self.manifest.get("inputs") or {}).get("layout"):
                path = build_layout.model_path(
                    os.path.join(self.proj_dir, project_file.IMPORT_L1), self.project)
                if os.path.isfile(path):
                    with open(path, encoding="utf-8") as fh:
                        self._layout = json.load(fh)
        return self._layout

    def findings_of(self, checker):
        return [f for f in self.findings if f.get("checker") == checker]

    def write_model(self):
        """Netzmodell zurück auf die Platte (nach Ergänzungen wie FUNC-Ebene/Potentiale)."""
        if self.model is not None and self._model_path:
            with open(self._model_path, "w", encoding="utf-8") as fh:
                json.dump(self.model, fh, ensure_ascii=False, indent=1)

    # ------------------------------------------------------------------ Instanzen
    def factsheet_path(self, ic):
        name = (self.instances.get(ic) or {}).get("factsheet")
        return os.path.join(self.factsheet_dir, name) if name else None

    def factsheet(self, ic):
        """Geladenes Factsheet der Instanz oder None (nicht deklariert/nicht vorhanden)."""
        if ic not in self._fs_cache:
            p = self.factsheet_path(ic)
            self._fs_cache[ic] = (self._load_factsheet(p)
                                  if p and os.path.isfile(p) else None)
        return self._fs_cache[ic]

    def modes(self, ic):
        """Erklärter Design-Intent der Instanz: {Modus: choice}."""
        raw = (self.instances.get(ic) or {}).get("modes", {}) or {}
        return {k: (v.get("choice") if isinstance(v, dict) else v) for k, v in raw.items()}

    def ordering(self, ic):
        """Erkannte Bestellschlüssel-Optionen der Instanz ({Option: Wert|None}) aus dem
        Muster ihres Factsheets — Kandidaten wie überall (part_pattern.candidates: Kunden-
        Override, Library-Name). Ohne Factsheet/Treffer leer."""
        import part_pattern
        fs = self.factsheet(ic) or {}
        comp = next((c for c in (self.sheets.get(self.refdes_sheet.get(ic)) or {})
                     .get("components", []) if c.get("refdes") == ic), None)
        if not comp or not fs.get("part_number"):
            return {}
        try:
            opts = part_pattern.resolve_options(fs.get("part_options"))
        except part_pattern.PatternError:
            return {}
        for _src, cand in part_pattern.candidates(comp):
            m = part_pattern.match(fs["part_number"], opts, cand)
            if m:
                return m["options"]
        return {}

    def package(self, ic):
        """Gehäuse der Instanz laut Bestellschlüssel (Bedeutung der Option `package`,
        z. B. „UFQFPN“) oder None ohne Factsheet/Treffer."""
        import part_pattern
        fs = self.factsheet(ic) or {}
        found = self.ordering(ic)
        if not found:
            return None
        opts = part_pattern.resolve_options(fs.get("part_options"))
        return next((d["value_meaning"] for d in part_pattern.describe(fs["part_number"], opts, found)
                     if d["name"] == "package"), None)

    def instances_with(self, *keys, need_sheet=True):
        """(ic, spec, factsheet, blatt) aller Instanzen, deren Factsheet mindestens
        einen der Abschnitte `keys` hat (ohne keys: alle mit Factsheet)."""
        for ic, spec in self.instances.items():
            fs = self.factsheet(ic)
            if fs is None or (keys and not any(fs.get(k) for k in keys)):
                continue
            sheet = self.refdes_sheet.get(ic)
            if need_sheet and sheet is None:
                continue
            yield ic, spec or {}, fs, sheet

    def net_scope(self, ic):
        """Globales Netzmodell, ohne Modell das Blatt der Instanz (gleiche Form)."""
        if self.model is not None:
            return self.model
        return self.sheets.get(self.refdes_sheet.get(ic)) or {}

    # ------------------------------------------------------------------ Blätter
    def svg_names(self):
        """{Blatt-Label: SVG-Dateiname} — exakt die Namen der Renderings."""
        return {label: f"{self.project}_{re.sub(r'[^\w.-]', '_', label)}.svg"
                for label in self.sheets}
