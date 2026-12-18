"""Data models for behavioral-playwright."""

from behavioral_playwright.models.elements import BoundingBox, DOMElement
from behavioral_playwright.models.results import (
    CSRDriftReport,
    ExtractionRecord,
    ResolutionResult,
    ResolutionStrategy,
)
from behavioral_playwright.models.linkedin_dtos import (
    LinkedInAuthStatusDTO,
    LinkedInProfileDTO,
    LinkedInUpdateResultDTO,
)
from behavioral_playwright.models.reddit_dtos import (
    RedditAuthStatusDTO,
    RedditLeadAuditDTO,
    RedditLeadDTO,
)
from behavioral_playwright.models.meta_ad_spy_dtos import (
    DestinationType,
    MetaAdSpyItemDTO,
    MetaAdSpyReportDTO,
)
from behavioral_playwright.models.capi_gtm_dtos import (
    CapiGtmAuditMetricsDTO,
    CapiGtmAuditReportDTO,
)
from behavioral_playwright.models.consent_mode_dtos import (
    ConsentModeAuditReportDTO,
    ConsentModeV2DetailsDTO,
)
from behavioral_playwright.models.checkout_funnel_dtos import (
    CapturedBeaconEventDTO,
    CheckoutFunnelAuditReportDTO,
    FunnelStageResultDTO,
    FunnelStagesReportDTO,
)

__all__ = [
    "BoundingBox",
    "DOMElement",
    "ExtractionRecord",
    "ResolutionResult",
    "ResolutionStrategy",
    "CSRDriftReport",
    "LinkedInProfileDTO",
    "LinkedInAuthStatusDTO",
    "LinkedInUpdateResultDTO",
    "RedditLeadDTO",
    "RedditLeadAuditDTO",
    "RedditAuthStatusDTO",
    "DestinationType",
    "MetaAdSpyItemDTO",
    "MetaAdSpyReportDTO",
    "CapiGtmAuditMetricsDTO",
    "CapiGtmAuditReportDTO",
    "ConsentModeV2DetailsDTO",
    "ConsentModeAuditReportDTO",
    "CapturedBeaconEventDTO",
    "FunnelStageResultDTO",
    "FunnelStagesReportDTO",
    "CheckoutFunnelAuditReportDTO",
]

