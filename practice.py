"""
Practice: picks the blends worth drilling from what went wrong in recent sets, and keeps score of each try.

A try is clean when the controller saw a real blend without the basses fighting. Without a controller, the DJ says so.
"""

from __future__ import annotations

from datetime import datetime, timedelta

RECENT_SETS = 10
DRILLS = 5
CLEAN_MIN_SEC = 12  # shorter is a cut, not a blend
CLEAN_MAX_BASS_SEC = 2
NAILED = 3  # clean tries in a row
MAX_TEMPO_PCT = 8.0  # further apart than this is a cut, whatever you practise
HEAVY_BASS_SEC = 5

# A goal in focus moves the drills that serve it up the list.
GOAL_HELPS = {"bass_clash_sec": "bass", "no_eq_blends": "bass", "gaps": "timing", "played_out_pct": "timing"}


def is_clean(duration_sec: float | None, bass_overlap_sec: float | None) -> bool:
    return (duration_sec or 0) >= CLEAN_MIN_SEC and (bass_overlap_sec or 0) <= CLEAN_MAX_BASS_SEC


def progress(attempts: list[dict]) -> dict:
    """attempts: one blend's tries, oldest first."""
    streak = 0
    for a in reversed(attempts):
        if not a["ok"]:
            break
        streak += 1
    return {"tries": len(attempts), "clean": sum(1 for a in attempts if a["ok"]), "streak": streak,
            "nailed": streak >= NAILED, "last": [bool(a["ok"]) for a in attempts[-8:]]}


def _problem(t: dict) -> tuple[float, str, str] | None:
    """The worst thing about a blend that practice can fix: (how much it matters, what kind, in words)."""
    found = []
    if t.get("rating") == -1:
        found.append((100, "blend", "You said this one didn't work."))
    bass = (t.get("controller") or {}).get("bass_overlap_sec") or 0
    if bass >= HEAVY_BASS_SEC:
        found.append((50 + min(bass, 30), "bass", f"Both basses were up for {round(bass)} seconds."))
    if (t.get("audio") or {}).get("beat_drift") == "drift":
        found.append((45, "blend", "The beats drifted apart in the recording."))
    if "gap" in t["flags"]:
        found.append((30, "timing", "This one came in after the last track should have ended."))
    elif "played_out" in t["flags"]:
        found.append((15, "timing", "The last track had almost run out before this came in."))
    return max(found) if found else None


def drills(details: list[dict], signature: list[dict], attempts: dict[tuple, list[dict]], focus: str | None = None) -> list[dict]:
    """The blends to work on, most useful first. details: recent sets, newest first, with ratings, controller and
    recording data attached. signature: blends played more than once, for when little has gone wrong."""
    best: dict[tuple, dict] = {}
    for age, d in enumerate(details[:RECENT_SETS]):
        for t in d["transitions"]:
            pair = (t["from"]["id"], t["to"]["id"])
            pct = t.get("bpm_delta_pct")
            if pair[0] == pair[1] or pair in best or (pct is not None and abs(pct) > MAX_TEMPO_PCT):
                continue  # the newest time it was played is the one that counts
            problem = _problem(t)
            if not problem:
                best[pair] = {}
                continue
            weight, kind, why = problem
            if focus and GOAL_HELPS.get(focus) == kind:
                weight += 30
                why += " It helps your focus goal too."
            best[pair] = {"from_id": pair[0], "to_id": pair[1], "why": why, "kind": kind, "weight": weight - 2 * age,
                          "session_id": d["id"], "date": d["started_at"][:10]}
    picked = sorted((b for b in best.values() if b), key=lambda b: -b["weight"])
    for s in signature:
        pair = (s["from"]["id"], s["to"]["id"])
        bpms = s["from"].get("bpm"), s["to"].get("bpm")
        if pair[0] == pair[1] or best.get(pair) or not all(bpms) or abs(bpms[1] / bpms[0] - 1) * 100 > MAX_TEMPO_PCT:
            continue
        picked.append({"from_id": pair[0], "to_id": pair[1], "kind": "signature", "weight": 0, "session_id": None,
                       "date": None, "why": f"You've played this blend {s['count']} times. Make it one you never miss."})
    out = []
    for b in picked:
        b["progress"] = progress(attempts.get((b["from_id"], b["to_id"]), []))
        out.append(b)
    out.sort(key=lambda b: b["progress"]["nailed"])  # what you've nailed goes to the end, and so off the list
    return out[:DRILLS]


def _median(values: list[float]) -> float | None:
    v = sorted(values)
    return None if not v else v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2


def summary(attempts: list[dict], now: datetime | None = None) -> dict:
    """This week against the week before."""
    now = now or datetime.now()

    def week(start: datetime, end: datetime) -> dict:
        lo, hi = start.timestamp() * 1000, end.timestamp() * 1000
        rows = [a for a in attempts if lo <= a["ts"] < hi]
        bass = _median([a["bass_overlap_sec"] for a in rows if a["bass_overlap_sec"] is not None])
        return {"tries": len(rows), "clean": sum(1 for a in rows if a["ok"]),
                "clean_pct": round(100 * sum(1 for a in rows if a["ok"]) / len(rows)) if rows else None,
                "bass_sec": round(bass, 1) if bass is not None else None,
                "days": len({datetime.fromtimestamp(a["ts"] / 1000).date() for a in rows})}

    return {"this_week": week(now - timedelta(days=7), now + timedelta(minutes=5)),
            "last_week": week(now - timedelta(days=14), now - timedelta(days=7)), "total": len(attempts)}
