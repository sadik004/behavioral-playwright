"""
Pydantic DTOs for Feature #5: Executive Pitch & One-Click Fix Generator.
Adheres strictly to Decimal(18, 4) financial precision and Clean Architecture.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, List, Optional
from pydantic import BaseModel, Field


class FinancialBleedDTO(BaseModel):
    """Accurate, mathematically grounded financial ad waste calculations."""
    currency: str = Field(default="BDT", description="Currency symbol or code (BDT, USD, etc.)")
    monthly_budget: Decimal = Field(..., description="Monthly advertising budget with 4-decimal precision")
    waste_percentage: Decimal = Field(..., description="Computed ad waste percentage")
    estimated_monthly_waste: Decimal = Field(..., description="Estimated monthly financial bleed")
    bleed_breakdown: List[str] = Field(default_factory=list, description="Line-item audit justifications for bleed")


class OutreachPitchesDTO(BaseModel):
    """High-converting multi-channel client closing copy."""
    email_subject: str = Field(..., description="Subject line engineered for open rates")
    email_body: str = Field(..., description="Full executive pitch email body")
    whatsapp_bangla: str = Field(..., description="Direct closing message in conversational professional Bangla")
    linkedin_english: str = Field(..., description="Executive LinkedIn DM for Founders / CMOs")


class OneClickFixBundleDTO(BaseModel):
    """Turnkey code bundle that immediately solves GTM, Consent Mode v2, and Meta CAPI defects."""
    consent_mode_v2_snippet: str = Field(..., description="HTML/JS head tag snippet with default denied states")
    meta_event_id_dedup_script: str = Field(..., description="JavaScript eventID generator for browser pixel")
    gtm_container_json: str = Field(..., description="GTM Recipe container export JSON")


class ExecutiveAuditReportDTO(BaseModel):
    """Master executive audit deliverable aggregating Features #2, #3, and #4."""
    target_website: str = Field(..., description="Audited website URL")
    overall_audit_grade: str = Field(..., description="A, B, C, D, or F audit grade")
    financial_bleed: FinancialBleedDTO = Field(..., description="Computed financial bleed")
    client_closing_pitches: OutreachPitchesDTO = Field(..., description="Generated multi-channel closing pitches")
    one_click_fix_bundle: OneClickFixBundleDTO = Field(..., description="Ready-to-deploy technical fixes")
    raw_capi_report: Optional[Any] = Field(default=None, description="Raw Feature #2 report")
    raw_consent_report: Optional[Any] = Field(default=None, description="Raw Feature #3 report")
    raw_funnel_report: Optional[Any] = Field(default=None, description="Raw Feature #4 report")

