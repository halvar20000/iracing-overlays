"""
highlights.py — picks the scenes of a highlight video from a race log.

Pure logic, no SDK / OBS / Flask: give it the events of a race log written
by iracing_race_logger.py, get back a short list of scenes (3-5 min in
total) with SessionTime start / end, the car the camera follows and why.
highlight_runner.py then plays them from the iRacing replay and records
them with OBS.

Scene kinds (German titles for the title card / commentary):
  grid       the starting grid graphic (OBS source, iracing_grid.py = quali
             result) over the last seconds of the pace lap, running straight
             into the start                                       (always)
  start      the green flag, following the leader             (always)
  caution    the full-course yellow coming out                 (always)
  restart    the green after a caution                         (always)
  finish     the winner's last metres and the line             (always)
  class_finish  the AM class winner crossing the line (Pro/Am fields)
  pass       a position change at the front: lead, podium, class lead —
             derived from the per-second `pos` events (lap + CarIdxLapDistPct
             of every car), not from the lap events (those only know the
             order at the S/F line)
  contact / spin   from `incident` events — without the false "moved
             backwards ~75 % of lap" spins every pit exit produced before
             the dashboard fix of 2026-10-21 (an incident of a car right
             after its own `pit` exit is dropped), and without the pace car
  fastest    the last stretch of the session's fastest lap
  dotd       Driver of the Day — his best overtake, else a few seconds of him

Selection: the four "always" scenes first, then the rest by priority while
the total stays under the budget (default 240 s), at most MAX_PASSES passes
and MAX_INCIDENTS incidents, no overlaps (an overlapping scene is merged
into its neighbour when the result stays short, else dropped). Output is
chronological — except the Driver of the Day, announced right before the finish.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_BUDGET_S = 240.0
MIN_BUDGET_S, MAX_BUDGET_S = 60.0, 600.0
MAX_PASSES = 5
MAX_INCIDENTS = 8           # Thomas 2026-12-23: more crashes, fewer / only important passes (was 4)
IMPORTANT_PASS_PRIO = 62    # passes below (P4+ overall, not top 3 in a class) stay out of the reel

# scene windows: seconds before / after the moment
WIN = {
    "grid":    (8.0 + 20.0, -8.0),    # 20 s of pace lap, ends where "start" begins: the grid
                                       # page holds the first places 10 s, then scrolls
    "start":   (8.0, 30.0),
    "caution": (4.0, 10.0),
    "restart": (12.0, 18.0),
    "finish":  (25.0, 5.0),
    "class_finish": (12.0, 4.0),
    "pass":    (12.0, 6.0),
    "contact": (8.0, 6.0),
    "spin":    (8.0, 6.0),
    "fastest": (22.0, 2.0),
    "dotd":    (12.0, 6.0),
    "quali_lap": (0.0, 0.0),          # set per lap: the whole flying lap (+ QUALI_PRE_S / QUALI_POST_S)
}
QUALI_TOP = 3               # qualifying highlights: the best N laps, P3 -> pole
QUALI_PRE_S, QUALI_POST_S = 2.0, 3.0
QUALI_SHOW_S = 30.0         # only the END of each quali lap (Thomas 2026-12-23: whole laps too long)
CROWD_S, CROWD_PENALTY = 180.0, 12   # spread the reel over the race
START_CRASH_S = 60.0
LEADER_CRASH_BONUS = 60
HEAVY_CRASH_BONUS = 10      # contact + spin of the same car
LEADER_BEFORE_BONUS = 30    # the car led the race earlier (a protagonist crashing)     # beats the per-car penalty and every pass        # a contact this soon after the green = "Startunfall"
MUST_KEEP_S = 15.0          # a must scene cut short by an incident keeps at least this
MERGE_MAX_S = 36.0          # an overlap is merged only if the union stays this short

PIT_EXIT_FALSE_SPIN_S = 20.0   # "moved backwards" this soon after a pit exit = pit-lane artefact
PASS_HOLD_S = 5.0           # the new order must hold this long
PASS_MAX_GAP_LAPS = 0.03    # cars this close (in laps) at the swap (~120 m at Indy)
PASS_CHURN_S = 15.0         # A passes B, B re-passes A within this -> neither counts
PASS_PIT_GUARD_S = 30.0     # no pass while either car was in the pits around it
INCIDENT_GROUP_S = 4.0      # incidents this close = one scene (multi-car contact)
MOMENT_BACK_S = 25.0        # a late-reported incident ("stopped on track"): look this far back
MOMENT_SPEED_SHARE = 0.6    # ... for the last second the car ran at this share of its pace
CONTACT_NEAR_LAPS = 0.012   # off track in the same second this close (~45 m) = they touched

KIND_TITLE = {
    "grid": "Startaufstellung",
    "start": "Der Start",
    "caution": "Gelbphase",
    "restart": "Restart",
    "finish": "Zieleinlauf",
    "class_finish": "Klassensieg",
    "pass": "Überholmanöver",
    "contact": "Kontakt",
    "spin": "Dreher",
    "fastest": "Schnellste Runde",
    "dotd": "Fahrer des Tages",
    "quali_lap": "Qualifying",
}


# ---------------------------------------------------------------- loading
def load_log(path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def proam_by_name(cache_path="proam_cache.json") -> dict:
    """{name casefold: 'PRO'/'AM'} from cls_proam's cache (CLS WCT standings)."""
    try:
        body = json.loads(Path(cache_path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    out = {}
    for s in body.get("standings") or []:
        cls = (s.get("proAmClass") or "").upper()
        if cls in ("PRO", "AM") and s.get("name"):
            out[s["name"].casefold()] = cls
    return out


def classes_for(drivers: list[dict], by_name: dict) -> dict:
    """{car_idx: 'PRO'/'AM'} — only when the field IS that league's field
    (same thresholds as cls_proam: >= 3 drivers and >= 50 % on the roster)."""
    hits = {}
    for d in drivers:
        c = by_name.get((d.get("name") or "").casefold())
        if c:
            hits[d["car_idx"]] = c
    if len(hits) >= 3 and len(hits) >= 0.5 * max(1, len(drivers)):
        return hits
    return {}


def _car_family(car: str) -> str:
    """Class guess from the car name for logs without car_class (older logger)."""
    c = (car or "").upper()
    for key, fam in (("CUP", "Cup"), ("LMP", "LMP"), ("P217", "LMP"), ("GTP", "GTP"),
                     ("GT4", "GT4"), ("GTE", "GTE"), ("GT3", "GT3")):
        if key in c:
            return fam
    return car or ""


def fmt_t(t: float) -> str:
    t = max(0, int(round(t)))
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def _short(name: str) -> str:
    parts = (name or "").split()
    return parts[-1] if parts else (name or "")


# ---------------------------------------------------------------- race model
class Race:
    """Everything the picker needs, derived once from the events."""

    def __init__(self, events: list[dict], classes: dict | None = None):
        self.events = events
        self.start = next((e for e in events if e.get("type") == "session_start"), {}) or {}
        self.session_num = self.start.get("session_num")
        self.drivers = {d["car_idx"]: d for d in self.start.get("drivers") or []}
        self.classes = {int(k): v for k, v in (classes or {}).items()}
        # iRacing car classes: in a multiclass field passes count inside a class only
        self.car_class = {i: d.get("car_class") or _car_family(d.get("car")) for i, d in self.drivers.items()}
        self.multiclass = len(set(self.car_class.values())) > 1
        self.flags = [e for e in events if e.get("type") == "flag"]
        self.end = next((e for e in events if e.get("type") == "session_end"), None)
        self.dotd = next((e for e in events if e.get("type") == "driver_of_day" and e.get("ok")), None)
        self.laps = [e for e in events if e.get("type") == "lap"]
        self.green_t = self._first_green()
        self.cautions = self._cautions()
        self.pits = self._pits()
        self.incidents = self._incidents()
        self.offtracks = [e for e in events if e.get("type") == "incident"
                          and e.get("incident_type") == "off_track" and e.get("t_session") is not None]
        self.samples = self._progress()        # [(t, {idx: progress})]
        self.finish_t = self._finish_t()

    # -- names
    def name(self, idx) -> str:
        d = self.drivers.get(idx)
        return d.get("name") if d else f"#{idx}"

    def number(self, idx) -> str:
        d = self.drivers.get(idx)
        return str(d.get("car_number")) if d else ""

    # -- flags
    def _first_green(self):
        g = next((f["t_session"] for f in self.flags if f.get("flag") == "green"), None)
        if g is None:   # no green flag logged: first lap event with a position
            g = next((e["t_session"] for e in self.laps if e.get("position")), None)
        return g

    def _cautions(self) -> list[dict]:
        """[{t: caution out, one_to_green, green}] — green None if the race ended under it."""
        out, cur = [], None
        for f in self.flags:
            k, t = f.get("flag"), f.get("t_session")
            if k == "caution":
                if cur is None:
                    cur = {"t": t, "one_to_green": None, "green": None}
                    out.append(cur)
            elif k == "one_to_green" and cur is not None:
                cur["one_to_green"] = t
            elif k == "green" and cur is not None:
                cur["green"] = t
                cur = None
        return out

    def under_caution(self, t) -> bool:
        for c in self.cautions:
            if c["t"] <= t <= (c["green"] if c["green"] is not None else 1e12):
                return True
        return False

    # -- pits: [entry, exit] per car (the pit event is logged at the EXIT)
    def _pits(self) -> dict:
        out = {}
        for e in self.events:
            if e.get("type") == "pit":
                ex = float(e["t_session"])
                out.setdefault(e["car_idx"], []).append((ex - float(e.get("duration") or 0), ex))
        return out

    def in_pit_near(self, idx, t, before=PASS_PIT_GUARD_S, after=10.0) -> bool:
        for a, b in self.pits.get(idx, []):
            if a <= t + after and b >= t - before:
                return True
        return False

    def false_pit_spin(self, e) -> bool:
        """The pre-2026-10-21 detector reported every pit exit as 'moved backwards
        ~75 % of lap' (the pit lane crosses the S/F line). Drop those."""
        if "moved backwards" not in (e.get("details") or ""):
            return False
        t = float(e["t_session"])
        for a, b in self.pits.get(e["car_idx"], []):
            if a - 2.0 <= t <= b + PIT_EXIT_FALSE_SPIN_S:
                return True
        return False

    def _incidents(self) -> list[dict]:
        out = []
        for e in self.events:
            if e.get("type") != "incident":
                continue
            if e.get("incident_type") not in ("collision", "lost_control"):
                continue
            idx = e.get("car_idx")
            if idx not in self.drivers or "pace car" in (e.get("driver") or "").lower():
                continue
            if self.false_pit_spin(e):
                continue
            out.append(e)
        out.sort(key=lambda e: e["t_session"])
        return out

    # -- per-second running order from `pos` (+ lap events to resync)
    def _progress(self) -> list:
        """[(t, {idx: laps + pct})] from the green on.

        Laps are counted from the pct wrapping at the S/F line, NOT taken from
        the lap events: iRacing's lap counter does not count the start
        crossing (every car logs "lap 0" both on the pace lap and right after
        the green) and flips a tick before / after the pct near the line. At
        the green a car still behind the line (pct > 0.5) starts at lap -1.
        A car that skips the line (towed to the pits) is put back in step
        with its lap counter mid-lap, using the offset counter -> own count
        most cars show shortly after the start."""
        green = self.green_t
        if green is None:
            return []
        lap_events = {}
        for e in self.laps:
            if e.get("lap") is not None:
                lap_events.setdefault(e["car_idx"], []).append((e["t_session"], e["lap"]))
        ptr = {k: 0 for k in lap_events}
        cur_lap, laps, last = {}, {}, {}
        offset = None
        offset_votes = {}
        samples = []
        for e in self.events:
            if e.get("type") != "pos":
                continue
            t = float(e["t"])
            for idx, lst in lap_events.items():
                i = ptr[idx]
                while i < len(lst) and lst[i][0] <= t:
                    cur_lap[idx] = lst[i][1]
                    i += 1
                ptr[idx] = i
            if t < green:
                continue
            snap = {}
            for k, pct in (e.get("p") or {}).items():
                idx = int(k)
                if idx not in self.drivers or pct is None or pct < 0:
                    continue
                pct = float(pct)
                if idx not in laps:
                    laps[idx] = -1 if pct > 0.5 else 0
                else:
                    lp = last[idx]
                    if lp > 0.75 and pct < 0.25:
                        laps[idx] += 1
                    elif lp < 0.25 and pct > 0.75:
                        laps[idx] -= 1
                last[idx] = pct
                if 0.2 < pct < 0.8 and idx in cur_lap and cur_lap[idx] >= 0:
                    d = laps[idx] - cur_lap[idx]
                    if offset is None:
                        if green + 60 < t < green + 400:
                            offset_votes[d] = offset_votes.get(d, 0) + 1
                        elif t >= green + 400 and offset_votes:
                            offset = max(offset_votes, key=offset_votes.get)
                    elif d != offset:
                        laps[idx] = cur_lap[idx] + offset
                snap[idx] = laps[idx] + pct
            if snap and t >= green + 2.0:
                samples.append((t, snap))
        return samples

    def progress_at(self, idx, t):
        prog = None
        for st, s in self.samples:
            if st > t:
                break
            if idx in s:
                prog = s[idx]
        return prog

    def moment_of(self, idx, t) -> float:
        """When the incident reported at `t` really began: "stopped on track" is
        reported only after the car stood still for a while (Oschersleben R1:
        Andreas's spin after a contact at 239 s, reported at 258 s, the scene
        showed him driving off again — Thomas 2026-11-19). Walk back from t to
        the last second the car still ran at >= MOMENT_SPEED_SHARE of its
        normal pace; an off-track of the car shortly before = the moment."""
        pts = [(st, s[idx]) for st, s in self.samples if idx in s and t - MOMENT_BACK_S - 2 <= st <= t + 1]
        speeds = []
        for (a, pa), (b, pb) in zip(self.samples, self.samples[1:]):
            if idx in pa and idx in pb and b > a:
                v = (pb[idx] - pa[idx]) / (b - a)
                if v > 0:
                    speeds.append(v)
        m = t
        if len(pts) >= 3 and speeds:
            normal = sorted(speeds)[len(speeds) // 2]
            for (a, pa), (b, pb) in reversed(list(zip(pts, pts[1:]))):
                if b > t - 1.0:           # the report's own second: the car may roll off already
                    continue
                if (pb - pa) / (b - a) >= MOMENT_SPEED_SHARE * normal:
                    m = b if b < t else t
                    break
                if a < t - MOMENT_BACK_S:
                    break
        for e in self.offtracks:
            if e.get("car_idx") == idx and m - 4.0 <= e["t_session"] <= t:
                m = min(m, float(e["t_session"]))
        return m

    def contact_partners(self, idx, t) -> list:
        """Cars that went off track in the same second as `idx`, right beside it
        (iRacing gave both points at once = they touched)."""
        mine = self.progress_at(idx, t)
        out = []
        for e in self.offtracks:
            j = e.get("car_idx")
            if j == idx or j not in self.drivers or abs(e["t_session"] - t) > 1.0 or j in out:
                continue
            other = self.progress_at(j, t)
            if mine is not None and other is not None and abs(mine - other) <= CONTACT_NEAR_LAPS:
                out.append(j)
        return out

    def order_at(self, t) -> list:
        """Car idxs by progress at the sample nearest before t."""
        snap = None
        for st, s in self.samples:
            if st > t:
                break
            snap = s
        if snap is None:
            return []
        return sorted(snap, key=lambda i: -snap[i])

    def led_before(self, idx, t) -> bool:
        """Did this car lead the race (after the start settled) before t?"""
        if self.green_t is None:
            return False
        cache = getattr(self, "_leaders", None)
        if cache is None:
            cache = []
            tt = self.green_t + 30.0
            end = self.finish_t or (self.green_t + 4 * 3600)
            while tt < end:
                cache.append((tt, self.leader_at(tt)))
                tt += 10.0
            self._leaders = cache
        return any(c == idx for tt, c in cache if tt < t)

    def leader_at(self, t):
        o = self.order_at(t)
        return o[0] if o else None

    def class_rank(self, order: list, idx):
        c = self.classes.get(idx)
        if not c:
            return None
        r = 0
        for i in order:
            if self.classes.get(i) == c:
                r += 1
                if i == idx:
                    return r
        return None

    # -- finish
    def _finish_t(self):
        if not self.end or not self.end.get("final"):
            return None
        win = next((r for r in self.end["final"] if r.get("position") == 1), self.end["final"][0])
        return self.lap_end_time(win["car_idx"], win.get("laps_completed"))

    def lap_end_time(self, idx, lap_no):
        mine = [e for e in self.laps if e["car_idx"] == idx]
        hit = [e for e in mine if e.get("lap") == lap_no]
        if hit:
            return hit[0]["t_session"]
        racing = [e for e in mine if not e.get("on_pit")]
        return racing[-1]["t_session"] if racing else None

    def winners(self) -> list:
        """[(car_idx, class or None)] — overall winner, then the other class winner."""
        if not self.end:
            return []
        final = sorted(self.end.get("final") or [], key=lambda r: r.get("position") or 999)
        if not final:
            return []
        out = [(final[0]["car_idx"], self.classes.get(final[0]["car_idx"]))]
        seen = {out[0][1]}
        for r in final[1:]:
            c = self.classes.get(r["car_idx"])
            if c and c not in seen and (r.get("reason_out") or "Running") == "Running":
                out.append((r["car_idx"], c))
                seen.add(c)
        return out

    def last_t(self):
        return self.samples[-1][0] if self.samples else None


# ---------------------------------------------------------------- detectors
def find_passes(race: Race) -> list[dict]:
    """Position swaps that held, between cars close together on track,
    neither in the pits, not under the caution."""
    s = race.samples
    found = []
    for k in range(1, len(s)):
        t, snap = s[k]
        _, prev = s[k - 1]
        common = [i for i in snap if i in prev]
        if len(common) < 2:
            continue
        o_prev = sorted(common, key=lambda i: -prev[i])
        o_now = sorted(common, key=lambda i: -snap[i])
        r_prev = {i: n for n, i in enumerate(o_prev)}
        r_now = {i: n for n, i in enumerate(o_now)}
        for a in common:
            if r_now[a] >= r_prev[a]:
                continue
            for b in common:
                if b == a or not (r_prev[b] < r_prev[a] and r_now[b] > r_now[a]):
                    continue
                if abs(snap[a] - snap[b]) > PASS_MAX_GAP_LAPS:
                    continue
                if race.multiclass and race.car_class.get(a) != race.car_class.get(b):
                    continue      # a prototype lapping a GT3 is traffic, not a pass
                if race.finish_t is not None and t > race.finish_t:
                    continue      # after the checkered: finishing order / cool-down, not racing
                if race.under_caution(t) or race.in_pit_near(a, t) or race.in_pit_near(b, t):
                    continue
                if any(abs(i["t_session"] - t) < 12 and i["car_idx"] in (a, b) for i in race.incidents):
                    continue      # a spun / hit car being passed is the incident, not a pass
                # hold: a stays ahead of b for PASS_HOLD_S, both still there
                ok, j = True, k + 1
                while j < len(s) and s[j][0] <= t + PASS_HOLD_S:
                    sj = s[j][1]
                    if a not in sj or b not in sj or sj[a] <= sj[b]:
                        ok = False
                        break
                    j += 1
                if not ok:
                    continue
                full = sorted(snap, key=lambda i: -snap[i])
                if race.multiclass:
                    full = [i for i in full if race.car_class.get(i) == race.car_class.get(a)]
                pos = full.index(a) + 1
                found.append({"t": t, "car": a, "passed": b, "pos": pos,
                              "class": race.classes.get(a),
                              "class_pos": race.class_rank(full, a)})
    # churn: b re-passes a soon after -> neither counts
    drop = set()
    for i, p in enumerate(found):
        for j in range(i + 1, len(found)):
            q = found[j]
            if q["t"] - p["t"] > PASS_CHURN_S:
                break
            if q["car"] == p["passed"] and q["passed"] == p["car"]:
                drop.update((i, j))
    return [p for i, p in enumerate(found) if i not in drop]


def pass_prio(race: Race, p: dict) -> float:
    pos, cp = p["pos"], p.get("class_pos")
    if pos == 1:
        pr = 100           # a lead change always beats a crash (Thomas 2026-12-23)
    elif cp == 1:
        pr = 92
    elif pos <= 3:
        pr = 72
    elif cp is not None and cp <= 3:
        pr = 62
    elif pos <= 10:
        pr = 40
    else:
        pr = 22
    if race.finish_t and race.green_t:
        frac = (p["t"] - race.green_t) / max(1.0, race.finish_t - race.green_t)
        if frac > 0.75:
            pr += 8           # late in the race weighs more
    return pr


def group_incidents(race: Race) -> list[list[dict]]:
    groups = []
    for e in race.incidents:
        if groups and e["t_session"] - groups[-1][-1]["t_session"] <= INCIDENT_GROUP_S:
            groups[-1].append(e)
        else:
            groups.append([e])
    return groups


# ---------------------------------------------------------------- scenes
def _scene(kind, t, car, race, prio, text="", t0=None, t1=None, **extra) -> dict:
    pre, post = WIN[kind]
    s = {
        "kind": kind,
        "title": KIND_TITLE[kind],
        "t": round(float(t), 2),
        "t_start": round(float(t0 if t0 is not None else t - pre), 2),
        "t_end": round(float(t1 if t1 is not None else t + post), 2),
        "car_idx": car,
        "car_number": race.number(car) if car is not None else "",
        "driver": race.name(car) if car is not None else "",
        "prio": prio,
        "text": text,
        "session_num": race.session_num,
    }
    s.update(extra)
    return s


def candidates(race: Race) -> list[dict]:
    out = []
    # starting grid (graphic over the pace lap), then the start
    if race.green_t is not None:
        pole = _grid_pole(race)
        top = _grid_top(race, 3)
        if len(top) >= 3:
            txt = (f"Die Startaufstellung: {race.name(top[0])} auf der Pole, daneben {_short(race.name(top[1]))}, "
                   f"dahinter {_short(race.name(top[2]))}.")
        else:
            txt = f"Die Startaufstellung — {race.name(pole)} auf der Pole."
        # the grid graphic (5001) shows the grid of the race the replay is in: race 2's own
        # StartingPosition, not the qualifying order
        # ... except race 2 of a round: no qualifying, and iRacing fills StartingPosition only
        # after the green, so in the replay's pace lap 5001 had nothing (Red Bull Ring 17.12.).
        # The log's grid_pos goes along; the runner hands it to 5001 when its board is empty.
        out.append(_scene("grid", race.green_t, pole, race, 1000, must=True, overlay="grid", text=txt,
                          grid=_grid_rows(race)))
        lead = race.leader_at(race.green_t + 3) or pole
        out.append(_scene("start", race.green_t, lead, race, 1000, must=True,
                          text=f"Grüne Flagge — {race.name(lead)} führt das Feld in die erste Kurve."))
    # caution + restart
    for c in race.cautions:
        lead = race.leader_at(c["t"])
        cause = _caution_cause(race, c["t"])
        txt = "Gelbphase! Das Safety Car kommt raus."
        if cause:
            txt = f"Gelbphase nach dem Zwischenfall um {race.name(cause[0]['car_idx'])}."
        out.append(_scene("caution", c["t"], lead, race, 900, must=True, text=txt, flag_t=c["t"]))
        if c["green"] is not None:
            lead = race.leader_at(c["green"])
            out.append(_scene("restart", c["green"], lead, race, 900, must=True, flag_t=c["green"],
                              text=f"Restart — {race.name(lead)} gibt das Tempo vor."))
    # finish + class winner
    wins = race.winners()
    if race.finish_t is not None and wins:
        w = wins[0][0]
        out.append(_scene("finish", race.finish_t, w, race, 1000, must=True,
                          text=f"{race.name(w)} gewinnt das Rennen!"))
        for idx, cls in wins[1:]:
            t = race.lap_end_time(idx, _laps_of(race, idx))
            if t is not None:
                out.append(_scene("class_finish", t, idx, race, 100, cls=cls,
                                  text=f"{race.name(idx)} holt den Sieg in der {cls}-Klasse."))
    # passes
    dotd_idx = (race.dotd or {}).get("winner", {}).get("car_idx")
    dotd_pass = None
    for p in find_passes(race):
        pr = pass_prio(race, p)
        a, b = p["car"], p["passed"]
        if (a == dotd_idx and p["t"] > (race.green_t or 0) + WIN["start"][1] + 10
                and (dotd_pass is None or pr >= dotd_pass["prio_raw"])):
            dotd_pass = {**p, "prio_raw": pr}
        where = f"die Führung" if p["pos"] == 1 else f"Platz {p['pos']}"
        if p.get("class_pos") == 1 and p["pos"] != 1:
            where = f"Platz {p['pos']} und die {p['class']}-Führung"
        if race.multiclass:
            where += f" ({race.car_class.get(a)})"
        out.append(_scene("pass", p["t"], a, race, pr, passed_idx=b, passed=race.name(b), pos=p["pos"],
                          class_pos=p.get("class_pos"), cls=p.get("class"),
                          text=f"{race.name(a)} geht an {_short(race.name(b))} vorbei — {where}!"))
    # incidents
    caution_causes = {id(e) for c in race.cautions for e in (_caution_cause(race, c["t"]) or [])}
    for g in group_incidents(race):
        coll = [e for e in g if e["incident_type"] == "collision"]
        kind = "contact" if coll else "spin"
        main = (coll or g)[0]
        t = g[0]["t_session"]
        t_rep = g[-1]["t_session"]
        # the real moment (a "stopped" spin is reported late) + a car that touched it
        m = race.moment_of(main["car_idx"], t)
        partners = race.contact_partners(main["car_idx"], m) if m < t - 0.5 else []
        if partners and kind == "spin":
            kind = "contact"
        order = race.order_at(m)
        top5 = set(order[:5])
        cars = []
        for e in g:
            if e["car_idx"] not in cars:
                cars.append(e["car_idx"])
        cars += [j for j in partners if j not in cars]
        pr = (80 if kind == "contact" else (55 if "stopped" in (main.get("details") or "") else 70))
        if top5 & set(cars):
            pr += 15
        if len(cars) > 1:
            pr += 5
        if any(id(e) in caution_causes for e in g):
            pr += 30
        # the LEADER crashing decides the race (Maurice Becker, Monza 22.12.: P1 -> P8,
        # Zimmer won) - always in the reel, even when he is already in it twice
        leader_crash = bool(order) and order[0] in cars
        if leader_crash:
            pr += LEADER_CRASH_BONUS
            main = next((e for e in g if e["car_idx"] == order[0]), main)
        # positions lost by the main car within the next 40 s
        lost = 0
        if main["car_idx"] in order:
            later = race.order_at(m + 40.0)
            if main["car_idx"] in later:
                lost = later.index(main["car_idx"]) - order.index(main["car_idx"])
        if lost >= 3:
            pr += 10
        # contact AND a spin of the same car in one go = a heavy crash (Becker, Monza
        # 22.12., 4 laps from the end: 107 -> 30 km/h, spun) - always in the reel
        heavy = any(any(e["car_idx"] == c and e["incident_type"] == "collision" for e in g)
                    and any(e["car_idx"] == c and e["incident_type"] == "lost_control" for e in g)
                    for c in cars)
        if heavy:
            pr += HEAVY_CRASH_BONUS
        led = race.led_before(main["car_idx"], m)
        if led and not leader_crash:
            pr += LEADER_BEFORE_BONUS
        names = " und ".join(_short(race.name(c)) for c in cars[:3])
        txt = (f"Kontakt zwischen {names}!" if kind == "contact" and len(cars) > 1
               else f"Kontakt für {race.name(main['car_idx'])}!" if kind == "contact"
               else f"{race.name(main['car_idx'])} dreht sich!")
        start_crash = (race.green_t is not None and kind == "contact"
                       and 0 <= m - race.green_t <= START_CRASH_S)
        if start_crash:
            pr += 20
            txt = "Startunfall! " + txt
        if led and not (leader_crash or start_crash) and not heavy:
            txt = f"{txt} Der frühere Führende {_short(race.name(main['car_idx']))} verliert Plätze." if lost >= 2 else txt
        if heavy and not (leader_crash or start_crash):
            txt = f"Schwerer Unfall! {txt}" + (f" {_short(race.name(main['car_idx']))} fällt auf Platz {order.index(main['car_idx']) + 1 + lost} zurück." if lost >= 2 else "")
        if leader_crash and not start_crash:
            txt = f"Unfall des Führenden! {txt}" + (f" Er fällt auf Platz {1 + lost} zurück." if lost >= 2 else "")
        if m < t - 2.0:                  # reported late: from just before the moment to the stop
            pre = WIN[kind][0]
            sc = _scene(kind, m, main["car_idx"], race, pr, cars=cars, text=txt, details=main.get("details"),
                        t0=m - pre, t1=min(t_rep + WIN[kind][1], m + 20.0), reported_t=round(t, 2))
        else:
            sc = _scene(kind, t, main["car_idx"], race, pr, cars=cars, text=txt,
                        details=main.get("details"))
        if start_crash:
            sc["title"] = "Startunfall"
        elif heavy and not leader_crash:
            sc["title"] = "Schwerer Unfall"
        elif leader_crash:
            sc["title"] = "Unfall des Führenden"
            sc["car_idx"], sc["car_number"], sc["driver"] = (main["car_idx"], race.number(main["car_idx"]),
                                                             race.name(main["car_idx"]))
        out.append(sc)
    # fastest lap
    fl = _fastest(race)
    if fl:
        idx, t_end, lap_t = fl
        out.append(_scene("fastest", t_end, idx, race, 50, lap_time=lap_t,
                          text=f"Schnellste Runde für {race.name(idx)}: {_laptime(lap_t)}."))
    # Driver of the Day
    if dotd_idx is not None and dotd_idx in race.drivers:
        w = race.dotd.get("winner") or {}
        why = w.get("why_de") or _why_de(w.get("why") or "")
        if dotd_pass:
            t = dotd_pass["t"]
        else:
            t = _dotd_fallback_t(race)
        if t is not None:
            out.append(_scene("dotd", t, dotd_idx, race, 100,
                              text=f"Fahrer des Tages: {race.name(dotd_idx)}" + (f" — {why}." if why else ".")))
    return out


def _grid_top(race, n) -> list:
    """The first n grid slots (car idxs) from the lap events' grid_pos."""
    slot = {}
    for e in race.laps:
        g = e.get("grid_pos")
        if g and e["car_idx"] not in slot and e["car_idx"] in race.drivers:
            slot[e["car_idx"]] = g
    return [i for i, _ in sorted(slot.items(), key=lambda kv: kv[1])][:n]


def _grid_rows(race) -> list:
    """The whole grid from the lap events' grid_pos: [{car_idx, car_number, position}]."""
    slot = {}
    for e in race.laps:
        g = e.get("grid_pos")
        if g and e["car_idx"] not in slot and e["car_idx"] in race.drivers:
            slot[e["car_idx"]] = int(g)
    return [{"car_idx": i, "car_number": race.number(i), "position": p}
            for i, p in sorted(slot.items(), key=lambda kv: kv[1])]


def _grid_pole(race):
    for e in race.laps:
        if e.get("grid_pos") == 1:
            return e["car_idx"]
    return next(iter(race.drivers), None)


def _caution_cause(race: Race, t_c):
    """The incident group closest before the caution (within 60 s), collisions first."""
    best = None
    for g in group_incidents(race):
        t = g[0]["t_session"]
        if t_c - 60 <= t <= t_c + 1:
            score = (1 if any(e["incident_type"] == "collision" for e in g) else 0, t)
            if best is None or score > best[0]:
                best = (score, g)
    return best[1] if best else None


def _laps_of(race, idx):
    for r in (race.end or {}).get("final") or []:
        if r["car_idx"] == idx:
            return r.get("laps_completed")
    return None


def _fastest(race: Race):
    """(car_idx, SessionTime the lap ended, lap time) of the session's fastest lap.
    The lap END is found as the pair of consecutive S/F crossings whose
    difference matches the best lap (the lap events' own lap_time can lag)."""
    best = None
    for r in (race.end or {}).get("final") or []:
        bl = r.get("best_lap")
        if bl and bl > 0 and (best is None or bl < best[1]):
            best = (r["car_idx"], bl, r.get("best_lap_num"))
    if not best:
        return None
    idx, bl, num = best
    mine = [e for e in race.laps if e["car_idx"] == idx]
    cand = None
    for a, b in zip(mine, mine[1:]):
        d = b["t_session"] - a["t_session"]
        if abs(d - bl) < 0.7 and (cand is None or abs(d - bl) < cand[0]):
            cand = (abs(d - bl), b["t_session"])
    t_end = cand[1] if cand else race.lap_end_time(idx, num)
    return (idx, t_end, bl) if t_end is not None else None


def _laptime(s):
    m = int(s // 60)
    return f"{m}:{s - 60 * m:06.3f}".replace(".", ",")


def _why_de(why: str) -> str:
    w = why
    w = re.sub(r"gained (\d+) positions? \(P(\d+)\D+P(\d+)\)", r"\1 Plätze gutgemacht (P\2 auf P\3)", w)
    w = re.sub(r"(\d+) overtakes?", r"\1 Überholmanöver", w)
    w = re.sub(r"(\d+) incidents?", r"\1 Incident(s)", w)
    w = w.replace("recovered", "erholt")
    return w


def _dotd_fallback_t(race: Race):
    if race.green_t is None or race.finish_t is None:
        return None
    return race.green_t + 0.6 * (race.finish_t - race.green_t)


# ---------------------------------------------------------------- selection
def _overlap(a, b) -> bool:
    return a["t_start"] < b["t_end"] and b["t_start"] < a["t_end"]


def _dur(s) -> float:
    return s["t_end"] - s["t_start"]


def select(cands: list[dict], budget_s=DEFAULT_BUDGET_S) -> list[dict]:
    budget_s = max(MIN_BUDGET_S, min(MAX_BUDGET_S, float(budget_s)))
    # the caps are made for the default 4 minutes; a longer reel may take
    # more (Thomas 2026-12-18: 600 s asked, 3:43 came out - the caps were full)
    scale = max(1.0, budget_s / DEFAULT_BUDGET_S)
    max_pass, max_inc = round(MAX_PASSES * scale), round(MAX_INCIDENTS * scale)
    chosen: list[dict] = []
    total = 0.0
    n = {"pass": 0, "inc": 0}

    def try_add(s) -> bool:
        nonlocal total
        clash = [c for c in chosen if _overlap(c, s)]
        if clash:
            # merge into the clashing scene if the union stays short; the
            # stronger scene keeps its car / title
            c = clash[0]
            if len(clash) > 1:
                return False
            if (c.get("must") and not s.get("must") and s["kind"] in ("contact", "spin")
                    and c["t_start"] + MUST_KEEP_S <= s["t_start"] < c["t_end"] <= s["t_end"]):
                # an incident right after the start (Andreas's spin in lap 1, 2026-11-19):
                # the start scene ends where it begins instead of the incident being dropped
                if total + _dur(s) - (c["t_end"] - s["t_start"]) > budget_s:
                    return False
                total -= c["t_end"] - s["t_start"]
                c["t_end"] = s["t_start"]
                chosen.append(dict(s))
                total += _dur(s)
                return True
            if c.get("must") and not s.get("must") and s["kind"] in ("contact", "spin"):
                # inside the start / restart scene the camera is on the LEADER, the
                # crash happens behind (Monza 22.12.: the start crash was "in" the
                # start scene and never seen) -> its own scene right after it, the
                # camera on the crashed car, as a replay
                if total + _dur(s) > budget_s:
                    return False
                chosen.append(dict(s, replay=True, title="Wiederholung · " + s["title"]))
                total += _dur(s)
                return True
            t0, t1 = min(c["t_start"], s["t_start"]), max(c["t_end"], s["t_end"])
            extra = (t1 - t0) - _dur(c)
            if t1 - t0 > MERGE_MAX_S and not (c.get("must") and extra <= 0):
                return False
            if total + extra > budget_s and not s.get("must"):
                return False
            c["t_start"], c["t_end"] = round(t0, 2), round(t1, 2)
            c.setdefault("also", []).append(s["title"])
            if s.get("text") and s["text"] not in c.get("text", ""):
                c["text_also"] = (c.get("text_also", "") + " " + s["text"]).strip()
            total += extra
            return True
        if total + _dur(s) > budget_s and not s.get("must"):
            return False
        chosen.append(dict(s))
        total += _dur(s)
        return True

    musts = [c for c in cands if c.get("must")]
    for s in sorted(musts, key=lambda c: c["t"]):
        try_add(s)
    # the rest greedily by priority, re-scored after every pick so the reel
    # spreads over the race: a scene close to an already chosen one (and a
    # car already shown twice) counts less
    pool = [c for c in cands if not c.get("must")]
    per_car: dict = {}

    def score(s):
        sc = s["prio"]
        for c in chosen:
            if not c.get("must") and abs(c["t"] - s["t"]) < CROWD_S:
                sc -= CROWD_PENALTY
        if per_car.get(s["car_idx"], 0) >= 2 and s["prio"] < 100:   # lead changes / leader crash always
            sc -= 25
        return sc

    while pool:
        pool.sort(key=lambda c: (-score(c), c["t"]))
        s = pool.pop(0)
        if s["kind"] == "pass" and (n["pass"] >= max_pass or s["prio"] < IMPORTANT_PASS_PRIO):
            continue
        if s["kind"] in ("contact", "spin") and n["inc"] >= max_inc:
            continue
        if try_add(s):
            per_car[s["car_idx"]] = per_car.get(s["car_idx"], 0) + 1
            if s["kind"] == "pass":
                n["pass"] += 1
            elif s["kind"] in ("contact", "spin"):
                n["inc"] += 1
    # a replay comes right after the scene it was hidden in
    chosen.sort(key=lambda c: (c["t"] if c.get("replay") else c["t_start"], bool(c.get("replay"))))
    # Driver of the Day is ANNOUNCED right before the finish (Thomas,
    # 2026-10-21), whenever his scene happened in the race
    dotd = [c for c in chosen if c["kind"] == "dotd"]
    if dotd and any(c["kind"] == "finish" for c in chosen):
        chosen.remove(dotd[0])
        fin = next(i for i, c in enumerate(chosen) if c["kind"] == "finish")
        chosen.insert(fin, dotd[0])
    for i, c in enumerate(chosen):
        c["id"] = i + 1
        c["t_start"] = max(0.0, c["t_start"])
    return chosen


_NO_DOTD = object()


def pick(events: list[dict], budget_s=DEFAULT_BUDGET_S, classes: dict | None = None,
         dotd=_NO_DOTD) -> dict:
    """events -> {scenes, total_s, info}. `classes` = {car_idx: 'PRO'/'AM'}.
    `dotd` replaces the log's own driver_of_day event (None = no DotD scene)."""
    race = Race(events, classes)
    if dotd is not _NO_DOTD:
        race.dotd = dotd
    cands = candidates(race)
    scenes = select(cands, budget_s)
    return {
        "scenes": scenes,
        "total_s": round(sum(_dur(s) for s in scenes), 1),
        "candidates": len(cands),
        "info": {
            "track": race.start.get("track"),
            "config": race.start.get("track_config"),
            "session_num": race.session_num,
            "subsession_id": race.start.get("subsession_id"),
            "drivers": len(race.drivers),
            "green_t": race.green_t,
            "finish_t": race.finish_t,
            "cautions": race.cautions,
            "proam": bool(race.classes),
            "winner": race.name(race.winners()[0][0]) if race.winners() else None,
        },
    }


# ---------------------------------------------------------------- qualifying
def quali_scenes(events: list[dict], top=QUALI_TOP) -> list[dict]:
    """The best `top` qualifying laps as whole-lap scenes, P3 first, pole last
    (Thomas 2026-11-19: pole lap + top 3). A lap's end = the pair of S/F
    crossings of that car whose difference matches its best lap."""
    q = Race(events)
    best = {}
    for r in (q.end or {}).get("final") or []:
        bl = r.get("best_lap")
        if bl and bl > 0:
            best[r["car_idx"]] = float(bl)
    if not best:                                  # no final classification: the lap events
        for e in q.laps:
            lt = e.get("lap_time")
            if lt and lt > 0 and not e.get("on_pit"):
                best[e["car_idx"]] = min(best.get(e["car_idx"], 1e9), float(lt))
    ranked = sorted(best.items(), key=lambda kv: kv[1])
    pole_t = ranked[0][1] if ranked else None
    out = []
    for pos, (idx, bl) in enumerate(ranked, 1):
        if len(out) >= top:
            break
        mine = [e["t_session"] for e in q.laps if e["car_idx"] == idx]
        cand = None
        for a, b in zip(mine, mine[1:]):
            d = b - a
            if abs(d - bl) < 0.7 and (cand is None or abs(d - bl) < cand[0]):
                cand = (abs(d - bl), b)
        if cand is None:
            continue                               # lap end not in the log: no scene
        t_end = cand[1]
        gap = "" if pos == 1 else f" (+{bl - pole_t:.3f} s)".replace(".", ",")
        txt = (f"Die Pole-Position: {q.name(idx)} mit {_laptime(bl)}!" if pos == 1
               else f"Platz {pos}: {q.name(idx)} mit {_laptime(bl)}{gap}.")
        sc = _scene("quali_lap", t_end, idx, q, 1000, text=txt,
                    t0=max(t_end - bl - QUALI_PRE_S, t_end - QUALI_SHOW_S),
                    t1=t_end + QUALI_POST_S, pos=pos, lap_time=bl)
        sc["title"] = "Pole-Position" if pos == 1 else f"Qualifying · P{pos}"
        out.append(sc)
    out.sort(key=lambda s: -s["pos"])               # P3, P2, pole
    return out


# ---------------------------------------------------------------- the whole evening
def _start_of(p: Path) -> dict:
    try:
        with open(p, encoding="utf-8") as f:
            return json.loads(f.readline() or "{}")
    except (OSError, ValueError):
        return {}


def session_logs(race_log) -> list[dict]:
    """The logs of the same hosted session as `race_log` (same folder, same
    subsession): [{path, kind quali|race, session_num}] in session order. Per
    session the EARLIEST file = the live one (the logger also writes while a
    replay plays)."""
    race_log = Path(race_log)
    sub = _start_of(race_log).get("subsession_id")
    if not sub:
        return [{"path": race_log, "kind": "race", "session_num": _start_of(race_log).get("session_num")}]
    by_num = {}
    for p in sorted(race_log.parent.glob("*.jsonl"), key=lambda p: p.name):
        m = _start_of(p)
        if m.get("type") != "session_start" or str(m.get("subsession_id")) != str(sub):
            continue
        st = (m.get("session_type") or "").lower()
        kind = "race" if "race" in st else "quali" if "qualif" in st else None
        if kind is None:
            continue
        by_num.setdefault(m.get("session_num"), {"path": p, "kind": kind, "session_num": m.get("session_num")})
    return [by_num[k] for k in sorted(by_num, key=lambda n: (n is None, n or 0))]


def _round_why(w: dict) -> str:
    bits = []
    if (w.get("positions_gained") or 0) > 0:
        bits.append(f"{w['positions_gained']} Plätze gutgemacht")
    if w.get("overtakes"):
        bits.append(f"{w['overtakes']} Überholmanöver")
    bits.append(f"{w.get('incidents') or 0} Incident(s)")
    return "in beiden Rennen zusammen " + ", ".join(bits)


CLS_API = "https://league.simracing-hub.com"


def cls_round_dotd(race_date: str, names: set) -> str | None:
    """The OFFICIAL Driver of the Day from CLS (/api/overlay/round-info
    lastRound.driverOfTheDay) of the round raced on `race_date` (YYYY-MM-DD)
    whose winner drove in this field (`names`, lower case); None when CLS has
    not published that round yet or is unreachable. CLS is the authority
    (PCCD Red Bull Ring 17.12.: CLS Christopher Strasser)."""
    import urllib.parse
    import urllib.request

    def get(path, **q):
        url = CLS_API + path + ("?" + urllib.parse.urlencode(q) if q else "")
        req = urllib.request.Request(url, headers={"User-Agent": "cas-highlights/1.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.load(r)
    try:
        for lg in get("/api/overlay/leagues").get("leagues") or []:
            for se in lg.get("seasons") or []:
                lr = (get("/api/overlay/round-info", league=lg.get("slug"), season=se.get("id"))
                      .get("lastRound") or {})
                win = (lr.get("driverOfTheDay") or {}).get("winnerName")
                if win and (lr.get("startsAt") or "")[:10] == race_date and win.strip().lower() in names:
                    return win
    except Exception as e:
        print(f"[highlights] CLS Driver of the Day not read: {e}")
    return None


def round_dotd(race_events: list[list[dict]], official: str | None = None):
    """Driver of the Day of a round with several races (PCCD / SFL / Combined
    Cup): ONE winner from all races together (driver_of_the_day.analyze_round,
    the CLS method) as a driver_of_day-like dict with the car_idx of the LAST
    race, or None. Each race log carries its own per-race DotD - the reel used
    to show one after race 1 already (Thomas 2026-12-18). The previous round's
    winner (no back-to-back) = what race 1's own event blocked."""
    try:
        import driver_of_the_day as dotd
    except Exception:
        return None
    first = next((e for e in race_events[0] if e.get("type") == "driver_of_day"), None) or {}
    prev = first.get("previous_winner")
    try:
        res = dotd.analyze_round(race_events, exclude_names=[prev] if prev else [])
    except Exception:
        return None
    w = res.get("winner") if res.get("ok") else None
    if official:            # CLS has decided - its winner, with his numbers of the round
        w = next((d for d in res.get("drivers") or []
                  if (d.get("name") or "").strip().lower() == official.strip().lower()),
                 None) or {"name": official}
    if not w:
        return None
    start = next((e for e in race_events[-1] if e.get("type") == "session_start"), {}) or {}
    drivers = start.get("drivers") or []
    name = (w.get("name") or "").strip().lower()
    d = (next((d for d in drivers if (d.get("name") or "").strip().lower() == name), None)
         or next((d for d in drivers if str(d.get("car_number")) == str(w.get("car_number"))), None))
    if d is None:
        return None
    return {"type": "driver_of_day", "ok": True, "round": True, "official": bool(official),
            "winner": {**w, "car_idx": d["car_idx"], "why": "",
                       "why_de": _round_why(w) if "score" in w else ""}}


def pick_program(race_log, budget_s=DEFAULT_BUDGET_S, proam_cache="proam_cache.json",
                 cls_dotd=cls_round_dotd) -> dict:
    """Highlights of the whole evening: qualifying (top 3, pole last), then
    every race of the session (RENNEN 1, RENNEN 2 …) with `budget_s` each.
    Scenes carry `chapter`; info["chapters"] lists them for the result pages."""
    logs = session_logs(race_log)
    races = [l for l in logs if l["kind"] == "race"]
    scenes, chapters, last_info, cands = [], [], {}, 0
    # several races = one Driver of the Day for the round, shown in the last race
    rdotd = None
    if len(races) > 1:
        rev = [load_log(l["path"]) for l in races]
        official = None
        m = re.match(r"(\d{4})(\d{2})(\d{2})-", Path(races[-1]["path"]).name)
        if cls_dotd and m:
            st = next((e for e in rev[-1] if e.get("type") == "session_start"), {}) or {}
            names = {(d.get("name") or "").strip().lower() for d in st.get("drivers") or []}
            official = cls_dotd("-".join(m.groups()), names)
        rdotd = round_dotd(rev, official)
    for l in logs:
        events = load_log(l["path"])
        if l["kind"] == "quali":
            qs = quali_scenes(events)
            if not qs:
                continue
            label = "QUALIFYING"
            part, info = qs, {"winner": None}
        else:
            n = races.index(l) + 1
            label = f"RENNEN {n}" if len(races) > 1 else "RENNEN"
            start = next((e for e in events if e.get("type") == "session_start"), {}) or {}
            classes = classes_for(start.get("drivers") or [], proam_by_name(proam_cache))
            if len(races) > 1:
                last = n == len(races)
                res = pick(events, budget_s, classes,
                           dotd=(rdotd or _NO_DOTD) if last else None)
            else:
                res = pick(events, budget_s, classes)
            part, info, last_info = res["scenes"], res["info"], res["info"]
            cands += res["candidates"]
            if not part:
                continue                           # no whole race in that log
        for i, sc in enumerate(part):
            sc["chapter"] = label
            sc["chapter_start"] = i == 0
        scenes += part
        ends = [s["t_end"] for s in part]
        chapters.append({"label": label, "kind": l["kind"], "session_num": l["session_num"],
                         "winner": info.get("winner"), "log": Path(l["path"]).name,
                         "t_end": (info.get("finish_t") or max(ends)) + (8.0 if l["kind"] == "race" else 0.0)})
    for i, sc in enumerate(scenes):
        sc["id"] = i + 1
    info = dict(last_info, chapters=chapters, program=True,
                winners=[c["winner"] for c in chapters if c["kind"] == "race"])
    return {"scenes": scenes, "total_s": round(sum(_dur(s) for s in scenes), 1),
            "candidates": cands, "info": info, "log": str(race_log)}


def pick_file(path, budget_s=DEFAULT_BUDGET_S, proam_cache="proam_cache.json") -> dict:
    events = load_log(path)
    start = next((e for e in events if e.get("type") == "session_start"), {}) or {}
    classes = classes_for(start.get("drivers") or [], proam_by_name(proam_cache))
    out = pick(events, budget_s, classes)
    out["log"] = str(path)
    return out


COMPLETE_MIN_LAPS = 50       # lap events of all cars together


def _log_summary(p: Path) -> dict:
    """Track, laps logged and whether this is a WHOLE race: green flag, an
    end, and at least COMPLETE_MIN_LAPS lap events. The race logger also
    writes short logs while a REPLAY of a race plays (seeks start new files) —
    those even carry an "official" session_end, but no start and few laps."""
    track, laps, complete = "", 0, False
    try:
        data = p.read_bytes()
        try:
            track = json.loads(data.split(b"\n", 1)[0].decode("utf-8")).get("track") or ""
        except ValueError:
            pass
        laps = data.count(b'"type":"lap"') + data.count(b'"type": "lap"')
        has = lambda k, v: (b'"%s":"%s"' % (k, v)) in data or (b'"%s": "%s"' % (k, v)) in data
        complete = has(b"type", b"session_end") and has(b"flag", b"green") and laps >= COMPLETE_MIN_LAPS
    except OSError:
        pass
    return {"track": track, "laps": laps, "complete": complete}


def list_logs(root="logs") -> list[dict]:
    """Race logs: finished races first (newest first), then fragments.
    {path, name, size, mtime, track, complete}."""
    out = []
    for p in Path(root).rglob("*_race.jsonl"):
        try:
            st = p.stat()
        except OSError:
            continue
        out.append({"path": str(p.as_posix()), "name": p.name, "size": st.st_size, "mtime": st.st_mtime,
                    **_log_summary(p)})
    out.sort(key=lambda d: (not d["complete"], -d["mtime"]))
    return out


if __name__ == "__main__":
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    res = pick_file(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_BUDGET_S)
    print(f"{res['info']['track']} — {len(res['scenes'])} Szenen, {res['total_s']} s "
          f"(aus {res['candidates']} Kandidaten)")
    for s in res["scenes"]:
        print(f"{s['id']:2d} {fmt_t(s['t_start'])}-{fmt_t(s['t_end'])} {s['t_end'] - s['t_start']:5.1f}s "
              f"{s['kind']:12s} #{s['car_number']:4s} {s['driver']:22s} p{s['prio']:<4} {s['text']}")
