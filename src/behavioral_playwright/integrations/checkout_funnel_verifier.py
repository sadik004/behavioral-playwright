"""Feature #4: Checkout Funnel & Live Event-ID Verifier.

Implements autonomous e-commerce checkout simulation and tracking beacon audit:
1. Navigates product page, clicks "Add to Cart", and proceeds to checkout stage.
2. Intercepts Meta Pixel (facebook.com/tr/) and GA4 (/collect) tracking pings.
3. Validates financial currency/value payloads with Decimal(18, 4) precision.
4. Audits eventID presence for server-side CAPI deduplication.
5. Captures unhandled page crashes and console errors.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import logging
import re
from typing import Any, Dict, List, Optional
import urllib.parse

from behavioral_playwright.automation.mouse import MouseController
from behavioral_playwright.automation.scroll import ScrollController
from behavioral_playwright.browser.pool import BrowserPoolManager
from behavioral_playwright.models.checkout_funnel_dtos import (
    CapturedBeaconEventDTO,
    CheckoutFunnelAuditReportDTO,
    FunnelStageResultDTO,
    FunnelStagesReportDTO,
)

logger = logging.getLogger("behavioral_playwright.checkout_funnel_verifier")


def parse_tracking_beacon_url(url: str) -> Optional[CapturedBeaconEventDTO]:
    """Extracts tracking event details, event_id, Decimal value, and currency from beacon URL."""
    if not url or not isinstance(url, str):
        return None

    try:
        parsed = urllib.parse.urlparse(url)
    except Exception as exc:
        logger.debug("Failed to parse beacon URL: %s", exc)
        return None

    hostname = (parsed.hostname or "").lower()
    path = parsed.path or ""

    # 1. Meta Pixel Beacon (e.g. facebook.com/tr/ or www.facebook.com/tr/)
    if "facebook.com" in hostname and "/tr" in path:
        qs = urllib.parse.parse_qs(parsed.query)
        event_name_list = qs.get("ev")
        if not event_name_list:
            return None
        event_name = event_name_list[0]

        event_id = qs.get("eid", [None])[0] or qs.get("cd[event_id]", [None])[0]
        raw_val = qs.get("cd[value]", [None])[0] or qs.get("value", [None])[0]
        currency = qs.get("cd[currency]", [None])[0] or qs.get("currency", [None])[0]

        dec_val: Optional[Decimal] = None
        if raw_val is not None:
            try:
                # Remove currency symbols or commas if present
                clean_num = re.sub(r"[^\d.-]", "", raw_val)
                if clean_num:
                    dec_val = Decimal(clean_num).quantize(Decimal("0.0001"))
            except (InvalidOperation, ValueError, TypeError) as exc:
                logger.debug("Failed to parse Decimal from %s: %s", raw_val, exc)

        return CapturedBeaconEventDTO(
            platform="Meta Pixel",
            event_name=event_name,
            event_id=event_id,
            value=dec_val,
            raw_value_str=raw_val,
            currency=currency,
            raw_url=url,
        )

    # 2. GA4 Beacon (e.g. google-analytics.com/g/collect, analytics.google.com/g/collect)
    if ("google-analytics.com" in hostname or "analytics.google.com" in hostname) and "/collect" in path:
        qs = urllib.parse.parse_qs(parsed.query)
        event_name_list = qs.get("en")
        if not event_name_list:
            return None
        event_name = event_name_list[0]

        event_id = (
            qs.get("ep.event_id", [None])[0]
            or qs.get("ep.transaction_id", [None])[0]
            or qs.get("transaction_id", [None])[0]
        )
        raw_val = (
            qs.get("epn.value", [None])[0]
            or qs.get("ep.value", [None])[0]
            or qs.get("value", [None])[0]
        )
        currency = (
            qs.get("cu", [None])[0]
            or qs.get("ep.currency", [None])[0]
            or qs.get("currency", [None])[0]
        )

        dec_val = None
        if raw_val is not None:
            try:
                clean_num = re.sub(r"[^\d.-]", "", raw_val)
                if clean_num:
                    dec_val = Decimal(clean_num).quantize(Decimal("0.0001"))
            except (InvalidOperation, ValueError, TypeError) as exc:
                logger.debug("Failed to parse Decimal from %s: %s", raw_val, exc)

        return CapturedBeaconEventDTO(
            platform="GA4",
            event_name=event_name,
            event_id=event_id,
            value=dec_val,
            raw_value_str=raw_val,
            currency=currency,
            raw_url=url,
        )

    return None


def evaluate_funnel_stages(
    target_url: str,
    captured_beacons: List[CapturedBeaconEventDTO],
    console_errors: List[str],
    add_to_cart_clicked: bool = False,
    checkout_navigated: bool = False,
    warnings: Optional[List[str]] = None,
) -> CheckoutFunnelAuditReportDTO:
    """Evaluates intercepted beacons and errors into a deterministic 3-stage funnel report."""
    warn_list = list(warnings or [])

    # Stage 1: ViewContent / PageView
    vc_beacon = next(
        (b for b in captured_beacons if b.event_name in ("ViewContent", "view_item")),
        next((b for b in captured_beacons if b.event_name in ("PageView", "page_view")), None),
    )

    if vc_beacon:
        val_str = (
            f"{vc_beacon.currency or ''} {vc_beacon.value}".strip()
            if vc_beacon.value is not None
            else vc_beacon.raw_value_str
        )
        view_content_stage = FunnelStageResultDTO(
            status="PASSED",
            fired=True,
            event_id_present=bool(vc_beacon.event_id),
            event_id=vc_beacon.event_id,
            payload_value=val_str,
            currency=vc_beacon.currency,
        )
    else:
        view_content_stage = FunnelStageResultDTO(
            status="CRITICAL_FAILED",
            fired=False,
            defect="No ViewContent or PageView tracking beacon fired on landing/product page.",
        )

    # Stage 2: AddToCart
    atc_beacon = next(
        (b for b in captured_beacons if b.event_name in ("AddToCart", "add_to_cart")),
        None,
    )

    if atc_beacon:
        val_str = (
            f"{atc_beacon.currency or ''} {atc_beacon.value}".strip()
            if atc_beacon.value is not None
            else atc_beacon.raw_value_str
        )
        if not atc_beacon.event_id:
            add_to_cart_stage = FunnelStageResultDTO(
                status="WARNING",
                fired=True,
                event_id_present=False,
                payload_value=val_str,
                currency=atc_beacon.currency,
                defect="Missing eventID! Browser and Server events cannot be deduplicated.",
            )
        elif atc_beacon.value is None or atc_beacon.value <= Decimal("0.0000"):
            add_to_cart_stage = FunnelStageResultDTO(
                status="WARNING",
                fired=True,
                event_id_present=True,
                event_id=atc_beacon.event_id,
                payload_value=val_str,
                currency=atc_beacon.currency,
                defect="ROAS tracking zero or missing monetary value in AddToCart payload.",
            )
        else:
            add_to_cart_stage = FunnelStageResultDTO(
                status="PASSED",
                fired=True,
                event_id_present=True,
                event_id=atc_beacon.event_id,
                payload_value=val_str,
                currency=atc_beacon.currency,
            )
    else:
        add_to_cart_stage = FunnelStageResultDTO(
            status="CRITICAL_FAILED",
            fired=False,
            event_id_present=False,
            defect="AddToCart button tracking broken or no AddToCart beacon fired.",
        )

    # Stage 3: Checkout Page
    checkout_beacon = next(
        (
            b
            for b in captured_beacons
            if b.event_name in ("InitiateCheckout", "begin_checkout", "Purchase", "purchase")
        ),
        None,
    )

    if checkout_beacon:
        val_str = (
            f"{checkout_beacon.currency or ''} {checkout_beacon.value}".strip()
            if checkout_beacon.value is not None
            else checkout_beacon.raw_value_str
        )
        if not checkout_beacon.event_id:
            checkout_stage = FunnelStageResultDTO(
                status="WARNING",
                fired=True,
                event_id_present=False,
                payload_value=val_str,
                currency=checkout_beacon.currency,
                defect="Missing eventID on checkout event! Risk of duplicate conversion counting.",
            )
        else:
            checkout_stage = FunnelStageResultDTO(
                status="PASSED",
                fired=True,
                event_id_present=True,
                event_id=checkout_beacon.event_id,
                payload_value=val_str,
                currency=checkout_beacon.currency,
            )
    else:
        if console_errors:
            checkout_stage = FunnelStageResultDTO(
                status="CRITICAL_FAILED",
                fired=False,
                error_log=console_errors[0],
                defect="Checkout page crashes before sending data to Meta Ads Manager!",
            )
        else:
            checkout_stage = FunnelStageResultDTO(
                status="CRITICAL_FAILED",
                fired=False,
                defect="No InitiateCheckout beacon fired on checkout stage.",
            )

    # Calculate strategic executive verdict
    if checkout_stage.status == "CRITICAL_FAILED" and console_errors:
        verdict = (
            "Client's checkout page has a fatal JavaScript conflict. "
            "100% of final sales are blind to Meta algorithm."
        )
    elif (
        view_content_stage.status == "PASSED"
        and add_to_cart_stage.status == "PASSED"
        and checkout_stage.status == "PASSED"
    ):
        verdict = "Full e-commerce funnel tracking is healthy with verified eventID deduplication and monetary payloads."
    elif add_to_cart_stage.status == "WARNING" and not add_to_cart_stage.event_id_present:
        verdict = "Funnel fires AddToCart without eventID deduplication; Server CAPI will cause duplicate conversion counts."
    else:
        verdict = "E-commerce checkout funnel has critical tracking drop-offs causing blind ad spend optimization."

    funnel_report = FunnelStagesReportDTO(
        view_content=view_content_stage,
        add_to_cart=add_to_cart_stage,
        checkout_page=checkout_stage,
    )

    return CheckoutFunnelAuditReportDTO(
        target_url=target_url,
        funnel_test_report=funnel_report,
        verdict=verdict,
        console_errors=console_errors,
        captured_beacons=captured_beacons,
        warnings=warn_list,
    )


class DeepCheckoutFunnelVerifierClient:
    """Async Playwright client for autonomous e-commerce checkout funnel simulation."""

    def __init__(self, pool: Optional[BrowserPoolManager] = None) -> None:
        self.pool = pool or BrowserPoolManager()
        self._owned_pool = pool is None

    async def verify_funnel(self, target_url: str, timeout_ms: int = 15000) -> CheckoutFunnelAuditReportDTO:
        """Simulates product discovery, AddToCart, and Checkout while sniffing beacons and console errors."""
        warnings: List[str] = []
        captured_beacons: List[CapturedBeaconEventDTO] = []
        console_errors: List[str] = []

        def _on_request(request: Any) -> None:
            try:
                req_url = request.url if hasattr(request, "url") else str(request)
                beacon = parse_tracking_beacon_url(req_url)
                if beacon:
                    captured_beacons.append(beacon)
            except Exception as exc:
                warnings.append(f"Network intercept error: {exc}")

        def _on_pageerror(err: Any) -> None:
            err_msg = str(err)
            console_errors.append(err_msg)

        def _on_console(msg: Any) -> None:
            try:
                if hasattr(msg, "type") and msg.type == "error":
                    text = msg.text if hasattr(msg, "text") else str(msg)
                    if not text:
                        return
                    # Ignore expected subresource abort messages from BrowserPoolManager route blocking
                    ignored_substrings = (
                        "net::ERR_FAILED",
                        "net::ERR_ABORTED",
                        "net::ERR_BLOCKED_BY_CLIENT",
                        "favicon.ico",
                    )
                    if any(ig in text for ig in ignored_substrings):
                        return
                    if not any(text in existing for existing in console_errors):
                        console_errors.append(text)
            except Exception as exc:
                warnings.append(f"Console listener error: {exc}")

        discover_funnel_js = """() => {
            // 1. Candidate product link
            let prodLink = null;
            const links = Array.from(document.querySelectorAll('a[href]'));
            for (const a of links) {
                const href = a.getAttribute('href') || '';
                if (href.match(/\\/(product|products|item|shop)\\/[^\\/]+/i)) {
                    prodLink = a.href;
                    break;
                }
            }

            // 2. Standard valid CSS selectors for Add to Cart
            let atcSelector = null;
            const atcCssCandidates = [
                'button.add-to-cart',
                'button.add_to_cart',
                'button#add-to-cart',
                'button[name="add"]',
                'button[data-action="add-to-cart"]',
                'button.single_add_to_cart_button',
                'a.single_add_to_cart_button'
            ];
            for (const sel of atcCssCandidates) {
                try {
                    if (document.querySelector(sel)) {
                        atcSelector = sel;
                        break;
                    }
                } catch (_) {}
            }

            // Fallback text-based Add to Cart button discovery (returns valid Playwright :has-text selector)
            if (!atcSelector) {
                const textBtns = Array.from(document.querySelectorAll('button, a, [role="button"], input[type="submit"]'));
                const atcPhrases = ['add to cart', 'add to bag', 'order now', 'buy now', 'অর্ডার করুন', 'কার্টে যোগ করুন'];
                for (const el of textBtns) {
                    const txt = (el.textContent || el.value || '').trim().toLowerCase();
                    if (txt && txt.length <= 40) {
                        for (const phrase of atcPhrases) {
                            if (txt.includes(phrase)) {
                                el.setAttribute('data-bp-atc-btn', 'true');
                                atcSelector = '[data-bp-atc-btn="true"]';
                                break;
                            }
                        }
                    }
                    if (atcSelector) break;
                }
            }

            // 3. Standard valid CSS selectors for Checkout
            let chkSelector = null;
            const chkCssCandidates = [
                'a.checkout-btn',
                'a.checkout',
                'button.checkout',
                'a[href*="checkout"]',
                'button[name="checkout"]'
            ];
            for (const sel of chkCssCandidates) {
                try {
                    if (document.querySelector(sel)) {
                        chkSelector = sel;
                        break;
                    }
                } catch (_) {}
            }

            if (!chkSelector) {
                const textBtns = Array.from(document.querySelectorAll('button, a, [role="button"]'));
                const chkPhrases = ['checkout', 'proceed to checkout', 'চেকআউট', 'অর্ডার কনফার্ম'];
                for (const el of textBtns) {
                    const txt = (el.textContent || '').trim().toLowerCase();
                    if (txt && txt.length <= 40) {
                        for (const phrase of chkPhrases) {
                            if (txt.includes(phrase)) {
                                el.setAttribute('data-bp-checkout-btn', 'true');
                                chkSelector = '[data-bp-checkout-btn="true"]';
                                break;
                            }
                        }
                    }
                    if (chkSelector) break;
                }
            }

            return {
                product_link: prodLink,
                add_to_cart_selector: atcSelector,
                checkout_selector: chkSelector
            };
        }"""

        async with self.pool.get_page(allow_media=False, allow_trackers=True) as page:
            page.on("request", _on_request)
            page.on("pageerror", _on_pageerror)
            page.on("console", _on_console)

            # 1. Navigate to target URL
            try:
                await page.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    await page.wait_for_load_state("networkidle", timeout=4000)
                except Exception as idle_exc:
                    warnings.append(f"Initial networkidle warning: {idle_exc}")
            except Exception as exc:
                warnings.append(f"Initial navigation warning: {exc}")

            # 2. Inspect DOM for product link or buttons
            dom_data: Dict[str, Any] = {}
            try:
                dom_data = await page.evaluate(discover_funnel_js)
            except Exception as exc:
                warnings.append(f"DOM inspection warning: {exc}")

            product_link = dom_data.get("product_link") if isinstance(dom_data, dict) else None
            atc_selector = dom_data.get("add_to_cart_selector") if isinstance(dom_data, dict) else None
            chk_selector = dom_data.get("checkout_selector") if isinstance(dom_data, dict) else None

            # If no Add to Cart on landing page, but product link found, navigate to product
            if not atc_selector and product_link:
                try:
                    await page.goto(product_link, wait_until="domcontentloaded", timeout=timeout_ms)
                    try:
                        await page.wait_for_load_state("networkidle", timeout=4000)
                    except Exception as idle_exc:
                        warnings.append(f"Product page networkidle warning: {idle_exc}")
                except Exception as exc:
                    warnings.append(f"Product page navigation warning: {exc}")

                try:
                    post_nav_data = await page.evaluate(discover_funnel_js)
                    if isinstance(post_nav_data, dict):
                        atc_selector = post_nav_data.get("add_to_cart_selector") or atc_selector
                        chk_selector = post_nav_data.get("checkout_selector") or chk_selector
                except Exception as eval_exc:
                    warnings.append(f"Product page DOM inspection warning: {eval_exc}")

            mouse = MouseController(page)
            scroller = ScrollController(page)

            atc_clicked = False
            if atc_selector:
                try:
                    await scroller.to_element(atc_selector)
                    await mouse.click(atc_selector, humanize=True)
                    atc_clicked = True
                    try:
                        await page.wait_for_load_state("networkidle", timeout=3000)
                    except Exception as wait_exc:
                        warnings.append(f"Post-AddToCart networkidle warning: {wait_exc}")

                    if not chk_selector:
                        post_atc_data = await page.evaluate(discover_funnel_js)
                        if isinstance(post_atc_data, dict):
                            chk_selector = post_atc_data.get("checkout_selector")
                except Exception as exc:
                    warnings.append(f"AddToCart click failed: {exc}")

            chk_navigated = False
            if chk_selector:
                try:
                    await scroller.to_element(chk_selector)
                    await mouse.click(chk_selector, humanize=True)
                    chk_navigated = True
                    try:
                        await page.wait_for_load_state("networkidle", timeout=3000)
                    except Exception as wait_exc:
                        warnings.append(f"Post-Checkout click networkidle warning: {wait_exc}")
                except Exception as exc:
                    warnings.append(f"Checkout click failed: {exc}")

            return evaluate_funnel_stages(
                target_url=target_url,
                captured_beacons=captured_beacons,
                console_errors=console_errors,
                add_to_cart_clicked=atc_clicked,
                checkout_navigated=chk_navigated,
                warnings=warnings,
            )

    async def close(self) -> None:
        """Shuts down the underlying browser pool if owned."""
        if self._owned_pool and self.pool:
            if hasattr(self.pool, "shutdown") and callable(self.pool.shutdown):
                await self.pool.shutdown()
            elif hasattr(self.pool, "close") and callable(self.pool.close):
                await self.pool.close()

