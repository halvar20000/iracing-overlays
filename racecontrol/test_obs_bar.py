"""Bar over iRacing's interface while iCAS types (0.1.55): python3 test_obs_bar.py
The page (cover.html) is played by a thread, OBS by the fake of test_obs_freeze."""
import pathlib, sys, threading, time, types
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from backend import obsbar, obsfreeze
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
            self.files[d["inputName"]] = d["inputSettings"].get("file")
        return {}


def bar_on(o, sc="iRacing"):
    return [i["sourceName"] for i in o.sc[sc] if i["sourceName"] == obsbar.BAR and i["sceneItemEnabled"]]


class Page(threading.Thread):
    """cover.html: polls, slides in (0.3 s), reports; answer=False = broken."""
    def __init__(self, c, answer=True):
        super().__init__(daemon=True)
        self.c, self.answer, self.run_, self.in_, self.seq, self.log = c, answer, True, False, -1, []

    def run(self):
        while self.run_:
            s = self.c.state()
            if s["on"] and s["seq"] != self.seq:
                self.seq = s["seq"]
                if not self.in_:
                    time.sleep(0.3)
                self.in_ = True
                self.log.append((time.time(), "in", s["text"]))
                if self.answer:
                    self.c.covered(self.seq)
            elif not s["on"] and self.in_:
                self.in_ = False
                self.log.append((time.time(), "out", ""))
            time.sleep(0.05)


def cover(answer=True, page=True):
    o, notes = Obs(), []
    c = obsbar.StreamCover(lambda: o, notes.append)
    c.clean(); c._tick()
    p = Page(c, answer)
    if page:
        p.start(); time.sleep(0.1)
    return o, c, p, notes


o, c, p, notes = cover()
check("OB1 source made ahead of time: above the capture, below the overlays",
      o.order() == ["IRacing_Capture", obsbar.BAR, "Logo", "Tower"] and bar_on(o), o.order())
t = o.sc["iRacing"][1]["sceneItemTransform"]
check("OB2 over the whole capture", t["boundsWidth"] == 1920 and t["boundsType"] == T["boundsType"], t)
n = len([1 for r, _ in o.log if r in ("SetSceneItemTransform", "SetSceneItemIndex", "CreateInput")])
c._tick()
check("OB3 nothing changed again when all is right",
      len([1 for r, _ in o.log if r in ("SetSceneItemTransform", "SetSceneItemIndex", "CreateInput")]) == n)
t0 = time.time(); ok = c.freeze("/45 BLUE FLAG")
check("OB4 covered only after the page said so", ok and p.in_ and time.time() - t0 > 0.25)
print(f"   bar in: {time.time() - t0:.2f} s")
check("OB5 private line: not readable on the stream", c.state()["text"] == "", c.state())
check("OB6 no still, no screenshot", not o.shown() and not any(r == "SaveSourceScreenshot" for r, _ in o.log))
c.thaw(); time.sleep(0.2)
check("OB7 neutral bar goes at once", not p.in_)
obsbar.HOLD_S = 1.0
c.freeze("/all ONE LAP TO GREEN"); c.thaw(); time.sleep(0.4)
check("OB8 message to all: text, stays to be read", p.in_ and c.state()["text"] == "ONE LAP TO GREEN")
t0 = time.time(); c.freeze("!yellow")
check("OB9 bar still in: next line at once, text stays", time.time() - t0 < 0.3
      and c.state()["text"] == "ONE LAP TO GREEN", (time.time() - t0, c.state()))
c.thaw(); time.sleep(1.2)
check("OB10 ... then gone", not p.in_)
c.show_text = False; c.freeze("/all X")
check("OB11 RC banner on: bar neutral", c.state()["text"] == ""); c.thaw(); c.show_text = True
o.cur = "Moderator"
check("OB12 iRacing not on air: nothing", not c.freeze("/all X") and not bar_on(o, "Moderator"))
o.cur = "Fenster"; c._tick()
check("OB13 other scene: same source reused", bar_on(o, "Fenster"), o.order("Fenster"))
p.run_ = False

o, c, p, notes = cover(answer=False)
t0 = time.time(); ok = c.freeze("/all X")
check("OB14 page does not answer: still instead", ok and o.shown() and not c.state()["on"]
      and time.time() - t0 < 2 and any("still" in n for n in notes), notes)
c.thaw(); p.run_ = False
check("OB15 still away again", not o.shown())
o, c, p, notes = cover(page=False)
t0 = time.time(); ok = c.freeze("/all X")
check("OB16 page not running: still, without waiting", ok and o.shown() and time.time() - t0 < 0.5)
c.thaw()
o, c, p, notes = cover(); o.sc["iRacing"] = [i for i in o.sc["iRacing"] if i["sourceName"] != obsbar.BAR]
c.freeze("/all X")
check("OB17 bar deleted in OBS: made again, this once the still", bar_on(o) and o.shown())
c.thaw(); p.run_ = False
o.sc["iRacing"][0]["sceneItemTransform"].update(boundsType="OBS_BOUNDS_NONE", scaleX=.5, scaleY=.5, sourceWidth=3840.)
c._tick(); t = o.sc["iRacing"][[*o.order()].index(obsbar.BAR)]["sceneItemTransform"]
check("OB18 4K capture scaled by hand: bar has the same size", t["scaleX"] == 1.0 and t["scaleY"] == 1.0, t)
c.mode, c.enabled = "off", False
check("OB19 off", not c.freeze("/all X"))
check("OB20 old switch off stays off, else bar", [obsbar.clean_mode(x) for x in
      ({}, {"obs_freeze": False}, {"obs_freeze": True}, {"stream_cover": "still"}, {"stream_cover": "x"})]
      == ["bar", "off", "bar", "still", "bar"])
D = obsbar.DEFAULT_BOX
check("OB21 place checked", [obsbar.clean_box(x) for x in (None, "x", [1, 2, 3], [120, 0, 5, 5], [50, 0, 80, 10])]
      == [D, D, D, D, [50, 0, 50, 10]])
c.test(0.0); check("OB22 test ends by itself", c._bar_on and not c.state()["on"])

# the whole way with the real chat sender
o, c0, p0, notes = cover(page=False); trace = []


class IR:
    is_connected, state = True, 0x8
    def __getitem__(self, k): return self.state
    def cam_set_state(self, v):
        self.state = v; trace.append(("ui", not v & 8, pg.in_))
    def chat_command(self, n): trace.append(("chat", not self.state & 8, pg.in_))


s = irs.IRacingSource(); s._ir = IR(); done = []; fz = s.obs_freeze
fz.obs_factory = lambda: o; fz.clean(); fz._tick()
pg = Page(fz); pg.start(); time.sleep(0.1)
s._chat.keys_factory = lambda: types.SimpleNamespace(find_window=lambda: 1,
    post_char=lambda h, c: time.sleep(0.002), post_enter=lambda h: None)
s._chat.done = lambda *a: done.append(a)
for x in ("/all one", "/7 blue", "/all two"):
    s._chat.send(x, "post", 0, 0.05)
end = time.time() + 20
while time.time() < end and (len(done) < 3 or s._chat._ui_shown):
    time.sleep(0.01)
check("OB23 interface only ever visible behind the bar", all(x[2] for x in trace)
      and trace[0] == ("ui", True, True) and trace[-1] == ("ui", False, True), trace)
check("OB24 three lines in one go", len(done) == 3 and all(d[1] for d in done)
      and [x[:2] for x in trace].count(("ui", True)) == 1, (done, trace))
time.sleep(1.4)
check("OB25 bar gone at the end, no still used", not pg.in_ and not o.shown())
pg.run_ = False

print(f"{OK} passed, {BAD} failed")
sys.exit(1 if BAD else 0)
