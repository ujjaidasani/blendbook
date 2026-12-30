"""Blend ratings, venues and practice: the rules, and the API over a throwaway database."""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_security  # noqa: E402  (points db.DB_PATH at a temp dir first)
from test_security import track  # noqa: E402

import coach_local  # noqa: E402
import planner  # noqa: E402
import practice  # noqa: E402
import server  # noqa: E402


def transition(a, b, pct=0.5, flags=(), **extra):
    return {"from": {"id": a}, "to": {"id": b}, "bpm_delta_pct": pct, "flags": list(flags), **extra}


def a_set(sid, *transitions):
    return {"id": sid, "started_at": "2026-12-01T20:00:00", "transitions": list(transitions)}


def pairs(drills):
    return [(d["from_id"], d["to_id"]) for d in drills]


class DrillTests(unittest.TestCase):
    def test_worst_first(self):
        d = practice.drills([a_set("s", transition("1", "2", flags=["gap"]), transition("2", "3", rating=-1),
                                   transition("3", "4", controller={"bass_overlap_sec": 9}), transition("4", "5"))], [], {})
        self.assertEqual(pairs(d), [("2", "3"), ("3", "4"), ("1", "2")])

    def test_a_later_clean_go_clears_it(self):
        self.assertEqual(practice.drills([a_set("new", transition("1", "2")), a_set("old", transition("1", "2", flags=["gap"]))], [], {}), [])

    def test_tempo_jumps_cant_be_drilled(self):
        self.assertEqual(practice.drills([a_set("s", transition("1", "2", pct=15, rating=-1))], [], {}), [])

    def test_focus_goal_moves_its_drills_up(self):
        sets = [a_set("s", transition("1", "2", controller={"bass_overlap_sec": 5}), transition("2", "3", flags=["gap"]))]
        self.assertEqual(pairs(practice.drills(sets, [], {}))[0], ("1", "2"))
        self.assertEqual(pairs(practice.drills(sets, [], {}, focus="gaps"))[0], ("2", "3"))

    def test_signature_blends_fill_in_and_nailed_ones_go_last(self):
        sig = [{"from": {"id": "7", "bpm": 120}, "to": {"id": "8", "bpm": 121}, "count": 3},
               {"from": {"id": "8", "bpm": 120}, "to": {"id": "9", "bpm": 160}, "count": 3}]
        sets = [a_set("s", transition("1", "2", flags=["gap"]))]
        self.assertEqual(pairs(practice.drills(sets, sig, {})), [("1", "2"), ("7", "8")])
        done = {("1", "2"): [{"ok": 1}] * 3}
        self.assertEqual(pairs(practice.drills(sets, sig, done)), [("7", "8"), ("1", "2")])

    def test_progress_needs_three_in_a_row(self):
        p = lambda *oks: practice.progress([{"ok": o} for o in oks])  # noqa: E731
        self.assertFalse(p()["nailed"])
        self.assertFalse(p(1, 1, 0, 1)["nailed"])
        self.assertEqual(p(1, 1, 0, 1)["streak"], 1)
        self.assertTrue(p(0, 1, 1, 1)["nailed"])

    def test_clean_is_long_enough_without_a_bass_clash(self):
        self.assertTrue(practice.is_clean(20, 1))
        self.assertFalse(practice.is_clean(5, 0))
        self.assertFalse(practice.is_clean(30, 6))

    def test_summary_compares_two_weeks(self):
        now = datetime(2026, 12, 20, 12)
        at = lambda days, ok, bass=None: {"ts": (now - timedelta(days=days)).timestamp() * 1000, "ok": ok, "bass_overlap_sec": bass}  # noqa: E731
        s = practice.summary([at(20, 1), at(9, 0, 8.0), at(8, 1, 4.0), at(2, 1, 1.0), at(1, 1)], now)
        self.assertEqual((s["this_week"]["tries"], s["this_week"]["clean_pct"], s["this_week"]["bass_sec"]), (2, 100, 1.0))
        self.assertEqual((s["last_week"]["tries"], s["last_week"]["clean_pct"], s["last_week"]["bass_sec"]), (2, 50, 6.0))
        self.assertIsNone(practice.summary([], now)["this_week"]["clean_pct"])


class ApiTests(unittest.TestCase):
    req = test_security.ServerTests.req

    @classmethod
    def setUpClass(cls):
        test_security.ServerTests.setUpClass.__func__(cls)
        lib = server.library
        lib.tracks = {str(n): {**track(str(n), 120 + n / 10, artist=f"Artist {n}"), "rb_key": None} for n in range(1, 40)}
        t0 = datetime(2026, 11, 1, 22)
        lib.sessions = [{"id": sid, "name": sid, "started_at": t0 + timedelta(days=d),
                         "plays": [{"track_id": t, "played_at": t0 + timedelta(days=d, minutes=3 * i)} for i, t in enumerate(ids)]}
                        for d, (sid, ids) in enumerate({"100": "1 2 3", "101": "1 2 4", "102": "5 6 7"}.items()) for ids in [ids.split()]]
        lib._cache = {}

    @classmethod
    def tearDownClass(cls):
        for sid in ("100", "101", "102"):
            server.store.set_venue(sid, "")
        with server.store.conn as c:
            c.execute("DELETE FROM blend_ratings")
            c.execute("DELETE FROM practice_attempts")
        server.refresh_ratings()
        server.library.sessions, server.library._cache = [], {}
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def rate(self, rating, a="1", b="2", sid="101"):
        return self.req("POST", "/api/blends/rate", {"session_id": sid, "from_id": a, "to_id": b, "rating": rating})[0]

    def suggested(self, tid="1"):
        return self.req("GET", f"/api/suggest?track_id={tid}")[1]["suggestions"]

    def test_a_blend_that_didnt_work_stops_being_suggested(self):
        self.assertEqual(self.suggested()[0]["id"], "2")
        self.assertEqual(self.rate(-1), 200)
        self.assertNotIn("2", [s["id"] for s in self.suggested()[:8]])
        self.assertIsNone(next((t for t in planner.plan_set(server.library, "1", 5)["tracks"][1:2] if t["id"] == "2"), None))
        self.assertEqual(self.req("GET", "/api/sessions/101")[1]["transitions"][0]["rating"], -1)
        self.assertIsNone(self.req("GET", "/api/sessions/100")[1]["transitions"][0]["rating"])  # rated in the other set
        self.assertEqual(self.req("GET", "/api/insights")[1]["signature_transitions"][0]["rating"], -1)
        self.assertEqual(self.rate(1), 200)
        self.assertEqual(self.suggested()[0]["reasons"][0], "you said this blend worked")
        self.assertEqual(self.rate(0), 200)
        self.assertTrue(self.suggested()[0]["reasons"][0].startswith("you've played this after it"))

    def test_rating_needs_a_real_blend_and_a_real_rating(self):
        for bad in (2, "1", None, True, [1]):
            self.assertEqual(self.rate(bad), 400, bad)
        self.assertEqual(self.rate(1, a="1", b="7"), 404)
        self.assertEqual(self.rate(1, sid="nope"), 404)

    def test_venues(self):
        put = lambda sid, v: self.req("POST", f"/api/sessions/{sid}/venue", {"venue": v})  # noqa: E731
        self.assertEqual(put("100", "  Fabric  ")[1]["venue"], "Fabric")
        self.assertEqual(put("101", "fabric")[1]["venue"], "Fabric")  # joins the one that's there
        self.assertEqual(put("999", "Fabric")[0], 404)
        self.assertEqual(self.req("GET", "/api/venues")[1]["venues"], [{"name": "Fabric", "sets": 2, "last": "2026-11-02"}])
        plan = lambda **x: self.req("POST", "/api/plan", {"start_id": "1", "length": 6, "venue": "Fabric", **x})[1]["tracks"]  # noqa: E731
        here = {t["id"]: t["played_here"] for t in plan()}
        self.assertEqual(here["1"], {"times": 2, "last": "2026-11-02"})
        self.assertIn("2", here)
        kept = {t["id"] for t in plan(avoid_repeats=True)}
        self.assertEqual(kept & {"1", "2", "3", "4"}, {"1"})  # only the opener, which you picked
        self.assertIn("3", {t["id"] for t in plan(avoid_repeats=True, include_ids=["3"])})  # unless you ask for it
        alts = self.req("POST", "/api/plan/alternatives", {"prev_id": "1", "target_bpm": 120, "venue": "Fabric", "avoid_repeats": True})[1]["tracks"]
        self.assertFalse({"2", "3", "4"} & {t["id"] for t in alts})
        self.assertEqual(put("100", "")[1]["venue"], "")
        self.assertEqual(self.req("GET", "/api/venues")[1]["venues"][0]["sets"], 1)

    def test_practice_tries(self):
        self.assertEqual(self.req("GET", "/api/practice")[0], 200)
        go = lambda **x: self.req("POST", "/api/practice/attempt", {"from_id": "1", "to_id": "2", **x})  # noqa: E731
        st, r, _ = go(source="controller", duration_sec=24, bass_overlap_sec=1.2, eq_moves=3)
        self.assertEqual((st, r["ok"], r["progress"]["streak"]), (200, True, 1))
        self.assertFalse(go(source="controller", duration_sec=24, bass_overlap_sec=9, ok=True)[1]["ok"])  # the controller decides
        self.assertEqual(go(source="controller", duration_sec="x")[0], 400)
        r = go(ok=False)[1]
        self.assertEqual(r["progress"]["tries"], 3)
        self.assertEqual(self.req("POST", f"/api/practice/attempt/{r['id']}/undo", {})[0], 200)
        self.assertEqual(self.req("POST", f"/api/practice/attempt/{r['id']}/undo", {})[0], 404)
        self.assertEqual(self.req("POST", "/api/practice/attempt", {"from_id": "1", "to_id": "zz", "ok": True})[0], 404)

    def test_plan_blends_lines_up_with_the_order(self):
        self.assertEqual(self.req("POST", "/api/plan/blends", {"track_ids": ["1", "2", "3"]})[1], {"blends": [None, None]})
        self.assertEqual(self.req("POST", "/api/plan/blends", {"track_ids": "1"})[0], 400)

    def test_coach_uses_the_mix_point(self):
        s = {"title": "B", "bpm_delta_pct": 0, "mix": {"start_sec": 60, "text": "Start it at 1:00."}}
        self.assertIn("Start it at 1:00.", coach_local._exit_advice({"title": "A"}, s))


if __name__ == "__main__":
    unittest.main()
