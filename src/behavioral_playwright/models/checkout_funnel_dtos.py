"""Pydantic DTO models for Feature #4: Checkout Funnel & Live Event-ID Verifier.

Enforces:
- Strict Decimal(18, 4) financial precision for payload value verification (no float).
- Deterministic funnel scorecard matching the 3 canonical stages (view_content, add_to_cart, checkout_page).
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class CapturedBeaconEventDTO(BaseModel):
    """Network beacon event captured from tracking endpoints (Meta Pixel or GA4)."""
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    platform: Literal["Meta Pixel", "GA4"] = Field(
        ...,
        description="Originating advertising/analytics platform.",
    )
    event_name: str = Field(
        ...,
        description="Name of the fired tracking event (e.g. ViewContent, AddToCart, InitiateCheckout).",
    )
    event_id: Optional[str] = Field(
        default=None,
        description="Unique deduplication event ID (eid, cd[event_id], ep.event_id).",
    )
    value: Optional[Decimal] = Field(
        default=None,
        description="Financial transaction value quantized to 4 decimal places (Decimal(18, 4)).",
    )
    raw_value_str: Optional[str] = Field(
        default=None,
        description="Raw string representation of monetary value from beacon payload.",
    )
    currency: Optional[str] = Field(
        default=None,
        description="Currency code associated with the payload (e.g. BDT, USD).",
    )
    raw_url: str = Field(
        ...,
        description="Full URL of the captured beacon request.",
    )


class FunnelStageResultDTO(BaseModel):
    """Audit result for an individual stage in the checkout funnel."""
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    status: Literal["PASSED", "WARNING", "CRITICAL_FAILED", "SKIPPED"] = Field(
        ...,
        description="Audit status of the specific funnel stage.",
    )
    fired: bool = Field(
        default=False,
        description="Whether the expected tracking event was intercepted.",
    )
    event_id_present: Optional[bool] = Field(
        default=None,
        description="Whether a valid non-empty eventID was present in the event payload.",
    )
    event_id: Optional[str] = Field(
        default=None,
        description="The extracted eventID string if present.",
    )
    payload_value: Optional[str] = Field(
        default=None,
        description="Formatted monetary value string extracted from event payload.",
    )
    currency: Optional[str] = Field(
        default=None,
        description="Extracted currency code if present.",
    )
    error_log: Optional[str] = Field(
        default=None,
        description="Captured JavaScript runtime crash, console error, or exception log.",
    )
    defect: Optional[str] = Field(
        default=None,
        description="Detailed defect explanation for client presentation.",
    )


class FunnelStagesReportDTO(BaseModel):
    """Aggregate evaluation report for the 3 core e-commerce funnel stages."""
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    view_content: FunnelStageResultDTO = Field(
        ...,
        description="Status of ViewContent / PageView tracking stage.",
    )
    add_to_cart: FunnelStageResultDTO = Field(
        ...,
        description="Status of AddToCart button tracking and eventID stage.",
    )
    checkout_page: FunnelStageResultDTO = Field(
        ...,
        description="Status of checkout page navigation, InitiateCheckout event, and JS health.",
    )


class CheckoutFunnelAuditReportDTO(BaseModel):
    """Complete production audit report for Feature #4 Checkout Funnel verification."""
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    target_url: str = Field(
        ...,
        min_length=4,
        description="Audited target website or product URL.",
    )
    funnel_test_report: FunnelStagesReportDTO = Field(
        ...,
        description="Breakdown of all 3 e-commerce funnel stages.",
    )
    verdict: str = Field(
        ...,
        description="Overall strategic executive diagnosis of tracking health or failure.",
    )
    console_errors: List[str] = Field(
        default_factory=list,
        description="List of captured JavaScript runtime errors or unhandled exceptions.",
    )
    captured_beacons: List[CapturedBeaconEventDTO] = Field(
        default_factory=list,
        description="Full audit trail of all intercepted tracking beacons.",
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="Diagnostics, navigation timeouts, or network warnings.",
    )
    audited_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp of the audit run.",
    )

