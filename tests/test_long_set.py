"""What a long set puts Blendbook through: thousands of requests, live listening saved as it goes, saves that fail."""

import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_security import db  # noqa: E402  (points db.DB_PATH at a temp dir first)

import audio  # noqa: E402
import paths  # noqa: E402
import recordings  # noqa: E402

Store = db.Store

START = datetime(2026, 12, 10, 18, 46)


def chunk(seconds, level=-20.0, **more):
    return {"loudness_db": [level] * seconds, "low": [0.5] * seconds, "mid": [0.5] * seconds, "high": [0.5] * seconds, **more}


class LongSetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        before = audio.FEATURES_DIR
        audio.FEATURES_DIR = self.dir / "features"
        self.addCleanup(setattr, audio, "FEATURES_DIR", before)
        self.store = Store(self.dir / "test.db")
        self.addCleanup(self.store.close)

    def listen(self, name="set-1", **kw):
        return recordings.add_mic_features(self.store, name, int(START.timestamp() * 1000), chunk(**kw))

    def detail(self):
        return {"id": "1", "started_at": START.isoformat(), "observations": [],
                "tracks": [{"played_at": START.isoformat()}, {"played_at": (START + timedelta(minutes=4)).isoformat()}],
                "transitions": [{"n": 1, "at_sec": 240, "to": {"title": "B"}}]}

    def in_threads(self, work, times):
        failures = []

        def run():
            try:
                work()
            except Exception as e:
                failures.append(e)
        threads = [threading.Thread(target=run) for _ in range(times)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(failures, [])

    def test_finished_requests_leave_no_database_open(self):
        for _ in range(60):  # each request is a thread of its own
            self.in_threads(self.store.set_plans, 1)
        self.assertLessEqual(len(self.store._all), 3)
        self.assertEqual(self.store.set_plans(), [])  # and this thread's own connection still works

    def test_saves_that_overlap_all_count(self):
        self.in_threads(lambda: self.listen(seconds=10), 12)
        self.assertEqual(self.listen(seconds=10)["seconds"], 130)

    def test_a_chunk_sent_twice_is_kept_once(self):
        self.listen(seconds=10, at=0)
        self.assertEqual(self.listen(seconds=10, at=0)["seconds"], 10)  # the reply got lost, so the page sent it again
        self.assertEqual(self.listen(seconds=15, at=5)["seconds"], 20)  # part of it is new
        self.assertEqual(self.listen(seconds=10)["seconds"], 30)  # a page from before "at" existed

    def test_listening_that_heard_nothing_is_not_a_recording_of_the_set(self):
        self.listen(name="silent", seconds=500, level=-60.0)
        self.assertIsNone(recordings.enrich(self.detail(), self.store)["audio"])
        self.listen(name="heard", seconds=400)
        self.assertEqual(recordings.enrich(self.detail(), self.store)["audio"]["duration_sec"], 400)

    def test_a_set_opens_without_its_missing_or_damaged_analysis(self):
        self.listen(seconds=400)
        [file] = audio.FEATURES_DIR.glob("*.json")
        file.write_text('{"loudness_db": [-2')
        self.assertIsNone(recordings.enrich(self.detail(), self.store)["audio"])
        os.remove(file)
        self.assertIsNone(recordings.enrich(self.detail(), self.store)["audio"])

    def test_recordings_are_tried_again_once_ffmpeg_is_installed(self):
        mix = self.dir / "mix.wav"
        mix.write_bytes(b"x" * 100)
        os.utime(mix, (0, 0))  # finished long ago
        done = {"sha1": "abc", "start": START, "features_path": "f.json", "duration_sec": 60}
        analyse = mock.Mock(side_effect=RuntimeError(paths.ffmpeg_help()))
        tool = mock.Mock(return_value=None)
        with (mock.patch.object(audio, "candidate_files", return_value=[mix]), mock.patch.object(paths, "tool", tool),
              mock.patch.object(audio, "analyse_file", analyse), mock.patch.dict(recordings._state["sizes"], clear=True)):
            for _ in range(3):
                recordings.scan(self.store)
            self.assertEqual(analyse.call_count, 1)  # nothing changed, so it isn't tried over and over
            self.assertIn("ffmpeg", self.store.recordings()[0]["error"])
            tool.return_value, analyse.side_effect = "/usr/bin/ffmpeg", None
            analyse.return_value = done
            self.assertEqual([recordings.scan(self.store) for _ in range(2)], [1, 0])
        [rec] = self.store.recordings()
        self.assertIsNone(rec["error"])
        self.assertEqual(rec["duration_sec"], 60)


if __name__ == "__main__":
    unittest.main()
