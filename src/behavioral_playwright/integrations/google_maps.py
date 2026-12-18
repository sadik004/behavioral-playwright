"""Apify-grade Google Maps Places & Website Contact/Tech-Stack Enricher Actor.

Architecture grounded via NotebookLM + Web Gemini:
1. Event-driven XHR interception on `/search?tbm=map` (`service_workers="block"`,
   image/media/font route abortion, `)]}'` + `outer["d"]` decoding).
2. Incremental `div[role="feed"]` scroll pagination with `div.PbZDve` end-of-list
   detection and DOM fallback on schema drift.
3. Two-level canonical deduplication (`place_id` -> decimal `cid` -> `geo_hash`,
   plus `domain` enrichment cache).
4. Four-stage website contact & tech-stack enrichment waterfall (Aggregator filter ->
   Fast HTTP `/` -> Subpage `/contact|/about` probe -> Headless BP fallback).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

try:
    from playwright.async_api import async_playwright
except (ImportError, ModuleNotFoundError):
    async_playwright = None

from behavioral_playwright.logging import get_logger
from behavioral_playwright.models.google_maps_dtos import (
    EnrichedPlaceDTO,
    GoogleMapsRunResultDTO,
    GoogleMapsSearchInput,
    TechSignalDTO,
    WebsiteEnrichmentDTO,
)

logger = get_logger("google_maps")

AGGREGATOR_DOMAINS = frozenset({
    "facebook.com",
    "instagram.com",
    "yelp.com",
    "linktr.ee",
    "maps.google.com",
    "google.com",
    "youtube.com",
    "tiktok.com",
    "linkedin.com",
    "twitter.com",
    "x.com",
})

EMAIL_REGEX = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,12}")
EMAIL_BAD_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")
EMAIL_BAD_DOMAINS = ("sentry.io", "wixpress.com", "example.com", "domain.com", "email.com")
EMAIL_BAD_PREFIXES = ("noreply@", "no-reply@", "donotreply@", "do-not-reply@")

SUBPAGE_HREF_RE = re.compile(r'href=["\']([^"\']*(?:contact|about|team|imprint|connect)[^"\']*)["\']', re.I)
MAILTO_RE = re.compile(r'mailto:([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,12})', re.I)
SOCIAL_RE = re.compile(
    r'https?://(?:www\.)?(?:linkedin\.com/company/|facebook\.com/|instagram\.com/|x\.com/|youtube\.com/)[^\s"\'<>]+',
    re.I,
)

TECH_SIGNATURES: Dict[str, Tuple[str, ...]] = {
    "GoHighLevel": (
        "leadconnectorhq.com",
        "msgsndr.com",
        "widgets.leadconnectorhq.com",
        "stcdn.leadconnectorhq.com",
        "link.msgsndr.com",
        "funnels.msgsndr.com",
        "<chat-widget",
        "hl-chat-widget",
    ),
    "WordPress": (
        "/wp-content/",
        "/wp-includes/",
        'name="generator" content="wordpress',
        "wp-emoji-release.min.js",
        "wp-json",
    ),
    "Shopify": (
        "cdn.shopify.com",
        "shopify.theme",
        "shopify.shop",
        "myshopify.com",
        "/cart.js",
        "x-shopid",
    ),
    "HubSpot": (
        "js.hs-scripts.com",
        "js.hsforms.net",
        "js.hs-analytics.net",
        "hs-script-loader",
        "hubspotutk",
    ),
}


def safe_get(obj: Any, *indices: int, default: Any = None) -> Any:
    """Safely traverse nested lists by integer index."""
    cur = obj
    for idx in indices:
        if not isinstance(cur, (list, tuple)) or idx < 0 or idx >= len(cur):
            return default
        cur = cur[idx]
    return cur


def decode_tbm_map(raw_text: str) -> Any:
    """Decode Google Maps `/search?tbm=map` response stripping )]}' anti-XSSI guards."""
    cleaned = raw_text.lstrip()
    if cleaned.startswith(")]}'"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned[4:]
    cleaned = cleaned.split('/*""*/', 1)[0].rstrip("'")
    outer = json.loads(cleaned)
    if isinstance(outer, dict) and isinstance(outer.get("d"), str):
        inner = outer["d"].lstrip()
        if inner.startswith(")]}'"):
            inner = inner.split("\n", 1)[1] if "\n" in inner else inner[4:]
        return json.loads(inner)
    return outer


def extract_cid_from_ftid(ftid: Optional[str]) -> Optional[str]:
    """Convert hex feature ID `0x<hex1>:0x<hex2>` to decimal CID string."""
    if not ftid or ":" not in ftid:
        return None
    parts = ftid.split(":", 1)
    try:
        return str(int(parts[1], 16))
    except ValueError:
        return None


def compute_canonical_id(
    place_id: Optional[str],
    cid: Optional[str],
    name: str,
    lat: Optional[float],
    lng: Optional[float],
) -> str:
    """Deterministic place deduplication key: place_id -> cid -> geo_hash."""
    if place_id and place_id.startswith("ChIJ"):
        return place_id
    if cid:
        return f"cid:{cid}"
    norm = re.sub(r"\s+", " ", name.strip().lower())
    lat_r = round(lat, 4) if lat is not None else 0.0
    lng_r = round(lng, 4) if lng is not None else 0.0
    digest = hashlib.sha1(f"{norm}|{lat_r}|{lng_r}".encode("utf-8")).hexdigest()[:16]
    return f"geo:{digest}"


def parse_tbm_map_places(payload: Any) -> List[EnrichedPlaceDTO]:
    """Parse decoded `/search?tbm=map` JSON payload into validated EnrichedPlaceDTOs."""
    candidate_places: List[Any] = []
    rows_64 = safe_get(payload, 64, default=[])
    if isinstance(rows_64, list):
        for row in rows_64:
            place = safe_get(row, 1)
            if isinstance(place, list):
                candidate_places.append(place)

    if not candidate_places:
        rows_01 = safe_get(payload, 0, 1, default=[])
        if isinstance(rows_01, list):
            for row in rows_01:
                place = safe_get(row, 14)
                if isinstance(place, list):
                    candidate_places.append(place)

    if not candidate_places:
        return []

    places: List[EnrichedPlaceDTO] = []
    for place in candidate_places:
        name = safe_get(place, 11)
        if not isinstance(name, str) or not name.strip():
            continue
        place_id = safe_get(place, 78)
        if not isinstance(place_id, str):
            place_id = None
        ftid = safe_get(place, 10)
        if not isinstance(ftid, str):
            ftid = None
        cid = extract_cid_from_ftid(ftid)
        lat = safe_get(place, 9, 2)
        lng = safe_get(place, 9, 3)
        lat_f = float(lat) if isinstance(lat, (int, float)) else None
        lng_f = float(lng) if isinstance(lng, (int, float)) else None

        raw_cats = safe_get(place, 13, default=[])
        categories = [str(c) for c in raw_cats if isinstance(c, str)] if isinstance(raw_cats, list) else []

        rating = safe_get(place, 4, 7)
        review_count = safe_get(place, 4, 8)
        website = safe_get(place, 7, 0)
        phone = safe_get(place, 178, 0, 0) or safe_get(place, 178, 0, 3)
        full_address = safe_get(place, 39)

        raw_hours = safe_get(place, 203, 0, default=[])
        opening_hours: List[str] = []
        if isinstance(raw_hours, list):
            for entry in raw_hours:
                if isinstance(entry, list) and len(entry) >= 2:
                    day = str(entry[0])
                    times = entry[1] if isinstance(entry[1], list) else [entry[1]]
                    opening_hours.append(f"{day}: {', '.join(str(t) for t in times)}")

        canonical_id = compute_canonical_id(place_id, cid, name, lat_f, lng_f)
        maps_url = f"https://www.google.com/maps/place/?q=place_id:{place_id}" if place_id else (
            f"https://maps.google.com/?cid={cid}" if cid else None
        )
        places.append(
            EnrichedPlaceDTO(
                canonical_id=canonical_id,
                place_id=place_id,
                ftid=ftid,
                cid=cid,
                name=name.strip(),
                categories=categories,
                rating=float(rating) if isinstance(rating, (int, float)) else None,
                review_count=int(review_count) if isinstance(review_count, (int, float)) else None,
                website=str(website) if isinstance(website, str) and website.startswith("http") else None,
                phone=str(phone) if isinstance(phone, str) else None,
                full_address=str(full_address) if isinstance(full_address, str) else None,
                lat=lat_f,
                lng=lng_f,
                opening_hours=opening_hours,
                maps_url=maps_url,
                source_layer="xhr",
            )
        )
    return places


def extract_emails_from_html(html: str, domain: str) -> List[str]:
    """Extract and rank clean business emails from HTML."""
    candidates: List[str] = []
    candidates.extend(MAILTO_RE.findall(html))
    candidates.extend(EMAIL_REGEX.findall(html))
    seen: set[str] = set()
    cleaned: List[str] = []
    for raw in candidates:
        email = raw.strip().lower().rstrip(".,;:")
        if not email or email in seen:
            continue
        if email.endswith(EMAIL_BAD_SUFFIXES) or email.startswith(EMAIL_BAD_PREFIXES):
            continue
        if any(bad in email for bad in EMAIL_BAD_DOMAINS):
            continue
        seen.add(email)
        cleaned.append(email)
    # Prioritize emails matching the business domain
    cleaned.sort(key=lambda e: (0 if domain and domain in e else 1, e))
    return cleaned[:10]


def detect_tech_stack(html: str, headers: Optional[Dict[str, str]] = None) -> List[TechSignalDTO]:
    """Multi-signal Wappalyzer-style tech-stack detection."""
    haystack = html.lower()
    if headers:
        haystack += "\n" + "\n".join(f"{k.lower()}: {v.lower()}" for k, v in headers.items())
    signals: List[TechSignalDTO] = []
    for name, markers in TECH_SIGNATURES.items():
        matched = [m for m in markers if m in haystack]
        if matched:
            conf = min(1.0, 0.5 + 0.25 * len(matched))
            signals.append(TechSignalDTO(name=name, confidence=conf, evidence=matched))
    return signals


def normalize_domain(url: str) -> str:
    """Extract normalized lowercase host without www."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.netloc or "").lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def is_aggregator_domain(domain: str) -> bool:
    """Return True if domain is a social/directory aggregator rather than a business site."""
    return any(domain == agg or domain.endswith(f".{agg}") for agg in AGGREGATOR_DOMAINS)


def _sync_http_fetch(url: str, timeout: float = 8.0) -> Tuple[int, Dict[str, str], str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        headers = {k.lower(): v for k, v in resp.headers.items()}
        body = resp.read(512_000).decode("utf-8", errors="replace")
        return status, headers, body


class GoogleMapsActor:
    """Apify-grade Google Maps Places + Website Enrichment Actor."""

    def __init__(self, pool: Optional[Any] = None) -> None:
        self._pool = pool

    async def enrich_website(
        self,
        url: str,
        semaphore: asyncio.Semaphore,
        browser: Optional[Any] = None,
    ) -> WebsiteEnrichmentDTO:
        """Run 4-stage website enrichment waterfall for a single URL."""
        domain = normalize_domain(url)
        if not domain or is_aggregator_domain(domain):
            return WebsiteEnrichmentDTO(
                domain=domain or url,
                source_url=url,
                socials=[url] if domain else [],
                fetch_stage="stage_0_aggregator",
            )

        async with semaphore:
            html = ""
            headers: Dict[str, str] = {}
            stage = "stage_1_http"
            needs_bp = False
            try:
                status, headers, html = await asyncio.to_thread(_sync_http_fetch, url, 8.0)
                if status in (403, 503) or ('<div id="root"></div>' in html and len(html) < 4000):
                    needs_bp = True
            except urllib.error.HTTPError as exc:
                if exc.code in (403, 503):
                    needs_bp = True
                else:
                    return WebsiteEnrichmentDTO(
                        domain=domain,
                        source_url=url,
                        fetch_stage="error",
                        error=f"HTTP {exc.code}",
                    )
            except Exception as exc:
                return WebsiteEnrichmentDTO(
                    domain=domain,
                    source_url=url,
                    fetch_stage="error",
                    error=str(exc),
                )

            emails = extract_emails_from_html(html, domain)
            socials = sorted(set(SOCIAL_RE.findall(html)))[:10]
            tech_stack = detect_tech_stack(html, headers)

            # Stage 2: Subpage probe (/contact, /about) if no email found on /
            if not emails and not needs_bp:
                sub_urls: List[str] = []
                for rel in SUBPAGE_HREF_RE.findall(html):
                    full = urllib.parse.urljoin(url, rel)
                    if normalize_domain(full) == domain and full not in sub_urls:
                        sub_urls.append(full)
                    if len(sub_urls) >= 2:
                        break
                for sub_url in sub_urls:
                    try:
                        _, sub_headers, sub_html = await asyncio.to_thread(_sync_http_fetch, sub_url, 8.0)
                        emails.extend(e for e in extract_emails_from_html(sub_html, domain) if e not in emails)
                        socials = sorted(set(socials) | set(SOCIAL_RE.findall(sub_html)))[:10]
                        if not tech_stack:
                            tech_stack = detect_tech_stack(sub_html, sub_headers)
                        stage = "stage_2_subpage"
                    except Exception:
                        continue

            # Stage 3: Headless BP fallback on 403/503 or unhydrated SPA
            if needs_bp and browser is not None:
                try:
                    ctx = await browser.new_context(service_workers="block")
                    pg = await ctx.new_page()
                    await pg.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "media", "font") else r.continue_())
                    await pg.goto(url, wait_until="domcontentloaded", timeout=15000)
                    bp_html = await pg.content()
                    await ctx.close()
                    emails = extract_emails_from_html(bp_html, domain)
                    socials = sorted(set(SOCIAL_RE.findall(bp_html)))[:10]
                    tech_stack = detect_tech_stack(bp_html)
                    stage = "stage_3_bp"
                except Exception as exc:
                    return WebsiteEnrichmentDTO(
                        domain=domain,
                        source_url=url,
                        fetch_stage="error",
                        error=f"BP fallback failed: {exc}",
                    )

            has_ghl = any(sig.name == "GoHighLevel" for sig in tech_stack)
            return WebsiteEnrichmentDTO(
                domain=domain,
                source_url=url,
                emails=emails,
                socials=socials,
                tech_stack=tech_stack,
                has_ghl=has_ghl,
                fetch_stage=stage,
            )

    async def search_and_enrich(self, config: GoogleMapsSearchInput) -> GoogleMapsRunResultDTO:
        """Execute Google Maps XHR search + pagination + optional website enrichment."""
        if async_playwright is None:
            raise RuntimeError("playwright is required to run GoogleMapsActor")

        warnings: List[str] = []
        seen_places: Dict[str, EnrichedPlaceDTO] = {}
        raw_xhr_bodies: List[str] = []

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=config.headless)
            try:
                ctx = await browser.new_context(
                    locale="en-US",
                    viewport={"width": 1366, "height": 900},
                    service_workers="block",
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    ),
                )
                pg = await ctx.new_page()
                await pg.route(
                    "**/*",
                    lambda route: route.abort()
                    if route.request.resource_type in ("image", "media", "font")
                    else route.continue_(),
                )

                async def _on_response(resp: Any) -> None:
                    if "/search?tbm=map" in resp.url and resp.status == 200:
                        try:
                            raw_xhr_bodies.append(await resp.text())
                        except Exception:
                            pass

                pg.on("response", _on_response)
                encoded_q = urllib.parse.quote_plus(config.query)
                target_url = f"https://www.google.com/maps/search/{encoded_q}?hl={config.language}"
                await pg.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                await pg.wait_for_selector("div[role='feed'], a[href*='/maps/place/']", timeout=20000)

                def _ingest_pending_xhr() -> int:
                    added = 0
                    while raw_xhr_bodies:
                        body = raw_xhr_bodies.pop(0)
                        try:
                            decoded = decode_tbm_map(body)
                            for dto in parse_tbm_map_places(decoded):
                                if dto.canonical_id not in seen_places:
                                    seen_places[dto.canonical_id] = dto
                                    added += 1
                        except Exception as exc:
                            warnings.append(f"XHR decode/parse error: {exc}")
                    return added

                _ingest_pending_xhr()

                # Event-driven scroll pagination on div[role="feed"]
                stagnant_scrolls = 0
                feed = pg.locator("div[role='feed']").first
                while len(seen_places) < config.max_results and stagnant_scrolls < 3:
                    end_marker = pg.locator("div.PbZDve").first
                    if await end_marker.count() > 0 and await end_marker.is_visible():
                        break
                    if await feed.count() == 0:
                        break
                    prev_count = len(seen_places)
                    try:
                        async with pg.expect_response(
                            lambda r: "/search?tbm=map" in r.url and r.status == 200,
                            timeout=6000,
                        ):
                            await feed.evaluate("el => { el.scrollTop = el.scrollHeight; }")
                    except Exception:
                        await feed.evaluate("el => { el.scrollTop = el.scrollHeight; }")
                    await pg.wait_for_load_state("domcontentloaded")
                    _ingest_pending_xhr()
                    if len(seen_places) == prev_count:
                        stagnant_scrolls += 1
                    else:
                        stagnant_scrolls = 0

                # Schema-drift DOM fallback if XHR yielded 0 places while cards exist
                if not seen_places:
                    cards = pg.locator("a[href*='/maps/place/']")
                    card_count = await cards.count()
                    if card_count > 0:
                        warnings.append(
                            f"Schema-drift warning: XHR parsed 0 places while {card_count} DOM cards exist; using DOM fallback."
                        )
                        for idx in range(min(card_count, config.max_results)):
                            card = cards.nth(idx)
                            label = (await card.get_attribute("aria-label")) or ""
                            href = (await card.get_attribute("href")) or ""
                            if not label:
                                continue
                            ftid_m = re.search(r"(0x[0-9a-f]+:0x[0-9a-f]+)", href, re.I)
                            ftid = ftid_m.group(1) if ftid_m else None
                            cid = extract_cid_from_ftid(ftid)
                            lat_m = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", href)
                            lat_f = float(lat_m.group(1)) if lat_m else None
                            lng_f = float(lat_m.group(2)) if lat_m else None
                            canon = compute_canonical_id(None, cid, label, lat_f, lng_f)
                            if canon not in seen_places:
                                seen_places[canon] = EnrichedPlaceDTO(
                                    canonical_id=canon,
                                    ftid=ftid,
                                    cid=cid,
                                    name=label.strip(),
                                    lat=lat_f,
                                    lng=lng_f,
                                    maps_url=href,
                                    source_layer="dom_fallback",
                                )

                places_list = list(seen_places.values())[: config.max_results]

                # Two-level domain enrichment cache
                domain_cache: Dict[str, WebsiteEnrichmentDTO] = {}
                if config.enrich_websites:
                    sem = asyncio.Semaphore(config.max_enrichment_concurrency)
                    unique_urls: Dict[str, str] = {}
                    for pl in places_list:
                        if pl.website:
                            dom = normalize_domain(pl.website)
                            if dom and dom not in unique_urls:
                                unique_urls[dom] = pl.website

                    tasks = {
                        dom: asyncio.create_task(self.enrich_website(url, sem, browser=browser))
                        for dom, url in unique_urls.items()
                    }
                    for dom, task in tasks.items():
                        domain_cache[dom] = await task

                    for pl in places_list:
                        if pl.website:
                            dom = normalize_domain(pl.website)
                            if dom in domain_cache:
                                pl.enrichment = domain_cache[dom]

                ghl_count = sum(1 for pl in places_list if pl.enrichment and pl.enrichment.has_ghl)
                return GoogleMapsRunResultDTO(
                    query=config.query,
                    total_places=len(places_list),
                    enriched_domains=len(domain_cache),
                    ghl_detected_count=ghl_count,
                    places=places_list,
                    warnings=warnings,
                )
            finally:
                await browser.close()
