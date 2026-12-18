"""Deterministic, thread/async-safe CircuitBreaker for fault tolerance and failure isolation."""

from __future__ import annotations

import asyncio
from enum import Enum
import time
from typing import Any, Callable, Coroutine, Optional, TypeVar

from behavioral_playwright.config.settings import CircuitBreakerConfig
from behavioral_playwright.exceptions import CircuitBreakerError
from behavioral_playwright.logging import get_logger

logger = get_logger("resilience.circuit_breaker")

T = TypeVar("T")


class CircuitState(str, Enum):
    """Possible states for CircuitBreaker state machine."""
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitBreaker:
    """
    Finite State Machine CircuitBreaker isolating systemic failures.
    Thread/async safe with asyncio.Lock and injectable clock function for deterministic testing.
    """

    def __init__(
        self,
        config: Optional[CircuitBreakerConfig] = None,
        clock_fn: Optional[Callable[[], float]] = None
    ) -> None:
        self.config = config or CircuitBreakerConfig()
        self._clock_fn = clock_fn or time.time
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._last_state_change = self._clock_fn()
        self._half_open_successes = 0
        self._active_cooldown_sec = float(self.config.recovery_timeout)
        self._last_failure_reason: Optional[str] = None
        self._last_status_code: Optional[int] = None
        self._lock = asyncio.Lock()

    @property
    def state(self) -> CircuitState:
        """Returns the current state, evaluating automatic cooldown transitions."""
        current_time = self._clock_fn()
        if self._state == CircuitState.OPEN:
            elapsed = current_time - self._last_state_change
            if elapsed >= self._active_cooldown_sec:
                self._transition_to(CircuitState.HALF_OPEN)
        return self._state

    @property
    def is_open(self) -> bool:
        return self.state == CircuitState.OPEN

    @property
    def remaining_cooldown_sec(self) -> float:
        if self.state != CircuitState.OPEN:
            return 0.0
        elapsed = self._clock_fn() - self._last_state_change
        return max(0.0, self._active_cooldown_sec - elapsed)

    @property
    def failure_count(self) -> int:
        return self._failure_count

    def _transition_to(self, new_state: CircuitState) -> None:
        logger.info(f"[CircuitBreaker] Transition: {self._state.value} -> {new_state.value}")
        self._state = new_state
        self._last_state_change = self._clock_fn()
        if new_state == CircuitState.CLOSED:
            self._failure_count = 0
            self._half_open_successes = 0
            self._active_cooldown_sec = float(self.config.recovery_timeout)
            self._last_failure_reason = None
            self._last_status_code = None
        elif new_state == CircuitState.HALF_OPEN:
            self._half_open_successes = 0

    def record_success(self) -> None:
        """Records a successful operation call."""
        if self.state == CircuitState.HALF_OPEN:
            self._half_open_successes += 1
            if self._half_open_successes >= self.config.half_open_max_attempts:
                self._transition_to(CircuitState.CLOSED)
        elif self.state == CircuitState.CLOSED:
            self._failure_count = 0

    def record_failure(
        self,
        status_code: Optional[int] = None,
        error_type: Optional[str] = None,
        *,
        force_open: bool = False,
        cooldown_sec: Optional[float] = None,
    ) -> None:
        """Records an operation failure with optional HTTP status/error cooldown handling."""
        self._failure_count += 1
        if status_code is not None:
            self._last_status_code = status_code
        if error_type is not None:
            self._last_failure_reason = error_type

        is_challenge_or_rate_limit = status_code in (403, 429) or error_type in (
            "ip_ban_429_403",
            "challenge_loop",
            "rate_limit_429",
            "waf_403",
        )
        if cooldown_sec is not None:
            self._active_cooldown_sec = float(cooldown_sec)
        elif is_challenge_or_rate_limit:
            self._active_cooldown_sec = float(self.config.recovery_timeout)

        current_state = self.state
        if force_open or current_state == CircuitState.HALF_OPEN:
            self._transition_to(CircuitState.OPEN)
        elif current_state == CircuitState.CLOSED:
            if self._failure_count >= self.config.failure_threshold:
                self._transition_to(CircuitState.OPEN)

    def trigger_cooldown(
        self,
        reason: str,
        cooldown_sec: Optional[float] = None,
        status_code: Optional[int] = None,
    ) -> CircuitState:
        """Transitions circuit breaker to OPEN with an explicit cooldown window."""
        self._last_failure_reason = reason
        if status_code is not None:
            self._last_status_code = status_code
        self._active_cooldown_sec = float(
            cooldown_sec if cooldown_sec is not None else self.config.recovery_timeout
        )
        self._transition_to(CircuitState.OPEN)
        return self._state

    def reset(self) -> None:
        """Manually resets circuit breaker back to CLOSED state."""
        self._transition_to(CircuitState.CLOSED)

    async def execute(
        self,
        coro_fn: Callable[[], Coroutine[Any, Any, T]],
        operation_name: str = "operation"
    ) -> T:
        """Executes an operation protected by the circuit breaker with lock synchronization."""
        # 1. State check under lock to prevent race conditions during state transitions
        async with self._lock:
            current_st = self.state
            if current_st == CircuitState.OPEN:
                raise CircuitBreakerError(
                    f"CircuitBreaker is OPEN for {operation_name}. Operation rejected."
                )

        try:
            result = await coro_fn()
            async with self._lock:
                self.record_success()
            return result
        except asyncio.CancelledError:
            # Cancellation should not count as a service failure
            raise
        except Exception as e:
            async with self._lock:
                self.record_failure()
            raise e
