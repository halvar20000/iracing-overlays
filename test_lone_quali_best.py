"""Lone Qualify (CAS Combined Cup Interlagos 2026-12-16, VOD 26:23): Gabi said
"Thomas Herbrig schiebt sich auf Pole, 0,66 s vor Andreas Wuschnakowski" —
Kuebler had 1:47.738 in the official results since 20:02, Herbrig's 1:48.206
was P3. CarIdxBestLapTime stayed empty for cars still on their run; the
official ResultsPositions FastestTime now fills it in (not in a race, not in a
recorded replay), and the pole line names who the margin is to.

Run:  python test_lone_quali_best.py
"""
import sys, types, random
from pathlib import Path

root = Path(__file__).resolve().parent
irsdk_stub = types.ModuleType("irsdk")
class _FakeIRSDK:
    def __init__(self): self.fields = {}
    def freeze_var_buffer_latest(self): pass
    def __getitem__(self, k): return self.fields.get(k)
irsdk_stub.IRSDK = _FakeIRSDK
sys.modules["irsdk"] = irsdk_stub
flask_stub = types.ModuleType("flask")
class _App:
    def __init__(self, *a, **k): pass
    def after_request(self, f): return f
    def route(self, *a, **k): return lambda f: f
flask_stub.Flask = _App; flask_stub.Response = object
flask_stub.render_template_string = lambda s, **k: s
flask_stub.jsonify = lambda *a, **k: None
flask_stub.request = types.SimpleNamespace(json=None, args={})
sys.modules["flask"] = flask_stub
sys.path.insert(0, str(root))
import iracing_dashboard as dash
import race_director as rd
import race_commentator as rc

fails = 0
def check(name, ok, extra=""):
    global fails
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f"  {extra}" if extra and not ok else ""))
    fails += 0 if ok else 1

NAMES = ["Andreas Wuschnakowski", "Bernhard Wlach", "Daniel Brandt", "Thomas Kuebler",
         "Björn Krumpschmied", "Jürgen Michael Kraft", "Thomas Herbrig"]
N = len(NAMES)

def fields(stype, telem_best, official, replay=False):
    return {"SessionTime": 516.0, "SessionNum": 1, "SessionState": 4,
            "IsReplayPlaying": replay, "ReplayFrameNumEnd": 5000 if replay else 0,
            "WeekendInfo": {"TrackLength": "4.31 km"},
            "DriverInfo": {"Drivers": [{"CarIdx": i, "CarNumber": str(10 + i), "UserName": n,
                                        "CurDriverIncidentCount": 0} for i, n in enumerate(NAMES)]},
            "CarIdxTrackSurface": [3] * N, "CarIdxSessionFlags": [0] * N,
            "CarIdxLapDistPct": [0.1] * N, "CarIdxClassPosition": [0] * N,
            "CarIdxOnPitRoad": [False] * N, "CarIdxLap": [3] * N, "CarIdxF2Time": [0.0] * N,
            "CarIdxBestLapTime": list(telem_best), "EstLapTime": 108.0,
            "SessionInfo": {"Sessions": [{"SessionNum": 1, "SessionType": stype, "SessionName": "QUALIFY",
                                          "ResultsPositions": [{"CarIdx": i, "FastestTime": t}
                                                               for i, t in official.items()]}]}}

# the moment of the VOD line (20:05:21): telemetry knew only Brandt (done) and Herbrig
telem = [-1, -1, 108.8657, -1, -1, -1, 108.2064]
official = {3: 107.7383, 0: 108.0996, 6: 108.2064, 2: 108.8657, 1: 108.9258}
p = dash.TelemetryPoller(poll_hz=10)
p.ir.fields = fields("Lone Qualify", telem, official)
rows = {r["car_idx"]: r["best_lap"] for r in p._build_driver_list()}
check("lone quali: Kuebler's official 1:47.738 fills the empty telemetry best", abs(rows[3] - 107.7383) < 1e-6, rows)
check("lone quali: Wuschnakowski 1:48.100 too", abs(rows[0] - 108.0996) < 1e-6, rows)
check("a car without any time stays without", rows[5] <= 0, rows)

p.ir.fields = fields("Race", telem, official)
rows_r = {r["car_idx"]: r["best_lap"] for r in p._build_driver_list()}
check("race: telemetry only (unchanged)", rows_r[3] <= 0, rows_r)
p.ir.fields = fields("Lone Qualify", telem, official, replay=True)
rows_p = {r["car_idx"]: r["best_lap"] for r in p._build_driver_list()}
check("recorded replay: final results not used", rows_p[3] <= 0, rows_p)

# the director with these bests: Herbrig's lap is P3, not pole
def cars(bests):
    return [{"idx": i, "number": str(10 + i), "name": n, "class_id": 1, "progress": 3.1, "on_pit": False,
             "in_world": True, "est_lap": 108.0, "best": max(bests.get(i, 0.0), 0.0)} for i, n in enumerate(NAMES)]
GROUPS = [{"id": 1, "name": "TV1"}, {"id": 2, "name": "Gyro"}]
before = {3: 107.7383, 0: 108.0996, 2: 108.8657, 1: 108.9258}
d = rd.RaceDirector(random.Random(1))
d.tick(500.0, cars(before), GROUPS, 0, [], racing=True, mode="quali", t_session=500.0)
d.tick(516.0, cars({**before, 6: 108.2064}), GROUPS, 0, [], racing=True, mode="quali", t_session=516.0)
e = next((x for x in d.log if x["kind"] == "quali_lap" and x["car_idx"] == 6), None)
check("Herbrig's lap logged as P3, not a new pole",
      e and e["info"]["position"] == 3 and not e["info"]["new_pole"], e and e["info"])

# the old telemetry-only view WOULD make it a pole: then the line names who the margin is to
d2 = rd.RaceDirector(random.Random(1))
d2.tick(500.0, cars({2: 108.8657}), GROUPS, 0, [], racing=True, mode="quali", t_session=500.0)
d2.tick(516.0, cars({2: 108.8657, 6: 108.2064}), GROUPS, 0, [], racing=True, mode="quali", t_session=516.0)
e2 = next((x for x in d2.log if x["kind"] == "quali_lap" and x["car_idx"] == 6), None)
f = rc.facts_from(e2) if e2 else {}
check("new pole: margin names the driver it is to (Brandt, not a guess)",
      f.get("margin_to") == "Daniel Brandt" and abs((f.get("margin_s") or 0) - 0.66) < 0.01, f)

print(f"\n{'ALL PASS' if not fails else f'{fails} FAILED'}")
raise SystemExit(1 if fails else 0)
