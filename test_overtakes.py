"""Offline scenario tests for the dashboard overtake detection."""
import sys, types

irsdk_stub = types.ModuleType("irsdk")
class _FakeIRSDK:
    def __init__(self): self.fields = {}
    def freeze_var_buffer_latest(self): pass
    def __getitem__(self, k): return self.fields.get(k)
irsdk_stub.IRSDK = _FakeIRSDK
sys.modules["irsdk"] = irsdk_stub
flask_stub = types.ModuleType("flask")
class _App:
    def __init__(self,*a,**k): pass
    def after_request(self,f): return f
    def route(self,*a,**k): return lambda f: f
flask_stub.Flask=_App; flask_stub.Response=object
flask_stub.render_template_string=lambda s,**k:s
flask_stub.jsonify=lambda *a,**k:None
flask_stub.request=types.SimpleNamespace(json=None,args={})
sys.modules["flask"]=flask_stub
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
import iracing_dashboard as dash

L, DT = 4000.0, 0.1
CLASSES = [0, 0, 0, 0]          # CarClassID per car (multiclass checks)
def base_fields(t, pcts, surfs, pits, flags):
    n=len(pcts)
    return {"SessionTime":t,"SessionNum":4,"SessionState":4,
            "WeekendInfo":{"TrackLength":"4.00 km"},
            "DriverInfo":{"Drivers":[{"CarIdx":i,"CarNumber":str(10+i),
              "UserName":f"D{i}","UserID":100+i,"CurDriverIncidentCount":-1,
              "CarClassID":CLASSES[i]} for i in range(n)]},
            "CarIdxTrackSurface":list(surfs),"CarIdxSessionFlags":list(flags),
            "CarIdxLapDistPct":[p%1.0 for p in pcts],
            "CarIdxClassPosition":list(range(1,n+1)),
            "CarIdxOnPitRoad":list(pits),"CarIdxLap":[int(p)+1 for p in pcts],
            "SessionInfo":{"Sessions":[{"SessionNum":4,"SessionType":"Race",
                                        "SessionLaps":"unlimited"}]}}

class Sim:
    def __init__(self,p,v_fn,pit_fn=None,flag_fn=None,start=None):
        self.p,self.v_fn=p,v_fn
        self.pit_fn=pit_fn or (lambda t,i:False)
        self.flag_fn=flag_fn or (lambda t,i:0)
        self.pcts=list(start or [2.502,2.500,2.30,2.10])  # car0 just ahead of car1
        self.t=0.0
    def run(self,seconds):
        for _ in range(int(seconds/DT)):
            self.t+=DT
            for i in range(len(self.pcts)):
                self.pcts[i]+=self.v_fn(self.t,i)*DT/L
            self.p.ir.fields=base_fields(self.t,self.pcts,[3]*4,
                [self.pit_fn(self.t,i) for i in range(4)],
                [self.flag_fn(self.t,i) for i in range(4)])
            self.p._update_incidents()

failures=[]
def check(name,cond,detail=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")
    if not cond: failures.append(name)
def overtakes(p): return [(o["car_idx"],o["details"]) for o in p._overtakes]

# O1: clean pass that sticks -> exactly one entry, P1
p=dash.TelemetryPoller(poll_hz=10)
def v1(t,i):
    if i==1 and t>=4.0: return 51.0
    return 45.0
Sim(p,v1).run(16.0)
ot=overtakes(p)
check("O1 one overtake", len(ot)==1, str(ot))
check("O1 right car & position", len(ot)==1 and ot[0][0]==1 and "for P1" in ot[0][1], str(ot))

# O2: side-by-side flicker (re-passed within confirm window) -> nothing
p=dash.TelemetryPoller(poll_hz=10)
def v2(t,i):
    if i==1:
        if 4.0<=t<5.8: return 51.0    # noses ahead briefly
        if 5.8<=t<8.0: return 39.0    # drops back behind again
    return 45.0
Sim(p,v2).run(14.0)
check("O2 flicker: no overtake", len(overtakes(p))==0, str(overtakes(p)))

# O3: position gained while other car is on pit road -> nothing
p=dash.TelemetryPoller(poll_hz=10)
Sim(p,v1,pit_fn=lambda t,i: (i==0)).run(16.0)
check("O3 pit cycle: no overtake", len(overtakes(p))==0, str(overtakes(p)))

# O4: overtaken car has the blue flag -> nothing
p=dash.TelemetryPoller(poll_hz=10)
Sim(p,v1,flag_fn=lambda t,i: 0x0020 if i==0 else 0).run(16.0)
check("O4 blue flag: no overtake", len(overtakes(p))==0, str(overtakes(p)))

# O5: passing a crawling (spun) car -> no overtake (incident's job)
p=dash.TelemetryPoller(poll_hz=10)
def v5(t,i):
    if i==0: return 45.0 if t<3.0 else 3.0     # spins, crawls
    return 45.0
Sim(p,v5).run(16.0)
check("O5 crawling car: no overtake", len(overtakes(p))==0, str(overtakes(p)))

# O6: a faster CLASS passing a slower one -> traffic, no overtake
CLASSES[:] = [2, 1, 1, 1]
p=dash.TelemetryPoller(poll_hz=10)
Sim(p,v1).run(16.0)
check("O6 other class: no overtake", len(overtakes(p))==0, str(overtakes(p)))

# O7: pass inside a class with another class ahead -> P1 IN CLASS (overall P2)
CLASSES[:] = [2, 1, 1, 1]
p=dash.TelemetryPoller(poll_hz=10)
def v7(t,i):
    if i==2 and t>=4.0: return 51.0
    return 45.0
Sim(p,v7,start=[2.60,2.502,2.500,2.10]).run(16.0)
ot=overtakes(p)
check("O7 class pass, class position", len(ot)==1 and ot[0][0]==2 and "for P1" in ot[0][1], str(ot))
CLASSES[:] = [0, 0, 0, 0]

# O8 / O9: GT3 WCT - only PRO passing PRO and AM passing AM count
class FakeRoster:
    def __init__(self, cls): self.cls = cls
    def active_for(self, ids): return True
    def lookup_field(self, uid, active): return self.cls.get(uid, "UNRATED")
    def lookup(self, uid): return self.cls.get(uid)
p=dash.TelemetryPoller(poll_hz=10)
p.proam = FakeRoster({100: "AM", 101: "PRO", 102: "PRO", 103: "AM"})
Sim(p,v1).run(16.0)                   # PRO #11 passes AM #10
check("O8 PRO passing an AM: no overtake", len(overtakes(p))==0, str(overtakes(p)))
p=dash.TelemetryPoller(poll_hz=10)
p.proam = FakeRoster({100: "PRO", 101: "AM", 102: "AM", 103: "PRO"})
def v9(t,i):
    if i==2 and t>=4.0: return 51.0
    return 45.0
Sim(p,v9,start=[2.60,2.502,2.500,2.10]).run(16.0)   # AM #12 passes AM #11
ot=overtakes(p)
check("O9 AM passing AM, place inside AM", len(ot)==1 and ot[0][0]==2 and "for P1" in ot[0][1]
      and p._overtakes[0]["proam"] == "AM", str(ot))

# O10: the pass for the win AT the S/F line (Interlagos 16.12. race 2, Kuebler on
# Herbrig, not reported): iRacing's CarIdxLap counts up a few ticks AFTER the pct
# wraps, so the car crossing first drops a lap for a moment -> a fake swap, and
# the pair-churn guard then threw away the real pass a second later.
class LagSim(Sim):
    def run(self, seconds):
        lag = {}
        for _ in range(int(seconds/DT)):
            self.t += DT
            for i in range(len(self.pcts)):
                old = self.pcts[i]
                self.pcts[i] += self.v_fn(self.t, i)*DT/L
                if int(self.pcts[i]) > int(old):
                    lag[i] = 3                       # lap counter 3 ticks late
            f = base_fields(self.t, self.pcts, [3]*4, [False]*4, [0]*4)
            for i, k in list(lag.items()):
                if k > 0:
                    f["CarIdxLap"][i] -= 1
                    lag[i] = k - 1
            self.p.ir.fields = f
            self.p._update_incidents()
p=dash.TelemetryPoller(poll_hz=10)
def v10(t, i):
    if i == 1 and t >= 1.0: return 50.0               # car 1 slightly quicker
    return 45.0
# car 0 just ahead, both ~10 m before the line; car 1 gets by right at / after it
LagSim(p, v10, start=[2.9975, 2.9960, 2.30, 2.10]).run(14.0)
ot = overtakes(p)
check("O10 pass at the S/F line is reported once (car 1 for P1)",
      len(ot) == 1 and ot[0][0] == 1 and "for P1" in ot[0][1], str(ot))

print()
print("ALL PASS" if not failures else f"FAILURES: {failures}")
sys.exit(1 if failures else 0)
