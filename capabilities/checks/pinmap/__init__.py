"""
pinmap - Format-Adapter für MCU-/IC-Pin-Konfigurationsdateien (vendor-agnostisch).

Der `mcu_pin_mapping_check`-Kern arbeitet NICHT auf herstellerspezifischen Dateien,
sondern auf einem normalisierten Zwischenmodell `McuPinConfig`. Je Werkzeug/
Hersteller ein schlanker Adapter, der seine Kodierung auf dieses Modell abbildet:

  - STM32CubeMX `.ioc`   -> cubemx_ioc.parse   (implementiert)
  - (später) andere Hersteller -> eigener Adapter, Kern bleibt unverändert

Registry: Datei-Endung -> parse-Funktion. `parse(path)` wählt den Adapter.
"""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class PinCfg:
    """Ein konfigurierter Pin der MCU (eine Zeile im Pin-Mapping)."""
    port: str                         # kanonischer Portname, z.B. "PA1"
    signal: str                       # Standard-/Signalname, z.B. "ETH_MII_RX_CLK"
    label: Optional[str] = None       # user label (überschreibt den Standardnamen), optional
    mode: Optional[str] = None        # Peripherie-Modus (MII, I2C, Asynchronous …)
    peripheral: Optional[str] = None  # abgeleitetes Peripherie-Cluster, z.B. "ETH", "I2C1"
    context: Optional[str] = None     # z.B. TrustZone-Kontext (CortexM33S/NS)
    locked: bool = False

    @property
    def expected_net(self) -> str:
        """Erwarteter Schaltplan-Netzname: user label falls gesetzt, sonst Standardname."""
        return self.label or self.signal


@dataclass
class McuPinConfig:
    """Normalisiertes, herstellerunabhängiges Pin-Mapping einer MCU."""
    source: str                       # "cubemx" …
    path: str
    device: dict = field(default_factory=dict)   # {cpn, name, family, package, vendor}
    pins: list = field(default_factory=list)     # list[PinCfg] (nur echte Portpins mit Signal)
    clocks: dict = field(default_factory=dict)   # {hse_hz, lse_hz, …}
    peripherals: dict = field(default_factory=dict)  # {IP-Name: {param: wert}}
    configured_ports: set = field(default_factory=set)  # alle konfigurierten Portnamen (inkl. ohne Signal)


# ---------------------------------------------------------------- Registry
def _cubemx(path):
    from . import cubemx_ioc
    return cubemx_ioc.parse(path)


PARSERS = {".ioc": _cubemx}          # Datei-Endung -> Adapter
TOOLS = {".ioc": "STM32CubeMX"}      # Datei-Endung -> Werkzeug (Anzeige in der App)


def tools_text():
    """Unterstützte Werkzeuge für Texte der App: 'STM32CubeMX (.ioc)'."""
    return ", ".join(f"{t} ({e})" for e, t in TOOLS.items())


def file_filter():
    """Dateifilter für die Auswahl einer Pin-Konfiguration (alle Adapter + je Werkzeug)."""
    pats = " ".join(f"*{e}" for e in PARSERS)
    per_tool = ";;".join(f"{t} (*{e})" for e, t in TOOLS.items())
    return f"Pin-Konfiguration ({pats});;{per_tool};;Alle Dateien (*)"


def parse(path):
    """Pin-Konfig über die Datei-Endung an den passenden Adapter geben."""
    import os
    ext = os.path.splitext(path)[1].lower()
    if ext not in PARSERS:
        raise ValueError(f"Kein Pin-Mapping-Adapter für '{ext}' (bekannt: {sorted(PARSERS)})")
    return PARSERS[ext](path)
