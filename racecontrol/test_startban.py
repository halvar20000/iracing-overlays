"""Start ban (0.1.43): python3 test_startban.py"""
import sys, types
sys.path.insert(0, ".")
from backend import startban, steward

fails = 0
def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += 0 if ok else 1

def car(uid, num, spect=False):
    c = types.SimpleNamespace(_seen=True, user_id=uid, number=num, driver=f"D{num}",
                              is_spectator=spect, is_player=False)
    return c

def state(cars, replay=False):
    return types.SimpleNamespace(connected=True, in_replay=replay,
                                 cars={i: c for i, c in enumerate(cars)})

CLS = {"rounds": [{"leagueSlug": "cas-gt3-wct", "leagueName": "CAS GT3 WCT", "roundNumber": 1,
                   "message": "Not eligible for Round 1",
                   "drivers": [{"iracingId": 111, "name": "Ban Ned"}, {"iracingId": 333, "name": "Spec"}]}]}
bl = startban.BanList(fetch=lambda: CLS); bl.refresh()
sb = startban.StartBan(bl)
rules = steward.clean({"enabled": True})
check("defaults: on, 30 s", rules["ban_enabled"] and rules["ban_grace_s"] == 30)
wct = {"slug": "cas-gt3-wct"}
s = state([car(111, "7"), car(222, "8"), car(333, "9", spect=True)])
a = sb.check(s, rules, wct, now=0)
check("notice at once, only the banned driver", [x["type"] for x in a] == ["ban_notice"] and a[0]["car"].number == "7")
check("no remove before the grace", sb.check(s, rules, wct, now=29) == [])
a = sb.check(s, rules, wct, now=30)
check("remove after 30 s", [x["type"] for x in a] == ["ban_remove"] and a[0]["try"] == 1)
check("no second remove at once", sb.check(s, rules, wct, now=40) == [])
check("retry 60 s later if still there", [x["try"] for x in sb.check(s, rules, wct, now=91)] == [2])
sb.check(s, rules, wct, now=152)
check("gives up after 3 removes", sb.check(s, rules, wct, now=1000) == [])
sb2 = startban.StartBan(bl)
check("other league: nothing", sb2.check(s, rules, {"slug": "cas-combined-cup"}, now=0) == [])
check("league unknown: nothing", sb2.check(s, rules, None, now=0) == [])
m = steward.clean({"enabled": True, "ban_manual": "222, abc 99"})
check("manual ids cleaned", m["ban_manual"] == "222")
check("manual id: any league", [x["car"].number for x in sb2.check(s, m, None, now=0)] == ["8"])
off = steward.clean({"enabled": False})
a = startban.StartBan(bl).check(s, off, wct, now=0)
check("Auto Steward OFF: only 'would'", [x["type"] for x in a] == ["ban_would"])
check("...and nothing later", startban.StartBan(bl).check(s, off, wct, now=999)[0]["type"] == "ban_would")
check("switched off: nothing", startban.StartBan(bl).check(s, steward.clean({"enabled": True, "ban_enabled": False}), wct, now=0) == [])
check("replay: nothing", startban.StartBan(bl).check(state([car(111, "7")], replay=True), rules, wct, now=0) == [])

# --- engine: message + !remove reach the chat (FastAPI stubbed) -------------
import tempfile
from pathlib import Path
def _stub(name, **attrs):
    m = types.ModuleType(name); m.__dict__.update(attrs); sys.modules[name] = m
class _App:
    def __init__(self, *a, **k): pass
    def _deco(self, *a, **k): return lambda f: f
    get = websocket = post = middleware = _deco
    def mount(self, *a, **k): pass
_stub("fastapi", FastAPI=_App, Request=object, WebSocket=object, WebSocketDisconnect=Exception)
_stub("fastapi.responses", JSONResponse=dict, Response=dict)
_stub("fastapi.staticfiles", StaticFiles=type("StaticFiles", (), {"__init__": lambda self, **k: None}))
steward.PROFILES_PATH = Path(tempfile.mkdtemp()) / "steward_profiles.json"
argv, sys.argv = sys.argv, ["x", "--sim"]
from backend import server
sys.argv = argv
server.DATA_DIR = Path(tempfile.mkdtemp())
eng = server.Engine(force_sim=True)
eng.startban = startban.StartBan(bl)
eng.steward_cfg = steward.clean({"enabled": True, "ban_grace_s": 0})
sent = []
eng.to_iracing = lambda kind, car=None, msg="", **k: sent.append((kind, car.number, msg)) or "sent"
eng.tick()
_poll = eng.source.poll
def _poll_banned():
    f = _poll()
    if f is not None and f.cars:
        f.cars[0].user_id = 111
    return f
eng.source.poll = _poll_banned
eng.league.update = lambda st: {"slug": "cas-gt3-wct", "name": "CAS GT3 WCT", "matched": 9, "drivers": 9}
eng.league.current = {"slug": "cas-gt3-wct"}
eng._auto_profile = lambda: None
eng.tick()
c0 = next(c for c in eng.state.cars.values() if c.user_id == 111)
kinds = [k for k, _, _ in sent]
check("engine: private message then !remove", kinds == ["notify", "remove"] and sent[1][1] == c0.number)
check("engine: removal written to the race log",
      any("START BAN" in e.text and "removed" in e.text for e in eng.state.events))
print("ALL PASS" if not fails else f"{fails} FAILED"); sys.exit(1 if fails else 0)
