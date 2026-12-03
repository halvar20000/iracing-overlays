"""Gabi videos chosen by hand hold for ONE day (avatar_sync, 2026-12-03).

Combined Cup Snetterton 02.12.: the Abspann still had a goodbye of the 19.11.
chosen, so no goodbye was ordered (and the old one would have played). Run:
    python test_avatar_picks.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import avatar_sync as A  # noqa: E402

FAILS = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {info}"))
    if not ok:
        FAILS.append(name)


tmp = Path(tempfile.mkdtemp())
try:
    for f in ("post_goodbye_old.mp4", "pre_intro_new.mp4"):
        (tmp / f).write_bytes(b"x" * 100)

    def fake_lipsync(*a, **k):
        raise RuntimeError("no orders in this test")

    r = A.AvatarRenderer(voice=None, lipsync_fn=fake_lipsync, out_dir=tmp)
    r.max_per_day = 0
    day = {"d": "2026-11-19"}
    r.today = lambda: day["d"]

    # 1. a pick made today holds today
    check("pick ok", r.pick("post", "goodbye", "post_goodbye_old.mp4") is None)
    check("picked today", r.picked("post", "goodbye") == tmp / "post_goodbye_old.mp4")
    check("stored with its day", json.loads((tmp / "picks.json").read_text())["post:goodbye"]
          == {"file": "post_goodbye_old.mp4", "day": "2026-11-19"})
    r.ensure("post", "goodbye", "Tschüss!")
    j = r.jobs.get(("post", "goodbye"))
    check("today: the pick, no order", j and j.get("picked") and j["state"] == "ready", j)
    check("today: get() = the pick", r.get("post", "goodbye", "Tschüss!") == tmp / "post_goodbye_old.mp4")
    check("today: status shows the pick", r.status("post").get("goodbye", {}).get("pick") == "post_goodbye_old.mp4")

    # 2. the next race day: the old pick is gone, the text decides again
    day["d"] = "2026-12-02"
    check("next day: picked() None", r.picked("post", "goodbye") is None)
    check("next day: get() not the old file", r.get("post", "goodbye", "Tschüss!") is None)
    check("next day: no pick in status", "pick" not in r.status("post").get("goodbye", {}),
          r.status("post"))
    r.ensure("post", "goodbye", "Bis zum nächsten Mal!")
    j = r.jobs.get(("post", "goodbye"))
    check("next day: ensure orders a video for the new text",
          j and not j.get("picked") and j["text"] == "Bis zum nächsten Mal!" and j["state"] in ("queued", "rendering", "failed"),
          j)

    # 3. picking again on the new day drops the expired entries from the file
    check("pick today", r.pick("pre", "intro", "pre_intro_new.mp4") is None)
    raw = json.loads((tmp / "picks.json").read_text())
    check("file holds only today's picks", raw == {"pre:intro": {"file": "pre_intro_new.mp4", "day": "2026-12-02"}}, raw)
    check("back to automatic", r.pick("pre", "intro", "") is None and r.picked("pre", "intro") is None)

    # 4. the old plain-name format (picks.json before today) = automatic
    (tmp / "picks.json").write_text(json.dumps({"post:goodbye": "post_goodbye_old.mp4"}))
    r2 = A.AvatarRenderer(voice=None, lipsync_fn=fake_lipsync, out_dir=tmp)
    r2.today = lambda: "2026-12-03"
    check("old format ignored", r2.picked("post", "goodbye") is None and r2.status("post") == {}, r2.status("post"))

    # 5. a missing file is never picked
    check("unknown file refused", r.pick("pre", "outro", "nope.mp4") is not None)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAIL'}")
sys.exit(1 if FAILS else 0)
