"""Integrations module for external platforms and services."""

from behavioral_playwright.integrations.extensions import IntegrationExtensions
from behavioral_playwright.integrations.linkedin import LinkedInAutomationClient
from behavioral_playwright.integrations.reddit import RedditAutomationClient
from behavioral_playwright.integrations.meta_ad_spy import MetaAdLibrarySpyClient
from behavioral_playwright.integrations.capi_gtm_auditor import DeepCapiGtmAuditorClient
from behavioral_playwright.integrations.consent_mode_auditor import DeepConsentModeAuditorClient
from behavioral_playwright.integrations.checkout_funnel_verifier import DeepCheckoutFunnelVerifierClient

__all__ = [
    "IntegrationExtensions",
    "LinkedInAutomationClient",
    "RedditAutomationClient",
    "MetaAdLibrarySpyClient",
    "DeepCapiGtmAuditorClient",
    "DeepConsentModeAuditorClient",
    "DeepCheckoutFunnelVerifierClient",
]


