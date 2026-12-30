"""
What to play next: the scoring behind Live's suggestions and the set planner, and how it learns a DJ's own picks.

- LibraryArrays holds the library as columns, so scoring every track is a few array operations rather than a loop.
- base_scores() is the standard score: tempo, key, genre and what you've played together before.
- learn() replays your past sets. For every track you chose from your library it asks what the scorer would have put
  first, using only what was known at that moment, and fits small corrections to the standard score. It then checks
  itself: each recent set is scored with corrections fitted on earlier sets only, and the corrections are used only if
  your real next track made the list more often with them than without.

Everything here runs on this computer, on the rekordbox history already loaded.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

SHOWN = 8  # suggestions Live shows: a pick outside these is one you'd never have seen
CLOSE_TEMPO_PCT = 8
MIN_CLOSE_MATCHES = 3  # with fewer tracks this close in tempo, rank everything rather than show an empty list

FEATURES = ("standard score", "tempo gap", "easy blend", "played after it", "in the same sets", "how often played",
            "same artist", "years apart", "same source", "energy gap", "added together")
START = np.array([1.0] + [0.0] * (len(FEATURES) - 1))  # no history: exactly the standard score
SCALE = 10.0  # standard-score points per unit, so the corrections stay small numbers
STIFFNESS = 6.0  # how strongly corrections are pulled back to zero: higher needs more evidence
SAME_BATCH_SEC = 3600  # added to the library within an hour of each other: usually one crate or playlist

# A track that entered the library this soon before you picked it was searched for and loaded mid-set. No ranking of
# the library could have suggested it, and counting it would reward "newest first" for nothing.
SETTLED_SEC = 600
MIN_HISTORY_SETS = 3
CHECK_SETS = 15  # recent sets the self-check scores
MIN_CHECKED = 30  # picks it needs before its answer means anything
MAX_PICKS = 400  # most recent picks learned from
MAX_RIVALS = 500  # tracks each pick is compared with when learning (a random sample of a bigger library)


class LibraryArrays:
    """Tracks that can be suggested (a tempo, and not a rekordbox sample), as columns in library order."""

    def __init__(self, tracks: dict[str, dict], song_key, key_relation, same_sound):
        self.source_tracks, self.size = tracks, len(tracks)
        self.tracks = [t for t in tracks.values() if not t["is_sample"] and t["bpm"]]
        self.row = {t["id"]: i for i, t in enumerate(self.tracks)}
        self.bpm = np.array([t["bpm"] for t in self.tracks], dtype=float)
        self.genres, self.genre = self._codes(t["genre"] for t in self.tracks)
        self.keys, self.key = self._codes(t.get("rb_key") for t in self.tracks)
        self.artists, self.artist = self._codes(t["artist"] for t in self.tracks)
        self.sources, self.source = self._codes(t.get("source") for t in self.tracks)
        self.energy = self._numbers("energy")
        self.year = self._numbers("year")
        self.added = self._numbers("added_ts")
        self._song_key, self._relation, self._same_sound = song_key, key_relation, same_sound
        self._songs: dict[int, tuple] = {}

    @staticmethod
    def _codes(values) -> tuple[list, np.ndarray]:
        index: dict = {}
        codes = np.array([index.setdefault(v, len(index)) for v in values], dtype=np.intp)
        return list(index), codes

    def _numbers(self, field: str) -> np.ndarray:
        return np.array([_number(t.get(field)) for t in self.tracks], dtype=float)

    def song(self, i: int) -> tuple:
        """Title and artist, the same for every copy of a song."""
        if i not in self._songs:
            self._songs[i] = self._song_key(self.tracks[i])
        return self._songs[i]

    def tempo_gap(self, target: float) -> tuple[np.ndarray, np.ndarray]:
        """Percent from the target tempo, half and double time included, and the multiple that got closest."""
        pct, feel = np.zeros(len(self.bpm)), np.ones(len(self.bpm))
        if target:
            pct = 100 * (self.bpm - target) / target
            for mult in (0.5, 2.0):
                alt = 100 * (self.bpm * mult - target) / target
                closer = np.abs(alt) < np.abs(pct)
                pct, feel = np.where(closer, alt, pct), np.where(closer, mult, feel)
        return pct, feel

    def key_points(self, cur: dict) -> np.ndarray:
        points = {"same": 15, "relative": 15, "adjacent": 15, "boost": 6, "clash": -12}
        per_key = [points.get(self._relation(cur.get("rb_key"), k), 0) for k in self.keys]
        return np.array(per_key, dtype=float)[self.key] if per_key else np.zeros(0)

    def genre_points(self, cur: dict, recent_genres: list) -> np.ndarray:
        per_genre = [genre_fit(cur["genre"], g, recent_genres, self._same_sound) for g in self.genres]
        return np.array(per_genre, dtype=float)[self.genre] if per_genre else np.zeros(0)


def _number(v) -> float:
    try:
        return float(v) if v else math.nan
    except (TypeError, ValueError):
        return math.nan


def genre_fit(current: str | None, genre: str | None, recent: list, same_sound) -> int:
    if current and genre == current:
        return 12
    if same_sound(current, genre):
        return 9
    return 6 if any(same_sound(genre, g) for g in recent) else 0


class History:
    """What's been played after, and alongside, each track. Sets are added oldest first."""

    def __init__(self):
        self.after: dict[str, Counter] = defaultdict(Counter)
        self.sets: list[set] = []
        self.counts: Counter = Counter()  # sets each track was in

    def add(self, ids: list[str]) -> None:
        for a, b in zip(ids, ids[1:]):
            if a != b:
                self.after[a][b] += 1
        self.sets.append(set(ids))
        self.counts.update(list(dict.fromkeys(ids)))  # in playing order, so ties always come out the same way

    def around(self, track_id: str) -> tuple[Counter, Counter, Counter]:
        """Played straight after it; played after those ("a flow you like"); in the same sets."""
        after = self.after.get(track_id, Counter())
        second, together = Counter(), Counter()
        for b, n in after.items():
            for c, m in self.after.get(b, {}).items():
                second[c] += n * m
        for ids in self.sets:
            if track_id in ids:
                together.update(ids)
        return after, second, together


def _column(lib: LibraryArrays, counts: Counter) -> np.ndarray:
    out = np.zeros(len(lib.tracks))
    for tid, n in counts.items():
        i = lib.row.get(tid)
        if i is not None:
            out[i] = n
    return out


def base_scores(lib: LibraryArrays, cur: dict, target: float, pct: np.ndarray, feel: np.ndarray, direction: str,
                recent_genres: list, around: tuple[Counter, Counter, Counter], played: np.ndarray) -> np.ndarray:
    """The standard score for every track as the next one after `cur`."""
    gap = np.abs(pct)
    score = 40 * np.maximum(0.0, 1 - gap / CLOSE_TEMPO_PCT)
    if target and cur["bpm"]:
        if direction == "up":
            score += np.where(lib.bpm * feel > cur["bpm"], 6, 0)
        elif direction == "down":
            score += np.where(lib.bpm * feel < cur["bpm"], 6, 0)
    score += lib.key_points(cur)
    score += lib.genre_points(cur, recent_genres)
    # strongest first: a blend you've played beats a flow you like beats merely sharing a set
    bonus: dict[str, float] = {}
    after, second, together = around
    for counts, points in ((together, lambda n: min(9, 3 * n)), (second, lambda n: min(12, 4 * n)),
                           (after, lambda n: 25 + 5 * min(n, 3))):
        bonus.update((tid, points(n)) for tid, n in counts.items())
    for tid, points in bonus.items():
        i = lib.row.get(tid)
        if i is not None:
            score[i] += points
    score -= gap * 0.5  # exact tempo matches edge out near ones when everything else ties
    # never played out: a nudge towards it. In five sets or more: a nudge away from a crutch track
    score += np.where(played == 0, 4, np.where(played >= 5, -4, 0))
    return score


def features(lib: LibraryArrays, cur: dict, pct: np.ndarray, score: np.ndarray,
             around: tuple[Counter, Counter, Counter], played: np.ndarray) -> np.ndarray:
    """What the corrections are made of, one row per track, in FEATURES order."""
    gap = np.abs(pct)
    after, _, together = around

    def apart(column: np.ndarray, value, limit: float, unknown: float) -> np.ndarray:
        d = np.abs(column - _number(value))
        return np.where(np.isnan(d), unknown, np.minimum(d, limit) / limit)

    def same(names: list, column: np.ndarray, value) -> np.ndarray:
        return column == (names.index(value) if value in names else -1)

    with np.errstate(invalid="ignore"):
        batch = np.abs(lib.added - _number(cur.get("added_ts"))) < SAME_BATCH_SEC
    return np.column_stack([
        score / SCALE,
        np.minimum(gap, CLOSE_TEMPO_PCT) / CLOSE_TEMPO_PCT,
        gap <= 2,
        np.log1p(_column(lib, after)),
        np.log1p(_column(lib, together)),
        np.log1p(played),
        same(lib.artists, lib.artist, cur["artist"]) & (cur["artist"] != "Unknown artist"),
        apart(lib.year, cur.get("year"), 20, 0.3),
        same(lib.sources, lib.source, cur.get("source")),
        apart(lib.energy, cur.get("energy"), 1, 0.15),
        batch,
    ]).astype(float)


def corrected(x: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Standard-score points again, with the learned corrections added."""
    return x @ weights * SCALE


def top(lib: LibraryArrays, score: np.ndarray, allowed: np.ndarray, limit: int, skip_song: tuple) -> list[tuple[float, int]]:
    """The best `limit` songs as (score to one decimal, row), ties in library order. The same song is often in a library
    more than once (an Apple Music and a Spotify copy): only the best copy is kept."""
    rows = np.flatnonzero(allowed)
    k = max(40, limit * 4)
    while True:
        if k >= len(rows):
            cut, short = -math.inf, rows
        else:
            cut = np.partition(score[rows], len(rows) - k)[len(rows) - k] - 0.2
            short = rows[score[rows] >= cut]
        ranked = sorted(((round(float(score[i]), 1), int(i)) for i in short), key=lambda x: -x[0])
        seen, best = set(), []
        for s, i in ranked:
            if len(best) >= limit:
                break
            song = lib.song(i)
            if song != skip_song and song not in seen:
                seen.add(song)
                best.append((s, i))
        # nothing left out could have rounded up to a tie with the last one kept
        if k >= len(rows) or (len(best) >= limit and best[-1][0] > cut + 0.1):
            return best
        k *= 4


def in_reach(pct: np.ndarray, allowed: np.ndarray) -> np.ndarray:
    """Tracks close enough in tempo to blend, or all of them when hardly any are."""
    close = allowed & (np.abs(pct) <= CLOSE_TEMPO_PCT)
    return close if np.count_nonzero(close) >= MIN_CLOSE_MATCHES else allowed


# ---------- learning ----------

def fit(picks: list[tuple[np.ndarray, np.ndarray]], weights: np.ndarray = START) -> np.ndarray:
    """Conditional logit: the weights that best explain each pick against the tracks it was picked over, pulled towards
    START so that a little history only moves them a little. Newton's method on a concave problem, so it settles fast."""
    w = weights.copy()
    for _ in range(40):
        grad = -STIFFNESS * (w - START)
        curve = STIFFNESS * np.eye(len(w))
        for x, chosen in picks:
            s = x @ w
            p = np.exp(s - s.max())
            p /= p.sum()
            q = np.where(chosen, p, 0)  # any copy of the song you picked counts
            q /= q.sum()
            mean = p @ x
            grad += q @ x - mean
            curve += (x * p[:, None]).T @ x - np.outer(mean, mean)
        step = np.linalg.solve(curve, grad)
        biggest = np.abs(step).max()
        w += step * min(1.0, 1.0 / biggest) if biggest else 0
        if biggest < 1e-3:
            break
    return w


def learn(lib: LibraryArrays, tracks: dict[str, dict], sessions: list[dict]) -> dict:
    """Fit the corrections to these sets (oldest first) and check them. See the module docstring."""
    history = History()
    picks: list[tuple[np.ndarray, np.ndarray]] = []
    rng = np.random.default_rng(0)  # the same history always learns the same thing
    known = np.where(np.isnan(lib.added), -math.inf, lib.added)
    # only the last MAX_PICKS picks are learned from, so don't work out older ones. Not every play is a pick: go back far
    # enough to have plenty.
    first_check = max(MIN_HISTORY_SETS, len(sessions) - CHECK_SETS)
    start, plays = first_check, 0
    while start > MIN_HISTORY_SETS and plays < 3 * MAX_PICKS:
        start -= 1
        plays += len(sessions[start]["plays"])
    checked = found_standard = found_learned = loaded_mid_set = 0
    checked_sets = set()
    weights = START
    for n, session in enumerate(sessions):
        ids = [p["track_id"] for p in session["plays"]]
        checking = n >= first_check
        if checking and picks:
            weights = fit(picks[-MAX_PICKS:], weights)
        new_picks = []
        if n >= start:
            played = _column(lib, history.counts)
            for i in range(len(ids) - 1):
                cur, nxt = tracks[ids[i]], lib.row.get(ids[i + 1])
                if nxt is None or cur["is_sample"] or ids[i + 1] in ids[: i + 1]:
                    continue
                now = session["plays"][i]["played_at"].timestamp()
                if known[nxt] > now - SETTLED_SEC:
                    loaded_mid_set += checking
                    continue
                allowed = known <= now
                for tid in ids[: i + 1]:
                    if tid in lib.row:
                        allowed[lib.row[tid]] = False
                around = history.around(ids[i])
                pct, feel = lib.tempo_gap(cur["bpm"] or 0)
                recent = [g for g in (tracks[t]["genre"] for t in ids[max(0, i - 3): i + 1]) if g]
                score = base_scores(lib, cur, cur["bpm"] or 0, pct, feel, "hold", recent, around, played)
                x = features(lib, cur, pct, score, around, played)
                pool = in_reach(pct, allowed)
                own, song = lib._song_key(cur), lib.song(nxt)
                if checking:
                    checked += 1
                    checked_sets.add(n)
                    hit = lambda s: any(lib.song(r) == song for _, r in top(lib, s, pool, SHOWN, own))  # noqa: E731
                    found_standard += hit(score)
                    found_learned += hit(corrected(x, weights))
                if pool[nxt]:
                    rivals = np.flatnonzero(pool)
                    if len(rivals) > MAX_RIVALS:
                        rivals = np.union1d(rng.choice(rivals, MAX_RIVALS, replace=False), [nxt])
                    chosen = np.array([lib.song(r) == song for r in rivals])
                    new_picks.append((x[rivals], chosen))
        picks += new_picks  # only after the set is scored: a set must not teach the weights it's checked with
        history.add(ids)
    final = fit(picks[-MAX_PICKS:], weights) if picks else START
    active = checked >= MIN_CHECKED and found_learned > found_standard
    return {"weights": final, "active": bool(active), "picks": len(picks), "checked": checked,
            "checked_sets": len(checked_sets), "found_standard": int(found_standard), "found_learned": int(found_learned),
            "loaded_mid_set": int(loaded_mid_set), "shown": SHOWN}
