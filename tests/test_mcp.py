import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from wechat_hub import mcp


def request(method, **params):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def search(**arguments):
    return request("tools/call", name="search_messages", arguments=arguments)


HANDSHAKE = [
    request(
        "initialize",
        protocolVersion="2025-11-25",
        capabilities={},
        clientInfo={"name": "test", "version": "1"},
    ),
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
]


class MCPTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.db = self.root / "hub" / "hub.sqlite3"
        self.db.parent.mkdir()
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("CREATE TABLE messages(id,chat,time,kind,text,media)")
            connection.executemany(
                "INSERT INTO messages VALUES (?,?,?,?,?,?)",
                [
                    ("1", "allowed", 1, "text", "约定 old", "attachment"),
                    ("2", "allowed", 2, "text", "x" * 800 + "约定 new", "attachment"),
                    ("3", "other", 3, "text", "约定 secret", ""),
                    (
                        "directory:contact:allowed",
                        "allowed",
                        4,
                        "contact",
                        "约定 private",
                        "",
                    ),
                ],
            )

    def exchange(self, *messages):
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "wechat_hub.mcp",
                "--chat",
                "allowed",
                "--home",
                str(self.root),
            ],
            input="".join(json.dumps(m) + "\n" for m in messages),
            text=True,
            capture_output=True,
            check=True,
            timeout=10,
        )
        self.assertFalse(proc.stderr)
        for secret in ("secret", "private", "attachment"):
            self.assertNotIn(secret, proc.stdout)
        return [json.loads(line) for line in proc.stdout.splitlines()]

    def test_handshake_and_search(self):
        before = self.db.read_bytes()
        init, tools, match, empty = self.exchange(
            *HANDSHAKE,
            request("tools/list"),
            search(query="约定", limit=1),
            search(query="%"),
        )
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(
            [t["name"] for t in tools["result"]["tools"]], ["search_messages"]
        )
        rows = json.loads(match["result"]["content"][0]["text"])
        self.assertEqual(len(rows), 1)
        self.assertIn("约定 new", rows[0]["snippet"])
        self.assertLessEqual(len(rows[0]["snippet"]), 512)
        self.assertEqual(json.loads(empty["result"]["content"][0]["text"]), [])
        self.assertEqual(before, self.db.read_bytes())

    def test_reject_scope_changes_and_early_calls(self):
        replies = self.exchange(
            search(query="约定"),
            *HANDSHAKE,
            search(query="约定", chat="other"),
            search(query=" "),
            search(query="约定", limit=21),
            request("tools/call", name="write", arguments={}),
            request("ping"),
        )
        self.assertEqual(replies[-1]["result"], {})
        for i in (0, 2, 3, 4, 5):
            self.assertIn("error", replies[i])

    def test_missing_database_is_not_created(self):
        self.db.unlink()
        result = self.exchange(*HANDSHAKE, search(query="约定"))[-1]["result"]
        self.assertTrue(result["isError"])
        self.assertFalse(self.db.exists())

    @patch("wechat_hub.mcp.HTTPConnection")
    def test_semantic_opt_in_scope_ranking_and_redirect(self, http):
        params = {"name": "semantic_search", "arguments": {"query": "承诺", "limit": 1}}
        with self.assertRaises(ValueError):
            mcp.call(self.db, "allowed", params)
        http.assert_not_called()
        response = http.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"embeddings":[[1,0],[0,1],[1,0]]}'
        result = mcp.call(self.db, "allowed", params, "test-model")
        http.assert_called_once_with("127.0.0.1", 11434, timeout=30)
        method, path, body, headers = http.return_value.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/embed"))
        self.assertEqual(
            json.loads(body),
            {"model": "test-model", "input": ["承诺", "x" * 512, "约定 old"]},
        )
        self.assertEqual(
            [r["time"] for r in json.loads(result["content"][0]["text"])], [1]
        )
        response.status = 302
        self.assertTrue(mcp.call(self.db, "allowed", params, "test-model")["isError"])
        self.assertEqual(http.return_value.request.call_count, 2)
