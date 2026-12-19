"""Race Control lines onto the DRIVERS' dashes (CAS SimHub plugin).

Every line iCAS types into the iRacing chat FOR THE DRIVERS (RC message to
all, private notice to one car, penalty, warning, clear, caution) is also
sent to CLS:

    POST <url>/api/race-control/message
         {subsession_id, session_num, messages: [{kind, text, car, cust_id,
          driver, private, t_session}]}

The drivers' CAS SimHub plugin polls CLS with the SubSessionID it sees and
its own car number, so a driver sees the line on his dash / overlay (also
in VR, where the chat is hard to read) - and still gets it when iRacing
drops the chat line. CLS is the bridge: no tunnel to whoever runs iCAS.

Auth = the CLS logger token of a steward / admin (CLS profile page).

Config: racecontrol/data/driverfeed_config.json (gitignored dir):
    {"enabled": true, "url": "https://league.simracing-hub.com", "token": ""}
No token = nothing is sent.
"""

from __future__ import annotations

import json
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CONFIG_PATH = DATA_DIR / "driverfeed_config.json"
DEFAULT_URL = "https://league.simracing-hub.com"
DEFAULT_CONFIG = {"enabled": True, "url": DEFAULT_URL, "token": ""}
PATH = "/api/race-control/message"
TIMEOUT_S = 6.0
BATCH_WAIT_S = 0.4          # lines typed together go in one request
MAX_BATCH = 50              # CLS limit per request
RETRIES = 2
USER_AGENT = "iCASControl-driverfeed/1.0"


def load_config(path: Optional[Path] = None) -> dict:
    path = path or CONFIG_PATH
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except Exception as exc:
        print(f"[driverfeed] {path.name} unreadable: {exc}", file=sys.stderr)
    return cfg


def save_config(cfg: dict, path: Optional[Path] = None) -> None:
    path = path or CONFIG_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        print(f"[driverfeed] could not save {path.name}: {exc}", file=sys.stderr)


def subsession_of(session_key: str) -> int:
    """RaceState.session_key "SessionID-SubSessionID" -> SubSessionID (0 =
    none: offline / simulator / not loaded)."""
    m = re.match(r"^\s*\d+-(\d+)\s*$", str(session_key or ""))
    return int(m.group(1)) if m else 0


def _who(num: str, driver: str) -> str:
    return f"#{num} {driver}".strip() if driver else f"#{num}"


def driver_line(kind: str, num: str = "", driver: str = "", msg: str = "",
                sec: float = 0) -> Optional[dict]:
    """The driver-facing message for a chat command ``kind`` (chat.py
    template names), or None when it is nothing for the drivers (admin-only
    /rc lines, pit open / close, chat rights, ...)."""
    msg = (msg or "").strip()
    num = str(num or "").strip()
    dash = f" - {msg}" if msg else ""
    if kind == "notify" and num and msg:
        return {"kind": "private", "car": num, "text": msg}
    if kind == "message_all" and msg:
        return {"kind": "message", "text": msg}
    if kind == "test_all":
        return {"kind": "test", "text": "RACE CONTROL TEST - PLEASE IGNORE"}
    if not num:
        if kind == "pace_deploy":
            return {"kind": "caution", "text": "FULL COURSE YELLOW" + dash}
        return None
    who = _who(num, driver)
    if kind == "penalty_reason" and msg:
        return {"kind": "penalty", "car": num, "text": f"{who}: {msg}"}
    if kind == "warning":
        return {"kind": "warning", "car": num, "text": f"{who}: WARNING{dash}"}
    if kind == "drive_through":
        return {"kind": "penalty", "car": num, "text": f"{who}: DRIVE THROUGH PENALTY"}
    if kind == "stop_go":
        s = f" ({sec:.0f} S)" if sec else ""
        return {"kind": "penalty", "car": num, "text": f"{who}: STOP AND GO PENALTY{s}"}
    if kind == "dsq":
        return {"kind": "penalty", "car": num, "text": f"{who}: DISQUALIFIED{dash}"}
    if kind == "clear_penalties":
        return {"kind": "clear", "car": num, "text": f"{who}: PENALTY CLEARED"}
    if kind == "eol":
        return {"kind": "private", "car": num,
                "text": "END OF LINE - DROP TO THE BACK OF THE PACE LINE"}
    if kind == "wave_around":
        return {"kind": "private", "car": num,
                "text": "WAVE AROUND - PASS THE PACE CAR"}
    return None


def _post(url: str, token: str, body: dict) -> tuple[bool, str]:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {token}",
                 "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return 200 <= r.status < 300, f"HTTP {r.status}"
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("error", "")
        except Exception:
            detail = ""
        return False, f"HTTP {exc.code}" + (f" {detail}" if detail else "")
    except Exception as exc:
        return False, str(getattr(exc, "reason", exc))


def _get(url: str, token: str) -> tuple[bool, str]:
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            data = json.loads(r.read().decode("utf-8"))
            return True, str(data.get("name") or "ok")
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("error", "")
        except Exception:
            detail = ""
        return False, f"HTTP {exc.code}" + (f" {detail}" if detail else "")
    except Exception as exc:
        return False, str(getattr(exc, "reason", exc))


class DriverFeed:
    """Background sender: lines are queued (never stalls the dashboard),
    batched per subsession, retried twice.  ``post`` / ``get`` replaceable
    in tests; ``on_result(ok, info, n)`` reports each request."""

    def __init__(self, cfg: Optional[dict] = None,
                 post: Callable[[str, str, dict], tuple[bool, str]] = _post,
                 get: Callable[[str, str], tuple[bool, str]] = _get,
                 on_result: Optional[Callable[[bool, str, int], None]] = None,
                 start: bool = True) -> None:
        self.cfg = cfg if cfg is not None else load_config()
        self.post = post
        self.get = get
        self.on_result = on_result
        self.q: "queue.Queue[tuple[int, int, dict]]" = queue.Queue()
        self.sent = 0
        self.failed = 0
        self.last_ok: Optional[float] = None
        self.last_error = ""
        self._lock = threading.Lock()
        if start:
            threading.Thread(target=self._run, daemon=True,
                             name="driverfeed").start()

    # -- config / status ----------------------------------------------------

    @property
    def active(self) -> bool:
        return bool(self.cfg.get("enabled") and self.cfg.get("token"))

    def url(self) -> str:
        base = str(self.cfg.get("url") or DEFAULT_URL).strip().rstrip("/")
        if "://" not in base:
            base = "https://" + base
        return base + PATH

    def status(self) -> dict:
        tok = str(self.cfg.get("token") or "")
        return {"enabled": bool(self.cfg.get("enabled")),
                "url": self.cfg.get("url") or DEFAULT_URL,
                "token_set": bool(tok),
                "token": (tok[:10] + "…" + tok[-4:]) if len(tok) > 16 else "",
                "active": self.active, "sent": self.sent,
                "failed": self.failed, "last_error": self.last_error,
                "last_ok": self.last_ok}

    def test(self) -> str:
        """Token check against CLS (GET) - returns a line for the log."""
        if not self.cfg.get("token"):
            return "no CLS token set"
        ok, info = self.get(self.url(), str(self.cfg["token"]))
        if ok:
            return f"CLS accepts the token ({info}) - drivers' dashes reachable"
        self.last_error = info
        return f"CLS refused: {info}"

    # -- sending -------------------------------------------------------------

    def send(self, subsession_id: int, session_num: int, line: Optional[dict],
             cust_id: int = 0, driver: str = "",
             t_session: Optional[float] = None) -> bool:
        """Queue one line. False = not sent (off, no token, no subsession -
        e.g. simulator / offline session)."""
        if not line or not self.active or not subsession_id:
            return False
        m = dict(line)
        if cust_id and cust_id > 0 and m.get("car"):
            m["cust_id"] = int(cust_id)
        if driver and m.get("car"):
            m["driver"] = driver
        if t_session is not None and t_session >= 0:
            m["t_session"] = round(float(t_session), 1)
        self.q.put((int(subsession_id), int(session_num or 0), m))
        return True

    def _take_batch(self) -> list[tuple[int, int, dict]]:
        first = self.q.get()
        batch = [first]
        deadline = time.monotonic() + BATCH_WAIT_S
        while len(batch) < MAX_BATCH:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            try:
                batch.append(self.q.get(timeout=left))
            except queue.Empty:
                break
        return batch

    def flush_once(self) -> None:
        """One batch (the thread loop; tests call it directly)."""
        batch = self._take_batch()
        groups: dict[tuple[int, int], list[dict]] = {}
        for sub, snum, m in batch:
            groups.setdefault((sub, snum), []).append(m)
        for (sub, snum), msgs in groups.items():
            body = {"subsession_id": sub, "session_num": snum, "messages": msgs}
            ok, info = False, ""
            for attempt in range(RETRIES + 1):
                ok, info = self.post(self.url(), str(self.cfg.get("token")), body)
                # 4xx = our fault (token, body) - retrying will not help
                if ok or re.match(r"HTTP 4\d\d", info):
                    break
                time.sleep(1.0 * (attempt + 1))
            with self._lock:
                if ok:
                    self.sent += len(msgs)
                    self.last_ok = time.time()
                    self.last_error = ""
                else:
                    self.failed += len(msgs)
                    self.last_error = info
            if self.on_result:
                try:
                    self.on_result(ok, info, len(msgs))
                except Exception:
                    pass

    def _run(self) -> None:
        while True:
            try:
                self.flush_once()
            except Exception as exc:      # never let the thread die
                self.last_error = str(exc)
                time.sleep(1.0)
