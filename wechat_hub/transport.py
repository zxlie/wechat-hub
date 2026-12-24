"""Communicate with a self-hosted receiver using the same protocol locally and over SSH."""

import hashlib
import json
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from .source import batches, open_media

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "v0.2.2"
REMOTE = (
    f'cd "$HOME/.local/share/wechat-hub/{RELEASE}" && python3 -B -m wechat_hub receive'
)


def command(home, host):
    if not host:
        return [
            sys.executable,
            "-B",
            "-m",
            "wechat_hub",
            "--home",
            str(home),
            "receive",
        ]
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}", host):
        raise ValueError("Expected an SSH config alias")
    return [
        "ssh",
        "-T",
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oForwardAgent=no",
        "-oClearAllForwardings=yes",
        "-oConnectTimeout=15",
        "-oServerAliveInterval=15",
        "-oServerAliveCountMax=3",
        host,
        REMOTE,
    ]


def encode(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()


@contextmanager
def session(home, host):
    with subprocess.Popen(
        command(home, host), cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:

        def call(op, stream=None, **kwargs):
            header = encode(dict(op=op, **kwargs))
            if len(header) >= 32 * 1024 * 1024:
                raise ValueError("Batch too large")
            proc.stdin.write(header + b"\n")
            if stream is not None:
                left = kwargs["size"]
                while left:
                    data = stream.read(min(left, 1024 * 1024))
                    if not data:
                        raise EOFError("Media changed during transfer")
                    proc.stdin.write(data)
                    left -= len(data)
            proc.stdin.flush()
            line = proc.stdout.readline(32 * 1024 * 1024)
            if not line.endswith(b"\n"):
                raise ConnectionError("Receiver unavailable")
            return json.loads(line)

        try:
            yield call
            if call("end").get("ok") is not True or proc.wait(timeout=15):
                raise ConnectionError("Receiver did not finish")
        finally:
            if proc.poll() is None:
                proc.kill()


def sync(home, cfg, stats=None):
    root = Path(cfg["source"])
    if stats is None:
        stats = {}
    stats.update(
        scanned=0,
        messages=0,
        accepted=0,
        inserted=0,
        updated=0,
        retried=0,
        uploaded=0,
        unavailable=0,
        deferred=0,
    )
    pending = set()
    uploads = []
    with session(home, cfg["host"]) as call:
        for group in batches(
            root,
            cfg["since"],
            cfg["chats"],
            home / "cache.db",
            cfg.get("include_directory", False),
        ):
            stats["scanned"] += len(group)
            stats["messages"] += sum(
                not r["id"].startswith("directory:") for r in group
            )
            fingerprints = {
                r["id"]: hashlib.sha256(encode(r)).hexdigest() for r in group
            }
            changed = set(call("check", items=fingerprints)["changed"])
            records = [r for r in group if r["id"] in changed]
            stats["unavailable"] += sum(
                not m["sha256"] for r in group for m in r["media"]
            )
            if not records:
                continue
            missing = set(call("plan", records=records)["missing"])
            receipt = call("commit")
            if receipt["accepted"] != len(records):
                raise RuntimeError("Incomplete batch")
            stats["accepted"] += len(records)
            for key in ("inserted", "updated", "retried"):
                stats[key] += receipt[key]
            if missing:
                uploads.append(
                    [
                        r
                        for r in records
                        if any(m["sha256"] in missing for m in r["media"])
                    ]
                )
                pending.update(missing)
                stats["deferred"] = len(pending)

    # Reuse the original selection even if the producer publishes another snapshot.
    if pending:
        with session(home, cfg["host"]) as call:
            for records in uploads:
                missing = set(call("plan", records=records)["missing"])
                for r in records:
                    for m in r["media"]:
                        digest = m["sha256"]
                        if digest not in pending:
                            continue
                        if digest in missing:
                            try:
                                stream = open_media(root, m["path"])
                                with stream as f:
                                    result = call(
                                        "put", f, sha256=digest, size=m["size"]
                                    )
                            except FileNotFoundError:
                                continue
                            if result.get("stored") is not True:
                                raise RuntimeError("Media not stored")
                            stats["uploaded"] += 1
                        pending.remove(digest)
                        stats["deferred"] = len(pending)
                if call("commit")["accepted"] != len(records):
                    raise RuntimeError("Incomplete media batch")
    stats["deferred"] = len(pending)
    return stats


def install_receiver(home, host):
    """Install the exact local release commit in a fresh, private remote checkout."""
    if not host:
        raise ValueError("Provide a verified SSH alias")
    argv = command(home, host)
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Unexpected Git revision")
    dest = f'"$HOME/.local/share/wechat-hub/{RELEASE}"'
    argv[-1] = (
        "set -eu; umask 077; python3 -c 'import sys;sys.exit(sys.version_info < (3,9))'; "
        f"if [ ! -e {dest} ]; then "
        f"git clone -q --depth 1 --branch {RELEASE} https://github.com/zxlie/wechat-hub.git {dest}; fi; "
        f'cd {dest}; test "$(git rev-parse HEAD)" = {commit}; '
        'test -z "$(git status --porcelain --untracked-files=all)"'
    )
    subprocess.run(argv, check=True, timeout=180, stdin=subprocess.DEVNULL)
    with session(home, host) as call:
        call("check", items={})
    return {"paired": True, "revision": commit}
