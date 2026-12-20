"""Jeder Schlüssel, den die App in settings.json schreibt, steht in settings.KEYS."""
import os
import re
import subprocess
import sys

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
sys.path.insert(0, APP)

import plugins  # noqa: E402
import settings  # noqa: E402

# Konstanten, die einen Schlüssel der settings.json benennen (Kommentar „settings.json“
# oder Name *_KEY / _SETTING_*), und Literale in settings.get/put/update.
CONST = re.compile(r'^(\w*KEY\w*|_SETTING\w*)\s*=\s*"([a-z_]+)"', re.M)
CALL = re.compile(r'settings\.(?:get|put|update)\(\s*"([a-z_]+)"')
INTERNAL = re.compile(r'(?<![.\w])(?:get|put|update)\(\s*"([a-z_]+)"')


def _used_keys():
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=os.path.dirname(APP),
                           capture_output=True, text=True).stdout.split()
    keys = set()
    for f in files:
        if not f.startswith(("app/", "plugins/")):
            continue
        src = open(os.path.join(os.path.dirname(APP), f), encoding="utf-8").read()
        if "settings" not in src:
            continue
        keys |= set(CALL.findall(src))
        keys |= {v for _, v in CONST.findall(src) if "settings" in src}
        if f == "app/settings.py":
            keys |= set(INTERNAL.findall(src))
    return keys


def test_alle_schluessel_gebucht():
    # FLOAT_KEY u. ä. sind Ziele im Eigenschaften-Panel, keine settings.json-Schlüssel
    not_settings = {"assembly_floating", "_ex_bom"}
    unknown = _used_keys() - set(settings.KEYS) - set(plugins.settings_keys()) - not_settings
    assert not unknown, f"in settings.KEYS nachtragen: {sorted(unknown)}"


def test_get_put_update(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert settings.get("part_tint", {}) == {}
    settings.update("part_tint", glow=True)
    settings.update("part_tint", cover=False)
    assert settings.get("part_tint", {}) == {"glow": True, "cover": False}
    settings.put("dark_mode", "kaputt")
    assert settings.get("part_tint", []) == []          # falscher Typ -> Standard
    settings.put("part_tint", None)
    assert settings.get("part_tint") is None


def test_plan_fenster_vorgabe_eigenes_fenster(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert settings.load_assembly_window() == (True, None)          # Vorgabe
    settings.put("assembly_window", {"open": False, "geometry": ""})  # alter Eintrag
    assert settings.load_assembly_window()[0] is True
    settings.save_assembly_window(False, b"abc")                     # ausdrücklich zurückgeholt
    assert settings.load_assembly_window() == (False, b"abc")
