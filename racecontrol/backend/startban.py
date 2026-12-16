"""Start ban (0.1.43): drivers who may not start get removed from the session.

Asked for by Andreas (2026-12-16) for GT3 WCT Round 1: drivers who drove no
classification event may not start. CLS knows who they are (admin roster
"Eligible R1") and publishes them at ``/api/overlay/start-ban``; this module
watches every car that joins - practice included - and, for a banned iRacing
customer id:

  1. sends the driver a private message at once (``/<num> text``),
  2. after ``ban_grace_s`` seconds ``!remove #<num> <reason>``,
  3. tries the remove again at most ``RETRIES`` times if the car is still in
     the session ``RETRY_S`` later (chat lost, driver rejoined).

Two sources of ids, both only while the Rules switch ``ban_enabled`` is on:
  * CLS: only the entries of the league iCAS has detected for this session
    (``league.League``) - a WCT ban never touches a Combined Cup session the
    same evening.  CLS only lists a round from 12 h before to 36 h after its
    start, and only Round 1 today.
  * ``ban_manual``: iRacing ids typed into the Rules dialog - applied in every
    session (they were typed for this one), e.g. a suspended driver.

Never touched: spectators, the pace car, this PC's own car, cars without an
iRacing id, anything while iCAS shows a replay.  With the Auto Steward OFF
(PASSIVE) nothing is sent: the race log only says who WOULD be removed.
Fetch: urllib in a background thread, every REFRESH_S; a failed fetch keeps
the last good list (and an empty one at start = nothing happens).
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.request

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.append(_ROOT)
try:
    from cls_league_detect import DEFAULT_API
except Exception:                       # racecontrol copied on its own
    DEFAULT_API = "https://league.simracing-hub.com"

PATH = "/api/overlay/start-ban"
REFRESH_S = 120.0
RETRY_FETCH_S = 30.0
RETRY_S = 60.0          # car still there this long after a remove -> again
RETRIES = 2             # removes after the first one


def parse_ids(text) -> set[int]:
    """'123, 456 789' -> {123, 456, 789} (anything not a number is ignored)."""
    return {int(x) for x in re.findall(r"\d{3,9}", str(text or ""))}


class BanList:
    """Background copy of CLS's start-ban list."""

    def __init__(self, api_base: str = DEFAULT_API, fetch=None) -> None:
        self._url = (api_base or DEFAULT_API).rstrip("/") + PATH
        self._fetch_fn = fetch
        self._lock = threading.Lock()
        self._rounds: list[dict] = []
        self._started = False
        self.error = ""

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        threading.Thread(target=self._loop, name="startban", daemon=True).start()

    def _get(self) -> dict:
        if self._fetch_fn:
            return self._fetch_fn()
        req = urllib.request.Request(self._url, headers={"User-Agent": "iracing-overlays"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    def refresh(self) -> None:
        data = self._get()
        rounds = [r for r in (data.get("rounds") or []) if isinstance(r, dict)]
        with self._lock:
            self._rounds = rounds
            self.error = ""

    def _loop(self) -> None:
        while True:
            try:
                self.refresh()
                wait = REFRESH_S
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
                print(f"[startban] fetch failed: {self.error}")
                wait = RETRY_FETCH_S
            time.sleep(wait)

    def for_league(self, slug: str | None) -> dict[int, dict]:
        """iRacing id -> {name, reason, league} for the detected league."""
        out: dict[int, dict] = {}
        if not slug:
            return out
        with self._lock:
            rounds = list(self._rounds)
        for r in rounds:
            if r.get("leagueSlug") != slug:
                continue
            for d in r.get("drivers") or []:
                try:
                    cid = int(d.get("iracingId") or 0)
                except (TypeError, ValueError):
                    continue
                if cid > 0:
                    out[cid] = {"name": d.get("name") or "",
                                "reason": r.get("message") or "not eligible",
                                "round": f"{r.get('leagueName', slug)} R{r.get('roundNumber', '?')}"}
        return out


class StartBan:
    def __init__(self, banlist: BanList | None = None) -> None:
        self._list = banlist
        self._started = banlist is not None
        self._seen: dict[int, dict] = {}   # user id -> {"t0", "removed", "tries", "noted"}
        self._session = None

    def reset(self) -> None:
        self._seen = {}

    def _get_list(self) -> BanList:
        if not self._started:
            self._started = True
            self._list = BanList()
            self._list.start()
        return self._list

    def status(self) -> dict:
        lst = self._list
        return {"error": lst.error if lst else "", "handled": len(self._seen)}

    def check(self, state, rules: dict, league: dict | None,
              now: float | None = None) -> list[dict]:
        """-> actions: {"type": "ban_notice"|"ban_remove"|"ban_would", car, ...}"""
        if not rules.get("ban_enabled") or not state.connected or state.in_replay:
            return []
        cars = [c for c in state.cars.values()
                if c._seen and c.user_id and not getattr(c, "is_spectator", False)
                and not getattr(c, "is_player", False)]
        if not cars:
            return []
        now = time.monotonic() if now is None else now
        banned: dict[int, dict] = {}
        for cid in parse_ids(rules.get("ban_manual")):
            banned[cid] = {"name": "", "reason": "not allowed to start (race control list)",
                           "round": "manual"}
        banned.update(self._get_list().for_league((league or {}).get("slug")))
        if not banned:
            return []
        grace = max(0, int(rules.get("ban_grace_s") or 0))
        armed = bool(rules.get("enabled"))
        out: list[dict] = []
        for c in cars:
            b = banned.get(c.user_id)
            if not b:
                continue
            st = self._seen.get(c.user_id)
            if st is None:
                st = self._seen[c.user_id] = {"t0": now, "removed": 0.0, "tries": 0,
                                              "noted": False}
            if not armed:
                if not st["noted"]:
                    st["noted"] = True
                    out.append({"type": "ban_would", "car": c, **b})
                continue
            if not st["noted"]:
                st["noted"] = True
                out.append({"type": "ban_notice", "car": c, **b})
            due = st["t0"] + grace if not st["removed"] else st["removed"] + RETRY_S
            if now >= due and st["tries"] <= RETRIES:
                st["tries"] += 1
                st["removed"] = now
                out.append({"type": "ban_remove", "car": c, "try": st["tries"], **b})
        return out
