"""Input and answers Blendbook doesn't control: odd requests, changes at the same moment, sign-in pages, other scripts."""
import http.client
import json
import socket
import sys
import tempfile
import threading
import types
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_security import server  # noqa: E402  (points db.DB_PATH at a temp dir first)

import app  # noqa: E402
import coach_local  # noqa: E402
import online  # noqa: E402
import phone  # noqa: E402


class Requests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        patch = mock.patch.object(server, "CONFIG_PATH", Path(self.dir.name) / "config.json")
        patch.start()
        self.addCleanup(patch.stop)

    def ask(self, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=10)
        headers = {"Content-Type": "application/json", "Host": f"localhost:{self.http.server_port}"}
        raw = body.encode() if isinstance(body, str) else None if body is None else json.dumps(body).encode()
        conn.request("GET" if raw is None else "POST", path, raw, headers)
        res = conn.getresponse()
        out = res.status, res.read()
        conn.close()
        return out

    def test_settings_changed_at_the_same_moment_all_stick(self):
        bodies = [{"store_country": "gb"}, {"check_updates": True}, {"anthropic_api_key": "test"}] * 6
        got = []
        threads = [threading.Thread(target=lambda b=b: got.append(self.ask("/api/settings", b)[0])) for b in bodies]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(got, [200] * len(bodies))
        self.assertEqual(server.load_config(), {"store_country": "gb", "check_updates": True, "anthropic_api_key": "test"})

    def test_a_settings_file_that_isnt_settings_is_ignored(self):
        server.CONFIG_PATH.write_text("[]")
        self.assertEqual(server.load_config(), {})

    def test_half_an_emoji_is_replaced_not_refused(self):
        event = {"uid": "half-\ud83d", "type": "note", "ts": 1796900000000}
        status, raw = self.ask("/api/mixlog", {"client_session": "s", "events": [event]})
        self.assertEqual((status, json.loads(raw)), (200, {"added": 1}))

    def test_absurd_numbers_and_paths_get_a_plain_answer(self):
        self.assertEqual(self.ask("/api/goals", '{"metric": "gaps", "target": 1' + "0" * 400 + "}")[0], 400)
        self.assertEqual(self.ask("/api/goals", "[" * 100_000)[0], 400)
        for path in ("/api/recordings/" + "9" * 25 + "/features", "/%00"):
            self.assertEqual(self.ask(path)[0], 404, path)

    def test_a_wifi_sign_in_page_is_not_an_answer_from_claude(self):
        client = mock.Mock()
        client.with_options.return_value.beta.messages.create.return_value = "<html>Sign in</html>"
        with mock.patch.object(server, "anthropic_client", return_value=client):
            got = server.coach_answer("what next?", {}, "live")
        self.assertEqual(got["source"], "local")
        self.assertIn("couldn't be read", got["warning"])


class Busy(unittest.TestCase):
    def test_a_burst_of_requests_is_all_answered(self):
        srv = phone.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        got, start = [], threading.Barrier(40)

        def ask():
            start.wait()
            try:
                with urllib.request.urlopen(f"http://localhost:{srv.server_port}/css/tokens.css", timeout=15) as res:
                    got.append(res.status)
            except OSError as e:
                got.append(repr(e))

        for _ in range(5):
            threads = [threading.Thread(target=ask) for _ in range(40)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(got, [200] * 200)


class Restart(unittest.TestCase):
    def test_the_port_is_free_again_right_after_quitting(self):
        srv = server.Server(("127.0.0.1", 0), server.Handler)
        port = srv.server_port
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with urllib.request.urlopen(f"http://localhost:{port}/") as res:
            res.read()
        self.assertFalse(app.port_free(port))
        srv.shutdown()
        srv.server_close()
        self.assertTrue(app.port_free(port))

    def test_a_port_another_app_has_on_every_address_is_taken(self):
        with socket.socket() as other:
            other.bind(("0.0.0.0", 0))
            other.listen()
            self.assertFalse(app.port_free(other.getsockname()[1]))


class Coach(unittest.TestCase):
    def test_a_track_at_exactly_your_tempo_is_a_tempo_match(self):
        ctx = {"rekordbox": {"active": True, "now_playing": {"title": "Now", "artist": "A", "bpm": 120},
                             "suggestions": [{"title": "Exact", "artist": "B", "bpm": 120, "bpm_delta_pct": 0.0}]}}
        self.assertIn("Exact", coach_local.live_answer("what tempo am I at?", ctx))

    def test_tracks_without_a_bpm_dont_break_the_answers(self):
        stats = dict.fromkeys(("bpm_start", "bpm_end", "bpm_min", "bpm_max", "smooth_tempo_pct")) | {"bpm_jumps": 0}
        self.assertIn("BPM", coach_local.session_answer("how was the tempo?", {"stats": stats}))
        blend = {"from": {"title": "A"}, "to": {"title": "B"}, "bpm_delta_pct": None, "flags": []}
        ctx = {"rekordbox": {"active": True, "now_playing": {"title": "B", "artist": "x"}, "last_transition": blend}}
        self.assertIn("A → B", coach_local.live_answer("how was that blend?", ctx))


class Online(unittest.TestCase):
    def test_titles_in_other_scripts_stay_apart(self):
        self.assertNotEqual(online.library_key("Группа крови", "Кино"), online.library_key("花", "宇多田ヒカル"))
        index = online.LibraryIndex([{"id": "1", "title": "花", "artist": "宇多田ヒカル"}])
        self.assertIn(("花", "宇多田ヒカル"), index)
        self.assertNotIn(("光", "宇多田ヒカル"), index)

    def test_with_is_only_a_credit_in_brackets(self):
        self.assertEqual(online.norm("Stay With Me"), "stay with me")
        self.assertEqual(online.norm("Stay (with Justin Bieber)"), "stay")

    def test_an_answer_cut_off_or_unreadable_is_a_clear_error(self):
        for read in (mock.Mock(side_effect=http.client.IncompleteRead(b"{")), mock.Mock(return_value=b"\xff\xfe")):
            res = mock.MagicMock()
            res.__enter__.return_value = types.SimpleNamespace(read=read)
            with mock.patch("urllib.request.urlopen", return_value=res), mock.patch.object(online, "_wait_turn"):
                with self.assertRaises(online.OnlineError):
                    online._http_json(online.RECCO + "/x")


if __name__ == "__main__":
    unittest.main()
