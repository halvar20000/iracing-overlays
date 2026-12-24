"""CLS event format ("Fahrplan", league-manager v2.91, round-info
rounds[] / nextRound .eventFormat) for the stream tools: one German line
for the launcher wizard and the AI show, the qualifying split for the
commentary. Pure, no network.

eventFormat = {sessionStart "HH:MM", practiceMin, quali {minutes, type
lone|open, split [{label, minutes}]}, warmupMin, races [{name, minutes,
laps, grid quali|quali_invert|previous|previous_invert, invertTop}], notes}
"""
from __future__ import annotations


def format_text(fmt: dict | None) -> str:
    """CLS event format (round-info eventFormat) as one German line:
    "Start 19:00 · 56 min Training · 10 min Lone-Quali · Heat 1 20 min + Feature
    20 min (Top 10 gedreht)". "" when CLS has none."""
    if not isinstance(fmt, dict):
        return ""
    parts = []
    if fmt.get("sessionStart"):
        parts.append(f"Start {fmt['sessionStart']}")
    if fmt.get("practiceMin"):
        parts.append(f"{fmt['practiceMin']} min Training")
    q = fmt.get("quali") or {}
    if q:
        kind = "Open-Quali" if q.get("type") == "open" else "Lone-Quali"
        split = " · ".join(f"{x.get('label')} {x.get('minutes')}" for x in q.get("split") or [])
        parts.append((f"{q['minutes']} min " if q.get("minutes") else "") + kind + (f" ({split})" if split else ""))
    if fmt.get("warmupMin"):
        parts.append(f"{fmt['warmupMin']} min Warm-up")
    races = []
    for r in fmt.get("races") or []:
        t = r.get("name") or "Rennen"
        if r.get("minutes"):
            t += f" {r['minutes']} min"
        elif r.get("laps"):
            t += f" {r['laps']} Runden"
        g = r.get("grid")
        if g in ("quali_invert", "previous_invert") and r.get("invertTop"):
            t += f" (Top {r['invertTop']} gedreht)"
        elif g == "previous":
            t += " (Startreihenfolge = Ergebnis davor)"
        races.append(t)
    if races:
        parts.append(" + ".join(races))
    return " · ".join(parts)


def quali_split(fmt: dict | None) -> dict | None:
    """The quali split as race_commentator.QUALI_FORMATS has it, from CLS
    (two parts at least): {split_min, first, second, text}."""
    q = (fmt or {}).get("quali") if isinstance(fmt, dict) else None
    sp = [x for x in ((q or {}).get("split") or []) if x.get("label") and x.get("minutes")]
    if len(sp) < 2:
        return None
    a, b = sp[0], sp[1]
    return {"split_min": int(a["minutes"]), "first": str(a["label"]), "second": str(b["label"]),
            "text": f"Im Qualifying gehören die ersten {a['minutes']} Minuten den {a['label']}-Fahrern, "
                    f"die letzten {b['minutes']} Minuten den {b['label']}-Fahrern."}


def races_in(fmt: dict | None) -> int:
    """Races per round according to the format (0 = unknown)."""
    return len((fmt or {}).get("races") or []) if isinstance(fmt, dict) else 0
