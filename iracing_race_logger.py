"""
iRacing Race Logger
-------------------
Standalone background script that records an entire race session as a
machine-readable log file. One event per line (JSONL — newline-
delimited JSON), so the file can be appended to live and parsed later
in Excel / jq / Python without reading the whole thing.

Requirements:  pip install pyirsdk flask requests
Run:           python iracing_race_logger.py
Open:          http://localhost:5009    (status page + download link)

What's captured per session:
  - session_start  — track, session type, drivers list (iRating /
                     license / team / car), weather at the start
  - lap            — every lap completion by every driver: lap
                     number, lap time, position at S/F, gap to
                     leader, pit flag, best-lap-so-far. For the LOCAL
                     player's car the lap also carries tire_temps and a
                     `fuel` block (level, level_pct, used_this_lap,
                     avg_per_lap, laps_remaining_est, use_per_hour).
                     iRacing only broadcasts tire/fuel telemetry for the
                     local car, so these are absent for spectated drivers.
  - setup          — the setup file the LOCAL car is running (name,
                     whether it was edited in the garage since loading,
                     load type, UpdateCount). Written once at the start
                     and again on every change, so a practice evening
                     shows which setup produced which run.
  - pit            — every pit-road visit per driver (entry lap,
                     duration, running stop count). For the LOCAL car it
                     also carries what iRacing only publishes in the box:
                     `tire_wear_in` / `tire_wear_out` (percent tread
                     remaining per tire, three strips each), the raw
                     `tire_wear_samples` of the stop, a per-corner
                     `tires` block (changed / fresh / wear in+out),
                     `tires_changed`, `left_on_fresh`, and the queued
                     `service` (tire corners, fuel, tearoff, fast repair,
                     compound).
  - incident       — DETECTED spins / contacts, fetched from the
                     dashboard's /incidents feed (port 5000); deduped,
                     so the same incident is never written twice. Absent
                     when the dashboard isn't running.
                     The LOCAL car (the driver running the logger) is
                     told apart by its own motion instead
                     (local_incidents.py, source "local"): incident_type
                     wall_contact / collision (+ with_car_number) /
                     lost_control (spin) / off_track / points_only, with
                     `points` (0 = a 0x contact), peak_g, slip_deg,
                     speed_kmh. From points alone (other cars, no
                     dashboard) a +2 is "spin_or_contact".
  - penalty        — also `slowdown` (furled black flag); `penalty_end`
                     with duration_s when it comes down.
  - inc            — OFFICIAL iRacing incident POINTS: one event each
                     time a car's count changes (delta + new total +
                     lap). Read straight from iRacing, so it needs no
                     other overlay running. This is the timeline a
                     drive-through rule is judged on.
  - inc_snapshot   — every car's official incident total, once a minute,
                     so the timeline survives a logger restart
  - session_end    — final classification when iRacing flips the
                     checkered (positions, laps completed, best lap,
                     incident count, finished / DNF / DQ)

Output: logs/<YYYYMMDD-HHMMSS>_<track>_<sessiontype>.jsonl
        (e.g. ..._race.jsonl, ..._practice.jsonl)

Race AND Practice sessions are logged (including hosted "Practice Only"
events, which iRacing reports as SessionType "Practice") and, since 1.5.1,
QUALIFYING (..._lone_qualify.jsonl; for the highlight video, not sent to
CLS). Warmup sessions are still skipped. Driver-of-the-Day is computed for race
sessions only.
"""

from __future__ import annotations
import json
import os
import re
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from flask import Flask, jsonify, render_template_string, send_file, abort, request

try:
    import requests  # for /incidents fetch from the dashboard
except ImportError:
    requests = None  # type: ignore
    print("[logger] WARNING: 'requests' not installed — incidents won't be "
          "logged. Run 'pip install requests' to enable.")

from iracing_sdk_base import SDKPoller, GridBaseline, setup_utf8_stdout
try:
    import irsdk as _irsdk_mod
    from local_incidents import LocalCarWatch
except Exception:                      # never stop the logger over it
    _irsdk_mod = None
    LocalCarWatch = None
setup_utf8_stdout()


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
# Base folder: next to the .py when run from source, next to the .exe when
# frozen by PyInstaller (sys._MEIPASS would be a temp dir that disappears).
if getattr(sys, "frozen", False):
    HERE = Path(sys.executable).resolve().parent
else:
    HERE = Path(__file__).resolve().parent
LOGS_DIR = HERE / "logs"
LOGS_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# CLS (league.simracing-hub.com) auto-upload
# ---------------------------------------------------------------------------
# When a driver has pasted their personal key from
# https://league.simracing-hub.com/race-logger into the setup page at
# http://localhost:5009/league, every finished race log is POSTed to the
# league site automatically. The file is ALWAYS kept locally as well — the
# upload is a convenience, never the only copy. Failed uploads stay visible
# on the setup page with a "Send again" button.
LOGGER_VERSION   = "1.5.2"
CLS_DEFAULT_URL  = "https://league.simracing-hub.com"
CLS_CONFIG_PATH  = HERE / "league_manager.json"
CLS_STATE_PATH   = LOGS_DIR / "upload_state.json"
CLS_TIMEOUT      = 120          # seconds; a big endurance log takes a while
CLS_RETRIES      = 3
CLS_RETRY_SLEEP  = 5.0
# Live pit stops: the driver's own stop (with the tread readings iRacing shows
# only to him) goes to the league site the moment the car leaves the pit lane,
# so the stream can show everybody's tires during the race. Small JSON, short
# timeout, two tries -- a lost live stop costs nothing, the full log follows.
CLS_LIVE_TIMEOUT = 10
CLS_LIVE_RETRIES = 2

_cls_lock = threading.Lock()


def cls_load_config() -> dict:
    """{'url': ..., 'token': ..., 'auto': bool}. Never raises."""
    cfg = {"url": CLS_DEFAULT_URL, "token": "", "auto": True, "live": True}
    try:
        if CLS_CONFIG_PATH.is_file():
            raw = json.loads(CLS_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg["url"]   = str(raw.get("url") or CLS_DEFAULT_URL).strip().rstrip("/")
                cfg["token"] = str(raw.get("token") or "").strip()
                cfg["auto"]  = bool(raw.get("auto", True))
                cfg["live"]  = bool(raw.get("live", True))
    except Exception as e:
        print(f"[cls] config unreadable ({e!r}) — using defaults")
    return cfg


def cls_save_config(url: str, token: str, auto: bool, live: bool = True) -> dict:
    cfg = {
        "url":   (url or CLS_DEFAULT_URL).strip().rstrip("/"),
        "token": (token or "").strip(),
        "auto":  bool(auto),
        "live":  bool(live),
    }
    try:
        CLS_CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except Exception as e:
        print(f"[cls] could not save config: {e!r}")
    return cfg


def cls_load_state() -> dict:
    try:
        if CLS_STATE_PATH.is_file():
            raw = json.loads(CLS_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
    except Exception:
        pass
    return {}


def cls_set_state(name: str, status: str, message: str) -> None:
    """status: 'ok' | 'error' | 'sending'. One entry per log file name."""
    with _cls_lock:
        state = cls_load_state()
        state[name] = {
            "status":  status,
            "message": message,
            "at":      datetime.now().isoformat(timespec="seconds"),
        }
        try:
            CLS_STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
        except Exception as e:
            print(f"[cls] could not save upload state: {e!r}")


def cls_ping(url: str = "", token: str = "") -> tuple[bool, str]:
    """Validate the key. Returns (ok, human message)."""
    cfg   = cls_load_config()
    url   = (url or cfg["url"]).strip().rstrip("/")
    token = (token or cfg["token"]).strip()
    if requests is None:
        return False, "Python package 'requests' is missing (pip install requests)"
    if not token:
        return False, "No key yet — get one at " + url + "/race-logger"
    try:
        r = requests.get(
            f"{url}/api/race-log",
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
    except Exception as e:
        return False, f"Could not reach {url}: {e}"
    if r.status_code == 401:
        return False, "The league site does not know this key — copy it again from /race-logger"
    if r.status_code >= 400:
        return False, f"League site answered {r.status_code}"
    try:
        data = r.json()
    except Exception:
        return False, "Unexpected answer from the league site"
    return True, (f"Connected as {data.get('driver', 'driver')} "
                  f"({data.get('uploads', 0)} logs uploaded so far)")


def cls_upload_log(path: Path) -> tuple[bool, str]:
    """Upload one .jsonl. Blocking, with retries. Safe to call twice — the
    server recognises an identical file and does not duplicate it."""
    cfg = cls_load_config()
    if requests is None:
        msg = "Python package 'requests' is missing (pip install requests)"
        cls_set_state(path.name, "error", msg)
        return False, msg
    if not cfg["token"]:
        msg = "No key configured — open http://localhost:5009/league"
        cls_set_state(path.name, "error", msg)
        return False, msg
    if not path.is_file():
        msg = "Log file is gone"
        cls_set_state(path.name, "error", msg)
        return False, msg

    cls_set_state(path.name, "sending", "Sending to the league site…")
    last = "upload failed"
    for attempt in range(1, CLS_RETRIES + 1):
        try:
            with open(path, "rb") as fh:
                r = requests.post(
                    f"{cfg['url']}/api/race-log",
                    headers={
                        "Authorization":   f"Bearer {cfg['token']}",
                        "X-Logger-Version": LOGGER_VERSION,
                    },
                    files={"file": (path.name, fh, "application/x-ndjson")},
                    data={"client_version": LOGGER_VERSION},
                    timeout=CLS_TIMEOUT,
                )
            if r.status_code == 401:
                last = "The league site rejected the key — copy it again from /race-logger"
                break                       # retrying will not help
            try:
                data = r.json()
            except Exception:
                data = {}
            if r.ok and data.get("ok"):
                msg = data.get("message") or "Uploaded"
                cls_set_state(path.name, "ok", msg)
                print(f"[cls] {path.name}: {msg}")
                return True, msg
            last = data.get("error") or f"League site answered {r.status_code}"
            if 400 <= r.status_code < 500:
                break                       # our fault — do not hammer the server
        except Exception as e:
            last = f"{e}"
        if attempt < CLS_RETRIES:
            time.sleep(CLS_RETRY_SLEEP * attempt)

    cls_set_state(path.name, "error", last)
    print(f"[cls] {path.name}: upload failed — {last}")
    return False, last


def cls_upload_async(path: Path) -> None:
    """Fire-and-forget upload so the poll loop never blocks on the network."""
    threading.Thread(target=cls_upload_log, args=(path,), daemon=True).start()


# Outcome of the last live pit send, for the /league page.
cls_live_status: dict = {}


def cls_live_payload(meta: dict, event: dict, cust_id) -> dict:
    """What goes to /api/race-log/live: which race (SubSessionID is the id
    every driver of a hosted session shares), who, and the pit event without
    the raw in-box samples (those stay in the log file)."""
    return {
        "v": 1,
        "session": {
            "subsession_id": meta.get("subsession_id"),
            "session_id":    meta.get("session_id"),
            "session_num":   meta.get("session_num"),
            "session_name":  meta.get("session_name"),
            "track":         meta.get("track"),
        },
        "driver": {"cust_id": cust_id, "car_idx": event.get("car_idx")},
        "event": {k: v for k, v in event.items() if k != "tire_wear_samples"},
        "client_version": LOGGER_VERSION,
    }


def cls_send_live(payload: dict) -> tuple[bool, str]:
    """POST one live pit stop. Blocking; call it from a thread."""
    cfg = cls_load_config()
    if requests is None or not cfg["token"] or not cfg["live"]:
        return False, "not configured"
    last = "failed"
    for attempt in range(1, CLS_LIVE_RETRIES + 1):
        try:
            r = requests.post(
                f"{cfg['url']}/api/race-log/live",
                headers={"Authorization": f"Bearer {cfg['token']}",
                         "X-Logger-Version": LOGGER_VERSION},
                json=payload,
                timeout=CLS_LIVE_TIMEOUT,
            )
            try:
                data = r.json()
            except Exception:
                data = {}
            if r.ok and data.get("ok"):
                last = "sent"
                break
            last = data.get("error") or f"League site answered {r.status_code}"
            if 400 <= r.status_code < 500:
                break
        except Exception as e:
            last = f"{e}"
        if attempt < CLS_LIVE_RETRIES:
            time.sleep(2.0)
    ok = last == "sent"
    cls_live_status.update({
        "ok": ok, "message": last,
        "stop": (payload.get("event") or {}).get("stop_count"),
        "at": datetime.now().isoformat(timespec="seconds"),
    })
    print(f"[cls] live pit stop {'sent' if ok else 'NOT sent: ' + last}")
    return ok, last


def cls_send_live_async(payload: dict) -> None:
    cfg = cls_load_config()
    if not cfg["token"] or not cfg["live"]:
        return
    threading.Thread(target=cls_send_live, args=(payload,), daemon=True).start()


def cls_autoupload(path) -> None:
    """Called when a race log is closed. Honours the 'auto' switch."""
    if path is None:
        return
    cfg = cls_load_config()
    if not cfg["auto"] or not cfg["token"]:
        return
    print(f"[cls] sending {Path(path).name} to {cfg['url']} …")
    cls_upload_async(Path(path))

# Where to fetch the incident feed from. The dashboard publishes JSON at
# /incidents on port 5000. If the dashboard isn't running we silently
# skip incident logging — laps + classification still get recorded.
DASHBOARD_INCIDENTS_URL = "http://127.0.0.1:5000/incidents"
INCIDENT_POLL_INTERVAL  = 5.0   # seconds between fetches (laps poll faster)

# --- Weather sampling ---
# Track temperature is the one condition that moves through a long race, and
# it moves lap times with it: an evening enduro can shed 15 C between the
# green flag and the finish, which is worth more than a driver change. The
# session_start block records it once -- enough to label a race, useless for
# comparing a stint at 40 C with one at 25 C. So sample it periodically: one
# small event every WEATHER_SAMPLE_INTERVAL seconds lets the post-race tools
# put a temperature on every lap by its session clock.
# 30 s over a 24 h race is ~2900 events -- a few hundred KB, next to nothing
# beside the position stream.
WEATHER_SAMPLE_INTERVAL = 30.0  # seconds of session time between samples

# --- Team driver swaps ---
# In a team race the car keeps its CarIdx and the person in it changes.
# iRacing re-sends the session info on a swap, so DriverInfo's UserName for
# that CarIdx follows the driver actually sitting in the car. The logger used
# to read that list ONCE, when it opened the log, and every lap event for the
# rest of the race therefore carried whoever was in the car at the green flag
# -- three drivers over 7,848 laps of a 6 h race, one name. Re-reading it
# closes that: a lap is stamped with whoever is driving, and a swap is
# written down as its own event.
DRIVER_REFRESH_INTERVAL = 5.0  # seconds of session time between refreshes

# --- Incidents without the dashboard ---
# The incident feed above comes from the dashboard on port 5000. A driver
# running the standalone RaceLogger at home has no dashboard, so that poll
# never answers and the log gets NO incidents at all -- silently. Verified on
# three real CLS uploads: 0 incident events against 589 / 790 / 505 laps,
# while a log taken with the dashboard running carries 58.
#
# iRacing publishes its OWN scored incident count per driver inside
# DriverInfo.Drivers[] as CurDriverIncidentCount (TeamIncidentCount in team
# races). It ticks up exactly the way iRacing scores: +1 minor off, +2 four
# wheels off, +4 loss of control, +6 car-to-car contact. Watching it for
# jumps gives the same incidents without any dashboard.
#
# CAVEAT: in SPECTATOR mode iRacing sets the field to -1 for every car, so
# this is a no-op on a broadcast machine -- which is fine, because that is
# the machine that HAS the dashboard. It is used only when the dashboard
# feed is not answering, so the two can never double-count.
SDK_INCIDENT_INTERVAL = 1.0  # seconds of session time between checks

# --- Pit detection ---
# Below this duration in seconds we treat the pit-road event as edge-of-
# pit-lane noise rather than a real stop or drive-through.
PIT_MIN_DURATION = 2.0

# --- Flag tracking (session-wide SessionFlags bitmask) ---
# Whitelisted flag bits we care about for the race log. Skips internal
# start-state bits (StartHidden/Ready/Set/Go), test signals (Random),
# and per-car bits handled separately (Furled/Repair/Black/DQ).
SESSION_FLAG_BITS = {
    0x0001: "checkered",
    0x0002: "white",
    0x0004: "green",
    0x0008: "yellow",
    0x0010: "red",
    0x0100: "yellow_waving",
    0x0200: "one_to_green",
    0x4000: "caution",
}

# --- Penalty detection (per-car CarIdxSessionFlags bitmask) ---
# These are iRacing's authoritative signals that a penalty has been
# assessed on a specific driver. Newly-set bits emit a penalty event.
CAR_PENALTY_BITS = {
    0x0020:    "blue_flag",        # let faster car by
    0x10000:   "black_flag",       # drive-through / stop-go
    0x20000:   "disqualify",       # DQ
    0x80000:   "slowdown",         # furled black flag: slow down / warning
    0x100000:  "repair",           # mandatory repair (meatball)
}

# --- Official iRacing incident points (per car) ----------------------------
# DO NOT confuse these with the "incident" events in this log: those come
# from the dashboard's own spin/contact DETECTION (port 5000) and only
# exist when the dashboard happens to be running. The numbers race control
# judges a drive-through on are iRacing's own incident POINTS, and the only
# per-car source for them in the SDK is
#   SessionInfo.Sessions[].ResultsPositions[].Incidents
# (telemetry exposes incident counts for the LOCAL car only — there is no
# CarIdx array for them). In a team event that value is the CAR's count,
# which is exactly what a DT threshold is judged on.
#
# We emit one `inc` event per change (with the delta) plus a periodic
# `inc_snapshot` holding every car's total, so the timeline can be rebuilt
# even if the logger was started mid-race or restarted after a crash.
INC_POLL_INTERVAL     = 2.0    # seconds between ResultsPositions reads
INC_SNAPSHOT_INTERVAL = 60.0   # seconds between full inc_snapshot rows

# --- Slow-lap detection ---
# A lap > average × this is flagged as anomalous (rolling 5-lap window).
SLOW_LAP_THRESHOLD = 1.10
SLOW_LAP_HISTORY   = 5

# --- Fuel tracking (LOCAL PLAYER ONLY) ---
# iRacing broadcasts fuel telemetry (FuelLevel / FuelLevelPct /
# FuelUsePerHour) ONLY for the local player's car — there is no per-car
# fuel array, same limitation as tire temps. So fuel data is attached to
# a lap event only when that lap belongs to the driver running this PC.
# Rolling window used to average per-lap fuel consumption and to estimate
# how many laps of fuel remain.
FUEL_AVG_WINDOW = 5

# --- Tire condition, pit service and setup (LOCAL PLAYER ONLY) ---
# Johann Solowej asked for the three things a stint de-briefing cannot
# know today: what state the tires were in, which setup was driven, and
# whether the car left the box on fresh or on used rubber.
#
# iRacing publishes tread depth per tire ("LFwearL/M/R", fraction
# remaining) but only REFRESHES those values while the car sits in the
# pit box — on track they keep whatever was last measured. That is why
# this block can only be collected around a stop, and why every CHANGED
# reading during the stop is kept instead of a single snapshot: the
# SEQUENCE is what separates "worn set came off" from "fresh set went
# on". Same local-car-only limitation as tire temps and fuel: there is no
# CarIdx array for any of it, so this only ever describes the car running
# this PC.
TIRE_CORNERS = ("lf", "rf", "lr", "rr")
# A corner counts as newly fitted when its tread JUMPS UP by more than
# this many percentage points. Wear never increases on its own.
WEAR_CHANGE_EPS = 1.5
# Tread at or above this percentage is an unused set.
WEAR_FRESH_MIN = 98.0
# Distinct wear readings kept per stop. A real stop produces two or
# three; the cap is a bloat guard and keeps the LAST readings, which are
# the ones describing what went back out.
WEAR_SAMPLES_MAX = 8

# PitSvFlags bitfield — the service the driver has QUEUED in the pit box.
# Sampled DURING the stop because iRacing clears the flags again as the
# crew works, so a read at pit exit alone usually returns 0. Logged
# alongside the wear readings on purpose: the flags are the intent, the
# wear is the outcome, and they disagree whenever a tire set runs out or
# service is cut short.
PIT_SV_FLAG_BITS = {
    0x01: "lf_tire",
    0x02: "rf_tire",
    0x04: "lr_tire",
    0x08: "rr_tire",
    0x10: "fuel",
    0x20: "windshield_tearoff",
    0x40: "fast_repair",
}

# --- Live charts ---
# Stable per-driver palette used by the chart-render endpoint. Indexed
# by the driver's position in the field when sorted by car_number, so a
# given driver gets the same color all race long. Distinct, vivid hues
# that read well on the dark theme.
CHART_PALETTE = [
    "#ff6b35", "#61b4ff", "#ffd166", "#4ade80", "#a371f7",
    "#22c9e0", "#ff8888", "#84cc16", "#f97316", "#9333ea",
    "#fb923c", "#34d399", "#fbbf24", "#f472b6", "#60a5fa",
    "#fcd34d", "#a78bfa", "#f87171", "#22d3ee", "#fde047",
]
# Cap how many drivers the operator can pin to the chart at once.
# More than this gets visually crowded and the legend overflows.
CHART_MAX_SELECTED = 5


def _pct(v) -> float:
    """iRacing's percentage telemetry is a 0..1 fraction, so tread
    remaining comes back as 0.94 for 94 %. Scale it, but pass a value
    that is already a percentage through unchanged — a build that ever
    switches convention should not silently report 9400 %. (A tire with
    1.2 % tread left is indistinguishable from a 1.2 fraction and will be
    read as 120 %; at that point the tire is gone anyway.)
    """
    f = float(v)
    return round(f * 100.0, 1) if f <= 1.5 else round(f, 1)


def _mean(triple) -> float:
    """Average of a tire's inner / middle / outer strip."""
    return sum(triple) / len(triple)


def _wear_mean(sample: dict) -> float:
    """Average tread across every corner present in a wear sample. Used
    to pick the most-worn reading of a stop, i.e. what came off the car.
    """
    vals = [v for c in TIRE_CORNERS if (v := sample.get(c))]
    if not vals:
        return 1e9   # no corners -> never the "most worn" reading
    return sum(_mean(v) for v in vals) / len(vals)


def _safe_filename(s: str) -> str:
    """Trim a string into something sensible for a filename."""
    out = re.sub(r"[^A-Za-z0-9_\-]+", "_", s.strip().lower())
    return out.strip("_") or "session"


# ---------------------------------------------------------------------------
# Logger poller
# ---------------------------------------------------------------------------
class RaceLogger(SDKPoller):
    tag = "logger"
    poll_interval = 0.5  # 2 Hz — laps complete on the order of minutes

    def __init__(self):
        super().__init__()
        # Active log state. None means "not currently logging".
        self._log_path: Path | None = None
        self._log_fp = None              # file handle, line-buffered append
        self._log_session_key: tuple | None = None  # (uid, session_num)
        self._log_started_at: float = 0.0     # wall clock when log opened
        self._log_session_meta: dict = {}     # cached session-start payload

        # Per-car lap tracking.  We watch CarIdxLap; when it increments,
        # the car just crossed S/F and CarIdxLastLapTime now holds the
        # time of the lap they just completed.
        self._last_lap_seen: dict[int, int] = {}

        # Counters surfaced via /status for the live page
        self._laps_logged = 0
        self._incidents_logged = 0
        self._final_written = False
        # Per-driver running incident count. Keyed by car_idx (numeric,
        # always present in the dashboard's /incidents payload). Used to
        # be keyed by car_number, but car_number can be empty in some
        # spectator scenarios — the live monitor's "INC" column then
        # quietly stays at 0 for everyone, which is the bug we're
        # fixing here.
        self._driver_incident_count: dict[int, int] = {}   # car_idx -> count

        # OFFICIAL iRacing incident points per car, read from
        # ResultsPositions (see INC_POLL_INTERVAL). Separate from
        # _driver_incident_count above, which counts the dashboard's
        # DETECTED incidents and needs the dashboard to be running.
        self._inc_points: dict[int, int] = {}    # car_idx -> last seen total
        self._inc_last_poll = -1e9               # time.monotonic()
        self._inc_last_snapshot = -1e9           # time.monotonic()

        # Recent events for the live monitor timeline (newest first).
        # Captures lap-completion + incident events while the logger is
        # active. Bounded so it can never grow unbounded over a long race.
        self._recent_events: deque[dict] = deque(maxlen=80)

        # Overtake bookkeeping (race-scoped; reset each new race).
        # iRacing's CarIdxPosition only updates at S/F crossings, so a
        # delta vs. last-seen value tells us when a driver gained or
        # lost positions. Indirect movements (leader retires, everyone
        # behind moves up by 1) are counted too.
        #
        # IMPORTANT — these two are CUMULATIVE and stay that way. They
        # answer "how much position churn did this driver go through",
        # which is what driver_of_the_day.py scores as its `overtakes`
        # component. They are NOT the +/- column: a driver who loses a
        # place and takes it straight back adds 1 here to each counter,
        # but his +/- is back to 0. See _pos_delta() / self._grid below
        # for that number.
        self._prev_position_seen: dict[int, int] = {}   # car_idx -> CarIdxPosition
        self._overtakes_made:     dict[int, int] = {}   # car_idx -> positions gained
        self._overtakes_against:  dict[int, int] = {}   # car_idx -> positions lost

        # Starting-grid baseline for the +/- column. NET vs the grid, never
        # cumulative: pos_delta = grid_slot - current_position. Owned by
        # GridBaseline (iracing_sdk_base.py), which captures the grid once
        # per race, resets on session change, and leaves a car without a
        # baseline (→ blank cell) rather than inventing one when the logger
        # was attached mid-race.
        self._grid = GridBaseline()

        # Position-tick emission. Once per second we write a "pos" event
        # capturing every car's CarIdxLapDistPct. This is the granular
        # data render_race.py needs to animate the race afterwards —
        # without it, the lap-completion events alone are far too sparse
        # for a smooth replay. ~360 KB per 30-min race; trivial.
        self._last_pos_emit_t: float = -1e9   # session_time of last emit

        # Track/air temperature sampling -- see WEATHER_SAMPLE_INTERVAL.
        self._last_weather_emit_t: float = -1e9

        # Team driver swaps -- see DRIVER_REFRESH_INTERVAL.
        self._last_driver_refresh_t: float = -1e9

        # SDK-derived incidents -- see SDK_INCIDENT_INTERVAL.
        self._last_sdk_inc_t: float = -1e9
        self._sdk_inc_prev: dict[int, int] = {}
        # True once the dashboard feed has actually answered. While it has,
        # the SDK path stays out of the way so nothing is counted twice.
        self._dashboard_incidents_live: bool = False
        # Which source the OPEN log recorded its incidents from, written
        # once as an incident_source event so a post-race tool can tell
        # "no incidents happened" from "incidents were never measured".
        self._incident_source_written: str | None = None

        # Pit-stop tracking — entry/exit, duration, running count per car.
        # Detected via CarIdxOnPitRoad transitions (broader than the
        # InPitStall-only signal, so drive-throughs are caught too).
        self._pit_in_pit:    dict[int, bool]  = {}    # car_idx -> currently on pit road
        self._pit_entry_t:   dict[int, float] = {}    # car_idx -> session_time entered
        self._pit_entry_lap: dict[int, int]   = {}    # car_idx -> lap when entered
        self._pit_count:     dict[int, int]   = {}    # car_idx -> total stops completed
        # Duration of the most recent completed pit stop per car (seconds).
        # Used by the live drivers table and the public /share/standings
        # page to show "last pit time" without parsing the JSONL log.
        self._last_pit_duration: dict[int, float] = {}

        # Tire condition + pit service for the LOCAL car (see the
        # TIRE_CORNERS block above). Sampled every tick while the car is
        # on pit road and consumed by the pit event on exit.
        self._wear_samples: deque[dict] = deque(maxlen=WEAR_SAMPLES_MAX)
        self._wear_latest: dict | None = None   # last reading iRacing published
        self._pit_sv_seen: int = 0              # last non-zero PitSvFlags this stop
        self._pit_sv_compound: int | None = None
        self._pit_sv_fuel: float | None = None
        self._local_on_pit: bool = False
        # Setup identity of the local car (name / edited / UpdateCount),
        # so a change mid-practice emits a fresh `setup` event.
        self._setup_sig: tuple | None = None

        # Flag (session-wide) tracking. Watch SessionFlags for newly-set
        # bits we care about; emit a flag event on each transition.
        # Curated whitelist below filters out the spammy / internal bits
        # mobile-Claude was emitting.
        self._prev_session_flags: int = 0

        # Per-car flag tracking (penalty detection). BLACK / DQ / BLUE
        # bits in CarIdxSessionFlags are iRacing's authoritative signal
        # that a penalty has been assessed against a specific car.
        self._prev_car_session_flags: dict[int, int] = {}
        # When each car's slow-down (furled black) went up -> its duration.
        self._slowdown_since: dict[int, float] = {}
        # Incidents of the LOCAL car from its own motion (local_incidents.py,
        # 20 Hz thread): contact (wall / car), spin, off track, with the
        # incident points iRacing gives for them.
        self._local_watch = None
        if LocalCarWatch is not None and _irsdk_mod is not None:
            try:
                self._local_watch = LocalCarWatch(_irsdk_mod)
            except Exception as e:
                print(f"[logger] local incident watch off: {e!r}")

        # Slow-lap detection — rolling history of recent lap times per
        # driver. When a new lap is more than SLOW_LAP_THRESHOLD slower
        # than the rolling average, emit a slow_lap event. Useful as a
        # broadcast-camera hint ("driver just did something weird").
        self._lap_history: dict[int, deque[float]] = {}

        # Fuel tracking (LOCAL PLAYER ONLY — see FUEL_AVG_WINDOW note).
        # _fuel_lap_start holds the local car's fuel level captured at the
        # last S/F crossing, so the next crossing can compute fuel burned
        # on that lap. _fuel_used_history is the rolling window feeding the
        # average-per-lap and laps-remaining estimates.
        self._fuel_lap_start: float | None = None
        self._fuel_used_history: deque[float] = deque(maxlen=FUEL_AVG_WINDOW)

        # Live broadcast charts — operator picks drivers in the live
        # monitor; the OBS-source chart endpoint shows whatever's
        # currently selected. State is shared across all browsers.
        self._chart_selected: list[int] = []        # car_idx in selection order
        self._chart_type: str = "laptime"           # "laptime" | "position"
        # Full per-driver lap history kept for the duration of the race.
        # Distinct from _lap_history (the bounded slow-lap detector
        # window) because charts want every lap.
        self._chart_lap_data: dict[int, list[dict]] = {}
        # Pre-computed stable color per driver (set in _open_log).
        self._chart_colors: dict[int, str] = {}

        # Background thread for /incidents polling so we don't block
        # the main poll loop on HTTP timeouts.
        self._seen_incidents: set[tuple] = set()
        self._incident_thread = threading.Thread(
            target=self._incident_loop, daemon=True
        )
        self._incident_thread_started = False

    # ----- file lifecycle -------------------------------------------------
    def _open_log(self, session_meta: dict) -> None:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        track = _safe_filename(session_meta.get("track", "unknown"))
        config = session_meta.get("track_config", "")
        if config:
            track = f"{track}_{_safe_filename(config)}"
        # Suffix the filename with the session type so race and practice
        # logs are distinguishable at a glance. Keeping "race" logs as
        # *_race.jsonl matters: driver_of_the_day.py globs *_race.jsonl
        # first, so a practice log can never be mistaken for a race.
        stype = _safe_filename(session_meta.get("session_type", "") or "race")
        path = LOGS_DIR / f"{ts}_{track}_{stype}.jsonl"
        self._log_path = path
        self._log_fp = open(path, "a", encoding="utf-8", buffering=1)  # line-buffered
        self._log_started_at = time.time()
        self._log_session_meta = session_meta
        self._laps_logged = 0
        self._incidents_logged = 0
        self._final_written = False
        self._driver_incident_count = {}
        self._inc_points = {}
        self._inc_last_poll = -1e9
        self._inc_last_snapshot = -1e9
        self._seen_incidents.clear()
        self._last_lap_seen.clear()
        self._recent_events.clear()
        self._prev_position_seen.clear()
        self._overtakes_made.clear()
        self._overtakes_against.clear()
        self._last_pos_emit_t = -1e9
        self._last_weather_emit_t = -1e9
        self._last_driver_refresh_t = -1e9
        self._last_sdk_inc_t = -1e9
        self._sdk_inc_prev.clear()
        self._incident_source_written = None
        self._pit_in_pit.clear()
        self._pit_entry_t.clear()
        self._pit_entry_lap.clear()
        self._pit_count.clear()
        self._last_pit_duration.clear()
        self._wear_samples.clear()
        self._wear_latest = None
        self._pit_sv_seen = 0
        self._pit_sv_compound = None
        self._pit_sv_fuel = None
        self._local_on_pit = False
        self._setup_sig = None
        self._prev_session_flags = 0
        self._prev_car_session_flags.clear()
        self._slowdown_since.clear()
        self._lap_history.clear()
        self._fuel_lap_start = None
        self._fuel_used_history.clear()
        self._chart_selected.clear()
        self._chart_type = "laptime"
        self._chart_lap_data.clear()
        # Stable per-driver colors for the chart, indexed by sort-order
        # of car_number so the colors are deterministic.
        self._chart_colors = {}
        sorted_drv = sorted(session_meta.get("drivers", []),
                            key=lambda d: d.get("car_number", "ZZZ"))
        for i, d in enumerate(sorted_drv):
            self._chart_colors[d["car_idx"]] = CHART_PALETTE[i % len(CHART_PALETTE)]

        print(f"[logger] Opened {path.name}  ({session_meta.get('track')} "
              f"— {session_meta.get('session_type')})")

        # Write the session_start event
        self._emit({
            "type": "session_start",
            **session_meta,
        })

    def _close_log(self) -> None:
        if self._log_fp:
            # If we never managed to write the official session_end (e.g.
            # the user shut us down before iRacing locked the result, or
            # the session transitioned to Warmup early), drop in a
            # provisional final based on whatever ResultsPositions
            # iRacing has right now. Better than a log with no terminator.
            if not self._final_written:
                self._write_final_provisional()
            try:
                self._log_fp.flush()
                self._log_fp.close()
            except Exception:
                pass
        closed_path = self._log_path
        self._log_fp = None
        self._log_path = None
        self._log_session_key = None
        # Hand the finished race to the league site (no-op when not configured).
        if closed_path is None or "qualif" not in Path(closed_path).name.lower():
            cls_autoupload(closed_path)           # quali logs are for the highlight video only

    def stop(self) -> None:
        """Override SDKPoller.stop() so we get a chance to write the
        final classification before the base class shuts the SDK down.
        Once self.ir.shutdown() runs, ir["SessionInfo"] returns None and
        we can no longer read ResultsPositions.
        """
        if self._log_fp is not None and not self._final_written:
            self._write_final_provisional()
        if self._local_watch is not None:
            self._local_watch.stop()
        super().stop()

    def _emit(self, event: dict) -> None:
        """Write one JSON line to the active log AND remember it for the
        live monitor timeline."""
        if self._log_fp is None:
            return
        # All events get a wall-clock 't_wall' so post-race tools can
        # correlate with stream replay timestamps.
        if "t_wall" not in event:
            event["t_wall"] = datetime.now().isoformat(timespec="seconds")
        try:
            self._log_fp.write(json.dumps(event, separators=(",", ":")) + "\n")
        except Exception as e:
            print(f"[logger] write error: {e!r}")
        # Keep an in-memory copy for the live race monitor (newest first).
        # Skip the verbose session_start/end blocks — those are big and
        # the monitor renders them from a different code path.
        if event.get("type") in ("lap", "incident", "inc", "pit", "flag",
                                 "penalty", "penalty_end", "slow_lap",
                                 "driver_change"):
            self._recent_events.appendleft(event)

    # ----- iRacing read helpers ------------------------------------------
    def _build_drivers_list(self) -> list[dict]:
        info = self.ir["DriverInfo"] or {}
        out: list[dict] = []
        for d in info.get("Drivers", []) or []:
            cidx = d.get("CarIdx")
            if cidx is None:
                continue
            if d.get("CarIsPaceCar") == 1 or d.get("IsSpectator") == 1:
                continue
            out.append({
                "car_idx":    cidx,
                "car_number": d.get("CarNumber", "") or "",
                "name":       d.get("UserName", "") or "",
                "car":        d.get("CarScreenNameShort") or d.get("CarScreenName", "") or "",
                "car_class":  d.get("CarClassShortName") or "",
                "car_path":   d.get("CarPath", "") or "",
                "team":       d.get("TeamName", "") or "",
                "irating":    int(d.get("IRating") or 0),
                "license":    d.get("LicString", "") or "",
                # ids, so CLS can build the race result from this log
                # ("Aus Race-Log übernehmen") without guessing from names --
                # the SDK's UserName drops middle names / iRacing's digits.
                "cust_id":    int(d.get("UserID") or 0),
                "car_id":     int(d.get("CarID") or 0),
                "team_id":    int(d.get("TeamID") or 0),
            })
        return out

    def _detect_session_change(self) -> tuple[tuple | None, str, dict]:
        """Returns (session_key, session_type, session_meta).

        session_key is None when we're not in a real session yet.
        """
        weekend = self.ir["WeekendInfo"] or {}
        info    = self.ir["SessionInfo"] or {}
        sessions = info.get("Sessions", []) or []
        sess_num = self.ir["SessionNum"]
        uid      = weekend.get("SessionUniqueID") or weekend.get("SessionID")

        if uid is None or sess_num is None:
            return None, "", {}

        cur_session = next((s for s in sessions if s.get("SessionNum") == sess_num), None)
        if cur_session is None:
            return None, "", {}

        sess_type = (cur_session.get("SessionType") or "").lower()
        meta = {
            "track":            weekend.get("TrackDisplayName", "") or "",
            "track_config":     weekend.get("TrackConfigName", "") or "",
            "track_id":         weekend.get("TrackID"),
            # Internal iRacing track name (e.g. "monza_full") — what
            # render_race.py uses to find the matching tracks/<name>.json.
            "track_name":       (weekend.get("TrackName") or "").strip().lower(),
            "session_type":     cur_session.get("SessionType", "") or "",
            "session_name":     cur_session.get("SessionName", "") or "",
            "session_num":      sess_num,
            "session_unique_id": uid,
            # The hosted session's ids -- identical on every driver's PC and on
            # the broadcast PC, so live pit stops can be matched to one race.
            "subsession_id":    weekend.get("SubSessionID"),
            "session_id":       weekend.get("SessionID"),
            "session_laps":     cur_session.get("SessionLaps", ""),
            "session_time":     cur_session.get("SessionTime", ""),
            "drivers":          self._build_drivers_list(),
            "team_racing":      bool(weekend.get("TeamRacing")),
            "weather": {
                "track_temp_c": self.ir["TrackTempCrew"],
                "air_temp_c":   self.ir["AirTemp"],
                "skies":        self.ir["Skies"],
                "wetness":      self.ir["TrackWetness"],
            },
        }
        return (uid, sess_num), sess_type, meta

    # ----- grid baseline / net +/- ---------------------------------------
    def _update_grid_baseline(self) -> None:
        """Keep the starting-grid baseline fresh. Cheap after capture."""
        self._grid.update(self.ir)

    def _pos_delta(self, car_idx: int, position: int) -> int | None:
        """NET places gained (+) or lost (-) versus the STARTING GRID.

        grid_slot - current_position, and nothing else. It does not
        accumulate: a driver who is shuffled back one place at turn 1 and
        repasses reads 0 again, and reads 0 every subsequent time that
        same place changes hands. Returns None when this car has no known
        grid slot (late joiner, or the logger attached mid-race) so the UI
        can leave the cell blank instead of showing a made-up number.
        """
        return self._grid.delta(car_idx, position)

    # ----- overtake tracking ---------------------------------------------
    def _update_overtake_counters(self) -> None:
        """Compare each driver's current CarIdxPosition with the last one
        we saw. Position decreased → positions gained (overtake credit).
        Position increased → positions lost (overtaken).

        Note: counts indirect movement too (someone ahead retires →
        everyone behind picks up a position). That's how iRacing's own
        scoring defines "positions gained" — we match it.

        These counters are CUMULATIVE by design and feed the Driver of
        the Day "overtakes" score. The +/- column does NOT use them — see
        _pos_delta().
        """
        if self._log_fp is None:
            return
        positions = self.ir["CarIdxPosition"] or []
        for d in self._log_session_meta.get("drivers", []):
            idx = d["car_idx"]
            if idx >= len(positions):
                continue
            cur = int(positions[idx]) if positions[idx] else 0
            if cur <= 0:
                continue
            prev = self._prev_position_seen.get(idx)
            self._prev_position_seen[idx] = cur
            if prev is None or prev <= 0:
                continue
            if cur < prev:
                self._overtakes_made[idx] = (
                    self._overtakes_made.get(idx, 0) + (prev - cur)
                )
            elif cur > prev:
                self._overtakes_against[idx] = (
                    self._overtakes_against.get(idx, 0) + (cur - prev)
                )

    # ----- pit-stop detection --------------------------------------------
    def _maybe_emit_pit_events(self) -> None:
        """Watch CarIdxOnPitRoad transitions per driver.

        Entry (False -> True): record the time and lap.
        Exit  (True  -> False): emit a pit event with the duration and
        the running stop count for that driver. Stops shorter than
        PIT_MIN_DURATION are treated as edge-of-pit-lane noise and
        discarded (no event, no count increment).
        """
        if self._log_fp is None:
            return
        ir = self.ir
        on_pit_arr = ir["CarIdxOnPitRoad"] or []
        lap_arr    = ir["CarIdxLap"] or []
        t_session  = float(ir["SessionTime"] or 0.0)

        for d in self._log_session_meta.get("drivers", []):
            idx = d["car_idx"]
            if idx >= len(on_pit_arr):
                continue
            cur = bool(on_pit_arr[idx])
            prev = self._pit_in_pit.get(idx, False)
            self._pit_in_pit[idx] = cur

            if cur and not prev:
                # Just entered pit road
                self._pit_entry_t[idx] = t_session
                self._pit_entry_lap[idx] = (
                    int(lap_arr[idx]) if idx < len(lap_arr) and lap_arr[idx] else 0
                )
            elif prev and not cur:
                # Just exited pit road
                entry_t = self._pit_entry_t.pop(idx, None)
                entry_lap = self._pit_entry_lap.pop(idx, 0)
                if entry_t is None:
                    continue  # we missed the entry; skip
                duration = t_session - entry_t
                if duration < PIT_MIN_DURATION:
                    continue  # noise — car barely brushed pit lane
                self._pit_count[idx] = self._pit_count.get(idx, 0) + 1
                self._last_pit_duration[idx] = duration
                event = {
                    "type":        "pit",
                    "t_session":   round(t_session, 2),
                    "car_idx":     idx,
                    "car_number":  d["car_number"],
                    "driver":      d["name"],
                    "entry_lap":   entry_lap,
                    "duration":    round(duration, 2),
                    "stop_count":  self._pit_count[idx],
                }
                # Tread remaining and what the crew did — local car only,
                # collected while it stood in the box by
                # _sample_local_pit_state(). Absent for every other car,
                # so the event shape is unchanged for spectated drivers.
                if (self._wear_latest
                        and self._wear_latest.get("local_car_idx") == idx):
                    event.update(self._pit_tire_block())
                self._emit(event)
                if event.get("tires"):
                    cls_send_live_async(cls_live_payload(
                        self._log_session_meta, event, self._local_cust_id()))

    def _local_cust_id(self):
        """iRacing customer id of the driver at this PC (None if unknown)."""
        info = self.ir["DriverInfo"] or {}
        me = info.get("DriverCarIdx")
        for d in info.get("Drivers", []) or []:
            if d.get("CarIdx") == me and d.get("UserID"):
                return int(d["UserID"])
        return None

    # ----- session flag transitions --------------------------------------
    def _maybe_emit_flag_events(self) -> None:
        """Watch SessionFlags (session-wide) for newly-set bits we
        care about. Each transition fires one flag event.

        Whitelisted bits only — see SESSION_FLAG_BITS. The full bitmask
        contains a lot of internal start-state bits that would otherwise
        spam the log.
        """
        if self._log_fp is None:
            return
        cur_flags = int(self.ir["SessionFlags"] or 0)
        new_bits = cur_flags & ~self._prev_session_flags
        self._prev_session_flags = cur_flags
        if not new_bits:
            return
        t_session = float(self.ir["SessionTime"] or 0.0)
        for bit, name in SESSION_FLAG_BITS.items():
            if new_bits & bit:
                self._emit({
                    "type":      "flag",
                    "t_session": round(t_session, 2),
                    "flag":      name,
                    "raw_bit":   bit,
                })

    # ----- incidents straight from the SDK --------------------------------
    def _note_incident_source(self, source: str, cars: int) -> None:
        """Write down, once per log, where the incidents came from.

        Without this a reader cannot tell a genuinely clean race from a race
        nobody measured -- both are zero incident events.
        """
        if self._log_fp is None or self._incident_source_written == source:
            return
        self._incident_source_written = source
        self._emit({
            "type":   "incident_source",
            "source": source,
            "cars":   cars,
        })

    def _maybe_emit_sdk_incidents(self) -> None:
        """Turn jumps in iRacing's own incident counter into events.

        Only runs while the dashboard feed is silent -- see
        SDK_INCIDENT_INTERVAL for why, and for the spectator-mode caveat.
        The first pass only takes baselines: a driver who already carries
        incidents when we start watching did not commit them just now.
        """
        if self._log_fp is None or self._dashboard_incidents_live:
            return
        t_session = float(self.ir["SessionTime"] or 0.0)
        if t_session - self._last_sdk_inc_t < SDK_INCIDENT_INTERVAL:
            return
        self._last_sdk_inc_t = t_session

        info = self.ir["DriverInfo"] or {}
        counts: dict[int, int] = {}
        for d in info.get("Drivers", []) or []:
            cidx = d.get("CarIdx")
            if cidx is None or d.get("CarIsPaceCar") == 1:
                continue
            raw = d.get("CurDriverIncidentCount")
            if raw is None:
                raw = d.get("TeamIncidentCount")
            try:
                val = int(raw)
            except (TypeError, ValueError):
                continue
            # -1 is iRacing's 'not available' sentinel (spectator mode).
            # Treating it as a count would fabricate a huge jump the moment
            # it flipped to a real 0.
            if val < 0:
                continue
            counts[int(cidx)] = val

        if not counts:
            self._note_incident_source("none", 0)
            return
        self._note_incident_source("sdk", len(counts))

        by_idx = {d["car_idx"]: d for d in self._log_session_meta.get("drivers", [])}
        lw = getattr(self, "_local_watch", None)
        local_watched = self._local_idx() if lw is not None and lw.active else None
        for cidx, val in counts.items():
            prev = self._sdk_inc_prev.get(cidx)
            self._sdk_inc_prev[cidx] = val
            if prev is None or val <= prev:
                continue
            delta = val - prev
            if cidx == local_watched:
                continue        # the local car: _maybe_emit_local_incidents
            # Points alone cannot tell what happened: 1x is off track, but
            # iRacing gives 2x for a loss of control AND for a contact
            # (0x / 2x / 4x by impact), so +2 is not called a spin.
            if delta <= 1:
                kind = "off_track"
            elif delta <= 3:
                kind = "spin_or_contact"
            else:
                kind = "collision"
            d = by_idx.get(cidx, {})
            self._driver_incident_count[cidx] = (
                self._driver_incident_count.get(cidx, 0) + 1
            )
            self._emit({
                "type":          "incident",
                "t_session":     round(t_session, 2),
                "car_idx":       cidx,
                "car_number":    d.get("car_number", ""),
                "driver":        d.get("name", ""),
                "incident_type": kind,
                "details":       "+%d" % delta,
                "source":        "sdk",
            })
            self._incidents_logged += 1

    # ----- team driver swaps ---------------------------------------------
    def _refresh_driver_names(self) -> None:
        """Follow the person actually sitting in each car.

        Updates the session driver list in place, so every event emitted
        afterwards (lap, pit, penalty) carries the CURRENT driver's name
        instead of whoever was in the car when the log was opened. A change
        is also written down as its own driver_change event, so a post-race
        tool can split the stints on facts rather than on the plan someone
        typed before the race.

        Entries are merged, never replaced: a car that drops out of
        DriverInfo mid-race keeps its entry, because losing it would stop
        lap detection for that car entirely.
        """
        if self._log_fp is None:
            return
        t_session = float(self.ir["SessionTime"] or 0.0)
        if t_session - self._last_driver_refresh_t < DRIVER_REFRESH_INTERVAL:
            return
        self._last_driver_refresh_t = t_session

        current = self._build_drivers_list()
        if not current:
            return
        known = self._log_session_meta.setdefault("drivers", [])
        by_idx = {d["car_idx"]: d for d in known}

        for fresh in current:
            idx = fresh["car_idx"]
            old = by_idx.get(idx)
            if old is None:
                known.append(fresh)
                by_idx[idx] = fresh
                continue
            new_name = fresh.get("name") or ""
            old_name = old.get("name") or ""
            if not new_name or new_name == old_name:
                continue
            # A real swap. Update in place so the lap emitter -- which
            # iterates this very list -- picks it up on the next tick.
            old["name"] = new_name
            old["irating"] = fresh.get("irating", old.get("irating"))
            old["license"] = fresh.get("license", old.get("license"))
            self._emit({
                "type":       "driver_change",
                "t_session":  round(t_session, 2),
                "car_idx":    idx,
                "car_number": old.get("car_number", ""),
                "driver":     new_name,
                "previous":   old_name,
            })

    # ----- weather sampling ----------------------------------------------
    def _maybe_emit_weather(self) -> None:
        """Sample track + air temperature every WEATHER_SAMPLE_INTERVAL.

        The values are already read every tick for the live monitor; this
        only writes them down. Post-race tools match a sample to a lap by
        't_session' (a lap event carries the session clock at its END), so
        the sampling interval is the resolution of that match -- 30 s is far
        finer than the couple of degrees an hour a track actually moves.

        Emitted even when nothing changed: a flat line is a measurement too,
        and a consumer that has to guess whether a gap means 'unchanged' or
        'not sampled' cannot correct anything.
        """
        if self._log_fp is None:
            return
        t_session = float(self.ir["SessionTime"] or 0.0)
        if t_session - self._last_weather_emit_t < WEATHER_SAMPLE_INTERVAL:
            return
        self._last_weather_emit_t = t_session

        track = self.ir["TrackTempCrew"]
        air = self.ir["AirTemp"]
        # Before the sim has real data these read 0.0 or None; writing those
        # would drag any later correction towards freezing point.
        if track is None or air is None:
            return
        try:
            track_f = float(track)
            air_f = float(air)
        except (TypeError, ValueError):
            return
        if track_f <= 0.0:
            return

        self._emit({
            "type":         "weather",
            "t_session":    round(t_session, 2),
            "track_temp_c": round(track_f, 2),
            "air_temp_c":   round(air_f, 2),
            "wetness":      self.ir["TrackWetness"],
            "skies":        self.ir["Skies"],
        })

    # ----- the local car's own incidents ----------------------------------
    def _local_idx(self):
        try:
            return (self.ir["DriverInfo"] or {}).get("DriverCarIdx")
        except Exception:
            return None

    def _maybe_emit_local_incidents(self) -> None:
        """Hand out what local_incidents.LocalCarWatch found: contact with a
        wall / a car, spin, off track - each with the incident points iRacing
        gave for it ("points": 0 = a 0x contact)."""
        w = getattr(self, "_local_watch", None)
        if w is None:
            return
        found = w.drain()
        if not found or self._log_fp is None:
            return
        me = self._local_idx()
        by_idx = {d["car_idx"]: d for d in self._log_session_meta.get("drivers", [])}
        d = by_idx.get(me, {})
        labels = {"wall_contact": "contact with the wall",
                  "collision": "contact with a car", "lost_control": "spin",
                  "off_track": "off track", "points_only": "incident points"}
        for ev in found:
            parts = [labels.get(ev["incident_type"], ev["incident_type"])]
            other = by_idx.get(ev.get("with_car_idx"))
            if other:
                parts[0] += " #%s %s" % (other.get("car_number", ""), other.get("name", ""))
            if ev["spun"] and ev["incident_type"] != "lost_control":
                parts.append("spun")
            if ev["off_track"] and ev["incident_type"] != "off_track":
                parts.append("off track")
            parts.append("+%dx" % ev["points"])
            out = {
                "type":          "incident",
                "car_idx":       me,
                "car_number":    d.get("car_number", ""),
                "driver":        d.get("name", ""),
                "details":       ", ".join(parts),
                "source":        "local",
            }
            out.update(ev)
            if other:
                out["with_car_number"] = other.get("car_number", "")
                out["with_driver"] = other.get("name", "")
            if me is not None:
                self._driver_incident_count[me] = self._driver_incident_count.get(me, 0) + 1
            self._emit(out)
            self._incidents_logged += 1

    # ----- per-car penalty detection -------------------------------------
    def _maybe_emit_penalty_events(self) -> None:
        """Watch each car's CarIdxSessionFlags for newly-set penalty
        bits (BLACK / DQ / BLUE / REPAIR). One event per transition.
        """
        if self._log_fp is None:
            return
        flags_arr = self.ir["CarIdxSessionFlags"] or []
        t_session = float(self.ir["SessionTime"] or 0.0)
        for d in self._log_session_meta.get("drivers", []):
            idx = d["car_idx"]
            if idx >= len(flags_arr):
                continue
            cur = int(flags_arr[idx] or 0)
            prev = self._prev_car_session_flags.get(idx, 0)
            self._prev_car_session_flags[idx] = cur
            new_bits = cur & ~prev
            slow = self.__dict__.setdefault("_slowdown_since", {})
            if (prev & ~cur) & 0x80000 and idx in slow:
                self._emit({
                    "type":         "penalty_end",
                    "t_session":    round(t_session, 2),
                    "car_idx":      idx,
                    "car_number":   d["car_number"],
                    "driver":       d["name"],
                    "penalty_type": "slowdown",
                    "duration_s":   round(t_session - slow.pop(idx), 1),
                })
            if new_bits & 0x80000:
                slow[idx] = t_session
            if not new_bits:
                continue
            for bit, name in CAR_PENALTY_BITS.items():
                if new_bits & bit:
                    self._emit({
                        "type":         "penalty",
                        "t_session":    round(t_session, 2),
                        "car_idx":      idx,
                        "car_number":   d["car_number"],
                        "driver":       d["name"],
                        "penalty_type": name,
                        "raw_bit":      bit,
                    })

    # ----- official incident points --------------------------------------
    def _maybe_emit_incident_points(self) -> None:
        """Track every car's OFFICIAL iRacing incident points and emit an
        `inc` event whenever the number changes, plus a periodic
        `inc_snapshot` with all totals.

        This is the timeline race control's drive-through rule is judged
        on, and — unlike the dashboard-sourced `incident` events — it needs
        nothing but iRacing itself. Source is
        SessionInfo.Sessions[].ResultsPositions[].Incidents; there is no
        per-car incident array in telemetry.

        Throttled to INC_POLL_INTERVAL because reading SessionInfo parses
        the whole YAML block. Every read is defensive: a missing or
        half-written SessionInfo must never kill the poll loop.
        """
        if self._log_fp is None:
            return
        now = time.monotonic()
        if now - self._inc_last_poll < INC_POLL_INTERVAL:
            return
        self._inc_last_poll = now

        try:
            info = self.ir["SessionInfo"] or {}
            sessions = info.get("Sessions", []) or []
            sess_num = self.ir["SessionNum"]
            cur = next((s for s in sessions if s.get("SessionNum") == sess_num), None)
            if cur is None:
                return
            results = cur.get("ResultsPositions") or []
            if not results:
                return
            t_session = float(self.ir["SessionTime"] or 0.0)
            laps_arr = self.ir["CarIdxLap"] or []
            d_by_idx = {d["car_idx"]: d
                        for d in self._log_session_meta.get("drivers", [])}
        except Exception as e:
            print(f"[logger] inc read error: {e!r}")
            return

        for r in results:
            try:
                cidx = r.get("CarIdx")
                if cidx is None:
                    continue
                total = int(r.get("Incidents", 0) or 0)
                prev = self._inc_points.get(cidx)
                self._inc_points[cidx] = total
                # First sighting of this car: remember the number but do
                # NOT invent an event. Starting the logger mid-race would
                # otherwise report everyone's running total as one big
                # incident. The snapshot below records the baseline.
                if prev is None:
                    continue
                delta = total - prev
                if delta <= 0:
                    # Unchanged, or iRacing reset/re-seeded the value
                    # (session change) — adopt it silently.
                    continue
                drv = d_by_idx.get(cidx, {})
                lap = None
                if cidx < len(laps_arr):
                    lap_val = laps_arr[cidx]
                    if lap_val is not None and lap_val >= 0:
                        lap = int(lap_val)
                self._emit({
                    "type":       "inc",
                    "t_session":  round(t_session, 2),
                    "car_idx":    cidx,
                    "car_number": drv.get("car_number", ""),
                    "driver":     drv.get("name", ""),
                    "team":       drv.get("team", ""),
                    "lap":        lap,
                    "delta":      delta,
                    "total":      total,
                })
            except Exception as e:
                print(f"[logger] inc row error: {e!r}")

        # Periodic full snapshot — lets a post-race tool rebuild the
        # timeline even across a logger restart, and gives every `inc`
        # delta something to be checked against.
        if now - self._inc_last_snapshot >= INC_SNAPSHOT_INTERVAL:
            self._inc_last_snapshot = now
            self._emit({
                "type":      "inc_snapshot",
                "t_session": round(t_session, 2),
                "totals":    {str(k): v for k, v in sorted(self._inc_points.items())},
            })

    # ----- tire readers (LOCAL PLAYER ONLY) ------------------------------
    def _read_tri(self, suffixes: tuple[str, str, str], scale_pct: bool = False):
        """Read one of iRacing's three-strip-per-tire variable families
        and return {"lf": [inner, middle, outer], ...} for the local car.

        `suffixes` are appended to the corner prefix, e.g. ("L","M","R")
        for LFtempL/LFtempM/LFtempR. A corner whose variables the build
        does not expose comes back absent rather than zeroed, so a
        missing family degrades to None instead of lying.
        """
        ir = self.ir
        info = ir["DriverInfo"] or {}
        local_idx = info.get("DriverCarIdx")
        if local_idx is None:
            return None
        out: dict = {}
        for corner, prefix in zip(TIRE_CORNERS, ("LF", "RF", "LR", "RR")):
            vals = [ir[prefix + s] for s in suffixes]
            if any(v is None for v in vals):
                continue
            if scale_pct:
                out[corner] = [_pct(v) for v in vals]
            else:
                out[corner] = [round(float(v), 1) for v in vals]
        if not out:
            return None
        out["local_car_idx"] = int(local_idx)
        return out

    def _read_tire_temps(self) -> dict | None:
        """Tire temperatures AS LAST MEASURED IN THE PIT BOX, for the
        local player's car, or None if not available.

        These are iRacing's LFtempL/M/R family — inner / middle / outer
        surface temperature in °C, the numbers the garage black box
        shows. iRacing only refreshes them while the car is in the box,
        so during a run they do NOT move: a lap event late in a stint
        still carries the values from the last stop. That is useful (it
        is the measurement Johann asked for) but it is not live data —
        for that see _read_tire_temps_live().

        Local player only: there is no per-car array for tire data.
        """
        rec = self._read_tri(("tempL", "tempM", "tempR"))
        if rec is None:
            return None
        rec["source"] = "pit_box"
        return rec

    def _read_tire_temps_live(self) -> dict | None:
        """LIVE tire carcass temperatures (LFtempCL/CM/CR) for the local
        car, or None. Unlike _read_tire_temps() these update every tick
        on track, so they are what a stint analysis should plot per lap.
        Kept as a separate field rather than replacing the pit-box values
        in `tire_temps`: the two mean different things and the live
        monitor's colour thresholds were tuned for the pit-box numbers.
        """
        rec = self._read_tri(("tempCL", "tempCM", "tempCR"))
        if rec is None:
            return None
        rec["source"] = "carcass_live"
        return rec

    def _read_tire_wear(self) -> dict | None:
        """Percent tread remaining per tire for the local car, or None.

        iRacing refreshes LFwearL/M/R only while the car is in the pit
        box, so a reading taken on track is the measurement from the last
        stop. 100 = unused. Three strips per corner, inner to outer —
        the spread is what tells camber and pressure apart.
        """
        return self._read_tri(("wearL", "wearM", "wearR"), scale_pct=True)

    def _read_setup(self) -> dict | None:
        """The setup the LOCAL car is running, or None.

        This is NOT telemetry: iRacing puts it in the session string's
        DriverInfo block as the garage file name plus whether it has been
        edited since loading. `modified` matters because the name alone
        lies as soon as someone turns a click in the garage, which is
        exactly what happens during a practice evening.
        """
        info = self.ir["DriverInfo"] or {}
        name = info.get("DriverSetupName")
        if not name:
            return None
        rec: dict = {"name": str(name)}
        mod = info.get("DriverSetupIsModified")
        if mod is not None:
            rec["modified"] = bool(mod)
        load_type = info.get("DriverSetupLoadTypeName")
        if load_type:
            rec["load_type"] = str(load_type)
        passed = info.get("DriverSetupPassedTech")
        if passed is not None:
            rec["passed_tech"] = bool(passed)
        car_setup = self.ir["CarSetup"]
        if isinstance(car_setup, dict):
            uc = car_setup.get("UpdateCount")
            if uc is not None:
                rec["update_count"] = int(uc)
        return rec

    # ----- in-box sampling (LOCAL PLAYER ONLY) ---------------------------
    def _sample_local_pit_state(self) -> None:
        """Collect what iRacing only publishes while the car is in the
        box, so the pit event can report it on exit.

        Costs four telemetry reads per tick and does nothing at all for a
        spectator (no local car). On pit ENTRY the per-stop buffers are
        cleared; during the stop every CHANGED wear reading is kept (the
        sequence worn -> fresh is the evidence that a set was fitted) and
        the queued service flags are remembered, because iRacing clears
        them again as the crew works.
        """
        wear = self._read_tire_wear()
        if wear is None:
            return
        idx = wear["local_car_idx"]
        on_pit_arr = self.ir["CarIdxOnPitRoad"] or []
        on_pit = bool(on_pit_arr[idx]) if idx < len(on_pit_arr) else False
        self._wear_latest = wear
        if not on_pit:
            self._local_on_pit = False
            return
        if not self._local_on_pit:
            # Just arrived — anything buffered belongs to the last stop.
            self._local_on_pit = True
            self._wear_samples.clear()
            self._pit_sv_seen = 0
            self._pit_sv_compound = None
            self._pit_sv_fuel = None

        sample = {"t": round(float(self.ir["SessionTime"] or 0.0), 2)}
        for corner in TIRE_CORNERS:
            if wear.get(corner):
                sample[corner] = wear[corner]
        prev = self._wear_samples[-1] if self._wear_samples else None
        if prev is None or any(prev.get(c) != sample.get(c) for c in TIRE_CORNERS):
            self._wear_samples.append(sample)

        flags = self.ir["PitSvFlags"]
        if flags:
            self._pit_sv_seen = int(flags)
        compound = self.ir["PitSvTireCompound"]
        if compound is None:
            compound = self.ir["PlayerTireCompound"]
        if compound is not None:
            self._pit_sv_compound = int(compound)
        fuel = self.ir["PitSvFuel"]
        if fuel is not None:
            self._pit_sv_fuel = round(float(fuel), 1)

    def _pit_tire_block(self) -> dict:
        """Build the tire + service part of the LOCAL car's pit event.

        Returns {} for a spectator or when iRacing published nothing, so
        the pit event keeps its old shape for every other car.

        What came off vs what went out: the most-worn reading of the stop
        is what the car arrived on, the last reading is what it left on,
        and a corner whose tread JUMPED UP got a different set. Whether
        that set is unused is the `fresh` flag (tread >= WEAR_FRESH_MIN),
        which is the fresh-or-scuffed answer Johann asked for. When
        iRacing published only ONE reading we report `changed: null`
        rather than guessing — the queued `service` flags still say what
        the driver asked for, and `tire_wear_samples` keeps the raw
        readings so the rule can be sharpened later without a new
        logger build.
        """
        out: dict = {}
        service: dict = {}
        if self._pit_sv_seen:
            service["flags"] = self._pit_sv_seen
            service["requested"] = [
                name for bit, name in sorted(PIT_SV_FLAG_BITS.items())
                if self._pit_sv_seen & bit
            ]
        if self._pit_sv_fuel is not None:
            service["fuel_l"] = self._pit_sv_fuel
        if self._pit_sv_compound is not None:
            service["compound"] = self._pit_sv_compound
        if service:
            out["service"] = service

        samples = [dict(s) for s in self._wear_samples]
        if not samples:
            return out
        out["tire_wear_samples"] = samples
        last = samples[-1]
        worn = min(samples, key=_wear_mean)   # most-worn reading = what came off
        out["tire_wear_out"] = {c: last[c] for c in TIRE_CORNERS if last.get(c)}
        if worn is not last:
            out["tire_wear_in"] = {c: worn[c] for c in TIRE_CORNERS if worn.get(c)}

        tires: dict = {}
        for corner in TIRE_CORNERS:
            after = last.get(corner)
            if not after:
                continue
            rec: dict = {"wear_out": after, "fresh": min(after) >= WEAR_FRESH_MIN}
            before = worn.get(corner) if worn is not last else None
            if before:
                rec["wear_in"] = before
                rec["changed"] = _mean(after) > _mean(before) + WEAR_CHANGE_EPS
            else:
                rec["changed"] = None
            tires[corner] = rec
        if tires:
            out["tires"] = tires
            changed = [c for c, r in tires.items() if r.get("changed")]
            if changed:
                out["tires_changed"] = changed
                out["left_on_fresh"] = all(tires[c]["fresh"] for c in changed)
        return out

    def _maybe_emit_setup(self) -> None:
        """Emit a `setup` event the first time the local car's setup is
        visible and on every change afterwards (different file, edited in
        the garage, new UpdateCount). A race normally produces exactly
        one event; a practice session produces one per iteration, which
        is the point.
        """
        if self._log_fp is None:
            return
        setup = self._read_setup()
        if not setup:
            return
        sig = (setup.get("name"), setup.get("modified"), setup.get("update_count"))
        if sig == self._setup_sig:
            return
        first = self._setup_sig is None
        self._setup_sig = sig
        info = self.ir["DriverInfo"] or {}
        self._emit({
            "type":      "setup",
            "t_session": round(float(self.ir["SessionTime"] or 0.0), 2),
            "car_idx":   info.get("DriverCarIdx"),
            "first":     first,
            **setup,
        })

    # ----- fuel reader (LOCAL PLAYER ONLY) -------------------------------
    def _read_fuel(self) -> dict | None:
        """Return the live fuel state for the local player's car, or None
        if not available. iRacing only broadcasts fuel for the local
        player — there is no per-car array (same limitation as tire
        temps), so this can only ever describe the car running this PC.

          level        — litres of fuel currently in the tank (FuelLevel)
          level_pct    — tank fill as a percentage       (FuelLevelPct)
          use_per_hour — instantaneous burn rate         (FuelUsePerHour)

        Per-lap "used", the rolling average and the laps-remaining
        estimate are derived in _maybe_emit_laps, which owns the S/F
        timing needed to bound a lap.
        """
        ir = self.ir
        info = ir["DriverInfo"] or {}
        local_idx = info.get("DriverCarIdx")
        if local_idx is None:
            return None
        level = ir["FuelLevel"]
        if level is None:
            return None
        pct = ir["FuelLevelPct"]
        per_hour = ir["FuelUsePerHour"]
        return {
            "local_car_idx": int(local_idx),
            "level":         round(float(level), 3),
            "level_pct":     round(float(pct) * 100, 1) if pct is not None else None,
            "use_per_hour":  round(float(per_hour), 3) if per_hour is not None else None,
        }

    # ----- per-second position tick (for post-race replay rendering) -----
    def _maybe_emit_position(self) -> None:
        """Once per second, write a `pos` event capturing every car's
        CarIdxLapDistPct. This is the dense positional data
        render_race.py needs to animate the race afterwards; lap events
        alone are far too sparse for smooth animation.

        Format (compact on purpose — this is the largest event type):
          {"type":"pos","t":123.45,"p":{"3":0.234,"7":0.891,...}}

        Only cars currently in the world are written. Pit-road status
        and lap counts come from the lap events; the renderer can
        derive both at any point in time.
        """
        if self._log_fp is None:
            return
        ir = self.ir
        t_session = float(ir["SessionTime"] or 0.0)
        if t_session - self._last_pos_emit_t < 1.0:
            return  # less than a second since last emit
        self._last_pos_emit_t = t_session

        pct_arr = ir["CarIdxLapDistPct"] or []
        surface = ir["CarIdxTrackSurface"] or []
        pos_map: dict[str, float] = {}
        for d in self._log_session_meta.get("drivers", []):
            idx = d["car_idx"]
            if idx >= len(pct_arr):
                continue
            pct = pct_arr[idx]
            if pct is None or pct < 0 or pct > 1.0:
                continue
            # Skip cars not in the world (DNF / garage / disconnected).
            # Their last known position will linger in the renderer from
            # earlier ticks — which is correct: it's where they parked.
            in_world = idx < len(surface) and surface[idx] is not None and int(surface[idx]) != -1
            if not in_world:
                continue
            pos_map[str(idx)] = round(float(pct), 4)

        if not pos_map:
            return
        # Don't go through _emit() — we want this event NOT in the
        # in-memory _recent_events deque (it's noise for the timeline)
        # and we want to keep the JSON as compact as possible.
        try:
            self._log_fp.write(json.dumps({
                "type": "pos",
                "t":    round(t_session, 2),
                "p":    pos_map,
            }, separators=(",", ":")) + "\n")
        except Exception as e:
            print(f"[logger] pos write error: {e!r}")

    # ----- lap-completion detection --------------------------------------
    def _maybe_emit_laps(self) -> None:
        if self._log_fp is None:
            return
        ir = self.ir
        lap_arr   = ir["CarIdxLap"] or []
        last_lap_t= ir["CarIdxLastLapTime"] or []
        best_lap  = ir["CarIdxBestLapTime"] or []
        f2_arr    = ir["CarIdxF2Time"] or []
        on_pit    = ir["CarIdxOnPitRoad"] or []
        cls_pos   = ir["CarIdxClassPosition"] or []
        ovr_pos   = ir["CarIdxPosition"] or []
        t_session = ir["SessionTime"] or 0.0

        for d in self._log_session_meta.get("drivers", []):
            idx = d["car_idx"]
            if idx >= len(lap_arr):
                continue
            cur_lap = lap_arr[idx]
            if cur_lap is None:
                continue
            prev = self._last_lap_seen.get(idx)
            self._last_lap_seen[idx] = cur_lap
            if prev is None:
                continue  # first time we've seen this car — nothing to log yet

            if cur_lap > prev:
                # Crossed S/F. The lap they just completed is `prev`.
                lt = last_lap_t[idx] if idx < len(last_lap_t) else 0.0

                event = {
                    "type":        "lap",
                    "t_session":   round(float(t_session), 2),
                    "car_idx":     idx,
                    "car_number":  d["car_number"],
                    "driver":      d["name"],
                    "car":         d.get("car", ""),
                    "car_class":   d.get("car_class", ""),
                    "lap":         int(prev),  # lap just completed
                    "lap_time":    float(lt) if lt and lt > 0 else None,
                    "best_lap":    float(best_lap[idx]) if (idx < len(best_lap) and best_lap[idx] and best_lap[idx] > 0) else None,
                    "position":    int(ovr_pos[idx]) if idx < len(ovr_pos) else 0,
                    "class_pos":   int(cls_pos[idx]) if idx < len(cls_pos) else 0,
                    "gap_to_leader": float(f2_arr[idx]) if (idx < len(f2_arr) and f2_arr[idx] and f2_arr[idx] > 0) else None,
                    "on_pit":      bool(on_pit[idx]) if idx < len(on_pit) else False,
                    # Cumulative-to-this-point overtake counters. Useful
                    # for plotting "positions gained over time" charts,
                    # and scored by driver_of_the_day.py.
                    "overtakes":   self._overtakes_made.get(idx, 0),
                    "overtaken":   self._overtakes_against.get(idx, 0),
                    # Starting grid slot + NET places vs it at this lap.
                    # grid_pos is written on every lap event so post-race
                    # tools (DotD, render_race) can measure gains against
                    # the real grid instead of guessing from lap 1.
                    "grid_pos":    self._grid.grid_pos.get(idx),
                    "pos_delta":   self._pos_delta(
                        idx, int(ovr_pos[idx]) if idx < len(ovr_pos) else 0),
                }

                # Tire temps — only present when this driver IS the local
                # player. iRacing doesn't broadcast tire temps for
                # non-player cars.
                tire = self._read_tire_temps()
                if tire and tire.get("local_car_idx") == idx:
                    event["tire_temps"] = {
                        c: tire[c] for c in TIRE_CORNERS if tire.get(c)
                    }
                    # Measured in the pit box, NOT live — see
                    # _read_tire_temps(). Named so a reader of the log
                    # cannot mistake a frozen value for a hot lap.
                    event["tire_temps"]["source"] = tire.get("source")
                live = self._read_tire_temps_live()
                if live and live.get("local_car_idx") == idx:
                    event["tire_temps_live"] = {
                        c: live[c] for c in TIRE_CORNERS if live.get(c)
                    }

                # Fuel — only present when this driver IS the local
                # player (iRacing broadcasts fuel for the local car only).
                fuel = self._read_fuel()
                if fuel and fuel.get("local_car_idx") == idx:
                    level = fuel["level"]
                    used = None
                    if self._fuel_lap_start is not None:
                        delta = self._fuel_lap_start - level
                        # A positive delta is normal consumption. A
                        # non-positive delta means the tank grew — the car
                        # refuelled in the pits this lap — so there's no
                        # meaningful "burn" figure; leave used = None and
                        # keep that lap out of the rolling average.
                        if delta > 0:
                            used = round(delta, 3)
                    # Baseline for the next lap is this crossing's level.
                    self._fuel_lap_start = level

                    # Rolling average per lap + laps-remaining estimate.
                    # Skip pit laps and refuel laps so the average reflects
                    # true green-flag consumption.
                    if used is not None and not event["on_pit"]:
                        self._fuel_used_history.append(used)
                    avg_used = None
                    laps_remaining = None
                    if self._fuel_used_history:
                        avg_used = round(
                            sum(self._fuel_used_history) / len(self._fuel_used_history), 3
                        )
                        if avg_used and avg_used > 0:
                            laps_remaining = round(level / avg_used, 1)

                    event["fuel"] = {
                        "level":              level,
                        "level_pct":          fuel["level_pct"],
                        "used_this_lap":      used,
                        "avg_per_lap":        avg_used,
                        "laps_remaining_est": laps_remaining,
                        "use_per_hour":       fuel["use_per_hour"],
                    }

                self._emit(event)
                self._laps_logged += 1

                # Append to the chart's per-driver history. Kept for the
                # full race (not bounded), so charts can plot the entire
                # lap-time progression.
                self._chart_lap_data.setdefault(idx, []).append({
                    "lap":       int(prev),
                    "lap_time":  event["lap_time"],
                    "position":  event["position"],
                    "class_pos": event["class_pos"],
                    "on_pit":    event["on_pit"],
                })

                # Slow-lap detection. Skip pit laps (they're naturally
                # slow because of pit-lane time) and the first couple
                # of laps before the rolling average is meaningful.
                if event["lap_time"] is not None and not event["on_pit"]:
                    history = self._lap_history.setdefault(idx, deque(maxlen=SLOW_LAP_HISTORY))
                    if len(history) >= 3:
                        avg = sum(history) / len(history)
                        if avg > 0 and event["lap_time"] > avg * SLOW_LAP_THRESHOLD:
                            delta = event["lap_time"] - avg
                            self._emit({
                                "type":       "slow_lap",
                                "t_session":  round(float(t_session), 2),
                                "car_idx":    idx,
                                "car_number": d["car_number"],
                                "driver":     d["name"],
                                "lap":        int(prev),
                                "lap_time":   event["lap_time"],
                                "avg":        round(avg, 3),
                                "delta":      round(delta, 3),
                            })
                    history.append(event["lap_time"])

    # ----- final classification at checkered -----------------------------
    def _maybe_emit_final(self) -> None:
        """Write the session_end event ONLY when iRacing has officially
        closed the session (ResultsOfficial == 1).

        That flag flips after the slowest finisher crosses the line and
        iRacing has locked the classification — typically 30-60 seconds
        after the leader's checkered. By waiting for it, session_end is
        guaranteed to be the truly final result, with no straggler-lap
        events sneaking in afterwards.

        If the user shuts the logger down (Ctrl+C) or the session
        transitions to Warmup before that flag flips, _close_log writes
        a provisional final as a fallback so we never end up with a log
        that has no session_end event at all.
        """
        if self._log_fp is None or self._final_written:
            return
        ir = self.ir
        sess_state = ir["SessionState"] or 0
        if sess_state < 5:  # not yet checkered
            return
        info = ir["SessionInfo"] or {}
        sessions = info.get("Sessions", []) or []
        sess_num = ir["SessionNum"]
        cur = next((s for s in sessions if s.get("SessionNum") == sess_num), None)
        if cur is None:
            return
        if not cur.get("ResultsOfficial"):
            return  # wait for iRacing to lock the result
        self._write_final(cur, official=True)

    def _write_final(self, session: dict, official: bool) -> None:
        """Build and emit the session_end event from an iRacing session
        dict. Idempotent — does nothing if we've already written one.
        """
        if self._log_fp is None or self._final_written:
            return
        results = session.get("ResultsPositions") or []
        if not results:
            return  # nothing to write

        # Map driver info by car_idx for name/number lookup
        d_by_idx = {d["car_idx"]: d for d in self._log_session_meta.get("drivers", [])}

        final = []
        for r in results:
            cidx = r.get("CarIdx")
            drv = d_by_idx.get(cidx, {})
            time_field = r.get("Time", 0.0)
            laps_behind = 0
            if time_field is not None and time_field < 0:
                laps_behind = int(round(-time_field))
                time_field = None
            final.append({
                "position":       r.get("Position", 0) or 0,
                "class_position": r.get("ClassPosition", 0) or 0,
                "car_idx":        cidx,
                "car_number":     drv.get("car_number", ""),
                "driver":         drv.get("name", ""),
                "laps_completed": r.get("LapsComplete", 0) or 0,
                "best_lap":       r.get("FastestTime", 0.0) or 0.0,
                "best_lap_num":   r.get("FastestLap", 0) or 0,
                "incidents":      r.get("Incidents", 0) or 0,
                "time_gap":       time_field,
                "laps_behind":    laps_behind,
                "reason_out":     r.get("ReasonOutStr", "") or "Finished",
                # iRacing's grid slot (0-based there), 1-based here; None = unknown
                "starting_position": (int(r["StartingPosition"]) + 1
                                      if isinstance(r.get("StartingPosition"), (int, float))
                                      and r["StartingPosition"] >= 0 else None),
            })

        self._emit({
            "type":     "session_end",
            "official": official,
            "final":    final,
            "qualify":  self._qualify_times(),
        })
        self._final_written = True
        kind = "FINAL" if official else "PROVISIONAL final"
        print(f"[logger] Wrote {kind} classification for "
              f"{self._log_session_meta.get('track')} ({len(final)} cars)")

        # ----- Driver of the Day -----------------------------------------
        # Now that the final classification is on disk, nominate a Driver
        # of the Day from the whole log and append a driver_of_day event.
        # RACE sessions only — DotD is meaningless for a practice session,
        # and we must not let a practice run record a "winner" that would
        # block the next real race under the no-back-to-back rule.
        # Fully defensive: a failure here must never break logging.
        if "race" in (self._log_session_meta.get("session_type", "") or "").lower():
            self._emit_driver_of_day()

    def _qualify_times(self) -> list[dict]:
        """Each car's qualifying lap, for the race result CLS builds from this
        log: the qualifying session's ResultsPositions, else iRacing's
        QualifyResultsInfo (a qualifying held before the hosted race). [] when
        there was none or the SDK has nothing."""
        try:
            info = self.ir["SessionInfo"] or {}
            rows = []
            for s in info.get("Sessions", []) or []:
                if "qualif" in (s.get("SessionType") or "").lower():
                    rows = s.get("ResultsPositions") or []
            if not rows:
                rows = (self.ir["QualifyResultsInfo"] or {}).get("Results") or []
            out = []
            for r in rows:
                t = r.get("FastestTime") or 0.0
                if r.get("CarIdx") is not None and t and t > 0:
                    out.append({"car_idx": r.get("CarIdx"), "best_lap": round(float(t), 4)})
            return out
        except Exception:
            return []

    def _emit_driver_of_day(self) -> None:
        """Compute Driver of the Day from the just-written log and append a
        `driver_of_day` event + print a short console summary. The DotD
        overlay (port 5013) reads the same log independently, so this is
        mainly for the log record and the operator console."""
        try:
            import driver_of_the_day as dotd
            import dotd_streak
        except Exception as e:
            print(f"[logger] driver_of_the_day module not available: {e}")
            return
        try:
            if not self._log_path:
                return
            # Authoritative recorder: applies the no-back-to-back rule (season
            # from the league-manager) AND records this winner so the next
            # race blocks them. record=True writes dotd_history.json.
            result = dotd_streak.pick(str(self._log_path), no_repeat=True, record=True)
            if not result.get("ok") or not result.get("winner"):
                return
            self._emit(dotd.to_log_event(result))
            w = result["winner"]
            if result.get("previous_winner"):
                print(f"[logger] no back-to-back: {result['previous_winner']} "
                      f"won the previous round and was blocked")
            print(f"[logger] *** DRIVER OF THE DAY: #{w['car_number']} "
                  f"{w['name']} *** — {w['why']} (score {w['score']:.3f})")
        except Exception as e:
            print(f"[logger] could not compute Driver of the Day: {e}")

    def _write_final_provisional(self) -> None:
        """Best-effort attempt to write session_end when we're about to
        close the log without having seen ResultsOfficial flip. Reads
        whatever ResultsPositions iRacing has at this moment. Marked
        official=False so post-race tools can tell.

        Safely handles the case where the SDK is no longer connected
        (returns None for everything) — we just skip in that case.
        """
        try:
            info = self.ir["SessionInfo"]
            if not info:
                return
            sess_num = self.ir["SessionNum"]
            sessions = info.get("Sessions", []) or []
            cur = next((s for s in sessions
                        if s.get("SessionNum") == sess_num), None)
            if cur is None:
                return
            if not (cur.get("ResultsPositions") or []):
                return  # genuinely nothing to write
            official = bool(cur.get("ResultsOfficial", 0))
            self._write_final(cur, official=official)
        except Exception as e:
            print(f"[logger] could not write provisional final: {e}")

    # ----- live driver state for the monitor UI --------------------------
    def _build_drivers_state(self) -> list[dict]:
        """Read live telemetry for every driver and return a list ready
        for rendering in the monitor table. Always available, even
        outside race sessions — useful for monitoring practice and
        qualifying too.
        """
        ir = self.ir
        info = ir["DriverInfo"] or {}
        drivers_raw = info.get("Drivers", []) or []

        ovr_pos   = ir["CarIdxPosition"] or []
        cls_pos   = ir["CarIdxClassPosition"] or []
        lap_arr   = ir["CarIdxLap"] or []
        last_lap  = ir["CarIdxLastLapTime"] or []
        best_lap  = ir["CarIdxBestLapTime"] or []
        f2_arr    = ir["CarIdxF2Time"] or []
        on_pit    = ir["CarIdxOnPitRoad"] or []
        surface   = ir["CarIdxTrackSurface"] or []

        out = []
        for d in drivers_raw:
            idx = d.get("CarIdx")
            if idx is None:
                continue
            if d.get("CarIsPaceCar") == 1 or d.get("IsSpectator") == 1:
                continue
            car_num = d.get("CarNumber", "") or ""
            pos = int(ovr_pos[idx]) if idx < len(ovr_pos) and ovr_pos[idx] else 0
            in_world = (idx < len(surface)
                        and surface[idx] is not None
                        and int(surface[idx]) != -1)
            out.append({
                "car_idx":     idx,
                "car_number":  car_num,
                "name":        d.get("UserName", "") or "",
                "team":        d.get("TeamName", "") or "",
                "car":         d.get("CarScreenNameShort") or d.get("CarScreenName", "") or "",
                "car_class":   d.get("CarClassShortName") or "",
                "position":    pos,
                "class_pos":   int(cls_pos[idx]) if idx < len(cls_pos) and cls_pos[idx] else 0,
                "lap":         int(lap_arr[idx]) if idx < len(lap_arr) and lap_arr[idx] else 0,
                "last_lap":    float(last_lap[idx]) if idx < len(last_lap) and last_lap[idx] and last_lap[idx] > 0 else None,
                "best_lap":    float(best_lap[idx]) if idx < len(best_lap) and best_lap[idx] and best_lap[idx] > 0 else None,
                "gap_to_leader": float(f2_arr[idx]) if idx < len(f2_arr) and f2_arr[idx] and f2_arr[idx] > 0 else None,
                "on_pit":      bool(on_pit[idx]) if idx < len(on_pit) else False,
                "in_world":    in_world,
                "incidents":   self._driver_incident_count.get(idx, 0),
                # Cumulative churn — feeds Driver of the Day, NOT the +/-.
                "overtakes":   self._overtakes_made.get(idx, 0),
                "overtaken":   self._overtakes_against.get(idx, 0),
                # NET vs the starting grid — this is what the +/- shows.
                "grid_pos":    self._grid.grid_pos.get(idx),
                "pos_delta":   self._pos_delta(idx, pos),
                "pit_stops":   self._pit_count.get(idx, 0),
                "last_pit_duration": self._last_pit_duration.get(idx),
            })
        # Sort: in-world cars first, then by position (unassigned cars at the bottom)
        out.sort(key=lambda r: (
            0 if r["in_world"] else 1,
            r["position"] if r["position"] > 0 else 9999,
        ))
        return out

    # ----- incident polling thread ---------------------------------------
    def _incident_loop(self) -> None:
        if requests is None:
            return
        while self._running:
            time.sleep(INCIDENT_POLL_INTERVAL)
            # NOTE: We deliberately do NOT gate the whole loop on
            # `self._log_fp is not None` here. The per-driver counter
            # (`_driver_incident_count`) feeds the live monitor and the
            # public `/share/standings` page, both of which we want to
            # work in practice and qualifying too — and even before the
            # race log file has been opened. Writing the JSONL event is
            # gated separately below.
            try:
                r = requests.get(DASHBOARD_INCIDENTS_URL, timeout=2)
                if r.status_code != 200:
                    continue
                payload = r.json()
            except Exception:
                continue
            # A 200 means the dashboard is there. From here on it owns the
            # incidents and the SDK path stands down, so nothing is counted
            # twice -- even in a race where nobody has an incident yet.
            self._dashboard_incidents_live = True
            self._note_incident_source("dashboard", 0)
            # Dashboard /incidents shape: {"incidents": [{"t_session":..., "car_idx":..., "type":..., ...}, ...]}
            items = payload.get("incidents") if isinstance(payload, dict) else payload
            if not items:
                continue
            for inc in items:
                key = (
                    round(float(inc.get("t_session", 0)), 1),
                    inc.get("car_idx"),
                    inc.get("type", ""),
                )
                if key in self._seen_incidents:
                    continue
                self._seen_incidents.add(key)

                # Always update the per-driver counter — drives the INC
                # column in the live monitor and on /share/standings.
                # Independent of whether a race log file is open.
                cidx = inc.get("car_idx")
                if cidx is not None:
                    try:
                        cidx_i = int(cidx)
                        self._driver_incident_count[cidx_i] = (
                            self._driver_incident_count.get(cidx_i, 0) + 1
                        )
                    except (TypeError, ValueError):
                        pass

                # Only write the JSONL event + count toward
                # `_incidents_logged` when a race log is actually open.
                # The dashboard keeps a rolling buffer of older incidents
                # which we don't want to retro-log into a new session.
                if self._log_fp is None:
                    continue
                lw = getattr(self, "_local_watch", None)
                if (lw is not None and lw.active
                        and cidx is not None and str(cidx) == str(self._local_idx())):
                    continue    # its own motion says it better (local_incidents)
                t_inc_wall = inc.get("t_wall")  # noqa: F841 — kept for future use
                event = {
                    "type":         "incident",
                    "t_session":    inc.get("t_session"),
                    "car_idx":      inc.get("car_idx"),
                    "car_number":   inc.get("car_number", ""),
                    "driver":       inc.get("name", inc.get("driver", "")),
                    "incident_type": inc.get("type", ""),
                    "details":      inc.get("details", ""),
                }
                self._emit(event)
                self._incidents_logged += 1

    # ----- main snapshot --------------------------------------------------
    def _read_snapshot(self) -> dict:
        # Lazy-start the incident-polling thread once we're connected so
        # it doesn't spin pointlessly while waiting for iRacing.
        if requests is not None and not self._incident_thread_started:
            self._incident_thread.start()
            self._incident_thread_started = True
        w = getattr(self, "_local_watch", None)
        if w is not None and not w.is_alive() and w._running:
            try:
                w.start()
            except RuntimeError:
                pass

        session_key, session_type, meta = self._detect_session_change()

        # Track the starting grid on EVERY tick, not just while logging.
        # It has to run before the green flag (so a green-flag sample is
        # still an option) and in sessions we don't log, so that by the
        # time the race starts the baseline is already known.
        self._update_grid_baseline()

        # Log RACE and PRACTICE sessions (incl. hosted "Practice Only" —
        # iRacing reports its SessionType as "Practice"). Fuel/consumption
        # runs happen in practice, so we want those logged too. Qualifying
        # and Warmup are still skipped — substring match is safe because
        # neither contains "race" or "practice".
        st = session_type.lower()
        # QUALIFYING too (1.5.1, Thomas 2026-11-19): the highlight video shows
        # the pole lap + top 3 and needs their lap ends; not sent to CLS
        should_log = ("race" in st) or ("practice" in st) or ("qualif" in st)

        if session_key is None or not should_log:
            # Not in a race. If a log was open from the previous session,
            # close it.
            if self._log_fp is not None:
                # Make sure we wrote the final classification before closing
                self._maybe_emit_final()
                self._close_log()
            return self._status_snapshot(session_key, session_type, meta)

        # We're in a race. Open a log if this is a new session.
        if session_key != self._log_session_key:
            if self._log_fp is not None:
                self._maybe_emit_final()
                self._close_log()
            self._open_log(meta)
            self._log_session_key = session_key

        # Active race tick — order matters: update overtake counters
        # BEFORE emitting laps so the lap event captures the latest
        # cumulative positions-gained / -lost values.
        self._update_overtake_counters()
        self._maybe_emit_position()
        self._maybe_emit_setup()
        # Must run BEFORE the pit events: it is what fills the in-box
        # tire readings that _maybe_emit_pit_events() attaches on exit.
        self._sample_local_pit_state()
        self._maybe_emit_pit_events()
        self._maybe_emit_flag_events()
        self._maybe_emit_weather()
        self._refresh_driver_names()
        self._maybe_emit_sdk_incidents()
        self._maybe_emit_local_incidents()
        self._maybe_emit_penalty_events()
        self._maybe_emit_incident_points()
        self._maybe_emit_laps()
        self._maybe_emit_final()
        return self._status_snapshot(session_key, session_type, meta)

    def _status_snapshot(self, session_key, session_type, meta) -> dict:
        # Live driver telemetry — always available, even outside race
        # sessions. The monitor UI uses this to render the drivers table.
        drivers_state = self._build_drivers_state()

        # Snapshot recent events for the timeline pane (newest first).
        # Convert the deque to a regular list for JSON serialisation.
        recent_events = list(self._recent_events)

        # Session clock + lap-counter info, surfaced so the top bar of
        # the monitor doesn't have to do its own SDK reads.
        ir = self.ir
        elapsed   = float(ir["SessionTime"] or 0.0)
        remaining = float(ir["SessionTimeRemain"] or 0.0)
        lap_total = ir["SessionLapsRemain"]  # iRacing's "laps remaining"
        sess_state = int(ir["SessionState"] or 0)

        # Driver-counting helpers for the top bar
        on_track = sum(1 for d in drivers_state if d["in_world"] and not d["on_pit"])
        in_pits  = sum(1 for d in drivers_state if d["on_pit"])
        out      = sum(1 for d in drivers_state if not d["in_world"])

        # Weather snapshot
        weather = {
            "track_temp_c": ir["TrackTempCrew"],
            "air_temp_c":   ir["AirTemp"],
            "wetness":      ir["TrackWetness"],
            "skies":        ir["Skies"],
        }

        # Tire temps for the local player (None if spectating). The
        # pit-box measurement plus the live carcass temps, see the two
        # readers. `tire_wear` is the tread remaining as last published
        # by iRacing, i.e. measured at the most recent stop.
        tire_temps = self._read_tire_temps()
        tire_temps_live = self._read_tire_temps_live()
        tire_wear = self._wear_latest
        setup = self._read_setup()

        return {
            "connected":         True,
            "logging":           self._log_fp is not None,
            "log_path":          str(self._log_path) if self._log_path else None,
            "log_filename":      self._log_path.name if self._log_path else None,
            "started_at":        self._log_started_at,
            "session_type":      session_type,
            "session_name":      meta.get("session_name", ""),
            "session_key":       list(session_key) if session_key else None,
            "session_state":     sess_state,
            "track":             meta.get("track", ""),
            "track_config":      meta.get("track_config", ""),
            "drivers_count":     len(meta.get("drivers", [])),
            "drivers":           drivers_state,
            "recent_events":     recent_events,
            "laps_logged":       self._laps_logged,
            "incidents_logged":  self._incidents_logged,
            "final_written":     self._final_written,
            "elapsed":           elapsed,
            "remaining":         remaining,
            "laps_remaining":    int(lap_total) if (lap_total is not None and 0 <= lap_total < 99999) else None,
            "weather":           weather,
            "tire_temps":        tire_temps,
            "tire_temps_live":   tire_temps_live,
            "tire_wear":         tire_wear,
            "setup":             setup,
            "counts": {
                "on_track": on_track,
                "in_pits":  in_pits,
                "out":      out,
            },
            # Surface chart selection in /status so the operator panel
            # can show which drivers are pinned without a separate fetch.
            "chart_selected": list(self._chart_selected),
            "chart_type":     self._chart_type,
            "chart_colors":   {str(k): v for k, v in self._chart_colors.items()},
        }

    # ----- chart endpoints support ---------------------------------------
    def get_chart_state(self) -> dict:
        """Build the JSON payload the chart-render page polls.
        Includes the operator's selection plus the full lap history per
        selected driver so the chart can render without further fetches.
        """
        drivers_meta = {
            d["car_idx"]: d
            for d in self._log_session_meta.get("drivers", [])
        }
        selected = []
        for cidx in self._chart_selected:
            meta = drivers_meta.get(cidx, {})
            selected.append({
                "car_idx":    cidx,
                "car_number": meta.get("car_number", "?"),
                "name":       meta.get("name", "Unknown"),
                "color":      self._chart_colors.get(cidx, "#ff6b35"),
                "laps":       list(self._chart_lap_data.get(cidx, [])),
            })
        return {
            "chart_type":   self._chart_type,
            "track":        self._log_session_meta.get("track", ""),
            "session_name": self._log_session_meta.get("session_name", ""),
            "logging":      self._log_fp is not None,
            "selected":     selected,
        }

    def set_chart_selection(self, drivers, chart_type=None) -> None:
        """Operator updates: replace the selection list and/or chart
        type. Drivers list is sanitized — keeps unique valid car_idx
        ints, capped at CHART_MAX_SELECTED to avoid clutter.
        """
        # Allowed chart types must match what the renderer can draw —
        # see /chart/render and the share-side _parse_share_params(),
        # both of which already accept "gap" (gap-to-leader). The
        # operator's local picker had a stale allowlist that silently
        # dropped "gap" requests, so the button on the live monitor
        # appeared inert. Keep this list in sync with the renderer.
        if chart_type in ("laptime", "position", "gap"):
            self._chart_type = chart_type
        if isinstance(drivers, list):
            clean: list[int] = []
            for raw in drivers:
                try:
                    cidx = int(raw)
                except (TypeError, ValueError):
                    continue
                if cidx in clean:
                    continue
                clean.append(cidx)
                if len(clean) >= CHART_MAX_SELECTED:
                    break
            self._chart_selected = clean

    def set_chart_top3(self) -> None:
        """Convenience: pin the current overall top 3 to the chart."""
        state = self._build_drivers_state()
        in_world_top = [r for r in state if r["in_world"] and r["position"] > 0]
        in_world_top.sort(key=lambda r: r["position"])
        self._chart_selected = [r["car_idx"] for r in in_world_top[:3]]


# ---------------------------------------------------------------------------
# Flask
# ---------------------------------------------------------------------------
app = Flask(__name__)
poller = RaceLogger()


@app.before_request
def _gate_remote_to_share():
    """Defense in depth: when a request arrives via Cloudflare (Cf-Ray
    header present), restrict access to /share/* paths only. Even if
    cloudflared is misconfigured to forward everything, the local server
    itself refuses to serve admin endpoints (operator panel, log
    downloads, /chart/select, etc.) to remote viewers.

    Local LAN viewers don't carry that header and access everything as
    before.
    """
    if request.headers.get("Cf-Ray") and not request.path.startswith("/share/"):
        abort(404)


@app.route("/")
def index():
    return render_template_string(STATUS_HTML)


@app.route("/status")
def status():
    return jsonify(poller.get())


@app.route("/log")
def download_log():
    """Download the current log file (or 404 if no race is active)."""
    if not poller._log_path or not poller._log_path.is_file():
        abort(404)
    return send_file(str(poller._log_path), as_attachment=True,
                     download_name=poller._log_path.name,
                     mimetype="application/x-ndjson")


@app.route("/logs")
def list_logs():
    """List every log file we've written, newest first."""
    out = []
    for p in sorted(LOGS_DIR.glob("*.jsonl"),
                    key=lambda p: p.stat().st_mtime, reverse=True):
        st = p.stat()
        out.append({
            "name":     p.name,
            "size":     st.st_size,
            "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        })
    return jsonify({"logs": out})


@app.route("/log/<path:name>")
def download_specific(name: str):
    """Download a previous log by filename."""
    safe = re.sub(r"[^A-Za-z0-9_\-.]+", "", name)
    if safe != name:
        abort(400)
    p = LOGS_DIR / safe
    if not p.is_file():
        abort(404)
    return send_file(str(p), as_attachment=True, download_name=p.name,
                     mimetype="application/x-ndjson")


# ----- CLS league-manager upload -------------------------------------------
# Setup + status page for drivers who only run the logger (no OBS overlays).

@app.route("/league")
def league_page():
    return render_template_string(LEAGUE_HTML)


@app.route("/league/state")
def league_state():
    cfg = cls_load_config()
    state = cls_load_state()
    logs = []
    for p in sorted(LOGS_DIR.glob("*.jsonl"),
                    key=lambda p: p.stat().st_mtime, reverse=True)[:25]:
        st = p.stat()
        info = state.get(p.name, {})
        logs.append({
            "name":     p.name,
            "size":     st.st_size,
            "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
            "status":   info.get("status", "new"),
            "message":  info.get("message", ""),
            "at":       info.get("at", ""),
            "active":   bool(poller._log_path and poller._log_path.name == p.name),
        })
    return jsonify({"config": cfg, "logs": logs, "version": LOGGER_VERSION,
                    "live_status": cls_live_status})


@app.route("/league/save", methods=["POST"])
def league_save():
    payload = request.get_json(silent=True) or {}
    cfg = cls_save_config(
        payload.get("url", ""),
        payload.get("token", ""),
        bool(payload.get("auto", True)),
        bool(payload.get("live", True)),
    )
    return jsonify({"ok": True, "config": cfg})


@app.route("/league/test", methods=["POST"])
def league_test():
    payload = request.get_json(silent=True) or {}
    ok, msg = cls_ping(payload.get("url", ""), payload.get("token", ""))
    return jsonify({"ok": ok, "message": msg})


@app.route("/league/upload", methods=["POST"])
def league_upload():
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name", ""))
    safe = re.sub(r"[^A-Za-z0-9_\-.]+", "", name)
    if safe != name or not name:
        abort(400)
    p = LOGS_DIR / safe
    if not p.is_file():
        abort(404)
    cls_set_state(p.name, "sending", "Sending to the league site…")
    cls_upload_async(p)
    return jsonify({"ok": True})


# ----- Live chart endpoints ------------------------------------------------
# Pattern: operator picks drivers + chart type in the live monitor (which
# POSTs to /chart/select); the OBS browser source loads /chart/render and
# polls /chart/state every second. State is shared across all viewers so
# the operator's selection instantly updates whatever's on screen in OBS.

@app.route("/chart/state")
def chart_state():
    return jsonify(poller.get_chart_state())


@app.route("/chart/select", methods=["POST"])
def chart_select():
    payload = request.get_json(silent=True) or {}
    poller.set_chart_selection(
        payload.get("drivers", []),
        chart_type=payload.get("type"),
    )
    return jsonify({"ok": True,
                    "selected": list(poller._chart_selected),
                    "type":     poller._chart_type})


@app.route("/chart/top3", methods=["POST"])
def chart_top3():
    poller.set_chart_top3()
    return jsonify({"ok": True,
                    "selected": list(poller._chart_selected)})


@app.route("/chart/render")
def chart_render():
    """The OBS browser-source page. Pure SVG chart, polls /chart/state
    every second. Add this URL as a Browser Source in OBS at 600×360."""
    return render_template_string(CHART_HTML)


# ----- Public share endpoints ----------------------------------------------
# Stateless. Driver selection lives entirely in URL parameters, so an
# arbitrary number of remote viewers can each have their own view at
# the same time without affecting the operator's selection or each
# other. Designed to be safe to expose via Cloudflare Tunnel.
#
# Driver identifiers in URL params are CAR NUMBERS (the visible "#11"
# strings) rather than internal car_idx values — they're stable across
# sessions and shareable in URLs ("?drivers=11,23").

def _car_numbers_to_idxs(car_numbers: list[str]) -> list[int]:
    """Resolve car-number strings to internal car_idx values for the
    current session. Returns idxs in the order the numbers were given;
    silently drops unknown numbers."""
    by_number = {
        str(d.get("car_number", "")): d["car_idx"]
        for d in poller._log_session_meta.get("drivers", [])
    }
    out = []
    for n in car_numbers:
        idx = by_number.get(str(n).strip())
        if idx is not None and idx not in out:
            out.append(idx)
    return out


def _parse_share_params() -> tuple[list[str], str]:
    """Parse drivers + type from the URL. Returns (car_numbers, type)."""
    raw = request.args.get("drivers", "") or ""
    car_numbers = [s for s in raw.split(",") if s.strip()]
    chart_type = (request.args.get("type") or "laptime").lower()
    if chart_type not in ("laptime", "position", "gap"):
        chart_type = "laptime"
    return car_numbers, chart_type


@app.route("/share/data")
def share_data():
    """Stateless JSON for the public share page. Returns the full
    driver list (so the picker can populate) AND the chart data for
    the selected drivers (so the chart can draw without a second
    fetch).

    URL params:
      drivers  comma-separated car NUMBERS, e.g. "11,23,45"
      type     "laptime" | "position" | "gap"
    """
    car_numbers, chart_type = _parse_share_params()
    selected_idxs = _car_numbers_to_idxs(car_numbers)

    # Build the public-safe driver list (no admin info, no irating, no
    # license, no team data — keep it minimal for public consumption).
    drivers_safe = []
    drivers_meta = poller._log_session_meta.get("drivers", []) or []
    for d in drivers_meta:
        cidx = d["car_idx"]
        drivers_safe.append({
            "car_number": d.get("car_number", ""),
            "name":       d.get("name", "Unknown"),
            "car":        d.get("car", ""),
            "car_class":  d.get("car_class", ""),
            "color":      poller._chart_colors.get(cidx, "#ff6b35"),
        })

    # Chart data per selected driver
    selected = []
    for cidx in selected_idxs:
        meta = next((d for d in drivers_meta if d["car_idx"] == cidx), {})
        selected.append({
            "car_number": meta.get("car_number", "?"),
            "name":       meta.get("name", "Unknown"),
            "color":      poller._chart_colors.get(cidx, "#ff6b35"),
            "laps":       list(poller._chart_lap_data.get(cidx, [])),
        })

    return jsonify({
        "chart_type":   chart_type,
        "track":        poller._log_session_meta.get("track", ""),
        "track_config": poller._log_session_meta.get("track_config", ""),
        "session_name": poller._log_session_meta.get("session_name", ""),
        "session_type": poller._log_session_meta.get("session_type", ""),
        "logging":      poller._log_fp is not None,
        "all_drivers":  drivers_safe,
        "selected":     selected,
    })


@app.route("/share/standings/data")
def share_standings_data():
    """Stateless live-standings JSON for the public standings page.
    Same shape as the live monitor's drivers table but with admin /
    diagnostic fields stripped."""
    state = poller._build_drivers_state()
    safe = []
    for r in state:
        safe.append({
            "position":     r["position"],
            "car_number":   r["car_number"],
            "name":         r["name"],
            "car":          r["car"],
            "car_class":    r["car_class"],
            "lap":          r["lap"],
            "last_lap":     r["last_lap"],
            "best_lap":     r["best_lap"],
            "gap_to_leader": r["gap_to_leader"],
            "on_pit":       r["on_pit"],
            "in_world":     r["in_world"],
            "incidents":    r["incidents"],
            "pit_stops":    r["pit_stops"],
            "overtakes":    r.get("overtakes", 0),
            "overtaken":    r.get("overtaken", 0),
            "grid_pos":     r.get("grid_pos"),
            "pos_delta":    r.get("pos_delta"),
            "last_pit_duration": r.get("last_pit_duration"),
        })
    return jsonify({
        "track":        poller._log_session_meta.get("track", ""),
        "track_config": poller._log_session_meta.get("track_config", ""),
        "session_name": poller._log_session_meta.get("session_name", ""),
        "session_type": poller._log_session_meta.get("session_type", ""),
        "drivers":      safe,
    })


@app.route("/share/chart")
def share_chart():
    """Public-safe chart page with a built-in driver picker. State
    lives in URL params, so each viewer's selection is independent
    and shareable."""
    return render_template_string(SHARE_CHART_HTML)


@app.route("/share/standings")
def share_standings():
    """Public-safe live standings table. Mobile-friendly."""
    return render_template_string(SHARE_STANDINGS_HTML)


# ---------------------------------------------------------------------------
# HTML — minimal status page
# ---------------------------------------------------------------------------

LEAGUE_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Race Logger — League upload</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: 'Segoe UI', system-ui, sans-serif; background: #0a0a0f;
         color: #e8e8ea; padding: 20px; font-variant-numeric: tabular-nums; }
  .wrap { max-width: 820px; margin: 0 auto; display: flex;
          flex-direction: column; gap: 14px; }
  h1 { font-size: 17px; color: #ff6b35; letter-spacing: 1px; }
  h2 { font-size: 13px; text-transform: uppercase; letter-spacing: 1px;
       color: #8a8aa0; margin-bottom: 8px; }
  .card { background: #14141c; border: 1px solid #26262f; border-radius: 8px;
          padding: 16px; }
  label { display: block; font-size: 12px; color: #8a8aa0; margin-bottom: 4px; }
  input[type=text] { width: 100%; padding: 8px 10px; border-radius: 6px;
        border: 1px solid #2e2e3d; background: #0a0a0f; color: #e8e8ea;
        font-family: inherit; font-size: 13px; }
  .row { margin-bottom: 12px; }
  .check { display: flex; align-items: center; gap: 8px; font-size: 13px;
           color: #c8c8d4; }
  button { padding: 8px 14px; border-radius: 6px; border: 0; cursor: pointer;
           font-weight: 700; font-size: 12px; font-family: inherit; }
  button.primary { background: #ff6b35; color: #0a0a0f; }
  button.ghost { background: #1f1f2b; color: #c8c8d4; border: 1px solid #2e2e3d; }
  .msg { margin-top: 10px; font-size: 13px; padding: 8px 10px; border-radius: 6px;
         display: none; }
  .msg.ok  { display: block; background: #10251c; color: #7fe0b0; border: 1px solid #1c4634; }
  .msg.err { display: block; background: #2a1216; color: #ff9c9c; border: 1px solid #5c2028; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th { text-align: left; color: #6a6a7a; font-weight: 600; padding: 6px 4px;
       text-transform: uppercase; font-size: 10px; letter-spacing: 1px; }
  td { padding: 7px 4px; border-top: 1px solid #1f1f2b; vertical-align: top; }
  .pill { padding: 2px 8px; border-radius: 10px; font-size: 10px; font-weight: 800;
          letter-spacing: 0.5px; }
  .pill.ok      { background: #10251c; color: #7fe0b0; }
  .pill.error   { background: #2a1216; color: #ff9c9c; }
  .pill.sending { background: #241d10; color: #e5c07b; }
  .pill.new     { background: #1f1f2b; color: #8a8aa0; }
  .hint { font-size: 11px; color: #6a6a7a; line-height: 1.5; }
  a { color: #ff8a5b; }
</style>
</head>
<body>
<div class="wrap">
  <div style="display:flex;justify-content:space-between;align-items:center">
    <h1>RACE LOGGER — LEAGUE UPLOAD</h1>
    <a href="/">← live monitor</a>
  </div>

  <div class="card">
    <h2>Setup</h2>
    <div class="row">
      <label for="url">League site</label>
      <input type="text" id="url" spellcheck="false">
    </div>
    <div class="row">
      <label for="token">Your personal key</label>
      <input type="text" id="token" spellcheck="false"
             placeholder="cls_rl_…  — copy it from the league site">
    </div>
    <div class="row check">
      <input type="checkbox" id="auto" checked>
      <label for="auto" style="margin:0">Send every finished race log automatically</label>
    </div>
    <div class="row check">
      <input type="checkbox" id="live" checked>
      <label for="live" style="margin:0">Send my pit stops live (tire wear for the league stream)</label>
    </div>
    <div class="hint" id="livestat" style="margin:-4px 0 12px 26px"></div>
    <div style="display:flex;gap:8px">
      <button class="primary" onclick="save()">Save</button>
      <button class="ghost" onclick="test()">Test connection</button>
    </div>
    <div id="msg" class="msg"></div>
    <p class="hint" style="margin-top:12px">
      Get your key on the league site under <strong>Race Logger</strong> (you have to be
      signed in). It only allows uploading race logs as you — nothing else. Logs are always
      kept on this PC too, in the <code>logs</code> folder next to the program.
    </p>
  </div>

  <div class="card">
    <h2>Recorded races</h2>
    <table>
      <thead>
        <tr><th>File</th><th>Recorded</th><th>Size</th><th>Upload</th><th></th></tr>
      </thead>
      <tbody id="rows"><tr><td colspan="5" class="hint">Loading…</td></tr></tbody>
    </table>
    <p class="hint" style="margin-top:10px">
      Only race sessions are recorded — practice and qualifying are ignored. A race that is
      still running shows up here as soon as it starts and is sent when it ends.
    </p>
  </div>
</div>

<script>
let loaded = false;

function show(ok, text) {
  const m = document.getElementById('msg');
  m.className = 'msg ' + (ok ? 'ok' : 'err');
  m.textContent = text;
}

function fmtSize(b) {
  if (b < 1024) return b + ' B';
  if (b < 1024 * 1024) return (b / 1024).toFixed(0) + ' KB';
  return (b / 1024 / 1024).toFixed(1) + ' MB';
}

async function refresh() {
  const r = await fetch('/league/state');
  const s = await r.json();
  if (!loaded) {
    document.getElementById('url').value   = s.config.url || '';
    document.getElementById('token').value = s.config.token || '';
    document.getElementById('auto').checked = !!s.config.auto;
    document.getElementById('live').checked = s.config.live !== false;
    loaded = true;
  }
  const ls = s.live_status || {};
  document.getElementById('livestat').textContent = ls.at
    ? `Last pit stop (#${ls.stop ?? '?'}) ${ls.ok ? 'sent' : 'not sent: ' + ls.message} at ${ls.at.replace('T', ' ')}`
    : '';
  const rows = s.logs.map(l => {
    const status = l.status || 'new';
    const label  = status === 'ok' ? 'sent'
                 : status === 'error' ? 'failed'
                 : status === 'sending' ? 'sending…' : 'not sent';
    const btn = (status === 'sending')
      ? ''
      : `<button class="ghost" onclick="send('${l.name}')">` +
        (status === 'ok' ? 'Send again' : 'Send now') + `</button>`;
    return `<tr>
      <td>${l.name}${l.active ? ' <span class="pill sending">recording</span>' : ''}</td>
      <td>${(l.modified || '').replace('T', ' ')}</td>
      <td>${fmtSize(l.size)}</td>
      <td><span class="pill ${status}">${label}</span>
          <div class="hint">${l.message || ''}</div></td>
      <td style="text-align:right">${btn}</td>
    </tr>`;
  });
  document.getElementById('rows').innerHTML =
    rows.join('') || '<tr><td colspan="5" class="hint">No race recorded yet.</td></tr>';
}

function body() {
  return JSON.stringify({
    url:   document.getElementById('url').value,
    token: document.getElementById('token').value,
    auto:  document.getElementById('auto').checked,
    live:  document.getElementById('live').checked,
  });
}

async function save() {
  const r = await fetch('/league/save', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: body()});
  const s = await r.json();
  show(s.ok, s.ok ? 'Saved.' : 'Could not save.');
}

async function test() {
  show(true, 'Checking…');
  const r = await fetch('/league/test', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: body()});
  const s = await r.json();
  show(s.ok, s.message);
}

async function send(name) {
  await fetch('/league/upload', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name: name})});
  refresh();
}

refresh();
setInterval(refresh, 4000);
</script>
</body>
</html>
"""
STATUS_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>iRacing Race Monitor</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { height: 100%; }
  body {
    font-family: 'Segoe UI', system-ui, sans-serif;
    background: #0a0a0f; color: #e8e8ea;
    padding: 16px;
    font-variant-numeric: tabular-nums;
  }

  .app {
    max-width: 1500px; margin: 0 auto;
    display: flex; flex-direction: column; gap: 12px;
  }

  /* === Header bar === */
  .header {
    display: flex; align-items: center; justify-content: space-between;
    padding: 12px 18px;
    background: #14141c;
    border: 1px solid #26262f;
    border-radius: 8px;
  }
  .header h1 {
    font-size: 17px; color: #ff6b35; letter-spacing: 1px;
    font-weight: 800;
  }
  .header .right { display: flex; gap: 10px; align-items: center; }
  .pill {
    display: inline-block;
    padding: 4px 12px; border-radius: 14px;
    font-size: 11px; font-weight: 800; letter-spacing: 1px;
  }
  .pill.rec  { background: #3a1518; color: #ff8a8a;
               border: 1px solid #6c2027; animation: pulse 1.5s ease-in-out infinite; }
  .pill.idle { background: #1f1f2b; color: #8a8aa0; border: 1px solid #2e2e3d; }
  @keyframes pulse {
    0%,100% { opacity: 1; }
    50%     { opacity: 0.55; }
  }
  a.btn {
    display: inline-block; padding: 6px 12px;
    background: #ff6b35; color: #0a0a0f;
    border-radius: 6px; text-decoration: none;
    font-weight: 700; font-size: 12px;
  }
  a.btn:hover { background: #ff8a5b; }
  a.btn[disabled], a.btn.disabled { background: #2a2a38; color: #6a6a7a;
                                     pointer-events: none; }

  /* === Race info bar === */
  .info {
    display: grid;
    grid-template-columns: 1.4fr 1fr 1fr 1fr 1fr;
    background: #14141c;
    border: 1px solid #26262f;
    border-radius: 8px;
    overflow: hidden;
  }
  .info .cell {
    padding: 12px 16px;
    border-right: 1px solid #1f1f2b;
    min-width: 0;
  }
  .info .cell:last-child { border-right: none; }
  .info .label {
    font-size: 10px; text-transform: uppercase; letter-spacing: 1.2px;
    color: #7a7a90; font-weight: 700; margin-bottom: 4px;
  }
  .info .value {
    font-size: 16px; font-weight: 700; color: #fff;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .info .value.small { font-size: 13px; }
  .stype.race  { color: #ff6b35; }
  .stype.qual  { color: #4ade80; }
  .stype.prac  { color: #22c9e0; }
  .weather-pill {
    padding: 1px 10px; border-radius: 12px;
    font-size: 13px; font-weight: 700;
  }
  .weather-pill.dry { background: #2d1f11; color: #ff9f5a;
                      border: 1px solid #5a3a1f; }
  .weather-pill.wet { background: #0f2036; color: #61b4ff;
                      border: 1px solid #254a73; }

  /* === Counts mini-bar === */
  .counts {
    display: flex; align-items: center; gap: 14px;
    padding: 8px 18px;
    background: #1b1b26;
    border: 1px solid #26262f;
    border-radius: 8px;
    font-size: 12px;
  }
  .counts .item { color: #c8c8d8; font-weight: 600; }
  .counts .item .num { font-size: 16px; font-weight: 800;
                        color: #fff; margin-right: 4px; }
  .counts .item .sub { color: #7a7a90; font-weight: 500;
                        text-transform: uppercase; letter-spacing: 1px;
                        font-size: 10px; }

  /* === Two-pane main area === */
  .main {
    display: grid;
    grid-template-columns: 2fr 1fr;
    gap: 12px;
    min-height: 0;
  }

  .panel {
    background: #14141c;
    border: 1px solid #26262f;
    border-radius: 8px;
    overflow: hidden;
    display: flex; flex-direction: column; min-height: 0;
  }
  .panel-header {
    padding: 10px 16px;
    background: #1b1b26;
    border-bottom: 1px solid #26262f;
    font-size: 11px; text-transform: uppercase; letter-spacing: 1.5px;
    color: #9a9aad; font-weight: 800;
    display: flex; align-items: center; justify-content: space-between;
  }

  /* === Drivers table === */
  .drivers {
    overflow-y: auto;
    max-height: 75vh;
  }
  .drv-row {
    display: grid;
    grid-template-columns: 42px 50px 1fr 75px 75px 65px 60px 50px;
    align-items: center;
    padding: 7px 14px;
    border-bottom: 1px solid #1d1d27;
    font-size: 13px;
  }
  .drv-row.head {
    position: sticky; top: 0; z-index: 1;
    background: #1b1b26;
    font-size: 10px; text-transform: uppercase; letter-spacing: 1px;
    color: #7a7a90; font-weight: 800;
    padding: 8px 14px;
  }
  .drv-row.out      { opacity: 0.45; }
  .drv-row.pit-row  { background: rgba(255, 195, 0, 0.04); }
  .drv-row.clickable { cursor: pointer; transition: background .12s; }
  .drv-row.clickable:hover { background: rgba(255,255,255,0.04); }
  .drv-row.charted {
    background: rgba(255,107,53,0.08);
    box-shadow: inset 4px 0 0 var(--chart-color, #ff6b35);
  }

  .drv-pos {
    font-size: 17px; font-weight: 800; color: #fff; text-align: center;
  }
  .drv-pos.p1 { color: #ffd166; }
  .drv-pos.p2 { color: #c0c0d0; }
  .drv-pos.p3 { color: #cd7f32; }
  .drv-num {
    background: #fff; color: #0a0a0f;
    padding: 2px 6px; border-radius: 3px;
    font-size: 11px; font-weight: 800;
    text-align: center; min-width: 36px;
  }
  .drv-name {
    font-weight: 600; color: #fff;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    padding-right: 10px;
  }
  .drv-name .sub {
    display: block;
    font-size: 10px; color: #7a7a90; font-weight: 500;
    margin-top: 1px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .drv-name .sub .class {
    color: #61b4ff; font-weight: 700;
    margin-right: 4px;
  }
  .drv-time { text-align: right; color: #c8c8d8; }
  .drv-best { text-align: right; color: #ffd166; font-weight: 600; }
  .drv-gap  { text-align: right; color: #c8c8d8; font-weight: 600; }
  /* Overtakes / overtaken cell — green up arrow + red down arrow */
  .drv-ot {
    text-align: right; font-size: 11px; font-weight: 700;
    padding-right: 4px;
    font-variant-numeric: tabular-nums;
  }
  .drv-ot .up   { color: #4ade80; }
  .drv-ot .down { color: #ff8888; margin-left: 6px; }
  .drv-ot .zero { color: #3a3a4a; }
  .drv-inc {
    text-align: right; padding-right: 4px;
  }
  .drv-inc .num {
    background: #2a1a1a; color: #ff8888;
    padding: 1px 8px; border-radius: 10px;
    font-size: 11px; font-weight: 700; min-width: 24px;
    display: inline-block;
  }
  .drv-inc .num.zero { background: transparent; color: #4a4a5a; }

  /* === Chart control panel === */
  .chart-bar {
    background: #14141c;
    border: 1px solid #26262f;
    border-radius: 8px;
    padding: 10px 14px;
  }
  .chart-bar .head {
    display: flex; align-items: center; gap: 14px;
    margin-bottom: 8px; flex-wrap: wrap;
  }
  .chart-bar h3 {
    font-size: 11px; color: #9a9aad; text-transform: uppercase;
    letter-spacing: 1.5px; font-weight: 800;
  }
  .chart-bar .seg {
    display: inline-flex; background: #1b1b26;
    border: 1px solid #2e2e3d; border-radius: 6px; overflow: hidden;
  }
  .chart-bar .seg button {
    background: transparent; border: none;
    color: #c8c8d8; font-size: 11px; font-weight: 700;
    padding: 4px 10px; cursor: pointer; letter-spacing: 0.5px;
  }
  .chart-bar .seg button.active {
    background: #ff6b35; color: #0a0a0f;
  }
  .chart-bar button.act {
    background: #2a2a38; border: 1px solid #3a3a4a;
    color: #c8c8d8; font-size: 11px; font-weight: 700;
    padding: 4px 12px; border-radius: 6px; cursor: pointer;
  }
  .chart-bar button.act:hover { background: #3a3a4a; color: #fff; }
  .chart-bar a.dl-url {
    color: #ff6b35; text-decoration: none;
    font-size: 10px; font-family: monospace;
    margin-left: auto;
    padding: 4px 8px;
    border: 1px dashed #3a3a4a; border-radius: 4px;
  }
  .chart-bar a.dl-url:hover { border-style: solid; }
  .chart-bar .chips {
    display: flex; gap: 6px; flex-wrap: wrap;
    min-height: 22px;
  }
  .chart-chip {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 3px 4px 3px 8px; border-radius: 12px;
    background: #1b1b26; border: 1px solid #2e2e3d;
    font-size: 11px; font-weight: 700;
  }
  .chart-chip .swatch {
    width: 8px; height: 8px; border-radius: 50%;
  }
  .chart-chip .num { color: #c8c8d8; }
  .chart-chip .name { color: #fff; }
  .chart-chip .x {
    background: transparent; border: none; color: #7a7a90;
    font-size: 14px; line-height: 1; cursor: pointer;
    padding: 0 4px; margin-left: 2px;
  }
  .chart-chip .x:hover { color: #ff8888; }
  .chart-empty {
    color: #6a6a7a; font-size: 11px; font-style: italic;
  }

  /* === Tire temps panel (local player only) === */
  .tires {
    display: none; /* shown by JS when data available */
    background: #14141c;
    border: 1px solid #26262f;
    border-radius: 8px;
    padding: 10px 14px;
  }
  .tires.visible { display: block; }
  .tires .head {
    display: flex; justify-content: space-between; align-items: center;
    margin-bottom: 8px;
  }
  .tires .head h3 {
    font-size: 11px; color: #9a9aad; text-transform: uppercase;
    letter-spacing: 1.5px; font-weight: 800;
  }
  .tires .head .note {
    font-size: 10px; color: #7a7a90;
  }
  .tires .grid {
    display: grid; grid-template-columns: 1fr 1fr; gap: 8px;
  }
  .tire-corner {
    display: flex; flex-direction: column; gap: 2px;
    background: #1b1b26;
    border: 1px solid #26262f;
    border-radius: 6px;
    padding: 6px 10px;
  }
  .tire-corner .lbl {
    font-size: 10px; color: #7a7a90; font-weight: 700;
    letter-spacing: 1px;
  }
  .tire-corner .vals {
    display: flex; gap: 10px;
    font-size: 14px; font-weight: 700;
    font-variant-numeric: tabular-nums;
  }
  .tire-corner .vals span {
    flex: 1; text-align: center;
  }
  /* Tread remaining, under the temps. Muted on purpose: iRacing only
     refreshes it in the box, so it is a measurement, not a live value. */
  .tire-corner .tread {
    display: flex; gap: 10px;
    font-size: 11px; color: #8a8aa0;
    font-variant-numeric: tabular-nums;
  }
  .tire-corner .tread span { flex: 1; text-align: center; }
  .tire-corner .tread .worn { color: #ffd166; }
  .tire-corner .tread .gone { color: #ff8888; }
  .tires .head .setup { font-size: 11px; color: #8a8aa0; }
  .tires .head .setup b { color: #c9c9d6; font-weight: 700; }
  .tires .head .setup .edited { color: #ffd166; }
  /* Tire temp color coding: cool (blue) / warm (green) / hot (red).
     Sim-racing-friendly thresholds for slick tires (~80–105°C optimal). */
  .t-cool { color: #61b4ff; }
  .t-ok   { color: #4ade80; }
  .t-hot  { color: #ff8888; }
  .pit-flag {
    display: inline-block; margin-left: 6px;
    background: #3a1a1a; color: #ff8888;
    border: 1px solid #5c2a2a;
    padding: 1px 6px; border-radius: 3px;
    font-size: 9px; font-weight: 800; letter-spacing: 0.5px;
  }
  .out-flag {
    color: #6a6a7a; font-style: italic; font-size: 11px;
  }

  /* === Event timeline === */
  .timeline {
    overflow-y: auto;
    max-height: 75vh;
    padding: 4px 0;
  }
  .ev {
    padding: 8px 14px;
    border-bottom: 1px solid #1d1d27;
    font-size: 12px;
  }
  .ev .when {
    color: #7a7a90; font-size: 11px; font-family: monospace;
    margin-right: 8px;
  }
  .ev.ev-lap {}
  .ev.ev-lap .who { color: #c8c8d8; font-weight: 600; }
  .ev.ev-lap .lap-time { color: #ffd166; font-weight: 700; }
  .ev.ev-incident { background: rgba(255, 60, 60, 0.05); }
  .ev.ev-incident .icon { color: #ff8888; font-weight: 800; margin-right: 4px; }
  .ev.ev-incident .who { color: #ff8888; font-weight: 700; }
  .ev.ev-incident .desc { color: #c8c8d8; font-size: 11px; margin-top: 2px; }
  .ev.ev-pit { background: rgba(255, 195, 0, 0.05); }
  .ev.ev-pit .icon { color: #ffd166; margin-right: 4px; }
  .ev.ev-pit .who  { color: #ffd166; font-weight: 700; }
  .ev.ev-flag { background: rgba(34, 201, 224, 0.05); }
  .ev.ev-flag .icon { color: #22c9e0; margin-right: 4px; }
  .ev.ev-flag .what { color: #22c9e0; font-weight: 800; text-transform: uppercase; }
  .ev.ev-penalty { background: rgba(255, 60, 60, 0.08); }
  .ev.ev-penalty .icon { color: #ff6b6b; margin-right: 4px; font-weight: 800; }
  .ev.ev-penalty .who  { color: #ff6b6b; font-weight: 700; }
  .ev.ev-penalty .what { color: #ff6b6b; font-weight: 800; text-transform: uppercase; }
  .ev.ev-slow_lap .icon { color: #ff9800; margin-right: 4px; }
  .ev.ev-slow_lap .who  { color: #ff9800; font-weight: 700; }
  .ev .pos {
    display: inline-block;
    background: #1f1f2b;
    color: #c8c8d8; font-weight: 700;
    padding: 0 6px; border-radius: 3px; font-size: 10px;
    margin-right: 6px;
  }

  .empty {
    padding: 30px 16px; text-align: center;
    color: #7a7a90; font-size: 12px;
  }

  /* === Past logs (collapsed below) === */
  .past-logs { font-size: 12px; padding: 8px 14px; }
  .past-logs h3 {
    font-size: 10px; color: #9a9aad; text-transform: uppercase;
    letter-spacing: 1.5px; margin: 8px 0; font-weight: 800;
  }
  .past-logs a { color: #ff6b35; text-decoration: none; font-family: monospace; }
  .past-logs a:hover { text-decoration: underline; }
  .past-row { padding: 3px 0; color: #8a8aa0; font-size: 11px; }
  .past-row .meta { margin-left: 8px; }
</style>
</head>
<body>

<div class="app">

  <!-- HEADER -->
  <div class="header">
    <h1>iRACING RACE MONITOR</h1>
    <div class="right">
      <span id="rec-pill" class="pill idle">idle</span>
      <a id="dl-btn" class="btn disabled" href="/log">Download log</a>
    </div>
  </div>

  <!-- RACE INFO BAR -->
  <div class="info">
    <div class="cell">
      <div class="label">Track</div>
      <div class="value" id="track">—</div>
    </div>
    <div class="cell">
      <div class="label">Session</div>
      <div class="value" id="session">—</div>
    </div>
    <div class="cell">
      <div class="label">Elapsed / Remaining</div>
      <div class="value small" id="time">—</div>
    </div>
    <div class="cell">
      <div class="label">Weather</div>
      <div class="value" id="weather">—</div>
    </div>
    <div class="cell">
      <div class="label">Track temp</div>
      <div class="value" id="temp">—</div>
    </div>
  </div>

  <!-- COUNTS -->
  <div class="counts">
    <div class="item"><span class="num" id="cnt-on">0</span><span class="sub">On track</span></div>
    <div class="item"><span class="num" id="cnt-pit">0</span><span class="sub">In pits</span></div>
    <div class="item"><span class="num" id="cnt-out">0</span><span class="sub">Out</span></div>
    <div class="item" style="margin-left:auto;"><span class="num" id="cnt-laps">0</span><span class="sub">Laps logged</span></div>
    <div class="item"><span class="num" id="cnt-inc">0</span><span class="sub">Incidents logged</span></div>
  </div>

  <!-- CHART CONTROL PANEL — operator picks drivers + chart type for the
       OBS-source chart at /chart/render -->
  <div class="chart-bar">
    <div class="head">
      <h3>Live chart</h3>
      <div class="seg" id="chart-type-seg">
        <button data-type="laptime" class="active">Lap times</button>
        <button data-type="position">Position</button>
        <button data-type="gap">Gap to leader</button>
      </div>
      <button class="act" onclick="chartTop3()">Top 3</button>
      <button class="act" onclick="chartClear()">Clear</button>
      <a class="dl-url" id="chart-url" href="/chart/render" target="_blank">
        OBS source: /chart/render
      </a>
    </div>
    <div class="chips" id="chart-chips">
      <span class="chart-empty">Click drivers in the table to pin them. Up to 5.</span>
    </div>
  </div>

  <!-- TIRE TEMPS (only visible when local player data is available) -->
  <div class="tires" id="tires">
    <div class="head">
      <h3>Your car — tires &amp; setup</h3>
      <span class="note">inner / middle / outer — temps (°C) as measured in
        the box, tread remaining (%) below</span>
      <span class="setup" id="t-setup"></span>
    </div>
    <div class="grid">
      <div class="tire-corner">
        <span class="lbl">FRONT LEFT</span>
        <div class="vals" id="t-lf"><span>—</span><span>—</span><span>—</span></div>
        <div class="tread" id="w-lf"></div>
      </div>
      <div class="tire-corner">
        <span class="lbl">FRONT RIGHT</span>
        <div class="vals" id="t-rf"><span>—</span><span>—</span><span>—</span></div>
        <div class="tread" id="w-rf"></div>
      </div>
      <div class="tire-corner">
        <span class="lbl">REAR LEFT</span>
        <div class="vals" id="t-lr"><span>—</span><span>—</span><span>—</span></div>
        <div class="tread" id="w-lr"></div>
      </div>
      <div class="tire-corner">
        <span class="lbl">REAR RIGHT</span>
        <div class="vals" id="t-rr"><span>—</span><span>—</span><span>—</span></div>
        <div class="tread" id="w-rr"></div>
      </div>
    </div>
  </div>

  <!-- MAIN: drivers + timeline -->
  <div class="main">

    <div class="panel">
      <div class="panel-header">
        <span>Drivers</span>
        <span style="font-size:10px;color:#7a7a90;">live</span>
      </div>
      <div class="drivers" id="drivers">
        <div class="drv-row head">
          <div>POS</div>
          <div>#</div>
          <div>DRIVER · CAR</div>
          <div style="text-align:right;">LAST LAP</div>
          <div style="text-align:right;">BEST</div>
          <div style="text-align:right;">GAP</div>
          <div style="text-align:right;" title="Net positions gained / lost vs the starting grid">+/−</div>
          <div style="text-align:right;">INC</div>
        </div>
        <div id="drv-rows"><div class="empty">Waiting for iRacing…</div></div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-header">
        <span>Timeline</span>
        <span style="font-size:10px;color:#7a7a90;">recent</span>
      </div>
      <div class="timeline" id="timeline">
        <div class="empty">No events yet. Start a race session and the
          timeline will populate as drivers complete laps and as
          incidents come in from the dashboard.</div>
      </div>
    </div>

  </div>

  <!-- PAST LOGS -->
  <div class="panel">
    <div class="panel-header">
      <span>Past race logs</span>
      <span id="logs-count" style="font-size:10px;color:#7a7a90;"></span>
    </div>
    <div class="past-logs" id="past-logs">loading…</div>
  </div>

</div>

<script>
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[c]));
}
function fmtClock(secs) {
  if (secs == null || secs < 0 || !isFinite(secs)) return '--:--';
  secs = Math.floor(secs);
  const h = Math.floor(secs/3600);
  const m = Math.floor((secs%3600)/60);
  const s = secs%60;
  return h ? `${h}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`
           : `${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
}
function fmtLap(t) {
  if (!t || t <= 0) return '—';
  const m = Math.floor(t/60);
  const s = t - m*60;
  return m ? `${m}:${s.toFixed(3).padStart(6,'0')}` : s.toFixed(3);
}
function fmtGap(g) {
  if (g == null || g <= 0) return '—';
  if (g < 60) return '+' + g.toFixed(g < 10 ? 3 : 2);
  const m = Math.floor(g/60); const s = g - m*60;
  return `+${m}:${s.toFixed(2).padStart(5,'0')}`;
}
function fmtBytes(b) {
  if (b < 1024) return b + ' B';
  if (b < 1024*1024) return (b/1024).toFixed(1) + ' KB';
  return (b/(1024*1024)).toFixed(1) + ' MB';
}
function shortTime(iso) {
  if (!iso) return '';
  // 2026-04-26T19:30:15 -> 19:30:15
  return iso.split('T').pop().slice(0, 8);
}

// Tire surface temperature → color class. Tuned for slick race tires:
// optimal window roughly 80–105°C for GT3-class compounds; below = cold,
// above = overheating. Adjust if your league runs different rubber.
function tireClass(temp) {
  if (temp == null) return '';
  if (temp < 70)  return 't-cool';
  if (temp > 105) return 't-hot';
  return 't-ok';
}
function renderTireCorner(id, vals) {
  const el = document.getElementById(id);
  if (!el || !vals) return;
  el.innerHTML = vals.map(v =>
    `<span class="${tireClass(v)}">${v == null ? '—' : v.toFixed(1)}°</span>`
  ).join('');
}
// Tread remaining per strip. Amber under 40 %, red under 20 % — a hint
// while sitting in the box, not a live gauge: iRacing refreshes these
// values only during a stop.
function renderTread(id, vals) {
  const el = document.getElementById(id);
  if (!el) return;
  if (!vals) { el.innerHTML = ''; return; }
  el.innerHTML = vals.map(v => {
    const cls = v == null ? '' : (v < 20 ? 'gone' : (v < 40 ? 'worn' : ''));
    return `<span class="${cls}">${v == null ? '—' : v.toFixed(0) + '%'}</span>`;
  }).join('');
}

// --- Chart control: pin/unpin drivers, switch chart type ---
// Cache the most recent /status payload so we can map car_idx -> name
// without doing a separate driver lookup when rendering chips.
let _lastDrivers = [];
function renderChartChips(d, selected, colors) {
  _lastDrivers = d.drivers || [];
  const el = document.getElementById('chart-chips');
  if (!selected.size) {
    el.innerHTML = '<span class="chart-empty">' +
      'Click drivers in the table to pin them to the chart. Up to 5.' +
      '</span>';
    return;
  }
  // Preserve the operator's selection ORDER (taken from chart_selected,
  // not the table sort) so the chips line up consistently.
  const order = (d.chart_selected || []).map(Number);
  const byIdx = new Map(_lastDrivers.map(r => [r.car_idx, r]));
  let html = '';
  for (const idx of order) {
    const r = byIdx.get(idx);
    if (!r) continue;
    const c = colors[String(idx)] || '#ff6b35';
    html += `
      <span class="chart-chip">
        <span class="swatch" style="background:${c}"></span>
        <span class="num">#${esc(r.car_number || '?')}</span>
        <span class="name">${esc(r.name || 'Unknown')}</span>
        <button class="x" title="remove from chart"
                onclick="event.stopPropagation();toggleChartDriver(${idx})">×</button>
      </span>`;
  }
  el.innerHTML = html;
}

function syncChartTypeButtons(type) {
  document.querySelectorAll('#chart-type-seg button').forEach(btn => {
    if (btn.dataset.type === type) btn.classList.add('active');
    else btn.classList.remove('active');
  });
}

// Wire the chart-type segmented control once at startup.
document.querySelectorAll('#chart-type-seg button').forEach(btn => {
  btn.addEventListener('click', () => {
    setChartSelection(null, btn.dataset.type);
  });
});

async function toggleChartDriver(carIdx) {
  // Pull current selection from the cached status, toggle, push back.
  const r = await fetch('/status');
  const s = await r.json();
  const sel = (s.chart_selected || []).map(Number);
  const i = sel.indexOf(Number(carIdx));
  if (i >= 0) sel.splice(i, 1);
  else        sel.push(Number(carIdx));
  setChartSelection(sel, null);
}
async function setChartSelection(drivers, chartType) {
  const body = {};
  if (drivers !== null) body.drivers = drivers;
  if (chartType !== null) body.type = chartType;
  await fetch('/chart/select', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  refresh();   // pull new state straight away
}
async function chartTop3() {
  await fetch('/chart/top3', {method: 'POST'});
  refresh();
}
async function chartClear() {
  await setChartSelection([], null);
}
const TRACK_WETNESS = {
  1: ['Dry',                'dry'],
  2: ['Mostly dry',         'dry'],
  3: ['Very lightly wet',   'wet'],
  4: ['Lightly wet',        'wet'],
  5: ['Moderately wet',     'wet'],
  6: ['Very wet',           'wet'],
  7: ['Extremely wet',      'wet'],
};

function render(d) {
  // Header pill + download
  const pill = document.getElementById('rec-pill');
  const dl   = document.getElementById('dl-btn');
  if (d.logging) {
    pill.className = 'pill rec'; pill.textContent = 'RECORDING';
    dl.classList.remove('disabled');
  } else {
    pill.className = 'pill idle'; pill.textContent = 'idle';
    dl.classList.add('disabled');
  }

  // Race info bar
  document.getElementById('track').textContent =
    (d.track || '—') + (d.track_config ? ' · ' + d.track_config : '');
  const stype = (d.session_type || '').toLowerCase();
  const stEl  = document.getElementById('session');
  let stLabel = d.session_type || '—';
  if (d.session_name) stLabel = d.session_name;
  let stClass = '';
  if (stype.includes('race')) stClass = 'stype race';
  else if (stype.includes('qual')) stClass = 'stype qual';
  else if (stype.includes('practice')) stClass = 'stype prac';
  stEl.className = 'value ' + stClass;
  stEl.textContent = stLabel;

  // Time
  let timeText = fmtClock(d.elapsed);
  if (d.remaining > 0) {
    timeText += ' / ' + fmtClock(d.remaining) + ' left';
  } else if (d.laps_remaining != null) {
    timeText += ' (' + d.laps_remaining + ' laps left)';
  }
  document.getElementById('time').textContent = timeText;

  // Weather
  const w = d.weather || {};
  const tw = TRACK_WETNESS[w.wetness];
  const wLabel = tw ? tw[0] : 'Dry';
  const wCls   = tw ? tw[1] : 'dry';
  document.getElementById('weather').innerHTML =
    `<span class="weather-pill ${wCls}">${esc(wLabel)}</span>`;
  document.getElementById('temp').textContent =
    w.track_temp_c != null ? `${(+w.track_temp_c).toFixed(1)}°C` : '—';

  // Counts
  const c = d.counts || {};
  document.getElementById('cnt-on').textContent  = c.on_track ?? 0;
  document.getElementById('cnt-pit').textContent = c.in_pits ?? 0;
  document.getElementById('cnt-out').textContent = c.out ?? 0;
  document.getElementById('cnt-laps').textContent = d.laps_logged ?? 0;
  document.getElementById('cnt-inc').textContent  = d.incidents_logged ?? 0;

  // Tire temps — only visible when iRacing broadcasts them (= local
  // player is in-car). Pure spectators see no panel at all.
  const tirePanel = document.getElementById('tires');
  const temps = d.tire_temps || {};
  const wear  = d.tire_wear  || {};
  if (temps.lf || wear.lf) {
    tirePanel.classList.add('visible');
    ['lf', 'rf', 'lr', 'rr'].forEach(c => {
      renderTireCorner('t-' + c, temps[c]);
      renderTread('w-' + c, wear[c]);
    });
    // Setup line: the file name alone lies once a click has been turned
    // in the garage, so say when it has been.
    const su = document.getElementById('t-setup');
    if (d.setup && d.setup.name) {
      su.innerHTML = 'Setup: <b>' + esc(d.setup.name) + '</b>'
        + (d.setup.modified ? ' <span class="edited">(edited in garage)</span>' : '');
    } else {
      su.innerHTML = '';
    }
  } else {
    tirePanel.classList.remove('visible');
  }

  // Drivers table
  const rowsEl = document.getElementById('drv-rows');
  const drivers = d.drivers || [];
  if (!drivers.length) {
    rowsEl.innerHTML = '<div class="empty">No drivers in session.</div>';
  } else {
    const chartSelected = new Set((d.chart_selected || []).map(Number));
    const chartColors = d.chart_colors || {};

    let html = '';
    for (const r of drivers) {
      const posCls = r.position === 1 ? 'p1' :
                     r.position === 2 ? 'p2' :
                     r.position === 3 ? 'p3' : '';
      let rowCls = !r.in_world ? 'out' : (r.on_pit ? 'pit-row' : '');
      rowCls += ' clickable';
      const isCharted = chartSelected.has(r.car_idx);
      let chartedStyle = '';
      if (isCharted) {
        rowCls += ' charted';
        const c = chartColors[String(r.car_idx)] || '#ff6b35';
        chartedStyle = `style="--chart-color:${c};"`;
      }
      const incCls = r.incidents > 0 ? '' : 'zero';
      const pitFlag = r.on_pit ? '<span class="pit-flag">PIT</span>' : '';
      const outFlag = !r.in_world ? '<span class="out-flag">DNF/garage</span>' : '';

      // Driver sub-line — class (multi-class only) + car + team + pit
      // stop count. Keeps the table compact while exposing the new fields.
      const subParts = [];
      if (r.car_class) subParts.push(`<span class="class">${esc(r.car_class)}</span>`);
      if (r.car) subParts.push(esc(r.car));
      if (r.team && r.team !== r.name) subParts.push(esc(r.team));
      if (r.pit_stops > 0) subParts.push(`🔧×${r.pit_stops}`);
      const subLine = subParts.length
        ? `<span class="sub">${subParts.join(' · ')}</span>` : '';

      // +/- column: NET places gained or lost versus the STARTING GRID.
      // Not a running tally — a driver who drops a place at turn 1 and
      // repasses is back on "=", and stays on "=" however often that
      // place changes hands again. Blank when we have no grid slot for
      // this car (late joiner, or the logger attached mid-race).
      // The cumulative pass counts are still there, in the tooltip.
      const pd = r.pos_delta;
      const ot = r.overtakes || 0;
      const ag = r.overtaken || 0;
      const otTitle = r.grid_pos
        ? `started P${r.grid_pos} · ${ot} gained / ${ag} lost during the race`
        : `${ot} gained / ${ag} lost during the race`;
      let otCell;
      if (pd == null) {
        otCell = `<span class="zero" title="${otTitle}">—</span>`;
      } else if (pd === 0) {
        otCell = `<span class="zero" title="${otTitle}">=</span>`;
      } else if (pd > 0) {
        otCell = `<span class="up" title="${otTitle}">+${pd}</span>`;
      } else {
        otCell = `<span class="down" title="${otTitle}">−${Math.abs(pd)}</span>`;
      }

      html += `
        <div class="drv-row ${rowCls}" ${chartedStyle}
             data-car-idx="${r.car_idx}"
             onclick="toggleChartDriver(${r.car_idx})">
          <div class="drv-pos ${posCls}">${r.position || '—'}</div>
          <div><span class="drv-num">#${esc(r.car_number || '—')}</span></div>
          <div class="drv-name">${esc(r.name || 'Unknown')}${pitFlag}${outFlag}${subLine}</div>
          <div class="drv-time">${fmtLap(r.last_lap)}</div>
          <div class="drv-best">${fmtLap(r.best_lap)}</div>
          <div class="drv-gap">${fmtGap(r.gap_to_leader)}</div>
          <div class="drv-ot">${otCell}</div>
          <div class="drv-inc"><span class="num ${incCls}">${r.incidents}</span></div>
        </div>`;
    }
    rowsEl.innerHTML = html;

    // Render the chart-control panel chips and reflect the current chart type
    renderChartChips(d, chartSelected, chartColors);
    syncChartTypeButtons(d.chart_type);
  }

  // Timeline (recent_events come newest-first from the server)
  const tl = document.getElementById('timeline');
  const events = d.recent_events || [];
  if (!events.length) {
    tl.innerHTML = '<div class="empty">No events yet. Start a race ' +
      'session and lap completions + incidents will appear here.</div>';
  } else {
    let html = '';
    for (const ev of events) {
      const t = shortTime(ev.t_wall);
      if (ev.type === 'lap') {
        const num = ev.car_number || '?';
        const name = ev.driver || 'Unknown';
        const lapNum = ev.lap || '?';
        const lapTime = fmtLap(ev.lap_time);
        const pos = ev.position ? `<span class="pos">P${ev.position}</span>` : '';
        html += `
          <div class="ev ev-lap">
            <span class="when">${t}</span>
            ${pos}
            <span class="who">#${esc(num)} ${esc(name)}</span>
            — lap ${lapNum} <span class="lap-time">${lapTime}</span>
          </div>`;
      } else if (ev.type === 'incident') {
        const num = ev.car_number || '?';
        const name = ev.driver || 'Unknown';
        const desc = ev.details || ev.incident_type || '';
        html += `
          <div class="ev ev-incident">
            <span class="when">${t}</span>
            <span class="icon">⚠</span>
            <span class="who">#${esc(num)} ${esc(name)}</span>
            <div class="desc">${esc(ev.incident_type || '')}${desc ? ' — ' + esc(desc) : ''}</div>
          </div>`;
      } else if (ev.type === 'pit') {
        html += `
          <div class="ev ev-pit">
            <span class="when">${t}</span>
            <span class="icon">🔧</span>
            <span class="who">#${esc(ev.car_number || '?')} ${esc(ev.driver || '')}</span>
            — pit stop #${ev.stop_count || '?'} (lap ${ev.entry_lap || '?'}, ${ev.duration ? ev.duration.toFixed(1) : '?'}s)
          </div>`;
      } else if (ev.type === 'flag') {
        html += `
          <div class="ev ev-flag">
            <span class="when">${t}</span>
            <span class="icon">🚩</span>
            <span class="what">${esc(ev.flag || '?')}</span>
          </div>`;
      } else if (ev.type === 'penalty') {
        html += `
          <div class="ev ev-penalty">
            <span class="when">${t}</span>
            <span class="icon">⚑</span>
            <span class="who">#${esc(ev.car_number || '?')} ${esc(ev.driver || '')}</span>
            <span class="what" style="margin-left:6px;">${esc(ev.penalty_type || '?')}</span>
          </div>`;
      } else if (ev.type === 'slow_lap') {
        html += `
          <div class="ev ev-slow_lap">
            <span class="when">${t}</span>
            <span class="icon">🐢</span>
            <span class="who">#${esc(ev.car_number || '?')} ${esc(ev.driver || '')}</span>
            — lap ${ev.lap || '?'} ${fmtLap(ev.lap_time)} (+${ev.delta ? ev.delta.toFixed(2) : '?'}s vs avg)
          </div>`;
      }
    }
    tl.innerHTML = html;
  }
}

async function refresh() {
  try {
    const r = await fetch('/status'); const s = await r.json();
    render(s);
  } catch (e) { /* keep last view */ }
  setTimeout(refresh, 1000);
}

async function refreshLogs() {
  try {
    const r = await fetch('/logs'); const d = await r.json();
    const ll = document.getElementById('past-logs');
    document.getElementById('logs-count').textContent =
      d.logs && d.logs.length ? `${d.logs.length} file${d.logs.length === 1 ? '' : 's'}` : '';
    if (!d.logs || !d.logs.length) {
      ll.textContent = 'No race logs yet.';
    } else {
      ll.innerHTML = d.logs.map(l =>
        `<div class="past-row"><a href="/log/${esc(l.name)}">${esc(l.name)}</a>` +
        ` <span class="meta">${fmtBytes(l.size)} · ${esc(l.modified)}</span></div>`
      ).join('');
    }
  } catch (e) {}
  setTimeout(refreshLogs, 5000);
}

refresh();
refreshLogs();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTML — chart browser source (for OBS)
# ---------------------------------------------------------------------------
# Designed for a 600×360 browser source. Transparent background by
# default so it composites over the stream layout. Polls /chart/state
# every second and re-renders the SVG line chart from scratch each tick.
CHART_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>iRacing Live Chart</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { width: 600px; height: 360px; overflow: hidden;
                background: transparent; }
  body {
    font-family: 'Segoe UI', system-ui, sans-serif;
    color: #e8e8ea;
  }
  .chart-card {
    width: 600px; height: 360px;
    background: rgba(20, 20, 28, 0.92);
    border: 1px solid #26262f;
    border-radius: 10px;
    padding: 10px 14px;
    display: flex; flex-direction: column;
  }
  .chart-head {
    display: flex; justify-content: space-between; align-items: baseline;
    margin-bottom: 4px;
  }
  .chart-title {
    font-size: 12px; text-transform: uppercase; letter-spacing: 1.5px;
    font-weight: 800; color: #ff6b35;
  }
  .chart-meta {
    font-size: 10px; color: #7a7a90;
  }
  .legend {
    display: flex; gap: 12px; flex-wrap: wrap;
    margin-top: 6px;
    font-size: 11px;
  }
  .legend-item { display: flex; align-items: center; gap: 4px; }
  .legend-swatch {
    width: 14px; height: 3px; border-radius: 2px;
  }
  .legend-name { color: #c8c8d8; font-weight: 600; }
  .legend-num  { color: #7a7a90; font-weight: 500; margin-left: 2px; }
  svg.chart {
    flex: 1;
    width: 100%; min-height: 0;
  }
  .empty {
    flex: 1;
    display: flex; align-items: center; justify-content: center;
    color: #7a7a90;
    font-size: 12px;
    text-align: center; padding: 20px;
  }

  /* Stream-mode toggle button (debug-only, hidden in OBS) */
  .stream-toggle {
    position: fixed; top: 4px; right: 4px;
    background: rgba(20, 20, 28, 0.9);
    border: 1px solid #333; color: #999;
    padding: 3px 8px; font-size: 10px; border-radius: 3px;
    cursor: pointer; opacity: 0.5;
  }
  .stream-toggle:hover { opacity: 1; }
  body.solid-bg { background: #0a0a0f; }
  body.solid-bg .chart-card { background: #14141c; }
</style>
</head>
<body>

<button class="stream-toggle" onclick="document.body.classList.toggle('solid-bg')">BG</button>

<div class="chart-card" id="card">
  <div class="chart-head">
    <span class="chart-title" id="chart-title">—</span>
    <span class="chart-meta"  id="chart-meta">—</span>
  </div>
  <div id="chart-area" style="flex:1; display:flex; flex-direction:column; min-height:0;">
    <div class="empty" id="empty-msg">Waiting for selection…</div>
  </div>
</div>

<script>
const SVG_NS = "http://www.w3.org/2000/svg";

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[c]));
}
function fmtLap(t) {
  if (!t || t <= 0) return '—';
  const m = Math.floor(t/60);
  const s = t - m*60;
  return m ? `${m}:${s.toFixed(2).padStart(5,'0')}` : s.toFixed(2);
}

function drawChart(state) {
  const area = document.getElementById('chart-area');
  area.innerHTML = '';

  const sel = state.selected || [];
  if (!sel.length) {
    area.innerHTML = '<div class="empty">No drivers selected. Pin some in the operator panel at /</div>';
    return;
  }

  // Filter to selections that have at least one lap recorded.
  const hasLaps = sel.filter(d => (d.laps || []).length > 0);
  if (!hasLaps.length) {
    area.innerHTML = '<div class="empty">Selected drivers haven\\'t completed any laps yet.</div>';
    return;
  }

  // Compute axis ranges
  let lapMin = Infinity, lapMax = -Infinity;
  let valMin = Infinity, valMax = -Infinity;
  const isPos = state.chart_type === 'position';
  const isGap = state.chart_type === 'gap';
  // For both position and gap, higher value = lower on chart (P1 / 0s
  // gap at the top, trailing positions / bigger gaps below).
  const inverted = isPos || isGap;
  function valueOf(l) {
    if (isPos) return l.position;
    if (isGap) return (l.gap_to_leader == null ? 0 : l.gap_to_leader);
    return l.lap_time;
  }
  for (const d of hasLaps) {
    for (const l of d.laps) {
      if (l.lap < lapMin) lapMin = l.lap;
      if (l.lap > lapMax) lapMax = l.lap;
      const v = valueOf(l);
      if (v == null) continue;
      if (!isGap && v <= 0) continue;   // 0 is valid for gap (= leader)
      if (v < valMin) valMin = v;
      if (v > valMax) valMax = v;
    }
  }
  if (!isFinite(lapMin) || !isFinite(valMin)) {
    area.innerHTML = '<div class="empty">No usable data points yet.</div>';
    return;
  }
  // Pad ranges a touch so points don't sit on the axis lines
  if (lapMax === lapMin) lapMax = lapMin + 1;
  let padTop, padBot;
  if (isPos) {
    valMin = Math.max(1, Math.floor(valMin));
    valMax = Math.ceil(valMax);
    padTop = padBot = 0.5;
  } else if (isGap) {
    valMin = 0;                          // anchor at the leader (0s)
    const range = valMax || 1;
    padTop = range * 0.08;
    padBot = 0;                          // no padding below 0
  } else {
    const range = valMax - valMin || 1;
    padTop = padBot = range * 0.08;
  }

  // SVG layout
  const W = 572, H = 250;
  const M = { l: 50, r: 12, t: 8, b: 28 };
  const innerW = W - M.l - M.r;
  const innerH = H - M.t - M.b;

  // Y scale: position is INVERTED (P1 at top)
  function xPx(lap) {
    return M.l + ((lap - lapMin) / (lapMax - lapMin)) * innerW;
  }
  function yPx(val) {
    const v0 = valMin - padBot;
    const v1 = valMax + padTop;
    const t = (val - v0) / (v1 - v0);
    if (inverted) {
      return M.t + t * innerH;          // higher value = lower on chart
    }
    return M.t + (1 - t) * innerH;      // higher value = higher on chart
  }

  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "chart");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("preserveAspectRatio", "none");

  // --- Y axis grid + labels ---
  const yTicks = isPos
    ? makeIntegerTicks(valMin, valMax, 6)
    : makeNiceTicks(valMin - padBot, valMax + padTop, 5);
  for (const tickVal of yTicks) {
    const y = yPx(tickVal);
    const line = document.createElementNS(SVG_NS, "line");
    line.setAttribute("x1", M.l);
    line.setAttribute("x2", W - M.r);
    line.setAttribute("y1", y);
    line.setAttribute("y2", y);
    line.setAttribute("stroke", "#26262f");
    line.setAttribute("stroke-width", "1");
    line.setAttribute("stroke-dasharray", "2 3");
    svg.appendChild(line);

    const label = document.createElementNS(SVG_NS, "text");
    label.setAttribute("x", M.l - 6);
    label.setAttribute("y", y + 3);
    label.setAttribute("fill", "#7a7a90");
    label.setAttribute("font-size", "9");
    label.setAttribute("text-anchor", "end");
    label.textContent =
      isPos ? `P${tickVal}` :
      isGap ? (tickVal === 0 ? 'LEAD' : `+${tickVal.toFixed(1)}s`) :
      fmtLap(tickVal);
    svg.appendChild(label);
  }

  // --- X axis labels ---
  const xTicks = makeIntegerTicks(lapMin, lapMax, 6);
  for (const tick of xTicks) {
    const x = xPx(tick);
    const label = document.createElementNS(SVG_NS, "text");
    label.setAttribute("x", x);
    label.setAttribute("y", H - 10);
    label.setAttribute("fill", "#7a7a90");
    label.setAttribute("font-size", "9");
    label.setAttribute("text-anchor", "middle");
    label.textContent = `L${tick}`;
    svg.appendChild(label);
  }
  // Axis labels
  const xAxisLbl = document.createElementNS(SVG_NS, "text");
  xAxisLbl.setAttribute("x", M.l + innerW/2);
  xAxisLbl.setAttribute("y", H - 1);
  xAxisLbl.setAttribute("fill", "#5a5a6a");
  xAxisLbl.setAttribute("font-size", "9");
  xAxisLbl.setAttribute("text-anchor", "middle");
  xAxisLbl.textContent = "LAP";
  svg.appendChild(xAxisLbl);

  // --- Lines per driver ---
  for (const d of hasLaps) {
    const pts = [];
    let bestT = Infinity, bestLap = -1;
    for (const l of d.laps) {
      const v = valueOf(l);
      if (v == null) continue;
      if (!isGap && v <= 0) continue;
      pts.push([l.lap, v, l]);
      if (!isPos && !isGap && l.lap_time && l.lap_time < bestT) {
        bestT = l.lap_time; bestLap = l.lap;
      }
    }
    if (!pts.length) continue;

    // Path
    let pathD = '';
    if (isPos) {
      // Step-after for position so the chart looks like a staircase
      // (positions change at the moment the driver crosses S/F).
      for (let i = 0; i < pts.length; i++) {
        const [lp, vl] = pts[i];
        const x = xPx(lp), y = yPx(vl);
        if (i === 0) pathD += `M ${x} ${y}`;
        else {
          const [, vlPrev] = pts[i-1];
          pathD += ` H ${x} V ${yPx(vl)}`;
        }
      }
    } else {
      for (let i = 0; i < pts.length; i++) {
        const [lp, vl] = pts[i];
        const x = xPx(lp), y = yPx(vl);
        pathD += (i === 0 ? `M ${x} ${y}` : ` L ${x} ${y}`);
      }
    }
    const line = document.createElementNS(SVG_NS, "path");
    line.setAttribute("d", pathD);
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", d.color);
    line.setAttribute("stroke-width", "2");
    line.setAttribute("stroke-linejoin", "round");
    line.setAttribute("stroke-linecap", "round");
    svg.appendChild(line);

    // Points
    for (const [lp, vl, lapEv] of pts) {
      const x = xPx(lp), y = yPx(vl);
      const isPit = !!lapEv.on_pit;
      const isBest = !isPos && lp === bestLap;
      const r = isBest ? 4 : 3;
      const dot = document.createElementNS(SVG_NS, "circle");
      dot.setAttribute("cx", x);
      dot.setAttribute("cy", y);
      dot.setAttribute("r", r);
      dot.setAttribute("fill", isBest ? "#ffd166" : d.color);
      dot.setAttribute("stroke", "#0a0a0f");
      dot.setAttribute("stroke-width", "1");
      svg.appendChild(dot);
      if (isPit) {
        // Small wrench-ish dot on top to mark a pit lap
        const pitDot = document.createElementNS(SVG_NS, "circle");
        pitDot.setAttribute("cx", x);
        pitDot.setAttribute("cy", y - 8);
        pitDot.setAttribute("r", 2);
        pitDot.setAttribute("fill", "#ffd166");
        svg.appendChild(pitDot);
      }
    }
  }

  area.appendChild(svg);

  // Legend
  const legend = document.createElement('div');
  legend.className = 'legend';
  for (const d of hasLaps) {
    const item = document.createElement('span');
    item.className = 'legend-item';
    item.innerHTML =
      `<span class="legend-swatch" style="background:${d.color}"></span>` +
      `<span class="legend-name">${esc(d.name)}</span>` +
      `<span class="legend-num">#${esc(d.car_number)}</span>`;
    legend.appendChild(item);
  }
  area.appendChild(legend);
}

// "Nice" axis ticks for floating-point values (lap times).
function makeNiceTicks(lo, hi, n) {
  const range = hi - lo;
  if (range <= 0) return [lo];
  const rough = range / (n - 1);
  const mag = Math.pow(10, Math.floor(Math.log10(rough)));
  const norm = rough / mag;
  let step;
  if (norm < 1.5) step = mag;
  else if (norm < 3) step = 2 * mag;
  else if (norm < 7) step = 5 * mag;
  else step = 10 * mag;
  const start = Math.ceil(lo / step) * step;
  const out = [];
  for (let v = start; v <= hi + step * 0.001; v += step) out.push(v);
  return out;
}
function makeIntegerTicks(lo, hi, n) {
  const range = Math.max(1, Math.ceil(hi) - Math.floor(lo));
  const step = Math.max(1, Math.ceil(range / (n - 1)));
  const out = [];
  for (let v = Math.floor(lo); v <= Math.ceil(hi); v += step) out.push(v);
  if (out[out.length - 1] !== Math.ceil(hi)) out.push(Math.ceil(hi));
  return out;
}

async function refresh() {
  try {
    const r = await fetch('/chart/state');
    const s = await r.json();
    document.getElementById('chart-title').textContent =
      s.chart_type === 'position' ? 'POSITION' :
      s.chart_type === 'gap'      ? 'GAP TO LEADER' :
                                     'LAP TIMES';
    document.getElementById('chart-meta').textContent =
      [s.track, s.session_name].filter(x => x).join(' · ');
    drawChart(s);
  } catch (e) { /* keep last view */ }
  setTimeout(refresh, 1000);
}
refresh();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTML — public share: chart with built-in driver picker
# ---------------------------------------------------------------------------
# Stateless. Driver selection lives in URL params (?drivers=11,23&type=gap).
# Each remote viewer's selection is independent — no server-side state for
# remote viewers. Mobile-friendly responsive layout.
SHARE_CHART_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Live Race Chart</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: 'Segoe UI', system-ui, sans-serif;
    background: #0a0a0f; color: #e8e8ea;
    padding: 14px;
    font-variant-numeric: tabular-nums;
  }
  .wrap { max-width: 900px; margin: 0 auto; display: grid; gap: 12px; }
  .card {
    background: #14141c; border: 1px solid #26262f;
    border-radius: 10px; padding: 12px 14px;
  }
  h1 {
    font-size: 16px; color: #ff6b35; letter-spacing: 1px;
    font-weight: 800;
  }
  .meta {
    font-size: 11px; color: #7a7a90; margin-top: 4px;
  }

  .controls {
    display: flex; gap: 10px; align-items: center; flex-wrap: wrap;
    margin-top: 10px;
  }
  .seg {
    display: inline-flex; background: #1b1b26;
    border: 1px solid #2e2e3d; border-radius: 6px; overflow: hidden;
  }
  .seg button {
    background: transparent; border: none;
    color: #c8c8d8; font-size: 11px; font-weight: 700;
    padding: 6px 12px; cursor: pointer; letter-spacing: 0.5px;
  }
  .seg button.active { background: #ff6b35; color: #0a0a0f; }
  button.act {
    background: #2a2a38; border: 1px solid #3a3a4a;
    color: #c8c8d8; font-size: 11px; font-weight: 700;
    padding: 6px 12px; border-radius: 6px; cursor: pointer;
  }
  button.act:hover { background: #3a3a4a; color: #fff; }

  /* Driver picker */
  .pick-head {
    font-size: 10px; text-transform: uppercase; letter-spacing: 1.5px;
    color: #7a7a90; font-weight: 800; margin-bottom: 8px;
  }
  .pick {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
    gap: 6px;
    max-height: 200px; overflow-y: auto;
    padding-right: 4px;
  }
  .pick label {
    display: flex; align-items: center; gap: 8px;
    padding: 6px 8px; border-radius: 4px;
    background: #1b1b26; cursor: pointer;
    font-size: 12px;
  }
  .pick label:hover { background: #232331; }
  .pick label.checked {
    background: rgba(255, 107, 53, 0.10);
    box-shadow: inset 4px 0 0 var(--c, #ff6b35);
  }
  .pick input { accent-color: #ff6b35; }
  .pick .num {
    background: #fff; color: #0a0a0f;
    padding: 1px 5px; border-radius: 3px;
    font-size: 10px; font-weight: 800;
    min-width: 30px; text-align: center;
  }
  .pick .name {
    flex: 1; color: #fff; font-weight: 600;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .pick .swatch {
    width: 8px; height: 8px; border-radius: 50%;
  }

  /* Chart card */
  .chart-card {
    background: #14141c; border: 1px solid #26262f;
    border-radius: 10px; padding: 12px 14px;
  }
  .chart-head {
    display: flex; justify-content: space-between; align-items: baseline;
    margin-bottom: 6px;
  }
  .chart-title {
    font-size: 12px; text-transform: uppercase; letter-spacing: 1.5px;
    font-weight: 800; color: #ff6b35;
  }
  .live-pill {
    background: #16341f; color: #4ade80;
    border: 1px solid #1d5c30;
    padding: 2px 8px; border-radius: 10px;
    font-size: 10px; font-weight: 800; letter-spacing: 1px;
  }
  .live-pill.idle { background: #1f1f2b; color: #7a7a90; border-color: #2e2e3d; }

  svg.chart {
    width: 100%; height: 360px;
  }
  .legend {
    display: flex; gap: 12px; flex-wrap: wrap;
    margin-top: 6px;
    font-size: 11px;
  }
  .legend-item { display: flex; align-items: center; gap: 4px; }
  .legend-swatch { width: 14px; height: 3px; border-radius: 2px; }
  .legend-name { color: #c8c8d8; font-weight: 600; }
  .legend-num  { color: #7a7a90; font-weight: 500; margin-left: 2px; }
  .empty {
    text-align: center; padding: 60px 20px; color: #7a7a90;
    font-size: 12px;
  }

  .footer {
    text-align: center; font-size: 10px; color: #4a4a5a;
    margin-top: 4px;
  }
</style>
</head>
<body>

<div class="wrap">

  <!-- Header -->
  <div class="card">
    <h1 id="header-title">Live Race Chart</h1>
    <div class="meta" id="header-meta">connecting…</div>
    <div class="controls">
      <div class="seg" id="type-seg">
        <button data-type="laptime" class="active">Lap times</button>
        <button data-type="position">Position</button>
        <button data-type="gap">Gap to leader</button>
      </div>
      <button class="act" onclick="clearAll()">Clear</button>
    </div>
  </div>

  <!-- Driver picker -->
  <div class="card">
    <div class="pick-head" id="pick-head">Pick drivers (up to 5)</div>
    <div class="pick" id="picker">loading drivers…</div>
  </div>

  <!-- Chart -->
  <div class="chart-card">
    <div class="chart-head">
      <span class="chart-title" id="chart-title">LAP TIMES</span>
      <span class="live-pill idle" id="live-pill">idle</span>
    </div>
    <div id="chart-area">
      <div class="empty">Select one or more drivers above to populate the chart.</div>
    </div>
  </div>

  <div class="footer">
    Live data via iRacing Race Logger · selection saved in URL — share this page to share your view.
  </div>
</div>

<script>
const SVG_NS = "http://www.w3.org/2000/svg";
const MAX_PICKED = 5;

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[c]));
}
function fmtLap(t) {
  if (!t || t <= 0) return '—';
  const m = Math.floor(t/60);
  const s = t - m*60;
  return m ? `${m}:${s.toFixed(2).padStart(5,'0')}` : s.toFixed(2);
}

// --- URL state management -------------------------------------------------
function readState() {
  const url = new URL(location.href);
  const drivers = (url.searchParams.get('drivers') || '')
    .split(',').map(s => s.trim()).filter(Boolean);
  const type = (url.searchParams.get('type') || 'laptime').toLowerCase();
  const validType = ['laptime','position','gap'].includes(type) ? type : 'laptime';
  return { drivers, type: validType };
}
function writeState(drivers, type) {
  const url = new URL(location.href);
  if (drivers.length) url.searchParams.set('drivers', drivers.join(','));
  else url.searchParams.delete('drivers');
  url.searchParams.set('type', type);
  history.replaceState(null, '', url.toString());
}

// --- Picker rendering -----------------------------------------------------
function renderPicker(allDrivers, picked) {
  const el = document.getElementById('picker');
  if (!allDrivers.length) {
    el.innerHTML = '<div style="grid-column:1/-1;color:#7a7a90;text-align:center;">' +
      'No drivers in session. Wait for the race to load.</div>';
    return;
  }
  // Sort by car number
  const sorted = [...allDrivers].sort((a, b) => {
    const an = String(a.car_number);
    const bn = String(b.car_number);
    const ai = parseInt(an, 10);
    const bi = parseInt(bn, 10);
    if (!isNaN(ai) && !isNaN(bi)) return ai - bi;
    return an.localeCompare(bn);
  });
  let html = '';
  for (const d of sorted) {
    const checked = picked.has(String(d.car_number));
    html += `
      <label class="${checked ? 'checked' : ''}" style="--c:${d.color};">
        <input type="checkbox" data-num="${esc(d.car_number)}" ${checked ? 'checked' : ''}>
        <span class="swatch" style="background:${d.color}"></span>
        <span class="num">#${esc(d.car_number)}</span>
        <span class="name">${esc(d.name)}</span>
      </label>`;
  }
  el.innerHTML = html;
  el.querySelectorAll('input').forEach(inp => {
    inp.addEventListener('change', e => {
      const num = inp.dataset.num;
      const state = readState();
      const set = new Set(state.drivers);
      if (inp.checked) {
        set.add(num);
        if (set.size > MAX_PICKED) {
          // Drop the oldest selection (first in URL order)
          const arr = state.drivers.filter(x => x !== num);
          arr.push(num);
          while (arr.length > MAX_PICKED) arr.shift();
          writeState(arr, state.type);
        } else {
          state.drivers.push(num);
          writeState(state.drivers, state.type);
        }
      } else {
        const arr = state.drivers.filter(x => x !== num);
        writeState(arr, state.type);
      }
      refresh();
    });
  });
}

// --- Type segmented control -----------------------------------------------
document.querySelectorAll('#type-seg button').forEach(btn => {
  btn.addEventListener('click', () => {
    const state = readState();
    writeState(state.drivers, btn.dataset.type);
    refresh();
  });
});
function syncTypeButtons(type) {
  document.querySelectorAll('#type-seg button').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.type === type);
  });
}
function clearAll() {
  const state = readState();
  writeState([], state.type);
  refresh();
}

// --- Chart drawing (same approach as /chart/render) -----------------------
function drawChart(state) {
  const area = document.getElementById('chart-area');
  area.innerHTML = '';

  const sel = state.selected || [];
  if (!sel.length) {
    area.innerHTML = '<div class="empty">Select one or more drivers above to populate the chart.</div>';
    return;
  }
  const hasLaps = sel.filter(d => (d.laps || []).length > 0);
  if (!hasLaps.length) {
    area.innerHTML = '<div class="empty">Selected drivers haven\\'t completed any laps yet.</div>';
    return;
  }

  const isPos = state.chart_type === 'position';
  const isGap = state.chart_type === 'gap';
  const inverted = isPos || isGap;
  function valueOf(l) {
    if (isPos) return l.position;
    if (isGap) return (l.gap_to_leader == null ? 0 : l.gap_to_leader);
    return l.lap_time;
  }

  let lapMin = Infinity, lapMax = -Infinity;
  let valMin = Infinity, valMax = -Infinity;
  for (const d of hasLaps) {
    for (const l of d.laps) {
      if (l.lap < lapMin) lapMin = l.lap;
      if (l.lap > lapMax) lapMax = l.lap;
      const v = valueOf(l);
      if (v == null) continue;
      if (!isGap && v <= 0) continue;
      if (v < valMin) valMin = v;
      if (v > valMax) valMax = v;
    }
  }
  if (!isFinite(lapMin) || !isFinite(valMin)) {
    area.innerHTML = '<div class="empty">No usable data points yet.</div>';
    return;
  }
  if (lapMax === lapMin) lapMax = lapMin + 1;
  let padTop, padBot;
  if (isPos) {
    valMin = Math.max(1, Math.floor(valMin));
    valMax = Math.ceil(valMax);
    padTop = padBot = 0.5;
  } else if (isGap) {
    valMin = 0;
    const range = valMax || 1;
    padTop = range * 0.08;
    padBot = 0;
  } else {
    const range = valMax - valMin || 1;
    padTop = padBot = range * 0.08;
  }

  const W = 880, H = 360;
  const M = { l: 56, r: 16, t: 10, b: 32 };
  const innerW = W - M.l - M.r;
  const innerH = H - M.t - M.b;
  function xPx(lap) { return M.l + ((lap - lapMin) / (lapMax - lapMin)) * innerW; }
  function yPx(val) {
    const v0 = valMin - padBot, v1 = valMax + padTop;
    const t = (val - v0) / (v1 - v0);
    if (inverted) return M.t + t * innerH;
    return M.t + (1 - t) * innerH;
  }

  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "chart");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");

  // Y-axis
  const yTicks = isPos
    ? makeIntegerTicks(valMin, valMax, 6)
    : makeNiceTicks(valMin - padBot, valMax + padTop, 5);
  for (const t of yTicks) {
    const y = yPx(t);
    const line = document.createElementNS(SVG_NS, "line");
    line.setAttribute("x1", M.l); line.setAttribute("x2", W - M.r);
    line.setAttribute("y1", y); line.setAttribute("y2", y);
    line.setAttribute("stroke", "#26262f"); line.setAttribute("stroke-dasharray", "2 3");
    svg.appendChild(line);
    const lbl = document.createElementNS(SVG_NS, "text");
    lbl.setAttribute("x", M.l - 8); lbl.setAttribute("y", y + 4);
    lbl.setAttribute("fill", "#7a7a90"); lbl.setAttribute("font-size", "10");
    lbl.setAttribute("text-anchor", "end");
    lbl.textContent =
      isPos ? `P${t}` :
      isGap ? (t === 0 ? 'LEAD' : `+${t.toFixed(1)}s`) :
      fmtLap(t);
    svg.appendChild(lbl);
  }

  // X-axis
  const xTicks = makeIntegerTicks(lapMin, lapMax, 8);
  for (const t of xTicks) {
    const x = xPx(t);
    const lbl = document.createElementNS(SVG_NS, "text");
    lbl.setAttribute("x", x); lbl.setAttribute("y", H - 14);
    lbl.setAttribute("fill", "#7a7a90"); lbl.setAttribute("font-size", "10");
    lbl.setAttribute("text-anchor", "middle");
    lbl.textContent = `L${t}`;
    svg.appendChild(lbl);
  }
  const xL = document.createElementNS(SVG_NS, "text");
  xL.setAttribute("x", M.l + innerW/2); xL.setAttribute("y", H - 2);
  xL.setAttribute("fill", "#5a5a6a"); xL.setAttribute("font-size", "10");
  xL.setAttribute("text-anchor", "middle"); xL.textContent = "LAP";
  svg.appendChild(xL);

  // Lines per driver
  for (const d of hasLaps) {
    const pts = [];
    let bestT = Infinity, bestLap = -1;
    for (const l of d.laps) {
      const v = valueOf(l);
      if (v == null) continue;
      if (!isGap && v <= 0) continue;
      pts.push([l.lap, v, l]);
      if (!isPos && !isGap && l.lap_time && l.lap_time < bestT) {
        bestT = l.lap_time; bestLap = l.lap;
      }
    }
    if (!pts.length) continue;
    let pathD = '';
    if (isPos) {
      for (let i = 0; i < pts.length; i++) {
        const [lp, vl] = pts[i];
        const x = xPx(lp), y = yPx(vl);
        if (i === 0) pathD += `M ${x} ${y}`;
        else pathD += ` H ${x} V ${y}`;
      }
    } else {
      for (let i = 0; i < pts.length; i++) {
        const [lp, vl] = pts[i];
        const x = xPx(lp), y = yPx(vl);
        pathD += (i === 0 ? `M ${x} ${y}` : ` L ${x} ${y}`);
      }
    }
    const line = document.createElementNS(SVG_NS, "path");
    line.setAttribute("d", pathD); line.setAttribute("fill", "none");
    line.setAttribute("stroke", d.color); line.setAttribute("stroke-width", "2.4");
    line.setAttribute("stroke-linejoin", "round"); line.setAttribute("stroke-linecap", "round");
    svg.appendChild(line);
    for (const [lp, vl, lapEv] of pts) {
      const x = xPx(lp), y = yPx(vl);
      const isPit = !!lapEv.on_pit;
      const isBest = !isPos && !isGap && lp === bestLap;
      const r = isBest ? 4.5 : 3.5;
      const dot = document.createElementNS(SVG_NS, "circle");
      dot.setAttribute("cx", x); dot.setAttribute("cy", y); dot.setAttribute("r", r);
      dot.setAttribute("fill", isBest ? "#ffd166" : d.color);
      dot.setAttribute("stroke", "#0a0a0f"); dot.setAttribute("stroke-width", "1");
      svg.appendChild(dot);
      if (isPit) {
        const pd = document.createElementNS(SVG_NS, "circle");
        pd.setAttribute("cx", x); pd.setAttribute("cy", y - 9);
        pd.setAttribute("r", 2.2); pd.setAttribute("fill", "#ffd166");
        svg.appendChild(pd);
      }
    }
  }
  area.appendChild(svg);

  const legend = document.createElement('div');
  legend.className = 'legend';
  for (const d of hasLaps) {
    const item = document.createElement('span');
    item.className = 'legend-item';
    item.innerHTML =
      `<span class="legend-swatch" style="background:${d.color}"></span>` +
      `<span class="legend-name">${esc(d.name)}</span>` +
      `<span class="legend-num">#${esc(d.car_number)}</span>`;
    legend.appendChild(item);
  }
  area.appendChild(legend);
}

function makeNiceTicks(lo, hi, n) {
  const range = hi - lo;
  if (range <= 0) return [lo];
  const rough = range / (n - 1);
  const mag = Math.pow(10, Math.floor(Math.log10(rough)));
  const norm = rough / mag;
  let step;
  if (norm < 1.5) step = mag;
  else if (norm < 3) step = 2 * mag;
  else if (norm < 7) step = 5 * mag;
  else step = 10 * mag;
  const start = Math.ceil(lo / step) * step;
  const out = [];
  for (let v = start; v <= hi + step * 0.001; v += step) out.push(v);
  return out;
}
function makeIntegerTicks(lo, hi, n) {
  const range = Math.max(1, Math.ceil(hi) - Math.floor(lo));
  const step = Math.max(1, Math.ceil(range / (n - 1)));
  const out = [];
  for (let v = Math.floor(lo); v <= Math.ceil(hi); v += step) out.push(v);
  if (out[out.length - 1] !== Math.ceil(hi)) out.push(Math.ceil(hi));
  return out;
}

// --- Refresh loop ---------------------------------------------------------
async function refresh() {
  const state = readState();
  const params = new URLSearchParams();
  if (state.drivers.length) params.set('drivers', state.drivers.join(','));
  params.set('type', state.type);
  try {
    const r = await fetch('/share/data?' + params.toString());
    const d = await r.json();
    document.getElementById('header-title').textContent =
      [d.track, d.track_config].filter(x => x).join(' — ') || 'Live Race Chart';
    document.getElementById('header-meta').textContent =
      d.session_name ? d.session_name : (d.session_type || 'Waiting…');
    syncTypeButtons(d.chart_type);
    document.getElementById('chart-title').textContent =
      d.chart_type === 'position' ? 'POSITION' :
      d.chart_type === 'gap'      ? 'GAP TO LEADER' :
                                     'LAP TIMES';
    const pill = document.getElementById('live-pill');
    pill.textContent = d.logging ? 'LIVE' : 'idle';
    pill.classList.toggle('idle', !d.logging);
    renderPicker(d.all_drivers || [], new Set(state.drivers));
    drawChart(d);
  } catch (e) { /* keep last view */ }
  setTimeout(refresh, 2000);
}
refresh();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTML — public share: live standings table
# ---------------------------------------------------------------------------
SHARE_STANDINGS_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Live Standings</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: 'Segoe UI', system-ui, sans-serif;
    background: #0a0a0f; color: #e8e8ea;
    padding: 12px;
    font-variant-numeric: tabular-nums;
  }
  .wrap { max-width: 760px; margin: 0 auto; display: grid; gap: 10px; }
  .card {
    background: #14141c; border: 1px solid #26262f; border-radius: 10px;
    padding: 12px 14px;
  }
  h1 { font-size: 16px; color: #ff6b35; letter-spacing: 1px; font-weight: 800; }
  .meta { font-size: 11px; color: #7a7a90; margin-top: 4px; }

  .wrap { max-width: 920px; }
  .row {
    /* POS | # | DRIVER | LAST | BEST | GAP | INC | +/- | PIT TIME */
    display: grid;
    grid-template-columns: 36px 46px 1fr 78px 78px 64px 38px 44px 64px;
    align-items: center;
    padding: 7px 10px;
    border-bottom: 1px solid #1d1d27;
    font-size: 13px;
  }
  .row.head {
    background: #1b1b26;
    font-size: 10px; text-transform: uppercase; letter-spacing: 1px;
    color: #7a7a90; font-weight: 800;
    padding: 8px 10px;
  }
  .pos { font-weight: 800; font-size: 15px; color: #fff; text-align: center; }
  .pos.p1 { color: #ffd166; }
  .pos.p2 { color: #c0c0d0; }
  .pos.p3 { color: #cd7f32; }
  .num {
    background: #fff; color: #0a0a0f; padding: 1px 6px;
    border-radius: 3px; font-size: 11px; font-weight: 800;
    min-width: 36px; text-align: center;
  }
  .name {
    font-weight: 600; color: #fff;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    padding-right: 8px;
  }
  .name .sub {
    display: block; font-size: 10px; color: #7a7a90; font-weight: 500;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .name .pit-flag {
    display: inline-block;
    background: #3a1a1a; color: #ff8888; border: 1px solid #5c2a2a;
    padding: 0 5px; border-radius: 3px;
    font-size: 9px; font-weight: 800;
    margin-left: 6px; vertical-align: middle;
  }
  .time { text-align: right; color: #c8c8d8; }
  .best { text-align: right; color: #ffd166; font-weight: 600; }
  .gap  { text-align: right; color: #c8c8d8; font-weight: 600; }
  .inc  { text-align: right; color: #ff9f5a; font-weight: 600; }
  .ot   { text-align: right; font-weight: 700; font-size: 12px; }
  .ot.up   { color: #4ade80; }
  .ot.down { color: #f87171; }
  .ot.flat { color: #6a6a78; }
  .pit-time { text-align: right; color: #c8a8ff; font-weight: 600; font-size: 12px; }

  .row.out { opacity: 0.4; }
  .empty { padding: 60px 20px; text-align: center; color: #7a7a90; font-size: 12px; }

  /* Mid-size: drop pit-time column */
  @media (max-width: 760px) {
    .row {
      grid-template-columns: 34px 42px 1fr 70px 70px 60px 36px 40px;
      padding: 6px 10px;
      font-size: 12px;
    }
    .col-pit-time { display: none; }
  }
  /* Mobile: also drop +/- and INC */
  @media (max-width: 540px) {
    .row {
      grid-template-columns: 30px 40px 1fr 64px 64px 56px;
      padding: 6px 8px;
      font-size: 12px;
    }
    .col-inc, .col-ot, .col-pit-time { display: none; }
  }
</style>
</head>
<body>

<div class="wrap">
  <div class="card">
    <h1 id="title">Live Standings</h1>
    <div class="meta" id="meta">connecting…</div>
  </div>
  <div class="card" style="padding: 0;">
    <div class="row head">
      <div>POS</div>
      <div>#</div>
      <div>DRIVER</div>
      <div style="text-align:right;">LAST LAP</div>
      <div style="text-align:right;">BEST</div>
      <div style="text-align:right;">GAP</div>
      <div class="col-inc" style="text-align:right;" title="Incidents">INC</div>
      <div class="col-ot" style="text-align:right;" title="Net positions gained / lost vs the starting grid">+/&minus;</div>
      <div class="col-pit-time" style="text-align:right;" title="Last pit-stop duration">PIT TIME</div>
    </div>
    <div id="rows"><div class="empty">Waiting for race data…</div></div>
  </div>
  <div style="text-align:center;font-size:10px;color:#4a4a5a;">
    Live data via iRacing Race Logger
  </div>
</div>

<script>
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[c]));
}
function fmtLap(t) {
  if (!t || t <= 0) return '—';
  const m = Math.floor(t/60); const s = t - m*60;
  return m ? `${m}:${s.toFixed(2).padStart(5,'0')}` : s.toFixed(2);
}
function fmtGap(g) {
  if (g == null || g <= 0) return '—';
  if (g < 60) return '+' + g.toFixed(g < 10 ? 3 : 2);
  const m = Math.floor(g/60); const s = g - m*60;
  return `+${m}:${s.toFixed(2).padStart(5,'0')}`;
}
function fmtPitDur(t) {
  if (t == null || t <= 0) return '—';
  // Pit stops are typically 20-90 seconds. Show with one decimal.
  if (t < 60) return t.toFixed(1) + 's';
  const m = Math.floor(t/60); const s = t - m*60;
  return `${m}:${s.toFixed(1).padStart(4,'0')}`;
}
function fmtPosDelta(pd, gridPos) {
  // NET positions gained/lost versus the STARTING GRID — green up arrow,
  // red down arrow, "=" when the driver is exactly where he started.
  // This never accumulates: drop a place and take it back and you are on
  // "=" again, no matter how many times that repeats. A grey dash means
  // we have no grid slot for this car (late joiner / attached mid-race),
  // which is deliberately different from "held position".
  const t = gridPos ? ` title="started P${gridPos}"` : '';
  if (pd == null)  return `<span class="ot flat">—</span>`;
  if (pd > 0) return `<span class="ot up"${t}>▲${pd}</span>`;
  if (pd < 0) return `<span class="ot down"${t}>▼${-pd}</span>`;
  return `<span class="ot flat"${t}>=</span>`;
}

async function refresh() {
  try {
    const r = await fetch('/share/standings/data');
    const d = await r.json();
    document.getElementById('title').textContent =
      [d.track, d.track_config].filter(x => x).join(' — ') || 'Live Standings';
    document.getElementById('meta').textContent =
      d.session_name || d.session_type || 'Waiting…';
    const rowsEl = document.getElementById('rows');
    const drivers = d.drivers || [];
    if (!drivers.length) {
      rowsEl.innerHTML = '<div class="empty">No drivers in session.</div>';
    } else {
      let html = '';
      for (const r of drivers) {
        const posCls = r.position === 1 ? 'p1' :
                       r.position === 2 ? 'p2' :
                       r.position === 3 ? 'p3' : '';
        const rowCls = !r.in_world ? 'out' : '';
        const sub = [r.car_class, r.car].filter(x => x).join(' · ');
        const pitFlag = r.on_pit ? '<span class="pit-flag">PIT</span>' : '';
        const inc = (r.incidents != null && r.incidents > 0)
          ? `${r.incidents}x` : '0x';
        html += `
          <div class="row ${rowCls}">
            <div class="pos ${posCls}">${r.position || '—'}</div>
            <div><span class="num">#${esc(r.car_number || '—')}</span></div>
            <div class="name">${esc(r.name || '—')}${pitFlag}${sub ? `<span class="sub">${esc(sub)}</span>` : ''}</div>
            <div class="time">${fmtLap(r.last_lap)}</div>
            <div class="best">${fmtLap(r.best_lap)}</div>
            <div class="gap">${fmtGap(r.gap_to_leader)}</div>
            <div class="inc col-inc">${inc}</div>
            <div class="col-ot">${fmtPosDelta(r.pos_delta, r.grid_pos)}</div>
            <div class="pit-time col-pit-time">${fmtPitDur(r.last_pit_duration)}</div>
          </div>`;
      }
      rowsEl.innerHTML = html;
    }
  } catch (e) {}
  setTimeout(refresh, 2000);
}
refresh();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    print("=" * 60)
    print("iRacing Race Logger")
    print(f"Logs folder: {LOGS_DIR}")
    print(f"Open:        http://localhost:5009")
    _cfg = cls_load_config()
    if _cfg["token"]:
        print(f"League:      {_cfg['url']} — auto-upload "
              f"{'ON' if _cfg['auto'] else 'OFF'}")
    else:
        print("League:      not set up yet — open http://localhost:5009/league")
    print("Press Ctrl+C to stop")
    print("=" * 60)

    t = threading.Thread(target=poller.run, daemon=True)
    t.start()
    try:
        app.run(host="0.0.0.0", port=5009, debug=False, use_reloader=False)
    except KeyboardInterrupt:
        pass
    finally:
        # Shutdown order matters:
        #   1. poller.stop() — our RaceLogger.stop() override writes a
        #      provisional session_end (if not already written) BEFORE
        #      the base class shuts down the SDK. After ir.shutdown()
        #      we can't read ResultsPositions anymore.
        #   2. _close_log() — flushes + closes the file. session_end
        #      has already been written so it just does the file ops.
        poller.stop()
        if poller._log_fp:
            poller._close_log()


if __name__ == "__main__":
    main()
