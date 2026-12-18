from __future__ import annotations

import asyncio
import re
from typing import Optional
import urllib.request
from behavioral_playwright.models.seo_dtos import CSRDriftReport


class CSRRenderingDriftAuditor:
    def compare_snapshots(self, url: str, ssr_html: str, csr_html: str) -> CSRDriftReport:
        ssr_text = re.sub(r"<[^>]+>", " ", ssr_html or "")
        csr_text = re.sub(r"<[^>]+>", " ", csr_html or "")
        ssr_tokens = set(re.findall(r"[A-Za-z0-9]{2,}", ssr_text))
        csr_tokens = set(re.findall(r"[A-Za-z0-9]{2,}", csr_text))
        union = len(ssr_tokens.union(csr_tokens))
        overlap = len(ssr_tokens.intersection(csr_tokens)) / union if union > 0 else 1.0
        drift = round(1.0 - overlap, 4)
        missing = sorted(csr_tokens - ssr_tokens)[:20]
        if drift >= 0.7:
            risk = "CRITICAL"
        elif drift >= 0.4:
            risk = "HIGH"
        elif drift >= 0.15:
            risk = "MEDIUM"
        else:
            risk = "LOW"
        return CSRDriftReport(
            url=url,
            raw_html_bytes=len((ssr_html or "").encode("utf-8")),
            rendered_html_bytes=len((csr_html or "").encode("utf-8")),
            raw_text_length=len(ssr_text.strip()),
            rendered_text_length=len(csr_text.strip()),
            drift_ratio=drift,
            missing_in_raw=missing,
            hydration_drift_detected=bool(missing) or drift > 0.1,
            seo_indexation_risk=risk,
        )

    def audit_html_drift(
        self,
        raw_html: str,
        rendered_html: str,
        url: Optional[str] = None,
    ) -> CSRDriftReport:
        return self.compare_snapshots(url or "inline://html", raw_html, rendered_html)

    async def audit_url_drift(self, url: str, page: object = None) -> CSRDriftReport:
        html = ""
        if url.startswith(("http://", "https://")):
            def _fetch() -> str:
                with urllib.request.urlopen(url, timeout=10.0) as r:
                    return r.read().decode("utf-8", errors="replace")
            try:
                html = await asyncio.to_thread(_fetch)
            except Exception:
                html = ""
        csr_html = html
        if page is not None and callable(getattr(page, "content", None)):
            try:
                csr_html = await page.content()  # type: ignore[misc]
            except Exception:
                csr_html = html
        return self.compare_snapshots(url, html, csr_html)
        return self.compare_snapshots(url, html, html)


RenderingDriftAuditor = CSRRenderingDriftAuditor
