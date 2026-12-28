"""Penalty points for start zone offences -> the penalty pool in CLS (0.1.49).

    POST <url>/api/race-control/penalties
         {league, subsession_id, session_num,
          penalties: [{cust_id, points, reason, driver}]}

Same CLS address and steward token as the drivers' dashes (driverfeed_config
.json; the DRIVER DASH switch itself does not matter).  One set per race,
sending it again replaces it.  CLS only takes it for a league with a full
penalty pool and while one of its rounds is being raced.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

from backend.driverfeed import DEFAULT_URL, TIMEOUT_S

PATH = "/api/race-control/penalties"
WAITS_S = (0, 5, 30, 120, 300)
USER_AGENT = "iCASControl-points/1.0"


def post(url: str, token: str, body: dict) -> tuple[int, dict]:
    """-> (HTTP status, answer); status 0 = CLS not reached."""
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {token}", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S * 2) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {}
    except Exception as exc:
        return 0, {"error": str(getattr(exc, "reason", exc))}


def result_line(status: int, ans: dict) -> str:
    if status == 200 and ans.get("ok"):
        done = ", ".join(f"{r['driver']} {r['points']}" for r in ans.get("registered", []))
        line = f"CLS penalty pool, round {ans.get('round')}: registered {done or 'nobody'}"
        if ans.get("unknown"):
            line += " - NOT in this season: " + ", ".join(map(str, ans["unknown"]))
        return line
    return ("CLS penalty pool: NOT registered (" +
            str(ans.get("error") or f"HTTP {status}") +
            ") - enter the points by hand (Formation CSV)")


def send(cfg: dict, body: dict, on_line: Callable[[str], None],
         poster: Callable = post, sleep: Callable = time.sleep,
         thread: bool = True) -> Optional[threading.Thread]:
    url = str(cfg.get("url") or DEFAULT_URL).strip().rstrip("/")
    url = (url if "://" in url else "https://" + url) + PATH
    token = str(cfg.get("token") or "")

    def run() -> None:
        status, ans = 0, {}
        for k, wait in enumerate(WAITS_S):
            sleep(wait)
            status, ans = poster(url, token, body)
            if 200 <= status < 500:                 # done, or our own fault
                break
            if k == 0:
                on_line("CLS penalty pool: not reached, trying again for some minutes")
        on_line(result_line(status, ans))

    if not thread:
        run()
        return None
    t = threading.Thread(target=run, daemon=True, name="clspoints")
    t.start()
    return t
