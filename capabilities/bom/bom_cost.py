"""
bom_cost.py - Kalkulation: Preisspalten der Stückliste füllen.

Reine Funktion auf der Tabelle von `bom.build` (Art `calc`): die Preisspalten des
Katalogs werden je Lieferant aufgefächert und mit den Staffelpreisen gefüllt
(capabilities/pricing/pricing.py: Bedarf = Menge je Platine × Losgröße, Preis der höchsten
Staffel ≤ Bedarf).

  price:unit     -> je Lieferant „Einzelpreis“ bei der Zielstückzahl
  formula:…      -> nennt die Formel eine Preisspalte ({unit_price}), je Lieferant eine
                    Formelspalte (Gesamtpreis je Platine = Einzelpreis × Menge)
  price:breaks   -> je Lieferant und Losgröße „Kosten je Platine“ = Menge × Stückpreis
                    beim Bedarf dieser Losgröße

Die Summenzeile darunter sind die Materialkosten je Platine; eine Fußzeile rechnet sie
auf die Losgröße hoch, eine zweite zählt die Positionen ohne Preis — damit die Summe
nicht vollständiger aussieht, als sie ist.

Generische Bauteile (keine MPN) haben keinen Preis unter einer Bestellnummer. Für sie
sucht die Kalkulation Herstellerteile mit denselben Kennwerten
(capabilities/pricing/generic_sourcing.py) und rechnet mit dem Median von bis zu drei
Herstellern. Die Teile stehen auf einem zweiten Blatt „HTN-Alternativen“
(`table["extra_sheet"]`); die Zelle des Bauteils ist eine Formel =MEDIAN(…) auf deren
Preise, damit die Rechnung in Excel nachvollziehbar und änderbar bleibt. Findet sich
nichts, gilt der Pauschalpreis der Gruppe (Option) oder die Zeile bleibt ohne Preis.

Zeilen ohne Preis bleiben leer und werden markiert; Besonderheiten (Bedarf unter der
Mindestmenge, Preis einer ähnlichen MPN, Pauschalpreis, weniger Alternativen als
gewünscht) stehen als Kommentar an der Zelle.
"""
import statistics

from openpyxl.utils import get_column_letter

from refsort import compress_refs
import generic_sourcing
import pricing

PRICE_FORMAT = '#,##0.0000 "€"'        # Stückpreise und Kosten je Platine
TOTAL_FORMAT = '#,##0.00 "€"'          # Kosten einer Losgröße
LOT_LABEL = "Materialkosten der Losgröße"
MISSING_LABEL = "Positionen ohne Preis"
MISSING, NOTE, INFO = "missing", "note", "info"      # Art der Zellenmarke (bom_xlsx)
ALT_SHEET = "HTN-Alternativen"         # Blatt mit den Herstellerteilen generischer Bauteile
ALT_MARK = "HTN-Alternative"
# feste Spalten des Blatts, danach je Losgröße eine Spalte „Einzelpreis“
ALT_HEAD = ["Art", "Bauteile", "Bibliotheksteil", "Lieferant", "Hersteller",
            "Herstellerteil (MPN)", "Lieferanten-Bestellnummer"]


def _head(title, lot, header):
    return f"{title} ({lot} Stück)\n{header}"


def expand_columns(columns, suppliers, titles, quantity, breaks):
    """Preisspalten je Lieferant auffächern. Rückgabe (Spalten, Preisspalten); eine
    Preisspalte ist (Schlüssel, Lieferant, Losgröße, Art 'unit'|'board'|'formula')."""
    price_keys = {c["key"] for c in columns
                  if (c.get("source") or "") in ("price:unit", "price:breaks")}
    out, priced = [], []
    for col in columns:
        src, header = col.get("source") or "", col.get("header") or col["key"]
        refs = [k for k in price_keys if "{" + k + "}" in src] if src.startswith("formula:") else []
        if src == "price:unit" or refs:
            for s in suppliers:
                new = dict(col, key=f"{col['key']}:{s}", header=_head(titles[s], quantity, header),
                           number_format=PRICE_FORMAT, lot=quantity)
                for k in refs:
                    new["source"] = new["source"].replace("{" + k + "}", "{" + f"{k}:{s}" + "}")
                out.append(new)
                priced.append((new["key"], s, quantity, "formula" if refs else "unit"))
        elif src == "price:breaks":
            for s in suppliers:
                for lot in breaks:
                    new = dict(col, key=f"{col['key']}:{s}:{lot}", source="",
                               header=_head(titles[s], lot, header),
                               number_format=PRICE_FORMAT, lot=lot)
                    out.append(new)
                    priced.append((new["key"], s, lot, "board"))
        else:
            out.append(col)
    return out, priced


def row_price(row, result, need, flat, supplier_title):
    """(Stückpreis oder None, Marke oder None, Kommentar) einer Zeile bei Bedarf `need`,
    ohne Herstellerteile für generische Bauteile (die rechnet `apply` vorher).
    `result` = Ergebnis der Preisabfrage zur MPN der Zeile (oder None)."""
    if row["generic"]:
        price = (flat or {}).get(row.get("category"))
        if price is None:
            return None, MISSING, "generisches Bauteil (keine MPN): kein Preis"
        return float(price), NOTE, f"Pauschalpreis der Gruppe {row.get('category')}"
    if not row.get("mpn"):
        return None, MISSING, "keine MPN: kein Preis"
    if result is None:
        return None, MISSING, f"Preis bei {supplier_title} nicht abgerufen"
    if not result.get("found"):
        return None, MISSING, f"bei {supplier_title} nicht gefunden"
    q = pricing.quote(result.get("offers"), need)
    if q is None:
        return None, MISSING, f"bei {supplier_title} ohne Preis (nicht lieferbar?)"
    notes = []
    if not result.get("exact", True):
        notes.append(f"Preis von {result.get('mpn')}")
    if q["below_moq"]:
        o = q["offer"]
        notes.append(f"Bedarf {need} unter der Mindestmenge {pricing.min_quantity(o)} "
                     f"({o.get('packaging') or o.get('sku')}): Preis der kleinsten Staffel")
    return q["price"], (NOTE if notes else None), "; ".join(notes)


def _alt_price(alts, need):
    """Median der Stückpreise der Alternativen beim Bedarf `need` (None ohne Preis)."""
    prices = [q["price"] for q in (pricing.quote(a.get("offers"), need) for a in alts) if q]
    return statistics.median(prices) if prices else None


def apply(table, calc, prices, titles, flat=None, generics=None, alternatives=3):
    """Preisspalten der Tabelle füllen (verändert `table`). `calc` = bom.calc_config;
    `prices` = {Lieferant: {MPN: Ergebnis}}; `titles` = {Lieferant: Anzeigename};
    `flat` = {Gruppe: Pauschalpreis} oder None; `generics` = {Lieferant:
    {generic_sourcing.key: [Kandidat, …]}} oder None; `alternatives` = so viele
    Hersteller gehen höchstens in den Median. Ergänzt table["footer"],
    table["extra_sheet"] (Blatt der HTN-Alternativen, wenn es welche gibt) und
    table["price_stats"] = {Lieferant: {per_board, total, missing: [RefDes], flat: n,
    alternatives: n (Positionen mit Median aus Herstellerteilen)}}."""
    quantity, suppliers = calc["quantity"], list(calc["suppliers"])
    columns, priced = expand_columns(table["columns"], suppliers, titles, quantity,
                                     calc["breaks"])
    table["columns"] = columns
    lots = sorted({lot for _k, _s, lot, _kind in priced})
    lot_col = {lot: get_column_letter(len(ALT_HEAD) + 1 + i) for i, lot in enumerate(lots)}
    sheet_rows = []
    stats = {s: {"per_board": 0.0, "total": 0.0, "missing": [], "flat": 0, "alternatives": 0}
             for s in suppliers}
    first_col, missing_rows = {}, {s: 0 for s in suppliers}
    for key, s, _lot, _kind in priced:
        first_col.setdefault(s, key)

    for row in table["rows"]:
        marks = row.setdefault("cell_marks", {})
        for s in suppliers:
            result = (prices.get(s) or {}).get(row.get("mpn"))
            # Herstellerteile eines generischen Bauteils: gewählt beim Bedarf der Zielstückzahl
            alts, span = [], None
            if row["generic"] and generics is not None:
                cands = (generics.get(s) or {}).get(
                    generic_sourcing.key(row.get("category"), row.get("params")))
                alts = generic_sourcing.pick(cands, row["qty"] * quantity, alternatives)
            if alts:
                first = len(sheet_rows) + 2                      # Zeile 1 = Kopf
                for a in alts:
                    q = pricing.quote(a.get("offers"), row["qty"] * quantity)
                    sheet_rows.append(
                        [ALT_MARK, ", ".join(compress_refs(row["refs"])), row.get("part") or "",
                         titles[s], a.get("manufacturer") or "", a.get("mpn") or "",
                         (q["offer"].get("sku") if q else "") or ""]
                        + [(pricing.quote(a.get("offers"), row["qty"] * lot) or {}).get("price")
                           for lot in lots])
                span = (first, first + len(alts) - 1)

            def price_at(lot):
                if alts:
                    p = _alt_price(alts, row["qty"] * lot)
                    if p is not None:
                        few = len(alts) < alternatives
                        return p, (NOTE if few else INFO), (
                            f"Median aus {len(alts)} HTN-Alternative(n), Blatt „{ALT_SHEET}“"
                            + (f" (weniger als {alternatives} Hersteller gefunden)" if few else ""))
                return row_price(row, result, row["qty"] * lot, flat, titles[s])

            price, _mark, _why = price_at(quantity)
            if price is None:
                stats[s]["missing"].extend(row["refs"])
                missing_rows[s] += 1
            else:
                stats[s]["per_board"] += price * row["qty"]
                if alts:
                    stats[s]["alternatives"] += 1
                else:
                    stats[s]["flat"] += bool(row["generic"])
            for key, sup, lot, kind in priced:
                if sup != s:
                    continue
                if kind == "formula":
                    row["values"][key] = None        # die Formel setzt der Writer
                    continue
                price, mark, why = price_at(lot)
                if price is None:
                    row["values"][key] = None
                elif alts:                           # Formel auf das Blatt der Alternativen
                    median = (f"MEDIAN('{ALT_SHEET}'!{lot_col[lot]}{span[0]}:"
                              f"{lot_col[lot]}{span[1]})")
                    row["values"][key] = "=" + (median if kind == "unit" else "{qty}*" + median)
                else:
                    row["values"][key] = price if kind == "unit" else price * row["qty"]
                if mark:
                    marks[key] = {"kind": mark, "comment": why}
    for s in suppliers:
        stats[s]["total"] = stats[s]["per_board"] * quantity
    lot_foot = {"label": LOT_LABEL, "number_format": TOTAL_FORMAT,
                "cells": {key: "={sum}*%d" % lot for key, _s, lot, kind in priced
                          if kind != "unit"}}
    missing = {"label": MISSING_LABEL, "number_format": "0",
               "cells": {first_col[s]: missing_rows[s] for s in suppliers if s in first_col}}
    table["footer"] = [f for f in (lot_foot, missing) if f["cells"]]
    table["price_stats"] = stats
    if sheet_rows:
        table["extra_sheet"] = {
            "title": ALT_SHEET,
            "header": ALT_HEAD + [f"Einzelpreis ({lot} Stück)" for lot in lots],
            "rows": sheet_rows,
            "number_formats": {len(ALT_HEAD) + i: PRICE_FORMAT for i in range(len(lots))}}
    return table


def priced_mpns(table):
    """MPNs der Tabelle, zu denen ein Preis abgerufen werden muss."""
    return list(dict.fromkeys(r["mpn"] for r in table["rows"] if r.get("mpn")))


def generic_items(table):
    """Generische Bauteile der Tabelle für die Suche nach Herstellerteilen:
    {generic_sourcing.key: (Gruppe, Kennwerte, Bibliotheksteil)}."""
    out = {}
    for r in table["rows"]:
        if r["generic"] and r.get("category") and r.get("params"):
            out.setdefault(generic_sourcing.key(r["category"], r["params"]),
                           (r["category"], r["params"], r.get("part") or ""))
    return out
