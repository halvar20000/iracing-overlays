"""Stream wizard - the launcher asks what is on today (2026-12-23).

Thomas: Andreas had the league set wrong; four places hold it (5010
championship_config, proam_config, show_config via /stream, iCAS profile) and
each is set differently.  The launcher now opens this wizard on every start:

  1. Was steht an?   KI-Stream / Mensch-Stream / Highlight-Video /
                     nur Rennleitung (iCAS) / nur Overlays (Test, Training)
  2. Liga + Saison   today's CLS races first, any league / season, or
                     "automatisch erkennen" (from the drivers in the field)
  3. Dieser PC       iCAS profile for the league, replay PC (.73) today?,
                     which overlays to start
  4. Zusammenfassung -> "Übernehmen und starten"

Applying writes the files BEFORE the overlays start (so they read the right
league at start-up), restarts running overlays that use a changed file, and
once the dashboard answers POSTs /stream/apply {mode, pick} (OBS, show_config,
5010 - the same as the /stream page).  iCAS reads racecontrol/data/
league_pin.json (valid on its day only) and loads that profile at once - no
waiting for the field detection (which never works for the SFL Cup: no linked
iRacing ids there).

The logic (load_context / plan / apply) is pure and tested in
test_stream_wizard.py; the Tk dialog is a thin layer over it.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLS_URL = "https://league.simracing-hub.com"
UA = "overlay-check"

STATE_FILE = HERE / "stream_wizard.json"          # last answers (gitignored + PROTECTED)
CHAMP_FILE = HERE / "championship_config.json"
PROAM_FILE = HERE / "proam_config.json"
REPLAY_FILE = HERE / "replay_pc_config.json"
PIN_FILE = HERE / "racecontrol" / "data" / "league_pin.json"
PROFILES_FILE = HERE / "racecontrol" / "data" / "steward_profiles.json"

MODES = [
    ("ki", "🤖 KI-Stream", "Gabi moderiert, REGIE + KI-Kommentar, Abspann"),
    ("mensch", "🎙 Mensch-Stream", "du / Andreas kommentiert, Kamera von Hand"),
    ("highlights", "🎬 Highlight-Video", "kein Stream – Video aus Replay + Race-Log"),
    ("steward", "🚩 Nur Rennleitung", "iCAS Control auf diesem PC, kein Stream"),
    ("test", "🔧 Nur Overlays", "Training / Test – an OBS wird nichts umgestellt"),
]
STREAM_MODES = ("ki", "mensch", "highlights")
AUTO = "auto"

# overlays started per answer ("all" = every overlay of the launcher)
START_SETS = {
    "ki": "all", "mensch": "all", "highlights": "all",
    "steward": ["racectrl"], "test": "all",
}


# -- small helpers ---------------------------------------------------------------
def _get_json(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _read(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def today_iso() -> str:
    return date.today().isoformat()


# -- what the dialog shows ----------------------------------------------------------
def load_context(get_json=_get_json, now=None, base: Path = HERE) -> dict:
    """CLS leagues + today's races, iCAS profiles, replay PC, last answers.
    Never raises: a CLS failure is in "error" and the lists stay empty."""
    now = time.time() if now is None else now
    ctx = {"leagues": [], "races": [], "error": "", "profiles": [], "profile_leagues": {},
           "replay_url": "", "last": _read(base / STATE_FILE.name)}
    try:
        raw = get_json(f"{CLS_URL}/api/overlay/leagues") or {}
        for lg in raw.get("leagues") or []:
            seasons = [{"id": s.get("id"), "name": s.get("name") or "", "status": s.get("status") or "",
                        "proam": bool(s.get("proAmEnabled")), "multiclass": bool(s.get("isMulticlass"))}
                       for s in lg.get("seasons") or [] if s.get("id")]
            # the raced season first: ACTIVE, then the rest as CLS lists them
            seasons.sort(key=lambda s: 0 if s["status"].upper() == "ACTIVE" else 1)
            if lg.get("slug"):
                ctx["leagues"].append({"slug": lg["slug"], "name": lg.get("name") or lg["slug"],
                                       "seasons": seasons})
    except Exception as e:
        ctx["error"] = f"CLS nicht erreichbar: {e}"[:160]
    try:
        import stream_countdown
        import stream_mode
        infos = {}
        for slug in stream_countdown.STREAM_START:
            try:
                infos[slug] = get_json(f"{CLS_URL}/api/overlay/round-info?league={urllib.parse.quote(slug)}")
            except Exception:
                pass
        ctx["races"] = stream_mode.todays_races(infos, now)
    except Exception as e:
        ctx["error"] = ctx["error"] or f"Rennen von heute: {e}"[:160]
    prof = _read(base / "racecontrol" / "data" / PROFILES_FILE.name)
    ctx["profiles"] = sorted((prof.get("profiles") or {}).keys(), key=str.lower)
    ctx["profile_leagues"] = {v: k for k, v in (prof.get("leagues") or {}).items()}
    rp = _read(base / REPLAY_FILE.name)
    ctx["replay_url"] = rp.get("url") or rp.get("url_off") or ""
    return ctx


def suggest_mode(race: dict | None, last: dict) -> str:
    if race and race.get("streamer"):
        import stream_mode
        m = stream_mode.suggest_mode(race.get("streamer"))
        if m:
            return m
    m = (last or {}).get("mode")
    return m if m in dict((k, 1) for k, *_ in MODES) else "ki"


def season_of(ctx: dict, slug: str, season_id: str | None) -> dict | None:
    for lg in ctx.get("leagues") or []:
        if lg["slug"] == slug:
            for s in lg["seasons"]:
                if s["id"] == season_id:
                    return s
            return lg["seasons"][0] if (lg["seasons"] and not season_id) else None
    return None


def league_name(ctx: dict, slug: str) -> str:
    for lg in ctx.get("leagues") or []:
        if lg["slug"] == slug:
            return lg["name"]
    return slug


# -- the answers -> file changes --------------------------------------------------------
def plan(ans: dict, ctx: dict, base: Path = HERE) -> list:
    """-> [{"file", "label", "set": {key: value}, "uses": [tags]}] for the
    answers {mode, league (slug | "auto"), season_id, profile, replay (bool|None)}.
    Only what differs from the files now is listed."""
    out = []
    mode, slug, sid = ans.get("mode"), ans.get("league") or AUTO, ans.get("season_id")
    champ = _read(base / CHAMP_FILE.name)
    if slug == AUTO:
        want = {"league_mode": "auto"}
        label = "Meisterschaft: Liga automatisch aus dem Feld"
    else:
        want = {"league_mode": "manual", "league_slug": slug, "season_id": sid}
        s = season_of(ctx, slug, sid)
        label = f"Meisterschaft: {league_name(ctx, slug)} · {(s or {}).get('name') or sid or ''} (fest)"
    diff = {k: v for k, v in want.items() if champ.get(k) != v}
    if diff:
        out.append({"file": CHAMP_FILE.name, "label": label, "set": diff, "uses": ["champ"]})

    proam = _read(base / PROAM_FILE.name)
    s = season_of(ctx, slug, sid) if slug != AUTO else None
    if s and s.get("proam"):
        want = {"league_slug": slug, "season_id": sid}
        label = f"PRO / AM: {league_name(ctx, slug)} · {s.get('name')}"
    else:
        # no Pro/Am today: never keep an old pinned season (22.12.: the pinned
        # 14th season left the WCT R1 without PRO / AM bars)
        want = {"season_id": None}
        label = "PRO / AM: keine feste Saison (WCT-Felder erkennt es selbst)"
    diff = {k: v for k, v in want.items() if proam.get(k) != v}
    if diff:
        out.append({"file": PROAM_FILE.name, "label": label, "set": diff,
                    "uses": ["standings", "driver", "trackmap", "results", "catch", "livery",
                             "dashboard", "racectrl"]})

    rp = _read(base / REPLAY_FILE.name)
    if ans.get("replay") is not None and (rp.get("url") or rp.get("url_off")):
        if ans["replay"] and not rp.get("url"):
            out.append({"file": REPLAY_FILE.name, "label": f"Replay-PC an ({rp.get('url_off')})",
                        "set": {"url": rp.get("url_off"), "url_off": None}, "uses": []})
        elif not ans["replay"] and rp.get("url"):
            out.append({"file": REPLAY_FILE.name, "label": "Replay-PC heute aus (Replays auf diesem PC)",
                        "set": {"url": "", "url_off": rp.get("url")}, "uses": []})

    if slug != AUTO and (mode == "steward" or ans.get("icas")):
        pin = {"slug": slug, "name": league_name(ctx, slug), "profile": ans.get("profile") or "",
               "day": today_iso()}
        if _read(base / "racecontrol" / "data" / PIN_FILE.name) != pin:
            out.append({"file": "racecontrol/data/" + PIN_FILE.name,
                        "label": f"iCAS: {pin['name']} · Profil „{pin['profile'] or 'wie zugeordnet'}“ (heute)",
                        "set": pin, "uses": [], "replace": True})
    elif (base / "racecontrol" / "data" / PIN_FILE.name).exists():
        # an older answer of today must not pin iCAS to another league
        out.append({"file": "racecontrol/data/" + PIN_FILE.name,
                    "label": "iCAS: Liga + Profil wieder aus dem Feld erkennen",
                    "set": {}, "uses": [], "delete": True})
    return out


def apply(changes: list, ans: dict, base: Path = HERE) -> list:
    """Write the planned changes (merge into the file, keys set to None are
    removed) + remember the answers.  -> tags whose files changed."""
    tags = []
    for c in changes:
        path = base / c["file"]
        if c.get("delete"):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            continue
        data = {} if c.get("replace") else _read(path)
        for k, v in c["set"].items():
            if v is None and k != "season_id":
                data.pop(k, None)
            else:
                data[k] = v
        _write(path, data)
        tags += [t for t in c.get("uses") or [] if t not in tags]
    _write(base / STATE_FILE.name, dict(ans, day=today_iso(), at=time.time()))
    return tags


def start_tags(mode: str, all_tags: list, with_icas: bool) -> list:
    want = START_SETS.get(mode, [])
    tags = list(all_tags) if want == "all" else list(want)
    if not with_icas and "racectrl" in tags and mode != "steward":
        tags.remove("racectrl")
    if with_icas and "racectrl" not in tags and "racectrl" in all_tags:
        tags.append("racectrl")
    return [t for t in all_tags if t in tags]


def stream_apply(mode: str, ans: dict, ctx: dict, post=None, wait_s=60.0, url="http://127.0.0.1:5000"):
    """Wait for the dashboard, then /stream/apply (OBS, show_config, 5010) -
    -> its result dict or {"error": ...}."""
    if mode not in STREAM_MODES:
        return None
    slug = ans.get("league") or AUTO
    s = season_of(ctx, slug, ans.get("season_id")) if slug != AUTO else None
    body = {"mode": mode, "pick": {"league": slug, "season_id": ans.get("season_id"),
                                   "league_name": league_name(ctx, slug), "season": (s or {}).get("name") or ""}}

    def _post(u, b):
        req = urllib.request.Request(u, data=json.dumps(b).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))
    post = post or _post
    end = time.time() + wait_s
    last = ""
    while True:
        try:
            return post(url + "/stream/apply", body)
        except Exception as e:
            last = str(e)
        if time.time() > end:
            return {"error": f"Dashboard (5000) antwortet nicht: {last}"[:200]}
        time.sleep(2)


# -- Tk dialog ----------------------------------------------------------------------------
class WizardDialog:
    """Modal Toplevel over the launcher.  on_done(ans, changes) runs after
    "Übernehmen" (in the Tk thread); closing / "Überspringen" changes nothing."""

    def __init__(self, master, colors: dict, on_done, base: Path = HERE):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.master, self.c, self.on_done, self.base = master, colors, on_done, base
        self.ctx = None
        self.page = 0
        w = self.win = tk.Toplevel(master)
        w.title("Stream-Assistent")
        w.configure(bg=colors["bg"])
        w.transient(master)
        try:                                 # centred over the launcher
            master.update_idletasks()
            x = master.winfo_rootx() + max(0, (master.winfo_width() - 640) // 2)
            y = master.winfo_rooty() + 40
            w.geometry(f"640x560+{x}+{y}")
        except Exception:
            w.geometry("640x560")
        w.protocol("WM_DELETE_WINDOW", self.close)
        self.body = tk.Frame(w, bg=colors["bg"])
        self.body.pack(fill="both", expand=True, padx=18, pady=(14, 6))
        bar = tk.Frame(w, bg=colors["bg"])
        bar.pack(fill="x", padx=18, pady=(0, 14))
        self.b_skip = self._btn(bar, "Überspringen", self.close)
        self.b_skip.pack(side="left")
        self.b_next = self._btn(bar, "Weiter ›", self.next, primary=True)
        self.b_next.pack(side="right")
        self.b_back = self._btn(bar, "‹ Zurück", self.back)
        self.b_back.pack(side="right", padx=(0, 6))
        self.v_mode = tk.StringVar()
        self.v_pick = tk.StringVar()          # "race:<i>" | "other" | "auto"
        self.v_league = tk.StringVar()
        self.v_season = tk.StringVar()
        self.v_profile = tk.StringVar()
        self.v_replay = tk.BooleanVar(value=True)
        self.v_icas = tk.BooleanVar(value=False)
        self.v_start = tk.BooleanVar(value=True)
        self._loading()
        threading.Thread(target=self._load, daemon=True).start()
        w.after(50, w.grab_set)

    # widgets
    def _btn(self, parent, text, cmd, primary=False):
        c = self.c
        return self.tk.Button(parent, text=text, command=cmd, relief="flat", padx=14, pady=6,
                              bg=c["accent"] if primary else c["panel"], fg="white" if primary else c["text"],
                              activebackground=c["accent2"] if primary else "#2a2a38",
                              activeforeground="white", font=("Segoe UI", 9, "bold"), cursor="hand2")

    def _clear(self):
        for ch in self.body.winfo_children():
            ch.destroy()

    def _title(self, text, sub=""):
        tk, c = self.tk, self.c
        tk.Label(self.body, text=text, bg=c["bg"], fg=c["text"], font=("Segoe UI", 15, "bold"),
                 anchor="w").pack(fill="x")
        if sub:
            tk.Label(self.body, text=sub, bg=c["bg"], fg=c["muted"], font=("Segoe UI", 9),
                     anchor="w", justify="left", wraplength=590).pack(fill="x", pady=(2, 10))

    def _radio(self, var, value, text, sub=""):
        tk, c = self.tk, self.c
        f = tk.Frame(self.body, bg=c["panel"])
        f.pack(fill="x", pady=2)
        tk.Radiobutton(f, text=text, variable=var, value=value, bg=c["panel"], fg=c["text"],
                       selectcolor=c["bg"], activebackground=c["panel"], activeforeground=c["text"],
                       font=("Segoe UI", 10, "bold"), anchor="w", command=self._refresh_nav).pack(
            side="left", padx=8, pady=5)
        if sub:
            tk.Label(f, text=sub, bg=c["panel"], fg=c["muted"], font=("Segoe UI", 9)).pack(side="left")

    def _check(self, var, text, sub=""):
        tk, c = self.tk, self.c
        f = tk.Frame(self.body, bg=c["panel"])
        f.pack(fill="x", pady=2)
        tk.Checkbutton(f, text=text, variable=var, bg=c["panel"], fg=c["text"], selectcolor=c["bg"],
                       activebackground=c["panel"], activeforeground=c["text"],
                       font=("Segoe UI", 10, "bold"), anchor="w").pack(side="left", padx=8, pady=5)
        if sub:
            tk.Label(f, text=sub, bg=c["panel"], fg=c["muted"], font=("Segoe UI", 9),
                     wraplength=330, justify="left").pack(side="left")

    def _note(self, text, color=None):
        self.tk.Label(self.body, text=text, bg=self.c["bg"], fg=color or self.c["warn"],
                      font=("Segoe UI", 9), anchor="w", justify="left", wraplength=590).pack(fill="x", pady=(6, 0))

    # data
    def _loading(self):
        self._clear()
        self._title("Stream-Assistent", "Lade Ligen und die Rennen von heute aus CLS …")
        self.b_next.config(state="disabled")
        self.b_back.config(state="disabled")

    def _load(self):
        ctx = load_context(base=self.base)
        try:
            self.win.after(0, lambda: self._loaded(ctx))
        except Exception:
            pass

    def _loaded(self, ctx):
        self.ctx = ctx
        last = ctx.get("last") or {}
        race = ctx["races"][0] if ctx["races"] else None
        self.v_mode.set(suggest_mode(race, last))
        if race:
            self.v_pick.set("race:0")
        elif last.get("league") == AUTO:
            self.v_pick.set("auto")
        else:
            self.v_pick.set("other")
        slug = (race or {}).get("league") or (last.get("league") if last.get("league") != AUTO else "")
        if not slug and ctx["leagues"]:
            slug = ctx["leagues"][0]["slug"]
        self.v_league.set(league_name(ctx, slug) if slug else "")
        self.v_icas.set(bool(last.get("icas")))
        self.v_replay.set(last.get("replay", True) is not False)
        self.show(0)

    # pages
    def show(self, n):
        self.page = n
        self._clear()
        [self._p_mode, self._p_league, self._p_pc, self._p_sum][n]()
        self._refresh_nav()

    def _refresh_nav(self):
        self.b_back.config(state="normal" if self.page else "disabled")
        self.b_next.config(state="normal",
                           text="✓ Übernehmen und starten" if self.page == 3 else "Weiter ›")

    def next(self):
        if self.page == 3:
            return self._finish()
        if self.page == 1 and not self._answers().get("league"):
            return
        self.show(self.page + 1)

    def back(self):
        if self.page:
            self.show(self.page - 1)

    def _p_mode(self):
        race = self.ctx["races"][0] if self.ctx["races"] else None
        sub = "Bitte wählen. "
        if race:
            sub += (f"Heute laut CLS: {race['league_name']} · Lauf {race['round']} · {race['track']} · "
                    f"Stream {race.get('start_at') or '?'} Uhr · Streamer: {race.get('streamer') or '–'}")
            if race.get("format_text"):
                sub += f"\nAblauf: {race['format_text']}"
        else:
            sub += "Heute steht in CLS kein Rennen." + (f" ({self.ctx['error']})" if self.ctx["error"] else "")
        self._title("1 · Was steht heute an?", sub)
        for key, text, desc in MODES:
            self._radio(self.v_mode, key, text, desc)

    def _seasons_for(self, name):
        for lg in self.ctx["leagues"]:
            if lg["name"] == name:
                return lg
        return None

    def _p_league(self):
        tk, ttk, c = self.tk, self.ttk, self.c
        self._title("2 · Liga und Saison",
                    "Alle Overlays, iCAS und die KI-Show nehmen diese Liga – nicht mehr an vier Stellen einzeln.")
        for i, r in enumerate(self.ctx["races"]):
            self._radio(self.v_pick, f"race:{i}",
                        f"{r['league_name']} · Lauf {r['round']} · {r['track']}",
                        f"heute {r.get('start_at') or ''} · {r.get('season') or ''}"
                        + (f"\n{r['format_text']}" if r.get("format_text") else ""))
        self._radio(self.v_pick, "other", "Andere Liga / Saison:", "z. B. Replay eines früheren Laufs")
        f = tk.Frame(self.body, bg=c["bg"])
        f.pack(fill="x", padx=28, pady=(2, 6))
        names = [lg["name"] for lg in self.ctx["leagues"]]
        cb_l = ttk.Combobox(f, values=names, textvariable=self.v_league, state="readonly", width=26)
        cb_l.pack(side="left")
        cb_s = ttk.Combobox(f, textvariable=self.v_season, state="readonly", width=30)
        cb_s.pack(side="left", padx=(8, 0))

        def fill(*_):
            lg = self._seasons_for(self.v_league.get())
            vals = [s["name"] + ("  (läuft)" if s["status"].upper() == "ACTIVE" else "")
                    for s in (lg or {}).get("seasons", [])]
            cb_s.config(values=vals)
            if vals and self.v_season.get() not in vals:
                self.v_season.set(vals[0])
            self.v_pick.set("other") if _ else None
        cb_l.bind("<<ComboboxSelected>>", fill)
        cb_s.bind("<<ComboboxSelected>>", lambda e: self.v_pick.set("other"))
        fill()
        self._radio(self.v_pick, "auto", "Automatisch erkennen",
                    "aus den Fahrern im Feld (geht nicht im SFL Cup)")
        if self.ctx["error"]:
            self._note(self.ctx["error"])

    def _answers(self) -> dict:
        ctx, pick = self.ctx, self.v_pick.get()
        ans = {"mode": self.v_mode.get(), "icas": bool(self.v_icas.get()) or self.v_mode.get() == "steward",
               "replay": bool(self.v_replay.get()) if ctx["replay_url"] and self.v_mode.get() in STREAM_MODES
               else None,
               "profile": self.v_profile.get() if self.v_profile.get() in ctx["profiles"] else "",
               "start": bool(self.v_start.get())}
        if pick == "auto":
            ans.update(league=AUTO, season_id=None)
        elif pick.startswith("race:"):
            r = ctx["races"][int(pick[5:])]
            ans.update(league=r["league"], season_id=r.get("season_id"))
        else:
            lg = self._seasons_for(self.v_league.get())
            if not lg:
                return dict(ans, league="")
            sname = self.v_season.get().replace("  (läuft)", "")
            s = next((s for s in lg["seasons"] if s["name"] == sname), (lg["seasons"] or [{}])[0])
            ans.update(league=lg["slug"], season_id=s.get("id"))
        return ans

    def _p_pc(self):
        ttk, tk, c = self.ttk, self.tk, self.c
        ans = self._answers()
        mode = ans["mode"]
        self._title("3 · Auf diesem PC", "")
        if mode != "steward":
            self._check(self.v_icas, "iCAS Rennleitung läuft auf diesem PC",
                        "Nur anhaken, wenn dieser PC heute auch die Rennleitung macht (Admin-Account).")
        if ans["icas"] and ans["league"] != AUTO:
            mapped = self.ctx["profile_leagues"].get(ans["league"], "")
            if self.v_profile.get() not in self.ctx["profiles"]:
                self.v_profile.set(mapped)
            f = tk.Frame(self.body, bg=c["panel"])
            f.pack(fill="x", pady=2)
            tk.Label(f, text="iCAS-Regelprofil:", bg=c["panel"], fg=c["text"],
                     font=("Segoe UI", 10, "bold")).pack(side="left", padx=8, pady=6)
            ttk.Combobox(f, values=self.ctx["profiles"], textvariable=self.v_profile,
                         state="readonly", width=30).pack(side="left")
            if not self.ctx["profiles"]:
                self._note("Noch keine iCAS-Profile – iCAS einmal starten, Regeln einstellen und als Profil "
                           "speichern. Bis dahin nimmt iCAS seine aktuellen Regeln.")
            elif not mapped:
                self._note(f"Für {league_name(self.ctx, ans['league'])} ist noch kein Profil zugeordnet – "
                           "das gewählte wird ab jetzt dieser Liga zugeordnet.")
        elif ans["icas"]:
            self._note("Liga automatisch: iCAS lädt das Profil, sobald es die Liga im Feld erkennt.",
                       c["muted"])
        if self.ctx["replay_url"] and mode in STREAM_MODES:
            self._check(self.v_replay, "Replay-PC heute dabei",
                        f"{self.ctx['replay_url']} – aus = Replays auf diesem PC")
        self._check(self.v_start, "Overlays jetzt starten",
                    "nur iCAS" if mode == "steward" else "alle Overlays des Launchers")

    def _p_sum(self):
        ans = self._answers()
        self.changes = plan(ans, self.ctx, base=self.base)
        mode = dict((k, t) for k, t, _ in MODES)[ans["mode"]]
        self._title("4 · Zusammenfassung", f"{mode} · {league_name(self.ctx, ans['league']) if ans['league'] != AUTO else 'Liga automatisch'}")
        today = next((r for r in self.ctx["races"] if r.get("league") == ans.get("league")), None)
        if today and today.get("format_text"):
            self._note("• Ablauf laut CLS: " + today["format_text"], self.c["text"])
        elif today:
            self._note("• Ablauf: in CLS noch nicht eingetragen (Saison bearbeiten → Event format)",
                       self.c["muted"])
        for ch in self.changes:
            self._note("• " + ch["label"], self.c["text"])
        if not self.changes:
            self._note("• Dateien sind schon richtig eingestellt.", self.c["muted"])
        if ans["mode"] in STREAM_MODES:
            self._note("• Danach stellt das Dashboard OBS und die KI-Show um (wie die Seite /stream) und "
                       "prüft alles – das Ergebnis kommt in einem eigenen Fenster.", self.c["text"])
        if ans["start"]:
            self._note("• Startet " + ("iCAS" if ans["mode"] == "steward" else "alle Overlays") + ".",
                       self.c["text"])

    def _finish(self):
        ans = self._answers()
        changes = getattr(self, "changes", None)
        if changes is None:
            changes = plan(ans, self.ctx, base=self.base)
        self.close()
        self.on_done(ans, changes, self.ctx)

    def close(self):
        try:
            self.win.grab_release()
            self.win.destroy()
        except Exception:
            pass


def show_result(master, colors: dict, res: dict) -> None:
    """The /stream/apply result as a small window (open points first)."""
    import tkinter as tk
    w = tk.Toplevel(master)
    w.title("Stream vorbereitet")
    w.configure(bg=colors["bg"])
    w.geometry("620x520")
    txt = tk.Text(w, bg=colors["panel"], fg=colors["text"], relief="flat", wrap="word",
                  font=("Segoe UI", 10), padx=10, pady=10)
    txt.pack(fill="both", expand=True, padx=12, pady=12)
    txt.tag_config("bad", foreground=colors["bad"])
    txt.tag_config("ok", foreground=colors["ok"])
    txt.tag_config("dim", foreground=colors["muted"])
    if res.get("error"):
        txt.insert("end", res["error"] + "\n", "bad")
    else:
        bad = res.get("bad") or 0
        txt.insert("end", (f"{bad} Punkt(e) offen\n\n" if bad else "Alles bereit ✓\n\n"), "bad" if bad else "ok")
        items = sorted(res.get("items") or [], key=lambda i: 0 if i.get("ok") is False else 1)
        for i in items:
            mark, tag = ("✗", "bad") if i.get("ok") is False else (("✓", "ok") if i.get("ok") else ("•", "dim"))
            txt.insert("end", f"{mark} {i.get('group')}: {i.get('name')}", tag)
            if i.get("detail"):
                txt.insert("end", f" – {i['detail']}", "dim")
            txt.insert("end", "\n")
        txt.insert("end", "\nDetails und erneut prüfen: http://localhost:5000/stream\n", "dim")
    txt.config(state="disabled")
