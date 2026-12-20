# Änderungshistorie

Alle nennenswerten Änderungen an CircuitXaminer. Format nach
[Keep a Changelog](https://keepachangelog.com/de/1.1.0/).

Die **Version** ist kalender-/git-basiert (CalVer + Build-Nummer, siehe
`app/appinfo.py`). Neueste Änderung oben.

## [Unveröffentlicht]

### Erste öffentliche Fassung

- Schaltplan-Import aus Altium (`.PrjPcb`), KiCad (`.kicad_pro`, KiCad 6 bis 10),
  Pulsonix (`.sch`) und EDIF 2.0.0; Layout aus Altium-`.PcbDoc`, KiCad-`.kicad_pcb` und
  Pulsonix-`.pcb` als Bestückungsplan und Platinenansicht mit wechselseitiger Markierung.
- Globales Netzmodell, Potential-Tabelle (Masse/Versorgung), galvanische Domänen.
- Rund zwanzig deterministische Prüfschritte mit Befunden, Bestätigungen und
  Prüfabdeckung; Report als Markdown und JSON.
- Rechenvorlagen mit Einheiten (Quarz-Last, Z-Dioden-Begrenzung, FB-Teiler am Regler), parametrische Bauteil-DB mit Grund-DB (CC BY 4.0),
  Stückliste und Kalkulation.
- Beispielprojekte „Embedded Controller“ (Altium) und „Olimex ESP32-EVB“ (KiCad).
