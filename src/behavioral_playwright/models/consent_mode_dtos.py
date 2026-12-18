"""Pydantic DTO models for Feature #3: Google Consent Mode v2 & Privacy Leak Validator.

Enforces:
- Exact typing and validation for Consent Mode v2 signals (ad_storage, analytics_storage, ad_user_data, ad_personalization).
- Deterministic audit report schema matching production client reporting requirements.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class ConsentModeV2DetailsDTO(BaseModel):
    """Detailed parameters and diagnostics for Google Consent Mode v2."""
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    status: Literal["PASSED", "PARTIAL_V1", "FAILED"] = Field(
        ...,
        description="Overall compliance status of Google Consent Mode v2.",
    )
    gcs_parameter_found: str = Field(
        default="NONE (Missing Consent Signals)",
        description="Value or absence indicator of &gcs= parameter in Google hits.",
    )
    gcd_parameter_found: Optional[str] = Field(
        default=None,
        description="Raw &gcd= (Google Consent Density) parameter value if detected.",
    )
    ad_storage: Literal["GRANTED", "DENIED", "NOT_SET"] = Field(
        default="NOT_SET",
        description="Consent state for advertising cookies.",
    )
    analytics_storage: Literal["GRANTED", "DENIED", "NOT_SET"] = Field(
        default="NOT_SET",
        description="Consent state for analytics cookies.",
    )
    ad_user_data: Literal["GRANTED", "DENIED", "NOT_SET"] = Field(
        default="NOT_SET",
        description="v2 Mandatory signal: Permission to send user data to Google.",
    )
    ad_personalization: Literal["GRANTED", "DENIED", "NOT_SET"] = Field(
        default="NOT_SET",
        description="v2 Mandatory signal: Permission for personalized remarketing.",
    )
    detected_cmp_banner: str = Field(
        default="None (No Cookie Banner Found)",
        description="Identified CMP platform or banner classification.",
    )
    banner_interaction_simulated: bool = Field(
        default=False,
        description="Whether an automated accept click simulation was performed.",
    )
    defect_diagnosis: str = Field(
        ...,
        description="Human-readable diagnosis of tracking / consent deficiencies.",
    )


class ConsentModeAuditReportDTO(BaseModel):
    """Production DTO report for Google Consent Mode v2 and Privacy Leak audit."""
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    target_url: str = Field(
        ...,
        min_length=4,
        description="Audited target website URL.",
    )
    consent_mode_v2: ConsentModeV2DetailsDTO = Field(
        ...,
        description="Consent Mode v2 evaluation details.",
    )
    business_loss_estimate: str = Field(
        ...,
        description="Estimated business audience loss or remarketing impairment.",
    )
    recommended_fix: str = Field(
        ...,
        description="Actionable step-by-step technical remediation directive.",
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="Runtime diagnostics, timeouts, or navigation warnings.",
    )
    audited_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp of the audit execution.",
    )

