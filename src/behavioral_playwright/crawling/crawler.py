"""Crawling module backed by PriorityCrawlFrontier, SQLiteTaskQueue, and SimHash."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from behavioral_playwright.logging import get_logger
from behavioral_playwright.models.results import ExtractionRecord
from behavioral_playwright.page.session import PageSession
from behavioral_playwright.storage.task_queue import BaseTaskQueue

from .dedup import SimHashDeduplicator
from .frontier import HostPolitenessController, PriorityCrawlFrontier

logger = get_logger("crawling.crawler")


class Crawler:
    """Priority-frontier crawler with optional SQLite persistence, SimHash dedup, and politeness."""

    def __init__(
        self,
        page: PageSession,
        db_path: Optional[Union[str, Path]] = None,
        task_queue: Optional[BaseTaskQueue] = None,
        max_depth: int = 3,
        politeness_delay_ms: float = 100.0,
        domain_blacklist: Optional[Iterable[str]] = None,
        simhash_threshold: int = 3,
        sitemap_mapper: Optional[Any] = None,
        challenge_coordinator: Optional[Any] = None,
    ) -> None:
        self.page = page
        self.db_path = db_path
        self.task_queue = task_queue
        self.max_depth = max_depth
        self.politeness_delay_ms = politeness_delay_ms
        self.domain_blacklist = list(domain_blacklist) if domain_blacklist else []
        self.simhash_threshold = simhash_threshold
        self.sitemap_mapper = sitemap_mapper
        self.challenge_coordinator = challenge_coordinator
        self.politeness = HostPolitenessController(
            min_delay_ms=min(50.0, politeness_delay_ms),
            default_delay_ms=politeness_delay_ms,
            domain_blacklist=self.domain_blacklist,
        )
        self.deduplicator = SimHashDeduplicator(max_hamming_distance=simhash_threshold)
        self.frontier: Optional[PriorityCrawlFrontier] = None
        self.challenge_outcomes: List[Any] = []

    @staticmethod
    def _extract_response_metadata(nav_response: Any) -> Tuple[int, Dict[str, str], Optional[str]]:
        if nav_response is None:
            return 200, {}, None

        raw_status = getattr(nav_response, "status", None)
        if raw_status is None:
            raw_status = getattr(nav_response, "status_code", None)
        if callable(raw_status):
            raw_status = raw_status()
        try:
            status_code = int(raw_status) if raw_status is not None else 200
        except (TypeError, ValueError):
            status_code = 200

        raw_hdrs = getattr(nav_response, "headers", None)
        if callable(raw_hdrs):
            raw_hdrs = raw_hdrs()
        if isinstance(raw_hdrs, dict):
            headers = {str(k).lower(): str(v) for k, v in raw_hdrs.items()}
        elif raw_hdrs is not None and hasattr(raw_hdrs, "items"):
            headers = {str(k).lower(): str(v) for k, v in raw_hdrs.items()}
        else:
            headers = {}

        retry_after = headers.get("retry-after")
        return status_code, headers, retry_after

    async def _extract_page_text_safe(self) -> str:
        extract_text = getattr(self.page, "extract_text", None)
        if callable(extract_text):
            try:
                res = await extract_text()
                if isinstance(res, str):
                    return res
                if hasattr(res, "text") and isinstance(res.text, str):
                    return res.text
            except Exception:
                return ""
        return ""

    async def crawl(
        self,
        start_url: str,
        max_pages: int = 5,
        *,
        seed_sitemap: bool = False,
        target_query: Optional[str] = None,
    ) -> List[ExtractionRecord]:
        """Crawls starting from `start_url` using a persistent priority frontier."""
        frontier = PriorityCrawlFrontier(
            target_query=target_query,
            max_depth=self.max_depth,
            db_path=self.db_path,
            task_queue=self.task_queue,
            domain_blacklist=self.domain_blacklist,
            deduplicator=self.deduplicator,
        )
        self.frontier = frontier
        results: List[ExtractionRecord] = []
        pages_crawled = 0

        try:
            frontier.push(start_url, depth=0)

            if seed_sitemap:
                try:
                    mapper = self.sitemap_mapper
                    if mapper is None:
                        from .mapper import SiteMapper
                        mapper = SiteMapper()
                    site_map = await mapper.map_site(start_url)
                    mapped_urls = (
                        site_map
                        if isinstance(site_map, list)
                        else (getattr(site_map, "urls", []) or [])
                    )
                    frontier.seed_from_sitemap(mapped_urls, depth=1, parent_url=start_url)
                except Exception as exc:
                    logger.debug(f"Sitemap seeding skipped for {start_url}: {exc}")

            while pages_crawled < max_pages:
                item = frontier.pop()
                if item is None:
                    break

                current_url = item.url
                if self.politeness.is_blacklisted(current_url):
                    frontier.mark_completed(item)
                    continue

                logger.info(f"Crawling: {current_url}")
                await self.politeness.wait_for_slot(current_url)

                try:
                    async def _crawl_page() -> Tuple[Any, float]:
                        t0 = time.perf_counter()
                        nav_resp = await self.page.goto(current_url)
                        rtt_ms = (time.perf_counter() - t0) * 1000.0
                        return nav_resp, rtt_ms

                    nav_response, rtt_ms = await self.page.circuit_breaker.execute(
                        lambda: self.page.retry_policy.execute(_crawl_page),
                        operation_name=f"crawl_{current_url}",
                    )
                    status_code, resp_headers, retry_after = self._extract_response_metadata(nav_response)
                    self.politeness.record_observation(
                        current_url,
                        status_code=status_code,
                        rtt_ms=rtt_ms,
                        retry_after_header=retry_after,
                    )

                    page_text: Optional[str] = None
                    if self.challenge_coordinator is not None:
                        needs_challenge_check = (
                            status_code in (403, 429, 503)
                            or "cf-mitigated" in resp_headers
                            or "x-datadome" in resp_headers
                        )
                        is_challenge = False
                        if needs_challenge_check:
                            page_text = await self._extract_page_text_safe()
                            is_challenge = self.challenge_coordinator.clearance_bridge.is_challenge_response(
                                status_code,
                                resp_headers,
                                page_text,
                            )

                        outcome = await self.challenge_coordinator.handle_navigation_event(
                            current_url,
                            status_code=status_code,
                            is_challenge=is_challenge,
                            current_proxy=getattr(self.page, "active_proxy", None),
                            latency_ms=rtt_ms,
                            page_session=self.page,
                        )
                        self.challenge_outcomes.append(outcome)
                        if outcome.action in ("COOLDOWN_ABORT", "ABORTED", "HANDOFF_PENDING"):
                            frontier.mark_failed(item)
                            continue

                    page_links = await self.page.extract_links()
                    pages_crawled += 1
                    if page_text is None:
                        page_text = await self._extract_page_text_safe()

                    is_dup = False
                    if page_text.strip():
                        is_dup, _, _, _ = frontier.is_content_duplicate(page_text, url=current_url)

                    frontier.mark_completed(item, content_text=page_text if page_text.strip() else None)

                    if page_links and not is_dup:
                        results.extend(page_links)
                        for link_record in page_links:
                            url = (
                                getattr(link_record, "href", None)
                                or getattr(link_record, "url", None)
                                or (link_record.get("url") if isinstance(link_record, dict) else None)
                            )
                            anchor = (
                                getattr(link_record, "text", "")
                                or (link_record.get("text", "") if isinstance(link_record, dict) else "")
                            )
                            if url and isinstance(url, str) and url.startswith("http"):
                                frontier.push(
                                    url,
                                    base_url=current_url,
                                    anchor_text=str(anchor or ""),
                                    depth=item.depth + 1,
                                    parent_score=item.priority_score,
                                    parent_url=current_url,
                                )
                except Exception as exc:
                    logger.error(f"Failed to crawl {current_url}: {exc}")
                    frontier.mark_failed(item)
        finally:
            frontier.close()

        return results
