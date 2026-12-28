"""Admin check (0.1.49): python3 test_admincheck.py - no iRacing needed."""
import sys, types, tempfile, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from backend.admincheck import AdminTest, AdminWatch
from backend.sources import iracing_source as irs

OK = BAD = 0


def check(name, cond, info=""):
    global OK, BAD
    if cond:
        OK += 1
    else:
        BAD += 1
        print("FAIL", name, str(info)[:500])


def w(me=0):
    a = AdminWatch()
    a.session("1-2")
    a.points(0, 1, 4, 900, me, {0: 0, 1: 0, 2: 4, 3: 0, 4: 0, 5: 0})
    return a


base = {0: 0, 1: 0, 2: 4, 3: 0, 4: 0, 5: 0}
check("AW1 first look proves nothing", w().state == "unknown")
check("AW2 another car's count goes up = admin",
      w().points(2, 1, 4, 900, 0, {**base, 1: 2}) == [1])
check("AW3 only my own car: no proof",
      w().points(2, 1, 4, 900, 0, {**base, 0: 4}) == [])
check("AW4 all at once (session-end tally): no proof",
      w().points(2, 1, 4, 900, 0, {i: v + 2 for i, v in base.items()}) == [])
check("AW5 after the flag / last seconds: no proof",
      w().points(2, 1, 5, 900, 0, {**base, 1: 2}) == []
      and w().points(2, 1, 4, 3, 0, {**base, 1: 2}) == [])
check("AW6 next session: its first read is a baseline",
      w().points(2, 2, 4, 900, 0, {**base, 1: 2}) == [])
check("AW7 spectator values -1 -> 0: no proof",
      (lambda a: (a.points(0, 1, 4, 900, 0, {1: -1}),
                  a.points(2, 1, 4, 900, 0, {1: 0}))[1])(AdminWatch()) == [])
a = w()
for t in (10, 100, 200):
    a.seen(t, "contact", 1, 0); a.seen(t + 1, "contact", 2, 0)
    a.tick(t + 60)
check("AW8 three contacts without points = doubt", a.state == "doubt", a.why)
check("AW9 a proof beats the doubt", a.confirm("x") and a.state == "yes" and not a.doubt("y"))
a.session("0-0"); s1 = a.state; a.session("1-9")
check("AW10 loading keeps it, another session forgets it", s1 == "yes" and a.state == "unknown")
a = w()
a.seen(10, "contact", 1, 0); a.points(12, 1, 4, 900, 0, {**base, 1: 4}); a.tick(99)
check("AW11 points followed: nothing missed", a._missed == 0)


class Sim:
    """iRacing: which !black / !clear lines land, and how late."""
    def __init__(self, gives, clears, delay=1.0):
        self.gives, self.clears, self.delay = list(gives), list(clears), delay
        self.flag, self.todo, self.sent, self.notes, self.t = False, [], [], [], 0.0
        self.test = AdminTest("14", 3, 0.0, self.send, lambda: self.flag, self.notes.append)

    def send(self, text, slow):
        self.sent.append(text)
        lands = (self.gives if "black" in text else self.clears)
        v = lands.pop(0) if lands else False
        self.todo.append((self.t + 1, "typed", text, True))
        if v is not False:
            self.todo.append((self.t + 1 + (v if v is not True else self.delay),
                              "flag", None, "black" in text))

    def run(self, secs=300):
        while self.t < secs and not self.test.done:
            self.t += 0.1
            for x in [x for x in self.todo if x[0] <= self.t]:
                self.todo.remove(x)
                if x[1] == "typed":
                    self.test.typed(x[2], True, "posted")
                else:
                    self.flag = x[3]
            self.test.tick(self.t)
        return self


s = Sim([True], [True]).run()
check("AT1 flag comes, is cleared", s.test.result is True and not s.flag
      and s.sent == ["!black #14 D", "!clear #14"], s.sent)
s = Sim([True], [False, False, True]).run()
check("AT3 lost !clear is repeated until the flag is gone", not s.flag and s.sent.count("!clear #14") == 3)
s = Sim([True], []).run()
check("AT4 never cleared: says so loudly", s.flag and s.test.done and "STILL HAS" in s.notes[-1], s.notes)
s = Sim([], []).run()
check("AT5 refused in practice (the normal case): one line, then it asks",
      s.test.result is None and s.test.asking and s.sent == ["!black #14 D"], (s.sent, s.notes))
s = Sim([40], [True]).run()
check("AT6 flag comes after all: passed, cleared, no question", s.test.result is True
      and not s.flag and not s.test.asking, s.notes)


# -- the real source ---------------------------------------------------------
class IR(dict):
    is_connected = True
    def freeze_var_buffer_latest(self): pass
    unfreeze_var_buffer_latest = freeze_var_buffer_latest


def make(kind="Practice", state=4, me=0):
    n = 5
    ir = IR({"WeekendInfo": {"TrackName": "nope", "TrackLength": "4.00 km",
                             "SessionID": 111, "SubSessionID": 222},
             "DriverInfo": {"DriverCarIdx": me, "Drivers": [
                 {"CarIdx": i, "CarNumber": str(10 + i), "UserName": f"D{i}",
                  "TeamIncidentCount": 0, "CurDriverIncidentCount": 0,
                  "CarClassColor": 0} for i in range(n)]},
             "SessionInfo": {"Sessions": [{"SessionType": kind, "ResultsPositions": []}]},
             "SessionNum": 0, "SessionTime": 100.0, "SessionState": state,
             "SessionTimeRemain": 900.0,
             "CarIdxLapDistPct": [.1, .3, .5, .7, .9], "CarIdxLap": [3] * n,
             "CarIdxLapCompleted": [2] * n, "CarIdxTrackSurface": [3, 3, 3, 3, -1],
             "CarIdxOnPitRoad": [False] * n, "CarIdxSessionFlags": [0] * n,
             "CarIdxPaceFlags": [0] * n, "IsReplayPlaying": False, "ReplayFrameNumEnd": 0})
    src = irs.IRacingSource()
    src.di_dump_dir = tempfile.mkdtemp()
    src._ir = ir
    lines = []
    src._chat.send = lambda text, *a, **k: lines.append(text)
    clock = [1000.0]
    return src, ir, lines, clock


real = irs.time
clock_ref = [1000.0]
irs.time = types.SimpleNamespace(monotonic=lambda: clock_ref[0], time=real.time,
                                 sleep=real.sleep, strftime=real.strftime)


def poll(src, dt=0.5):
    clock_ref[0] += dt
    src._ir["SessionTime"] += dt
    return src.poll()


src, ir, lines, _ = make("Race")
check("SR1 a frame is read", poll(src) is not None)
poll(src, 3)
check("SR2 unknown at first, race known", src.admin_status() == {"state": "unknown", "why": "", "race": True}, src.admin_status())
ir["DriverInfo"]["Drivers"][0]["TeamIncidentCount"] = 2; poll(src, 3)
check("SR3 my own points prove nothing", src.admin_status()["state"] == "unknown")
ir["DriverInfo"]["Drivers"][2]["TeamIncidentCount"] = 2; poll(src, 3)
log = " | ".join(src.drain_command_log())
check("SR4 #12 gets points: confirmed, logged", src.admin_status()["state"] == "yes" and "ADMIN confirmed" in log, log)
check("SR5 no test in a race", "only in practice" in src.start_admin_test(1) and not lines)
src, ir, lines, _ = make("Lone Qualify"); poll(src)
check("SR6 no test in qualifying", "only in practice" in src.start_admin_test(1) and not lines)
src, ir, lines, _ = make(); poll(src)
check("SR7 a car not in the world is refused", "select one" in src.start_admin_test(4) and not lines)
ir["CarIdxSessionFlags"][1] = 0x10000
check("SR8 a car with a black flag is refused", "already has" in src.start_admin_test(1) and not lines)
ir["CarIdxSessionFlags"][1] = 0
check("SR9 no car selected = my own", "#10 started" in src.start_admin_test(None) and lines == ["!black #10 D"], lines)
check("SR10 testing shown, messages held, second test refused",
      src.admin_status()["state"] == "testing" and src._chat_busy()
      and "already running" in src.start_admin_test(1))
check("SR11 a penalty for this car waits", "running" in src.send_chat("!black #10 D", verify=("black", 0)) and len(lines) == 1)
src._chat_done("!black #10 D", True, "posted"); ir["CarIdxSessionFlags"][0] = 0x10000; poll(src)
check("SR12 flag seen: admin, cleared at once", src.admin_status()["state"] == "yes" and lines[-1] == "!clear #10", lines)
src._chat_done("!clear #10", True, "posted"); ir["CarIdxSessionFlags"][0] = 0; poll(src)
check("SR13 chat free again", not src._chat_busy())
src.send_chat("!black #10 D", verify=("black", 0)); ir["CarIdxSessionFlags"][0] = 0x10000
n = len(lines); poll(src, 3); poll(src, 3)
check("SR14 a REAL penalty afterwards is not cleared", "!clear #10" not in lines[n:], lines)
def refused():
    src, ir, lines, _ = make(); poll(src); src.start_admin_test(1)
    src._chat_done("!black #11 D", True, "posted"); poll(src); poll(src, 9)
    return src, ir, lines


src, ir, lines = refused()
check("SR15 refused: asks, no false alarm, chat free",
      src.admin_status()["state"] == "ask" and src.admin.state == "unknown"
      and not src._chat_busy() and lines == ["!black #11 D"], (src.admin_status(), lines))
for _ in range(12):
    poll(src, 10)
check("SR15b the question stays until answered", src.admin_status()["state"] == "ask")
src.answer_admin_test(True)
check("SR15c answered yes = admin, by hand", src.admin_status()["state"] == "yes" and "by hand" in src.admin.why)
check("SR15d no second answer", "no question" in src.answer_admin_test(False) and src.admin.state == "yes")
check("SR15e a hand answer can still be doubted, a proof not",
      src.admin.doubt("x") and src.admin.confirm("p") and not src.admin.doubt("y"))
src, ir, lines = refused(); src.answer_admin_test(False); poll(src)
check("SR15f answered no = doubt", src.admin_status()["state"] == "doubt")
src, ir, lines = refused(); ir["WeekendInfo"]["SubSessionID"] = 333; poll(src)
check("SR15g another session: question gone", src.admin_status()["state"] == "unknown")
src, ir, lines, _ = make(); poll(src); src.start_admin_test(1)
src._chat_done("!black #11 D", False, "iRacing window not found"); poll(src); poll(src)
check("SR15h line not typed: doubt with the reason", src.admin_status()["state"] == "doubt"
      and "FAILED" in " ".join(src.drain_command_log()))
src, ir, lines = refused()
ir["SessionInfo"]["Sessions"][0]["SessionType"] = "Race"; poll(src)
ir["CarIdxSessionFlags"][1] = 0x10000; n = len(lines); poll(src); poll(src)
check("SR16 race began: black flags are left alone", len(lines) == n, lines)
src, ir, lines, _ = make(); ir["IsReplayPlaying"], ir["ReplayFrameNumEnd"] = True, 900; poll(src)
check("SR17 not from a replay", "LIVE" in src.start_admin_test(1) and not lines)
irs.time = real
print(f"\n{OK} passed, {BAD} failed")
sys.exit(1 if BAD else 0)
