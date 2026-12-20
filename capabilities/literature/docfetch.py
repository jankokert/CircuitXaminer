"""
docfetch.py - Dokumente des Literatur-Katalogs vom Hersteller laden (ohne Qt).

Lädt `source.url` eines Katalog-Eintrags, prüft, dass wirklich ein PDF kommt (Hersteller
liefern bei Fehlern gern eine HTML-Seite mit Status 200), rechnet dabei die sha256 und legt
die Datei ab:

- gepinnte Revision (`doclibrary.same_document`: gleiche Datei, gleicher Text oder gleiche
  Dokumentnummer + Seitenzahl) -> an ihren Platz im Cache (OK).
- sonst                                     -> der Hersteller liefert eine andere Datei
  (neue Revision oder neu erzeugt): als **Kandidat** nach `<Cache>/candidates/
  <name>_<sha8>.pdf`, der gepinnte Platz bleibt leer (CHANGED). Übernehmen ist ein
  bewusster Schritt (Konzept: docs/literatur-verwaltung-konzept.md, Überwachung).
- kein PDF / HTTP-Fehler                     -> FAILED mit Meldung.
- Zeitüberschreitung / Verbindung abgewiesen -> BLOCKED: manche Hersteller (ST, ADI)
  beantworten Skript-Anfragen nicht; die App lädt diese dann über die Browser-Engine
  (`app/literature_dialog.py`), `store()` legt das Ergebnis genauso ab.

**Archiv-Quellen:** Manche Hersteller liefern ein Dokument nur in einem ZIP (z.B. die
Design-Dateien eines Referenzdesigns). Dann nennt `source.member` den Pfad der PDF im
Archiv unter `source.url`; `store` erkennt das ZIP am Inhalt und holt die PDF heraus. Das
Archiv bleibt kurz im Cache (`ARCHIVE_MAX_AGE_S`), damit weitere Einträge aus derselben
ZIP es nicht erneut laden (`from_archive`).

Netz über `truststore` (Firmen-TLS-Interception, wie die Digikey-Anreicherung).

Kommandozeile:
    python capabilities/literature/docfetch.py [--all | <Schlüssel> …]   fehlende laden
"""
import os
import shutil
import sys
import tempfile
import time
import urllib.parse
import zipfile

import doclibrary

OK, CHANGED, FAILED, BLOCKED, MANUAL = "ok", "abweichend", "fehlgeschlagen", "blockiert", "manuell"

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/130.0 Safari/537.36 CircuitXaminer")
TIMEOUT = (10, 20)                       # (Verbindung, Lesen) in s
CANDIDATES = "candidates"
ARCHIVES = "archives"                    # unter download_dir: zuletzt geladene ZIP-Archive
# So lange (s) gilt ein geladenes Archiv als frisch: weitere Einträge derselben ZIP werden
# daraus abgelegt statt neu geladen; danach (und beim nächsten Laden) kommt es neu.
ARCHIVE_MAX_AGE_S = 3600


def member(doc):
    """Pfad der PDF im ZIP-Archiv der Quelle (`source.member`) oder None."""
    return ((doc or {}).get("source") or {}).get("member") or None


def archive_path(doc, root=None):
    """Ablage des Archivs einer Archiv-Quelle: <Cache>/.download/archives/<Dateiname der URL>."""
    url = doclibrary.online_url(doc) or ""
    name = doclibrary.slug(os.path.basename(urllib.parse.urlparse(url).path)) or "archiv.zip"
    return os.path.join(download_dir(root), ARCHIVES, name)


def _extract(doc, zip_path, root=None):
    """`source.member` aus dem Archiv in eine eigene Zwischendatei -> Pfad (wirft _Fail)."""
    name = member(doc)
    if not name:
        raise _Fail("Antwort ist ein ZIP-Archiv, der Katalog nennt keine Datei darin (source.member)")
    try:
        with zipfile.ZipFile(zip_path) as z:
            data = z.read(name)
    except KeyError:
        raise _Fail(f"{name} fehlt im Archiv (Hersteller hat es umgebaut?)") from None
    except zipfile.BadZipFile:
        raise _Fail("Archiv ist beschädigt") from None
    fd, tmp = tempfile.mkstemp(suffix=".part", dir=download_dir(root))
    with os.fdopen(fd, "wb") as out:
        out.write(data)
    return tmp


def from_archive(doc, root=None):
    """Archiv-Eintrag aus dem eben geladenen Archiv ablegen, ohne neuen Download.
    -> Ergebnis wie `store`, oder None (keine Archiv-Quelle / kein frisches Archiv)."""
    if not member(doc):
        return None
    p = archive_path(doc, root)
    try:
        if time.time() - os.path.getmtime(p) > ARCHIVE_MAX_AGE_S:
            return None
    except OSError:
        return None
    try:
        return store(doc, _extract(doc, p, root), root)
    except _Fail as e:
        return {"status": FAILED, "path": None, "sha256": None, "message": str(e)}


def candidate_path(doc, sha, root=None):
    """Ablage einer abweichenden Datei (neue Revision?) neben dem Cache-Bestand."""
    stem = doclibrary.slug(doc.get("name") or "unbenannt")
    return os.path.join(root or doclibrary.library_dir(), CANDIDATES, f"{stem}_{sha[:8]}.pdf")


def candidates(doc, root=None):
    """Bereits abgelegte Kandidaten eines Dokuments (Pfade)."""
    d = os.path.join(root or doclibrary.library_dir(), CANDIDATES)
    stem = doclibrary.slug(doc.get("name") or "unbenannt") + "_"
    try:
        return sorted(os.path.join(d, f) for f in os.listdir(d) if f.startswith(stem))
    except OSError:
        return []


def store(doc, tmp_path, root=None):
    """Heruntergeladene Datei prüfen und ablegen (verschiebt `tmp_path`).
    -> {status, path, sha256, message}. Ein ZIP (Archiv-Quelle) wird als Archiv behalten
    und `source.member` daraus abgelegt."""
    with open(tmp_path, "rb") as fh:
        head = fh.read(5)
    if head[:4] == b"PK\x03\x04":
        try:
            pdf = _extract(doc, tmp_path, root)
        except _Fail as e:
            _rm(tmp_path)
            return {"status": FAILED, "path": None, "sha256": None, "message": str(e)}
        arch = archive_path(doc, root)
        os.makedirs(os.path.dirname(arch), exist_ok=True)
        try:
            os.replace(tmp_path, arch)               # gleiche Platte (beide im Cache)
        except OSError:
            _rm(tmp_path)
        return store(doc, pdf, root)
    if head != b"%PDF-":
        os.remove(tmp_path)
        return {"status": FAILED, "path": None, "sha256": None,
                "message": "Antwort ist kein PDF (vermutlich eine Hinweis- oder Anmeldeseite)"}
    fp = doclibrary.fingerprint(tmp_path)
    sha = fp["sha256"]
    pinned = (doc.get("pdf") or {}).get("sha256")
    how = doclibrary.same_document(doc, fp)
    if how or not pinned:
        dst, status = doclibrary.expected_path(doc, root), OK
        msg = ("geladen" if how == "sha" else
               f"geladen ({doclibrary.SAME_LABELS[how]})" if how else "geladen (Katalog ohne Prüfsumme)")
    else:
        dst, status = candidate_path(doc, sha, root), CHANGED
        msg = ("Hersteller liefert eine andere Datei als die gepinnte Revision — als "
               "Kandidat abgelegt (neue Revision?)")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        if os.path.splitdrive(os.path.abspath(tmp_path))[0] == os.path.splitdrive(os.path.abspath(dst))[0]:
            os.replace(tmp_path, dst)                 # atomar, überschreibt („erneut laden“)
        else:
            shutil.copyfile(tmp_path, dst)
            os.remove(tmp_path)
    except OSError as e:                              # z.B. Ziel im PDF-Viewer geöffnet
        _rm(tmp_path)
        return {"status": FAILED, "path": None, "sha256": sha,
                "message": f"Ablegen fehlgeschlagen ({e.strerror or e}) — Datei geöffnet?"}
    return {"status": status, "path": dst, "sha256": sha, "message": msg}


def assign(doc, src_path, root=None):
    """Eine vorhandene Datei (z.B. Norm, Kundenunterlage, Download aus dem Browser) dem
    Eintrag zuordnen: Kopie prüfen und ablegen wie ein Download (`store`)."""
    fd, tmp = tempfile.mkstemp(suffix=".part", dir=download_dir(root))
    os.close(fd)
    shutil.copyfile(src_path, tmp)
    return store(doc, tmp, root)                     # ohne Online-Quelle: Ziel = `file:` unter knowledge/


def _session():
    import requests
    try:
        import truststore
        truststore.inject_into_ssl()
    except ImportError:
        pass
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT,
                      "Accept": "application/pdf,text/html;q=0.9,*/*;q=0.8"})
    return s


def fetch(doc, root=None, session=None, progress=None, cancelled=None):
    """Ein Dokument laden. `progress(geladen, gesamt|None)` wird beim Lesen gerufen,
    `cancelled()` -> True bricht ab. -> {status, path, sha256, message}."""
    if doclibrary.is_manual(doc):
        return {"status": MANUAL, "path": None, "sha256": None,
                "message": "keine Online-Quelle — Datei von Hand zuordnen"}
    url = doclibrary.online_url(doc)
    if not url:
        return {"status": FAILED, "path": None, "sha256": None, "message": "keine URL im Katalog"}
    res = from_archive(doc, root)
    if res:
        return res
    import requests
    session = session or _session()
    fd, tmp = tempfile.mkstemp(suffix=".part", dir=download_dir(root))
    try:
        with os.fdopen(fd, "wb") as out, session.get(url, stream=True, timeout=TIMEOUT,
                                                     allow_redirects=True) as r:
            if r.status_code != 200:
                raise _Fail(f"HTTP {r.status_code}")
            total = int(r.headers.get("Content-Length") or 0) or None
            done = 0
            for block in r.iter_content(1 << 16):
                if cancelled and cancelled():
                    raise _Fail("abgebrochen")
                out.write(block)
                done += len(block)
                if progress:
                    progress(done, total)
        return store(doc, tmp, root)
    except (requests.Timeout, requests.ConnectionError) as e:
        _rm(tmp)
        return {"status": BLOCKED, "path": None, "sha256": None,
                "message": f"Hersteller antwortet nicht auf direkte Anfragen ({type(e).__name__})"}
    except _Fail as e:
        _rm(tmp)
        return {"status": FAILED, "path": None, "sha256": None, "message": str(e)}
    except Exception as e:                                # Netz, Platte: als Meldung zurück
        _rm(tmp)
        return {"status": FAILED, "path": None, "sha256": None,
                "message": f"{type(e).__name__}: {e}"}


class _Fail(Exception):
    pass


def download_dir(root=None):
    """Zwischenablage laufender Downloads (im Cache, damit das Ablegen atomar bleibt)."""
    d = os.path.join(root or doclibrary.library_dir(), ".download")
    os.makedirs(d, exist_ok=True)
    return d


def _rm(path):
    try:
        os.remove(path)
    except OSError:
        pass


def main(argv):
    catalog = doclibrary.load_catalog()
    keys = list(catalog) if (not argv or argv == ["--all"]) else argv
    session = _session()
    for key in keys:
        doc = catalog.get(key)
        if doc is None:
            print(f"  {key}: nicht im Katalog")
            continue
        if doclibrary.status(doc) == doclibrary.PRESENT:
            continue
        res = fetch(doc, session=session)
        print(f"  {res['status']:15s} {key}: {res['message']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
