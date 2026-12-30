"""Formation lap + rolling start in four zones (0.1.48, league rulebook, single
class; zones agreed 2026-12-28).

The zones count BACKWARDS in metres to the start/finish line - so a shortened formation lap (Le Mans,
Motegi, Monza: the grid is far round the lap) works like a full one:

Every car counts for ITSELF (0.1.58, Andreas + Thomas 2026-12-30: the last one
cannot know where the leader is): checked from ``fl_zone2_m`` before the line on
by its own distance.  Only the two messages go out by the leader's position, and
zone 1 is one moment for all.

  4  the rest           single file, speed free, warm the tyres.  Left out when
                        it would be shorter than ``fl_free_m`` (800 m)
  3  ``fl_zone3_m``     "Build grid formation"; nothing is checked
     (1500 m)
  2  ``fl_zone2_m``     "Keep grid formation": place and speed
     (750 m)
  1  pace car is in     until the green FLAG: place and speed

Checked in zones 2 + 1 only (Thomas, 2026-12-30): speed = pace car +- 10 km/h
(``fl_tol_kmh`` / ``fl_start_tol_kmh``) for more than 1 s, and the place.  Every
case = drive through, one per car.  Too fast is nobody who closes a gap of more
than CLOSE_UP_M (+ CLOSE_UP_S to brake) or only follows cars that are too fast
themselves: the one who began it counts.  The pace car's speed is looked up as
long ago as the car is behind the leader.  Too slow is nobody who is held up by a slow
car ahead or has lost his place.

Places: the grid is read from the standing field at the start of the formation
lap (pairs every 8 - 10 m, checked on 13 race logs) -> a ROW per car.  Watched
in zones 2 + 1:
  overtake  ahead of a car that starts from a row further up
  close     level with a car of a row further up that has an empty place
A car that spins, stops, pits or is passed by two others has LOST its place: it
stays empty.  The driver may take it back until zone 1 begins, afterwards he
belongs to the end of the field.  Left / right lane and distances are not judged.

``fl_mode`` "sim" (default) = everything only in the log, nothing goes to the
drivers; "messages" = the two RC messages are sent; "warn" = and every driver
with a case in zone 2 or 1 gets ONE private warning WARN_AFTER_S after the green
(no penalty, no points: Paul Ricard, 2027-01-05); "auto" = and the
penalties are given at the green.

iRacing sends no speed for other cars: it is the way along the track
(lap pct x length) over SPEED_WINDOW_S, i.e. on the track's centre line - in a
bend the inside lane reads a little too fast, the outside lane too slow.  The
pace car is measured the same way; its speed for zone 1 is what it drove just
before it left the track (``fl_pace_kmh`` > 0 = a fixed speed instead).

The drivers' overlay (SimHub plugin, plugin/Core/StartZones.cs) uses the same
rules - change both.  Pure logic: ``update`` returns actions, the engine logs
and sends them.
"""

from __future__ import annotations

import csv
import io
import time
from collections import deque
from typing import Optional

SPEED_WINDOW_S = 0.6
JUMP_MS = 12.0            # one step this much off the window speed = a network
BLIND_S = 1.5             # ... jump: that car is not judged for BLIND_S
REF_S = 8.0               # zone 2: the pace car's best of the last ... s
REF_LEAVE_S = 15.0        # zone 1: its speed in the last ... s on the track
LOW_S = 20.0              # too slow: below its slowest of the last ... s (the
                          # end of the field is that far behind, in the bend)
CLOSE_UP_M = 25.0         # more than this to the next car ahead = may close up
CLOSE_UP_S = 2.0          # ... and has this long to brake again
LAG_MAX_S = 60.0          # the end of the field is at most this far behind
HELD_UP_M = 40.0          # a slow car this close ahead = not his fault
GREEN = 0x4               # SessionFlags; comes ~0.5 s before SessionState racing
GONE_S = 0.5              # pace car off the track this long = it is in
ONE_TO_GREEN = 0x200      # SessionFlags: this is the last pace lap
GRID_AT_LINE_M = 500.0    # leader this close before the line = a full lap to go
LEVEL_M = 5.0             # a car length: further ahead = in front, less = level
CLOSE_S = 2.0             # level with the row ahead this long
SLOW = 0.25               # below a quarter of the pace car's speed (in a tight
SLOW_S = 1.0              # bend the whole field drops to half) = place lost
GROUP_M = 100.0           # a car this far from the others is not on the grid
WARN_AFTER_S = 60.0       # not in the first corners; before that a row of
                          # messages would also hold up everything else
LAST_ROW = 10000          # end of the field

ZONE_NAME = {4: "Zone 4 (frei fahren)", 3: "Zone 3 (Formation bilden)",
             2: "Zone 2 (Formation halten)", 1: "Zone 1 (Start)"}


class Speed:
    """Speeds along the track from (time, lap pct)."""

    def __init__(self) -> None:
        self._h: dict = {}
        self._blind: dict = {}

    def drop(self, key) -> None:
        self._h.pop(key, None)

    def add(self, key, t: float, pct: float, length_m: float) -> Optional[float]:
        """km/h, or None while there is nothing reliable."""
        h = self._h.setdefault(key, deque(maxlen=40))
        if h:
            t0, d0 = h[-1]
            if t <= t0:
                return None
            step = (pct - d0 + 0.5) % 1.0 - 0.5
            v_step = step * length_m / (t - t0)
            v_old = self._window(h)
            if t - t0 > 1.0 or abs(v_step) > 120 or (
                    v_old is not None
                    and abs(v_step * 3.6 - v_old) > JUMP_MS * 3.6):
                h.clear()
                h.append((t, pct))
                self._blind[key] = t + BLIND_S
                self._len = length_m
                return None
            h.append((t, d0 + step))
        else:
            h.append((t, pct))
        self._len = length_m
        if t < self._blind.get(key, -1.0):
            return None
        return self._window(h)

    def _window(self, h) -> Optional[float]:
        t1, d1 = h[-1]
        for t0, d0 in h:
            if t1 - t0 <= SPEED_WINDOW_S + 0.05:
                if t1 - t0 < SPEED_WINDOW_S * 0.6:
                    return None
                return (d1 - d0) * self._len / (t1 - t0) * 3.6
        return None


class Grid:
    """Who starts from which row, and who has lost his place."""

    def __init__(self) -> None:
        self.rows: dict[int, int] = {}
        self.ok = False                 # a standing grid was seen
        self.lost: dict[int, str] = {}  # car -> why
        self.exempt: set = set()        # (car, other) already ahead at zone 1
        self._slow: dict[int, float] = {}
        self._len = 1.0
        self._m: dict[int, float] = {}  # metres driven, 0 = the front of the grid
        self._pct: dict[int, float] = {}

    def capture(self, pcts: dict, length: float) -> None:
        self._len = length
        if not pcts:
            return
        s = sorted((p % 1.0, i) for i, p in pcts.items())
        # the grid = the biggest group without a hole of GROUP_M; its front car
        # has the hole ahead of it
        n = len(s)
        ends = [k for k in range(n)
                if (s[(k + 1) % n][0] - s[k][0]) % 1.0 * length > GROUP_M] \
            or [n - 1]
        size = {k: (k - ends[j - 1] - 1) % n + 1 for j, k in enumerate(ends)}
        k = max(ends, key=lambda e: size[e])
        front, on_grid = s[k][0], size[k]
        line = sorted(((front - p) % 1.0 * length, i) for p, i in s)
        self._m = {i: -d for d, i in line}
        self._pct = dict(pcts)
        grid = line[:on_grid]
        steps = [b[0] - a[0] for a, b in zip(grid, grid[1:])]
        rows = sorted(d for d in steps if 4.0 < d < 30.0)
        pitch = rows[len(rows) // 2] if rows else 9.0
        self.rows = {i: LAST_ROW for _d, i in line}
        self.rows.update({i: int(round(d / pitch)) for d, i in grid})
        count: dict[int, int] = {}
        for r in [self.rows[i] for _d, i in grid]:
            count[r] = count.get(r, 0) + 1
        fits = [d for d in steps if abs(d - round(d / pitch) * pitch) < 1.5]
        self.ok = (len(grid) >= 2 and len(fits) >= 0.8 * len(steps)
                   and sum(1 for n in count.values() if n > 2) <= 1)

    def move(self, pcts: dict) -> None:
        """Metres really driven: a straggler nearly a lap behind is not
        "just ahead" of the leader."""
        top = max(self._m, key=self._m.get, default=None)
        for i, p in pcts.items():
            if i in self._m:
                self._m[i] += ((p - self._pct[i] + 0.5) % 1.0 - 0.5) * self._len
            elif top is not None:                  # out of the pits: behind
                self._m[i] = self._m[top] \
                    - (self._pct[top] - p) % 1.0 * self._len
            self._pct[i] = p

    def ahead(self, a: int, b: int) -> float:
        """Metres car a is in front of car b (negative = behind)."""
        return self._m.get(a, 0.0) - self._m.get(b, 0.0)

    def front(self, pcts: dict) -> Optional[float]:
        """Lap position of the leader: the first row still in its place."""
        i = self.leader(pcts)
        return None if i is None else pcts[i]

    def leader(self, pcts: dict) -> Optional[int]:
        cars = [i for i in pcts if i in self.rows and i not in self.lost] \
            or [i for i in pcts if i in self.rows]
        if not cars:
            return None
        top = min(self.rows[i] for i in cars)
        return max((i for i in cars if self.rows[i] == top),
                   key=lambda i: self._m.get(i, -1e9))

    def update(self, t: float, pcts: dict, speeds: dict,
               ref: Optional[float], zone: int) -> list[tuple[int, str]]:
        """Who lost his place now: [(car, why)]."""
        new = []
        for i in pcts:
            self.rows.setdefault(i, LAST_ROW)      # came out of the pits late
        for i, row in self.rows.items():
            why = ""
            if i not in pcts:
                why = "nicht mehr auf der Strecke"
                passed = 0
            else:
                passed = sum(1 for x in pcts if self.rows[x] > row
                             and LEVEL_M < self.ahead(x, i))
                v = speeds.get(i)
                if zone in (1, 2) and ref and v is not None and v < SLOW * ref:
                    if t - self._slow.setdefault(i, t) >= SLOW_S \
                            and passed:            # not the whole field in a hairpin
                        why = "langsam oder gedreht"
                elif v is not None:
                    self._slow.pop(i, None)
                if not why and passed >= 2:
                    why = "von mehreren Autos ueberholt"
            if why and i not in self.lost:
                self.lost[i] = why
                new.append((i, why))
            elif not why and i in self.lost and passed == 0 and zone != 1:
                del self.lost[i]                   # back in his place
        if zone == 1:
            self._to_the_end(pcts)
        return new

    def _to_the_end(self, pcts: dict) -> None:
        for i in self.lost:
            if self.rows[i] >= LAST_ROW:
                continue
            self.rows[i] = LAST_ROW
            for x in pcts:                         # only what he gains from now
                if x != i and i in pcts and self.ahead(i, x) > -LEVEL_M:
                    self.exempt.add((i, x))

    def offences(self, pcts: dict) -> dict:
        """(car, "overtake" | "close") -> the car concerned."""
        out: dict = {}
        if not self.ok:
            return out
        full: dict[int, int] = {}
        for i in pcts:
            if i not in self.lost:
                full[self.rows[i]] = full.get(self.rows[i], 0) + 1
        for a in pcts:
            for b in pcts:
                if self.rows[a] <= self.rows[b] or b in self.lost \
                        or (a, b) in self.exempt:
                    continue
                d = self.ahead(a, b)
                if d > LEVEL_M:
                    out.setdefault((a, "overtake"), b)
                elif abs(d) <= LEVEL_M and full[self.rows[b]] < 2:
                    out.setdefault((a, "close"), b)
        return out


class FormationWatch:
    def __init__(self) -> None:
        self._due: Optional[dict] = None        # warnings to come after the green
        self._over = False                      # green flag seen, still PARADE LAPS
        self.reset()

    def reset(self) -> None:
        self.zone = 0                  # 0 = no formation lap, else 4 .. 1
        self.to_go: Optional[float] = None      # leader's metres to the line
        self.grid = Grid()
        self._no_free = False
        self._otg_seen = False
        self._speed = Speed()
        self._pace: deque = deque(maxlen=1500)  # (t, km/h) while on track
        self._gap_t: dict[int, float] = {}      # last time with a gap ahead
        self._pace_seen = False
        self._gone: Optional[float] = None
        self.ref: Optional[float] = None        # zone 1 reference
        self._open: dict[int, dict] = {}        # speeding
        self._pos: dict[tuple, dict] = {}       # places
        self._cases: list[dict] = []            # every record of this start
        self._no_green = False                  # the green flag was off before
        self.low: Optional[float] = None        # zone 1: its slowest at the end
        self._told_noref = False
        self._told_lost: set = set()
        self._slots: dict[int, tuple] = {}      # iRacing's own row / line

    # -- main entry ---------------------------------------------------------

    def update(self, state, rules: dict, cars: list) -> list[dict]:
        """``cars`` = the cars on the track (not in the pits)."""
        t = state.session_time
        parade = state.session_state == "PARADE LAPS"
        green = bool(int(getattr(state, "flags_raw", 0) or 0) & GREEN)
        flag = parade and green and self._no_green
        if not parade or flag or self._over:
            out = []
            if self.zone:
                out = self._close_all(state, rules) + self._places_end(state, rules)
                if flag or state.session_state == "RACING":
                    out += self._judge(state, rules)
                    out.append({"type": "formation_points",
                                "auto": rules["fl_mode"] == "auto"})
                    if rules["fl_mode"] == "warn" and self._cases:
                        self._due = {"t": t + WARN_AFTER_S, "num": state.session_num,
                                     "recs": self._by_car(self._cases)}
                self.reset()
            self._over = parade
            return out + self._warnings(state, rules)
        self._due = None
        out: list[dict] = []
        length = float(state.session_length_km or 0) * 1000.0
        by_idx = {c.car_idx: c for c in cars if c.lap_dist_pct >= 0}
        pcts = {i: c.lap_dist_pct for i, c in by_idx.items()}
        if length <= 0 or not pcts:
            return out
        begins = not self.zone
        if begins:
            self.reset()
            self.zone = 4
            self.grid.capture(pcts, length)
        self._no_green = self._no_green or not green
        self.grid.move(pcts)

        # the pace car
        pace = float(getattr(state, "pace_car_prog", -1.0))
        on_track = pace >= 0 and not getattr(state, "pace_car_pit", False)
        if on_track:
            v = self._speed.add("pace", t, pace, length)
            if v is not None:
                self._pace.append((t, v))
            self._pace_seen, self._gone = True, None
        elif self._gone is None:
            self._gone = t
        is_in = self._pace_seen and not on_track and t - self._gone >= GONE_S

        # the zone
        last_lap = self._last_lap(state)
        self._distance(self.grid.front(pcts), length, last_lap, on_track)
        if begins:
            self._no_free = self.to_go - rules["fl_zone3_m"] < rules["fl_free_m"]
            out.append({"type": "formation_begin", "to_go": self.to_go,
                        "grid": self.grid.ok, "last_lap": last_lap,
                        "free": not self._no_free})
        want = self._want(rules) if last_lap else 4
        if self.zone != 1 and want < self.zone:
            out += self._close_all(state, rules)
            self.zone = want
            what = "build" if want == 3 else "keep"
            out.append({"type": "formation", "what": what, "zone": want,
                        "to_go": self.to_go,
                        "text": str(rules[f"fl_{what}_text"] or "").strip()})
            if want == 2 and self.grid.ok:
                self._told_lost.update(self.grid.lost)
                out += [{"type": "formation_lost", "car": state.cars[i],
                         "why": why} for i, why in self.grid.lost.items()
                        if i in state.cars]
        if self.zone in (3, 2) and is_in:
            out += self._close_all(state, rules)
            self.zone = 1
            self.ref = self._leaving_speed(rules, t)
            self.low = self._slowest(rules, t)
            out.append({"type": "formation_start", "ref": self.ref,
                        "to_go": self.to_go})

        # speeds
        ref = self._reference(rules, t)
        low = self.low if self.zone == 1 else self._slowest(rules, t)
        if self.zone in (3, 2) and ref is None and not self._told_noref \
                and not on_track:
            self._told_noref = True
            out.append({"type": "formation_noref"})
        speeds = {i: self._speed.add(i, t, c.lap_dist_pct, length)
                  for i, c in by_idx.items()}
        lead = self.grid.leader(pcts)
        behind = {i: max(0.0, self.grid.ahead(lead, i)) for i in pcts}
        own = {i: self._own_zone(self.to_go + self.grid.ahead(lead, i), rules)
               if last_lap else 4 for i in pcts}
        for i in pcts:
            if self._gap(i, pcts) > CLOSE_UP_M:
                self._gap_t[i] = t
        for i, c in by_idx.items():
            v = speeds[i]
            if own[i] not in (2, 1) or ref is None:
                out += self._close(i, state, rules)
                continue
            top, least = self._for_car(rules, t, behind[i], ref, low)
            if v is None:
                out += self._close(i, state, rules)
                continue
            tol = self._tolerance(rules)
            bad = "speed" if v > top + tol and not self._may_be_fast(
                i, speeds, top + tol, t) else ""
            if least is not None and v < least - tol and i not in self.grid.lost \
                    and not self._held_up(i, speeds, least - tol):
                bad = "slow"
            out += self._check(c, v, bad, top if bad != "slow" else least, tol, t,
                               state, rules, own[i])
        for idx in [i for i in self._open if i not in by_idx]:
            out += self._close(idx, state, rules)

        # places
        for i, why in self.grid.update(t, pcts, speeds, ref, self.zone):
            if self._open.get(i, {}).get("kind") == "slow":
                del self._open[i]       # lost his place, that is not "too slow"
            if why[:3] != "von":        # he spun: those going past did no wrong
                for k in [k for k, o in self._pos.items()
                          if o["other"] == i and t - o["t"] < 5.0]:
                    del self._pos[k]
            if self.zone in (2, 1) and i in state.cars and self.grid.ok \
                    and i not in self._told_lost:
                self._told_lost.add(i)
                out.append({"type": "formation_lost", "car": state.cars[i],
                            "why": why})
        out += self._places(pcts, by_idx, t, state, rules, own)
        out += self._iracing_slots(cars)
        return out

    def _distance(self, front: Optional[float], length: float,
                  last_lap: bool, on_track: bool) -> None:
        if front is None:
            return
        rem = (1.0 - front) % 1.0 * length
        if self.to_go is None:
            self.to_go = rem + (length if rem < GRID_AT_LINE_M else 0.0)
        else:
            self.to_go = rem + round((self.to_go - rem) / length) * length
        # over the line and no green: one more pace lap
        if self.zone != 1 and on_track \
                and self.to_go < (-300.0 if last_lap else 0.0):
            self.to_go += length
            self.zone, self._no_free = 4, False

    def _want(self, rules: dict) -> int:
        if self.to_go <= rules["fl_zone2_m"]:
            return 2
        return 3 if self._no_free or self.to_go <= rules["fl_zone3_m"] else 4

    def _own_zone(self, to_go: float, rules: dict) -> int:
        """2 or 1 = this car is checked; 3 = not yet."""
        return 3 if to_go > rules["fl_zone2_m"] else 1 if self.zone == 1 else 2

    def _last_lap(self, state) -> bool:
        """iRacing flies one-to-green on the last pace lap.  Never seen =
        it is not sent: every pace lap counts."""
        if int(getattr(state, "flags_raw", 0) or 0) & ONE_TO_GREEN:
            self._otg_seen = True
            return True
        return not self._otg_seen

    def _iracing_slots(self, cars: list) -> list[dict]:
        """iRacing's own row / line per car (CarIdxPaceRow / PaceLine): does it
        move cars up when one drops out?  Only for the log."""
        now = {c.car_idx: (c.pace_row, c.pace_line) for c in cars
               if getattr(c, "pace_row", -1) >= 0}
        if not now:
            return []
        if not self._slots:
            self._slots = now
            return [{"type": "formation_slots", "moved": [], "n": len(now)}]
        moved = [(c, self._slots[c.car_idx], now[c.car_idx]) for c in cars
                 if c.car_idx in now and c.car_idx in self._slots
                 and now[c.car_idx] != self._slots[c.car_idx]]
        self._slots.update(now)
        return [{"type": "formation_slots", "moved": moved, "n": len(now)}] \
            if moved else []

    # -- the speed that counts -------------------------------------------------

    def _reference(self, rules: dict, t: float) -> Optional[float]:
        if rules["fl_pace_kmh"] > 0:
            return float(rules["fl_pace_kmh"])
        if self.zone == 1:
            return self.ref
        # the field repeats what the pace car did a moment ago: its best speed
        # of the last seconds, in the drivers' favour
        vals = [v for (ts, v) in self._pace if t - ts <= REF_S]
        return max(vals) if vals else None

    def _leaving_speed(self, rules: dict, t: float) -> Optional[float]:
        if rules["fl_pace_kmh"] > 0:
            return float(rules["fl_pace_kmh"])
        # upper end, not the average: it may brake for its pit entry
        vals = sorted(v for (ts, v) in self._pace if t - ts <= REF_LEAVE_S)
        return vals[int(0.9 * (len(vals) - 1))] if vals else None

    def _slowest(self, rules: dict, t: float) -> Optional[float]:
        if rules["fl_pace_kmh"] > 0:
            return float(rules["fl_pace_kmh"])
        return min((v for (ts, v) in self._pace if t - ts <= LOW_S), default=None)

    def _for_car(self, rules: dict, t: float, behind: float, ref: float,
                 low: Optional[float]) -> tuple:
        """(fastest, slowest) that count for a car ``behind`` metres after the
        leader: it is where the pace car was that much earlier."""
        if rules["fl_pace_kmh"] > 0 or ref <= 0:
            return ref, low
        lag = min(LAG_MAX_S, behind / (ref / 3.6))
        top = [v for (ts, v) in self._pace if t - ts <= REF_S + lag]
        least = [v for (ts, v) in self._pace if t - ts <= LOW_S + lag]
        return max([ref] + top), min(([] if low is None else [low]) + least,
                                     default=None)

    def _gap(self, i: int, pcts: dict) -> float:
        """Metres to the next car ahead (0 = nobody ahead)."""
        return min((d for d in (self.grid.ahead(x, i) for x in pcts
                                if x not in self.grid.lost) if d > LEVEL_M),
                   default=0.0)

    def _may_be_fast(self, i: int, speeds: dict, most: float, t: float) -> bool:
        return t - self._gap_t.get(i, -1e9) <= CLOSE_UP_S or any(
            v is not None and v > most
            and LEVEL_M < self.grid.ahead(x, i) <= HELD_UP_M
            for x, v in speeds.items() if x != i)

    def _held_up(self, i: int, speeds: dict, least: float) -> bool:
        return any(v is not None and v < least and x != i
                   and LEVEL_M < self.grid.ahead(x, i) <= HELD_UP_M
                   for x, v in speeds.items())

    # -- violations ------------------------------------------------------------

    def _tolerance(self, rules: dict) -> float:
        return float(rules["fl_start_tol_kmh" if self.zone == 1 else "fl_tol_kmh"])

    def _check(self, car, v: float, bad: str, ref: float, tol: float, t: float,
               state, rules: dict, zone: int) -> list[dict]:
        """``bad`` = "speed" (too fast) | "slow" | "" (fine)."""
        out, o = [], self._open.get(car.car_idx)
        if o is not None and o["kind"] != bad:
            out, o = self._close(car.car_idx, state, rules), None
        if not bad:
            return out
        sign = 1 if bad == "speed" else -1
        over = sign * (v - ref)
        if o is None:
            o = self._open[car.car_idx] = {
                "car": car, "kind": bad, "zone": zone, "t": t, "end": t,
                "wall": time.time(), "pct": car.lap_dist_pct * 100,
                "max": v, "over": over, "ref": ref, "tol": tol, "sign": sign}
        o["end"] = t
        if over > o["over"]:
            o["over"], o["ref"], o["max"] = over, ref, v
        return out

    def _close(self, idx: int, state, rules: dict) -> list[dict]:
        o = self._open.pop(idx, None)
        if o is None:
            return []
        secs = o["end"] - o["t"]
        if secs <= rules["fl_min_s"]:
            return []
        car = o["car"]
        rec = {"kind": o["kind"], "session_num": state.session_num,
               "track": state.session_track,
               "car_idx": idx, "number": car.number, "driver": car.driver,
               "zone": o["zone"], "t": round(o["t"], 2), "wall": o["wall"],
               "pct": round(o["pct"], 1), "secs": round(secs, 1),
               "max": round(o["max"], 1), "ref": round(o["ref"], 1),
               "limit": round(o["ref"] + o["sign"] * o["tol"], 1),
               "over": round(o["over"], 1), "rule": "drive_through", "given": ""}
        self._cases.append(rec)
        return [{"type": "formation_rec", "rec": rec, "car": car}]

    def _close_all(self, state, rules: dict) -> list[dict]:
        out = []
        for idx in list(self._open):
            out += self._close(idx, state, rules)
        return out

    # -- places ----------------------------------------------------------------

    def _places(self, pcts: dict, by_idx: dict, t: float, state,
                rules: dict, own: dict) -> list[dict]:
        now = {k: b for k, b in self.grid.offences(pcts).items()
               if own[k[0]] in (2, 1)}
        for key, other in now.items():
            o = self._pos.setdefault(key, {
                "car": by_idx[key[0]], "other": other, "zone": own[key[0]],
                "t": t, "wall": time.time(), "pct": pcts[key[0]] * 100})
            o["end"] = t
        out = []
        for key in [k for k in self._pos if k not in now]:
            out += self._place_end(key, state, rules)
        return out

    def _place_end(self, key: tuple, state, rules: dict) -> list[dict]:
        o = self._pos.pop(key)
        secs, kind = o["end"] - o["t"], key[1]
        if secs <= (CLOSE_S if kind == "close" else rules["fl_min_s"]):
            return []
        car, other = o["car"], state.cars.get(o["other"])
        rec = {"kind": kind, "session_num": state.session_num,
               "track": state.session_track, "car_idx": car.car_idx,
               "number": car.number, "driver": car.driver, "zone": o["zone"],
               "t": round(o["t"], 2), "wall": o["wall"],
               "pct": round(o["pct"], 1), "secs": round(secs, 1),
               "other": f"#{other.number} {other.driver}" if other else "",
               "rule": "drive_through", "given": ""}
        self._cases.append(rec)
        return [{"type": "formation_rec", "rec": rec, "car": car}]

    def _places_end(self, state, rules: dict) -> list[dict]:
        out = []
        for key in list(self._pos):
            out += self._place_end(key, state, rules)
        return out

    @staticmethod
    def _by_car(cases: list) -> dict[int, list]:
        """Per car its worst speed case and its first case of a wrong place."""
        out: dict[int, dict] = {}
        for rec in cases:
            c = out.setdefault(rec["car_idx"], {})
            what = "speed" if rec["kind"] in ("speed", "slow") else "place"
            if what not in c or (what == "speed" and rec["over"] > c[what]["over"]):
                c[what] = rec
        return {i: [c[k] for k in ("speed", "place") if k in c]
                for i, c in out.items()}

    def _warnings(self, state, rules: dict) -> list[dict]:
        d = self._due
        if d is None:
            return []
        if state.session_state not in ("RACING", "PARADE LAPS") \
                or state.session_num != d["num"] \
                or rules["fl_mode"] != "warn":
            self._due = None
            return []
        if state.session_time < d["t"]:
            return []
        self._due = None
        cars = [(state.cars[i], recs) for i, recs in d["recs"].items()
                if i in state.cars]
        return [{"type": "formation_warn", "cars": cars}] if cars else []

    def _judge(self, state, rules: dict) -> list[dict]:
        """At the green: ONE drive through per car."""
        return [{"type": "formation_penalty", "recs": recs, "car": state.cars[idx],
                 "auto": rules["fl_mode"] == "auto"}
                for idx, recs in self._by_car(self._cases).items()
                if idx in state.cars]


# -- report --------------------------------------------------------------------

KIND_NAME = {"speed": "Zu schnell", "slow": "Zu langsam", "overtake": "Ueberholt",
             "close": "Aufgeschlossen (leerer Platz)"}


def what(rec: dict) -> str:
    """The case in one piece, English (chat of an international field)."""
    if rec["kind"] in ("speed", "slow"):
        return (f"ZONE {rec['zone']} {rec['max']:.0f} KM/H "
                f"({'MAX' if rec['kind'] == 'speed' else 'MIN'} {rec['limit']:.0f})")
    other = (str(rec.get("other") or "").split() or ["ANOTHER CAR"])[0]
    return f"ZONE {rec['zone']} " + (
        f"OVERTOOK {other}" if rec["kind"] == "overtake"
        else f"LEVEL WITH {other}, OUT OF POSITION")


def rule_text(rec: dict) -> str:
    # cat1 / stop_go only in races saved before 0.1.57
    return {"drive_through": "Drive Through", "cat1": "Kategorie 1",
            "stop_go": "Stop & Go"}.get(rec.get("rule", ""), "nur protokolliert")


OFFENCES = ("cat1", "drive_through", "stop_go")   # what is punished


def points(records: list, session_num: int, each: int, most: int) -> list[dict]:
    """Penalty points of one race: ``each`` per offence, at most ``most`` per
    driver.  Also writes them into the records (for the CSV)."""
    cars: dict[int, dict] = {}
    for r in sorted(records, key=lambda r: r.get("t", 0)):
        if r.get("session_num") != session_num or r.get("rule") not in OFFENCES:
            continue
        c = cars.setdefault(r["car_idx"], {
            "car_idx": r["car_idx"], "number": r["number"], "driver": r["driver"],
            "cust_id": int(r.get("cust_id") or 0), "points": 0, "what": []})
        r["points"] = max(0, min(each, most - c["points"]))
        c["points"] += r["points"]
        c["what"].append(f"Zone {r['zone']}: " + (
            f"{r['max']:.0f} km/h statt {'max.' if r['kind'] == 'speed' else 'min.'} "
            f"{r['limit']:.0f}" if r["kind"] in ("speed", "slow")
            else f"{KIND_NAME[r['kind']]} {r.get('other', '')}".strip()))
    out = [c for c in cars.values() if c["points"] > 0]
    for c in out:
        n = len(c["what"])
        c["reason"] = (f"Startzonen, {n} Verstoss" if n == 1 else
                       f"Startzonen, {n} Verstoesse") + " (" + "; ".join(c.pop("what")) + ")"
        c["reason"] = c["reason"].replace("Verstoss", "Verstoß").replace("Verstoesse", "Verstöße")
    return out


def clock(secs: float) -> str:
    s = max(0.0, float(secs or 0))
    return f"{int(s // 3600)}:{int(s // 60) % 60:02d}:{s % 60:04.1f}"


def _num(v) -> str:
    if v is None:
        return ""
    return f"{float(v or 0):.1f}".replace(".", ",")      # German Excel


def _cell(v) -> str:
    v = str(v or "")
    return "'" + v if v[:1] in "=+-@" else v    # a name is never a formula


def report_csv(records: list) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["Strecke", "Session-Nr", "Startnummer", "Fahrer", "Zone",
                "Verstoss", "Betroffenes Auto",
                "Beginn (Uhrzeit)", "Beginn (Sessionzeit)", "Streckenposition %",
                "Pace-Car km/h", "Limit km/h", "Tempo km/h", "Abweichung km/h",
                "Dauer s", "Strafe laut Regel", "Ausgesprochen",
                "Strafpunkte"])
    for r in sorted(records, key=lambda r: (r.get("session_num", 0), r.get("t", 0))):
        w.writerow([_cell(r.get("track")), r.get("session_num", ""),
                    _cell(r.get("number")), _cell(r.get("driver")),
                    ZONE_NAME.get(r.get("zone"), ""), KIND_NAME.get(r.get("kind"), ""),
                    _cell(r.get("other")),
                    time.strftime("%d.%m.%Y %H:%M:%S",
                                  time.localtime(r.get("wall", 0))),
                    clock(r.get("t")), _num(r.get("pct")), _num(r.get("ref")),
                    _num(r.get("limit")), _num(r.get("max")), _num(r.get("over")), _num(r.get("secs")),
                    rule_text(r), r.get("given", ""), r.get("points", "")])
    return "\ufeff" + buf.getvalue()
