"""
CLS Pro/Am roster — which driver of the running WCT GT3 season is PRO / AM
--------------------------------------------------------------------------
Shared by the standings tower (5005) and the driver card (5017). Both show
a small coloured bar in front of the driver name: red = PRO, green = AM.

Source: the league-manager's public overlay API (the same one the
championship overlay uses):

    GET https://league.simracing-hub.com/api/overlay/standings?league=cas-gt3-wct

Every standings row carries `proAmClass` ("PRO" / "AM") and the linked
`iracingMemberId`, which joins to DriverInfo.Drivers[].UserID. Matching is
by customer ID only — names are never used. Without a `season` param the
API returns the league's current season, so a new season is picked up
automatically.

"Only for WCT GT3": the roster is always fetched, but the bars are only
shown when the session actually IS a WCT session. Mode "auto" (default)
decides that from the field: at least half of the drivers in the session
(and at least MIN_MATCHES of them) must be on the WCT roster. A WCT driver
turning up in a PCCD or IEC race therefore gets no bar. Override with
`"mode": "on"` / `"off"` in proam_config.json.

The last good roster is cached to proam_cache.json, so the bars still work
if the stream PC has no internet at race start. Fetch uses urllib (stdlib)
so neither overlay gains a dependency.

Side job: the registration COUNTRY of every driver in every CLS league's
current season (`country(user_id)`), the fallback source for the flag
column when a driver has no iRacing flair set (see country_flags.py).
Cached in proam_countries.json.
"""

import json
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

SCRIPT_DIR  = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_DIR / "proam_config.json"
CACHE_PATH  = SCRIPT_DIR / "proam_cache.json"
COUNTRY_CACHE_PATH = SCRIPT_DIR / "proam_countries.json"
TEAM_CACHE_PATH = SCRIPT_DIR / "proam_teams.json"
ROSTER_CACHE_PATH = SCRIPT_DIR / "proam_team_rosters.json"

DEFAULT_CONFIG = {
    "api_base":        "https://league.simracing-hub.com",
    "league_slug":     "cas-gt3-wct",
    "season_id":       None,    # None -> the API picks the league's current season
    "mode":            "auto",  # auto | on | off
    "refresh_seconds": 300,     # roster changes rarely; 5 min is plenty
}

MIN_MATCHES     = 3     # auto mode: never switch on for one or two stray drivers
MIN_MATCH_SHARE = 0.5   # auto mode: share of the field that must be on the roster
RETRY_SECONDS   = 30    # after a failed fetch
ACTIVE_TTL_S    = 600   # how long the league's ACTIVE season id is trusted
UNRATED         = "UNRATED"   # WCT field, but CLS has no PRO / AM for him


def _load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception as e:
            print(f"[proam] Could not read {CONFIG_PATH.name}: {e}")
    return cfg


class ProAmRoster:
    """Background-refreshed map iRacing customer ID -> "PRO" / "AM"."""

    def __init__(self):
        self._cfg = _load_config()
        self._lock = threading.Lock()
        self._classes: dict[int, str] = {}
        self._season = ""
        self._active = None          # (slug, fetched_at, season id | None)
        self._last_ok = 0.0
        self._error: str | None = None
        self._countries: dict[int, str] = {}
        self._load_cache()
        try:
            if COUNTRY_CACHE_PATH.exists():
                raw = json.loads(COUNTRY_CACHE_PATH.read_text(encoding="utf-8"))
                self._countries = {int(k): v for k, v in raw.items()}
        except Exception as e:
            print(f"[proam] Could not read {COUNTRY_CACHE_PATH.name}: {e}")
        # CLS team per league: {league slug: {iracing id: team name}}
        self._teams: dict[str, dict[int, str]] = {}
        try:
            if TEAM_CACHE_PATH.exists():
                raw = json.loads(TEAM_CACHE_PATH.read_text(encoding="utf-8"))
                self._teams = {lg: {int(k): v for k, v in m.items()} for lg, m in raw.items()}
        except Exception as e:
            print(f"[proam] Could not read {TEAM_CACHE_PATH.name}: {e}")
        # Registered drivers per team: {league slug: {team: [{id, name, country}]}}
        self._rosters: dict[str, dict[str, list]] = {}
        try:
            if ROSTER_CACHE_PATH.exists():
                self._rosters = json.loads(ROSTER_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[proam] Could not read {ROSTER_CACHE_PATH.name}: {e}")

    # -- public -----------------------------------------------------------
    def start(self) -> None:
        # Always runs: even with the Pro/Am bars off, the country lookup
        # for the flag column still needs the CLS rosters.
        if (self._cfg.get("mode") or "auto").lower() == "off":
            print("[proam] mode=off — Pro/Am bars disabled")
        threading.Thread(target=self._run, daemon=True).start()

    def country(self, user_id) -> "str | None":
        """ISO alpha-2 code ('DE') of the driver's CLS registration."""
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        with self._lock:
            return self._countries.get(uid)

    def _field_league(self, field_ids) -> "str | None":
        """The league whose team list holds the most drivers of this field
        (at least 3). Call with the lock held."""
        ids = set()
        for u in field_ids:
            try:
                ids.add(int(u))
            except (TypeError, ValueError):
                pass
        best, hits = None, 2
        for slug, m in self._teams.items():
            n = sum(1 for u in ids if u in m)
            if n > hits:
                best, hits = slug, n
        return best

    def team(self, user_id, field_ids) -> "str | None":
        """CLS team of a driver (2026-10-27, driver card): taken from the
        league whose roster holds the most drivers of this field (needs at
        least 3), so a driver racing in two leagues shows the right team."""
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        with self._lock:
            slug = self._field_league(field_ids)
            return self._teams[slug].get(uid) if slug else None

    def team_members(self, user_id, field_ids) -> list:
        """Everyone registered in CLS for this driver's team, the driver
        included: [{id, name, country}]. [] = no field league / no team."""
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return []
        with self._lock:
            slug = self._field_league(field_ids)
            team = self._teams[slug].get(uid) if slug else None
            if not team:
                return []
            return [dict(m) for m in self._rosters.get(slug, {}).get(team, [])]

    def lookup(self, user_id) -> "str | None":
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        with self._lock:
            return self._classes.get(uid)

    def lookup_field(self, user_id, active: bool) -> "str | None":
        """Class for a driver in the session: "PRO" / "AM"; in a WCT field
        (active) a driver CLS has no class for = "UNRATED" (black bar,
        2026-10-27: a driver not yet rated races in WCT); else None."""
        if not active:
            return None
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        if uid <= 0:
            return None
        return self.lookup(uid) or UNRATED

    def active_for(self, user_ids) -> bool:
        """Should the bars be shown for a session with these drivers?"""
        mode = (self._cfg.get("mode") or "auto").lower()
        if mode == "off":
            return False
        if mode == "on":
            return True
        ids = []
        for u in user_ids:
            try:
                ids.append(int(u))
            except (TypeError, ValueError):
                pass
        if not ids:
            return False
        with self._lock:
            hits = sum(1 for u in ids if u in self._classes)
        return hits >= MIN_MATCHES and hits >= MIN_MATCH_SHARE * len(ids)

    def status(self) -> dict:
        with self._lock:
            return {
                "league":  self._cfg.get("league_slug"),
                "season":  self._season,
                "mode":    self._cfg.get("mode"),
                "drivers": len(self._classes),
                "pro":     sum(1 for c in self._classes.values() if c == "PRO"),
                "am":      sum(1 for c in self._classes.values() if c == "AM"),
                "last_ok": self._last_ok,
                "error":   self._error,
            }

    # -- internals --------------------------------------------------------
    def _run(self) -> None:
        while True:
            try:
                self._fetch_countries()
            except Exception as e:
                print(f"[proam] Country fetch failed: {type(e).__name__}: {e}")
            try:
                self._fetch()
                wait = float(self._cfg.get("refresh_seconds") or 300)
            except Exception as e:
                with self._lock:
                    self._error = f"{type(e).__name__}: {e}"
                print(f"[proam] Fetch failed: {self._error}")
                wait = RETRY_SECONDS
            time.sleep(wait)

    def _get_json(self, path: str, params: dict | None = None) -> dict:
        base = (self._cfg.get("api_base") or DEFAULT_CONFIG["api_base"]).rstrip("/")
        url = f"{base}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
        req = urllib.request.Request(url, headers={"User-Agent": "iracing-overlays"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    def _active_season(self, slug: str) -> str | None:
        """The league's single ACTIVE season (cached ACTIVE_TTL_S). Without a
        season CLS answers with the NEWEST one - on 2026-12-01 (WCT R11
        Sebring) that was the 15th, still in registration with 13 drivers
        (2 PRO): everyone else of the field showed as not rated (black).
        None / several ACTIVE = leave it to CLS as before."""
        hit = self._active
        if hit and hit[0] == slug and time.time() - hit[1] < ACTIVE_TTL_S:
            return hit[2]
        try:
            leagues = self._get_json("/api/overlay/leagues").get("leagues") or []
        except Exception as e:
            print(f"[proam] active season lookup failed: {type(e).__name__}: {e}")
            return hit[2] if hit and hit[0] == slug else None
        sid = None
        for lg in leagues:
            if lg.get("slug") == slug:
                act = [x for x in lg.get("seasons") or []
                       if str(x.get("status") or "").upper() == "ACTIVE"]
                # no ACTIVE season: the single listed (running) one - WCT
                # keeps a new season on OPEN_REGISTRATION almost all season
                # (15th, 22.12.2026: CLS default gave the completed 14th)
                runs = lg.get("seasons") or []
                if not act and len(runs) == 1:
                    act = runs
                sid = act[0].get("id") if len(act) == 1 else None
                break
        self._active = (slug, time.time(), sid)
        return sid

    def _fetch_countries(self) -> None:
        """Registration country of every driver in every league's current
        season(s) — the fallback for drivers without an iRacing flair."""
        leagues = self._get_json("/api/overlay/leagues").get("leagues") or []
        found: dict[int, str] = {}
        teams: dict[str, dict[int, str]] = {}
        rosters: dict[str, dict[str, list]] = {}
        for lg in leagues:
            for season in lg.get("seasons") or []:
                body = self._get_json("/api/overlay/standings",
                                      {"league": lg.get("slug"), "season": season.get("id")})
                for row in body.get("standings") or []:
                    cc = (row.get("countryCode") or "").strip()
                    try:
                        uid = int(row.get("iracingMemberId"))
                    except (TypeError, ValueError):
                        continue
                    if cc and uid not in found:
                        found[uid] = cc
                    tn = (row.get("teamName") or "").strip()
                    if tn:
                        slug = lg.get("slug") or ""
                        league_teams = teams.setdefault(slug, {})
                        if uid not in league_teams:
                            league_teams[uid] = tn
                            if not row.get("retiredAt") and not row.get("excludedAt"):
                                rosters.setdefault(slug, {}).setdefault(tn, []).append(
                                    {"id": uid, "name": (row.get("name") or "").strip(), "country": cc})
        if teams:
            with self._lock:
                tchanged = teams != self._teams
                self._teams = teams
            if tchanged:
                try:
                    TEAM_CACHE_PATH.write_text(json.dumps(teams), encoding="utf-8")
                except Exception as e:
                    print(f"[proam] Could not write {TEAM_CACHE_PATH.name}: {e}")
            with self._lock:
                rchanged = rosters != self._rosters
                self._rosters = rosters
            if rchanged:
                try:
                    ROSTER_CACHE_PATH.write_text(json.dumps(rosters), encoding="utf-8")
                except Exception as e:
                    print(f"[proam] Could not write {ROSTER_CACHE_PATH.name}: {e}")
        if not found:
            return
        with self._lock:
            changed = found != self._countries
            self._countries = found
        if changed:
            print(f"[proam] Countries for {len(found)} CLS drivers")
            try:
                COUNTRY_CACHE_PATH.write_text(json.dumps(found), encoding="utf-8")
            except Exception as e:
                print(f"[proam] Could not write {COUNTRY_CACHE_PATH.name}: {e}")

    def _fetch(self) -> None:
        cfg = self._cfg
        params = {"league": cfg.get("league_slug") or "cas-gt3-wct"}
        sid = cfg.get("season_id") or self._active_season(params["league"])
        if sid:
            params["season"] = sid
        url = (f"{(cfg.get('api_base') or DEFAULT_CONFIG['api_base']).rstrip('/')}"
               f"/api/overlay/standings?{urllib.parse.urlencode(params)}")
        req = urllib.request.Request(url, headers={"User-Agent": "iracing-overlays"})
        with urllib.request.urlopen(req, timeout=10) as r:
            body = json.loads(r.read().decode("utf-8"))
        if not body.get("ok"):
            raise RuntimeError(body.get("error") or "API returned ok=false")
        classes = self._parse(body)
        season = (body.get("season") or {}).get("name") or ""
        changed = False
        with self._lock:
            changed = classes != self._classes or season != self._season
            self._classes = classes
            self._season = season
            self._last_ok = time.time()
            self._error = None
        if changed:
            pro = sum(1 for c in classes.values() if c == "PRO")
            print(f"[proam] {season}: {pro} PRO / {len(classes) - pro} AM")
            try:
                CACHE_PATH.write_text(json.dumps(body), encoding="utf-8")
            except Exception as e:
                print(f"[proam] Could not write {CACHE_PATH.name}: {e}")

    @staticmethod
    def _parse(body: dict) -> dict:
        out = {}
        for s in body.get("standings") or []:
            cls = (s.get("proAmClass") or "").upper()
            if cls not in ("PRO", "AM"):
                continue
            try:
                out[int(s.get("iracingMemberId"))] = cls
            except (TypeError, ValueError):
                continue
        return out

    def _load_cache(self) -> None:
        if not CACHE_PATH.exists():
            return
        try:
            body = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
            league = (body.get("league") or {}).get("slug")
            if league and league != self._cfg.get("league_slug"):
                return   # cache from a different league config — ignore
            self._classes = self._parse(body)
            self._season = (body.get("season") or {}).get("name") or ""
            print(f"[proam] Cached roster: {self._season} "
                  f"({len(self._classes)} drivers)")
        except Exception as e:
            print(f"[proam] Could not read {CACHE_PATH.name}: {e}")
