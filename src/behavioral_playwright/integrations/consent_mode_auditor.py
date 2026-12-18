"""Feature #3: Google Consent Mode v2 & Privacy Leak Validator.

Implements deep scanning of:
1. Google Consent Mode v2 4-signals: ad_storage, analytics_storage, ad_user_data, ad_personalization.
2. In-memory JavaScript inspection (window.google_tag_data.ics.entries, window.dataLayer).
3. Secret network collector parameters: &gcs= and &gcd= decoding.
4. Certified CMP classification and automated banner click simulation.
5. Deterministic compliance scoring and revenue impact estimation.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Literal, Optional
import urllib.parse

from behavioral_playwright.automation.mouse import MouseController
from behavioral_playwright.browser.pool import BrowserPoolManager
from behavioral_playwright.models.consent_mode_dtos import (
    ConsentModeAuditReportDTO,
    ConsentModeV2DetailsDTO,
)

logger = logging.getLogger("behavioral_playwright.consent_mode_auditor")


def decode_gcs_parameter(gcs: Optional[str]) -> Dict[str, str]:
    """Decodes Google &gcs= query parameter.

    Spec mapping:
    - G100: ad_storage=DENIED, analytics_storage=DENIED
    - G110: ad_storage=DENIED, analytics_storage=GRANTED
    - G101: ad_storage=GRANTED, analytics_storage=DENIED
    - G111: ad_storage=GRANTED, analytics_storage=GRANTED
    - None / Invalid: NONE (Missing Consent Signals)
    """
    if not gcs or not isinstance(gcs, str):
        return {
            "gcs_code": "NONE (Missing Consent Signals)",
            "ad_storage": "NOT_SET",
            "analytics_storage": "NOT_SET",
        }

    cleaned = gcs.strip()
    match = re.match(r"^G1([01])([01])$", cleaned)
    if not match:
        return {
            "gcs_code": "NONE (Missing Consent Signals)",
            "ad_storage": "NOT_SET",
            "analytics_storage": "NOT_SET",
        }

    ad_status = "GRANTED" if cleaned in ("G101", "G111") else "DENIED"
    an_status = "GRANTED" if cleaned in ("G110", "G111") else "DENIED"

    return {
        "gcs_code": cleaned,
        "ad_storage": ad_status,
        "analytics_storage": an_status,
    }


def decode_gcd_parameter(gcd: Optional[str]) -> Dict[str, Any]:
    """Decodes Google &gcd= (Google Consent Density) parameter for v2 signals.

    Structure format contains signal state letters:
    - Position 1: ad_storage
    - Position 2: analytics_storage
    - Position 3: ad_user_data (v2)
    - Position 4: ad_personalization (v2)
    """
    if not gcd or not isinstance(gcd, str):
        return {
            "has_v2_signals": False,
            "ad_storage": "NOT_SET",
            "analytics_storage": "NOT_SET",
            "ad_user_data": "NOT_SET",
            "ad_personalization": "NOT_SET",
        }

    # Extract all single letters
    letters = re.findall(r"[a-zA-Z]", gcd)
    if len(letters) < 4:
        return {
            "has_v2_signals": False,
            "ad_storage": "NOT_SET",
            "analytics_storage": "NOT_SET",
            "ad_user_data": "NOT_SET",
            "ad_personalization": "NOT_SET",
        }

    def _map_letter(letter: str) -> str:
        letter_lower = letter.lower()
        if letter_lower in ("r", "t", "v", "e"):
            return "GRANTED"
        elif letter_lower in ("p", "q", "u", "m", "n"):
            return "DENIED"
        return "NOT_SET"

    ad_storage = _map_letter(letters[0])
    analytics_storage = _map_letter(letters[1])
    ad_user_data = _map_letter(letters[2])
    ad_personalization = _map_letter(letters[3])

    has_v2 = (ad_user_data != "NOT_SET") and (ad_personalization != "NOT_SET")

    return {
        "has_v2_signals": has_v2,
        "ad_storage": ad_storage,
        "analytics_storage": analytics_storage,
        "ad_user_data": ad_user_data,
        "ad_personalization": ad_personalization,
    }


def extract_google_consent_params_from_url(url: str) -> Optional[Dict[str, Optional[str]]]:
    """Extracts &gcs= and &gcd= from Google Analytics and Google Ads network pings."""
    if not url:
        return None

    parsed = urllib.parse.urlparse(url)
    hostname = (parsed.hostname or "").lower()

    google_collect_hosts = (
        "google-analytics.com",
        "analytics.google.com",
        "googleads.g.doubleclick.net",
        "googlesyndication.com",
        "googletagmanager.com",
        "doubleclick.net",
    )

    if not any(gh in hostname for gh in google_collect_hosts):
        return None

    qs = urllib.parse.parse_qs(parsed.query)
    gcs_list = qs.get("gcs")
    gcd_list = qs.get("gcd")

    return {
        "gcs": gcs_list[0] if gcs_list else None,
        "gcd": gcd_list[0] if gcd_list else None,
    }


def classify_cmp_banner(dom_tokens: List[str]) -> str:
    """Classifies detected cookie consent banner into certified CMP or uncertified."""
    if not dom_tokens:
        return "None (No Cookie Banner Found)"

    token_blob = " ".join(dom_tokens).lower()

    if any(k in token_blob for k in ("onetrust", "ot-sdk", "onetrust-banner")):
        return "OneTrust (Certified CMP)"
    elif any(k in token_blob for k in ("cookiebot", "cybotcookiebot")):
        return "Cookiebot (Certified CMP)"
    elif any(k in token_blob for k in ("cmplz", "complianz")):
        return "Complianz (Certified CMP)"
    elif any(k in token_blob for k in ("usercentrics",)):
        return "Usercentrics (Certified CMP)"
    elif any(k in token_blob for k in ("cookieyes",)):
        return "CookieYes (Certified CMP)"
    else:
        return "Custom Uncertified Banner"


def evaluate_consent_mode_v2(
    target_url: str,
    ics_entries: Dict[str, Any],
    datalayer_consent_pushes: List[str],
    gcs_values: List[str],
    gcd_values: List[str],
    dom_banner_tokens: List[str],
    banner_clicked: bool = False,
    post_click_gcd: Optional[str] = None,
    warnings: Optional[List[str]] = None,
) -> ConsentModeAuditReportDTO:
    """Evaluates Google Consent Mode v2 status deterministically."""
    warn_list = list(warnings or [])

    # Check CMP banner
    cmp_name = classify_cmp_banner(dom_banner_tokens)

    # Primary GCS resolution
    primary_gcs_code = "NONE (Missing Consent Signals)"
    if gcs_values:
        for val in reversed(gcs_values):
            decoded = decode_gcs_parameter(val)
            if decoded["gcs_code"] != "NONE (Missing Consent Signals)":
                primary_gcs_code = decoded["gcs_code"]
                break

    # Primary GCD resolution
    primary_gcd = post_click_gcd or (gcd_values[-1] if gcd_values else None)
    gcd_decoded = decode_gcd_parameter(primary_gcd)

    # Extract signals prioritizing ics_entries, then gcd, then gcs
    def _resolve_signal(name: str, gcd_key: str, gcs_key: Optional[str] = None) -> str:
        # Check ICS entries
        ics_val = str(ics_entries.get(name, "")).lower()
        if ics_val in ("granted", "true", "1"):
            return "GRANTED"
        elif ics_val in ("denied", "false", "0"):
            return "DENIED"

        # Check GCD
        gcd_val = gcd_decoded.get(gcd_key, "NOT_SET")
        if gcd_val in ("GRANTED", "DENIED"):
            return gcd_val

        # Check GCS fallback if applicable
        if gcs_key and primary_gcs_code != "NONE (Missing Consent Signals)":
            gcs_dec = decode_gcs_parameter(primary_gcs_code)
            gcs_val = gcs_dec.get(gcs_key, "NOT_SET")
            if gcs_val in ("GRANTED", "DENIED"):
                return gcs_val

        return "NOT_SET"

    ad_storage = _resolve_signal("ad_storage", "ad_storage", "ad_storage")
    analytics_storage = _resolve_signal("analytics_storage", "analytics_storage", "analytics_storage")
    ad_user_data = _resolve_signal("ad_user_data", "ad_user_data")
    ad_personalization = _resolve_signal("ad_personalization", "ad_personalization")

    # Evaluate compliance status
    has_v2_signals = (ad_user_data != "NOT_SET") and (ad_personalization != "NOT_SET")
    has_v1_signals = (ad_storage != "NOT_SET") or (analytics_storage != "NOT_SET") or (primary_gcs_code != "NONE (Missing Consent Signals)")

    if has_v2_signals:
        status: Literal["PASSED", "PARTIAL_V1", "FAILED"] = "PASSED"
        loss_estimate = "0% (Consent Mode v2 Fully Active & Compliant)"
        defect_diagnosis = (
            f"Consent Mode v2 active. Signals verified (ad_user_data={ad_user_data}, "
            f"ad_personalization={ad_personalization}) via {cmp_name}."
        )
        recommended_fix = "Maintain current Consent Mode v2 configuration and periodically audit CMP updates."
    elif has_v1_signals:
        status = "PARTIAL_V1"
        loss_estimate = "Estimated 25-35% remarketing audience loss due to missing v2 parameters."
        defect_diagnosis = (
            "Website implements Google Consent Mode v1 only. Mandatory v2 signals "
            "('ad_user_data' and 'ad_personalization') are missing."
        )
        recommended_fix = (
            "Update GTM Consent Mode template to v2 and pass ad_user_data & ad_personalization "
            "in default and update consent calls."
        )
    else:
        status = "FAILED"
        loss_estimate = "Estimated 30-40% retargeting audience drop on Google Ads."
        if cmp_name != "None (No Cookie Banner Found)":
            defect_diagnosis = "Site has a visual cookie banner, but it does NOT send Consent Mode v2 signals to GTM and Google Ads tags."
        else:
            defect_diagnosis = "No Google Consent Mode v2 signals (&gcs / &gcd) or CMP banner detected on website."
        recommended_fix = "Deploy GTM Consent Mode v2 template with default denied states and update trigger on consent_update."

    details = ConsentModeV2DetailsDTO(
        status=status,
        gcs_parameter_found=primary_gcs_code,
        gcd_parameter_found=primary_gcd,
        ad_storage=ad_storage,  # type: ignore[arg-type]
        analytics_storage=analytics_storage,  # type: ignore[arg-type]
        ad_user_data=ad_user_data,  # type: ignore[arg-type]
        ad_personalization=ad_personalization,  # type: ignore[arg-type]
        detected_cmp_banner=cmp_name,
        banner_interaction_simulated=banner_clicked,
        defect_diagnosis=defect_diagnosis,
    )

    return ConsentModeAuditReportDTO(
        target_url=target_url,
        consent_mode_v2=details,
        business_loss_estimate=loss_estimate,
        recommended_fix=recommended_fix,
        warnings=warn_list,
    )


class DeepConsentModeAuditorClient:
    """Async Playwright client for Deep Google Consent Mode v2 auditing."""

    def __init__(self, pool: Optional[BrowserPoolManager] = None) -> None:
        self.pool = pool or BrowserPoolManager()
        self._owned_pool = pool is None

    async def audit_website(self, target_url: str, timeout_ms: int = 15000) -> ConsentModeAuditReportDTO:
        """Audits target website for Google Consent Mode v2 signals and CMP banner."""
        warnings: List[str] = []
        gcs_values: List[str] = []
        gcd_values: List[str] = []

        def _on_request(request: Any) -> None:
            try:
                req_url = request.url if hasattr(request, "url") else str(request)
                params = extract_google_consent_params_from_url(req_url)
                if params:
                    if params["gcs"]:
                        gcs_values.append(params["gcs"])
                    if params["gcd"]:
                        gcd_values.append(params["gcd"])
            except Exception as exc:
                warnings.append(f"Network intercept exception: {exc}")

        async with self.pool.get_page(allow_media=False, allow_trackers=True) as page:
            page.on("request", _on_request)

            try:
                await page.goto(target_url, wait_until="networkidle", timeout=timeout_ms)
            except Exception as exc:
                warnings.append(f"Page navigation warning: {exc}")

            # Inspect DOM memory and banners
            inspect_js = """() => {
                const ics = (window.google_tag_data && window.google_tag_data.ics && window.google_tag_data.ics.entries) || {};
                const icsClean = {};
                for (const k of Object.keys(ics)) {
                    const entry = ics[k];
                    if (entry && typeof entry === 'object') {
                        if (entry.update !== undefined && entry.update !== null) {
                            icsClean[k] = entry.update === true ? 'granted' : (entry.update === false ? 'denied' : String(entry.update));
                        } else if (entry.default !== undefined && entry.default !== null) {
                            icsClean[k] = entry.default === true ? 'granted' : (entry.default === false ? 'denied' : String(entry.default));
                        } else if (entry.state !== undefined) {
                            icsClean[k] = String(entry.state);
                        }
                    } else if (entry !== undefined && entry !== null) {
                        icsClean[k] = String(entry);
                    }
                }

                const dlPushes = [];
                if (Array.isArray(window.dataLayer)) {
                    for (const item of window.dataLayer) {
                        if (!item) continue;
                        const isConsentTuple = (item[0] === 'consent' && typeof item[1] === 'string');
                        if (isConsentTuple) {
                            dlPushes.push(item[1]);
                            const payload = item[2];
                            if (payload && typeof payload === 'object') {
                                for (const sig of ['ad_storage', 'analytics_storage', 'ad_user_data', 'ad_personalization']) {
                                    if (payload[sig] !== undefined && !icsClean[sig]) {
                                        icsClean[sig] = String(payload[sig]);
                                    }
                                }
                            }
                        } else if (item.event === 'consent' || item.event === 'cookie_consent_update' || item.event === 'consent_update') {
                            dlPushes.push(String(item.event));
                        }
                    }
                }

                // Banner elements detection
                const tokens = [];
                const candidateSelectors = [
                    '#onetrust-banner-sdk', '.ot-sdk-container', '#CybotCookiebotDialog',
                    '#cmplz-cookiebanner', '.cmplz-cookiebanner', '#usercentrics-root',
                    '[class*="cookie-banner"]', '[id*="cookie-banner"]',
                    '[class*="cookie-consent"]', '[id*="cookie-consent"]',
                    '[aria-label*="cookie"]'
                ];

                for (const sel of candidateSelectors) {
                    try {
                        if (document.querySelector(sel)) {
                            tokens.push(sel);
                        }
                    } catch (_) {}
                }

                // Check accept button
                let acceptBtnSelector = null;
                const btnCandidates = [
                    '#onetrust-accept-btn-handler',
                    '#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll',
                    '.cmplz-accept',
                    'button#accept-cookies',
                    'button[aria-label*="Accept"]',
                    'button[id*="accept"]'
                ];
                for (const bSel of btnCandidates) {
                    try {
                        if (document.querySelector(bSel)) {
                            acceptBtnSelector = bSel;
                            break;
                        }
                    } catch (_) {}
                }

                return {
                    ics_entries: icsClean,
                    datalayer_consent_pushes: dlPushes,
                    dom_banner_tokens: tokens,
                    accept_button_selector: acceptBtnSelector
                };
            }"""

            dom_data: Dict[str, Any] = {}
            try:
                dom_data = await page.evaluate(inspect_js)
            except Exception as exc:
                warnings.append(f"DOM inspection warning: {exc}")

            ics_entries = dict(dom_data.get("ics_entries", {}))
            datalayer_pushes = list(dom_data.get("datalayer_consent_pushes", []))
            dom_banner_tokens = list(dom_data.get("dom_banner_tokens", []))
            accept_btn = dom_data.get("accept_button_selector")

            banner_clicked = False
            post_click_gcd: Optional[str] = None

            # Attempt automated accept click simulation if selector present using MouseController (saccadic + subpixel)
            if accept_btn:
                try:
                    mouse = MouseController(page)
                    await mouse.click(accept_btn, humanize=True)
                    banner_clicked = True
                    try:
                        await page.wait_for_load_state("networkidle", timeout=3000)
                    except Exception as wait_exc:
                        warnings.append(f"Post-click networkidle warning: {wait_exc}")

                    post_dom = await page.evaluate(inspect_js)
                    if isinstance(post_dom, dict):
                        ics_entries.update(post_dom.get("ics_entries", {}))
                        for push_ev in post_dom.get("datalayer_consent_pushes", []):
                            if push_ev not in datalayer_pushes:
                                datalayer_pushes.append(push_ev)

                    if gcd_values:
                        post_click_gcd = gcd_values[-1]
                except Exception as exc:
                    warnings.append(f"Banner accept click failed: {exc}")

            return evaluate_consent_mode_v2(
                target_url=target_url,
                ics_entries=ics_entries,
                datalayer_consent_pushes=datalayer_pushes,
                gcs_values=gcs_values,
                gcd_values=gcd_values,
                dom_banner_tokens=dom_banner_tokens,
                banner_clicked=banner_clicked,
                post_click_gcd=post_click_gcd,
                warnings=warnings,
            )

    async def close(self) -> None:
        """Shuts down the underlying browser pool if owned."""
        if self._owned_pool and self.pool:
            if hasattr(self.pool, "shutdown") and callable(self.pool.shutdown):
                await self.pool.shutdown()
            elif hasattr(self.pool, "close") and callable(self.pool.close):
                await self.pool.close()
