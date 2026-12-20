"""
doclibrary.py - Katalog und Bibliothek der Literatur: EINE Stelle für „wo liegt Dokument X?“.

Zwei Teile (Konzept: docs/literatur-verwaltung-konzept.md):

- **Katalog** `knowledge/documents.yaml` (versioniert, klein; private Teile aus Plugins
  und je Kunde kommen dazu, s. `catalog_files`): je Zitierschlüssel die
  Metadaten, der Grundname (`name:`), die Bezugsquelle (`source:`), die Identität der
  gepinnten Datei (`pdf:` sha256/Größe/Seiten) und die Zuordnung zu Bauteilen
  (`role:`/`applies_to:`, s. doclinks).
- **Dateien** (nicht versioniert, groß): Dokumente mit Online-Quelle im Cache, je Benutzer
  lokal unter `library` im Benutzerordner (%LOCALAPPDATA%, partsdb.userdirs) (Ort per `configure` änderbar);
  Dokumente ohne Online-Quelle (`policy: manual`, z.B. Normen, Kundenunterlagen) unter
  knowledge/ an ihrem `file:` (gitignored).

Im Cache wird der Pfad **abgeleitet**, nie gespeichert — Ordner je Dokumentart im Plural,
Datei = Grundname + Revision:

    <Cache>/datasheets/TLV803E_Rev-J.pdf            (Normen: _Ed-<Ausgabe>, ohne Revision
    <Cache>/application_notes/AN5711_Rev-5.pdf       das Datum, ohne beides sha-<8 Zeichen>)

Die App identifiziert eine Datei ausschließlich über den Katalog (Schlüssel + sha256);
der Dateiname ist nur für Menschen lesbar gemacht.

Kommandozeile:
    python capabilities/literature/doclibrary.py status [--team <Ordner>]   Bestand gegen den Katalog
    python capabilities/literature/doclibrary.py adopt <Ordner>…  vorhandene PDFs per sha256
                                                                   erkennen und einsortieren
"""
import glob
import hashlib
import json
import os
import re
import shutil
import sys

import yaml

LITERATURE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(LITERATURE))
KNOWLEDGE = os.path.join(REPO, "knowledge")
CATALOG = os.path.join(KNOWLEDGE, "documents.yaml")


# Bezugsquelle: latest = URL liefert stets die neueste Revision (Normalfall),
# fixed = URL ist an diese Revision gebunden, manual = kein Download (lizenziert/intern).
POLICIES = ("latest", "fixed", "manual")

_dir = None


def configure(path):
    """Ort der Bibliothek setzen (die App: aus settings.json). None/leer = Standardort."""
    global _dir, _FP
    _dir = path or None
    _FP = None                                       # Fingerabdrücke liegen im Cache


def library_dir():
    if _dir:
        return _dir
    from partsdb import userdirs
    return str(userdirs.local(create=False) / "library")


def catalog_files():
    """Alle Teile des Katalogs: der allgemeine `knowledge/documents.yaml`, dazu je Plugin
    `plugins/<name>/knowledge/documents.yaml` (z.B. lizenzierte Normen) und je Kunde
    `knowledge/customers/<kunde>_documents.yaml` (Kundenunterlagen). Plugin- und
    Kundenteile gehen nicht in die öffentliche Fassung; fehlt eine Datei, fehlt nur ihr
    Teil. `file:` gilt in jedem Teil relativ zu knowledge/."""
    return ([CATALOG]
            + sorted(glob.glob(os.path.join(REPO, "plugins", "*", "knowledge", "documents.yaml")))
            + sorted(glob.glob(os.path.join(KNOWLEDGE, "customers", "*_documents.yaml"))))


def _load_part(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = yaml.load(fh, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def load_catalog(path=None):
    """Katalog laden (Zitierschlüssel -> Eintrag): alle Teile aus `catalog_files`, bzw.
    nur die Datei `path`. Fehlt oder klemmt ein Teil: er fehlt ({} ohne jeden Teil)."""
    out = {}
    for p in ([path] if path else catalog_files()):
        out.update(_load_part(p))
    return out


# ---------------------------------------------------------------- Ablage
# Ordner je Dokumentart (Plural); unbekannte Art: <type>s.
FOLDERS = {"datasheet": "datasheets", "application_note": "application_notes",
           "reference_schematic": "reference_schematics", "standard": "standards"}


def slug(text):
    """Dateinamen-tauglich: Buchstaben, Ziffern, '.' und '-' bleiben, alles andere wird '-'
    ('*H' -> 'H', 'D-01' -> 'D-01', '7.0' -> '7.0', '32.768kHz' bleibt)."""
    return re.sub(r"[^A-Za-z0-9.\-]+", "-", str(text)).strip("-.")


def folder(doc):
    t = doc.get("type") or "other"
    return FOLDERS.get(t, f"{slug(t)}s")


def is_manual(doc):
    """Ohne Online-Quelle (lizenziert/intern): liegt unter knowledge/ an `file:`."""
    return ((doc or {}).get("source") or {}).get("policy") == "manual"


def rev_tag(doc):
    """Revisionsteil des Dateinamens: Rev-<Rev> (Normen: Ed-<Ausgabe>), ohne Revision das
    Datum, ohne beides sha-<8>; None, wenn nichts davon bekannt ist."""
    rev = doc.get("rev")
    if rev and slug(rev):
        if doc.get("type") == "standard":
            return "Ed-" + slug(re.sub(r"^\s*Ed(ition)?\.?\s*", "", str(rev), flags=re.I))
        return "Rev-" + slug(rev)
    if doc.get("date") and slug(doc["date"]):
        return slug(doc["date"])
    sha = (doc.get("pdf") or {}).get("sha256")
    return f"sha-{sha[:8]}" if sha else None


def file_name(doc):
    """Dateiname im Cache: <Grundname>_<Revisionsteil>.pdf, z.B. TLV803E_Rev-J.pdf.
    Der Grundname (`name:`, bei Datenblättern der MPN-Grundname) plus Revision hält
    Dokumente und Revisionen kollisionsfrei nebeneinander."""
    stem, tag = slug(doc.get("name") or "unbenannt"), rev_tag(doc)
    return f"{stem}_{tag}.pdf" if tag else f"{stem}.pdf"


def expected_path(doc, root=None):
    """Wo die Datei liegt bzw. hingehört: Dokumente mit Online-Quelle im Cache
    (<Cache>/<Ordner>/<Dateiname>), solche ohne (`policy: manual`) unter knowledge/
    an ihrem `file:` (nicht versioniert, *.pdf gitignored). None, wenn ein manuelles
    Dokument keinen `file:` hat."""
    if is_manual(doc):
        return os.path.normpath(os.path.join(KNOWLEDGE, doc["file"])) if doc.get("file") else None
    return os.path.join(root or library_dir(), folder(doc), file_name(doc))


def local_path(doc, root=None):
    """Pfad der lokal vorhandenen Datei (Team-Verzeichnis vor Cache bzw. knowledge/) oder
    None."""
    hit = find(doc, root)
    return hit[0] if hit else None


def online_url(doc):
    """Hersteller-Link (für Öffnen ohne lokale Datei); None bei `policy: manual`."""
    src = (doc or {}).get("source") or {}
    if src.get("policy") == "manual":
        return None
    return src.get("url") or None


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- Bestand
PRESENT, MISSING, MISMATCH, UNPINNED = "vorhanden", "fehlt", "abweichend", "ohne Prüfsumme"


def status(doc, root=None):
    """Zustand der Datei eines Eintrags: vorhanden (gleiches Dokument, s. `same_document`)
    / fehlt / abweichend (am erwarteten Platz liegt eine andere Datei) / ohne Prüfsumme
    (Katalog kennt keine)."""
    hit = find(doc, root)
    if not hit:
        return MISSING
    if not (doc.get("pdf") or {}).get("sha256"):
        return UNPINNED
    return PRESENT if hit[2] else MISMATCH


# ---------------------------------------------------------------- Fingerabdruck
# Dieselbe Revision kommt nicht immer als dieselbe Datei: TI hängt einen regelmäßig neu
# erzeugten Anhang (Gehäuse-/Bestelldaten mit Erzeugungsdatum) an, andere Bezugsquellen
# bauen die PDF anders zusammen (gemessen 2026-10-19: TLV803E, TPS388C0, S25FL064L).
# Deshalb drei Stufen, die erste passende gilt:
#   sha     dieselbe Datei
#   text    derselbe Text auf allen Seiten (pdf.text_sha256)
#   doc_id  Dokumentnummer (+ Revision) auf den ersten Seiten und gleiche Seitenzahl
SAME_LABELS = {"sha": "identisch", "text": "gleicher Inhalt, andere Datei",
               "doc_id": "gleiche Revision, anderer Druck"}
FINGERPRINTS = ".fingerprints.json"
_FP = None                                          # Pfad -> Fingerabdruck (+ mtime/Größe)


def _fp_file():
    return os.path.join(library_dir(), FINGERPRINTS)


def _fp_cache():
    global _FP
    if _FP is None:
        try:
            with open(_fp_file(), encoding="utf-8") as fh:
                _FP = json.load(fh)
        except (OSError, ValueError):
            _FP = {}
    return _FP


def _fp_save():
    try:
        os.makedirs(library_dir(), exist_ok=True)
        with open(_fp_file(), "w", encoding="utf-8") as fh:
            json.dump(_FP or {}, fh, ensure_ascii=False)
    except OSError:
        pass


def text_fingerprint(path):
    """(text_sha256, Seitenzahl, Kopftext) einer PDF; Kopftext = erste drei und letzte
    Seite, für Dokumentnummer und Revision."""
    import pymupdf
    pymupdf.TOOLS.mupdf_display_errors(False)        # Warnungen (3D-Annotationen …) nicht ausgeben
    with pymupdf.open(path) as d:
        pages = [pg.get_text() for pg in d]
    text = "\n".join(pages)
    head = "\n".join(pages[:3] + pages[-1:])[:40000]
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), len(pages), head


def fingerprint(path):
    """Fingerabdruck einer Datei {sha256, text_sha256, pages, head}, zwischengespeichert
    im Cache (nach Pfad, Änderungszeit und Größe)."""
    st = os.stat(path)
    key = os.path.normcase(os.path.abspath(path))
    cache = _fp_cache()
    fp = cache.get(key)
    if not fp or fp.get("mtime") != st.st_mtime_ns or fp.get("size") != st.st_size:
        try:
            tsha, pages, head = text_fingerprint(path)
        except Exception:                            # kaputte/verschlüsselte PDF: nur Datei
            tsha, pages, head = None, None, ""
        fp = {"mtime": st.st_mtime_ns, "size": st.st_size, "sha256": sha256_file(path),
              "text_sha256": tsha, "pages": pages, "head": head}
        cache[key] = fp
        _fp_save()
    return fp


def same_document(doc, fp):
    """Ist die Datei mit Fingerabdruck `fp` das gepinnte Dokument des Eintrags?
    -> 'sha' | 'text' | 'doc_id' | None (Stufen s. oben)."""
    pdf = doc.get("pdf") or {}
    if pdf.get("sha256") and fp.get("sha256") == pdf["sha256"]:
        return "sha"
    if pdf.get("text_sha256") and fp.get("text_sha256") == pdf["text_sha256"]:
        return "text"
    doc_id, pages, head = doc.get("doc_id"), pdf.get("pages"), fp.get("head") or ""
    if doc_id and pages and fp.get("pages") == pages and \
            re.search(rf"(?<![A-Za-z0-9]){re.escape(str(doc_id))}(?![A-Za-z0-9])", head):
        rev = str(doc.get("rev") or "")
        if not rev or str(doc_id).endswith(rev) or \
                re.search(rf"Rev(?:ision)?\.?\s*{re.escape(rev)}(?![A-Za-z0-9])", head):
            return "doc_id"
    return None


# ---------------------------------------------------------------- Team-Verzeichnis
# Datenblatt-Verzeichnis eines Projekts im SVN (project.cix `inputs: datasheets:`), von
# Kollegen ohne App gepflegt: Gruppenordner (Gruppe des Bauteilagenten, GROSS) mit
# <Grundname>_Rev-<Rev>.pdf, nicht Verbautes unter `_Archiv`. Die App liest es vor dem
# Cache und erkennt die Dateien am Inhalt, nicht am Namen.
_team = []
_team_files = None                                   # Dateiliste, bis refresh()


def set_team_dirs(dirs):
    """Team-Verzeichnisse des geöffneten Projekts setzen (leer = keins)."""
    global _team
    _team = [d for d in (dirs or []) if d]
    refresh()


def refresh():
    """Team-Verzeichnis beim nächsten Zugriff neu einlesen (nach Verschieben, „Prüfen“)."""
    global _team_files
    _team_files = None


def team_dirs():
    return list(_team)


def team_files():
    """PDFs im Team-Verzeichnis: Wurzel und genau eine Ordnerebene, ohne `_…`/`.…`
    (Archiv, SVN). Einmal eingelesen bis `refresh()`."""
    global _team_files
    if _team_files is not None:
        return list(_team_files)
    out = []
    for base in _team:
        try:
            entries = sorted(os.scandir(base), key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            if e.name.startswith(("_", ".")):
                continue
            if e.is_file() and e.name.lower().endswith(".pdf"):
                out.append(e.path)
            elif e.is_dir():
                try:
                    out += sorted(f.path for f in os.scandir(e.path)
                                  if f.is_file() and f.name.lower().endswith(".pdf"))
                except OSError:
                    pass
    _team_files = out
    return list(out)


def find(doc, root=None):
    """Wo liegt das Dokument? -> (Pfad, Ort, Stufe) oder None. Ort = 'team' | 'cache' |
    'lokal' (knowledge/, ohne Online-Quelle); Stufe = same_document(), None heißt: am
    erwarteten Platz liegt eine andere Datei."""
    if not isinstance(doc, dict):
        return None
    for p in team_files():
        how = same_document(doc, fingerprint(p))
        if how:
            return p, "team", how
    p = expected_path(doc, root)
    if p and os.path.isfile(p):
        return p, ("lokal" if is_manual(doc) else "cache"), same_document(doc, fingerprint(p))
    return None


def team_path(doc, folder, team=None):
    """Ziel eines Dokuments im Team-Verzeichnis: <Team>/<ORDNER>/<Standardname>."""
    return os.path.join(team or _team[0], str(folder).upper(), file_name(doc))


def move_to_team(doc, folder, team=None):
    """Dokument aus dem Cache ins Team-Verzeichnis verschieben (Ordner = Gruppe des
    Bauteilagenten, GROSS; Standardname). Kopiert, prüft die Kopie am Inhalt und entfernt
    erst dann die Cache-Datei; liegt es dort schon, wird nur der Cache aufgeräumt.
    Committen macht der Benutzer (SVN fasst die App nicht an).
    -> (Status, Ziel, Meldung); Status 'verschoben' | 'schon im Team' | 'fehlgeschlagen'."""
    hit = find(doc)
    if not hit:
        return "fehlgeschlagen", None, "keine Datei vorhanden"
    src, where, _how = hit
    if where == "team":
        return "schon im Team", src, "liegt bereits im Team-Verzeichnis"
    if where != "cache":
        return "fehlgeschlagen", None, "nur Dokumente aus dem Cache (keine ohne Online-Quelle)"
    dst = team_path(doc, folder, team)
    if os.path.exists(dst) and not same_document(doc, fingerprint(dst)):
        return "fehlgeschlagen", dst, "am Ziel liegt schon eine andere Datei"
    if not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        refresh()
        if not same_document(doc, fingerprint(dst)):
            os.remove(dst)
            return "fehlgeschlagen", None, "Kopie ließ sich nicht bestätigen"
    try:
        os.remove(src)
    except OSError as e:
        return "verschoben", dst, f"im Team; Cache-Datei bleibt ({e.strerror or e} — geöffnet?)"
    return "verschoben", dst, "verschoben"


def team_unknown(catalog):
    """PDFs im Team-Verzeichnis, die zu keinem Katalog-Eintrag gehören (Arbeitsliste für
    die Aufnahme in den Katalog)."""
    return [p for p in team_files()
            if not any(same_document(d, fingerprint(p)) for d in catalog.values())]


def adopt(dirs, catalog=None, root=None):
    """Vorhandene PDFs (z.B. alte Downloads) am Inhalt (`same_document`) den Katalog-Einträgen zuordnen und
    an ihren Platz in der Bibliothek kopieren. Liefert [(key, quelle, ziel)] der kopierten
    Dateien; bereits vorhandene Ziele bleiben unberührt."""
    catalog = load_catalog() if catalog is None else catalog
    done = []
    for base in dirs:
        for dirpath, _dirs, files in os.walk(base):
            for name in files:
                if not name.lower().endswith(".pdf"):
                    continue
                src = os.path.join(dirpath, name)
                fp = fingerprint(src)
                key = next((k for k, d in catalog.items() if same_document(d, fp)), None)
                if not key:
                    continue
                dst = expected_path(catalog[key], root)
                if not dst or os.path.isfile(dst):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
                done.append((key, src, dst))
    return done


# ---------------------------------------------------------------- Katalog-Prüfung
def validate(catalog):
    """Formfehler im Katalog als Liste lesbarer Meldungen (leer = in Ordnung)."""
    import doclinks
    out = []
    for key, doc in catalog.items():
        if not doc.get("type"):
            out.append(f"{key}: type fehlt")
        if "mpn" in doc:
            out.append(f"{key}: veraltetes Feld mpn (ersetzt durch applies_to)")
        src = doc.get("source") or {}
        if src.get("policy") == "manual":
            if not doc.get("file"):
                out.append(f"{key}: policy manual braucht file (Pfad unter knowledge/)")
        else:
            if "file" in doc:
                out.append(f"{key}: file nur bei policy manual (sonst liegt die Datei im Cache)")
            if not doc.get("name"):
                out.append(f"{key}: name (Grundname für den Dateinamen) fehlt")
        if src.get("policy") not in POLICIES:
            out.append(f"{key}: source.policy muss eins von {POLICIES} sein")
        elif src.get("policy") != "manual" and not src.get("url"):
            out.append(f"{key}: source.url fehlt")
        if not (doc.get("pdf") or {}).get("sha256"):
            out.append(f"{key}: pdf.sha256 fehlt")
        out += [f"{key}: {m}" for m in doclinks.validate_entry(doc)]
    seen = {}
    for key, doc in catalog.items():
        p = expected_path(doc)
        if p and os.path.normcase(p) in seen:
            out.append(f"{key}: gleicher Dateiname wie {seen[os.path.normcase(p)]} ({os.path.basename(p)})")
        elif p:
            seen[os.path.normcase(p)] = key
    return out


def main(argv):
    if "--team" in argv:                             # status --team <Ordner>
        i = argv.index("--team")
        set_team_dirs([argv[i + 1]])
        argv = argv[:i] + argv[i + 2:]
    cmd = argv[0] if argv else "status"
    catalog = load_catalog()
    if cmd == "status":
        print(f"Cache: {library_dir()}" + (f" · Team: {', '.join(team_dirs())}" if team_dirs() else ""))
        for key, doc in catalog.items():
            hit = find(doc)
            if hit:
                where = f"{hit[1]}: {hit[0]}" + (f" ({SAME_LABELS[hit[2]]})" if hit[2] else "")
            else:
                where = f"fehlt -> {expected_path(doc)}"
            print(f"  {status(doc):15s} {key:22s} {where}")
        for p in team_unknown(catalog):
            print(f"  nicht katalogisiert: {p}")
        for m in validate(catalog):
            print(f"  Katalog: {m}")
        return 0
    if cmd == "adopt" and len(argv) > 1:
        done = adopt(argv[1:], catalog)
        for key, src, dst in done:
            print(f"  {key}: {src} -> {dst}")
        print(f"{len(done)} Datei(en) einsortiert.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
