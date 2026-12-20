"""
ex_bom.py - Die Ex-BOM: welche Bauteile Ex-relevant sind, als Design-Intent des Projekts.

Die Ex-BOM ist FÜHREND. Sie liegt als `ex_bom.csv` im xaminer-Ordner (neben
`project.cix`), wird in der App gepflegt und sagt je RefDes, welche Ex-Rolle es hat:

  ja    eigensicherheitsrelevantes Bauteil
  docu  zum Verständnis behalten (Trafo, Isolator …)

`con` (Grenzklemme) steht bewusst NICHT in der Ex-BOM — Grenzklemmen ergeben sich aus
den Ex-Interfaces der Projektdatei (`intrinsic_safety.interfaces[].members`).

Die Ex-BOM ist ein Override über den Schaltplan. Dort ist die Kennzeichnung führend
(„Ex-relevant — nicht ändern", z. B. ein gestrichelter Kreis); eine Ex-Prüfung
gleicht sie gegen die Ex-BOM ab. CAD-Attribut `Ex` und Attribut-Report laufen aus:
fehlen sie, ist das kein Befund. Beim ersten Befüllen (`seed_from_sheets`) zählt der
Kreis; das Attribut nur noch, wo der Kunde keine Kennzeichnung kennt oder es `docu` sagt.

Die Ex-BOM führt KEINE Bauteilbezeichnung — die steht im Schaltplan, eine Kopie hier
wäre redundant und veraltet. Eine Spalte `Bauteil` aus älteren Dateien wird beim Lesen
ignoriert und beim nächsten Speichern entfernt (`has_legacy_columns`).

Gibt es keine `ex_bom.csv`, bleibt alles wie bisher (Attribut/Report/Kreis) — die
Ex-BOM ist eine Schicht darüber, kein Pflicht-Input.

CSV-Format (Kopfzeile, Reihenfolge der Spalten egal, `,` oder `;` als Trenner):
  RefDes, Ex, Bemerkung
"""
from refsort import refdes_key                    # natürliche RefDes-Ordnung
import csv
import os

FILE_NAME = "ex_bom.csv"
TYPES = ("ja", "docu")
COLUMNS = ("RefDes", "Ex", "Bemerkung")

# Schlüssel, unter dem der Runner die geladene Ex-BOM an `ex_spec` hängt. Darüber
# erreicht sie jeden Baupfad (build_exbd und Plugins), ohne dass jede
# Signatur einen weiteren Parameter bekommt.
SPEC_KEY = "_ex_bom"


# Anforderung „beim nächsten Lauf aus dem Schaltplan anlegen“. Setzt der Assistent für
# neue Projekte (dort gibt es noch keinen Import); der erste Lauf des Runners löst sie
# ein und löscht die Datei wieder.
SEED_MARKER = ".ex_bom_seed"


def request_seed(xaminer_dir):
    with open(os.path.join(xaminer_dir, SEED_MARKER), "w", encoding="utf-8") as fh:
        fh.write("Ex-BOM beim nächsten Lauf aus dem Schaltplan anlegen.\n")


def seed_requested(xaminer_dir):
    return bool(xaminer_dir) and os.path.isfile(os.path.join(xaminer_dir, SEED_MARKER))


def clear_seed_request(xaminer_dir):
    try:
        os.remove(os.path.join(xaminer_dir, SEED_MARKER))
    except OSError:
        pass


def path(xaminer_dir):
    return os.path.join(xaminer_dir, FILE_NAME)


def exists(xaminer_dir):
    return bool(xaminer_dir) and os.path.isfile(path(xaminer_dir))


def natural_key(rd):
    """Sortierschlüssel C2 < C10 < R1 — die zentrale Ordnung aus refsort."""
    return refdes_key(rd)


def load(xaminer_dir):
    """{RefDes: {"ex", "note"}} oder None, wenn es keine Ex-BOM gibt.
    Zeilen mit unbekanntem Ex-Typ werden übergangen (und stehen in `invalid`)."""
    if not exists(xaminer_dir):
        return None
    return read(path(xaminer_dir))


def _rows(csv_path):
    with open(csv_path, encoding="utf-8-sig", newline="") as fh:
        text = fh.read()
    delim = ";" if text.split("\n", 1)[0].count(";") > text.split("\n", 1)[0].count(",") else ","
    return csv.DictReader(text.splitlines(), delimiter=delim)


def has_legacy_columns(xaminer_dir):
    """True, wenn die Ex-BOM Spalten führt, die es nicht mehr gibt (z. B. `Bauteil`)."""
    if not exists(xaminer_dir):
        return False
    head = {(k or "").strip().lower() for k in (_rows(path(xaminer_dir)).fieldnames or ())}
    return bool(head - {c.lower() for c in COLUMNS})


def read(csv_path):
    rows = _rows(csv_path)
    out = {}
    for r in rows:
        low = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        rd = low.get("refdes")
        ex = low.get("ex", "").lower()
        if not rd or ex not in TYPES:
            continue
        out[rd] = {"ex": ex, "note": low.get("bemerkung", "")}
    return out


def save(xaminer_dir, bom):
    """Ex-BOM schreiben (sortiert nach RefDes, UTF-8 mit BOM — öffnet sauber in Excel)."""
    with open(path(xaminer_dir), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(COLUMNS)
        for rd in sorted(bom, key=natural_key):
            e = bom[rd]
            w.writerow([rd, e.get("ex", ""), e.get("note", "")])


def fingerprint_data(bom):
    """Nur die rechenrelevanten Teile (RefDes -> Ex) für den Build-Fingerabdruck;
    die Bemerkung ändert kein Ergebnis."""
    return {rd: e["ex"] for rd, e in sorted((bom or {}).items())}


# ---------------------------------------------------------------- Befüllen
def _marking_known(l1):
    """Kennt das Blatt eine grafische Ex-Kennzeichnung (Library-Konvention `ex_marker`)?"""
    mk = l1.get("ex_markers") or {}
    return bool(mk.get("label") or mk.get("n_circles"))


def marking_known(sheets):
    """Trägt irgendein Blatt eine grafische Ex-Kennzeichnung? Dann lässt sich die
    Ex-BOM daraus anlegen."""
    return any((l1.get("ex_markers") or {}).get("n_circles")
               for l1 in (sheets or {}).values())


def seed_from_sheets(sheets):
    """Erste Ex-BOM aus dem heutigen Stand des Schaltplans. Die Kennzeichnung (Kreis)
    ist führend: gekennzeichnet -> `ja`. Das Attribut zählt nur noch, wo es mehr sagt
    als ein Kreis (`docu`) oder wo der Kunde keine Kennzeichnung kennt. Die ursprüngliche
    Aussage aus dem CAD (`ex_orig`) zählt, nicht eine schon angewandte Ex-BOM."""
    marking = any(_marking_known(l1) for l1 in (sheets or {}).values())
    bom = {}
    for l1 in (sheets or {}).values():
        for c in list(l1.get("components", [])) + list(l1.get("test_points", [])):
            rd = c.get("refdes")
            attr = c["ex_orig"] if "ex_orig" in c else c.get("ex")
            if attr == "docu":
                ex = "docu"
            elif marking:
                ex = "ja" if c.get("ex_marked") else None
            else:
                ex = attr
            if rd and ex in TYPES:
                bom.setdefault(rd, {"ex": ex, "note": ""})
    return bom


def missing_refs(bom, sheets):
    """RefDes der Ex-BOM, die es im Schaltplan (Bauteile + Testpunkte) nicht mehr gibt —
    natürlich sortiert. Fehlende Attribute zählen NICHT, nur das Bauteil selbst."""
    seen = {c.get("refdes") for l1 in (sheets or {}).values()
            for c in list(l1.get("components", [])) + list(l1.get("test_points", []))}
    return sorted((rd for rd in (bom or {}) if rd not in seen), key=refdes_key)


# ---------------------------------------------------------------- Anwenden
def declared_terminals(ex_spec):
    """Interface-Mitglieder aus der Projektdatei (die bleiben Grenzklemmen)."""
    return {rd for iface in ((ex_spec or {}).get("interfaces") or [])
            for rd in (iface.get("members") or []) if rd}


def apply_to_items(items, bom, declared=()):
    """Ex-BOM auf Bauteil-/Testpunkt-Dicts anwenden. Idempotent: der Wert aus dem CAD
    wird beim ersten Mal in `ex_orig`/`ex_orig_source` gesichert und jede Anwendung
    rechnet von dort. `bom is None` (keine Ex-BOM) stellt den CAD-Wert wieder her.

    Grenzklemmen (`con` aus dem CAD, erklärte Interface-Mitglieder) bleiben unberührt —
    sie gehören den Ex-Interfaces, nicht der Ex-BOM. Gibt die Zahl geänderter Einträge."""
    n = 0
    for c in items or ():
        rd = c.get("refdes")
        if not rd:
            continue
        if "ex_orig" not in c:
            c["ex_orig"], c["ex_orig_source"] = c.get("ex"), c.get("ex_source")
        orig, orig_src = c["ex_orig"], c["ex_orig_source"]
        if bom is None or orig == "con" or rd in declared:
            ex, src = orig, orig_src
        elif rd in bom:
            ex, src = bom[rd]["ex"], "exbom"
        else:
            ex, src = None, None                       # nicht in der Ex-BOM = nicht Ex
        if (c.get("ex"), c.get("ex_source")) != (ex, src):
            n += 1
        c["ex"], c["ex_source"] = ex, src
        if "ex_relevant" in c or "kind" in c:
            c["ex_relevant"] = (ex == "ja")
    return n


def apply_to_sheets(sheets, ex_spec):
    """Ex-BOM aus `ex_spec[SPEC_KEY]` auf alle Blatt-L1 (Bauteile + Testpunkte)."""
    bom = (ex_spec or {}).get(SPEC_KEY)
    declared = declared_terminals(ex_spec)
    n = 0
    for l1 in (sheets or {}).values():
        n += apply_to_items(l1.get("components", []), bom, declared)
        n += apply_to_items(l1.get("test_points", []), bom, declared)
    return n
