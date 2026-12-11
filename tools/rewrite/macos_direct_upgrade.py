"""Exercise the unmodified macOS v4 updater in a disposable GitHub-hosted account."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import select
import sqlite3
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
VERSION = json.loads((ROOT / "rewrite/package.json").read_text())["version"]
BASE = "https://github.com/Eric-Hou1997/IMDb-Tech-Manager/releases/download"
OLD_ZIP = "ITM-v4.1.0-MacOS-AArch64-APP.zip"
OLD_SHA256 = "f186136e7335e8b56b26396939460ffb45b8bed08a1b925845c9c0c41b24bd9a"
IDENTIFIER = "io.github.eric-hou1997.itm"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bundle_version(app):
    return plistlib.loads((app / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"]


def request_update(endpoint, token, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    request = Request(endpoint, data=body, headers={"X-Manager-Token": token, "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=180) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"Update API HTTP {error.code}: {error.read(1024).decode()}") from None


def upgrade(app, registration):
    core = app / "Contents/MacOS/IMDbTechManagerCore"
    # The replacement helper waits for the host of the old core to exit.
    # Give it a dedicated parent with the same lifetime as the v4 window.
    command = ["/bin/sh", "-c", '"$1" --native-ui & child=$!; wait "$child"', "itm-host", str(core)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as host:
        if not select.select([host.stdout], [], [], 60)[0]:
            host.terminate()
            raise RuntimeError("Original v4 core did not send its native UI handshake")
        handshake = host.stdout.readline().strip()
        prefix = "IMDB_TECH_MANAGER_UI_URL="
        assert handshake.startswith(prefix), "Original core did not start"
        url = urlsplit(handshake[len(prefix):])
        assert url.scheme == "http" and url.hostname == "127.0.0.1" and url.port
        endpoint = f"http://127.0.0.1:{url.port}/api/update"
        token, = parse_qs(url.query)["token"]
        try:
            status = request_update(endpoint + "?force=1", token)
            assert status["current_version"] == "v4.1.0" and status["available"]
            assert status["latest_version"] == "v" + VERSION and status["source"] in ("github-api", "github-release-page"), status["latest_version"]
            print(f'Original v4.1.0 selected {status["latest_version"]} via {status["source"]}', flush=True)
            # v4 creates the real App login item on startup and retires the obsolete
            # background Agent item itself. Capture the exact surviving registration.
            legacy_bytes = registration.read_bytes()
            item = plistlib.loads(legacy_bytes)
            assert item["Label"] == "com.local.imdb-tech-manager.app"
            assert item["ProgramArguments"] == ["/usr/bin/open", "-gj", str(app), "--args", "--login-startup"]
            assert request_update(endpoint, token, {"update_id": status["update_id"]})["ok"] is True
            assert host.wait(timeout=60) == 0
            print("Original updater downloaded, verified and staged its selected release", flush=True)
            return legacy_bytes
        finally:
            if host.poll() is None:
                host.terminate()


def run(work, candidate):
    support = Path.home() / "Library/Application Support"
    manager = support / "IMDb Tech Manager"
    engine = support / "tmm-imdb-tech"
    state = support / IDENTIFIER
    label = "com.local.imdb-tech-manager" if candidate else "com.local.imdb-tech-manager.app"
    registration = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    registrations = [registration.parent / (name + ".plist") for name in
                     ("com.local.imdb-tech-manager", "com.local.imdb-tech-manager.app", IDENTIFIER)]
    if any(path.exists() for path in [manager, engine, state, *registrations]):
        raise RuntimeError("The runner already has ITM data")
    app = work / "IMDb Tech Manager.app"
    archive = candidate
    if not candidate:
        archive = work / OLD_ZIP
        subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error", "--retry", "2",
                        "-o", str(archive), f"{BASE}/v4.1.0/{OLD_ZIP}"], check=True)
        assert digest(archive) == OLD_SHA256, "Unexpected v4.1.0 release bytes"
    subprocess.run(["ditto", "-x", "-k", str(archive), str(work)], check=True)
    assert bundle_version(app) == (VERSION if candidate else "4.1.0")
    launcher = Path("Contents/MacOS/IMDbTechManagerLauncher")
    original_launcher = digest(app / launcher)
    media = work / "Movies"
    media.mkdir()
    nfo = media / "movie.nfo"
    nfo.write_bytes(b"\xef\xbb\xbf<movie><title>Upgrade sample</title></movie>\r\n")
    manager.mkdir()
    engine.mkdir()
    settings = {"language": "en-US", "auto_mode_on_app_start": False, "auto_mode_on_app_start_configured": True}
    if not candidate:
        settings.update(app_auto_start=True, app_auto_start_configured=True)
    (manager / "settings.json").write_text(json.dumps(settings))
    (engine / "config.json").write_text(json.dumps({"library_roots": {"movies": [str(media)], "tv": []}, "roots": [str(media)], "ai": {"enabled": False}}))
    original_nfo = digest(nfo)
    registration.parent.mkdir(exist_ok=True)
    legacy_bytes = plistlib.dumps({"Label": label, "ProgramArguments": [str(app / "Contents/MacOS/IMDbTechManagerCore"), "--agent"]})
    if candidate:
        registration.write_bytes(legacy_bytes)
    report = work / "events.jsonl"
    variables = {"REWRITE_PROBE_REPORT": str(report), "REWRITE_PROBE_AUTOCLOSE": "1"}
    for name, value in variables.items():
        subprocess.run(["launchctl", "setenv", name, value], check=True)
    try:
        if candidate:
            subprocess.run(["/usr/bin/open", "-n", str(app)], check=True)
        else:
            legacy_bytes = upgrade(app, registration)
        events = []
        for _ in range(120):
            if report.exists():
                events = [json.loads(line) for line in report.read_text().splitlines() if line]
                if any(event["event"] == "process-exit" for event in events):
                    break
            time.sleep(1)
        assert [event["event"] for event in events] == ["native-setup-complete", "frontend-mounted-ipc-roundtrip", "process-exit"], events
        assert all((event["product"], event["os"], event["arch"]) == ("ITM", "macos", "aarch64") for event in events)
        assert bundle_version(app) == VERSION
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        archived, = (state / "legacy-login-items").glob(label + "-*.plist")
        assert archived.read_bytes() == legacy_bytes and not registration.exists()
        with sqlite3.connect(f"file:{state / 'workspace.sqlite'}?mode=ro", uri=True) as db:
            config = json.loads(db.execute("SELECT body FROM configuration WHERE id=1").fetchone()[0])
        assert any(root["path"] == str(media) for root in config["roots"])
        assert config["locale"] == "en-US" and digest(nfo) == original_nfo
        if not candidate:
            new_item = plistlib.loads((registration.parent / (IDENTIFIER + ".plist")).read_bytes())
            assert new_item["Label"] == IDENTIFIER and new_item["ProgramArguments"] == [str(app / launcher), "--background"]
            backup, = (manager / "updates").glob("previous-*.app")
            assert bundle_version(backup) == "4.1.0" and digest(backup / launcher) == original_launcher
            print("Replacement retained the v4.1.0 bundle and automatically opened the upgraded application")
        print(f"v{VERSION} macOS ARM64: native frontend IPC, clean exit, old login-item handoff, library root, language and unchanged NFO verified")
    finally:
        for name in variables:
            subprocess.run(["launchctl", "unsetenv", name], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, help="Check first launch of a built ZIP before release")
    args = parser.parse_args()
    if (os.environ.get("RUNNER_ENVIRONMENT"), platform.system(), platform.machine()) != ("github-hosted", "Darwin", "arm64"):
        raise SystemExit("Use a disposable GitHub-hosted Apple Silicon runner")
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"], prefix="itm-upgrade-") as directory:
        run(Path(directory).resolve(), args.candidate.resolve() if args.candidate else None)
