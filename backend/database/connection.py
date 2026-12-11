"""Relate connection management.

Relate connections are thread-affine (``relate.threadsafety == 1``) and a
single-file ``.rl`` bundle is exclusive to one process. The backend therefore
owns exactly one connection, created and used on one dedicated worker thread.
Every query and transaction is marshalled onto that thread, which also
serialises writes.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, TypeVar

import relate

T = TypeVar("T")


def _plain(value: Any) -> Any:
    """Convert Relate result values into JSON-safe Python values."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


class Graph:
    def __init__(self, path: Path | str):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="relate")
        self._thread_id: int | None = None
        self._conn: relate.Connection | None = None
        self._run(self._open)

    def _open(self) -> None:
        self._thread_id = threading.get_ident()
        self._conn = relate.connect(self.path)

    def _run(self, fn: Callable[[], T]) -> T:
        if threading.get_ident() == self._thread_id:
            return fn()
        return self._executor.submit(fn).result()

    # -- public API -------------------------------------------------------
    def query(self, cypher: str, params: dict | None = None) -> list[dict]:
        """Run one parameterised statement and return rows as dicts."""
        def run() -> list[dict]:
            assert self._conn is not None, "graph is closed"
            return [_plain(dict(row)) for row in self._conn.execute(cypher, params or {})]
        return self._run(run)

    def one(self, cypher: str, params: dict | None = None) -> dict | None:
        rows = self.query(cypher, params)
        return rows[0] if rows else None

    def read(self, fn: Callable[[], T]) -> T:
        """Run a multi-query read as one unit on the worker thread, so no write can land between
        its queries and the answer is consistent (a composite GET never mixes before and after)."""
        return self._run(fn)

    def transaction(self, fn: Callable[["Graph"], T]) -> T:
        """Run ``fn(graph)`` atomically: one WAL commit, rollback on error."""
        def run() -> T:
            assert self._conn is not None, "graph is closed"
            self._conn.autocommit = False
            try:
                result = fn(self)
                self._conn.commit()
                return result
            except Exception:
                self._conn.rollback()
                raise
            finally:
                self._conn.autocommit = True
        return self._run(run)

    def close(self) -> None:
        def run() -> None:
            if self._conn is not None:
                self._conn.close()  # checkpoints the durable store
                self._conn = None
        self._run(run)
        self._executor.shutdown(wait=True)
