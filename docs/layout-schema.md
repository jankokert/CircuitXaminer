# Layout-Modell (`layout/1`)

Status: **[R]** Referenz. Erzeugt von
[`capabilities/layout/build_layout.py`](../capabilities/layout/build_layout.py) nach
`import_L1/<Projekt>_layout.json`; quellneutral, damit weitere CAD-Formate dieselbe Form
füllen. Heute gefüllt aus Pulsonix-`.pcb` (`cad_type: pulsonix`), Altium-`.PcbDoc`
(`cad_type: altium`,
[`altium_pcbdoc.py`](../capabilities/layout/altium_pcbdoc.py)) und KiCad-`.kicad_pcb`
(`cad_type: kicad`, [`kicad_pcb.py`](../capabilities/layout/kicad_pcb.py)).

Längen in mm, bezogen auf den Koordinatenursprung des Layouts (derselbe wie im
Pick-and-Place-Report), y nach oben, Winkel in Grad gegen den Uhrzeigersinn.

```json
{
  "schema": "layout/1", "units": "mm", "source": "Board.pcb",
  "board": [ {"pts": [[x, y], …], "closed": true} ],
  "components": [ {
      "refdes": "C47", "side": "top", "pos": [x, y], "angle": 90.0,
      "footprint": "0402_KOND_0h55",
      "outline": [ {"pts": […], "closed": true} ],
      "label": {"text": "C47", "pos": [x, y], "angle": 0.0, "height": 0.6,
                "valign": "middle"},
      "texts": [ … wie label … ],
      "pins": [ {"num": "1", "pos": [x, y]} ]
  } ],
  "texts": [ {"side": "top", … wie label …} ],
  "silk_outlines": true,
  "surface": { "top": { … }, "bottom": { … } }
}
```

| Feld | Bedeutung |
|---|---|
| `board` | erste Punktliste = Kontur, weitere = Ausschnitte |
| `outline` | Umrisse der Lage „Assembly“ der Bauteilseite, absolut; Bögen als Polygonzug. Kann leer sein |
| `label` | RefDes-Text, `null` wenn ausgeblendet. Text immer waagerecht zentriert; `valign` `middle` = Anker in der Mitte, `bottom` = Anker unten |
| `texts` (Bauteil) | weitere Anzeigen und Texte auf den beiden Seitenlagen (z.B. Pinnummern) |
| `pins` | Pad-Nummer und Lage |
| `side` | `bottom` = auf die Unterseite gespiegelt platziert |
| `kind` | `testpoint` = Testpunkt (Pulsonix: freies Symbol, dessen Pad einen Testpunkt TP<n> trägt; Seite aus der Lage des Pads). Ohne Bestückungsumriss ist `outline` die Pad-Form; `label` ist `null`. Fehlt bei gewöhnlichen Bauteilen |
| `silk_outlines` | `true` (fehlt = `true`): der Bestückungsdruck zeigt zusätzlich Umrisse und RefDes der Bauteile (Pulsonix). `false`: `surface.*.silk`/`silk_texts` sind schon der vollständige Druck (Altium, KiCad) |

### Quelle je Layout-Typ

| Feld | Pulsonix | Altium | KiCad |
|---|---|---|---|
| `refdes` | Attribut `<Component Name>` | Text mit Kennzeichen „Designator“ (mit Kanal, z.B. U7A); fehlt er, `SOURCEDESIGNATOR` | `fp_text reference` bzw. ab KiCad 8 `property "Reference"` |
| `outline` | Lage „Assembly Top/Bottom“ | je Bauteil die erste gefüllte Lagenart Assembly → 3D Body → Courtyard → Bestückungsdruck (Lagentyp `MECHKIND`, nicht der Name) | erste gefüllte Lage Fab → Courtyard → Bestückungsdruck der Bauteilseite |
| `label` | Lage „Component Name …“ | Sonderzeichenkette `.Designator` auf Designator-/Assembly-Lage, sonst der Designator im Druck; Mitte der Textfläche | `${REFERENCE}` auf der Fab-Lage, sonst der RefDes-Text (auch ausgeblendet); Mitte der Textfläche (Breite geschätzt) |
| `texts` (frei) | Lagen „Assembly/Component Name“ | Texte ohne Bauteil auf Designator-/Assembly-Lage | `gr_text` auf der Fab-Lage |

## `surface`: die Platinenoberfläche

Je Außenseite (`top`, `bottom`):

| Liste | Inhalt |
|---|---|
| `areas` | Kupfer: `pts`, `closed`, Strichbreite `w`, `holes` (Ausschnitte); `exposed` = liegt ohne Lötstopp |
| `tracks` | Leiterbahnen: `pts`, `w`, `net` (Netzname; Pulsonix: Besitzer-Netz, Altium: Netzindex → `Nets6`, KiCad: Netztabelle, Name wie im Schaltplan-Import ohne führendes „/“) |
| `pads` | Pads, Vias, Befestigungsbohrungen: Ort `p`, Drehung `a`, Form `s` (`round`, `square`, `rect`, `poly`), `w`, `h`, Eckenradius `r`, Punkte `pts` (relativ, nur `poly`), `open` (Lötstoppöffnung als Form oder `null`), `drill`, `bare` (ohne Kupferring) |
| `mask` / `mask_texts` | weitere Öffnungen im Lötstopp |
| `silk` / `silk_texts` | freie Linien und Texte des Bestückungsdrucks (Umrisse und RefDes stehen bei den Bauteilen) |
| `copper_texts` | Schrift auf dem Kupfer |

Texte mit `halign: "left"` sind unten links verankert, sonst waagerecht zentriert.

Gezeichnet wird erst in der App
([`capabilities/layout/render_layout.py`](../capabilities/layout/render_layout.py)): je
Seite so, wie man die Platine sieht (unten gespiegelt), in Schritten von 90° drehbar.

Nicht enthalten: Bestückung/Variante (kommt aus dem Schaltplan), Testpunkte, Netze der
Pads und Flächen (nur Leiterbahnen tragen ihr Netz).
