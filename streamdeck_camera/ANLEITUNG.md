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
npm test          # 61 Tests, inkl. Ende-zu-Ende mit nachgebautem iRacing-Speicher
npm run pack      # dist/com.halvar.ircam.streamDeckPlugin
```

- `src/irsdk.js`: Speicher-Layout, Session-YAML, Name → Gruppe, Nachrichten. Reine Funktionen.
- `src/camera.js`: `CameraControl`, liest und schaltet. Speicher und Broadcast werden übergeben.
- `src/win.js`: Windows-Teil über koffi (FFI): `OpenFileMappingW` /
  `MapViewOfFile` auf `Local\IRSDKMemMapFileName`, `SendNotifyMessageW` mit
  `IRSDK_BROADCASTMSG`.
- `src/keyimage.js`: Tastenbilder als SVG (Symbole, Farben, Text auf zwei Zeilen).
- `src/plugin.js`: Stream-Deck-Anbindung (SDK 3).
- Getestet mit einem künstlichen iRacing-Speicher. Der erste Test mit echtem iRacing
  steht noch aus.
