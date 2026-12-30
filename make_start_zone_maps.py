"""Pictures of the start zones on every track (2026-12-30, Thomas).

    python make_start_zone_maps.py roadamerica_2026_full     one or more tracks
    python make_start_zone_maps.py --all [--lang en]
    python make_start_zone_maps.py --season wct15            GT3 WCT, de + en

Output start_zone_maps/<lang>/<track>.png (1920 x 1080): the whole lap, the
last part before the line enlarged, the rules.  The zones are the ones of
racecontrol/backend/formation.py: metres BACK from the start line, zone 3 at
1500 m, zone 2 at 750 m.  Zone 1 begins when the pace car leaves the track -
drawn where the leader is then (pit entry - PACE_LEAD_M, measured at Road
America and Paul Ricard), so it is marked "about".

Needs Chromium / Chrome / Edge, no other package.  Map start = iRacing's start
line, corrected with simhub-dashboards/plugin/Assets/track_sync.json.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRACKS = HERE / "tracks"
OUT = HERE / "start_zone_maps"
SYNC = HERE / "simhub-dashboards/plugin/Assets/track_sync.json"
LOGOS = HERE / "simhub-dashboards/generators/assets"

ZONE3_M, ZONE2_M, FREE_M = 1500.0, 750.0, 800.0
PACE_LEAD_M = 125.0          # leader behind the pace car + the pit entry road
ZONE1_M = 360.0              # no usable pit lane on the map
COLOR = {4: "#2F80ED", 3: "#F2C037", 2: "#FF7A2F", 1: "#E5383B"}

# where the pole car stood at the start of the formation lap, metres before the
# line (race logs of sessions with the SHORT formation lap); others: a full lap
FORMATION_M = {"roadamerica_2026_full": 3253, "roadamerica_full": 3253,
               "paulricard_gp": 3447, "monza_full": 2226, "lemans_full": 2849,
               "silverstone_2019_gp": 2336, "spa_2024_up": 2589,
               "motegi_gp": 1063, "twinring_fullrc": 1063}
# hand-made maps without a race log yet: iRacing's line on our map.  Daytona:
# from the SIMRacingApps map of the same line (daytona_2011_roadnascar2020)
SHIFT_M = {"daytona_road": 248}
# corner labels: geometry number (iracing_drivingline) -> official name
CORNERS = {
    "roadamerica_2026_full": {9: "T12 Canada Corner", 11: "T13", 12: "T14"},
    "monza_full": {10: "Parabolica"},
    "paulricard_gp": {15: "Beausset", 16: "Bendor", 19: "Pont"},
    "watkinsglen_2021_fullcourse": {9: "T8", 10: "T9", 11: "T10", 12: "T11"},
    "nurburgring_gp": {13: "NGK-Schikane", 14: "Coca-Cola-Kurve"},
    "silverstone_2019_gp": {16: "Stowe", 17: "Vale", 18: "Club"},
    "spa_2024_up": {18: "Blanchimont", 20: "Bus Stop"},
    "zolder_gp": {12: "Bolderberg", 16: "Jacky Ickx"},
    "spielberg_gp": {5: "T7", 8: "T9", 9: "T10"},
    "mountpanorama": {20: "The Chase", 21: "Murray's Corner"}}
NAMES = {"roadamerica_2026_full": "Road America – Full Course",
         "paulricard_gp": "Circuit Paul Ricard – Grand Prix",
         "monza_full": "Autodromo Nazionale Monza",
         "watkinsglen_2021_fullcourse": "Watkins Glen – Boot",
         "nurburgring_gp": "Nürburgring – Grand Prix",
         "daytona_road": "Daytona – Road Course",
         "silverstone_2019_gp": "Silverstone – Grand Prix",
         "spa_2024_up": "Spa-Francorchamps – GP Pits",
         "zolder_gp": "Circuit Zolder – Grand Prix",
         "spielberg_gp": "Red Bull Ring – Grand Prix",
         "mountpanorama": "Mount Panorama – Bathurst"}
# --season: folder, league, [(round, date, map)] (CLS calendar, 2026-12-30)
SEASONS = {"wct15": ("wct_season_15", "CAS GT3 WCT", [
    (1, "22.12.2026", "monza_full"), (2, "29.12.2026", "roadamerica_2026_full"),
    (3, "05.01.2027", "paulricard_gp"), (4, "12.01.2027", "watkinsglen_2021_fullcourse"),
    (5, "19.01.2027", "nurburgring_gp"), (6, "26.01.2027", "daytona_road"),
    (7, "02.02.2027", "silverstone_2019_gp"), (8, "09.02.2027", "spa_2024_up"),
    (9, "16.02.2027", "zolder_gp"), (10, "23.02.2027", "spielberg_gp"),
    (11, "02.03.2027", "mountpanorama")])}

TEXT = {
    "de": {"title": "Startzonen", "lap": "Die ganze Runde", "zoom": "Die letzten Meter vor dem Start",
           "line": "START / ZIEL", "form": "Start der Einführungsrunde", "dir": "Fahrtrichtung",
           "about": "ca. ", "before": " m vor der Linie",
           4: ("Reifen anwärmen", "Einzeln hintereinander, Tempo frei. Nicht überholen.", "bis 1500 m vor der Linie"),
           3: ("Formation bilden", "Zweierreihe: nimm deinen Startplatz ein.", "ab 1500 m vor der Linie"),
           2: ("Formation halten", "Pace Car ± 10 km/h. Position halten, leere Plätze bleiben leer.", "ab 750 m vor der Linie"),
           1: ("Warten auf Grün", "Tempo und Position halten, bis die grüne Flagge kommt.", "Pace Car biegt ab, ca. {m} m vor der Linie"),
           "check": "WIRD GEPRÜFT", "free": "nicht geprüft", "nofree": "entfällt auf dieser Strecke", "at_once": "gleich ab dem Start der Einführungsrunde",
           "note": "Es zählt deine eigene Position: Ab 750 m vor der Linie Platz und Tempo halten. Aufschließen zum Vordermann ist erlaubt."},
    "en": {"title": "Start zones", "lap": "The whole lap", "zoom": "The last metres before the start",
           "line": "START / FINISH", "form": "Formation lap starts here", "dir": "Direction",
           "about": "about ", "before": " m before the line",
           4: ("Warm your tyres", "Single file, speed is free. No overtaking.", "until 1500 m before the line"),
           3: ("Build the formation", "Double file: take your grid place.", "from 1500 m before the line"),
           2: ("Hold the formation", "Pace car ± 10 km/h. Hold your place, empty places stay empty.", "from 750 m before the line"),
           1: ("Wait for green", "Hold speed and place until the green flag.", "pace car goes in, about {m} m before the line"),
           "check": "IS CHECKED", "free": "not checked", "nofree": "left out on this track", "at_once": "right from the start of the formation lap",
           "note": "Your own position counts: from 750 m before the line hold place and speed. Closing up to the car ahead is allowed."},
}


# -- geometry (metres, x = east, y = south) -------------------------------------

class Track:
    def __init__(self, name: str) -> None:
        d = json.loads((TRACKS / f"{name}.json").read_text(encoding="utf-8"))
        self.name = name
        la0, lo0 = float(d.get("latitude") or 0), float(d.get("longitude") or 0)
        if not la0:
            la0, lo0 = d["ontrack"][0]
        kx = 111320.0 * math.cos(math.radians(la0))
        xy = lambda p: ((p[1] - lo0) * kx, (la0 - p[0]) * 111320.0)
        pts = [xy(p) for p in d.get("ontrack") or []]
        pit = [xy(p) for p in d.get("onpitroad") or []]
        rot = math.radians(float(d.get("north") or 270.0) - 270.0)
        turn = lambda p: (p[0] * math.cos(rot) - p[1] * math.sin(rot),
                          p[0] * math.sin(rot) + p[1] * math.cos(rot))
        pts, pit = [turn(p) for p in pts], [turn(p) for p in pit]
        run = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
        gap = math.dist(pts[0], pts[-1])
        if gap > 0.2 * run:
            raise ValueError("not a circuit")
        if gap > 1e-6:
            pts.append(pts[0])
        sync = _sync().get(name) or {}
        if sync.get("reverse"):
            pts.reverse()
        self.pts, self.cum = pts, [0.0]
        for a, b in zip(pts, pts[1:]):
            self.cum.append(self.cum[-1] + math.dist(a, b))
        self.length = self.cum[-1]
        self.shift = float(sync.get("shift_m") or SHIFT_M.get(name, 0.0))
        self.synced = bool(sync) or float(d.get("finish_line") or 0) != 0
        self.pit = self._pit(pit)

    def at(self, m: float) -> tuple[float, float]:
        """Point m metres after iRacing's start line."""
        m = (m + self.shift) % self.length
        lo, hi = 0, len(self.cum) - 1
        while hi - lo > 1:
            k = (lo + hi) // 2
            lo, hi = (k, hi) if self.cum[k] <= m else (lo, k)
        span = self.cum[hi] - self.cum[lo] or 1.0
        f = (m - self.cum[lo]) / span
        (x0, y0), (x1, y1) = self.pts[lo], self.pts[hi]
        return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f

    def part(self, a: float, b: float, step: float = 6.0) -> list:
        """The line from a to b metres before the start line (a > b)."""
        n = max(2, int((a - b) / step))
        return [self.at(-a + (a - b) * k / n) for k in range(n + 1)]

    def out(self, to_go: float) -> tuple[float, float]:
        """Unit vector across the track at to_go."""
        (x0, y0), (x1, y1) = self.at(-to_go - 8), self.at(-to_go + 8)
        d = math.hypot(x1 - x0, y1 - y0) or 1.0
        return -(y1 - y0) / d, (x1 - x0) / d

    def _pit(self, pit: list) -> list:
        """Only the lane itself: the longest piece off the racing line."""
        if len(pit) < 2:
            return []
        fine = []
        for a, b in zip(pit, pit[1:]):
            n = max(1, int(math.dist(a, b) / 8))
            fine += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
                     for k in range(n)]
        line = [self.at(k * 8.0) for k in range(int(self.length / 8))]
        off = [min((x - p[0]) ** 2 + (y - p[1]) ** 2 for x, y in line) > 16.0
               for p in fine]
        best, k, n = (0, 0), 0, len(fine)
        closed = math.dist(fine[0], fine[-1]) < 60
        seq = off * (2 if closed else 1)
        while k < len(seq):
            j = k
            while j < len(seq) and seq[j]:
                j += 1
            if min(j - k, n) > best[1] - best[0]:
                best = (k, k + min(j - k, n))
            k = j + 1
        return [fine[i % n] for i in range(*best)]

    def zone1(self) -> float:
        """Leader's metres to the line when the pace car is in (about)."""
        if self.pit:
            ends = []
            for q in (self.pit[0], self.pit[-1]):
                m = min(range(0, int(self.length), 5),
                        key=lambda k: math.dist(self.at(k), q))
                ends.append((-m) % self.length)
            entry = min(ends)                # the end before the line
            if 200 < entry < ZONE2_M + 100:
                return max(150.0, float(round((entry - PACE_LEAD_M) / 10) * 10))
        return ZONE1_M


def _sync() -> dict:
    try:
        d = json.loads(SYNC.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    for a, b in (("roadamerica_2026_full", "roadamerica_full"),):
        if b in d:
            d.setdefault(a, d[b])            # the same map under a new name
    return d


# -- drawing -------------------------------------------------------------------

def _path(pts: list, f) -> str:
    return "M" + " L".join("%.1f %.1f" % f(p) for p in pts)


def _fit(pts: list, x: float, y: float, w: float, h: float):
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    s = min(w / max(1, x1 - x0), h / max(1, y1 - y0))
    dx, dy = x + (w - s * (x1 - x0)) / 2, y + (h - s * (y1 - y0)) / 2
    return lambda p: (dx + (p[0] - x0) * s, dy + (p[1] - y0) * s)


class Labels:
    """Puts each label where it covers neither the track nor another label."""

    def __init__(self, track: list, area: tuple, half: float) -> None:
        self.track, self.area, self.half, self.boxes = track, area, half, []

    def put(self, t: Track, to_go: float, f, text: str, size: float,
            color: str = "", near: float = 30) -> str:
        nx, ny = t.out(to_go)
        x, y = f(t.at(-to_go))
        w, h = len(text) * size * .66 + (26 if color else 4), size + (17 if color else 4)
        best = None
        for side in (1, -1):
            for turn in (0, 25, -25, 50, -50, 75, -75):
                c, q = math.cos(math.radians(turn)), math.sin(math.radians(turn))
                dx, dy = side * (nx * c - ny * q), side * (nx * q + ny * c)
                for d in (near, near + 25, near + 60, near + 110, near + 170, near + 240):
                    cx = x + dx * d + dx * w / 2
                    cy = y + dy * d + dy * h / 2
                    cost = d * .6 + abs(turn) * .5
                    r = (cx - w / 2 - 4, cy - h / 2 - 4, cx + w / 2 + 4, cy + h / 2 + 4)
                    m = self.half + 3
                    cost += 60 * sum(1 for a, b in self.track
                                     if r[0] - m < a < r[2] + m and r[1] - m < b < r[3] + m)
                    # the pointer line must not run across the track either
                    way = [(x + dx * k, y + dy * k)
                           for k in range(int(self.half * 2.5) + 6, int(d), 8)]
                    cost += 90 * sum(1 for a, b in way if any(
                        abs(a - p) < self.half + 4 and abs(b - q2) < self.half + 4
                        for p, q2 in self.track))
                    cost += 900 * sum(1 for o in self.boxes
                                      if r[0] < o[2] and o[0] < r[2] and r[1] < o[3] and o[1] < r[3])
                    if r[0] < self.area[0] or r[1] < self.area[1] \
                            or r[2] > self.area[2] or r[3] > self.area[3]:
                        cost += 2000
                    if best is None or cost < best[0]:
                        best = (cost, cx, cy, r)
        _c, cx, cy, r = best
        self.boxes.append(r)
        if not color:
            return (f'<text x="{cx:.1f}" y="{cy + size * .36:.1f}" text-anchor="middle" font-size="{size}" '
                    f'font-weight="700" fill="#c3c9d8">{html.escape(text)}</text>')
        fg = "#111" if color in (COLOR[3], COLOR[2], "#fff") else "#fff"
        return (f'<line x1="{x:.1f}" y1="{y:.1f}" x2="{cx:.1f}" y2="{cy:.1f}" stroke="{color}" stroke-width="3"/>'
                f'<rect x="{cx - w / 2:.1f}" y="{cy - h / 2:.1f}" width="{w:.1f}" height="{h}" rx="7" fill="{color}"/>'
                f'<text x="{cx:.1f}" y="{cy + size * .36:.1f}" text-anchor="middle" font-size="{size}" '
                f'font-weight="800" fill="{fg}">{html.escape(text)}</text>')


def _arrow(t: Track, to_go: float, f, size: float) -> str:
    (x0, y0), (x1, y1) = f(t.at(-to_go - 10)), f(t.at(-to_go + 10))
    a = math.degrees(math.atan2(y1 - y0, x1 - x0))
    x, y = f(t.at(-to_go))
    s = size
    return (f'<path d="M{-s * .6} {-s * .7} L{s * .7} 0 L{-s * .6} {s * .7} Z" fill="#fff" stroke="#111" '
            f'stroke-width="1.5" transform="translate({x:.1f} {y:.1f}) rotate({a:.1f})"/>')


def _line_mark(t: Track, f, half: float) -> str:
    """Chequered start line."""
    nx, ny = t.out(0)
    x, y = f(t.at(0))
    a = math.degrees(math.atan2(ny, nx))
    n, q = 8, half * 2 / 8
    cells = "".join(f'<rect x="{-half + k * q:.1f}" y="{(j - 1) * q:.1f}" width="{q:.1f}" height="{q:.1f}" '
                    f'fill="{"#fff" if (k + j) % 2 else "#111"}"/>' for k in range(n) for j in range(2))
    return f'<g transform="translate({x:.1f} {y:.1f}) rotate({a:.1f})">{cells}</g>'


def _corners(name: str, t: Track) -> list[tuple[float, str]]:
    """(metres to the line, label) - only corners whose name is known."""
    names = CORNERS.get(name) or {}
    if not names:
        return []
    import types
    if "irsdk" not in sys.modules:           # only the geometry is needed
        try:
            import irsdk  # noqa: F401
        except ImportError:
            m = types.ModuleType("irsdk")
            m.IRSDK = object
            sys.modules["irsdk"] = m
    try:
        from iracing_drivingline import load_track_corners
    except ImportError:
        return []
    c = load_track_corners(name, None)
    return [((t.length - x["apex_pct"] * t.length + t.shift) % t.length, names[x["num"]])
            for x in (c or {}).get("corners", []) if x["num"] in names]


def picture(name: str, lang: str, sub: str = "") -> str:
    t, T = Track(name), TEXT[lang]
    z1 = t.zone1()
    start = min(FORMATION_M.get(name, t.length), t.length)
    free = start - ZONE3_M >= FREE_M
    zones = ([(4, start, ZONE3_M)] if free else []) + [
        (3, ZONE3_M if free else start, ZONE2_M), (2, ZONE2_M, z1), (1, z1, 0.0)]
    corners = _corners(name, t)
    g = []

    def draw(f, wide, lo, hi):
        """The track between lo and hi metres to the line (hi may be > lap)."""
        g.append(f'<path d="{_path(t.part(hi, lo), f)}" fill="none" stroke="#0b0d13" stroke-width="{wide + 8}" stroke-linejoin="round" stroke-linecap="round"/>')
        g.append(f'<path d="{_path(t.part(hi, lo), f)}" fill="none" stroke="#4a5063" stroke-width="{wide}" stroke-linejoin="round" stroke-linecap="round"/>')
        for z, a, b in zones:
            a, b = min(a, hi), max(b, lo)
            if a > b:
                g.append(f'<path d="{_path(t.part(a, b), f)}" fill="none" stroke="{COLOR[z]}" stroke-width="{wide}" stroke-linejoin="round"/>')
        g.append(_line_mark(t, f, wide * .95))

    # the whole lap
    box = (70, 190, 690, 560)
    f = _fit(t.pts, *box)
    lab = Labels([f(p) for p in t.part(t.length, 0, 15)], (20, 165, 835, 790), 8)
    draw(f, 15, 0.0, t.length)
    for k in (.9, .62, .36):
        g.append(_arrow(t, start * k if start * k > ZONE3_M + 200 else t.length * k, f, 11))
    g.append(lab.put(t, 0, f, T["line"], 17, "#fff"))
    if start < t.length:
        g.append(lab.put(t, start, f, T["form"], 17, COLOR[4]))

    # the last part, enlarged
    far = min((ZONE3_M if free else start) + 170, t.length * .95)
    near = -160.0
    f2 = _fit(t.part(far, near), 1010, 250, 700, 440)
    lab = Labels([f2(p) for p in t.part(far, near, 10)], (860, 165, 1900, 790), 14)
    draw(f2, 26, near, far)
    for z, a, b in zones:
        g.append(_arrow(t, (min(a, far) + b) / 2, f2, 13))
        if z != 4:
            g.append(lab.put(t, a, f2, f"ZONE {z} · " + (T["about"] if z == 1 else "")
                             + f"{a:.0f} m", 23, COLOR[z], 44))
    g.append(lab.put(t, 0, f2, T["line"], 21, "#fff", 44))
    for m, label in corners:
        if m < far - 20:
            g.append(lab.put(t, m, f2, label, 19, near=22))

    cards = ""
    for z in (4, 3, 2, 1):
        head, rule, where = T[z]
        off = z == 4 and not free
        if z == 3 and not free:
            where = T["at_once"]
        cards += (f'<div class="c" style="--c:{COLOR[z]}"><div class="h"><b>ZONE {z}</b>'
                  f'<i class="{"on" if z < 3 else ""}">{T["check"] if z < 3 else T["free"]}</i></div>'
                  f'<h2>{head}</h2><p>{rule}</p><small>{T["nofree"] if off else where.format(m=f"{z1:.0f}")}</small></div>')
    title = NAMES.get(name) or _nice(name)
    km = f"{t.length / 1000:.2f}".replace(".", "," if lang == "de" else ".")
    logo = lambda n: (LOGOS / n).as_uri()
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{{box-sizing:border-box;margin:0}}body{{width:1920px;height:1080px;overflow:hidden;color:#fff;
font-family:"Segoe UI","DejaVu Sans",Arial,sans-serif;background:radial-gradient(1200px 800px at 65% 40%,#22283a,#10131c)}}
svg{{position:absolute;inset:0}}header{{position:absolute;left:60px;right:60px;top:34px;display:flex;align-items:center;gap:28px}}
header h1{{font-size:42px;font-weight:800;white-space:nowrap}}header span{{font-size:24px;white-space:nowrap;color:#aab0c2;font-weight:600}}header img{{height:58px;margin-left:auto}}
.k{{position:absolute;top:128px;font-size:21px;font-weight:700;color:#aab0c2}}
.cards{{position:absolute;left:60px;right:60px;bottom:66px;display:grid;grid-template-columns:repeat(4,1fr);gap:20px}}
.c{{background:#191d29;border-top:8px solid var(--c);border-radius:10px;padding:16px 20px;height:214px;position:relative}}
.h{{display:flex;justify-content:space-between;align-items:center}}.h b{{color:var(--c);font-size:22px;letter-spacing:.06em}}
.h i{{font-style:normal;font-size:15px;color:#8b91a5;font-weight:700}}.h i.on{{background:var(--c);color:#111;border-radius:5px;padding:3px 9px}}
.c h2{{font-size:27px;margin:7px 0 5px}}.c p{{font-size:19px;line-height:1.3;color:#dfe2ec}}.c small{{position:absolute;left:20px;bottom:13px;font-size:16px;color:#9aa1b5}}
footer{{position:absolute;left:60px;bottom:22px;font-size:19px;color:#c9cede}}</style></head><body>
<svg width="1920" height="1080" font-family="Segoe UI,DejaVu Sans,Arial,sans-serif"><line x1="845" y1="135" x2="845" y2="760" stroke="#343a4c" stroke-width="2"/>{''.join(g)}</svg>
<header><h1>{html.escape(title)}</h1><span>{T['title']} · {html.escape(sub) or km + ' km'}</span><img src="{logo('cas-community.png')}"></header>
<div class="k" style="left:60px">{T['lap']}</div><div class="k" style="left:885px">{T['zoom']}</div>
<div class="cards">{cards}</div><footer>{T['note']}</footer></body></html>"""


def _nice(name: str) -> str:
    return name.replace("_", " ").title()


# -- rendering -----------------------------------------------------------------

def _browser() -> str:
    for c in ("chromium", "google-chrome", "chrome", "msedge"):
        if shutil.which(c):
            return shutil.which(c)
    for c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(c):
            return c
    raise SystemExit("no Chromium / Chrome / Edge found")


def render(name: str, lang: str, browser: str, out: Path = None, sub: str = "") -> str:
    try:
        page = picture(name, lang, sub)
    except Exception as exc:
        return f"{name}: skipped ({exc})"
    out = out or OUT / lang / f"{name}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "p.html"
        p.write_text(page, encoding="utf-8")
        subprocess.run([browser, "--headless=new", "--no-sandbox", "--disable-gpu",
                        "--hide-scrollbars", f"--user-data-dir={d}/u",
                        "--window-size=1920,1080", f"--screenshot={out}", p.as_uri()],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    return f"{name}: {out}" if out.exists() else f"{name}: NOT rendered"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("tracks", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--lang", choices=("de", "en"), default="de")
    ap.add_argument("--season", choices=sorted(SEASONS), help="every round, German + English")
    a = ap.parse_args()
    if a.season:
        folder, league, rounds = SEASONS[a.season]
        jobs = []
        for no, day, name in rounds:
            slug = "".join(c if c.isalnum() else "-" for c in NAMES[name].split(" – ")[0])
            for lang, word in (("de", "Lauf"), ("en", "Round")):
                jobs.append((name, lang, _browser(), OUT / folder / lang / f"{no:02d}_{slug}.png",
                             f"{league} · {word} {no} · {day}"))
        with ThreadPoolExecutor(3) as ex:
            for line in ex.map(lambda j: render(*j), jobs):
                print(line)
        return
    names = sorted(p.stem for p in TRACKS.glob("*.json")) if a.all else a.tracks
    if not names:
        ap.error("track name(s) or --all")
    b = _browser()
    with ThreadPoolExecutor(3) as ex:
        for line in ex.map(lambda n: render(n, a.lang, b), names):
            print(line)


if __name__ == "__main__":
    main()
