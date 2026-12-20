"""
plugins.py - Erweiterungen der App: EINE Stelle, die sie findet und lädt.

Ein Plugin ist ein Ordner unter `plugins/` (`paths.PLUGINS`) mit der Datei
`<ordner>_plugin.py`; deren Objekt `PLUGIN` (ein `Plugin`) sagt, was es beiträgt. Der
Ordner liegt flach auf dem Suchpfad (`paths.plugin_dirs`), seine Module werden wie die
übrigen importiert (`import <modul>`).

Der Kern kennt nur diese Schnittstelle, nie ein bestimmtes Plugin. Fehlt ein Plugin
(öffentliche Fassung), läuft die App ohne dessen Beiträge — kein Fallback, keine
Platzhalter.

Beiträge heute:
  applies          fn(manifest) -> bool: gilt das Plugin für dieses Projekt? (None = immer)
                   Ein Plugin, das nicht gilt, trägt nichts bei; seine Erzeugnisse eines
                   früheren Laufs räumt der Runner über `cleanup` weg.
  steps            Prüfschritte (`checker_registry.Step`), eingeordnet über
                   `Step.before`/`Step.after` (Name eines Kern-Schritts)
  titles           Anzeigename je Checker (ergänzt `checker_registry.TITLES`)
  knowledge_files  fn(scope) -> Wissensdateien, deren Änderung einen Neulauf auslöst
                   (Stempel in check_project.knowledge_stamps; scope wie dort)
  factsheet_keys   Factsheet-Felder, aus denen die Plugin-Stufen lesen (Stempel)
  config_data      fn(manifest, xaminer_dir) -> dict: Teil der Projektdatei, an dem die
                   Plugin-Stufen hängen (Fingerabdruck in check_project.config_fingerprint)
  stages           {Stufe: Klartext} — eigene Runner-Stufen zwischen Import und Prüfung
  outputs          fn(proj_dir, project) -> {Stufe: [Dateien]}: woran der Runner sieht,
                   ob eine Stufe erzeugt ist (check_project.project_state)
  cleanup          fn(proj_dir, project): Erzeugnisse entfernen (Projekt ohne Plugin-Bezug)
  after_analysis   fn(ctx, write) -> Stufen, die fertig sind: nach der Phase „analysis“
                   (Ergebnisse schreiben, wenn `write`)
  views            fn(ctx) -> [(name, l1)]: gezeichnete Sichten der Stufe „views“; der
                   Runner rendert sie nach renderings/<Projekt>_<name>.svg
  navigator        fn(win) -> Navigator-Dock (navigator_dock._TreeDock-Unterklasse mit
                   `load_project(win)`); links als Tab, nur sichtbar, wenn `applies`
  overlays         fn(win) -> [overlays.Overlay]: Ebenen über der Zeichnung (Ansicht ▸
                   Overlays); ohne Plugin-Ebenen entfällt das Menü
  after_views      fn(ctx, drawn) -> None: nach den Sichten (`drawn` = {name: l1}, leer
                   wenn nicht neu gezeichnet), z. B. Fakten für spätere Prüfschritte
  window_setup     fn(win) -> None: beim Aufbau des Hauptfensters, an der Stelle der
                   Plugin-Menüs (zwischen „Bauteile“ und „Intern“): eigene Menüs, Seitenleiste
                   im Bestückungsplan (`plan_panel.set_side_widget`), Ebenen
                   (`assembly.overlays`, `plan_panel.add_overlay_toggle`)
  close_check      fn(win) -> bool: darf das Fenster schließen (ungespeicherte Änderungen)?
  settings_keys    {Schlüssel: Bedeutung}: eigene Schlüssel der settings.json (ergänzt
                   settings.KEYS, tests/test_settings_keys.py)
  wizard           Name des Moduls mit Beiträgen zum Assistenten „Neues Projekt“
                   (app/new_project.py; erst beim Öffnen importiert, Qt bleibt dem Runner
                   fern), jede Funktion optional: pages() -> [(Schritt, QWizardPage)] hinter „Projekt“
                   (Seite darf `skipped(state)` haben), library_lines(conv) -> [HTML] im
                   Library-Panel, probe_lines(res) -> [HTML] zur Erkennung, bom_columns
                   [(Spalte, Bedeutung)] und bom_note(state) zum Attribut-Report,
                   summary_rows(state, probe) -> [(Prüfung, Zustand, Grund)],
                   manifest_lines(state) -> Zeilen der Projektdatei, finish(state, xaminer_dir)
  options          Compile-Schalter des Plugins als Tupel in der Feldfolge von
                   `options.Option` (Verzeichnis app/options.py)
"""
import importlib
import os
from dataclasses import dataclass, field
from typing import Callable

import paths


@dataclass
class Plugin:
    name: str                                   # Kennung (= Ordnername)
    title: str                                  # Anzeigename (Hilfe/Über)
    steps: list = field(default_factory=list)
    titles: dict = field(default_factory=dict)
    knowledge_files: Callable = None
    factsheet_keys: tuple = ()                  # Factsheet-Felder, die die Plugin-Stufen lesen
    applies: Callable = None
    config_data: Callable = None
    stages: dict = field(default_factory=dict)
    outputs: Callable = None
    cleanup: Callable = None
    after_analysis: Callable = None
    views: Callable = None
    after_views: Callable = None
    navigator: Callable = None
    overlays: Callable = None
    window_setup: Callable = None
    close_check: Callable = None
    settings_keys: dict = field(default_factory=dict)
    options: list = field(default_factory=list)
    wizard: str = None                          # Modulname, siehe oben

    def active(self, manifest):
        return self.applies is None or bool(self.applies(manifest))


_LOADED = None


def load():
    """Alle vorhandenen Plugins (geladen beim ersten Aufruf, danach zwischengespeichert)."""
    global _LOADED
    if _LOADED is None:
        _LOADED = []
        for d in paths.plugin_dirs():
            mod = importlib.import_module(os.path.basename(d) + "_plugin")
            _LOADED.append(mod.PLUGIN)
    return _LOADED


def active(manifest):
    """Plugins, die für dieses Projekt gelten."""
    return [p for p in load() if p.active(manifest)]


def overlays(win):
    """Overlay-Ebenen aller Plugins für das Hauptfenster, in Ladereihenfolge."""
    return [ov for p in load() if p.overlays for ov in p.overlays(win)]


def factsheet_keys():
    """Factsheet-Felder aller Plugins (Stempel der Plugin-Stufen), in fester Reihenfolge."""
    return list(dict.fromkeys(k for p in load() for k in p.factsheet_keys))


def knowledge_files(scope):
    """Wissensdateien aller Plugins für den Neulauf-Stempel."""
    return [f for p in load() if p.knowledge_files for f in p.knowledge_files(scope)]


def settings_keys():
    """settings.json-Schlüssel aller Plugins."""
    return {k: v for p in load() for k, v in p.settings_keys.items()}


def options():
    """Compile-Schalter aller Plugins."""
    return [o for p in load() for o in p.options]


def wizard_parts():
    """Beiträge aller Plugins zum Assistenten „Neues Projekt“ (Module), in Ladereihenfolge."""
    return [importlib.import_module(p.wizard) for p in load() if p.wizard]
