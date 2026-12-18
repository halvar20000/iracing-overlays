"""test_stream_mode.py - KI / Mensch-Stream umstellen + prüfen (stream_mode.py).
Fake OBS, fake CLS / 5010, temp show_config + folders. python3 test_stream_mode.py"""
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import stream_mode

FAILS = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


class FakeObs:
    def __init__(self):
        self.live = False
        self.profile = "Human Streaming"
        self.items = {"Moderator": {"MyCam": [1, True], "Gabi": [2, True], "Gabi Ruhe": [3, False],
                                    "Streckenvideo": [4, False], "Streckenführung": [5, False]}}
        self.inputs = {"Gabi": ("ffmpeg_source", {"looping": True}),
                       "commentary_voice": ("browser_source", {"reroute_audio": False}),
                       "Streckenvideo": ("ffmpeg_source", {"local_file": "C:/x/summit.mp4"}),
                       "Streckenführung": ("image_source", {"file": "C:/x/summit.png"})}
        self.mutes = {"commentary_voice": True, "Elgato XLR Dock": False, "Discord": True}
        self.monitor = "OBS_MONITORING_TYPE_NONE"
        self.rec = False
        self.rec_quality = "Small"

    @property
    def muted(self):                       # the voice (older checks)
        return self.mutes["commentary_voice"]

    def call(self, req, data=None):
        data = data or {}
        if req == "GetStreamStatus":
            return {"outputActive": self.live}
        if req == "GetRecordStatus":
            return {"outputActive": self.rec}
        if req == "GetInputList":
            return {"inputs": [{"inputName": n} for n in list(self.inputs) + ["Elgato XLR Dock", "Discord"]]}
        if req == "GetProfileParameter":
            vals = {("Output", "Mode"): "Simple", ("SimpleOutput", "RecQuality"): self.rec_quality}
            return {"parameterValue": vals.get((data["parameterCategory"], data["parameterName"]))}
        if req == "GetProfileList":
            return {"currentProfileName": self.profile, "profiles": ["AI Streaming", "Human Streaming"]}
        if req == "SetCurrentProfile":
            self.profile = data["profileName"]
            return {}
        if req == "GetInputMute":
            return {"inputMuted": self.mutes[data["inputName"]]}
        if req == "SetInputMute":
            self.mutes[data["inputName"]] = data["inputMuted"]
            return {}
        if req == "GetInputAudioMonitorType":
            return {"monitorType": self.monitor}
        if req == "SetInputAudioMonitorType":
            self.monitor = data["monitorType"]
            return {}
        raise RuntimeError("unknown " + req)

    def scene_items(self, scene):
        if scene not in self.items:
            raise RuntimeError("no scene")
        return {k: tuple(v) for k, v in self.items[scene].items()}

    def set_visible(self, scene, source, vis):
        self.items[scene][source][1] = vis

    def input_settings(self, source):
        if source not in self.inputs:
            raise RuntimeError("no input")
        k, s = self.inputs[source]
        return {"kind": k, "settings": dict(s)}

    def set_input_settings(self, source, settings):
        self.inputs[source][1].update(settings)


NOW = datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc).timestamp()
RI = {"league": {"slug": "cas-combined-cup", "name": "CAS Combined Cup"},
      "season": {"id": "S11", "name": "11th Season"},
      "rounds": [{"number": 9, "startsAt": "2026-12-16T19:00:00.000Z", "status": "COMPLETED",
                  "track": "Autódromo José Carlos Pace (Interlagos)", "streamer": "AI-Streamer"},
                 {"number": 10, "startsAt": "2026-12-30T19:00:00.000Z", "status": "UPCOMING",
                  "track": "Oulton Park Circuit", "streamer": "AI-Streamer", "name": "R10 – BMW M2"}]}


def make(tmp, streamer="AI-Streamer", champ_up=True):
    ri = json.loads(json.dumps(RI))
    ri["rounds"][1]["streamer"] = streamer
    champ = {"config": {"league_slug": "cas-iec", "season_id": None, "league_mode": "auto"}}
    posted = []

    def get(url, timeout=12):
        if "round-info" in url:
            if "cas-combined-cup" in url:
                return ri
            return {"rounds": []}
        if "/api/config" in url:
            if not champ_up:
                raise OSError("refused")
            return champ
        raise OSError(url)

    def post(url, body, timeout=5):
        posted.append(body)
        champ["config"].update(body)
        return {"ok": True}

    (tmp / "videos").mkdir(exist_ok=True)
    (tmp / "videos" / "Oulton Park.mp4").write_bytes(b"x")
    (tmp / "videos" / "summit.mp4").write_bytes(b"x")
    (tmp / "maps").mkdir(exist_ok=True)
    (tmp / "maps" / "oulton.png").write_bytes(b"x")
    (tmp / "notes").mkdir(exist_ok=True)
    (tmp / "notes" / "oulton-stream-notes-de.md").write_text("x")
    cfgfile = tmp / "show_config.json"
    cfgfile.write_text(json.dumps({"ki_show": False, "start_at": "19:05", "keep": 1}))
    cfg = {"ki_show": False, "start_at": "19:05", "auto_start": False,
           "scenes": {"moderator": "Moderator"},
           "sources": {"avatar_talk": "Gabi", "avatar_idle": "Gabi Ruhe", "track_video": "Streckenvideo",
                       "track_layout": "Streckenführung", "track_location": "Streckenort"},
           "track_video_dir": str(tmp / "videos"), "track_zoom_dir": str(tmp / "zoom"),
           "notes_dir": str(tmp / "notes"), "stream_mode": {"track_map_dir": str(tmp / "maps")}}
    live = [cfg]
    director = {"on": True}
    obs = FakeObs()
    sm = stream_mode.StreamMode(
        obs, lambda: cfg, config_file=cfgfile, cfgs_live=lambda: live,
        set_director=lambda v: director.update(on=v), director_on=lambda: director["on"],
        show_info=lambda: {"script": True, "edited": False, "avatar": {"intro": {"state": "ready"}}},
        iracing=lambda: (True, "Oulton Park Circuit"),
        get_json=get, post_json=post, port_open=lambda p: p != 5016, clock=lambda: NOW, tz=timezone.utc)
    return sm, obs, cfg, cfgfile, live, director, posted, champ


def names(res, ok=None):
    return [i["name"] for i in res["items"] if ok is None or i["ok"] is ok]


with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    sm, obs, cfg, cfgfile, live, director, posted, champ = make(tmp)

    # 1 check only: today's race, suggestion, nothing changed
    r = sm.run()
    check("1 race found from CLS", r["race"] and r["race"]["round"] == 10 and r["race"]["track"] == "Oulton Park Circuit")
    check("1 AI-Streamer suggests KI", r["suggested"] == "ki" and r["mode"] == "ki")
    check("1 stream start from STREAM_START", r["race"]["start_at"] == "19:45")
    check("1 check changes nothing", obs.items["Moderator"]["MyCam"][1] is True and obs.profile == "Human Streaming"
          and json.loads(cfgfile.read_text())["ki_show"] is False and not posted)
    check("1 bad items reported", r["bad"] >= 5)
    check("1 missing 5016 named", any("5016" in i["detail"] for i in r["items"]))

    # 2 apply KI
    r = sm.run("ki", apply=True)
    f = json.loads(cfgfile.read_text())
    check("2 show_config ki_show + start_at, other keys kept",
          f["ki_show"] is True and f["start_at"] == "19:45" and f["auto_start"] is True and f["keep"] == 1)
    check("2 running cfgs updated too", live[0]["ki_show"] is True and live[0]["start_at"] == "19:45")
    check("2 5010 league + season manual", champ["config"] == {"league_slug": "cas-combined-cup",
                                                              "season_id": "S11", "league_mode": "manual"})
    check("2 profile AI", obs.profile == "AI Streaming")
    check("2 MyCam off, Gabi off, Gabi Ruhe off",
          [obs.items["Moderator"][k][1] for k in ("MyCam", "Gabi", "Gabi Ruhe")] == [False, False, False])
    check("2 Gabi loop off", obs.inputs["Gabi"][1]["looping"] is False)
    check("2 voice: OBS audio, unmuted, monitor",
          obs.inputs["commentary_voice"][1]["reroute_audio"] is True and obs.muted is False
          and obs.monitor == stream_mode.MONITOR_AND_OUTPUT)
    check("2 track video = Oulton, plays once",
          obs.inputs["Streckenvideo"][1]["local_file"].endswith("Oulton Park.mp4")
          and obs.inputs["Streckenvideo"][1]["looping"] is False)
    check("2 Streckenführung = oulton.png", obs.inputs["Streckenführung"][1]["file"].endswith("oulton.png"))
    check("2 REGIE untouched in KI", director["on"] is True)
    check("2 changed items marked", sum(i["changed"] for i in r["items"]) >= 8)
    r2 = sm.run()
    check("2 re-check remembers KI", r2["mode"] == "ki")
    bad = names(r2, False)
    check("2 only the overlay left red", bad == ["Overlays"], )
    check("2 script not saved = note", any(i["name"] == "Skript" and i["ok"] is None for i in r2["items"]))

    # 3 apply Mensch
    r = sm.run("mensch", apply=True)
    check("3 ki_show off", json.loads(cfgfile.read_text())["ki_show"] is False)
    check("3 MyCam on", obs.items["Moderator"]["MyCam"][1] is True)
    check("3 profile Human", obs.profile == "Human Streaming")
    check("3 REGIE off", director["on"] is False)
    check("3 no script checks", "Skript" not in names(r))

    # 4 profile not switched while live
    obs.live = True
    r = sm.run("ki", apply=True)
    check("4 profile stays while streaming", obs.profile == "Human Streaming"
          and any("Profil" in n for n in names(r, False)))

with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    sm, obs, cfg, cfgfile, live, director, posted, champ = make(tmp, streamer="Thomas", champ_up=False)
    (tmp / "videos" / "Oulton Park.mp4").unlink()
    r = sm.run()
    check("5 Thomas suggests Mensch", r["suggested"] == "mensch" and r["mode"] == "mensch")
    check("5 5010 down reported", "5010 läuft nicht" in names(r, False))
    det = " ".join(i["detail"] for i in r["items"] if i["name"] == "Streckenvideo")
    check("5 missing track video named with folder", "keine Datei" in det and "Oulton" in det)
    check("5 mode mismatch warned", (lambda r: "Modus passt nicht zu CLS" in names(r, False))(sm.run("ki")))

    # 6 no OBS
    class Dead(FakeObs):
        def call(self, req, data=None):
            raise RuntimeError("refused")
    sm.obs = Dead()
    r = sm.run("ki")
    check("6 OBS down = one red item, no crash", "OBS nicht erreichbar" in names(r, False))

check("7 suggest_mode", [stream_mode.suggest_mode(x) for x in ("AI-Streamer", "Andreas", "Open", None)]
      == ["ki", "mensch", None, None])
with tempfile.TemporaryDirectory() as d:
    p = Path(d)
    (p / "interlagos.png").write_bytes(b"x")
    (p / "spa.png").write_bytes(b"x")
    check("7 image by iRacing name (alias)",
          stream_mode.find_track_image(p, "Autódromo José Carlos Pace")[1].name == "interlagos.png")

# 8 Drive layout: no local video, the source's file lies in "Strecken Videos/<track>/" -> search there
with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    sm, obs, cfg, cfgfile, live, director, posted, champ = make(tmp)
    (tmp / "videos" / "Oulton Park.mp4").unlink()
    (tmp / "videos" / "summit.mp4").unlink()
    drive = tmp / "Stream Sharing" / "Strecken Videos"
    (drive / "Summit Point").mkdir(parents=True)
    (drive / "Oulton Park").mkdir()
    (drive / "Summit Point" / "Summit Point-Main.mp4").write_bytes(b"x")
    (drive / "Oulton Park" / "Main.mp4").write_bytes(b"x")
    obs.inputs["Streckenvideo"][1]["local_file"] = str(drive / "Summit Point" / "Summit Point-Main.mp4")
    sm.run("ki", apply=True)
    check("8 video found in the Drive folder by its folder name",
          obs.inputs["Streckenvideo"][1]["local_file"] == str(drive / "Oulton Park" / "Main.mp4"))

with tempfile.TemporaryDirectory() as d:
    p = Path(d)
    for n in ("Red_Bull_Ring_moto_2022 Kopie.jpg", "Red_Bull_Ring_moto_2022.png", "Red_Bull_Ring.png", "Red Bull Ring.png"):
        (p / n).write_bytes(b"x")
    check("9 plain name beats 'moto_2022'", stream_mode.find_track_image(p, "Red Bull Ring")[1].name == "Red Bull Ring.png")

check("10 macro time", stream_mode.macro_time("19:45", 4) == "19:41" and stream_mode.macro_time("00:02", 4) == "23:58"
      and stream_mode.macro_time("", 4) == "")
with tempfile.TemporaryDirectory() as d:
    sm, obs, cfg, cfgfile, live, director, posted, champ = make(Path(d))
    r = sm.run("ki", apply=False)
    check("10b KI run names the macro time", bool(r["macro_at"]) and any("OBS-Makro" in i["name"] for i in r["items"]))
    r = sm.run("mensch", apply=False)
    check("10c Mensch run has no macro hint", r["macro_at"] == "")

# 11 third mode: highlight video (2026-12-18) - no stream, Thomas voices it himself
with tempfile.TemporaryDirectory() as d:
    sm, obs, cfg, cfgfile, live, director, posted, champ = make(Path(d))
    obs.items["Moderator"]["Gabi Ruhe"][1] = True
    obs.rec_quality = "Stream"
    r = sm.run("highlights", apply=False)
    check("11 highlights: check only changes nothing", obs.items["Moderator"]["MyCam"][1] is True
          and obs.mutes["Elgato XLR Dock"] is False and director["on"] is True and r["mode"] == "highlights")
    check("11 highlights: 'cannot pause' reported", any("pausieren" in i["name"] and i["ok"] is False for i in r["items"]))
    obs.rec_quality = "Small"
    r = sm.run("highlights", apply=True)
    check("11 highlights apply: KI show off, REGIE off",
          json.loads(cfgfile.read_text())["ki_show"] is False and director["on"] is False)
    check("11 highlights apply: MyCam, Gabi, Gabi Ruhe hidden",
          not any(obs.items["Moderator"][n][1] for n in ("MyCam", "Gabi", "Gabi Ruhe")))
    check("11 highlights apply: voice, mic, Discord muted",
          all(obs.mutes[n] for n in ("commentary_voice", "Elgato XLR Dock", "Discord")), )
    check("11 highlights apply: 5010 and track files untouched",
          not posted and obs.inputs["Streckenvideo"][1]["local_file"] == "C:/x/summit.mp4")
    check("11 highlights apply: nothing open", r["bad"] == 0)
    obs.live = True
    r = sm.run("highlights", apply=False)
    check("11 highlights while streaming: refused", any(i["name"] == "OBS sendet nicht" and i["ok"] is False for i in r["items"]))
    obs.live = False
    sm.run("ki", apply=True)
    check("11 back to KI: voice on, mic + Discord stay muted (KI never opens a mic)",
          obs.mutes["commentary_voice"] is False and obs.mutes["Elgato XLR Dock"] and obs.mutes["Discord"])
    sm.run("mensch", apply=True)
    check("11 back to Mensch: mic + Discord + voice on again",
          not any(obs.mutes[n] for n in ("commentary_voice", "Elgato XLR Dock", "Discord")))

print("ALL PASS" if not FAILS else f"{len(FAILS)} FAIL")
