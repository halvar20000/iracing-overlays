"""Bridge to the real iRacing telemetry SDK (via ``pyirsdk``).

Only works on Windows with iRacing running.  On any other platform - or when
``pyirsdk`` is not installed - :meth:`connect` simply returns ``False`` and the
application falls back to the simulator.

What this source reads reliably from the SDK
---------------------------------------------
* Live timing for every car: position, lap, lap-distance %, last/best lap,
  pit-road state, track surface, gaps and intervals.
* Session: type, state, time/laps remaining, flags, weather.

Incidents (backend/incidents.py)
--------------------------------
* official points per car from ``ResultsPositions[].Incidents`` - live only
  when this PC is an ADMIN of the session (a spectator gets them at the
  finish), read every ``INC_POLL_S``;
* spins / contacts / stopped cars detected from car motion, always.

Replays: while iRacing shows a replay (``IsReplayPlaying`` and behind the
live tip) the frame is flagged ``in_replay`` - the engine logs nothing from
it.  ``replay_event`` jumps the sim's replay to an incident.
"""

from __future__ import annotations

import contextlib
import re
import io
import os
import tempfile
import threading
import time
from typing import Optional

from backend.models import (
    CarFrame, Frame, SessionFrame, Weather,
    SURFACE_ON_TRACK, SURFACE_OFF_TRACK, SURFACE_IN_PIT_STALL,
    SURFACE_APPROACHING_PITS, SURFACE_NOT_IN_WORLD, IncidentEvent,
)
from backend.sources.base import DataSource
from backend.admincheck import AdminTest, AdminWatch
from backend.incidents import BehaviourDetector, OfficialIncidents
from backend.chat import ChatSender
from backend import uisize
from backend.obsbar import StreamCover
from backend.obsfreeze import CLEAR_S
from backend.tracks import load_track

# Sector timing is shared with the Quali Delta overlay (repo root).
import os as _os
import sys as _sys
_ROOT = _os.path.dirname(_os.path.dirname(_os.path.dirname(
    _os.path.dirname(_os.path.abspath(__file__)))))
if _ROOT not in _sys.path:
    _sys.path.append(_ROOT)
try:
    from field_sectors import FieldSectors
    _SECTOR_IMPORT_ERROR = ""
except Exception as _e:                 # racecontrol copied on its own
    FieldSectors = None
    _SECTOR_IMPORT_ERROR = f"field_sectors not importable: {_e}"
    print(f"[iracing] sector times OFF - {_SECTOR_IMPORT_ERROR}")
from backend.car_brands import detect_brand

try:                                  # pyirsdk is Windows-only in practice
    import irsdk                      # type: ignore
    _HAVE_IRSDK = True
except Exception:                     # pragma: no cover - non-Windows / missing
    irsdk = None                      # type: ignore
    _HAVE_IRSDK = False


# iRacing enum values (kept local so the module imports even without irsdk).
_SURFACE_MAP = {
    -1: SURFACE_NOT_IN_WORLD, 0: SURFACE_OFF_TRACK, 1: SURFACE_IN_PIT_STALL,
    2: SURFACE_APPROACHING_PITS, 3: SURFACE_ON_TRACK,
}
_SESSION_STATE_MAP = {
    0: "INVALID", 1: "GET IN CAR", 2: "WARMUP", 3: "PARADE LAPS",
    4: "RACING", 5: "CHECKERED", 6: "COOLDOWN",
}
# SessionFlags bitfield -> our flag vocabulary.  ONLY 0x4000 / 0x8000 are the
# full course caution.  yellow 0x08 / yellow waving 0x100 are LOCAL yellows
# (the waved flag at a corner) - counted as "yellow" they kept iCAS on
# caution after the restart (2026-10-27): "local_yellow", never a caution.
_FLAG_BITS = [
    (0x00000001, "checkered"), (0x00000002, "white"), (0x00000004, "green"),
    (0x00000008, "local_yellow"), (0x00000010, "red"), (0x00000020, "blue"),
    (0x00000040, "debris"), (0x00000080, "crossed"),
    (0x00000100, "local_yellow"), (0x00000200, "one_to_green"),
    (0x00004000, "caution"), (0x00008000, "caution"),
    (0x00010000, "black"), (0x00020000, "disqualify"),
    (0x00080000, "furled"),
]
# What is not a flag of its own: with only these the race is green.
_NOT_A_FLAG = {"local_yellow", "blue", "crossed", "debris", "black",
               "disqualify", "furled"}


GREEN_SETTLE_S = 10.0   # one-to-green bit left over at the green: no caution
CHAT_RETRY_KINDS = ("black", "yellow")  # flag / caution not there -> typed once more
CHAT_RETRY_DELAY_MS = 40.0            # ... with this much time per character
CHAT_RETRY_OPEN_S = 0.8               # ... and this long after opening the chat
CHAT_RETRY_LATER_S = 30.0            # ... then again this much later
CHAT_RETRY_TRIES = 5                  # ... until this many tries in all
# later tries per kind: (seconds between, tries in all).  !yellow 2026-10-29
# evening: 2 tries, nothing in the iRacing chat, no caution (Thomas: "do
# retry it") - a caution up to ~1 min late beats none
CHAT_LATER = {"black": (CHAT_RETRY_LATER_S, CHAT_RETRY_TRIES),
              "yellow": (15.0, 5)}
# 0.1.51, Road America 2026-12-29: the start crash came 20 s after the green,
# all 5 !yellow fell into the leader's FIRST lap and iRacing did nothing (cause
# not proven: first lap or !nchat).  Called in lap 1 = go on until the leader
# has begun lap 2 and this many tries were made there, at most YELLOW_MAX_S
YELLOW_LAP2_TRIES = 3
YELLOW_MAX_S = 300.0
YELLOW_ALERT_S = 120.0              # the red "do it by hand" band after giving up
CHAT_CLEAR_GAP_S = 10.0             # later tries: !clear #N, this long, !black
CHAT_VERIFY_S = 6.0
CAUTION_BITS = 0x4000 | 0x8000          # SessionFlags caution / caution waving
FLAG_BLACK = 0x00010000                 # CarIdxSessionFlags
FLAG_DQ = 0x00020000
PACE_EOL = 0x01                         # CarIdxPaceFlags
PACE_WAVED = 0x04
INC_POLL_S = 2.0          # ResultsPositions = a full session-info parse
REPLAY_PREROLL_S = 8.0    # replay starts this long before the incident
REPLAY_BEHIND_FRAMES = 60  # > 1 s behind the live tip = watching a replay


def _clear_for(text: str) -> str:
    """'!black #23 D' -> '!clear #23' ('' for anything else)."""
    m = re.match(r"\s*!black\s+(#\S+)", text or "")
    return f"!clear {m.group(1)}" if m else ""


def _what_missing(kind: str) -> str:
    return "caution" if kind == "yellow" else f"{kind} flag at the car"


def replay_target(t_event: float, preroll: float) -> int:
    """Replay seek target in ms (never before the session start)."""
    return int(max(0.0, t_event - preroll) * 1000)


def pick_cam_group(groups: list[dict], current: int) -> int:
    """Keep the operator's camera group, never Scenic (falls back to TV1,
    then the first other group)."""
    by_num = {int(g.get("GroupNum", -1)): str(g.get("GroupName", ""))
              for g in groups}
    if current in by_num and "scenic" not in by_num[current].lower():
        return current
    for num, name in by_num.items():
        if name.replace(" ", "").lower() == "tv1":
            return num
    for num, name in by_num.items():
        if "scenic" not in name.lower():
            return num
    return current


def _hex_color(v) -> str:
    """iRacing colour (int 0xRRGGBB or '0xrrggbb' string) -> '#rrggbb'."""
    if v is None or v == "":
        return ""
    try:
        n = int(v, 16) if isinstance(v, str) else int(v)
    except (TypeError, ValueError):
        return ""
    return "#%06x" % (n & 0xFFFFFF)


def design_color(design) -> str:
    """Main livery colour from CarDesignStr 'pattern,col1,col2,col3[,...]'."""
    parts = str(design or "").split(",")
    if len(parts) < 2:
        return ""
    c = parts[1].strip().lstrip("#")
    if len(c) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in c):
        return ""
    return "#" + c.lower()


def class_labels(drivers: list) -> dict[int, str]:
    """CarIdx -> class label.  Hosted / AI sessions often send NO
    CarClassShortName (YAML null - str() made it "None"): then a class with
    one car model is named after the model, a mixed one after the words all
    its models share ("GT3"), else "Class <id>"."""
    def txt(v) -> str:
        return "" if v is None else str(v).strip()
    models: dict[int, set] = {}
    for d in drivers:
        if d.get("CarIsPaceCar", 0) == 1:
            continue
        models.setdefault(int(d.get("CarClassID", 0) or 0), set()).add(
            txt(d.get("CarScreenNameShort")) or txt(d.get("CarScreenName")))
    derived: dict[int, str] = {}
    for cid, names in models.items():
        names.discard("")
        if len(names) == 1:
            derived[cid] = next(iter(names))
        elif names:
            lists = [[w for w in re.split(r"[^0-9A-Za-z]+", n) if w]
                     for n in names]
            common = [w for w in lists[0] if all(w in l for l in lists[1:])]
            derived[cid] = " ".join(common) or f"Class {cid}"
        else:
            derived[cid] = f"Class {cid}"
    out = {}
    for d in drivers:
        idx = int(d.get("CarIdx", -1))
        cid = int(d.get("CarClassID", 0) or 0)
        out[idx] = txt(d.get("CarClassShortName")) or derived.get(cid, "")
    return out


CAM_UI_HIDDEN = 0x0008          # CamCameraState bits (irsdk.CameraState)
CAM_CHANGEABLE = 0x01FC
CAM_TOOL = 0x0004
# while this file is fresh the dashboard (5000) leaves the interface alone
UI_LOCK = os.path.join(tempfile.gettempdir(), "cas_icas_typing.lock")


class IRacingUI:
    """iRacing's interface (space bar): shown while a chat line is typed."""

    def __init__(self, source: "IRacingSource") -> None:
        self.s = source
        self.freeze = source.obs_freeze     # the stream sees a still meanwhile

    def _state(self) -> Optional[int]:
        try:
            v = self.s._ir["CamCameraState"]
            return None if v is None else int(v)
        except Exception:
            return None

    def hidden(self) -> bool:
        return bool((self._state() or 0) & CAM_UI_HIDDEN)

    def _set(self, hide: bool) -> bool:
        v = self._state()
        if v is None:
            return False
        if bool(v & CAM_UI_HIDDEN) == hide:
            return True
        want = v & CAM_CHANGEABLE & ~CAM_TOOL & ~CAM_UI_HIDDEN
        self.s._ir.cam_set_state(want | (CAM_UI_HIDDEN if hide else 0))
        for _ in range(20):             # until the telemetry shows it, max 1 s
            time.sleep(0.05)
            if self.hidden() == hide:
                return True
        return False

    @property
    def still_up(self) -> bool:
        return self.freeze.still_up

    def line(self, text: str) -> None:
        self.freeze.line(text)

    def show(self, text: str = "") -> bool:
        try:
            with open(UI_LOCK, "w") as f:
                f.write("iCASControl types into the iRacing chat")
        except OSError:
            pass
        self.freeze.freeze(text)
        return self._set(False)

    def hide(self) -> bool:
        try:
            os.remove(UI_LOCK)
        except OSError:
            pass
        try:
            ok = self._set(True)
            if self.freeze.covering:
                time.sleep(CLEAR_S)
            return ok
        finally:
            self.freeze.thaw()


class IRacingSource(DataSource):
    """Reads live data from a running copy of iRacing."""

    name = "iracing"

    def ui_size(self, size: str, steps: dict) -> str:
        """iRacing's interface small / normal, by its own keys (uisize)."""
        if self._ir is None or not self._connected:
            return "interface size: iRacing is not running"
        if self._ui_sizing:
            return "interface size: still working on the last one"
        if self._chat._q or self._chat._ui_shown:
            return "interface size: iCAS is typing a chat line - try again"
        self._ui_sizing = True

        def run():
            try:
                uisize.change(size, steps, self._chat.keys_factory(),
                              self._chat.ui, self._note)
            except Exception as exc:
                self._note(f"Interface size: {exc}")
            finally:
                self._ui_sizing = False
        threading.Thread(target=run, daemon=True, name="ui-size").start()
        return f"iRacing's interface -> {size}: click into iRacing if nothing happens"

    def __init__(self) -> None:
        self._ir = None
        self._connected = False
        self._track_path: Optional[list] = None     # real circuit, or None
        self._pit_path: Optional[list] = None
        self._loaded_track: Optional[str] = None
        self._last_poll = time.monotonic()
        self._speed_ms: dict[int, float] = {}
        self._prev_pct: dict[int, float] = {}
        self._command_log: list[str] = []
        self._log_lock = threading.Lock()
        self.obs_freeze = StreamCover(note=self._note)
        self._chat = ChatSender(self._open_chat, self._chat_done,
                                busy=self._chat_busy,
                                run_macro=self._run_macro,
                                ui=IRacingUI(self))
        self._ui_sizing = False                 # uisize runs
        self.yellow_macro = 0                   # chat_config yellow_macro
        self._yellow: Optional[dict] = None     # the caution being called
        self._yellow_failed = False             # gave up (read once by the engine)
        self._chat_checks: list[dict] = []      # waiting for iRacing to act
        self._chat_later: list[dict] = []       # black flag typed again later
        self._chat_verify: dict[str, tuple] = {}  # text -> (kind, car_idx)
        self.admin = AdminWatch()               # is this account admin?
        self._admin_test: Optional[AdminTest] = None
        self._session_type = ""
        self._in_replay = False
        self.detector = BehaviourDetector()
        self.official = OfficialIncidents()
        self._di_session: Optional[int] = None
        self._di_base: Optional[dict] = {}
        self._inc_next = 0.0
        self._totals: Optional[dict[int, int]] = None
        self._session_num = 0
        self._racing_key = None
        self._racing_since: Optional[float] = None
        self._racing_prev: Optional[int] = None
        self._replay_busy = False
        self.sectors = FieldSectors() if FieldSectors else None
        self.inc_debug: dict = {}
        self._best_seen: dict[int, float] = {}
        self._best_key = None
        self.sector_status = ({"on": True} if FieldSectors else
                              {"on": False, "error": _SECTOR_IMPORT_ERROR})
        self._sector_key = None
        self._di_raw = None
        self._di_parsed: dict = {}
        self._di_fallback = False
        self.di_dump_dir = None       # data/ (tests: a temp dir)

    # -- DataSource interface ----------------------------------------------

    @staticmethod
    def available() -> bool:
        """Whether the pyirsdk dependency is importable on this machine."""
        return _HAVE_IRSDK

    @staticmethod
    def _quiet_startup(ir) -> bool:
        """Call pyirsdk startup() while suppressing its console chatter."""
        try:
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                return bool(ir.startup())
        except Exception:
            return False

    def connect(self) -> bool:
        if not _HAVE_IRSDK:
            return False
        try:
            self._ir = irsdk.IRSDK()
            ok = self._quiet_startup(self._ir)
            self._connected = bool(ok and self._ir.is_connected)
            return self._connected
        except Exception:
            self._connected = False
            return False

    def disconnect(self) -> None:
        try:
            if self._ir is not None:
                self._ir.shutdown()
        except Exception:
            pass
        self._connected = False

    @property
    def is_connected(self) -> bool:
        try:
            return bool(self._ir is not None and self._ir.is_connected)
        except Exception:
            return False

    # -- polling ------------------------------------------------------------

    def poll(self) -> Optional[Frame]:
        if self._ir is None:
            return None
        # Reconnect transparently if iRacing was restarted.  shutdown() first:
        # pyirsdk only re-reads the session info when its update counter goes
        # UP, and a new sim run starts it at 1 again - without the reset the
        # old session's DriverInfo stayed (Johann: AI drivers in the league
        # race).  Same when the counter drops without a disconnect.
        stale = False
        with contextlib.suppress(Exception):
            hdr = getattr(self._ir, "_header", None)
            stale = hdr is not None and \
                hdr.session_info_update < self._ir.last_session_info_update
        if stale or not self._ir.is_connected:
            with contextlib.suppress(Exception):
                self._ir.shutdown()
            self._quiet_startup(self._ir)
            if not self._ir.is_connected:
                self._connected = False
                return None
        self._connected = True

        now = time.monotonic()
        dt = max(1e-3, now - self._last_poll)
        self._last_poll = now

        try:
            self._ir.freeze_var_buffer_latest()
            frame = self._read_frame(dt)
            self._check_yellow()
            self._check_chat()
            self._check_admin()
        except Exception:
            frame = None
        finally:
            try:
                self._ir.unfreeze_var_buffer_latest()
            except Exception:
                pass
        return frame

    def _g(self, name: str, default=None):
        """Safe telemetry / session-info getter."""
        try:
            val = self._ir[name]
            return default if val is None else val
        except Exception:
            return default

    def _driver_info(self) -> dict:
        """DriverInfo, also when pyirsdk cannot parse it.  pyirsdk parses each
        session-info block on its own; a DriverInfo YAML it chokes on (a value
        YAML reads as syntax) gives None while WeekendInfo / SessionInfo are
        fine - track + clock shown, 0 cars (Thomas, hosted session
        2026-12-19).  Then: our own tolerant parse of the raw block."""
        di = self._g("DriverInfo", None)
        if di:
            if self._di_fallback:
                self._di_fallback = False
                self._note("DriverInfo readable again by pyirsdk")
            return di
        raw = None
        with contextlib.suppress(Exception):
            raw = self._ir._get_session_info_binary("DriverInfo")
        if not raw:
            return {}
        if raw == self._di_raw:
            return self._di_parsed
        self._di_raw = raw
        try:
            text = raw.decode("cp1252", errors="replace")
        except Exception:
            text = ""
        parsed = parse_driver_info(text)
        self._di_parsed = parsed
        if not self._di_fallback:
            self._di_fallback = True
            err = ""
            try:
                import yaml as _yaml
                _yaml.safe_load(text)
            except Exception as exc:
                err = (str(exc).splitlines() or [""])[0][:160]
            self._note(f"pyirsdk could not read DriverInfo ({err or 'parse error'})"
                       f" - own parser used, {len(parsed.get('Drivers', []))} "
                       f"cars read")
            with contextlib.suppress(Exception):
                d = self.di_dump_dir or _os.path.join(_os.path.dirname(
                    _os.path.dirname(_os.path.dirname(
                        _os.path.abspath(__file__)))), "data")
                _os.makedirs(d, exist_ok=True)
                with open(_os.path.join(d, "driverinfo_unreadable.yaml"),
                          "w", encoding="utf-8") as f:
                    f.write(text)
        return parsed

    def _read_frame(self, dt: float) -> Frame:
        ir = self._ir

        weekend = self._g("WeekendInfo", {}) or {}
        # Load the real circuit geometry the first time we see this track.
        track_slug = str(weekend.get("TrackName", "") or "")
        if track_slug and track_slug != self._loaded_track:
            self._loaded_track = track_slug
            geo = load_track(track_slug)
            self._track_path = geo["path"] if geo else None
            self._pit_path = geo["pit"] if geo else None
        driver_info = self._driver_info()
        session_info = self._g("SessionInfo", {}) or {}
        drivers = driver_info.get("Drivers", []) or []

        # Track length (e.g. "5.13 km").
        track_len_km = 5.0
        try:
            track_len_km = float(str(weekend.get("TrackLength", "5 km")).split()[0])
        except Exception:
            pass

        # Current session block.
        cur_num = int(self._g("SessionNum", 0) or 0)
        sessions = session_info.get("Sessions", []) or []
        cur_session = sessions[cur_num] if cur_num < len(sessions) else {}
        session_type = str(cur_session.get("SessionType", "RACE")).upper()
        self._session_num = cur_num
        session_key = "%s-%s" % (weekend.get("SessionID", 0) or 0,
                                 weekend.get("SubSessionID", 0) or 0)
        in_replay = bool(self._g("IsReplayPlaying", False)) and \
            int(self._g("ReplayFrameNumEnd", 0) or 0) > REPLAY_BEHIND_FRAMES

        self._session_type, self._in_replay = session_type, in_replay
        old = self.admin.key
        self.admin.session(session_key)
        if self._admin_test and self.admin.key != old:
            self._admin_test = None         # its question was the old session's

        # Telemetry arrays (indexed by CarIdx).
        pct = self._g("CarIdxLapDistPct", []) or []
        laps = self._g("CarIdxLap", []) or []
        laps_done = self._g("CarIdxLapCompleted", []) or []
        positions = self._g("CarIdxPosition", []) or []
        class_pos = self._g("CarIdxClassPosition", []) or []
        on_pit = self._g("CarIdxOnPitRoad", []) or []
        surface = self._g("CarIdxTrackSurface", []) or []
        last_lap = self._g("CarIdxLastLapTime", []) or []
        best_lap = self._g("CarIdxBestLapTime", []) or []
        f2_time = self._g("CarIdxF2Time", []) or []

        def at(arr, i, default=0):
            return arr[i] if i < len(arr) else default

        # Build cars.
        cars: list[CarFrame] = []
        leader_pct_dist = 0.0
        # First pass: absolute distance for ordering / gaps.
        dist_by_idx: dict[int, float] = {}
        for d in drivers:
            idx = int(d.get("CarIdx", -1))
            if idx < 0 or d.get("CarIsPaceCar", 0) == 1:
                continue
            lc = max(0, int(at(laps_done, idx, 0)))
            p = max(0.0, float(at(pct, idx, 0.0)))
            dist_by_idx[idx] = lc + p
        leader_dist = max(dist_by_idx.values()) if dist_by_idx else 0.0
        # the pace car's lap pct (short caution: has the leader caught it?);
        # its CarIdxLap need not count like the field's, so pct only
        pace_prog, pace_pit = -1.0, False
        for d in drivers:
            idx = int(d.get("CarIdx", -1))
            if idx >= 0 and d.get("CarIsPaceCar", 0) == 1:
                if int(at(surface, idx, -1)) != -1 and float(at(pct, idx, -1.0)) >= 0:
                    pace_prog = float(at(pct, idx, 0.0))
                    pace_pit = bool(at(on_pit, idx, False))
                break

        # Estimate a pace lap time for gap conversion.
        est_lap = 100.0
        try:
            est_lap = float(driver_info.get("DriverCarEstLapTime", 100.0)) or 100.0
        except Exception:
            pass

        order = sorted(dist_by_idx.items(), key=lambda kv: kv[1], reverse=True)
        rank = {idx: i for i, (idx, _) in enumerate(order)}
        is_race = "RACE" in session_type
        bests = {}
        for i in dist_by_idx:
            b = float(at(best_lap, i, 0.0))
            seen = self._best_seen.get(i) if self._best_key == (
                session_key, cur_num) else None
            bests[i] = seen if seen and (b <= 0 or seen < b) else b
        if not is_race:
            # practice / qualifying: ranked by best lap, cars without a time
            # after (by distance); gaps are lap-time gaps to the fastest
            timed = sorted((i for i in dist_by_idx if bests[i] > 0),
                           key=lambda i: bests[i])
            rest = [i for i, _ in order if bests[i] <= 0]
            order = [(i, dist_by_idx[i]) for i in timed + rest]
            rank = {idx: i for i, (idx, _) in enumerate(order)}
        fastest = min((b for b in bests.values() if b > 0), default=0.0)
        labels = class_labels(drivers)
        car_flags = self._g("CarIdxSessionFlags", []) or []
        fast_rep = self._g("CarIdxFastRepairsUsed", None)
        pace_rows = self._g("CarIdxPaceRow", None)
        pace_lines = self._g("CarIdxPaceLine", None)

        for d in drivers:
            idx = int(d.get("CarIdx", -1))
            if idx < 0 or d.get("CarIsPaceCar", 0) == 1 or idx not in dist_by_idx:
                continue
            p = max(0.0, float(at(pct, idx, 0.0)))
            # Instantaneous speed from lap-distance delta.
            prev = self._prev_pct.get(idx)
            spd = self._speed_ms.get(idx, 0.0)
            if prev is not None:
                dp = (p - prev) % 1.0
                if dp < 0.5:                       # ignore the S/F wrap glitch
                    inst = dp * track_len_km * 1000.0 / dt
                    spd = spd * 0.7 + inst * 0.3   # smooth
            self._prev_pct[idx] = p
            self._speed_ms[idx] = spd

            this_dist = dist_by_idx[idx]
            r = rank.get(idx, 0)
            interval = 0.0
            if is_race:
                behind = leader_dist - this_dist
                laps_down = int(behind) if behind >= 1.0 else 0
                gap = round((behind - laps_down) * est_lap, 2)
                if r > 0:
                    ahead_idx = order[r - 1][0]
                    interval = round((dist_by_idx[ahead_idx] - this_dist)
                                     * est_lap, 2)
            else:
                laps_down = 0
                gap = round(bests[idx] - fastest, 3) if bests[idx] > 0 else 0.0
                if r > 0 and bests[idx] > 0:
                    interval = round(bests[idx] - bests[order[r - 1][0]], 3)

            ll = float(at(last_lap, idx, 0.0))
            bl = float(at(best_lap, idx, 0.0))
            # iRacing leaves CarIdxBestLapTime empty for the first race lap
            # (standing / rolling start) - a car's best is never slower than
            # any lap it finished in this session
            if (session_key, cur_num) != self._best_key:
                self._best_key = (session_key, cur_num)
                self._best_seen = {}
            if ll > 0 and not in_replay:
                seen = self._best_seen.get(idx)
                if seen is None or ll < seen:
                    self._best_seen[idx] = ll
            if self._best_seen.get(idx) and (bl <= 0 or self._best_seen[idx] < bl):
                bl = self._best_seen[idx]
            cars.append(CarFrame(
                car_idx=idx,
                car_number=str(d.get("CarNumber", "0")),
                driver_name=str(d.get("UserName", "")),
                user_id=int(d.get("UserID", 0) or 0),
                is_spectator=str(d.get("IsSpectator", 0)) in ("1", "True"),
                team_name=str(d.get("TeamName", "") or d.get("UserName", "")),
                car_class=labels.get(idx, ""),
                class_id=int(d.get("CarClassID", 0) or 0),
                class_color="#%06x" % (int(d.get("CarClassColor", 0) or 0)
                                       & 0xFFFFFF),
                class_short=labels.get(idx, ""),
                class_est_lap=float(d.get("CarClassEstLapTime", 0) or 0),
                car_brand=detect_brand(d.get("CarPath"), d.get("CarScreenName")),
                car_model=str(d.get("CarScreenName") or ""),
                car_color=design_color(d.get("CarDesignStr")),
                lic_color=_hex_color(d.get("LicColor")),
                position=(int(at(positions, idx, r + 1)) or (r + 1))
                if is_race else r + 1,
                class_position=int(at(class_pos, idx, 0)),
                lap=max(0, int(at(laps, idx, 0))),
                laps_completed=max(0, int(at(laps_done, idx, 0))),
                lap_dist_pct=round(p, 8),     # 1e-5 is 14 cm at Le Mans
                on_pit_road=bool(at(on_pit, idx, False)),
                track_surface=_SURFACE_MAP.get(int(at(surface, idx, 3)),
                                               SURFACE_ON_TRACK),
                last_lap=ll if ll > 0 else 0.0,
                best_lap=bl if bl > 0 else 0.0,
                gap_to_leader=gap, interval=interval, laps_down=laps_down,
                laps_led=0, speed_ms=round(spd, 1),
                is_pace_car=False,
                pace_row=int(at(pace_rows, idx, -1)) if pace_rows else -1,
                pace_line=int(at(pace_lines, idx, -1)) if pace_lines else -1,
                is_player=(idx == int(driver_info.get("DriverCarIdx", -2))),
                finished=False,
                car_flags=int(at(car_flags, idx, 0) or 0),
                fast_repairs_used=int(at(fast_rep, idx, -1))
                if fast_rep else -1,
            ))

        # Session-wide state.
        state_id = int(self._g("SessionState", 4) or 4)
        flags_val = int(self._g("SessionFlags", 0) or 0)
        active_flags = []
        for bit, label in _FLAG_BITS:
            if flags_val & bit and label not in active_flags:
                active_flags.append(label)
        # one-to-green without a caution = the pace lap before the start.  It
        # also stays set for a tick or two once the race is RACING (WCT Spa
        # 2026-11-10: read as a caution, "ONE LAP TO GREEN" went to all at
        # the green) -> not a caution until GREEN_SETTLE_S into the race
        now_t = float(self._g("SessionTime", 0.0) or 0.0)
        rkey = (session_key, cur_num)
        if rkey != self._racing_key:
            self._racing_key, self._racing_since = rkey, None
            self._racing_prev = state_id
        if state_id == 4 and self._racing_prev not in (None, 4):
            self._racing_since = now_t
        self._racing_prev = state_id
        if "one_to_green" in active_flags and "caution" not in active_flags \
                and (state_id != 4 or (self._racing_since is not None and
                                       now_t - self._racing_since < GREEN_SETTLE_S)):
            active_flags.remove("one_to_green")   # pace lap before the start
        if not [f for f in active_flags if f not in _NOT_A_FLAG]:
            active_flags.insert(0, "green")

        start_lights = "off"
        if flags_val & 0x10000000:        # startReady
            start_lights = "ready"
        if flags_val & 0x20000000:        # startSet
            start_lights = "set"
        if flags_val & 0x40000000:        # startGo
            start_lights = "go"

        session = SessionFrame(
            track_name=str(weekend.get("TrackDisplayName",
                                       weekend.get("TrackName", "iRacing Track"))),
            track_config=str(weekend.get("TrackConfigName", "") or ""),
            track_length_km=track_len_km,
            session_type=session_type,
            session_state=_SESSION_STATE_MAP.get(state_id, "RACING"),
            session_time=float(self._g("SessionTime", 0.0) or 0.0),
            session_time_remain=float(self._g("SessionTimeRemain", -1.0) or -1.0),
            session_laps_total=int(cur_session.get("SessionLaps", 0) or 0)
            if str(cur_session.get("SessionLaps", "")).isdigit() else 0,
            session_laps_remain=int(self._g("SessionLapsRemain", 0) or 0),
            flags=active_flags, start_lights=start_lights,
            flags_raw=flags_val, pace_car_prog=pace_prog, pace_car_pit=pace_pit,
            weather=self._read_weather(),
            sim_date=str(weekend.get("WeekendOptions", {}).get("Date", "")),
            session_num=cur_num, session_key=session_key, in_replay=in_replay,
        )

        self._read_sectors(cars, cur_num, session_key, session.session_time,
                           track_len_km, pct, surface, on_pit, in_replay)
        incidents = self._read_incidents(cur_num, cur_session, cars,
                                         session.session_time, state_id,
                                         track_len_km, in_replay)
        return Frame(
            session=session, cars=cars, incidents=incidents,
            incident_totals=self._totals,
            track_path=self._track_path, pit_path=self._pit_path,
            source_name=self.name, connected=True,
        )

    def _read_sectors(self, cars: list[CarFrame], session_num: int,
                      session_key: str, t: float, track_km: float,
                      pcts, surfaces, on_pits, in_replay: bool) -> None:
        """Sector times of each car's lap in progress (field_sectors, the
        sectors of SplitTimeInfo).  Replay footage never counts - it would
        set bests from the past."""
        fs = self.sectors
        if fs is None:
            return
        key = (session_key, session_num)
        if key != self._sector_key:
            self._sector_key = key
            fs.reset()
        bounds = []
        try:
            for sec in (self._g("SplitTimeInfo", {}) or {}).get("Sectors") or []:
                if sec.get("SectorStartPct") is not None:
                    bounds.append(float(sec["SectorStartPct"]))
        except Exception:
            bounds = []
        fs.configure(bounds or [0.0, 1 / 3, 2 / 3], track_km * 1000.0)
        if not in_replay:
            fs.update(t, list(pcts), list(surfaces), list(on_pits))
        n = fs.n
        self.sector_status = {"on": True, "sectors": n,
                              "from_iracing": bool(bounds),
                              "cars_timed": len(fs.car_best)}
        for c in cars:
            row = fs.car_last.get(c.car_idx) or [None] * n
            mine = fs.car_best.get(c.car_idx) or [None] * n
            out = []
            for i in range(n):
                v = row[i] if i < len(row) else None
                if v is None:
                    out.append(None)
                    continue
                best = fs.best[i]
                kind = ("overall" if best and v <= best[0] + 1e-9 else
                        "personal" if mine[i] is not None
                        and v <= mine[i] + 1e-9 else "")
                out.append([round(v, 3), kind])
            c.sectors = out

    def _read_incidents(self, session_num: int, cur_session: dict,
                        cars: list[CarFrame], t: float, state_id: int,
                        track_km: float, in_replay: bool) -> list[IncidentEvent]:
        out: list[IncidentEvent] = []
        laps = {c.car_idx: c.lap for c in cars}
        # official points (throttled: every read parses the session YAML)
        now = time.monotonic()
        if now >= self._inc_next:
            self._inc_next = now + INC_POLL_S
            totals: dict[int, int] = {}
            raw = []
            for r in cur_session.get("ResultsPositions") or []:
                try:
                    totals[int(r["CarIdx"])] = int(r.get("Incidents", 0) or 0)
                    raw.append({"car_idx": int(r["CarIdx"]),
                                "incidents": r.get("Incidents"),
                                "laps": r.get("LapsComplete")})
                except (KeyError, TypeError, ValueError):
                    continue
            # the driver list carries live counts too (TeamIncidentCount =
            # the car's total, CurDriverIncidentCount = the driver in it) -
            # 2026-10-27, admin in a hosted session: iRaceControl on the same
            # PC showed points, ResultsPositions still read 0 for everyone.
            # Spectators get 0 / -1 there; the highest real value wins.
            # _driver_info(): pyirsdk's DriverInfo is None when its YAML is
            # unreadable (WCT Monza 22.12.2026, Andreas: 0.1.45 read the cars
            # with its own parser, but the live counts here stayed empty -> no
            # live points, no auto caution, all points at the session end)
            di = self._driver_info() or {}
            by_idx = {r["car_idx"]: r for r in raw}
            # These DriverInfo counts are NOT reset when a new session starts
            # (WCT The Bend 2026-10-27, not admin: at the green of quali,
            # warmup and race every car got the PREVIOUS session's final count
            # logged as a fresh incident). The values seen at a session change
            # are a baseline for that session; once any car reads below its
            # baseline, iRacing has reset them and the baseline is dropped.
            if session_num != self._di_session:
                first = self._di_session is None
                self._di_session = session_num
                self._di_base = {} if first else None   # None = take next read
            if self._di_base:
                for d in di.get("Drivers", []) or []:
                    try:
                        v = max(int(d.get("TeamIncidentCount", -1) or 0),
                                int(d.get("CurDriverIncidentCount", -1) or 0))
                        if 0 <= v < self._di_base.get(int(d.get("CarIdx", -1)), 0):
                            self._di_base = {}   # iRacing reset them
                            break
                    except (TypeError, ValueError):
                        continue
            base = self._di_base
            seen: dict[int, int] = {}
            for d in di.get("Drivers", []) or []:
                try:
                    idx = int(d.get("CarIdx", -1))
                    if idx < 0 or d.get("CarIsPaceCar") in (1, "1"):
                        continue
                    team = int(d.get("TeamIncidentCount", -1) or 0)
                    cur = int(d.get("CurDriverIncidentCount", -1) or 0)
                except (TypeError, ValueError):
                    continue
                best = max(team, cur)
                seen[idx] = best
                if base and best >= 0:
                    best -= base.get(idx, 0)
                if best >= 0 and best > totals.get(idx, -1):
                    totals[idx] = best
                row = by_idx.get(idx)
                if row is None:
                    row = by_idx[idx] = {"car_idx": idx, "incidents": None,
                                         "laps": None}
                    raw.append(row)
                row["team_inc"] = team
                row["driver_inc"] = cur
            if base is None:
                # first read of a new session: its baseline, nothing counted
                self._di_base = {i: v for i, v in seen.items() if v > 0}
                for i in self._di_base:
                    if totals.get(i, 0) == self._di_base[i]:
                        totals[i] = 0   # the stale value went into totals above
            self._note_inc_debug(session_num, cur_session, raw)
            if not in_replay:
                proof = self.admin.points(
                    now, session_num, state_id,
                    self._g("SessionTimeRemain", None), self._my_idx(), seen)
                if proof and self.admin.confirm("live incident points arrive"):
                    self._note("ADMIN confirmed: iRacing sends the incident "
                               "points of other cars live")
            for idx, delta, total in self.official.update(session_num, totals):
                out.append(IncidentEvent(car_idx=idx, points=delta,
                                         kind="incident", lap=laps.get(idx, 0),
                                         source="points", total=total))
            # cars without a result row yet keep their last known total
            self._totals = dict(self.official.totals)
        # behaviour - never from replay footage
        if not in_replay:
            surf = self._g("CarIdxTrackSurface", []) or []
            pct = self._g("CarIdxLapDistPct", []) or []
            rows = []
            for c in cars:
                i = c.car_idx
                rows.append((i, float(pct[i]) if i < len(pct) else -1.0,
                             int(surf[i]) if i < len(surf) else -1,
                             c.on_pit_road))
            for d in self.detector.update(t, session_num, state_id == 4, rows,
                                          track_km * 1000.0):
                self.admin.seen(now, d.kind, d.car_idx, self._my_idx())
                out.append(IncidentEvent(car_idx=d.car_idx, points=0,
                                         kind=d.kind, lap=laps.get(d.car_idx, 0),
                                         other_car_idx=d.other_car_idx,
                                         source="detected", text=d.text))
        return out

    def _note_inc_debug(self, session_num: int, cur_session: dict,
                        raw: list) -> None:
        """What iRacing really sent - for /api/incidents/debug."""
        di = self._driver_info() or {}
        me = int(di.get("DriverCarIdx", -1) if di.get("DriverCarIdx")
                 is not None else -1)
        names = {int(d.get("CarIdx", -1)): (str(d.get("CarNumber", "")),
                                            str(d.get("UserName", "")))
                 for d in di.get("Drivers", []) or []}
        for r in raw:
            r["number"], r["driver"] = names.get(r["car_idx"], ("", ""))
        self.inc_debug = {
            "session_num": session_num,
            "session_type": cur_session.get("SessionType"),
            "session_info_update": self._g("SessionInfoUpdate", None),
            "my_car_idx": me,
            "my_name": names.get(me, ("", ""))[1],
            "result_rows": len(raw),
            "cars_with_points": sum(
                1 for r in raw if max(r["incidents"] or 0, r.get("team_inc") or 0,
                                      r.get("driver_inc") or 0) > 0),
            "rows": raw,
            "baseline": {str(k): v for k, v in self.official.totals.items()},
        }

    def _read_weather(self) -> Weather:
        return Weather(
            air_temp=float(self._g("AirTemp", 0.0) or 0.0),
            track_temp=float(self._g("TrackTempCrew", 0.0) or 0.0),
            humidity=float(self._g("RelativeHumidity", 0.0) or 0.0),
            wind_ms=float(self._g("WindVel", 0.0) or 0.0),
            skies={0: "Clear", 1: "Partly Cloudy", 2: "Mostly Cloudy",
                   3: "Overcast"}.get(int(self._g("Skies", 0) or 0), "Clear"),
            precipitation=float(self._g("Precipitation", 0.0) or 0.0),
            is_wet=bool(self._g("WeatherDeclaredWet", False)),
            track_wetness={1: "Dry", 2: "Mostly Dry", 3: "Very Lightly Wet",
                           4: "Lightly Wet", 5: "Moderately Wet", 6: "Very Wet",
                           7: "Extremely Wet"}.get(
                int(self._g("TrackWetness", 1) or 1), "Dry"),
        )

    # -- cameras -----------------------------------------------------------

    def camera_info(self) -> Optional[dict]:
        """Camera groups of the loaded track + what is on screen now."""
        if self._ir is None or not self._ir.is_connected:
            return None
        now = time.monotonic()
        cache = getattr(self, "_cam_cache", None)
        if cache is None or now - cache[0] > 2.0:
            raw = (self._g("CameraInfo", {}) or {}).get("Groups", []) or []
            cache = (now, raw)
            self._cam_cache = cache
        raw = cache[1]
        groups = [{"num": int(g.get("GroupNum", -1)),
                   "name": str(g.get("GroupName", ""))}
                  for g in raw if int(g.get("GroupNum", -1)) >= 0]
        groups = [g for g in groups if "scenic" not in g["name"].lower()]
        car_idx = int(self._g("CamCarIdx", -1) or -1)
        number = ""
        for d in (self._driver_info() or {}).get("Drivers", []) or []:
            if int(d.get("CarIdx", -2)) == car_idx:
                number = str(d.get("CarNumber", ""))
        return {"groups": groups, "raw_groups": raw,
                "group": int(self._g("CamGroupNumber", 0) or 0),
                "car_idx": car_idx, "car_number": number}

    # -- race-control commands ---------------------------------------------

    def send_command(self, command: str, **params) -> str:
        """Execute a command against iRacing.

        Camera and replay commands use real SDK broadcast messages.  Admin
        actions (FCY, black flags, pit open / close ...) are iRacing chat
        commands - the engine sends them with ``send_chat``.
        """
        if self._ir is None or not self._ir.is_connected:
            return "iRacing not connected"
        cmd = command.lower()
        try:
            if cmd == "cam_car" and "number" in params:
                info = self.camera_info() or {}
                grp = pick_cam_group(info.get("raw_groups", []),
                                     int(info.get("group", 1) or 1))
                self._ir.cam_switch_num(str(params["number"]), grp, 0)
                return f"Camera on car #{params['number']}"
            if cmd == "cam_group":
                info = self.camera_info() or {}
                grp = int(params.get("group", 0))
                names = {g["num"]: g["name"] for g in info.get("groups", [])}
                if grp not in names:
                    return f"no camera group {grp}"
                number = info.get("car_number") or "1"
                self._ir.cam_switch_num(str(number), grp, 0)
                return f"Camera {names[grp]}"
            if cmd == "replay_live":
                self._ir.replay_search(irsdk.ReplaySearchMode.to_end)
                self._ir.replay_set_play_speed(1)
                return "Replay set to live"
            if cmd == "replay_event":
                return self._start_replay(params)
        except Exception as exc:                  # pragma: no cover
            return f"command failed: {exc}"

        # Admin actions are chat commands: Engine.to_iracing -> send_chat.
        return f"command '{command}' acknowledged (logged only)"

    def _start_replay(self, params: dict) -> str:
        if self._replay_busy:
            return "a replay jump is already running"
        try:
            session_num = int(params.get("session_num", self._session_num))
            t_event = float(params["sim_time"])
        except (KeyError, TypeError, ValueError):
            return "replay: no time for this incident"
        number = str(params.get("number", "") or "")
        preroll = float(params.get("preroll", REPLAY_PREROLL_S) or REPLAY_PREROLL_S)
        self._replay_busy = True
        threading.Thread(target=self._replay_worker,
                         args=(session_num, t_event, number, preroll),
                         daemon=True).start()
        return (f"replay of #{number or '?'} from "
                f"{max(0.0, t_event - preroll):.0f}s")

    def _replay_worker(self, session_num: int, t_event: float, number: str,
                       preroll: float) -> None:
        """Seek -> WAIT until iRacing is there -> camera -> play 1x.

        A jump into another session takes iRacing ~2.5 s; switching the camera
        and pressing play before it landed left the replay stuck (found with
        the highlight runner, 2026-10-21).  One retry, then give up."""
        ir = self._ir
        target_ms = replay_target(t_event, preroll)
        try:
            # PAUSE first: a seek sent straight from the live picture is
            # often ignored by iRacing (dashboard + highlight runner both
            # pause first; without it the replay never started, 27.10.)
            ir.replay_set_play_speed(0, False)
            time.sleep(0.1)
            landed = False
            for _attempt in range(2):
                ir.replay_search_session_time(session_num, target_ms)
                t_end = time.monotonic() + 6.0
                while time.monotonic() < t_end:
                    time.sleep(0.2)
                    try:
                        if (int(ir["SessionNum"]) == session_num and
                                abs(float(ir["SessionTime"]) * 1000 - target_ms)
                                < 3000):
                            landed = True
                            break
                    except Exception:
                        pass
                if landed:
                    break
            if not landed:
                self._note(
                    f"Replay jump did not land: wanted session {session_num} "
                    f"at {target_ms / 1000:.0f}s, iRacing is at session "
                    f"{self._g('SessionNum', '?')} "
                    f"{float(self._g('SessionTime', 0) or 0):.0f}s (is the "
                    "replay recorded that far back?)")
                with contextlib.suppress(Exception):
                    ir.replay_search(irsdk.ReplaySearchMode.to_end)
                    ir.replay_set_play_speed(1, False)
                return
            if number:
                groups = (self._g("CameraInfo", {}) or {}).get("Groups", []) or []
                group = pick_cam_group(groups,
                                       int(self._g("CamGroupNumber", 0) or 0))
                ir.cam_switch_num(number, group, 0)
                time.sleep(0.3)
            ir.replay_set_play_speed(1, False)
        except Exception as exc:                  # pragma: no cover
            self._note(f"Replay failed: {exc}")
        finally:
            self._replay_busy = False

    def drain_command_log(self) -> list[str]:
        with self._log_lock:
            out = self._command_log[:]
            self._command_log.clear()
        return out

    def _note(self, line: str) -> None:
        with self._log_lock:
            self._command_log.append(line)

    # -- chat commands into iRacing (step 2) --------------------------------

    def _open_chat(self) -> None:
        self._ir.chat_command(1)                # ChatCommandMode.begin_chat

    def _run_macro(self, n: int) -> None:
        self._ir.chat_command_macro(n)

    # -- a caution that does not come (0.1.51) -------------------------------

    def _leader_lap(self) -> int:
        """Highest CarIdxLap of the cars in the world (1 = first race lap)."""
        laps = self._g("CarIdxLap", []) or []
        surf = self._g("CarIdxTrackSurface", []) or []
        pace = {int(d.get("CarIdx", -1)) for d in
                (self._driver_info() or {}).get("Drivers", []) or []
                if d.get("CarIsPaceCar") in (1, "1")}
        return max((int(lap) for i, lap in enumerate(laps)
                    if i not in pace and i < len(surf) and int(surf[i]) >= 0),
                   default=0)

    def _racing_now(self) -> bool:
        return ("RACE" in self._session_type
                and int(self._g("SessionState", 0) or 0) == 4)

    def _yellow_goes_on(self) -> bool:
        """More than the normal tries?  Only for a caution called in the
        leader's first lap."""
        y = self._yellow
        return bool(y and y["lap"] < 2 and self._racing_now()
                    and time.monotonic() - y["t"] < YELLOW_MAX_S
                    and y["lap2"] < YELLOW_LAP2_TRIES)

    def _yellow_gave_up(self) -> None:
        if self._yellow:
            self._yellow.update(state="failed", t_end=time.monotonic())
        self._yellow_failed = True

    def _check_yellow(self) -> None:
        y = self._yellow
        if not y:
            return
        now = time.monotonic()
        if self._chat_effect("yellow", -1):
            # a waiting retry still writes its own "came late" line
            self._yellow = None
        elif y["state"] == "failed":
            if now - y["t_end"] > YELLOW_ALERT_S:
                self._yellow = None
        elif y["race"] and not self._racing_now():
            self._note("Caution: the race is not running any more - "
                       "no further !yellow")
            self._drop_yellow()
        elif y["lap"] < 2 and not y["line"] and self._leader_lap() >= 2:
            y["line"] = True
            for c in self._chat_later:
                if c["kind"] == "yellow":
                    c["due"] = min(c["due"], now + 1.0)

    def _drop_yellow(self) -> None:
        self._chat_later = [c for c in self._chat_later if c["kind"] != "yellow"]
        self._chat_checks = [c for c in self._chat_checks if c["kind"] != "yellow"]
        self._yellow = None

    def stop_yellow(self) -> str:
        if not self._yellow:
            return "no caution is being called"
        self._drop_yellow()
        self._note("Caution: stopped by hand - no further !yellow")
        return "no further !yellow"

    def take_yellow_failed(self) -> bool:
        out, self._yellow_failed = self._yellow_failed, False
        return out

    def yellow_status(self) -> Optional[dict]:
        """For the red band: None, or a caution that was called and is not
        out after the first two tries / after giving up."""
        y = self._yellow
        if not y or (y["state"] == "trying" and y["failed"] < 2):
            return None
        return {"state": y["state"], "tries": y["failed"]}

    def send_chat(self, text: str, method: str = "post",
                  char_delay_ms: float = 6, verify: Optional[tuple] = None,
                  retry: int = 0) -> str:
        """Type ``text`` into the iRacing chat (background thread).
        ``verify`` = (kind, car_idx): afterwards the flag bits tell whether
        iRacing really did it (kinds: black, dq, eol, waveby, clear,
        yellow)."""
        if self._ir is None or not self._ir.is_connected:
            return "iRacing not connected"
        test = self._admin_test
        if test and not test.done and verify and verify[1] == test.car:
            if test.stage != "watch":
                return "admin test with this car is running - try again in a moment"
            test.done = True          # a real command: hands off this car
        if verify and not retry and verify[0] in ("black", "dq", "clear", "yellow"):
            # a new penalty / clear for the car replaces a waiting retry
            self._chat_later = [c for c in self._chat_later
                                if c["car"] != verify[1]]
        if verify and verify[0] == "yellow" and not retry:
            self._yellow = {"state": "trying", "t": time.monotonic(),
                            "lap": self._leader_lap(), "failed": 0, "lap2": 0,
                            "line": False, "race": self._racing_now()}
            self._yellow_failed = False
        if verify:
            # the state BEFORE the command: only a change counts as done
            # (2026-10-27: #11's EOL bit was already set, iRacing answered
            # "Can't set EOL when not under caution" and we said confirmed)
            try:
                before = self._chat_effect(verify[0], verify[1])
            except Exception:
                before = None
            self._chat_verify[text] = (verify[0], verify[1], before,
                                       method, char_delay_ms, retry)
        if verify and verify[0] == "yellow" and self.yellow_macro \
                and retry % 2 == 0:
            # macro and typing take turns: two different ways into iRacing
            self._chat.send(text, f"macro:{self.yellow_macro}", 0)
        elif retry:
            self._chat.send(text, method, max(char_delay_ms, CHAT_RETRY_DELAY_MS),
                            open_wait=CHAT_RETRY_OPEN_S)
        else:
            self._chat.send(text, method, char_delay_ms)
        return f"to iRacing: {text}"

    # -- is this account admin? (admincheck.py) ------------------------------

    def _my_idx(self) -> int:
        try:
            return int((self._driver_info() or {}).get("DriverCarIdx", -1))
        except (TypeError, ValueError):
            return -1

    def admin_status(self) -> dict:
        test = self._admin_test
        state = self.admin.state
        if test and test.asking and (state != "yes" or self.admin.by_hand):
            state = "ask"
        elif test and test.result is None and not test.asking:
            state = "testing"
        return {"state": state, "why": self.admin.why,
                "race": "RACE" in self._session_type}

    def answer_admin_test(self, ok: bool) -> str:
        if not (self._admin_test and self._admin_test.asking):
            return "Admin test: no question open"
        self._admin_test.asking = False
        self._admin_test.result = bool(ok)
        self.admin.answer(bool(ok))
        return ("ADMIN confirmed by hand: the test command was answered in the "
                "iRacing chat" if ok else "Admin test: answer missing - this PC "
                "is probably NOT admin, or the chat does not reach iRacing")

    def start_admin_test(self, car_idx: Optional[int], method: str = "post",
                         char_delay_ms: float = 6) -> str:
        """Practice only: !black for one car (default: our own), flag seen?,
        !clear.  Returns what the button says."""
        if self._ir is None or not self._ir.is_connected:
            return "Admin test: iRacing not connected"
        if self._admin_test and not self._admin_test.done \
                and self._admin_test.stage != "watch":
            return "Admin test is already running"
        if self._in_replay:
            return "Admin test: go LIVE first (iRacing shows a replay)"
        if not any(k in self._session_type for k in ("PRACTICE", "TEST", "WARM")):
            return ("Admin test only in practice / warmup - a black flag in "
                    f"{self._session_type or 'this session'} would hurt the driver")
        idx = self._my_idx() if car_idx is None else int(car_idx)
        drv = next((d for d in (self._driver_info() or {}).get("Drivers", []) or []
                    if str(d.get("CarIdx")) == str(idx)
                    and d.get("CarIsPaceCar") not in (1, "1")), None)
        surf = self._g("CarIdxTrackSurface", []) or []
        if drv is None or not 0 <= idx < len(surf) or int(surf[idx]) < 0:
            return ("Admin test needs a car that is in the car / on track - "
                    "select one in the timing list")
        num = str(drv.get("CarNumber", "")).strip().strip('"')
        if not num:
            return "Admin test: this car has no number"
        flags = self._g("CarIdxSessionFlags", []) or []
        if idx < len(flags) and int(flags[idx]) & (FLAG_BLACK | FLAG_DQ):
            return f"Admin test: #{num} already has a black flag - take another car"
        if self._chat_verify or self._chat_checks or any(
                c["car"] == idx for c in self._chat_later):
            return "Admin test: another command is still running - try again"

        def send(text: str, slow: bool) -> None:
            self._chat.send(text, method,
                            max(char_delay_ms, CHAT_RETRY_DELAY_MS)
                            if slow else char_delay_ms,
                            open_wait=CHAT_RETRY_OPEN_S if slow else 0.25)
        self._admin_test = AdminTest(
            num, idx, time.monotonic(), send,
            lambda: bool(self._chat_effect("black", idx)), self._note)
        return f"Admin test with #{num} started - result in a few seconds"

    def _check_admin(self) -> None:
        now = time.monotonic()
        if self.admin.tick(now):
            self._note(f"Admin? {self.admin.why} - this PC is probably NOT "
                       f"admin of the session")
        test = self._admin_test
        if not test or test.done:
            return
        if not any(k in self._session_type for k in ("PRACTICE", "TEST", "WARM")) \
                and test.stage == "watch":
            test.done = True          # real penalties now: hands off
            return
        test.tick(now)
        if test.result is True:
            self.admin.confirm(f"admin test with #{test.number} passed")
        elif test.result is False and test.error:
            self.admin.doubt(f"admin test with #{test.number} failed")

    def _chat_busy(self) -> bool:
        """A ! command is typed / not yet seen in the telemetry / waiting
        for a retry: chat messages wait."""
        test = self._admin_test
        # a long wait for a caution (0.1.51) lets the messages through between
        # the tries - only the seconds before the next one stay quiet
        now = time.monotonic()
        later = any(c["kind"] != "yellow" or int(c["retry"]) < CHAT_LATER["yellow"][1]
                    or c["due"] - now < 5.0 for c in list(self._chat_later))
        return bool(self._chat_verify or self._chat_checks or later
                    or (test and not test.done and test.stage != "watch"))

    def _chat_done(self, text: str, ok: bool, info: str) -> None:
        test = self._admin_test
        if test and test.owns(text):
            test.typed(text, ok, info)
            return
        verify = self._chat_verify.pop(text, None)
        if not ok:
            self._note(f"NOT sent to iRacing: {text} - {info}")
            if verify and verify[0] == "yellow":
                # not even typed: counts as a failed try, goes on trying
                self._chat_checks.append({"text": text, "kind": "yellow",
                                          "car": -1, "until": 0.0,
                                          "method": verify[3], "delay": verify[4],
                                          "retry": verify[5]})
            return
        if verify:
            kind, car, before, method, delay, retry = verify
            if kind in ("eol", "waveby") and not self._chat_effect("yellow", -1):
                self._note(f"Sent to iRacing: {text} - iRacing only accepts "
                           f"this under a full course caution (none is out)"
                           f" {self._flag_info(car)}")
                return
            if before:
                self._note(f"Sent to iRacing: {text} - cannot confirm, the "
                           f"car already showed that state before")
                return
            self._chat_checks.append({"text": text, "kind": kind, "car": car,
                                      "until": time.monotonic() + CHAT_VERIFY_S,
                                      "method": method, "delay": delay,
                                      "retry": retry})
        else:
            self._note(f"Sent to iRacing chat: {text}")

    def _chat_effect(self, kind: str, car: int) -> Optional[bool]:
        """Is the commanded state visible in the telemetry?"""
        if kind == "yellow":
            return bool(int(self._g("SessionFlags", 0) or 0) & CAUTION_BITS)
        flags = self._g("CarIdxSessionFlags", []) or []
        pace = self._g("CarIdxPaceFlags", []) or []
        f = int(flags[car]) if 0 <= car < len(flags) else 0
        p = int(pace[car]) if 0 <= car < len(pace) else 0
        if kind == "black":
            return bool(f & FLAG_BLACK)
        if kind == "dq":
            return bool(f & FLAG_DQ)
        if kind == "eol":
            return bool(p & PACE_EOL)
        if kind == "waveby":
            return bool(p & PACE_WAVED)
        if kind == "clear":
            return not (f & (FLAG_BLACK | FLAG_DQ)) and not (p & PACE_EOL)
        return None

    def _flag_info(self, car: int) -> str:
        """Raw bits for the log, so a refusal can be read afterwards."""
        try:
            flags = self._g("CarIdxSessionFlags", []) or []
            pace = self._g("CarIdxPaceFlags", []) or []
            f = int(flags[car]) if 0 <= car < len(flags) else 0
            p = int(pace[car]) if 0 <= car < len(pace) else 0
            sf = int(self._g("SessionFlags", 0) or 0)
            return f"[session 0x{sf:x}, car 0x{f:x}, pace 0x{p:x}]"
        except Exception:
            return ""

    def _check_chat(self) -> None:
        now = time.monotonic()
        if self._chat_later:
            later = []
            for c in self._chat_later:
                if now < c["due"]:
                    later.append(c)
                elif self._chat_effect(c["kind"], c["car"]):
                    self._note(f"iRacing confirmed: {c['text']} (the "
                               f"{'caution' if c['kind'] == 'yellow' else 'flag'} "
                               f"came late, before try {int(c['retry']) + 1})")
                elif (c["kind"] == "black" and not c.get("cleared")
                        and _clear_for(c["text"])):
                    # 2026-10-29: #96 and #23 - every !black failed (#23: not
                    # even a chat reply), a !clear by hand and the !black ~10 s
                    # later worked both times.  The car shows no black flag
                    # (checked just above), so the clear takes nothing visible
                    clear = _clear_for(c["text"])
                    self._note(f"Black flag still missing: {clear} first, "
                               f"{c['text']} {CHAT_CLEAR_GAP_S:.0f} s later "
                               f"(try {int(c['retry']) + 1})")
                    self._chat.send(clear, c.get("method") or "post",
                                    max(float(c.get("delay") or 6),
                                        CHAT_RETRY_DELAY_MS),
                                    open_wait=CHAT_RETRY_OPEN_S)
                    later.append(dict(c, cleared=True,
                                      due=now + CHAT_CLEAR_GAP_S))
                else:
                    self.send_chat(c["text"], c.get("method") or "post",
                                   float(c.get("delay") or 6),
                                   (c["kind"], c["car"]), retry=int(c["retry"]))
            self._chat_later = later
        if not self._chat_checks:
            return
        keep = []
        retry = []
        for c in self._chat_checks:
            done = self._chat_effect(c["kind"], c["car"])
            if c["kind"] == "yellow" and not done and now > c["until"] \
                    and self._yellow:
                self._yellow["failed"] += 1
                if self._leader_lap() >= 2:
                    self._yellow["lap2"] += 1
            if done:
                if c["kind"] in ("black", "dq"):
                    self.admin.confirm(f"iRacing accepted {c['text']}")
                self._note(f"iRacing confirmed: {c['text']}"
                           + (f" (try {int(c['retry']) + 1}, typed slower)"
                              if c.get("retry") else ""))
            elif (now > c["until"] and not c.get("retry")
                    and c["kind"] in CHAT_RETRY_KINDS):
                # 2026-10-29 Le Mans AI test: 9 of 14 DTs answered "was black
                # flagged" but never reached the car; none of them was served
                # later and a DT given while one is open was not owed twice ->
                # typing it once more cannot double a penalty
                self._note(f"No {_what_missing(c['kind'])} yet: {c['text']} - "
                           f"typing it once more, slower {self._flag_info(c['car'])}")
                retry.append(c)
            elif (now > c["until"] and c["kind"] in CHAT_LATER
                    and (int(c.get("retry") or 0) + 1 < CHAT_LATER[c["kind"]][1]
                         or (c["kind"] == "yellow" and self._yellow_goes_on()))):
                # 2026-10-29 (Robert Nash #96, Tyler #30): both tries failed,
                # the same command typed by hand a minute later did work
                # (#128 earlier) -> keep trying every 30 s for ~2 minutes
                # (not a caution: one 2 minutes late is not wanted)
                n = int(c.get("retry") or 0) + 1
                gap, tries = CHAT_LATER[c["kind"]]
                self._note(f"No {_what_missing(c['kind'])} after {n} tries: "
                           f"{c['text']} - trying again in "
                           f"{gap:.0f} s (try {n + 1} of {tries})"
                           + (", then on into the leader's lap 2"
                              if c["kind"] == "yellow" and n < tries
                              and self._yellow_goes_on() else "")
                           + f" {self._flag_info(c['car'])}"
                           if n < tries else
                           f"No caution after {n} tries: {c['text']} - going on "
                           f"every {gap:.0f} s until the leader is in lap 2 "
                           f"(try {n + 1}) {self._flag_info(c['car'])}")
                self._chat_later.append(dict(c, retry=n, due=now + gap))
            elif now > c["until"]:
                if c["kind"] == "yellow":
                    self._note(f"NO caution after {int(c.get('retry') or 0) + 1} "
                               f"tries: {c['text']} - check the iRacing chat "
                               f"(are full course cautions on in this session?) "
                               f"{self._flag_info(c['car'])}")
                    self._yellow_gave_up()
                    continue
                if c["kind"] in ("black", "dq"):
                    # 2026-10-29 Le Mans: iRacing answered "David LoVecchio (#2)
                    # was black flagged." 5x, the car never got the flag nor
                    # served it - the admin rights were fine (#14 worked)
                    what = "black flag" if c["kind"] == "black" else "DQ"
                    n = int(c.get("retry") or 0) + 1
                    self.admin.doubt(f"{c['text']} had no effect")
                    self._note(f"NO {what} at the car after "
                               f"{f'{n} tries' if c.get('retry') else f'{CHAT_VERIFY_S:.0f} s'}: "
                               f"{c['text']} - iRacing may have answered in the "
                               f"chat (\"was black flagged\") without giving it. "
                               f"Check the car; if it has no flag, give the "
                               f"penalty again. (No reply at all in the chat = "
                               f"this PC is not admin of the session.) "
                               f"{self._flag_info(c['car'])}")
                    continue
                if c["kind"] == "waveby":
                    # 2026-10-29 Le Mans short caution: all 7 wave-bys showed
                    # pace 0x0 for 6 s, yet the cars drove past the field
                    # (Thomas: "they are overtaking") - the bit is no proof
                    self._note(f"Sent to iRacing: {c['text']} - no wave-around "
                               f"bit seen (iRacing often does not show it); "
                               f"check that the car drives past the field "
                               f"{self._flag_info(c['car'])}")
                    continue
                why = ("EOL needs a full course caution" if c["kind"] == "eol"
                       else "wave-by needs a full course caution and the car "
                       "lined up in the pace field (not in the pits, not "
                       "already at the end)" if c["kind"] == "waveby" else
                       "is this PC admin of the session? (else try chat "
                       "method 'focus')")
                self._note(f"iRacing did NOT confirm after "
                           f"{CHAT_VERIFY_S:.0f} s: {c['text']} - {why} "
                           f"{self._flag_info(c['car'])}")
            else:
                keep.append(c)
        self._chat_checks = keep
        for c in retry:
            self.send_chat(c["text"], c.get("method") or "post",
                           float(c.get("delay") or 6), (c["kind"], c["car"]),
                           retry=1)


_NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")


def _scalar(v: str):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1]
    if _NUM_RE.match(v):
        return float(v) if "." in v else int(v)
    if re.match(r"^0x[0-9a-fA-F]+$", v):
        return int(v, 16)
    return v


def parse_driver_info(text: str) -> dict:
    """Tolerant reader of iRacing's DriverInfo block: 'Key: value' maps and
    '- ' list items by indentation, every value taken literally (no YAML
    syntax), numbers as numbers.  Enough for the flat DriverInfo layout."""
    root: dict = {}
    # stack of (indent, container)
    stack: list = [(-1, root)]
    pending_key = None          # key whose value is the next nested block
    for line in text.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        body = line.strip()
        item = body.startswith("- ")
        if item:
            body = body[2:]
        while len(stack) > 1:
            ind, cont = stack[-1]
            if indent < ind or (isinstance(cont, list) and indent == ind
                                and not item):
                stack.pop()
            else:
                break
        parent = stack[-1][1]
        if pending_key is not None:
            pk, pd, pind = pending_key
            pending_key = None
            if indent > pind or item:
                new = [] if item else {}
                pd[pk] = new
                stack.append((indent, new))
                parent = new
        if item:
            if not isinstance(parent, list):
                continue
            d: dict = {}
            parent.append(d)
            stack.append((indent + 2, d))
            parent = d
        if not isinstance(parent, dict):
            continue
        key, sep, val = body.partition(":")
        if not sep:
            continue
        key, val = key.strip(), val.strip()
        if val == "":
            parent[key] = None
            pending_key = (key, parent, indent)
        else:
            parent[key] = _scalar(val)
    out = root.get("DriverInfo")
    return out if isinstance(out, dict) else root
