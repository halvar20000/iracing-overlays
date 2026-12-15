# iRacing Kamera – Stream-Deck-Plugin

Eine Taste pro iRacing-Kameragruppe (TV1, TV2, TV3, Blimp, Chase, Gyro, Pit Lane …).
Das Plugin spricht **direkt mit iRacing** über das iRacing-SDK. Es braucht weder
unsere Overlays noch ATVO oder ein anderes Programm.

Die Kamera wird über ihren **Namen** gewählt, nicht über eine Nummer. Die Nummern der
Kameragruppen unterscheiden sich je nach Strecke und Kameradatei und können sich mit
einem iRacing-Update verschieben. Der Name bleibt. Groß-/Kleinschreibung und Leerzeichen
sind egal: „TV 1“ findet „TV1“, „Pit“ findet „Pit Lane“.

## Installieren

1. `dist/com.halvar.ircam.streamDeckPlugin` doppelklicken. Die Stream-Deck-App
   (ab Version 7.1) installiert das Plugin.
2. In der App rechts in der Liste: **iRacing Kamera → Kameragruppe** auf eine Taste ziehen.
3. Taste anklicken. Unten im Einstellungsfenster:
   - **Kamera:** Liste der Kameras der aktuellen Strecke. Die Liste kommt, sobald
     iRacing läuft und du in einer Session bist, auch als Zuschauer.
   - oder **Name:** von Hand eintragen, z. B. `TV1`, `Blimp`, `Gyro`.
4. **Aussehen** (ebenfalls im Einstellungsfenster):
   - **Text:** leer = Kameraname. Für eine zweite Zeile Enter drücken oder `|` schreiben,
     z. B. `Drone | Parab.`. Lange Namen werden von selbst auf zwei Zeilen verteilt.
   - **Symbol:** „Auto“ wählt passend zum Namen (TV, Drohne, Heli, Blimp, Kurve, Schikane,
     Box, Auto, Start-Kamera = Zielflagge …), oder eins aus der Liste. „Abc“ = nur Text, groß in der Mitte.
   - **Farbe:** Kreis mit Farbverlauf = automatisch passend zum Symbol (TV blau, Kurven lila,
     Drohne orange …), sonst eine Farbe aus der Liste oder eine eigene.
   - Das Feld **Titel** der Stream-Deck-App wird nicht angezeigt, der Text steht im Bild.
5. Für jede weitere Kamera die Aktion noch einmal auf eine Taste ziehen.

## Ganze Seite mit allen Kameras (Import pro Strecke)

1. iRacing starten und in die Session der Strecke gehen (Zuschauer reicht).
2. In der Stream-Deck-App eine beliebige „Kameragruppe“-Taste anklicken, auf dem
   Stream Deck, das die Seite bekommen soll.
3. Unten **„Seite mit allen Kameras dieser Strecke erstellen“** drücken.
4. Die App fragt, ob sie das Profil **„iRacing Kameras – <Strecke>“** importieren soll →
   ja. Eine Taste pro Kamera, in der Reihenfolge von iRacing. Passen nicht alle auf
   eine Seite, gibt es mehrere Seiten mit Weiter- / Zurück-Taste unten rechts.
5. Danach ist es ein normales Profil: Tasten löschen, verschieben, umfärben.

Die Datei liegt zusätzlich unter `Dokumente\iRacing Kamera\Kameras <Strecke>.streamDeckProfile`
(doppelklicken, falls die App nicht von selbst fragt). Geht bisher nur für
**Stream Deck XL** und **Stream Deck MK.2 (15 Tasten)**, andere Geräte melden das.
Für jede Strecke neu erstellen.

## Kamera-Plätze: eine Seite für jede Strecke (z. B. die iRacing-Seite der XL-Decks)

Statt eines Kameranamens merkt sich eine **Kamera-Platz**-Taste nur eine Nummer: Platz 1, 2, 3 …
Sie zeigt die Kamera, die auf der **gerade geladenen Strecke** an diesem Platz steht (Reihenfolge
wie in iRacing), mit Name, Symbol und Farbe, und schaltet beim Drücken auf sie. Gibt es dort keine
Kamera, bleibt die Taste dunkel. Dieselbe Seite passt so zu jeder Strecke, ein Import pro Strecke
ist nicht mehr nötig. Das passt zum Plugin „OBS Seitenwechsel“: Szene iRacing → iRacing-Seite →
dort stehen von selbst die Kameras der aktuellen Strecke.

**Einrichten (einmal):**
1. Eine beliebige Kamera-Platz-Taste anlegen (rechts in der Liste: **iRacing Kamera → Kamera-Platz**)
   auf dem Deck, das die Seite bekommen soll, und anklicken.
2. Unten **„Seite mit Kamera-Plätzen erstellen“**. Die App fragt, ob sie das Profil
   **„iRacing Kamera-Plätze“** importieren soll → ja. Auf dem XL: Plätze 1–31, unten rechts
   **„Weitere Kameras“**.
3. In diesem Profil alle Tasten markieren, kopieren und auf der iRacing-Seite von XLlinks bzw.
   XLrechts einfügen. Geht das Markieren vieler Tasten nicht, Taste für Taste.
   Danach kann das Profil „iRacing Kamera-Plätze“ gelöscht werden.

**Weitere Kameras:** Hat die Strecke mehr Kameras als Platz-Tasten (FCP bis etwa 35), blättert diese
Taste **alle** Platz-Tasten um so viele Plätze weiter, wie es Platz-Tasten gibt. Auf der Taste steht,
welche gerade zu sehen sind („1–31 / 35“). Nach der letzten Seite geht es wieder von vorn los. Eine
neue Strecke fängt immer bei Platz 1 an.

**Zwei Decks:** Auf dem zweiten Deck die Seite mit **„ab Platz 32“** erstellen. Dann zeigen beide
zusammen 62 Kameras, und „Weitere Kameras“ blättert beide gemeinsam.

**Platz ändern:** Taste anklicken, Feld **Platz**. Leer = nach der Position der Taste (Zeile für Zeile).

Die Tasten mit festem Kameranamen („Kameragruppe“) bleiben, wie sie sind. Beide Arten lassen sich
auf einer Seite mischen.

## Auf der Taste

- Symbol oben, Text darunter, in der gewählten Farbe.
- **Grün mit grünem Rahmen:** Diese Kamera ist gerade aktiv. Das gilt auch, wenn sie in
  iRacing selbst oder mit einem anderen Programm umgeschaltet wurde.
- **Blass und rot durchgestrichen:** Diese Kamera gibt es auf der aktuellen Strecke nicht.
- **Warndreieck nach dem Drücken:** iRacing läuft nicht, oder es gibt die Kamera hier nicht.

## Wie es schaltet

- Das Auto bleibt dasselbe, nur die Kameragruppe wechselt.
- Ist in iRacing „Most Exciting“ (automatische Kameraauswahl) an, schaltet das Plugin
  sie beim Drücken aus. Sonst würde iRacing sofort wieder umschalten. Die Einstellung
  „UI ausgeblendet“ bleibt dabei unverändert.
- iRacing **nicht** als Administrator starten, die Stream-Deck-App auch nicht. Sonst
  kommen die Nachrichten nicht an.

## Entwickler

```
npm install
npm run build     # bin/plugin.js + koffi (nur die Windows-Dateien)
npm test          # 95 Tests, inkl. Ende-zu-Ende mit nachgebautem iRacing-Speicher
npm run pack      # dist/com.halvar.ircam.streamDeckPlugin
```

- `src/irsdk.js`: Speicher-Layout, Session-YAML, Name → Gruppe, Nachrichten. Reine Funktionen.
- `src/camera.js`: `CameraControl`, liest und schaltet. Speicher und Broadcast werden übergeben.
- `src/win.js`: Windows-Teil über koffi (FFI): `OpenFileMappingW` /
  `MapViewOfFile` auf `Local\IRSDKMemMapFileName`, `SendNotifyMessageW` mit
  `IRSDK_BROADCASTMSG`.
- `src/keyimage.js`: Tastenbilder als SVG (Symbole, Farben, Text auf zwei Zeilen).
- `src/profile.js`: Profil-Dateien (.streamDeckProfile): alle Kameras einer Strecke oder Kamera-Plätze, eigenes ZIP ohne Zusatzpaket.
- `src/slots.js`: Kamera-Platz → Kamera, Blättern, Text der Taste „Weitere Kameras“.
- `src/plugin.js`: Stream-Deck-Anbindung (SDK 3).
- Getestet mit einem künstlichen iRacing-Speicher. Der erste Test mit echtem iRacing
  steht noch aus.
