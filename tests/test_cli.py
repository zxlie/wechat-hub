import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path


class EndToEnd(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.src = self.base / "export"
        self.home = self.base / "state"
        (self.src / "media").mkdir(parents=True)
        self.args = ["init", "--source", str(self.src), "--authorized", "--since", "0"]
        self.env = dict(os.environ, HOME=str(self.base))

    def cli(self, *args, ok=True):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "wechat_hub", "--home", str(self.home), *args],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        if ok:
            return json.loads(result.stdout)
        return result.stderr

    def write(self, rows):
        (self.src / "messages.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in rows)
        )

    def test_late_media_and_repair(self):
        rows = [
            dict(
                id=str(i),
                chat="group",
                time=100,
                kind="image",
                text="example",
                media=["media/pic"],
            )
            for i in range(104)
        ]
        self.write(rows + [dict(id="other", chat="skip", time=100, kind="text")])
        self.assertEqual(self.cli(*self.args, "--chat", "group")["unavailable"], 104)
        (self.src / "media/pic").write_bytes(b"late")
        self.assertEqual(self.cli("sync")["uploaded"], 1)
        self.assertEqual(self.cli("sync")["accepted"], 0)
        next((self.home / "hub/blobs").iterdir()).unlink()
        self.assertEqual(self.cli("sync")["uploaded"], 1)
        rows[0]["text"] = "changed"
        self.write(rows)
        changed = self.cli("sync")
        self.assertEqual(
            (changed["accepted"], changed["updated"], changed["inserted"]), (1, 1, 0)
        )
        self.assertEqual(len(self.cli("search", "changed")), 1)
        self.assertEqual(self.cli("doctor")["receiver"], "ok")
        self.assertEqual(self.cli("verify")["records"], 104)
        self.cli(*self.args, "--all-chats", ok=False)

    def test_simulated_ssh_transport(self):
        # Execute the real receiver command with an isolated remote HOME.
        remote = self.base / "remote"
        dest = remote / ".local/share/wechat-hub/v0.2.3"
        dest.parent.mkdir(parents=True)
        dest.symlink_to(Path(__file__).resolve().parents[1])
        ssh = self.base / "ssh"
        ssh.write_text(
            '#!/bin/sh\nfor arg do last=$arg; done\nexport HOME="$HOME/remote"\nexec sh -c "$last"\n'
        )
        ssh.chmod(0o700)
        self.env["PATH"] = str(self.base) + os.pathsep + self.env["PATH"]
        self.write([dict(id="1", time=1, chat="a", kind="text")])
        self.cli(
            *self.args, "--all-chats", "--host", "-oProxyCommand=invalid", ok=False
        )
        self.assertEqual(
            self.cli(*self.args, "--all-chats", "--host", "example")["accepted"], 1
        )
        with closing(sqlite3.connect(remote / ".wechat-hub/hub/hub.sqlite3")) as db:
            self.assertEqual(
                db.execute("select count(*) from messages").fetchone()[0], 1
            )
        self.assertFalse((self.home / "hub").exists())

    def test_preflight_local_only(self):
        self.write([dict(id="one", time=1, chat="private", kind="text", text="secret")])
        info = self.cli("preflight", "--source", str(self.src))
        self.assertEqual(info["sample_records"], 1)
        self.assertEqual(info["automatic_updates"], "unverified")
        self.assertFalse(info["decrypts_messages"])
        self.assertFalse(info["direct_wechat_capture"])
        self.assertNotIn("secret", json.dumps(info))
        self.assertFalse(self.home.exists())

    def test_preflight_stops_without_records(self):
        self.cli("preflight", ok=False)
        self.write([])
        self.cli("preflight", "--source", str(self.src), ok=False)
        (self.src / "messages.jsonl").write_text("invalid")
        self.cli("preflight", "--source", str(self.src), ok=False)
        self.assertFalse(self.home.exists())

    def test_demo(self):
        self.assertEqual(self.cli("demo")["repeat"]["uploaded"], 0)
        self.assertFalse(self.home.exists())

    def test_scope_mismatch_stops_before_pair(self):
        self.write([dict(id="one", time=1, chat="group", kind="text")])
        ssh = self.base / "ssh"
        ssh.write_text('#!/bin/sh\ntouch "$HOME/contacted"\nexit 1\n')
        ssh.chmod(0o700)
        self.env["PATH"] = str(self.base) + os.pathsep + self.env["PATH"]
        error = self.cli(
            *self.args, "--chat", "absent", "--host", "example", "--pair", ok=False
        )
        self.assertIn("NoMatchingMessages", error)
        self.assertFalse((self.base / "contacted").exists())
        self.assertFalse((self.home / "config.json").exists())
        self.assertEqual(
            self.cli(*self.args, "--chat", "absent", "--allow-empty")["state"],
            "waiting",
        )

    def test_corruption_fails_audit_then_recovers(self):
        self.write([dict(id="one", time=1, chat="a", kind="image", media=["media/a"])])
        (self.src / "media/a").write_bytes(b"good")
        self.cli(*self.args, "--all-chats")
        blob = next((self.home / "hub/blobs").iterdir())
        blob.write_bytes(b"oops")
        self.cli("verify", ok=False)
        self.assertEqual(self.cli("sync")["uploaded"], 1)
        self.assertEqual(blob.read_bytes(), b"good")
        self.assertEqual(self.cli("verify")["corrupt"], 0)

    def test_interrupted_batch_replay(self):
        from contextlib import contextmanager
        from unittest.mock import patch

        from wechat_hub import __main__, transport

        self.write([dict(id=str(i), time=1, chat="a", kind="text") for i in range(101)])
        self.home.mkdir(mode=0o700)
        cfg = dict(source=str(self.src), host="", since=0, chats=[])
        original = transport.session

        @contextmanager
        def flaky(home, host):
            with original(home, host) as call:
                checks = 0

                def interrupt(op, **kw):
                    nonlocal checks
                    if op == "check":
                        checks += 1
                        if checks == 2:
                            raise ConnectionError()
                    return call(op, **kw)

                yield interrupt

        with (
            patch.object(transport, "session", flaky),
            self.assertRaises(ConnectionError),
        ):
            __main__.run(self.home, cfg)
        status = json.loads((self.home / "status.json").read_text())
        self.assertEqual((status["state"], status["accepted"]), ("failed", 100))
        self.assertEqual(transport.sync(self.home, cfg)["accepted"], 1)
        self.assertEqual(self.cli("verify")["records"], 101)
