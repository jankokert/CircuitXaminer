#!/usr/bin/env python3
"""
partsdb/digikey_client.py

Zugang zur Digikey-API „Product Information V4“ — gemeinsam für die Anreicherung der
Bauteil-DB (skills/enrich/digikey_enrich.py) und die Preisabfrage der Kalkulation
(capabilities/pricing).

Authentifizierung: OAuth2 Client-Credentials (2-legged). Für reine Produktdaten ist kein
User-Login/Redirect nötig. Das Token ist ca. 30 Minuten gültig und wird nur im Speicher
gehalten. Zugangsdaten: partsdb/config.py.
"""
import json
import re
import time
from pathlib import Path

import requests

# Im Firmennetz signiert ein TLS-Proxy die HTTPS-Verbindungen mit einem
# eigenen Root-Zertifikat. Das liegt im Windows-Zertifikatsspeicher, nicht im
# certifi-Bundle, das requests standardmäßig nutzt - daher scheitert sonst die
# Zertifikatsprüfung. truststore lässt Python den Speicher des Betriebssystems
# verwenden. Die Prüfung bleibt damit vollständig aktiv (kein verify=False).
try:
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    print("Hinweis: 'truststore' nicht installiert. Falls die TLS-Verbindung "
          "scheitert: pip install truststore")

from partsdb.config import CredentialsMissing, get_digikey_credentials  # noqa: E402


class RateLimitReached(Exception):
    """Das Tageskontingent der API ist aufgebraucht. Kein Programmfehler,
    sondern ein erwartbarer Zustand: der Lauf wird sauber beendet und das
    bis dahin Geholte gespeichert, statt alles zu verwerfen."""


class DigikeyClient:
    def __init__(self, dump_dir: Path | None = None):
        self.client_id, self.client_secret, self.host = get_digikey_credentials()
        self.dump_dir = dump_dir
        self._token = None
        self._token_expires = 0.0

    def _get_token(self) -> str:
        if self._token and time.time() < self._token_expires - 60:
            return self._token

        resp = requests.post(
            f"{self.host}/v1/oauth2/token",
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "grant_type": "client_credentials",
            },
            timeout=30,
        )
        if resp.status_code != 200:
            # Bewusst ohne Response-Body-Dump, damit keine Credentials in Logs landen.
            raise CredentialsMissing(
                f"Digikey-Authentifizierung fehlgeschlagen (HTTP {resp.status_code}). "
                "Bitte Client-ID/Secret und ob 'Product Information V4' aktiviert ist prüfen."
            )
        data = resp.json()
        self._token = data["access_token"]
        self._token_expires = time.time() + int(data.get("expires_in", 1800))
        return self._token

    def search(self, keyword: str, limit: int = 5, filters: dict | None = None) -> dict:
        """Keyword-Suche; {} bei einem HTTP-Fehler (mit Warnung), RateLimitReached bei
        aufgebrauchtem Kontingent. Die Treffer tragen auch Preisstaffeln und Bestand
        (`ProductVariations`). `filters` = `FilterOptionsRequest` der API (z.B.
        {"SearchOptions": ["InStock"]}); höchstens 50 Treffer je Abfrage."""
        headers = {
            "Authorization": f"Bearer {self._get_token()}",
            "X-DIGIKEY-Client-Id": self.client_id,
            "X-DIGIKEY-Locale-Site": "DE",
            "X-DIGIKEY-Locale-Language": "en",
            "X-DIGIKEY-Locale-Currency": "EUR",
            "Content-Type": "application/json",
        }
        resp = requests.post(
            f"{self.host}/products/v4/search/keyword",
            headers=headers,
            json={"Keywords": keyword, "Limit": limit, "Offset": 0,
                  **({"FilterOptionsRequest": filters} if filters else {})},
            timeout=30,
        )
        if resp.status_code == 429:
            raise RateLimitReached(
                "Digikey-Rate-Limit erreicht (HTTP 429). Das Kontingent gilt pro Tag; "
                "bereits geholte Datensätze werden gespeichert, der Rest kann später "
                "nachgeholt werden."
            )
        if resp.status_code != 200:
            print(f"    WARNUNG: Suche '{keyword}' -> HTTP {resp.status_code}")
            return {}

        data = resp.json()
        if self.dump_dir:
            self.dump_dir.mkdir(parents=True, exist_ok=True)
            safe = re.sub(r"[^A-Za-z0-9_.-]", "_", keyword)
            (self.dump_dir / f"{safe}.json").write_text(
                json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        return data


def extract_products(response: dict) -> list[dict]:
    """Die v4-Antwort liefert Treffer je nach Suchart unter 'ExactMatches'
    oder 'Products'. Beides berücksichtigen, exakte Treffer zuerst."""
    products = []
    for key in ("ExactMatches", "Products"):
        value = response.get(key)
        if isinstance(value, list):
            products.extend(value)
    return products


def deepest_category(category: dict | None) -> str | None:
    """Digikey verschachtelt die Taxonomie über 'ChildCategories'.
    Für die Zuordnung ist die tiefste (spezifischste) Ebene relevant."""
    if not category:
        return None
    children = category.get("ChildCategories") or []
    if children:
        return deepest_category(children[0])
    return category.get("Name")


def digikey_params(product: dict) -> dict:
    """Digikey-Parameterliste als {ParameterText: ValueText}."""
    result = {}
    for entry in product.get("Parameters", []) or []:
        name = entry.get("ParameterText") or entry.get("Parameter")
        if name:
            result[name] = entry.get("ValueText") or entry.get("Value")
    return result
