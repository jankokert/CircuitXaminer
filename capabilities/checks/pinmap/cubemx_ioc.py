"""
cubemx_ioc.py - Adapter: STM32CubeMX `.ioc` -> normalisiertes McuPinConfig.

Das `.ioc` ist eine Java-Properties-Datei (`key=value`, eine je Zeile). Sonder-
zeichen sind mit Backslash maskiert (`\\:` -> `:`, `\\#` -> `#`). Für das Pin-
Mapping relevant sind:

  Mcu.CPN / Mcu.Name / Mcu.Family / Mcu.Package   -> Device-Identität
  Mcu.PinNN = <Port>                              -> Liste konfigurierter Pins
  <Port>.Signal      = <Signalname>              -> Standardname (z.B. ETH_MDIO);
                                                    `S_TIM5_CH4` -> `TIM5_CH4` (via SH.*)
  <Port>.GPIO_Label  = <user label>              -> überschreibt den Standardnamen
  <Port>.Mode        = <Peripherie-Modus>
  <Port>.PinAttribute= <Kontext>                 -> z.B. TrustZone (CortexM33S)
  RCC.HSE_VALUE / RCC.LSE_VALUE                   -> Taktquellen-Frequenzen

Virtuelle Pins (`VP_*`) werden ignoriert. Ein „Portpin" ist `P<Buchstabe><Zahl>`.
"""
import re

from . import McuPinConfig, PinCfg

_PORT = re.compile(r"^(P[A-Z]\d{1,2})")   # führender Basis-Port; CubeMX hängt Alt-Funktionen an:
#   PA13(JTMS/SWDIO), PA14(JTCK/SWCLK), PH0-OSC_IN(PH0), PC14-OSC32_IN(PC14) -> PA13/PA14/PH0/PC14


def _base_port(seg):
    """Kanonischer Portname aus einem CubeMX-Pin-Key/-Wert. 'PA13(JTMS/SWDIO)' -> 'PA13',
    'PH0-OSC_IN(PH0)' -> 'PH0', 'PA1' -> 'PA1'. Nicht-Port -> None."""
    m = _PORT.match(seg or "")
    return m.group(1) if m else None


def _unescape(s):
    # Java-Properties-Maskierung, wie CubeMX sie schreibt.
    return s.replace("\\:", ":").replace("\\#", "#").replace("\\=", "=").replace("\\\\", "\\")


def _load_props(path):
    props = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            props[key.strip()] = _unescape(val.strip())
    return props


def _signal_name(signal, props):
    """CubeMX schreibt Signale mit mehreren Betriebsarten (Timer-Kanäle u.ä.) als
    `S_<Signal>` und legt die Betriebsarten unter `SH.S_<Signal>.<n> = <Signal>,<Modus>`
    ab — unabhängig von TrustZone (gibt es auch bei STM32F4). Gemeint ist das Signal
    ohne `S_`: aus dem SH-Eintrag, sonst Präfix abschneiden. 'S_TIM5_CH4' -> 'TIM5_CH4'."""
    if not signal.startswith("S_"):
        return signal
    sh = props.get(f"SH.{signal}.0")
    if sh:
        return sh.split(",", 1)[0].strip() or signal[2:]
    return signal[2:]


def _peripheral(signal):
    # Peripherie-Cluster = Token bis zum ersten '_': ETH_MII_RX_CLK->ETH,
    # I2C1_SCL->I2C1, OCTOSPI1_IO1->OCTOSPI1, UART9_TX->UART9, ADC2_INP2->ADC2.
    return signal.split("_", 1)[0] if signal else None


def parse(path):
    props = _load_props(path)

    device = {
        "cpn": props.get("Mcu.CPN"),
        "name": props.get("Mcu.Name") or props.get("Mcu.UserName"),
        "family": props.get("Mcu.Family"),
        "package": props.get("Mcu.Package"),
    }
    fam = (device.get("family") or "")
    name = (device.get("name") or "")
    device["vendor"] = "ST" if fam.startswith("STM32") or name.startswith("STM32") else None

    # konfigurierte Ports aus Mcu.PinNN (ohne virtuelle VP_-Pins)
    configured_ports = set()
    for k, v in props.items():
        if re.match(r"^Mcu\.Pin\d+$", k):
            bp = _base_port(v)
            if bp:
                configured_ports.add(bp)

    # per-Port-Attribute einsammeln (Key wie 'PA13(JTMS/SWDIO).Signal' -> Basis-Port 'PA13')
    by_port = {}
    for k, v in props.items():
        if "." not in k:
            continue
        port_raw, attr = k.split(".", 1)
        bp = _base_port(port_raw)
        if not bp:
            continue
        by_port.setdefault(bp, {})[attr] = v

    pins = []
    for port, a in sorted(by_port.items()):
        signal = a.get("Signal")
        if not signal:
            continue                          # Port ohne Signal -> nur reserviert/GPIO-unbestimmt
        signal = _signal_name(signal, props)
        pins.append(PinCfg(
            port=port,
            signal=signal,
            label=a.get("GPIO_Label"),
            mode=a.get("Mode"),
            peripheral=_peripheral(signal),
            context=a.get("PinAttribute"),
            locked=str(a.get("Locked", "")).lower() == "true",
        ))
        configured_ports.add(port)

    def _num(key):
        try:
            return int(float(props[key])) if key in props else None
        except (ValueError, TypeError):
            return None

    clocks = {"hse_hz": _num("RCC.HSE_VALUE"), "lse_hz": _num("RCC.LSE_VALUE")}

    # Peripherie-Cluster (leichtgewichtig; für Phase-2-Prüfungen wie Bus-Vollständigkeit)
    peripherals = {}
    for k, v in props.items():
        if k.startswith("Mcu.IP") and re.match(r"^Mcu\.IP\d+$", k):
            peripherals.setdefault(v, {})
    for extra in ("ETH.MediaInterface", "I2C1.Timing"):
        if extra in props:
            ip, param = extra.split(".", 1)
            peripherals.setdefault(ip, {})[param] = props[extra]

    return McuPinConfig(
        source="cubemx",
        path=path,
        device=device,
        pins=pins,
        clocks=clocks,
        peripherals=peripherals,
        configured_ports=configured_ports,
    )
