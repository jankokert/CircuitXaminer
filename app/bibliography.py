"""
bibliography.py - Die Bibliografie der App: Zitierschlüssel -> Dokument.

`knowledge/documents.yaml` (der Literatur-Katalog, capabilities/literature) ordnet jedem
Zitierschlüssel (z.B. `STM32H573_datasheet`, `AN5711`) ein Dokument zu (Typ, Revision,
Bezugsquelle, Seitenversatz); die PDF liegt im Cache des Benutzers bzw. – ohne
Online-Quelle – unter knowledge/ (`doclibrary.local_path`); fehlt sie, verweisen die Links
auf den Hersteller-Link (`source.url`). Befunde nennen ihre Quellen strukturiert ({cite, at: {section|chapter, figure, table, ref, page}, note,
quote}); `format_sources` macht daraus Markdown-Verweise mit Sprung auf die PDF-Seite,
`source_label` dasselbe für die App (Tooltip, Blatt-Icon im Dock „Factsheet“);
„Quelle öffnen“ zeigt die Stelle im internen Betrachter (`window_documents.show_source`),
`source_url` ist der Link für das PDF-Programm.
`quote` ist der wörtlich zitierte Satz aus dem Dokument — er steht neben dem Locator.
"""
import os
import urllib.parse

import paths                                   # noqa: F401  (Suchpfade für doclibrary/doclinks)
import doclibrary
import doclinks
import settings

doclibrary.configure(settings.library_dir())   # Ort der Bibliothek aus den Einstellungen


def use_project(xaminer_dir):
    """Team-Verzeichnis des Projekts (`project.cix` → `inputs: datasheets:`, relativ zum
    xaminer-Ordner oder absolut) setzen; ohne Eintrag gilt nur der Cache."""
    import project_yaml
    from project_context import resolve_input
    from project_file import manifest_path
    try:
        decl = (project_yaml.read(manifest_path(xaminer_dir)).get("inputs") or {}).get("datasheets")
    except Exception:
        decl = None
    doclibrary.set_team_dirs([resolve_input(xaminer_dir, decl)] if decl else [])


def load_documents():
    """Literatur-Katalog laden (Zitierschlüssel -> Dokument-Metadaten). Fehlt oder klemmt
    er, fallen Quellen auf den justification-Klartext zurück."""
    return doclibrary.load_catalog()


def _with_page(url, page, doc):
    """URL mit Sprung auf die PDF-Seite (gedruckte Seite + page_offset)."""
    if page:
        url += f"#page={page + (doc.get('page_offset', 0) or 0)}"
    return url


def _file_url(path):
    return "file:///" + urllib.parse.quote(os.path.abspath(path).replace("\\", "/"), safe="/:")


def doc_name(cite, doc=None):
    """Lesbarer Dokumentname: `short` aus documents.yaml, sonst der Schlüssel mit
    'Datenblatt' statt '_datasheet' (S25FL064L_datasheet -> 'S25FL064L Datenblatt')."""
    if doc and doc.get("short"):
        return str(doc["short"])
    cite = str(cite)
    return cite[:-len("_datasheet")] + " Datenblatt" if cite.endswith("_datasheet") else cite


def _locator_label(cite, at, doc=None):
    """Menschlicher Locator wie in LaTeX: 'AN5711 · §2.4 · Fig. 5 · S. 12'.
    Abschnitt heißt in den Factsheets `section` (seltener `chapter`) — beides wird '§'."""
    parts = []
    sec = at.get("section") or at.get("chapter")
    if sec:
        parts.append(f"§{sec}")
    if at.get("figure"):
        parts.append(f"Fig. {at['figure']}")
    if at.get("table"):
        parts.append(f"Tab. {at['table']}")
    if at.get("ref"):
        parts.append(str(at["ref"]))
    if at.get("page"):
        parts.append(f"S. {at['page']}")
    tail = " · ".join(parts)
    name = doc_name(cite, doc)
    return f"{name} · {tail}" if tail else name


def source_label(src, docs):
    """Eine Quelle als Anzeigetext: 'S25FL064L Datenblatt · §11.5 · S. 144'."""
    cite = src.get("cite", "?")
    return _locator_label(cite, src.get("at", {}) or {}, docs.get(cite))


def openable(src, docs):
    """Lässt sich die Quelle im Betrachter öffnen? (Schlüssel steht im Katalog; die PDF
    darf noch fehlen — dann fragt der Betrachter nach dem Laden.)"""
    return bool(src.get("cite") and docs.get(src["cite"]))


def source_url(src, docs):
    """URL des Dokuments einer Quelle mit #page=N (PDF-Seite): die Datei in der Bibliothek,
    sonst der Hersteller-Link — oder None (Schlüssel unbekannt, kein Link)."""
    cite = src.get("cite")
    doc = docs.get(cite)
    if not doc:
        return None
    path = doclibrary.local_path(doc)
    url = _file_url(path) if path else doclibrary.online_url(doc)
    return _with_page(url, (src.get("at") or {}).get("page"), doc) if url else None


def format_sources(sources, docs):
    """Strukturierte Quellen -> Markdown-Chips mit PDF-Link (#page=N), dahinter ein
    vorhandenes Zitat. Link = Datei in der Bibliothek (absolut, file:///; die Bibliothek
    liegt nie neben dem Projekt), sonst Hersteller-Link; ohne beides Klartext-Locator."""
    chips = []
    for s in (sources or []):
        cite = s.get("cite", "?")
        at = s.get("at", {}) or {}
        doc = docs.get(cite)
        label = _locator_label(cite, at, doc)
        url = source_url(s, docs)
        chip = f"[{label}]({url})" if url else label
        if s.get("note"):
            chip += f" ({s['note']})"
        if s.get("quote"):
            chip += f" — „{s['quote']}“"
        chips.append(chip)
    return " · ".join(chips)


# ---------------------------------------------------------------- Rechnungen
def param_source(mpn, param, docs, row=None):
    """Fundstelle eines Bauteil-DB-Parameters: über alle Dokumente des Bauteils
    (`doclinks.docs_for_part`, Rang nach Rolle) das erste mit `params[param]`
    ({page, table|section, note, mpn_glob?}; `mpn_glob` schränkt auf Varianten ein).
    Kein Dokument für das Bauteil: None; keins nennt den Parameter: das erste Dokument
    ohne Locator."""
    if not mpn:
        return None
    hits = doclinks.docs_for_part(mpn, row, docs)
    for hit in hits:
        at = dict(((hit["doc"].get("params") or {}).get(param)) or {})
        glob = at.pop("mpn_glob", None)
        if not at or (glob and not doclinks.match({"applies_to": [{"mpn_glob": glob}]}, mpn, row)):
            continue
        note = at.pop("note", None)
        src = {"cite": hit["key"], "at": at}
        if note:
            src["note"] = note
        return src
    return {"cite": hits[0]["key"], "at": {}} if hits else None


def source_tooltip(src, docs):
    """Mehrzeiliger Tooltip zu einer Quelle: Dokument, Herausgeber, Kennung/Revision/Datum,
    Fundstelle, Datei — alles, was man zum Nachschlagen braucht."""
    cite = src.get("cite", "?")
    doc = docs.get(cite) or {}
    at = src.get("at") or {}
    lines = [str(doc.get("title") or doc_name(cite, doc))]
    head = " · ".join(str(x) for x in (doc.get("publisher"), doc.get("doc_id"),
                                       f"Rev. {doc['rev']}" if doc.get("rev") else None,
                                       doc.get("date")) if x)
    if head:
        lines.append(head)
    loc = _locator_label(cite, at, doc).split(" · ", 1)
    if len(loc) > 1:
        lines.append("Fundstelle: " + loc[1])
    if src.get("note"):
        lines.append(f"Hinweis: {src['note']}")
    if doc:
        p = doclibrary.expected_path(doc)
        if p:
            lines.append(f"Datei: {os.path.basename(p)}"
                         + ("" if os.path.isfile(p) else " (nicht vorhanden)"))
    return "\n".join(lines)


def calc_source(src, docs):
    """Herkunft einer Rechengröße für das Dock „Rechnung“ -> (Anzeige, Tooltip, URL,
    Quelle). Quelle = die erste Fundstelle mit Schlüssel im Katalog ({cite, at}) für den
    internen Betrachter, sonst None; URL = Datei bzw. Hersteller-Link für das PDF-Programm.

    `src` ist Klartext („Annahme“) oder ein Dict vom Checker:
      text     Kurzform („D1 · Factsheet LSE“, „Z5 · Bauteil-DB“)
      sources  Zitate [{cite, at}] (z.B. aus dem Factsheet)
      mpn, param  DB-Wert: Fundstelle über das Datenblatt der MPN (param_source)
      url      Datenblatt-Link, wenn keine Fundstelle bekannt ist
      note     Zusatz (z.B. „angenommen, nicht in der Bauteil-DB“)
    Die Anzeige hängt an die Kurzform den Locator der ersten Fundstelle („Tab. 59 · S. 167“)."""
    if not isinstance(src, dict):
        return str(src or ""), "", None, None
    cites = list(src.get("sources") or [])
    ps = param_source(src.get("mpn"), src.get("param"), docs)
    if ps:
        cites.append(ps)
    label = src.get("text") or ""
    tips = []
    if cites:
        first = cites[0]
        loc = _locator_label(first.get("cite", "?"), first.get("at") or {},
                             docs.get(first.get("cite"))).split(" · ", 1)
        if len(loc) > 1:
            label += f" · {loc[1]}"
        tips = [source_tooltip(c, docs) for c in cites]
    elif src.get("url"):
        tips = [f"Datenblatt: {src['url']}", "Fundstelle nicht hinterlegt (Literatur-Katalog knowledge/documents.yaml)"]
    if src.get("note"):
        tips.append(f"Hinweis: {src['note']}")
    url = next((u for u in (source_url(c, docs) for c in cites) if u), None) or src.get("url")
    cite = next((c for c in cites if openable(c, docs)), None)
    return label, "\n\n".join(tips), url, cite
