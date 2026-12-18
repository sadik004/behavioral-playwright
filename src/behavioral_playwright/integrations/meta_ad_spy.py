"""
Meta Ads & Landing Page Spy Integration Client (Feature #1).
Powered by Behavioral Playwright (Level 5 Quantum Stealth).
Scrapes active advertisements from Meta Ad Library, unquotes outbound tracking links,
calculates ad lifecycle age, and extracts clean destination landing pages.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
import re
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse, urlunparse

from behavioral_playwright.browser.pool import BrowserPoolManager
from behavioral_playwright.config.settings import BrowserConfig
from behavioral_playwright.logging import get_logger
from behavioral_playwright.models.meta_ad_spy_dtos import (
    DestinationType,
    MetaAdSpyItemDTO,
    MetaAdSpyReportDTO,
)

logger = get_logger("integrations.meta_ad_spy")

# O(1) Domain classification and query stripping sets
WHATSAPP_DOMAINS: FrozenSet[str] = frozenset({
    "wa.me",
    "api.whatsapp.com",
    "whatsapp.com",
    "chat.whatsapp.com",
})

MESSENGER_DOMAINS: FrozenSet[str] = frozenset({
    "m.me",
    "messenger.com",
    "www.messenger.com",
})

SOCIAL_DOMAINS: FrozenSet[str] = frozenset({
    "facebook.com",
    "www.facebook.com",
    "m.facebook.com",
    "fb.com",
    "fb.me",
    "instagram.com",
    "www.instagram.com",
})

FACEBOOK_REDIRECT_HOSTS: FrozenSet[str] = frozenset({
    "l.facebook.com",
    "lm.facebook.com",
    "l.instagram.com",
})

STRIP_QUERY_PARAMS: FrozenSet[str] = frozenset({
    "fbclid",
    "h",
    "__tn__",
    "c[0]",
    "ref",
    "refsrc",
})


def build_ad_library_url(query: str, country: str = "BD", active_status: str = "all") -> str:
    """Builds standard Meta Ad Library URL for keyword searches."""
    if not query or not query.strip():
        raise ValueError("Search query cannot be empty or whitespace.")

    norm_country = country.strip().upper() if country else "BD"
    encoded_q = quote(query.strip())
    return (
        f"https://www.facebook.com/ads/library/"
        f"?active_status={active_status}&ad_type=all&country={norm_country}"
        f"&q={encoded_q}&search_type=keyword_unordered&media_type=all"
    )


def unpack_facebook_redirect(raw_url: Optional[str]) -> Tuple[Optional[str], DestinationType]:
    """
    Unpacks wrapped facebook outbound links (e.g. l.facebook.com/l.php?u=...).
    Strips tracking query parameters (fbclid, h, etc.) and classifies destination type in O(1).
    """
    if not raw_url or not raw_url.strip():
        return None, "NONE"

    target_url = raw_url.strip()
    parsed = urlparse(target_url)

    # 1. Unpack l.facebook.com redirect wrapper
    if parsed.netloc.lower() in FACEBOOK_REDIRECT_HOSTS:
        qs = parse_qs(parsed.query)
        if "u" in qs and qs["u"]:
            target_url = unquote(qs["u"][0])
            parsed = urlparse(target_url)

    # 2. Strip tracking parameters while retaining legitimate business query parameters
    if parsed.query:
        qs_dict = parse_qs(parsed.query, keep_blank_values=True)
        clean_qs = {k: v for k, v in qs_dict.items() if k.lower() not in STRIP_QUERY_PARAMS}
        clean_query = urlencode(clean_qs, doseq=True) if clean_qs else ""
        parsed = parsed._replace(query=clean_query)

    clean_url = urlunparse(parsed)
    hostname = (parsed.hostname or "").lower()

    # 3. O(1) Domain Classification (exact set lookup first, then base domain suffix)
    if hostname in WHATSAPP_DOMAINS or any(hostname.endswith("." + d) for d in WHATSAPP_DOMAINS):
        return clean_url, "WHATSAPP"

    if hostname in MESSENGER_DOMAINS or any(hostname.endswith("." + d) for d in MESSENGER_DOMAINS):
        return clean_url, "MESSENGER"

    if hostname in SOCIAL_DOMAINS or any(hostname.endswith("." + d) for d in SOCIAL_DOMAINS):
        return clean_url, "SOCIAL"

    if parsed.scheme in ("http", "https") and hostname:
        return clean_url, "WEBSITE"

    return clean_url, "NONE"


def calculate_days_running(
    start_date_str: Optional[str],
    reference_date: Optional[date] = None,
) -> int:
    """
    Parses ad start date string and calculates total running days against reference date.
    Returns 0 if unparseable or date is in the future.
    """
    if not start_date_str or not start_date_str.strip():
        return 0

    ref = reference_date or datetime.now(timezone.utc).date()
    cleaned = start_date_str.strip()

    # Strip prefixes like 'Started running on '
    cleaned = re.sub(r"(?i)^started\s+running\s+on\s+", "", cleaned).strip()

    # Common Meta Ad Library date formats
    date_formats = (
        "%d %b %Y",
        "%b %d, %Y",
        "%d %B %Y",
        "%B %d, %Y",
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%m/%d/%Y",
    )

    for fmt in date_formats:
        try:
            parsed_dt = datetime.strptime(cleaned, fmt).date()
            delta = (ref - parsed_dt).days
            return max(0, delta)
        except ValueError:
            continue

    # Regex fallback for embedded dates like "25 Oct 2026" or "Oct 25, 2026"
    match = re.search(r"(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})|([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})", cleaned)
    if match:
        matched_str = match.group(0).replace(",", "").strip()
        for fmt in ("%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y"):
            try:
                parsed_dt = datetime.strptime(matched_str, fmt).date()
                delta = (ref - parsed_dt).days
                return max(0, delta)
            except ValueError:
                continue

    return 0


class MetaAdLibrarySpyClient:
    """
    Enterprise client for scraping, decoding, and cataloging live advertisements
    from the Meta Ad Library using Behavioral Playwright browser pooling.
    """

    def __init__(self, pool: Optional[BrowserPoolManager] = None) -> None:
        self._pool = pool
        self._owns_pool = pool is None

    async def _get_pool(self) -> BrowserPoolManager:
        if self._pool is None:
            config = BrowserConfig(headless=True, allow_media=False)
            self._pool = BrowserPoolManager(config=config)
            await self._pool.initialize()
        elif not self._pool.is_initialized:
            await self._pool.initialize()
        return self._pool

    async def close(self) -> None:
        """Terminates owned master browser pool."""
        if self._owns_pool and self._pool is not None and self._pool.is_initialized:
            await self._pool.shutdown()

    async def spy_ads(
        self,
        query: str,
        country: str = "BD",
        max_ads: int = 20,
        scroll_steps: int = 3,
    ) -> MetaAdSpyReportDTO:
        """
        Executes end-to-end Meta Ad Library scouting for a query/location.
        Returns validated MetaAdSpyReportDTO with unpacked landing pages.
        """
        search_url = build_ad_library_url(query=query, country=country)
        pool = await self._get_pool()
        warnings: List[str] = []

        raw_cards: List[Dict[str, Any]] = []

        async with pool.get_page(allow_media=False) as page:
            try:
                await page.goto(search_url, wait_until="domcontentloaded", timeout=40000)
            except Exception as exc:
                logger.warning(f"Initial navigation warning for {search_url}: {exc}")
                warnings.append(f"Navigation warning: {str(exc)}")

            # Multi-step smooth scroll to trigger lazy-loaded cards
            for step in range(scroll_steps):
                try:
                    await page.evaluate("window.scrollBy(0, 1400)")
                    try:
                        await page.wait_for_load_state("networkidle", timeout=3000)
                    except Exception as idle_exc:
                        logger.debug(f"Scroll step {step + 1} networkidle timeout: {idle_exc}")
                        warnings.append(f"Scroll step {step + 1} networkidle timeout: {idle_exc}")
                except Exception as exc:
                    warnings.append(f"Scroll step {step + 1} issue: {str(exc)}")

            # Extract raw card payloads directly from DOM
            try:
                raw_cards = await page.evaluate(
                    r"""() => {
                        const results = [];
                        const idRegex = /(?:Library ID|লাইব্রেরি আইডি)[:\s]+(\d+)/gi;
                        const singleIdRegex = /(?:Library ID|লাইব্রেরি আইডি)[:\s]+(\d+)/i;

                        // 1. Collect explicit semantic card containers first
                        const candidateSet = new Set(
                            document.querySelectorAll('div[data-testid="ad-card"], div[role="article"]')
                        );

                        // 2. Anchor on text spans containing 'Library ID' and walk up to individual card boundary
                        const allSpans = document.querySelectorAll('span, div');
                        for (const el of allSpans) {
                            if (el.children.length === 0 && singleIdRegex.test(el.textContent || '')) {
                                let curr = el.parentElement;
                                let bestContainer = curr;
                                while (curr && curr !== document.body) {
                                    const text = curr.innerText || '';
                                    const matches = text.match(idRegex) || [];
                                    if (matches.length > 1) {
                                        break;
                                    }
                                    bestContainer = curr;
                                    curr = curr.parentElement;
                                }
                                if (bestContainer) {
                                    candidateSet.add(bestContainer);
                                }
                            }
                        }

                        let idx = 0;
                        candidateSet.forEach((card) => {
                            idx += 1;
                            const text = card.innerText || '';
                            if (!text) return;

                            // Extract Ad Library ID
                            const idMatch = text.match(singleIdRegex) || text.match(/\bID[:\s]+(\d+)\b/i);
                            const ad_id = idMatch ? idMatch[1] : `scraped_ad_${idx}`;

                            // Extract Start Date
                            const dateMatch = text.match(/Started running on\s+([A-Za-z0-9,\s]+?\d{4})/i) || text.match(/(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})/);
                            const started_date = dateMatch ? dateMatch[1] || dateMatch[0] : null;

                            // Active status
                            const is_active = !text.toLowerCase().includes("inactive");

                            // Company / Page Name
                            const pageLink = card.querySelector('a[href*="/ads/library/?active_status="], a[role="link"] span, strong, h4');
                            const company_name = pageLink ? (pageLink.innerText || '').trim() : '';

                            // Body text / hook
                            const bodyEl = card.querySelector('div[class*="_7jyr"], div[style*="white-space"], span[dir="auto"]');
                            const offer_hook = bodyEl ? (bodyEl.innerText || '').trim() : '';

                            // CTA Outbound Link
                            const ctaAnchor = card.querySelector('a[href*="l.facebook.com/l.php"], a[target="_blank"][href^="http"]:not([href*="facebook.com/ads/library"])');
                            const raw_outbound_url = ctaAnchor ? ctaAnchor.href : null;

                            if (company_name || ad_id) {
                                results.push({
                                    ad_id: ad_id,
                                    company_name: company_name || "Unknown Advertiser",
                                    started_running_on: started_date,
                                    is_active: is_active,
                                    offer_hook: offer_hook.substring(0, 500),
                                    raw_outbound_url: raw_outbound_url
                                });
                            }
                        });
                        return results;
                    }"""
                )
            except Exception as exc:
                logger.error(f"DOM evaluation error in MetaAdLibrarySpyClient: {exc}")
                warnings.append(f"DOM evaluation failed: {str(exc)}")

        # Process and validate cards into typed DTOs with O(1) deduplication
        seen_ad_ids: Set[str] = set()
        unique_landing_pages: Set[str] = set()
        landing_pages_list: List[str] = []
        parsed_ads: List[MetaAdSpyItemDTO] = []

        ref_today = datetime.now(timezone.utc).date()

        for card_data in raw_cards:
            ad_id = str(card_data.get("ad_id", "")).strip()
            if not ad_id or ad_id in seen_ad_ids:
                continue

            seen_ad_ids.add(ad_id)

            company_name = card_data.get("company_name", "Unknown Advertiser") or "Unknown Advertiser"
            raw_url = card_data.get("raw_outbound_url")
            clean_url, dest_type = unpack_facebook_redirect(raw_url)
            start_date_raw = card_data.get("started_running_on")
            days_run = calculate_days_running(start_date_raw, reference_date=ref_today)

            item = MetaAdSpyItemDTO(
                company_name=company_name,
                ad_id=ad_id,
                is_active=bool(card_data.get("is_active", True)),
                days_running=days_run,
                offer_hook=card_data.get("offer_hook", "") or "",
                clean_landing_page=clean_url,
                raw_outbound_url=raw_url,
                destination_type=dest_type,
                started_running_on=start_date_raw,
            )
            parsed_ads.append(item)

            # Deduplicated external WEBSITE landing pages for Feature #2 audit
            if dest_type == "WEBSITE" and clean_url and clean_url not in unique_landing_pages:
                unique_landing_pages.add(clean_url)
                landing_pages_list.append(clean_url)

            if len(parsed_ads) >= max_ads:
                break

        return MetaAdSpyReportDTO(
            query=query,
            country=country,
            library_search_url=search_url,
            total_cards_scanned=len(raw_cards),
            ads=parsed_ads,
            external_landing_pages=landing_pages_list,
            warnings=warnings,
        )


__all__ = [
    "MetaAdLibrarySpyClient",
    "build_ad_library_url",
    "unpack_facebook_redirect",
    "calculate_days_running",
    "WHATSAPP_DOMAINS",
    "MESSENGER_DOMAINS",
    "SOCIAL_DOMAINS",
    "FACEBOOK_REDIRECT_HOSTS",
    "STRIP_QUERY_PARAMS",
]
