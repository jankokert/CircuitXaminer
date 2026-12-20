#!/usr/bin/env python3
"""
partsdb/config.py

Zugangsdaten für die Lieferanten-APIs (Digikey, Nexar/Octopart), je Benutzer:

    credentials.json im Benutzerordner (%APPDATA%, partsdb.userdirs.roaming)

    {"digikey": {"client_id": "…", "client_secret": "…", "environment": "production"},
     "nexar":   {"client_id": "…", "client_secret": "…"}}

Die Datei liegt außerhalb von Repo und Projekt (auch die EXE findet sie) und wird in der
App gepflegt: Bauteile ▸ Lieferanten-Zugänge … Für Skripte gehen die Umgebungsvariablen
DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET / DIGIKEY_ENV der Datei vor.

Credentials tauchen bewusst nirgends im Code oder in Logausgaben auf.
"""
import json
import os
from pathlib import Path

from partsdb import userdirs

SUPPLIERS = ("digikey", "nexar")          # Blöcke der Datei

# Digikey trennt Sandbox und Produktion über unterschiedliche Hosts.
API_HOSTS = {
    "production": "https://api.digikey.com",
    "sandbox": "https://sandbox-api.digikey.com",
}


class CredentialsMissing(SystemExit):
    """Zugangsdaten fehlen oder sind unbrauchbar. Als SystemExit beendet das ein Skript
    mit der Meldung; die App fängt die Ausnahme und zeigt sie an."""


def credentials_path() -> Path:
    return userdirs.roaming() / "credentials.json"


def load_credentials() -> dict:
    """Alle gespeicherten Zugangsdaten {Lieferant: {…}}; {} wenn die Datei fehlt."""
    path = credentials_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise CredentialsMissing(f"{path} ist nicht lesbar: {e}")
    return data if isinstance(data, dict) else {}


def save_credentials(data: dict) -> None:
    """Zugangsdaten schreiben (atomar); leere Felder und leere Blöcke fallen weg."""
    keep = {}
    for supplier, block in (data or {}).items():
        block = {k: str(v).strip() for k, v in (block or {}).items() if str(v or "").strip()}
        if block:
            keep[supplier] = block
    path = credentials_path()
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def get_digikey_credentials() -> tuple[str, str, str]:
    """Liefert (client_id, client_secret, api_host); CredentialsMissing mit einer
    verständlichen Meldung, wenn die Zugangsdaten fehlen."""
    stored = load_credentials().get("digikey") or {}
    client_id = (os.environ.get("DIGIKEY_CLIENT_ID") or stored.get("client_id") or "").strip()
    client_secret = (os.environ.get("DIGIKEY_CLIENT_SECRET")
                     or stored.get("client_secret") or "").strip()
    environment = os.environ.get("DIGIKEY_ENV") or stored.get("environment") or "production"

    if not client_id or not client_secret:
        raise CredentialsMissing(
            "Digikey-Zugangsdaten fehlen.\n"
            "Bitte in der App unter Bauteile ▸ Lieferanten-Zugänge … eintragen\n"
            "oder die Umgebungsvariablen DIGIKEY_CLIENT_ID und DIGIKEY_CLIENT_SECRET setzen."
        )
    if environment not in API_HOSTS:
        raise CredentialsMissing(
            f"Unbekannte environment '{environment}' (erlaubt: {list(API_HOSTS)})")
    return client_id, client_secret, API_HOSTS[environment]
