"""
config_props.py - Konfiguration einer Instanz und Steckerbelegung als Abschnitte
(`inspector_model.Group`, ohne Qt).

Konfiguration = Betriebsmodi (Auswahl aus dem Factsheet, `modes:`) einer Instanz der
Projektdatei. Jede Zeile trägt ihr Ziel in der Projektdatei
(`instances.<RefDes>.modes.<Modus>.choice`) und den Pfad ihrer Notiz (note/rationale).
Ohne Modi entsteht KEIN Abschnitt — auch nicht, wenn die Instanz in der Projektdatei
steht. Analoge Parameter (`analog_config:`) sind Rechnungen (Abschnitt „Rechnungen“).
"""
from __future__ import annotations

from inspector_model import Field, Group, Target, group, ro

PROJECT = "project"                                   # Ablage: die Projektdatei


def option_labels(fs, mode_id) -> dict:
    """{Option: Zusatztext} für eine Modus-Auswahl — die Spannung, die eine Option an
    einem Pin erzeugt (`provides_rail:` mit `when_mode` genau dieses Modus), z.B.
    VOS0 -> „VCAP 1,35 V“. Nur, was das Factsheet hergibt; sonst kein Zusatz."""
    out = {}
    for pr in (fs or {}).get("provides_rail") or ():
        wm = pr.get("when_mode") or {}
        if pr.get("v_nom") is None or set(wm) != {mode_id}:
            continue
        v = f"{float(pr['v_nom']):g}"
        v = v if "." in v or "e" in v else v + ".0"        # 1 -> 1,0 (wie 1,35/1,2)
        txt = f"{pr.get('pin', '?')} {v} V".replace(".", ",")
        opt = str(wm[mode_id])
        out[opt] = f"{out[opt]}, {txt}" if opt in out else txt
    return out


def _noted(dv) -> bool:
    """Steht zur Entscheidung schon eine Notiz (note/rationale)?"""
    return isinstance(dv, dict) and bool(dv.get("note") or dv.get("rationale"))


def _with_msg(tip, msg):
    return (tip + "\n\n" + msg).strip() if msg else tip


def mode_fields(refdes, fs, declared, status) -> list[Field]:
    """Je Modus (Factsheet zuerst, dann nur deklarierte) eine Auswahl. `declared` =
    `instances.<RefDes>.modes`, `status` = {Modus: (Stufe, Symbol, Meldung)}."""
    meta = {m.get("mode_id"): m for m in (fs.get("modes") or []) if m.get("mode_id")}
    out = []
    for mid in dict.fromkeys(list(meta) + list(declared or {})):
        dv = declared.get(mid)
        choice = dv.get("choice") if isinstance(dv, dict) else dv
        _lvl, symb, msg = status.get(mid, ("", "", ""))
        out.append(Field(
            mid, choice, kind="enum", options=tuple(meta.get(mid, {}).get("options") or ()),
            labels=option_labels(fs, mid), status=symb,
            tip=_with_msg((meta.get(mid, {}).get("description") or "").strip(), msg),
            target=Target(PROJECT, ("instances", refdes, "modes", mid, "choice")),
            note=("instances", refdes, "modes", mid), noted=_noted(dv)))
    return out


def config_group(refdes, inst, fs, mode_status=None) -> Group | None:
    """Abschnitt „Konfiguration“ einer Instanz; None ohne Modi."""
    if not isinstance(inst, dict):
        return None
    return group("config", "Konfiguration",
                 mode_fields(refdes, fs or {}, inst.get("modes") or {}, mode_status or {}))


def connector_group(connector, entry_text) -> Group:
    """Abschnitt „Steckerbelegung“ eines Steckers: Zuordnung zur Belegungsliste
    (`entry_text`, None = keine) mit Zuordnen/Ändern und Entfernen."""
    fields = [ro("Prüfung gegen", entry_text or "— (nicht zugeordnet)"),
              Field("Ändern …" if entry_text else "Zuordnen …", kind="button",
                    action="pinout.edit", arg=connector)]
    if entry_text:
        fields.append(Field("Entfernen", kind="button", action="pinout.remove", arg=connector))
    return group("connector", "Steckerbelegung", fields)
