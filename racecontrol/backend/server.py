"""iCASControl - application server.

Runs the race loop, streams live race state to the browser dashboard over a
WebSocket, and serves the front-end.  Start it with::

    python -m backend.server                 # auto-detect iRacing, else simulator
    python -m backend.server --sim            # force the simulator
    python -m backend.server --port 8090      # use a different port

Then open  http://localhost:8080  in a browser.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import re
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from backend import APP_NAME, __version__
from backend import access, chat, clspoints, driverfeed, follow, formation, league, obsbar, proam, uisize, startban, steward, stream, tunnel
from backend.race_state import RaceState, save_json
from backend.sources.base import DataSource
from backend.sources.simulator import SimulatorSource
from backend.sources.iracing_source import IRacingSource
from backend.sources.replay_source import ReplaySource

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
SNAPSHOT_HZ = 11            # how often the dashboard is refreshed
RECHECK_IRACING_EVERY = 5.0  # seconds between iRacing detection attempts
# Autosave: the race log, every steward decision and the incident baseline
# go to data/<SessionID-SubSessionID>.json, so a crash or restart of this PC
# mid-race picks the race up again (IEC Sebring 2026: the race-control PC
# crashed and every count came back doubled).
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
AUTOSAVE_S = 10.0           # save at most this often when something changed
AUTOSAVE_MAX_AGE_S = 12 * 3600
LOCAL_MAX_AGE_S = 3 * 3600  # offline / test sessions (id 0-0): same track only


class Engine:
    """Owns the data source, the race state and all connected clients."""

    def __init__(self, force_sim: bool = False,
                 replay_path: Optional[str] = None,
                 replay_speed: float = 1.0) -> None:
        self.force_sim = force_sim
        self.replay_path = replay_path
        self.replay_speed = replay_speed
        self.state = RaceState()
        self.running = True                       # the RUN / STOP toggle
        # connected dashboards -> {"name", "place", "token"} (multi-steward)
        self.clients: dict[WebSocket, dict] = {}
        self.access_cfg = access.load_config()
        self.tokens: dict[str, str] = {}      # download token -> steward name
        self._stewards_sig = None
        self.source: DataSource = self._select_source()
        self._last_event_rev = -1
        self._last_track_rev = -1
        self._last_iracing_check = 0.0
        self._restored_key: Optional[str] = None
        self._saved_rev = -1
        self._saved_at = 0.0
        self.chat_cfg = chat.load_config()
        self.stream_cfg = stream.load_config()
        self.steward_cfg = steward.load_config()
        self.profiles = steward.Profiles()
        self.profiles.seed(self.steward_cfg)
        self.auto = steward.AutoSteward()
        self.proam = proam.ProAm()            # CLS PRO / AM (GT3 WCT)
        self.league = league.League()         # CLS league -> steward profile
        self.startban = startban.StartBan()   # CLS start ban -> !remove
        self._league_seen: Optional[str] = None
        # (laps, deadline) - !pacelaps for an auto caution once it is out
        self._pending_laps: Optional[tuple[int, float]] = None
        self._stream_lock = threading.Lock()
        self._stream_log: list[str] = []
        self.banner = stream.BannerOut(self._banner_done)
        # the same lines onto the drivers' dashes (CAS SimHub plugin, via CLS)
        self.driverfeed = driverfeed.DriverFeed(on_result=self._driverfeed_done)
        self._driverfeed_err = ""
        # multi-steward: follow a main iCAS (SUPP) / internet access (tunnel)
        self.follower = follow.Follower()
        self.tunnel = tunnel.Tunnel()
        self._start_obs_still()               # iRacing was running before iCAS

    def _start_obs_still(self) -> None:
        """Look for OBS (bar / still while iCAS types: obsbar, obsfreeze)."""
        fz = self._cover_settings()
        if fz is not None:
            fz.start()

    def _cover_settings(self):
        fz = getattr(self.source, "obs_freeze", None)
        if fz is None:
            return None
        fz.mode = obsbar.clean_mode(self.chat_cfg)
        fz.enabled = fz.mode != "off"
        fz.box = obsbar.clean_box(self.chat_cfg.get("cover_box"))
        fz.url = f"http://localhost:{self.tunnel.port}/cover"
        # the RC banner (5019) already shows the text: the bar stays neutral
        fz.show_text = not self.stream_cfg.get("enabled")
        fz.sub = str(self.state.session_track or "")
        return fz

    # -- source management --------------------------------------------------

    def _select_source(self) -> DataSource:
        if self.replay_path:
            rep = ReplaySource(self.replay_path, self.replay_speed)
            if rep.connect():
                print(f"[engine] REPLAY mode - {self.replay_path}")
                return rep
            print("[engine] Replay log could not be loaded - falling back.")
        if not self.force_sim and IRacingSource.available():
            ir = IRacingSource()
            if ir.connect():
                print("[engine] iRacing detected - using LIVE iRacing data.")
                return ir
        if not self.force_sim and not IRacingSource.available():
            print("[engine] pyirsdk not available on this platform.")
        sim = SimulatorSource()
        sim.connect()
        mode = "forced" if self.force_sim else "iRacing not detected"
        print(f"[engine] Running in SIMULATOR mode ({mode}).")
        return sim

    def maybe_upgrade_to_iracing(self) -> None:
        """If we're on the simulator but iRacing appears, switch to it live."""
        if self.force_sim or self.source.name in ("iracing", "replay"):
            return
        if not IRacingSource.available():
            return
        now = time.monotonic()
        if now - self._last_iracing_check < RECHECK_IRACING_EVERY:
            return
        self._last_iracing_check = now
        ir = IRacingSource()
        if ir.connect():
            print("[engine] iRacing now detected - switching to LIVE data.")
            with contextlib.suppress(Exception):
                self.source.disconnect()
            self.source = ir
            self._start_obs_still()
            self._fresh_state("Switched to live iRacing data")

    def _fresh_state(self, note: str) -> None:
        """A new RaceState (real race after the demo, another hosted session).
        Its revisions start at 0 again - the old state's could be the SAME
        numbers (demo map = track rev 1, the real track = rev 1 too), and the
        browsers were never sent the new map (Johann: Silverstone stayed)."""
        self.state = RaceState()
        self._restored_key = None
        self._last_event_rev = self._last_track_rev = -1
        self._saved_rev = -1
        self._league_seen = None        # a new session: look at the league again
        self.startban.reset()
        self.state.note_system(note)

    # -- the race loop ------------------------------------------------------

    def tick(self) -> None:
        if not self.running:
            return
        self.maybe_upgrade_to_iracing()
        try:
            frame = self.source.poll()
        except Exception as exc:                  # never let the loop die
            print(f"[engine] source poll error: {exc}", file=sys.stderr)
            frame = None
        if frame is not None:
            self._check_new_session(frame)
            self.state.steward_rules = self.steward_cfg
            self.state.ingest(frame)
        if frame is not None and not self.follower.active:
            # following a main iCAS: its Auto Steward / autosave count, not
            # ours (own iRacing only for replay + camera)
            self._maybe_restore()
            if self.steward_cfg.get("pro_enabled"):
                self.proam.apply(self.state)
            self._auto_profile()
            for act in self.startban.check(self.state, self.steward_cfg,
                                           self.league.current):
                self._ban_action(act)
            for act in self.auto.check(self.state, self.steward_cfg):
                self._steward_action(act)
            self._maybe_caution_laps()
            self._check_caution_failed()
            self._maybe_autosave()
        # Surface any messages the source generated (auto cautions, etc.).
        drain = getattr(self.source, "drain_command_log", None)
        if callable(drain):
            for line in drain():
                if self.follower.active:
                    # our own log is not on screen while following: a toast
                    # (e.g. "Replay jump did not land")
                    self.follower.outbox.append({"type": "ack", "text": line})
                else:
                    self.state.note_system(line, category="flag")
        self._drain_stream_log()

    # -- Auto Steward (step 3c) ------------------------------------------------

    def _auto_profile(self) -> None:
        """0.1.39: the league's drivers are in the session -> load the
        profile that belongs to it, once per session and league (a profile
        chosen by hand afterwards stays)."""
        if self.state.in_replay:
            return
        lg = self.league.update(self.state)
        if not lg or lg["slug"] == self._league_seen:
            return
        self._league_seen = lg["slug"]
        name = self.profiles.for_league(lg["slug"])
        if lg.get("pinned"):
            # the stream wizard chose league + profile for today
            who = f"{lg['name']} (chosen in the launcher's stream wizard)"
            want = lg.get("profile") or ""
            if want and want in self.profiles.items:
                if name != want:
                    self.profiles.set_league(want, lg["slug"])   # remember it
                name = want
        else:
            who = f"{lg['name']} ({lg['matched']} of {lg['drivers']} drivers)"
        if not name:
            self.state.note_system(f"League {who} - no Auto Steward profile "
                                   f"belongs to it (Rules: League)")
            return
        if name == self.profiles.active:
            self.state.note_system(f"League {who} - Auto Steward profile "
                                   f"'{name}' is active")
            return
        cfg = self.profiles.load(name, self.steward_cfg)
        if cfg is None:
            return
        self.steward_cfg = cfg
        steward.save_config(cfg)
        self.state.note_system(f"League {who} - Auto Steward profile "
                                    f"'{name}' loaded: incidents "
                                    f"{steward.describe(cfg)}")

    def _ban_action(self, act: dict) -> None:
        """Start ban (0.1.43): message, then !remove (see startban.py)."""
        st, car = self.state, act["car"]
        who = f"#{car.number} {car.driver}"
        why = f"{act['reason']} ({act['round']})"
        if act["type"] == "ban_would":
            st.note_system(f"START BAN: {who} - {why} - would be removed, "
                           f"Auto Steward is OFF", category="flag")
            return
        if act["type"] == "ban_notice":
            grace = int(self.steward_cfg.get("ban_grace_s") or 0)
            ev = st._log("penalty", f"START BAN: {who} - {why} - removal "
                         f"in {grace}s", car=car)
            ev.kind, ev.source = "start_ban", "auto"
            text = str(self.steward_cfg.get("ban_text") or "").strip()
            if text:
                self.to_iracing("notify", car=car, msg=text)
            return
        result = self.to_iracing("remove", car=car, msg=act["reason"])
        ev = st._log("penalty", f"START BAN: {who} removed from the session"
                     f"{'' if act['try'] == 1 else ' (try %d)' % act['try']} - "
                     f"{result}", car=car)
        ev.kind, ev.source = "start_ban", "auto"

    def _steward_action(self, act: dict) -> None:
        st = self.state
        kind = act["type"]
        if kind == "caution":
            who = ", ".join("#" + n for n in act["numbers"][:8])
            why = (f"{act['points']}x within {act['window']:.0f}s "
                   f"({act['cars']} cars: {who})")
            if act["mode"] == "auto":
                ev = st._log("flag", f"AUTO STEWARD: FULL COURSE CAUTION - {why}",
                             lap=st._leader_lap())
                ev.kind, ev.source = "auto_caution", "auto"
                result = self.to_iracing("pace_deploy", verify=("yellow", -1))
                st.note_system(f"Auto caution: {result}", category="flag")
                self._want_caution_laps()
            else:
                ev = st._log("flag", f"AUTO STEWARD: full course caution? - "
                             f"{why}", lap=st._leader_lap())
                ev.kind, ev.source = "auto_caution_ask", "auto"
        elif kind == "caution_short":
            ev = st._log("flag", f"AUTO STEWARD: short caution - lap 0 = "
                         f"leader lap {act['lap0']}, then {act['laps']} lap(s) "
                         f"behind the pace car", lap=act["lap0"])
            ev.kind, ev.source = "auto_caution_short", "auto"
        elif kind == "caution_pits":
            result = self.to_iracing("pit_open")
            st.note_system(f"Short caution: pits open - {result}", category="flag")
        elif kind == "caution_laps":
            self._pending_laps = None           # the plan sets the length now
            result = self.to_iracing("pace_laps", n=act["n"])
            who = (f"pace car crossed the line ({act.get('cross')}x under this "
                   f"caution)" if act.get("by") == "pace car"
                   else "leader in lap 2 (no pace car data)")
            st.note_system(f"Short caution: {who} - {act['n']} caution lap(s)"
                           f"{'' if act.get('try', 1) == 1 else ' again (no one-to-green yet, try %d)' % act['try']}"
                           f" - {result}", category="flag")
        elif kind == "caution_wave":
            nums = ", ".join("#" + c.number for c in act["cars"])
            ev = st._log("flag", f"AUTO STEWARD: short caution - wave around "
                         f"the lapped cars ({'behind their class leader' if act['mode'] == 'class' else 'behind the leader'}): "
                         f"{nums}", lap=st._leader_lap())
            ev.kind, ev.source = "auto_caution_wave", "auto"
            for c in act["cars"]:
                self.to_iracing("wave_around", car=c,
                                verify=CHAT_VERIFY_KIND.get("wave_around"))
        elif kind == "one_to_green":
            ev = st._log("message", f"AUTO STEWARD: one to green - RC message "
                         f"to all: {act['text']}", lap=st._leader_lap())
            ev.kind, ev.source = "auto_one_to_green", "auto"
            # the RC banner shows iRacing's own "SAFETY CAR IN THIS LAP"
            self.to_iracing("message_all", msg=act["text"])
        elif kind == "start_zone":
            ev = st._log("message", f"AUTO STEWARD: start zone ({act['when']}) "
                         f"- RC message to all: {act['text']}",
                         lap=st._leader_lap())
            ev.kind, ev.source = "auto_start_zone", "auto"
            self.to_iracing("message_all", msg=act["text"])
        elif kind.startswith("formation"):
            self._formation_action(act)
        elif kind in ("chat_off", "chat_on"):
            off = kind == "chat_off"
            what = (f"driver chat OFF ({act['when']})" if off
                    else "driver chat ON again (checkered)")
            ev = st._log("message", f"AUTO STEWARD: {what}"
                         + (f" - RC message to all: {act['text']}"
                            if act["text"] else ""), lap=st._leader_lap())
            ev.kind, ev.source = "auto_" + kind, "auto"
            if off and act["text"]:         # tell them first, then switch off
                self.to_iracing("message_all", msg=act["text"])
            result = self.to_iracing("chat_off_all" if off else "chat_on_all")
            st.note_system(f"Driver chat {'off' if off else 'on'}: {result}",
                           category="flag")
            if not off and act["text"]:
                self.to_iracing("message_all", msg=act["text"])
        elif kind == "sequence":
            text = act["text"]
            ev = st._log("message", f"AUTO STEWARD: sequencer "
                         f"{steward.fmt_time(act['at'])}: RC message to all: {text}",
                         lap=st._leader_lap())
            ev.kind, ev.source = "auto_sequence", "auto"
            self.to_iracing("message_all", msg=text)
            self.to_stream("message", "", text=text)
        elif kind in ("blue_warn", "fast_repair"):
            car = act["car"]
            what = ("blue flag for %.0fs" % act["held"] if kind == "blue_warn"
                    else f"{act['used']} fast repair(s) used")
            ev = st._log("flag", f"AUTO STEWARD: private to #{car.number} "
                         f"({what}): {act['text']}", car=car, lap=car.lap)
            ev.kind, ev.source = "auto_" + kind, "auto"
            if self.chat_cfg.get("enabled") and self._chat_capable():
                self.to_iracing("notify", car=car, msg=act["text"])
        elif kind == "pro_behind":
            am, pro = act["car"], act["pro"]
            ev = st._log("flag", f"AUTO STEWARD: private to #{am.number} (AM, "
                         f"PRO #{pro.number} {pro.driver} {act['gap']:.1f}s "
                         f"behind, once): {act['text']}", car=am, lap=am.lap)
            ev.kind, ev.source = "auto_pro_behind", "auto"
            if self.chat_cfg.get("enabled") and self._chat_capable():
                self.to_iracing("notify", car=am, msg=act["text"])
        elif kind == "blue_dt":
            car = act["car"]
            fast = act.get("fast")
            behind = (f" (#{fast.number} {fast.driver} held up, {act['why']})"
                      if fast is not None else "")
            ev = st._log("penalty", f"AUTO STEWARD: DRIVE THROUGH #{car.number} "
                         f"{car.driver} - blue flag ignored for "
                         f"{act['held']:.0f}s{behind}", car=car, lap=car.lap)
            ev.kind, ev.source = "auto_blue_dt", "auto"
            result = self.to_iracing("drive_through", car=car,
                                     verify=CHAT_VERIFY_KIND["drive_through"])
            st.note_system(f"Blue flag drive through #{car.number}: {result}",
                           category="flag")
            self.to_iracing("message_all", msg=act["text"])
            self.to_stream("penalty", "DRIVE THROUGH", car=car,
                           text="Blue flag ignored")
        elif kind == "meatball":
            car = act["car"]
            ev = st._log("flag", f"AUTO STEWARD: RC message: {act['text']}",
                         car=car, lap=car.lap)
            ev.kind, ev.source = "auto_meatball", "auto"
            self.to_iracing("message_all", msg=act["text"])
        elif kind == "blue":
            slow, fast = act["car"], act["fast"]
            again = " (again)" if act["again"] else ""
            if "n" in act:              # blue flag rule (multiclass + lapping)
                due = (f", drive through after {act['deadline']:.0f}s"
                       if act.get("deadline") and act["n"] == 1 else "")
                ev = st._log("flag", f"AUTO STEWARD: blue flag #{act['n']} "
                             f"to #{slow.number}: let #{fast.number} "
                             f"{fast.driver} pass ({act['why']}, "
                             f"{act['gap']:.1f}s behind{due})",
                             car=slow, lap=slow.lap)
                ev.kind, ev.source = "auto_blue", "auto"
                msg = act["text"]
            else:
                ev = st._log("flag", f"Blue flag{again}: let #{fast.number} "
                             f"{fast.driver} pass ({act['gap']:.1f}s behind)",
                             car=slow, lap=slow.lap)
                ev.kind, ev.source = "blue_flag", "auto"
                msg = f"BLUE FLAG - let #{fast.number} {fast.driver} pass"
            # only when the chat is on - an "OFF, not sent" line for every
            # blue flag would flood the log
            if self.chat_cfg.get("enabled") and self._chat_capable():
                self.to_iracing("notify", car=slow, msg=msg)
        elif kind == "blue_unlap":
            car, other = act["car"], act["fast"]
            ev = st._log("flag", f"AUTO STEWARD: #{car.number} {car.driver} "
                         f"passes #{other.number} {other.driver} to unlap - "
                         f"{act['grace']:.0f}s to pull away before blue flags",
                         car=car, lap=car.lap)
            ev.kind, ev.source = "auto_blue_unlap", "auto"

    def _formation_action(self, act: dict) -> None:
        """Formation lap + rolling start (backend/formation.py)."""
        st, kind = self.state, act["type"]
        if kind == "formation_begin":
            c = self.steward_cfg
            st.note_system(
                f"Start zones: formation lap begins, {act['to_go']:.0f} m to the "
                f"start line - " + (
                    f"zone 4 (free), zone 3 at {c['fl_zone3_m']} m, zone 2 at "
                    f"{c['fl_zone2_m']} m" if act["free"] else
                    f"too short for zone 4, double file from the grid, zone 2 "
                    f"at {c['fl_zone2_m']} m")
                + ("" if act["grid"] else " - the standing grid was not seen: "
                   "places are NOT checked, only speeds")
                + (" - SIMULATION, nothing goes to the drivers"
                   if act["sim"] else ""), category="flag")
        elif kind == "formation":
            text = act["text"]
            how = ("SIMULATED message (not sent to the drivers)" if act["sim"]
                   else "RC message to all")
            ev = st._log("message", f"AUTO STEWARD: zone {act['zone']} begins, "
                         f"leader {act['to_go']:.0f} m before the line - {how}: "
                         f"{text or '(no text)'}", lap=st._leader_lap())
            ev.kind, ev.source = "auto_formation", "auto"
            if text and not act["sim"]:
                self.to_iracing("message_all", msg=text)
        elif kind == "formation_start":
            ref = act["ref"]
            st.note_system(f"Zone 1: pace car is in, leader {act['to_go']:.0f} m "
                           f"before the line - " + (
                f"speed limit until the green {ref:.0f} km/h" if ref
                else "its speed is unknown, no speed check"), category="flag")
        elif kind == "formation_lost":
            car = act["car"]
            ev = st._log("flag", f"Start zones: #{car.number} {car.driver} has "
                         f"lost his place ({act['why']}) - it stays empty",
                         car=car, lap=car.lap)
            ev.kind, ev.source = "auto_formation_lost", "auto"
        elif kind == "formation_slots":
            moved = ", ".join(f"#{c.number} row {a[0]} line {a[1]} -> row {b[0]} "
                              f"line {b[1]}" for c, a, b in act["moved"][:12])
            st.note_system("Start zones: iRacing "
                           + (f"moves cars in its own formation: {moved}" if moved
                              else f"gives {act['n']} cars a row and line"),
                           category="flag")
        elif kind == "formation_noref":
            st.note_system("Formation lap: no pace car data from iRacing - "
                           "no speed check (Rules: enter a fixed pace car "
                           "speed)", category="flag")
        elif kind == "formation_rec":
            rec, car = act["rec"], act["car"]
            rec["cust_id"] = car.user_id
            st.formation.append(rec)
            what = (f"{rec['max']:.0f} km/h for {rec['secs']:.1f}s "
                    f"({'max' if rec['kind'] == 'speed' else 'min'} "
                    f"{rec['limit']:.0f})" if rec["kind"] in ("speed", "slow") else
                    f"{'in front of' if rec['kind'] == 'overtake' else 'closed up, level with'} "
                    f"{rec['other']} for {rec['secs']:.1f}s")
            ev = st._log("flag", f"Start zone {rec['zone']}: #{car.number} "
                         f"{car.driver} {what} - "
                         f"{formation.rule_text(rec)}",
                         car=car, lap=car.lap)
            ev.kind, ev.source = "auto_formation_speed", "auto"
            ev.sim_time = rec["t"]            # Replay jumps to its beginning
        elif kind == "formation_warn":
            on = self.chat_cfg.get("enabled") and self._chat_capable()
            for car, recs in act["cars"]:
                text = steward.fill_zone(self.steward_cfg["fl_warn_text"], car, recs)
                for rec in recs:
                    rec["given"] = "Verwarnung" if on else "nicht gesendet (Chat aus)"
                ev = st._log("message", f"AUTO STEWARD: start zone warning "
                             f"{'to' if on else 'NOT sent (chat off) to'} "
                             f"#{car.number} {car.driver}: {text}",
                             car=car, lap=car.lap)
                ev.kind, ev.source = "auto_formation_warn", "auto"
                if on and text:
                    self.to_iracing("notify", car=car, msg=text)
        elif kind == "formation_points":
            self._formation_points(act["auto"])
        elif kind == "formation_penalty":
            recs, car, pen = act["recs"], act["car"], "DRIVE THROUGH"
            why = " + ".join(formation.what(r) for r in recs)
            ev = st._log("penalty" if act["auto"] else "flag",
                         f"AUTO STEWARD: {pen} "
                         f"{'' if act['auto'] else 'due (not given, only logged) '}"
                         f"#{car.number} {car.driver} - {why}",
                         car=car, lap=car.lap)
            ev.kind, ev.source = "auto_formation_penalty", "auto"
            if not act["auto"]:
                return
            result = self.to_iracing("drive_through", car=car, sec=0,
                                     verify=CHAT_VERIFY_KIND["drive_through"])
            sent = self._chat_capable() and self.chat_cfg.get("enabled")
            for rec in recs:
                rec["given"] = pen if sent else "nicht gesendet (Chat aus)"
            st.note_system(f"Start zones #{car.number}: {result}",
                           category="flag")
            self.to_iracing("message_all",
                            msg=f"#{car.number} ({car.driver}) - {pen}: START {why}")
            self.to_stream("penalty", pen, car=car, text=f"Start: {why}")

    def _formation_points(self, auto: bool) -> None:
        """At the green: the penalty points of this start for the CLS pool."""
        c, st = self.steward_cfg, self.state
        rows = formation.points(st.formation, st.session_num,
                                int(c["fl_points"]), int(c["fl_points_max"]))
        if not rows:
            return
        who = ", ".join(f"#{r['number']} {r['driver']} {r['points']}" for r in rows)
        if not auto:
            st.note_system(f"Start zones: penalty points due (NOT registered in "
                           f"CLS, only logged): {who}", category="flag")
            return
        lg = (self.league.current or {}).get("slug") or ""
        sub = driverfeed.subsession_of(st.session_key)
        cfg = self.driverfeed.cfg
        why = ("no iRacing session number" if not sub else
               "league not known" if not lg else
               "no CLS token (DRIVER DASH, Token)" if not cfg.get("token") else "")
        st.note_system(f"Start zones: penalty points {who} - "
                       + (f"NOT sent to CLS: {why}" if why else "sent to CLS"),
                       category="flag")
        if why:
            return

        def line(text: str) -> None:
            with self._stream_lock:
                self._stream_log.append(text)
        clspoints.send(cfg, {
            "league": lg, "subsession_id": sub, "session_num": st.session_num,
            "penalties": [{"cust_id": r["cust_id"], "points": r["points"],
                           "reason": r["reason"], "driver": r["driver"]}
                          for r in rows if r["cust_id"] > 0]}, line)

    def _want_caution_laps(self) -> None:
        """Remember the Rules' caution length for the caution just called;
        iRacing only takes !pacelaps once the caution is out."""
        laps = int(self.steward_cfg.get("fcy_laps") or 0)
        if self.steward_cfg.get("fcy_short"):
            laps = 0                    # the short caution sets the length
        if laps > 0 and self.chat_cfg.get("enabled") and self._chat_capable():
            self._pending_laps = (laps, time.monotonic() + CAUTION_LAPS_WAIT_S)

    def _check_caution_failed(self) -> None:
        f = getattr(self.source, "take_yellow_failed", None)
        if callable(f) and f():
            self.auto.caution_failed(self.state.session_time)

    def yellow_status(self) -> Optional[dict]:
        f = getattr(self.source, "yellow_status", None)
        return f() if callable(f) else None

    def _maybe_caution_laps(self) -> None:
        if self._pending_laps is None:
            return
        laps, deadline = self._pending_laps
        if self.yellow_status():             # still being called: wait on
            deadline = max(deadline, time.monotonic() + 5.0)
            self._pending_laps = (laps, deadline)
        st = self.state
        if steward._caution_out(st) and not st.in_replay:
            self._pending_laps = None
            result = self.to_iracing("pace_laps", n=laps)
            st.note_system(f"Auto caution: {laps} caution lap(s) - {result}",
                           category="flag")
        elif time.monotonic() > deadline:
            self._pending_laps = None
            st.note_system(f"Auto caution: no caution seen within "
                           f"{CAUTION_LAPS_WAIT_S:.0f}s - caution laps "
                           f"({laps}) not set", category="flag")

    # -- autosave -----------------------------------------------------------

    def save_path(self) -> Optional[Path]:
        key = self.state.session_key
        if not key or self.source.name != "iracing":
            return None
        if key == "0-0":
            slug = re.sub(r"[^a-z0-9]+", "_", self.state.session_track.lower())
            key = f"local_{slug.strip('_')}"
        return DATA_DIR / f"{re.sub(r'[^A-Za-z0-9_-]', '_', key)}.json"

    def _check_new_session(self, frame) -> None:
        """Another hosted session (AI race left, league server joined): the
        old cars / log must go, else the old drivers stay in the table.  The
        old race is saved first; coming back to it restores it.  "0-0"
        (offline / still loading) never wipes a running league race."""
        new = str(getattr(frame.session, "session_key", "") or "")
        old = self.state.session_key
        if not old or not new or new == old or new == "0-0" \
                or self.source.name != "iracing":
            return
        with contextlib.suppress(Exception):
            self._maybe_autosave(force=True)
        print(f"[engine] new iRacing session {old} -> {new}: fresh state")
        self._fresh_state(f"New iRacing session ({new}) - log and cars reset")

    def _maybe_restore(self) -> None:
        key = self.state.session_key
        if not key or key == self._restored_key or self.source.name != "iracing":
            return
        self._restored_key = key
        path = self.save_path()
        if path is None or not path.is_file():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[autosave] {path.name} unreadable: {exc}", file=sys.stderr)
            return
        age = time.time() - float(data.get("saved_at", 0))
        limit = LOCAL_MAX_AGE_S if key == "0-0" else AUTOSAVE_MAX_AGE_S
        if age > limit or (key == "0-0" and
                           data.get("track") != self.state.session_track):
            return
        n = self.state.load_saved(data)
        off = data.get("official") or {}
        official = getattr(self.source, "official", None)
        if official is not None and off.get("session") is not None:
            official.seed(int(off["session"]), off.get("totals") or {})
        self.state.note_system(
            f"Restored the race from the autosave ({n} log lines, "
            f"saved {age / 60:.0f} min ago)")
        print(f"[autosave] restored {n} lines from {path.name}")
        self._saved_rev = self.state.event_revision

    def _maybe_autosave(self, force: bool = False) -> None:
        path = self.save_path()
        if path is None:
            return
        now = time.monotonic()
        if not force and (self.state.event_revision == self._saved_rev
                          or now - self._saved_at < AUTOSAVE_S):
            return
        data = self.state.to_saved()
        official = getattr(self.source, "official", None)
        if official is not None:
            data["official"] = {"session": official.session,
                                "totals": official.totals}
        try:
            save_json(str(path), data)
            self._saved_rev = self.state.event_revision
            self._saved_at = now
        except Exception as exc:
            print(f"[autosave] failed: {exc}", file=sys.stderr)

    # -- chat commands into iRacing (step 2) ----------------------------------

    def _chat_capable(self) -> bool:
        return callable(getattr(self.source, "send_chat", None))

    def chat_status(self) -> dict:
        return {"enabled": bool(self.chat_cfg.get("enabled")),
                "method": self.chat_cfg.get("method", "post"),
                "available": self._chat_capable(),
                "rights": self.rights_problem(),
                "mode": self.mode(),
                "admin": self.admin_status(),
                "yellow": self.yellow_status(),      # called, but not out
                "yellow_macro": chat.macro_no(self.chat_cfg),
                "stream_cover": obsbar.clean_mode(self.chat_cfg),
                "cover_box": obsbar.clean_box(self.chat_cfg.get("cover_box")),
                "ui_steps": uisize.clean_steps(self.chat_cfg.get("ui_steps")),
                # 0.1.42: rules running, but nothing reaches the drivers
                "steward_no_chat": bool(self.steward_cfg.get("enabled"))
                and not self.chat_cfg.get("enabled")}

    def admin_status(self) -> Optional[dict]:
        """0.1.49: is this account admin of the session?  None = no iRacing."""
        f = getattr(self.source, "admin_status", None)
        if not callable(f):
            return None
        a = f()
        warn = ""
        if self.mode() != "passive":
            if a["state"] == "doubt":
                warn = (f"PROBABLY NOT ADMIN of this session: {a['why']}. "
                        "Penalties, cautions and commands do not work without it.")
            elif a["state"] in ("unknown", "ask") and a["race"]:
                warn = ("ADMIN NOT CONFIRMED in this session yet - watch whether "
                        "the first incident points / penalties arrive")
        return {**a, "warn": warn}

    def rights_problem(self) -> str:
        """0.1.40: iRacing elevated, iCAS not = the chat never arrives.
        Checked at most every 10 s (a few Windows calls)."""
        now = time.monotonic()
        if now - getattr(self, "_rights_t", -99) > 10:
            self._rights_t = now
            self._rights = (chat.admin_rights_problem()
                            if self._chat_capable() else "")
        return self._rights

    def mode(self) -> str:
        """0.1.40 one switch: ARMED = chat + Auto Steward (+ stream banner
        when it has an address), PASSIVE = nothing goes out, else MIXED."""
        c = bool(self.chat_cfg.get("enabled"))
        a = bool(self.steward_cfg.get("enabled"))
        b = bool(self.stream_cfg.get("enabled"))
        if c and a:
            return "armed"
        if not (c or a or b):
            return "passive"
        return "mixed"

    def set_mode(self, mode: str) -> str:
        st = self.state
        on = mode == "armed"
        self.chat_cfg["enabled"] = on
        chat.save_config(self.chat_cfg)
        self.steward_cfg = steward.clean(dict(self.steward_cfg, enabled=on))
        steward.save_config(self.steward_cfg)
        self.profiles.follow_edit(self.steward_cfg)
        self.stream_cfg["enabled"] = on and bool(self.stream_cfg.get("banner_url"))
        stream.save_config(self.stream_cfg)
        if not on:
            st.note_system("PASSIVE: iCAS only reads iRacing - nothing goes "
                           "to the iRacing chat or the stream banner, Auto "
                           "Steward off")
            return "PASSIVE - read only"
        st.note_system("ARMED: iRacing chat, Auto Steward"
                       + (" and stream banner" if self.stream_cfg["enabled"]
                          else " (stream banner has no address - stays off)")
                       + " ON")
        self._rights_t = -99
        problem = self.rights_problem()
        if problem:
            st.note_system("WARNING: " + problem)
            return "ARMED - but: " + problem
        if not self._chat_capable():
            return "ARMED (simulator - commands only go to the log)"
        test = self.to_iracing("test", force=True)
        return "ARMED - test line sent to the iRacing chat (" + test + ")"

    def to_iracing(self, kind: str, car=None, msg: str = "", sec: float = 0,
                   verify=None, force: bool = False, n="") -> str:
        """Build the chat command for ``kind`` and type it into iRacing.
        ``verify`` = flag kind to watch for the given car (car_idx added
        here).  Off / no iRacing / no such command -> only logged."""
        text = chat.build(kind, self.chat_cfg.get("commands") or {},
                          num=car.number if car else "",
                          driver=car.driver if car else "", msg=msg, sec=sec,
                          n=n)
        st = self.state
        if text is None:
            st.note_system(f"{_command_label(kind)}: no iRacing command - "
                           f"logged only", category="flag")
            return "logged only (iRacing has no command for it)"
        if not self._chat_capable():
            st.note_system(f"Would send to iRacing: {text} "
                           f"({self.source.name} mode)", category="flag")
            return f"not iRacing ({self.source.name}): {text}"
        if not (self.chat_cfg.get("enabled") or force):
            st.note_system(f"Chat to iRacing is OFF - not sent: {text}",
                           category="flag")
            return f"chat OFF - not sent: {text}"
        if isinstance(verify, str):
            verify = (verify, car.car_idx if car else -1)
        self.to_drivers(kind, car=car, msg=msg, sec=sec)
        if hasattr(self.source, "yellow_macro"):
            self.source.yellow_macro = chat.macro_no(self.chat_cfg)
        self._cover_settings()
        return self.source.send_chat(
            text, self.chat_cfg.get("method", "post"),
            float(self.chat_cfg.get("char_delay_ms", 6) or 6), verify)

    # -- the drivers' dashes (CAS SimHub plugin via CLS) ----------------------

    def to_drivers(self, kind: str, car=None, msg: str = "", sec: float = 0) -> bool:
        """The driver-facing part of a chat line also to CLS -> the drivers'
        SimHub plugin.  Only what really goes into the iRacing chat (called
        from to_iracing after the ON / capable checks)."""
        st = self.state
        line = driverfeed.driver_line(
            kind, num=car.number if car else "",
            driver=car.driver if car else "", msg=msg, sec=sec)
        return self.driverfeed.send(
            driverfeed.subsession_of(st.session_key), st.session_num, line,
            cust_id=int(getattr(car, "user_id", 0) or 0) if car else 0,
            t_session=st.session_time)

    def _driverfeed_done(self, ok: bool, info: str, n: int) -> None:
        # one log line per new problem / recovery, not per message
        line = None
        if not ok and info != self._driverfeed_err:
            line = (f"Drivers' dashes (CLS) NOT reached ({info}) - "
                    f"{n} line(s) lost. Check the CLS token (DRIVER DASH).")
        elif ok and self._driverfeed_err:
            line = "Drivers' dashes (CLS) reachable again"
        self._driverfeed_err = "" if ok else info
        if line:
            with self._stream_lock:
                self._stream_log.append(line)

    def driverfeed_status(self) -> dict:
        return self.driverfeed.status()

    # -- decisions onto the stream (step 3) -----------------------------------

    def steward_status(self) -> dict:
        return dict(self.steward_cfg, profiles=dict(
            self.profiles.status(), league=self.league.current,
            choices=self.league.choices()))

    def stream_status(self) -> dict:
        return {"enabled": bool(self.stream_cfg.get("enabled")),
                "banner_url": self.stream_cfg.get("banner_url", ""),
                "kinds": dict(self.stream_cfg.get("kinds") or {})}

    def to_stream(self, kind: str, headline: str, car=None, text: str = "",
                  force: bool = False, wait: bool = False) -> str:
        """One message for the Race Control banner (5019)."""
        cfg = self.stream_cfg
        if not force:
            if not cfg.get("enabled"):
                return "stream OFF"
            if not (cfg.get("kinds") or {}).get(kind, True):
                return f"{kind} not sent to the stream (setting)"
        url = stream.clean_url(cfg.get("banner_url", ""))
        if not url:
            return "no banner address set"
        body = {"kind": kind, "headline": headline, "text": text,
                "car": car.number if car is not None else "",
                "driver": car.driver if car is not None else "",
                "source": "icas"}
        self.banner.send(url, body, wait=wait)
        return "to the stream banner"

    def _banner_done(self, ok: bool, info: str, body: dict) -> None:
        what = (body.get("headline") or body.get("text") or "")[:60]
        num = f" #{body['car']}" if body.get("car") else ""
        line = (f"On the stream banner: {what}{num}" if ok else
                f"Stream banner NOT reached ({info}): {what}{num} - is the "
                f"Race Control overlay (5019) running at "
                f"{self.stream_cfg.get('banner_url')}?")
        with self._stream_lock:
            self._stream_log.append(line)

    def _drain_stream_log(self) -> None:
        with self._stream_lock:
            lines, self._stream_log = self._stream_log, []
        for line in lines:
            self.state.note_system(line, category="flag")

    # -- client messaging ---------------------------------------------------

    # -- cameras ----------------------------------------------------------------

    def camera(self, msg: dict) -> str:
        """Camera group / car on THIS PC's iRacing (the main iCAS)."""
        op = str(msg.get("op", ""))
        info = self.camera_info() or {}
        if op == "group":
            return self.source.send_command(
                "cam_group", group=int(msg.get("group", 0)))
        cars = self._camera_cars()
        if op in ("next", "prev"):
            order = sorted((c for c in cars if c[1] and c[3]),
                           key=lambda c: c[2] or 999)
            if not order:
                return "no cars"
            idx = [c[0] for c in order]
            cur = info.get("car_idx", -1)
            i = idx.index(cur) if cur in idx else -1
            i = (i + (1 if op == "next" else -1)) % len(order)
            return self.source.send_command("cam_car", number=order[i][1])
        if op == "car":
            want = int(msg.get("car_idx", -1))
            number = next((c[1] for c in cars if c[0] == want), "")
            if not number:
                return "no such car"
            return self.source.send_command("cam_car", number=number)
        return f"camera: unknown '{op}'"

    def _camera_cars(self) -> list[tuple]:
        """(car_idx, number, position, running) - from the main iCAS while
        following (CarIdx is the same on every PC of one iRacing session)."""
        if self.follower.active:
            return [(int(c.get("car_idx", -1)), str(c.get("number", "")),
                     int(c.get("position") or 0), bool(c.get("in_world", True)))
                    for c in self.follower.cars()]
        fc = self.state.frame_cars
        return [(c.car_idx, c.number, c.position,
                 not fc or c.car_idx in fc) for c in self.state.cars.values()]

    def camera_info(self) -> Optional[dict]:
        get = getattr(self.source, "camera_info", None)
        try:
            info = get() if callable(get) else None
        except Exception:
            return None
        if not info:
            return None
        return {k: v for k, v in info.items() if k != "raw_groups"}

    # -- follow a main iCAS / internet access (multi-steward 3 + 4) -------------

    def net_status(self) -> dict:
        fol = self.follower.status()
        if self.follower.active:
            fol["warning"] = self.follower.session_mismatch(
                self.state.session_track, self.state.connected)
        return {"follow": fol, "tunnel": self.tunnel.status(),
                "password": access.has_password(self.access_cfg)}

    def follow_action(self, msg: dict, place: str, who: str) -> str:
        if place != "local":
            return "follow mode can only be set on this iCAS's own PC"
        op = str(msg.get("op", ""))
        if op == "stop":
            text = self.follower.stop()
            self.state.note_system("Follow mode off - own data again")
            return text
        if op == "start":
            url = str(msg.get("url", "")).strip()
            try:
                follow.ws_url(url, "", "")
            except ValueError as exc:
                return str(exc)
            if follow.is_self(url, self.tunnel.port):
                return "that is this iCAS itself - enter the MAIN iCAS's address"
            name = access.clean_name(msg.get("name") or who, "Steward")
            self.state.note_system(f"Following the main iCAS at {url} as {name}")
            return self.follower.start(url, name, str(msg.get("password", "")))
        return f"follow: unknown '{op}'"

    def tunnel_action(self, msg: dict, place: str) -> str:
        if place != "local":
            return "internet access can only be switched on the main iCAS PC"
        op = str(msg.get("op", ""))
        if op == "start":
            if not access.has_password(self.access_cfg):
                return ("set an access password first (STEWARDS > Access "
                        "password) - without one nobody may come in over the "
                        "internet")
            if self.follower.active:
                return "this iCAS follows another one - no internet access here"
            text = self.tunnel.start()
            self.state.note_system(f"Internet access: {text}")
            return text
        if op == "stop":
            text = self.tunnel.stop()
            self.state.note_system(f"Internet access: {text}")
            return text
        if op == "download":
            return self.tunnel.download()
        return f"tunnel: unknown '{op}'"

    def snapshot_message(self) -> dict:
        return {"type": "snapshot", **self.state.snapshot(),
                "running": self.running, "chat": self.chat_status(),
                "stream": self.stream_status(),
                "driverfeed": self.driverfeed_status(),
                "steward": self.steward_status(),
                "camera": self.camera_info(), "net": self.net_status()}

    def follow_outgoing(self) -> list[tuple[Optional[WebSocket], str]]:
        """Messages from the main iCAS for our dashboards: (only to, text);
        snapshots carry OUR camera + net status."""
        out = []
        for msg in self.follower.drain():
            to = msg.pop("_to", None)
            if msg.get("type") == "snapshot":
                # OUR camera, OUR replay state (REPLAY bar), net status
                session = {**(msg.get("session") or {}),
                           "in_replay": self.state.in_replay}
                msg = {**msg, "session": session, "camera": self.camera_info(),
                       "net": self.net_status()}
            out.append((to, json.dumps(msg)))
        return out

    # -- stewards (multi-steward) ----------------------------------------------

    def stewards_payload(self, chat_limit: int = 150) -> dict:
        return {"type": "stewards",
                "online": sorted(({"name": c["name"], "place": c["place"]}
                                  for c in self.clients.values()),
                                 key=lambda c: c["name"].lower()),
                "chat": self.state.steward_chat[-chat_limit:],
                "password": access.has_password(self.access_cfg)}

    def stewards_signature(self) -> tuple:
        return (tuple(sorted((c["name"], c["place"])
                             for c in self.clients.values())),
                self.state.chat_revision,
                access.has_password(self.access_cfg))

    def initial_messages(self) -> list[dict]:
        return [
            {"type": "init", "app": APP_NAME, "version": __version__,
             "source": self.source.name, "running": self.running},
            {"type": "track", **self.state.track_payload()},
            {"type": "events", **self.state.events_payload()},
            self.snapshot_message(),
            self.stewards_payload(),
        ]

    def handle_client_message(self, msg: dict, who: str = "",
                              place: str = "local") -> dict | None:
        """Process a message from the dashboard (``who`` = the steward, for
        the log).  Returns an optional ack."""
        self.state.actor = who
        try:
            return self._handle(msg, who, place)
        finally:
            self.state.actor = ""

    def _handle(self, msg: dict, who: str, place: str) -> dict | None:
        action = msg.get("action")
        st = self.state

        if action == "steward_chat":
            line = st.chat(str(msg.get("text", "")))
            return None if line else {"type": "ack", "text": "empty message"}

        if action == "claim":
            return {"type": "ack", "text": st.claim(int(msg.get("id", -1)),
                                                    bool(msg.get("on", True)))}

        if action == "set_password":
            if place != "local":
                return {"type": "ack", "text": "the access password can only "
                        "be changed on the main iCAS PC itself"}
            pw = str(msg.get("password", ""))
            if pw and len(pw) < 6:
                return {"type": "ack", "text": "password: at least 6 characters"}
            self.access_cfg = access.make_config(pw)
            access.save_config(self.access_cfg)
            if not pw and self.tunnel.status()["state"] != "off":
                self.tunnel.stop()
                st.note_system("Internet access off - no password any more")
            st.note_system("Steward access password " +
                           ("set" if pw else "removed - only this PC and the "
                            "home network can connect"))
            return {"type": "ack", "text": "access password " +
                    ("saved" if pw else "removed")}

        if action == "camera":
            return {"type": "ack", "text": self.camera(msg)}

        if action == "follow":
            return {"type": "ack", "text": self.follow_action(msg, place, who)}

        if action == "tunnel":
            return {"type": "ack", "text": self.tunnel_action(msg, place)}

        if action == "set_running":
            if place != "local":
                return {"type": "ack", "text": "RUN / STOP only on the main "
                        "iCAS PC itself"}
            self.running = bool(msg.get("running", True))
            st.note_system(f"Controller set to {'RUN' if self.running else 'STOP'}")
            return {"type": "ack", "text": f"{'RUN' if self.running else 'STOP'}"}

        if action == "set_mode":
            mode = msg.get("mode")
            if mode not in ("armed", "passive"):
                return {"type": "ack", "text": f"mode '{mode}'?"}
            return {"type": "ack", "text": self.set_mode(mode)}

        if action == "set_chat":
            self.chat_cfg["enabled"] = bool(msg.get("enabled", False))
            if msg.get("method") in ("post", "focus"):
                self.chat_cfg["method"] = msg["method"]
            if "yellow_macro" in msg:
                self.chat_cfg["yellow_macro"] = chat.macro_no(msg)
            if msg.get("stream_cover") in obsbar.MODES:
                self.chat_cfg["stream_cover"] = msg["stream_cover"]
            if "cover_box" in msg:
                self.chat_cfg["cover_box"] = obsbar.clean_box(msg["cover_box"])
            self._cover_settings()
            chat.save_config(self.chat_cfg)
            st.note_system(
                f"Chat to iRacing {'ON' if self.chat_cfg['enabled'] else 'OFF'}"
                f" (method {self.chat_cfg.get('method', 'post')})")
            return {"type": "ack", "text": "chat to iRacing "
                    + ("ON" if self.chat_cfg["enabled"] else "OFF")}

        if action == "ui_size":
            if place == "remote":
                return {"type": "ack", "text": "only at the PC itself / in the LAN"}
            if "steps" in msg:
                self.chat_cfg["ui_steps"] = uisize.clean_steps(msg["steps"])
                chat.save_config(self.chat_cfg)
                return {"type": "ack", "text": "steps saved"}
            if msg.get("size") not in uisize.SIZES or not hasattr(self.source, "ui_size"):
                return {"type": "ack", "text": "interface size: only with iRacing running"}
            return {"type": "ack", "text": self.source.ui_size(
                msg["size"], uisize.clean_steps(self.chat_cfg.get("ui_steps")))}

        if action == "cover_test":
            fz = self._cover_settings()
            return {"type": "ack", "text": fz.test() if fz is not None
                    else "bar: only with iRacing running"}

        if action == "set_stream":
            if "enabled" in msg:
                self.stream_cfg["enabled"] = bool(msg.get("enabled"))
            if "banner_url" in msg:
                self.stream_cfg["banner_url"] = stream.clean_url(
                    msg.get("banner_url"))
            if isinstance(msg.get("kinds"), dict):
                for k, v in msg["kinds"].items():
                    if k in stream.KINDS:
                        self.stream_cfg.setdefault("kinds", {})[k] = bool(v)
            stream.save_config(self.stream_cfg)
            st.note_system(
                f"Decisions to the stream banner "
                f"{'ON' if self.stream_cfg['enabled'] else 'OFF'} "
                f"({self.stream_cfg.get('banner_url')})")
            return {"type": "ack", "text": "stream banner "
                    + ("ON" if self.stream_cfg["enabled"] else "OFF")}

        if action == "steward_profile":
            op, name = msg.get("op"), steward.profile_name(msg.get("name"))
            if op == "load":
                cfg = self.profiles.load(name, self.steward_cfg)
                if cfg is None:
                    return {"type": "ack", "text": f"no profile '{name}'"}
                self.steward_cfg = cfg
                steward.save_config(cfg)
                st.note_system(f"Auto Steward profile '{name}' loaded: "
                               f"incidents {steward.describe(cfg)}")
                return {"type": "ack", "text": f"profile {name} loaded"}
            if op == "save_as":
                rules = msg.get("rules")
                if isinstance(rules, dict):        # the Rules dialog's values
                    cfg = dict(self.steward_cfg)
                    cfg.update({k: v for k, v in rules.items()
                                if k in steward.DEFAULT_CONFIG and k != "enabled"})
                    cfg = steward.clean(cfg)
                else:
                    cfg = self.steward_cfg
                err = self.profiles.save_as(name, cfg)
                if err:
                    return {"type": "ack", "text": err}
                self.steward_cfg = cfg
                steward.save_config(cfg)
                st.note_system(f"Auto Steward rules saved as profile '{name}'")
                return {"type": "ack", "text": f"saved as profile {name}"}
            if op == "league":
                err = self.profiles.set_league(name, msg.get("league"))
                if err:
                    return {"type": "ack", "text": err}
                slug = steward.league_slug(msg.get("league"))
                st.note_system(f"Auto Steward profile '{name}' "
                               + (f"belongs to the league {slug} - loaded by "
                                  f"itself when its drivers are in the session"
                                  if slug else "belongs to no league"))
                self._league_seen = None      # check the field again
                return {"type": "ack", "text": f"profile {name}: league "
                        + (slug or "none")}
            if op == "delete":
                if not self.profiles.delete(name):
                    return {"type": "ack", "text": f"no profile '{name}'"}
                st.note_system(f"Auto Steward profile '{name}' deleted")
                return {"type": "ack", "text": f"profile {name} deleted"}
            return {"type": "ack", "text": f"profile: unknown '{op}'"}

        if action == "set_steward":
            cfg = dict(self.steward_cfg)
            for k in steward.DEFAULT_CONFIG:
                if k in msg:
                    cfg[k] = msg[k]
            self.steward_cfg = steward.clean(cfg)
            steward.save_config(self.steward_cfg)
            self.profiles.follow_edit(self.steward_cfg)
            c = self.steward_cfg
            st.note_system(
                f"Auto Steward {'ON' if c['enabled'] else 'OFF'}: incidents "
                f"{steward.describe(c)}; caution "
                + (f"{c['fcy_incs']}x / {c['fcy_window_s']}s "
                   f"({c['fcy_mode']}, not in the last "
                   f"{c['fcy_end_protect_min']} min)" if c["fcy_enabled"] else "off")
                + "; sequencer "
                + (f"{len(c['sequence'])} message(s)" if c["seq_enabled"] else "off")
                + f"; blue flag warn {c['bf_warn_s'] or 'off'}s / DT "
                f"{c['bf_dt_s'] or 'off'}s; fast repair {c['fr_used'] or 'off'}; "
                f"meatball {'on' if c['meatball_enabled'] else 'off'}"
                + ("; blue flag rule " + f"{c['cb_gap_s']:.1f}s / "
                   f"{c['cb_every_s']}s" + (f", DT after a lap (max {c['cb_dt_max_s']}s)"
                                            if c["cb_dt"] else "")
                   if c["cb_enabled"] else
                   ("; own blue hint " + f"{c['blue_gap_s']:.1f}s"
                    if c["blue_enabled"] else "")))
            return {"type": "ack", "text": "Auto Steward "
                    + ("ON" if c["enabled"] else "OFF")}

        if action == "set_driverfeed":
            cfg = self.driverfeed.cfg
            if "enabled" in msg:
                cfg["enabled"] = bool(msg.get("enabled"))
            if "token" in msg:
                tok = str(msg.get("token") or "").strip()
                if tok and not tok.startswith("cls_rl_"):
                    return {"type": "ack", "text": "That is not a CLS token "
                            "(starts with cls_rl_ - CLS profile page)"}
                cfg["token"] = tok
            if msg.get("url"):
                cfg["url"] = str(msg.get("url")).strip().rstrip("/")
            driverfeed.save_config(cfg)
            st.note_system(
                f"Race Control to the drivers' dashes "
                f"{'ON' if self.driverfeed.active else 'OFF'}"
                + ("" if cfg.get("token") else " (no CLS token)"))
            return {"type": "ack", "text": "driver dash "
                    + ("ON" if self.driverfeed.active else "OFF")}

        if action == "driverfeed_test":
            text = self.driverfeed.test()
            st.note_system("Driver dash: " + text)
            sub = driverfeed.subsession_of(st.session_key)
            if sub and self.driverfeed.active:
                self.driverfeed.send(sub, st.session_num, {
                    "kind": "test", "text": "RACE CONTROL TEST - PLEASE IGNORE"})
                text += f" - test line sent to session {sub}"
            return {"type": "ack", "text": text}

        if action == "stream_test":
            return {"type": "ack", "text": self.to_stream(
                "message", "", text="TEST · iCASControl", force=True)}

        if action == "caution_stop":
            f = getattr(self.source, "stop_yellow", None)
            return {"type": "ack", "text": f() if callable(f) else "needs iRacing"}

        if action == "chat_test":
            # /rc (admins) + /all (drivers): ask a driver whether the /all
            # line arrived - the /rc one alone proves nothing for them
            rc = self.to_iracing("test", force=True)
            al = self.to_iracing("test_all", force=True)
            self.state.note_system(
                "Chat test: /rc goes to the admins only, the /all line to "
                "every driver - ask a driver whether he saw it")
            return {"type": "ack", "text": rc + " | " + al}

        if action == "admin_answer":
            f = getattr(self.source, "answer_admin_test", None)
            text = f(bool(msg.get("ok"))) if callable(f) else "Admin test needs iRacing"
            st.note_system(text)
            return {"type": "ack", "text": text}

        if action == "admin_test":
            # 0.1.49: !black for one car (practice): refused there, a human reads the answer
            f = getattr(self.source, "start_admin_test", None)
            if not callable(f):
                return {"type": "ack", "text": "Admin test needs iRacing"}
            idx = msg.get("car_idx")
            text = f(int(idx) if isinstance(idx, int) else None,
                     self.chat_cfg.get("method", "post"),
                     float(self.chat_cfg.get("char_delay_ms", 6) or 6))
            st.note_system(text)
            return {"type": "ack", "text": text}

        if action == "command":
            command = str(msg.get("command", ""))
            if command == "pace_laps":
                n = str(msg.get("n", "")).strip()
                if not re.fullmatch(r"[+-]?\d{1,2}", n) or n.lstrip("+-") == "0":
                    return {"type": "ack", "text": f"caution laps '{n}'?"}
                result = self.to_iracing("pace_laps", n=n)
                if not steward._caution_out(st):
                    result += " (iRacing only accepts this under a caution)"
                st.note_system(f"Caution laps {n}: {result}", category="flag")
                return {"type": "ack", "text": result}
            if command in CHAT_RACE_COMMANDS and self._chat_capable():
                result = self.to_iracing(
                    command, verify=("yellow", -1)
                    if command == "pace_deploy" else None)
                if command == "pace_deploy" and msg.get("auto"):
                    self._want_caution_laps()
                return {"type": "ack", "text": result}
            result = self.source.send_command(command, **msg.get("params", {}))
            st.note_system(f"{_command_label(command)}: {result}", category="flag")
            return {"type": "ack", "text": result}

        if action == "resolve":
            ev_id = int(msg.get("id", -1))
            resolution = str(msg.get("resolution", ""))
            seconds = float(msg.get("seconds", 0.0))
            message = str(msg.get("message", ""))
            ev = next((e for e in st.events if e.id == ev_id), None)
            result = st.resolve_incident(ev_id, resolution, message, seconds)
            kind = RESOLUTION_CHAT.get(resolution)
            car = st.cars.get(ev.car_idx) if ev is not None else None
            if kind and car is not None and "->" in result:
                result += " | " + self.to_iracing(
                    kind, car=car, msg=message, sec=seconds,
                    verify=CHAT_VERIFY_KIND.get(kind))
                if kind in REASON_LINE and message:
                    result += " | " + self.to_iracing(
                        "penalty_reason", car=car,
                        msg=f"{REASON_LINE[kind]} - {message}")
            elif (resolution == "TIME PENALTY" and car is not None
                    and "->" in result and seconds):
                result += " | " + self.to_iracing(
                    "penalty_reason", car=car,
                    msg=f"TIME PENALTY +{seconds:.0f}s"
                    + (f" - {message}" if message else ""))
            banner = stream.RESOLUTION_BANNER.get(resolution)
            if banner and car is not None and "->" in result:
                kind, head = banner
                if resolution == "TIME PENALTY":
                    head = stream.time_headline(seconds)
                text = message
                if kind in ("investigation", "nfa"):
                    other = st.cars.get(getattr(ev, "other_car_idx", -1))
                    if other is not None:
                        text = (f"#{car.number} and #{other.number}"
                                + (f" - {message}" if message else ""))
                result += " | " + self.to_stream(kind, head, car=car, text=text)
            return {"type": "ack", "text": result}

        if action == "replay" and self.follower.active:
            # a line of the MAIN iCAS's log, replayed in OUR iRacing
            ev = self.follower.event(int(msg.get("id", -1)))
            if ev is None:
                return {"type": "ack", "text": "event not found"}
            return {"type": "ack", "text": self.source.send_command(
                "replay_event", session_num=int(ev.get("session_num") or 0),
                sim_time=float(ev.get("sim_time") or 0),
                number=str(ev.get("car_number") or ""),
                preroll=float(msg.get("preroll", 8) or 8))}

        if action == "replay":
            ev = next((e for e in st.events
                       if e.id == int(msg.get("id", -1))), None)
            if ev is None:
                return {"type": "ack", "text": "event not found"}
            car = st.cars.get(ev.car_idx)
            result = self.source.send_command(
                "replay_event", session_num=ev.session_num,
                sim_time=ev.sim_time, number=car.number if car else "",
                preroll=float(msg.get("preroll", 8) or 8))
            return {"type": "ack", "text": result}

        if action == "car":
            car_idx = int(msg.get("car_idx", -1))
            command = str(msg.get("command", ""))
            result = st.car_action(car_idx, command,
                                   str(msg.get("message", "")),
                                   float(msg.get("seconds", 0.0)))
            car = st.cars.get(car_idx)
            reason = str(msg.get("message", ""))
            if command in CAR_CHAT and car is not None:
                kind = CAR_CHAT[command]
                if command == "time_penalty":
                    secs = float(msg.get("seconds", 0.0))
                    reason = f"+{secs:.0f}s" + (f" - {reason}" if reason else "")
                if command in REASON_LINE:
                    line = REASON_LINE[command] + (
                        f" {reason}" if command == "time_penalty"
                        else (f" - {reason}" if reason else ""))
                    if kind != "penalty_reason":
                        result += " | " + self.to_iracing(
                            kind, car=car, verify=CHAT_VERIFY_KIND.get(kind))
                    if reason or command == "time_penalty":
                        result += " | " + self.to_iracing(
                            "penalty_reason", car=car, msg=line)
                else:
                    result += " | " + self.to_iracing(
                        kind, car=car, msg=reason,
                        verify=CHAT_VERIFY_KIND.get(kind))
            banner = stream.CAR_BANNER.get(command)
            if banner and car is not None and result != "car not found":
                kind, head = banner
                if command == "time_penalty":
                    head = stream.time_headline(float(msg.get("seconds", 0.0)))
                result += " | " + self.to_stream(
                    kind, head, car=car, text=str(msg.get("message", "")))
            return {"type": "ack", "text": result}

        if action == "rc_message":
            target = str(msg.get("target", "RC"))
            text = str(msg.get("text", ""))
            car = st.cars.get(int(msg.get("car_idx", -1)))
            result = st.rc_message(target, text, int(msg.get("car_idx", -1)))
            if target == "RC":
                result += " | " + self.to_iracing("message_all", msg=text)
                result += " | " + self.to_stream("message", "", text=text)
            elif target == "PRIVATE" and car is not None:
                result += " | " + self.to_iracing("notify", car=car, msg=text)
            return {"type": "ack", "text": result}

        return {"type": "ack", "text": f"unknown action '{action}'"}


# How long an auto caution may take to show before its !pacelaps is dropped.
CAUTION_LAPS_WAIT_S = 30.0
# Race-control buttons that are iRacing chat commands.
CHAT_RACE_COMMANDS = ("pace_deploy", "pace_end", "pit_open", "pit_close",
                      "clear_all", "red_flag", "green_flag", "wave_lapped")
# Steward decisions on an incident -> chat command kind.
RESOLUTION_CHAT = {"DRIVE THROUGH": "drive_through", "STOP/GO": "stop_go",
                   "DSQ": "dsq", "WARNING": "warning"}
# Selected-car buttons -> chat command kind.
CAR_CHAT = {"wave_around": "wave_around", "eol": "eol",
            "clear_penalties": "clear_penalties", "dsq": "dsq",
            "notify": "notify", "drive_through": "drive_through",
            "stop_go": "stop_go", "add_admin": "add_admin",
            "remove_admin": "remove_admin", "chat_on": "chat_on",
            "chat_off": "chat_off", "remove": "remove",
            "time_penalty": "penalty_reason"}
# Penalties whose command takes no message: the reason goes out as
# "/all #14 Driver: DRIVE THROUGH - Track Limits" right after it.
REASON_LINE = {"drive_through": "DRIVE THROUGH", "stop_go": "STOP AND GO",
               "time_penalty": "TIME PENALTY"}
# How the result shows in the telemetry (IRacingSource._chat_effect).
CHAT_VERIFY_KIND = {"drive_through": "black", "stop_go": "black", "dsq": "dq",
                    "eol": "eol", "wave_around": "waveby",
                    "clear_penalties": "clear"}


def _command_label(command: str) -> str:
    return {
        "pace_deploy": "Pace car deploy", "pace_end": "Pace car end",
        "pace_laps": "Caution laps",
        "pit_open": "Pit entry open", "pit_close": "Pit entry close",
        "race_start": "Race start", "race_hold": "Race start hold",
        "red_flag": "Red flag", "green_flag": "Green flag",
        "clear_all": "Clear all penalties", "wave_lapped": "Wave lapped cars",
    }.get(command, command)


# --------------------------------------------------------------------------
# FastAPI application
# --------------------------------------------------------------------------

def _argv_value(flag: str, default=None):
    """Read the value following a flag in sys.argv (e.g. --replay foo.jsonl)."""
    if flag in sys.argv:
        i = sys.argv.index(flag)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default


engine = Engine(
    force_sim="--sim" in sys.argv,
    replay_path=_argv_value("--replay"),
    replay_speed=float(_argv_value("--replay-speed", "1.0") or "1.0"),
)


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    """Start the background race loop for the lifetime of the server."""
    task = asyncio.create_task(_race_loop())
    yield
    engine._maybe_autosave(force=True)
    if hasattr(engine.source, "obs_freeze"):
        engine.source.obs_freeze.thaw()
    engine.follower.stop(quiet=True)
    engine.tunnel.stop()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


app = FastAPI(title=APP_NAME, lifespan=lifespan)


@app.middleware("http")
async def _api_guard(request, call_next):
    """/api/* (race data, the save download) from outside this PC only with a
    logged-in steward's token (?t=) - the page itself is no secret."""
    if request.url.path.startswith("/api/") and _place(request) != "local":
        token = request.query_params.get("t", "")
        open_lan = (_place(request) == "lan"
                    and not access.has_password(engine.access_cfg))
        if not open_lan and token not in engine.tokens:
            return JSONResponse({"error": "log in on the dashboard first"},
                                status_code=401)
    return await call_next(request)


@app.get("/api/status")
async def status() -> JSONResponse:
    return JSONResponse({
        "app": APP_NAME, "version": __version__,
        "source": engine.source.name, "running": engine.running,
        "connected": engine.state.connected,
        "clients": len(engine.clients),
        "sector_timing": getattr(engine.source, "sector_status", None),
    })


@app.get("/api/incidents/debug")
async def incidents_debug() -> JSONResponse:
    """The raw incident counts iRacing sends this PC (ResultsPositions).
    All 0 while iRaceControl on another PC shows points = this PC's iRacing
    account is not admin of the session."""
    return JSONResponse({"source": engine.source.name,
                         **(getattr(engine.source, "inc_debug", None) or {})})


@app.get("/api/save")
async def download_save() -> Response:
    """The whole race (log + decisions) as JSON - for the stewards' files."""
    data = engine.state.to_saved()
    name = (engine.save_path() or Path("icascontrol_race.json")).name
    return Response(json.dumps(data, ensure_ascii=False, indent=1),
                    media_type="application/json",
                    headers={"Content-Disposition":
                             f'attachment; filename="{name}"'})


# the bar over iRacing's interface (obsbar) - a browser source on THIS PC

@app.get("/cover")
async def cover_page() -> Response:
    return Response((FRONTEND_DIR / "cover.html").read_text("utf-8"),
                    media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-store"})


@app.get("/cover/state")
async def cover_state(request: Request) -> JSONResponse:
    fz = getattr(engine.source, "obs_freeze", None)
    if fz is None or _place(request) != "local":
        return JSONResponse({"on": False})
    return JSONResponse(fz.state())


@app.post("/cover/covered")
async def cover_covered(request: Request) -> JSONResponse:
    fz = getattr(engine.source, "obs_freeze", None)
    if fz is not None and _place(request) == "local":
        with contextlib.suppress(ValueError):
            fz.covered(int(request.query_params.get("seq", "")))
    return JSONResponse({"ok": True})


@app.get("/api/formation.csv")
async def download_formation() -> Response:
    """Speeding on the formation lap / before the green (Excel, German)."""
    st = engine.state
    slug = re.sub(r"[^A-Za-z0-9]+", "_", st.session_track).strip("_") or "race"
    name = f"formation_{slug}_{time.strftime('%Y-%m-%d')}.csv"
    return Response(formation.report_csv(st.formation),
                    media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             f'attachment; filename="{name}"'})


def _place(conn) -> str:
    host = conn.client.host if conn.client else ""
    return access.where(host, {k.lower(): v for k, v in conn.headers.items()})


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    """One dashboard.  ``?name=&pw=``: who it is; everybody but this PC needs
    the access password (multi-steward)."""
    await ws.accept()
    place = _place(ws)
    ok, why = access.admit(engine.access_cfg, place, ws.query_params.get("pw", ""))
    if not ok:
        await ws.send_text(json.dumps({"type": "login", "error": why,
                                       "place": place}))
        await ws.close(code=4401)
        return
    name = access.clean_name(ws.query_params.get("name", ""),
                             "Host" if place == "local" else "Steward")
    taken = {c["name"] for c in engine.clients.values()}
    base, n = name, 2
    while name in taken:                 # two "Thomas" -> "Thomas 2"
        name = f"{base[:access.MAX_NAME - 3]} {n}"
        n += 1
    token = access.new_token()
    engine.tokens[token] = name
    engine.clients[ws] = {"name": name, "place": place, "token": token}
    try:
        await ws.send_text(json.dumps({"type": "hello", "name": name,
                                       "place": place, "token": token,
                                       "icas": follow.INSTANCE_ID}))
        for message in engine.initial_messages():
            await ws.send_text(json.dumps(message))
        if engine.follower.active and place == "local":
            for message in engine.follower.initial_messages():
                if message.get("type") == "snapshot":   # OUR camera + net
                    message = {**message, "camera": engine.camera_info(),
                               "net": engine.net_status()}
                await ws.send_text(json.dumps(message))
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if (engine.follower.active and place == "local"
                    and not follow.is_local(msg)):
                ack = await engine.follower.send(msg, reply_to=ws)
            else:
                ack = engine.handle_client_message(msg, name, place)
            if ack is not None:
                await ws.send_text(json.dumps(ack))
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        engine.clients.pop(ws, None)
        engine.tokens.pop(token, None)


async def _race_loop() -> None:
    """Background task: drive the simulation/poll and broadcast to clients."""
    interval = 1.0 / SNAPSHOT_HZ
    while True:
        start = time.monotonic()
        engine.tick()

        if engine.follower.active:
            await _send_following()
            elapsed = time.monotonic() - start
            await asyncio.sleep(max(0.0, interval - elapsed))
            continue
        engine.follower.drain()
        if engine.follower.take_lost():
            # back to our own data: resend everything, our own names
            engine._last_event_rev = engine._last_track_rev = -1
            engine._stewards_sig = None
            for client, info in list(engine.clients.items()):
                with contextlib.suppress(Exception):
                    await client.send_text(json.dumps(
                        {"type": "hello", "name": info["name"],
                         "place": info["place"], "token": info["token"]}))

        messages: list[str] = []
        # Event log only when it changed.
        if engine.state.event_revision != engine._last_event_rev:
            engine._last_event_rev = engine.state.event_revision
            messages.append(json.dumps(
                {"type": "events", **engine.state.events_payload()}))
        # Track geometry only when it changed.
        if engine.state.track_revision != engine._last_track_rev:
            engine._last_track_rev = engine.state.track_revision
            messages.append(json.dumps(
                {"type": "track", **engine.state.track_payload()}))
        # The fast snapshot, every tick.
        messages.append(json.dumps(engine.snapshot_message()))
        # Who is online + the steward chat, when that changed.
        sig = engine.stewards_signature()
        if sig != engine._stewards_sig:
            engine._stewards_sig = sig
            messages.append(json.dumps(engine.stewards_payload()))

        dead: list[WebSocket] = []
        for client in list(engine.clients):
            try:
                for m in messages:
                    await client.send_text(m)
            except Exception:
                dead.append(client)
        for d in dead:
            engine.clients.pop(d, None)

        elapsed = time.monotonic() - start
        await asyncio.sleep(max(0.0, interval - elapsed))


async def _send_following() -> None:
    """Following a main iCAS: pass its messages on to our dashboards."""
    out = engine.follow_outgoing()
    dead: list[WebSocket] = []
    for client in list(engine.clients):
        if engine.clients[client]["place"] != "local":
            continue                     # only this PC's own browser follows
        try:
            for to, text in out:
                if to is None or to is client:
                    await client.send_text(text)
        except Exception:
            dead.append(client)
    for d in dead:
        engine.clients.pop(d, None)


# Static front-end - mounted last so /ws and /api take precedence.
class _NoCacheStatic(StaticFiles):
    """The dashboard files are always fetched fresh - after an update the
    browser kept the old app.js (no sector columns, 2026-10-27)."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return resp


if FRONTEND_DIR.is_dir():
    app.mount("/", _NoCacheStatic(directory=str(FRONTEND_DIR), html=True),
              name="frontend")


def main() -> None:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} server")
    parser.add_argument("--host", default="127.0.0.1",
                        help="bind address (use 0.0.0.0 to allow LAN access)")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--sim", action="store_true",
                        help="force simulator mode even if iRacing is running")
    parser.add_argument("--replay", metavar="LOG.jsonl",
                        help="play back a recorded race log instead of going live")
    parser.add_argument("--replay-speed", type=float, default=1.0,
                        help="replay speed multiplier (e.g. 4 = 4x faster)")
    args, _ = parser.parse_known_args()
    engine.tunnel.port = args.port
    engine._cover_settings()

    import uvicorn
    mode = ("REPLAY" if args.replay else
            "SIMULATOR" if args.sim else "auto (iRacing / simulator)")
    print("=" * 60)
    print(f"  {APP_NAME}  v{__version__}   [{mode}]")
    print(f"  Open  http://localhost:{args.port}  in your browser")
    print("=" * 60)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
