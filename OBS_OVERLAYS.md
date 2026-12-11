# OBS-Overlays — Übersicht (Stand 10.10.2026)

In OBS: **Browserquelle → „Lokale Datei" → Datei aus `obs_loaders/`** wählen
(der Loader wartet von selbst, bis das Overlay läuft). Danach Breite/Höhe wie
unten eintragen und **Strg+R** (Transformation zurücksetzen).

Die Größen sind **empfohlene Quellgrößen**. Alle Stream-Overlays haben einen
transparenten Hintergrund — etwas zu viel Platz ist unsichtbar und schadet
nicht. Größer machen ohne Unschärfe: `?zoom=1.5` an die URL hängen und
Breite/Höhe mit demselben Faktor multiplizieren (dann eine URL-Quelle statt
Loader-Datei verwenden).

✓ = gemessen · ≈ = aus dem Layout geschätzt

**Blättern / Scrollen (seit 25.10.2026): nur noch per Stream-Deck-Seitentasten**
(`5001/nav/next|prev|first`, siehe `streamdeck_icons/README.md`) — kein
Overlay wechselt die Seite oder scrollt mehr von selbst. Der alte Timer pro
Quelle: `?auto=1` (+ `?secs=`), `?cycle=20` (lastrace / table) oder
`?autoscroll=1` (results, results_lite, klassisches Grid).

## Rennen live

| Overlay | Port / Pfad | Loader-Datei | Größe (B × H) |
|---|---|---|---|
| Standings Tower | 5005 `/` | `standings.html` | ✓ 456 × 640 (22 Fahrer; +25 px je Fahrer). Große Felder: URL-Quelle `http://localhost:5005/?rows=25` = Top 24 + Auto der Kamera ≈ 456 × 720. Gelbe Positionsnummer = Offtrack / Runde verdorben, `?offtrack=0` aus. Schwarz-weiße Flagge = Verwarnung von iRacing, `?wflag=0` aus |
| Standings Tower mit Autos (Lackierung statt Markenlogo) | 5005 `/cars` | `standings_cars.html` | ≈ 498 × 640 (42 px breiter als der normale Tower; `?view=` Blickwinkel) |
| Standings Tower mit Autos, ohne +/- | 5005 `/cars/nodelta` | `standings_cars_nodelta.html` | ≈ 498 × 640 |
| Standings Tower ohne +/- | 5005 `/nodelta` | `standings_nodelta.html` | ≈ wie der normale Tower (456 breit; Zeitspalten breiter statt +/-). Mehrklassen: `?classrows=N` = Top N je Klasse. Strafen aus 5019 (DT / SG / +5s / DSQ / INV): `?pen=0` aus, `?warn=1` mit Verwarnungen |
| Schnellste Runde (Banner) | 5005 `/fastest` | `fastest.html` | ✓ 620 × 60 |
| Biggest Movers | 5005 `/movers` | `movers.html` | ✓ 536 × 145 |
| Abstandsbalken (Gap Bar) | 5005 `/gapbar` | `gapbar.html` | ✓ frei wählbar × 135 (füllt die Breite) |
| Reifen nach dem Boxenstopp | 5005 `/pittires` | `pittires.html` | ≈ 680 × 230 — Karte für ~15 s nach jedem Stopp (`?secs=`); Daten aus der RaceLogger.exe der Fahrer, siehe REIFEN_LIVE.md |
| Reifen aller Boxenstopps (Liste) | 5005 `/pittires/list` | `pittires_list.html` | ≈ 780 × 450 (12 Stopps, `?top=`) |
| Überhol-Ticker | 5000 `/ticker` | `ticker.html` | ✓ 650 × 56 |
| Kommentar (REGIE) | 5000 `/commentary/overlay` | `commentary.html` | ≈ 1130 × 110 (zwei Zeilen; `?width=` ändert die Breite) |
| Frag Claude: Status (HÖRT ZU / DENKT NACH / ANTWORT BEREIT) | 5000 `/ask/overlay` | `ask_status.html` | ≈ 520 × 90, unsichtbar wenn nichts läuft (`?text=1` mit Frage + Antwort, `?demo=1`), siehe FRAG_CLAUDE.md |
| Kommentar-Stimme (REGIE) | 5000 `/commentary/voice` | `commentary_voice.html` | unsichtbar, nur Ton — in OBS **„Audio über OBS steuern“** anhaken (beliebige Größe, z. B. 400 × 100) |
| Driver Card | 5017 | `driver.html` | ✓ 1000 × 130 |
| Driver Card ohne iRating / Safety Rating | 5017 `/simple` | `driver_simple.html` | ✓ 800 × 130 |
| Fahrer + Auto (Teamrennen: Teamname + alle Fahrer, sonst Fahrer + Team + Zeiten) | 5017 `/combo` | `driver_combo.html` | ✓ 700 × 200 (`?team=1\|0` erzwingt die Ansicht, `?max=4` Fahrerzahl, Feld = Klassenfarbe im Mehrklassenfeld, sonst grün; `?color=1f9e3a` feste Feldfarbe, `?alpha=0.75` Deckkraft von Leiste + Feld 0-1, 1 = deckend, `?demo=1\|2`) |
| Livery (Auto der Kamera) | 5006 | `livery.html` | ≈ 800 × 350 |
| Track Map | 5007 | `trackmap.html` | ≈ 1000 × 600 (skaliert mit); Kurvennummern, `?turns=0` blendet sie aus |
| Race Control (Gelbphase, Strafen-Flaggen, iRaceControl-Meldungen) | 5019 | `rc_banner.html` | ≈ 950 × 120 (siehe RACE_CONTROL.md). rc_config `hide_sources` = diese OBS-Quellen während einer Meldung ausblenden |
| Flaggen (weiß / kariert / gelb / grün; `?caution=0` nur weiß + kariert, gelb während der ganzen Caution, `?yellow=short` nur 10 s) | 5008 | `flag.html` | ≈ 480 × 300 |
| Neuer Führender (Banner) | 5018 | `leader.html` | ≈ 760 × 220 |
| Catch-Up Battle | 5015 | `catch.html` | ≈ 1100 × 150 |
| Zweikampf: aktueller Abstand (F1-Stil) | 5015 `/gap` | `battle_gap.html` | ✓ 1040 × 115 |
| Zweikampf: „Chasing X for 5th" | 5015 `/chasing` | `chasing.html` | ✓ 680 × 115 |
| Zweikampf: letzte 4 Runden | 5015 `/laps` | `last_laps.html` | ✓ 860 × 140 |
| Kurven-Label „TURN 11" (Auto der Kamera) | 5012 `/turn` | `turn.html` | ✓ 260 × 90 (`?names=1` + Kurvenname ≈ 260 × 115) |
| Top Speed im Sektor der Kamera (Top 5 + Auto der Kamera) | 5014 `/speed` | `topspeed.html` | ✓ 456 × 390 (`?top=3` ≈ 456 × 310) |
| Wetter-Leiste | 5016 | `weather.html` | ✓ 980 × 100 |
| Session-Info (Restzeit) | 5011 | `sess.html` | ≈ 300 × 120 |
| Renn-Uhr (Logo, Session, Restzeit, Flaggen-Balken) | 5011/clock | `sess_clock.html` | 340 × 340 (`?size=300` Durchmesser, `?logo=<url>\|0`, `?flag=0`, `?demo=1`) |
| Stream-Countdown „Gleich geht's los“ (Ziel automatisch = Streamstart am Renntag: PCC 19:40, SFL / CC 19:45, WCT 19:00, IEC 17:00, Daten aus CLS; + Twitch-Streamplan) | 5011/countdown | `countdown.html` | 480 × 170 (`?offset=-40` = Pre-Race, Min. vor Streamstart, `?league=cas-gt3-wct`, `?source=cls\|twitch`, `?to=2026-11-17T19:30`, `?title=`, `?end=`, `?info=0`, `?days=auto\|0`, `?zoom=`, `?demo=1`) |
| LIVE / REPLAY-Badge | 5004 | `live.html` | ≈ 300 × 80 |
| Meisterschaft live (Top 10) | 5010 `/overlay` | `champ.html` | ✓ 540 × 545 (`?top=0` = alle ≈ 540 × 1530) |
| Titelkampf (Duell) | 5010 `/duel` | `duel.html` | ✓ 676 × 125 |
| Driver of the Day (live, vorläufig) | 5013 | `dotd.html` | ✓ 600 × 520 |
| Rennverlauf-Grafik (Logger) | 5009 `/chart/render` | `logger_chart.html` | ✓ 600 × 360 |
| Twitch-Chat + Zuschauerzahl | — (eigenständig) | `twitch_chat.html` | ✓ 420 × 600 |
| YouTube-Livestream (Bild-im-Bild) | 5005 `/youtube` | **keine** — URL-Quelle `http://localhost:5005/youtube` (lokale Datei geht bei YouTube nicht) | ✓ 1280 × 720, Video wählen unter `/youtube/setup` |

## Qualifying

| Overlay | Port / Pfad | Loader-Datei | Größe (B × H) |
|---|---|---|---|
| Quali-Delta (zur Pole) | 5014 | `delta.html` | ≈ 480 × 160 |
| Quali-Delta (zur eigenen Bestzeit) | 5014 `/own` | `delta_own.html` | ≈ 480 × 160 |
| Startaufstellung | 5001 | `grid.html` | 900 × 620 (`?zoom=` skaliert; Seiten per Stream Deck `5001/nav/next`) |
| Startaufstellung mit Autos | 5001/cars | `grid_cars.html` | 900 × 770 (Lackierungen aus iRacing; `?view=` Blickwinkel, `?head=` / `?accent=` Farben; gleiche Seiten-Tasten) |
| Startaufstellung, eine Reihe | 5001/row | `grid_row.html` | 1000 × 680 (zwei Autos = eine Startreihe auf Asphalt mit Startboxen; Weiter-Taste = nächste Reihe; echte Lackierung von der Seite) |
| Startaufstellung, eine Reihe von oben | 5001/row/top | `grid_row_top.html` | 1000 × 680 (wie oben, Autos von oben GEZEICHNET in den Hauptfarben der Lackierung — iRacing rendert nur die Seitenansicht) |
| Beste Sektoren + theoretische Bestzeit | 5014 `/sectors` | `sectors.html` | ✓ 456 × 280 (3 Sektoren; +40 px je weiterem Sektor) |

## Vor dem Rennen / Moderatoren-Bildschirm (Daten aus CLS, deckende Panels)

| Overlay | Port / Pfad | Loader-Datei | Größe (B × H) |
|---|---|---|---|
| Letzte Runde: Rennen 1 → 2 → Combined | 5010 `/lastrace` | `lastrace.html` | ✓ 576 × 600 (+27 px je Fahrer über 20) |
| Tabelle vor der Runde | 5010 `/table` | `table.html` | ✓ 576 × 780 |
| Streckenort: Satellitenkarte, fliegt auf die Strecke (KI-Moderation) | 5007 `/location` | `location.html` | ✓ 1280 × 720 |
| Pro/Am: nur eine Klasse (KI-Moderation) | 5010 `/lastrace/pro`, `/lastrace/am`, `/table/pro`, `/table/am` | `lastrace_pro.html`, `lastrace_am.html`, `table_pro.html`, `table_am.html` | ✓ wie oben |
| RSVP-Übersicht | 5010 `/rsvp` | `rsvp.html` | ✓ 576 × 170 |
| Saison-Statistik | 5010 `/stats` | `stats.html` | ✓ 776 × 400 |
| Driver of the Day der letzten Runde | 5010 `/lastdotd` | `lastdotd.html` | ✓ 776 × 300 |

## Nach dem Rennen

| Overlay | Port / Pfad | Loader-Datei | Größe (B × H) |
|---|---|---|---|
| Rennergebnis (voll) | 5002 | `results.html` | ≈ 1120 × 1000 |
| Rennergebnis (Lite) | 5003 | `results_lite.html` | ≈ 780 × 900 |
| Rennergebnis, deckend (Abspann) | 5002 `/solid` | `results_solid.html` | ✓ 1920 × 1080 |
| Endergebnis im WCT-Look (GESAMT / PRO / AM bzw. je Klasse, Seiten zu 10) | 5002 `/wct` | `results_wct.html` | 900 × 620 |
| Letzte Runde (CLS) im WCT-Look (Rennen, PRO / AM mit Klassenpunkten, Wertung; IEC je Klasse mit Teamnamen) | 5010 `/lastrace/wct` | `lastrace_wct.html` | 900 × 620 |
| Fahrer-Meisterschaft (CLS) im WCT-Look (PRO / AM, IEC je Klasse, sonst eine Tabelle) | 5010 `/table/wct` | `table_wct.html` | 900 × 620 |
| Team-Meisterschaft (CLS) im WCT-Look (IEC: je Klasse) | 5010 `/teams/wct` | `teams_wct.html` | 900 × 620 |
| Fahrer-Meisterschaft LIVE / provisorisch im WCT-Look (CLS + Rennen jetzt, PRO / AM, ▲▼ in der Klasse, +Punkte der Runde) | 5010 `/live/wct` | `live_wct.html` | 900 × 620 |
| Meisterschaft, deckend (Abspann) | 5010 `/overlay/solid` | `champ_solid.html` | ✓ 1920 × 1080 (`?zoom=`) |
| Highlight-Video Titelkarte (nur während der Aufnahme, HIGHLIGHTS.md) | 5000 `/highlights/card` | `highlight_card.html` | ≈ 1100 × 110 (`?zoom=`) |

## Bedienseiten (nicht für den Stream)

| Seite | Adresse | Hinweis |
|---|---|---|
| Dashboard (Kameras, Replays, Vorfälle) | `http://localhost:5000` | `dashboard.html` existiert, ist aber deine Regie-Oberfläche, ≈ 1920 × 1080 |
| Überhol-Fenster (nur die Überholungen, klein) | `http://localhost:5000/overtakes/panel` | Dashboard muss laufen, seine Seite nicht offen sein. Replay 10 s / 20 s, Kamera, Auto-Replay, Go Live; ab ≈ 340 px breit. ⛶ oder Taste F = Vollbild, `?zoom=1.5` = größer |
| Kamera-Fenster (nur die Kameras, klein) | `http://localhost:5000/cameras/panel` | Dashboard muss laufen. Jede Kameragruppe der geladenen Strecke als Taste (Custom Cams: Turn 1, Drone T1 …), aktive cyan; Chase / Cockpit / Scenic grau (REGIE nimmt sie nie). Fahrer ◀ ▶, Go Live; ein Klick pausiert die REGIE ~20 s. ⛶ oder Taste F = Vollbild, `?zoom=1.5` = größer |
| Fahrer-Fenster (nur die Fahrerliste, klein) | `http://localhost:5000/drivers/panel` | Dashboard muss laufen. Live-Reihenfolge, Kamerafahrer cyan, Klick = Kamera auf den Fahrer (REGIE pausiert ~20 s); ☆ merkt Fahrer (dieselben ★ wie im Dashboard), „★ nur“ filtert, Auto-Follow, Go Live. ⛶ / F, `?zoom=` |
| Incident-Fenster (nur die Zwischenfälle, klein) | `http://localhost:5000/incidents/panel` | Dashboard muss laufen. Dreher, Kollisionen, Off-Tracks (grau); Replay 10 s / 20 s, Kamera, ✕, Alle löschen, Auto-Replay, Go Live. ⛶ / F, `?zoom=` |
| Race Logger Monitor | `http://localhost:5009` | `logger.html` existiert, Bedienseite |
| Meisterschaft – Liga/Saison wählen | `http://localhost:5010/` | Konfiguration |
| YouTube – Video wählen | `http://localhost:5005/youtube/setup` | Konfiguration |
| Race Control (Stewards) | `http://localhost:8080` | im Browser öffnen, kein OBS |
| Corner Cues (Kurvenhinweise beim Selberfahren) | 5012 | `line.html` existiert; gedacht als Fahrhilfe (`driving_line_window.py`), ≈ 460 × 200 |
