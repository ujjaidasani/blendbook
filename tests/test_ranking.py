"""Learned suggestions: they start from the standard score, never peek ahead, and are only used once they've won on the
DJ's own sets."""

import json
import random
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_security import rb, server, track  # noqa: E402  (points db.DB_PATH at a temp dir first)

import ranking  # noqa: E402
import rb_analysis  # noqa: E402

LONG_AGO = datetime(2026, 1, 1).timestamp()


def crates_library(sets=24, crates=12, per_crate=10):
    """A DJ who always stays in the crate they started with. Every track has the same tempo, genre and artist style, so
    the standard score can't tell the crates apart: only when tracks were added can."""
    rng = random.Random(3)
    lib = rb.RekordboxLibrary(Path("/nonexistent"))
    lib.tracks = {}
    for c in range(crates):
        for n in range(per_crate):
            tid = f"{c}-{n}"
            lib.tracks[tid] = {**track(tid, 124, artist=f"Artist {tid}"), "rb_key": None, "energy": None,
                               "added_ts": LONG_AGO + c * 86400 + n}
    lib.sessions = []
    for s in range(sets):
        at = datetime(2026, 6, 1, 21) + timedelta(days=s)
        ids = rng.sample([t for t in lib.tracks if t.startswith(f"{s % crates}-")], 6)
        lib.sessions.append({"id": str(s), "name": "H", "started_at": at, "plays": [
            {"track_id": t, "played_at": at + timedelta(minutes=4 * i)} for i, t in enumerate(ids)]})
    return lib


class LearningTests(unittest.TestCase):
    def test_learns_a_habit_the_standard_score_cannot_see(self):
        lib = crates_library()
        before = lib.suggest("0-0", limit=8)
        self.assertTrue(lib.learn())
        r = lib.learned
        self.assertTrue(r["active"], r)
        self.assertGreater(r["found_learned"], r["found_standard"])
        after = lib.suggest("0-0", limit=8)
        in_crate = lambda picks: sum(p["id"].startswith("0-") for p in picks)  # noqa: E731
        self.assertGreater(in_crate(after), in_crate(before))
        self.assertIn("added around the same time", after[0]["reasons"])

    def test_random_picks_are_not_mistaken_for_taste(self):
        lib = crates_library()
        rng = random.Random(5)
        for s in lib.sessions:
            for p, tid in zip(s["plays"], rng.sample(list(lib.tracks), 6)):
                p["track_id"] = tid
        lib.learn()
        # it may trust the standard score less, but it mustn't invent habits
        self.assertLess(np.abs(lib.learned["weights"][1:]).max(), 0.3, lib.learned["weights"])

    def test_no_history_changes_nothing(self):
        lib = crates_library(sets=2)
        before = lib.suggest("0-0")
        lib.learn()
        self.assertFalse(lib.learned["active"])
        self.assertTrue(np.array_equal(lib.learned["weights"], ranking.START))
        self.assertEqual(lib.suggest("0-0"), before)
        self.assertIsNone(lib.suggestion_check())

    def test_losing_corrections_are_not_used(self):
        lib = crates_library()
        before = lib.suggest("0-0")
        lib.learned = {"active": False, "weights": np.arange(len(ranking.FEATURES), dtype=float)}
        self.assertEqual(lib.suggest("0-0"), before)

    def test_plans_keep_the_standard_score(self):
        lib = crates_library()
        before = lib.suggest("0-0", target_bpm=124.0)
        lib.learn()
        self.assertTrue(lib.learned["active"])
        self.assertEqual(lib.suggest("0-0", target_bpm=124.0), before)

    def test_tracks_loaded_mid_set_are_not_counted(self):
        lib = crates_library()
        everything = lib.suggestion_check() or (lib.learn() and lib.suggestion_check())
        for s in lib.sessions:  # every track arrived in the library two minutes before it was played
            for p in s["plays"]:
                lib.tracks[p["track_id"]]["added_ts"] = p["played_at"].timestamp() - 120
        lib._cache, lib._learned_from = {}, None
        lib.learn()
        self.assertGreater(everything["picks"], 0)
        self.assertLess(lib.learned["checked"], everything["picks"])
        self.assertGreater(lib.learned["loaded_mid_set"], 0)

    def test_a_set_never_teaches_the_weights_it_is_checked_with(self):
        lib = crates_library()
        seen = []
        real = ranking.fit
        with mock.patch.object(ranking, "fit", side_effect=lambda picks, w=ranking.START: seen.append(len(picks)) or real(picks, w)):
            lib.learn()
        per_set = 5  # six tracks, five choices
        self.assertEqual(seen[0], (24 - ranking.CHECK_SETS - ranking.MIN_HISTORY_SETS) * per_set)
        self.assertEqual(seen, sorted(seen))

    def test_only_learns_again_after_a_new_finished_set(self):
        lib = crates_library()
        self.assertTrue(lib.learn())
        self.assertFalse(lib.learn())
        now = datetime.now()
        lib.sessions = lib.sessions + [{"id": "live", "name": "H", "started_at": now, "plays": [
            {"track_id": "0-1", "played_at": now}]}]
        self.assertFalse(lib.learn(), "a set still being played isn't a lesson yet")


class TopTests(unittest.TestCase):
    def test_matches_a_full_sort_with_copies_and_ties(self):
        rng = random.Random(1)
        for _ in range(60):
            n = rng.choice([3, 50, 700])
            tracks = {str(i): {**track(str(i), 124, title=f"Song {rng.randrange(max(2, n // 2))}"), "rb_key": None}
                      for i in range(n)}
            lib = ranking.LibraryArrays(tracks, rb._song, rb.key_relation, rb.same_sound)
            score = np.array([rng.choice([rng.uniform(0, 5), 3.05, 3.04]) for _ in range(n)])
            limit, own = rng.choice([1, 8, 30]), rb._song(tracks["0"])
            seen, want = {own}, []
            for i in sorted(range(n), key=lambda i: -round(float(score[i]), 1)):
                if lib.song(i) not in seen and len(want) < limit:
                    seen.add(lib.song(i))
                    want.append((round(float(score[i]), 1), i))
            self.assertEqual(ranking.top(lib, score, np.ones(n, dtype=bool), limit, own), want)


class EnergyCacheTests(unittest.TestCase):
    def test_read_once_even_across_restarts(self):
        with tempfile.TemporaryDirectory() as d:
            root, tracks = Path(d), {}
            for i in range(25):
                f = root / "share" / str(i) / "ANLZ0000.2EX"
                f.parent.mkdir(parents=True)
                f.write_bytes(b"x")
                tracks[str(i)] = {"analysis_path": f"/{i}/ANLZ0000.DAT", "is_sample": False}
            saved = root / "energy.json"
            with mock.patch.object(rb_analysis, "read_features", side_effect=lambda p: (float(p.parent.name), 1.0)) as read:
                self.assertEqual(rb_analysis.EnergyReader(saved).energies(root, tracks, read_new=False), {})
                first = rb_analysis.EnergyReader(saved).energies(root, tracks)
                again = rb_analysis.EnergyReader(saved)
                self.assertEqual(again.energies(root, tracks, read_new=False), first)
                self.assertEqual(again.unread(root, tracks), [])
                self.assertEqual(read.call_count, 25)
            for damaged in ("", "[1, 2]", '{"a": 5}', json.dumps({"a": [1]})):
                saved.write_text(damaged)
                self.assertEqual(rb_analysis.EnergyReader(saved)._seen, {}, damaged)


class StartupTests(unittest.TestCase):
    def test_status_needs_no_ai_sdk(self):
        with mock.patch.object(server, "load_config", return_value={"anthropic_api_key": "x"}), \
                mock.patch.dict(sys.modules, {"anthropic": None}), \
                mock.patch("importlib.util.find_spec", return_value=object()):
            self.assertTrue(server.ai_ready())
        with mock.patch.object(server, "load_config", return_value={}), mock.patch.dict("os.environ", {}, clear=True):
            self.assertFalse(server.ai_ready())
            self.assertIsNone(server.anthropic_client())

    def test_a_failed_first_load_still_opens_the_app(self):
        server.library_ready.clear()
        with mock.patch.object(server, "refresh_online", side_effect=OSError("disk")), \
                mock.patch.object(server.threading, "Thread"), mock.patch.object(server.store, "cache_prune"), \
                mock.patch.object(server.traceback, "print_exc"), mock.patch.object(server.library, "error", None):
            server.load_library()
            self.assertIn("Could not read", server.library.error)
        self.assertTrue(server.library_ready.is_set())


if __name__ == "__main__":
    unittest.main()
