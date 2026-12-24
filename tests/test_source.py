import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from wechat_hub.source import batches, open_media


class SourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "example"
        self.media = self.root / "media"
        self.media.mkdir(parents=True)
        self.cache = self.root.parent / "cache.sqlite3"
        self.jsonl = self.root / "messages.jsonl"
        self.record = dict(id="1", chat="A", time=42, kind="image", media=["media/a"])

    def rows(self, since=0, chats=()):
        return list(batches(self.root, since, list(chats), self.cache))

    def test_filters_and_late_media(self):
        self.jsonl.write_text(json.dumps(self.record))
        self.assertEqual([], self.rows(43))
        self.assertEqual([], self.rows(0, ["B"]))
        item = self.rows(42, ["A"])[0][0]
        self.assertEqual(item["media"], [dict(path="media/a", sha256="", size=0)])
        for value in (b"one", b"one", b"more"):
            (self.media / "a").write_bytes(value)
            item = self.rows()[0][0]
            self.assertEqual(
                item["media"][0]["sha256"], hashlib.sha256(value).hexdigest()
            )
            self.assertEqual(self.rows()[0][0], item)

    def test_batch_sizes_and_no_extra_fields(self):
        self.jsonl.write_text(
            "\n".join(
                json.dumps(dict(self.record, id=str(n), secret="x")) for n in range(201)
            )
        )
        result = self.rows()
        self.assertEqual([100, 100, 1], list(map(len, result)))
        self.assertNotIn("secret", result[0][0])

    def test_reject_unsafe_media(self):
        self.jsonl.write_text("private")
        (self.media / "link").symlink_to(self.jsonl)
        (self.media / "dir").symlink_to(self.root, target_is_directory=True)
        for path in [
            "media/../messages.jsonl",
            "media/link",
            "media/dir/messages.jsonl",
            "media/.hidden",
            "../outside",
            "media//x",
            "/tmp/file",
            "media/a\\b",
        ]:
            with self.subTest(path=path), self.assertRaises((OSError, ValueError)):
                with open_media(self.root, path):
                    self.fail("Unsafe path opened")

    def test_sqlite_and_ambiguous_export(self):
        db = self.root / "messages.sqlite3"
        with closing(sqlite3.connect(str(db))) as conn:
            conn.execute("CREATE TABLE messages(id,chat,time,kind,text,media)")
            conn.execute(
                "INSERT INTO messages VALUES(?,?,?,?,?,?)",
                ("2", "A", 101, "video", "test", '["media/v"]'),
            )
            conn.commit()
        self.assertEqual(self.rows()[0][0]["media"][0]["path"], "media/v")
        self.jsonl.touch()
        with self.assertRaises(ValueError):
            self.rows()

    def test_reject_bad_types_and_symlink(self):
        self.jsonl.write_text(json.dumps(dict(self.record, time=True)))
        with self.assertRaises(ValueError):
            self.rows()
        self.jsonl.unlink()
        self.jsonl.symlink_to(self.cache)
        with self.assertRaises(ValueError):
            self.rows()

    def test_mirror_snapshot_and_optional_media(self):
        db = self.root / "mirror.sqlite3"
        with closing(sqlite3.connect(str(db))) as conn:
            conn.executescript("""
                CREATE TABLE sample(source_db,source_table,source_key,chat_id,create_time,
                                    kind,sender_id,content_text);
                CREATE VIEW v_messages AS SELECT * FROM sample;
                INSERT INTO sample VALUES ('db','t',1,'A',43,34,'Alice','hello'),
                                          ('db','t',2,'',44,1,NULL,NULL),
                                          ('db','t',3,NULL,45,1,NULL,NULL),
                                          ('db','t',4,'B',46,1,NULL,NULL);
            """)
        digest = hashlib.sha256(db.read_bytes()).digest()
        result = self.rows()[0]
        self.assertEqual(len(result), 2)
        self.assertEqual(
            result[0],
            dict(
                id='["db","t","1"]',
                chat="A",
                time=43,
                kind="34",
                text="Alice: hello",
                media=[],
            ),
        )
        self.assertEqual(result[1]["text"], "")
        manifest = self.root / "media.jsonl"
        item = dict(
            source_db="db", source_table="t", source_key="1", media=["media/voice"]
        )
        manifest.write_text(json.dumps(item))
        (self.media / "voice").write_bytes(b"example")
        self.assertEqual(self.rows(43, ["A"])[0][0]["media"][0]["size"], 7)
        self.assertEqual(digest, hashlib.sha256(db.read_bytes()).digest())
        manifest.write_text(json.dumps(item) + "\n" + json.dumps(item))
        with self.assertRaises(ValueError):
            self.rows()
        manifest.unlink()
        manifest.symlink_to(db)
        with self.assertRaises(ValueError):
            self.rows()
        manifest.unlink()
        self.jsonl.touch()
        with self.assertRaises(ValueError):
            self.rows()
        self.jsonl.unlink()
        (self.root / "mirror.sqlite3-wal").touch()
        with self.assertRaises(ValueError):
            self.rows()

    def test_directory_metadata_requires_opt_in_and_respects_chats(self):
        self.jsonl.write_text(json.dumps(self.record))
        (self.root / "contacts.jsonl").write_text(
            '{"id":"A","text":"Alice"}\n{"id":"B","text":"Bob"}'
        )
        (self.root / "sessions.jsonl").write_text(
            '{"id":"A","text":"Title","time":9}\n{"id":"B","text":"Other"}'
        )
        self.assertEqual(self.rows(43), [])
        rows = list(batches(self.root, 43, ["A"], self.cache, include_directory=True))
        self.assertEqual(
            rows,
            [
                [
                    dict(
                        id="directory:contact:A",
                        chat="A",
                        kind="contact",
                        time=0,
                        text="Alice",
                        media=[],
                    ),
                    dict(
                        id="directory:session:A",
                        chat="A",
                        kind="session",
                        time=9,
                        text="Title",
                        media=[],
                    ),
                ]
            ],
        )
        self.assertEqual(len(list(batches(self.root, 43, [], self.cache, True))[0]), 4)

    def test_directory_limits_and_reserved_ids(self):
        self.jsonl.write_text(json.dumps(dict(self.record, id="directory:contact:A")))
        with self.assertRaises(ValueError):
            self.rows()
        self.jsonl.write_text(json.dumps(self.record))
        contacts = self.root / "contacts.jsonl"
        contacts.write_text(
            "\n".join(json.dumps(dict(id=str(n), text="user")) for n in range(100))
        )
        self.assertEqual(
            list(map(len, batches(self.root, 0, [], self.cache, True))), [100, 1]
        )
        contacts.unlink()
        contacts.symlink_to(self.jsonl)
        self.assertEqual(len(self.rows()[0]), 1)
        with self.assertRaises(ValueError):
            list(batches(self.root, 0, [], self.cache, True))
