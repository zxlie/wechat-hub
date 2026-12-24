"""Opt-in login agent for one WeChat Hub configuration per macOS user."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "io.github.zxlie.wechat-hub"


def _launchctl(*args):
    return subprocess.run(
        ["/bin/launchctl", *args], capture_output=True, text=True, timeout=30
    )


def _job(home, interval):
    return {
        "Label": LABEL,
        "ProgramArguments": [
            sys.executable,
            "-m",
            "wechat_hub",
            "--home",
            str(home),
            "sync",
        ],
        "WorkingDirectory": str(Path(__file__).resolve().parent.parent),
        "RunAtLoad": True,
        "StartInterval": interval,
        "ProcessType": "Background",
        "Umask": 0o077,
    }


def manage(action: str, home: Path, interval: int) -> dict:
    if action not in ("enable", "disable", "status"):
        raise ValueError("Expected enable, disable or status")
    if sys.platform != "darwin":
        if action == "status":
            return {"enabled": False, "supported": False}
        raise RuntimeError("Login agents require macOS")
    if action == "enable" and (type(interval) is not int or interval <= 0):
        raise ValueError("Interval must be a positive number of seconds")

    domain = f"gui/{os.getuid()}"
    target = f"{domain}/{LABEL}"
    path = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    home = home.expanduser().resolve()
    job = _job(home, interval)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise RuntimeError("Unexpected login agent path")
    existing = None
    if path.exists():
        with path.open("rb") as handle:
            existing = plistlib.load(handle)
        if not isinstance(existing, dict) or existing != _job(
            home, existing.get("StartInterval")
        ):
            raise RuntimeError(
                "Different login agent or configuration. Refusing to overwrite it."
            )

    current = _launchctl("print", target)
    loaded = current.returncode == 0
    paths = {line.strip() for line in current.stdout.splitlines()}
    if loaded and (not existing or f"path = {path}" not in paths):
        raise RuntimeError("Another service owns the login agent label")

    if action == "status":
        return {"enabled": loaded, "supported": True, "installed": bool(existing)}
    if action == "disable":
        if loaded and _launchctl("bootout", target).returncode:
            raise RuntimeError("Could not unload login agent")
        if existing:
            path.unlink()
        return {"enabled": False}
    if existing and existing != job:
        raise RuntimeError("Disable auto sync before changing its interval")
    if not loaded:
        if not existing:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as handle:
                os.fchmod(handle.fileno(), 0o600)
                plistlib.dump(job, handle)
        try:
            if _launchctl("bootstrap", domain, str(path)).returncode:
                raise RuntimeError(
                    "Could not load login agent in the current GUI session"
                )
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            if not existing:
                path.unlink()
            raise
    return {"enabled": True, "interval": interval}
