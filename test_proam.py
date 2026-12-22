"""Offline-ish checks for cls_proam.ProAmRoster (Pro/Am bars, WCT GT3).

Runs against a canned API body; pass --live to also hit the real CLS API.
"""
import sys
import cls_proam
from cls_proam import ProAmRoster

ok = fail = 0
def check(name, cond):
    global ok, fail
    print(("PASS " if cond else "FAIL ") + name)
    ok += bool(cond); fail += (not cond)

body = {"ok": True, "league": {"slug": "cas-gt3-wct"},
        "season": {"name": "GT3 WCT 14th Season"},
        "standings": [
            {"iracingMemberId": "100", "proAmClass": "PRO"},
            {"iracingMemberId": "101", "proAmClass": "AM"},
            {"iracingMemberId": "102", "proAmClass": "am"},
            {"iracingMemberId": "103", "proAmClass": None},
            {"iracingMemberId": None,  "proAmClass": "PRO"},
            {"iracingMemberId": "104", "proAmClass": "PRO"},
        ]}

cls_proam.CACHE_PATH = cls_proam.Path("/nonexistent/proam_cache.json")
r = ProAmRoster()
r._cfg["mode"] = "auto"
r._classes = ProAmRoster._parse(body)

check("PRO lookup (int / str id)", r.lookup(100) == "PRO" and r.lookup("100") == "PRO")
check("AM lookup, case-insensitive", r.lookup(101) == "AM" and r.lookup(102) == "AM")
check("no class -> None", r.lookup(103) is None)
check("unknown / bad id -> None", r.lookup(999) is None and r.lookup(None) is None)
check("auto: WCT field -> on", r.active_for([100, 101, 102, 104, 900]))
check("auto: 2 WCT drivers in a PCCD field -> off", not r.active_for([100, 101] + list(range(900, 920))))
check("auto: under half -> off", not r.active_for([100, 101, 102, 900, 901, 902, 903]))
check("auto: empty field -> off", not r.active_for([]))
check("WCT field: no class in CLS -> UNRATED (black bar)",
      r.lookup_field(103, True) == "UNRATED" and r.lookup_field(999, True) == "UNRATED")
check("WCT field: PRO / AM stay", r.lookup_field(100, True) == "PRO"
      and r.lookup_field(101, True) == "AM")
check("not a WCT field -> None for everybody", r.lookup_field(103, False) is None
      and r.lookup_field(100, False) is None)
check("no / bad id (pace car -1) -> None", r.lookup_field(-1, True) is None
      and r.lookup_field(None, True) is None)
r._cfg["mode"] = "on";  check("mode on -> always", r.active_for([900]))
r._cfg["mode"] = "off"; check("mode off -> never", not r.active_for([100, 101, 102]))

# 2026-12-01 WCT R11 Sebring: no season set -> CLS gave the NEWEST season
# (15th, in registration, 2 PRO) and the field showed black. Now the ACTIVE one.
import cls_proam, io
def fake_api(leagues, asked):
    def urlopen(req, timeout=10):
        url = req.full_url if hasattr(req, "full_url") else req
        asked.append(url)
        if "/api/overlay/leagues" in url:
            body = {"leagues": leagues}
        else:
            sid = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("season", [""])[0]
            body = {"ok": True, "season": {"name": sid or "NEWEST"},
                    "standings": [{"iracingMemberId": 1, "proAmClass": "PRO"}]}
        return io.BytesIO(json.dumps(body).encode())
    return urlopen
import urllib.parse, urllib.request, json
real = urllib.request.urlopen
WCT = [{"slug": "cas-gt3-wct", "seasons": [{"id": "s15", "status": "OPEN_REGISTRATION"},
                                          {"id": "s14", "status": "ACTIVE"}]}]
asked = []; urllib.request.urlopen = fake_api(WCT, asked)
try:
    r2 = ProAmRoster(); r2._fetch()
    check("no season set -> the ACTIVE season (14th), not the newest",
          r2.status().get("season") == "s14" or r2._season == "s14")
    n = len(asked); r2._fetch()
    check("active season cached (no second leagues call)",
          sum("/leagues" in u for u in asked[n:]) == 0)
    r3 = ProAmRoster(); r3._cfg["season_id"] = "pinned"; asked.clear(); r3._fetch()
    check("configured season wins, no lookup", r3._season == "pinned"
          and not any("/leagues" in u for u in asked))
    two = [{"slug": "cas-gt3-wct", "seasons": [{"id": "a", "status": "ACTIVE"},
                                              {"id": "b", "status": "ACTIVE"}]}]
    urllib.request.urlopen = fake_api(two, [])
    r4 = ProAmRoster(); r4._fetch()
    check("two ACTIVE seasons -> CLS decides (no season param)", r4._season == "NEWEST")
    # 22.12.2026: 14th COMPLETED (not listed), 15th OPEN_REGISTRATION all season
    one = [{"slug": "cas-gt3-wct", "seasons": [{"id": "s15", "status": "OPEN_REGISTRATION"}]}]
    urllib.request.urlopen = fake_api(one, [])
    r5 = ProAmRoster(); r5._fetch()
    check("no ACTIVE, one running season -> that one (15th in registration)",
          r5._season == "s15")
finally:
    urllib.request.urlopen = real

if "--live" in sys.argv:
    r = ProAmRoster(); r._cfg["mode"] = "auto"
    r._fetch()
    st = r.status()
    print("live:", st)
    check("live roster has PRO and AM drivers", st["pro"] > 0 and st["am"] > 0)
    check("live: a running WCT season (ACTIVE, else the only listed one)",
          "14th" not in (r._season or ""))

print(f"\n{ok}/{ok + fail} passed")
sys.exit(1 if fail else 0)
