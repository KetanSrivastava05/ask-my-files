"""Hybrid search: exact words (SQLite FTS5) + meaning (embeddings) + type/date understanding."""
from __future__ import annotations

import datetime as dt
import os
import re
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from . import embed
from .db import Index
from .extract import EXT_KIND
from .query import Query, parse

MONTH_NAMES = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
               "november", "december"]


@dataclass
class Hit:
    path: str
    name: str
    kind: str
    date: float
    size: int
    score: float
    snippet: str = ""
    terms: list[str] = field(default_factory=list)   # words to highlight
    why: list[str] = field(default_factory=list)     # e.g. ["matches meaning", "March 2026"]


class _Vectors:
    """All chunk embeddings in one numpy matrix, reloaded when the index changes."""

    def __init__(self):
        self.version = -1
        self.loaded_at = 0.0
        self.ids = np.zeros(0, np.int64)
        self.fids = np.zeros(0, np.int64)
        self.mat = np.zeros((0, embed.DIM), np.float16)
        self.lock = threading.Lock()

    def get(self, index: Index):
        with self.lock:
            stale = index.version != self.version
            # while the indexer is busy, don't reload on every keystroke
            if stale and (time.time() - self.loaded_at > 8 or self.version < 0):
                rows = index.query("SELECT c.id, c.file_id, c.vec, f.kind FROM chunks c JOIN files f ON f.id = c.file_id "
                                   "WHERE c.vec IS NOT NULL")
                self.version = index.version
                self.loaded_at = time.time()
                if rows:
                    self.ids = np.fromiter((r[0] for r in rows), np.int64, len(rows))
                    self.fids = np.fromiter((r[1] for r in rows), np.int64, len(rows))
                    self.mat = np.frombuffer(b"".join(r[2] for r in rows), np.float16).reshape(len(rows), -1)
                    kinds = np.array([r[3] or "" for r in rows])
                    # dense per-file index, so 'best chunk per file' is a vector operation
                    self.files, self.fidx = np.unique(self.fids, return_inverse=True)
                    self.file_kind = np.empty(len(self.files), dtype=kinds.dtype)
                    self.file_kind[self.fidx] = kinds
                else:
                    self.ids = self.fids = self.files = self.fidx = np.zeros(0, np.int64)
                    self.file_kind = np.zeros(0, dtype="<U8")
                    self.mat = np.zeros((0, embed.DIM), np.float16)
            return self

    def best_per_file(self, qv: np.ndarray, kinds: set[str], top: int = 300, top_kind: int = 100):
        """[(file_id, chunk_id, similarity)] for the closest files, plus the closest of the wanted kinds."""
        n = len(self.ids)
        if not n:
            return []
        sims = np.empty(n, np.float32)
        for i in range(0, n, 20000):                       # float16 -> float32 in slices: little memory
            sims[i:i + 20000] = self.mat[i:i + 20000].astype(np.float32) @ qv
        order = np.argsort(-sims)
        _, first = np.unique(self.fidx[order], return_index=True)
        best_chunk = order[first]                          # per file (in self.files order)
        file_sim = sims[best_chunk]
        pick = set(np.argsort(-file_sim)[:top].tolist())
        if kinds:
            mask = np.isin(self.file_kind, list(kinds))
            idx = np.nonzero(mask)[0]
            pick |= set(idx[np.argsort(-file_sim[idx])[:top_kind]].tolist())
        return [(int(self.files[j]), int(self.ids[best_chunk[j]]), float(file_sim[j])) for j in pick]


class Searcher:
    def __init__(self, index: Index):
        self.index = index
        self.vectors = _Vectors()

    def search(self, raw: str, limit: int = 30, now: dt.datetime | None = None) -> tuple[Query, list[Hit]]:
        q = parse(raw, now)
        if not q.text and not q.has_filters:
            return q, []
        cands: dict[int, dict] = {}

        def cand(fid):
            return cands.setdefault(fid, {"kw": 0.0, "kw_chunk": None, "sem": 0.0, "sem_chunk": None})

        # ---- 1. keywords
        kws = list(dict.fromkeys(q.keywords))[:12]
        if kws:
            match = " OR ".join('"' + k.replace('"', "") + '"' + ("*" if len(k) >= 4 else "") for k in kws)
            try:
                rows = self.index.query(
                    "SELECT c.file_id, c.id, -bm25(fts, 6.0, 1.0) AS s FROM fts JOIN chunks c ON c.id = fts.rowid "
                    "WHERE fts MATCH ? ORDER BY bm25(fts, 6.0, 1.0) LIMIT 400", (match,))
            except Exception:
                rows = []
            for fid, cid, s in rows:
                c = cand(fid)
                if s > c["kw"]:
                    c["kw"], c["kw_chunk"] = s, cid

        # ---- 2. meaning
        qv = embed.embed_query(q.text) if q.text else None
        if qv is not None:
            for fid, cid, sim in self.vectors.get(self.index).best_per_file(qv, q.kinds):
                c = cand(fid)
                c["sem"], c["sem_chunk"] = sim, cid

        # ---- 3. filters only ("photos from last week"): list matching files, newest first
        if not cands and q.has_filters:
            where, args = [], []
            if q.kinds:
                where.append("kind IN (%s)" % ",".join("?" * len(q.kinds)))
                args += list(q.kinds)
            if q.start:
                where.append("(date >= ? AND date < ?) OR (mtime >= ? AND mtime < ?)")
                args += [q.start.timestamp(), q.end.timestamp()] * 2
            rows = self.index.query("SELECT id FROM files WHERE " + " AND ".join(f"({w})" for w in where) +
                                    " ORDER BY date DESC LIMIT ?", (*args, limit))
            for (fid,) in rows:
                cand(fid)
            if not cands:
                return q, []

        # ---- 4. combine
        fids = list(cands)
        meta = {}
        for i in range(0, len(fids), 500):
            part = fids[i:i + 500]
            for row in self.index.query(
                    "SELECT id, path, name, kind, date, mtime, size, status FROM files WHERE id IN (%s)" % ",".join("?" * len(part)),
                    part):
                meta[row[0]] = row
        best_kw = max((c["kw"] for c in cands.values()), default=0) or 1
        best_sem = max((c["sem"] for c in cands.values()), default=0)
        sem_floor = best_sem - 0.22           # bge similarities are compressed; judge relative to the best
        stems = [_stem(k) for k in kws]

        hits = []
        for fid, c in cands.items():
            if fid not in meta:
                continue
            _, path, name, kind, date, mtime, size, status = meta[fid]
            why = []
            s_sem = max(0.0, (c["sem"] - sem_floor) / 0.22) if c["sem"] else 0.0
            if status != "ok":
                s_sem *= 0.4     # no readable content: only its name was embedded, a weak signal
            s_kw = 0.0
            chunk_text = None
            if c["kw"]:
                chunk_text = self._chunk(c["kw_chunk"])
                cover = self._coverage(fid, stems, name)
                s_kw = (0.35 + 0.65 * c["kw"] / best_kw) * cover
            if qv is not None and kws:
                score = 0.55 * s_sem + 0.45 * s_kw
            else:
                score = s_kw if kws else s_sem
            if s_sem > 0.6:
                why.append("similar meaning")
            if s_kw > 0.3:
                why.append("matching words")
            # file name words are strong evidence
            nl = name.lower()
            in_name = sum(1 for st in stems if st and st in nl)
            if stems and in_name:
                score += 0.18 * in_name / len(stems)
            if not kws and not q.text:
                score = 0.5
            # type
            if q.kinds:
                if kind in q.kinds:
                    score += 0.25
                    if q.screenshot and "screenshot" in nl:
                        score += 0.1
                else:
                    score *= 0.35
            elif q.soft_kinds and kind in q.soft_kinds:
                score += 0.12
            # date: file date, or the month written inside the text
            if q.start:
                t0, t1 = q.start.timestamp(), q.end.timestamp()
                if (date and t0 <= date < t1) or (mtime and t0 <= mtime < t1):
                    score += 0.25
                    why.append(q.date_label)
                else:
                    txt = (chunk_text or self._chunk(c["sem_chunk"] or c["kw_chunk"]) or "").lower()
                    whole_month = q.start.day == 1 and 28 <= (q.end - q.start).days <= 31
                    whole_year = q.start.month == 1 and q.start.day == 1 and (q.end - q.start).days in (365, 366)
                    if whole_month or whole_year:
                        mon = MONTH_NAMES[q.start.month - 1] if whole_month else None
                        if mon and (mon in txt or mon[:3] + " " in txt) and str(q.start.year) in txt:
                            score += 0.15
                            why.append(f"mentions {q.date_label}")
                        elif not mon and str(q.start.year) in txt:
                            score += 0.08
                        else:
                            score *= 0.5
                    else:
                        score *= 0.5
            score += 0.02 * _recency(date or mtime)
            snippet_chunk = c["kw_chunk"] if c["kw"] and (s_kw >= s_sem * 0.6) else (c["sem_chunk"] or c["kw_chunk"])
            hits.append((score, fid, snippet_chunk, why))

        hits.sort(key=lambda h: -h[0])
        if not hits:
            return q, []
        top = hits[0][0]
        out = []
        for score, fid, cid, why in hits[:limit * 2]:
            if score < top * 0.35 or len(out) >= limit:
                break
            _, path, name, kind, date, mtime, size, status = meta[fid]
            if not os.path.exists(path):
                continue
            text = self._chunk(cid) if cid and status == "ok" else ""
            out.append(Hit(path=path, name=name, kind=kind, date=date or mtime, size=size, score=round(score, 4),
                           snippet=_snippet(text or "", kws), terms=kws, why=why))
        return q, out

    # ------------------------------------------------------------ helpers
    def _chunk(self, cid) -> str:
        if not cid:
            return ""
        r = self.index.query("SELECT text FROM chunks WHERE id=?", (cid,))
        return r[0][0] if r else ""

    def _coverage(self, fid: int, stems: list[str], name: str) -> float:
        """Fraction of the query's words that appear anywhere in the file (or its name)."""
        if not stems:
            return 0.0
        found = set(i for i, s in enumerate(stems) if s and s in name.lower())
        need = [i for i in range(len(stems)) if i not in found]
        if need:
            pats = {i: stems[i] for i in need}
            for (text,) in self.index.query("SELECT text FROM chunks WHERE file_id=?", (fid,)):
                low = text.lower()
                for i, st in list(pats.items()):
                    if st in low:
                        found.add(i)
                        del pats[i]
                if not pats:
                    break
        return len(found) / len(stems)


def _stem(w: str) -> str:
    w = w.lower()
    for suf in ("ings", "ing", "ies", "es", "s", "ed", "ment", "ments"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _recency(ts: float | None) -> float:
    if not ts:
        return 0.0
    days = max(0.0, (time.time() - ts) / 86400)
    return 1.0 / (1.0 + days / 90)


def _snippet(text: str, kws: list[str], width: int = 240) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= width:
        return text
    low = text.lower()
    pos = [low.find(_stem(k)) for k in kws]
    pos = [p for p in pos if p >= 0]
    if not pos:
        return text[:width].rsplit(" ", 1)[0] + " …"
    # window that covers the most keyword hits
    best = min(pos)
    start = max(0, best - 60)
    if start:
        sp = text.find(" ", start)
        start = sp + 1 if 0 <= sp < best else start
    out = text[start:start + width]
    if start + width < len(text):
        out = out.rsplit(" ", 1)[0] + " …"
    return ("… " if start else "") + out


# ====================================================================== file names
class NameSearcher:
    """Instant 'by file name' matching over every file in the indexed folders (any type).

    Substring / word-prefix matches come straight from SQLite; when nothing matches, a
    typo-tolerant pass ("resme" -> Resume_final.docx) runs over an in-memory word list.
    """

    def __init__(self, index: Index):
        self.index = index
        self._ver = -1
        self._loaded = 0.0
        self._rows: list[tuple] = []                 # (path, name, norm, mtime)
        self._words: dict[str, list[int]] = {}       # word -> row numbers
        self._lock = threading.Lock()

    def search(self, raw: str, limit: int = 6) -> list[Hit]:
        from .db import norm_name
        phrase = norm_name(raw).strip()
        toks = phrase.split()[:6]
        if not toks or len(phrase.replace(" ", "")) < 2:
            return []
        where = " AND ".join("norm LIKE ?" for _ in toks)
        rows = self.index.query(f"SELECT path, name, norm, mtime FROM names WHERE {where} "
                                f"ORDER BY mtime DESC LIMIT 500", [f"%{t}%" for t in toks])
        scored = [(self._score(phrase, toks, name, norm, mtime), path, name, mtime, "name")
                  for path, name, norm, mtime in rows]
        if not scored and len(phrase.replace(" ", "")) >= 3:
            scored = self._fuzzy(toks)
        scored.sort(key=lambda r: -r[0])
        out = []
        for score, path, name, mtime, how in scored[:limit]:
            kind = EXT_KIND.get(os.path.splitext(name)[1].lower(), "other")
            out.append(Hit(path=path, name=name, kind=kind, date=mtime, size=0, score=round(score, 4),
                           terms=toks, why=["name match" if how == "name" else "similar name"]))
        return out

    @staticmethod
    def _score(phrase, toks, name, norm, mtime) -> float:
        from .db import norm_name
        stem = norm_name(os.path.splitext(name)[0])
        if stem.strip() == phrase or norm.strip() == phrase:
            s = 1.0
        elif stem.startswith(" " + phrase):
            s = 0.9
        elif " " + phrase in norm:
            s = 0.8
        elif all(" " + t in norm for t in toks):
            s = 0.7
        elif phrase in norm:
            s = 0.6
        else:
            s = 0.5
        return s + 0.05 * _recency(mtime) - 0.03 * min(1.0, len(name) / 80)

    def _load(self):
        with self._lock:
            if self._ver != self.index.names_version and (time.time() - self._loaded > 5 or self._ver < 0):
                self._ver = self.index.names_version
                self._loaded = time.time()
                self._rows = self.index.query("SELECT path, name, norm, mtime FROM names")
                words: dict[str, list[int]] = {}
                for i, r in enumerate(self._rows):
                    for w in set(r[2].split()):
                        if len(w) >= 3 and not w.isdigit():
                            words.setdefault(w, []).append(i)
                self._words = words
            return self._rows, self._words

    def _fuzzy(self, toks):
        rows, words = self._load()
        toks = [t for t in toks if len(t) >= 3] or toks
        per_tok = []
        for t in toks:
            maxd = 1 if len(t) <= 5 else 2
            hit_rows: dict[int, int] = {}
            for w, idx in words.items():
                # a longer word is compared by its start too, so a typo'd prefix works ("invocie" ~ "invoices")
                cand = w[:len(t)] if len(w) - len(t) > maxd else w
                d = _osa(t, cand, maxd)
                if d <= maxd:
                    for i in idx:
                        hit_rows[i] = min(hit_rows.get(i, 9), d + (cand is not w))
            per_tok.append(hit_rows)
        if not per_tok:
            return []
        common = set(per_tok[0])
        for h in per_tok[1:]:
            common &= set(h)
        out = []
        for i in common:
            path, name, norm, mtime = rows[i]
            dist = sum(h[i] for h in per_tok)
            out.append((0.45 - 0.08 * dist + 0.05 * _recency(mtime), path, name, mtime, "fuzzy"))
        return out


def _osa(a: str, b: str, maxd: int) -> int:
    """Edit distance with adjacent swaps; gives up early (returns maxd+1) once it can't be <= maxd."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > maxd:
        return maxd + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > maxd:
            return maxd + 1
        prev2, prev = prev, cur
    return prev[-1]
