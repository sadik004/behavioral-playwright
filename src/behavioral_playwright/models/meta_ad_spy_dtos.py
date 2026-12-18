"""Pydantic DTOs for Meta Ads & Landing Page Spy (Feature #1)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Literal, Optional
from pydantic import BaseModel, Field

DestinationType = Literal["WEBSITE", "WHATSAPP", "MESSENGER", "SOCIAL", "NONE"]


class MetaAdSpyItemDTO(BaseModel):
    """Validated data transfer object for a single scraped Meta Ad Library card."""

    company_name: str = Field(..., min_length=1, description="Advertiser page name")
    ad_id: str = Field(..., min_length=1, description="Meta Ad Library archive ID")
    is_active: bool = Field(default=True, description="Whether the ad is currently active")
    days_running: int = Field(default=0, ge=0, description="Number of days since ad started running")
    offer_hook: str = Field(default="", description="Extracted ad creative text and headline")
    clean_landing_page: Optional[str] = Field(
        default=None,
        description="Unpacked and cleaned external destination URL (stripped of l.facebook.com and fbclid)",
    )
    raw_outbound_url: Optional[str] = Field(
        default=None,
        description="Original outbound href captured from the ad card CTA button",
    )
    destination_type: DestinationType = Field(
        default="NONE",
        description="Classified destination target type",
    )
    started_running_on: Optional[str] = Field(
        default=None,
        description="Raw start date string or ISO date from Meta Ad Library",
    )
    scraped_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class MetaAdSpyReportDTO(BaseModel):
    """Aggregate report returned by MetaAdLibrarySpyClient."""

    query: str
    country: str
    library_search_url: str
    total_cards_scanned: int = Field(default=0, ge=0)
    ads: List[MetaAdSpyItemDTO] = Field(default_factory=list)
    external_landing_pages: List[str] = Field(
        default_factory=list,
        description="Deduplicated list of external WEBSITE landing pages ready for Feature #2 audit",
    )
    warnings: List[str] = Field(default_factory=list)
    executed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

