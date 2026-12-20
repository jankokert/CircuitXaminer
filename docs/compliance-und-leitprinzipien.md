# Compliance & Leitprinzipien

> **Zweck dieses Dokuments.** Es beschreibt, wie CircuitXaminer aufgebaut ist und
> warum das Programm datenschutz- und richtlinienkonform auch auf Kundenprojekte
> angewendet werden darf. Wer immer Fragen zur KI-Nutzung, zum Datenschutz oder zur
> Herkunft des hinterlegten Wissens hat (IT, KI-Beauftragte, Vorgesetzte), findet
> die Antwort hier. Die Kurzfassung steht im Programm unter **Hilfe → Über
> CircuitXaminer**.

Stand: 2026-09-13 · Autor: Jan Kokert · Version siehe „Über CircuitXaminer" (CalVer/Build)

---

## 1. Leitprinzip: Die KI ist der Entwicklungskanal, nicht die Laufzeit

CircuitXaminer trennt strikt zwischen **Entwicklung** und **Anwendung**:

- **Die ausgelieferte Software enthält keinen KI-Code** und ruft **kein externes
  KI-Modell** auf. Sie importiert Schaltpläne, stellt sie dar und führt **rein
  deterministische**, regelbasierte Prüfungen aus. Gleiche Eingabe ⇒ gleiches
  Ergebnis, nachvollziehbar und wiederholbar.
- **Künstliche Intelligenz wirkt ausschließlich in der Entwicklung** des Programms:
  beim Anlegen neuer Datenblatt-Zusammenfassungen (Factsheets), neuer Bauteile und
  neuer Prüfregeln (Checker). Dies geschieht offline gegenüber Kundenprojekten und
  nur anhand öffentlicher Quellen (siehe §4).

Diese Trennung ist der Grund, warum das Werkzeug auf reale Kundenprojekte
angewendet werden darf: Zur Laufzeit ist es ein gewöhnliches, deterministisches
Windows-Programm — vergleichbar mit einem Taschenrechner oder einem Skript, nur mit
grafischer Oberfläche.

---

## 2. Was in der Software läuft — und was nicht

**Enthalten (Laufzeit):**

- Deterministischer Import von CAD-Exporten (EDIF, Netzliste, PDF, Altium `.SchDoc`).
- Rendern und Navigieren der Schaltpläne.
- Regelbasierte Prüfungen (Checker), die Befunde („Findings") erzeugen.
- Nachschlagen in einer lokalen, parametrischen Bauteil-Datenbank.

**Nicht enthalten (Laufzeit):**

- Kein eingebettetes KI-/Sprachmodell, keine Aufrufe an KI-Dienste.
- Keine automatische Datenübertragung, keine Telemetrie, keine Nutzungsverfolgung.
- Keine Veränderung des Original-Entwurfs — das CAD-Werkzeug (Pulsonix/Altium)
  bleibt führend; die Ergebnisse sind Vorschläge, keine Freigaben.

---

## 3. Kundendaten & Datenschutz

- **Alles bleibt lokal.** Das Programm arbeitet auf dem Rechner des Anwenders;
  Projektdaten verlassen ihn nicht.
- **CAD-Rohdaten von Kunden werden nicht versioniert.** Im Quell-Repository sind
  Kundeneingänge (die CAD-Exporte außerhalb des Repos) sowie generierte Zwischenstände von der
  Versionsverwaltung ausgeschlossen (`.gitignore`) und gelangen damit nie in eine
  Sicherung oder Verteilung.
- **Kontrollierte Netzwerknutzung — vollständig aufgelistet:**
  - Beim Rechtsklick auf ein Bauteil kann der Anwender bewusst ein Datenblatt oder
    eine Hersteller-Produktseite **im eigenen Browser** öffnen. Das ist eine vom
    Anwender ausgelöste Navigation zu einer öffentlichen URL — es werden **keine
    Projektdaten** übertragen.
  - Der geplante Update-Mechanismus (noch nicht enthalten) wird ausschließlich eine
    Versions-Information vom Bereitstellungsserver abrufen und die neue Programm-
    version herunterladen. Auch hier werden **keine Projekt- oder Nutzerdaten**
    gesendet. Dieser Punkt wird ergänzt, sobald das Update umgesetzt ist.

---

## 4. Herkunft des Wissens — nur öffentliche Quellen

Das im Programm hinterlegte Wissen (Factsheets, Bauteilparameter, Prüfregeln,
Referenzschaltungen) wurde **ausschließlich anhand öffentlich verfügbarer Quellen**
erstellt:

- öffentliche Hersteller-**Datenblätter** und Application Notes,
- öffentliche **Open-Hardware-Referenzdesigns** (z. B. frei verfügbare
  Altium-/Pulsonix-Projekte) zum Testen und Validieren der Software,
- öffentliche **Normen-Zusammenfassungen** und Fachliteratur (mit Quellenangabe).

**Nie** wurden Kundenschaltpläne oder vertrauliche Unterlagen zum Aufbau oder zum
„Trainieren" der Software verwendet. Die konkret genutzten öffentlichen Quellen
werden in einem Quellen-Nachweis geführt (siehe `knowledge/documents.yaml` sowie
die Literaturzusammenfassungen unter `knowledge/literature/`).

> **Richtlinien-Bezug.** Die Firmenrichtlinie, für Kundenprojekte keine externe KI
> zu verwenden, wird eingehalten: Die KI hat weder Kundendaten gesehen noch steckt
> sie in der Software. Auf Kundenprojekte wird nur das fertige, deterministische
> Programm angewendet.

---

## 5. Trennung von Entwicklung und Anwendung

| | Entwicklung des Programms | Anwendung auf ein Projekt |
|---|---|---|
| **Wer/Was** | KI-gestützt (Claude Code), Autor privat | ausschließlich das fertige Programm |
| **Datenbasis** | nur öffentliche Quellen (§4) | das jeweilige (auch Kunden-) Projekt |
| **Ort** | privat/offline, getrennt von Kundendaten | lokaler Arbeitsrechner |
| **Ergebnis** | neue Factsheets/Bauteile/Checker | deterministische Befunde (Vorschläge) |

Die Weiterentwicklung (neue Datenblätter, Bauteile, Prüfregeln) erfolgt nach
festen, dokumentierten Kanälen, ohne das Grundgerüst der Software zu verändern.

---

## 6. Urheberschaft & Nutzungsrechte

CircuitXaminer wurde vom Autor **privat mit eigenen Mitteln** (privates
KI-Abonnement) entwickelt und bleibt sein **geistiges Eigentum**.

Der Autor stellt das Werkzeug **kostenfrei zur Verfügung**. Etwaige
Nutzungs-/Verwertungsrechte werden gesondert geklärt. *Dieses
Dokument ist eine Sachbeschreibung, keine Rechtsberatung.*

---

## 7. Zusammenfassung in einem Satz

> Die Intelligenz steckt im **Entstehungsprozess** der Software; das **Produkt**
> selbst ist ein deterministisches, lokal laufendes Prüfwerkzeug ohne KI — und
> darf deshalb bedenkenlos auf Kundenprojekte angewendet werden.
