"""WeChat Hub CLI. Configuration and data live outside the checkout."""

import argparse
import fcntl
import json
import os
import signal
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from . import auto, hub, transport


class NoMatchingMessages(ValueError):
    """The approved selection has no messages."""


def save(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp)
    os.replace(tmp.name, path)


def parser():
    p = argparse.ArgumentParser(prog="wechat-hub")
    p.add_argument("--home", type=Path, default=Path.home() / ".wechat-hub")
    commands = p.add_subparsers(dest="action", required=True)
    commands.add_parser("preflight").add_argument("--source", type=Path)
    setup = commands.add_parser("init")
    setup.add_argument("--source", required=True, type=Path)
    setup.add_argument("--host", default="", help="verified SSH alias, omit for local")
    scope = setup.add_mutually_exclusive_group(required=True)
    scope.add_argument("--all-chats", action="store_true")
    scope.add_argument("--chat", action="append")
    history = setup.add_mutually_exclusive_group()
    history.add_argument("--since", type=int, help="inclusive Unix timestamp")
    history.add_argument("--history-hours", type=int)
    setup.add_argument("--interval", type=int, default=300)
    setup.add_argument("--include-directory", action="store_true")
    commands.add_parser("pair").add_argument("--host", required=True)
    commands.add_parser("verify").add_argument("--host", default="")
    setup.add_argument("--pair", action="store_true")
    setup.add_argument("--allow-empty", action="store_true")
    setup.add_argument("--auto", action="store_true")
    setup.add_argument("--authorized", required=True, action="store_true")
    commands.add_parser("auto").add_argument(
        "mode", choices=["enable", "disable", "status"]
    )
    commands.add_parser("search").add_argument("query")
    for name in ["receive", "doctor", "sync", "status", "uninstall", "demo"]:
        commands.add_parser(name)
    return p


def demo():
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        root = home / "export"
        (root / "media").mkdir(parents=True)
        with (root / "messages.jsonl").open("w") as out:
            for i, kind in enumerate(
                ["text", "image", "voice", "video", "file", "emoji"]
            ):
                media = []
                if i:
                    media.append("media/" + kind)
                    (root / media[0]).write_bytes(kind.encode())
                print(
                    json.dumps(
                        dict(
                            id=str(i),
                            chat="example",
                            time=1,
                            kind=kind,
                            text="sample",
                            media=media,
                        )
                    ),
                    file=out,
                )
        cfg = dict(source=str(root), since=0, chats=[], host="")
        first = transport.sync(home, cfg)
        second = transport.sync(home, cfg)
        if first["accepted"] != 6 or first["uploaded"] != 5 or second["accepted"]:
            raise RuntimeError("Unexpected demo results")
        return {"first": first, "repeat": second}


def run(home, cfg):
    status = home / "status.json"
    with (home / "sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        start = int(time.time())
        save(status, dict(start=start, state="running"))
        stats = {}
        try:

            def timeout(*_):
                raise TimeoutError("Sync deadline reached")

            signal.signal(signal.SIGALRM, timeout)
            signal.alarm(3600)
            transport.sync(home, cfg, stats)
            state = "partial" if stats["unavailable"] or stats["deferred"] else "ok"
            if not stats["messages"]:
                state = "waiting"
            result = dict(start=start, finished=int(time.time()), state=state, **stats)
            save(status, result)
            return result
        except Exception as exc:
            save(
                status,
                dict(
                    start=start,
                    finished=int(time.time()),
                    state="failed",
                    error=type(exc).__name__,
                    **stats,
                ),
            )
            raise
        finally:
            signal.alarm(0)


def preflight(source, since=0, chats=None, include_directory=False):
    """Inspect only an explicit input. No persisted state, network or login job."""
    from .source import batches

    result = {
        "direct_wechat_capture": False,
        "decrypts_messages": False,
        "requires_sender_remote_login": False,
        "source": "required",
        "sample_records": 0,
        "messages": 0,
        "automatic_updates": "unverified",
    }
    if source is None:
        return result
    with tempfile.TemporaryDirectory() as tmp:
        rows = batches(
            source.expanduser().absolute(),
            since,
            chats or [],
            Path(tmp) / "probe.db",
            include_directory,
        )
        try:
            count = 0
            for batch in rows:
                count = count or len(batch)
                result["messages"] += sum(
                    not r["id"].startswith("directory:") for r in batch
                )
        finally:
            rows.close()
    result.update(
        source="readable" if result["messages"] else "empty", sample_records=count
    )
    return result


def main(args):
    if args.action == "preflight":
        return preflight(args.source)
    if args.action == "demo":
        return demo()
    home = args.home.expanduser().absolute()
    hub._directory(home)
    if home.stat().st_mode & 0o077:
        raise ValueError("Use a private state folder")
    if args.action == "pair":
        return transport.install_receiver(home, args.host)
    if args.action == "verify":
        from .verify import verify

        if args.host:
            with transport.session(home, args.host) as call:
                return call("verify")
        return verify(home / "hub")
    if args.action == "receive":
        hub.serve(home / "hub", sys.stdin.buffer, sys.stdout.buffer)
        return
    if args.action == "search":
        db = home / "hub/hub.sqlite3"
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            return [
                dict(row)
                for row in conn.execute(
                    "SELECT id,chat,time,kind,text,media FROM messages WHERE instr(text,?) "
                    "ORDER BY time DESC LIMIT 50",
                    (args.query,),
                )
            ]
    config = home / "config.json"
    status = home / "status.json"
    if args.action == "init":
        if args.auto and sys.platform != "darwin":
            raise RuntimeError("Login agents require macOS")
        if args.auto:
            auto.manage("status", home, args.interval)
        source = args.source.expanduser().resolve(strict=True)
        if not source.is_dir() or args.interval < 60 or (args.history_hours or 0) < 0:
            raise ValueError("Invalid source or schedule")
        if source == home or home in source.parents or source in home.parents:
            raise ValueError("Separate export and state directories")
        transport.command(home, args.host)
        if config.exists():
            raise FileExistsError("Already configured. Use sync or auto enable")
        since = (
            args.since
            if args.since is not None
            else int(time.time()) - 3600 * (args.history_hours or 0)
        )
        cfg = dict(
            source=str(source),
            chats=args.chat or [],
            since=max(0, since),
            interval=args.interval,
            host=args.host,
            include_directory=args.include_directory,
        )
        selected = preflight(
            source, cfg["since"], cfg["chats"], cfg["include_directory"]
        )
        if not selected["messages"] and not args.allow_empty:
            raise NoMatchingMessages()
        if args.pair:
            transport.install_receiver(home, args.host)
        result = run(home, cfg)
        if not result["messages"] and not args.allow_empty:
            raise NoMatchingMessages()
        with config.open("x") as out:
            json.dump(cfg, out)
        if args.auto:
            result["auto"] = auto.manage("enable", home, args.interval)
        return result
    if args.action == "uninstall":
        return auto.manage("disable", home, 300)
    cfg = json.loads(config.read_text())
    if args.action == "auto":
        return auto.manage(args.mode, home, cfg["interval"])
    if args.action == "sync":
        return run(home, cfg)
    if args.action == "doctor":
        root = Path(cfg["source"])
        info = preflight(
            root, cfg["since"], cfg["chats"], cfg.get("include_directory", False)
        )
        with transport.session(home, cfg["host"]) as call:
            call("check", items={})
        return dict(info, receiver="ok")
    return {
        "auto": auto.manage("status", home, cfg["interval"]),
        "last": json.loads(status.read_text()) if status.exists() else None,
    }


if __name__ == "__main__":
    os.umask(0o077)
    args = parser().parse_args()
    try:
        output = main(args)
        if output is not None:
            print(json.dumps(output, ensure_ascii=False))
            if args.action in ("preflight", "doctor") and not output["messages"]:
                sys.exit(2)
            if args.action == "verify" and any(
                output[k] for k in ("missing", "corrupt", "unavailable")
            ):
                sys.exit(2)
    except Exception as exc:
        print(
            json.dumps({"error": type(exc).__name__, "action": args.action}),
            file=sys.stderr,
        )
        sys.exit(1)
