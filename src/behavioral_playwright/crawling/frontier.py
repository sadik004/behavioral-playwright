"""Pillar 4C: Craw4LLM Best-First Priority Frontier & Host-Aware AIMD Politeness.

Implements:
- `PriorityCrawlFrontier` (arXiv:2502.13347 & arXiv:2506.16146): Scores discovered URLs
  by query BM25/keyword relevance, high-value URL path segments, anchor text, and parent
  page influence while penalizing depth and filtering crawler traps. Supports optional
  persistent backing via `SQLiteTaskQueue` + `SimHashDeduplicator` for crash-resume.
- `HostPolitenessController` (arXiv:2610.13321): Per-host EWMA RTT tracking with
  Additive-Increase / Multiplicative-Decrease (AIMD) delay tuning, `Retry-After` support,
  per-host request pacing, and domain blacklist enforcement.
"""

from __future__ import annotations

import asyncio
import heapq
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union
from urllib.parse import urlparse

from behavioral_playwright.storage.task_queue import BaseTaskQueue, SQLiteTaskQueue

from .dedup import SimHashDeduplicator, canonicalize_url

_TRAP_PATTERNS = (
    "/login",
    "/logout",
    "/signin",
    "/signup",
    "/register",
    "/cart",
    "/checkout",
    "/wp-admin",
    "/wp-login",
    "/calendar/",
    "replytocom=",
    "share=",
)

_HIGH_VALUE_SEGMENTS = (
    "/product",
    "/item",
    "/dp/",
    "/pricing",
    "/docs",
    "/api",
    "/article",
    "/research",
    "/catalog",
    "/store",
)

FRONTIER_META_SCHEMA = """
CREATE TABLE IF NOT EXISTS frontier_metadata (
    url TEXT PRIMARY KEY,
    depth INTEGER NOT NULL DEFAULT 0,
    priority_score REAL NOT NULL DEFAULT 1.0,
    anchor_text TEXT NOT NULL DEFAULT '',
    parent_url TEXT,
    simhash TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    updated_at REAL NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_frontier_status ON frontier_metadata(status);
"""


def _extract_host(url_or_host: str) -> str:
    raw = (url_or_host or "").strip()
    if "://" in raw:
        return (urlparse(raw).hostname or raw).lower()
    return raw.split("/", 1)[0].split(":", 1)[0].lower()


def _host_matches_blacklist(host: str, blacklist: Set[str]) -> bool:
    if not host or not blacklist:
        return False
    h = host.lower().strip(".")
    for blocked in blacklist:
        b = blocked.lower().strip(".")
        if h == b or h.endswith("." + b):
            return True
    return False


@dataclass(order=True)
class FrontierItem:
    sort_key: float
    seq: int
    url: str = field(compare=False)
    depth: int = field(compare=False, default=0)
    priority_score: float = field(compare=False, default=1.0)
    anchor_text: str = field(compare=False, default="")
    parent_url: Optional[str] = field(compare=False, default=None)
    task_id: Optional[Union[int, str]] = field(compare=False, default=None)


class PriorityCrawlFrontier:
    """Max-priority crawl queue backed by `heapq` or persistent `SQLiteTaskQueue`."""

    def __init__(
        self,
        target_query: Optional[str] = None,
        max_depth: int = 4,
        db_path: Optional[Union[str, Path]] = None,
        task_queue: Optional[BaseTaskQueue] = None,
        domain_blacklist: Optional[Iterable[str]] = None,
        deduplicator: Optional[SimHashDeduplicator] = None,
        operation_name: str = "crawl_url",
    ) -> None:
        self.target_query = target_query or ""
        self.query_tokens = re.findall(r"[a-z0-9]+", self.target_query.lower())
        self.max_depth = max_depth
        self.operation_name = operation_name
        self._heap: List[FrontierItem] = []
        self._seen: Set[str] = set()
        self._seq = 0
        self._lock = threading.Lock()
        self._blacklist: Set[str] = {
            d.strip().lower().strip(".") for d in (domain_blacklist or []) if d and d.strip()
        }
        self._deduplicator = deduplicator or SimHashDeduplicator()

        self._task_queue: Optional[BaseTaskQueue] = None
        self._meta_db_path: Optional[str] = None

        if task_queue is not None:
            q_path = getattr(task_queue, "db_path", None)
            if q_path == ":memory:":
                self._task_queue = None
                self._meta_db_path = None
            else:
                self._task_queue = task_queue
                self._task_queue.init_queue()
                if isinstance(q_path, str) and q_path:
                    self._meta_db_path = q_path
        elif db_path is not None:
            clean_path = str(db_path)
            if clean_path.startswith("sqlite:///"):
                clean_path = clean_path[len("sqlite:///"):]
            if clean_path != ":memory:":
                parent = os.path.dirname(os.path.abspath(clean_path))
                if parent:
                    os.makedirs(parent, exist_ok=True)
                self._meta_db_path = clean_path
                self._task_queue = SQLiteTaskQueue(db_path=clean_path)
                self._task_queue.init_queue()

        if self._meta_db_path is not None:
            self._init_meta_db()
            self._hydrate_from_db()

    def _connect_meta(self) -> sqlite3.Connection:
        assert self._meta_db_path is not None
        conn = sqlite3.connect(self._meta_db_path, timeout=30.0, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        return conn

    def _init_meta_db(self) -> None:
        with self._lock:
            conn = self._connect_meta()
            try:
                conn.executescript(FRONTIER_META_SCHEMA)
                conn.commit()
            finally:
                conn.close()

    def _hydrate_from_db(self) -> None:
        with self._lock:
            conn = self._connect_meta()
            try:
                rows = conn.execute(
                    "SELECT url, simhash FROM frontier_metadata"
                ).fetchall()
            finally:
                conn.close()

        seen_urls: List[str] = []
        hashes: List[Tuple[int, str]] = []
        for url, simhash_str in rows:
            if url:
                self._seen.add(url)
                seen_urls.append(url)
            if simhash_str:
                try:
                    hashes.append((int(simhash_str), url))
                except (TypeError, ValueError):
                    pass
        if seen_urls or hashes:
            self._deduplicator.load_state(seen_urls, hashes)

    def is_blacklisted(self, url: str) -> bool:
        return _host_matches_blacklist(_extract_host(url), self._blacklist)

    def score_url(
        self,
        url: str,
        anchor_text: str = "",
        depth: int = 0,
        parent_score: float = 1.0,
    ) -> float:
        url_l = url.lower()
        anchor_l = (anchor_text or "").lower()

        score = 1.0 + (0.25 * parent_score) - (0.2 * depth)

        # High-value path boost
        for seg in _HIGH_VALUE_SEGMENTS:
            if seg in url_l:
                score += 1.2

        # Query token relevance (URL slug + Anchor text)
        for tok in self.query_tokens:
            if tok in url_l:
                score += 2.0
            if tok in anchor_l:
                score += 1.5

        return round(max(0.05, score), 4)

    def push(
        self,
        url: str,
        base_url: Optional[str] = None,
        anchor_text: str = "",
        depth: int = 0,
        parent_score: float = 1.0,
        parent_url: Optional[str] = None,
    ) -> bool:
        if depth > self.max_depth:
            return False
        canon = canonicalize_url(url, base_url=base_url)
        if not canon or self.is_blacklisted(canon):
            return False
        canon_l = canon.lower()
        if any(trap in canon_l for trap in _TRAP_PATTERNS):
            return False

        already_seen, canon = self._deduplicator.mark_url_seen(canon)
        if already_seen or canon in self._seen:
            return False

        self._seen.add(canon)
        self._seq += 1
        prio = self.score_url(canon, anchor_text=anchor_text, depth=depth, parent_score=parent_score)

        if self._task_queue is not None:
            prio_int = int(round(prio * 1000))
            self._task_queue.push_task(url=canon, operation=self.operation_name, priority=prio_int)
            if self._meta_db_path is not None:
                with self._lock:
                    conn = self._connect_meta()
                    try:
                        conn.execute(
                            "INSERT OR REPLACE INTO frontier_metadata "
                            "(url, depth, priority_score, anchor_text, parent_url, simhash, status, updated_at) "
                            "VALUES (?, ?, ?, ?, ?, NULL, 'pending', ?)",
                            (canon, depth, prio, anchor_text, parent_url, time.time()),
                        )
                        conn.commit()
                    finally:
                        conn.close()
            return True

        item = FrontierItem(
            sort_key=-prio,
            seq=self._seq,
            url=canon,
            depth=depth,
            priority_score=prio,
            anchor_text=anchor_text,
            parent_url=parent_url,
        )
        heapq.heappush(self._heap, item)
        return True

    def pop(self) -> Optional[FrontierItem]:
        if self._task_queue is not None:
            task = self._task_queue.pop_task()
            if task is None:
                return None
            url = str(task.get("url") or "")
            task_id = task.get("id")
            depth = 0
            prio = 1.0
            anchor_text = ""
            parent_url: Optional[str] = None
            if self._meta_db_path is not None:
                with self._lock:
                    conn = self._connect_meta()
                    try:
                        row = conn.execute(
                            "SELECT depth, priority_score, anchor_text, parent_url "
                            "FROM frontier_metadata WHERE url = ?",
                            (url,),
                        ).fetchone()
                        if row:
                            depth = int(row[0])
                            prio = float(row[1])
                            anchor_text = str(row[2] or "")
                            parent_url = row[3]
                        conn.execute(
                            "UPDATE frontier_metadata SET status = 'running', updated_at = ? WHERE url = ?",
                            (time.time(), url),
                        )
                        conn.commit()
                    finally:
                        conn.close()
            seq_val = int(task_id) if isinstance(task_id, int) else 0
            return FrontierItem(
                sort_key=-prio,
                seq=seq_val,
                url=url,
                depth=depth,
                priority_score=prio,
                anchor_text=anchor_text,
                parent_url=parent_url,
                task_id=task_id,
            )

        if not self._heap:
            return None
        return heapq.heappop(self._heap)

    def mark_completed(
        self,
        item_or_task_id: Union[FrontierItem, int, str, None],
        content_text: Optional[str] = None,
    ) -> bool:
        task_id: Optional[Union[int, str]]
        url: Optional[str] = None
        if isinstance(item_or_task_id, FrontierItem):
            task_id = item_or_task_id.task_id
            url = item_or_task_id.url
        else:
            task_id = item_or_task_id

        simhash_str: Optional[str] = None
        if content_text is not None:
            _, sh_int, _, _ = self._deduplicator.check_and_add_content(content_text, url=url or "")
            simhash_str = str(sh_int)

        if self._task_queue is not None and task_id is not None:
            self._task_queue.complete_task(task_id)

        if self._meta_db_path is not None and url:
            with self._lock:
                conn = self._connect_meta()
                try:
                    if simhash_str is not None:
                        conn.execute(
                            "UPDATE frontier_metadata SET status = 'completed', simhash = ?, updated_at = ? WHERE url = ?",
                            (simhash_str, time.time(), url),
                        )
                    else:
                        conn.execute(
                            "UPDATE frontier_metadata SET status = 'completed', updated_at = ? WHERE url = ?",
                            (time.time(), url),
                        )
                    conn.commit()
                finally:
                    conn.close()
        return True

    def mark_failed(
        self,
        item_or_task_id: Union[FrontierItem, int, str, None],
        max_retries: int = 3,
    ) -> None:
        task_id: Optional[Union[int, str]]
        url: Optional[str] = None
        if isinstance(item_or_task_id, FrontierItem):
            task_id = item_or_task_id.task_id
            url = item_or_task_id.url
        else:
            task_id = item_or_task_id

        if self._task_queue is not None and task_id is not None:
            self._task_queue.fail_task(task_id, max_retries=max_retries)

        if self._meta_db_path is not None and url:
            with self._lock:
                conn = self._connect_meta()
                try:
                    conn.execute(
                        "UPDATE frontier_metadata SET status = 'failed', updated_at = ? WHERE url = ?",
                        (time.time(), url),
                    )
                    conn.commit()
                finally:
                    conn.close()

    def reclaim_stale_leases(self, max_retries: int = 3) -> int:
        if self._task_queue is None:
            return 0
        return self._task_queue.reclaim_expired_leases(max_retries=max_retries)

    def is_content_duplicate(
        self,
        text: str,
        url: str = "",
    ) -> Tuple[bool, int, int, Optional[str]]:
        return self._deduplicator.check_and_add_content(text, url=url)

    def seed_from_sitemap(
        self,
        mapped_urls: Sequence[Any],
        depth: int = 1,
        parent_url: Optional[str] = None,
    ) -> int:
        added = 0
        for entry in mapped_urls:
            u = getattr(entry, "url", None) or (entry if isinstance(entry, str) else None)
            if not u:
                continue
            prio_boost = float(getattr(entry, "priority", 0.5) or 0.5)
            if self.push(
                u,
                base_url=parent_url,
                depth=depth,
                parent_score=max(0.5, prio_boost * 2.0),
                parent_url=parent_url,
            ):
                added += 1
        return added

    def close(self) -> None:
        if self._meta_db_path and self._meta_db_path != ":memory:" and os.path.exists(self._meta_db_path):
            with self._lock:
                conn = self._connect_meta()
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                except sqlite3.OperationalError:
                    pass
                finally:
                    conn.close()

    def __len__(self) -> int:
        if self._task_queue is not None and self._meta_db_path is not None:
            with self._lock:
                conn = self._connect_meta()
                try:
                    row = conn.execute(
                        "SELECT COUNT(*) FROM tasks WHERE status = 'pending' OR status LIKE 'retry:%'"
                    ).fetchone()
                    return int(row[0]) if row else 0
                finally:
                    conn.close()
        return len(self._heap)


@dataclass
class HostPolitenessState:
    host: str
    ewma_rtt_ms: float = 150.0
    current_delay_ms: float = 100.0
    concurrency_limit: int = 4
    consecutive_ok: int = 0
    last_request_at: float = 0.0


class HostPolitenessController:
    """Host-Aware AIMD Politeness Controller (arXiv:2610.13321)."""

    def __init__(
        self,
        min_delay_ms: float = 50.0,
        max_delay_ms: float = 10000.0,
        domain_blacklist: Optional[Iterable[str]] = None,
        default_delay_ms: float = 100.0,
        clock_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self.min_delay_ms = min_delay_ms
        self.max_delay_ms = max_delay_ms
        self.default_delay_ms = max(min_delay_ms, default_delay_ms)
        self._clock_fn = clock_fn or time.monotonic
        self._blacklist: Set[str] = {
            d.strip().lower().strip(".") for d in (domain_blacklist or []) if d and d.strip()
        }
        self._hosts: Dict[str, HostPolitenessState] = {}

    def add_to_blacklist(self, domain: str) -> None:
        if domain and domain.strip():
            self._blacklist.add(domain.strip().lower().strip("."))

    def is_blacklisted(self, url_or_host: str) -> bool:
        return _host_matches_blacklist(_extract_host(url_or_host), self._blacklist)

    def _state(self, url_or_host: str) -> HostPolitenessState:
        host = _extract_host(url_or_host)
        if host not in self._hosts:
            self._hosts[host] = HostPolitenessState(
                host=host,
                current_delay_ms=self.default_delay_ms,
            )
        return self._hosts[host]

    def get_delay_seconds(self, url_or_host: str) -> float:
        st = self._state(url_or_host)
        return max(self.min_delay_ms, st.current_delay_ms) / 1000.0

    async def wait_for_slot(
        self,
        url_or_host: str,
        sleep_fn: Callable[[float], Any] = asyncio.sleep,
    ) -> float:
        """Enforces per-host minimum delay between consecutive requests."""
        st = self._state(url_or_host)
        now = self._clock_fn()
        delay_sec = self.get_delay_seconds(url_or_host)
        waited = 0.0
        if st.last_request_at > 0.0:
            elapsed = max(0.0, now - st.last_request_at)
            remaining = delay_sec - elapsed
            if remaining > 0.0:
                await sleep_fn(remaining)
                waited = remaining
        st.last_request_at = self._clock_fn()
        return waited

    def record_observation(
        self,
        url_or_host: str,
        status_code: int,
        rtt_ms: float,
        retry_after_header: Optional[str] = None,
    ) -> HostPolitenessState:
        st = self._state(url_or_host)
        st.ewma_rtt_ms = round((0.7 * st.ewma_rtt_ms) + (0.3 * max(1.0, rtt_ms)), 2)

        if status_code in (429, 503):
            st.consecutive_ok = 0
            st.concurrency_limit = max(1, st.concurrency_limit // 2)
            if retry_after_header and retry_after_header.strip().isdigit():
                st.current_delay_ms = min(self.max_delay_ms, float(retry_after_header.strip()) * 1000.0)
            else:
                st.current_delay_ms = min(self.max_delay_ms, max(st.current_delay_ms * 2.0, st.ewma_rtt_ms * 2.5))
        elif 200 <= status_code < 400:
            st.consecutive_ok += 1
            st.current_delay_ms = max(self.min_delay_ms, st.current_delay_ms * 0.9 - 5.0)
            if st.consecutive_ok >= 5 and st.concurrency_limit < 16:
                st.concurrency_limit += 1
                st.consecutive_ok = 0

        return st
