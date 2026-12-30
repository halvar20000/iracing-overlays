"""Build the driver download CAS-SimHub-Plugin.zip (plugin, Race Control dashboards, pedal arrow, start zones).

    python3 make_driver_package.py            -> dist_driver/CAS-SimHub-Plugin.zip
    python3 make_driver_package.py --upload   -> also to the GitHub release "simhub-plugin"

The release tag is FIXED, so CLS can link
  https://github.com/halvar20000/iracing-overlays/releases/download/simhub-plugin/CAS-SimHub-Plugin.zip
for ever. The release is never marked "Latest": CLS's Race Logger download uses
releases/latest/download/RaceLogger.exe.

Build the DLL first (dotnet build plugin/CASCommunity.csproj -c Release -> install/dist/).
"""
import hashlib, json, os, re, subprocess, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = "halvar20000/iracing-overlays"
TAG = "simhub-plugin"
NAME = "CAS-SimHub-Plugin"
DASHBOARDS = ["CAS Race Control.simhubdash", "CAS Race Control Screen.simhubdash", "CAS Pedal Arrow.simhubdash", "CAS Live Delta.simhubdash", "CAS Start Zones.simhubdash"]

# what the plugin's update window says (plain text, one or two sentences) - change it with every version
NEWS_DE = "Tipps, Stimme und Töne sind jetzt still in der Runde aus der Box und ab der schwarz-weiß karierten Flagge. Seit 0.14: Neues Overlay CAS Live Delta: Du siehst beim Fahren laufend, wie viel Zeit du gegenüber deiner besten Runde oder der Runde eines Teamkollegen gewinnst (grün) oder verlierst (rot). Bitte einmal in dein Overlay-Layout aufnehmen (Dash Studio, Overlays). Bei Runden aus älteren Versionen ist die Anzeige erst nach einer sauberen Runde ganz genau."
NEWS_EN = "Tips, voice and beeps now keep quiet on the lap out of the pits and after the chequered flag. Since 0.14: new overlay CAS Live Delta: while driving you see how much time you gain (green) or lose (red) against your best lap or a team mate's lap. Please add it once to your overlay layout (Dash Studio, Overlays). With laps stored by older versions it is fully accurate after one clean lap."

README = """CAS Community SimHub plugin {ver}
===================================

DEUTSCH
-------
Zeigt dir im Rennen die Race-Control-Nachrichten der CAS-Stewards (iCASControl):
Nachrichten an alle, private Nachrichten an dich, Strafen, Full Course Yellow.
Dazu das Auto vor / hinter dir (in GT3 WCT mit PRO / AM), deine Incidents bis zur
naechsten Strafe, deine Flaggen, eine offene Strafe (bleibt stehen, bis sie abgesessen
ist) und deine Meisterschaft, wenn das Rennen jetzt enden wuerde. Kein Login noetig.

Installation:
  1. SimHub komplett schliessen (auch unten rechts im Tray).
  2. Den Ordner entpacken, "Install CAS Plugin.bat" doppelklicken, Admin-Abfrage bestaetigen.
  3. SimHub starten. Fragt SimHub nach dem Plugin "CAS Community" -> Ja.
     WICHTIG: oben in SimHub muss als Spiel "iRacing" ausgewaehlt sein,
     sonst zeigt das Overlay "no iRacing data".
  4. Dash Studio: "CAS Race Control" (Overlay, auch VR) oder
     "CAS Race Control Screen" (fuer ein Extra-Display / Tablet).
     NEU: "CAS Pedal Arrow" (Overlay) - ein Pfeil zeigt dir, was die Fuesse tun sollen:
     gruen = Gas (dunkler = mehr), weiss = kein Gas, rot = bremsen (tiefer = mehr).
     Er richtet sich zuerst nach der Streckenkarte, dann nach deiner schnellsten sauberen
     Runde (eine pro Strecke + Auto, trocken und nass getrennt). Mit vollem Tank oder
     staerkerem Regen frueher bremsen, als er anzeigt. Unten steht, wessen Runde er folgt:
     OWN = deine, TEAM + Name = Teamkollege (Vorlage aus CLS), TRACK MAP = Streckenkarte.
     NEU: Der Kreis im Pfeil zeigt deine echten Pedale in denselben Farben. Siehst du ihn nicht,
     passt es genau. Toene (auf der Plugin-Seite einschalten): kurz, kurz, LANG = jetzt bremsen (hoch)
     oder jetzt Gas (tief).
  5. Overlay automatisch starten (einmalig): Dash Studio -> Reiter "Overlays" ->
     Overlay-Layout anlegen, "CAS Race Control" hinzufuegen und platzieren, speichern,
     beim Layout den Auto-Start (fuer iRacing) einschalten. Ohne Layout startet
     SimHub ein Overlay nie von selbst.
Links im SimHub-Menue gibt es die Seite "CAS Community" mit Status und Einstellungen.
Die Nachrichten kommen nur in gehosteten Rennen, in denen die Stewards
"DRIVER DASH" in iCASControl eingeschaltet haben.
Optional: auf der Seite "CAS Community" -> "Connect to CLS", den Code im Browser
bestaetigen (bei league.simracing-hub.com angemeldet). Die Seite zeigt dann dein CAS Rating,
das Overlay im Rennen dein CR, wenn das Rennen jetzt enden wuerde, und nach jedem Boxenstopp gehen
deine Reifenwerte an CLS (fuer den Stream) - nur fuer deinen eigenen iRacing-Account.
Auch deine Runde fuer den Pfeil wird dann in CLS gespeichert (mit Setup-Name, Sprit, Temperatur;
auf jedem PC da). Du findest sie auf league.simracing-hub.com/simhub/laps. Faehrst du fuer
CAS-Tech Performance / Endurance, sehen Teamkollegen sie auch (dort abschaltbar), und du kannst
nach der Runde eines Teamkollegen fahren (league.simracing-hub.com/simhub/team).
Reifenwerte und Runden lassen sich auf der Plugin-Seite abschalten.
NEU: Das Plugin meldet sich selbst, wenn es eine neue Version gibt - "Jetzt aktualisieren" klicken,
SimHub schliessen, fertig.
NEU: Renningenieur - auf der Plugin-Seite unter "Race engineer" den Haken bei "Speak" setzen: Vor den
Kurven, in denen du am meisten Zeit verlierst, kommt ein Tipp ("Hier 10 Meter spaeter bremsen"),
direkt danach das Ergebnis. Als Text steht der Tipp auch am Pedal-Pfeil. Im Rennen ist er still
(Schalter "Tips in races too").
NEU: "CAS Start Zones" (Overlay) - zeigt dir in der Einfuehrungsrunde eines Ligarennens, in welcher
Startzone du bist, wann die naechste beginnt, was dort gilt, und ob dein Platz und dein Tempo passen.
Nur bei Rennen mit einer Fahrzeugklasse. Bitte ins Overlay-Layout aufnehmen (Punkt 5).
NEU: "CAS Live Delta" (Overlay) - zeigt laufend, wie viel Zeit du gegen deine beste Runde (OWN) oder die
Runde eines Teamkollegen (TEAM) gewinnst (gruen) oder verlierst (rot). Bitte ins Overlay-Layout aufnehmen.

ENGLISH
-------
Shows the CAS stewards' Race Control messages (iCASControl) during the race: to all,
private to you, penalties, full course yellow - plus the car ahead / behind (PRO / AM
in GT3 WCT), your incidents to the next penalty, your flags, an open penalty (stays until
served) and your championship if the race ended now. No login.

Install: close SimHub (also from the tray), unzip, double-click
"Install CAS Plugin.bat", accept the admin prompt, start SimHub and enable the
"CAS Community" plugin. Select iRacing as the game at the top of SimHub.
Dash Studio: "CAS Race Control" (overlay, also VR) or
"CAS Race Control Screen" (extra display).
NEW: "CAS Pedal Arrow" (overlay) - one arrow for your feet: green = throttle (darker = more),
white = no throttle, red = brake (deeper = more). First from the track map, then from your own
fastest clean lap (one per track + car, dry and wet separately). With a full tank or in heavier
rain brake earlier than it shows. Below the arrow: whose lap it follows - OWN = yours,
TEAM + name = a team mate's (template from CLS), TRACK MAP = calculated from the map.
NEW: the circle inside the arrow shows your real pedals in the same colours - if you cannot see it, you
are spot on. Beeps (switch them on on the plugin page): short, short, LONG = brake now (high) or
throttle now (low).
Auto start (once): Dash Studio -> "Overlays" tab -> create an overlay layout with
"CAS Race Control", place it, save, switch the layout's auto start on (for iRacing).
SimHub never starts an overlay by itself without a layout.
Optional: plugin page -> "Connect to CLS", confirm the code in your browser; then the page
shows your CAS Rating, the overlay your CR if the race ended now, and your tire wear goes to CLS after each pit stop (for the stream), only for your own account.
Your lap for the arrow is then kept in CLS too (with setup name, fuel, temperature;
on every PC): league.simracing-hub.com/simhub/laps. CAS-Tech Performance / Endurance drivers share
them with the team (can be switched off there) and can drive by a team mate's lap (/simhub/team).
Tire wear and laps can be switched off on the plugin page.
NEW: the plugin tells you when there is a new version - click "Update now", close SimHub, done.
NEW: race engineer - tick "Speak" under "Race engineer" on the plugin page: before the corners where
you lose most time you get a tip ("Here brake 10 metres later"), right after them the result. The tip
is also shown at the pedal arrow. Silent in races (switch "Tips in races too").
NEW: "CAS Start Zones" (overlay) - on the formation lap of a league race it shows your start zone, when
the next one begins, its rules, and whether your place and speed are right. Races with one car class
only. Add it to your overlay layout.
NEW: "CAS Live Delta" (overlay) - time gained (green) or lost (red) in this lap against your best lap (OWN)
or a team mate's (TEAM). Add it to your overlay layout.

Already had "SimHub Pro Dash"? The installer takes it out (User.SimHubProDash.dll.old).
Source: https://github.com/halvar20000/iracing-overlays/tree/main/simhub-dashboards
"""


def version():
    s = open(os.path.join(HERE, "plugin", "Core", "ClsClient.cs"), encoding="utf-8").read()
    return re.search(r'const string Value = "([^"]+)"', s).group(1)


def build():
    ver = version()
    dll = os.path.join(HERE, "install", "dist", "User.CASCommunity.dll")
    if not os.path.isfile(dll):
        sys.exit("no install/dist/User.CASCommunity.dll - build the plugin first")
    out_dir = os.path.join(HERE, "dist_driver")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, NAME + ".zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(dll, f"{NAME}/User.CASCommunity.dll")
        z.write(os.path.join(HERE, "install", "Install CAS Plugin.bat"), f"{NAME}/Install CAS Plugin.bat")
        z.write(os.path.join(HERE, "install", "Install-CAS.ps1"), f"{NAME}/Install-CAS.ps1")
        for d in DASHBOARDS:
            z.write(os.path.join(HERE, "release", d), f"{NAME}/dashboards/{d}")
        z.writestr(f"{NAME}/LIES-MICH README.txt", README.format(ver=ver).replace("\n", "\r\n"))
    # version.json: the plugin compares its own version with it (Core/UpdateInfo.cs)
    with open(out, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    with open(os.path.join(out_dir, "version.json"), "w", encoding="utf-8") as f:
        json.dump({"version": ver, "sha256": sha, "de": NEWS_DE, "en": NEWS_EN}, f, ensure_ascii=False, indent=1)
    print(out, os.path.getsize(out), "bytes, plugin", ver)
    return out, ver


def upload(path, ver):
    notes = (f"CAS Community SimHub plugin {ver} - plugin, Race Control dashboards and the pedal arrow and start zone overlays for drivers.\n\n"
             "Download CAS-SimHub-Plugin.zip, unzip, close SimHub, double-click "
             "\"Install CAS Plugin.bat\".")
    have = subprocess.run(["gh", "release", "view", TAG, "-R", REPO], capture_output=True).returncode == 0
    if not have:
        subprocess.run(["gh", "release", "create", TAG, path, "-R", REPO, "--latest=false",
                        "--title", f"CAS SimHub Plugin {ver}", "--notes", notes], check=True)
    else:
        subprocess.run(["gh", "release", "upload", TAG, path, "-R", REPO, "--clobber"], check=True)
        subprocess.run(["gh", "release", "edit", TAG, "-R", REPO, "--latest=false",
                        "--title", f"CAS SimHub Plugin {ver}", "--notes", notes], check=True)
    # last: a plugin that sees the new version must find the new zip
    subprocess.run(["gh", "release", "upload", TAG, os.path.join(os.path.dirname(path), "version.json"), "-R", REPO, "--clobber"], check=True)
    print(f"https://github.com/{REPO}/releases/download/{TAG}/{NAME}.zip")


if __name__ == "__main__":
    p, v = build()
    if "--upload" in sys.argv:
        upload(p, v)
