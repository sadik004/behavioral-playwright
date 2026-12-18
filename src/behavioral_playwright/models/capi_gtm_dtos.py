"""Pydantic DTOs for Feature #2: Deep CAPI & GTM Defect Auditor."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional
from pydantic import BaseModel, Field


class CapiGtmAuditMetricsDTO(BaseModel):
    """Structured tracking metrics matching the Feature #2 audit card contract."""

    has_meta_pixel: bool = Field(default=False, description="Whether Meta Pixel (fbq) is installed")
    pixel_id: Optional[str] = Field(default=None, description="Primary detected Meta Pixel ID")
    all_pixel_ids: List[str] = Field(default_factory=list, description="All detected Meta Pixel IDs")
    has_gtm: bool = Field(default=False, description="Whether Google Tag Manager (GTM-XXXXXX) is installed")
    gtm_id: Optional[str] = Field(default=None, description="Primary detected GTM Container ID")
    all_gtm_ids: List[str] = Field(default_factory=list, description="All detected GTM Container IDs")
    server_side_capi_active: bool = Field(
        default=False,
        description="True if first-party sGTM / CAPI proxy or server CAPI signal is active",
    )
    event_deduplication_ready: bool = Field(
        default=False,
        description="True if browser Pixel events include a non-empty eventID (eid) parameter",
    )
    tracking_health_score: str = Field(
        default="0/100 (CRITICAL)",
        description="Formatted health score string, e.g. '55/100 (POOR)'",
    )
    numeric_health_score: int = Field(default=0, ge=0, le=100)
    events_fired: List[str] = Field(default_factory=list)
    events_missing_event_id: List[str] = Field(default_factory=list)


class CapiGtmAuditReportDTO(BaseModel):
    """Top-level report returned by DeepCapiGtmAuditorClient."""

    target_website: str
    audit_results: CapiGtmAuditMetricsDTO
    critical_leaks_found: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    audited_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

