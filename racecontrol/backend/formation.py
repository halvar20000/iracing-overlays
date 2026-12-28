"""Formation lap + rolling start in four zones (0.1.48, league rulebook, single
class; zones agreed 2026-12-28).

The zones count BACKWARDS in metres to the start/finish line and begin for the
whole field when the LEADER gets there - so a shortened formation lap (Le Mans,
Motegi, Monza: the grid is far round the lap) works like a full one:

  4  the rest           single file, speed free, warm the tyres.  Left out when
                        it would be shorter than ``fl_free_m`` (800 m)
  3  ``fl_zone3_m``     "Build grid formation"; > ``fl_over_kmh`` (20) above the
     (1500 m)           pace car = category 1
  2  ``fl_zone2_m``     "Keep grid formation": place and speed; > +5 km/h logged,
     (750 m)            > +20 category 1
  1  pace car is in     until the green: > +1 km/h for > 1 s = drive through,
                        > +20 km/h = stop & go 20 s

Places: the grid is read from the standing field at the start of the formation
lap (pairs every 8 - 10 m, checked on 13 race logs) -> a ROW per car.  Watched
in zones 2 + 1:
  overtake  ahead of a car that starts from a row further up
  close     level with a car of a row further up that has an empty place
A car that spins, stops, pits or is passed by two others has LOST its place: it
stays empty.  The driver may take it back until zone 1 begins, afterwards he
belongs to the end of the field.  Left / right lane and distances are not judged.

``fl_mode`` "sim" (default) = everything only in the log, nothing goes to the
drivers; "messages" = the two RC messages are sent; "auto" = and the zone 1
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
REF_S = 8.0               # zones 3 + 2: the pace car's best of the last ... s
REF_LEAVE_S = 15.0        # zone 1: its speed in the last ... s on the track
SG_HOLD_S = 0.3           # > 20 km/h must be seen this long (not one sample)
GONE_S = 0.5              # pace car off the track this long = it is in
ONE_TO_GREEN = 0x200      # SessionFlags: this is the last pace lap
GRID_AT_LINE_M = 500.0    # leader this close before the line = a full lap to go
LEVEL_M = 5.0             # a car length: further ahead = in front, less = level
CLOSE_S = 2.0             # level with the row ahead this long
SLOW = 0.25               # below a quarter of the pace car's speed (in a tight
SLOW_S = 1.0              # bend the whole field drops to half) = place lost
GROUP_M = 100.0           # a car this far from the others is not on the grid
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
        cars = [i for i in pcts if i in self.rows and i not in self.lost] \
            or [i for i in pcts if i in self.rows]
        if not cars:
            return None
        top = min(self.rows[i] for i in cars)
        return pcts[max((i for i in cars if self.rows[i] == top),
                        key=lambda i: self._m.get(i, -1e9))]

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
        self.reset()

    def reset(self) -> None:
        self.zone = 0                  # 0 = no formation lap, else 4 .. 1
        self.to_go: Optional[float] = None      # leader's metres to the line
        self.grid = Grid()
        self._no_free = False
        self._otg_seen = False
        self._speed = Speed()
        self._pace: deque = deque(maxlen=400)   # (t, km/h) while on track
        self._pace_seen = False
        self._gone: Optional[float] = None
        self.ref: Optional[float] = None        # zone 1 reference
        self._open: dict[int, dict] = {}        # speeding
        self._pos: dict[tuple, dict] = {}       # places
        self._start: list[dict] = []            # zone 1 speeding records
        self._told_noref = False
        self._told_lost: set = set()
        self._slots: dict[int, tuple] = {}      # iRacing's own row / line

    # -- main entry ---------------------------------------------------------

    def update(self, state, rules: dict, cars: list) -> list[dict]:
        """``cars`` = the cars on the track (not in the pits)."""
        t = state.session_time
        if state.session_state != "PARADE LAPS":
            out = []
            if self.zone:
                out = self._close_all(state, rules) + self._places_end(state, rules)
                if state.session_state == "RACING":
                    out += self._judge(state, rules)
                    out.append({"type": "formation_points",
                                "auto": rules["fl_mode"] == "auto"})
                self.reset()
            return out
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
            out.append({"type": "formation_start", "ref": self.ref,
                        "to_go": self.to_go})

        # speeds
        ref = self._reference(rules, t)
        if self.zone in (3, 2) and ref is None and not self._told_noref \
                and not on_track:
            self._told_noref = True
            out.append({"type": "formation_noref"})
        speeds = {}
        for i, c in by_idx.items():
            v = speeds[i] = self._speed.add(i, t, c.lap_dist_pct, length)
            if self.zone == 4 or ref is None:
                continue
            if v is None:
                out += self._close(i, state, rules)
                continue
            out += self._check(c, v, ref, t, state, rules)
        for idx in [i for i in self._open if i not in by_idx]:
            out += self._close(idx, state, rules)

        # places
        for i, why in self.grid.update(t, pcts, speeds, ref, self.zone):
            if why[:3] != "von":        # he spun: those going past did no wrong
                for k in [k for k, o in self._pos.items()
                          if o["other"] == i and t - o["t"] < 5.0]:
                    del self._pos[k]
            if self.zone in (2, 1) and i in state.cars and self.grid.ok \
                    and i not in self._told_lost:
                self._told_lost.add(i)
                out.append({"type": "formation_lost", "car": state.cars[i],
                            "why": why})
        if self.zone in (2, 1):
            out += self._places(pcts, by_idx, t, state, rules)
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

    # -- violations ------------------------------------------------------------

    def _tolerance(self, rules: dict) -> float:
        return float({3: rules["fl_over_kmh"], 2: rules["fl_tol_kmh"],
                      1: rules["fl_start_tol_kmh"]}[self.zone])

    def _check(self, car, v: float, ref: float, t: float, state,
               rules: dict) -> list[dict]:
        o = self._open.get(car.car_idx)
        if v <= ref + self._tolerance(rules):
            return self._close(car.car_idx, state, rules) if o else []
        if o is None:
            o = self._open[car.car_idx] = {
                "car": car, "zone": self.zone, "t": t, "end": t,
                "wall": time.time(), "pct": car.lap_dist_pct * 100,
                "max": v, "over": v - ref, "ref": ref,
                "tol": self._tolerance(rules), "high_since": None,
                "high": False}
        o["end"] = t
        o["max"] = max(o["max"], v)
        if v - ref > o["over"]:
            o["over"], o["ref"] = v - ref, ref
        if v > ref + rules["fl_over_kmh"]:
            if o["high_since"] is None:
                o["high_since"] = t
            o["high"] = o["high"] or t - o["high_since"] >= SG_HOLD_S
        else:
            o["high_since"] = None
        return []

    def _close(self, idx: int, state, rules: dict) -> list[dict]:
        o = self._open.pop(idx, None)
        if o is None:
            return []
        secs = o["end"] - o["t"]
        if not (o["high"] or secs > rules["fl_min_s"]):
            return []
        car, zone = o["car"], o["zone"]
        if zone == 1:
            rule = "stop_go" if o["high"] else "drive_through"
        else:
            rule = "cat1" if o["high"] else ""
        rec = {"kind": "speed", "session_num": state.session_num,
               "track": state.session_track,
               "car_idx": idx, "number": car.number, "driver": car.driver,
               "zone": zone, "t": round(o["t"], 2), "wall": o["wall"],
               "pct": round(o["pct"], 1), "secs": round(secs, 1),
               "max": round(o["max"], 1), "ref": round(o["ref"], 1),
               "limit": round(o["ref"] + o["tol"], 1),
               "over": round(o["over"], 1), "rule": rule, "given": ""}
        if zone == 1:
            self._start.append(rec)
        return [{"type": "formation_rec", "rec": rec, "car": car}]

    def _close_all(self, state, rules: dict) -> list[dict]:
        out = []
        for idx in list(self._open):
            out += self._close(idx, state, rules)
        return out

    # -- places ----------------------------------------------------------------

    def _places(self, pcts: dict, by_idx: dict, t: float, state,
                rules: dict) -> list[dict]:
        now = self.grid.offences(pcts)
        for key, other in now.items():
            o = self._pos.setdefault(key, {
                "car": by_idx[key[0]], "other": other, "zone": self.zone,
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
               "rule": "", "given": ""}
        return [{"type": "formation_rec", "rec": rec, "car": car}]

    def _places_end(self, state, rules: dict) -> list[dict]:
        out = []
        for key in list(self._pos):
            out += self._place_end(key, state, rules)
        return out

    def _judge(self, state, rules: dict) -> list[dict]:
        """At the green: ONE penalty per car, the hardest it has earned."""
        worst: dict[int, dict] = {}
        for rec in self._start:
            w = worst.get(rec["car_idx"])
            if w is None or (rec["rule"] == "stop_go", rec["over"]) > (
                    w["rule"] == "stop_go", w["over"]):
                worst[rec["car_idx"]] = rec
        return [{"type": "formation_penalty", "rec": rec,
                 "car": state.cars.get(idx), "auto": rules["fl_mode"] == "auto",
                 "sec": rules["fl_sg_s"]}
                for idx, rec in worst.items() if state.cars.get(idx)]


# -- report --------------------------------------------------------------------

KIND_NAME = {"speed": "Zu schnell", "overtake": "Ueberholt",
             "close": "Aufgeschlossen (leerer Platz)"}


def rule_text(rec: dict, sg_s: int = 20) -> str:
    if rec.get("kind") in ("overtake", "close"):
        return "nur protokolliert"
    return {"cat1": "Kategorie 1", "drive_through": "Drive Through",
            "stop_go": f"Stop & Go {sg_s} s"}.get(
                rec.get("rule", ""), "ausserhalb der Toleranz")


OFFENCES = ("cat1", "drive_through", "stop_go")   # what the rulebook punishes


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
        c["what"].append(f"Zone {r['zone']}: {r['max']:.0f} km/h statt {r['limit']:.0f}")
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


def report_csv(records: list, sg_s: int = 20) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["Strecke", "Session-Nr", "Startnummer", "Fahrer", "Zone",
                "Verstoss", "Betroffenes Auto",
                "Beginn (Uhrzeit)", "Beginn (Sessionzeit)", "Streckenposition %",
                "Pace-Car km/h", "Limit km/h", "Max km/h", "Zu schnell km/h",
                "Dauer s", "Strafe laut Reglement", "Ausgesprochen",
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
                    rule_text(r, sg_s), r.get("given", ""), r.get("points", "")])
    return "\ufeff" + buf.getvalue()
