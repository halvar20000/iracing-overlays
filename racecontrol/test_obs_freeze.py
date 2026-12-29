"""OBS still while iCAS types (0.1.53): python3 test_obs_freeze.py
The fake OBS is Thomas's iRacing scene (read from his OBS, 2026-12-29)."""
import pathlib, sys, time, types
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from backend import chat, obsfreeze
from backend.sources import iracing_source as irs

OK = BAD = 0


def check(name, cond, info=""):
    global OK, BAD
    if cond:
        OK += 1
    else:
        BAD += 1
        print("FAIL", name, str(info)[:900])


T = {"alignment": 5, "boundsAlignment": 0, "boundsType": "OBS_BOUNDS_STRETCH",
     "boundsWidth": 1920.0, "boundsHeight": 1080.0, "positionX": 0.0, "positionY": 0.0,
     "scaleX": 1.0, "scaleY": 1.0, "rotation": 0.0, "cropLeft": 0, "cropRight": 0,
     "cropTop": 0, "cropBottom": 0, "sourceWidth": 2560.0, "sourceHeight": 1440.0,
     "width": 1920.0, "height": 1080.0}


class Obs:
    def __init__(self):
        self.log, self.dead, self.cur, self.nid = [], False, "iRacing", 100
        self.files = {}
        self.sc = {"iRacing": [self.it("IRacing_Capture", "game_capture"),
                               self.it("Logo", "image_source"), self.it("Tower", "browser_source")],
                   "Moderator": [self.it("MyCAM", "dshow_input"),
                                 self.it("IRacing_Capture", "game_capture", False)],
                   "Fenster": [self.it("Schrader", "window_capture"),
                               self.it("iRacing_Window", "window_capture")]}

    def it(self, name, kind, on=True, tr=T):
        self.nid += 1
        return {"sourceName": name, "inputKind": kind, "sceneItemEnabled": on,
                "sceneItemId": self.nid, "sceneItemTransform": dict(tr)}

    def order(self, sc="iRacing"):
        return [i["sourceName"] for i in self.sc[sc]]

    def shown(self):
        return [(s, i["sourceName"]) for s, l in self.sc.items() for i in l
                if i["sourceName"] == obsfreeze.STILL and i["sceneItemEnabled"]]

    def call(self, rt, d=None):
        d = d or {}
        self.log.append((rt, d))
        if self.dead:
            raise RuntimeError("OBS nicht erreichbar")
        L = self.sc.get(d.get("sceneName"), [])
        item = next((i for i in L if i["sceneItemId"] == d.get("sceneItemId")), None)
        if rt == "GetCurrentProgramScene":
            return {"currentProgramSceneName": self.cur}
        if rt == "GetSceneList":
            return {"scenes": [{"sceneName": s} for s in self.sc]}
        if rt == "GetSceneItemList":
            return {"sceneItems": [dict(i, sceneItemIndex=n) for n, i in enumerate(L)]}
        if rt == "GetInputList":
            return {"inputs": [{"inputName": n} for n in {i["sourceName"] for l in self.sc.values() for i in l}]}
        if rt == "GetInputSettings":
            return {"inputSettings": {"window": "iRacing.com:SimWinClass:x.exe"
                                      if d["inputName"].startswith("iR") else "Edge:y"}}
        if rt in ("CreateInput", "CreateSceneItem"):
            name = d.get("inputName") or d["sourceName"]
            if rt == "CreateInput" and any(i["sourceName"] == name for l in self.sc.values() for i in l):
                raise RuntimeError("already exists")
            L.append(self.it(name, "image_source", d["sceneItemEnabled"], {}))
            return {"sceneItemId": L[-1]["sceneItemId"]}
        if rt == "SetSceneItemIndex":
            L.remove(item)
            L.insert(d["sceneItemIndex"], item)
        if rt == "SetSceneItemTransform":
            t = d["sceneItemTransform"]
            if "sourceWidth" in t or t.get("boundsWidth", 1) < 1:
                raise RuntimeError("invalid transform")
            item["sceneItemTransform"].update(t)
        if rt == "SetSceneItemEnabled":
            item["sceneItemEnabled"] = d["sceneItemEnabled"]
        if rt == "SetInputSettings":
            self.files[d["inputName"]] = d["inputSettings"]["file"]
        return {}


def fz(o, **kw):
    notes = []
    f = obsfreeze.ObsFreeze(lambda: o, notes.append)
    f.clean()
    return f, notes


o = Obs(); f, notes = fz(o)
check("OF1 still shown", f.freeze() and o.shown() == [("iRacing", obsfreeze.STILL)], o.shown())
check("OF2 directly above the capture, below every overlay",
      o.order() == ["IRacing_Capture", obsfreeze.STILL, "Logo", "Tower"], o.order())
st = o.sc["iRacing"][1]["sceneItemTransform"]
check("OF3 same place and size", st["boundsWidth"] == 1920 and st["boundsType"] == T["boundsType"], st)
rts = [r for r, _ in o.log]
check("OF4 picture taken and loaded before the still is shown",
      rts.index("SaveSourceScreenshot") < rts.index("SetInputSettings") < rts.index("SetSceneItemEnabled"))
one = o.files[obsfreeze.STILL]
f.thaw()
check("OF5 gone again", not o.shown())
f.freeze(); f.thaw()
check("OF6 second time: no second source, other file", o.order().count(obsfreeze.STILL) == 1
      and o.files[obsfreeze.STILL] != one)
o.sc["iRacing"].append(o.sc["iRacing"].pop(1)); f.freeze()
check("OF7 moved by hand in OBS: back above the capture", o.order()[1] == obsfreeze.STILL, o.order())
f.thaw(); it = o.sc["iRacing"].pop(1); o.sc["iRacing"].insert(0, it); f.freeze()
check("OF8 was below the capture", o.order()[:2] == ["IRacing_Capture", obsfreeze.STILL], o.order())
f.thaw(); o.cur = "Moderator"
check("OF9 iRacing not on air: nothing", not f.freeze() and not o.shown())
o.cur = "Fenster"
check("OF10 window capture of iRacing, source reused", f.freeze()
      and o.order("Fenster") == ["Schrader", "iRacing_Window", obsfreeze.STILL], o.order("Fenster"))
f.thaw(); o.cur = "iRacing"; o.sc["iRacing"][0]["sceneItemTransform"]["sourceWidth"] = 0.0
check("OF11 capture without a picture: nothing", not f.freeze())
o.sc["iRacing"][0]["sceneItemTransform"].update(sourceWidth=1920.0, boundsType="OBS_BOUNDS_NONE", boundsWidth=0.0)
check("OF12 no bounds: no size 0 sent", f.freeze(), notes)
f.thaw(); f.enabled = False
check("OF13 switched off", not f.freeze())
f.enabled = True; o.dead = True; n = len(o.log)
check("OF14 OBS gone: False + note, then not asked again", not f.freeze() and not f.freeze()
      and len(o.log) == n + 1 and "sees" in notes[-1], notes)
o = Obs(); o.sc["iRacing"].insert(1, o.it(obsfreeze.STILL, "image_source")); f, notes = fz(o)
check("OF15 leftover of a crash goes off at the start", not o.shown())
obsfreeze.FREEZE_MAX_S = 0.3; f.freeze(); time.sleep(0.6)
check("OF16 watchdog takes a forgotten still away", not o.shown() and "taken away" in notes[-1], notes)
obsfreeze.FREEZE_MAX_S = 8.0
g = obsfreeze.ObsFreeze(lambda: o); t0 = time.time()
check("OF17 not connected yet: no waiting", not g.freeze() and time.time() - t0 < 0.05)

# the whole way: chat line -> still -> interface -> typed -> hidden -> still off
o = Obs(); trace = []


class IR:
    is_connected, state = True, 0x8

    def __getitem__(self, k):
        return self.state

    def cam_set_state(self, v):
        self.state = v
        trace.append(("ui", not v & 8, bool(o.shown())))

    def chat_command(self, n):
        trace.append(("chat", not self.state & 8, bool(o.shown())))


def system():
    s = irs.IRacingSource(); s._ir = IR(); done = []
    s.obs_freeze.obs_factory = lambda: o
    s.obs_freeze.mode = "still"                  # the bar: test_obs_bar.py
    s.obs_freeze.clean()
    s._chat.keys_factory = lambda: types.SimpleNamespace(
        find_window=lambda: 1, post_char=lambda h, c: time.sleep(0.002), post_enter=lambda h: None)
    s._chat.done = lambda *a: done.append(a)
    return s, done


def wait(s, done, n, limit=25):
    end = time.time() + limit
    while time.time() < end and (len(done) < n or s._chat._ui_shown):
        time.sleep(0.01)


s, done = system(); t0 = time.time(); s._chat.send("/all hello", "post", 0, 0.05); wait(s, done, 1)
check("OF18 the interface is only ever visible behind the still",
      trace == [("ui", True, True), ("chat", True, True), ("ui", False, True)], trace)
check("OF19 sent, still away", done[0][1] and not o.shown(), done)
print(f"   one line: {time.time() - t0:.2f} s")
trace.clear(); s, done = system()
s._chat.send("!yellow", "post", 0, 0.05); s._chat.send("/all x", "post", 0, 0.05); wait(s, done, 2)
check("OF20 no still during the 3 s pause after a command",
      [x[:2] for x in trace].count(("ui", False)) == 2 and all(d[1] for d in done), trace)
trace.clear(); s, done = system(); chat.UI_MAX_S, chat.UI_REST_S = 0.5, 0.2
for n in range(6):
    s._chat.send(f"/all meatball {n}", "post", 20, 0.05)
wait(s, done, 6)
check("OF21 many messages: the picture runs again in between",
      len(done) == 6 and all(d[1] for d in done)
      and [x[:2] for x in trace].count(("ui", False)) >= 2, trace)
check("OF22 every step behind the still", all(x[2] for x in trace), trace)

# 0.1.53 looked for OBS only when iRacing came AFTER iCAS (Thomas, first real try)
import tempfile
from pathlib import Path
from backend import steward


class App:
    def __init__(self, *a, **k): pass
    def __getattr__(self, k): return lambda *a, **k: (lambda f: f)


for name, attrs in (("fastapi", dict(FastAPI=App, Request=object, WebSocket=object, WebSocketDisconnect=Exception)),
                    ("fastapi.responses", dict(JSONResponse=dict, Response=dict)),
                    ("fastapi.staticfiles", dict(StaticFiles=type("SF", (), {"__init__": lambda self, **k: None})))):
    m = types.ModuleType(name); m.__dict__.update(attrs); sys.modules[name] = m
steward.PROFILES_PATH = Path(tempfile.mkdtemp()) / "steward_profiles.json"
sys.argv = ["x", "--sim"]
from backend import server
o = Obs()
shot = lambda: [d for r, d in o.log if r == "SaveSourceScreenshot"][-1]


class Src:
    name, connected = "iracing", True

    def __init__(self):
        self.obs_freeze = obsfreeze.ObsFreeze(lambda: o)

    def connect(self):
        return True

    @staticmethod
    def available():
        return True


server.IRacingSource = Src
e = server.Engine(); end = time.time() + 3
while time.time() < end and not e.source.obs_freeze.ready:
    time.sleep(0.01)
check("OF23 iRacing already running when iCAS starts: still works",
      e.source.obs_freeze.ready and e.source.obs_freeze.freeze() and o.shown())
check("OF24 1440p capture in a 1080p box: smaller picture",
      (shot().get("imageWidth"), shot().get("imageHeight")) == (1920, 1080), shot())
e.source.obs_freeze.thaw()
o.sc["iRacing"][0]["sceneItemTransform"]["boundsType"] = "OBS_BOUNDS_NONE"
e.source.obs_freeze.freeze(); e.source.obs_freeze.thaw()
check("OF25 without a box: original size", "imageWidth" not in shot(), shot())
said = []; g = obsfreeze.ObsFreeze(lambda: o, said.append); g.freeze(); g.freeze()
check("OF26 no OBS: one line in the log", len(said) == 1 and "No OBS" in said[0], said)

print(f"{OK} passed, {BAD} failed")
sys.exit(1 if BAD else 0)
