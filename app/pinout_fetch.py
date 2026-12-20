"""
pinout_fetch.py - Pinning der Halbleiter eines Projekts online holen (EasyEDA/LCSC) und im
Puffer der Bauteil-DB ablegen (`part_pinouts`). Die Rohdaten urteilen nicht: geprüft wird
gegen die Pins im Factsheet. Ein abgelegter Stand gilt als ungeprüft, bis er ins Factsheet
übernommen bzw. mit ihm abgeglichen und vermerkt ist (--reviewed).

    .venv\\Scripts\\python.exe app\\pinout_fetch.py <xaminer-Ordner> [--refresh] [--limit N]
    .venv\\Scripts\\python.exe app\\pinout_fetch.py [<xaminer-Ordner>] --mpn S4X8BSRP … [--refresh]
    .venv\\Scripts\\python.exe app\\pinout_fetch.py --unreviewed          ungeprüfte Stände
    .venv\\Scripts\\python.exe app\\pinout_fetch.py --show S4X8BSRP       Rohdaten je Anschluss + Factsheet
    .venv\\Scripts\\python.exe app\\pinout_fetch.py --reviewed S4X8BSRP   Stand als geprüft vermerken

Mehrere Varianten bei der Quelle (unvollständige MPN): gewählt wird die mit der
Gehäusefamilie des Library-Footprints (nur mit Projekt bekannt).

Schon abgelegte MPNs (auch „nicht gefunden“) werden übersprungen, außer mit --refresh.
Die Quelle sperrt nach einigen Dutzend Abrufen: der Lauf bricht dann ab und setzt beim
nächsten Aufruf fort (gespeichert ist jeder Abruf einzeln).
"""
import argparse
import sys

import paths  # noqa: F401  (Suchpfade, erster App-Import)
import conventions

KINDS = {"IC", "SEMI"}


def project_mpns(source) -> dict:
    """{MPN: Gehäusefamilie der Library oder None} der Halbleiter des Projekts. Die MPN
    legt zuerst das Bauteil selbst fest (`partmap.instance_mpn`: MPN-Attribut im
    Schaltplan, `part_mpns` der Projektdatei, Override der Konvention), sonst das
    verknüpfte Library-Teil."""
    import partsdb
    import packages
    import partmap
    import query
    import check_project
    _model, sheets, _how = query.load(source)
    manifest = check_project.load_project(source)["manifest"]
    conv = conventions.load(manifest.get("conventions"))
    customer = conventions.customer_of(manifest.get("conventions"))
    partmap.use_conventions(manifest.get("conventions"))
    partmap.use_part_mpns(manifest.get("part_mpns"))
    rules = packages.compile_footprint_rules(conv.footprint_rules() if conv else [])
    comps = [c for l1 in sheets.values() for c in l1.get("components", [])
             if c.get("kind") in KINDS and c.get("part") and not c.get("sheet_block")]
    out = {}
    for c in sorted(comps, key=lambda c: c["part"]):
        res = partsdb.resolve_library_part(c["part"], customer) or {}
        mpn = partmap.instance_mpn(c) or (res.get("row") or {}).get("mpn")
        if not mpn:
            continue
        lib = res.get("library") or {}
        fp = (packages.from_footprint(lib.get("footprint"), lib.get("pin_count"), rules)
              or packages.from_standard_name(c["part"]))
        if out.get(mpn) is None:
            out[mpn] = (fp or {}).get("family")
    return out


def buffer_state(recs: list[dict], source: str) -> tuple[str, bool]:
    """Klartext des Puffer-Stands einer MPN für eine Quelle und ob schon abgerufen
    (Dialog Bauteile ▸ Pinning online holen, Eigenschaften-Abschnitt „Pinning“)."""
    from partsdb.cli import pinout_unreviewed
    rec = next((r for r in recs if r.get("source") == source), None)
    if rec is None:
        return "—", False
    if rec.get("status") != "ok":
        return f"nicht gefunden ({rec.get('fetched')})", True
    state = ("ungeprüft" if not rec.get("reviewed_checksum") else
             "geändert seit Abgleich" if pinout_unreviewed(rec) else "geprüft")
    return f"{rec.get('package') or '?'}, abgerufen {rec.get('fetched')} · {state}", True


def variant_filter(family):
    """Variante der Quelle nur mit derselben Gehäusefamilie wie die Library."""
    import packages
    if not family:
        return None
    def ok(name):
        pk = packages.from_standard_name(name)
        return bool(pk and pk.get("family") and packages.family_compatible(pk["family"], family))
    return ok


def show(mpn) -> None:
    """Rohdaten des Puffers je Gehäuse-Anschluss (über die Lage der Pads, nicht die Nummern
    der Quelle) neben dem Bonding im Factsheet — Vorlage für die Übernahme."""
    import footprint_geometry
    import packages
    import part_pattern
    import project_probe
    import checker_registry
    from partsdb.cli import get_pinouts, pinout_unreviewed
    from paths import FACTSHEETS
    recs = [r for r in get_pinouts(mpn) if r["status"] == "ok"]
    if not recs:
        print(f"{mpn}: kein Online-Pinning im Puffer")
    for r in recs:
        state = ("ungeprüft" if not r.get("reviewed_checksum") else
                 "geändert seit Abgleich" if pinout_unreviewed(r) else f"geprüft {r.get('reviewed')}")
        print(f"{mpn} · {r['source']} {r.get('source_id') or ''} · Gehäuse {r.get('package')} · "
              f"abgerufen {r['fetched']} · {state}")
        pk = packages.from_standard_name(r.get("package")) or {}
        tm = footprint_geometry.terminal_map(pk.get("family"), pk.get("pins"), r.get("pads") or [])
        if tm:
            for pad, term in sorted(tm.items(), key=lambda x: (x[1] == "tab", len(x[1]), x[1])):
                lab = "Lasche" if term == "tab" else f"Pin {term}"
                print(f"  {lab:8} {r['pins'].get(pad) or '-':12} (Pad {pad} der Quelle)")
        else:
            print("  Lage der Pads nicht bestimmbar — Nummern der Quelle, gegen das Datenblatt prüfen:")
            for pad, name in sorted(r["pins"].items(), key=lambda x: (len(x[0]), x[0])):
                print(f"  Pad {pad:5} {name or '-'}")
    hit = part_pattern.best_factsheet(project_probe.factsheet_index(FACTSHEETS), [("MPN", mpn)])
    if not hit:
        print("Factsheet: keines erkennt die MPN")
        return
    fs, m, _c = hit
    b = checker_registry.factsheet_bonding(fs, m)
    if not b:
        print(f"Factsheet {fs['file']}: kein Bonding für dieses Gehäuse")
        return
    print(f"{b['label']}:")
    for num, names in sorted(b["pins"].items(), key=lambda x: (len(x[0]), x[0])):
        print(f"  Pin {num:5} {names}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("project", nargs="?", help="xaminer-Ordner")
    ap.add_argument("--mpn", nargs="+", help="statt eines Projekts: diese MPNs")
    ap.add_argument("--refresh", action="store_true", help="auch schon abgelegte neu holen")
    ap.add_argument("--limit", type=int, help="höchstens so viele Abrufe")
    ap.add_argument("--unreviewed", action="store_true", help="ungeprüfte Stände im Puffer")
    ap.add_argument("--show", metavar="MPN", help="Rohdaten je Anschluss neben dem Factsheet")
    ap.add_argument("--reviewed", metavar="MPN", help="Stand als geprüft vermerken")
    ap.add_argument("--source", default="easyeda", help="Quelle für --reviewed")
    a = ap.parse_args(argv)
    if a.unreviewed:
        from partsdb.cli import get_pinouts, pinout_unreviewed
        recs = [r for r in get_pinouts(None) if pinout_unreviewed(r)]
        for r in recs:
            print(f"{r['mpn']}\t{r['source']}\t{r.get('package') or ''}\t"
                  f"{'geändert' if r.get('reviewed_checksum') else 'neu'}")
        print(f"{len(recs)} ungeprüft")
        return 0
    if a.show:
        show(a.show)
        return 0
    if a.reviewed:
        from partsdb.cli import mark_pinout_reviewed
        ok = mark_pinout_reviewed(a.reviewed, a.source)
        print(f"{a.reviewed}: {'als geprüft vermerkt' if ok else 'kein Stand im Puffer'}")
        return 0 if ok else 1
    if not a.project and not a.mpn:
        ap.error("xaminer-Ordner oder --mpn angeben")
    from partsdb import easyeda_pinout
    from partsdb.cli import get_pinouts
    fams = project_mpns(a.project) if a.project else {}
    mpns = a.mpn or sorted(fams)
    known = set() if a.refresh else {
        m for m in mpns if any(r["source"] == easyeda_pinout.SOURCE for r in get_pinouts(m))}
    todo = [m for m in mpns if m not in known]
    if a.limit:
        todo = todo[:a.limit]
    print(f"{len(mpns)} MPNs, {len(known)} schon abgelegt, {len(todo)} abzurufen")
    res = easyeda_pinout.fetch_many(todo, accept={m: variant_filter(fams.get(m)) for m in todo})
    print(f"gefunden {len(res['ok'])}, nicht gefunden {len(res['not_found'])}, "
          f"Fehler {len(res['errors'])}" + (" — GESPERRT, später fortsetzen" if res["blocked"] else ""))
    return 3 if res["blocked"] else 0


if __name__ == "__main__":
    sys.exit(main())
