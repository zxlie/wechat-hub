"""Read-only audit of media referenced by a Hub snapshot."""

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

from .hub import HASH, _present


def _matches(directory, digest, size):
    # Avoid following symlinks or blocking on a FIFO, even after a file swap.
    info = os.stat(digest, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != size:
        return False
    fd = os.open(digest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(fd)
        if not os.path.samestat(info, opened) or opened.st_nlink != 1:
            return False
        checksum = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
        return checksum.hexdigest() == digest


def verify(root: Path) -> dict:
    """Count unique expected blobs, missing/corrupt blobs, and unavailable references."""
    if root.is_symlink():
        raise ValueError("unsafe hub root")
    database = root / "hub.sqlite3"
    for suffix in ("", "-wal", "-shm", "-journal"):
        _present(root / (database.name + suffix), 0)
    counts = dict(records=0, blobs=0, missing=0, corrupt=0, unavailable=0)
    expected = {}
    uri = database.absolute().as_uri() + "?mode=ro"
    # Release the database read lock before scanning potentially large videos.
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        for (media,) in db.execute("SELECT media FROM messages"):
            counts["records"] += 1
            for item in json.loads(media):
                digest, size = item["sha256"], item["size"]
                if digest == "" and size == 0:
                    counts["unavailable"] += 1
                    continue
                if (
                    not isinstance(digest, str)
                    or not HASH.fullmatch(digest)
                    or type(size) is not int
                    or size < 0
                    or expected.setdefault(digest, size) != size
                ):
                    raise ValueError("invalid hub media metadata")
    counts["blobs"] = len(expected)
    try:
        directory = os.open(
            root / "blobs", os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
        )
    except FileNotFoundError:
        counts["missing"] = counts["blobs"]
        return counts
    try:
        for digest, size in expected.items():
            try:
                if not _matches(directory, digest, size):
                    counts["corrupt"] += 1
            except FileNotFoundError:
                counts["missing"] += 1
    finally:
        os.close(directory)
    return counts
