"""The stream does not see iRacing's interface while iCAS types (0.1.53).

iRacing takes a chat line only while its interface is visible, the stream PC
has it hidden.  For the second it is shown, OBS holds a still of the iRacing
picture:

    freeze()  picture of the capture source -> image source "iCAS Standbild",
              directly ABOVE the capture and below every overlay, same place
    thaw()    the still is switched off again

Only the scene on air, only game captures that are visible (or a window
capture of iRacing).  No OBS / no capture on air = nothing happens and the
line is typed all the same.  A still must never stay on air: a watchdog takes
it away after FREEZE_MAX_S, thaw() tries again, and a leftover of a crashed
iCAS is removed at the start (clean()).

OBS on THIS PC only.  Password: show_config.json "obs" (as the AI show).
Off: data/chat_config.json {"obs_freeze": false}.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[2]
STILL = "iCAS Standbild"
FREEZE_MAX_S = 8.0
LOAD_S = 0.12        # OBS loads the picture
CLEAR_S = 0.2        # iRacing's interface is really gone from the picture
RETRY_S = 20.0       # OBS not there: next look (in the background)
COPY = ("alignment", "boundsAlignment", "boundsHeight", "boundsType", "boundsWidth",
        "cropBottom", "cropLeft", "cropRight", "cropTop", "positionX", "positionY",
        "rotation", "scaleX", "scaleY")


def _default_obs():
    if str(ROOT) not in sys.path:
        sys.path.append(str(ROOT))
    from obs_ws import ObsClient
    try:
        cfg = json.loads((ROOT / "show_config.json").read_text("utf-8")).get("obs") or {}
    except Exception:
        cfg = {}
    return ObsClient("127.0.0.1", cfg.get("port", 4455), cfg.get("password", ""),
                     timeout=2.0)


class ObsFreeze:
    def __init__(self, obs_factory: Callable[[], object] = _default_obs,
                 note: Callable[[str], None] = lambda s: None) -> None:
        self.enabled = True
        self.obs_factory, self.note = obs_factory, note
        self._obs = None
        self._on: list[tuple[str, int]] = []      # (scene, item id) shown now
        self._n = 0
        self.ready = False                        # OBS answers
        self._thread: Optional[threading.Thread] = None
        self._said = ""
        self._timer: Optional[threading.Timer] = None
        self._lock = threading.RLock()

    # -- helpers -------------------------------------------------------------

    def _say(self, text: str) -> None:
        if text != self._said:                    # once per state, no flood
            self._said = text
            self.note(text)

    def _call(self, request: str, **data) -> dict:
        if self._obs is None:
            self._obs = self.obs_factory()
        return self._obs.call(request, data)

    def _items(self, scene: str) -> list[dict]:
        return self._call("GetSceneItemList", sceneName=scene).get("sceneItems", [])

    def _is_iracing(self, item: dict) -> bool:
        kind = str(item.get("inputKind") or "")
        if kind == "game_capture":
            return True
        if kind != "window_capture":
            return False
        s = self._call("GetInputSettings", inputName=item["sourceName"])
        return "iracing" in str((s.get("inputSettings") or {}).get("window", "")).lower()

    # -- the still -----------------------------------------------------------

    def freeze(self) -> bool:
        with self._lock:
            if self._on:
                return True
            if not self.enabled:
                return False
            if not self.ready:                    # never wait for a missing OBS
                if not self._said:                # never found (else: said why)
                    self._say("No OBS found on this PC - a stream from here would "
                              "see iRacing's interface while iCAS types")
                return False
            try:
                return self._freeze()
            except Exception as exc:
                self.ready = False
                self._say(f"OBS still not possible ({exc}) - the stream sees "
                          f"iRacing's interface while iCAS types")
                self.thaw()
                return False

    def _capture(self, items: list[dict]) -> Optional[dict]:
        """The visible iRacing capture of a scene."""
        return next((i for i in sorted(items, key=lambda i: -i.get("sceneItemIndex", 0))
                     if i.get("sceneItemEnabled") and self._is_iracing(i)
                     and (i.get("sceneItemTransform") or {}).get("sourceWidth")), None)

    @staticmethod
    def _place(t: dict, width: Optional[float] = None) -> dict:
        """Transform that puts another source exactly over a capture; width =
        width of that source when it differs from the capture's."""
        tr = {k: t[k] for k in COPY if k in t}
        if tr.get("boundsType") == "OBS_BOUNDS_NONE" or not tr.get("boundsWidth") \
                or not tr.get("boundsHeight"):
            for k in ("boundsWidth", "boundsHeight"):
                tr.pop(k, None)                   # OBS refuses a bounds size of 0
            if width:
                f = t["sourceWidth"] / width
                tr["scaleX"], tr["scaleY"] = t["scaleX"] * f, t["scaleY"] * f
        if width:
            for k in ("cropBottom", "cropLeft", "cropRight", "cropTop"):
                tr.pop(k, None)
        return tr

    def _freeze(self) -> bool:
        scene = self._call("GetCurrentProgramScene")["currentProgramSceneName"]
        items = self._items(scene)
        cap = self._capture(items)
        if cap is None:
            return False                          # iRacing is not on air
        self._n += 1                              # two files: OBS reloads a new name
        path = os.path.join(tempfile.gettempdir(), f"cas_icas_still_{self._n % 2}.jpg")
        t = cap["sceneItemTransform"]
        size = {}
        if t["sourceWidth"] > 1920 and t.get("sourceHeight") \
                and t.get("boundsType", "OBS_BOUNDS_NONE") != "OBS_BOUNDS_NONE" \
                and not any(t.get(k) for k in COPY if k.startswith("crop")):
            # 4K capture fitted into a box: a smaller picture is there sooner
            size = {"imageWidth": 1920,
                    "imageHeight": round(1920 * t["sourceHeight"] / t["sourceWidth"])}
        self._call("SaveSourceScreenshot", sourceName=cap["sourceName"],
                   imageFormat="jpg", imageFilePath=path, imageCompressionQuality=90,
                   **size)
        still = next((i for i in items if i["sourceName"] == STILL), None)
        if still is None:
            known = [i["inputName"] for i in self._call("GetInputList").get("inputs", [])]
            if STILL in known:
                iid = self._call("CreateSceneItem", sceneName=scene, sourceName=STILL,
                                 sceneItemEnabled=False)["sceneItemId"]
            else:
                iid = self._call("CreateInput", sceneName=scene, inputName=STILL,
                                 inputKind="image_source", inputSettings={},
                                 sceneItemEnabled=False)["sceneItemId"]
            index = len(items)
        else:
            iid, index = still["sceneItemId"], still.get("sceneItemIndex", 0)
        # directly above the capture (index counts from the bottom)
        ci = cap.get("sceneItemIndex", 0)
        want = ci if index < ci else ci + 1
        if index != want:
            self._call("SetSceneItemIndex", sceneName=scene, sceneItemId=iid,
                       sceneItemIndex=want)
        self._call("SetSceneItemTransform", sceneName=scene, sceneItemId=iid,
                   sceneItemTransform=self._place(t))
        self._call("SetInputSettings", inputName=STILL,
                   inputSettings={"file": path}, overlay=True)
        self._on = [(scene, iid)]
        self._timer = threading.Timer(FREEZE_MAX_S, self._watchdog)
        self._timer.daemon = True
        self._timer.start()
        self._call("SetSceneItemEnabled", sceneName=scene, sceneItemId=iid,
                   sceneItemEnabled=True)
        time.sleep(LOAD_S)
        self._say("OBS holds the iRacing picture for a moment while iCAS types")
        return True

    def _watchdog(self) -> None:
        if self._on:
            self.note(f"OBS still taken away after {FREEZE_MAX_S:.0f} s")
            self.thaw()

    def thaw(self) -> None:
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            for scene, iid in self._on:
                for n in range(4):
                    try:
                        self._call("SetSceneItemEnabled", sceneName=scene,
                                   sceneItemId=iid, sceneItemEnabled=False)
                        break
                    except Exception as exc:
                        if n == 3:
                            self.note(f"OBS still NOT taken away ({exc}) - switch "
                                      f"off \"{STILL}\" in OBS, scene {scene}")
                        else:
                            time.sleep(0.2)
            self._on = []

    def start(self) -> None:
        """Look for OBS in the background, also when it is started later."""
        def loop() -> None:
            while True:
                if self.enabled and not self.ready:
                    self.clean()
                if self.enabled:
                    self._tick()
                time.sleep(RETRY_S)
        if self._thread is None:
            self._thread = threading.Thread(target=loop, daemon=True)
            self._thread.start()

    def _tick(self) -> None:
        pass

    def clean(self) -> None:
        """OBS found: a still left over from a crash goes off."""
        with self._lock:
            if self._on:
                return
            try:
                for s in self._call("GetSceneList").get("scenes", []):
                    for i in self._items(s["sceneName"]):
                        if i["sourceName"] == STILL and i.get("sceneItemEnabled"):
                            self._call("SetSceneItemEnabled", sceneName=s["sceneName"],
                                       sceneItemId=i["sceneItemId"], sceneItemEnabled=False)
                self.ready = True
            except Exception:
                pass                              # no OBS here
