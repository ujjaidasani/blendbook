"""Start a built Blendbook, check it answers and reads as Blendbook, then quit it from its own API. Used by CI."""

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

exe, port = sys.argv[1], 8099
base = f"http://localhost:{port}"

subprocess.run([exe, "--self-test"], check=True, timeout=120)


def explain(app: subprocess.Popen, log: str) -> None:
    """Why it didn't start: the packaged app writes to a log file, which would be gone once this check ends."""
    code = app.poll()
    print("The app is still running but isn't answering." if code is None else f"The app quit by itself, exit code {code}.")
    if os.path.isfile(log):
        with open(log, encoding="utf-8", errors="replace") as f:
            print(f"--- server.log\n{f.read()[-8000:]}\n---")
    else:
        print("It hadn't written a log yet.")
    if code is None and sys.platform == "darwin":  # what it's busy with
        try:
            out = subprocess.run(["sample", str(app.pid), "2"], capture_output=True, text=True, timeout=30).stdout
            print(out[:15000])
        except (OSError, subprocess.SubprocessError) as e:
            print(f"Couldn't look inside it: {e}")
    sys.stdout.flush()


# Windows can't delete the log while the app still has it open
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    env = {**os.environ, "PORT": str(port), "BLENDBOOK_DATA": os.path.join(tmp, "data"),
           "BLENDBOOK_RECORDINGS": os.path.join(tmp, "rec"), "REKORDBOX_DIR": os.path.join(tmp, "none")}
    started = time.monotonic()
    app = subprocess.Popen([exe, "--no-browser"], env=env)
    try:
        for _ in range(120):
            try:
                with urllib.request.urlopen(f"{base}/api/status", timeout=2) as r:
                    status = json.loads(r.read())
                print(f"answered after {time.monotonic() - started:.1f} s")
                break
            except OSError:
                if app.poll() is not None:
                    explain(app, os.path.join(tmp, "data", "server.log"))
                    sys.exit("The app quit instead of starting.")
                time.sleep(0.5)
        else:
            explain(app, os.path.join(tmp, "data", "server.log"))
            sys.exit("The app didn't start within a minute.")
        assert status["found"] is False and status["version"], status
        with urllib.request.urlopen(f"{base}/", timeout=5) as r:
            assert b"Blendbook" in r.read()
        req = urllib.request.Request(f"{base}/api/quit", data=b"{}", headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()
        app.wait(timeout=30)
        print("smoke test ok")
    finally:
        if app.poll() is None:
            app.kill()
