"""
Deep CAPI & GTM Defect Auditor Client (Feature #2).
Powered by Behavioral Playwright (Level 5 Quantum Stealth).
Sniffs network beacons, DOM dataLayer, Meta Pixel initialization,
and diagnoses Server-Side CAPI absence and eventID deduplication failures.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlparse

from behavioral_playwright.browser.pool import BrowserPoolManager
from behavioral_playwright.config.settings import BrowserConfig
from behavioral_playwright.logging import get_logger
from behavioral_playwright.models.capi_gtm_dtos import (
    CapiGtmAuditMetricsDTO,
    CapiGtmAuditReportDTO,
)

logger = get_logger("integrations.capi_gtm_auditor")

THIRD_PARTY_NON_CAPI_DOMAINS = frozenset({
    "facebook.com",
    "connect.facebook.net",
    "googletagmanager.com",
    "google-analytics.com",
    "google.com",
    "doubleclick.net",
})

CAPI_GATEWAY_DOMAINS = frozenset({
    "stape.io",
    "elevar.com",
    "conversionsapigateway.com",
})

CAPI_SUBDOMAIN_PREFIXES = (
    "sgtm.",
    "capig.",
    "capi.",
    "metrics.",
    "server.",
    "track.",
    "ss.",
)

CAPI_PATH_PATTERNS = (
    "/sub/capi",
    "/capi/",
    "/g/collect",
    "/mp/collect",
)


def extract_pixel_and_event_from_url(req_url: str) -> Optional[Dict[str, Optional[str]]]:
    """
    Parses Meta Pixel beacon URL (facebook.com/tr/...) and extracts
    pixel_id, event_name, and event_id (eid).
    """
    if not req_url or not req_url.strip():
        return None

    parsed = urlparse(req_url.strip())
    hostname = (parsed.hostname or "").lower()

    if "facebook.com" not in hostname or not parsed.path.startswith("/tr"):
        return None

    if parsed.path == "/tr/err":
        return None

    qs = parse_qs(parsed.query)
    pixel_id = qs.get("id", [None])[0]
    event_name = qs.get("ev", ["PageView"])[0]

    # event_id can be in eid, event_id, or cd[event_id]
    event_id = qs.get("eid", [None])[0] or qs.get("event_id", [None])[0] or qs.get("cd[event_id]", [None])[0]

    if pixel_id is None and "ev" not in qs:
        return None

    return {
        "pixel_id": pixel_id,
        "event_name": event_name,
        "event_id": event_id,
    }


def extract_gtm_id_from_url(req_url: str) -> Optional[str]:
    """
    Extracts GTM container ID from googletagmanager.com/gtm.js script requests.
    """
    if not req_url or not req_url.strip():
        return None

    parsed = urlparse(req_url.strip())
    hostname = (parsed.hostname or "").lower()

    if "googletagmanager.com" not in hostname or "gtm.js" not in parsed.path:
        return None

    qs = parse_qs(parsed.query)
    gtm_id = qs.get("id", [None])[0]

    if gtm_id and gtm_id.strip().upper().startswith("GTM-"):
        return gtm_id.strip().upper()

    return None


def is_server_side_capi_endpoint(req_url: str, target_website: str) -> bool:
    """
    Determines if an outbound network request is targeted at a Server-Side CAPI
    or sGTM gateway endpoint (first-party subdomain or recognized vendor proxy).
    """
    if not req_url or not target_website:
        return False

    parsed_req = urlparse(req_url.strip())
    parsed_target = urlparse(target_website.strip())

    req_host = (parsed_req.hostname or "").lower()
    target_host = (parsed_target.hostname or "").lower().removeprefix("www.")
    req_path = parsed_req.path.lower()

    # Never consider standard third-party trackers as server-side CAPI
    if any(req_host == d or req_host.endswith("." + d) for d in THIRD_PARTY_NON_CAPI_DOMAINS):
        return False

    # 1. Recognized CAPI gateways (Stape, Elevar, Meta CAPIG)
    if any(gw in req_host for gw in CAPI_GATEWAY_DOMAINS):
        return True

    # 2. First-party subdomain dedicated to sGTM / CAPI (e.g. sgtm.target.com)
    if target_host and req_host.endswith("." + target_host) and req_host != "www." + target_host:
        if any(req_host.startswith(pfx) for pfx in CAPI_SUBDOMAIN_PREFIXES):
            return True

    # 3. Same-origin proxy endpoint for CAPI / sGTM
    if req_host == target_host or req_host == "www." + target_host:
        if any(p in req_path for p in CAPI_PATH_PATTERNS):
            return True

    return False


def calculate_tracking_health(
    has_meta_pixel: bool,
    has_gtm: bool,
    server_side_capi_active: bool,
    event_deduplication_ready: bool,
) -> Tuple[int, str]:
    """
    Computes weighted 0-100 tracking health score and corresponding rating label.
    Weights:
      - Meta Pixel: 35 points
      - GTM Container: 20 points
      - Server CAPI: 25 points
      - Event Deduplication: 20 points
    """
    score = 0
    if has_meta_pixel:
        score += 35
    if has_gtm:
        score += 20
    if server_side_capi_active:
        score += 25
    if event_deduplication_ready:
        score += 20

    if score >= 85:
        label = f"{score}/100 (EXCELLENT)"
    elif score >= 65:
        label = f"{score}/100 (MODERATE)"
    elif score >= 40:
        label = f"{score}/100 (POOR)"
    else:
        label = f"{score}/100 (CRITICAL)"

    return score, label


class DeepCapiGtmAuditorClient:
    """
    Enterprise auditor client inspecting Meta Pixel, Server-Side CAPI,
    GTM container health, and deduplication parity on target websites.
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

    async def audit_website(self, target_website: str) -> CapiGtmAuditReportDTO:
        """
        Navigates to the target website with tracker interception enabled,
        sniffs network beacons, evaluates DOM tracking artifacts, and generates
        a comprehensive CapiGtmAuditReportDTO.
        """
        url = target_website.strip()
        if not url.startswith("http://") and not url.startswith("https://"):
            url = f"https://{url}"

        pool = await self._get_pool()
        warnings: List[str] = []

        detected_pixel_ids: Set[str] = set()
        detected_gtm_ids: Set[str] = set()
        events_fired: List[str] = []
        events_with_eid: Set[str] = set()
        events_missing_eid: Set[str] = set()
        capi_endpoint_detected = False

        async with pool.get_page(allow_media=False, allow_trackers=True) as page:
            def _on_request(request: Any) -> None:
                nonlocal capi_endpoint_detected
                req_url = request.url

                # 1. Meta Pixel inspection
                pixel_info = extract_pixel_and_event_from_url(req_url)
                if pixel_info:
                    p_id = pixel_info.get("pixel_id")
                    ev_name = pixel_info.get("event_name") or "PageView"
                    eid = pixel_info.get("event_id")

                    if p_id:
                        detected_pixel_ids.add(p_id)
                    events_fired.append(ev_name)

                    if eid:
                        events_with_eid.add(ev_name)
                    else:
                        events_missing_eid.add(ev_name)

                # 2. GTM container inspection
                gtm_id = extract_gtm_id_from_url(req_url)
                if gtm_id:
                    detected_gtm_ids.add(gtm_id)

                # 3. Server-side CAPI / sGTM proxy inspection
                if is_server_side_capi_endpoint(req_url, url):
                    capi_endpoint_detected = True

            page.on("request", _on_request)

            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=35000)
            except Exception as exc:
                logger.warning(f"Navigation warning for {url}: {exc}")
                warnings.append(f"Navigation warning: {str(exc)}")

            try:
                await page.wait_for_load_state("networkidle", timeout=4000)
            except Exception as idle_exc:
                logger.debug(f"Networkidle timeout for {url}: {idle_exc}")
                warnings.append(f"Networkidle timeout: {str(idle_exc)}")

            # In-page DOM evaluation for inline scripts, dataLayer, and tracking globals
            dom_data: Dict[str, Any] = {}
            try:
                dom_data = await page.evaluate(
                    r"""() => {
                        const res = {
                            dom_pixel_ids: [],
                            dom_gtm_ids: [],
                            datalayer_events: [],
                            has_capi_cookie_marker: false
                        };

                        // 1. Check window.dataLayer and Google Tag Manager runtime state
                        if (Array.isArray(window.dataLayer)) {
                            window.dataLayer.forEach(item => {
                                if (item && typeof item === 'object' && item.event) {
                                    res.datalayer_events.push(String(item.event));
                                }
                            });
                        }
                        if (window.google_tag_manager && typeof window.google_tag_manager === 'object') {
                            Object.keys(window.google_tag_manager).forEach(k => {
                                if (/^GTM-[A-Z0-9]+$/i.test(k)) {
                                    res.dom_gtm_ids.push(k.toUpperCase());
                                }
                            });
                        }

                        // 2. Check runtime Meta Pixel state (catches Pixels injected dynamically via GTM)
                        try {
                            if (window.fbq && typeof window.fbq.getState === 'function') {
                                const state = window.fbq.getState();
                                if (state && Array.isArray(state.pixels)) {
                                    state.pixels.forEach(p => {
                                        if (p && p.id) res.dom_pixel_ids.push(String(p.id));
                                    });
                                }
                            }
                            if (window._fbq && window._fbq.instance && window._fbq.instance.pixelsByID) {
                                Object.keys(window._fbq.instance.pixelsByID).forEach(id => {
                                    res.dom_pixel_ids.push(String(id));
                                });
                            }
                        } catch (e) {}

                        // 3. Scan script tags using textContent (never innerText on hidden <script> nodes)
                        const scripts = document.querySelectorAll('script');
                        scripts.forEach(s => {
                            const src = s.src || '';
                            const text = s.textContent || '';

                            // Match GTM ID in src or inline script
                            const gtmMatch = src.match(/[?&]id=(GTM-[A-Z0-9]+)/i) || text.match(/\b(GTM-[A-Z0-9]+)\b/i);
                            if (gtmMatch) {
                                res.dom_gtm_ids.push(gtmMatch[1].toUpperCase());
                            }

                            // Match Meta Pixel ID
                            const fbMatch = text.match(/fbq\s*\(\s*['"]init['"]\s*,\s*['"](\d+)['"]/i);
                            if (fbMatch) {
                                res.dom_pixel_ids.push(fbMatch[1]);
                            }
                        });

                        // 4. Check for true sGTM / Server-Side CAPI first-party cookie markers (FPID, FPLC)
                        const cookies = document.cookie || '';
                        if (cookies.includes('FPID=') || cookies.includes('FPLC=')) {
                            res.has_capi_cookie_marker = true;
                        }

                        return res;
                    }"""
                )
            except Exception as exc:
                logger.error(f"DOM evaluation error during CAPI/GTM audit: {exc}")
                warnings.append(f"DOM evaluation error: {str(exc)}")

        # Merge network and DOM findings
        dom_pixels = dom_data.get("dom_pixel_ids", [])
        for pid in dom_pixels:
            if pid:
                detected_pixel_ids.add(str(pid))

        dom_gtms = dom_data.get("dom_gtm_ids", [])
        for gid in dom_gtms:
            if gid:
                detected_gtm_ids.add(str(gid))

        all_pixel_list = sorted(list(detected_pixel_ids))
        all_gtm_list = sorted(list(detected_gtm_ids))

        has_meta_pixel = len(all_pixel_list) > 0
        pixel_id = all_pixel_list[0] if has_meta_pixel else None

        has_gtm = len(all_gtm_list) > 0
        gtm_id = all_gtm_list[0] if has_gtm else None

        # Deduplication is ready ONLY if pixel is active, we have at least one event with eid,
        # and zero events fired without eid
        event_deduplication_ready = (
            has_meta_pixel and len(events_with_eid) > 0 and len(events_missing_eid) == 0
        )

        server_side_capi_active = capi_endpoint_detected or bool(
            dom_data.get("has_capi_cookie_marker")
        )

        num_score, score_label = calculate_tracking_health(
            has_meta_pixel=has_meta_pixel,
            has_gtm=has_gtm,
            server_side_capi_active=server_side_capi_active,
            event_deduplication_ready=event_deduplication_ready,
        )

        critical_leaks: List[str] = []
        if not has_meta_pixel:
            critical_leaks.append("❌ Meta Pixel Missing: No Facebook Pixel (fbq) detected on website.")
        if not has_gtm:
            critical_leaks.append("❌ Google Tag Manager Missing: No GTM-XXXXXX container found on website.")
        if has_meta_pixel and not server_side_capi_active:
            critical_leaks.append("❌ Server-Side CAPI Missing: Losing ~30% purchase data on Safari/iOS devices.")
        if has_meta_pixel and not event_deduplication_ready:
            critical_leaks.append("❌ Missing eventID: Browser and server events will duplicate inside Ads Manager.")

        metrics = CapiGtmAuditMetricsDTO(
            has_meta_pixel=has_meta_pixel,
            pixel_id=pixel_id,
            all_pixel_ids=all_pixel_list,
            has_gtm=has_gtm,
            gtm_id=gtm_id,
            all_gtm_ids=all_gtm_list,
            server_side_capi_active=server_side_capi_active,
            event_deduplication_ready=event_deduplication_ready,
            tracking_health_score=score_label,
            numeric_health_score=num_score,
            events_fired=events_fired,
            events_missing_event_id=sorted(list(events_missing_eid)),
        )

        return CapiGtmAuditReportDTO(
            target_website=url,
            audit_results=metrics,
            critical_leaks_found=critical_leaks,
            warnings=warnings,
        )


__all__ = [
    "DeepCapiGtmAuditorClient",
    "extract_pixel_and_event_from_url",
    "extract_gtm_id_from_url",
    "is_server_side_capi_endpoint",
    "calculate_tracking_health",
]

