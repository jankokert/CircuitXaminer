"""
options.py - Verzeichnis ALLER Compile-Schalter ("Defines") des Programms.

Warum diese Datei:
  Schalter, die das Verhalten festlegen, stehen bewusst als Modul-Konstante im Code
  und nicht als Menüpunkt (siehe die Kommentare an den Fundstellen). Verstreut über
  ein Dutzend Module weiß aber niemand mehr, WELCHE es gibt. Hier steht das
  Verzeichnis: Fundstelle, Typ, Standardwert, Bedeutung.

Was hier NICHT passiert:
  Die Schalter werden nicht hierher verschoben. Jedes Modul behält seine Konstante
  und bleibt eigenständig lauffähig (render_l1.py, check_project.py und die
  Checker laufen auch ohne app/). Dieses Modul liest und schreibt sie nur.

Wozu das führt:
  Die Einstellungen der App (Intern ▸ Einstellungen …, app/options_dialog.py) listen
  `OPTIONS`, zeigen Gruppe/Label/Hilfetext, lesen mit `get()` und schreiben mit `set()`.
  Gespeichert werden nur Abweichungen vom Standard (settings.json, Schlüssel `options`);
  die App setzt sie beim Start mit `apply()`. Der Runner auf der Konsole und
  `regress.py` lesen sie NICHT — dort gelten immer die Standardwerte. Ein Schalter, der
  erst beim nächsten Import wirkt, ist unten mit `rebuild=True` markiert.

Neuer Schalter => hier EINEN Eintrag ergänzen (sonst taucht er in der Konfiguration
nicht auf). Aufruf zum Nachschauen:  app/options.py
"""
import importlib
import sys
from collections import namedtuple

import paths  # noqa: F401  (Suchpfade: die Schalter leben in capabilities/…)
import plugins


# key      eindeutiger Name (auch der Schlüssel in einer späteren settings.json)
# group    Einordnung für die Konfigurationsoberfläche
# module   Modul, in dem der Schalter LEBT
# path     Attribut, optional mit Dict-Schlüssel ("STYLE.diode_fill")
# type     bool | float | int | str  (steuert das Eingabefeld)
# default  Auslieferungszustand — zum Vergleichen und Zurücksetzen
# rebuild  True = wirkt erst nach neuem Import/Rendern, nicht sofort im Fenster
# label    kurzer Text in der Oberfläche
# help     ein Satz: was passiert, wenn man ihn umlegt
# choices  bei str: erlaubte Werte (Auswahlliste in der Oberfläche); sonst None
Option = namedtuple("Option", "key group module path type default rebuild label help choices",
                    defaults=(None,))

OPTIONS = [
    # --- Schaltplan zeichnen -----------------------------------------------------
    Option("render.diode_fill", "Schaltplan", "render_l1", "STYLE.diode_fill",
           bool, True, True, "Halbleiter gefüllt",
           "Dioden-/Transistorkörper gefüllt zeichnen statt nur die Kontur."),
    Option("render.hide_2way_junctions", "Schaltplan", "render_l1",
           "STYLE.hide_2way_junctions", bool, True, True, "Durchverbindungen ohne Punkt",
           "Kein Verbindungspunkt an reinen 2-Wege-Durchverbindungen (gerade Leitung, "
           "L-Ecke, Pin am Leitungsende) — nur an echten Knoten ab drei Anschlüssen."),
    Option("render.draw_zero_wire_pin_cross", "Schaltplan", "render_l1",
           "STYLE.draw_zero_wire_pin_cross", bool, False, True, "Kreuz an Null-Leitungen",
           "Pin-Kreuz dort zeichnen, wo ein Symbol ohne Leitungsstück direkt am Pin "
           "eines anderen hängt (Null-Leitung). Aus = ruhigeres Bild."),
    Option("render.hide_untitled_groups", "Schaltplan", "render_l1",
           "STYLE.hide_untitled_groups", bool, True, True, "Kommentarboxen ohne Titel ausblenden",
           "Gestrichelte Gruppenrahmen (Pulsonix-Kommentarboxen) nur zeichnen, wenn ein "
           "eindeutiger kurzer Titel gefunden wurde. Boxen, die nur eine lange Erklärung "
           "tragen (z.B. Strap-Pins am PHY), erscheinen sonst leer."),
    Option("render.ic_pin_labels", "Schaltplan", "render_l1",
           "STYLE.ic_pin_labels", bool, True, True, "Pin-Namen und -Nummern am IC",
           "Im IC-Kasten die Pin-Namen innen an der Kante und die Pin-Nummern außen am "
           "Stummel zeichnen (wie Pulsonix). RefDes und Wert stehen dann über dem Körper."),
    Option("overlay.interface_group_catch", "Oberfläche", "ex_marks",
           "INTERFACE_GROUP_CATCH", float, 40.0, False, "Interface-Bündelung (Raster)",
           "Bis zu welchem Kante-zu-Kante-Abstand con-Elemente (Steckverbinder-Subpins, "
           "con-Testpunkte) zu EINEM gestrichelten Interface-Rahmen zusammengefasst "
           "werden. Größer = fasst weiter auseinander Liegendes noch zusammen."),
    Option("overlay.interface_frame_all", "Oberfläche", "ex_marks",
           "INTERFACE_FRAME_ALL", bool, True, False, "Interface-Rahmen um alle Mitglieder",
           "Ein erklärtes Interface (project.cix) bekommt EINEN Rahmen um alle seine "
           "Mitglieder auf dem Blatt, mit seinem Namen als Titel — auch wenn sie weit "
           "auseinander liegen (Board A „Sensors“: R100). Aus = räumlich bündeln wie die "
           "con-Elemente ohne Interface (siehe Interface-Bündelung)."),

    # --- Import (wirkt auf ALLE Programmteile: Checker und Zeichnung) ------------
    Option("import.skip_empty_sheets", "Import", "build_l1_edif", "SKIP_EMPTY_SHEETS",
           bool, True, True, "Blätter ohne Bauteile überspringen",
           "Reine Dokumentations-/Deckblätter (null Bauteile, nur Grafik und Text) gar "
           "nicht erst importieren: kein Blatt im Navigator, keine Zeichnung, nicht im "
           "ExBD. Erkannt am Inhalt, nicht am Blattnamen."),

    # Rekonstruktion geometrieloser Blöcke (defekter EDIF-Export, 0 Ports/Null-BBox)
    Option("import.block_recon_catch", "Import", "build_l1_edif", "BLOCK_RECON_CATCH",
           int, 10, True, "Blockrekonstruktion: Fangradius (Raster)",
           "Bis zu welchem Abstand ein freies Leitungsende eines geteilten Netzes "
           "(GND/VDD) noch dem rekonstruierten Blockkörper zugeschlagen wird."),
    Option("import.block_recon_ratio", "Import", "build_l1_edif", "BLOCK_RECON_RATIO",
           float, 1.5, True, "Blockrekonstruktion: Seitenverhältnis",
           "Länge:Quer eines rekonstruierten Blocks, dessen Gegenkante keine Pins trägt."),
    Option("import.block_recon_minshort", "Import", "build_l1_edif",
           "BLOCK_RECON_MINSHORT", int, 6, True, "Blockrekonstruktion: Mindest-Kurzseite",
           "Mindestlänge der kurzen Blockseite (Raster)."),
    Option("import.block_recon_cm", "Import", "build_l1_edif", "BLOCK_RECON_CM",
           int, 2, True, "Blockrekonstruktion: Eckabstand",
           "Mindestabstand eines Pins von der Blockecke (Raster)."),

    # --- Checker -----------------------------------------------------------------
    Option("checks.pinmap_unconfigured_connected", "Checker", "mcu_pin_mapping_check",
           "REPORT_UNCONFIGURED_CONNECTED", bool, False, False,
           "MCU-Pinning: angeschlossene, nicht konfigurierte Pins melden",
           "WARNUNG je MCU-Pin, der im Schaltplan an einem Netz hängt, in der "
           "Pin-Konfiguration aber nicht konfiguriert ist. Aus = keine Meldung (z.B. Modul, "
           "das alle Ports auf einen Stecker führt)."),
    Option("checks.library_near_cutoff", "Checker", "library_check", "NEAR_CUTOFF",
           float, 0.85, False, "Library-Abgleich: Ähnlichkeitsschwelle",
           "Ab dieser difflib-Ähnlichkeit nennt der Befund „steht in keiner Library“ "
           "einen ähnlichen Library-Namen (veraltet/Tippfehler?). Höher = seltener."),
    Option("checks.osc_pcb_stray", "Checker", "calctemplates.xtal_load", "PCB_STRAY_PER_NODE",
           float, 1.0, False, "Takt: Leiterplattenkapazität je Knoten [pF]",
           "Leiterbahn- und Padkapazität je Oszillatorknoten, zusätzlich zur Pinkapazität "
           "der MCU. Geht in die effektive Last des Quarzes ein."),
    Option("checks.osc_cl_tolerance", "Checker", "calctemplates.xtal_load", "CL_TOLERANCE",
           float, 1.0, False, "Takt: zulässige Lastabweichung [pF]",
           "So weit darf die effektive Last von der Lastkapazität des Quarzes abweichen, "
           "bevor eine WARNUNG kommt (Pin-/Leiterplattenkapazität sind nur typisch)."),
    Option("checks.clamp_power_utilization", "Checker", "calctemplates.zener_clamp",
           "POWER_UTILIZATION", float, 1.0, False,
           "Spannungsbegrenzung: Ausnutzung der Nennbelastbarkeit",
           "Anteil der Nennbelastbarkeit von Vorwiderstand und Z-Diode, den die "
           "Verlustleistung bei größter Eingangsspannung im Leerlauf erreichen darf "
           "(1 = Datenblatt-Nennwert; Ex-Praxis ⅔). Standardwert der Annahme k_P."),
    Option("checks.osc_asymmetry", "Checker", "oscillator_check", "ASYMMETRY_RATIO",
           float, 1.5, False, "Takt: Unsymmetrie der Lastkondensatoren",
           "Ab diesem Verhältnis größerer/kleinerer Lastkondensator gibt es einen HINWEIS."),
    Option("checks.osc_c0_lf", "Checker", "oscillator_check", "C0_ASSUMED_LF",
           float, 2.0e-12, False, "Takt: angenommenes C0 Uhrenquarz [F]",
           "Parallelkapazität für gm_crit, wenn die Bauteil-DB sie nicht kennt (< 1 MHz)."),
    Option("checks.osc_c0_hf", "Checker", "oscillator_check", "C0_ASSUMED_HF",
           float, 5.0e-12, False, "Takt: angenommenes C0 MHz-Quarz [F]",
           "Parallelkapazität für gm_crit, wenn die Bauteil-DB sie nicht kennt (≥ 1 MHz)."),
    Option("checks.osc_level_tolerance", "Checker", "oscillator_check", "LEVEL_TOLERANCE",
           float, 0.10, False, "Takt: Pegeltoleranz aktiver Oszillator",
           "Relative Abweichung zwischen Versorgung des Oszillators und der MCU, die als "
           "passend gilt."),
    Option("checks.import_pins_from_wires", "Checker", "import_findings",
           "REPORT_PINS_FROM_WIRES", bool, False, False, "Abgeleitete Pins melden",
           "Symbole ohne Pin-Koordinaten im EDIF (Pulsonix-Multi-Pin-Stecker), deren Pins "
           "aus den Netz-Leitungsenden rekonstruiert wurden, als HINWEIS melden. Aus = still."),
    Option("checks.zero_wire_summary_only", "Checker", "zero_wire_pin_connection_check",
           "SUMMARY_ONLY", bool, True, False, "Null-Leitungen nur als Summe",
           "Null-Leitungs-Verbindungen (Symbol direkt am Pin) nicht einzeln melden, sondern "
           "als EIN Sammel-HINWEIS mit Anzahl und RefDes-Liste. Aus = ein HINWEIS je Pin, "
           "pin-genau anspringbar."),
    Option("checks.netlevels_emit", "Checker", "netlevels", "EMIT_LEVELS",
           bool, False, True, "Spannungsebene: jedes Netz als INFO melden",
           "Jedes Netz mit abgeleiteter Spannung zusätzlich als INFO-Befund ausgeben. "
           "Standard aus: die Tabelle steht ohnehin im Report, und der Befundstrom "
           "wäre sonst dominiert."),
    Option("checks.monitor_threshold_min_margin", "Checker", "monitor_threshold_check",
           "MIN_MARGIN", float, 0.03, True, "Überwachungsschwelle: Mindestabstand",
           "Liegt die Spannung an einem MON-Pin näher als dieser relative Abstand an einer "
           "Schwelle der Werkseinstellung, gibt es einen HINWEIS „knapp“ statt einer "
           "Bestätigung (Schwellengenauigkeit, Teiler- und Schienentoleranz)."),
    Option("checks.pin_circuit_other_rail_tol", "Checker", "pin_circuit_check", "OTHER_RAIL_TOL",
           float, 0.10, True, "Pflichtbauteil an anderer Schiene: Toleranz",
           "Hängt ein Pull-up o.ä. an einer anderen Versorgungsschiene als gefordert, gilt "
           "ihre Sollspannung innerhalb dieser relativen Abweichung als passend (HINWEIS "
           "statt FEHLER). Regeln mit eigenem `other_rail`-Fenster übersteuern das."),
    Option("checks.pin_circuit_group_decoupling_min_pins", "Checker", "pin_circuit_check",
           "GROUP_DECOUPLING_MIN_PINS", int, 64, True,
           "Entkopplung als Gruppe erlaubt ab … Pins",
           "Große ICs (MCU, FPGA) dürfen ihre Entkopplung gesammelt neben dem Symbol "
           "zeichnen. Darunter muss ein vom Factsheet geforderter Kondensator per Leitung "
           "am Pin gezeichnet sein, sonst HINWEIS „besser zeichnen“ (Grundlage: L2 "
           "layout.proximity)."),
    Option("checks.netlevels_conflict_tol", "Checker", "netlevels", "CONFLICT_TOL",
           float, 0.01, True, "Spannungsebene: Konflikt-Schwelle",
           "Relative Abweichung, ab der zwei Spannungsaussagen an einem niveau"
           "erhaltenden Bauteil als Widerspruch gemeldet werden (0.01 = 1 %). Deckt "
           "Rundung und Reglertoleranz ab, ohne echte Verwechslungen zu verschlucken."),
    Option("checks.value_strap_tol", "Checker", "config_pin_check", "DEFAULT_CODE_TOL",
           float, 1.05, True, "Wertkodierte Straps: Fenster je St\u00fctzstelle",
           "Relative Toleranz um jeden Kodierwert, wenn das Factsheet keine eigene "
           "angibt (5 % = \u00b15 %). Gr\u00f6\u00dfer zu w\u00e4hlen ist riskant: beim TPS388 liegen "
           "die engsten Nachbarn 69k8 und 80k6 nur 15 % auseinander, ab ca. \u00b18 % "
           "\u00fcberlappen ihre Fenster \u2014 der Checker meldet das dann selbst."),
    Option("checks.zero_ohm_bridges_part", "Checker", "import_findings",
           "WARN_ZERO_OHM_BRIDGES_PART", bool, False, True,
           "0-Ω-Brücke über ein Bauteil als WARNUNG",
           "Jede 0-Ω-Brücke, die zwei Pins DESSELBEN Bauteils verbindet, generisch "
           "als WARNUNG melden. Standard aus: die Bauform ist meistens gewollt "
           "(GPIO-Strap nach GND, HF-Pfad zwischen RF-Ausgang und Antenneneingang "
           "eines Moduls). Der schädliche Fall gehört ins Factsheet "
           "(`require_different_net`). Der Fakt „überbrückt X“ steht unabhängig "
           "davon immer im Befundtext. Ob 0-Ω-Widerstände überhaupt Bauteil bleiben "
           "oder durch eine Leitung ersetzt werden, ist kein interner Schalter, sondern "
           "je Projekt einstellbar: Konfiguration des Projekts, Abschnitt Import, "
           "„0-Ω-Widerstände verschmelzen“ (Vorgabe: überall)."),
    Option("checks.pinmux_analog_ref", "Checker", "mcu_pin_multiplexing_check",
           "CHECK_ANALOG_REF", bool, True, True, "Pin-Multiplexing: belegte Referenz-Pins melden",
           "Hinweis ausgeben, wenn ein Pin mit externer Referenz-Sonderfunktion "
           "(VREFA/VREFB …) anderweitig belegt ist — die Referenz ist dann nicht mehr nutzbar."),
    Option("checks.pinmux_free_analog", "Checker", "mcu_pin_multiplexing_check",
           "EMIT_FREE_ANALOG", bool, False, True, "Pin-Multiplexing: freie Analog-Pins auflisten",
           "Die unbeschalteten Pins mit Analogfunktion (freie ADC-/DAC-Eingänge) als INFO "
           "auflisten. Ressourcen-Übersicht für die Planung, im täglichen Check nur Rauschen."),
    Option("checks.pinmux_unknown_class", "Checker", "mcu_pin_multiplexing_check",
           "EMIT_UNKNOWN_CLASS", bool, False, True, "Pin-Multiplexing: unklare Netze melden",
           "Für jedes Netz ohne Signalklasse (kein Factsheet am Gegenstück) eine INFO "
           "ausgeben. Zeigt, wo Wissen fehlt — erzeugt aber viele Zeilen."),

    # --- Runner ------------------------------------------------------------------
    Option("literature.check_on_start", "Literatur", "literature_dialog", "CHECK_ON_START",
           bool, False, False, "Fehlende Literatur beim Öffnen melden",
           "Beim Öffnen eines Projekts einmal je Programmlauf fragen, ob fehlende "
           "Datenblätter/Literatur geladen werden sollen (Intern ▸ Literaturverzeichnis)."),
    Option("literature.web_timeout", "Literatur", "literature_dialog", "WEB_TIMEOUT_S",
           int, 120, False, "Download-Zeitlimit (s)",
           "So lange darf ein Download über die Browser-Engine dauern, bevor er als "
           "fehlgeschlagen gilt."),
    Option("literature.archive_max_age", "Literatur", "docfetch", "ARCHIVE_MAX_AGE_S",
           int, 3600, False, "ZIP-Archiv wiederverwenden (s)",
           "Dokumente, die der Hersteller nur in einem ZIP liefert: so lange wird ein eben "
           "geladenes Archiv für weitere Dokumente daraus verwendet, statt es neu zu laden."),
    Option("documents.base_px", "Dokumente", "pdf_panel", "BASE_PX",
           int, 3000, False, "Grundauflösung der Seite (Pixel)",
           "Lange Kante, mit der eine PDF-Seite beim Öffnen ganz gezeichnet wird. Darüber "
           "legt der Betrachter den sichtbaren Ausschnitt in Bildschirmauflösung."),
    Option("documents.detail_max_scale", "Dokumente", "pdf_panel", "DETAIL_MAX_SCALE",
           float, 12.0, False, "Schärfste Ausschnitt-Auflösung (Pixel je Punkt)",
           "Obergrenze für den scharf nachgezeichneten Ausschnitt; größer = schärfer bei "
           "starkem Zoom, aber langsamer."),
    Option("documents.zoom_max", "Dokumente", "pdf_panel", "ZOOM_MAX",
           float, 10.0, False, "Größter Zoom (Pixel je Punkt)",
           "Wie weit das Mausrad in eine PDF-Seite hineinzoomt."),
    Option("documents.reveal_scale", "Dokumente", "pdf_panel", "REVEAL_SCALE",
           float, 2.5, False, "Zoom beim Zeigen eines Bauteils (Pixel je Punkt)",
           "„Im Original zeigen“ und „Quelle öffnen“ vergrößern mindestens so weit, dass "
           "der RefDes bzw. die Fundstelle lesbar ist."),
    Option("factsheet.description_max_px", "Dokumente", "factsheet_dock", "DESCRIPTION_MAX_PX",
           int, 260, False, "Breite der Spalte „Prüfung/Beschreibung“ im Dock „Factsheet“ (Pixel)",
           "Längere Pin-Beschreibungen werden gekürzt; der ganze Text steht im Tooltip."),
    Option("documents.reveal_margin", "Dokumente", "pdf_panel", "REVEAL_MARGIN",
           float, 24.0, False, "Rand um eine markierte Fundstelle (Punkt)",
           "Ist die Fundstelle (Tabelle, Abbildung) bei diesem Zoom größer als das Fenster, "
           "wird sie samt diesem Rand ganz eingepasst."),
    Option("documents.detail_delay_ms", "Dokumente", "pdf_panel", "DETAIL_DELAY_MS",
           int, 120, False, "Scharfzeichnen nach (ms)",
           "So lange müssen Zoomen und Verschieben ruhen, bevor der sichtbare Ausschnitt "
           "scharf nachgezeichnet wird."),
    Option("documents.mark_color", "Dokumente", "pdf_panel", "MARK_COLOR",
           str, "#1A78C8", False, "Farbe der Markierung (RGB)",
           "Rahmen und Fläche um den gefundenen RefDes im Original bzw. die Fundstelle im "
           "Datenblatt, als RGB-Wert #RRGGBB. Standard ist das Hellblau des Logos; ein "
           "ungültiger Wert fällt auf den Standard zurück."),
    Option("documents.mark_fill_percent", "Dokumente", "pdf_panel", "MARK_FILL_PERCENT",
           int, 10, False, "Deckkraft der markierten Fläche (%)",
           "Die Fläche der Markierung ist nur schwach eingefärbt, damit der Text darunter "
           "lesbar bleibt; 0 = nur Rahmen, 100 = deckend."),
    Option("documents.mark_pen_px", "Dokumente", "pdf_panel", "MARK_PEN_PX",
           int, 3, False, "Rahmenstärke der Markierung (Pixel)",
           "Strichstärke des Rahmens um die Fundstelle, unabhängig vom Zoom."),
    Option("runner.write_png", "Runner", "check_project", "WRITE_PNG",
           bool, False, True, "PNG neben jedem SVG",
           "Zu jeder gerenderten Sicht zusätzlich ein PNG rastern. Die App zeigt nur "
           "die SVG; die PNGs sind für den Blick von außen und kosten Zeit/Platz."),
    Option("runner.png_scale", "Runner", "check_project", "PNG_SCALE",
           float, 2.0, True, "PNG-Auflösung (Faktor)",
           "Rasterfaktor SVG → PNG. Wirkt nur, wenn „PNG neben jedem SVG“ an ist."),
    Option("runner.auto_instances", "Runner", "check_project", "AUTO_INSTANCES",
           bool, True, True, "Neue Konfigurationen automatisch anlegen",
           "Passt ein Bauteil zum Bestellschlüssel eines Factsheets und hat noch keine "
           "Instanz in project.cix, legt der Lauf sie an und prüft sie gleich mit; "
           "beim Öffnen stößt das einen Lauf an. Aus = Instanzen nur über den Assistenten."),

    # --- Bedienoberfläche --------------------------------------------------------
    Option("gui.zoom_max_grid_span", "Oberfläche", "schematic_view", "ZOOM_MAX_GRID_SPAN",
           float, 1.0, False, "Größter Zoom (Raster im Bild)",
           "Weiter hinein zoomt das Mausrad nicht: die kürzere Kante der Ansicht zeigt "
           "noch so viele Rastereinheiten (1 Raster = 1,27 mm)."),
    Option("gui.zoom_min_fit", "Oberfläche", "schematic_view", "ZOOM_MIN_FIT",
           float, 0.5, False, "Kleinster Zoom (Anteil eingepasst)",
           "Weiter heraus zoomt das Mausrad nicht: der ganze Plan füllt noch diesen Anteil "
           "seiner eingepassten Größe (0,5 = halbe Breite bzw. Höhe)."),
    Option("gui.assembly_pan_mode", "Oberfläche", "assembly_view", "PAN_MODE",
           str, "release", False, "Bestückungsplan: Verschieben",
           "„release“ = Ziehen mit der linken Taste verschiebt immer, auch auf einem "
           "Bauteil; gewählt wird beim Loslassen ohne Ziehen. „right“ = die rechte Taste "
           "verschiebt, die linke wählt nur; Rechtsklick ohne Ziehen öffnet das Kontextmenü.",
           ("release", "right")),
    Option("gui.assembly_reveal_min_px", "Oberfläche", "assembly_view", "REVEAL_MIN_PX",
           int, 24, False, "Bestückungsplan: Zoom ab Bauteilgröße (Pixel)",
           "Beim Sprung in den Plan (und im Schaltplan, wenn er dem Plan-Fenster folgt) "
           "wird erst gezoomt, wenn das Bauteil auf dem Bildschirm kleiner wäre oder "
           "nicht ganz in den Ausschnitt passt."),
    Option("gui.assembly_reveal_span_mm", "Oberfläche", "assembly_view", "REVEAL_SPAN_MM",
           float, 25.0, False, "Bestückungsplan: Ausschnitt beim Zoomen (mm)",
           "So viel zeigt der Ausschnitt mindestens, wenn beim Sprung gezoomt wird."),
    Option("gui.assembly_glow_spread_px", "Oberfläche", "assembly_view", "GLOW_SPREAD_PX",
           int, 22, False, "Bestückungsplan: Breite des Glow (Pixel)",
           "So weit reicht der Schein um ein gewähltes Bauteil auf dem Bildschirm."),
    Option("gui.assembly_glow_alpha", "Oberfläche", "assembly_view", "GLOW_ALPHA",
           int, 26, False, "Bestückungsplan: Deckkraft des Glow je Stufe",
           "0…255; innen summieren sich die Stufen (assembly_view.GLOW_LAYERS)."),
    Option("gui.assembly_sharpen_delay_ms", "Oberfläche", "assembly_board", "SHARPEN_DELAY_MS",
           int, 40, False, "Bestückungsplan: scharf zeichnen nach dem Zoomen (ms)",
           "Beim Verschieben und Zoomen malt der Plan aus Zwischenbildern; nach einer "
           "Änderung des Maßstabs beginnt das scharfe Nachzeichnen so viel später."),
    Option("gui.assembly_slice_ms", "Oberfläche", "assembly_board", "SLICE_MS",
           int, 12, False, "Bestückungsplan: Häppchen beim Nachzeichnen (ms)",
           "So lange wird am Stück gezeichnet, bevor die Bedienung wieder an der Reihe ist."),
    Option("gui.assembly_base_pixels", "Oberfläche", "assembly_board", "BASE_PIXELS",
           int, 4800, False, "Bestückungsplan: Auflösung des Gesamtbilds (Pixel)",
           "Längere Seite des Bilds der ganzen Platine, das neben dem scharfen Ausschnitt "
           "erscheint; 4800 belegen bei großen Platinen etwa 60 MB."),
    Option("gui.assembly_cache_margin", "Oberfläche", "assembly_board", "CACHE_MARGIN",
           float, 0.75, False, "Bestückungsplan: Rand des Zwischenbilds",
           "Um diesen Anteil ist das scharfe Bild je Seite größer als der Ausschnitt; so "
           "weit lässt sich scharf verschieben."),
    Option("gui.assembly_mark_style", "Oberfläche", "assembly_marks", "MARK_STYLE",
           dict, "je Rolle", False, "Bestückungsplan: Darstellung der Markierungen",
           "Farbe, Füllung, Strichstärke und Standardtext je Rolle (Prüfspitze +/−, "
           "stecken, ziehen, gesteckt, Speisung, beteiligt). Wer markiert, kennt nur die Rolle."),
    Option("gui.assembly_probe_length_px", "Oberfläche", "assembly_marks", "PROBE_LENGTH_PX",
           int, 74, False, "Bestückungsplan: Länge der Prüfspitzen (Pixel)",
           "Multimeter-Prüfspitze von der Nadel bis zum Kabelansatz, unabhängig vom Zoom."),
    Option("gui.assembly_probe_angle", "Oberfläche", "assembly_marks", "PROBE_ANGLE",
           int, 55, False, "Bestückungsplan: Neigung der Prüfspitzen (Grad)",
           "Gegen die Waagerechte; die rote zeigt nach rechts oben, die schwarze nach links oben."),
    Option("gui.assembly_pin_pick_px", "Oberfläche", "assembly_marks", "PIN_PICK_PX",
           int, 10, False, "Bestückungsplan: Fangradius für Pins (Pixel)",
           "Ein Klick so nah an einem Pad meldet zusätzlich den Pin (Übernahme in den Editor)."),
    Option("gui.assembly_focus_alpha", "Oberfläche", "assembly_marks", "FOCUS_ALPHA",
           int, 95, False, "Bestückungsplan: Dämpfung beim Prüfen",
           "0…255; so stark tritt beim Prüfen alles außer den markierten Bauteilen zurück."),
    Option("gui.assembly_pin_font_share", "Oberfläche", "assembly_view", "PIN_FONT_SHARE",
           float, 0.55, False, "Bestückungsplan: Größe der Pin-Nummern",
           "Schrifthöhe als Anteil des Pin-Rasters des Bauteils auf dem Bildschirm."),
    Option("gui.assembly_pin_font_max_px", "Oberfläche", "assembly_view", "PIN_FONT_MAX_PX",
           int, 12, False, "Bestückungsplan: größte Pin-Nummer (Pixel)",
           "Stärker gezoomt wachsen die Pin-Nummern nicht weiter."),
    Option("gui.assembly_pin_font_min_px", "Oberfläche", "assembly_view", "PIN_FONT_MIN_PX",
           int, 6, False, "Bestückungsplan: kleinste Pin-Nummer (Pixel)",
           "Kleiner würde eine Pin-Nummer nicht gezeichnet (unlesbar): erst näher heranzoomen."),
    Option("gui.assembly_pin_single_mm", "Oberfläche", "assembly_view", "PIN_SINGLE_MM",
           float, 1.0, False, "Bestückungsplan: Raster einpoliger Bauteile (mm)",
           "Angenommenes Pin-Raster, wenn ein Bauteil nur einen Pin hat (Lötkontakt, Testpunkt)."),
    Option("gui.assembly_net_font_share", "Oberfläche", "assembly_view", "NET_FONT_SHARE",
           float, 0.72, False, "Bestückungsplan: Netzname je Bahnbreite",
           "Schriftgröße der Netznamen als Anteil der Leiterbahnbreite auf dem Bildschirm."),
    Option("gui.assembly_net_font_max_px", "Oberfläche", "assembly_view", "NET_FONT_MAX_PX",
           int, 14, False, "Bestückungsplan: größter Netzname (Pixel)",
           "Stärker gezoomt wachsen die Netznamen nicht weiter."),
    Option("gui.assembly_net_font_min_px", "Oberfläche", "assembly_view", "NET_FONT_MIN_PX",
           int, 7, False, "Bestückungsplan: kleinster Netzname (Pixel)",
           "Ist die Bahn schmaler, steht kein Name darauf: erst näher heranzoomen."),
    Option("gui.assembly_net_repeat_px", "Oberfläche", "assembly_view", "NET_REPEAT_PX",
           int, 260, False, "Bestückungsplan: Wiederholabstand der Netznamen (Pixel)",
           "Auf langen Leiterbahnstücken steht der Name etwa in diesem Abstand mehrfach "
           "(mindestens drei Namenslängen)."),
    Option("gui.assembly_side_width", "Oberfläche", "assembly_panel", "SIDE_WIDTH",
           int, 360, False, "Bestückungsplan: Breite der Seitenleiste (Pixel)",
           "Beim ersten Öffnen der Seitenleiste eines Plugins; danach gilt die gemerkte Breite."),
    Option("gui.require_shift_to_open_block", "Oberfläche", "schematic_view",
           "REQUIRE_SHIFT_TO_OPEN_BLOCK", bool, False, False, "Block nur mit Shift öffnen",
           "An = Shift+Doppelklick öffnet das Blockschaltbild, einfacher Doppelklick "
           "holt nur das Eigenschaften-Panel. Aus = Doppelklick öffnet direkt."),
    Option("gui.flag_details_only_if_ambiguous", "Oberfläche", "viewer",
           "FLAG_DETAILS_ONLY_IF_AMBIGUOUS", bool, True, False,
           "Fähnchen-Sprung: Bauteile nur bei Mehrdeutigkeit",
           "An = im Sprungmenü steht „(an C64, D1)“ nur, wenn das Label auf dem Blatt "
           "mehrfach vorkommt. Aus = immer die angehängten Bauteile zeigen."),
    Option("gui.schematic_always_white", "Oberfläche", "schematic_theme",
           "SCHEMATIC_ALWAYS_WHITE", bool, False, False, "Schaltplan immer weiß",
           "An = der Schaltplan bleibt auch im dunklen App-Design schwarz auf weiß (z.B. "
           "zum Vergleich mit dem PDF). Aus = er folgt Ansicht ▸ Dunkles Design."),
    Option("overlay.draw_ex_label", "Oberfläche", "overlays", "DRAW_EX_LABEL",
           bool, False, False, "Text „Ex“ am Ex-Kreis",
           "Beschriftung „Ex“ über dem Ex-Kreis des Overlays. Aus = nur der Kreis; "
           "der sagt es bereits und die Schrift stört bei eng stehenden Bauteilen."),
    Option("viewbar.icon_size", "Oberfläche", "viewer", "VIEW_BAR_ICON",
           int, 20, False, "Icon-Größe der Ansicht-Leiste [px]",
           "Größe der Icons in der Leiste über den Navigatoren; die Knöpfe sind 6 px "
           "größer, der linke Bereich wird nie schmaler als die Leiste."),
    Option("viewbar.fade_step_ms", "Oberfläche", "viewer", "FADE_STEP_MS",
           int, 40, False, "Takt der Icon-Überblendung [ms]",
           "Abstand der Stufen, mit denen die Einfärbungs-Icons der Ansicht-Leiste "
           "den Schein ein- bzw. ausblenden."),
    Option("tint.exbd_check_tint", "Oberfläche", "part_tint", "EXBD_CHECK_TINT",
           bool, False, False, "Befunde/Abdeckung im Ex-Blockdiagramm färben",
           "Bauteilfärbung (Farbe bzw. Glow) im ExBD auch für Befunde und die Abdeckung "
           "aller Checker. Aus = im ExBD nur die Ex-Abdeckung (scope „ex“, aus der "
           "Ex-Rechnung); Befunde sind Prüfthema der Schaltplanblätter."),
    Option("overlay.draw_docu_in_exbd", "Oberfläche", "overlays", "DRAW_DOCU_IN_EXBD",
           bool, False, False, "Ex=docu-Kreis im Ex-Blockdiagramm",
           "Grauer Kreis um Ex=docu-Bauteile auch im ExBD. Aus = dort nur die aktiven "
           "Ex-Bauteile kennzeichnen; in den Schaltplanblättern bleibt der Kreis immer."),
    Option("gui.layout_version", "Oberfläche", "viewer", "LAYOUT_VERSION",
           int, 6, False, "Version der Fenster-Aufteilung",
           "Kennung der in settings.json gemerkten Aufteilung (Docks, Tabs, Fenster). "
           "Hochzählen, wenn ein Dock dazukommt oder die Standard-Anordnung sich ändert: "
           "ältere gemerkte Aufteilungen werden dann verworfen."),
    Option("gui.show_urls", "Oberfläche", "part_props", "SHOW_URLS",
           bool, False, False, "URLs im Eigenschaften-Panel",
           "Datenblatt-/Produkt-URLs in der Eigenschaftsliste mitzeigen (zum Debuggen)."),
    Option("gui.findings_group_by_instance", "Oberfläche", "findings_dock", "GROUP_BY_INSTANCE",
           bool, True, False, "Befunde unter ihrer IC-Instanz",
           "Gruppierung „RefDes“ hierarchisch: Befund unter der IC-Instanz, für die sein "
           "Checker lief, darunter unter seinem Bauteil (N5 ▸ C13). False = flach nach "
           "Haupt-Bauteil (altes Verhalten)."),
    Option("gui.msg_max_chars", "Oberfläche", "findings_dock", "MSG_MAX_CHARS",
           int, 0, False, "Befundtext kürzen (Zeichen)",
           "0 = volle Meldung im Befunde-Baum; >0 = nach so vielen Zeichen mit „…“ "
           "abschneiden."),
    Option("gui.suppliers_show_nexar", "Oberfläche", "supplier_dialog", "SHOW_NEXAR",
           bool, False, False, "Lieferanten-Zugänge: Nexar/Octopart zeigen",
           "Den Abschnitt „Nexar / Octopart“ im Dialog Lieferanten-Zugänge zeigen. "
           "Standard aus, solange die Abfrage über Nexar nicht angebunden ist; "
           "gespeicherte Zugangsdaten bleiben auch ausgeblendet erhalten."),
    # --- Rechnungen (capabilities/calc) -----------------------------------------
    Option("calc.warmup_delay_ms", "Rechnungen", "calc_dock", "WARMUP_DELAY_MS",
           int, 1500, False, "Rechnungen nachladen nach (ms)",
           "So lange nach dem Start der App wartet das Dock „Rechnung“, bevor es "
           "Rechen-Engine und Anzeige mit Ladebalken nachlädt. Wird vorher eine Rechnung "
           "gewählt, beginnt das Laden sofort."),
    Option("calc.math_font", "Rechnungen", "calchtml", "MATH_FONT",
           str, '"Cambria Math", "STIX Two Math", math', False, "Formelschrift",
           "CSS-Schriftliste des Formelsatzes. Nur eine OpenType-MATH-Schrift dehnt "
           "Klammern und Wurzeln mit dem Inhalt (Cambria Math liegt Windows bei)."),
    Option("calc.mul_symbol", "Rechnungen", "calchtml", "MUL_SYMBOL",
           str, "dot", False, "Multiplikationszeichen",
           "„dot“ setzt ·, None nur Leerraum zwischen den Faktoren."),
    Option("calc.sig_digits", "Rechnungen", "calcunits", "SIG_DIGITS",
           int, 4, False, "Signifikante Stellen",
           "So viele signifikante Stellen zeigen Rechnungen bei Zahlen (deutsches Komma)."),
    # --- Stückliste (capabilities/bom, app/bom_export.py) -----------------------
    Option("bom.default_output", "Stückliste", "bom_export", "DEFAULT_OUTPUT",
           str, "../_DOCS/ASS_MD/BOM_<Kunde>_<Projekt>_Bill-of-Materials_Rev-<SCH-Version>",
           False, "Standard-Ausgabe",
           "Datei der Stückliste als Formel, relativ zum xaminer-Ordner: Platzhalter "
           "<Kunde>, <Projekt>, <SCH-Version>, <Bearbeiter>, <Ersteller>, <Prüfer> aus den "
           "Projektdaten, ohne Endung .xlsx; eine im Dialog eingetragene Formel geht vor."),
    Option("bom.default_calc_output", "Stückliste", "bom_export", "DEFAULT_CALC_OUTPUT",
           str, "../_DOCS/ASS_MD/BOM_<Kunde>_<Projekt>_Kalkulation_Rev-<SCH-Version>",
           False, "Standard-Ausgabe der Kalkulation",
           "Datei der Kalkulation (Art „Kalkulation“) als Formel wie die Standard-Ausgabe "
           "der Stückliste; eine eigene Datei, damit die Stückliste bleibt."),
    Option("pricing.cache_days", "Stückliste", "price_sources", "PRICE_CACHE_DAYS",
           int, 7, False, "Preise gelten (Tage)",
           "So lange gilt ein abgerufener Lieferantenpreis aus dem Zwischenspeicher des "
           "Benutzers, bevor die Kalkulation ihn neu abruft."),
    Option("pricing.request_pause", "Stückliste", "price_sources", "REQUEST_PAUSE",
           float, 0.2, False, "Pause zwischen Preisabfragen (s)",
           "Wartezeit zwischen zwei Abfragen bei einem Lieferanten."),
    Option("pricing.max_misses", "Stückliste", "price_sources", "MAX_MISSES",
           int, 3, False, "Abbruch nach Fehlschlägen in Folge",
           "So viele fehlgeschlagene Abfragen in Folge (Zeitüberschreitung, HTTP-Fehler) "
           "beenden den Preisabruf; einzelne Fehlschläge werden nur gemeldet."),
    Option("pricing.generic_equal_tolerance", "Stückliste", "generic_sourcing",
           "EQUAL_TOLERANCE", float, 0.01, False, "Generische Teile: Wert gleich (relativ)",
           "Relative Abweichung, bis zu der ein Herstellerteil denselben Wert hat wie das "
           "generische Bauteil (Regel equal in knowledge/bom/generic_sourcing.yaml)."),
    Option("pricing.generic_bound_tolerance", "Stückliste", "generic_sourcing",
           "BOUND_TOLERANCE", float, 0.02, False, "Generische Teile: Grenzwert (relativ)",
           "Spielraum der Regeln min/max für gerundete Angaben (0,063 W gegen 1/16 W)."),
    Option("partsdb.backup_keep", "Bauteil-DB", "partsdb.cli", "BACKUP_KEEP",
           int, 20, False, "Sicherungen: jüngste behalten",
           "So viele jüngste Sicherungen der Bauteil-DB (parts_backups/ neben der DB) "
           "bleiben immer liegen."),
    Option("partsdb.backup_days", "Bauteil-DB", "partsdb.cli", "BACKUP_DAYS",
           int, 30, False, "Sicherungen: Tage mit Tagessicherung",
           "Zusätzlich bleibt je Tag die erste Sicherung liegen, so viele Tage zurück."),
    Option("partsdb.backup_interval_h", "Bauteil-DB", "partsdb.cli", "BACKUP_INTERVAL_H",
           float, 1.0, False, "Sicherung vor dem Schreiben: Abstand [h]",
           "Vor dem ersten Schreiben eines Programmlaufs wird die Bauteil-DB gesichert, wenn "
           "die jüngste Sicherung älter ist als so viele Stunden."),
    Option("partsdb.busy_timeout_s", "Bauteil-DB", "partsdb.cli", "BUSY_TIMEOUT_S",
           int, 30, False, "Warten auf anderen Schreiber [s]",
           "So lange wartet ein Zugriff, wenn ein anderes Programm gerade in die Bauteil-DB "
           "schreibt, bevor er mit „database is locked“ abbricht."),
    Option("refsort.range_min", "Oberfläche", "refsort", "RANGE_MIN",
           int, 3, False, "Bezeichner-Bereich ab",
           "Ab so vielen aufeinanderfolgenden Bezeichnern wird ein Bereich geschrieben "
           "(C1-C4); darunter bleiben sie einzeln (C1, C2)."),
]

# Schalter der Plugins (app/plugins.py, `options`: Tupel in der Feldfolge von Option)
OPTIONS += [Option(*o) for o in plugins.options()]

BY_KEY = {o.key: o for o in OPTIONS}


def _resolve(opt):
    """(Modulobjekt, Attributname, Dict-Schlüssel oder None) — importiert bei Bedarf.
    Wirft ImportError, wenn das Modul im aktuellen Kontext nicht ladbar ist (die
    GUI-Module brauchen PySide6, die Checker nicht)."""
    mod = importlib.import_module(opt.module)          # auch Paketmodule (a.b)
    attr, _, sub = opt.path.partition(".")
    return mod, attr, (sub or None)


def get(key):
    """Aktueller Wert eines Schalters."""
    opt = BY_KEY[key]
    mod, attr, sub = _resolve(opt)
    val = getattr(mod, attr)
    return val[sub] if sub else val


def set(key, value):                                    # noqa: A001 (bewusst wie get/set)
    """Schalter setzen. Wirkt sofort auf alles, was danach gezeichnet/geprüft wird;
    bei `rebuild=True` muss dafür neu importiert/gerendert werden."""
    opt = BY_KEY[key]
    if value is None and opt.default is None:
        pass                                            # Standard „keiner“ (z.B. OUTER_BAND)
    elif opt.type is bool:
        value = bool(value)
    elif opt.type in (int, float):
        value = opt.type(str(value).replace(",", ".")) if isinstance(value, str)             else opt.type(value)
    mod, attr, sub = _resolve(opt)
    if sub:
        getattr(mod, attr)[sub] = value
    else:
        setattr(mod, attr, value)
    return value


def apply(values: dict) -> list:
    """Gespeicherte Werte {key: Wert} setzen (App-Start); unbekannte oder hier nicht
    ladbare Schalter und unpassende Werte werden übergangen -> [übergangene Schlüssel]."""
    skipped = []
    for key, value in (values or {}).items():
        opt = BY_KEY.get(key)
        if opt is None or (opt.choices and value not in opt.choices):
            skipped.append(key)
            continue
        try:
            set(key, value)
        except Exception:                               # Modul fehlt / Wert unbrauchbar
            skipped.append(key)
    return skipped


def deviations(values: dict) -> dict:
    """Von {key: Wert} nur, was vom Standard abweicht (das wird gespeichert)."""
    return {k: v for k, v in values.items() if k in BY_KEY and v != BY_KEY[k].default}


def reset(key):
    """Schalter auf den Auslieferungszustand zurücksetzen."""
    return set(key, BY_KEY[key].default)


def changed():
    """Alle Schalter, die vom Standard abweichen: [(key, aktuell, default)]."""
    out = []
    for o in OPTIONS:
        try:
            cur = get(o.key)
        except Exception:                               # Modul hier nicht ladbar
            continue
        if cur != o.default:
            out.append((o.key, cur, o.default))
    return out


def _main():
    """Verzeichnis auf der Konsole ausgeben (Abweichungen markiert)."""
    sys.stdout.reconfigure(encoding="utf-8")
    group = None
    for o in OPTIONS:
        if o.group != group:
            group = o.group
            print(f"\n{group}")
            print("-" * len(group))
        try:
            cur = get(o.key)
            mark = " " if cur == o.default else "*"
        except Exception as e:                          # z.B. GUI-Modul ohne PySide6
            cur, mark = f"<{type(e).__name__}>", "?"
        rb = " [Neuaufbau]" if o.rebuild else ""
        print(f" {mark} {o.key:36s} {str(cur):10s} (Standard {o.default!r}){rb}")
        print(f"     {o.module}.{o.path} — {o.help}")
    diff = changed()
    print(f"\n{len(OPTIONS)} Schalter, {len(diff)} abweichend vom Standard"
          f"{' (*)' if diff else ''}.")


if __name__ == "__main__":
    _main()
