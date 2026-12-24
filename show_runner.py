"""
Show runner ("Sendeablauf") — the pre-race part of the AI broadcast
(Thomas, 2026-10-15). Stream starts 19:30 on the Intro scene (song + slide
show, by hand), then practice by hand; at `start_at` (19:40) the AI takes
over:

  1. OBS → Moderator scene (the VTube Studio avatar sits there)
  2. moderation, segment by segment, each spoken by the voice
     (race_voice.py via the commentator's show lines) while OBS shows what
     it is about:
        intro      — welcome, league, round, track, format
        last_race  — results of the last round   (source "Letztes Rennen" on)
        standings  — championship table           (source "Tabelle" on)
        track      — background info on the track while the track video
                     (OBS media source) plays
        outro      — hand-over to qualifying
  3. OBS → iRacing scene, REGIE on — it follows qualifying and then the race
     on its own (race_director.py / quali_director.py).

The script is written by Claude from the facts (CLS round info + standings
from the championship server on 5010, iRacing track + weather, a prepared
notes file per track in `show_notes/` if there is one) — or from templates
without an API key. It is written ahead (`prepare()`), so it can be read on
the /show page before it is spoken.

Start: automatically at `start_at` when OBS is STREAMING (so a dashboard left
running on another evening does nothing), or by hand / Stream Deck
(/streamdeck/show_start). /show/next ends the current segment, /show/stop
aborts. Config: show_config.json (gitignored, updater-protected).

Pure logic with injected OBS / speaker / clock; tested by test_show_runner.py.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import threading
import time
import unicodedata
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "show_config.json"
SCRIPT_FILE = HERE / "show_script.json"   # the last script (incl. hand edits), survives a restart
# two-race rounds (Combined Cup, SFL, PCCD): race 1's result + story, kept for
# the Abspann after race 2 (survives a dashboard restart between the races)
ROUND_MEMO_FILE = HERE / "show_round_memo.json"
ROUND_MEMO_MAX_S = 12 * 3600
EDIT_KEEP_S = 12 * 3600                   # an edited script is never rewritten automatically within this
EARLY_GOODBYE_S = 1800                    # Abspann: the goodbye written at the flag is kept this long
# Gabi's clips and the track video are played ONCE: with "Loop" on (copied
# from the idle source) OBS never reports "ended", the clip ran ~1.5 times
# until the duration + 3 s safety net cut it (2026-10-20/21). Set before every play.
MEDIA_ONCE = {"looping": False, "restart_on_activate": False}
DEFAULT_CONFIG = {
    "obs": {"host": "127.0.0.1", "port": 4455, "password": ""},
    "scenes": {"moderator": "Moderator", "iracing": "iRacing"},
    "sources": {                      # in the Moderator scene
        "last_race": "Letztes Rennen",
        "standings": "Tabelle",
        "track_video": "Streckenvideo",
        # where the track is (5007 /location, loader location.html): shown while
        # the track is talked about, before the video (optional)
        "track_location": "Streckenort",
        # track layout picture (optional): up once the zoom-in / map is gone,
        # while the track is still talked about, off before the line that
        # leads into the video (Thomas 2026-11-19)
        "track_layout": "Streckenführung",
        # Gabi speaking (avatar_sync.py): a media source ABOVE the idle loop
        # (source with avatar/gabi_idle_loop.mp4, looping, always on)
        "avatar_talk": "Gabi",
        # ...and the idle loop under it: switched ON at every start, so Gabi
        # stays in the studio (silent) after her greeting while the voice reads
        # the tables (Andreas, 2026-10-21: "she vanished after the greeting")
        "avatar_idle": "Gabi Ruhe",
        # Abspann: final classification + championship after the race
        "results": "Ergebnis",
        "standings_after": "Meisterschaft",
        # Pro/Am seasons: one source per class (5010 /lastrace/pro, /lastrace/am,
        # /table/pro, /table/am). Missing in OBS -> the plain source above,
        # pinned to the class.
        "last_race_pro": "Letztes Rennen PRO",
        "last_race_am": "Letztes Rennen AM",
        "standings_pro": "Tabelle PRO",
        "standings_am": "Tabelle AM",
    },
    "segments": ["intro", "last_race", "standings", "schedule", "track", "outro"],
    # season schedule picture per league (CLS slug -> OBS source in the
    # Moderator scene); a league without one skips the schedule segment
    "schedule_sources": {"cas-gt3-wct": "WCT"},
    # ABSPANN after the race (post show, same machinery): segments, start
    # automatically post_delay_s after the chequered flag while REGIE runs
    "post_segments": ["race_summary", "results", "standings_after", "next_round", "goodbye"],
    "post_auto": True,
    # rounds with several races: after every race but the last a short
    # ZWISCHENSTAND (result + provisional table + "race 2 next"), then back
    # to iRacing with REGIE; the Abspann after the last race looks back on all
    "interim_segments": ["results", "standings_after", "interim_next"],
    # races per round by CLS slug; missing = as many as the last round had in CLS
    "races_per_round": {},
    "post_delay_s": 120,
    "post_end_scene": "",             # "" = stay on the Moderator scene at the end
    "auto_start": True,
    "start_at": "19:40",              # local time
    "start_window_min": 20,           # auto start only within this many minutes after start_at
    "only_while_streaming": True,     # auto start only while OBS streams
    "director_after": True,           # REGIE on after the hand-over
    "video_after_speech": True,       # track: speak first, then play the video (False = talk over it)
    # one video per track: files in this folder (name contains a word of the
    # track, e.g. motegi.mp4, portimao-algarve.mp4). With videos in it, the
    # one for today's track is put into the "Streckenvideo" source — and NO
    # video plays when there is none (2026-10-16: the Algarve video ran over
    # Motegi). Empty / missing folder: the source plays whatever it holds.
    "track_video_dir": "show_notes/videos",
    # zoom-in per track (make_track_zoom.py -> zoom_videos/<track>.mp4), same
    # name matching as above. Put into "Streckenort" when that is a MEDIA
    # source and played once (Thomas 2026-11-19: both sources showed Andreas'
    # video); a browser source there keeps the 5007 /location map.
    "track_zoom_dir": "zoom_videos",
    # AVATAR: Gabi says these segments as a lip-synced video (sync.so key in
    # commentary_config.json); the rest is voice only. Videos are made ahead —
    # the script is written prepare_min before start_at. Not ready in time /
    # failed -> that segment is spoken by the voice.
    "avatar": {"enabled": True, "segments": ["intro", "outro", "goodbye"], "prepare_min": 20,
               "max_words": 45,               # longer = voice only (≈ 19 s of paid video at most)
               "max_per_day": 3},             # paid videos per day at most (0 = no limit)
    "model": "claude-sonnet-5-5",
    "host_name": "",                  # name the AI host introduces itself with ("" = none)
    "notes_dir": "show_notes",
    "champ_url": "http://127.0.0.1:5010/api/roundinfo",
    # page keys of the result pages (grid server); the last-race segment
    # turns RACE 1 -> RACE 2 -> COMBINED while it is spoken
    "nav_url": "http://127.0.0.1:5001/nav",
    # Streckenort is hidden this long after it came up (= the page's flight + hold)
    "location_s": 13,
}
SEGMENT_SOURCES = {"last_race": "last_race", "standings": "standings",
                   "last_race_pro": "last_race_pro", "last_race_am": "last_race_am",
                   "standings_pro": "standings_pro", "standings_am": "standings_am",
                   "schedule": "schedule", "results": "results", "standings_after": "standings_after",
                   # Abspann: no segment without a picture — Gabi is on camera only when SHE speaks
                   "race_summary": "results", "next_round": "schedule",
                   # Abspann in Pro/Am seasons: one page per source, pinned to the class
                   "results_pro": "results", "results_am": "results",
                   "standings_after_pro": "standings_after", "standings_after_am": "standings_after"}
CLASS_SOURCE_FALLBACK = {"last_race_pro": "last_race", "last_race_am": "last_race",
                         "standings_pro": "standings", "standings_am": "standings"}
# Pro/Am seasons (WCT GT3): results and table are talked about per class, and
# the championship pages (5010) are pinned to that class while it is spoken.
SEGMENT_CLASS = {"last_race_pro": "pro", "last_race_am": "am",
                 "standings_pro": "pro", "standings_am": "am",
                 "results_pro": "pro", "results_am": "am",
                 "standings_after_pro": "pro", "standings_after_am": "am"}
# title card on the Tabellen scene (table_scene.py) per source key
TABLE_TITLES = {"last_race": "RESULTATE", "last_race_pro": "RESULTATE", "last_race_am": "RESULTATE",
                "standings": "MEISTERSCHAFT", "standings_pro": "MEISTERSCHAFT",
                "standings_am": "MEISTERSCHAFT", "results": "ERGEBNIS",
                "standings_after": "MEISTERSCHAFT", "schedule": "SAISONPLAN"}
PROAM_SPLIT = {"last_race": ["last_race_pro", "last_race_am"],
               "standings": ["standings_pro", "standings_am"]}
# the Abspann's split (5002 /solid and 5010 /overlay/solid follow the pin)
POST_PROAM_SPLIT = {"results": ["results_pro", "results_am"],
                    "standings_after": ["standings_after_pro", "standings_after_am"]}
# the Abspann pages that follow the class pin: only the _solid pages do — the
# plain results.html / champ.html show the mixed field (2026-10-21: PRO / AM
# segments showed the overall table). (loader, page when the source is a URL)
SOLID_PAGES = {"results": ("results_solid.html", "http://localhost:5002/solid"),
               "standings_after": ("champ_solid.html", "http://localhost:5010/overlay/solid")}


def solid_fix(key: str, kind: str, settings: dict, here: Path = HERE) -> dict | None:
    """Settings that point an Abspann browser source at its class-following
    page, or None when it already does / it is no browser source."""
    if key not in SOLID_PAGES or kind != "browser_source":
        return None
    loader, url = SOLID_PAGES[key]
    if settings.get("is_local_file"):
        lf = settings.get("local_file") or ""
        if "solid" in os.path.basename(lf).casefold():
            return None
        d = os.path.dirname(lf)
        new = os.path.join(d, loader) if d and os.path.exists(os.path.join(d, loader)) \
            else str(here / "obs_loaders" / loader)
        return {"local_file": new}
    if "solid" in (settings.get("url") or "").casefold():
        return None
    return {"url": url}


WORDS_PER_S = 2.4                     # edge-tts at +10 %: ~2.4 German words / second
DEADLINE_PAD_S = 15.0                 # a segment moves on this long after its speech should have ended


# MASTER SWITCH (Thomas 2026-10-27, after the moderation took over a PCC
# stream at 19:40): show_config.json {"ki_show": false} switches the whole AI
# show off - no moderation (automatic or by button), no Abspann, no script /
# Gabi videos written ahead, so the show never switches REGIE on either.
# Read from the file every few seconds: takes effect WITHOUT a restart.
_ENABLED_CACHE = {"mtime": None, "t": 0.0, "on": True}


def show_enabled() -> bool:
    now = time.monotonic()
    c = _ENABLED_CACHE
    if now - c["t"] < 2.0:
        return c["on"]
    c["t"] = now
    try:
        m = CONFIG_FILE.stat().st_mtime
    except OSError:
        c["mtime"], c["on"] = None, True        # no file = defaults = on
        return True
    if m != c["mtime"]:
        c["mtime"] = m
        try:
            c["on"] = json.loads(CONFIG_FILE.read_text(encoding="utf-8")).get("ki_show", True) is not False
        except (OSError, ValueError):
            pass                                # half-written file: keep the last answer
    return c["on"]


OFF_MSG = "KI-Show ist AUS (show_config.json \"ki_show\": false)"


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        user = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    except (OSError, ValueError):
        pass
    return cfg


# -- facts ---------------------------------------------------------------------
def _ms(ms) -> str | None:
    if not ms:
        return None
    s = ms / 1000.0
    m, s = divmod(s, 60)
    return f"{int(m)}:{s:06.3f}".replace(".", ",")


def fetch_roundinfo(url: str, timeout: float = 5.0, tries: int = 6, wait_s: float = 1.5) -> dict | None:
    """CLS round info via the championship overlay. While it is switching to
    the series it just detected on the grid (or still loading), wait a few
    seconds rather than writing the script from no / the old league's data."""
    for i in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                d = json.loads(r.read().decode("utf-8"))
        except Exception:
            return None
        if d.get("ok"):
            return d
        if i + 1 < tries:
            time.sleep(wait_s)
    return None


def _norm(name: str) -> str:
    return " ".join(str(name).split()).casefold()


def match_name(want: str, have) -> str | None:
    """The OBS source in `have` that is `want`, ignoring case and spacing."""
    if want in have:
        return want
    w = _norm(want)
    return next((h for h in have if h and _norm(h) == w), None)


def pin_class(cfg: dict, cls: str | None, timeout: float = 2.0) -> None:
    """Pin the championship pages (/lastrace, /table on 5010) to a Pro/Am
    class while the moderation talks about it; None releases them."""
    import urllib.parse
    base = (cfg.get("champ_url") or DEFAULT_CONFIG["champ_url"]).split("/api/")[0]
    q = urllib.parse.urlencode({"cls": cls or ""})
    with urllib.request.urlopen(f"{base}/api/prerace_pin?{q}", timeout=timeout) as r:
        r.read()


def page_nav(cfg: dict, cmd: str, timeout: float = 2.0) -> None:
    """Page the result / table pages like the Stream Deck "Seite" keys do
    (grid server 5001 /nav/<cmd>: next | prev | first)."""
    url = (cfg.get("nav_url") or DEFAULT_CONFIG["nav_url"]).rstrip("/")
    req = urllib.request.Request(f"{url}/{cmd}", data=b"", method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read()


_GENERIC = {"circuit", "international", "internacional", "speedway", "raceway", "motor", "motorsport",
            "park", "autodromo", "autódromo", "course", "road", "grand", "prix", "track", "full", "resort",
            "world", "shell", "power", "national", "gp", "autodrome", "nazionale", "nacional"}


# iRacing's name for a track that does not contain the name everybody uses
# (and our notes / video files carry): "Autódromo José Carlos Pace" = Interlagos
# (2026-12-16: notes and track video not found for Combined Cup R9).
TRACK_ALIASES = {"carlos pace": "interlagos", "jose carlos": "interlagos"}


def with_aliases(track: str) -> str:
    """The track name plus the everyday name of the circuit, when it differs."""
    plain = unicodedata.normalize("NFKD", (track or "").lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    extra = {v for k, v in TRACK_ALIASES.items() if k in plain}
    return " ".join([track or ""] + sorted(extra)) if extra else (track or "")


def _words(name: str) -> set:
    """Distinctive words of a track name ("Mobility Resort Motegi" -> motegi,
    mobility) — not the ones half the calendar shares (circuit, speedway …)."""
    return {w for w in re.findall(r"[a-zäöüßó]+", (name or "").lower()) if len(w) >= 4 and w not in _GENERIC}


def replay_round(roundinfo: dict | None, track_name: str, notes_dir: Path | None = None) -> int | None:
    """A replay of an EARLIER round is running: the iRacing track is not the
    next round's but matches a completed one -> that round's number (the show
    then uses the season as it stood before it). Tracks per round from CLS,
    else from show_notes/schedule-<league>.md by date. None = live / unknown."""
    info = (roundinfo or {}).get("info") or {}
    want = _words(track_name)
    if not want:
        return None
    nxt = info.get("nextRound") or {}
    if _words(nxt.get("track") or "") & want:
        return None                                   # today's track: live
    sched = schedule_tracks(notes_dir or HERE / "show_notes", (info.get("league") or {}).get("slug"))
    hits = []
    for r in info.get("rounds") or []:
        if r.get("status") != "COMPLETED":
            continue
        track = r.get("track") or sched.get(_date(r.get("startsAt")) or "", "")
        if _words(track) & want:
            hits.append(r.get("number"))
    return max(hits) if hits else None


VIDEO_EXT = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".flv")


def source_track_file(obs, source: str, track: str) -> str | None:
    """File name of the media source when its file or folder name carries a
    word of the track (the page "Stream vorbereiten" puts the Drive video
    there), else None."""
    try:
        raw = obs.input_settings(source)["settings"].get("local_file") or ""
        cur = Path(raw.replace("\\", "/"))
        want = _words(with_aliases(track))
        got = set(re.findall(r"[a-zäöüßó]+", (cur.stem + " " + cur.parent.name).lower()))
        return cur.name if cur.name and want & got else None
    except Exception:
        return None


def find_track_video(video_dir: Path, track: str, track_cfg: str = "") -> tuple[bool, Path | None]:
    """(folder has videos?, the one for this track or None) — longest shared
    distinctive word of the file name and the track name wins."""
    track = with_aliases(track)
    if not video_dir.is_dir():
        return False, None
    vids = [p for p in video_dir.iterdir() if p.suffix.lower() in VIDEO_EXT]
    if not vids:
        return False, None
    want = _words(track + " " + track_cfg)
    best, score = None, 0
    for p in vids:
        sc = sum(len(w) for w in want & set(re.findall(r"[a-zäöüßó]+", p.stem.lower())))
        if sc > score:
            best, score = p, sc
    return True, best


def _plain_words(s: str) -> set:
    """Lower-case words without accents ("Nürburgring" -> nurburgring)."""
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return set(re.findall(r"[^\W_]+", s))


ZOOM_ALIASES = {"panorama": "bathurst", "redbull": "spielberg", "villeneuve": "montreal",
                "rodriguez": "hermanosrodriguez", "mosport": "mosport", "canadian": "mosport",
                "americas": "cota", "petersburg": "stpete", "marys": "phillipisland"}


def find_zoom_video(video_dir: Path, track: str, track_cfg: str = "") -> Path | None:
    """The zoom-in for the track in zoom_videos/ (named after iRacing's track
    folder: spa_2024_grandprix.mp4, nurburgring_nordschleife.mp4). A word of
    the track name must be in the file name (3 letters do: "Spa"); the layout
    words pick between the variants (Grand Prix = gp / grandprix)."""
    track = with_aliases(track)
    if not video_dir.is_dir():
        return None
    name = {w for w in _plain_words(track) if len(w) >= 3 and w not in _GENERIC}
    seq = re.findall(r"[^\W_]+", "".join(c for c in unicodedata.normalize("NFKD", (track or "").lower())
                                         if not unicodedata.combining(c)))
    name |= {a + b for a, b in zip(seq, seq[1:])}        # Road America -> roadamerica, Lime Rock -> limerock
    name |= {v for k, v in ZOOM_ALIASES.items() if k in name}   # files named after the town
    lay = _plain_words(track_cfg)
    if {"grand", "prix"} <= lay:
        lay |= {"gp", "grandprix"}
    best, score = None, 0
    for p in video_dir.iterdir():
        if p.suffix.lower() not in VIDEO_EXT:
            continue
        stem = _plain_words(p.stem)
        hit = name & stem
        if not hit:
            continue
        sc = 10 * sum(len(w) for w in hit) + sum(len(w) for w in lay & stem)
        if sc > score:
            best, score = p, sc
    return best


def find_notes(notes_dir: Path, track: str, track_cfg: str = "") -> str | None:
    """Prepared notes for the track: show_notes/<file>.md|.txt whose name
    shares a word (>= 4 letters) with the track name. Longest match wins."""
    track = with_aliases(track)
    if not notes_dir.is_dir() or not track:
        return None
    words = {w for w in re.findall(r"[a-zäöüß]+", (track + " " + track_cfg).lower()) if len(w) >= 4}
    best, score = None, 0
    for p in notes_dir.iterdir():
        if p.suffix.lower() not in (".md", ".txt") or p.name.lower().startswith(("schedule-", "readme")):
            continue
        name = set(re.findall(r"[a-zäöüß]+", p.stem.lower()))
        sc = sum(len(w) for w in words & name)
        if sc > score:
            best, score = p, sc
    if best is None:
        return None
    try:
        return best.read_text(encoding="utf-8")[:6000]
    except OSError:
        return None


def build_facts(roundinfo: dict | None, track: dict, notes: str | None, video_s: float | None,
                notes_dir: Path | None = None) -> dict:
    """Everything the moderation may say — and nothing else."""
    info = (roundinfo or {}).get("info") or {}
    st = (roundinfo or {}).get("standings") or {}
    league = info.get("league") or st.get("league") or {}
    season = info.get("season") or st.get("season") or {}
    nxt = info.get("nextRound") or {}
    facts = {
        "liga": league.get("name"),
        "liga_slug": league.get("slug"),
        "saison": season.get("name"),
        "runde": nxt.get("number"),
        "runden_gesamt": season.get("totalRounds"),
        "strecke": track.get("name") or nxt.get("track"),
        "layout": track.get("config") or nxt.get("trackConfig"),
        "ort": track.get("place") or None,              # iRacing: city, country
        "wetter": track.get("weather"),
        "streckennotizen": notes,
        "video_sekunden": round(video_s) if video_s else None,
    }
    sched = _schedule(info, schedule_tracks(notes_dir or HERE / "show_notes", league.get("slug")))
    if sched:
        facts["saisonplan"] = sched
    import cls_format
    ablauf = cls_format.format_text(nxt.get("eventFormat"))
    if ablauf:
        facts["ablauf"] = ablauf                         # CLS event format of tonight's round
    from race_commentator import quali_format
    qf = quali_format(league.get("slug"), nxt.get("eventFormat"))
    if qf:
        facts["qualifying_format"] = qf["text"]          # WCT: AM first, then PRO
    lr = info.get("lastRound") or {}
    rows = st.get("standings") or []
    # Pro/Am season (the flag is only on the STANDINGS season, not round-info's):
    # CLS points are CLASS points, so one mixed list would put
    # an AM driver "in the lead" — everything is split by class instead.
    classes = [c for c in ("PRO", "AM")
               if any(r.get("proAmClass") == c for r in rows)
               or any(x.get("proAmClass") == c for race in lr.get("races") or []
                      for x in race.get("results") or [])] \
        if (season.get("proAmEnabled") or (st.get("season") or {}).get("proAmEnabled")) else []
    if classes:
        facts["pro_am"] = classes

    def entry(r, pos=None):
        return {"platz": pos or r.get("position"), "name": r.get("name"), "team": r.get("teamName"),
                "auto": r.get("car"), "start": r.get("startPosition")}

    def fastest(res, by_time=False):
        if by_time:
            timed = [r for r in res if r.get("bestLapMs")]
            fl = min(timed, key=lambda r: r["bestLapMs"]) if timed else None
        else:
            fl = next((r for r in res if r.get("fastestLap")), None)
        return {"name": fl.get("name"), "zeit": _ms(fl.get("bestLapMs"))} if fl else None

    races = []
    for race in lr.get("races") or []:
        res = race.get("results") or []
        item = {"rennen": race.get("raceNumber"), "starter": len(res)}
        if classes:
            item["gesamtsieger"] = entry(res[0]) if res else None
            item["klassen"] = {}
            for c in classes:
                cr = sorted([r for r in res if r.get("proAmClass") == c],
                            key=lambda r: r.get("position") or 999)
                if cr:
                    item["klassen"][c] = {
                        "top3": [dict(entry(r, i + 1), gesamtplatz=r.get("position"))
                                 for i, r in enumerate(cr[:3])],
                        "schnellste_runde": fastest(cr, by_time=True), "starter": len(cr)}
        else:
            item["top5"] = [entry(r) for r in res[:5]]
            item["schnellste_runde"] = fastest(res)
        races.append(item)
    if races:
        dotd = lr.get("driverOfTheDay") or {}
        facts["letzte_runde"] = {"name": lr.get("name"), "strecke": lr.get("track"),
                                 "rennen": races,
                                 "gesamtwertung": bool(lr.get("combined")) and len(races) > 1,
                                 "fahrer_des_tages": dotd.get("winnerName")}
    done = season.get("completedRounds") or 0
    if rows and done:
        def row(r, rank=None):
            return {"rang": rank or r.get("rank"), "name": r.get("name"), "punkte": r.get("points"),
                    "team": r.get("teamName")}

        def table(rs):
            t = {"top5": [row(r, i + 1) for i, r in enumerate(rs[:5])]}
            if len(rs) >= 2 and rs[0].get("points") is not None and rs[1].get("points") is not None:
                t["abstand_p1_p2"] = rs[0]["points"] - rs[1]["points"]
            return t
        tab = {"nach_runden": done}
        if classes:
            tab["klassen"] = {c: table([r for r in rows if r.get("proAmClass") == c]) for c in classes
                              if any(r.get("proAmClass") == c for r in rows)}
        else:
            tab.update(table(rows))
            tab["top5"] = [row(r) for r in rows[:5]]
        facts["tabelle"] = tab
    return facts


_MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
           "Oktober", "November", "Dezember"]


def _date(iso: str | None, spoken: bool = False) -> str | None:
    """CLS UTC time -> local date (the stream PC's own time zone): '20.10.'
    or, to be read out, '20. Oktober'."""
    if not iso:
        return None
    try:
        d = _dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None
    return f"{d.day}. {_MONTHS[d.month - 1]}" if spoken else d.strftime("%d.%m.")


def schedule_tracks(notes_dir: Path, slug: str | None) -> dict:
    """show_notes/schedule-<league slug>.md: lines 'dd.mm.yy Track' -> {'dd.mm.': track}."""
    if not slug:
        return {}
    try:
        text = (notes_dir / f"schedule-{slug.split('/')[0]}.md").read_text(encoding="utf-8")
    except OSError:
        return {}
    out = {}
    for line in text.splitlines():
        m = re.match(r"\s*(\d{1,2})\.(\d{1,2})\.(?:\d{2,4})?\s+(.+?)\s*$", line)
        if m:
            out[f"{int(m.group(1)):02d}.{int(m.group(2)):02d}."] = m.group(3)
    return out


def _schedule(info: dict, tracks: dict | None = None) -> dict | None:
    """The season's rounds from CLS round-info: today's round, what is left,
    the next dates and the final. CLS has no tracks for later rounds — only
    the next one — so nothing else may be said about them."""
    rounds = sorted(info.get("rounds") or [], key=lambda r: r.get("number") or 0)
    if not rounds:
        return None
    nxt = info.get("nextRound") or {}
    open_ = [r for r in rounds if r.get("status") != "COMPLETED"]
    today = next((r for r in open_ if r.get("number") == nxt.get("number")), open_[0] if open_ else None)
    later = [r for r in open_ if today is None or (r.get("number") or 0) > (today.get("number") or 0)]
    tracks = tracks or {}

    def item(r):
        d = _date(r.get("startsAt"))
        it = {"runde": r.get("number"), "name": r.get("name"), "datum": _date(r.get("startsAt"), spoken=True)}
        if tracks.get(d):
            it["strecke"] = tracks[d]
        return it
    out = {"runden_gesamt": len(rounds),
           "gefahren": sum(1 for r in rounds if r.get("status") == "COMPLETED"),
           "heute": dict(item(today), strecke=nxt.get("track") or item(today).get("strecke")) if today else None,
           "danach_noch": len(later),
           "naechste_termine": [item(r) for r in later[:3]],
           "finale": item(rounds[-1]) if later else None}
    return out


def schedule_source(cfg: dict, facts: dict) -> str | None:
    slug = (facts.get("liga_slug") or "").split("/")[0]
    return (cfg.get("schedule_sources") or {}).get(slug) or (cfg.get("sources") or {}).get("schedule")


def available_segments(cfg: dict, facts: dict) -> list[str]:
    out = []
    classes = [c.lower() for c in facts.get("pro_am") or []]
    for s in cfg.get("segments") or DEFAULT_CONFIG["segments"]:
        if s == "last_race" and not facts.get("letzte_runde"):
            continue
        if s == "standings" and not facts.get("tabelle"):
            continue
        if s == "schedule" and not (facts.get("saisonplan") and schedule_source(cfg, facts)):
            continue
        if s in PROAM_SPLIT and classes:
            out += [x for x in PROAM_SPLIT[s] if SEGMENT_CLASS[x] in classes]
            continue
        out.append(s)
    return out


# -- script --------------------------------------------------------------------
SYSTEM_PROMPT = (
    "Du bist {host} eines deutschsprachigen Twitch-Streams für iRacing-Ligarennen der "
    "Community CAS. Du sprichst live vor dem Qualifying, deine Texte werden von einer "
    "Sprachausgabe vorgelesen. Schreibe natürlich, locker, sympathisch, kurze Sätze, keine "
    "Aufzählungen, keine Emojis, keine Sonderzeichen; Rundenzeiten wie 1:39,5 sind ok. "
    "Nutze für Fakten zu Liga, Ergebnissen und Tabelle AUSSCHLIESSLICH die gegebenen Daten. "
    "Zur Strecke: wenn 'streckennotizen' da sind, nutze sie; sonst nur allgemein bekannte, "
    "sichere Aussagen ohne konkrete Zahlen (keine Rekorde, Baujahre, Längen), lieber kürzer. "
    "In Pro/Am-Ligen ('pro_am' in den Daten) gibt es zwei Wertungen, PRO und AM, mit eigenen "
    "Siegern und eigenen Tabellenführern; sprich immer klar von der jeweiligen Klasse und "
    "vermische sie nie. "
    "Antworte NUR mit JSON: {{\"segments\": {{\"<id>\": \"<Text>\", ...}}}} für genau die "
    "verlangten Segment-IDs."
)
SEGMENT_BRIEF = {
    # intro / outro / goodbye are what Gabi says ON CAMERA (paid video per
    # second) — kept short; everything with a picture is the voice's job
    "intro": "Begrüßung: Liga, welche Runde, welche Strecke, dass gleich Qualifying und Rennen "
             "kommen. Kurz: 25-40 Wörter.",
    "last_race": "Rückblick auf die letzte Runde: Sieger und Podium (pro Rennen), wer überrascht "
                 "hat (z. B. weit vorgefahren), schnellste Runde, Fahrer des Tages. 60-90 Wörter. "
                 "Dabei ist die Ergebnisliste im Bild. Bei zwei Rennen der Reihe nach: erst Rennen 1, "
                 "dann Rennen 2, dann die Gesamtwertung der Runde (gesamtwertung) — die Seite blättert mit.",
    "standings": "Meisterschaftsstand: wer führt, Abstand, wer dahinter lauert, bei Pro/Am beide "
                 "Klassen kurz. 50-80 Wörter. Die Tabelle ist im Bild.",
    "track": "Die Strecke vorstellen: wo sie liegt (ort; dabei ist eine Karte im Bild), Charakter, Schlüsselkurven, wo man überholen kann. {words}.",
    "schedule": "Der Saisonplan der Liga ist im Bild (daten.saisonplan): welche Runde heute ist, "
                "wie viele noch folgen, die nächsten Termine mit Datum, das Finale bzw. Special Event. "
                "Strecken späterer Runden nur, wenn sie bei der Runde stehen (strecke). Steht "
                "'qualifying_format' in den Daten, erwähne es zum Schluss kurz. 35-70 Wörter.",
    "outro": "Überleitung: gleich geht es live zum Qualifying, viel Spaß. Kurz: 12-25 Wörter.",
    # Pro/Am seasons: one segment per class, the page shows only that class
    "last_race_pro": "Rückblick auf die letzte Runde, Klasse PRO (daten.letzte_runde, jeweils "
                     "klassen.PRO): Klassensieger und Podium, schnellste Runde der Klasse; Gesamtsieger "
                     "oder Fahrer des Tages nur wenn passend. 45-70 Wörter. Im Bild ist die Ergebnisliste "
                     "der PRO-Klasse.",
    "last_race_am": "Weiter mit der Klasse AM in der letzten Runde (klassen.AM): Klassensieger und "
                    "Podium, schnellste Runde der Klasse. Mit einer kurzen Überleitung beginnen, die "
                    "PRO-Klasse wurde gerade besprochen. 40-60 Wörter. Im Bild ist die AM-Ergebnisliste.",
    "standings_pro": "Meisterschaft, Klasse PRO (daten.tabelle.klassen.PRO): wer führt, Abstand, wer "
                     "dahinter lauert. Die Punkte sind Klassenpunkte. 35-55 Wörter. Im Bild ist die "
                     "PRO-Tabelle.",
    "standings_am": "Meisterschaft, Klasse AM (daten.tabelle.klassen.AM): wer führt, Abstand, wer "
                    "dahinter lauert. Kurze Überleitung von der PRO-Klasse. 35-55 Wörter. Im Bild ist "
                    "die AM-Tabelle.",
}


def _track_words(facts, cfg=None):
    if facts.get("streckenvideo") is False:          # no video for this track
        return "70-110 Wörter. Es läuft kein Streckenvideo, also nicht darauf überleiten"
    if (cfg or {}).get("video_after_speech", True):
        return "70-110 Wörter. Zum Schluss auf das Streckenvideo überleiten, das direkt danach läuft"
    v = facts.get("video_sekunden")
    if v:
        n = int(min(220, max(50, v * WORDS_PER_S * 0.9)))
        return f"{n - 15}-{n} Wörter, gesprochen während das Streckenvideo läuft"
    return "80-120 Wörter, gesprochen während das Streckenvideo läuft"


def claude_script(cfg: dict, api_cfg: dict, facts: dict, segments: list[str], post=None,
                  system: str | None = None, briefs: dict | None = None) -> dict:
    """{segment: text} from Claude. Raises on any failure (caller falls back)."""
    host = cfg.get("host_name") or ""
    host_desc = f"{host}, die KI-Moderation" if host else "die KI-Moderation"
    briefs = briefs or SEGMENT_BRIEF
    brief = {s: briefs[s].format(words=_track_words(facts, cfg)) for s in segments if s in briefs}
    user = json.dumps({"segmente": brief, "daten": facts}, ensure_ascii=False)
    payload = {"model": cfg.get("model") or DEFAULT_CONFIG["model"], "max_tokens": 6000,
               "thinking": {"type": "disabled"},
               "system": (system or SYSTEM_PROMPT).format(host=host_desc),
               "messages": [{"role": "user", "content": user}]}
    if post is None:
        from race_commentator import Commentator
        c = Commentator(config=dict(api_cfg, timeout_s=120))
        post = c._post
    try:
        data = post(payload)
    except RuntimeError as e:
        if "thinking" not in str(e).lower():
            raise
        payload.pop("thinking")
        payload["max_tokens"] = 16000      # a model that thinks anyway needs room left for the answer
        data = post(payload)
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    segs = _parse_segments(text)
    if segs is None:
        kinds = ",".join(b.get("type", "?") for b in data.get("content", [])) or "keine"
        start = re.sub(r"\s+", " ", text.strip())[:120]
        raise RuntimeError(f"Claude: kein JSON im Skript (stop_reason {data.get('stop_reason')}, "
                           f"Blöcke {kinds}, Antwort: „{start or 'leer'}“)")
    out = {s: str(segs[s]).strip() for s in segments if segs.get(s)}
    if not out:
        raise RuntimeError("Claude: leeres Skript")
    return out


def _parse_segments(text: str) -> dict | None:
    """{segment: text} from Claude's reply: plain JSON, in a ``` block, with
    or without the "segments" wrapper. None if nothing usable."""
    t = re.sub(r"```(?:json)?", "", text or "")
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        d = json.loads(t[a:b + 1])
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    segs = d.get("segments", d)
    return segs if isinstance(segs, dict) else None


POINTS_PROMPT = (
    "Du bereitest Talking Points für den Live-Kommentar eines deutschsprachigen Twitch-Streams "
    "(iRacing-Liga der Community CAS) vor. Sie werden während Qualifying und Rennen in ruhigen "
    "Momenten von einer Sprachausgabe vorgelesen. Schreibe {n} Talking Points, jeder 1 bis 2 kurze "
    "Sätze, höchstens 30 Wörter, gut vorlesbar, keine Aufzählungszeichen, keine Emojis. Themen: "
    "Meisterschaftsstand und was auf dem Spiel steht (bei Pro/Am beide Klassen getrennt), Abstände, "
    "das letzte Rennen, der Fahrer des Tages, die Saison und die nächsten Termine, das Quali-Format, "
    "die Strecke. Nutze AUSSCHLIESSLICH die gegebenen Daten; konkrete Zahlen zur Strecke nur aus "
    "'streckennotizen'. Formuliere zeitlos (kein 'gleich', kein 'heute Abend startet'), denn der "
    "Zeitpunkt im Rennen ist offen, und nichts, was das aktuelle Rennen vorwegnimmt. Jeder Punkt "
    "muss für sich verständlich sein und ein anderes Thema haben. "
    "Antworte NUR mit JSON: {{\"points\": [\"…\", …]}}"
)


def claude_points(cfg: dict, api_cfg: dict, facts: dict, n: int = 15, post=None) -> list[str]:
    """10-20 talking points for quiet moments in quali and race. Raises on failure."""
    payload = {"model": cfg.get("model") or DEFAULT_CONFIG["model"], "max_tokens": 6000,
               "thinking": {"type": "disabled"}, "system": POINTS_PROMPT.format(n=n),
               "messages": [{"role": "user", "content": json.dumps({"daten": facts}, ensure_ascii=False)}]}
    if post is None:
        from race_commentator import Commentator
        post = Commentator(config=dict(api_cfg, timeout_s=120))._post
    try:
        data = post(payload)
    except RuntimeError as e:
        if "thinking" not in str(e).lower():
            raise
        payload.pop("thinking")
        payload["max_tokens"] = 16000
        data = post(payload)
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    t = re.sub(r"```(?:json)?", "", text)
    a, b = t.find("{"), t.rfind("}")
    pts = json.loads(t[a:b + 1]).get("points") if a >= 0 and b > a else None
    pts = [str(p).strip() for p in (pts or []) if str(p).strip()]
    if not pts:
        raise RuntimeError("Claude: keine Talking Points")
    return pts[:20]


def template_points(facts: dict) -> list[str]:
    """Talking points from the facts alone (no Claude)."""
    out = []
    tab = facts.get("tabelle") or {}
    classes = tab.get("klassen") or ({"": tab} if tab.get("top5") else {})
    for c, k in classes.items():
        t = k.get("top5") or []
        cl = f" der Klasse {c}" if c else ""
        if len(t) >= 2:
            gap = k.get("abstand_p1_p2")
            out.append(f"In der Meisterschaft{cl} führt {t[0]['name']} mit {t[0]['punkte']} Punkten"
                       + (f", {gap} Punkte vor {t[1]['name']}." if gap is not None else f" vor {t[1]['name']}."))
        if len(t) >= 5:
            out.append(f"In den Top fünf{cl} liegen außerdem {t[2]['name']}, {t[3]['name']} und {t[4]['name']}.")
    lr = facts.get("letzte_runde") or {}
    for race in lr.get("rennen") or []:
        nr = f" in Rennen {race['rennen']}" if len(lr.get("rennen") or []) > 1 else ""
        if race.get("klassen"):
            for c, k in race["klassen"].items():
                if k.get("top3"):
                    out.append(f"In {lr.get('strecke') or 'der letzten Runde'} gewann{nr} in der Klasse {c} "
                               f"{k['top3'][0]['name']}.")
                fk = k.get("schnellste_runde")
                if fk and fk.get("zeit"):
                    out.append(f"Die schnellste Runde der Klasse {c} in {lr.get('strecke') or 'der letzten Runde'} "
                               f"fuhr {fk['name']} mit {fk['zeit']}.")
        elif race.get("top5"):
            out.append(f"In {lr.get('strecke') or 'der letzten Runde'} gewann{nr} {race['top5'][0]['name']}.")
        fl = race.get("schnellste_runde")
        if fl and fl.get("zeit"):
            out.append(f"Die schnellste Runde in {lr.get('strecke') or 'der letzten Runde'} fuhr {fl['name']} "
                       f"mit {fl['zeit']}.")
    if lr.get("fahrer_des_tages"):
        out.append(f"Fahrer des Tages in der letzten Runde war {lr['fahrer_des_tages']}.")
    sp = facts.get("saisonplan") or {}
    if sp.get("runden_gesamt") and (sp.get("heute") or {}).get("runde"):
        out.append(f"Wir sind in Runde {sp['heute']['runde']} von {sp['runden_gesamt']}, danach folgen noch "
                   f"{sp.get('danach_noch', 0)} Runden.")
    nt = sp.get("naechste_termine") or []
    if nt and nt[0].get("datum"):
        out.append(f"Die nächste Runde steigt am {nt[0]['datum']}"
                   + (f" in {nt[0]['strecke']}." if nt[0].get("strecke") else "."))
    if facts.get("qualifying_format"):
        out.append(facts["qualifying_format"])
    if facts.get("ort") and facts.get("strecke"):
        out.append(f"Gefahren wird heute in {facts['strecke']}, {facts['ort']}.")
    return out[:20]


# -- ABSPANN (after the race) ------------------------------------------------------
POST_SYSTEM = (
    "Du bist {host} eines deutschsprachigen Twitch-Streams für iRacing-Ligarennen der Community "
    "CAS. Das Rennen ist gerade zu Ende, du moderierst den Abspann; deine Texte werden von einer "
    "Sprachausgabe vorgelesen. Schreibe natürlich, locker, sympathisch, kurze Sätze, keine "
    "Aufzählungen, keine Emojis. Nutze AUSSCHLIESSLICH die gegebenen Daten: 'ergebnis' ist das "
    "Endergebnis, 'verlauf' sind die Live-Kommentare aus dem Rennen in zeitlicher Reihenfolge "
    "(daraus erzählst du die Geschichte des Rennens), 'meisterschaft' ist die Tabelle "
    "einschließlich dieses Rennens (vorläufig, bis die Liga das Ergebnis bestätigt). In "
    "Pro/Am-Ligen ('pro_am') gibt es zwei Wertungen; vermische sie nie. Erfinde nichts. "
    "Antworte NUR mit JSON: {{\"segments\": {{\"<id>\": \"<Text>\", ...}}}} für genau die "
    "verlangten Segment-IDs."
)
POST_SYSTEM_ROUND = (
    " Heute gab es mehrere Rennen: 'fruehere_rennen' sind die Rennen davor (ergebnis + verlauf "
    "je Rennen), 'ergebnis' und 'verlauf' gehören zum letzten Rennen (rennen_nr). Blicke auf "
    "ALLE Rennen des Abends zurück, der Reihe nach; die Meisterschaft enthält alle."
)
POST_BRIEF = {
    "race_summary": "Zusammenfassung des Rennens aus 'verlauf' und 'ergebnis': wie es lief, die "
                    "entscheidenden Momente, Duelle, Zwischenfälle. Gibt es 'fruehere_rennen', erst "
                    "kurz Rennen 1 (Sieger, ein Moment daraus), dann ausführlicher das letzte Rennen. "
                    "Noch nicht das ganze Ergebnis aufzählen. 60-110 Wörter.",
    "results": "Das Endergebnis, das Ergebnis des letzten Rennens ist im Bild: Sieger, Podium (bei "
               "Pro/Am je Klasse), schnellste Runde, wer die meisten Plätze gutgemacht hat. Gibt es "
               "'fruehere_rennen', zum Vergleich kurz, wer Rennen 1 gewonnen hat. 50-90 Wörter.",
    "standings_after": "Die Meisterschaft nach diesem Rennen, die Tabelle ist im Bild: wer führt, "
                       "Abstände, wer gewonnen oder verloren hat (bei Pro/Am beide Klassen). "
                       "Vorläufig, bis die Liga das Ergebnis bestätigt. 50-80 Wörter.",
    "results_pro": "Das Endergebnis der Klasse PRO (ergebnis.klassen.PRO), das PRO-Ergebnis ist im "
                   "Bild: Klassensieger, Podium, schnellste Runde der Klasse. Nur PRO. 35-60 Wörter.",
    "results_am": "Weiter mit dem Endergebnis der Klasse AM (ergebnis.klassen.AM), das AM-Ergebnis ist "
                  "im Bild: Klassensieger, Podium, schnellste Runde der Klasse. Nur AM. 35-60 Wörter.",
    "standings_after_pro": "Die Meisterschaft der Klasse PRO nach diesem Rennen (meisterschaft.PRO), die "
                           "PRO-Tabelle ist im Bild: wer führt, Abstände, wer gewonnen oder verloren hat. "
                           "Vorläufig, bis die Liga das Ergebnis bestätigt. 35-60 Wörter.",
    "standings_after_am": "Weiter mit der Meisterschaft der Klasse AM (meisterschaft.AM), die AM-Tabelle "
                          "ist im Bild: wer führt, Abstände, wer gewonnen oder verloren hat. 35-60 Wörter.",
    "interim_next": "Überleitung: gleich geht es weiter mit dem nächsten Rennen des Abends "
                    "(rennen_nr + 1). Keine Verabschiedung. 12-25 Wörter.",
    "next_round": "Hinweis auf das nächste Rennen: Datum, Strecke, Runde x von y. 20-40 Wörter.",
    "goodbye": "Verabschiedung: danke fürs Zuschauen, an die Fahrer, bis zum nächsten Mal. "
               "Kurz: 12-25 Wörter.",
}

# ZWISCHENSTAND after race 1 of a two-race round: same pages, other words
INTERIM_SYSTEM = (
    "Du bist {host} eines deutschsprachigen Twitch-Streams für iRacing-Ligarennen der Community "
    "CAS. Ein Rennen des Abends ist gerade zu Ende (rennen_nr von rennen_pro_runde), gleich folgt "
    "das nächste. Du moderierst einen kurzen ZWISCHENSTAND; deine Texte werden von einer "
    "Sprachausgabe vorgelesen. Schreibe natürlich, locker, kurze Sätze, keine Aufzählungen, keine "
    "Emojis, KEINE Verabschiedung. Nutze AUSSCHLIESSLICH die gegebenen Daten: 'ergebnis' ist das "
    "Ergebnis dieses Rennens, 'verlauf' die Live-Kommentare daraus, 'meisterschaft' die Tabelle "
    "einschließlich dieses Rennens (vorläufig). In Pro/Am-Ligen ('pro_am') gibt es zwei "
    "Wertungen; vermische sie nie. Erfinde nichts. Antworte NUR mit JSON: "
    "{{\"segments\": {{\"<id>\": \"<Text>\", ...}}}} für genau die verlangten Segment-IDs."
)
INTERIM_BRIEF = dict(POST_BRIEF, **{
    "results": "Das Ergebnis dieses Rennens ist im Bild: Sieger, Podium (bei Pro/Am je Klasse), ein "
               "Moment aus 'verlauf', schnellste Runde, wer Plätze gutgemacht hat. 40-70 Wörter.",
    "standings_after": "Die Meisterschaft nach diesem Rennen, vorläufig, die Tabelle ist im Bild: wer "
                       "führt, Abstände, wer gewonnen hat (bei Pro/Am beide Klassen). 30-60 Wörter.",
})


def races_per_round(cfg: dict, roundinfo: dict | None) -> int:
    """How many races a round of this league has: show_config
    "races_per_round" {slug: n}, else as many as CLS's last round had."""
    info = (roundinfo or {}).get("info") or {}
    slug = (info.get("league") or {}).get("slug")
    n = (cfg.get("races_per_round") or {}).get(slug)
    if not n:                                    # CLS event format of tonight's round
        import cls_format
        n = cls_format.races_in((info.get("nextRound") or {}).get("eventFormat"))
    if not n:
        n = len(((info.get("lastRound") or {}).get("races")) or [])
    try:
        return max(1, int(n or 1))
    except (TypeError, ValueError):
        return 1


def round_key(roundinfo: dict | None) -> str | None:
    """league + the round being raced tonight (CLS still calls it 'next')."""
    info = (roundinfo or {}).get("info") or {}
    slug = (info.get("league") or {}).get("slug")
    rnd = (info.get("nextRound") or {}).get("number")
    return f"{slug}:{rnd}" if slug and rnd else None


def memo_load(key: str | None, path: Path | None = None, now: float | None = None) -> list:
    """Earlier races of this round [{rennen, ergebnis, verlauf}] (oldest first)."""
    path = path or ROUND_MEMO_FILE
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    now = time.time() if now is None else now
    if not key or d.get("key") != key or now - (d.get("t") or 0) > ROUND_MEMO_MAX_S:
        return []
    return list(d.get("races") or [])


def race_number(earlier_in_5010: int, memo: list, race_id: str | None, total: int) -> int:
    """Which race of the round just ended: 5010's earlier races of the round,
    or the races remembered here tonight (other than this one) — the larger."""
    mine = sum(1 for r in memo if r.get("id") != race_id)
    return max(1, min(total, 1 + max(earlier_in_5010, mine)))


def memo_save(key: str | None, race_no: int, facts: dict, path: Path | None = None,
              now: float | None = None, race_id: str | None = None) -> None:
    """Keep this race (result + story) for the Abspann after the last race."""
    if not key or not facts.get("ergebnis"):
        return
    path = path or ROUND_MEMO_FILE
    races = [r for r in memo_load(key, path, now)
             if r.get("rennen") != race_no and (race_id is None or r.get("id") != race_id)]
    races.append({"rennen": race_no, "id": race_id, "ergebnis": facts["ergebnis"],
                  "verlauf": list(facts.get("verlauf") or [])[-30:]})
    races.sort(key=lambda r: r.get("rennen") or 0)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"key": key, "t": time.time() if now is None else now, "races": races},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _lap(sec) -> str | None:
    try:
        sec = float(sec)
    except (TypeError, ValueError):
        return None
    if sec <= 0:
        return None
    m, s_ = divmod(sec, 60)
    return f"{int(m)}:{s_:06.3f}".replace(".", ",")


def build_post_facts(results: dict | None, projection: dict | None, roundinfo: dict | None,
                     story: list, track: dict, classes_by_name: dict | None = None,
                     notes_dir: Path | None = None, race_no: int = 1, races_total: int = 1,
                     earlier: list | None = None) -> dict:
    """Everything the Abspann may say: final result (5002 /results), the
    championship incl. this race (5010 /api/state projection), the next
    round (CLS), and the race told by its live commentary lines."""
    info = (roundinfo or {}).get("info") or {}
    league = info.get("league") or {}
    season = info.get("season") or {}
    facts = {"liga": league.get("name"), "liga_slug": league.get("slug"), "saison": season.get("name"),
             "strecke": track.get("name"), "layout": track.get("config")}
    classes_by_name = {k.casefold(): v for k, v in (classes_by_name or {}).items()}
    # 5002 /results serves the rows under "results" ("rows" kept for old callers)
    rows = [r for r in ((results or {}).get("results") or (results or {}).get("rows") or [])
            if r.get("position")]
    if rows:
        def item(r, pos=None):
            it = {"platz": pos or r["position"], "name": r.get("name"), "auto": r.get("car")}
            if r.get("start_pos"):
                it["start"] = r["start_pos"]
            if r.get("laps_behind"):
                it["runden_zurueck"] = r["laps_behind"]
            elif r.get("time_gap"):
                it["abstand_s"] = round(r["time_gap"], 1)
            if not r.get("finished", True) and r.get("reason_out"):
                it["ausfall"] = r["reason_out"]
            return it
        res = {"top10": [item(r) for r in rows[:10]], "starter": len(rows)}
        fl = next((r for r in rows if r.get("is_fastest_overall")), None)
        if fl:
            res["schnellste_runde"] = {"name": fl.get("name"), "zeit": _lap(fl.get("fastest_lap"))}
        gain = max(rows, key=lambda r: r.get("position_change") or 0)
        if (gain.get("position_change") or 0) > 0:
            res["meiste_plaetze_gut"] = {"name": gain.get("name"), "plaetze": gain["position_change"],
                                         "von": gain.get("start_pos"), "auf": gain["position"]}
        out_ = [r.get("name") for r in rows if not r.get("finished", True)]
        if out_:
            res["ausgefallen"] = out_
        if classes_by_name:
            kl = {}
            for c in ("PRO", "AM"):
                cr = [r for r in rows if classes_by_name.get((r.get("name") or "").casefold()) == c]
                if cr:
                    kl[c] = {"top3": [item(r, i + 1) for i, r in enumerate(cr[:3])],
                             "schnellste_runde": (lambda f: {"name": f.get("name"), "zeit": _lap(f.get("fastest_lap"))})(
                                 min((r for r in cr if (r.get("fastest_lap") or 0) > 0),
                                     key=lambda r: r["fastest_lap"], default={}))
                             if any((r.get("fastest_lap") or 0) > 0 for r in cr) else None}
            if kl:
                res["klassen"] = kl
                facts["pro_am"] = list(kl)
        facts["ergebnis"] = res
    champ = [r for r in ((projection or {}).get("champ_rows") or []) if r.get("proj_rank")]
    if champ:
        def crow(r, rank):
            d = {"rang": rank, "name": r.get("name"), "punkte": r.get("proj_points"),
                 "vorher_rang": r.get("rank")}
            if r.get("in_race") or r.get("race_pts"):
                d["punkte_heute"] = r.get("class_race_pts") or r.get("race_pts")
            return d
        tab = {"vorlaeufig": True}
        groups = {c: [r for r in champ if r.get("pro_am") == c] for c in ("PRO", "AM")}
        groups = {c: g for c, g in groups.items() if g}
        if groups and (projection or {}).get("season", {}).get("proAmEnabled", True) and len(groups) > 1:
            for c, g in groups.items():
                g = sorted(g, key=lambda r: (-(r.get("proj_points") or 0), r.get("rank") or 999))
                # class ranks before the race: order by pre-race points within the class
                pre = sorted(g, key=lambda r: (-(r.get("pre_points") or 0), r.get("rank") or 999))
                pre_rank = {id(r): i + 1 for i, r in enumerate(pre)}
                tab[c] = [dict(crow(r, i + 1), vorher_rang=pre_rank[id(r)]) for i, r in enumerate(g[:5])]
        else:
            g = sorted(champ, key=lambda r: r["proj_rank"])
            tab["top5"] = [crow(r, r["proj_rank"]) for r in g[:5]]
        facts["meisterschaft"] = tab
    # the round after tonight's (live: CLS still has tonight as "next"; a
    # replay of round N: data as before N -> next is N + 1)
    rounds = sorted(info.get("rounds") or [], key=lambda r: r.get("number") or 0)
    cur = (info.get("nextRound") or {}).get("number")
    nxt = next((r for r in rounds if cur and (r.get("number") or 0) == cur + 1), None)
    if nxt:
        sched = schedule_tracks(notes_dir or HERE / "show_notes", league.get("slug"))
        total = season.get("totalRounds") or max((r.get("number") or 0) for r in rounds)
        facts["naechstes_rennen"] = {"runde": nxt.get("number"), "von": total,
                                     "datum": _date(nxt.get("startsAt"), spoken=True),
                                     "strecke": nxt.get("track") or sched.get(_date(nxt.get("startsAt")) or "")}
    if story:
        facts["verlauf"] = [x for x in story][-70:]
    if races_total > 1:
        facts["rennen_nr"], facts["rennen_pro_runde"] = race_no, races_total
        if race_no < races_total:
            facts["zwischenstand"] = True               # another race follows tonight
            facts.pop("naechstes_rennen", None)
        earlier = [r for r in (earlier or []) if (r.get("rennen") or 0) < race_no]
        if earlier:
            facts["fruehere_rennen"] = earlier
    return facts


def available_post_segments(cfg: dict, facts: dict) -> list[str]:
    need = {"results": "ergebnis", "standings_after": "meisterschaft", "next_round": "naechstes_rennen",
            "race_summary": "ergebnis"}
    # Pro/Am: result and table per class, each with its own page in the picture
    have = {"results": set(((facts.get("ergebnis") or {}).get("klassen") or {}).keys()),
            "standings_after": {c for c in ("PRO", "AM") if (facts.get("meisterschaft") or {}).get(c)}}
    out = []
    base = ((cfg.get("interim_segments") or DEFAULT_CONFIG["interim_segments"])
            if facts.get("zwischenstand") else (cfg.get("post_segments") or DEFAULT_CONFIG["post_segments"]))
    for s in base:
        if s not in POST_BRIEF or (s in need and not facts.get(need[s])):
            continue
        if s in POST_PROAM_SPLIT and len(have.get(s) or ()) > 1:
            out += [x for x in POST_PROAM_SPLIT[s] if SEGMENT_CLASS[x].upper() in have[s]]
            continue
        out.append(s)
    return out


def template_post_script(cfg: dict, facts: dict, segments: list[str]) -> dict:
    out = {}
    res = facts.get("ergebnis") or {}
    top = res.get("top10") or []
    if "race_summary" in segments and top:
        s = f"Das Rennen in {facts.get('strecke') or 'unserer Strecke'} ist vorbei."
        if res.get("meiste_plaetze_gut"):
            g = res["meiste_plaetze_gut"]
            s += f" Den größten Sprung nach vorn machte {g['name']}, von Platz {g['von']} auf Platz {g['auf']}."
        if res.get("ausgefallen"):
            out_ = res["ausgefallen"][:3]
            s += (f" Nicht ins Ziel kam {out_[0]}." if len(out_) == 1
                  else f" Nicht ins Ziel kamen {', '.join(out_[:-1])} und {out_[-1]}.")
        out["race_summary"] = s
    if "results" in segments and top:
        parts = []
        if res.get("klassen"):
            for c, k in res["klassen"].items():
                t = k["top3"]
                parts.append(f"In der Klasse {c} gewinnt {t[0]['name']}"
                             + (f" vor {', '.join(x['name'] for x in t[1:3])}." if len(t) > 1 else "."))
        else:
            parts.append(f"Der Sieg geht an {top[0]['name']}"
                         + (f" vor {', '.join(x['name'] for x in top[1:3])}." if len(top) > 1 else "."))
        if res.get("schnellste_runde"):
            parts.append(f"Die schnellste Runde fuhr {res['schnellste_runde']['name']}.")
        out["results"] = " ".join(parts)
    for c in ("PRO", "AM"):
        k = (res.get("klassen") or {}).get(c)
        if f"results_{c.lower()}" in segments and k:
            t = k["top3"]
            s = (f"In der Klasse {c} gewinnt {t[0]['name']}"
                 + (f" vor {', '.join(x['name'] for x in t[1:3])}." if len(t) > 1 else "."))
            if k.get("schnellste_runde"):
                s += f" Die schnellste Runde in {c} fuhr {k['schnellste_runde']['name']}."
            out[f"results_{c.lower()}"] = s
    tab = facts.get("meisterschaft") or {}
    for c in ("PRO", "AM"):
        t = tab.get(c)
        if f"standings_after_{c.lower()}" in segments and t:
            out[f"standings_after_{c.lower()}"] = (
                f"In der Meisterschaft der Klasse {c} führt jetzt {t[0]['name']} mit {t[0]['punkte']} Punkten"
                + (f" vor {t[1]['name']}." if len(t) > 1 else ".")
                + (" Das ist der vorläufige Stand, bis die Liga das Ergebnis bestätigt." if c == "PRO" else ""))
    if "standings_after" in segments and tab:
        parts = []
        for c in ("PRO", "AM", "top5"):
            t = tab.get(c)
            if t:
                cl = f" der Klasse {c}" if c != "top5" else ""
                parts.append(f"In der Meisterschaft{cl} führt jetzt {t[0]['name']} mit {t[0]['punkte']} Punkten"
                             + (f" vor {t[1]['name']}." if len(t) > 1 else "."))
        parts.append("Das ist der vorläufige Stand, bis die Liga das Ergebnis bestätigt.")
        out["standings_after"] = " ".join(parts)
    if "interim_next" in segments and facts.get("zwischenstand"):
        out["interim_next"] = (f"Gleich geht es weiter mit Rennen {(facts.get('rennen_nr') or 1) + 1}. "
                               "Bleibt dran!")
    fr = facts.get("fruehere_rennen") or []
    if "race_summary" in out and fr:
        w = ((fr[0].get("ergebnis") or {}).get("top10") or [{}])[0].get("name")
        if w:
            out["race_summary"] = f"Rennen 1 hatte {w} gewonnen. " + out["race_summary"]
    n = facts.get("naechstes_rennen")
    if "next_round" in segments and n:
        out["next_round"] = (f"Weiter geht es mit Runde {n['runde']} von {n['von']}"
                             + (f" am {n['datum']}" if n.get("datum") else "")
                             + (f" in {n['strecke']}." if n.get("strecke") else "."))
    if "goodbye" in segments:
        out["goodbye"] = ("Das war es von uns für heute. Danke fürs Zuschauen, danke an alle Fahrer, "
                          "und bis zum nächsten Mal!")
    return out


def template_script(cfg: dict, facts: dict, segments: list[str]) -> dict:
    out = {}
    liga, strecke = facts.get("liga") or "unserer Liga", facts.get("strecke") or "der heutigen Strecke"
    host = cfg.get("host_name")
    if "intro" in segments:
        r = f"Runde {facts['runde']} " if facts.get("runde") else ""
        out["intro"] = (f"Hallo und herzlich willkommen zur {liga}! "
                        + (f"Ich bin {host}. " if host else "")
                        + f"Heute steht {r}auf dem Programm, wir sind in {strecke}. "
                        "Gleich gibt es das Qualifying und danach das Rennen.")
    lr = facts.get("letzte_runde")
    if "last_race" in segments and lr and not facts.get("pro_am"):
        parts = [f"Ein kurzer Blick zurück auf die letzte Runde in {lr.get('strecke') or 'der letzten Runde'}."]
        for race in lr["rennen"]:
            top = race["top5"]
            nr = f"Rennen {race['rennen']}: " if len(lr["rennen"]) > 1 else ""
            if top:
                pod = ", ".join(t["name"] for t in top[1:3])
                parts.append(f"{nr}Gewonnen hat {top[0]['name']}" + (f", vor {pod}." if pod else "."))
            if race.get("schnellste_runde"):
                parts.append(f"Die schnellste Runde fuhr {race['schnellste_runde']['name']}.")
        if lr.get("fahrer_des_tages"):
            parts.append(f"Fahrer des Tages wurde {lr['fahrer_des_tages']}.")
        out["last_race"] = " ".join(parts)
    for c in ("PRO", "AM"):
        sid = f"last_race_{c.lower()}"
        if sid in segments and lr:
            parts = ([f"Ein kurzer Blick zurück auf die letzte Runde, zuerst die Klasse {c}."] if c == "PRO"
                     else [f"Und jetzt die Klasse {c}."])
            for race in lr["rennen"]:
                k = (race.get("klassen") or {}).get(c)
                if not k:
                    continue
                top = k["top3"]
                nr = f"Rennen {race['rennen']}: " if len(lr["rennen"]) > 1 else ""
                pod = ", ".join(t["name"] for t in top[1:3])
                parts.append(f"{nr}Klassensieg für {top[0]['name']}" + (f", vor {pod}." if pod else "."))
                if k.get("schnellste_runde"):
                    parts.append(f"Die schnellste Runde der Klasse fuhr {k['schnellste_runde']['name']}.")
            if c == "AM" and lr.get("fahrer_des_tages"):
                parts.append(f"Fahrer des Tages wurde {lr['fahrer_des_tages']}.")
            out[sid] = " ".join(parts)
    tab = facts.get("tabelle")
    for c in ("PRO", "AM"):
        sid = f"standings_{c.lower()}"
        k = ((tab or {}).get("klassen") or {}).get(c)
        if sid in segments and k and k.get("top5"):
            t = k["top5"]
            s = (f"In der Meisterschaft der Klasse {c} führt {t[0]['name']} mit {t[0]['punkte']} Punkten."
                 if c == "PRO" else f"Bei den {c}-Fahrern führt {t[0]['name']} mit {t[0]['punkte']} Punkten.")
            if len(t) > 1:
                s += f" Dahinter folgt {t[1]['name']}" + (f", {k['abstand_p1_p2']} Punkte zurück." if k.get("abstand_p1_p2") is not None else ".")
            if len(t) > 2:
                s += f" Auf Platz drei liegt {t[2]['name']}."
            out[sid] = s
    if "standings" in segments and tab and tab.get("top5"):
        t = tab["top5"]
        s = f"In der Meisterschaft führt {t[0]['name']} mit {t[0]['punkte']} Punkten."
        if len(t) > 1:
            s += f" Dahinter folgt {t[1]['name']}" + (f", {tab['abstand_p1_p2']} Punkte zurück." if tab.get("abstand_p1_p2") is not None else ".")
        if len(t) > 2:
            s += f" Auf Platz drei liegt {t[2]['name']}."
        out["standings"] = s
    sp = facts.get("saisonplan")
    if "schedule" in segments and sp:
        t = sp.get("heute") or {}
        parts = [f"Ein Blick auf den Saisonplan: heute steht Runde {t.get('runde')} von {sp['runden_gesamt']} an."
                 if t.get("runde") else f"Ein Blick auf den Saisonplan mit {sp['runden_gesamt']} Runden."]
        nt = sp.get("naechste_termine") or []
        if nt and nt[0].get("datum"):
            parts.append(f"Weiter geht es am {nt[0]['datum']} mit Runde {nt[0]['runde']}"
                         + (f" in {nt[0]['strecke']}." if nt[0].get("strecke") else "."))
        fin = sp.get("finale")
        if fin and fin.get("datum") and fin.get("runde") != (nt[0].get("runde") if nt else None):
            parts.append(f"Das Saisonfinale steigt am {fin['datum']}"
                         + (" mit einem Special Event." if "special" in (fin.get("strecke") or fin.get("name") or "").lower()
                            else "."))
        if facts.get("qualifying_format"):
            parts.append(facts["qualifying_format"])
        out["schedule"] = " ".join(parts)
    if "track" in segments:
        out["track"] = (f"Jetzt ein Blick auf die Strecke: {strecke}"
                        + (f" in {facts['ort']}" if facts.get("ort") else "")
                        + (f", gefahren wird das Layout {facts['layout']}." if facts.get("layout") else ".")
                        + (" Schauen wir uns eine Runde an." if facts.get("streckenvideo") is not False else ""))
    if "outro" in segments:
        out["outro"] = "Das war der Überblick. Jetzt geht es live ins Qualifying, viel Spaß beim Zuschauen!"
    return out


def split_sentences(text: str, max_len: int = 220) -> list[str]:
    """Speakable chunks: whole sentences, short ones joined up to max_len."""
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    out, cur = [], ""
    for s in sents:
        if cur and len(cur) + 1 + len(s) > max_len:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


# -- runner --------------------------------------------------------------------
class ShowRunner:
    """speaker: say(text, segment) -> id, is_done(id) -> bool, cancel(ids)
    obs: obs_ws.ObsClient (or a fake with the same methods)
    facts_fn() -> facts dict; script_fn(facts, segments) -> ({seg: text}, source)
    director_on() switches REGIE on."""

    def __init__(self, cfg, obs, speaker, facts_fn, script_fn, director_on,
                 clock=time.time, local_now=None, listening=lambda: True, pin=None, store=None,
                 points_fn=None, kind="pre", director_off=None, avatar=None, page=None,
                 tables=None):
        self.cfg = cfg
        # 2026-11-27: pages on their own OBS scene with the stinger + title card
        # (table_scene.TableScene) when the source is on that scene
        self.tables = tables
        self._on_tables = False
        self.obs = obs
        self.speaker = speaker
        self.facts_fn = facts_fn
        self.script_fn = script_fn
        self.director_on = director_on
        self.clock = clock
        self.local_now = local_now or _dt.datetime.now
        self.listening = listening
        self.pin = pin or (lambda cls: None)   # pin the 5010 pages to "pro" / "am" / None
        self.page = page or (lambda cmd: None) # page keys of the result pages (next / first)
        self.state = "idle"            # idle | preparing | running | done | stopped
        self.script: dict = {}
        self.script_source = ""
        self.script_at = None
        self.facts: dict = {}
        self.segments: list = []
        self.seg_i = -1
        self.seg: dict | None = None   # running segment: {id, ids, started, media, sources, deadline}
        self.ran_on = None             # date of the last (auto) run
        self.log: list = []
        self.last_error = ""
        self._lock = threading.RLock()
        self._thread = None
        self._preparing = False
        self._shown = None             # source kept up across PRO -> AM segments
        self.as_of_round = None        # replay of an earlier round: data as before it
        self._items = None             # source names in the Moderator scene (read at start)
        self.order: list = []          # all segments the script was written for (an emptied one is skipped)
        self.edited = False            # changed by hand on /show -> no automatic rewrite
        self.early_goodbye = None      # Abspann: (text, clock) written at the chequered flag
        self.store = store             # Path to keep the script across restarts (None = memory only)
        self.points_fn = points_fn     # facts -> (talking points, source)
        self.kind = kind               # "pre" = before quali, "post" = Abspann after the race
        self.avatar = avatar           # avatar_sync.AvatarRenderer (or None)
        self.director_off = director_off
        self.points: list = []         # talking points for quiet moments in quali / race
        self.points_used: list = []    # their indices, in the order they were spoken
        self._load()

    # -- public ---------------------------------------------------------------
    def status(self) -> dict:
        with self._lock:
            return {"state": self.state, "segment": self.seg["id"] if self.seg else None,
                    "segments": self.segments, "script": self.script,
                    "script_source": self.script_source, "script_at": self.script_at,
                    "start_at": self.cfg.get("start_at"), "auto_start": self.cfg.get("auto_start"),
                    "enabled": show_enabled(),
                    "ran_today": self.ran_on == self.local_now().date(),
                    "log": self.log[-30:], "last_error": self.last_error,
                    "facts": self.facts, "order": self.order or self.segments,
                    "as_of_round": self.as_of_round,
                    "points": self.points, "points_used": self.points_used, "kind": self.kind,
                    "avatar": self.avatar_status() if self._avatar_on() else None,
                    "edited": self.edited}

    def next_point(self) -> str | None:
        """The next talking point not spoken yet (marked as spoken)."""
        with self._lock:
            for i, p in enumerate(self.points):
                if i not in self.points_used:
                    self.points_used.append(i)
                    self._save()
                    return p
        return None

    def set_script(self, texts: dict, points: list | None = None) -> str | None:
        """Hand edits from /show: {segment: text}. An empty text drops the
        segment. Returns an error text or None."""
        with self._lock:
            if self.state == "running":
                return "Läuft gerade – erst stoppen"
            order = self.order or self.segments
            if not order:
                return "Noch kein Skript"
            for sid, text in (texts or {}).items():
                if sid in order:
                    self.script[sid] = str(text or "").strip()
            if points is not None:
                new = [str(p).strip() for p in points if str(p).strip()]
                if new != self.points:
                    self.points, self.points_used = new, []
            self.segments = [s for s in order if self.script.get(s)]
            self.edited = True
            self.script_at = self.clock()
            self._note("Skript von Hand geändert: " + (", ".join(self.segments) or "leer"))
            self._save()
            self._avatar_render()
            return None

    def _keep_edit(self) -> bool:
        return self.edited and self.script_at is not None and self.clock() - self.script_at < EDIT_KEEP_S

    def _save(self):
        if not self.store:
            return
        try:
            self.store.write_text(json.dumps({
                "script": self.script, "order": self.order, "segments": self.segments,
                "source": self.script_source, "at": self.script_at, "edited": self.edited,
                "facts": self.facts, "points": self.points, "points_used": self.points_used},
                ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as e:
            self._note(f"Skript nicht gespeichert: {e}")

    def _load(self):
        if not self.store:
            return
        try:
            d = json.loads(self.store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not d.get("at") or self.clock() - d["at"] > EDIT_KEEP_S:
            return
        # Only a HAND-EDITED script is worth keeping over a restart. An
        # automatic one may stem from older data / code (2026-10-15: after an
        # update the old script — results AFTER the replayed round — was used
        # once before a new one was written); it is simply written again.
        if not d.get("edited"):
            return
        self.script, self.order, self.segments = d.get("script") or {}, d.get("order") or [], d.get("segments") or []
        self.script_source, self.script_at = d.get("source") or "", d["at"]
        self.edited, self.facts = bool(d.get("edited")), d.get("facts") or {}
        self.points, self.points_used = d.get("points") or [], d.get("points_used") or []

    def prepare(self):
        """Collect the facts and write the script (blocking: a few seconds with Claude)."""
        if not show_enabled():
            self._preparing = False
            self._note(OFF_MSG + " - kein Skript")
            return
        self._preparing = True
        with self._lock:
            prev = self.state
            if prev not in ("running",):
                self.state = "preparing"
        try:
            facts = self.facts_fn()
            segs = (available_post_segments(self.cfg, facts) if self.kind == "post"
                    else available_segments(self.cfg, facts))
            script, source = self.script_fn(facts, segs)
            early = self.early_goodbye
            if (self.kind == "post" and early and "goodbye" in segs
                    and self.clock() - early[1] < EARLY_GOODBYE_S):
                # the goodbye of the flag (its Gabi video is already being made):
                # the same words, so the video fits and is not paid twice
                script = dict(script, goodbye=early[0])
            points = []
            if self.points_fn:
                try:
                    points = self.points_fn(facts) or []
                except Exception as e:
                    self._note(f"Talking Points: {e}")
            with self._lock:
                self.points, self.points_used = list(points), []
                self.facts, self.segments, self.script, self.script_source = facts, \
                    [s for s in segs if script.get(s)], script, source
                self.order = list(segs)
                self.edited = False
                self.script_at = self.clock()
                self._note(f"Skript fertig ({source}): {', '.join(self.segments)}")
                self._save()
                self._avatar_render()
        except Exception as e:
            self.last_error = f"Skript: {e}"
            self._note(self.last_error)
        finally:
            self._preparing = False
            with self._lock:
                if self.state == "preparing":
                    self.state = prev if prev != "preparing" else "idle"

    def prepare_early(self):
        """Abspann, at the chequered flag: write the script once ahead of time
        so Gabi's goodbye video is ordered now — the Abspann starts
        post_delay_s later and sync.so needs ~2 min for it (it used to be
        ordered only at the start, ready just in time if at all). The goodbye
        does not depend on the result; prepare() at the start keeps it."""
        if self.kind != "post" or self.state == "running":
            return
        self.early_goodbye = None
        self.prepare()
        text = (self.script or {}).get("goodbye")
        if text:
            self.early_goodbye = (text, self.clock())
            self._note("Abschied an der Zielflagge geschrieben"
                       + (" – Gabi-Video bestellt" if self._avatar_on() and "goodbye" in self._avatar_segs() else ""))

    def start(self):
        if not show_enabled():
            self._note(OFF_MSG + " - Start abgelehnt")
            self.last_error = OFF_MSG
            return
        with self._lock:
            if self.state == "running":
                return
            self.state = "running"
            self.ran_on = self.local_now().date()
        if not self._keep_edit() and (not self.script or (self.script_at and self.clock() - self.script_at > 3 * 3600)):
            self.prepare()
            with self._lock:
                self.state = "running"
        with self._lock:
            if not self.segments:
                self._note("kein Skript – Ablauf abgebrochen")
                self.state = "stopped"
                return
            if self.kind == "post" and self.director_off:
                try:
                    self.director_off()               # the camera work is over
                    self._note("REGIE aus")
                except Exception as e:
                    self.last_error = f"REGIE: {e}"
            self._obs(lambda: self.obs.set_scene(self.cfg["scenes"]["moderator"]),
                      "Szene Moderator")
            try:
                self._items = set(self.obs.scene_items(self.cfg["scenes"]["moderator"]))
            except Exception:
                self._items = None             # unknown: try the class sources
            for key in set(SEGMENT_SOURCES.values()) | {"track_video", "track_location", "track_layout", "avatar_talk"}:   # nothing left on from a rehearsal
                name = self._name(key)
                if name and (self._items is None or name in self._items):
                    self._source(key, False)
            self._idle_on = None
            self._idle(True)                          # Gabi sits in the studio (off while a picture is up)
            self._solid_pages()
            self._shown = None
            self._pin(None)
            self.seg_i = -1
            self._next_segment()

    def next(self):
        with self._lock:
            if self.state == "running" and self.seg:
                self.speaker.cancel([i for i in self.seg["ids"] if not self.speaker.is_done(i)])
                self._end_segment()
                self._next_segment()

    def stop(self):
        with self._lock:
            was = self.state
            if was in ("running", "preparing"):
                self.state = "stopped"          # before _end_segment: hide, never keep up for "next"
            if self.seg:
                self.speaker.cancel([i for i in self.seg["ids"] if not self.speaker.is_done(i)])
                self._end_segment()
            self.seg = None
            if was in ("running", "preparing"):
                self._idle(True)
                self._note("gestoppt")

    def tick(self):
        """Call every ~0.5 s."""
        if not show_enabled():
            if self.state in ("running", "preparing"):
                self._note(OFF_MSG + " - Ablauf gestoppt")
                self.stop()
            return
        with self._lock:
            if self.state == "running":
                self._tick_segment()
                return
            if self.kind == "post":
                return                                # the Abspann is started by the dashboard
            if self.state in ("done", "stopped") and self.ran_on != self.local_now().date():
                self.state = "idle"                   # a new day
            if self.state != "idle" or not self.cfg.get("auto_start"):
                return
            now = self.local_now()
            due = self._due(now)
            if due is None:
                return
        # outside the lock: may block on OBS / Claude
        if due == "prepare" and not self._preparing and not self._keep_edit() and (
                not self.script or self.clock() - (self.script_at or 0) > 3600):
            self._preparing = True
            threading.Thread(target=self.prepare, daemon=True).start()
        elif due == "start":
            if self.cfg.get("only_while_streaming"):
                try:
                    if not self.obs.streaming():
                        return
                except Exception as e:
                    self.last_error = f"OBS: {e}"
                    return
            self._note("Automatischer Start")
            self.start()

    def run_forever(self, every=0.5):
        def loop():
            while True:
                try:
                    self.tick()
                except Exception as e:          # never kill the thread
                    self.last_error = f"tick: {e}"
                time.sleep(every)
        self._thread = threading.Thread(target=loop, daemon=True, name="ShowRunner")
        self._thread.start()

    # -- internals ------------------------------------------------------------
    def _due(self, now):
        try:
            hh, mm = [int(x) for x in str(self.cfg.get("start_at") or "").split(":")]
        except ValueError:
            return None
        start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if self.ran_on == now.date():
            return None
        if start <= now < start + _dt.timedelta(minutes=int(self.cfg.get("start_window_min") or 20)):
            return "start"
        lead = int(self._avatar_cfg().get("prepare_min") or 20) if self._avatar_on() else 5
        if start - _dt.timedelta(minutes=lead) <= now < start:
            return "prepare"
        return None

    def _note(self, msg):
        self.log.append({"t": round(self.clock(), 1), "msg": msg})
        if len(self.log) > 200:
            del self.log[:100]

    def _obs(self, fn, what):
        try:
            fn()
            return True
        except Exception as e:
            self.last_error = f"OBS {what}: {e}"
            self._note(self.last_error)
            return False

    def _table_name(self, key):
        """OBS source of `key` when it sits on the table scene, else None."""
        if not self.tables or (self.cfg.get("tables") or {}).get("show_ai") is False:
            return None
        name = self._name(key)
        try:
            return name if name and self.tables.has(name) else None
        except Exception:
            return None

    def _tables_back(self):
        try:
            ok, msg = self.tables.back(scene=self.cfg["scenes"]["moderator"])
            self._note(f"Tabellen-Szene: {msg}")
        except Exception as e:
            self._note(f"Tabellen-Szene: {e}")
        self._on_tables = False

    def _src_key(self, sid):
        """Source key for a segment: a class segment uses its own source when it
        exists in the Moderator scene or on the table scene (2026-12-06: Thomas
        cleaned the page sources out of Moderator, they live on "Tabellen"),
        else the plain one (pinned to the class)."""
        key = SEGMENT_SOURCES.get(sid)
        fb = CLASS_SOURCE_FALLBACK.get(key)
        if fb:
            name = self._name(key)
            if not name or (self._items is not None and name not in self._items
                            and not self._table_name(key)):
                return fb
        return key

    # -- AVATAR -----------------------------------------------------------------
    def _avatar_cfg(self) -> dict:
        return self.cfg.get("avatar") or {}

    def _avatar_on(self) -> bool:
        return bool(self.avatar and self._avatar_cfg().get("enabled", True) and self.avatar.available()
                    and (self.cfg.get("sources") or {}).get("avatar_talk"))

    def _avatar_segs(self) -> list:
        """Gabi speaks on camera only where nothing else is shown — never in a
        segment with a page, the map or a video (paid per second of video)."""
        return [s for s in (self._avatar_cfg().get("segments") or [])
                if s in self.segments and s not in SEGMENT_SOURCES and s != "track"]

    def _avatar_words_ok(self, sid) -> bool:
        n = len((self.script.get(sid) or "").split())
        return n <= int(self._avatar_cfg().get("max_words") or 45)

    def _avatar_topic(self) -> str:
        """What a Gabi video is about: league, round, track (+ race of the round
        for the Abspann) — the same topic reuses the video made before."""
        f = self.facts or {}
        parts = [f.get("liga_slug") or f.get("liga") or "", str(f.get("runde") or ""), f.get("strecke") or ""]
        if self.kind == "post":
            parts.append(str(f.get("rennen_nr") or ""))
        return ":".join(parts) if any(parts[:3]) else ""

    def _avatar_render(self):
        """Have Gabi's videos made for the avatar segments (in the background)."""
        if not self._avatar_on():
            return
        try:
            self.avatar.max_per_day = int(self._avatar_cfg().get("max_per_day", 3))
        except (TypeError, ValueError):
            pass
        for sid in self._avatar_segs():
            if not self._avatar_words_ok(sid):
                self._note(f"Gabi-Video für {sid}: Text zu lang (> {self._avatar_cfg().get('max_words') or 45} "
                           "Wörter) – dort spricht die Stimme; kürzen, dann wird das Video erzeugt")
                continue
            topic = self._avatar_topic()
            if not self.edited:                  # a video for this race already exists: same words, no new order
                reuse = getattr(self.avatar, "reuse_text", None)
                old = reuse(self.kind, sid, topic) if reuse else None
                if old and old.strip() != (self.script.get(sid) or "").strip():
                    self.script[sid] = old
                    self._note(f"Gabi-Video für {sid} schon vorhanden – Text von damals übernommen")
            self.avatar.ensure(self.kind, sid, self.script.get(sid) or "", topic)

    def _avatar_play(self, sid, text, seg) -> bool:
        """Gabi says this segment as a video, if it is ready. False = voice."""
        if not self._avatar_on() or sid not in self._avatar_segs():
            return False
        path = self.avatar.get(self.kind, sid, text)
        if path is None or not self._has("avatar_talk"):
            self._note(f"Segment {sid}: Gabi-Video nicht fertig – nur Stimme")
            return False
        src = self._name("avatar_talk")
        if not self._obs(lambda: self.obs.set_media_file(src, str(path), **MEDIA_ONCE), f"Gabi-Video {path.name}"):
            return False
        self._source("avatar_talk", True)
        if not self._obs(lambda: self.obs.media_restart(src), "Gabi-Video starten"):
            self._source("avatar_talk", False)
            return False
        seg["media"], seg["video_at"], seg["avatar"] = src, self.clock(), True
        return True

    def avatar_status(self) -> dict:
        if self.avatar:
            # after a restart the kept (hand-edited) script has no jobs yet: the
            # videos already made for its words are found on disk (never ordered
            # here), so /show says "ready" instead of "voice only" (2026-12-16)
            for sid in self._avatar_segs():
                try:
                    self.avatar.get(self.kind, sid, self.script.get(sid) or "")
                except Exception:
                    pass
        st = self.avatar.status(self.kind) if self.avatar else {}
        # every Gabi segment of this show can get a video picked — also before the
        # script exists (the Abspann writes it only after the race)
        briefs = POST_BRIEF if self.kind == "post" else SEGMENT_BRIEF
        cand = [x for x in (self._avatar_cfg().get("segments") or [])
                if x in briefs and x not in SEGMENT_SOURCES and x != "track"]
        for sid in dict.fromkeys(self._avatar_segs() + cand):
            st.setdefault(sid, {"state": "none", "error": "", "file": None, "saved": False})
        return st

    def _pick_track_video(self) -> bool:
        """Is there a video to play for today's track? Points the media source
        at the track's own file when the video folder has any."""
        vid = (self.cfg.get("sources") or {}).get("track_video")
        if not vid:
            return False
        d = Path(self.cfg.get("track_video_dir") or "")
        if not d.is_absolute():
            d = HERE / d
        has_any, path = find_track_video(d, self.facts.get("strecke") or "", self.facts.get("layout") or "")
        if not has_any:
            return True                       # no per-track videos: the source as it is
        if path is None:
            # the page "Stream vorbereiten" (stream_mode.py) may have put the
            # track's video from the shared Drive into the source: keep it when
            # its file or folder name carries a word of the track (2026-12-17)
            cur = source_track_file(self.obs, vid, self.facts.get("strecke") or "")
            if cur:
                self._note(f"Streckenvideo: {cur} (schon in der Quelle)")
                return True
            self._note(f"Kein Streckenvideo für {self.facts.get('strecke') or 'diese Strecke'} in {d.name}/ – ohne Video")
            return False
        if self._obs(lambda: self.obs.set_media_file(vid, str(path), **MEDIA_ONCE), f"Video-Datei {path.name}"):
            self._note(f"Streckenvideo: {path.name}")
            return True
        return False

    def _pick_zoom_video(self):
        """Streckenort as a MEDIA source: point it at today's zoom-in from
        track_zoom_dir. None = no media source (the map page, as before),
        True = file set, False = no zoom-in for this track (not shown)."""
        name = self._name("track_location")
        if not name:
            return None
        try:
            if self.obs.input_settings(name).get("kind") != "ffmpeg_source":
                return None
        except Exception as e:
            self._note(f"Quelle {name} prüfen: {e}")
            return None
        d = Path(self.cfg.get("track_zoom_dir") or "")
        if not d.is_absolute():
            d = HERE / d
        path = find_zoom_video(d, self.facts.get("strecke") or "", self.facts.get("layout") or "")
        if path is None:
            self._note(f"Kein Zoom-Video für {self.facts.get('strecke') or 'diese Strecke'} in {d} – {name} bleibt aus")
            return False
        if self._obs(lambda: self.obs.set_media_file(name, str(path), **MEDIA_ONCE), f"Zoom-Video {path.name}"):
            self._note(f"Streckenort: {path.name}")
            return True
        return False

    def _play_once(self, name):
        """Loop / restart-on-show off before a clip is played (see MEDIA_ONCE)."""
        self._obs(lambda: self.obs.set_input_settings(name, MEDIA_ONCE), f"Schleife aus {name}")

    def _has(self, key) -> bool:
        """An optional source: configured and (when the scene is known) in it."""
        name = self._name(key)
        return bool(name) and (self._items is None or name in self._items)

    def _name(self, key):
        """OBS source name for a key — matched to the scene without caring about
        upper / lower case or extra spaces ("Tabelle Pro" = "Tabelle PRO")."""
        name = (schedule_source(self.cfg, self.facts) if key == "schedule"
                else (self.cfg.get("sources") or {}).get(key))
        if name and self._items:
            return match_name(name, self._items) or name
        return name

    def _solid_pages(self):
        """The Abspann's result / table sources must show the page that follows
        the class pin — a source still on results.html / champ.html shows the
        mixed field under a PRO / AM segment. Pointed there before the show."""
        for key in SOLID_PAGES:
            name = self._name(key)
            if not (name and any(SEGMENT_SOURCES.get(s) == key for s in self.segments) and self._has(key)):
                continue
            try:
                info = self.obs.input_settings(name)
                fix = solid_fix(key, info["kind"], info["settings"])
                if fix:
                    self.obs.set_input_settings(name, fix)
                    self._note(f"Quelle {name} zeigte nicht die Klassen-Seite – umgestellt auf "
                               + (os.path.basename(fix["local_file"]) if "local_file" in fix else fix["url"]))
            except Exception as e:
                self._note(f"Quelle {name} prüfen: {e}")

    def _seg_class(self, sid):
        """Class pinned while a segment runs. A segment without its own class
        that shares the page with the class segments after it (the race
        summary on the result page) shows the first of those classes — the
        unpinned page is the mixed field."""
        cls = SEGMENT_CLASS.get(sid)
        key = SEGMENT_SOURCES.get(sid)
        if cls is None and key:
            for s in self.segments[self.seg_i + 1:]:
                if SEGMENT_SOURCES.get(s) != key:
                    break
                if SEGMENT_CLASS.get(s):
                    return SEGMENT_CLASS[s]
        return cls

    def _page_views(self, sid):
        """How many pages the last-race page has while `sid` runs: RACE 1,
        RACE 2 (… ) and COMBINED. Only the plain segment of a non-Pro/Am
        round — a pinned class shows the round total only."""
        if sid != "last_race" or self._seg_class(sid):
            return 1
        lr = (self.facts or {}).get("letzte_runde") or {}
        n = len(lr.get("rennen") or [])
        return n + (1 if lr.get("gesamtwertung") and n > 1 else 0)

    def _setup_paging(self, sid, seg):
        views = self._page_views(sid)
        if views < 2 or len(seg["ids"]) < 2:
            return
        self._do_page("first")
        seg["paging"] = {"views": views, "at": 0}

    def _tick_paging(self, seg):
        """Turn the page as the sentences go by: after sentence k of n the
        page shows view floor(k * views / n) — race 1 at the start, the round
        total for the last part."""
        pg = seg.get("paging")
        if not pg:
            return
        n = len(seg["ids"])
        done = sum(1 for i in seg["ids"] if self.speaker.is_done(i))
        want = min(pg["views"] - 1, done * pg["views"] // n)
        while pg["at"] < want:
            pg["at"] += 1
            self._do_page("next")

    def _tick_map(self, seg):
        """Streckenort off once its flight onto the circuit is over (5007
        /location: 2.5 s pause + 7 s flight + 3 s hold) — not up for the
        whole track talk (Thomas 2026-11-19)."""
        if not seg.get("map"):
            return
        age = self.clock() - seg.get("map_at", self.clock())
        if seg.get("map_media"):                 # zoom-in video: off when it has played (60 s at most)
            try:
                done = self.obs.media_status(seg["map_media"])["state"] in (
                    "OBS_MEDIA_STATE_ENDED", "OBS_MEDIA_STATE_STOPPED", "OBS_MEDIA_STATE_ERROR")
            except Exception:
                done = age >= float(self.cfg.get("location_s") or DEFAULT_CONFIG["location_s"])
            if (done and age >= 2) or age >= 60:     # 2 s: the state from its last play is gone
                self._source("track_location", False)
                seg["map"] = False
                self._layout_on(seg)
            return
        if age >= float(self.cfg.get("location_s") or DEFAULT_CONFIG["location_s"]):
            self._source("track_location", False)
            seg["map"] = False
            self._layout_on(seg)

    def _layout_on(self, seg):
        """Streckenführung up after the zoom-in while Gabi still talks about the
        track — not when only the line into the video (or nothing) is left."""
        if seg.get("id") != "track" or not self._has("track_layout"):
            return
        if self._layout_left(seg) <= 0:
            return
        self._source("track_layout", True)
        seg["layout"] = True

    def _layout_left(self, seg) -> int:
        """Sentences still to come during which the layout may be up (the last
        one leads into the video when one follows)."""
        ids = seg.get("ids") or []
        keep = ids[:-1] if seg.get("video_pending") and len(ids) > 1 else ids
        return sum(1 for i in keep if not self.speaker.is_done(i))

    def _tick_layout(self, seg):
        if seg.get("layout") and self._layout_left(seg) <= 0:
            self._source("track_layout", False)
            seg["layout"] = False

    def _do_page(self, cmd):
        try:
            self.page(cmd)
        except Exception as e:
            self._note(f"Seite {cmd}: {e}")

    def _pin(self, cls):
        try:
            self.pin(cls)
        except Exception as e:
            self._note(f"Klasse {cls or 'frei'}: {e}")

    def _source(self, key, visible):
        name = self._name(key)
        if name:
            self._obs(lambda: self.obs.set_visible(self.cfg["scenes"]["moderator"], name, visible),
                      f"{'zeigen' if visible else 'ausblenden'} {name}")

    def _next_segment(self):
        self.seg_i += 1
        if self.seg_i >= len(self.segments):
            self._finish()
            return
        sid = self.segments[self.seg_i]
        text = self.script.get(sid) or ""
        seg = {"id": sid, "ids": [], "started": self.clock(), "media": None}
        # Gabi's idle loop only while nothing else is in the picture (Thomas,
        # 2026-11-19: not behind results / tables / the track pictures)
        self._idle(not (sid in SEGMENT_SOURCES or sid == "track"))
        if sid in SEGMENT_SOURCES:
            self._pin(self._seg_class(sid))
            key = self._src_key(sid)
            if self._shown != key:
                tname = self._table_name(key)
                if tname:
                    cls = self._seg_class(sid)
                    title = TABLE_TITLES.get(key, "") + (f" {cls.upper()}" if cls and TABLE_TITLES.get(key) else "")
                    ok, msg = self.tables.show(tname, title)
                    self._note(f"Tabellen-Szene: {msg}")
                    if ok:
                        self._on_tables = True
                    else:
                        self._source(key, True)
                else:
                    if self._on_tables:
                        self._tables_back()
                    if self._shown:
                        self._source(self._shown, False)
                    self._source(key, True)
                self._shown = key
        if sid == "track" and self._has("track_location"):
            zoom = self._pick_zoom_video()                    # None = map page, True/False = zoom-in video
            if zoom is not False:
                self._source("track_location", True)          # the map / zoom-in while the track is talked about
                seg["map"], seg["map_at"] = True, self.clock()
            if zoom:
                loc = self._name("track_location")
                if self._obs(lambda: self.obs.media_restart(loc), f"Zoom-Video {loc}"):
                    seg["map_media"] = loc
        video_ok = sid == "track" and self._pick_track_video()
        if video_ok and self.cfg.get("video_after_speech", True):
            seg["video_pending"] = self.cfg["sources"]["track_video"]   # started once the text is spoken
        elif video_ok:
            vid = self.cfg["sources"]["track_video"]
            self._play_once(vid)
            self._source("track_video", True)
            if self._obs(lambda: self.obs.media_restart(vid), f"Video {vid}"):
                seg["media"] = vid
        # a page that turns with the talk (RACE 1 -> 2 -> COMBINED): one line per sentence
        per = 1 if (self._page_views(sid) > 1
                    or (sid == "track" and self._has("track_layout"))) else 220
        chunks = [] if self._avatar_play(sid, text, seg) else split_sentences(text, per)
        for ch in chunks:
            seg["ids"].append(self.speaker.say(ch, sid))
        self._setup_paging(sid, seg)
        if sid == "track" and not seg.get("map"):
            self._layout_on(seg)                  # no zoom-in / map: the layout right away
        words = len(text.split())
        # safety net: no voice page listening / audio lost -> move on anyway
        seg["deadline"] = self.clock() + words / WORDS_PER_S * 1.6 + DEADLINE_PAD_S
        self.seg = seg
        self._note(f"Segment {sid}: " + ("Gabi spricht (Video)" if seg.get("avatar") else f"{len(chunks)} Sätze")
                   + (f", Video {seg['media']}" if seg["media"] and not seg.get("avatar") else ""))

    def _tick_segment(self):
        seg = self.seg
        if seg is None:
            return
        spoken = all(self.speaker.is_done(i) for i in seg["ids"])
        self._tick_map(seg)
        self._tick_layout(seg)
        if seg.get("video_pending"):
            if not (spoken or self.clock() > seg["deadline"]):
                return
            if not spoken:
                self._note(f"Segment {seg['id']}: Stimme nicht fertig gemeldet – Video startet")
                self.speaker.cancel(seg["ids"])
            vid, seg["video_pending"] = seg["video_pending"], None
            if seg.get("map"):
                self._source("track_location", False)
                seg["map"] = False
            if seg.get("layout"):
                self._source("track_layout", False)
                seg["layout"] = False
            self._play_once(vid)
            self._source("track_video", True)
            if self._obs(lambda: self.obs.media_restart(vid), f"Video {vid}"):
                seg["media"], seg["video_at"] = vid, self.clock()
                self._note(f"Video {vid} läuft")
            seg["deadline"] = self.clock() + DEADLINE_PAD_S
            return
        self._tick_paging(seg)
        self._tick_map(seg)
        media_done = True
        if seg["media"]:
            try:
                st = self.obs.media_status(seg["media"])
                settled = self.clock() - seg.get("video_at", seg["started"]) > 1.5   # not the old state of a fresh restart
                media_done = st["state"] in ("OBS_MEDIA_STATE_ENDED", "OBS_MEDIA_STATE_STOPPED",
                                             "OBS_MEDIA_STATE_ERROR", "OBS_MEDIA_STATE_NONE") and settled
                # the clip started over (Loop still on in OBS): it has played once — done
                cur = st.get("cursor_s")
                if cur is not None and settled:
                    if cur < seg.get("cursor_max", 0.0) - 1.0:
                        media_done = True
                    seg["cursor_max"] = max(seg.get("cursor_max", 0.0), cur)
                if st.get("duration_s") and self.clock() - seg.get("video_at", seg["started"]) > st["duration_s"] + 3:
                    media_done = True
            except Exception:
                media_done = True
        late = self.clock() > seg["deadline"] and (not seg["media"] or media_done)
        if (spoken and media_done) or late:
            if late and not spoken:
                self._note(f"Segment {seg['id']}: Stimme nicht fertig gemeldet – weiter")
                self.speaker.cancel(seg["ids"])
            self._end_segment()
            self._next_segment()

    def _end_segment(self):
        seg = self.seg
        if not seg:
            return
        if seg["id"] in SEGMENT_SOURCES:
            src = self._src_key(seg["id"])
            nxt = self.segments[self.seg_i + 1] if 0 <= self.seg_i + 1 < len(self.segments) else None
            if not (self.state == "running" and nxt in SEGMENT_SOURCES
                    and self._src_key(nxt) == src):        # one shared page PRO -> AM: stays up
                if self._on_tables:
                    # the next page on the table scene too: it swaps under the card
                    if not (self.state == "running" and nxt in SEGMENT_SOURCES
                            and self._table_name(self._src_key(nxt))):
                        self._tables_back()
                else:
                    self._source(src, False)
                self._shown = None
                self._pin(None)
        if seg.get("map"):
            self._source("track_location", False)
        if seg.get("layout"):
            self._source("track_layout", False)
        if seg.get("avatar"):                   # Gabi back to the idle loop underneath
            self._obs(lambda: self.obs.media_stop(seg["media"]), "Gabi-Video stoppen")
            self._source("avatar_talk", False)
            self.seg = None
            return
        if seg["media"]:
            self._obs(lambda: self.obs.media_stop(seg["media"]), "Video stoppen")
            self._source("track_video", False)
        self.seg = None

    def _idle(self, on):
        """Show / hide the "Gabi Ruhe" loop (only if the scene has it), once per change."""
        if getattr(self, "_items", None) is None or not self._has("avatar_idle"):
            return
        if getattr(self, "_idle_on", None) is on:
            return
        self._idle_on = on
        self._source("avatar_idle", on)

    def _finish(self):
        self._idle(True)                            # the studio is not left empty
        if self.kind == "post" and (self.facts or {}).get("zwischenstand"):
            # between two races: back to the race, REGIE on again
            self._obs(lambda: self.obs.set_scene(self.cfg["scenes"]["iracing"]), "Szene iRacing")
            try:
                self.director_on()
                self._note("REGIE an")
            except Exception as e:
                self.last_error = f"REGIE: {e}"
            self.state = "done"
            self.seg = None
            self._note("Zwischenstand fertig – weiter mit dem nächsten Rennen")
            return
        if self.kind == "post":                     # Abspann: no hand-over, no REGIE
            end = self.cfg.get("post_end_scene")
            if end:
                self._obs(lambda: self.obs.set_scene(end), f"Szene {end}")
            self.state = "done"
            self.seg = None
            self._note("Abspann fertig")
            return
        self._obs(lambda: self.obs.set_scene(self.cfg["scenes"]["iracing"]), "Szene iRacing")
        if self.cfg.get("director_after"):
            try:
                self.director_on()
                self._note("REGIE an")
            except Exception as e:
                self.last_error = f"REGIE: {e}"
        self.state = "done"
        self.seg = None
        self._note("Übergabe an iRacing")
