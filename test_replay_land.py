"""Replay PC (2026-11-28): /replay/remote waits until the jump has LANDED
before the camera switch (else iRacing showed Scenic). Needs flask + an irsdk stub."""
import sys, time, types
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import iracing_dashboard as d
d.irsdk.RpySrchMode = types.SimpleNamespace(to_end=1)
class IR:
    def __init__(s, lands, lag=1.0, live=False):
        s.v = {"SessionNum": 3, "SessionTime": 4870.0, "CamCarIdx": 1, "ReplayFrameNum": 1000,
               "IsReplayPlaying": False, "ReplayFrameNumEnd": 1, "CamCameraState": 0,
               "DriverInfo": {"Drivers": [{"CarIdx": 1, "CarNumber": "26"}, {"CarIdx": 2, "CarNumber": "173"}]}}
        s.lands, s.lag, s.calls, s.seek_at, s.live = lands, lag, [], None, live
    def __getitem__(s, k):
        if s.seek_at and s.lands and time.time() - s.seek_at > s.lag:
            if s.live:   # LIVE session (2026-12-03): SessionTime stays the live clock
                s.v["ReplayFrameNumEnd"] = int((s.v["SessionTime"] - s.target) * 60)
            else:
                s.v["SessionTime"] = s.target
        return s.v.get(k)
    def replay_set_play_speed(s, *a): s.calls.append(("speed",) + a)
    def replay_search_session_time(s, n, ms):
        s.calls.append(("seek", n, ms)); s.seek_at = time.time(); s.target = ms / 1000
    def cam_switch_num(s, *a): s.calls.append(("cam",) + a)
    def replay_search(s, m): s.calls.append(("to_end",))
    def cam_set_state(s, x): pass
p = object.__new__(d.TelemetryPoller)
p.connected = True; p._camera_groups = [{"id": 10, "name": "Scenic"}, {"id": 11, "name": "TV1"}]
p._current_cam_group = 11; p.iracing_ui_hidden = False
ok = 0
p.ir = IR(True, 1.0); t = time.time()
r = p.replay_5s_of_car("173", t_session=4710.75, session_num=3, rewind_seconds=0.1, buildup_seconds=8, wait_land=True)
cams = [c for c in p.ir.calls if c[0] == "cam"]
print("landed:", r, round(time.time()-t,1), cams[:1], [c[0] for c in p.ir.calls][:6])
assert r[0] and cams[0] == ("cam", "173", 11, 0)
i_seek = [c[0] for c in p.ir.calls].index("seek"); i_cam = [c[0] for c in p.ir.calls].index("cam")
assert i_cam > i_seek
p.ir = IR(False); t = time.time()
r = p.replay_5s_of_car("173", t_session=4710.75, session_num=3, rewind_seconds=0.1, buildup_seconds=8, wait_land=True)
print("never:", r, round(time.time()-t,1), [c for c in p.ir.calls if c[0] in ("cam","to_end","seek")])
assert not r[0] and ("to_end",) in p.ir.calls and ("cam", "26", 11, 0) in p.ir.calls
assert sum(1 for c in p.ir.calls if c[0]=="seek") == 2
p.ir = IR(False); t = time.time()
r = p.replay_5s_of_car("173", t_session=4710.75, session_num=3, rewind_seconds=0.1, buildup_seconds=8)
print("no wait (local path unchanged):", r, round(time.time()-t,1))
assert r[0] and time.time()-t < 2
time.sleep(2)
# 2026-12-03 replay PC .73: in a LIVE session SessionTime keeps the live clock,
# only ReplayFrameNumEnd (frames behind live) moves - this failed on the old code
p.ir = IR(True, 0.5, live=True); t = time.time()
r = p.replay_5s_of_car("173", t_session=4850.0, session_num=3, rewind_seconds=0.1, buildup_seconds=8, wait_land=True)
print("live session landed:", r, round(time.time()-t,1))
assert r[0] and ("to_end",) not in p.ir.calls
time.sleep(1)
print("ALL OK")
