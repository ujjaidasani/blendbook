"""The "Update now" popup's server side, with GitHub's answer faked: which download, when to ask again, when to stay quiet."""

import http.client
import io
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_security import rb, server, track  # noqa: E402  (points db.DB_PATH at a temp dir first)

import paths  # noqa: E402
import updates  # noqa: E402

FILES = ("Blendbook-{}-mac-arm64.dmg", "Blendbook-{}-mac-x86_64.dmg", "Blendbook-{}-windows-setup.exe")


def release(version="2.0.0", **changes):
    tag = f"v{version}"
    return {"tag_name": tag, "html_url": f"{updates.RELEASES_PREFIX}tag/{tag}",
            "assets": [{"name": f.format(version), "browser_download_url": f"{updates.RELEASES_PREFIX}download/{tag}/{f.format(version)}"}
                       for f in FILES], **changes}


def answer(body):
    return lambda *a, **k: io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())


class Faked(unittest.TestCase):
    """GitHub answers with self.github, and the clock reads self.now."""

    def setUp(self):
        self.now = 1_800_000_000.0
        self.patch(mock.patch.dict(updates._last, {"at": 0.0, "ok": True, "result": None}))
        self.patch(mock.patch.object(updates.time, "time", side_effect=lambda: self.now))
        self.github = self.patch(mock.patch("urllib.request.urlopen", side_effect=answer(release())))

    def patch(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def packaged(self, windows=False, arch="arm64"):
        self.patch(mock.patch.multiple(paths, FROZEN=True, IS_WINDOWS=windows, IS_MAC=not windows))
        self.patch(mock.patch.object(updates, "mac_arch", return_value=arch))


class DownloadTests(Faked):
    def test_each_computer_gets_its_own_installer(self):
        for windows, arch, want in ((False, "arm64", FILES[0]), (False, "x86_64", FILES[1]), (True, "arm64", FILES[2])):
            self.packaged(windows, arch)
            got = updates.newer_release(release(), "1.0.0")
            self.assertEqual(got["download"], f"{updates.RELEASES_PREFIX}download/v2.0.0/{want.format('2.0.0')}")

    def test_a_copy_run_from_source_gets_no_installer(self):
        self.assertEqual(updates.install_kind(), "source")
        self.assertIsNone(updates.newer_release(release(), "1.0.0")["download"])

    def test_an_installer_from_anywhere_else_is_not_offered(self):
        self.packaged()
        name = FILES[0].format("2.0.0")
        good = f"{updates.RELEASES_PREFIX}download/v2.0.0/{name}"
        for assets in (None, "x", [], [None, 3, {}], [{"name": name}], [{"name": name, "browser_download_url": f"https://evil.example/{name}"}],
                       [{"name": name, "browser_download_url": f"{updates.RELEASES_PREFIX}download/v2.0.0/../../../../evil/x/{name}"}],
                       [{"name": "other.dmg", "browser_download_url": good}]):
            got = updates.newer_release(release(assets=assets), "1.0.0")
            self.assertEqual((got["version"], got["download"]), ("2.0.0", None), assets)

    def test_a_release_page_that_climbs_out_of_the_project_is_refused(self):
        for tail in ("../../../evil/x", "tag/../../../../evil/x", "tag/v2.0.0/../../../../../evil/x", "tag/v2.0.0?x=1", ""):
            self.assertIsNone(updates.newer_release(release(html_url=updates.RELEASES_PREFIX + tail), "1.0.0"), tail)

    def test_the_intel_app_on_apple_silicon_moves_to_the_right_one(self):
        for machine, sysctl, want in (("arm64", "", "arm64"), ("x86_64", "1\n", "arm64"), ("x86_64", "", "x86_64"), ("x86_64", "0\n", "x86_64")):
            with mock.patch("platform.machine", return_value=machine), \
                    mock.patch("subprocess.run", return_value=mock.Mock(stdout=sysctl)):
                self.assertEqual(updates.mac_arch(), want)


class CheckTests(Faked):
    def test_asks_github_once_a_day(self):
        self.assertEqual(updates.check("1.0.0")["version"], "2.0.0")
        self.now += updates.CHECK_EVERY_SEC - 1
        updates.check("1.0.0")
        self.assertEqual(self.github.call_count, 1)
        self.now += 2
        updates.check("1.0.0")
        self.assertEqual(self.github.call_count, 2)

    def test_same_or_older_is_a_proper_answer(self):
        for version in ("1.0.0", "0.9.0"):
            updates._last.update(at=0.0)
            self.github.side_effect = answer(release(version))
            self.assertIsNone(updates.check("1.0.0"))
            self.assertTrue(updates._last["ok"])

    def test_offline_then_online(self):
        self.github.side_effect = OSError("offline")
        self.assertIsNone(updates.check("1.0.0"))
        self.now += updates.RETRY_SEC - 1
        self.assertIsNone(updates.check("1.0.0"))
        self.assertEqual(self.github.call_count, 1)
        self.github.side_effect = answer(release())
        self.now += 2
        self.assertEqual(updates.check("1.0.0")["version"], "2.0.0")

    def test_malformed_answers_are_failures_to_retry(self):
        for body in (b"<html>Sign in to Wi-Fi</html>", b"", b"[]", b"null", b'{"message": "rate limited"}', b'{"tag_name": 9}'):
            updates._last.update(at=0.0, ok=True)
            self.github.side_effect = answer(body)
            self.assertIsNone(updates.check("1.0.0"), body)
            self.assertFalse(updates._last["ok"], body)

    def test_a_failure_keeps_the_release_already_found(self):
        updates.check("1.0.0")
        self.github.side_effect = OSError("offline")
        self.now += updates.CHECK_EVERY_SEC + 1
        self.assertEqual(updates.check("1.0.0")["version"], "2.0.0")

    def test_a_clock_set_back_does_not_stop_the_checks(self):
        updates.check("1.0.0")
        self.now -= 400 * 86400
        updates.check("1.0.0")
        self.assertEqual(self.github.call_count, 2)

    def test_two_tabs_at_once_ask_once_and_both_hear(self):
        started, go, got = threading.Event(), threading.Event(), []

        def slow(*a, **k):
            started.set()
            go.wait(5)
            return answer(release())()
        self.github.side_effect = slow
        threads = [threading.Thread(target=lambda: got.append(updates.check("1.0.0")["version"])) for _ in range(2)]
        threads[0].start()
        started.wait(5)
        threads[1].start()
        go.set()
        for t in threads:
            t.join(5)
        self.assertEqual((got, self.github.call_count), (["2.0.0"] * 2, 1))


class PopupTests(Faked):
    @classmethod
    def setUpClass(cls):
        cls.http = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.patch(mock.patch.object(server, "CONFIG_PATH", Path(tmp.name) / "config.json"))
        self.patch(mock.patch.object(server, "VERSION", "1.0.0"))
        self.lib = self.patch(mock.patch.object(server, "library", rb.RekordboxLibrary(Path("/nonexistent"))))
        self.lib.tracks = {"1": track("1", 124)}
        self.post(check_updates=True)

    def ask(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=10)
        conn.request(method, path, body, {"Content-Type": "application/json", "Host": f"localhost:{self.http.server_port}"})
        res = conn.getresponse()
        out = res.status, json.loads(res.read())
        conn.close()
        return out

    def post(self, **settings):
        return self.ask("POST", "/api/settings", json.dumps(settings))[0]

    def update(self):
        return self.ask("GET", "/api/update")[1]

    def played(self, minutes_ago):
        at = datetime.now() - timedelta(minutes=minutes_ago)
        self.lib.sessions = [{"id": "s", "name": "H", "started_at": at, "plays": [{"track_id": "1", "played_at": at}]}]

    def test_a_newer_release_pops_up(self):
        got = self.update()
        self.assertEqual((got["update"]["version"], got["current"], got["install"], got["popup"]), ("2.0.0", "1.0.0", "source", True))

    def test_off_means_github_is_never_asked(self):
        self.post(check_updates=False)
        got = self.update()
        self.assertEqual((got["enabled"], got["update"], got["popup"]), (False, None, False))
        self.github.assert_not_called()

    def test_checks_are_off_until_turned_on(self):
        server.CONFIG_PATH.unlink()
        self.assertFalse(self.update()["enabled"])
        self.github.assert_not_called()

    def test_it_asks_once_whether_to_check(self):
        server.CONFIG_PATH.unlink()
        self.assertTrue(self.update()["ask"])
        self.post(store_country="gb")
        self.assertTrue(self.update()["ask"])  # another setting isn't an answer
        for yes in (False, True):
            self.post(check_updates=yes)
            self.assertFalse(self.update()["ask"])

    def test_it_never_asks_during_a_set_or_before_the_library_is_read(self):
        server.CONFIG_PATH.unlink()
        self.played(minutes_ago=1)
        self.assertFalse(self.update()["ask"])
        self.played(minutes_ago=60)
        self.assertTrue(self.update()["ask"])
        self.patch(mock.patch.object(server, "library_ready", threading.Event()))
        self.assertFalse(self.update()["ask"])

    def test_no_newer_release_no_popup(self):
        self.github.side_effect = answer(release("1.0.0"))
        self.assertEqual((self.update()["update"], self.update()["popup"]), (None, False))

    def test_later_lasts_a_week_and_only_for_that_version(self):
        self.assertEqual(self.post(update_later="2.0.0"), 200)
        got = self.update()
        self.assertEqual((got["update"]["version"], got["popup"]), ("2.0.0", False))  # the header link stays
        self.github.side_effect = answer(release("2.0.1"))
        self.now += updates.CHECK_EVERY_SEC + 1
        self.assertTrue(self.update()["popup"])
        self.assertEqual(self.post(update_later="2.0.1"), 200)
        self.assertFalse(self.update()["popup"])
        self.now += updates.LATER_SEC + 1
        self.assertTrue(self.update()["popup"])

    def test_later_keeps_the_other_settings_and_takes_only_a_version(self):
        self.post(update_later="2.0.0")
        self.assertTrue(server.load_config()["check_updates"])
        for bad in ("", "soon", "<b>1.0.0</b>", None):
            self.assertEqual(self.post(update_later=bad), 400, bad)
        self.assertEqual(server.load_config()["update_later"]["version"], "2.0.0")

    def test_a_damaged_later_is_ignored(self):
        for saved in ("2.0.0", [], {}, {"version": 2, "until": 9e9}, {"version": "2.0.0"}, {"version": "2.0.0", "until": "x"},
                      {"version": "2.0.0", "until": True}, {"version": "2.0.0", "until": self.now + 400 * 86400}):
            self.assertFalse(updates.put_off(saved, "2.0.0"), saved)

    def test_never_during_a_set(self):
        self.played(minutes_ago=1)
        self.assertTrue(self.ask("GET", "/api/live")[1]["active"])
        got = self.update()
        self.assertEqual((got["update"]["version"], got["popup"]), ("2.0.0", False))
        self.played(minutes_ago=60)
        self.assertFalse(self.ask("GET", "/api/live")[1]["active"])
        self.assertTrue(self.update()["popup"])

    def test_not_before_the_library_is_read(self):
        self.patch(mock.patch.object(server, "library_ready", threading.Event()))
        got = self.update()  # a set could be running without Blendbook knowing yet
        self.assertEqual((got["update"]["version"], got["popup"]), ("2.0.0", False))


if __name__ == "__main__":
    unittest.main()
