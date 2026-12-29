"""A caution iRacing does not give (0.1.51): python3 test_caution_call.py
Road America 2026-12-29 re-played with a fake clock: green 203 s, crash 223 s,
the leader begins lap 2 at 332 s."""
import pathlib, sys, types
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from backend import chat, steward
from backend.sources import iracing_source as irs

OK = BAD = 0


def check(name, cond, info=""):
    global OK, BAD
    if cond:
        OK += 1
    else:
        BAD += 1
        print("FAIL", name, str(info)[:900])


class Race:
    """accept(t, method, n) -> does iRacing give the caution for this try?"""
    def __init__(self, accept=lambda t, m, n: False, t0=223.0, line=332.0,
                 macro=0, types_ok=True, end=9e9):
        self.t, self.line, self.accept = t0, line, accept
        self.types_ok, self.end = types_ok, end
        self.sent, self.notes, self.status, self.busy = [], [], [], []
        self.ir = types.SimpleNamespace(is_connected=True)
        self.v = {"SessionFlags": 0, "SessionState": 4,
                  "CarIdxLap": [1, 1, 9], "CarIdxTrackSurface": [3, 3, 3],
                  "DriverInfo": {"Drivers": [{"CarIdx": 2, "CarIsPaceCar": 1}]}}
        irs.time = types.SimpleNamespace(monotonic=lambda: self.t, sleep=lambda s: None)
        s = self.s = irs.IRacingSource()
        s._ir, s._session_type, s.yellow_macro = self.ir, "RACE", macro
        s._g = lambda k, d=None: self.v.get(k, d)
        s._driver_info = lambda: self.v["DriverInfo"]
        s._chat = types.SimpleNamespace(send=self.send)

    def send(self, text, method="post", delay=6, open_wait=0.25):
        self.sent.append((round(self.t), text, method))
        if not self.types_ok:
            return self.s._chat_done(text, False, "iRacing window not found")
        if self.accept(self.t, method, len(self.sent)):
            self.v["SessionFlags"] = 0x4000
        self.s._chat_done(text, True, "posted")

    def call(self):
        self.s.send_chat("!yellow", "post", 6, ("yellow", -1))
        return self

    def run(self, until):
        while self.t < until:
            self.t = round(self.t + 0.1, 1)
            self.v["CarIdxLap"][0] = 2 if self.t >= self.line else 1
            if self.t >= self.end:
                self.v["SessionState"] = 5
            self.s._check_yellow(); self.s._check_chat()
            self.notes += self.s.drain_command_log()
            st = self.s.yellow_status()
            if not self.status or self.status[-1][1] != (st and st["state"]):
                self.status.append((round(self.t), st and st["state"]))
            self.busy.append(self.s._chat_busy())
        return self


r = Race(accept=lambda t, m, n: t >= 332).call().run(420)
check("CC1 refused in lap 1, taken in lap 2 -> caution right after the line",
      r.v["SessionFlags"] and 332 <= r.sent[-1][0] <= 340, r.sent)
check("CC2 log says so and nothing waits any more",
      any("going on every" in n for n in r.notes) and "confirmed" in r.notes[-1]
      and not r.s._chat_later and not r.s._chat_checks and r.s._yellow is None, r.notes)
check("CC3 red band after the 2nd failed try, gone with the caution",
      [x[1] for x in r.status] == [None, "trying", None] and r.status[1][0] <= 240, r.status)
check("CC4 between the late tries messages get through", not all(r.busy[800:1050]))

r = Race().call().run(700)
lap2 = [x for x in r.sent if x[0] >= 332]
check("CC5 never taken: 3 tries in lap 2, then it gives up", len(lap2) == 3, r.sent)
check("CC6 band 'failed' for 120 s, then gone",
      [x[1] for x in r.status] == [None, "trying", "failed", None]
      and 115 <= r.status[3][0] - r.status[2][0] <= 125, r.status)
check("CC7 engine is told once", r.s.take_yellow_failed() and not r.s.take_yellow_failed())

r = Race(line=9e9).call().run(900)
check("CC8 leader never gets round: stops after 5 min",
      r.sent[-1][0] - 223 <= 320 and r.notes[-1].startswith("NO caution after"), r.sent[-1])
r = Race(t0=1000, line=332)
r.v["CarIdxLap"][0] = 2
r.call().run(1300)
check("CC9 called later in the race: 5 tries as before", len(r.sent) == 5, r.sent)
r = Race(end=250).call().run(400)
check("CC10 race over: no further !yellow", r.sent[-1][0] <= 250 and r.s._yellow is None, r.sent)
r = Race().call().run(260)
n = len(r.sent); r.s.stop_yellow(); r.run(500)
check("CC11 STOP TRYING", len(r.sent) == n and r.s.yellow_status() is None)

r = Race(macro=7, accept=lambda t, m, n: m == "macro:7" and t > 300).call().run(420)
check("CC12 macro and typing take turns, first the macro",
      [x[2] for x in r.sent[:4]] == ["macro:7", "post", "macro:7", "post"]
      and r.v["SessionFlags"], r.sent)
r = Race(types_ok=False).call().run(300)
check("CC13 not even typed: tried again + band", len(r.sent) >= 4
      and any(x[1] == "trying" for x in r.status), (r.sent, r.status))
r = Race().call().run(300)
r.s.send_chat("!yellow", "post", 6, ("yellow", -1))
check("CC14 a new call replaces the waiting one",
      not [c for c in r.s._chat_later if c["kind"] == "yellow"], r.s._chat_later)

calls = []
cs = chat.ChatSender(lambda: calls.append("open"), lambda *a: None, run_macro=calls.append)
check("CC15 macro = one SDK call, no chat opened, no key",
      cs._type("!yellow", "macro:7", 0)[0] and calls == [7], calls)
check("CC16 macro number 1-15, else off",
      [chat.macro_no({"yellow_macro": x}) for x in (0, 1, 15, 16, "x", None, "3")]
      == [0, 1, 15, 0, 0, 0, 3])


class Refuse:
    def PostMessageW(self, *a):
        return 0


k = chat.WinKeys.__new__(chat.WinKeys)
k.u, k.find_window = Refuse(), lambda: 5
cs = chat.ChatSender(lambda: None, lambda *a: None, keys_factory=lambda: k)
ok, info = cs._type("!y", "post", 0, 0)
check("CC17 Windows refuses the key -> NOT sent (was: 'sent')", not ok and "refused" in info, info)

a = steward.AutoSteward()
a._fcy_block_until = 403.0
a.caution_failed(303.0)
check("CC18 no caution came: cooldown gone", a._fcy_block_until == 303.0)
a._fcy_block_until = 100.0
a.caution_failed(303.0)
check("CC19 ... and never longer than before", a._fcy_block_until == 100.0)

print(f"{OK} passed, {BAD} failed")
sys.exit(1 if BAD else 0)
