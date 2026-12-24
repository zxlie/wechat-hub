"""Read an explicitly selected, plaintext export. Never discover app data."""

import hashlib
import json
import os
import sqlite3
import stat
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def _open_file(root, parts):
    """Walk by directory descriptor so a swapped symlink cannot redirect a read."""
    flags = os.O_RDONLY | os.O_NOFOLLOW
    directory = os.open(root, flags | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Expected an ordinary export file without hard links")
        yield stream


def open_media(root: Path, relative: str):
    """Return a context manager for a file strictly below the export's media/."""
    if not isinstance(relative, str) or "\\" in relative or "\x00" in relative:
        raise ValueError("Invalid media path")
    parts = relative.split("/")
    if (
        len(parts) < 2
        or parts[0] != "media"
        or any(not p or p.startswith(".") for p in parts)
    ):
        raise ValueError("Expected a visible file below media/")
    return _open_file(root, parts)


def _mirror_id(row):
    parts = [row[name] for name in ("source_db", "source_table", "source_key")]
    if any(value is None or value == "" for value in parts):
        raise ValueError("Incomplete mirror message identifier")
    return json.dumps([str(value) for value in parts], separators=(",", ":"))


def _mirror_rows(conn, root, stage):
    stage.execute("CREATE TABLE links(id TEXT PRIMARY KEY, media TEXT NOT NULL)")
    manifest = root / "media.jsonl"
    if manifest.is_symlink():
        raise ValueError("Media manifest cannot be a symlink")
    if manifest.exists():
        with _open_file(root, [manifest.name]) as stream:
            for line in stream:
                if not line.strip():
                    continue
                link = json.loads(line)
                if not isinstance(link, dict) or not isinstance(
                    link.get("media"), list
                ):
                    raise ValueError("Invalid mirror media record")
                key = _mirror_id(link)
                try:
                    stage.execute(
                        "INSERT INTO links VALUES (?, ?)",
                        (key, json.dumps(link["media"])),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ValueError("Duplicate mirror media record") from exc
    for row in conn.execute("""
        SELECT source_db, source_table, source_key, chat_id, create_time, kind,
               sender_id, content_text FROM v_messages
        WHERE chat_id IS NOT NULL AND trim(chat_id) <> ''
    """):
        key = _mirror_id(row)
        linked = stage.execute("SELECT media FROM links WHERE id=?", (key,)).fetchone()
        text = row["content_text"] or ""
        if row["sender_id"]:
            text = f"{row['sender_id']}: {text}"
        yield {
            "id": key,
            "chat": row["chat_id"],
            "time": row["create_time"],
            "kind": str(row["kind"]),
            "text": text,
            "media": json.loads(linked[0]) if linked else [],
        }


def _rows(root, stage):
    paths = [
        root / name for name in ("messages.jsonl", "messages.sqlite3", "mirror.sqlite3")
    ]
    if root.is_symlink() or any(path.is_symlink() for path in paths):
        raise ValueError("Export symlinks are not supported")
    files = [path for path in paths if path.is_file()]
    if len(files) != 1:
        raise ValueError(
            "Provide exactly one messages.jsonl, messages.sqlite3 or mirror.sqlite3"
        )
    db = files[0]
    if db.name == "messages.jsonl":
        with _open_file(root, [db.name]) as stream:
            for line in stream:
                if line.strip():
                    yield json.loads(line)
        return

    # The producer publishes a standalone SQLite snapshot by atomic rename.
    # Immutable mode avoids creating journals or reading adjacent WAL files.
    if db.stat().st_nlink != 1 or Path(str(db) + "-wal").exists():
        raise ValueError("Provide a standalone SQLite snapshot without WAL")
    uri = db.absolute().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.row_factory = sqlite3.Row
        if db.name == "mirror.sqlite3":
            yield from _mirror_rows(conn, root, stage)
            return
        for row in conn.execute("SELECT id,chat,time,kind,text,media FROM messages"):
            record = dict(row)
            record["media"] = (
                json.loads(row["media"]) if row["media"] is not None else []
            )
            record["text"] = row["text"] if row["text"] is not None else ""
            yield record


def _fingerprint(stream):
    info = os.fstat(stream.fileno())
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _describe(root, relative, conn):
    try:
        with open_media(root, relative) as stream:
            before = _fingerprint(stream)
            key = json.dumps(before)
            row = conn.execute(
                "SELECT digest FROM hashes WHERE stamp=?", (key,)
            ).fetchone()
            if row:
                digest = row[0]
            else:
                hasher = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    hasher.update(chunk)
                if before != _fingerprint(stream):
                    raise OSError("Media changed during hashing")
                digest = hasher.hexdigest()
                conn.execute(
                    "INSERT OR REPLACE INTO hashes VALUES (?,?)", (key, digest)
                )
            return {"path": relative, "sha256": digest, "size": before[2]}
    except FileNotFoundError:
        return {"path": relative, "sha256": "", "size": 0}


def _directory_rows(root):
    for kind in ("contact", "session"):
        path = root / (kind + "s.jsonl")
        if path.is_symlink():
            raise ValueError("Directory export cannot be a symlink")
        if not path.exists():
            continue
        with _open_file(root, [path.name]) as stream:
            for line in stream:
                if not line.strip():
                    continue
                item = json.loads(line)
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("id"), str)
                    or not item["id"]
                    or not isinstance(item.get("text"), str)
                    or not _valid_time(item.get("time", 0))
                ):
                    raise ValueError("Invalid directory record")
                yield {
                    "id": f"directory:{kind}:{item['id']}",
                    "chat": item["id"],
                    "time": item.get("time", 0),
                    "kind": kind,
                    "text": item["text"],
                    "media": [],
                }


def _valid_time(value):
    return type(value) is int and 0 <= value < 2**63


def _stage(stage, row):
    try:
        # Store selected records in a disposable DB, never in the persistent hash cache.
        payload = json.dumps(row, separators=(",", ":"))
        if len(payload) > 31 * 1024 * 1024:
            raise ValueError("Message exceeds protocol limit")
        stage.execute("INSERT INTO records VALUES (?, ?)", (row["id"], payload))
    except sqlite3.IntegrityError as exc:
        raise ValueError("Duplicate export ID") from exc


def batches(root: Path, since: int, chats: list, cache: Path, include_directory=False):
    """Validate the whole selection before sending it, in bounded batches."""
    if (
        not _valid_time(since)
        or not isinstance(chats, (tuple, list))
        or not all(isinstance(chat, str) and chat for chat in chats)
    ):
        raise ValueError("Invalid export scope")
    allowed = set(chats)
    cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if cache.is_symlink():
        raise ValueError("Unexpected cache symlink")
    with (
        tempfile.TemporaryDirectory(dir=cache.parent) as tmp,
        closing(sqlite3.connect(str(Path(tmp) / "selection.db"))) as stage,
        closing(sqlite3.connect(str(cache))) as conn,
    ):
        stage.execute(
            "CREATE TABLE records(id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS hashes(stamp TEXT PRIMARY KEY, digest TEXT)"
        )
        for row in _rows(root, stage):
            if (
                not isinstance(row, dict)
                or not _valid_time(row.get("time"))
                or not all(
                    isinstance(row.get(k), str) and row[k]
                    for k in ("id", "chat", "kind")
                )
                or not isinstance(row.get("text", ""), str)
                or not isinstance(row.get("media", []), list)
            ):
                raise ValueError("Invalid message record")
            if row["id"].startswith("directory:"):
                raise ValueError("The directory: prefix is reserved for metadata")
            if row["time"] < since or (allowed and row["chat"] not in allowed):
                continue
            _stage(
                stage,
                {
                    "id": row["id"],
                    "chat": row["chat"],
                    "time": row["time"],
                    "kind": row["kind"],
                    "text": row.get("text", ""),
                    "media": [
                        _describe(root, path, conn) for path in row.get("media", [])
                    ],
                },
            )
        if include_directory:
            for row in _directory_rows(root):
                if allowed and row["chat"] not in allowed:
                    continue
                _stage(stage, row)
        conn.commit()
        batch = []
        size = 0
        for (payload,) in stage.execute("SELECT payload FROM records ORDER BY rowid"):
            if batch and (len(batch) == 100 or size + len(payload) > 31 * 1024 * 1024):
                yield batch
                batch = []
                size = 0
            batch.append(json.loads(payload))
            size += len(payload)
        if batch:
            yield batch
