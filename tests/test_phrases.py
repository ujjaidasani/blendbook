"""Mix points from rekordbox's phrase analysis, on analysis files built here."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import phrases  # noqa: E402

BEAT = 0.5  # 120 BPM: a bar is 2 seconds


def anlz(*tags):
    body = b"".join(tags)
    return b"PMAI" + struct.pack(">II", 28, 28 + len(body)) + bytes(16) + body


def ext(entries, end, mood=1):
    rows = b"".join(struct.pack(">HHH", i + 1, beat, kind) + bytes(18) for i, (beat, kind) in enumerate(entries))
    head = struct.pack(">HHHH", 0, 24, len(entries), mood) + bytes(6) + struct.pack(">H", end) + bytes(4)
    return anlz(b"PSSI" + struct.pack(">II", 32, 12 + len(head) + len(rows)) + head + rows)


def dat(beats):
    rows = b"".join(struct.pack(">HHI", i % 4 + 1, 12000, round(i * BEAT * 1000)) for i in range(beats))
    return anlz(b"PQTZ" + struct.pack(">II", 24, 24 + len(rows)) + bytes(8) + struct.pack(">I", beats) + rows)


def points(entries, end, mood=1):
    return phrases.points(phrases.parse(ext(entries, end, mood), dat(end)))


# 16-bar intro, build, drop at bar 32, last drop phrase at bar 96, outro at bar 112, 128 bars in all
HOUSE = [(1, 1), (65, 2), (129, 5), (257, 3), (385, 5), (449, 6)]


class PointsTests(unittest.TestCase):
    def test_reads_intro_drop_and_outro(self):
        p = points(HOUSE, 513)
        self.assertEqual((p["intro_bars"], p["drop_bars"], p["bars_left"]), (16, 32, 16))
        self.assertEqual((p["start_sec"], p["outro_sec"]), (224.0, 224.0))

    def test_short_outro_starts_a_phrase_earlier(self):
        p = points([(1, 1), (65, 5), (257, 3), (385, 5), (481, 6)], 513)  # 8 bars of outro
        self.assertEqual((p["start_sec"], p["bars_left"], p["outro_after_bars"]), (192.0, 32, 24))

    def test_other_moods_number_their_phrases_differently(self):
        for mood in (2, 3):
            p = points([(1, 1), (33, 5), (65, 9), (257, 10)], 385, mood)
            self.assertEqual((p["intro_bars"], p["drop_bars"], p["outro_sec"]), (8, 16, 128.0))

    def test_an_endless_last_phrase_counts_back_from_the_end(self):
        p = points([(1, 1), (65, 5)], 1025)
        self.assertEqual(p["bars_left"], 32)

    def test_a_track_too_short_to_blend_has_no_start(self):
        p = points([(1, 1), (17, 5)], 41)
        self.assertIsNone(p["start_sec"])
        self.assertEqual(p["drop_bars"], 4)

    def test_damaged_files_are_ignored(self):
        good_ext, good_dat = ext(HOUSE, 513), dat(513)
        for e, d in ((good_ext[:60], good_dat), (good_ext, good_dat[:200]), (b"", b""), (b"PMAI", good_dat),
                     (anlz(), good_dat), (good_ext, anlz()), (ext(HOUSE, 513, mood=9), good_dat), (ext([], 513), good_dat)):
            self.assertIsNone(phrases.parse(e, d))
        for cut in range(0, len(good_ext), 7):  # rekordbox may be part-way through writing it
            phrases.parse(good_ext[:cut], good_dat)


class BlendTests(unittest.TestCase):
    def test_swaps_the_bass_on_the_outro(self):
        out = points([(1, 1), (65, 5), (257, 3), (385, 5), (481, 6)], 513)
        b = phrases.blend(out, points(HOUSE, 513), 0.5)
        self.assertEqual((b["start_sec"], b["swap_sec"], b["swap_bars"], b["drop_bars"]), (192.0, 240.0, 24, 32))
        self.assertIn("right as this one ends", b["text"])

    def test_without_room_on_the_outro_uses_the_new_tracks_intro(self):
        out = points([(1, 1), (65, 5), (385, 5)], 513)  # no outro marked, 32 bars left
        b = phrases.blend(out, points(HOUSE, 513), 0)
        self.assertEqual((b["swap_bars"], b["swap_sec"]), (16, 224.0))
        self.assertIn("intro ends", b["text"])

    def test_the_new_tracks_drop_gets_its_bass(self):
        out = points([(1, 1), (65, 5), (257, 3), (385, 5), (481, 6)], 513)  # its outro is 24 bars in
        b = phrases.blend(out, points([(1, 1), (65, 5)], 513), 0)  # drops 16 bars in
        self.assertEqual((b["swap_bars"], b["swap_sec"]), (16, 224.0))
        self.assertIn("as the new track drops", b["text"])

    def test_with_nothing_marked_swaps_halfway(self):
        b = phrases.blend(points([(1, 1), (65, 5), (385, 5)], 513), None, 0)
        self.assertEqual((b["swap_bars"], b["drop_bars"]), (16, None))

    def test_far_apart_tempos_get_a_cut(self):
        b = phrases.blend(points(HOUSE, 513), points(HOUSE, 513), 14)
        self.assertEqual(b["cut_sec"], 224.0)
        self.assertNotIn("start_sec", b)

    def test_nothing_known_says_nothing(self):
        self.assertIsNone(phrases.blend(None, None, 0))
        self.assertIsNone(phrases.blend(None, points(HOUSE, 513), 20))


class ReaderTests(unittest.TestCase):
    def test_reads_once_and_again_after_a_new_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "share" / "A"
            folder.mkdir(parents=True)
            (folder / "ANLZ0000.EXT").write_bytes(ext(HOUSE, 513))
            (folder / "ANLZ0000.DAT").write_bytes(dat(513))
            reader, t = phrases.PhraseReader(), {"analysis_path": "/A/ANLZ0000.DAT"}
            self.assertEqual(reader.points(Path(tmp), t)["drop_bars"], 32)
            import os
            (folder / "ANLZ0000.EXT").write_bytes(ext([(1, 1), (65, 5)], 513))
            os.utime(folder / "ANLZ0000.EXT", (1, 1))
            self.assertEqual(reader.points(Path(tmp), t)["drop_bars"], 16)
            self.assertIsNone(reader.points(Path(tmp), {"analysis_path": "/B/ANLZ0000.DAT"}))
            self.assertIsNone(reader.points(Path(tmp), {"analysis_path": None}))


if __name__ == "__main__":
    unittest.main()
