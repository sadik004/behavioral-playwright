"""Typed exceptions for the orchestration and agentic workflow subsystem."""

from __future__ import annotations

from typing import Any, Optional
from behavioral_playwright.exceptions import (
    ApprovalRequiredError,
    BehavioralPlaywrightError,
    ExecutionError,
    OrchestrationError,
    PlanError,
    PolicyViolationError,
    RunawayLoopError,
    VerificationFailedError,
    WorkflowError,
    WorkflowTimeoutError,
)


class PreconditionFailedError(OrchestrationError):
    """Raised when a step precondition check fails prior to action execution."""
    pass


class PostconditionFailedError(OrchestrationError):
    """Raised when a step postcondition check fails after action execution."""
    pass


class StateTransitionError(OrchestrationError):
    """Raised when an invalid or corrupt workflow state transition is attempted."""
    pass
