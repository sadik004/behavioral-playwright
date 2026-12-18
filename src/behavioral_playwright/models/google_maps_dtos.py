"""Pydantic DTO models for Google Maps Places scraping and website contact/tech-stack enrichment."""

from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field


class GoogleMapsSearchInput(BaseModel):
    """Validated input configuration for GoogleMapsActor."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    query: str = Field(..., min_length=1, description="Search query (e.g. 'dentist in austin tx')")
    max_results: int = Field(default=20, ge=1, le=500, description="Maximum unique places to collect")
    enrich_websites: bool = Field(default=True, description="Whether to run contact & tech-stack enrichment")
    max_enrichment_concurrency: int = Field(default=5, ge=1, le=20, description="Bounded concurrency for HTTP enrichment")
    headless: bool = Field(default=True, description="Run browser headlessly")
    language: str = Field(default="en", description="Google Maps hl language parameter")


class TechSignalDTO(BaseModel):
    """Detected technology/CRM signal on a business website."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    name: str = Field(..., description="Platform name (e.g. GoHighLevel, WordPress, Shopify, HubSpot)")
    confidence: float = Field(default=1.0, ge=0.0, le=1.0, description="Confidence score 0..1")
    evidence: List[str] = Field(default_factory=list, description="Matched DOM/script/header signatures")


class WebsiteEnrichmentDTO(BaseModel):
    """Extracted contact details and tech stack for a place's website."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    domain: str = Field(..., description="Normalized registrable or host domain")
    source_url: str = Field(..., description="Original website URL")
    emails: List[str] = Field(default_factory=list, description="Deduplicated business emails")
    phones: List[str] = Field(default_factory=list, description="Extracted phone numbers")
    socials: List[str] = Field(default_factory=list, description="Extracted social profile URLs")
    tech_stack: List[TechSignalDTO] = Field(default_factory=list, description="Detected CRM/CMS platforms")
    has_ghl: bool = Field(default=False, description="True if GoHighLevel / LeadConnector signals detected")
    fetch_stage: str = Field(default="skipped", description="stage_0_aggregator | stage_1_http | stage_2_subpage | stage_3_bp | error")
    error: Optional[str] = Field(default=None, description="Non-fatal fetch error if enrichment failed")


class EnrichedPlaceDTO(BaseModel):
    """Canonical Google Maps place record with optional website enrichment."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    canonical_id: str = Field(..., description="Deterministic dedup key: place_id -> cid -> geo_hash")
    place_id: Optional[str] = Field(default=None, description="Google Place ID (ChIJ...)")
    ftid: Optional[str] = Field(default=None, description="Hex feature ID (0x...:0x...)")
    cid: Optional[str] = Field(default=None, description="Decimal Customer ID")
    name: str = Field(..., description="Business name")
    categories: List[str] = Field(default_factory=list, description="Business categories")
    rating: Optional[float] = Field(default=None, description="Average star rating")
    review_count: Optional[int] = Field(default=None, description="Total review count")
    website: Optional[str] = Field(default=None, description="Business website URL")
    phone: Optional[str] = Field(default=None, description="Business phone number")
    full_address: Optional[str] = Field(default=None, description="Full street address")
    lat: Optional[float] = Field(default=None, description="Latitude")
    lng: Optional[float] = Field(default=None, description="Longitude")
    opening_hours: List[str] = Field(default_factory=list, description="Opening hours summary lines")
    maps_url: Optional[str] = Field(default=None, description="Google Maps place URL")
    source_layer: str = Field(default="xhr", description="xhr | dom_fallback")
    enrichment: Optional[WebsiteEnrichmentDTO] = Field(default=None, description="Website contact & tech-stack result")


class GoogleMapsRunResultDTO(BaseModel):
    """Top-level output DTO for a GoogleMapsActor run."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    query: str
    total_places: int
    enriched_domains: int
    ghl_detected_count: int
    places: List[EnrichedPlaceDTO] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
