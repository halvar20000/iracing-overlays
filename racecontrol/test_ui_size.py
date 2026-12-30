"""iRacing's interface small / normal (0.1.56): python3 test_ui_size.py"""
import pathlib, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from backend import uisize
from backend.sources import iracing_source as irs

OK = BAD = 0


def check(name, cond, info=""):
    global OK, BAD
    if cond:
        OK += 1
    else:
        BAD += 1
        print("FAIL", name, str(info)[:600])


class Sim:
    """iRacing with 20 sizes; the keys only count while it is in front."""
    def __init__(self, size=11, front=7, allow=True, click_at=None, hidden=False, lose_at=None):
        self.size, self.front, self.allow, self.click_at = size, front, allow, click_at
        self.hid, self.lose_at, self.t, self.presses, self.log, self.notes = hidden, lose_at, 0.0, 0, [], []

    def find_window(self): return 42
    def foreground(self):
        if self.click_at is not None and self.t >= self.click_at:
            self.front, self.click_at = 42, None
        return self.front
    def set_foreground(self, h):
        if self.allow:
            self.front = h
        return self.allow
    def ctrl_page(self, up):
        assert self.front == 42 and not self.hid
        self.presses += 1
        self.size = max(0, min(19, self.size + (1 if up else -1)))
        if self.presses == self.lose_at:
            self.front = 7
    def hidden(self): return self.hid
    def _set(self, hide):
        self.hid = hide; self.log.append(hide); return True
    def sleep(self, s): self.t += s
    def go(self, size, steps={"small": 0, "normal": 8}):
        return uisize.change(size, steps, self, self, self.notes.append, self.sleep)


s = Sim()
check("US1 small = the smallest", s.go("small") and s.size == 0, s.size)
check("US2 normal = counted steps", s.go("normal") and s.size == 8, s.size)
check("US3 normal twice stays normal", s.go("normal") and s.size == 8, s.size)
s = Sim(size=19)
check("US4 from any size", s.go("small", {"small": 2, "normal": 8}) and s.size == 2, s.size)
s = Sim(allow=False, click_at=4.0)
check("US5 Windows refuses: waits for the click", s.go("small") and s.size == 0 and "CLICK" in s.notes[0], s.notes)
s = Sim(allow=False)
check("US6 no click: nothing pressed", not s.go("small") and s.presses == 0 and s.t < 12, (s.t, s.notes))
s = Sim(lose_at=5)
check("US7 other window in front: stops at once", not s.go("small") and s.presses == 5, s.notes)
s = Sim(hidden=True)
check("US8 hidden: shown, changed, hidden again", s.go("small") and s.log == [False, True] and s.hid)
s = Sim(hidden=True, lose_at=3)
check("US9 hidden again also when stopped", not s.go("small") and s.hid)
s = Sim()
check("US10 normal not counted: nothing", not s.go("normal", {}) and s.presses == 0 and "count" in s.notes[0])
check("US11 steps cleaned", uisize.clean_steps({"small": "3", "normal": 99}) == {"small": 3, "normal": 40}
      and uisize.clean_steps(None) == {"small": 0, "normal": None})

src = irs.IRacingSource()
check("US12 iRacing not running", "not running" in src.ui_size("small", {}))
sim = Sim(size=12)
src._ir, src._connected = object(), True
src._chat.keys_factory, src._chat.ui = lambda: sim, sim
uisize.GAP_S = 0.001
src._chat._ui_shown = True
check("US13 not while a chat line is typed", "typing" in src.ui_size("small", {}))
src._chat._ui_shown = False
src.ui_size("small", {"small": 0, "normal": 5})
check("US14 one at a time", "still working" in src.ui_size("small", {}))
end = time.time() + 5
while src._ui_sizing and time.time() < end:
    time.sleep(0.01)
check("US15 the whole way", sim.size == 0 and any("SMALL" in n for n in src._command_log), src._command_log)
print(f"{OK} passed, {BAD} failed")
sys.exit(1 if BAD else 0)
