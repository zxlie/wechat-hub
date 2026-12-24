import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wechat_hub.source import batches


class ValidationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "messages.jsonl"
        self.cache = self.root / "cache.sqlite3"
        self.rows = [
            dict(id=str(i), time=1, chat="demo", kind="text") for i in range(100)
        ]
        self.write(self.rows)

    def write(self, rows):
        self.file.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_malformed_tail_fails_before_first_batch(self):
        with self.file.open("a") as out:
            out.write("{")
        with self.assertRaises(ValueError):
            next(batches(self.root, 0, [], self.cache))

    def test_duplicate_across_batch_boundary(self):
        self.write(self.rows + [dict(self.rows[0], chat="second")])
        with self.assertRaises(ValueError):
            next(batches(self.root, 0, [], self.cache))

    def test_invalid_time_and_media_at_tail(self):
        for change in (dict(time=-1), dict(time=2**63), dict(media=["../secret"])):
            self.write(self.rows + [dict(self.rows[0], id="101", **change)])
            with self.subTest(change=change), self.assertRaises(ValueError):
                next(batches(self.root, 0, [], self.cache))

    def test_invalid_directory_fails_before_first_batch(self):
        (self.root / "contacts.jsonl").write_text(
            '{"id":"demo","time":-1,"text":"Alice"}'
        )
        with self.assertRaises(ValueError):
            next(batches(self.root, 0, [], self.cache, True))

    def test_selected_rows_only_and_cleanup_on_close(self):
        self.write(
            self.rows + [dict(self.rows[0], id="101", chat="other", media=["media/a"])]
        )
        with patch("wechat_hub.source.open_media", side_effect=AssertionError):
            self.assertEqual(
                list(batches(self.root, 1, ["demo"], self.cache))[0][0]["chat"], "demo"
            )
        self.assertEqual(set(self.root.iterdir()), {self.file, self.cache})

    def test_invalid_scope(self):
        for since, chats in [(-1, []), (True, []), (0, [""]), (0, "demo")]:
            with self.subTest(since=since, chats=chats), self.assertRaises(ValueError):
                next(batches(self.root, since, chats, self.cache))
