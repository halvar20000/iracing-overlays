"""Tests for the launcher's stream wizard (stream_wizard.py), the iCAS league
pin (racecontrol/backend/league.py) and the /stream pick (stream_mode.py).
Offline: CLS is faked.   python3 test_stream_wizard.py   [--tk = drive the
real dialog too; needs tkinter + a display, e.g. xvfb-run]"""

import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "racecontrol" / "backend"))

import stream_wizard as W  # noqa: E402

FAILS = []


def check(name, cond, info=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -- {info}"))
    if not cond:
        FAILS.append(name)


NOW = time.time()
TODAY_ISO = datetime.fromtimestamp(NOW).strftime("%Y-%m-%dT18:45:00Z")
LEAGUES = {"leagues": [
    {"slug": "cas-sfl-cup", "name": "CAS SFL Cup",
     "seasons": [{"id": "sfl9", "name": "9th Season", "status": "OPEN_REGISTRATION", "proAmEnabled": False}]},
    {"slug": "cas-gt3-wct", "name": "CAS GT3 WCT",
     "seasons": [{"id": "wct16", "name": "16th Season", "status": "OPEN_REGISTRATION", "proAmEnabled": True},
                 {"id": "wct15", "name": "15th Season", "status": "ACTIVE", "proAmEnabled": True}]},
]}


def fake_get(url, timeout=8):
    if url.endswith("/api/overlay/leagues"):
        return LEAGUES
    if "league=cas-sfl-cup" in url:
        return {"league": {"name": "CAS SFL Cup"}, "season": {"id": "sfl9", "name": "9th Season"},
                "rounds": [{"number": 3, "name": "Monza", "track": "Monza GP", "startsAt": TODAY_ISO,
                            "status": "UPCOMING", "streamer": "AI-Streamer"}]}
    raise OSError("offline")


def base_dir():
    d = Path(tempfile.mkdtemp())
    (d / "racecontrol" / "data").mkdir(parents=True)
    return d


# -- context ------------------------------------------------------------------------
b = base_dir()
(b / "racecontrol" / "data" / "steward_profiles.json").write_text(json.dumps(
    {"active": "GT3 WCT", "profiles": {"GT3 WCT": {}, "SFL": {}}, "leagues": {"GT3 WCT": "cas-gt3-wct"}}))
(b / "replay_pc_config.json").write_text(json.dumps({"url": "http://192.168.86.73:5000", "scene": "Replay"}))
ctx = W.load_context(get_json=fake_get, now=NOW, base=b)
check("C1 leagues from CLS", [lg["slug"] for lg in ctx["leagues"]] == ["cas-sfl-cup", "cas-gt3-wct"], ctx["leagues"])
check("C2 ACTIVE season first", ctx["leagues"][1]["seasons"][0]["id"] == "wct15", ctx["leagues"][1])
check("C3 today's race", len(ctx["races"]) == 1 and ctx["races"][0]["league"] == "cas-sfl-cup"
      and ctx["races"][0]["season_id"] == "sfl9", ctx["races"])
check("C4 profiles + mapping", ctx["profiles"] == ["GT3 WCT", "SFL"]
      and ctx["profile_leagues"] == {"cas-gt3-wct": "GT3 WCT"}, ctx)
check("C5 replay url", ctx["replay_url"] == "http://192.168.86.73:5000")
check("C6 mode from CLS streamer", W.suggest_mode(ctx["races"][0], {}) == "ki")
dead = W.load_context(get_json=lambda u, timeout=8: (_ for _ in ()).throw(OSError("down")), now=NOW, base=b)
check("C7 CLS down = no raise, error text", dead["leagues"] == [] and "CLS" in dead["error"], dead["error"])

# -- plan / apply: SFL KI stream, iCAS on this PC --------------------------------------
(b / "championship_config.json").write_text(json.dumps(
    {"league_slug": "cas-pccd", "season_id": "old", "league_mode": "manual", "refresh_seconds": 60}))
(b / "proam_config.json").write_text(json.dumps({"league_slug": "cas-gt3-wct", "season_id": "wct14", "mode": "auto"}))
ans = {"mode": "ki", "league": "cas-sfl-cup", "season_id": "sfl9", "icas": True, "profile": "SFL",
       "replay": False, "start": True}
ch = W.plan(ans, ctx, base=b)
files = [c["file"] for c in ch]
check("P1 changes: champ, proam, replay, pin", files == ["championship_config.json", "proam_config.json",
                                                          "replay_pc_config.json", "racecontrol/data/league_pin.json"], files)
tags = W.apply(ch, ans, base=b)
champ = json.loads((b / "championship_config.json").read_text())
check("P2 champ fixed on SFL 9th, other keys kept", champ == {"league_slug": "cas-sfl-cup", "season_id": "sfl9",
                                                              "league_mode": "manual", "refresh_seconds": 60}, champ)
proam = json.loads((b / "proam_config.json").read_text())
check("P3 old Pro/Am season pin cleared (22.12. trap)", proam.get("season_id") is None
      and proam.get("mode") == "auto", proam)
rp = json.loads((b / "replay_pc_config.json").read_text())
check("P4 replay PC off, url kept as url_off", rp["url"] == "" and rp["url_off"] == "http://192.168.86.73:5000", rp)
pin = json.loads((b / "racecontrol" / "data" / "league_pin.json").read_text())
check("P5 iCAS pin", pin["slug"] == "cas-sfl-cup" and pin["profile"] == "SFL" and pin["day"] == W.today_iso(), pin)
check("P6 restart tags", "champ" in tags and "standings" in tags and "racectrl" in tags, tags)
check("P7 answers remembered", json.loads((b / "stream_wizard.json").read_text())["league"] == "cas-sfl-cup")
check("P8 second plan = nothing to do", W.plan(ans, W.load_context(get_json=fake_get, now=NOW, base=b), base=b) == [],
      W.plan(ans, ctx, base=b))

# replay back on
ans2 = dict(ans, replay=True)
ch = W.plan(ans2, W.load_context(get_json=fake_get, now=NOW, base=b), base=b)
W.apply(ch, ans2, base=b)
rp = json.loads((b / "replay_pc_config.json").read_text())
check("P9 replay PC back on", rp["url"] == "http://192.168.86.73:5000" and "url_off" not in rp, rp)

# WCT Pro/Am season
ans3 = {"mode": "mensch", "league": "cas-gt3-wct", "season_id": "wct15", "icas": False, "profile": "",
        "replay": None, "start": False}
W.apply(W.plan(ans3, ctx, base=b), ans3, base=b)
proam = json.loads((b / "proam_config.json").read_text())
check("P10 Pro/Am season set for a Pro/Am season", proam["league_slug"] == "cas-gt3-wct"
      and proam["season_id"] == "wct15", proam)
check("P11 iCAS off = an older pin of today is removed",
      not (b / "racecontrol" / "data" / "league_pin.json").exists())

# auto
ans4 = dict(ans3, league="auto", season_id=None)
ch = W.plan(ans4, ctx, base=b)
W.apply(ch, ans4, base=b)
champ = json.loads((b / "championship_config.json").read_text())
check("P12 auto: league_mode auto", champ["league_mode"] == "auto", champ)
check("P13 auto: no iCAS pin", not (b / "racecontrol" / "data" / "league_pin.json").exists())

# -- start tags ------------------------------------------------------------------------
ALL = ["dashboard", "grid", "champ", "racectrl"]
check("S1 KI without iCAS", W.start_tags("ki", ALL, False) == ["dashboard", "grid", "champ"])
check("S2 KI with iCAS", W.start_tags("ki", ALL, True) == ALL)
check("S3 steward = iCAS only", W.start_tags("steward", ALL, False) == ["racectrl"])

# -- iCAS league pin ----------------------------------------------------------------------
import league as L  # noqa: E402

pp = b / "pin.json"
pp.write_text(json.dumps({"slug": "cas-sfl-cup", "name": "CAS SFL Cup", "profile": "SFL", "day": W.today_iso()}))
check("L1 today's pin read", (L.read_pin(pp) or {}).get("profile") == "SFL")
check("L2 yesterday's pin ignored", L.read_pin(pp, today="2000-01-01") is None)
pp.write_text(json.dumps({"slug": "auto", "day": W.today_iso()}))
check("L3 auto pin = none", L.read_pin(pp) is None)
pp.write_text(json.dumps({"slug": "cas-sfl-cup", "name": "CAS SFL Cup", "profile": "SFL", "day": W.today_iso()}))


class _Det:
    def detect(self, ids):
        return {"league_slug": "cas-gt3-wct", "league_name": "CAS GT3 WCT", "matched": 9, "drivers": 10}


class _Car:
    _seen, user_id = True, 7


class _St:
    cars = {1: _Car()}


lg = L.League(detector=_Det(), pin_path=pp)
cur = lg.update(_St())
check("L4 pin wins over the field detection", cur and cur["slug"] == "cas-sfl-cup" and cur["pinned"], cur)
pp.unlink()
lg._next = 0
cur = lg.update(_St())
check("L5 no pin = detection as before", cur and cur["slug"] == "cas-gt3-wct" and not cur.get("pinned"), cur)

# -- /stream pick ----------------------------------------------------------------------------
import stream_mode  # noqa: E402

sm = stream_mode.StreamMode(None, lambda: {}, get_json=fake_get, clock=lambda: NOW)
r = sm.picked_race({"league": "cas-sfl-cup", "season_id": "sfl9"})
check("M1 pick of today's league = today's race", r and r["round"] == 3 and r["season_id"] == "sfl9", r)
r = sm.picked_race({"league": "cas-gt3-wct", "season_id": "wct15", "league_name": "CAS GT3 WCT", "season": "15th"})
check("M2 pick of another league = league / season only", r and r["league"] == "cas-gt3-wct"
      and r["season_id"] == "wct15" and r.get("picked") and not r["track"], r)
r = sm.picked_race({"league": "auto"})
check("M3 auto = today's race", r and r["league"] == "cas-sfl-cup", r)
posted = []
sm2 = stream_mode.StreamMode(None, lambda: {}, get_json=lambda u, timeout=12: (
    {"config": {"league_slug": "cas-pccd", "league_mode": "manual"}} if u.endswith("/api/config") else fake_get(u)),
    post_json=lambda u, b, timeout=5: posted.append((u, b)), clock=lambda: NOW)
items = []
sm2._champ_auto = True
sm2._champ(None, {"champ_url": "http://x:5010"}, True, lambda *a, **k: items.append((a, k)))
check("M4 auto pick sets 5010 league_mode auto", posted and posted[0][1] == {"league_mode": "auto"}
      and items and items[0][1].get("changed"), (posted, items))

# -- Tk dialog (optional) --------------------------------------------------------------------
if "--tk" in sys.argv:
    import tkinter as tk
    root = tk.Tk()
    colors = {"bg": "#0a0a0f", "panel": "#1b1b26", "text": "#e6e6ef", "muted": "#8a8aa0", "accent": "#e63946",
              "accent2": "#ff6b35", "ok": "#4ade80", "warn": "#ffd166", "bad": "#ff4d6d"}
    tb = base_dir()
    (tb / "racecontrol" / "data" / "steward_profiles.json").write_text(json.dumps(
        {"profiles": {"GT3 WCT": {}, "SFL": {}}, "leagues": {"GT3 WCT": "cas-gt3-wct"}}))
    (tb / "replay_pc_config.json").write_text(json.dumps({"url": "http://192.168.86.73:5000"}))
    W.load_context.__defaults__ = (fake_get, NOW, tb)
    got = []
    shots = sys.argv[sys.argv.index("--tk") + 1] if len(sys.argv) > sys.argv.index("--tk") + 1 else ""
    d = W.WizardDialog(root, colors, lambda a, c, x: got.append((a, c)), base=tb)

    def snap(name):
        if shots:
            import subprocess
            root.update()
            subprocess.run(["import", "-window", str(d.win.winfo_id()), f"{shots}/{name}.png"])

    def step(n=0):
        if d.ctx is None:
            return root.after(100, step)
        seq = [lambda: snap("1_mode"), d.next, lambda: snap("2_league"), d.next,
               lambda: d.v_icas.set(True), lambda: d.show(2), lambda: snap("3_pc"),
               lambda: d.v_profile.set("SFL"), d.next, lambda: snap("4_sum"), d.next]
        if n < len(seq):
            seq[n]()
            root.after(250, lambda: step(n + 1))
        else:
            root.after(200, root.destroy)
    root.after(100, step)
    root.mainloop()
    a, c = got[0] if got else ({}, [])
    check("T1 dialog: KI suggested, SFL race picked, iCAS + profile",
          a.get("mode") == "ki" and a.get("league") == "cas-sfl-cup" and a.get("season_id") == "sfl9"
          and a.get("icas") and a.get("profile") == "SFL", a)
    check("T2 dialog: planned changes incl. pin + replay", any(x["file"].endswith("league_pin.json") for x in c), c)

print(f"\n{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAIL'}")
sys.exit(1 if FAILS else 0)
