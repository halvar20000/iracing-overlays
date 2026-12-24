"""
STREAM VORBEREITEN - one page that switches between an AI stream (Gabi,
REGIE, voice) and a human stream (Thomas / Andreas commentate) and checks
everything that changes from stream to stream (Thomas, 2026-12-17: "alle
Parameter in OBS, in den Overlays und Einstellungen umstellen und prüfen,
auch die Videos und das Bild für die Streckenführung").

Served by the dashboard (5000): /stream (page), /stream/status?mode=
(check only), POST /stream/apply {mode} (change, then check).

Today's race comes from CLS round-info (leagues in STREAM_START, round on
today's local date); its `streamer` ("AI-Streamer" / "Thomas" / ...)
suggests the mode. Every item = {group, name, ok (True / False / None =
note), detail, changed}. Nothing is changed by the check alone.

What the two modes set:
  * show_config.json: ki_show (+ auto_start, start_at = STREAM_START of the
    league) - the AI moderation, Abspann and their auto start
  * REGIE off for a human stream
  * 5010 championship: league + season of today's race, mode manual
  * OBS profile "AI Streaming" / "Human Streaming" (not while live)
  * Moderator scene: MyCam on (human) / off (AI); Gabi + Gabi Ruhe off,
    Gabi without loop
  * commentary_voice: audio via OBS, not muted, Monitor and Output (both
    modes: "Frag Claude" needs it in a human stream too)
  * Streckenvideo / Streckenführung / Streckenort: today's file from
    show_notes/videos, track_maps, zoom_videos (same name rule as the show)
Third mode "highlights" (2026-12-18): no stream - the highlight video from
replay + race log (/highlights), voiced by Thomas afterwards. KI show off,
REGIE off, MyCam / Gabi / Gabi Ruhe off, OBS neither streaming nor
recording, the recording able to PAUSE, the voice + the mic / Discord
(`mute_sources`) MUTED so the video carries only the iRacing sound; nothing
for today's race (5010, track files) is touched. Mensch turns `mute_sources`
back on; KI only shows their state (never opens a mic by itself). The voice
is turned on again by both stream modes.
Pure logic: OBS, HTTP and the dashboard parts are injected (test_stream_mode.py).
"""
from __future__ import annotations

import json
import os
import re
import socket
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import show_runner
import cls_format
import stream_countdown

HERE = Path(__file__).resolve().parent
CLS_URL = "https://league.simracing-hub.com"
UA = "iracing-overlays stream-mode"
RACE_TTL_S = 600
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".svg")
MODES = ("ki", "mensch", "highlights")
MODE_NAMES = {"ki": "KI-Stream", "mensch": "Mensch-Stream", "highlights": "Highlight-Video"}
AI_STREAMERS = ("ai-streamer", "ai", "ki", "ki-streamer")
MONITOR_AND_OUTPUT = "OBS_MONITORING_TYPE_MONITOR_AND_OUTPUT"

DEFAULTS = {
    "profiles": {"ki": "AI Streaming", "mensch": "Human Streaming"},
    "cam_source": "MyCam",                 # Moderator: on for a human stream, off for AI
    # audio inputs that must NOT be in a highlight video (Thomas voices it later)
    # and must be on for a human stream
    "mute_sources": ["Elgato XLR Dock", "Discord"],
    # overlays the highlight video uses (grid scene, result + table pages)
    "highlight_overlays": {"5001": "Startaufstellung", "5002": "Ergebnis", "5010": "Meisterschaft"},
    "voice_source": "commentary_voice",
    "track_map_dir": "track_maps",         # Streckenführung pictures, named after the track
    "champ_url": "http://127.0.0.1:5010",
    # KI stream: minutes of intro (song + slides) before the moderation starts;
    # the OBS macro must start the stream this much before start_at
    "intro_min": 4,
    # overlays that should run for any stream (port: name)
    "overlays": {"5002": "Ergebnis", "5005": "Tower", "5010": "Meisterschaft",
                 "5011": "Session / Countdown", "5015": "Duell", "5016": "Wetter"},
}


def macro_time(start_at: str, intro_min) -> str:
    """'19:45', 4 -> '19:41' (latest time the OBS macro should start the stream)."""
    try:
        hh, mm = [int(x) for x in str(start_at or "").split(":")]
        t = hh * 60 + mm - int(intro_min or 0)
    except (TypeError, ValueError):
        return ""
    t %= 24 * 60
    return f"{t // 60:02d}:{t % 60:02d}"


def mode_cfg(show_cfg: dict) -> dict:
    c = json.loads(json.dumps(DEFAULTS))
    for k, v in ((show_cfg or {}).get("stream_mode") or {}).items():
        if isinstance(v, dict) and isinstance(c.get(k), dict):
            c[k].update(v)
        else:
            c[k] = v
    return c


def suggest_mode(streamer) -> str | None:
    s = str(streamer or "").strip().lower()
    if not s or s == "open":
        return None
    return "ki" if s in AI_STREAMERS or s.startswith("ai") else "mensch"


def _get_json(url: str, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _post_json(url: str, body: dict, timeout=5):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def todays_races(round_infos: dict, now: float, tz=None) -> list:
    """Races on today's local date: [{league, league_name, round, name, track,
    streamer, season_id, race_t, stream_t, start_at}] sorted by time."""
    tz = stream_countdown._tz() if tz is None else tz
    today = (datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now)).date()
    out = []
    for slug, ri in (round_infos or {}).items():
        season = (ri or {}).get("season") or {}
        lg = (ri or {}).get("league") or {}
        for r in (ri or {}).get("rounds") or []:
            t = stream_countdown._iso(r.get("startsAt"))
            if t is None or str(r.get("status") or "").upper() == "CANCELLED":
                continue
            day = (datetime.fromtimestamp(t, tz) if tz else datetime.fromtimestamp(t)).date()
            if day != today:
                continue
            st = stream_countdown.stream_time(t, slug, tz=tz)
            out.append({"league": slug, "league_name": stream_countdown.LEAGUE_SHORT.get(slug) or lg.get("name") or slug,
                        "round": r.get("number"), "name": r.get("name") or "", "track": r.get("track") or "",
                        "streamer": r.get("streamer"), "season_id": season.get("id"),
                        "season": season.get("name"), "race_t": t, "stream_t": st,
                        "start_at": stream_countdown.STREAM_START.get(slug) or "",
                        # CLS v2.91 event format ("Fahrplan"), None on an older CLS / not set
                        "format": r.get("eventFormat"), "format_text": cls_format.format_text(r.get("eventFormat"))})
    return sorted(out, key=lambda e: e["race_t"])


def _files_in(folder: Path, exts, depth=2) -> list:
    out = []
    try:
        for p in folder.iterdir():
            if p.is_dir():
                if depth > 1:
                    out += _files_in(p, exts, depth - 1)
            elif p.suffix.lower() in exts:
                out.append(p)
    except OSError:
        pass
    return out


# file names on the shared Drive say it shorter / otherwise ("Cota Track.png",
# "LeMans Track.png", "Hockenheimrin Track.png")
FILE_ALIASES = {"americas": "cota", "mans": "lemans", "heures": "lemans", "spielberg": "redbull",
                "petersburg": "stpete", "villeneuve": "montreal", "panorama": "bathurst",
                "portimao": "algarve"}


_STEM_OK = {"track", "map", "strecke", "gp", "main", "layout"}


def _track_words(track: str) -> set:
    plain = "".join(c for c in __import__("unicodedata").normalize("NFKD", (track or "").lower())
                    if not __import__("unicodedata").combining(c))
    w = show_runner._words(show_runner.with_aliases(track)) | show_runner._words(plain)
    # generic words never join (Monza: "autodromonazionale" matched Miami's "Autodrome", 2026-12-23)
    seq = [x for x in re.findall(r"[a-z]+", plain) if x not in show_runner._GENERIC]
    w |= {a + b for a, b in zip(seq, seq[1:]) if len(a + b) >= 6}    # Red Bull -> redbull
    hit = {k for k in FILE_ALIASES if k in w}
    # the alias replaces the word ("of the Americas" is COTA, not Road America)
    return (w - hit) | {FILE_ALIASES[k] for k in hit}


def _score(want: set, words: set) -> int:
    """Shared words; a long common start counts too (hockenheimring ~ hockenheimrin)."""
    sc = 0
    for w in want:
        best = 0
        for f in words:
            if w == f:
                best = max(best, len(w))
            else:
                n = len(__import__("os").path.commonprefix([w, f]))
                if n >= 6:
                    best = max(best, n)
        sc += best
    return sc


def find_track_file(folders, track: str, exts) -> tuple[bool, Path | None]:
    """(any file of that kind found?, the one for this track). Looks in each
    folder and one level of sub-folders (Drive: "Strecken Videos/Interlagos/
    Interlagos GP.mp4"); a word of the track (>= 4 letters, not "circuit" ...)
    in the file OR its folder name. The first folder with a hit wins."""
    want = _track_words(track)
    any_file = False
    for folder in folders:
        if not folder:
            continue
        folder = Path(folder)
        files = _files_in(folder, exts) if folder.is_dir() else []
        any_file = any_file or bool(files)
        ranked = []
        for p in files:
            words = set(re.findall(r"[a-zäöüßó]+", p.stem.lower()))
            if p.parent != folder:
                words |= set(re.findall(r"[a-zäöüßó]+", p.parent.name.lower()))
            sc = _score(want, words)
            if sc > 0:
                # same score: fewest extra words in the file name ("Red Bull
                # Ring.png" before "Red_Bull_Ring_moto_2022.png", Thomas
                # 2026-12-17), digits count as extra, then png / jpg, then name
                stem = re.findall(r"[a-zäöüßó]+|\d+", p.stem.lower())
                extra = sum(1 for w in stem if w not in _STEM_OK and not _score(want, {w})
                            and not (len(w) < 4 and any(x.startswith(w) or w in x for x in want)))
                ext = 0 if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".mp4") else 1
                ranked.append((-sc, extra, ext, p.name, p))
        if ranked:
            return True, min(ranked)[-1]
    return any_file, None


def find_track_image(img_dir: Path, track: str) -> tuple[bool, Path | None]:
    return find_track_file([img_dir], track, IMAGE_EXT)


def _port_open(port: int, timeout=0.4) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _same_file(a, b) -> bool:
    return os.path.normcase(os.path.abspath(str(a or ""))) == os.path.normcase(os.path.abspath(str(b or "")))


def _dir(cfg_value, default) -> Path:
    d = Path(cfg_value or default)
    return d if d.is_absolute() else HERE / d


class StreamMode:
    def __init__(self, obs, show_cfg, *, config_file: Path | None = None, cfgs_live=(),
                 set_director=None, director_on=None, show_info=None, iracing=None,
                 get_json=_get_json, post_json=_post_json, port_open=_port_open, clock=time.time,
                 tz=None):
        self.obs = obs
        self.show_cfg = show_cfg              # callable -> merged show_config
        self.config_file = config_file or show_runner.CONFIG_FILE
        self.cfgs_live = cfgs_live            # callable -> [cfg dicts of the running shows]
        self.set_director = set_director
        self.director_on = director_on
        self.show_info = show_info            # callable -> {"script": bool, "edited": bool, "avatar": {...}}
        self.iracing = iracing                # callable -> (connected, track name)
        self._get, self._post, self._port_open = get_json, post_json, port_open
        self.clock = clock
        self.tz = tz
        self._races, self._races_t, self.race_error = [], 0.0, ""
        self._champ_auto = False
        self.last_mode = None
        self.last_run = None

    # -- today's race ------------------------------------------------------------
    def races(self, force=False) -> list:
        now = self.clock()
        if not force and self._races_t and now - self._races_t < RACE_TTL_S:
            return self._races
        infos, err = {}, []
        for slug in stream_countdown.STREAM_START:
            try:
                infos[slug] = self._get(f"{CLS_URL}/api/overlay/round-info?league={urllib.parse.quote(slug)}")
            except Exception as e:
                err.append(f"{slug}: {e}"[:120])
        if infos or not self._races:
            self._races = todays_races(infos, now, self.tz)
        self._races_t, self.race_error = now, "; ".join(err)
        return self._races

    def race(self, force=False) -> dict | None:
        rs = self.races(force)
        if not rs:
            return None
        now = self.clock()
        later = [r for r in rs if r["race_t"] > now - 4 * 3600]
        return (later or rs)[0]

    # -- run ------------------------------------------------------------------------
    def picked_race(self, pick: dict | None, force=False) -> dict | None:
        """The launcher's stream wizard chose league + season (pick
        {"league", "season_id", "league_name", "season"}): today's CLS race of
        that league, else a race entry with only the league / season (a replay
        of an earlier round, a race CLS does not list for today).  No pick /
        "auto" = today's race as before."""
        race = self.race(force=force)
        slug = str((pick or {}).get("league") or "").strip().lower()
        if not slug or slug == "auto":
            return race
        sid = (pick or {}).get("season_id") or None
        for r in self.races():
            if r["league"] == slug:
                return dict(r, season_id=sid or r.get("season_id"),
                            season=(pick or {}).get("season") or r.get("season"))
        return {"league": slug,
                "league_name": (pick or {}).get("league_name")
                or stream_countdown.LEAGUE_SHORT.get(slug) or slug,
                "round": None, "name": "", "track": "", "streamer": None, "season_id": sid,
                "season": (pick or {}).get("season") or "", "race_t": self.clock(), "stream_t": None,
                "start_at": stream_countdown.STREAM_START.get(slug) or "", "picked": True}

    def run(self, mode: str | None = None, apply: bool = False, pick: dict | None = None) -> dict:
        race = self.picked_race(pick, force=apply) if pick else self.race(force=apply)
        self._champ_auto = str((pick or {}).get("league") or "").lower() == "auto"
        suggested = suggest_mode(race and race.get("streamer"))
        mode = mode if mode in MODES else (self.last_mode or suggested or "ki")
        if apply:
            self.last_mode = mode
        if mode == "highlights":
            return self._highlights(race, suggested, apply)
        cfg = self.show_cfg()
        mc = mode_cfg(cfg)
        items: list = []

        def add(group, name, ok, detail="", changed=False):
            items.append({"group": group, "name": name, "ok": ok, "detail": detail, "changed": changed})

        track = (race or {}).get("track") or ""
        if race and race.get("picked"):
            add("Rennen", f"{race['league_name']} · {race.get('season') or ''}", True,
                "im Launcher-Assistenten gewählt – heute kein Rennen dieser Liga in CLS")
        elif race:
            add("Rennen", f"{race['league_name']} · Lauf {race['round']} · {track}", True,
                f"Streamer laut CLS: {race.get('streamer') or '–'} · Stream {race.get('start_at') or '?'} Uhr")
        else:
            add("Rennen", "Heute kein Rennen in CLS gefunden", None,
                self.race_error or "Liga / Strecke bitte von Hand prüfen")
        if suggested and suggested != mode:
            add("Rennen", "Modus passt nicht zu CLS", False,
                f"CLS sagt {race.get('streamer')} → {'KI' if suggested == 'ki' else 'Mensch'}-Stream")

        self._settings(mode, race, cfg, apply, add)
        macro_at = ""
        if mode == "ki":
            start = (race or {}).get("start_at") or cfg.get("start_at") or ""
            macro_at = macro_time(start, mc.get("intro_min"))
            if macro_at:
                add("Einstellungen", f"OBS-Makro: Stream spätestens um {macro_at} Uhr starten", None,
                    f"Moderation (Gabi) beginnt um {start} Uhr - davor laufen "
                    f"{mc.get('intro_min')} Min Intro mit Song. Startet das Makro später, "
                    f"wird das Intro kürzer; startet es um {start}, beginnt Gabi sofort.")
        self._champ(race, mc, apply, add)
        self._obs_all(mode, race, cfg, mc, apply, add)
        self._files(track, cfg, mode, add)
        self._running(mode, race, mc, add)
        res = {"mode": mode, "suggested": suggested, "race": race, "applied": apply,
               "macro_at": macro_at,
               "at": self.clock(), "items": items,
               "bad": sum(1 for i in items if i["ok"] is False)}
        self.last_run = res
        return res

    # -- show_config + REGIE ----------------------------------------------------------
    def _settings(self, mode, race, cfg, apply, add):
        want = {"ki_show": mode == "ki"}
        if mode == "ki":
            want["auto_start"] = True
            if race and race.get("start_at"):
                want["start_at"] = race["start_at"]
        cur = {k: (cfg.get(k) is not False) if k == "ki_show" else cfg.get(k) for k in want}
        diff = {k: v for k, v in want.items() if cur.get(k) != v}
        label = ("KI-Show an, Auto-Start " + str(want.get("start_at") or cfg.get("start_at")) + " Uhr"
                 if mode == "ki" else "KI-Show aus (keine Moderation, kein Abspann)")
        if mode == "highlights":
            label = "KI-Show aus (kein Auto-Start, kein Abspann während des Replays)"
        if diff and apply:
            try:
                try:
                    data = json.loads(self.config_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = {}
                data.update(diff)
                tmp = self.config_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, self.config_file)
                for c in (self.cfgs_live() if callable(self.cfgs_live) else self.cfgs_live):
                    c.update(diff)
            except OSError as e:
                add("Einstellungen", label, False, f"nicht gespeichert: {e}")
                return
            add("Einstellungen", label, True,
                "war: " + ", ".join(f"{k} = {cur.get(k)}" for k in diff), changed=True)
        else:
            add("Einstellungen", label, not diff,
                ("ist: " + ", ".join(f"{k} = {cur.get(k)}" for k in diff)) if diff else "")
        if self.director_on:
            on = bool(self.director_on())
            if mode in ("mensch", "highlights") and on:
                if apply and self.set_director:
                    self.set_director(False)
                    add("Einstellungen", "REGIE aus", True, "ausgeschaltet", changed=True)
                else:
                    add("Einstellungen", "REGIE aus", False, "REGIE läuft")
            elif mode == "ki":
                add("Einstellungen", "REGIE", None, "schaltet die Moderation nach der Übergabe selbst ein")

    # -- 5010 ---------------------------------------------------------------------------
    def _champ(self, race, mc, apply, add):
        url = (mc.get("champ_url") or "").rstrip("/")
        try:
            cur = (self._get(url + "/api/config", timeout=3) or {}).get("config") or {}
        except Exception:
            add("Meisterschaft", "5010 läuft nicht", False, "im Launcher starten")
            return
        if getattr(self, "_champ_auto", False):
            want = {"league_mode": "auto"}
            diff = was = cur.get("league_mode") != "auto"
            if diff and apply:
                try:
                    self._post(url + "/api/config", want)
                    diff = False
                except Exception as e:
                    add("Meisterschaft", "Liga automatisch", False, f"nicht gesetzt: {e}")
                    return
            add("Meisterschaft", "Liga automatisch (aus dem Feld)", not diff,
                f"bisher: fest {cur.get('league_slug')}" if diff else "", changed=apply and was)
            return
        if not race:
            add("Meisterschaft", f"{cur.get('league_slug')} ({cur.get('league_mode')})", None,
                "kein Rennen heute – nicht geändert")
            return
        want = {"league_slug": race["league"], "season_id": race.get("season_id"), "league_mode": "manual"}
        diff = {k: v for k, v in want.items() if v and cur.get(k) != v}
        if diff and apply:
            try:
                self._post(url + "/api/config", want)
                diff = {}
            except Exception as e:
                add("Meisterschaft", "Liga / Saison", False, f"nicht gesetzt: {e}")
                return
        add("Meisterschaft", f"{race['league_name']} · {race.get('season') or ''} · fest", not diff,
            ("bisher: " + str(cur.get("league_slug")) + " / " + str(cur.get("league_mode"))) if diff else "",
            changed=apply and bool({k for k, v in want.items() if v and cur.get(k) != v}))

    # -- OBS --------------------------------------------------------------------------
    def _obs_all(self, mode, race, cfg, mc, apply, add):
        try:
            live = bool(self.obs.call("GetStreamStatus").get("outputActive"))
            rec = bool(self.obs.call("GetRecordStatus").get("outputActive"))
        except Exception as e:
            add("OBS", "OBS nicht erreichbar", False, f"{e} – OBS offen, WebSocket an?")
            return
        G = "OBS"
        # profile
        want_prof = (mc.get("profiles") or {}).get(mode)
        if want_prof:
            try:
                pl = self.obs.call("GetProfileList")
                cur, names = pl.get("currentProfileName"), pl.get("profiles") or []
                if want_prof not in names:
                    add(G, f"Profil „{want_prof}“", None,
                        f"gibt es in OBS nicht (nur: {', '.join(names)}) – bleibt „{cur}“")
                elif cur == want_prof:
                    add(G, f"Profil „{want_prof}“", True)
                elif live or rec:
                    add(G, f"Profil „{want_prof}“", False, f"aktiv: „{cur}“ – während OBS sendet / aufnimmt nicht umschaltbar")
                elif apply:
                    self.obs.call("SetCurrentProfile", {"profileName": want_prof})
                    add(G, f"Profil „{want_prof}“", True, f"war „{cur}“", changed=True)
                else:
                    add(G, f"Profil „{want_prof}“", False, f"aktiv: „{cur}“")
            except Exception as e:
                add(G, "Profil", None, f"nicht lesbar: {e}")
        # Moderator scene: MyCam, Gabi
        mod = (cfg.get("scenes") or {}).get("moderator") or "Moderator"
        try:
            items = self.obs.scene_items(mod)
        except Exception as e:
            add(G, f"Szene {mod}", False, f"nicht gefunden: {e}")
            items = {}
        srcs = cfg.get("sources") or {}
        wanted = [(mc.get("cam_source"), mode == "mensch", True)]
        for key in ("avatar_talk", "avatar_idle"):
            if srcs.get(key):
                wanted.append((srcs[key], False, mode == "ki"))
        for name, vis, needed in wanted:
            if not name:
                continue
            real = show_runner.match_name(name, items) if items else None
            if not real:
                if items:
                    add(G, f"{name} in {mod}", False if needed else None, "Quelle fehlt")
                continue
            on = items[real][1]
            label = f"{real} {'eingeblendet' if vis else 'ausgeblendet'}"
            if on == vis:
                add(G, label, True)
            elif apply:
                try:
                    self.obs.set_visible(mod, real, vis)
                    add(G, label, True, "umgeschaltet", changed=True)
                except Exception as e:
                    add(G, label, False, str(e))
            else:
                add(G, label, False, "ist " + ("an" if on else "aus"))
        talk = show_runner.match_name(srcs.get("avatar_talk") or "", items) if items and srcs.get("avatar_talk") else None
        if talk:
            self._setting(G, talk, "Schleife aus", "looping", False, apply, add)
        # voice
        voice = mc.get("voice_source")
        if voice:
            self._voice(G, voice, apply, add)
        # mic / Discord: on for a human stream; a KI stream only SHOWS them (an
        # open mic there would put the room on air - never switched on by itself)
        for name in mc.get("mute_sources") or []:
            self._mute(G, name, False, apply and mode == "mensch", add, needed=mode == "mensch")
        # track files into the sources
        track = (race or {}).get("track") or ""
        if not track:
            ok, t = (self.iracing() if self.iracing else (False, ""))
            track = t if ok else ""
        if track:
            self._media(G, srcs.get("track_video"), _dir(cfg.get("track_video_dir"), "show_notes/videos"),
                        track, "Streckenvideo", apply, add, kind="video")
            self._media(G, srcs.get("track_layout"), _dir(mc.get("track_map_dir"), "track_maps"),
                        track, "Streckenführung", apply, add, kind="image")
            self._media(G, srcs.get("track_location"), _dir(cfg.get("track_zoom_dir"), "zoom_videos"),
                        track, "Zoom-in", apply, add, kind="zoom")

    def _input_names(self) -> list:
        try:
            return [i.get("inputName") for i in self.obs.call("GetInputList").get("inputs") or []]
        except Exception:
            return []

    def _mute(self, G, name, muted, apply, add, needed=True):
        """Audio input `name` muted (True) / on (False) in the OBS mixer."""
        names = self._input_names()
        real = show_runner.match_name(name, {n: None for n in names}) if names else name
        label = f"{real or name}: " + ("stumm" if muted else "nicht stumm")
        if not real:
            add(G, label, None, "Quelle gibt es in OBS nicht")
            return
        try:
            cur = bool(self.obs.call("GetInputMute", {"inputName": real}).get("inputMuted"))
        except Exception as e:
            add(G, label, None, f"nicht lesbar: {e}")
            return
        if cur == muted:
            add(G, label, True)
        elif apply:
            try:
                self.obs.call("SetInputMute", {"inputName": real, "inputMuted": muted})
                add(G, label, True, "umgeschaltet", changed=True)
            except Exception as e:
                add(G, label, False, str(e))
        else:
            add(G, label, False if needed else None, "ist " + ("stumm" if cur else "an"))

    # -- third mode: highlight video ------------------------------------------------------
    def _highlights(self, race, suggested, apply) -> dict:
        cfg = self.show_cfg()
        mc = mode_cfg(cfg)
        items: list = []

        def add(group, name, ok, detail="", changed=False):
            items.append({"group": group, "name": name, "ok": ok, "detail": detail, "changed": changed})

        add("Highlight-Video", "Kein Stream: Video aus Replay + Race-Log, du vertonst es danach selbst", None,
            "Nach dem Umstellen: /highlights öffnen, Rennen wählen, „Stimme“ und „Gabi“ aus lassen. "
            "Am Ende liegen neben dem Video <Name>.srt (Untertitel-Spur zum Einsprechen) "
            "und <Name>_sprechzettel.txt.")
        self._settings("highlights", race, cfg, apply, add)
        G = "OBS"
        try:
            live = bool(self.obs.call("GetStreamStatus").get("outputActive"))
            rec = bool(self.obs.call("GetRecordStatus").get("outputActive"))
        except Exception as e:
            add(G, "OBS nicht erreichbar", False, f"{e} – OBS offen, WebSocket an?")
            live = rec = None
        if live is not None:
            add(G, "OBS sendet nicht", not live, "OBS streamt gerade – erst den Stream beenden" if live else "")
            add(G, "OBS nimmt noch nicht auf", not rec,
                "eine Aufnahme läuft – beenden, das Highlight-Video startet seine eigene" if rec else "")
            import highlight_runner
            why = highlight_runner.pause_blocked(self.obs)
            add(G, "Aufnahme kann pausieren (Spulen nicht im Video)", not why, why)
            mod = (cfg.get("scenes") or {}).get("moderator") or "Moderator"
            try:
                sitems = self.obs.scene_items(mod)
            except Exception as e:
                add(G, f"Szene {mod}", False, f"nicht gefunden: {e}")
                sitems = {}
            srcs = cfg.get("sources") or {}
            for name in (mc.get("cam_source"), srcs.get("avatar_talk"), srcs.get("avatar_idle")):
                real = show_runner.match_name(name, sitems) if (name and sitems) else None
                if not real:
                    continue
                label = f"{real} ausgeblendet"
                if not sitems[real][1]:
                    add(G, label, True)
                elif apply:
                    try:
                        self.obs.set_visible(mod, real, False)
                        add(G, label, True, "umgeschaltet", changed=True)
                    except Exception as e:
                        add(G, label, False, str(e))
                else:
                    add(G, label, False, "ist an – wäre bei den Ergebnistafeln im Video")
            add("Ton", "Im Video nur der iRacing-Ton", None,
                "Mikro, Discord und die KI-Stimme werden stumm geschaltet (mit „Stimme“ auf der "
                "Highlights-Seite schaltet der Lauf die KI-Stimme für das Video selbst ein). Nach dem Video "
                "„Mensch-Stream“ oder „KI-Stream“ wählen und umstellen – das schaltet sie wieder an.")
            for name in [mc.get("voice_source")] + list(mc.get("mute_sources") or []):
                if name:
                    self._mute("Ton", name, True, apply, add)
        G = "Läuft"
        off = [f"{p} {n}" for p, n in (mc.get("highlight_overlays") or {}).items() if not self._port_open(int(p))]
        add(G, "Overlays für Startaufstellung / Ergebnis / Tabelle", not off,
            ("aus: " + ", ".join(off)) if off else "laufen")
        if self.iracing:
            ok, t = self.iracing()
            add(G, f"iRacing: {t}" if ok else "iRacing", True if ok else False,
                "Replay des Rennens offen?" if ok else "nicht verbunden – das Replay des Rennens in iRacing öffnen")
        res = {"mode": "highlights", "suggested": suggested, "race": race, "applied": apply,
               "macro_at": "", "at": self.clock(), "items": items,
               "bad": sum(1 for i in items if i["ok"] is False)}
        self.last_run = res
        return res

    def _setting(self, G, source, label, key, value, apply, add):
        try:
            cur = self.obs.input_settings(source)["settings"].get(key)
        except Exception as e:
            add(G, f"{source}: {label}", None, f"nicht lesbar: {e}")
            return
        if cur == value or (cur is None and value is False):
            add(G, f"{source}: {label}", True)
        elif apply:
            self.obs.set_input_settings(source, {key: value})
            add(G, f"{source}: {label}", True, "umgestellt", changed=True)
        else:
            add(G, f"{source}: {label}", False, f"{key} = {cur}")

    def _voice(self, G, voice, apply, add):
        try:
            info = self.obs.input_settings(voice)
        except Exception:
            add(G, f"{voice}", False, "Quelle fehlt – die Stimme ist nicht im Stream")
            return
        self._setting(G, voice, "Ton über OBS", "reroute_audio", True, apply, add)
        try:
            muted = bool(self.obs.call("GetInputMute", {"inputName": voice}).get("inputMuted"))
            if not muted:
                add(G, f"{voice}: nicht stumm", True)
            elif apply:
                self.obs.call("SetInputMute", {"inputName": voice, "inputMuted": False})
                add(G, f"{voice}: nicht stumm", True, "Stummschaltung aufgehoben", changed=True)
            else:
                add(G, f"{voice}: nicht stumm", False, "im Mixer stumm")
            mon = self.obs.call("GetInputAudioMonitorType", {"inputName": voice}).get("monitorType")
            if mon == MONITOR_AND_OUTPUT:
                add(G, f"{voice}: Monitor and Output", True)
            elif apply:
                self.obs.call("SetInputAudioMonitorType", {"inputName": voice, "monitorType": MONITOR_AND_OUTPUT})
                add(G, f"{voice}: Monitor and Output", True, "umgestellt", changed=True)
            else:
                add(G, f"{voice}: Monitor and Output", False, str(mon))
        except Exception as e:
            add(G, f"{voice}: Ton", None, f"nicht lesbar: {e}")

    def _media(self, G, source, folder, track, label, apply, add, kind):
        if not source:
            return
        try:
            info = self.obs.input_settings(source)
        except Exception:
            add(G, f"{label}: Quelle „{source}“", None if kind == "zoom" else False,
                "nicht in OBS" + (" – Zoom-in wird übersprungen" if kind == "zoom" else ""))
            return
        if kind == "zoom" and info["kind"] != "ffmpeg_source":
            add(G, f"{label}: „{source}“", None, "keine Medienquelle – zeigt die Karte")
            return
        key = "file" if kind == "image" else "local_file"
        cur = info["settings"].get(key) or ""
        if kind == "zoom":
            path, has_any, where = show_runner.find_zoom_video(folder, track), True, str(folder)
        else:
            # also where the source's file lies now (the shared Drive G:\...\
            # Stream Sharing: "Tracks & Logos" pictures, "Strecken Videos\<track>")
            folders = [folder]
            if cur:
                c = Path(cur)
                folders.append(c.parent if kind == "image" else c.parent.parent)
            exts = IMAGE_EXT if kind == "image" else show_runner.VIDEO_EXT
            has_any, path = find_track_file(folders, track, exts)
            where = " oder ".join(str(f) for f in dict.fromkeys(folders))
        if not has_any:
            add(G, f"{label}", False, f"keine Dateien in {where} – {source} zeigt: {Path(cur).name or 'nichts'}")
            return
        if path is None:
            add(G, f"{label}", False,
                f"keine Datei für „{track}“ in {where} (ein Wort der Strecke muss im Datei- oder Ordnernamen "
                f"stehen) – {source} zeigt noch {Path(cur).name or 'nichts'}")
            return
        if _same_file(cur, path):
            add(G, f"{label}: {path.name}", True)
        elif apply:
            settings = {key: str(path)}
            if kind != "image":
                settings.update(show_runner.MEDIA_ONCE)
            self.obs.set_input_settings(source, settings)
            add(G, f"{label}: {path.name}", True, f"war {Path(cur).name or 'leer'}", changed=True)
        else:
            add(G, f"{label}: {path.name}", False, f"{source} zeigt {Path(cur).name or 'nichts'}")

    # -- files without OBS -------------------------------------------------------------
    def _files(self, track, cfg, mode, add):
        if not track:
            return
        notes = show_runner.find_notes(_dir(cfg.get("notes_dir"), "show_notes"), track)
        add("Dateien", "Streckennotizen", True if notes else (False if mode == "ki" else None),
            Path(notes).name if notes else "keine Datei in show_notes/ – Gabi und der Prompter kennen die Strecke nicht")

    # -- what runs ------------------------------------------------------------------------
    def _running(self, mode, race, mc, add):
        G = "Läuft"
        off = [f"{p} {n}" for p, n in (mc.get("overlays") or {}).items() if not self._port_open(int(p))]
        add(G, "Overlays", not off, ("aus: " + ", ".join(off)) if off else "alle laufen")
        if self.iracing:
            ok, t = self.iracing()
            if not ok:
                add(G, "iRacing", None if mode == "mensch" else False,
                    "nicht verbunden – vor dem Skript als Zuschauer in die Session")
            else:
                same = not race or bool(show_runner._words(show_runner.with_aliases(t))
                                        & show_runner._words(show_runner.with_aliases(race["track"])))
                add(G, f"iRacing: {t}", True if same else False,
                    "" if same else f"heute ist {race['track']} – falsche Session?")
        if mode == "ki" and self.show_info:
            si = self.show_info() or {}
            if not si.get("script"):
                add(G, "Skript", False, "noch keins – auf /show schreiben lassen (iRacing in der Session)")
            else:
                add(G, "Skript", True if si.get("edited") else None,
                    "gespeichert" if si.get("edited") else "automatisch – lesen und 💾 speichern")
            for seg, st in (si.get("avatar") or {}).items():
                s = (st or {}).get("state")
                add(G, f"Gabi-Video {seg}", True if s == "ready" else None,
                    {"ready": "fertig", "none": "noch nicht bestellt", "rendering": "wird gemacht",
                     "error": "Fehler: " + str((st or {}).get("error") or "")}.get(s, str(s)))


PAGE_HTML = r"""<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Stream vorbereiten</title>
<style>
  :root { --bg:#14161b; --panel:#1d2027; --line:#2c3039; --text:#e8e8ec; --dim:#9aa0ab;
          --ok:#34d399; --bad:#f87171; --note:#fbbf24; --acc:#22d3ee; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font:15px/1.45 'Segoe UI', Arial, sans-serif; }
  main { max-width: 960px; margin: 0 auto; padding: 16px; }
  h1 { font-size: 21px; margin: 4px 0 12px; } h1 span { color: var(--acc); }
  .race { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 12px 14px; }
  .macro { margin-top: 8px; padding: 6px 10px; border-radius: 6px; background: rgba(255,170,0,.15); border: 1px solid rgba(255,170,0,.5); }
  .race b { font-size: 17px; }
  .modes { display: flex; gap: 10px; flex-wrap: wrap; margin: 14px 0; }
  button { background: var(--panel); color: var(--text); border: 1px solid var(--line); border-radius: 8px;
           padding: 12px 18px; font-size: 16px; cursor: pointer; }
  button.sel { border-color: var(--acc); box-shadow: 0 0 0 1px var(--acc) inset; }
  button.go { border-color: var(--ok); }
  button:disabled { opacity: .5; cursor: wait; }
  .sug { color: var(--acc); font-size: 13px; display: block; }
  h2 { font-size: 15px; color: var(--dim); margin: 18px 0 6px; text-transform: uppercase; letter-spacing: .05em; }
  .it { display: grid; grid-template-columns: 28px 1fr; gap: 6px; padding: 7px 10px; border-bottom: 1px solid var(--line); }
  .it .d { color: var(--dim); font-size: 13px; overflow-wrap: anywhere; }
  .ok { color: var(--ok); } .bad { color: var(--bad); } .note { color: var(--note); }
  .chg { color: var(--acc); font-size: 12px; margin-left: 6px; }
  .sum { margin-top: 12px; font-weight: 600; }
</style></head><body><main>
<h1>Stream <span>vorbereiten</span></h1>
<div class="race" id="race">CLS wird gelesen …</div>
<div class="modes">
  <button id="m-ki" onclick="pick('ki')">🤖 KI-Stream<span class="sug" id="s-ki"></span></button>
  <button id="m-mensch" onclick="pick('mensch')">🎙 Mensch-Stream<span class="sug" id="s-mensch"></span></button>
  <button id="m-highlights" onclick="pick('highlights')">🎬 Highlight-Video<span class="sug" id="s-highlights">ohne Stream</span></button>
  <button class="go" id="apply" onclick="apply()">✔ Alles umstellen</button>
  <button onclick="load()">↻ Nur prüfen</button>
</div>
<div class="d" style="color:var(--dim)">„Nur prüfen“ ändert nichts. „Alles umstellen“ setzt, was rot ist, und prüft danach noch einmal.</div>
<div id="sum" class="sum"></div>
<div id="list"></div>
</main><script>
let mode = null;
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function show(d) {
  mode = d.mode;
  for (const m of ["ki", "mensch", "highlights"]) {
    document.getElementById("m-" + m).classList.toggle("sel", m === d.mode);
    if (m !== "highlights") document.getElementById("s-" + m).textContent = d.suggested === m ? "laut CLS" : "";
  }
  const r = d.race;
  document.getElementById("race").innerHTML = r
    ? `<b>${esc(r.league_name)} · Lauf ${esc(r.round)} · ${esc(r.track)}</b><br>`
      + `<span class="d">${esc(r.name)} · Stream ${esc(r.start_at || "?")} Uhr · Streamer laut CLS: ${esc(r.streamer || "–")}</span>`
    : `<b>Heute kein Rennen in CLS</b>`;
  if (d.mode === "highlights") document.getElementById("race").innerHTML +=
    `<div class="macro">🎬 Highlight-Video: danach <a href="/highlights" style="color:inherit"><b>/highlights</b></a> öffnen</div>`;
  if (d.macro_at) document.getElementById("race").innerHTML +=
    `<div class="macro">🎬 OBS-Makro: Stream spätestens um <b>${esc(d.macro_at)} Uhr</b> starten</div>`;
  const groups = {};
  for (const i of d.items) (groups[i.group] = groups[i.group] || []).push(i);
  let h = "";
  for (const [g, list] of Object.entries(groups)) {
    if (g === "Rennen" && list.length === 1 && list[0].ok) continue;
    h += `<h2>${esc(g)}</h2>`;
    for (const i of list) {
      const ic = i.ok === true ? '<span class="ok">✔</span>' : i.ok === false ? '<span class="bad">✘</span>' : '<span class="note">●</span>';
      h += `<div class="it">${ic}<div>${esc(i.name)}${i.changed ? '<span class="chg">umgestellt</span>' : ""}`
         + (i.detail ? `<div class="d">${esc(i.detail)}</div>` : "") + `</div></div>`;
    }
  }
  document.getElementById("list").innerHTML = h;
  document.getElementById("sum").innerHTML = d.bad
    ? `<span class="bad">${d.bad} Punkt(e) offen</span>` : `<span class="ok">Alles bereit für ${d.mode === "ki" ? "den KI-Stream" : d.mode === "mensch" ? "den Mensch-Stream" : "das Highlight-Video"}</span>`;
}
async function load(m) {
  const q = m || mode ? "?mode=" + (m || mode) : "";
  show(await (await fetch("/stream/status" + q)).json());
}
function pick(m) { load(m); }
async function apply() {
  const b = document.getElementById("apply"); b.disabled = true;
  try {
    show(await (await fetch("/stream/apply", {method: "POST", headers: {"Content-Type": "application/json"},
                                               body: JSON.stringify({mode})})).json());
  } finally { b.disabled = false; }
}
load();
</script></body></html>"""
