# Checkliste KI-Stream (Stream-PC)

Vor jedem KI-Stream von oben nach unten abhaken. Alles hier ist schon einmal
schiefgegangen. Stand: 03.12.2026 (nach Combined Cup Snetterton).

## A. Einmal einrichten (danach nur noch prüfen)

**OBS-Quellen, Szene Moderator**

- [ ] **`commentary_voice`** (Stimme): Haken bei **„Control audio via OBS“**.
      Ohne den Haken geht die Stimme in die Windows-Lautsprecher statt in den
      Stream (Snetterton: nach Gabis Begrüßung war nichts mehr zu hören).
- [ ] Mixer → Zahnrad → Erweiterte Audioeigenschaften → `commentary_voice` →
      Audioüberwachung **„Monitor and Output“**.
- [ ] `commentary_voice` im Mixer **nicht stummgeschaltet** – auch beim
      Human-Stream (sonst ist „Frag Claude“ nicht zu hören; sie gibt nur Ton aus,
      wenn etwas gesprochen wird). Stand 06.12. war sie stumm.
- [ ] `iRacingSound` (Szene iRacing): Audioüberwachung **„Output only“**
      (Monitor aus). „Monitor and Output“ = du hörst iRacing doppelt / mit Echo.
- [ ] OBS-**Profile** („AI Streaming“ / „Human Streaming“) ändern nur Stream-
      und Aufnahme-Einstellungen. Quellen, Mixer und Ton gehören zur
      Szenensammlung „Unbenannt“, die beide Profile teilen.
- [ ] **Nur EINE Stimmen-Quelle.** Zwei Stimmen-Seiten (z. B. „AI Commentary_Voice“)
      stören sich gegenseitig. Löschen. `Commentary` (Textzeile) darf bleiben.
- [ ] `Gabi Ruhe` + `Gabi`: beide ausgeblendet, Schleife bei `Gabi` aus. Alte
      Test-Quellen (`Gabi_willkommen`) löschen.
- [ ] `Streckenvideo`: Medienquelle, ausgeblendet, „Wiedergabe neu starten, wenn
      Quelle aktiv wird“ aus. Liegt in der Liste **über** Tabelle, Streckenführung
      und Gabi Ruhe.
- [ ] `Streckenort` **entfernt** (der Anflug ist schon im Streckenvideo).
- [ ] `Letztes Rennen`, `Tabelle`, `Ergebnis` (results_solid), `Meisterschaft`
      (champ_solid): seitlich neben Gabi, nicht über der Bildmitte.

**OBS-Quellen, Szene iRacing**

- [ ] `commentary_voice` = **dieselbe** Quelle wie in Moderator
      („+“ → Browser → „Bestehende hinzufügen“).
- [ ] `Wetter` (weather.html), `Duell` (catch.html, 1100 × 150),
      `Fahrer des Tages` (dotd.html): ausgeblendet, die REGIE blendet sie ein.

**Intro / Outro**

- [ ] Songquelle in Intro (und Outro) **eingeblendet**, „Wiedergabe neu starten,
      wenn Quelle aktiv wird“ an.
- [ ] Outro-Szene gewünscht? ⚙ Einstellungen → show_config → „Szene am Ende“.

## B. Vor jedem Stream (am Renntag)

**Zuerst: ☰ Seiten → „Stream vorbereiten“ (http://localhost:5000/stream)**

- [ ] Modus wählen (🤖 KI / 🎙 Mensch – „laut CLS“ steht am Vorschlag) →
      **„✔ Alles umstellen“**. Stellt um: KI-Show + Startzeit, REGIE,
      Meisterschaft 5010 (Liga / Saison), MyCam, Gabi / Gabi Ruhe aus, Stimme
      (Ton über OBS, nicht stumm, Monitor and Output), **Streckenvideo,
      Streckenführung und Zoom-in auf die heutige Strecke** (sucht auch im
      geteilten Drive G:\…\Stream Sharing).
- [ ] KI-Stream: das OBS-Makro auf die Zeit stellen, die oben im orangen
      Kasten steht („Stream spätestens um … starten“ = Startzeit der
      Moderation minus 4 Min Intro). Startet das Makro erst zur Startzeit,
      beginnt Gabi sofort und vom Intro bleibt nichts.
- [ ] Was danach noch **rot** ist, von Hand erledigen (z. B. fehlendes Video /
      Bild im Drive, Overlay nicht gestartet). Die Punkte unten, die die
      Seite erledigt, nur noch kurz gegenlesen.

**Launcher**

- [ ] „Update & restart“, falls das Banner da ist.
- [ ] Laufen: 5000, 5002, 5005, 5010, 5011, 5015, 5016 (+ was in den Szenen liegt).

**iRacing**

- [ ] FCP-Kameras für die Strecke gewählt / kopiert? Dann iRacing **einmal ganz neu
      starten**, bevor man der Session beitritt. Sonst landen die Kameras an
      falschen Stellen (Andreas, 10.12.2026).

**Einstellungen (⚙ Einstellungen)**

- [ ] show_config → **Startzeit** der Moderation (z. B. 19:45).
- [ ] show_config → **Rennen pro Runde**, wenn es 2 Rennen gibt:
      `{"<liga-slug>": 2}`.
- [ ] show_config → „Minuten vor der Startzeit vorbereiten“ = **20** (nicht mehr,
      sonst wird das Skript stündlich neu geschrieben = neue Gabi-Videos).
- [ ] replay_pc_config → **url leer**, wenn der Replay-PC nicht mitläuft.
- [ ] Nach dem Speichern 5000 neu starten.

**Meisterschaft (http://localhost:5010)**

- [ ] **Liga + Saison des heutigen Rennens** eingestellt, Modus manual.
      (Snetterton: stand noch auf IEC → Gabi hätte IEC-Tabellen gezeigt.)

**OBS**

- [ ] **Makro „Stream starten“ mindestens 15 Min. VOR der Startzeit der
      Moderation** (Moderation 19:45 → Makro 19:30). Startet der Stream erst zur
      Startzeit, schaltet die Moderation sofort um und das Intro ist nur 1–2 s
      zu sehen (Snetterton).
- [ ] `Streckenvideo`: Video der **heutigen** Strecke drin.
- [ ] `Streckenführung`: Plan der **heutigen** Strecke drin.

**iRacing auf dem Stream-PC**

- [ ] Vor dem Skript als Zuschauer (Watch) in der Session.

**Skript + Gabi (http://localhost:5000/show)**

- [ ] „OBS prüfen“: alle Haken (optional fehlende sind ok).
- [ ] **Einmal** „Skript neu schreiben“ (wenn iRacing in der Session ist), lesen:
      richtige Liga, richtiges letztes Rennen, richtige Tabelle, kein Tippfehler.
- [ ] **„💾 Skript speichern“** (der Knopf erscheint erst nach einer Änderung:
      am Ende eines Textfelds ein Leerzeichen tippen – wird beim Speichern
      entfernt, der Text bleibt gleich, kein neues Video). Danach Begrüßung / Übergabe nicht mehr ändern
      (jede Änderung = neues bezahltes Video).
- [ ] GABI-VIDEOS auf `/show` **und** `/abspann` auf „automatisch“. **Kein altes
      Video auswählen**, außer es ist sicher von heute (die Liste zeigt auch
      Videos anderer Rennen; ein Video von einem anderen Tag ist rot markiert).
      Eine Auswahl gilt nur am selben Tag, am nächsten Renntag steht wieder
      alles auf „automatisch“ (seit 03.12.; vorher galt sie für immer – darum
      bekam der Abspann in Snetterton kein neues Abschiedsvideo).
- [ ] Nach 5–10 Min. Seite neu laden: Begrüßung + Übergabe „🎬 Video fertig“.
      „Fehler“ = meist sync.so-Credits leer → aufladen, Text minimal ändern,
      speichern.

**Stimme testen (nicht mit der Moderation – die läuft sonst abends nicht mehr)**

- [ ] http://localhost:5000/ask → Frage tippen → ▶ Abspielen →
      im OBS-Mixer schlägt **`commentary_voice`** aus und du hörst sie.

## C. Nach dem Strecken-Abschnitt (während des Streams)

- [ ] Kam kein Video: auf `/show` im Log nachsehen („Kein Streckenvideo …“ /
      „Video … läuft“) und den Eintrag notieren – nach einem Neustart von 5000
      ist er weg.
