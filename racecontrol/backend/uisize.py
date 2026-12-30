"""iRacing's interface small for the stream / normal again (0.1.56, Thomas).

The SDK has no call for the size.  iRacing's own keys do it: Ctrl + PageDown
smaller, Ctrl + PageUp bigger.  Nobody tells us the size it has now, so every
change first goes down to the smallest (more presses than there are steps) and
then up by a fixed number of steps: small = usually 0, normal = counted once
by hand (chat_config "ui_steps": {"small": 0, "normal": n}).

Keys only go to the window in front: iCAS brings iRacing there, and when
Windows refuses that (usual with the browser in front) it waits WAIT_S for the
human to click into iRacing.  Another window in front = it stops at once.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

DOWN_PRESSES = 40       # surely the smallest size
MAX_STEPS = 40
GAP_S = 0.05
WAIT_S = 10.0
SIZES = ("small", "normal")


def clean_steps(v) -> dict:
    """{"small": n, "normal": n or None (= not counted yet)}."""
    v = v if isinstance(v, dict) else {}

    def one(x, default):
        try:
            return max(0, min(MAX_STEPS, int(x)))
        except (TypeError, ValueError):
            return default
    return {"small": one(v.get("small"), 0), "normal": one(v.get("normal"), None)}


def change(size: str, steps: dict, keys, ui, note: Callable[[str], None],
           sleep: Callable[[float], None] = time.sleep) -> bool:
    """Blocking (a few seconds) - run it in a thread."""
    up: Optional[int] = clean_steps(steps).get(size)
    if up is None:
        note("Interface size: count the steps for 'normal' first (UI steps)")
        return False
    hwnd = keys.find_window()
    if not hwnd:
        note("Interface size: iRacing's window was not found")
        return False
    if keys.foreground() != hwnd:
        keys.set_foreground(hwnd)
        sleep(0.2)
    if keys.foreground() != hwnd:
        note(f"Interface size: now CLICK INTO IRACING (within {WAIT_S:.0f} s)")
        for _ in range(int(WAIT_S / 0.1)):
            sleep(0.1)
            if keys.foreground() == hwnd:
                sleep(0.4)              # mouse button up again
                break
        else:
            note("Interface size: iRacing was not in front - nothing changed")
            return False
    was_hidden = ui.hidden()
    if was_hidden and not ui._set(False):
        note("Interface size: iRacing did not show its interface - nothing changed")
        return False
    try:
        sleep(0.3)
        for bigger, n in ((False, DOWN_PRESSES), (True, up)):
            for _ in range(n):
                if keys.foreground() != hwnd:
                    note("Interface size: another window came to the front - "
                         "stopped half way, press the button again")
                    return False
                keys.ctrl_page(bigger)
                sleep(GAP_S)
    finally:
        if was_hidden:
            ui._set(True)
    note(f"iRacing's interface: {size.upper()} ({up} steps above the smallest)")
    return True
