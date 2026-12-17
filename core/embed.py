"""Meaning-based search: a small embedding model that runs on the CPU (ONNX, via fastembed).

BAAI/bge-small-en-v1.5 (quantised, ~65 MB) turns text into 384 numbers so that
"rental contract" and "lease agreement" end up close together.  setup.bat
downloads it once; after that the app only ever loads it from disk.
"""
from __future__ import annotations

import os
import threading

import numpy as np

from .config import models_dir

MODEL = "BAAI/bge-small-en-v1.5"
DIM = 384

_model = None
_lock = threading.Lock()
_error: str | None = None


def _offline_env():
    # Never touch the network from the app itself.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"


def download(threads: int | None = None):
    """Fetch the model into models_dir() (setup only)."""
    from fastembed import TextEmbedding
    models_dir().mkdir(parents=True, exist_ok=True)
    m = TextEmbedding(model_name=MODEL, cache_dir=str(models_dir()), threads=threads)
    list(m.embed(["hello world"]))
    return m


def get():
    """The loaded model, or None if it isn't available (keyword search still works)."""
    global _model, _error
    with _lock:
        if _model is None and _error is None:
            try:
                _offline_env()
                from fastembed import TextEmbedding
                _model = TextEmbedding(model_name=MODEL, cache_dir=str(models_dir()),
                                       threads=max(1, min(4, (os.cpu_count() or 2) // 2)),
                                       local_files_only=True)
            except Exception as e:  # missing download, broken install, ...
                _error = f"{type(e).__name__}: {e}"
        return _model


def available() -> bool:
    return get() is not None


def last_error() -> str | None:
    return _error


def embed_docs(texts: list[str]) -> np.ndarray:
    m = get()
    if m is None or not texts:
        return np.zeros((0, DIM), np.float32)
    # ONNX Runtime sessions are safe to call from several threads, so no lock here:
    # a search never waits for the indexer's batch to finish.
    vecs = np.array(list(m.embed(texts, batch_size=16)), dtype=np.float32)
    return _norm(vecs)


def embed_query(text: str) -> np.ndarray | None:
    m = get()
    if m is None:
        return None
    v = np.array(list(m.query_embed(text)), dtype=np.float32)
    return _norm(v)[0]


def _norm(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v, axis=1, keepdims=True)
    n[n == 0] = 1
    return v / n
