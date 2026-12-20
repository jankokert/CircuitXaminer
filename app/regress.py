"""
regress.py - Regressionstest der Befunde: aktueller Lauf gegen eine gespeicherte Baseline.

Jede Änderung am Import-/Check-Pfad soll zeigen, WAS sie an den Befunden echter Projekte
ändert — nicht nur, ob der Runner durchläuft. Bisher wurde dafür jedes Mal ein Vorher/
Nachher-Vergleich von Hand geschrieben; dieses Werkzeug macht daraus einen Befehl.

Baseline = die findings.json eines Projekts zu einem bekannt guten Stand, abgelegt IM
Projekt (`<xaminer>/.regression_baseline.json`, neben `.build.json`) — Kundendaten
bleiben so beim Projekt und gelangen nie ins Repo.

Aufruf:
  regress.py baseline [<xaminer> ...] [--force]   Runner laufen lassen, Ergebnis als Baseline
  regress.py check    [<xaminer> ...] [--force]   Runner laufen lassen, gegen Baseline vergleichen
  regress.py check --no-run [<xaminer> ...]      nur die vorhandene findings.json vergleichen
Ohne Ordner: alle zuletzt geöffneten Projekte (Einstellungen der App), bei 'check' nur
die mit Baseline. --force verwirft den Import-Cache (nötig bei Änderungen am Import/L1).

Bestätigungen (level OK, `<Projekt>_confirmations.json`) werden genauso verglichen, mit
eigener Baseline (`.regression_baseline_confirmations.json`): fällt eine weg, prüft ein
Checker etwas nicht mehr, das er bisher als richtig erkannt hat — die Prüfabdeckung sinkt.
Ohne diese Baseline (älterer Stand) wird nur die Anzahl gezeigt.

Vergleich: ein Befund ist (checker, level, tag, main_ref, msg). Verschwindet einer und
taucht einer mit gleichem (checker, tag, main_ref, refs) wieder auf, gilt er als
„geändert“ (meist nur Text, z.B. neue Norm-Paragraphen) statt als weg + neu.
Exit-Code: 0 = keine Abweichung · 1 = Abweichungen · 2 = Lauf-/Eingabefehler.
"""
import os
import sys
import json
import time
import subprocess
from collections import Counter, defaultdict
from project_file import REPORTS   # Ordner im xaminer/

_HERE = os.path.dirname(os.path.abspath(__file__))

RUNNER = os.path.join(_HERE, "check_project.py")
BASELINE = ".regression_baseline.json"
BASELINE_CONF = ".regression_baseline_confirmations.json"
MAX_SHOW = 40                                    # je Projekt höchstens so viele Einzelzeilen


def _findings_file(xdir, suffix="_findings.json"):
    """reports/<Projekt>_findings.json (bzw. `suffix`) des Projekts, sonst None."""
    rep = os.path.join(xdir, REPORTS)
    try:
        cand = [f for f in os.listdir(rep) if f.endswith(suffix)]
    except OSError:
        return None
    return os.path.join(rep, sorted(cand)[0]) if cand else None


def _load(path, key="findings"):
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    return d.get(key, []) if isinstance(d, dict) else d


def run_project(xdir, force=False):
    """Runner für ein Projekt; (ok, sekunden, meldung). Exit 0/1 = gelaufen (1 heißt
    nur 'es gibt FEHLER-Befunde'), 2/sonst = Lauf gescheitert.

    Achtung: auch ein Python-ABSTURZ (Traceback, SyntaxError beim Import) endet mit
    Exit 1. Ohne weitere Prüfung würde dann die findings.json des VORIGEN Laufs
    verglichen und „identisch" gemeldet. Deshalb zählt der Lauf nur, wenn kein
    Traceback kam UND die findings.json in diesem Lauf neu geschrieben wurde."""
    cmd = [sys.executable, RUNNER, xdir] + (["--force"] if force else [])
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    dt = time.time() - t0
    err = (p.stderr or p.stdout or "").strip().splitlines()
    if p.returncode in (0, 1):
        ff = _findings_file(xdir)
        if "Traceback (most recent call last):" in (p.stderr or ""):
            return False, dt, "Absturz (Traceback): " + " | ".join(err[-3:])
        if not ff or os.path.getmtime(ff) < t0:
            return False, dt, "findings.json wurde in diesem Lauf nicht geschrieben"
        return True, dt, ""
    return False, dt, f"Runner-Exit {p.returncode}: " + " | ".join(err[-5:])


def _key(f):
    return (f.get("checker"), f.get("level"), f.get("tag"), f.get("main_ref"), f.get("msg"))


def _pair_key(f):
    return (f.get("checker"), f.get("tag"), f.get("main_ref"), tuple(f.get("refs") or ()))


def compare(base, cur):
    """{'removed': [...], 'added': [...], 'changed': [(alt, neu)], 'counts': (alt, neu)}."""
    bk, ck = Counter(map(_key, base)), Counter(map(_key, cur))
    by_key = {_key(f): f for f in base + cur}
    removed = [by_key[k] for k, n in (bk - ck).items() for _ in range(n)]
    added = [by_key[k] for k, n in (ck - bk).items() for _ in range(n)]
    pool = defaultdict(list)
    for f in added:
        pool[_pair_key(f)].append(f)
    changed, rest_removed = [], []
    for f in removed:
        cands = pool.get(_pair_key(f))
        if cands:
            changed.append((f, cands.pop(0)))
        else:
            rest_removed.append(f)
    rest_added = [f for lst in pool.values() for f in lst]
    return {"removed": rest_removed, "added": rest_added, "changed": changed,
            "counts": (Counter(f.get("level") for f in base), Counter(f.get("level") for f in cur))}


def _short(f, n=160):
    ref = f.get("main_ref") or "-"
    msg = (f.get("msg") or "").replace("\n", " ")
    return f"[{f.get('level')}] {f.get('checker')} {ref}: {msg[:n]}"


def _diff_snip(a, b, ctx=45):
    """Ausschnitt um die erste Abweichung zweier Texte: ('…alt…', '…neu…')."""
    a, b = (a or "").replace("\n", " "), (b or "").replace("\n", " ")
    i = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    j = 0                                         # gemeinsames Ende
    while j < min(len(a), len(b)) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    s = max(0, i - ctx)

    def cut(t):
        e = min(len(t), len(t) - j + ctx)
        return ("…" if s else "") + t[s:e] + ("…" if e < len(t) else "")
    return cut(a), cut(b)


def _levels(c):
    return ", ".join(f"{k} {c[k]}" for k in ("FEHLER", "WARNUNG", "HINWEIS", "INFO") if c.get(k))


def report(name, res, what="Befunde"):
    """Textausgabe eines Vergleichs; True, wenn es Abweichungen gibt."""
    (cb, cc), n = res["counts"], len(res["removed"]) + len(res["added"]) + len(res["changed"])
    lv = f"   ({_levels(cb)}  ->  {_levels(cc)})" if what == "Befunde" else ""
    print(f"  {what}: {sum(cb.values())} -> {sum(cc.values())}{lv}")
    if not n:
        print("  identisch zur Baseline ✓")
        return False
    print(f"  Abweichungen: {len(res['added'])} neu, {len(res['removed'])} weg, "
          f"{len(res['changed'])} geändert")
    shown = 0
    for f in res["added"]:
        if shown < MAX_SHOW:
            print("   + " + _short(f)); shown += 1
    for f in res["removed"]:
        if shown < MAX_SHOW:
            print("   - " + _short(f)); shown += 1
    for a, b in res["changed"]:
        if shown < MAX_SHOW:
            old, new = _diff_snip(a.get("msg"), b.get("msg"))
            if a.get("level") != b.get("level"):
                old, new = f"[{a.get('level')}] {old}", f"[{b.get('level')}] {new}"
            print(f"   ~ {a.get('checker')} {a.get('main_ref') or '-'}: {old}")
            print(f"     → {new}")
            shown += 1
    if shown < n:
        print(f"   … {n - shown} weitere (Details: findings.json vs. {BASELINE})")
    return True


def _projects(args, need_baseline):
    if args:
        return args
    try:
        import settings
        dirs = settings.recent_projects()
    except Exception:
        dirs = []
    if need_baseline:
        dirs = [d for d in dirs if os.path.isfile(os.path.join(d, BASELINE))]
    return dirs


def main(argv):
    if not argv or argv[0] not in ("baseline", "check"):
        print(__doc__)
        return 2
    mode, rest = argv[0], argv[1:]
    force, no_run = "--force" in rest, "--no-run" in rest
    dirs = [os.path.abspath(a) for a in rest if not a.startswith("--")]
    dirs = _projects(dirs, need_baseline=(mode == "check"))
    if not dirs:
        print("Keine Projekte (Ordner angeben oder zuerst 'baseline' erzeugen).")
        return 2
    status = 0
    for d in dirs:
        print(f"== {d}")
        if not no_run:
            ok, dt, msg = run_project(d, force)
            print(f"  Runner: {dt:.0f} s" + ("" if ok else f" — FEHLGESCHLAGEN: {msg}"))
            if not ok:
                status = 2
                continue
        ff = _findings_file(d)
        if not ff:
            print("  keine findings.json")
            status = 2
            continue
        bpath = os.path.join(d, BASELINE)
        cf = _findings_file(d, "_confirmations.json")
        cpath = os.path.join(d, BASELINE_CONF)
        if mode == "baseline":
            with open(ff, encoding="utf-8") as src, open(bpath, "w", encoding="utf-8") as dst:
                dst.write(src.read())
            msg = f"  Baseline gespeichert: {len(_load(bpath))} Befunde"
            if cf:
                with open(cf, encoding="utf-8") as src, open(cpath, "w", encoding="utf-8") as dst:
                    dst.write(src.read())
                msg += f", {len(_load(cpath, 'confirmations'))} Bestätigungen"
            print(msg)
            continue
        if not os.path.isfile(bpath):
            print("  keine Baseline — erst 'regress.py baseline' laufen lassen")
            status = 2
            continue
        if report(os.path.basename(d), compare(_load(bpath), _load(ff))) and status == 0:
            status = 1
        if cf and os.path.isfile(cpath):
            if report(os.path.basename(d), compare(_load(cpath, "confirmations"),
                                                   _load(cf, "confirmations")),
                      "Bestätigungen") and status == 0:
                status = 1
        elif cf:
            print(f"  Bestätigungen: {len(_load(cf, 'confirmations'))} (noch keine Baseline)")
    return status


if __name__ == "__main__":
    # Die Ausgabe enthält Umlaute und '✓'. Ohne das kippt der Lauf auf einer
    # cp1252-Konsole (bzw. in einer Pipe) mit UnicodeEncodeError — und zwar NACH
    # dem eigentlichen Vergleich, was wie ein Fehlschlag der Regression aussieht.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
