"""
The optional check for a newer Blendbook: off until you say yes, on the first run or in Settings, and then at most once a day.
It asks GitHub for the latest release and sends nothing about you or your library.

Blendbook never installs an update itself. It opens the right installer, or says how to update a copy run from source.
"""

from __future__ import annotations

import json
import platform
import re
import subprocess
import threading
import time
import urllib.request

import online
import paths

LATEST_URL = "https://api.github.com/repos/ujjaidasani/blendbook/releases/latest"
RELEASES_PREFIX = "https://github.com/ujjaidasani/blendbook/releases/"
CHECK_EVERY_SEC = 86400
RETRY_SEC = 15 * 60  # after a check that got no proper answer: offline, rate limited, or a Wi-Fi sign-in page
LATER_SEC = 7 * 86400  # how long "Later" keeps the popup away for that version

_lock = threading.Lock()  # one question to GitHub at a time, however many tabs are open
_last: dict = {"at": 0.0, "ok": True, "result": None}


def version_tuple(v: str | None) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,5})", (v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def mac_arch() -> str:
    """This Mac's own chip. The Intel app on an Apple Silicon Mac is told x86_64, but should move to the arm64 one."""
    if platform.machine() != "x86_64":
        return "arm64"
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return "x86_64"
    return "arm64" if out.strip() == "1" else "x86_64"


def install_kind() -> str:
    """How this copy gets updated: with the "mac" or "windows" installer, or from "source"."""
    if not paths.FROZEN:
        return "source"
    return "windows" if paths.IS_WINDOWS else "mac"


def installer_name(version: str) -> str | None:
    """The file packaging/ builds for this computer, or None for a copy run from source."""
    kind = install_kind()
    if kind == "source":
        return None
    return f"Blendbook-{version}-windows-setup.exe" if kind == "windows" else f"Blendbook-{version}-mac-{mac_arch()}.dmg"


def installer_url(release: dict, tag: str, version: str) -> str | None:
    """This computer's installer, if the release has it at exactly the address GitHub gives this project's files."""
    name = installer_name(version)
    if not name:
        return None
    expected = f"{RELEASES_PREFIX}download/{tag}/{name}"
    assets = release.get("assets")
    for a in assets if isinstance(assets, list) else []:
        if isinstance(a, dict) and a.get("name") == name and a.get("browser_download_url") == expected:
            return expected
    return None


def newer_release(release: dict, current: str) -> dict | None:
    """The release, if it's newer than this copy. The answer is untrusted: only a plain version and links to this
    project's own release page and installers get through. "download" is None when there's no installer to offer."""
    if not isinstance(release, dict):
        return None
    tag, url = release.get("tag_name"), release.get("html_url")
    found, have = version_tuple(tag if isinstance(tag, str) else None), version_tuple(current)
    if not found or not have or found <= have:
        return None
    # the whole address, not just its start: a browser would follow "releases/../../someone/else" out of this project
    if not isinstance(url, str) or not re.fullmatch(re.escape(RELEASES_PREFIX) + r"tag/v?[0-9.]{5,16}", url):
        return None
    version = ".".join(map(str, found))
    return {"version": version, "url": url, "download": installer_url(release, tag.strip(), version)}


def check(current: str) -> dict | None:
    """The newer release, if any. Failing quietly is right: being offline or rate limited isn't worth a message. It
    asks again sooner after a failure, and keeps offering a release it already found."""
    with _lock:
        waited = time.time() - _last["at"]
        if 0 <= waited < (CHECK_EVERY_SEC if _last["ok"] else RETRY_SEC):
            return _last["result"]
        _last.update(at=time.time(), ok=False)
        req = urllib.request.Request(LATEST_URL, headers={"Accept": "application/vnd.github+json", "User-Agent": f"Blendbook/{current}"})
        try:
            with urllib.request.urlopen(req, timeout=10, context=online._ssl_context()) as r:
                release = json.loads(r.read(1_000_000))
            if isinstance(release, dict) and isinstance(release.get("tag_name"), str):
                _last.update(ok=True, result=newer_release(release, current))
        except Exception:
            pass
        return _last["result"]


def later(version: str) -> dict:
    """What "Later" saves in the settings: no popup for this version, or an older one, until then."""
    return {"version": version, "until": time.time() + LATER_SEC}


def put_off(saved, version: str) -> bool:
    """Whether "Later" still covers this version. A newer version, or a date too far off to be ours, doesn't count."""
    if not isinstance(saved, dict) or not isinstance(saved.get("version"), str):
        return False
    until, had = saved.get("until"), version_tuple(saved["version"])
    if isinstance(until, bool) or not isinstance(until, (int, float)) or not had:
        return False
    return version_tuple(version) <= had and 0 < until - time.time() <= LATER_SEC
