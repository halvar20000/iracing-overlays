# iCASControl – Anleitung (Deutsch)

iCASControl ist unser eigenes Rennleitungs- und Steward-Programm für iRacing-Ligen,
nach dem Vorbild von iRaceControl. Es zeigt Live-Timing, eine Streckenkarte und ein
Rennlog mit allen Vorfällen. Es schickt Strafen und Rennleitungs-Befehle direkt in
den iRacing-Chat und ruft mit dem Auto Steward selbstständig Cautions aus. Mehrere
Stewards können gleichzeitig arbeiten, auch übers Internet.

iCASControl ist Teil der **iRacing-Overlay-App**. Es wird mit ihr installiert und
aktualisiert und im selben Launcher gestartet.

![iCASControl](racecontrol/docs/icas-dashboard.jpg)

---

## Inhalt

1. [Voraussetzungen](#1-voraussetzungen)
2. [Installation der iRacing-Overlay-App](#2-installation-der-iracing-overlay-app)
3. [iCASControl starten](#3-icascontrol-starten)
4. [Updates](#4-updates)
5. [Die Oberfläche](#5-die-oberfläche)
6. [Vorfälle und Entscheidungen](#6-vorfälle-und-entscheidungen)
7. [Replay](#7-replay)
8. [Befehle in den iRacing-Chat](#8-befehle-in-den-iracing-chat)
9. [Rennleitung: Pace Car, Boxengasse, Caution-Runden](#9-rennleitung-pace-car-boxengasse-caution-runden)
10. [Auto Steward und Sequencer](#10-auto-steward-und-sequencer)
11. [Entscheidungen im Stream (Banner und Tower)](#11-entscheidungen-im-stream-banner-und-tower)
12. [Mehrere Stewards](#12-mehrere-stewards)
13. [Speichern und Neustart während des Rennens](#13-speichern-und-neustart-während-des-rennens)
14. [Fehlerbehebung](#14-fehlerbehebung)
15. [Wo die Einstellungen liegen](#15-wo-die-einstellungen-liegen)

---

## 1. Voraussetzungen

- **Windows-PC mit iRacing.** iCASControl liest die Daten direkt aus dem laufenden
  iRacing. Ohne iRacing läuft ein eingebauter Simulator (zum Üben).
- **Der iRacing-Account auf diesem PC muss Admin der Session sein**, wenn du:
  - die offiziellen Incident-Punkte (1x / 2x / 4x) aller Fahrer **live** sehen willst
    (als Zuschauer schickt iRacing sie erst am Rennende),
  - Strafen und Befehle in den iRacing-Chat schicken willst.
- Deshalb läuft der **Haupt-iCAS** auf dem Rechner des Admins, nicht unbedingt auf
  dem Stream-PC.
- In iRacing unter **Optionen → Grafik** die Einstellung **Max Cars auf 63** stellen,
  damit iRacing Daten für das ganze Feld liefert.
- iRacing und iCASControl entweder beide **ohne** oder beide **mit**
  Administratorrechten starten (normal: beide ohne).
- Internet nur für die Installation, für Updates und für Stewards außerhalb deines
  Heimnetzes.

---

## 2. Installation der iRacing-Overlay-App

Die Installation richtet Python, alle Pakete und eine Verknüpfung ein. Sie wird
**einmal** gemacht; danach kommen Updates per Knopfdruck.

### Variante A – mit ZIP-Datei

1. Die ZIP-Datei laden:
   <https://github.com/halvar20000/iracing-overlays/archive/refs/heads/main.zip>
2. Entpacken (Rechtsklick → *Alle extrahieren*).
3. Im entpackten Ordner **`install.bat`** doppelklicken.

### Variante B – ohne ZIP

PowerShell öffnen (Startmenü → „PowerShell“) und diese Zeile einfügen:

```
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/halvar20000/iracing-overlays/main/install.ps1 | iex"
```

### Was der Installer macht

1. Er sucht **Python 3.10 oder neuer**. Fehlt es, installiert er Python 3.12 über
   `winget` (Windows fragt eventuell nach einer Bestätigung).
2. Er fragt nach dem **Installationsordner**. Der Vorschlag
   `C:\Users\<du>\iRacing-Overlays` passt.
3. Er lädt die aktuelle Version von GitHub und installiert die Python-Pakete. Das
   dauert beim ersten Mal ein paar Minuten.
4. Er legt die Verknüpfung **„iRacing Overlays“** auf dem Desktop und im Startmenü an.

`install.bat` kann jederzeit erneut laufen (Reparatur). Deine Einstellungen bleiben
dabei erhalten.

---

## 3. iCASControl starten

1. **„iRacing Overlays“** auf dem Desktop doppelklicken. Der Launcher öffnet sich
   mit einer Zeile pro Overlay.
2. In der Zeile **„Race Control (iCAS)“** auf **Start** klicken. Der Punkt wird grün.
3. Auf **Open** klicken oder im Browser **<http://localhost:8080>** öffnen.

Tipps:

- iRacing darf vor oder nach iCASControl gestartet werden. Läuft iRacing nicht, zeigt
  iCASControl den **Simulator** (Silverstone, GT3 + GT4). Sobald iRacing eine Session
  geladen hat, schaltet es innerhalb weniger Sekunden auf die echten Daten um. Oben
  rechts steht dann **IRACING** statt **SIMULATOR**.
- Für den Simulator braucht man kein iRacing. Ideal, um alles in Ruhe auszuprobieren.
  Befehle werden im Simulator nur ins Log geschrieben, nie gesendet.
- Die Version steht oben links unter dem Logo (z. B. `V0.1.14`).

---

## 4. Updates

Der Launcher prüft beim Start, ob es etwas Neues gibt. Dann erscheint oben ein
**grüner Balken** mit den Änderungen und dem Knopf **„Update & restart“**:

1. Klicken. Laufende Programme werden gestoppt, die neuen Dateien geladen und alles
   neu gestartet.
2. Die iCASControl-Seite im Browser **einmal neu laden** (F5).

Einstellungen, Passwort und gespeicherte Rennen (Ordner `racecontrol/data/`) werden
bei Updates nie überschrieben.

**Nicht mitten im Rennen updaten**, sondern davor oder danach.

---

## 5. Die Oberfläche

### Kopfzeile (von links nach rechts)

| Element | Bedeutung |
|---|---|
| Uhrzeiten | Echtzeit, Session-Zeit, Restzeit, Runde des Führenden |
| **TOTAL INC** | Summe aller offiziellen Incident-Punkte. Ein gelber `*` heißt, es kamen noch keine offiziellen Punkte (Admin?). |
| Session / Strecke | Session-Typ und -Status, Streckenname |
| Flaggenfeld | GREEN, CAUTION, ONE TO GREEN, … (Tooltip: die rohen Flaggen-Bits) |
| **iRACING CHAT** | Schalter: Befehle wirklich in den iRacing-Chat schicken (siehe Kapitel 8) |
| **STREAM BANNER** | Schalter: Entscheidungen ins Stream-Banner schicken (Kapitel 11) |
| **AUTO STEWARD** | Schalter + **Rules** (Kapitel 10) |
| **STEWARDS** | Wer online ist, Steward-Chat, Passwort, Internet, Folgemodus (Kapitel 12) |
| **RUN / STOP** | STOP hält die Datenerfassung an, z. B. zum Nachschauen |
| Quelle | SIMULATOR / IRACING / REPLAY und Verbindungsstatus |

### Hauptbereich

- **Streckenkarte** (links oben): jedes Auto als nummerierter Punkt. Farben über die
  Auswahl im Kopf der Karte: Autofarbe, Klasse, Lizenz, relativ zum ausgewählten
  Auto, Runden-Rückstand. Goldener Ring = Führender, roter Ring = ausgewähltes Auto,
  gelb = neben der Strecke.
- **Selected Car / Weather / Camera** (links unten): Details zum ausgewählten Auto mit
  Knöpfen (0x, Notify, Wave, EOL, Clr Pens, DSQ), Wetter, Kamera-Steuerung.
- **Live Timing** (Mitte): Position, Klasse, Runde, Sektorzeiten, letzte und beste
  Runde (lila = Bestzeit der Session, grün = persönliche Bestzeit), Abstand,
  Incidents, Boxenstopps, Fahrzeug, Geschwindigkeit.
  - **Klick** auf eine Zeile wählt das Auto aus.
  - **Doppelklick** setzt die iRacing-Kamera auf das Auto.
  - **Rechtsklick** öffnet das Steward-Menü (Kapitel 6).
- **Race Log** (rechts oben): alle Ereignisse mit Filtern (Incidents, Off-Track, Pit,
  Flags, Penalties, Messages, Info). Darunter die Eingabe für Rennleitungs-Nachrichten.
- **Race Control** (rechts unten): Pace Car, Boxengasse, Caution-Runden und die
  Entscheidungs-Knöpfe für den ausgewählten Vorfall.

---

### Ein Knopf: ARMED / PASSIVE (ab 0.1.40)

Oben rechts sitzt der große Knopf:

- **PASSIVE** (grau) – iCAS liest nur mit. Nichts geht in den iRacing-Chat
  oder auf den Stream-Banner, der Auto Steward ist aus. Richtig für den
  stillen Beobachter.
- **ARMED** (rot) – alles scharf: iRacing-Chat, Auto Steward und (wenn eine
  Adresse eingetragen ist) der Stream-Banner. Beim Scharfschalten schickt
  iCAS eine Testzeile „iCASControl chat test“ in den iRacing-Chat – nur
  Admins sehen sie. Kommt sie nicht an, stimmt etwas nicht. Kommt sie an,
  heißt das noch NICHT, dass die Fahrer etwas sehen – dafür den **Test**-Knopf
  (unten) nehmen und einen Fahrer fragen.
- Ist der **Auto Steward an, der iRacing-Chat aber aus**, steht ein roter
  Warnbalken unter der Kopfzeile: dann erreicht keine Meldung die Fahrer.
- **MIXED** (gelb) – einzelne Schalter wurden von Hand gesetzt. Ein Klick
  schaltet alles scharf.

Das Zahnrad daneben zeigt die einzelnen Schalter (Chat, Banner, Auto
Steward) für Sonderfälle. Ein roter Balken unter der Kopfzeile warnt, wenn
iRacing als Administrator läuft und iCAS nicht – dann blockiert Windows den
Chat. Lösung: den Overlay-Launcher ebenfalls als Administrator starten oder
bei iRacing „Als Administrator ausführen“ abhaken.

## 6. Vorfälle und Entscheidungen

### Woher die Vorfälle kommen

- **Offizielle Punkte**: iRacings eigene 1x / 2x / 4x pro Auto. Live nur für einen
  Admin der Session.
- **Erkannte Vorfälle** (Badge **DET**): Dreher, Kontakte (mit Nummer des anderen
  Autos) und stehende Autos, erkannt an der Fahrzeugbewegung. Das funktioniert auch
  ohne Admin.

Kommen innerhalb von 20 s offizielle Punkte für dasselbe Auto, landen sie auf
derselben Zeile, z. B. `Contact with #14 - 4x (total 8x)`.

In der Spalte **INC** bedeutet ein rotes `0x (1)`: ein erkannter Vorfall wartet noch
auf eine Entscheidung.

### Entscheiden

1. Im Race Log die Zeile anklicken. Unten rechts erscheint „Incident #… – car #…“.
2. Optional **I take it** klicken, damit die anderen Stewards sehen, dass du dich darum
   kümmerst (bei ihnen steht „👀 dein Name“, **Release** gibt den Vorfall wieder frei).
3. Eine Entscheidung wählen:
   - **Noted** – zur Kenntnis genommen
   - **Investigate** – wird untersucht (im Stream: blaues INVESTIGATION)
   - **No Action** / **Race Incident** – keine Strafe
   - **Warning** – Verwarnung
   - **Drive Thru** / **Stop/Go** / **Time Pen.** / **DSQ** – Strafen

   Bei Strafen fragt ein Fenster nach dem **Grund**: frei eingeben oder eine Vorlage
   wählen (Track Limits, Forcing another driver off the track, Causing a collision).
   Bei Zeitstrafen kommt zusätzlich die Zahl der Sekunden.

Jede Entscheidung steht im Log mit dem Namen des Stewards (`· Thomas`).

### Steward-Menü per Rechtsklick (wie in iRaceControl)

Rechtsklick auf einen Fahrer im Timing:

- **Show car info**
- **Penalties ▸** Clear, Time Penalty, Drive through, Stop and Go, DQ
- **Pacing ▸** End of line, Wave around (nur unter Caution)
- **Notify** – private Nachricht an diesen Fahrer
- **Add admin / Remove admin**, **Enable chat / Disable chat**, **Remove**

---

## 7. Replay

1. Im Race Log **eine Zeile anklicken** (Vorfall oder irgendein Ereignis). Ohne
   ausgewählte Zeile bleiben die Replay-Knöpfe grau.
2. **▶ Replay** springt 8 s vor das Ereignis, **▶ -20s** springt 20 s davor. Ein
   **Doppelklick** auf die Zeile macht dasselbe wie ▶ Replay.
3. iRacing springt hin, setzt die Kamera auf das Auto und spielt in Echtzeit ab. Oben
   erscheint ein violetter **REPLAY**-Balken.
4. **LIVE** (oder Klick auf den REPLAY-Balken) springt zurück ins Live-Bild.

Während iRacing ein Replay zeigt, schreibt iCASControl nichts ins Log. Uhren und
Timing bleiben auf dem Live-Rennen.

Klappt ein Sprung nicht, steht im Log „Replay jump did not land …“ mit der Zeit, die
iRacing gerade zeigt. Meist ist das Replay so weit zurück nicht mehr gespeichert.

---

## 8. Befehle in den iRacing-Chat

Damit Strafen und Rennleitungs-Befehle wirklich in iRacing ankommen:

1. Der iRacing-Account auf diesem PC ist **Admin der Session**.
   Das zeigt das Feld neben ARMED (ab 0.1.49):
   - **ADMIN ✓** (grün): bewiesen. iRacing schickt die Incident-Punkte anderer
     Fahrer live, oder eine Black Flag ist angekommen, oder du hast den Test bestätigt.
   - **ADMIN ?** (gelb): noch nicht bewiesen. Kommt von selbst mit dem ersten
     Incident eines anderen Autos.
   - **NO ADMIN?** (rot): es spricht etwas dagegen, dazu das rote Warnband.
   - **Selbst prüfen:** im Training auf das Feld klicken. iCAS tippt einen Strafbefehl
     in den iRacing-Chat. iRacing lehnt ihn im Training ab und antwortet, dass die
     Strafe nur im Rennen geht. Genau diese Antwort zeigt, dass der Befehl angekommen ist.
     iCAS kann den Chat nicht lesen und fragt dich deshalb danach (**ANSWER?**).
2. In der Kopfzeile **iRACING CHAT** einschalten (ist anfangs aus).
3. Methode **post** lassen (Standard, schreibt im Hintergrund). Nur wenn das nicht
   geht, **focus** wählen; dann kommt iRacing kurz in den Vordergrund.
4. **Test** schickt zwei Zeilen: `/rc iCASControl chat test` (sehen nur die
   Admins) und `/all RACE CONTROL TEST - PLEASE IGNORE` (sehen ALLE Fahrer).
   Vor dem Rennen einen Fahrer fragen, ob die zweite Zeile ankam – nur die
   zeigt, dass die Meldungen an die Fahrer durchgehen. (Misano 24.11.: die
   `/rc`-Zeile kam an, ein Fahrer sah keine der Rennmeldungen.)

**Ausgeblendete iRacing-Oberfläche (Leertaste):** Dann nimmt iRacing keine Chat-Zeile
an, auch keine Befehle. Ab 0.1.52 blendet iCASControl die Oberfläche zum Tippen selbst
ein (gut eine Sekunde je Zeile) und danach wieder aus. Damit die Zuschauer sie
nicht sehen, gibt es (OBS auf demselben PC, Zahnrad ⚙ → **Stream**):

- **bar** (Standard, ab 0.1.55): ein Balken „RACE CONTROL“ deckt sie ab, das Rennen läuft
  weiter. Er passt, wenn in iRacing nur noch das Feld oben übrig ist, klein eingestellt,
  und der Chat direkt daneben liegt. **Bar test** zeigt ihn 6 Sekunden, **Bar place** ändert
  Lage und Größe (links, oben, Breite, Höhe in Prozent). Nachrichten an alle stehen im
  Balken, wenn STREAM BANNER aus ist; private Nachrichten nie.
- **still**: das iRacing-Bild bleibt für gut eine Sekunde stehen. Springt auch ein, wenn der
  Balken nicht erscheint.
- **off**: nichts, die Oberfläche ist kurz zu sehen.

**Oberfläche klein / normal (ab 0.1.56, Zahnrad ⚙):** **iRacing UI small** stellt die
Oberfläche vor dem Stream auf die kleinste Größe, **UI normal** danach zurück - mit iRacings
eigenen Tasten Strg + Bild ab / Strg + Bild auf. Einmal zählen: in iRacing Strg + Bild ab, bis
es nicht kleiner wird, dann Strg + Bild auf bis zu deiner normalen Größe; die Zahl der Schritte
bei **UI steps** eintragen (klein, normal). Kommt iRacing nicht von selbst nach vorn, innerhalb
von 10 Sekunden ins iRacing-Bild klicken. Nur die Größe wird geändert, nicht Lage und Auswahl
der Elemente.

Die Quellen „iCAS Balken“ und „iCAS Standbild“ legt iCASControl in OBS selbst an, über dem
iRacing-Bild und unter den Overlays. Bleibt eine davon einmal stehen: in OBS ausblenden. Ältere Versionen schrieben „Sent“, obwohl nichts ankam.

Was wohin geht:

| In iCASControl | Im iRacing-Chat |
|---|---|
| Deploy Pace Car / End Pace Car | `!yellow` / `!pacelaps 1` |
| Pit Open / Pit Close / Clear Penalties | `!pitopen` / `!pitclose` / `!clearall` |
| Drive Thru / Stop/Go / DSQ | `!black #14 D` / `!black #14` / `!dq #14` + Grund an alle |
| Warning | `/all #14 Fahrer: WARNING` |
| Wave / EOL / Clr Pens | `!waveby #14` / `!eol #14` / `!clear #14` |
| Notify, private Nachricht | `/14 Text` (nur dieser Fahrer sieht es) |
| RC-Nachricht | `/all Text` |
| Red Flag, Green Flag, Wave Lapped, Time Penalty | gibt es in iRacing nicht – nur Log bzw. Ansage |

Nach Black Flag, DQ, EOL, Wave-by, Clear oder Caution prüft iCASControl 6 s lang, ob
iRacing den Befehl umgesetzt hat. Im Log steht dann **„iRacing confirmed“** oder
**„did NOT confirm“**. Bei „did NOT confirm“: Admin? Chat-Methode?

Hinweis: EOL und Wave-around nimmt iRacing nur unter einer Caution an.

---

## 9. Rennleitung: Pace Car, Boxengasse, Caution-Runden

- **Deploy Pace Car** ruft eine Full Course Caution aus, **End Pace Car** beendet sie
  nach der nächsten Runde.
- **Caution laps**: Zahl eingeben und **Set**, oder **−1 / +1**. Das stellt die Länge
  der laufenden Caution ein (`!pacelaps`). Geht nur unter Caution.
- **Pit Open / Pit Close**, **Clear Penalties** (alle Strafen löschen).
- Das Flaggenfeld zeigt CAUTION, dann ONE TO GREEN und wieder GREEN. Im Log stehen
  „ONE TO GREEN – restart next lap“ und „GREEN flag – caution over“.
- Unten im Race Log: Nachricht an alle (**RC**) oder privat an ein Auto schicken.

---

## 10. Auto Steward und Sequencer

Schalter **AUTO STEWARD** in der Kopfzeile (an = aktiv), die Werte unter **Rules**.
Der Auto Steward arbeitet nur live, nie im Replay. Chat-Nachrichten gehen nur raus,
wenn **iRACING CHAT** an ist.

![Regeln](racecontrol/docs/icas-regeln.jpg)

| Regel | Was passiert | WCT-Werte |
|---|---|---|
| **Incident-Limit** | Bei 15x eine gelbe Log-Zeile + Hinweis „drive through due“, danach alle weiteren 6x. Nur eine Meldung, die Strafe gibt iRacing selbst (Liga-Einstellung). | 15 / 6 |
| **Full Course Caution** | Erreichen die offiziellen Incident-Punkte **aller** Autos zusammen *N*x innerhalb von *S* Sekunden, wird sofort `!yellow` gesendet (oder nur gefragt: Knopf **DEPLOY CAUTION**). Danach eine Sperrzeit. Nicht in den letzten *M* Minuten des Rennens. | 40x / 15 s, nicht in den letzten 5 min |
| **Caution length** | Runden hinter dem Pace Car, 0 = iRacing entscheidet | 0 |
| **Blaue Flagge** | Zeigt iRacing einem Auto 20 s lang die blaue Flagge: private Nachricht „BLUE FLAG - LET PASS FASTER CAR“. Nach 30 s: Drive Through + Nachricht an alle. | 20 s / 30 s |
| **Fast Repair** | Fast Repairs aufgebraucht: private Nachricht | 1 |
| **Meatball** | Meatball-Flagge: Nachricht an alle | an |
| **PRO hinter AM** | Nur im WCT-Feld (PRO / AM aus CLS): Ist ein PRO-Auto höchstens 1 s hinter einem AM-Fahrer (gleiche Runde, nicht beim Überrunden – das ist die blaue Flagge), bekommt der AM-Fahrer **einmal** eine private Nachricht „PRO CAR BEHIND YOU - #7 …“. Pro AM/PRO-Paar und Rennen nur ein Hinweis, nie wiederholt (der AM kann ja schneller sein). Ab Runde 3, nicht unter Caution. | an, 1 s, ab Runde 3 |
| **Eigener Blue-Flag-Hinweis** | Alte Variante nach Abstand. Standard aus. | aus |
| **Kurze Caution** | Für **jede** Caution (automatisch, per Knopf oder von iRacing): Die Runde, in der sie kommt, ist Runde 0. Nach 5 s gehen die Boxen auf (`!pitopen`). Beginnt der Führende Runde 1: `!pacelaps 1` (das Pace Car kommt am Ende dieser Runde rein) und `!waveby` für jedes Auto, das eine volle Runde hinter seinem Klassenführenden liegt (wahlweise: hinter dem Gesamtführenden). Ist sie an, gilt die „Caution-Länge“ oben nicht. | aus, 5 s, 1 Runde, Klasse |
| **Blue-Flag-Regel (Mehrklassen + Überrunden, IEC)** | Ist ein Auto einer **schnelleren Klasse** oder ein Auto, das **überrundet**, höchstens 1 s hinter einem Auto, bekommt dieses eine private Nachricht „BLUE FLAG - LET #1 … PASS“, alle 30 s wieder, bis es vorbeigelassen hat. Nach **einer seiner Runden** (höchstens 3 min, z. B. Le Mans) ohne Vorbeilassen: Drive Through + Nachricht an alle. Welche Klasse schneller ist, sagt iRacings geschätzte Klassen-Rundenzeit. **Ausnahme Zurückrunden:** Wer ein Auto überholt, das in der Wertung eine Runde (oder mehr) vor ihm liegt, hat 2 min Zeit, 1 s Vorsprung herauszufahren, bevor dieses Auto ihm die blaue Flagge bringt. Ab Runde 2, nicht unter Caution. Ist sie an, ersetzt sie „Blaue Flagge“ (iRacings eigene) und den eigenen Hinweis. | aus, 1 s, alle 30 s, DT nach 1 Runde / max. 180 s, 120 s |

**Wenn iRacing die Caution nicht gibt (ab 0.1.51):**
- iCAS prüft nach jedem `!yellow`, ob iRacing wirklich Gelb zeigt, und versucht es bis zu
  5-mal. Fiel der Unfall in die **erste Runde des Führenden**, macht es weiter, bis der
  Führende in Runde 2 ist (dort 3 Versuche, insgesamt höchstens etwa 5 Minuten).
- Ab dem 2. erfolglosen Versuch blinkt oben ein **rotes Band**: Tippe `!yellow` dann selbst
  in den iRacing-Chat. **STOP TRYING** beendet die Versuche, **TRY AGAIN** startet sie neu.
- Die Sperrzeit gilt nur, wenn die Caution wirklich kam.
- **!yellow macro** (Zahnrad neben ARMED, optional): Lege in iRacing ein Chat-Makro mit
  `!yellow$` an und trage hier seine Nummer (1–15) ein. iRacing schickt den Befehl dann
  selbst, iCAS muss nichts tippen; Makro und Tippen wechseln sich ab. 0 = aus. Vorher in
  einer eigenen Session testen.

In den Texten werden `%cnr%` (Startnummer) und `%dname%` (Fahrername) ersetzt, wie
in iRaceControl; beim PRO-Hinweis zusätzlich `%pcnr%` / `%pdname%` (das PRO-Auto).

**Wichtig:** Wer iCASControl schon vor dem 27.10.2026 benutzt hat, hat alte Werte
gespeichert (z. B. 10x / 10 s). Einmal **Rules** öffnen, die WCT-Werte eintragen und
**Save**.

### Profile (IEC, GT3 WCT, …)

Für jede Liga ein eigener Satz Regeln, damit du nicht jedes Mal umstellen musst.
Die Auswahl steht in der Kopfzeile neben **Rules**.

- **Profil wechseln:** Wähle es in der Kopfzeile aus und bestätige, oder in den
  **Rules** oben in der Liste **Profile** auswählen und **Load** klicken (die Werte
  erscheinen gleich im Dialog). Seine Regeln ersetzen dann die aktuellen. Der
  Schalter AUTO STEWARD an / aus bleibt dabei, wie er ist.
- **Automatisch je Liga:** In den Rules hinter „Active: …, league“ die CLS-Liga des
  aktiven Profils wählen (z. B. GT3 WCT → CAS GT3 WCT, IEC → CAS IEC). Sind in der
  Session die Fahrer dieser Liga (mindestens 3 und die Hälfte des Feldes, wie beim
  Meisterschafts-Overlay), lädt iCASControl das Profil von selbst, einmal pro
  Session; im Log steht „League CAS IEC (18 of 22 drivers) - … profile 'IEC' loaded“.
  Lädst du danach von Hand ein anderes, bleibt es bis zur nächsten Session. Eine
  Liga gehört zu höchstens einem Profil. Profile mit WCT / IEC / PCC / SFL im Namen
  bekommen ihre Liga beim ersten Start vorgeschlagen.
- **Neues Profil:** Öffne **Rules**, stelle die Werte ein und klicke auf
  **Save as new profile…**. Gib einen Namen ein, z. B. `IEC`. Das neue Profil ist
  danach aktiv. Das bisher aktive Profil bleibt dabei unverändert.
- **Ändern:** Mit **Save** in den Rules werden die Werte in das **aktive** Profil
  geschrieben.
- **Löschen:** Mit **Delete profile** in den Rules wird das aktive Profil gelöscht.
  Die Regeln selbst bleiben wie sie sind.

Beim ersten Start nach dem Update legt iCASControl zwei Profile an:
- **GT3 WCT** mit den WCT-Standardwerten (Sequencer an mit dem Quali-Split AM / PRO,
  PRO hinter AM an, Blue-Flag-Regel und Startzone aus).
- **Bisherige Einstellungen** mit den Regeln, die bis dahin eingestellt waren.

Waren das deine IEC-Werte, lade dieses Profil einmal, speichere es mit
**Save as new profile…** als `IEC` und lösche danach „Bisherige Einstellungen“.
Die Profile liegen in `racecontrol/data/steward_profiles.json`.

### Startzone (IEC)

Hinweis an alle Fahrer (`/all`) im Pace Lap eines Rennens: einmal zu Beginn und
noch einmal, wenn das Feld im letzten Viertel der Runde ist.

- Häkchen **Start zone** in den Rules setzen und den Text prüfen. Es ist anfangs
  aus, weil die Regel nur für bestimmte Events gilt; danach wieder ausschalten.
- Braucht **iRACING CHAT** an und einen Admin-Account, wie alle Chat-Befehle.

### Startzonen: Einführungsrunde + fliegender Start (eine Klasse)

In den Rules das Häkchen **Start zones** setzen (anfangs aus, gilt je Profil). Die
Zonen zählen in Metern **rückwärts bis zur Startlinie**, so passen sie auch bei
verkürzter Einführungsrunde. **Jeder zählt für sich (ab 0.1.58):** Geprüft wird ein Auto,
sobald es selbst 750 m vor der Linie ist. Nur die zwei Meldungen an alle gehen raus, wenn
der Führende dort ist.

| Zone | Beginn | Was gilt |
|---|---|---|
| 4 | Einführungsrunde beginnt | Einzeln hintereinander, Tempo frei. Entfällt, wenn weniger als 800 m dafür bleiben (z. B. Motegi, Monza): dann gleich Zweierreihe |
| 3 | 1500 m vor der Linie | Formation bilden („Build grid formation“). Wird nicht geprüft |
| 2 | 750 m vor der Linie | Platz und Tempo halten („Keep grid formation“) |
| 1 | Pace Car ist von der Strecke | Platz und Tempo halten bis zur grünen Flagge |

**Geprüft wird nur in Zone 2 und 1 (ab 0.1.57), mit der grünen Flagge ist Schluss:**

- **Tempo:** Pace Car ± 10 km/h (einstellbar). Mehr als 1 s darüber oder darunter = Verstoß.
  Wer hinter einem langsamen Auto festhängt oder sich gedreht hat, ist nicht „zu langsam“.
- **Aufschließen ist erlaubt (ab 0.1.58):** Wer mehr als 25 m Lücke nach vorn hat, darf
  schneller fahren und hat danach 2 s zum Bremsen. Wer nur hinter Autos herfährt, die selbst
  zu schnell sind, bekommt nichts. Es zählt der, der damit angefangen hat.
- **Platz:** an einem Auto aus einer vorderen Reihe vorbeigefahren oder in einen leeren
  Platz aufgeschlossen = Verstoß.
- **Strafe:** ein Drive Through je Auto, egal wie viele Verstöße.

**what goes out** legt fest, was die Fahrer davon merken:

- **SIMULATION** (Standard): nichts, alles steht nur im Log. Läuft auch ohne Auto Steward
  und Chat; die anderen drei brauchen Auto Steward und **iRACING CHAT**.
- **messages:** nur die zwei Meldungen zu Zone 3 und 2.
- **private WARNING:** dazu 1 Minute nach Grün eine private Nachricht an jeden mit einem
  Verstoß, z. B. „START WARNING: ZONE 2 118 KM/H (MAX 90). FROM THE NEXT RACE ON: DRIVE
  THROUGH“ (eine je Fahrer, Text änderbar). **Keine Strafen, keine Punkte.**
- **AUTOMATICALLY:** Drive Through bei Grün und Strafpunkte in CLS.

Alte gespeicherte Toleranzen (5 und 1 km/h) werden einmal automatisch auf 10 gestellt.

- **Strafpunkte in CLS (ab 0.1.49):** Bei **AUTOMATICALLY** trägt iCAS bei Grün die
  Strafpunkte direkt in den **Penalty Pool** des laufenden CLS-Laufs ein: 1 Punkt je
  Verstoß, höchstens 4 je Fahrer und Rennen (einstellbar, 0 = keine). Es zählen alle
  Verstöße bei Tempo und Platz. Nötig: das CLS-Token eines Stewards (Chat-Box, **DRIVER DASH →
  Token**). Geht nur in Ligen mit vollem Pool (GT3 WCT) und nur am Renntag. In der
  Simulation steht im Log, wer wie viele Punkte bekäme. Falsche Einträge löschen: CLS →
  Admin → Season → Penalty Pool → „Manual penalty“.
- **Plätze:** iCAS merkt sich die Aufstellung auf dem Grid (Reihen). In Zone 2 und 1
  schreibt es mit, wer an einem Auto aus einer vorderen Reihe vorbeifährt oder in einen
  leeren Platz aufschließt.
- **Dreher:** Wer steht oder überholt wird, hat seinen Platz verloren, der Platz bleibt
  leer. Er darf ihn bis zum Ende von Zone 2 zurückholen, danach gehört er ans Ende des
  Feldes.
- **Bericht:** Link **Formation CSV** über dem Race Log (öffnet in Excel): Fahrer,
  Startnummer, Zone, Verstoß, betroffenes Auto, Beginn, Dauer, Höchsttempo, Limit.
- **Genauigkeit:** iRacing liefert kein Tempo für fremde Autos. iCAS rechnet es aus
  der Position auf der Strecke, in Kurven wirkt die Innenspur dadurch etwas zu schnell.
  Fälle im Replay nachsehen (Klick auf den Log-Eintrag, dann **Replay**).
- **Pace-Car-Tempo** wird gemessen. Passt es nicht, ein festes Tempo eintragen.
- Nicht überwacht: links / rechts in der Reihe, Abstände, Schlangenlinien, Kontakte.
- **Fahrer:** Das SimHub-Overlay **CAS Start Zones** (CAS-Plugin ab 0.11.0) zeigt Zone,
  Regeln, eigenen Platz und Tempo. Es rechnet immer mit 1500 / 750 / 800 m.

### Driver Chat aus zum Start

Kurz vor dem Start bekommen alle Fahrer eine Nachricht (`/all`), danach schaltet
`!nchat` den Chat aller Fahrer aus (Admins / Race Control können weiter schreiben).

- Häkchen **Driver chat OFF for the start** in den Rules. Zeitpunkt: **auf dem
  Grid** (vor der Einführungsrunde, Standard) oder **wenn die Einführungsrunde
  beginnt**. Nur im Rennen, nie nach der Grünen Flagge.
- Dritte Wahl **the QUALIFYING begins**: Nachricht + `!nchat` schon, wenn das
  Qualifying beginnt. Auf dem Grid des Rennens kommt `!nchat` noch einmal ohne
  Nachricht (falls iRacing den Chat mit der neuen Session wieder anschaltet).
  Der Chat bleibt so bis zur Zielflagge des Rennens aus.
- **switch it ON again at the checkered flag:** bei der Zielflagge `!chat` (Chat
  wieder an), danach die zweite Nachricht (leer = keine).
- Braucht **iRACING CHAT** an und einen Admin-Account.

### Startsperre (nicht startberechtigte Fahrer entfernen)

Fahrer, die ein Rennen nicht fahren dürfen, fliegen automatisch aus der Session,
**schon im freien Training**.

- **Woher die Liste kommt:** aus CLS. Für die GT3 WCT Runde 1 sind das alle Fahrer,
  bei denen im Admin-Roster **„Eligible R1“ nicht auf Yes** steht (kein
  Einstufungsevent gefahren). iCAS nimmt nur die Liste der Liga, die es in der
  Session erkannt hat. CLS liefert sie ab 36 Stunden vor dem Start.
- **Ablauf:** Joint so ein Fahrer, bekommt er sofort eine private Nachricht. Nach
  der eingestellten Frist (Standard 30 s) folgt `!remove #Nr` – er wird aus der
  Session entfernt. Ist er 60 s später noch drin, kommt `!remove` noch einmal
  (höchstens drei Mal). Alles steht im Rennlog („START BAN“).
- **Rules → Start ban:** an/aus (Standard an), Frist, Text der Nachricht und ein
  Feld für **zusätzliche iRacing-IDs** (z. B. ein gesperrter Fahrer) – die gelten
  in jeder Session, unabhängig von der Liga.
- Zuschauer, das Pace Car und das eigene Auto werden nie entfernt.
- **Auto Steward AUS (PASSIVE):** es wird nichts geschickt, im Rennlog steht nur
  „would be removed“. Gut zum Prüfen vor dem Rennen.
- Braucht **iRACING CHAT** an und einen Admin-Account.

### Sequencer

Zeitgesteuerte Nachrichten an alle (`/all`), pro Session-Typ (Qualifying, Race,
Practice, Warmup, Any). Standard (für die WCT):

| Session | Zeit | Text |
|---|---|---|
| Qualifying | 00:00:01 | Start Qualifying AM Klasse |
| Qualifying | 00:15:00 | Ende Qualifying AM Klasse / Start Qualifying PRO Klasse |

- Häkchen **Sequencer** setzen (ist anfangs aus, weil iCASControl auch für andere
  Ligen läuft).
- **+ Add message** fügt eine Zeile hinzu, **×** löscht sie.
- Jede Nachricht geht einmal raus, und nur innerhalb von 2 Minuten nach ihrer Zeit.
  Wird iCASControl später gestartet, kommen keine alten Nachrichten.

---

## 11. Entscheidungen im Stream (Banner und Tower)

Entscheidungen können automatisch im Stream erscheinen: im **Race-Control-Banner**
(Overlay `rc_banner`, Port 5019) und als Kürzel im **Standings-Tower** (Port 5005).

1. Auf dem **Stream-PC** im Launcher **Race Control Banner** (5019) und den Tower
   (5005) starten. In OBS die Quelle `obs_loaders/rc_banner.html` einbinden.
2. In iCASControl auf **Address** klicken und die Adresse des Stream-PCs eintragen,
   z. B. `http://192.168.86.138:5019` (läuft alles auf einem PC:
   `http://127.0.0.1:5019`).
3. **STREAM BANNER** einschalten, **Test** zeigt „TEST · iCASControl“ im Banner.

| Entscheidung | Im Banner | Im Tower |
|---|---|---|
| Investigate | blau INVESTIGATION | INV |
| No Action / Race Incident | NO FURTHER ACTION | – |
| Warning | weiß WARNING + Grund | – |
| Drive Thru / Stop/Go / Time Pen. / DSQ | schwarz PENALTY + Grund | DT / SG / +10s / DSQ |
| Clear Penalties (Auto) | CLEAR | Kürzel weg |
| RC-Nachricht an alle | RACE CONTROL | – |

Noted, EOL, Wave-by und Admin-Befehle kommen nie in den Stream. Ein DT oder SG
verschwindet aus dem Tower, sobald iRacing die schwarze Flagge des Autos wegnimmt
(Strafe abgesessen).

Im Log steht „On the stream banner: …“ oder „Stream banner NOT reached“. Im zweiten
Fall: Läuft 5019 auf dem Stream-PC? Stimmt die Adresse?

### Nachrichten auf das Dash der Fahrer (DRIVER DASH)

Die Fahrer sehen die Race-Control-Nachrichten im **CAS Community SimHub Plugin**
(Dashboards „CAS Race Control“ als Overlay / VR und „CAS Race Control Screen“ für ein
Extra-Display). Der Weg geht über CLS: iCASControl → CLS → Plugin. Es braucht also keinen
Tunnel zu deinem PC, und die Fahrer müssen sich nirgends anmelden.

1. Auf <https://league.simracing-hub.com/race-logger> mit deinem CLS-Konto anmelden
   (das Konto muss **Admin** oder **Steward** sein) und den Token kopieren
   (`cls_rl_…`, derselbe wie für den Race Logger).
2. In iCASControl im Chat-Kasten auf **Token** klicken und ihn einfügen.
3. **DRIVER DASH** einschalten (grün). **Test** prüft den Token und schickt
   „RACE CONTROL TEST“ an alle Fahrer dieser Session.

Gesendet wird nur, was **wirklich in den iRacing-Chat geht**: Bei **iRACING CHAT** aus
geht auch nichts aufs Dash. Im Folgemodus schickt nur der Haupt-PC.

| In iCASControl | Auf dem Dash |
|---|---|
| RC-Nachricht an alle (`/all`) | RACE CONTROL + Text, bei allen |
| Private Nachricht (Notify, Blue-Flag-Hinweis, PRO hinter dir, Fast Repair) | RACE CONTROL - PRIVATE, nur bei diesem Fahrer |
| Drive Thru / Stop&Go / DSQ / Warning mit Grund | PENALTY / WARNING, bei allen, für den Fahrer hervorgehoben |
| Clear Penalties | PENALTY CLEARED |
| Deploy Pace Car | FULL COURSE YELLOW |
| EOL / Wave-by | private Zeile an das Auto |

Private Zeilen findet das Plugin über die **Startnummer** und die **iRacing-ID** des
Fahrers, und nur in derselben iRacing-Session (SubSessionID). CLS behält die Nachrichten
6 Stunden lang, nur im Speicher. Probleme stehen einmal im Log („Driver dash …“).

---

## 12. Mehrere Stewards

Ein Rechner ist der **Haupt-iCAS**: der PC des Session-Admins. Dort liegen das
Rennlog und die Entscheidungen, von dort gehen die Befehle in den iRacing-Chat. Die
anderen Stewards verbinden sich mit diesem Rechner, egal wo in Deutschland sie sitzen.

![Stewards](racecontrol/docs/icas-stewards.jpg)

### Auf dem Haupt-PC (einmal pro Rennabend)

1. **STEWARDS → Name**: deinen Namen eintragen.
2. **STEWARDS → Access password**: ein Passwort setzen (mindestens 6 Zeichen).
   Gespeichert wird nur ein Hash, nie das Passwort selbst.
3. **Internet → Start**. Beim allerersten Mal fehlt noch `cloudflared`: auf
   **Download cloudflared** klicken (offizielles Programm von Cloudflare, landet in
   `racecontrol/data/bin/`) und dann **Start**.
4. Nach ein paar Sekunden erscheint ein Link wie
   `https://irgendwelche-woerter.trycloudflare.com`. **Copy link** und den Link mit
   dem Passwort an die Stewards schicken (z. B. per Discord-DM).

Hinweise:

- Bei jedem Start gibt es einen **neuen Link**. **Stop** macht den Link ungültig.
- Ohne Passwort startet das Internet nicht und Zugriffe von außen werden abgelehnt.
  Wird das Passwort entfernt, stoppt der Tunnel.
- Kein Router-Umbau nötig: Der Tunnel baut eine ausgehende Verbindung auf.

### Variante 1: Steward nur mit Browser

Der Steward öffnet den Link im Browser, gibt **Namen** und **Passwort** ein und sieht
das komplette Dashboard des Haupt-PCs. Er kann entscheiden, Nachrichten schicken und
im Steward-Chat schreiben.

**Aber:** Replay und Kamera bewegen in dieser Variante das iRacing des **Haupt-PCs**.
Für eigene Replays gibt es den Folgemodus.

### Variante 2: Folgemodus (Steward mit eigenem iRacing)

Für Stewards, die selbst Replays anschauen wollen:

1. Der Steward installiert die Overlay-App (Kapitel 2) und startet iCASControl.
2. In iRacing tritt er **derselben Session als Zuschauer** bei.
3. In seinem iCASControl: **STEWARDS → Follow main iCAS…**
   - **Address**: der Link vom Haupt-Steward
   - **Your name**: sein Name
   - **Password**: das Access-Passwort
   - **Connect**

Danach zeigt sein Dashboard die Daten des Haupt-iCAS (Log, Timing, Entscheidungen,
Chat). Alles, was er entscheidet, geht unter seinem Namen an den Haupt-PC. **Replay,
LIVE und Kamera** wirken auf **sein eigenes iRacing**. Läuft sein iRacing in einer
anderen Session, erscheint eine Warnung.

- Das Passwort wird nicht gespeichert; nach einem Neustart fragt iCASControl erneut.
- Sein eigener Auto Steward und das Autosave pausieren, solange er folgt.
- Man kann **nicht sich selbst folgen** (eigener Link auf demselben PC). iCASControl
  lehnt das ab. Zum Testen einen zweiten PC oder nur den Browser nehmen.
- RUN / STOP des Haupt-iCAS geht nur am Haupt-PC.

### Zusammenarbeit

- **Steward-Chat** im STEWARDS-Fenster. Er geht nie nach iRacing. Neue Nachrichten
  zeigen eine rote Zahl am Knopf.
- **I take it** an einem Vorfall zeigt den anderen, wer sich kümmert.
- Jede Zeile und jede Entscheidung trägt den Namen dessen, der sie gemacht hat.

### Im Heimnetz ohne Internet

Für Stewards im selben Heimnetz reicht auch der Internet-Link. Wer das Dashboard
direkt über die IP öffnen will (`http://<IP-des-Haupt-PCs>:8080`), legt einmal die
Datei `racecontrol/data/server.json` mit diesem Inhalt an:

```json
{"host": "0.0.0.0"}
```

und startet iCASControl neu. Ohne Passwort ist das Heimnetz frei, mit Passwort wird es
auch dort abgefragt.

---

## 13. Speichern und Neustart während des Rennens

- Alle 10 Sekunden speichert iCASControl das Log, alle Entscheidungen und den
  Incident-Stand nach `racecontrol/data/<SessionID>.json`.
- Stürzt der PC ab oder wird iCASControl neu gestartet, macht es nach dem Start mit
  demselben Rennen weiter. Punkte, die in der Zwischenzeit dazukamen, erscheinen
  einmal im Log, **nie doppelt**.
- **SAVE** (im Kopf des Race Logs) lädt die Datei herunter, z. B. fürs Archiv.

---

## 14. Fehlerbehebung

| Problem | Lösung |
|---|---|
| TOTAL INC zeigt `*`, alle 0x | Der iRacing-Account ist nicht Admin der Session. Erkannte Vorfälle (DET) kommen trotzdem. |
| „did NOT confirm“ nach einem Befehl | Admin? **iRACING CHAT** an? Methode auf **focus** stellen und **Test** drücken. |
| „interface is hidden and could not be shown“ | In iRacing die Leertaste drücken, dann den Befehl wiederholen. |
| EOL / Wave-around geht nicht | iRacing nimmt das nur unter einer Caution an. |
| Replay-Knöpfe grau | Erst eine Zeile im Race Log anklicken. |
| „Replay jump did not land“ | Das Replay ist so weit zurück nicht mehr gespeichert. |
| Nach Update fehlen neue Knöpfe | Seite mit **F5** neu laden. |
| Steward-Login: „wrong password“ | Passwort am Haupt-PC prüfen oder neu setzen. |
| Internet startet nicht | Zuerst ein Access-Passwort setzen. Fehlt `cloudflared`: **Download cloudflared**. |
| Folgemodus „refused“ | Falsches Passwort – oder der Link zeigt auf den eigenen PC. |
| Stream banner NOT reached | 5019 auf dem Stream-PC starten, Adresse prüfen (LAN-IP, Port 5019). |
| Seite zeigt SIMULATOR statt IRACING | iRacing hat noch keine Session geladen, oder iRacing läuft mit anderen Rechten (Admin) als iCASControl. |
| Driver dash: „That is not a CLS token“ / 401 | Token von league.simracing-hub.com/race-logger neu kopieren (`cls_rl_…`). |
| Driver dash: 403 | Das CLS-Konto ist weder Admin noch Steward. |
| Fahrer sieht nichts | Plugin-Seite in SimHub: „Race Control: OK“? „no hosted session“ = kein gehostetes Rennen. iRACING CHAT und DRIVER DASH an? |
| Port 8080 belegt | Ein altes iCASControl läuft noch: Launcher → Stop, oder im Task-Manager „python“ beenden. |

---

## 15. Wo die Einstellungen liegen

Alles im Ordner `racecontrol/data/`. Updates überschreiben ihn nie.

| Datei | Inhalt |
|---|---|
| `steward_config.json` | Auto-Steward-Regeln und Sequencer |
| `chat_config.json` | iRACING CHAT an/aus, Methode, eigene Befehlsvorlagen |
| `stream_config.json` | Stream-Banner an/aus, Adresse |
| `driverfeed_config.json` | DRIVER DASH an/aus, CLS-Token, CLS-Adresse |
| `access_config.json` | Hash des Access-Passworts |
| `follow_config.json` | Adresse und Name für den Folgemodus (kein Passwort) |
| `tunnel_config.json` | optional: fester Cloudflare-Tunnel (`token`, `hostname`) |
| `server.json` | optional: `{"host": "0.0.0.0"}` für den Zugriff im Heimnetz |
| `bin/cloudflared.exe` | das Tunnel-Programm |
| `<SessionID>.json` | gespeicherte Rennen |

Fester Link statt eines neuen pro Start: In Cloudflare (Zero Trust → Networks →
Tunnels) einen eigenen Tunnel mit Public Hostname → `http://localhost:8080` anlegen und
Token + Adresse in `tunnel_config.json` eintragen:

```json
{"token": "…", "hostname": "icas.deine-domain.de"}
```

---

Fragen, Fehler, Wünsche: an Thomas, oder als Issue auf
<https://github.com/halvar20000/iracing-overlays>.
