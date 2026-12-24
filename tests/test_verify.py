import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from wechat_hub.hub import serve
from wechat_hub.verify import verify


class VerifyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "hub"
        data = b"v" * (1024 * 1024 + 10)
        digest = hashlib.sha256(data).hexdigest()
        self.path = self.root / "blobs" / digest
        media = [
            {"path": "media/v.mp4", "sha256": digest, "size": len(data)},
            {"path": "media/p.jpg", "sha256": "", "size": 0},
        ]
        rows = [
            dict(id=key, chat="demo", time=1, kind="video", text="", media=media)
            for key in ("first", "second")
        ]
        commands = [{"op": "plan", "records": rows}, {"op": "commit"}, {"op": "end"}]
        serve(
            self.root,
            io.BytesIO(b"".join(json.dumps(c).encode() + b"\n" for c in commands)),
            io.BytesIO(),
        )
        self.path.write_bytes(data)

    def test_counts_unique_blobs_and_unavailable_references(self):
        self.assertEqual(
            verify(self.root),
            dict(records=2, blobs=1, missing=0, corrupt=0, unavailable=2),
        )
        with self.path.open("r+b") as file:
            file.seek(-1, os.SEEK_END)
            file.write(b"x")
        self.assertEqual(verify(self.root)["corrupt"], 1)
        self.path.unlink()
        self.assertEqual(verify(self.root)["missing"], 1)
        self.path.parent.rmdir()
        self.assertEqual(verify(self.root)["missing"], 1)

    def test_unsafe_blobs(self):
        other = self.path.rename(self.root / "other")
        self.path.symlink_to(other)
        self.assertEqual(verify(self.root)["corrupt"], 1)
        self.path.unlink()
        os.link(other, self.path)
        self.assertEqual(verify(self.root)["corrupt"], 1)
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertEqual(verify(self.root)["corrupt"], 1)

    def test_unsafe_directory(self):
        folder = self.path.parent
        target = folder.rename(self.root / "elsewhere")
        folder.symlink_to(target)
        with self.assertRaises(OSError):
            verify(self.root)
