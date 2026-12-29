"""iRacing's interface is hidden (0.1.52): python3 test_hidden_ui.py
Paul Ricard test 2026-12-29: with the interface hidden no chat line arrived."""
import os, pathlib, sys, time, types
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from backend import chat
from backend.sources import iracing_source as irs

OK = BAD = 0


def check(name, cond, info=""):
    global OK, BAD
    if cond:
        OK += 1
    else:
        BAD += 1
        print("FAIL", name, str(info)[:900])


class IR:
    """iRacing as Thomas saw it: a hidden interface swallows the chat."""
    is_connected = True

    def __init__(self, state, stuck=False):
        self.state, self.stuck, self.writes, self.chat, self.buf = state, stuck, [], [], None

    def __getitem__(self, k):
        return self.state if k == "CamCameraState" else None

    def cam_set_state(self, v):
        self.writes.append(v)
        if not self.stuck:
            self.state = (self.state & 3) | (v & 0x1FC)

    def chat_command(self, n):
        self.buf = None if self.state & 8 else ""


def run(ir, lines, after_char=None):
    src = irs.IRacingSource()
    src._ir = ir
    done, seen = [], []

    class Keys:
        def find_window(self): return 1
        def post_char(self, h, c):
            seen.append(bool(ir.state & 8))
            if ir.buf is not None and not ir.state & 8:
                ir.buf += c
            if after_char:
                after_char(ir)
        def post_enter(self, h):
            if ir.buf:
                ir.chat.append(ir.buf)
            ir.buf = None
    s = src._chat
    s.keys_factory, s.done = Keys, lambda *a: done.append(a)
    for t in lines:
        s.send(t, "post", 0, 0.05)
    end = time.time() + 15
    while time.time() < end and (len(done) < len(lines) or s._ui_shown):
        time.sleep(0.02)
    return done, seen


ir = IR(0x8 | 0x10 | 0x2)
done, seen = run(ir, ["/all one", "/all two"])
check("UI1 both lines arrive", ir.chat == ["/all one", "/all two"], ir.chat)
check("UI2 reported as sent", all(d[1] for d in done), done)
check("UI3 hidden again, auto shot kept", ir.state == 0x1A, hex(ir.state))
check("UI4 shown once and hidden once for two lines", len(ir.writes) == 2, ir.writes)
check("UI5 only changeable bits, never the camera tool",
      all(not w & ~0x1FC and not w & 4 for w in ir.writes), ir.writes)
check("UI6 no lock file left", not os.path.exists(irs.UI_LOCK))
ir = IR(0x10)
run(ir, ["!yellow"])
check("UI7 visible interface: nothing touched", ir.chat == ["!yellow"] and not ir.writes, ir.writes)
ir = IR(0x8, stuck=True)
done, seen = run(ir, ["!yellow"])
check("UI8 cannot be shown: NOT sent, nothing typed",
      not done[0][1] and "hidden" in done[0][2] and not seen and not ir.chat, done)
ir = IR(0x8)
done, _ = run(ir, ["!yellow"], after_char=lambda i: setattr(i, "state", 8))
check("UI9 hidden in the middle of the line: NOT sent", not done[0][1], done)


class NoState(IR):
    def __getitem__(self, k):
        raise KeyError(k)


ir = NoState(0)
run(ir, ["/all x"])
check("UI10 state unreadable: types as before", ir.chat == ["/all x"] and not ir.writes, ir.chat)
ir = IR(0x8)
old = chat.ChatSender(lambda: ir.chat_command(1), lambda *a: None,
                      keys_factory=lambda: types.SimpleNamespace(
                          find_window=lambda: 1, post_char=lambda h, c: None,
                          post_enter=lambda h: None))
check("UI11 without the check the old version says 'posted' for a lost line",
      old._type("!yellow", "post", 0, 0)[0] and not ir.chat)

print(f"{OK} passed, {BAD} failed")
sys.exit(1 if BAD else 0)
