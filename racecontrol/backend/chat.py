"""Steward commands into the iRacing chat (step 2 of iCASControl).

iRacing has NO SDK call for admin actions.  They are chat commands, typed in
the sim's text chat by an ADMIN of the session (official syntax:
support.iracing.com/support/solutions/articles/31000133518):

    !black <driver> [time | laps | D]   black flag; default stop-and-go,
                                        a time = hold seconds, D = drive-through
    !dq / !eol / !waveby / !clear <driver> [message]
    !clearall   !yellow [message]   !pacelaps <+n|-n|n>   !pitopen  !pitclose
    /all <message>   text to everybody     /rc <message>   text to the admins

A driver is "#<car number>".  The SDK can only OPEN the chat
(BroadcastMsg chat_command begin_chat); the text itself is put into the sim
window as Windows key messages:

    method "post"   (default) WM_CHAR per character + Enter, posted to the
                    window - works in the background, no focus change
    method "focus"  brings iRacing to the front for a moment and types with
                    SendInput (KEYEVENTF_UNICODE), then gives the focus back

Neither could be tried on this (Linux) machine - the dashboard reports per
command whether iRacing really did it (flag bits, see IRacingSource).

Config: racecontrol/data/chat_config.json (gitignored, updater-protected):
    {"enabled": false, "method": "post", "char_delay_ms": 6,
     "stream_cover": "bar",    # what the stream sees while iCAS types:
                               # bar (obsbar) | still (obsfreeze) | off
     "cover_box": [34.5, 0, 31, 9],   # the bar: x, y, w, h in percent
     "yellow_macro": 0,        # 1-15: iRacing chat macro holding "!yellow"
     "commands": {"notify": "/all #{num} {msg}", ...}}   # template overrides
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

# Templates.  {num} car number, {msg} optional message, {sec} seconds,
# {n} a count.  None = iRacing has no such command (logged only).
COMMANDS: dict[str, Optional[str]] = {
    # race control
    "pace_deploy": "!yellow {msg}",
    "pace_end": "!pacelaps 1",          # caution goes green after 1 more lap
    "pace_laps": "!pacelaps {n}",
    "pit_open": "!pitopen",
    "pit_close": "!pitclose",
    "clear_all": "!clearall",
    "red_flag": None,                   # iRacing has no red flag
    "green_flag": None,
    "wave_lapped": None,                # only per car (!waveby)
    # per car
    "drive_through": "!black #{num} D",
    "stop_go": "!black #{num} {sec}",   # {sec} empty = plain stop-and-go
    "dsq": "!dq #{num} {msg}",
    "eol": "!eol #{num} {msg}",
    "wave_around": "!waveby #{num} {msg}",
    "clear_penalties": "!clear #{num} {msg}",
    "add_admin": "!admin #{num}",
    "remove_admin": "!nadmin #{num}",
    "chat_on": "!chat #{num}",
    "chat_off": "!nchat #{num}",
    # no car = every driver (admins keep their chat)
    "chat_on_all": "!chat",
    "chat_off_all": "!nchat",
    "remove": "!remove #{num} {msg}",
    # !black takes no message: the reason follows as a second line
    "penalty_reason": "/all #{num} {driver}: {msg}",
    # messages (iRacing documents no private message; /all reaches everybody)
    # private: "/<car number> text" reaches only that driver
    # (support.iracing.com 31000170165)
    "notify": "/{num} {msg}",
    "warning": "/all #{num} {driver}: WARNING{msg_dash}",
    "message_all": "/all {msg}",
    "message_rc": "/rc {msg}",
    "test": "/rc iCASControl chat test",
    # 0.1.42: /rc is seen by the ADMINS only - this line reaches the drivers,
    # so the test shows whether the drivers get the chat (Misano 24.11.: the
    # /rc test arrived, Thomas Kuebler saw none of the race messages)
    "test_all": "/all RACE CONTROL TEST - PLEASE IGNORE",
}

MAX_LEN = 200

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_PATH = DATA_DIR / "chat_config.json"
DEFAULT_CONFIG = {"enabled": False, "method": "post", "char_delay_ms": 6,
                  "yellow_macro": 0, "commands": {}}


def macro_no(cfg: dict) -> int:
    """yellow_macro as 1-15, anything else = 0 (off)."""
    try:
        n = int(cfg.get("yellow_macro") or 0)
    except (TypeError, ValueError):
        return 0
    return n if 1 <= n <= 15 else 0


def _clean(text) -> str:
    return " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())


def build(kind: str, overrides: Optional[dict] = None, **kw) -> Optional[str]:
    """Chat text for a steward action, or None when iRacing has none."""
    tpl = (overrides or {}).get(kind, COMMANDS.get(kind))
    if not tpl:
        return None
    msg = _clean(kw.get("msg", ""))
    sec = kw.get("sec")
    try:
        sec = int(round(float(sec))) if sec not in (None, "") else 0
    except (TypeError, ValueError):
        sec = 0
    vals = {
        "num": _clean(kw.get("num", "")).lstrip("#"),
        "msg": msg,
        "msg_dash": f" - {msg}" if msg else "",
        "sec": str(sec) if sec > 0 else "",
        "n": str(kw.get("n", "")),
        "driver": _clean(kw.get("driver", "")),
    }
    if "{num}" in tpl and not vals["num"]:
        return None
    try:
        text = tpl.format(**vals)
    except (KeyError, IndexError, ValueError):
        return None
    return _clean(text)[:MAX_LEN] or None


def load_config(path: Optional[Path] = None) -> dict:
    path = path or CONFIG_PATH
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except Exception as exc:
        print(f"[chat] {path.name} unreadable: {exc}", file=sys.stderr)
    return cfg


def save_config(cfg: dict, path: Optional[Path] = None) -> None:
    path = path or CONFIG_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        print(f"[chat] could not save {path.name}: {exc}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Typing into the sim window (Windows only)
# ---------------------------------------------------------------------------

def admin_rights_problem(keys=None) -> str:
    """0.1.40: Windows silently drops the keys we post into a program that
    runs with HIGHER rights - iRacing "run as administrator" while iCAS is
    not = nothing ever arrives, no error anywhere (Andreas, 2026-11-17).
    Returns a German / English hint or "" (fine, unknown, not Windows)."""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes as w
        sh, u = ctypes.windll.shell32, ctypes.windll.user32
        k32, adv = ctypes.windll.kernel32, ctypes.windll.advapi32
        if sh.IsUserAnAdmin():
            return ""                               # we can reach anything
        hwnd = (keys.find_window() if keys else
                u.FindWindowW(SIM_WINDOW_CLASS, None))
        if not hwnd:
            return ""
        pid = w.DWORD()
        u.GetWindowThreadProcessId(w.HWND(hwnd), ctypes.byref(pid))
        k32.OpenProcess.restype = w.HANDLE
        h = k32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            tok = w.HANDLE()
            if not adv.OpenProcessToken(h, 0x0008, ctypes.byref(tok)):
                elevated = True                     # refused = higher rights
            else:
                val, ret = w.DWORD(), w.DWORD()
                ok = adv.GetTokenInformation(tok, 20, ctypes.byref(val), 4,
                                             ctypes.byref(ret))  # TokenElevation
                k32.CloseHandle(tok)
                elevated = bool(ok and val.value)
        finally:
            k32.CloseHandle(h)
        if elevated:
            return ("iRacing runs as ADMINISTRATOR, iCAS does not - Windows "
                    "blocks the chat, nothing arrives. Start the overlay "
                    "launcher as administrator too, or untick 'Run as "
                    "administrator' for iRacing.")
    except Exception:
        return ""
    return ""


WM_KEYDOWN, WM_KEYUP, WM_CHAR = 0x0100, 0x0101, 0x0102
VK_RETURN = 0x0D
SIM_WINDOW_CLASS = "SimWinClass"


class WinKeys:
    """The few user32 calls needed; replaceable by a fake in tests."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        u, w = self.u, wintypes
        # explicit types: without them ctypes passes a 32-bit int and the
        # key-up lParam 0xC01C0001 would not even convert
        u.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
        u.FindWindowW.restype = w.HWND
        u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.PostMessageW.restype = w.BOOL
        u.GetForegroundWindow.restype = w.HWND
        u.SetForegroundWindow.argtypes = [w.HWND]
        u.SetForegroundWindow.restype = w.BOOL
        u.SendInput.argtypes = [w.UINT, ctypes.c_void_p, ctypes.c_int]
        u.SendInput.restype = w.UINT

    def find_window(self) -> int:
        return self.u.FindWindowW(SIM_WINDOW_CLASS, None) or 0

    def post_char(self, hwnd: int, ch: str) -> None:
        if not self.u.PostMessageW(hwnd, WM_CHAR, ord(ch), 1):
            raise RuntimeError("Windows refused the key for the iRacing window")

    def post_enter(self, hwnd: int) -> None:
        if not self.u.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0x001C0001):
            raise RuntimeError("Windows refused Enter for the iRacing window")
        self.u.PostMessageW(hwnd, WM_KEYUP, VK_RETURN, 0xC01C0001)

    def foreground(self) -> int:
        return self.u.GetForegroundWindow() or 0

    def set_foreground(self, hwnd: int) -> bool:
        return bool(self.u.SetForegroundWindow(hwnd))

    def type_text(self, text: str, delay: float, still_ok=None) -> None:
        """SendInput: each character as a unicode key, then Enter.
        ``still_ok()`` False = another window came to the front: stop at once
        (no Enter - the half line stays in iRacing's chat box at worst)."""
        ct, wt = self.ct, self.wt

        class KEYBDINPUT(ct.Structure):
            _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD),
                        ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                        ("dwExtraInfo", ct.c_size_t)]

        class INPUT(ct.Structure):
            class _U(ct.Union):
                _fields_ = [("ki", KEYBDINPUT), ("pad", ct.c_byte * 32)]
            _anonymous_ = ("u",)
            _fields_ = [("type", wt.DWORD), ("u", _U)]

        def send(vk, scan, flags):
            inp = INPUT(type=1)
            inp.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
            self.u.SendInput(1, ct.byref(inp), ct.sizeof(INPUT))

        KEYUP, UNICODE = 0x0002, 0x0004
        for ch in text:
            if still_ok is not None and not still_ok():
                raise RuntimeError("another window came to the front - stopped typing")
            send(0, ord(ch), UNICODE)
            send(0, ord(ch), UNICODE | KEYUP)
            time.sleep(delay)
        if still_ok is not None and not still_ok():
            raise RuntimeError("another window came to the front - no Enter")
        send(VK_RETURN, 0, 0)
        send(VK_RETURN, 0, KEYUP)


    def ctrl_page(self, up: bool) -> None:
        """Ctrl + PageUp / PageDown as SCAN codes (games read those)."""
        ct, wt = self.ct, self.wt

        class KEYBDINPUT(ct.Structure):
            _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD),
                        ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                        ("dwExtraInfo", ct.c_size_t)]

        class INPUT(ct.Structure):
            class _U(ct.Union):
                _fields_ = [("ki", KEYBDINPUT), ("pad", ct.c_byte * 32)]
            _anonymous_ = ("u",)
            _fields_ = [("type", wt.DWORD), ("u", _U)]

        def send(scan, flags):
            inp = INPUT(type=1)
            inp.ki = KEYBDINPUT(0, scan, 0x0008 | flags, 0, 0)
            self.u.SendInput(1, ct.byref(inp), ct.sizeof(INPUT))

        page = 0x49 if up else 0x51
        send(0x1D, 0)
        try:
            time.sleep(0.02)
            send(page, 0x0001)                  # extended key
            time.sleep(0.03)
            send(page, 0x0001 | 0x0002)
        finally:
            send(0x1D, 0x0002)                  # Ctrl never stays down


CMD_GAP_S = 3.0     # no other chat line this long before / after a ! command
UI_SETTLE_S = 0.3   # iRacing's interface was just shown: wait before typing
UI_LINGER_S = 0.5   # ... and stays this long after the last Enter
UI_MAX_S = 3.0      # many messages in a row: hidden again after this ...
UI_REST_S = 2.0     # ... for this long (the stream picture stands still)
HOLD_MAX_S = 30.0   # a message held back longer than this is dropped


class ChatSender:
    """One chat line at a time, in a background thread (typing takes ~1 s).

    ``open_chat`` is the SDK call that opens the chat box;
    ``done(text, ok, info)`` is called after each line."""

    def __init__(self, open_chat: Callable[[], None],
                 done: Callable[[str, bool, str], None],
                 keys_factory: Callable[[], object] = WinKeys,
                 busy: Optional[Callable[[], bool]] = None,
                 run_macro: Optional[Callable[[int], None]] = None,
                 ui: Optional[object] = None) -> None:
        self.open_chat = open_chat
        # ui.hidden() / ui.show() / ui.hide(): with iRacing's interface hidden
        # (space bar, usual on a stream PC) NO chat line arrives (Thomas,
        # 2026-12-29) - it is shown for the typing and hidden again
        self.ui = ui
        self._ui_shown = False      # shown by us, has to be hidden again
        self._ui_t = 0.0
        self.run_macro = run_macro   # SDK call: iRacing sends its chat macro n
        # busy() = a ! command still waits for iRacing to show it: only
        # commands go out meanwhile, messages wait (and are dropped after
        # HOLD_MAX_S)
        self.busy = busy
        self.done = done
        self.keys_factory = keys_factory
        self._keys = None
        self._q: list[tuple] = []   # (text, method, delay, open_wait, queued at)
        self._cv = threading.Condition()
        self._last_t = 0.0          # monotonic: when the last line was sent
        self._last_cmd = False      # ... and whether it was a ! command
        self._thread: Optional[threading.Thread] = None

    def send(self, text: str, method: str = "post",
             char_delay_ms: float = 6, open_wait: float = 0.25) -> None:
        item = (text, method, max(0.0, char_delay_ms) / 1000.0,
                max(0.05, float(open_wait)), time.monotonic())
        with self._cv:
            if text.startswith("!"):
                # a command goes before the waiting messages (behind other
                # commands): blue-flag lines must not hold up a !yellow
                n = 0
                while n < len(self._q) and self._q[n][0].startswith("!"):
                    n += 1
                self._q.insert(n, item)
            else:
                self._q.append(item)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
            self._cv.notify()

    def _held(self) -> bool:
        try:
            return bool(self.busy and self.busy())
        except Exception:
            return False

    def _run(self) -> None:
        while True:
            dropped = []
            with self._cv:
                if not self._q:
                    self._cv.wait(timeout=30)
                    if not self._q:
                        return
                if self._q[0][0].startswith("!") or not self._held():
                    item = self._q.pop(0)
                else:
                    # 2026-10-29 Le Mans: 7 x !yellow typed during one blue-
                    # flag flood (a private line every 1-2 s), only the 7th
                    # landed - nothing else goes out while a command waits
                    now = time.monotonic()
                    dropped = [q for q in self._q if not q[0].startswith("!")
                               and now - q[4] > HOLD_MAX_S]
                    self._q = [q for q in self._q if q not in dropped]
                    item = None
            for q in dropped:
                try:
                    self.done(q[0], False, "held back while a ! command waited "
                              "for iRacing - too old, dropped")
                except Exception:
                    pass
            if item is None:
                self._ui_back()
                time.sleep(0.25)
                continue
            text, method, delay, wait = item[:4]
            # quiet chat around a ! command (2026-10-29: !yellow / !black often
            # got lost - nothing in the chat - while blue-flag lines went out
            # every 1-5 s; they worked after a few quiet seconds)
            cmd = text.startswith("!")
            gap = CMD_GAP_S if (cmd or self._last_cmd) else 0.0
            if self._ui_shown and not cmd \
                    and getattr(self.ui, "still_up", True) \
                    and time.monotonic() - self._ui_t > UI_MAX_S:
                self._ui_back()
                time.sleep(UI_REST_S)
            if self._last_t + gap - time.monotonic() > 1.0:
                self._ui_back()             # not visible during the pause
            pause = self._last_t + gap - time.monotonic()
            if pause > 0:
                time.sleep(pause)
            ok, info = self._with_ui(text, method, delay, wait)
            self._last_t, self._last_cmd = time.monotonic(), cmd
            with self._cv:
                more = bool(self._q)
            if not more:
                self._ui_back()
            try:
                self.done(text, ok, info)
            except Exception:
                pass

    def _with_ui(self, text: str, method: str, delay: float,
                 wait: float) -> tuple[bool, str]:
        """Type with iRacing's interface visible."""
        if self.ui is None:
            return self._type(text, method, delay, wait)
        try:
            if self.ui.hidden():
                self._ui_shown, self._ui_t = True, time.monotonic()
                if not self.ui.show(text):
                    return False, ("iRacing's interface is hidden and could not "
                                   "be shown - NOTHING typed (space bar in iRacing)")
                time.sleep(UI_SETTLE_S)
            elif self._ui_shown and hasattr(self.ui, "line"):
                self.ui.line(text)          # next line, still shown by us
        except Exception as exc:
            print(f"[chat] interface check: {exc}")
        ok, info = self._type(text, method, delay, wait)
        try:
            if ok and self.ui.hidden():
                return False, "iRacing's interface was hidden while typing"
        except Exception:
            pass
        return ok, info

    def _ui_back(self) -> None:
        if not self._ui_shown:
            return
        time.sleep(UI_LINGER_S)
        try:
            self.ui.hide()
        except Exception as exc:
            print(f"[chat] interface not hidden again: {exc}")
        self._ui_shown = False

    def _type(self, text: str, method: str, delay: float,
              wait: float = 0.25) -> tuple[bool, str]:
        if method.startswith("macro:"):
            # no typing at all: iRacing itself sends the stored line
            try:
                self.run_macro(int(method[6:]))
                return True, f"iRacing chat {method.replace(':', ' ')}"
            except Exception as exc:
                return False, f"chat macro failed: {exc}"
        try:
            if self._keys is None:
                self._keys = self.keys_factory()
            keys = self._keys
        except Exception as exc:
            return False, f"no Windows keyboard access ({exc})"
        try:
            hwnd = keys.find_window()
            if not hwnd:
                return False, "iRacing window not found"
            if method == "focus":
                prev = keys.foreground()
                keys.set_foreground(hwnd)
                time.sleep(0.15)
                # Windows often REFUSES to bring another program to the front
                # (2026-10-29: the blue-flag lines were typed into Thomas's
                # browser chat) - type only while iRacing really is in front
                if keys.foreground() != hwnd:
                    return False, ("iRacing could not be brought to the front - "
                                   "NOTHING typed (use method 'post')")
                self.open_chat()
                time.sleep(wait)
                if keys.foreground() != hwnd:
                    return False, "iRacing lost the focus - NOTHING typed"
                keys.type_text(text, delay, lambda: keys.foreground() == hwnd)
                time.sleep(0.1)
                if prev and prev != hwnd:
                    keys.set_foreground(prev)
                return True, "typed (focus)"
            self.open_chat()
            time.sleep(wait)
            for ch in text:
                keys.post_char(hwnd, ch)
                time.sleep(delay)
            time.sleep(0.05)
            keys.post_enter(hwnd)
            return True, "posted"
        except Exception as exc:
            return False, f"typing failed: {exc}"
