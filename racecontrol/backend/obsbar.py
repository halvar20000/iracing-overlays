"""A bar over iRacing's interface while iCAS types (0.1.55, Thomas's idea).

Better than the still (obsfreeze): the race goes on.  Thomas has turned off
every part of iRacing's interface but the one at the top, made it small and
moved the chat next to it (2026-12-29) - ONE small bar covers both.

The bar is a page of iCAS itself (/cover), a browser source "iCAS Balken"
directly above the iRacing capture and below every overlay, always on and
empty until it is needed:

    freeze()  page: bar slides in -> tells iCAS "covered" -> only then the
              interface is shown.  No answer = the still, as before.
    thaw()    interface gone -> the bar slides out (a message to everybody
              stays HOLD_S so it can be read)

The page takes the bar away itself when iCAS does not answer any more.
chat_config: "stream_cover" bar | still | off, "cover_box" [x, y, w, h] in
percent of the iRacing picture.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from backend.obsfreeze import ObsFreeze, _default_obs

BAR = "iCAS Balken"
MODES = ("bar", "still", "off")
# Thomas's OBS picture 1920 x 1080: interface + chat = x 762-1250, y 0-90;
# the bar around it is centred (662-1258)
DEFAULT_BOX = [34.5, 0.0, 31.0, 9.0]
ACK_S = 1.2          # bar in (0.3 s) + poll; later = the still
PAINT_S = 0.08       # OBS paints what the page reported
ALIVE_S = 1.5        # the page asked within this time
HOLD_S = 4.0         # a message to everybody can be read
BAR_MAX_S = 20.0


def clean_mode(cfg: dict) -> str:
    m = cfg.get("stream_cover")
    if m in MODES:
        return m
    return "off" if cfg.get("obs_freeze") is False else "bar"   # 0.1.53


def clean_box(box) -> list[float]:
    try:
        x, y, w, h = (round(float(v), 1) for v in box)
    except (TypeError, ValueError):
        return list(DEFAULT_BOX)
    if not (0 <= x < 100 and 0 <= y < 100 and w >= 2 and h >= 2):
        return list(DEFAULT_BOX)
    return [x, y, min(w, 100 - x), min(h, 100 - y)]


def public_text(line: str) -> str:
    """Only what goes to EVERY driver may be read on the stream."""
    return line[5:].strip() if line.lower().startswith("/all ") else ""


class StreamCover(ObsFreeze):
    def __init__(self, obs_factory: Callable[[], object] = _default_obs,
                 note: Callable[[str], None] = lambda s: None) -> None:
        super().__init__(obs_factory, note)
        self.mode, self.box = "bar", list(DEFAULT_BOX)
        self.url = "http://localhost:8080/cover"
        self.show_text = True          # False: the RC banner (5019) shows it
        self.sub = ""                  # small line, e.g. the track
        self._seq, self._bar_on, self._text = 0, False, ""
        self._off_at: Optional[float] = None
        self._bar_t = 0.0
        self._read_until = 0.0         # a message on air stays readable
        self._url_set = ""
        self._poll_t = -1e9
        self._ack = threading.Event()

    # -- the page ------------------------------------------------------------

    def state(self) -> dict:
        """GET /cover/state."""
        now = time.monotonic()
        self._poll_t = now
        if self._bar_on and ((self._off_at and now >= self._off_at)
                             or now - self._bar_t > BAR_MAX_S):
            self._bar_on, self._off_at = False, None
        return {"on": self._bar_on, "seq": self._seq, "text": self._text,
                "sub": self.sub, "box": self.box}

    def covered(self, seq) -> None:
        if seq == self._seq:
            self._ack.set()

    def test(self, secs: float = 6.0) -> str:
        """Show the bar without typing (to check its place)."""
        self._raise_bar("TEST - THIS BAR COVERS IRACING'S INTERFACE")
        self._off_at = time.monotonic() + secs
        return "bar shown for a few seconds"

    def _raise_bar(self, text: str) -> None:
        self._ack.clear()
        self._bar_t = time.monotonic()
        if text:
            self._read_until = 0.0
        if text or not self._bar_on or self._bar_t >= self._read_until:
            self._text = text
        self._off_at = None
        self._seq += 1
        self._bar_on = True

    # -- OBS -----------------------------------------------------------------

    def prepare(self) -> Optional[bool]:
        """The bar's source in the scene on air.  None = iRacing not on air,
        False = just created (the page still has to load)."""
        scene = self._call("GetCurrentProgramScene")["currentProgramSceneName"]
        items = self._items(scene)
        cap = self._capture(items)
        if cap is None:
            return None
        settings = {"url": self.url, "width": 1920, "height": 1080,
                    "shutdown": False, "restart_when_active": False,
                    "reroute_audio": False}
        bar = next((i for i in items if i["sourceName"] == BAR), None)
        there = bool(bar and bar.get("sceneItemEnabled"))
        if bar is None:
            known = [i["inputName"] for i in self._call("GetInputList").get("inputs", [])]
            if BAR in known:
                iid = self._call("CreateSceneItem", sceneName=scene, sourceName=BAR,
                                 sceneItemEnabled=True)["sceneItemId"]
            else:
                iid = self._call("CreateInput", sceneName=scene, inputName=BAR,
                                 inputKind="browser_source", inputSettings=settings,
                                 sceneItemEnabled=True)["sceneItemId"]
            index = len(items)
        else:
            iid, index = bar["sceneItemId"], bar.get("sceneItemIndex", 0)
            if not there:
                self._call("SetSceneItemEnabled", sceneName=scene, sceneItemId=iid,
                           sceneItemEnabled=True)
        if bar is not None and self._url_set != self.url:
            self._call("SetInputSettings", inputName=BAR, inputSettings=settings,
                       overlay=True)              # another port than last time
        self._url_set = self.url
        # above the capture (and the still), below every overlay
        ci = cap.get("sceneItemIndex", 0)
        if not ci < index <= ci + 2:
            self._call("SetSceneItemIndex", sceneName=scene, sceneItemId=iid,
                       sceneItemIndex=ci if index < ci else ci + 1)
        want = self._place(cap["sceneItemTransform"], 1920)
        have = (bar or {}).get("sceneItemTransform") or {}
        if any(have.get(k) != v for k, v in want.items()):
            self._call("SetSceneItemTransform", sceneName=scene, sceneItemId=iid,
                       sceneItemTransform=want)
        return there

    def _tick(self) -> None:
        """Every 20 s: the source is there before the first message."""
        if self.mode == "bar" and self.ready and not self._on:
            try:
                with self._lock:
                    self.prepare()
            except Exception as exc:
                self.ready = False
                print(f"[obsbar] {exc}")

    # -- while iCAS types ----------------------------------------------------

    def freeze(self, line: str = "") -> bool:
        text = public_text(line) if self.show_text else ""
        if self.enabled and self.mode == "bar" and self.ready:
            try:
                with self._lock:
                    there = self.prepare()
                if there is None:
                    return False                  # iRacing is not on air
                if there and time.monotonic() - self._poll_t < ALIVE_S:
                    self._raise_bar(text)
                    if self._ack.wait(ACK_S):
                        time.sleep(PAINT_S)
                        self._say("OBS: a bar covers iRacing's interface while "
                                  "iCAS types")
                        return True
                    self._bar_on = False
                self._say("OBS: the bar did not come up - using the still")
            except Exception as exc:
                self._bar_on = False
                print(f"[obsbar] {exc}")
        return super().freeze()

    def line(self, line: str) -> None:
        """The next line while the bar is up."""
        text = public_text(line) if self.show_text else ""
        if self._bar_on:
            self._bar_t = time.monotonic()
            if text:
                self._text, self._read_until = text, 0.0

    @property
    def covering(self) -> bool:
        return self._bar_on or bool(self._on)

    @property
    def still_up(self) -> bool:
        return bool(self._on)

    def thaw(self) -> None:
        if self._bar_on:
            now = time.monotonic()
            if self._text and self._read_until <= now:
                self._read_until = now + HOLD_S
            self._off_at = max(now, self._read_until)
        super().thaw()
