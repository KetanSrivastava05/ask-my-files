"""Background indexer: walks the chosen folders, reads new/changed files, keeps the index current.

Runs in its own thread.  A full scan only compares size + modified time with
the index, so after the first run it is quick; watchdog then reports changes
as they happen.
"""
from __future__ import annotations

import os
import re
import threading
import time
import traceback
from pathlib import Path

from . import embed
from .db import Index
from .extract import EXT_KIND, KIND_LABEL, extract

SKIP_DIRS = {"node_modules", ".git", ".svn", "__pycache__", "$recycle.bin", "system volume information", "appdata",
             ".venv", "venv", "site-packages", ".cache", ".vs", ".idea", "windowsapps", "temp", "tmp"}
MAX_SIZE = {"image": 40 << 20, "text": 8 << 20}
MAX_FILE = 200 << 20
CHUNK = 900            # characters per chunk
OVERLAP = 150
MAX_EMBED_CHUNKS = 12  # per file, for meaning search (word search still covers every chunk)
EMBED_BATCH = 32
MAX_CHUNKS = 400
OCR_BATCH = 10


def name_words(name: str) -> str:
    """'Rent_Agreement-2026(signed).pdf' -> 'Rent Agreement 2026 signed pdf'"""
    stem, ext = os.path.splitext(name)
    stem = re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)
    return re.sub(r"[_\-.()\[\]{}+,]+", " ", stem).strip() + " " + ext.lstrip(".")


def chunk_text(text: str) -> list[str]:
    text = text.strip()
    if not text:
        return []
    out, i = [], 0
    while i < len(text) and len(out) < MAX_CHUNKS:
        end = min(len(text), i + CHUNK)
        if end < len(text):
            # prefer to break at a paragraph, then a sentence, then a space
            for sep in ("\n\n", ". ", "\n", " "):
                j = text.rfind(sep, i + CHUNK // 2, end)
                if j > 0:
                    end = j + len(sep)
                    break
        out.append(text[i:end].strip())
        if end >= len(text):
            break
        i = max(end - OVERLAP, i + 1)
    return [c for c in out if c]


def wanted(path: str, roots: list[str] = ()) -> bool:
    """Is this a file type we read, and not inside a skipped folder (below the indexed root)?"""
    return Path(path).suffix.lower() in EXT_KIND and name_wanted(path, roots)


def name_wanted(path: str, roots: list[str] = ()) -> bool:
    """Should this file (any type) be findable by name? Not hidden/temporary, not in a skipped folder."""
    p = Path(path)
    if p.name.startswith(("~$", ".")) or p.suffix.lower() in (".tmp", ".crdownload", ".part", ".partial", ".lnk") \
            or p.name.lower() in ("desktop.ini", "thumbs.db"):
        return False
    parts = p.parts[:-1]
    low = str(p).lower()
    for r in roots:
        r = str(Path(r)).rstrip("\\/").lower()
        if low.startswith(r + "\\"):
            parts = Path(str(p)[len(r) + 1:]).parts[:-1]
            break
    return not any(part.lower() in SKIP_DIRS or part.startswith(".") for part in parts)


class Indexer(threading.Thread):
    def __init__(self, index: Index, folders: list[str], ocr: bool = True, on_progress=None):
        super().__init__(daemon=True, name="indexer")
        self.index = index
        self.folders = list(folders)
        self.ocr = ocr
        self.on_progress = on_progress or (lambda st: None)
        self.paused = threading.Event()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._pending: dict[str, None] = {}       # ordered set of paths to (re)check
        self._full_scan = True
        self._lock = threading.Lock()
        self.state = {"phase": "starting", "queued": 0, "done": 0, "current": ""}
        self._observer = None

    # ------------------------------------------------------------ control
    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._observer:
            try:
                self._observer.stop()
            except Exception:
                pass

    def set_paused(self, on: bool):
        (self.paused.set if on else self.paused.clear)()
        self._wake.set()
        self._report("paused" if on else self.state["phase"])

    def set_folders(self, folders: list[str]):
        self.folders = list(folders)
        self._full_scan = True
        self._start_watch()
        self._wake.set()

    def rescan(self):
        self._full_scan = True
        self._wake.set()

    def touch(self, path: str):
        with self._lock:
            self._pending[path] = None
        self._wake.set()

    def _report(self, phase=None, **kw):
        if phase:
            self.state["phase"] = phase
        self.state.update(kw)
        self.on_progress(dict(self.state))

    # ------------------------------------------------------------ main loop
    def run(self):
        self._start_watch()
        while not self._stop.is_set():
            self._wake.wait(timeout=30)
            self._wake.clear()
            if self._stop.is_set():
                break
            if self.paused.is_set():
                self._report("paused")
                continue
            try:
                if self._full_scan:
                    self._full_scan = False
                    self._scan()
                self._drain()
            except Exception:
                traceback.print_exc()
            if not self.paused.is_set():
                self._report("idle", queued=0, current="")

    def run_once(self):
        """Index everything synchronously (CLI / tests)."""
        self._scan()
        self._drain()

    def _scan(self):
        self._report("scanning", current="")
        known = self.index.file_state()
        known_names = self.index.names_state()
        name_up, name_seen = [], set()
        seen = set()
        todo = []
        for folder in self.folders:
            for root, dirs, files in os.walk(folder):
                if self._stop.is_set():
                    return
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and not d.startswith(".")]
                for f in files:
                    p = os.path.join(root, f)
                    if not name_wanted(p, (folder,)):
                        continue
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    low = p.lower()
                    name_seen.add(low)
                    if abs(known_names.get(low, -9) - st.st_mtime) > 1:
                        name_up.append((p, st.st_size, st.st_mtime))
                        if len(name_up) >= 2000:          # make names searchable while the walk continues
                            self.index.names_sync(name_up, [])
                            name_up = []
                    if Path(p).suffix.lower() not in EXT_KIND:
                        continue
                    seen.add(low)
                    old = known.get(p.lower())
                    if old is None or old[0] != st.st_size or abs((old[1] or 0) - st.st_mtime) > 1:
                        todo.append((st.st_mtime, p))
        if not self._stop.is_set():
            self.index.names_sync(name_up, [p for p in set(known_names) - name_seen])
        # gone from disk
        for lower in set(known) - seen:
            rows = self.index.query("SELECT path FROM files WHERE path=?", (lower,))
            for (p,) in rows:
                if not os.path.exists(p):
                    self.index.remove(p)
        self.index.remove_outside(self.folders)
        todo.sort(reverse=True)          # newest first: what you're most likely to look for
        with self._lock:
            for _, p in todo:
                self._pending[p] = None

    def _drain(self):
        done = 0
        while not self._stop.is_set():
            if self.paused.is_set():
                return
            with self._lock:
                batch = list(self._pending)[:OCR_BATCH]
                for p in batch:
                    del self._pending[p]
                left = len(self._pending)
            if not batch:
                if not self._embed_pending():
                    return
                continue
            self._report("indexing", queued=left + len(batch), current=os.path.basename(batch[0]))
            self._index_batch(batch)
            done += len(batch)
            self._report(None, done=done)

    def _embed_pending(self) -> bool:
        """Add meaning vectors to one batch of chunks that lack them. False when there is nothing left."""
        if not embed.available():
            return False
        rows = self.index.query(
            "SELECT c.id, c.text, f.name, f.kind, f.status FROM chunks c JOIN files f ON f.id = c.file_id "
            "WHERE c.vec IS NULL AND c.ord < ? ORDER BY f.date DESC, c.ord LIMIT ?", (MAX_EMBED_CHUNKS, EMBED_BATCH))
        if not rows:
            return False
        left = self.index.query("SELECT COUNT(*) FROM chunks WHERE vec IS NULL AND ord < ?", (MAX_EMBED_CHUNKS,))[0][0]
        self._report("understanding", queued=left, current="")
        texts = []
        for _, text, name, kind, status in rows:
            head = f"{name_words(name)} ({KIND_LABEL.get(kind, '')})"
            # The file name gives each chunk context ("Lease 2026 pdf (PDF): ...")
            texts.append(text if status != "ok" else f"{head}: {text}")
        vecs = embed.embed_docs(texts)
        if len(vecs) != len(rows):
            return False
        self.index.set_vecs([(r[0], v.astype("float16").tobytes()) for r, v in zip(rows, vecs)])
        return True

    # ------------------------------------------------------------ one batch
    def _index_batch(self, paths: list[str]):
        from . import ocr as ocr_mod
        items = []
        for p in paths:
            if not os.path.isfile(p):
                self.index.remove(p)
                continue
            if not wanted(p, self.folders):
                continue
            st = os.stat(p)
            kind = EXT_KIND[Path(p).suffix.lower()]
            info = {"path": p, "name": os.path.basename(p), "ext": Path(p).suffix.lower(), "kind": kind,
                    "size": st.st_size, "mtime": st.st_mtime, "date": st.st_mtime, "indexed_at": time.time(),
                    "status": "ok", "name_words": name_words(os.path.basename(p))}
            ex = None
            if st.st_size > MAX_SIZE.get(kind, MAX_FILE):
                info["status"] = "skipped"
            else:
                try:
                    ex = extract(p, ocr=self.ocr)
                    # Photos: when it was taken (EXIF). Everything else: when it was last saved/downloaded -
                    # document 'created' fields are often template dates and mislead "from last March".
                    if kind == "image" and ex.date and 946684800 < ex.date < time.time() + 86400:
                        info["date"] = ex.date
                except Exception as e:
                    info["status"], info["error"] = "error", f"{type(e).__name__}: {e}"[:300]
            items.append((info, ex))

        # OCR everything in this batch with one PowerShell run
        imgs, owners = [], []
        for n, (_, ex) in enumerate(items):
            if ex and ex.ocr:
                imgs += ex.ocr
                owners += [n] * len(ex.ocr)
        if imgs:
            self._report(None, current=f"Reading text in {len(imgs)} image(s)…")
            texts = ocr_mod.ocr_images(imgs)
            for n, t in zip(owners, texts):
                if t:
                    ex = items[n][1]
                    ex.text = (ex.text + "\n" + t).strip()
            for _, ex in items:
                if ex:
                    ex.ocr = []

        for info, ex in items:
            text = ex.text if ex else ""
            chunks = chunk_text(text)
            label = KIND_LABEL.get(info["kind"], "")
            head = f"{info['name_words']} ({label})"
            if not chunks:
                if info["status"] == "ok":
                    info["status"] = "empty"
                chunks = [head]          # still findable by name / type / date
            # Words are searchable right away; meaning vectors are added by _embed_pending().
            self.index.put(info, chunks, None)

    # ------------------------------------------------------------ file watching
    def _start_watch(self):
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except ImportError:
            return
        if self._observer:
            try:
                self._observer.stop()
            except Exception:
                pass
        ix = self

        class H(FileSystemEventHandler):
            def on_any_event(self, e):
                if e.is_directory:
                    return
                for p in (getattr(e, "src_path", None), getattr(e, "dest_path", None)):
                    if not p:
                        continue
                    p = str(p)
                    if name_wanted(p, ix.folders):
                        try:
                            ix.index.names_touch(p)
                        except Exception:
                            pass
                    if Path(p).suffix.lower() in EXT_KIND:
                        ix._debounced_touch(p)

        obs = Observer()
        for f in self.folders:
            if os.path.isdir(f):
                try:
                    obs.schedule(H(), f, recursive=True)
                except Exception:
                    pass
        obs.daemon = True
        obs.start()
        self._observer = obs

    _timer = None

    def _debounced_touch(self, path: str):
        with self._lock:
            self._pending[path] = None
        # files are often written in several steps: wait for things to settle
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(2.0, self._wake.set)
        self._timer.daemon = True
        self._timer.start()

