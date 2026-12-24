import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from wechat_hub.hub import serve


def digest(data):
    return hashlib.sha256(data).hexdigest()


def frame(value):
    return json.dumps(value).encode() + b"\n"


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "hub"
        self.data = b"\x00\x80\nhello"
        self.sha = digest(self.data)
        self.item = {"path": "media/a", "sha256": self.sha, "size": len(self.data)}
        self.record = {
            "id": "one",
            "chat": "demo",
            "time": 1,
            "text": "你好",
            "kind": "video",
            "media": [self.item],
        }
        self.plan = {"op": "plan", "records": [self.record]}
        self.check = {
            "op": "check",
            "items": {
                "one": digest(
                    json.dumps(
                        self.record, sort_keys=True, separators=(",", ":")
                    ).encode()
                )
            },
        }
        self.put = {"op": "put", "sha256": self.sha, "size": len(self.data)}
        self.commit = {"op": "commit"}

    def send(self, *commands):
        raw = b"".join(c if isinstance(c, bytes) else frame(c) for c in commands)
        out = io.BytesIO()
        serve(self.root, io.BytesIO(raw + frame({"op": "end"})), out)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_retry_then_reuse(self):
        replies = self.send(
            self.plan,
            self.commit,
            self.check,
            self.plan,
            self.put,
            self.data,
            self.commit,
            self.check,
        )
        self.assertEqual(
            replies,
            [
                {"missing": [self.sha]},
                {"accepted": 1, "inserted": 1, "updated": 0, "retried": 0},
                {"changed": ["one"]},
                {"missing": [self.sha]},
                {"stored": True},
                {"accepted": 1, "inserted": 0, "updated": 0, "retried": 1},
                {"changed": []},
                {"ok": True},
            ],
        )
        blob = self.root / "blobs" / self.sha
        self.assertEqual(blob.read_bytes(), self.data)
        self.record["text"] = "updated"
        self.assertEqual(self.send(self.plan, self.commit)[0], {"missing": []})
        with closing(sqlite3.connect(self.root / "hub.sqlite3")) as db:
            self.assertEqual(
                db.execute("SELECT text FROM messages").fetchall(), [("updated",)]
            )
        blob.unlink()
        self.assertEqual(self.send(self.plan, self.commit)[0], {"missing": [self.sha]})

    def test_unavailable(self):
        self.item.update(sha256="", size=0)
        self.assertEqual(self.send(self.plan, self.commit)[0], {"missing": []})

    def test_same_size_corruption_is_repaired(self):
        self.send(self.plan, self.put, self.data, self.commit)
        blob = self.root / "blobs" / self.sha
        blob.write_bytes(b"x" * len(self.data))
        replies = self.send(
            {"op": "verify"},
            self.check,
            self.plan,
            self.put,
            self.data,
            self.commit,
            self.check,
            {"op": "verify"},
        )
        self.assertEqual(replies[0]["corrupt"], 1)
        self.assertEqual(replies[1], {"changed": ["one"]})
        self.assertEqual(replies[2], {"missing": [self.sha]})
        self.assertEqual(replies[-3], {"changed": []})
        self.assertEqual(replies[-2]["corrupt"], 0)
        self.assertEqual(blob.read_bytes(), self.data)

    def test_hash_once_per_session(self):
        from wechat_hub.verify import _matches

        self.send(self.plan, self.put, self.data, self.commit)
        with patch("wechat_hub.verify._matches", wraps=_matches) as matches:
            self.send(self.check, self.check, self.plan, self.commit)
            self.assertEqual(matches.call_count, 1)

    def test_id_conflict_cannot_change_chat(self):
        self.send(self.plan, self.commit)
        other = dict(self.record, chat="other")
        with self.assertRaises(ValueError):
            self.send({"op": "plan", "records": [other]}, self.commit)
        with closing(sqlite3.connect(self.root / "hub.sqlite3")) as db:
            self.assertEqual(
                db.execute("SELECT chat FROM messages").fetchall(), [("demo",)]
            )

    def test_bad_frames(self):
        for commands in [
            (self.commit,),
            (self.put,),
            (self.plan, self.put, b"x" * len(self.data)),
            (self.plan, dict(self.put, size=0)),
            (self.plan, self.plan),
        ]:
            with self.assertRaises(ValueError):
                self.send(*commands)
        with self.assertRaises(EOFError):
            serve(
                self.root,
                io.BytesIO(frame(self.plan) + frame(self.put) + b"x"),
                io.BytesIO(),
            )
        self.assertEqual(list((self.root / "blobs").iterdir()), [])
        self.assertEqual(self.send(self.check)[0], {"changed": ["one"]})

    def test_no_path_escape(self):
        self.send()
        link = self.root / "blobs" / self.sha
        link.symlink_to(self.root / "hub.sqlite3")
        with self.assertRaises(ValueError):
            self.send(self.plan)
        link.unlink()
        self.item["path"] = "media/../private"
        with self.assertRaises(ValueError):
            self.send(self.plan)
        (self.root / "hub.sqlite3-journal").symlink_to(self.root / "other")
        with self.assertRaises(ValueError):
            self.send()
