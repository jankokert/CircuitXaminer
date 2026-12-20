# CircuitXaminer – Vision und Architektur (Leitdokument)

Stand: 2026-12-04. Dieses Dokument sagt, *was* CircuitXaminer sein soll und *wie die Teile
zusammenhängen*. Wo etwas im Detail steht, verweist der Doku-Index in
[`CLAUDE.md`](../CLAUDE.md).

## Mission

CircuitXaminer begleitet **eine Schaltung durch ihre ganze Entwicklung**: vom ersten
Schaltplan über Prüfung, Dimensionierung, Stückliste und Layout bis zur Inbetriebnahme
der ersten Platinen und ihrer Messung. Es **versteht** den Schaltplan aus dem CAD,
**prüft** ihn gegen hinterlegtes Wissen, **rechnet** nach und **macht Vorschläge**. Der
Entwurf selbst bleibt im CAD-Werkzeug (Pulsonix, Altium); CircuitXaminer schreibt nie
dorthin zurück.

Der Name ist Programm: *examine* – eine Schaltung vollständig untersuchen, nicht nur
Fehler zählen.

## Ein Programm, ein Rückgrat

Alle Stationen arbeiten auf **demselben Verständnis der Schaltung**. Das hält das
Programm zusammen, auch wenn es wächst: Jede neue Station ist ein weiterer Leser
desselben Modells, kein eigenes Werkzeug mit eigener Datenhaltung.

```
             CAD (Pulsonix .sch/.pcb, Altium .PrjPCB/.PcbDoc, EDIF)
                                   │ lesen, nie schreiben
                                   ▼
      ┌──────────────── Rückgrat ──────────────────────────────────────┐
      │ L1 Zeichnung + Netzmodell ─► L2 Funktion ◄─► L3 Design-Intent   │
      │ Layout-Modell (Bestückungsplan)                                 │
      │ Wissen: factsheets, Bauteil-DB, pinmux, standards, Konvention   │
      │ Projektdatei project.cix: Eingaben + Design-Intent (L3)         │
      │ Befunde (findings.py) + Bestätigungen → Prüfabdeckung           │
      └────────────────────────────────────────────────────────────────┘
          │          │           │           │            │          │
       Prüfen    Rechnen    Bauteile/BOM   Layout    Inbetriebnahme  Messen
```

### Die Stationen

| Station | Frage | Wo | Stand |
|---|---|---|---|
| **Verstehen** | Was ist das für eine Schaltung? | `capabilities/schematic` (L1 mit Netzmodell; L2 in den Checkern und `build_l2`), Design-Intent (L3) in `project.cix`, App: Schaltplan, Navigator, Eigenschaften | gebaut |
| **Prüfen** | Ist sie richtig beschaltet? | `capabilities/checks` (ein Checker je Thema), `checker_registry`, Befunde, Nachweis | gebaut, wächst |
| **Rechnen** | Stimmen die Werte? | `capabilities/calc` (Vorlagen, SymPy/Pint), Dock „Rechnung“, Soll in `calculations:` | gebaut, wächst |
| **Bauteile** | Was ist verbaut, was kostet es? | `capabilities/parts` (Bauteil-DB), `bom`, `pricing`, `literature` | gebaut |
| **Layout** | Wo sitzt es auf der Platine? | `capabilities/layout` (Pulsonix, Altium), Bestückungsplan mit Cross-Select | gebaut |
| **Inbetriebnahme** | Funktioniert die gebaute Platine? | Plugin (Spezifikation, Prüflinge, Ergebnisse, HW-Findings, Modifikationen), Seitenleiste im Bestückungsplan | privat, nicht in der öffentlichen Fassung |
| **Messen** | Was misst das Gerät? | Plugin der Inbetriebnahme (PyVISA, Rollen, Abläufe, Messdaten CSV+YAML) | privat, nicht in der öffentlichen Fassung |
| **Dokumentieren** | Was wurde entschieden und nachgewiesen? | Report, Nachweis, Exporter | teilweise; HDD offen |

Warum die Inbetriebnahme hierher gehört und kein eigenes Programm ist: Sie braucht genau
das Rückgrat – Netze, Bauteile, Pins, die Lage auf der Platine. Ein Prüfschritt „Spannung
an TP3 messen“ wird gegen den Schaltplan aufgelöst; eine Modifikation wird auf dem
Bestückungsplan gezeichnet; ein HW-Finding verweist auf Bauteile des Schaltplans. Ein
getrenntes Programm müsste das alles nachbauen. Deshalb hängt sie als Plugin
(`app/plugins.py`: Menü, Seitenleiste und Ebenen im Bestückungsplan) am selben Rückgrat.

## Leitprinzipien

1. **Das CAD bleibt führend.** Gelesen wird das Original (bzw. ein Export), geschrieben
   nie. Änderungsvorschläge gehen als Befund oder Liste zurück an den Menschen.
2. **Deterministisch und lokal.** Zur Laufzeit gibt es keine KI, keine Cloud, keine
   Telemetrie ([`compliance-und-leitprinzipien.md`](compliance-und-leitprinzipien.md)).
   KI wirkt in der *Entwicklung* des Programms und beim Erarbeiten von Wissen
   (Factsheets, Bauteildaten) – das Ergebnis liegt als prüfbare Datei vor.
3. **Wissen liegt in Dateien, nicht im Code.** Factsheets, Konventionen, Normtabellen,
   Herstellerwissen. Kein hartcodierter RefDes oder Netzname. Fehlt Wissen, entsteht ein
   Befund – kein Rateschluss (graceful degradation).
4. **Eine Quelle je Wahrheit.** Masse/Versorgung: die Potential-Tabelle. Pfade:
   `paths.py`. Version: `appinfo.py`. Checker-Namen: `TITLES`. Schalter: `options.py`.
   Benutzerzustand: `settings.KEYS`. Projektwissen: `project.cix`.
5. **Der Mensch entscheidet.** Ergebnisse sind Befunde und Vorschläge; Design-Intent
   (Modi, Sollwerte, Ex-BOM) wird erklärt, nicht erraten. Bestätigtes wird zum Nachweis.
6. **Kleine, testbare Bausteine.** Fachlogik ohne Qt in `capabilities/` (testbar mit
   pytest), Oberfläche in `app/`. Ein Checker je Thema; gemeinsame Primitiven in
   `checklib`.
7. **Ersetzen heißt entfernen.** Was abgelöst wird, geht im selben Schritt raus.
8. **Offener Kern, private Erweiterungen.** Der Kern ist neutral (GPL-3.0). Firmen- und
   Spezialwissen (Normprüfungen, Firmenvorlagen) kommt über
   `app/plugins.py` dazu, nie per Sonderfall im Kern.

## Schichten und Erweiterungspunkte

| Schicht | Inhalt | Regel |
|---|---|---|
| `capabilities/<thema>/` | Fachlogik, Formate, Reader | ohne Qt, eigenständig testbar |
| `knowledge/` | Wissen (global; Kundenspezifisches unter `customers/`) | nur Daten, über `yamlio`/Loader |
| `app/` | Oberfläche, Runner, Projektkontext | liest Pfade über `paths.py`, Zustand über `settings.py` |
| `plugins/<name>/` | private Erweiterungen | melden sich über `Plugin` an (Prüfschritte, Stufen, Navigator, Overlays, Prüfprofil, Exporter, Schalter) |

Wer eine neue Station baut, nutzt dieselben Bausteine: Projektkontext
(`project_context.py`), Befunde (`findings.py`), Eigenschaften-Panel
(`inspector_model.Sheet`), Markierungen im Bestückungsplan (`assembly_marks`),
Einstellungen (`settings`/`options`), Exporter. Was eine Station nur für eine Firma
braucht, wird ein Plugin-Haken.

## Was noch fehlt (Richtung, keine Zusage)

- **L2 · Funktion ablegen:** erkannte Topologien der Checker als Funktionsgruppen
  ablegen (Bauteile, Netze, Kennwerte) – Grundlage für „nicht verstandene Bauteile“,
  Prüfschritt-Vorschläge, Revisionsvergleich ([`zwischenformat-schema.md`](zwischenformat-schema.md)).
- **Requirements-Abgleich:** Anforderungen (z. B. StrictDoc) ↔ Funktionsgruppen (L2).
- **Design-Entscheidungs-Log und HDD-Export:** `rationale`/`consequence` der Modi sind
  der Keim; daraus ein Hardware-Beschreibungsdokument erzeugen.
- **Befund-Zustand über Läufe:** stabile Befund-IDs, akzeptiert/verworfen mit Begründung.
- **Mehr Erkennung:** Operationsverstärker, Optokoppler-Symbol, Feindimensionierung mit
  Bauteilvorschlag aus der Library.
- **Messen ↔ Inbetriebnahme:** automatische Prüfschritte führen Messabläufe aus und
  schreiben Records als Ergebnis.
- **Blockdiagramm-Editor:** Pflichtenheft-Blöcke gegen die Funktionsgruppen (L2, Langzeit).

## Bewusst nicht

- Schreiben ins CAD, eigener Schaltplan-Editor.
- KI-Aufrufe zur Laufzeit.
- KiCad oder schwere EDA-Bibliotheken im Kern.
