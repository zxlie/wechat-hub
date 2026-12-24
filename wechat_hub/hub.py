"""Single-account receiver for a trusted local or SSH stdio channel."""

import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import closing
from pathlib import Path
from typing import BinaryIO

MAX_FRAME = 32 * 1024 * 1024
HASH = re.compile(r"[a-f0-9]{64}")


def _require(ok):
    if not ok:
        raise ValueError("invalid hub request")


def _directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o022
    ):
        raise ValueError("unsafe hub directory")


def _present(path, size):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("unsafe blob path")
    return info.st_size == size


def _validate(records):
    _require(isinstance(records, list))
    ids, sizes = set(), {}
    for row in records:
        _require(
            isinstance(row, dict)
            and set(row) == {"id", "chat", "time", "kind", "text", "media"}
        )
        _require(
            all(isinstance(row[key], str) for key in ("id", "chat", "kind", "text"))
        )
        _require(row["id"] and row["id"] not in ids)
        ids.add(row["id"])
        _require(type(row["time"]) is int and 0 <= row["time"] < 2**63)
        _require(isinstance(row["media"], list))
        for item in row["media"]:
            _require(isinstance(item, dict) and set(item) == {"path", "sha256", "size"})
            name, digest, size = item["path"], item["sha256"], item["size"]
            _require(isinstance(name, str) and name.startswith("media/"))
            _require("\x00" not in name and "\\" not in name)
            _require(all(p and not p.startswith(".") for p in name.split("/")))
            _require(type(size) is int and size >= 0 and isinstance(digest, str))
            if digest == "":
                _require(size == 0)
                continue
            _require(HASH.fullmatch(digest) and sizes.setdefault(digest, size) == size)
    return sizes


def _store(reader, blobs, digest, remaining):
    checksum = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=blobs, delete=False) as stream:
        temp = Path(stream.name)
        try:
            while remaining:
                chunk = reader.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise EOFError("incomplete blob")
                stream.write(chunk)
                checksum.update(chunk)
                remaining -= len(chunk)
            if checksum.hexdigest() != digest:
                raise ValueError("blob digest mismatch")
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temp, blobs / digest)
        finally:
            temp.unlink(missing_ok=True)


def _changed(db, matches, items):
    _require(isinstance(items, dict))
    for key, digest in items.items():
        _require(key and isinstance(digest, str) and HASH.fullmatch(digest))
        row = db.execute(
            "SELECT fingerprint,media FROM messages WHERE id=?", (key,)
        ).fetchone()
        if not row or row[0] != digest:
            yield key
        elif any(
            item["sha256"] and not matches(item["sha256"], item["size"])
            for item in json.loads(row[1])
        ):
            yield key


def _commit(db, records):
    counts = dict(inserted=0, updated=0, retried=0)
    with db:
        db.execute("BEGIN IMMEDIATE")
        for record in records:
            packed = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
            fingerprint = hashlib.sha256(packed).hexdigest()
            previous = db.execute(
                "SELECT fingerprint FROM messages WHERE id=?", (record["id"],)
            ).fetchone()
            if previous is None:
                counts["inserted"] += 1
            elif previous[0] != fingerprint:
                counts["updated"] += 1
            else:
                counts["retried"] += 1
            result = db.execute(
                """INSERT INTO messages(id,chat,time,kind,text,media,fingerprint)
                VALUES (:id,:chat,:time,:kind,:text,:media,:fingerprint)
                ON CONFLICT(id) DO UPDATE SET time=excluded.time,
                kind=excluded.kind, text=excluded.text, media=excluded.media,
                fingerprint=excluded.fingerprint WHERE messages.chat=excluded.chat""",
                {
                    **record,
                    "media": json.dumps(record["media"]),
                    "fingerprint": fingerprint,
                },
            )
            _require(result.rowcount == 1)
    return counts


def serve(root: Path, reader: BinaryIO, writer: BinaryIO) -> None:
    """Read newline-delimited JSON, interleaved with raw bytes after put."""
    from .verify import _matches, verify

    blobs = root / "blobs"
    _directory(root)
    _directory(blobs)
    checked = {}

    def matches(digest, size):
        _require(HASH.fullmatch(digest))
        if not _present(blobs / digest, size):
            return False
        info = (blobs / digest).lstat()
        stamp = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, size)
        if digest not in checked or checked[digest][0] != stamp:
            directory = os.open(blobs, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                checked[digest] = stamp, _matches(directory, digest, size)
            finally:
                os.close(directory)
        return checked[digest][1]

    database = root / "hub.sqlite3"
    for suffix in ("", "-wal", "-shm", "-journal"):
        _present(root / (database.name + suffix), 0)
    with closing(sqlite3.connect(str(database), timeout=30)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("""CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY, chat TEXT, time INTEGER, kind TEXT,
            text TEXT, media TEXT, fingerprint TEXT NOT NULL)""")
        pending = None
        while True:
            line = reader.readline(MAX_FRAME + 1)
            _require(len(line) <= MAX_FRAME and line.endswith(b"\n"))
            request = json.loads(line)
            _require(isinstance(request, dict))
            op = request.get("op")
            if op == "check" and pending is None:
                reply = {"changed": list(_changed(db, matches, request.get("items")))}
            elif op == "verify" and pending is None:
                reply = verify(root)
            elif op == "plan" and pending is None:
                pending = request.get("records")
                sizes = _validate(pending)
                for record in pending:
                    existing = db.execute(
                        "SELECT chat FROM messages WHERE id=?", (record["id"],)
                    ).fetchone()
                    _require(existing is None or existing[0] == record["chat"])
                missing = {
                    key: size for key, size in sizes.items() if not matches(key, size)
                }
                reply = {"missing": list(missing)}
            elif op == "put" and pending is not None:
                digest, size = request.get("sha256"), request.get("size")
                _require(
                    isinstance(digest, str)
                    and type(size) is int
                    and missing.get(digest) == size
                )
                _store(reader, blobs, digest, size)
                del missing[digest]
                reply = {"stored": True}
            elif op == "commit" and pending is not None:
                reply = {"accepted": len(pending), **_commit(db, pending)}
                pending = None
            elif op == "end" and pending is None:
                reply = {"ok": True}
            else:
                raise ValueError("unexpected protocol operation")
            writer.write(json.dumps(reply).encode() + b"\n")
            writer.flush()
            if op == "end":
                return
