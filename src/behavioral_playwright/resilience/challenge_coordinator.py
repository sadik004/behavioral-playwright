"""Unified Challenge & Loop Resilience Coordinator.

Connects:
- `ResolvedCAPTCHAInfiniteLoopDetector` (Poisson + Markov cycle + Bayesian trust decay)
- `CircuitBreaker` (CLOSED -> OPEN -> HALF_OPEN -> CLOSED cooldown FSM)
- `ProxyPool`, `BanditProxyRotator`, and `DigitalSoulPersonaMatrix` / `IdentityAnchor`
- `BrowserClearanceBridge` + pluggable `ChallengeHandoffHook` (human/external handoff only;
  strictly ZERO automated CAPTCHA solving).
"""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from behavioral_playwright.crawling.clearance_bridge import (
    BrowserClearanceBridge,
    ClearanceLease,
    HandoffTicket,
)
from behavioral_playwright.kinematics.captcha import ResolvedCAPTCHAInfiniteLoopDetector
from behavioral_playwright.resilience.circuit_breaker import CircuitBreaker, CircuitState


@dataclass
class ChallengeActionOutcome:
    action: str
    url: str
    status_code: int
    circuit_state: str
    loop_detected: bool = False
    quarantined_proxy: Optional[str] = None
    rotated_proxy: Optional[str] = None
    handoff_ticket: Optional[HandoffTicket] = None
    lease: Optional[ClearanceLease] = None
    auto_solve_attempted: bool = False
    context_swapped: bool = False
    cookies_transferred: int = 0
    storage_keys_transferred: int = 0
    loop_evaluation: Dict[str, Any] = field(default_factory=dict)
    reason: Optional[str] = None


class ChallengeResilienceCoordinator:
    """Coordinates loop detection, circuit-breaker cooldown, proxy quarantine/rotation, and handoff."""

    def __init__(
        self,
        loop_detector: Optional[ResolvedCAPTCHAInfiniteLoopDetector] = None,
        circuit_breaker: Optional[CircuitBreaker] = None,
        proxy_pool: Optional[Any] = None,
        bandit_rotator: Optional[Any] = None,
        persona_matrix: Optional[Any] = None,
        clearance_bridge: Optional[BrowserClearanceBridge] = None,
        session_handoff: Optional[Any] = None,
        default_quarantine_seconds: float = 120.0,
    ) -> None:
        self.loop_detector = loop_detector or ResolvedCAPTCHAInfiniteLoopDetector()
        self.circuit_breaker = circuit_breaker or CircuitBreaker()
        self._explicit_cb = circuit_breaker is not None
        self._explicit_ld = loop_detector is not None
        self._first_cb_host: Optional[str] = None
        self._first_ld_host: Optional[str] = None
        self._cb_config = copy.deepcopy(getattr(self.circuit_breaker, "config", None))
        self._cb_clock_fn = getattr(self.circuit_breaker, "_clock_fn", None)
        self._host_circuit_breakers: Dict[str, CircuitBreaker] = {}
        self._host_loop_detectors: Dict[str, ResolvedCAPTCHAInfiniteLoopDetector] = {}
        self.proxy_pool = proxy_pool
        self.bandit_rotator = bandit_rotator
        self.persona_matrix = persona_matrix
        self.clearance_bridge = clearance_bridge or BrowserClearanceBridge()
        self.session_handoff = session_handoff
        self.default_quarantine_seconds = default_quarantine_seconds

    @staticmethod
    def _extract_host(url_or_host: str) -> str:
        if not url_or_host:
            return "localhost"
        raw = str(url_or_host).strip()
        if "://" not in raw:
            raw = f"http://{raw}"
        parsed = urlparse(raw)
        return (parsed.hostname or "localhost").lower()

    def get_host_circuit_breaker(self, url_or_host: str) -> CircuitBreaker:
        host = self._extract_host(url_or_host)
        if host in self._host_circuit_breakers:
            return self._host_circuit_breakers[host]
        if self._explicit_cb and self._first_cb_host is None:
            self._first_cb_host = host
            self._host_circuit_breakers[host] = self.circuit_breaker
            return self.circuit_breaker
        cb_kwargs: Dict[str, Any] = {"config": copy.deepcopy(self._cb_config)}
        if self._cb_clock_fn is not None:
            cb_kwargs["clock_fn"] = self._cb_clock_fn
        cb = CircuitBreaker(**cb_kwargs)
        self._host_circuit_breakers[host] = cb
        return cb

    def get_host_loop_detector(self, url_or_host: str) -> ResolvedCAPTCHAInfiniteLoopDetector:
        host = self._extract_host(url_or_host)
        if host in self._host_loop_detectors:
            return self._host_loop_detectors[host]
        if self._explicit_ld and self._first_ld_host is None:
            self._first_ld_host = host
            self._host_loop_detectors[host] = self.loop_detector
            return self.loop_detector
        ld = ResolvedCAPTCHAInfiniteLoopDetector()
        self._host_loop_detectors[host] = ld
        return ld

    @staticmethod
    def _match_proxy_node(proxy_pool: Any, proxy_url: str) -> Optional[Any]:
        nodes = getattr(proxy_pool, "_nodes", None) or []
        for node in nodes:
            if getattr(node, "url", None) == proxy_url:
                return node
            host = getattr(node, "host", None)
            port = getattr(node, "port", None)
            if host and port and f"{host}:{port}" in proxy_url:
                return node
        return None

    def _quarantine_and_rotate_proxies(
        self,
        current_proxy: Optional[str],
        latency_ms: float,
        now: Optional[float],
    ) -> tuple[Optional[str], Optional[str]]:
        ts = time.time() if now is None else now
        quarantined = current_proxy
        rotated: Optional[str] = None

        if quarantined is None and self.persona_matrix is not None:
            anchor = getattr(self.persona_matrix, "anchor", None)
            if anchor is not None and hasattr(anchor, "get_current_proxy"):
                quarantined = anchor.get_current_proxy(now=ts)

        if self.bandit_rotator is not None:
            if quarantined:
                self.bandit_rotator.record_feedback(
                    quarantined,
                    success=False,
                    latency_ms=latency_ms,
                    is_challenge=True,
                    now=ts,
                )
            arms = getattr(self.bandit_rotator, "_arms", {})
            available_arms = [a for a in arms.values() if a.is_available(ts)]
            if available_arms:
                selected_arm = self.bandit_rotator.select_proxy(policy="thompson", now=ts)
                if selected_arm is not None and selected_arm.proxy_url != quarantined:
                    rotated = selected_arm.proxy_url

        if self.proxy_pool is not None:
            if quarantined:
                node = self._match_proxy_node(self.proxy_pool, quarantined)
                if node is not None:
                    self.proxy_pool.report_failure(
                        node,
                        quarantine_seconds=self.default_quarantine_seconds,
                    )
            next_node = self.proxy_pool.get_proxy()
            if next_node is not None:
                next_url = getattr(next_node, "url", None) or f"{next_node.host}:{next_node.port}"
                if rotated is None and next_url != quarantined:
                    rotated = next_url

        if self.persona_matrix is not None:
            anchor = getattr(self.persona_matrix, "anchor", None)
            if anchor is not None and hasattr(anchor, "quarantine_and_rotate"):
                persona_next = anchor.quarantine_and_rotate(
                    proxy_url=quarantined,
                    quarantine_seconds=self.default_quarantine_seconds,
                    now=ts,
                )
                if rotated is None:
                    rotated = persona_next

        return quarantined, rotated

    async def handle_navigation_event(
        self,
        url: str,
        *,
        status_code: int = 200,
        is_challenge: bool = False,
        current_proxy: Optional[str] = None,
        now: Optional[float] = None,
        session_context: Optional[Dict[str, Any]] = None,
        latency_ms: float = 200.0,
        page_session: Optional[Any] = None,
        context_factory: Optional[Any] = None,
    ) -> ChallengeActionOutcome:
        """Evaluates navigation, trips per-host circuit breaker on loops/403/429, rotates proxies & context, and hands off."""
        cb = self.get_host_circuit_breaker(url)
        ld = self.get_host_loop_detector(url)

        cb_state = cb.state
        if cb_state == CircuitState.OPEN:
            return ChallengeActionOutcome(
                action="COOLDOWN_ABORT",
                url=url,
                status_code=status_code,
                circuit_state=cb_state.value,
                auto_solve_attempted=False,
                reason="circuit_breaker_open",
            )

        is_http_block = status_code in (403, 429)
        effective_challenge = bool(is_challenge or is_http_block)
        loop_eval = ld.record_navigation(
            url,
            is_challenge=effective_challenge,
            now=now,
        )
        loop_detected = bool(loop_eval.get("loop_detected"))
        recommended_abort = (
            loop_eval.get("recommended_action")
            == ResolvedCAPTCHAInfiniteLoopDetector.ACTION_ROTATE_PROXY_AND_ABORT
        )

        if is_http_block:
            cb.record_failure(
                status_code=status_code,
                error_type="ip_ban_429_403",
            )

        triggered = loop_detected or recommended_abort or (cb.state == CircuitState.OPEN)
        if triggered:
            reason = "challenge_loop" if loop_detected else (f"http_{status_code}" if is_http_block else "trust_decay")
            if cb.state != CircuitState.OPEN:
                cb.trigger_cooldown(
                    reason=reason,
                    status_code=status_code,
                )

            quarantined, rotated = self._quarantine_and_rotate_proxies(
                current_proxy=current_proxy,
                latency_ms=latency_ms,
                now=now,
            )

            self.clearance_bridge.invalidate_lease(url)
            ctx = dict(session_context or {})
            context_swapped = False
            cookies_transferred = 0
            storage_keys_transferred = 0
            if (
                rotated is not None
                and page_session is not None
                and callable(getattr(page_session, "rotate_proxy_context", None))
            ):
                swap_res = await page_session.rotate_proxy_context(
                    rotated,
                    context_factory=context_factory,
                )
                context_swapped = bool(swap_res.get("swapped"))
                cookies_transferred = int(swap_res.get("cookies_transferred", 0))
                storage_keys_transferred = int(swap_res.get("storage_keys_transferred", 0))
                ctx["context_swap"] = swap_res

            ctx.update(
                {
                    "quarantined_proxy": quarantined,
                    "rotated_proxy": rotated,
                    "loop_evaluation": loop_eval,
                }
            )
            handoff_res = await self.clearance_bridge.request_handoff_or_abort(
                url,
                reason=reason,
                status_code=status_code,
                proxy_url=rotated,
                circuit_state=cb.state.value,
                context=ctx,
            )

            if (
                self.session_handoff is not None
                and handoff_res.ticket is not None
                and hasattr(self.session_handoff, "create_handoff_ticket")
            ):
                try:
                    ext_ticket = self.session_handoff.create_handoff_ticket(
                        url=url,
                        reason=reason,
                    )
                    handoff_res.ticket.metadata["session_handoff_ticket_id"] = getattr(
                        ext_ticket, "ticket_id", None
                    )
                except Exception:
                    pass

            return ChallengeActionOutcome(
                action=handoff_res.action,
                url=url,
                status_code=status_code,
                circuit_state=cb.state.value,
                loop_detected=loop_detected,
                quarantined_proxy=quarantined,
                rotated_proxy=rotated,
                handoff_ticket=handoff_res.ticket,
                lease=handoff_res.lease,
                auto_solve_attempted=False,
                context_swapped=context_swapped,
                cookies_transferred=cookies_transferred,
                storage_keys_transferred=storage_keys_transferred,
                loop_evaluation=loop_eval,
                reason=reason,
            )

        if not effective_challenge and status_code < 400:
            cb.record_success()
            if self.bandit_rotator is not None and current_proxy:
                self.bandit_rotator.record_feedback(
                    current_proxy,
                    success=True,
                    latency_ms=latency_ms,
                    is_challenge=False,
                    now=now,
                )

        return ChallengeActionOutcome(
            action="PROCEED",
            url=url,
            status_code=status_code,
            circuit_state=cb.state.value,
            loop_detected=False,
            rotated_proxy=current_proxy,
            auto_solve_attempted=False,
            loop_evaluation=loop_eval,
        )
