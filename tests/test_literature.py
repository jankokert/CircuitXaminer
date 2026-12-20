"""Literatur-Katalog, Bibliothek und Bauteil-Zuordnung (capabilities/literature)."""
import pytest

import doclibrary as lib
import doclinks as links


@pytest.fixture(autouse=True)
def _cache_im_tmp(tmp_path):
    """Jeder Test mit eigenem Cache (Fingerabdrücke!) und ohne Team-Verzeichnis."""
    lib.configure(str(tmp_path / "_cache"))
    lib.set_team_dirs([])
    yield
    lib.configure(None)
    lib.set_team_dirs([])


def test_dateiname_grundname_und_revision():
    assert lib.file_name({"name": "S25FL064L", "rev": "*H"}) == "S25FL064L_Rev-H.pdf"
    assert lib.file_name({"name": "MB1677", "rev": "D-01"}) == "MB1677_Rev-D-01.pdf"
    assert lib.file_name({"name": "IEC60079-11", "type": "standard", "rev": "Ed. 7.0"}) == \
        "IEC60079-11_Ed-7.0.pdf"
    assert lib.file_name({"name": "ABS06-107-32.768kHz-T", "date": "2020-07-20"}) == \
        "ABS06-107-32.768kHz-T_2020-07-20.pdf"
    assert lib.file_name({"name": "X", "pdf": {"sha256": "9f3c1a2b77"}}) == "X_sha-9f3c1a2b.pdf"


def test_pfad_plural_ordner_ohne_unterordner(tmp_path):
    doc = {"type": "application_note", "name": "AN5711", "rev": "5"}
    assert lib.expected_path(doc, str(tmp_path)) == str(tmp_path / "application_notes" / "AN5711_Rev-5.pdf")
    assert lib.expected_path({"type": "datasheet", "name": "TLV803E", "rev": "J"}, str(tmp_path)) == \
        str(tmp_path / "datasheets" / "TLV803E_Rev-J.pdf")
    assert lib.local_path(doc, str(tmp_path)) is None


def test_ohne_online_quelle_unter_knowledge(tmp_path):
    doc = {"type": "standard", "file": "../input_dev/norm.pdf", "source": {"policy": "manual"}}
    import os
    assert lib.expected_path(doc, str(tmp_path)) == os.path.normpath(
        os.path.join(lib.KNOWLEDGE, "..", "input_dev", "norm.pdf"))
    assert lib.expected_path({"source": {"policy": "manual"}}) is None


def test_adopt_erkennt_ueber_pruefsumme(tmp_path):
    alt = tmp_path / "alt"
    alt.mkdir()
    (alt / "irgendwas.pdf").write_bytes(b"%PDF-1.7 Inhalt")
    (alt / "fremd.pdf").write_bytes(b"%PDF-1.7 anders")
    sha = lib.sha256_file(str(alt / "irgendwas.pdf"))
    cat = {"X_datasheet": {"type": "datasheet", "name": "X", "rev": "B", "pdf": {"sha256": sha}}}
    root = str(tmp_path / "lib")
    done = lib.adopt([str(alt)], cat, root)
    assert [d[0] for d in done] == ["X_datasheet"]
    assert lib.status(cat["X_datasheet"], root) == lib.PRESENT
    assert lib.adopt([str(alt)], cat, root) == []              # schon da: nichts doppelt
    cat["X_datasheet"]["pdf"]["sha256"] = "0" * 64
    assert lib.status(cat["X_datasheet"], root) == lib.MISMATCH


TLV = {"role": "product", "applies_to": [{"mpn_glob": "TLV803E*"}, {"mpn_glob": "TLV809E*"}]}
ABS_SERIE = {"role": "series", "applies_to": [{"series": "ABS06"}]}
ABS_VAR = {"role": "product", "applies_to": [{"mpn": "abs06-107-32.768khz-t"}]}
ABS_ZEICHNUNG = {"role": "drawing", "applies_to": [{"base_product": "ABS06"}]}
CAT = {"TLV803E_datasheet": TLV, "ABS06_series": ABS_SERIE, "ABS06-107_datasheet": ABS_VAR,
       "ABS06_drawing": ABS_ZEICHNUNG}


def test_ein_dokument_viele_mpns():
    for mpn in ("TLV803EA29DCKR", "TLV809EC46DBZR"):
        assert links.match(TLV, mpn) == "mpn_glob"
    assert links.match(TLV, "TLV810EA29DBZR") is None


def test_ein_bauteil_viele_dokumente_nach_rolle():
    row = {"mpn": "ABS06-107-32.768KHZ-T", "series": "ABS06", "base_product_number": "ABS06"}
    hits = links.docs_for_part([], row, CAT)
    assert [(h["key"], h["via"]) for h in hits] == [
        ("ABS06-107_datasheet", "mpn"), ("ABS06_series", "series"), ("ABS06_drawing", "base_product")]
    assert links.docs_for_part("ABS06-107-32.768KHZ-T", None, CAT)[0]["key"] == "ABS06-107_datasheet"


def test_umkehrung_dokument_zu_bauteilen():
    rows = [{"mpn": "TLV803EA29DCKR"}, {"mpn": "TPS54061DRBT"}]
    assert links.parts_for_doc(TLV, rows) == rows[:1]


def test_param_source_ueber_alle_dokumente_mit_variante():
    import bibliography
    cat = {"S_series": {"role": "series", "applies_to": [{"mpn_glob": "Q-*"}],
                        "params": {"esr": {"page": 4, "mpn_glob": "Q-2*"},
                                   "shunt_capacitance": {"page": 5}}},
           "Q_datasheet": {"role": "product", "applies_to": [{"mpn": "Q-107-T"}],
                           "params": {"load_capacitance": {"page": 2, "note": "max. 4,5 pF"}}}}
    assert bibliography.param_source("q-107-t", "load_capacitance", cat) == \
        {"cite": "Q_datasheet", "at": {"page": 2}, "note": "max. 4,5 pF"}
    assert bibliography.param_source("Q-107-T", "shunt_capacitance", cat) == \
        {"cite": "S_series", "at": {"page": 5}}                 # nur im Serien-Datenblatt
    assert bibliography.param_source("Q-107-T", "esr", cat) == \
        {"cite": "Q_datasheet", "at": {}}                       # esr gilt nur für Q-2*
    assert bibliography.param_source("Q-207-T", "esr", cat) == {"cite": "S_series", "at": {"page": 4}}
    assert bibliography.param_source("ANDERS", "esr", cat) is None


def test_validate_meldet_formfehler():
    bad = {"role": "irgendwas", "applies_to": [{"hersteller": "TI"}], "file": "x.pdf", "mpn": "X",
           "type": "datasheet", "source": {"policy": "latest"}}
    msgs = lib.validate({"X": bad, "Y": {"type": "standard", "source": {"policy": "manual"}}})
    assert any("unbekannte role" in m for m in msgs)
    assert any("unbekannter Selektor" in m for m in msgs)
    assert any("veraltetes Feld mpn" in m for m in msgs)
    assert any("file nur bei policy manual" in m for m in msgs)
    assert any("name (Grundname" in m for m in msgs)
    assert any("Y: policy manual braucht file" in m for m in msgs)
    assert any("source.url fehlt" in m for m in msgs)
    assert any("pdf.sha256 fehlt" in m for m in msgs)
    dup = {"type": "datasheet", "name": "Z", "rev": "A", "source": {"policy": "latest", "url": "u"},
           "pdf": {"sha256": "1"}}
    assert any("gleicher Dateiname" in m for m in lib.validate({"A": dup, "B": dict(dup)}))


def test_echter_katalog_ist_gueltig():
    cat = lib.load_catalog()
    assert cat and lib.validate(cat) == []


# ---------------------------------------------------------------- Download-Kern
import docfetch


def _doc(sha=None, manual=False):
    d = {"type": "datasheet", "name": "Q", "rev": "B", "pdf": {"sha256": sha} if sha else {},
         "source": {"policy": "manual"} if manual else {"policy": "latest", "url": "https://x/q.pdf"}}
    return d


def test_store_gepinnt_kandidat_kein_pdf(tmp_path):
    root = str(tmp_path)
    good = tmp_path / "a.part"
    good.write_bytes(b"%PDF-1.7 Inhalt")
    sha = lib.sha256_file(str(good))
    res = docfetch.store(_doc(sha), str(good), root)
    assert res["status"] == docfetch.OK
    assert res["path"] == str(tmp_path / "datasheets" / "Q_Rev-B.pdf")
    other = tmp_path / "b.part"
    other.write_bytes(b"%PDF-1.7 neue Revision")
    res = docfetch.store(_doc(sha), str(other), root)
    assert res["status"] == docfetch.CHANGED and "candidates" in res["path"]
    assert docfetch.candidates(_doc(sha), root) == [res["path"]]
    html = tmp_path / "c.part"
    html.write_bytes(b"<!DOCTYPE html>")
    assert docfetch.store(_doc(sha), str(html), root)["status"] == docfetch.FAILED
    assert not html.exists()


def test_archiv_quelle_zip(tmp_path):
    """ZIP mit zwei Dokumenten: das erste kommt aus dem Download, das zweite aus dem
    behaltenen Archiv; fehlendes member bzw. fehlende Datei im ZIP = Fehlschlag."""
    import zipfile
    root = str(tmp_path / "cache")
    a, b = b"%PDF-1.7 Plan A", b"%PDF-1.7 Plan B"
    zp = tmp_path / "dl.part"
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("files/a.pdf", a)
        z.writestr("files/b.pdf", b)
        z.writestr("__MACOSX/files/._a.pdf", b"xx")
    raw = zp.read_bytes()

    def doc(name, member):
        sha = lib.hashlib.sha256(name).hexdigest() if name else None
        return {"type": "reference_schematic", "name": member or "X", "rev": "A",
                "pdf": {"sha256": sha} if sha else {},
                "source": {"policy": "latest", "url": "https://x/design-files.zip", "member": member}}

    da, db = doc(a, "files/a.pdf"), doc(b, "files/b.pdf")
    assert docfetch.from_archive(db, root) is None                     # noch kein Archiv
    res = docfetch.store(da, str(zp), root)
    assert res["status"] == docfetch.OK and open(res["path"], "rb").read() == a
    assert not zp.exists() and lib.os.path.isfile(docfetch.archive_path(da, root))
    res = docfetch.from_archive(db, root)
    assert res["status"] == docfetch.OK and open(res["path"], "rb").read() == b
    assert docfetch.from_archive(doc(None, "files/fehlt.pdf"), root)["status"] == docfetch.FAILED
    zp.write_bytes(raw)
    assert docfetch.store(doc(a, None), str(zp), root)["status"] == docfetch.FAILED
    assert not zp.exists()


def test_assign_und_manuell(tmp_path):
    src = tmp_path / "irgendwo.pdf"
    src.write_bytes(b"%PDF-1.7 Inhalt")
    sha = lib.sha256_file(str(src))
    res = docfetch.assign(_doc(sha), str(src), str(tmp_path / "cache"))
    assert res["status"] == docfetch.OK and src.exists()          # Quelle bleibt
    assert docfetch.fetch(_doc(sha, manual=True))["status"] == docfetch.MANUAL


def test_lampe_und_fehlbestand(tmp_path):
    import literature_dialog as ld
    lib.configure(str(tmp_path))
    try:
        f = tmp_path / "x.pdf"
        f.write_bytes(b"%PDF-1.7 Inhalt")
        sha = lib.sha256_file(str(f))
        cat = {"Q": dict(_doc(sha), pdf={"sha256": sha, "size": 2_000_000}),
               "N": {"type": "standard", "file": "gibt/es/nicht.pdf", "source": {"policy": "manual"}}}
        assert ld.missing_summary(cat) == (1, 2_000_000, 1)
        assert ld.doc_state(cat["Q"])[0] == ld.RED
        docfetch.assign(cat["Q"], str(f))
        assert ld.doc_state(cat["Q"]) == (ld.GREEN, "vorhanden")
        assert ld.doc_state(cat["N"])[0] == ld.RED and "zuordnen" in ld.doc_state(cat["N"])[1]
        assert ld.missing_summary(cat) == (0, 0, 1)
    finally:
        lib.configure(None)


def test_move_to_team_verschiebt_und_raeumt_cache(tmp_path):
    team = tmp_path / "team"
    team.mkdir()
    lib.set_team_dirs([str(team)])
    src = tmp_path / "x.pdf"
    src.write_bytes(b"%PDF-1.7 Inhalt")
    sha = lib.sha256_file(str(src))
    doc = _doc(sha)
    docfetch.assign(doc, str(src))                              # liegt jetzt im Cache
    assert lib.find(doc)[1] == "cache"
    status, dst, _msg = lib.move_to_team(doc, "supervisor")
    assert status == "verschoben" and dst == str(team / "SUPERVISOR" / "Q_Rev-B.pdf")
    assert lib.find(doc)[1] == "team"
    assert not lib.os.path.exists(lib.expected_path(doc))     # Cache aufgeräumt
    assert lib.move_to_team(doc, "SUPERVISOR")[0] == "schon im Team"
    assert lib.move_to_team(_doc("0" * 64), "X")[0] == "fehlgeschlagen"   # keine Datei
