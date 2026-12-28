"""Is this PC's iRacing account ADMIN of the session?

The SDK has no field for it and no chat, so two indirect proofs (Thomas,
2026-12-28):

* ``AdminWatch`` - iRacing sends the incident counts of OTHER cars live only to
  an admin; everybody else gets them in one go at the end of the session.  One
  other car's count going up while the session runs = admin.  An accepted
  !black is a proof too.  Several spins / contacts seen without any point =
  probably not admin.
* ``AdminTest`` - on a button press, practice only: !black for one car, look
  whether the flag shows up in the telemetry, take it away again.

Pure logic: no iRacing, no threads, the time is passed in.
"""
from __future__ import annotations

from typing import Callable, Optional

BULK_CARS = 3             # more cars than this at once = the session-end tally
END_QUIET_S = 10.0        # the last seconds of a session prove nothing
POINTS_WAIT_S = 45.0      # a spin / contact without any point after this long
DOUBT_AFTER = 3           # ... this many times = probably not admin
DOUBT_KINDS = ("spin", "contact")

SEE_FLAG_S = 8.0          # after typing: how long the flag may take
TYPE_MAX_S = 45.0         # the line was never typed
CLEAR_TRIES = 5
WATCH_OK_S = 30.0         # a second !black may still arrive late
WATCH_FAIL_S = 90.0


class AdminWatch:
    def __init__(self) -> None:
        self.key = ""
        self.reset("")

    def reset(self, key: str) -> None:
        self.key = key
        self.state = "unknown"             # unknown | yes | doubt
        self.why = ""
        self._session: Optional[int] = None
        self._last: dict[int, int] = {}
        self._open: list[float] = []       # detections still without points
        self._missed = 0

    def session(self, key: str) -> None:
        """Another hosted session = unknown again ("0-0" = loading)."""
        if key and key != "0-0" and key != self.key:
            self.reset(key)

    def confirm(self, why: str) -> bool:
        """True when this is news."""
        news = self.state != "yes"
        self.state = "yes"
        if news:
            self.why = why
        return news

    def doubt(self, why: str) -> bool:
        if self.state != "unknown":
            return False
        self.state, self.why = "doubt", why
        return True

    def points(self, now: float, session_num: int, state_id: int,
               remain: Optional[float], my_idx: int,
               counts: dict[int, int]) -> list[int]:
        """The live counts per car; returns the cars that prove it."""
        running = 1 <= state_id <= 4 and not (
            remain is not None and 0 <= remain < END_QUIET_S)
        first = session_num != self._session
        if first:
            self._session, self._last, self._open = session_num, {}, []
        up = [i for i, v in counts.items()
              if i in self._last and v > max(self._last[i], 0)]
        self._last.update(counts)
        if up:
            self._open = []
        others = [i for i in up if i != my_idx]
        if first or not running or not others or len(others) > BULK_CARS:
            return []
        return others

    def seen(self, now: float, kind: str, car: int, my_idx: int) -> None:
        """A spin / contact of another car, seen in the telemetry."""
        if kind in DOUBT_KINDS and car != my_idx:
            # both cars of one contact = one incident
            if not self._open or now - self._open[-1] > 5.0:
                self._open.append(now)

    def tick(self, now: float) -> bool:
        """True when the doubt is new."""
        late = [t for t in self._open if now - t > POINTS_WAIT_S]
        if late:
            self._open = [t for t in self._open if t not in late]
            self._missed += len(late)
        return (self._missed >= DOUBT_AFTER and self.doubt(
            f"{self._missed} spins / contacts seen, but iRacing sent no "
            f"incident points"))


class AdminTest:
    """!black #N, flag seen?, !clear #N.  ``send(text, slow)`` types a line,
    ``black()`` reads the car's flag, ``note(text)`` logs."""

    def __init__(self, number: str, car: int, now: float,
                 send: Callable[[str, bool], None], black: Callable[[], bool],
                 note: Callable[[str], None]) -> None:
        self.number, self.car = number, car
        self._send, self._black, self._note = send, black, note
        self.give, self.take = f"!black #{number} D", f"!clear #{number}"
        self.result: Optional[bool] = None     # None = still running
        self.done = False
        self.error = ""
        self._typed: list[tuple] = []          # filled by the chat thread
        self._gives = self._clears = 0
        self._until = 0.0
        self._note(f"ADMIN TEST: {self.give}, then {self.take}")
        self._do_give(now)

    def owns(self, text: str) -> bool:
        return not self.done and text in (self.give, self.take)

    def typed(self, text: str, ok: bool, info: str) -> None:
        self._typed.append((text, ok, info))

    def _do_give(self, now: float) -> None:
        self.stage, self._gives = "give", self._gives + 1
        self._wait = True
        self._until = now + TYPE_MAX_S
        self._send(self.give, self._gives > 1)

    def _do_clear(self, now: float) -> None:
        self.stage, self._clears = "clear", self._clears + 1
        self._wait = True
        self._until = now + TYPE_MAX_S
        self._send(self.take, self._clears > 1)

    def _passed(self) -> None:
        if self.result is not True:
            self.result = True
            self._note(f"ADMIN TEST PASSED: iRacing gave #{self.number} the "
                       f"black flag - this PC is admin, commands arrive")

    def tick(self, now: float) -> None:
        if self.done:
            return
        while self._typed:
            text, ok, info = self._typed.pop(0)
            if not ok:
                self.error = info
            if self._wait and text == (self.give if self.stage == "give"
                                       else self.take):
                self._wait = False
                self._until = now + (SEE_FLAG_S if ok else 0.0)
        black = self._black()
        if self.stage == "give":
            if black:
                self._passed()
                self._do_clear(now)
            elif now >= self._until:
                if self._gives < 2 and not self.error:
                    self._do_give(now)
                    return
                self.result = False
                self._note(
                    f"ADMIN TEST FAILED: "
                    + (f"the line was not typed - {self.error}" if self.error
                       else f"no black flag at #{self.number} after "
                            f"{self._gives} tries - this PC is probably NOT "
                            f"admin, or the chat does not reach iRacing"))
                self._do_clear(now)       # iRacing may have kept it hidden
        elif self.stage == "clear":
            if black:
                self._passed()            # came late
            if self._wait and now < self._until:
                return
            if not black:
                if self.result is False and now < self._until:
                    return
                self.stage = "watch"
                self._until = now + (WATCH_OK_S if self.result else WATCH_FAIL_S)
                if self.result:
                    self._note(f"Admin test: #{self.number} has no black flag "
                               f"any more")
            elif now >= self._until:
                if self._clears < CLEAR_TRIES:
                    self._do_clear(now)
                else:
                    self.done = True
                    self._note(f"ADMIN TEST: #{self.number} STILL HAS THE BLACK "
                               f"FLAG after {self._clears} tries - type "
                               f"{self.take} into the iRacing chat by hand")
        elif self.stage == "watch":
            if black:
                self._passed()
                self._clears = 0
                self._do_clear(now)
            elif now >= self._until:
                self.done = True
