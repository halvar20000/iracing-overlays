"""Formation lap + rolling start: messages, speed check, penalties, CSV.

    cd racecontrol && python test_formation.py

Cars are driven at 11 Hz with position noise like iRacing's; no iRacing.
"""
import csv
import io
import os
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backend import formation, steward  # noqa: E402

# server builds an Engine at import: never touch the real data/
steward.PROFILES_PATH = Path(tempfile.mkdtemp()) / "p.json"
steward.CONFIG_PATH = steward.PROFILES_PATH.with_name("s.json")
from backend.models import CarFrame, Frame, SessionFrame  # noqa: E402
from backend.race_state import RaceState  # noqa: E402

PASS = FAIL = 0
LEN = 4226.0
random.seed(4)


def check(name, cond, info=""):
    global PASS, FAIL
    PASS, FAIL = PASS + bool(cond), FAIL + (not cond)
    print(f"  {'ok  ' if cond else 'FAIL'} {name}", "" if cond else info)


class Lap:
    """Field in pairs behind the pace car.  extra(i, togo, t_in) = km/h car i
    is faster than the pace car; togo = leader's metres to the line, t_in =
    seconds since the pace car went in (None before)."""

    def __init__(self, rules=(), n=10, pace_kmh=80.0, pace=True, start=-0.003,
                 in_m=300.0, flags=0x200, noise=0.02, stype="RACE", length=LEN,
                 missing=(), enabled=True):
        self.rules = steward.clean(dict({"fl_enabled": True, "enabled": enabled},
                                        **dict(rules)))
        self.st, self.auto = RaceState(), steward.AutoSteward()
        self.L, self.v, self.pace, self.in_m = length, pace_kmh, pace, in_m
        self.ids = [i for i in range(n) if i not in missing]
        self.pos = {i: start - 10.0 * (i // 2) / length for i in self.ids}
        self.end = 1.0 if start < 0.5 else 1.0
        self.pc, self.t, self.t_in = start + 30 / length, 100.0, None
        self.flags, self.noise, self.stype = flags, noise, stype
        self.acts, self.x, self.pit = [], {i: 0.0 for i in self.ids}, set()

    def frame(self, state):
        nz = lambda: random.gauss(0, self.noise) / self.L
        on = self.pace and self.t_in is None
        s = SessionFrame(track_name="Misano", track_length_km=self.L / 1000,
                         session_type=self.stype, session_state=state,
                         session_time=self.t, session_num=3, session_key="1-2",
                         flags=["green"], flags_raw=self.flags,
                         pace_car_prog=(self.pc + nz()) % 1 if on else -1.0)
        cars = [CarFrame(car_idx=i, car_number=str(i + 1), driver_name=f"D{i + 1}",
                         position=i + 1, lap_dist_pct=(p + nz()) % 1,
                         on_pit_road=i in self.pit)
                for i, p in self.pos.items()]
        self.st.ingest(Frame(session=s, cars=cars, connected=True,
                             source_name="iracing"))
        got = [a for a in self.auto.check(self.st, self.rules)
               if a["type"].startswith("formation")]
        self.acts += got
        for a in got:
            if a["type"] == "formation_rec":
                self.st.formation.append(a["rec"])

    def togo(self):
        return (self.end - self.pos[self.ids[0]]) * self.L

    def drive(self, extra=lambda i, m, t_in: 0.0, until=20.0, dt=1 / 11):
        self.frame("PARADE LAPS")                   # still on the grid
        while self.togo() > until:
            self.t += dt
            m = self.togo()
            if self.t_in is None and self.pace and m <= self.in_m:
                self.t_in = self.t
            ti = None if self.t_in is None else self.t - self.t_in
            for i in self.ids:
                want = max(extra(i, m, ti), -self.v)     # at most 8 m/s2
                d = 8 * 3.6 * dt
                self.x[i] += max(-d, min(d, want - self.x[i]))
                self.pos[i] += (self.v + self.x[i]) / 3.6 * dt / self.L
            self.pc += self.v / 3.6 * dt / self.L
            self.frame("PARADE LAPS")
        return self

    def green(self):
        self.t += 1 / 11
        self.frame("RACING")
        return self

    def of(self, kind):
        return [a for a in self.acts if a["type"] == "formation" + kind]

    def recs(self, kind="speed"):
        return [a["rec"] for a in self.of("_rec") if a["rec"]["kind"] == kind]


print("Zones")
x = Lap().drive().green()
m = x.of("")
check("FL1 two messages, texts of the rulebook",
      [a["text"] for a in m] == ["Build grid formation", "Keep grid formation"], m)
check("FL2 leader 1500 m and 750 m before the line",
      [round(a["to_go"], -1) for a in m] == [1500, 750], m)
check("FL3 a clean field: no case, no penalty, nobody lost his place",
      not x.of("_rec") and not x.of("_penalty") and not x.of("_lost"), x.acts)
check("FL4 zone 1 = pace car in, limit = its speed",
      abs(x.of("_start")[0]["ref"] - 80) < 1 and abs(x.of("_start")[0]["to_go"] - 290) < 20, x.of("_start"))
c = steward.clean({"enabled": True})
check("FL5 default OFF and SIMULATION; 1500 / 750 / 800 m",
      not c["fl_enabled"] and c["fl_mode"] == "sim"
      and (c["fl_zone3_m"], c["fl_zone2_m"], c["fl_free_m"]) == (1500, 750, 800))
check("FL6 off: nothing", not Lap({"fl_enabled": False}).drive().green().acts)
check("FL7 not a race: nothing", not Lap(stype="PRACTICE").drive().acts)
x = Lap(start=1 - 2185 / 5793, length=5793).drive()
check("FL8 Monza, 2185 m to go: 685 m are too short for zone 4",
      not x.of("_begin")[0]["free"] and [round(a["to_go"], -1) for a in x.of("")] == [2180, 750], x.of(""))
x = Lap(start=1 - 1063 / 4801, length=4801).drive()
check("FL9 Motegi, 1063 m: no zone 4, double file at once, zone 2 at 750 m",
      not x.of("_begin")[0]["free"]
      and [(a["zone"], round(a["to_go"], -1)) for a in x.of("")] == [(3, 1060), (2, 750)], x.of(""))
x = Lap(start=1 - 2849 / 13626, length=13626).drive()
check("FL10 Le Mans, 2849 m: both messages",
      [round(a["to_go"], -1) for a in x.of("")] == [1500, 750], x.of(""))
x = Lap(flags=0).drive()
check("FL11 iRacing sends no one-to-green: messages all the same", len(x.of("")) == 2)
x = Lap(pace=False).drive()
check("FL12 no pace car data: messages yes, one note, no speed check",
      len(x.of("")) == 2 and len(x.of("_noref")) == 1 and not x.recs())
x = Lap(in_m=-1e9)
x.drive(until=2500)                                # one-to-green on lap 1
x.flags = 0
x = Lap(in_m=-1e9)
x.flags = 0x200
x.frame("PARADE LAPS")
x.flags = 0
x.drive()
first = len(x.of(""))
x.end = 2.0
x.drive(until=LEN - 50)
x.flags, x.in_m = 0x200, 300
x.drive()
check("FL13 two pace laps: messages on the last one only",
      first == 0 and [round(a["to_go"], -1) for a in x.of("")] == [1500, 750], (first, x.of("")))
x = Lap(enabled=False).drive().green()
check("FL14 Auto Steward off: still watched, as a simulation",
      len(x.of("")) == 2 and all(a["sim"] for a in x.acts))

print("Speed")
x = Lap().drive(lambda i, m, ti: 60.0 if i == 0 and 1100 < m < 1400 else 0)
check("FL15 zone 3: speed is not checked", not x.recs() and not x.recs("slow"), x.recs())
x = Lap().drive(lambda i, m, ti: 25.0 if i == 0 and 450 < m < 700 else 0)
r = x.recs()
check("FL16 zone 2: +25 = drive through; top speed and duration right",
      len(r) == 1 and r[0]["rule"] == "drive_through" and r[0]["zone"] == 2
      and abs(r[0]["max"] - 105) < 2 and abs(r[0]["limit"] - 90) < 1 and 7 < r[0]["secs"] < 10
      and r[0]["driver"] == "D1" and r[0]["number"] == "1", r)
x = Lap().drive(lambda i, m, ti: -20.0 if i in (8, 9) and 400 < m < 600 else 0)
r = x.recs("slow")
check("FL17 zone 2: 20 slower than the pace car = too slow",
      sorted(a["number"] for a in r) == ["10", "9"] and abs(r[0]["max"] - 60) < 2
      and abs(r[0]["limit"] - 70) < 1 and not x.recs(), x.of("_rec"))
x = Lap().drive(lambda i, m, ti: -20.0 if i > 1 and 400 < m < 600 else 0)
check("FL17b held up by a slow car: only the first ones, not those behind",
      sorted(a["number"] for a in x.recs("slow")) == ["3", "4"], x.recs("slow"))
x = Lap().drive(lambda i, m, ti: -8.0 if i > 7 and m < 700 else 0)
check("FL17c 8 slower is fine", not x.recs("slow"), x.recs("slow"))
x = Lap().drive(lambda i, m, ti: 8.0 if i == 0 and 500 < m < 650 else 0)
check("FL18 zone 2: +8 is inside the window", not x.recs(), x.recs())
x = Lap().drive(lambda i, m, ti: (50.0 if int(m / 90) % 2 else -50) if m > 1700 else 0)
check("FL19 zone 4: speed is free", not x.of("_rec"), x.of("_rec"))
A = {"fl_mode": "auto"}
x = Lap(A).drive(lambda i, m, ti: 0 if ti is None else {
    0: 15.0 if 1 < ti < 4 else 0, 1: 15.0 if 1 < ti < 1.2 else 0,
    2: 35.0 if 5 < ti < 6 else 0, 3: 8.0 if 1 < ti < 3 else 0}.get(i, 0))
before = len(x.of("_penalty"))
x.green()
p = {a["car"].number: a["recs"][0]["rule"] for a in x.of("_penalty")}
check("FL20 zone 1: +15 and +35 = DT, briefly nothing, +8 fine",
      p == {"1": "drive_through", "3": "drive_through"}, (p, x.recs()))
check("FL21 penalties only at the green, not a second time",
      before == 0 and len(x.green().of("_penalty")) == 2)
x = Lap().drive(lambda i, m, ti: 0 if ti is None or i != 0 else
                (15.0 if 0.5 < ti < 3 else 40.0 if 5.5 < ti < 7 else 0)).green()
check("FL22 two cases of one car: one penalty, the worse one named",
      len(x.recs()) == 2 and [round(a["recs"][0]["over"], -1) for a in x.of("_penalty")] == [40]
      and not x.of("_penalty")[0]["auto"], x.recs())
x = Lap({"fl_pace_kmh": 65}).drive().green()
check("FL23 fixed pace car speed 65, field at 80: the front row, the others follow", len(x.of("_penalty")) == 2)
x = Lap()
x.drive(until=200)
x.pos[0] += 21 / LEN                               # network jump
x.drive().green()
check("FL24 a network jump is not speeding", not x.recs(), x.recs())

# every car counts for itself, closing up is allowed (0.1.58)
late = lambda lo, hi: lambda i, m, ti: 40.0 if i == 8 and lo < b.L - b.pos[8] * b.L < hi else 0
b = Lap(n=9)
b.drive(late(760, 830)).green()
check("FL63 the leader is in zone 2, the last car not yet: free",
      not b.recs(), b.of("_rec"))
b = Lap(n=9)
b.pos[8] -= 150 / LEN                              # 150 m behind the others
b.drive(lambda i, m, ti: 30.0 if i == 8 and b.pos[6] - b.pos[8] > 14 / LEN else 0).green()
free = Lap(n=9)
free.pos[8] -= 150 / LEN
free.drive(lambda i, m, ti: 30.0 if i == 8 and m < 700 and free.pos[6] - free.pos[8] > 14 / LEN else 0).green()
check("FL64 closing up a gap of 150 m in zone 2 and braking again: no case",
      not b.of("_rec") and not free.of("_rec")
      and (free.pos[6] - free.pos[8]) * LEN < 60, free.of("_rec"))
x = Lap().drive(lambda i, m, ti: 30.0 if 450 < m < 600 else 0).green()
check("FL65 the front row is too fast, the others follow: only the front row",
      sorted(r["number"] for r in x.recs()) == ["1", "2"], x.recs())
x = Lap().drive(lambda i, m, ti: 25.0 if i in (4, 5) and 560 < m < 600 else 0).green()
check("FL66 too fast without a gap: a case", {"5", "6"} == {r["number"] for r in x.recs()}, x.recs())
x = Lap(n=40, noise=.02)


def bend(i, m, ti):                                # 40 km/h slower from 1000 to 900 m
    return -40.0 if 900 < x.L - x.pos[i] * x.L < 1000 else 0


x.drive(bend)
check("FL67 pace car's speed as long ago as the car is behind", x.auto._fl._for_car(
    x.rules, x.t, 1e9, 80.0, 80.0)[0] >= 80)

print("Places")
x = Lap(missing=(5,)).drive().green()
check("FL25 a place empty from the grid on: rows still right, no case",
      x.of("_begin")[0]["grid"] and not x.of("_rec") and not x.of("_lost"), x.acts)
# car 5 (row 3) passes car 3 (row 2) in zone 2
x = Lap().drive(lambda i, m, ti: 30.0 if i == 4 and 560 < m < 640 else 0).green()
r = x.recs("overtake")
check("FL26 overtaking in zone 2: a case with the other car",
      len(r) == 1 and r[0]["number"] == "5" and r[0]["other"] in ("#3 D3", "#4 D4")
      and r[0]["zone"] == 2 and r[0]["rule"] == "drive_through"
      and [a["car"].number for a in x.of("_penalty")] == ["5"], x.of("_rec"))
# car 3 spins in zone 2: everybody behind goes past
spin = lambda i, m, ti: -80.0 if i == 2 and m < 650 else 0
x = Lap().drive(spin).green()
check("FL27 car 3 spins: place lost, those going past did nothing wrong",
      [a["car"].number for a in x.of("_lost")] == ["3"]
      and not x.recs("overtake") and not x.recs("close"), x.acts)
# ... and car 5 behind it closes up into the empty place (level with car 4)
x = Lap().drive(lambda i, m, ti: spin(i, m, ti) or (
    8.0 if i == 4 and 400 < m < 505 else 0)).green()
r = x.recs("close")
check("FL28 closing up into the empty place: logged",
      [a["number"] for a in r] == ["5"] and r[0]["other"] == "#4 D4"
      and not x.recs("overtake"), x.of("_rec"))


def back(lo, hi):
    """Car 3 spins at 700 m and takes its place back between hi and lo m."""
    def f(i, m, ti):
        if i != 2:
            return 0
        if 660 < m < 700:
            return -80.0
        me, row = b.pos[2] * LEN, b.pos[3] * LEN
        return min(60.0, (row - me) * 3) if m < hi and row - me > .5 else 0
    return f


b = Lap(in_m=200)
b.drive(back(0, 640)).green()
check("FL29 spins and is back in his place before zone 1: no case",
      len(b.of("_lost")) == 1 and not b.recs("overtake") and not b.recs("close"), b.acts)
b = Lap(in_m=500)
b.drive(back(0, 450)).green()
check("FL30 takes it back in zone 1: logged (he belongs to the end)",
      {a["number"] for a in b.recs("overtake")} == {"3"} and b.recs("overtake")[0]["zone"] == 1, b.of("_rec"))
x = Lap()
x.drive(until=1800)
x.pos[0] -= 700 / LEN                              # the leader drops back
x.ids = [1, 0] + x.ids[2:]
x.drive()
check("FL31 the leader drops out in zone 4: the next car sets the zones",
      [round(a["to_go"], -1) for a in x.of("")] == [1500, 750], x.of(""))
x = Lap()
x.t_in = None
for i in x.ids:
    x.pos[i] = 0.3 - 0.0061 * i - random.random() * 0.003
x.drive()
check("FL32 iCAS started in the middle of the lap: zones yes, places not judged",
      len(x.of("")) == 2 and not x.of("_begin")[0]["grid"] and not x.recs("overtake"), x.acts)
quiet = [Lap(n=46, noise=.05).drive().green() for _ in range(3)]
check("FL33 138 clean cars with 5 cm position noise: no false case",
      not sum(len(q.of("_rec")) + len(q.of("_lost")) for q in quiet),
      [q.of("_rec")[:2] for q in quiet])

x = Lap()
x.pos[9] -= 0.7                                    # starts from far behind
x.drive().green()
check("FL39 a straggler most of a lap behind is not in front of anybody",
      not [a for a in x.of("_lost") if a["car"].number != "10"]
      and not x.recs("overtake"), x.acts)

x = Lap()
x.pos[8] += 0.05                                   # one car already 200 m ahead
x.drive().green()
check("FL40 a car away from the grid does not become the leader",
      x.auto._fl.zone == 0 and [round(a["to_go"], -1) for a in x.of("")] == [1500, 750]
      and abs(x.of("_begin")[0]["to_go"] - 4239) < 30, x.of("_begin"))
x = Lap(n=2)
x.drive().green()
y = Lap(n=1).drive().green()
check("FL41 two cars, one car: works", len(x.of("")) == 2 and len(y.of("")) == 2)

x = Lap().drive(lambda i, m, ti: 60.0 if ti and ti > 2 else 0, until=190)
n = len(x.of("_rec"))
x.flags |= 0x4                                     # green flag, state still PARADE LAPS
x.drive(lambda i, m, ti: 60.0, until=-60).green()
check("FL60 the green FLAG ends the check at once, judged once",
      n == 0 and x.of("_rec") and len(x.of("_points")) == 1 and len(x.of("_begin")) == 1
      and max(a["rec"]["t"] + a["rec"]["secs"] for a in x.of("_rec")) < x.t - 1.5, x.of("_rec")[:2])
x = Lap(flags=0x204).drive(lambda i, m, ti: 30.0 if ti and i == 0 else 0).green()
check("FL61 green bit on all the time: not taken for the start", len(x.recs()) == 1, x.acts)

print("Report")
x = Lap().drive(lambda i, m, ti: 30.0 if i == 4 and 560 < m < 640 else 0).green()
x.st.formation[0]["driver"] = "=Müller; Jörg"
rows = list(csv.reader(io.StringIO(formation.report_csv(x.st.formation).lstrip("\ufeff")), delimiter=";"))
d = [dict(zip(rows[0], r)) for r in rows[1:]]
sp = [q for q in d if q["Verstoss"] == "Zu schnell"]
ov = [q for q in d if q["Verstoss"] == "Ueberholt"]
check("FL34 CSV: speed and place cases",
      all(len(r) == len(rows[0]) for r in rows) and any(q["Fahrer"] == "'=Müller; Jörg" for q in d)
      and sp and "," in sp[0]["Tempo km/h"] and sp[0]["Strafe laut Regel"] == "Drive Through"
      and ov and ov[0]["Betroffenes Auto"] and ov[0]["Tempo km/h"] == ""
      and ov[0]["Zone"].startswith("Zone 2"), rows)
st2 = RaceState()
st2.load_saved(x.st.to_saved())
check("FL35 kept over an iCAS restart (autosave)", st2.formation == x.st.formation)

try:
    import fastapi  # noqa: F401
except ImportError:
    print("  --   engine test skipped (no fastapi)")
else:
    from backend import server
    e = server.Engine(force_sim=True)
    sent, dash = [], []
    e._chat_capable = lambda: True
    e.source.send_chat = lambda text, *a, **k: sent.append(text) or "sent"
    e.chat_cfg = dict(e.chat_cfg, enabled=True)
    e.stream_cfg = dict(e.stream_cfg, enabled=False)
    e.driverfeed.send = lambda *a, **k: dash.append(a) or True

    def run(mode):
        x = Lap({"fl_mode": mode})
        x.drive(lambda i, m, ti: 35.0 if ti and i == 0 and 4 < ti < 5 else
                15.0 if ti and i == 1 and 1 < ti < 4 else
                -80.0 if i == 6 and m < 500 else 0).green()
        e.state, e.steward_cfg = x.st, x.rules
        x.st.formation = []
        sent.clear()
        dash.clear()
        for a in x.acts:
            e._steward_action(a)
        return x, " | ".join(ev.text for ev in x.st.events)

    x, log = run("sim")
    check("FL36 SIMULATION: nothing to the chat or the dashes, all in the log",
          sent == [] and dash == [] and "SIMULATED message (not sent" in log
          and "Build grid formation" in log and "DRIVE THROUGH due (not given" in log
          and "#7 D7 has lost his place" in log, (sent, dash, log))
    x, log = run("messages")
    check("FL37 messages mode: the two messages, no penalty",
          sent == ["/all Build grid formation", "/all Keep grid formation"], sent)
    x, log = run("auto")
    check("FL38 auto: !black D for both, the report says so",
          "!black #2 D" in sent and "!black #1 D" in sent and
          sorted(r["given"] for r in x.st.formation if r["given"])
          == ["DRIVE THROUGH"] * 2, (sent, x.st.formation))

    # mode "warn" (Paul Ricard, 2027-01-05): private warnings, no penalty
    def warn(mode="warn", wait=61, chat=True, other=None):
        x = Lap({"fl_mode": mode})
        x.drive(lambda i, m, ti: 35.0 if ti and i == 0 and 4 < ti < 5 else
                16.0 if i == 0 and 500 < m < 600 else       # two cases: one warning
                16.0 if i == 1 and 540 < m < 600 else
                30.0 if i < 2 and 1100 < m < 1200 else      # zone 3: not checked
                8.0 if ti and i == 3 else 0).green()
        early = len(x.of("_warn"))
        x.t += wait
        x.frame(other or "RACING")
        x.t += 1
        x.frame("RACING")
        e.state, e.steward_cfg = x.st, x.rules
        e.chat_cfg["enabled"] = chat
        x.st.formation = []
        sent.clear()
        dash.clear()
        for a in x.acts:
            e._steward_action(a)
        e.chat_cfg["enabled"] = True
        return x, early, " | ".join(ev.text for ev in x.st.events)

    x, early, log = warn()
    w = sorted(s for s in sent if "WARNING" in s)
    check("FL52 warn: one private warning per car, zones 2 + 1 only, after a minute",
          early == 0 and len(x.of("_warn")) == 1 and len(w) == 2
          and w[0].startswith("/1 START WARNING: ZONE 1 10") and w[0].endswith(
              "KM/H (MAX 90). FROM THE NEXT RACE ON: DRIVE THROUGH")
          and w[1].startswith("/2 START WARNING: ZONE 2 9"), (early, sent))
    check("FL53 warn: the two messages too, no penalty, nothing for CLS",
          sent[:2] == ["/all Build grid formation", "/all Keep grid formation"]
          and len(sent) == 4 and not any("!" in s for s in sent)
          and "NOT registered in CLS" in log, sent)
    check("FL54 the CSV says so", sorted(r["given"] for r in x.st.formation if r["given"])
          == ["Verwarnung"] * 2, x.st.formation)
    b = Lap({"fl_mode": "warn"})
    b.drive(lambda i, m, ti: 30.0 if i == 4 and 560 < m < 640 else 0).green()
    b.t += 61
    b.frame("RACING")
    car, recs = b.of("_warn")[0]["cars"][0]
    text = steward.fill_zone(b.rules["fl_warn_text"], car, recs)
    check("FL62 speed and place in one message", "KM/H (MAX 90) + ZONE 2 OVERTOOK #" in text
          and len(text) < 115, text)
    check("FL55 not before the minute is over", not warn(wait=30)[0].of("_warn"))
    x, early, log = warn(chat=False)
    check("FL56 chat off: said in the log", sent == [] and "NOT sent (chat off) to #1 D1" in log)
    check("FL57 other modes: no warnings", not any(warn(m)[0].of("_warn")
                                                   for m in ("sim", "messages", "auto")))
    check("FL58 race left before: none", not warn(other="COOLDOWN")[0].of("_warn"))
    c = steward.clean({"fl_tol_kmh": 5.0, "fl_start_tol_kmh": 1.0, "fl_mode": "warn"})
    d = steward.clean(dict(c, fl_tol_kmh=5.0, fl_start_tol_kmh=1.0))
    check("FL59 saved rules: old 5 / 1 become 10 / 10 once, set by hand again they stay",
          (c["fl_tol_kmh"], c["fl_start_tol_kmh"], c["fl_mode"]) == (10, 10, "warn")
          and (d["fl_tol_kmh"], d["fl_start_tol_kmh"]) == (5, 1)
          and steward.clean({"fl_tol_kmh": 7})["fl_tol_kmh"] == 7, (c["fl_tol_kmh"], d["fl_tol_kmh"]))

    # penalty points for the CLS pool
    from backend import clspoints
    posts = []
    real_send = clspoints.send
    ans = [(200, {"ok": True, "round": 3, "registered": [{"driver": "D1", "points": 1}],
                  "unknown": ["D9"]})]

    def poster(url, token, body):
        posts.append((url, token, body))
        return ans.pop(0) if len(ans) > 1 else ans[0]
    clspoints.send = lambda cfg, body, on_line: real_send(
        cfg, body, on_line, poster=poster, sleep=lambda s: None, thread=False)
    e.driverfeed.cfg = {"enabled": False, "url": "cls.test/", "token": "tok"}
    e.league.current = {"slug": "cas-gt3-wct"}

    def points_run(mode, extra=None, token="tok", **rules):
        x = Lap(dict({"fl_mode": mode}, **rules))
        x.drive(extra or (lambda i, m, ti: 35.0 if ti and i == 0 and 4 < ti < 5 else
                          16.0 if i == 1 and 540 < m < 600 else
                          30.0 if i < 2 and 1100 < m < 1200 else 0)).green()
        e.state, e.steward_cfg = x.st, x.rules
        e.driverfeed.cfg["token"] = token
        for c in x.st.cars.values():
            c.user_id = 1000 + c.car_idx
        x.st.formation = []
        posts.clear()
        for a in x.acts:
            e._steward_action(a)
        e._drain_stream_log()
        return x, " | ".join(ev.text for ev in x.st.events)

    x, log = points_run("sim")
    check("FL42 simulation: points only in the log, nothing to CLS",
          posts == [] and "penalty points due (NOT registered in CLS, only logged): "
          "#2 D2 1, #1 D1 1" in log, log)
    x, log = points_run("messages")
    check("FL43 messages mode: nothing to CLS either", posts == [])
    x, log = points_run("auto")
    b = posts[0][2] if posts else {}
    check("FL44 auto: one point per offence, zone 3 none",
          len(posts) == 1 and posts[0][0] == "https://cls.test/api/race-control/penalties"
          and posts[0][1] == "tok" and b["league"] == "cas-gt3-wct"
          and b["subsession_id"] == 2 and b["session_num"] == 3
          and sorted((p["cust_id"], p["points"]) for p in b["penalties"]) == [(1000, 1), (1001, 1)],
          posts)
    check("FL45 the reason names zone and speed; the answer is in the log",
          b["penalties"][0]["reason"] == "Startzonen, 1 Verstoß (Zone 2: 96 km/h statt max. 90)"
          and "round 3: registered D1 1 - NOT in this season: D9" in log, (b, log))
    x, log = points_run("auto", lambda i, m, ti: 35.0 if i == 0 and m > 100 and
                        m < 740 and int(m / 60) % 2 else 0)
    p = posts[0][2]["penalties"][0]
    n = sum(1 for r in x.st.formation if r["rule"] in formation.OFFENCES)
    check(f"FL46 {n} offences of one driver: at most 4 points, the CSV adds up",
          n > 4 and p["points"] == 4 and sum(r.get("points", 0) for r in x.st.formation) == 4
          and f"{n} Verstöße" in p["reason"], (n, p))
    x, log = points_run("auto", fl_points=2, fl_points_max=3)
    check("FL47 points and maximum adjustable",
          {p["points"] for p in posts[0][2]["penalties"]} == {2})
    x, log = points_run("auto", fl_points=0)
    check("FL48 0 points = nothing", posts == [])
    x, log = points_run("auto", token="")
    check("FL49 no token: said in the log", posts == [] and "NOT sent to CLS: no CLS token" in log, log)
    ans[:] = [(0, {"error": "timeout"}), (502, {}), (200, {"ok": True, "round": 3, "registered": []})]
    x, log = points_run("auto")
    check("FL50 CLS not reached: tried again", len(posts) == 3 and "trying again" in log)
    ans[:] = [(409, {"error": "No round of cas-gt3-wct is being raced now"})]
    x, log = points_run("auto")
    check("FL51 CLS refuses: once, with the reason",
          len(posts) == 1 and "NOT registered (No round of" in log, log)
    clspoints.send = real_send

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
