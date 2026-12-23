"""Highlight video run (highlight_runner.py) against a fake replay + fake_obs.py.

Needs `websockets` + `websocket-client` (fake OBS server / real obs_ws client).
The fake replay plays SessionTime SPEED x faster than real time, so a 4-minute
reel runs in seconds. Checks: seek / camera / play order per scene, recording
on exactly while the replay is inside the scene, one StartRecord, Pause /
Resume between scenes, StopRecord + output path, never Scenic / Chase /
Cockpit, stop mid-run, OBS already recording, rehearsal without OBS, stalled
replay kicked, voice lines with mood, intro by voice and by Gabi's video,
the dashboard adapter (PollerReplay) on a fake poller + fake irsdk.
"""
import os
import sys
import threading
import time

from pathlib import Path

import highlight_runner as R
NAVS = []
R.page_nav = lambda cmd: NAVS.append(cmd)   # no real grid server in the tests
import tempfile as _tf
R.CUE_FALLBACK_DIR = _tf.mkdtemp()           # the fake C:/Videos path falls back here, not into logs/
from fake_obs import FakeObs
from obs_ws import ObsClient

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

fails, passes = [], 0


def check(name, ok, info=""):
    global passes
    if ok:
        passes += 1
    else:
        fails.append(f"{name} {info}")


GROUPS = [{"id": 1, "name": "Scenic"}, {"id": 2, "name": "TV1"}, {"id": 3, "name": "TV2"},
          {"id": 4, "name": "TV3"}, {"id": 5, "name": "Chase"}, {"id": 6, "name": "Far Chase"},
          {"id": 7, "name": "Cockpit"}, {"id": 8, "name": "Gyro"}, {"id": 9, "name": "Rear Chase"}]
NAME = {g["id"]: g["name"] for g in GROUPS}


class FakeReplay:
    def __init__(self, speed=20.0, ignore_first_plays=0):
        self.speed = speed
        self.base, self.play_at, self.playing = 0.0, None, False
        self.calls = []
        self.ignore = ignore_first_plays
        self.prepared = self.restored = 0
        self.lock = threading.Lock()

    def connected(self):
        return True

    def camera_groups(self):
        return GROUPS

    def session_time(self):
        with self.lock:
            if self.playing:
                return self.base + (time.time() - self.play_at) * self.speed
            return self.base

    def prepare(self):
        self.prepared += 1

    def restore(self):
        self.restored += 1

    def hold(self):
        pass

    def seek(self, sn, t):
        with self.lock:
            self.calls.append(("seek", sn, round(t, 2)))
            self.base, self.playing = t, False

    def play(self):
        with self.lock:
            self.calls.append(("play",))
            if self.ignore > 0:
                self.ignore -= 1
                return
            if not self.playing:
                self.play_at, self.playing = time.time(), True

    def pause(self):
        with self.lock:
            self.calls.append(("pause",))
            if self.playing:
                self.base += (time.time() - self.play_at) * self.speed
            self.playing = False

    def switch(self, car, gid):
        self.calls.append(("cam", str(car), NAME[gid]))


class TracingObs(ObsClient):
    """Real client; remembers the replay's SessionTime at every record call."""
    def __init__(self, port, replay):
        super().__init__("127.0.0.1", port)
        self.replay, self.trace = replay, []

    def call(self, rt, data=None):
        if "Record" in rt:
            self.trace.append((rt, self.replay.session_time()))
        return super().call(rt, data)


class Speaker:
    def __init__(self):
        self.said, self.t = [], {}

    def say(self, text, mood="normal"):
        self.said.append((text, mood))
        self.t[len(self.said)] = time.time()
        return len(self.said)

    def is_done(self, lid):
        return time.time() - self.t[lid] > 0.3


SCENES = [
    {"kind": "start", "title": "Der Start", "t": 268.5, "t_start": 260.5, "t_end": 298.5, "car_number": "49",
     "driver": "Maurice Becker", "session_num": 3, "text": "Grüne Flagge!"},
    {"kind": "pass", "title": "Überholmanöver", "t": 3319, "t_start": 3307, "t_end": 3325, "car_number": "49",
     "driver": "Maurice Becker", "session_num": 3, "text": "Becker geht vorbei!"},
    {"kind": "finish", "title": "Zieleinlauf", "t": 3882, "t_start": 3857, "t_end": 3887, "car_number": "01",
     "driver": "Mike Zocher", "session_num": 3, "text": "Zocher gewinnt!"},
]
PRE = R.DEFAULTS["preroll_s"]
CFG = {"settle_s": 0.05, "cam_every_s": 0.5, "card_s": 0.6, "stall_s": 0.5}
OBS_SCENES = {"iRacing": {"Kommentar Stimme": True, "Startaufstellung": True}, "Moderator": {"Gabi Ruhe": False, "Gabi": False}}


def run(scenes, opts, replay=None, obs_scenes=OBS_SCENES, speaker=None, avatar=None, media=None, pre=None):
    fake = FakeObs(obs_scenes, media=media or {"Gabi": 0.8})
    if pre:
        pre(fake)
    rp = replay or FakeReplay()
    obs = TracingObs(fake.port, rp)
    r = R.HighlightRunner(rp, obs, speaker=speaker, avatar=avatar, cfg=CFG)
    ok, msg = r.start(scenes, opts)
    return fake, rp, obs, r, ok


# ---------------------------------------------------------------- full run
fake, rp, obs, r, ok = run(SCENES, {"record": True, "card": True})
check("start accepted", ok)
time.sleep(0.3)
st = r.status()
check("card shown at the start of a scene", st["card"] and st["card"]["title"] == "Der Start", st["card"])
r.wait(30)
st = r.status()
check("run done", st["state"] == "done", st)
rec_calls = [c for c, _ in obs.trace if c != "GetRecordStatus"]
check("status checked before anything", obs.trace[0][0] == "GetRecordStatus")
check("record calls: Start, Pause, Resume, Pause, Resume, Pause, Stop",
      rec_calls == ["StartRecord", "PauseRecord", "ResumeRecord", "PauseRecord",
                    "ResumeRecord", "PauseRecord", "StopRecord"], rec_calls)
check("OBS recorded 3 segments", len(fake.rec_segments) == 3 and not fake.recording, fake.rec_segments)
check("output path reported", st["output"] == "C:/Videos/fake_recording.mp4", st["output"])
# recording on exactly while the replay is inside each scene
ons = [t for c, t in obs.trace if c in ("StartRecord", "ResumeRecord")]
offs = [t for c, t in obs.trace if c == "PauseRecord"]
for sc, a, b in zip(SCENES, ons, offs):
    # (tolerance: ~0.15 s of wall-clock latency x the fake replay's speed 20)
    check(f"{sc['kind']}: record on at scene start", sc["t_start"] - PRE <= a <= sc["t_start"] + 3.0, (a, sc["t_start"]))
    check(f"{sc['kind']}: record off at scene end", sc["t_end"] <= b <= sc["t_end"] + 3.0, (b, sc["t_end"]))
seeks = [c for c in rp.calls if c[0] == "seek"]
check("seek per scene with session_num, preroll before", seeks == [("seek", 3, round(s["t_start"] - PRE, 2)) for s in SCENES], seeks)
cams = [c for c in rp.calls if c[0] == "cam"]
check("camera never Scenic / Chase / Cockpit", all(not any(x in c[2].upper() for x in ("SCENIC", "CHASE", "COCKPIT"))
                                                   for c in cams), cams)
check("camera follows the scene's car", {c[1] for c in cams} == {"49", "01"}, cams)
check("TV camera rotated inside the long start scene", len({c[2] for c in cams if c[1] == "49"}) >= 2, cams)
first = rp.calls.index(seeks[0])
check("seek -> cam -> play order", [c[0] for c in rp.calls[first:first + 3]] == ["seek", "cam", "play"], rp.calls[:4])
check("replay prepared + restored once", rp.prepared == 1 and rp.restored == 1)
check("scene states all fertig", [s["state"] for s in st["scenes"]] == ["fertig"] * 3, st["scenes"])
check("program scene set to iRacing", ("SetCurrentProgramScene", {"sceneName": "iRacing"}) in fake.calls)
check("recorded seconds ~ reel length in wall time",
      0.5 < st["recorded_s"] < (sum(s["t_end"] - s["t_start"] for s in SCENES) / 20.0) * 2 + 3, st["recorded_s"])

# ---------------------------------------------------------------- starting grid -> start, seamless
GRID = [{"kind": "grid", "title": "Startaufstellung", "t": 268.5, "t_start": 245.5, "t_end": 260.5, "car_number": "49",
         "driver": "Maurice Becker", "session_num": 3, "text": "Die Startaufstellung", "overlay": "grid"},
        dict(SCENES[0])]
pushed = []
_old_push = R.grid_push
R.grid_push = lambda rows: pushed.append(rows)
GRID[0]["grid"] = [{"car_idx": 1, "car_number": "49", "position": 1}, {"car_idx": 2, "car_number": "7", "position": 2}]
fake, rp, obs, r, ok = run(GRID, {"record": True, "card": True})
time.sleep(0.3)
check("grid: the log's grid handed to 5001 before the scene", pushed and pushed[0] == GRID[0]["grid"], pushed)
check("grid: source Startaufstellung visible, no title card over it",
      fake.scenes["iRacing"]["Startaufstellung"] and r.status()["card"] is None, r.status()["card"])
r.wait(30)
st = r.status()
check("grid: done", st["state"] == "done", st["error"])
check("grid: cleared on 5001 after the scene", pushed[-1] is None and len(pushed) == 2, pushed)
R.grid_push = _old_push
rc = [c for c, _ in obs.trace if c != "GetRecordStatus"]
check("grid: one recording, no pause between grid and start", rc == ["StartRecord", "PauseRecord", "StopRecord"], rc)
check("grid: one seek only (start plays on from the grid)", [c for c in rp.calls if c[0] == "seek"]
      == [("seek", 3, 245.5 - PRE)], rp.calls)
check("grid: source hidden again", not fake.scenes["iRacing"]["Startaufstellung"])
check("grid: page 1 at the start, page 2 halfway (no grid timer any more)", NAVS[:2] == ["first", "next"], NAVS)
vis = [d["sceneItemEnabled"] for rt, d in fake.calls if rt == "SetSceneItemEnabled"
       and d["sceneItemId"] == fake.ids[("iRacing", "Startaufstellung")]]
check("grid: hidden at run start, shown, hidden", vis == [False, True, False], vis)
gcam = [c for c in rp.calls if c[0] == "cam"][0]
check("grid: wide camera, not TV1 (no Blimp here -> TV2)", gcam[2] == "TV2", gcam)
check("grid: start scene still gets its title card", any("Der Start" in l or "start" in l for l in st["log"]))
fake, rp, obs, r, ok = run(GRID, {"record": True}, obs_scenes={"iRacing": {}, "Moderator": {}})
r.wait(30)
check("grid: missing source -> hint, run goes on", r.status()["state"] == "done"
      and any("obs_loaders/grid.html" in l for l in r.status()["log"]), r.status()["log"])

# ---------------------------------------------------------------- stop mid-run
fake, rp, obs, r, ok = run(SCENES, {"record": True})
time.sleep(0.8)
r.stop()
r.wait(10)
st = r.status()
check("stop: state stopped", st["state"] == "stopped", st["state"])
check("stop: recording stopped", "StopRecord" in [c for c, _ in obs.trace] and not fake.recording)
check("stop: not all scenes ran", sum(1 for s in st["scenes"] if s["state"] == "fertig") < 3, st["scenes"])
check("stop: replay restored", rp.restored == 1)

# ---------------------------------------------------------------- OBS already recording
fake, rp, obs, r, ok = run(SCENES, {"record": True}, pre=lambda f: setattr(f, "recording", True))
r.wait(10)
st = r.status()
check("already recording -> error, nothing touched", st["state"] == "error" and "nimmt schon auf" in st["error"]
      and "StartRecord" not in [c for c, _ in obs.trace] and not rp.calls, st)

# ---------------------------------------------------------------- rehearsal
rp2 = FakeReplay(speed=40)
r = R.HighlightRunner(rp2, None, cfg=CFG)
r.start(SCENES[:2], {"record": True})      # no OBS -> rehearsal
r.wait(20)
check("no OBS: plays the scenes anyway", r.status()["state"] == "done"
      and len([c for c in rp2.calls if c[0] == "seek"]) == 2, r.status())

# ---------------------------------------------------------------- stalled replay
rp3 = FakeReplay(speed=20, ignore_first_plays=2)
fake, rp, obs, r, ok = run(SCENES[1:2], {"record": True}, replay=rp3)
r.wait(20)
check("stalled replay: play kicked again, scene done", r.status()["state"] == "done"
      and sum(1 for c in rp3.calls if c[0] == "play") >= 3
      and any("Replay steht" in l for l in r.status()["log"]), r.status()["log"])

# ---------------------------------------------------------------- voice + intro by voice
sp = Speaker()
fake, rp, obs, r, ok = run(SCENES[:2], {"record": True, "voice": True, "intro": "Willkommen!", "outro": "Tschüss!"},
                           speaker=sp)
r.wait(30)
st = r.status()
check("voice: done", st["state"] == "done", st)
check("voice: intro, 2 scene lines, outro", [t for t, _ in sp.said] == ["Willkommen!", "Grüne Flagge!",
                                                                         "Becker geht vorbei!", "Tschüss!"], sp.said)
check("voice: scene lines hype, moderation normal", [m for _, m in sp.said] == ["normal", "hype", "hype", "normal"])
scs = [d["sceneName"] for rt, d in fake.calls if rt == "SetCurrentProgramScene"]
# without Gabi's video the voice speaks intro / outro over the race - the reel
# starts and ends on iRacing, never the Moderator scene (Thomas, 2026-12-23)
check("voice only: never the Moderator scene", scs == ["iRacing"], scs)
check("voice only: 2 recorded segments (the 2 scenes)", len(fake.rec_segments) == 2, fake.rec_segments)
check("voice only: no table source in OBS = outro over the last race scene",
      any("Outro: Stimme über dem letzten Bild" in l for l in st["log"]), st["log"])
check("voice only: Moderator untouched (Gabi idle loop not switched on)", not fake.scenes["Moderator"]["Gabi Ruhe"])

# Highlight-Video stream mode mutes commentary_voice; "Stimme" ticked = the run
# unmutes it for the video and mutes it again at the end (2026-12-23)
mute_log = []
def _muted(f):
    f.mutes["commentary_voice"] = True
    orig = f.handle
    def h(rt, rd):
        if rt == "SetInputMute":
            mute_log.append((rd["inputMuted"], f.recording))
        return orig(rt, rd)
    f.handle = h
fake, rp, obs, r, ok = run(SCENES[:1], {"record": True, "voice": True}, speaker=Speaker(), pre=_muted)
r.wait(30)
check("voice mute: on before recording, muted again after", mute_log == [(False, False), (True, False)]
      and fake.mutes["commentary_voice"] is True, mute_log)
mute_log.clear()
fake, rp, obs, r, ok = run(SCENES[:1], {"record": True, "voice": False}, pre=_muted)
r.wait(30)
check("voice mute: without voice nothing touched", mute_log == [] and fake.mutes["commentary_voice"] is True, mute_log)
def _unmuted(f):
    _muted(f); f.mutes["commentary_voice"] = False
fake, rp, obs, r, ok = run(SCENES[:1], {"record": True, "voice": True}, speaker=Speaker(), pre=_unmuted)
r.wait(30)
check("voice mute: already on = left as it was", mute_log == [] and fake.mutes["commentary_voice"] is False, mute_log)


# ---------------------------------------------------------------- Gabi intro video
class Avatar:
    def __init__(self):
        self.ordered = []

    def available(self):
        return True

    def ensure(self, kind, seg, text):
        self.ordered.append((kind, seg, text))

    def get(self, kind, seg, text):
        return "C:/avatar/out/highlights_intro.mp4" if seg == "intro" else None

    def status(self, kind):
        return {"intro": {"state": "ready"}}


class BothAvatar(Avatar):
    def get(self, kind, seg, text):
        return f"C:/avatar/out/highlights_{seg}.mp4"


av = Avatar()
fake, rp, obs, r, ok = run(SCENES[:1], {"record": True, "gabi": True, "intro": "Hallo!", "outro": "Ciao!"}, avatar=av)
r.prepare_avatar("Hallo!", "Ciao!")
r.wait(30)
st = r.status()
check("gabi: done", st["state"] == "done", st)
check("gabi: videos ordered for intro + outro", [(k, s) for k, s, _ in av.ordered] == [("highlights", "intro"),
                                                                                    ("highlights", "outro")])
check("gabi: intro video put into source Gabi", ("SetInputSettings",
      {"inputName": "Gabi", "inputSettings": {"local_file": "C:/avatar/out/highlights_intro.mp4"}}) in fake.calls)
check("gabi: video restarted and hidden afterwards", any(rt == "TriggerMediaInputAction" for rt, _ in fake.calls)
      and not fake.scenes["Moderator"]["Gabi"])
check("gabi: outro skipped without video and voice", any("outro nicht fertig" in l for l in st["log"])
      and len(fake.rec_segments) == 2, (st["log"], fake.rec_segments))

# ---------------------------------------------------------------- Gabi source with "Loop" ticked in OBS
# (Thomas, 2026-10-21: the intro ran in a loop — OBS never reports "ended" for a looping source)
class LoopObs(FakeObs):
    def handle(self, rt, rd):
        if rt == "GetMediaInputStatus" and rd.get("inputName") == "Gabi":
            self.calls.append((rt, rd))
            m = self.media["Gabi"]
            el = (time.time() - m["started"]) if m["started"] else 0
            return True, {"mediaState": "OBS_MEDIA_STATE_PLAYING", "mediaDuration": int(m["duration"] * 1000),
                          "mediaCursor": int((el % m["duration"]) * 1000)}, None
        return super().handle(rt, rd)


lo = LoopObs(OBS_SCENES, media={"Gabi": 1.2})
rp = FakeReplay()
r = R.HighlightRunner(rp, TracingObs(lo.port, rp), avatar=Avatar(), cfg=CFG)
t_start = time.time()
r.start(SCENES[:1], {"record": True, "gabi": True, "intro": "Hallo!"})
t_intro = None
while r.status()["state"] == "running" and time.time() - t_start < 30:
    if t_intro is None and lo.current == "iRacing" and lo.recording:
        t_intro = time.time() - t_start
    time.sleep(0.05)
check("loop: run done", r.status()["state"] == "done", r.status()["error"])
check("loop: intro ends after the clip's length, not after 90 s", t_intro is not None and t_intro < 4, t_intro)
check("loop: Gabi video hidden at the end", not lo.scenes["Moderator"]["Gabi"])

# ---------------------------------------------------------------- OBS as it really behaves (2nd real run,
# 2026-10-21: "ResumeRecord: 503", Gabi silent): the record output starts a moment
# AFTER StartRecord answers, a PauseRecord in that moment is lost, and a freshly
# loaded media file reports duration -1 while it opens.
class RealishObs(LoopObs):
    START_LAG, OPEN_S = 0.5, 0.4

    def handle(self, rt, rd):
        now = time.time()
        if rt == "StartRecord" and not self.recording:
            self.calls.append((rt, rd))
            self.recording, self.rec_paused, self._active_at = True, False, now + self.START_LAG
            self.rec_segments.append([now, None])
            return True, None, None
        active = self.recording and now >= getattr(self, "_active_at", 0)
        if rt == "GetRecordStatus":
            self.calls.append((rt, rd))
            return True, {"outputActive": active, "outputPaused": self.rec_paused}, None
        if rt == "PauseRecord" and self.recording and not active:
            self.calls.append((rt, rd))
            return True, None, None            # accepted, but nothing happens
        if rt == "GetMediaInputStatus" and rd.get("inputName") == "Gabi":
            m = self.media["Gabi"]
            if m["started"] and now - m["started"] < self.OPEN_S:
                self.calls.append((rt, rd))
                return True, {"mediaState": "OBS_MEDIA_STATE_OPENING", "mediaDuration": -1,
                              "mediaCursor": 0}, None
        return super().handle(rt, rd)


ro = RealishObs(OBS_SCENES, media={"Gabi": 1.5})
rp = FakeReplay()
r = R.HighlightRunner(rp, TracingObs(ro.port, rp), avatar=Avatar(), cfg=CFG)
t_start = time.time()
r.start(SCENES[:2], {"record": True, "gabi": True, "intro": "Hallo!"})
t_intro, seen_mod = None, None
while r.status()["state"] == "running" and time.time() - t_start < 40:
    if seen_mod is None and ro.current == "Moderator":
        seen_mod = time.time()
    if t_intro is None and seen_mod and ro.current == "iRacing":
        t_intro = time.time() - seen_mod
    time.sleep(0.05)
st = r.status()
check("realistic OBS: run done, no 503", st["state"] == "done", st["error"])
check("realistic OBS: Gabi spoke her whole clip (>= 1.5 s after it opened)", t_intro is not None and t_intro >= 1.8,
      t_intro)
check("realistic OBS: intro + 2 scenes = 3 recorded segments", len(ro.rec_segments) == 3, ro.rec_segments)

# ---------------------------------------------------------------- Gabi videos are kept (Thomas, 2026-10-21:
# every dashboard restart / update meant ordering - and paying for - the same intro again)
import tempfile
import avatar_sync
with tempfile.TemporaryDirectory() as td:
    orders = []

    def fake_lipsync(data, name, out_name=None, **k):
        orders.append(out_name)
        p = Path(td) / f"{out_name}.mp4"
        p.write_bytes(b"video")
        return p

    vox = type("V", (), {"synth": lambda self, t: (b"a", "audio/mpeg", "edge")})()
    a1 = avatar_sync.AvatarRenderer(vox, lipsync_fn=fake_lipsync, out_dir=td)
    a1.ensure("highlights", "intro", "Willkommen!")
    t0 = time.time()
    while a1.jobs[("highlights", "intro")]["state"] != "ready" and time.time() - t0 < 5:
        time.sleep(0.05)
    check("saved: first order renders once", len(orders) == 1 and a1.get("highlights", "intro", "Willkommen!"))
    a2 = avatar_sync.AvatarRenderer(vox, lipsync_fn=fake_lipsync, out_dir=td)     # = dashboard restarted
    r2 = R.HighlightRunner(FakeReplay(), None, avatar=a2, cfg=CFG)
    r2.check_avatar("Willkommen!", "")
    st2 = r2.status()["avatar"]
    check("saved: after a restart the video is found without an order",
          st2.get("intro", {}).get("state") == "ready" and st2["intro"]["saved"] and len(orders) == 1, (st2, orders))
    r2.prepare_avatar("Willkommen!", "")
    time.sleep(0.2)
    check("saved: ordering the same text again costs nothing", len(orders) == 1, orders)
    a3 = avatar_sync.AvatarRenderer(vox, lipsync_fn=fake_lipsync, out_dir=td)
    check("saved: the run finds it even without a check", a3.get("highlights", "intro", "Willkommen!") is not None)
    a3.ensure("highlights", "intro", "Willkommen zurück!")
    t0 = time.time()
    while len(orders) < 2 and time.time() - t0 < 5:
        time.sleep(0.05)
    check("saved: a changed text is ordered", len(orders) == 2, orders)
    check("saved: same text in another segment is its own video", a3.get("highlights", "outro", "Willkommen!") is None)

# ---------------------------------------------------------------- the same Gabi video in a SECOND run
# (real OBS, 2026-10-21: after MediaStop a RESTART of the same file reports PLAYING with the
# cursor stuck at 0 — the second run was silent; a fresh load + activation plays it)
class StickyObs(RealishObs):
    def handle(self, rt, rd):
        m = self.media.get("Gabi")
        if rt == "TriggerMediaInputAction" and rd.get("inputName") == "Gabi":
            self.calls.append((rt, rd))
            if rd["mediaAction"].endswith("STOP"):
                m["started"], m["stuck"] = None, True
            elif rd["mediaAction"].endswith("RESTART"):
                m["started"] = time.time()
                if not m.get("stuck"):
                    m["real_plays"] = m.get("real_plays", 0) + 1
            return True, None, None
        if rt == "SetInputSettings" and rd.get("inputName") == "Gabi":
            new = (rd.get("inputSettings") or {}).get("local_file")
            if new != m.get("file"):
                m["stuck"] = False               # a changed file is opened afresh
            m["file"] = new
            self.calls.append((rt, rd))
            return True, None, None
        if rt == "SetSceneItemEnabled" and rd.get("sceneItemEnabled") and m is not None:
            if self.ids.get(("Moderator", "Gabi")) == rd["sceneItemId"] and not m.get("stuck"):
                m["started"] = time.time()       # restart_on_activate
                m["real_plays"] = m.get("real_plays", 0) + 1
        if rt == "GetMediaInputStatus" and rd.get("inputName") == "Gabi" and m.get("stuck") and m["started"]:
            self.calls.append((rt, rd))
            return True, {"mediaState": "OBS_MEDIA_STATE_PLAYING", "mediaDuration": int(m["duration"] * 1000),
                          "mediaCursor": 0}, None
        return super().handle(rt, rd)


so = StickyObs(OBS_SCENES, media={"Gabi": 1.5})
so.media["Gabi"]["started"], so.media["Gabi"]["stuck"], so.media["Gabi"]["file"] = None, True, \
    "C:/avatar/out/highlights_intro.mp4"                          # left STOPPED by an earlier run
for n in (1, 2):
    plays0 = so.media["Gabi"].get("real_plays", 0)
    rp = FakeReplay()
    r = R.HighlightRunner(rp, TracingObs(so.port, rp), avatar=Avatar(), cfg=CFG)
    t_start, seen_mod, t_intro = time.time(), None, None
    r.start(SCENES[:1], {"record": True, "gabi": True, "intro": "Hallo!"})
    while r.status()["state"] == "running" and time.time() - t_start < 40:
        if seen_mod is None and so.current == "Moderator":
            seen_mod = time.time()
        if t_intro is None and seen_mod and so.current == "iRacing":
            t_intro = time.time() - seen_mod
        time.sleep(0.05)
    st = r.status()
    check(f"same file again (run {n}): Gabi plays her whole clip", st["state"] == "done" and t_intro is not None
          and t_intro >= 1.5 and not any("lief nicht" in l for l in st["log"])
          and so.media["Gabi"].get("real_plays", 0) > plays0, (t_intro, st["log"]))
check("Gabi is only hidden at the end, never stopped", not any(
    rt == "TriggerMediaInputAction" and d["mediaAction"].endswith("STOP") for rt, d in so.calls))

# ---------------------------------------------------------------- fades through black
# (Thomas, 2026-10-21: "transitions between scenes are choppy, not smooth")
class FadeObs(FakeObs):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.transition, self.duration = "Schnitt", 300
        self.program_log = []            # (scene, recording and not paused, replay time)
        self.replay = None

    def handle(self, rt, rd):
        if rt == "GetSceneTransitionList":
            self.calls.append((rt, rd))
            return True, {"transitions": [{"transitionName": "Schnitt", "transitionKind": "cut_transition"},
                                          {"transitionName": "Überblenden", "transitionKind": "fade_transition"}]}, None
        if rt == "GetCurrentSceneTransition":
            self.calls.append((rt, rd))
            return True, {"transitionName": self.transition, "transitionDuration": self.duration}, None
        if rt == "SetCurrentSceneTransition":
            self.calls.append((rt, rd))
            self.transition = rd["transitionName"]
            return True, None, None
        if rt == "SetCurrentSceneTransitionDuration":
            self.calls.append((rt, rd))
            self.duration = rd["transitionDuration"]
            return True, None, None
        if rt == "CreateScene":
            self.calls.append((rt, rd))
            self.scenes[rd["sceneName"]] = {}
            return True, None, None
        if rt == "SetCurrentProgramScene" and rd["sceneName"] in self.scenes:
            self.program_log.append((rd["sceneName"], self.recording and not self.rec_paused,
                                     self.replay.session_time() if self.replay else None))
        return super().handle(rt, rd)


fo = FadeObs(OBS_SCENES)
rp = FakeReplay(speed=10)
fo.replay = rp
r = R.HighlightRunner(rp, TracingObs(fo.port, rp), cfg=dict(CFG, fade_s=0.3))
r.start(SCENES[:2], {"record": True})
r.wait(40)
st = r.status()
pl = fo.program_log
check("fade: run done", st["state"] == "done", st["error"])
check("fade: black scene created once", [d["sceneName"] for rt, d in fo.calls if rt == "CreateScene"]
      == ["Highlight Schwarz"])
check("fade: OBS fade transition used, then put back", ("SetCurrentSceneTransition", {"transitionName": "Überblenden"})
      in fo.calls and fo.transition == "Schnitt" and fo.duration == 300, (fo.transition, fo.duration))
check("fade: black -> race -> black -> race -> black -> race (back at the end)",
      [p[0] for p in pl] == ["Highlight Schwarz", "iRacing", "Highlight Schwarz", "iRacing", "Highlight Schwarz",
                             "iRacing"], [p[0] for p in pl])
check("fade: every fade in / out is RECORDED (record running at the switch)",
      all(p[1] for p in pl[1:5]), pl)
ins = [p[2] for p in pl if p[0] == "iRacing"][:2]
check("fade: fade-in starts before the scene start", all(t <= sc["t_start"] + 1.0 for t, sc in zip(ins, SCENES)),
      (ins, [s["t_start"] for s in SCENES]))
outs = [p[2] for p in pl if p[0] == "Highlight Schwarz"][1:3]
check("fade: fade-out after the scene end", all(t >= sc["t_end"] - 0.5 for t, sc in zip(outs, SCENES)),
      (outs, [s["t_end"] for s in SCENES]))
# the fade-out is recorded, THEN the record pauses: the pause comes after the switch to black
pause_t = [t for c, t in r.obs.trace if c == "PauseRecord"][0]
check("fade: pause only after the fade to black", pause_t >= outs[0], (pause_t, outs[0]))

fo2 = FadeObs(OBS_SCENES)
rp2 = FakeReplay(speed=10)
r = R.HighlightRunner(rp2, TracingObs(fo2.port, rp2), cfg=dict(CFG, fade_s=0.3))
r.start(SCENES[:1], {"record": True, "fade": False})
r.wait(30)
check("fade off: hard cuts, OBS transition untouched", r.status()["state"] == "done"
      and not any(rt in ("CreateScene", "SetCurrentSceneTransition") for rt, _ in fo2.calls))

sp = Speaker()
fo3 = FadeObs(OBS_SCENES)
rp3 = FakeReplay(speed=10)
fo3.replay = rp3
r = R.HighlightRunner(rp3, TracingObs(fo3.port, rp3), speaker=sp, avatar=BothAvatar(), cfg=dict(CFG, fade_s=0.3))
r.start(SCENES[:1], {"record": True, "voice": True, "gabi": True, "intro": "Hallo!", "outro": "Tschüss!"})
r.wait(40)
check("fade + moderation: black -> Moderator -> black -> race -> black -> Moderator -> black -> race",
      [p[0] for p in fo3.program_log] == ["Highlight Schwarz", "Moderator", "Highlight Schwarz", "iRacing",
                                          "Highlight Schwarz", "Moderator", "Highlight Schwarz", "iRacing"],
      [p[0] for p in fo3.program_log])

# ---------------------------------------------------------------- crossfade out of a still of the last frame
# (Thomas, 2026-10-21, after the fades: "you always see a black screen between the scenes")
class StillObs(FadeObs):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.shots, self.trans_at_switch = [], []

    def handle(self, rt, rd):
        if rt == "GetVideoSettings":
            self.calls.append((rt, rd))
            return True, {"baseWidth": 1920, "baseHeight": 1080}, None
        if rt == "CreateInput":
            self.calls.append((rt, rd))
            self.scenes[rd["sceneName"]][rd["inputName"]] = bool(rd.get("sceneItemEnabled", True))
            self.ids[(rd["sceneName"], rd["inputName"])] = max(self.ids.values()) + 1
            return True, {"sceneItemId": self.ids[(rd["sceneName"], rd["inputName"])]}, None
        if rt == "SaveSourceScreenshot":
            self.calls.append((rt, rd))
            self.shots.append((rd["sourceName"], rd["imageFilePath"], self.replay.session_time()))
            return True, None, None
        if rt == "SetInputSettings" and rd.get("inputName") == "Highlight Standbild":
            self.calls.append((rt, rd))
            return True, None, None
        if rt == "SetCurrentProgramScene":
            self.trans_at_switch.append((rd["sceneName"], self.transition,
                                         self.scenes.get("Highlight Schwarz", {}).get("Highlight Standbild")))
        return super().handle(rt, rd)


sp = Speaker()
so = StillObs(OBS_SCENES)
rp = FakeReplay(speed=10)
so.replay = rp
r = R.HighlightRunner(rp, TracingObs(so.port, rp), speaker=sp, avatar=BothAvatar(), cfg=dict(CFG, fade_s=0.3))
r.start(SCENES[:2], {"record": True, "voice": True, "gabi": True, "intro": "Hallo!", "outro": "Tschüss!"})
r.wait(60)
st = r.status()
ts = so.trans_at_switch
check("still: run done", st["state"] == "done", st["error"])
check("still: image source created in the black scene", any(rt == "CreateInput" and d["inputName"] == "Highlight Standbild"
                                                           for rt, d in so.calls))
check("still: a still taken at each inner change (intro->1, 1->2, 2->outro)",
      [x[0] for x in so.shots] == ["Moderator", "iRacing", "iRacing"], so.shots)
check("still: the scene's still is taken at its end",
      all(t >= sc["t_end"] - 0.5 for (_, _, t), sc in zip(so.shots[1:], SCENES)), so.shots)
check("still: alternating files (OBS image cache)", len({x[1] for x in so.shots[:2]}) == 2, so.shots)
check("still: replay frozen before the still of a race scene (no jump back at the cut)",
      [c for c in rp.calls if c[0] in ("pause", "seek")][:3] == [("seek", 3, round(SCENES[0]["t_start"] - PRE, 2)),
                                                                ("pause",), ("seek", 3, round(SCENES[1]["t_start"] - PRE, 2))],
      rp.calls)
# switches: black(start, fade) -> Moderator(fade) -> black(CUT + still) -> race(fade) -> black(CUT + still)
#   -> race(fade) -> black(CUT + still) -> Moderator(fade) -> black(FADE, no still = real end) -> race
check("still: inner changes cut to the still, everything else fades",
      [(n, t, bool(v)) for n, t, v in ts] == [
          ("Highlight Schwarz", "Überblenden", False), ("Moderator", "Überblenden", False),
          ("Highlight Schwarz", "Schnitt", True), ("iRacing", "Überblenden", True),
          ("Highlight Schwarz", "Schnitt", True), ("iRacing", "Überblenden", True),
          ("Highlight Schwarz", "Schnitt", True), ("Moderator", "Überblenden", True),
          ("Highlight Schwarz", "Überblenden", False), ("iRacing", "Überblenden", False)], ts)
check("still: every switch except the last 'back to iRacing' is recorded",
      all(p[1] for p in so.program_log[1:-1]), so.program_log)
check("still: hidden + OBS transition restored at the end", not so.scenes["Highlight Schwarz"]["Highlight Standbild"]
      and so.transition == "Schnitt" and so.duration == 300, (so.transition, so.duration))

# ---------------------------------------------------------------- result + championship pages after the finish
# (Thomas, 2026-10-21: "after the finish the final result split PRO / AM and the
# championship table PRO / AM before Gabi's outro")
MOD_TABLES = {"iRacing": {"Kommentar Stimme": True, "Startaufstellung": False},
              "Moderator": {"Gabi Ruhe": False, "Gabi": False, "Ergebnis": True, "Meisterschaft": True}}
pins = []


class TableObs(StillObs):
    def handle(self, rt, rd):
        if rt == "SetCurrentProgramScene":
            m = self.scenes["Moderator"]
            self.pages_at_switch.append((rd["sceneName"], m.get("Ergebnis"), m.get("Meisterschaft"),
                                         pins[-1] if pins else "-", self.recording and not self.rec_paused))
        return super().handle(rt, rd)


sp = Speaker()
to = TableObs(MOD_TABLES)
to.pages_at_switch = []
rp = FakeReplay(speed=10)
to.replay = rp
r = R.HighlightRunner(rp, TracingObs(to.port, rp), speaker=sp, cfg=dict(CFG, fade_s=0.3, table_s=0.5),
                      pin=lambda c: pins.append(c))
r.sleep = lambda s: time.sleep(min(s, 0.6))
r.start(SCENES[2:3], {"record": True, "voice": True, "proam": True, "outro": "Tschüss!"})
r.wait(60)
st = r.status()
check("tables: run done", st["state"] == "done", st["error"])
check("tables: both pages hidden at the start (left on from a show)",
      sum(1 for rt, d in to.calls if rt == "SetSceneItemEnabled" and not d["sceneItemEnabled"]) >= 2)
mods = [p for p in to.pages_at_switch if p[0] == "Moderator"]
check("tables: Ergebnis PRO, Ergebnis AM, Meisterschaft PRO, Meisterschaft AM (voice outro: no extra Moderator shot)",
      [(e, m, c) for _, e, m, c, _ in mods] == [(True, False, "PRO"), (True, False, "AM"),
                                               (False, True, "PRO"), (False, True, "AM")], mods)
check("tables: voice outro spoken over the last page", sp.said and sp.said[-1][0] == "Tschüss!", sp.said)
check("tables: each page faded in while recording", all(p[4] for p in mods), mods)
check("tables: pins PRO, AM, PRO, AM, released", [c for c in pins if c] == ["PRO", "AM", "PRO", "AM"]
      and pins[-1] is None, pins)
check("tables: a still + cut between pages (no black)",
      [n for n, t, v in to.trans_at_switch].count("Highlight Schwarz") >= 5
      and all(t == "Schnitt" for n, t, v in to.trans_at_switch[1:-2] if n == "Highlight Schwarz"), to.trans_at_switch)
check("tables: spoken per page", [t for t, _ in sp.said][1:5] == [
    "Das Endergebnis in der Klasse Pro.", "Das Endergebnis in der Klasse A M.",
    "Die Meisterschaft nach diesem Rennen in der Klasse Pro.",
    "Die Meisterschaft nach diesem Rennen in der Klasse A M."], sp.said)
check("tables: pages hidden at the end", not to.scenes["Moderator"]["Ergebnis"]
      and not to.scenes["Moderator"]["Meisterschaft"])

pins.clear()
to2 = TableObs(MOD_TABLES)
to2.pages_at_switch = []
rp = FakeReplay(speed=10)
to2.replay = rp
r = R.HighlightRunner(rp, TracingObs(to2.port, rp), cfg=dict(CFG, fade_s=0.3, table_s=0.5),
                      pin=lambda c: pins.append(c))
r.start(SCENES[2:3], {"record": True, "proam": False})
r.wait(60)
mods = [p for p in to2.pages_at_switch if p[0] == "Moderator"]
check("tables, no Pro/Am: result, then championship, no class pinned",
      [(e, m) for _, e, m, _, _ in mods] == [(True, False), (False, True)] and not any(pins), (mods, pins))
check("tables, last thing in the video: fades to black at the end",
      to2.trans_at_switch[-2][0] == "Highlight Schwarz" and to2.trans_at_switch[-2][1] == "Überblenden"
      and not to2.trans_at_switch[-2][2], to2.trans_at_switch)
rp = FakeReplay(speed=10)
to3 = TableObs(MOD_TABLES)
to3.pages_at_switch = []
r = R.HighlightRunner(rp, TracingObs(to3.port, rp), cfg=CFG)
r.start(SCENES[2:3], {"record": True, "tables": False})
r.wait(30)
check("tables off: no page shown", not any(p[1] or p[2] for p in to3.pages_at_switch if p[0] == "Moderator"))

# whole evening (2026-11-19): a result page per race, the replay put into that race's session first
chs = [{"label": "QUALIFYING", "kind": "quali", "session_num": 1, "t_end": 400.0},
       {"label": "RENNEN 1", "kind": "race", "session_num": 2, "t_end": 1493.3},
       {"label": "RENNEN 2", "kind": "race", "session_num": 4, "t_end": 1497.2}]
rp = FakeReplay(speed=10)
to4 = TableObs(MOD_TABLES)
to4.pages_at_switch = []
to4.replay = rp
r = R.HighlightRunner(rp, TracingObs(to4.port, rp), cfg=dict(CFG, fade_s=0.3, table_s=0.5))
check("program pages: result R1, result R2, championship",
      [(k, sk) for k, _, _, sk in R.HighlightRunner(rp, None, cfg=CFG, ).__class__._pages(
          type("X", (), {"opts": {"chapters": chs}, "cfg": r.cfg,
                        "_table_keys_now": lambda self: {"results", "standings"}})())]
      == [("results", (2, 1493.3)), ("results", (4, 1497.2)), ("standings", (4, 1497.2))])
r.start(SCENES[2:3], {"record": True, "chapters": chs})
r.wait(60)
seeks = [c for c in rp.calls if c[0] == "seek"]
check("program: replay into race 1, then race 2 for the result pages (once each)",
      seeks[-2:] == [("seek", 2, 1493.3), ("seek", 4, 1497.2)], seeks)
check("program: run done", r.status()["state"] == "done", r.status()["error"])
txt = R.default_texts({"track": "Oschersleben", "program": True, "chapters": chs,
                       "winners": ["Thomas Kuebler", "Thomas Kuebler"]})
check("program texts: intro names all parts, outro the double winner",
      "das Qualifying, Rennen 1 und Rennen 2" in txt["intro"] and "beide Rennen" in txt["outro"], txt)

# ---------------------------------------------------------------- OBS that cannot pause (Simple output,
# Recording Quality "Same as stream" - Thomas's profile, 2026-10-21): stop before recording
class SameAsStreamObs(FakeObs):
    PARAMS = {("Output", "Mode"): "Simple", ("SimpleOutput", "RecQuality"): "Stream"}

    def handle(self, rt, rd):
        if rt == "GetProfileParameter":
            self.calls.append((rt, rd))
            return True, {"parameterValue": self.PARAMS.get((rd["parameterCategory"], rd["parameterName"])),
                          "defaultParameterValue": None}, None
        return super().handle(rt, rd)


so = SameAsStreamObs(OBS_SCENES)
rp = FakeReplay()
r = R.HighlightRunner(rp, TracingObs(so.port, rp), cfg=CFG)
r.start(SCENES[:1], {"record": True})
r.wait(10)
st = r.status()
check("same as stream: stopped with the OBS hint, nothing recorded", st["state"] == "error"
      and "Gleich wie Stream" in st["error"] and not so.rec_segments and not rp.calls, st["error"])


class AdvStreamEncObs(SameAsStreamObs):
    PARAMS = {("Output", "Mode"): "Advanced", ("AdvOut", "RecEncoder"): "none"}


so = AdvStreamEncObs(OBS_SCENES)
r = R.HighlightRunner(FakeReplay(), TracingObs(so.port, rp), cfg=CFG)
r.start(SCENES[:1], {"record": True})
r.wait(10)
check("advanced + stream encoder: hint too", "Stream-Encoder" in r.status()["error"], r.status()["error"])


class GoodObs(SameAsStreamObs):
    PARAMS = {("Output", "Mode"): "Simple", ("SimpleOutput", "RecQuality"): "Small"}


so = GoodObs(OBS_SCENES)
rp = FakeReplay()
r = R.HighlightRunner(rp, TracingObs(so.port, rp), cfg=CFG)
r.start(SCENES[:1], {"record": True})
r.wait(20)
check("own recording quality: runs", r.status()["state"] == "done" and len(so.rec_segments) == 1, r.status()["error"])


# ---------------------------------------------------------------- the replay never lands (wrong replay open)
class DeafReplay(FakeReplay):
    def seek(self, sn, t):
        self.calls.append(("seek", sn, round(t, 2)))
        return False


fake, rp, obs, r, ok = run(SCENES, {"record": True}, replay=DeafReplay())
r.wait(20)
st = r.status()
check("seek never lands: run stops with a hint, recording closed", st["state"] == "error"
      and "springt nicht" in st["error"] and not fake.recording and len(fake.rec_segments) <= 1, st)

# ---------------------------------------------------------------- real reel (Indianapolis), when the log is here
INDY = "logs/WCT/indianapolis/20261020-195328_indianapolis_motor_speedway_road_course_race.jsonl"
if os.path.exists(INDY):
    import highlights as H
    reel = H.pick_file(INDY, 240)["scenes"]
    fake, rp, obs, r, ok = run(reel, {"record": True, "card": True}, replay=FakeReplay(speed=60))
    r.wait(60)
    st = r.status()
    check("Indy reel: done", st["state"] == "done", st["error"])
    joined = sum(1 for a, b in zip(reel, reel[1:]) if R.HighlightRunner._contiguous(a, b))
    check("Indy reel: grid runs into the start", reel[0]["kind"] == "grid" and joined >= 1)
    check("Indy reel: one segment per scene, grid + start as one",
          len(fake.rec_segments) == len(reel) - joined, (len(fake.rec_segments), len(reel), joined))
    caution = next(s for s in reel if s["kind"] == "caution")
    fake, rp, obs, r, ok = run([caution], {"record": True}, replay=FakeReplay(speed=4))
    r.wait(30)
    on = [t for c, t in obs.trace if c in ("StartRecord", "ResumeRecord")]
    off = [t for c, t in obs.trace if c == "PauseRecord"]
    check("Indy reel: the recorded caution covers 547.7 s", on and on[0] <= 547.72 <= off[0], (on, off))
else:
    print("SKIP Indy reel: log not present")


# ---------------------------------------------------------------- PollerReplay (dashboard adapter)
class FakeIR:
    def __init__(self):
        self.calls = []
        self.vals = {"SessionTime": 123.4, "SessionNum": 2,
                     "CamCameraState": 0x51}     # UI SHOWN, iRacing's auto camera ON (Thomas's replay)

    def __getitem__(self, k):
        return self.vals.get(k)

    def replay_set_play_speed(self, s, slow):
        self.calls.append(("speed", s))

    def replay_search_session_time(self, sn, ms):
        self.calls.append(("search", sn, ms))
        if not getattr(self, "deaf", False):            # iRacing lands on the new playhead
            self.vals["SessionNum"], self.vals["SessionTime"] = sn, ms / 1000.0

    def cam_switch_num(self, car, grp, cam):
        self.calls.append(("cam", car, grp, cam))

    def cam_set_state(self, v):
        self.calls.append(("state", v))
        self.vals["CamCameraState"] = v | (self.vals["CamCameraState"] & 0x3)   # read-only bits stay


class FakePoller:
    def __init__(self):
        self.ir = FakeIR()
        self.connected = True
        self._camera_groups = GROUPS
        self.director_enabled = True
        self.auto_follow = False
        self.focus_leader = True
        self.focus_crashes = False
        self.auto_replay = True
        self.auto_replay_overtakes = True
        self._manual_override_until = 0.0
        self._own_replay_until = 0.0
        self._own_replay_from = 0.0
        self._current_cam_group = 0
        self.director_calls, self.hud = [], 0

    def set_director(self, on):
        self.director_calls.append(on)
        self.director_enabled = on

    def set_auto_camera(self, on):
        pass

    def _reassert_ui_hide(self):
        self.hud += 1


fp = FakePoller()
pr = R.PollerReplay(fp, sleep=lambda s: None)
pr.prepare()
st0 = [c for c in fp.ir.calls if c[0] == "state"]
check("adapter: UI hidden + iRacing auto camera off at the start (never cam-tool bit)",
      st0 == [("state", 0x48)] and fp.ir.vals["CamCameraState"] & 0x08 and not fp.ir.vals["CamCameraState"] & 0x14, st0)
fp.ir.calls.clear()
check("adapter: REGIE / focus / auto-replays off", not fp.director_enabled and not fp.focus_leader
      and not fp.auto_replay and not fp.auto_replay_overtakes and fp.director_calls == [False])
check("adapter: watchdog held back", fp._manual_override_until > time.time() + 20)
landed = pr.seek(3, 547.72)
check("adapter: seek reports it landed", landed is True)
pr.switch("01", 2)
pr.play()
check("adapter: pause -> search(session_num, ms) -> cam -> play 1x (UI already hidden: no state writes)",
      fp.ir.calls == [("speed", 0), ("search", 3, 547720), ("cam", "01", 2, 0), ("speed", 1)], fp.ir.calls)
check("adapter: no spacebar toggling any more", fp.hud == 0)
fp.ir.vals["CamCameraState"] = 0x41            # someone showed the UI
fp.ir.calls.clear()
pr.switch("01", 3)
check("adapter: UI shown -> hidden again right after a camera switch",
      ("state", 0x48) in fp.ir.calls and fp.ir.vals["CamCameraState"] & 0x08, fp.ir.calls)
fp.ir.vals["CamCameraState"] = 0x41
fp.ir.calls.clear()
pr._ui_at = 0
pr.hold()
check("adapter: ...and while a scene plays (hold)", ("state", 0x48) in fp.ir.calls, fp.ir.calls)
check("adapter: session time", pr.session_time() == 547.72)
fp.ir.calls.clear()
fp.ir.deaf = True
check("adapter: a jump that never lands -> False after one retry, no play", pr.seek(3, 100.0) is False
      and [c[0] for c in fp.ir.calls] == ["speed", "search", "search"], fp.ir.calls)
pr.restore()
check("adapter: restore switches iRacing's auto camera back on, UI stays hidden",
      fp.ir.vals["CamCameraState"] & 0x10 and fp.ir.vals["CamCameraState"] & 0x08, fp.ir.vals["CamCameraState"])
check("adapter: restore puts REGIE / focus / auto-replays back", fp.director_enabled and fp.focus_leader
      and fp.auto_replay and fp.auto_replay_overtakes and fp.director_calls == [False, True])
check("pick_group: no TV -> Gyro, never Chase / Cockpit / Scenic",
      R.pick_group("pass", [g for g in GROUPS if not g["name"].startswith("TV")])["name"] == "Gyro")
check("pick_group: only forbidden cams -> None",
      R.pick_group("pass", [g for g in GROUPS if g["name"] in ("Scenic", "Chase", "Cockpit")]) is None)

# ---------------------------------------------------------------- Sprechzettel (2026-12-18): Thomas voices
# the reel himself - cues carry the time IN THE VIDEO (pauses between scenes left out)
import tempfile
tmpd = tempfile.mkdtemp()
fake, rp, obs, r, ok = run(SCENES, {"record": True, "card": True},
                           pre=lambda f: setattr(f, "rec_path", os.path.join(tmpd, "reel.mp4")))
r.wait(30)
st = r.status()
cues = st["cues"]
check("cues: one per scene, in order", [c["kind"] for c in cues] == ["start", "pass", "finish"], cues)
check("cues: first at 0:00, each starts where the previous ended",
      cues and cues[0]["start"] < 0.3 and all(abs(a["end"] - b["start"]) < 0.01 for a, b in zip(cues, cues[1:])), cues)
check("cues: the last ends at the recorded length", cues and abs(cues[-1]["end"] - st["recorded_s"]) < 0.3,
      (cues[-1] if cues else None, st["recorded_s"]))
check("cues: video time, not race time (the 3300 s gap between scenes is not in it)",
      cues and cues[-1]["start"] < 60, cues)
check("cues: scene text + driver kept", cues and cues[1]["text"] == "Becker geht vorbei!"
      and cues[1]["driver"] == "Maurice Becker" and cues[1]["start_tc"].count(":") == 1, cues[1] if cues else None)
srt_p, txt_p = R.cue_paths(st["output"])
check("cues: in the folder Sprechzettel beside the video, NOT next to it (players load <video>.srt)",
      os.path.dirname(srt_p) == os.path.join(os.path.dirname(st["output"]), "Sprechzettel")
      and not os.path.isfile(os.path.splitext(st["output"])[0] + ".srt"), srt_p)
check("cue_paths: Windows path", R.cue_paths(r"C:\Videos\2026-12-18 20-15-33.mkv")[0].replace("\\", "/")
      == "C:/Videos/Sprechzettel/2026-12-18 20-15-33.srt", R.cue_paths(r"C:\Videos\x.mkv"))
check("cues: written", st["output"].endswith("reel.mp4") and os.path.isfile(srt_p)
      and os.path.isfile(txt_p) and st["cue_files"] == [srt_p, txt_p], (st["output"], st["cue_files"]))
srt = open(srt_p, encoding="utf-8").read() if srt_p and os.path.isfile(srt_p) else ""
check("srt: 3 numbered blocks with --> timecodes", srt.count(" --> ") == 3 and srt.startswith("1\n00:00:00,"), srt[:120])
check("srt: block shows scene + driver + suggestion", "Überholmanöver · #49 Maurice Becker\nBecker geht vorbei!" in srt, srt)
txt = open(txt_p, encoding="utf-8-sig").read() if txt_p and os.path.isfile(txt_p) else ""
check("txt: Sprechzettel with video times", txt.startswith("SPRECHZETTEL") and "0:00" in txt and "Zocher gewinnt!" in txt, txt)
check("fmt_tc", R.fmt_tc(102.4) == "1:42" and R.fmt_tc(3725) == "1:02:05" and R.fmt_tc(61.9996, True) == "00:01:02,000",
      (R.fmt_tc(102.4), R.fmt_tc(3725), R.fmt_tc(61.9996, True)))
r2 = R.HighlightRunner(FakeReplay(), None, cfg=CFG)
r2.start(SCENES[:1], {"record": False})
r2.wait(30)
check("rehearsal (no recording): no cues, nothing written", r2.status()["cues"] == [] and r2.status()["cue_files"] == [],
      r2.status()["cues"])

print(f"\n{passes} PASS, {len(fails)} FAIL")
for f in fails:
    print("  FAIL", f)
sys.exit(1 if fails else 0)
