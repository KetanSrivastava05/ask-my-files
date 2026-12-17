"""The local index: one SQLite file with full-text search (FTS5) and embedding vectors."""
from __future__ import annotations

import os
import re
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    ext TEXT,
    kind TEXT,
    size INTEGER,
    mtime REAL,
    date REAL,              -- best guess of 'when' (photo taken / doc created / modified)
    indexed_at REAL,
    status TEXT,            -- ok | empty | error
    error TEXT
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    ord INTEGER,
    text TEXT,
    vec BLOB                -- float16 embedding, NULL until embedded
);
CREATE INDEX IF NOT EXISTS chunks_file ON chunks(file_id);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
    name, text, content='', contentless_delete=1, tokenize='porter unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

# Every file in the indexed folders (any type, readable or not), for instant name search.
NAMES_SCHEMA = """
CREATE TABLE IF NOT EXISTS names (
    path TEXT PRIMARY KEY COLLATE NOCASE,
    name TEXT NOT NULL,
    norm TEXT NOT NULL,     -- ' rent agreement 2026 pdf ' : lower case, separators as spaces
    size INTEGER,
    mtime REAL
);
"""
SCHEMA += NAMES_SCHEMA

# Older SQLite (before 3.43) has no contentless_delete: fall back to a normal FTS table.
SCHEMA_FALLBACK_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
    name, text, tokenize='porter unicode61 remove_diacritics 2'
);
"""


def norm_name(name: str) -> str:
    """'RentAgreement_2026(signed).PDF' -> ' rent agreement 2026 signed pdf '"""
    name = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    name = re.sub(r"([A-Za-z])(\d)|(\d)([A-Za-z])", lambda m: " ".join(g for g in m.groups() if g), name)
    return " " + " ".join(re.split(r"[\W_]+", name.lower())).strip() + " "


def connect(path: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA synchronous=NORMAL")
    try:
        con.executescript(SCHEMA)
    except sqlite3.OperationalError as e:
        if "contentless_delete" not in str(e):
            raise
        con.executescript(SCHEMA.split("CREATE VIRTUAL TABLE")[0] + SCHEMA_FALLBACK_FTS +
                          "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);" + NAMES_SCHEMA)
    return con


class Index:
    """Thread-safe wrapper: one connection, one lock (SQLite work here is short)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.con = connect(self.path)
        self.lock = threading.RLock()
        self.version = 0          # bumped on every change, so searchers know to reload vectors
        self.names_version = 0    # same, for the file-name list

    # ---------------------------------------------------------- writes
    def file_state(self) -> dict[str, tuple[int, float]]:
        with self.lock:
            return {p.lower(): (s, m) for p, s, m in self.con.execute("SELECT path, size, mtime FROM files")}

    def remove(self, path: str):
        with self.lock, self.con:
            row = self.con.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()
            if row:
                self._delete_chunks(row[0])
                self.con.execute("DELETE FROM files WHERE id=?", (row[0],))
                self.version += 1

    def remove_outside(self, folders: list[str]):
        """Forget files that are no longer inside any indexed folder."""
        prefixes = [str(Path(f)).rstrip("\\/").lower() + "\\" for f in folders]
        with self.lock:
            rows = self.con.execute("SELECT path FROM files").fetchall()
            names = self.con.execute("SELECT path FROM names").fetchall()
        for (p,) in rows:
            if not any(p.lower().startswith(pre) for pre in prefixes):
                self.remove(p)
        self.names_sync([], [p for (p,) in names if not any(p.lower().startswith(pre) for pre in prefixes)])

    def _delete_chunks(self, file_id: int):
        ids = [r[0] for r in self.con.execute("SELECT id FROM chunks WHERE file_id=?", (file_id,))]
        for cid in ids:
            self.con.execute("DELETE FROM fts WHERE rowid=?", (cid,))
        self.con.execute("DELETE FROM chunks WHERE file_id=?", (file_id,))

    def put(self, info: dict, chunks: list[str], vecs=None):
        """Insert or replace one file and its text chunks (+ embeddings for the first len(vecs) chunks)."""
        with self.lock, self.con:
            row = self.con.execute("SELECT id FROM files WHERE path=?", (info["path"],)).fetchone()
            if row:
                fid = row[0]
                self._delete_chunks(fid)
                self.con.execute(
                    "UPDATE files SET name=?, ext=?, kind=?, size=?, mtime=?, date=?, indexed_at=?, status=?, error=? "
                    "WHERE id=?", (info["name"], info["ext"], info["kind"], info["size"], info["mtime"], info["date"],
                                   info["indexed_at"], info["status"], info.get("error"), fid))
            else:
                fid = self.con.execute(
                    "INSERT INTO files (path, name, ext, kind, size, mtime, date, indexed_at, status, error) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (info["path"], info["name"], info["ext"], info["kind"], info["size"], info["mtime"], info["date"],
                     info["indexed_at"], info["status"], info.get("error"))).lastrowid
            name_words = info["name_words"]
            for i, text in enumerate(chunks):
                v = vecs[i] if vecs is not None and i < len(vecs) else None
                blob = v.astype("float16").tobytes() if v is not None else None
                cid = self.con.execute("INSERT INTO chunks (file_id, ord, text, vec) VALUES (?,?,?,?)",
                                       (fid, i, text, blob)).lastrowid
                self.con.execute("INSERT INTO fts (rowid, name, text) VALUES (?,?,?)",
                                 (cid, name_words if i == 0 else "", text))
            self.version += 1

    def set_vecs(self, items: list[tuple[int, bytes]]):
        with self.lock, self.con:
            self.con.executemany("UPDATE chunks SET vec=? WHERE id=?", [(b, i) for i, b in items])
            self.version += 1

    # ---------------------------------------------------------- file names
    def names_state(self) -> dict[str, float]:
        with self.lock:
            return {p.lower(): m for p, m in self.con.execute("SELECT path, mtime FROM names")}

    def names_sync(self, upserts: list[tuple[str, int, float]], deletes: list[str]):
        """upserts: (path, size, mtime). One transaction, so big folders stay quick."""
        if not upserts and not deletes:
            return
        rows = [(p, os.path.basename(p), norm_name(os.path.basename(p)), sz, mt) for p, sz, mt in upserts]
        with self.lock, self.con:
            self.con.executemany("INSERT OR REPLACE INTO names (path, name, norm, size, mtime) VALUES (?,?,?,?,?)", rows)
            self.con.executemany("DELETE FROM names WHERE path=?", [(p,) for p in deletes])
            self.names_version += 1

    def names_touch(self, path: str):
        """A watched file appeared, changed, or vanished."""
        try:
            st = os.stat(path)
        except OSError:
            self.names_sync([], [path])
            return
        if os.path.isfile(path):
            self.names_sync([(path, st.st_size, st.st_mtime)], [])

    def clear(self):
        with self.lock, self.con:
            self.con.execute("DELETE FROM names")
            self.names_version += 1
            self.con.execute("DELETE FROM chunks")
            self.con.execute("DELETE FROM files")
            self.con.execute("DELETE FROM fts")
            self.version += 1

    # ---------------------------------------------------------- reads
    def query(self, sql: str, args=()) -> list:
        with self.lock:
            return self.con.execute(sql, args).fetchall()

    def stats(self) -> dict:
        with self.lock:
            files = self.con.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            with_text = self.con.execute("SELECT COUNT(*) FROM files WHERE status='ok'").fetchone()[0]
            chunks = self.con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return {"files": files, "with_text": with_text, "chunks": chunks}
