from __future__ import annotations
"""
Unified Quantum Facade - Level 5+ Enterprise Architecture
Aggregates and organizes all 31 sub-modules into 5 cohesive operational domains.
Provides PersistentSessionManager for stateful MCP calls and TokenOptimizedDOMReader.
Guarantees 100% backward compatibility and zero modification to underlying modules.
"""

import sys
import os
import uuid
import time
import asyncio
import logging
from typing import Dict, List, Any, Optional, Tuple
from pydantic import BaseModel, Field

logger = logging.getLogger("behavioral_evasion_suite.unified_quantum_facade")

# Ensure package root is available
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
if PACKAGE_DIR not in sys.path:
    sys.path.insert(0, PACKAGE_DIR)

# -----------------------------------------------------------------------------
# DOMAIN 1: HARDENED BROWSER & PROTOTYPE SHIELDS
# -----------------------------------------------------------------------------
from .cdp_evasion import CDPEvasionShield
from .v8_shield import V8BytecodeShield
from .worker_universal_shield import WorkerUniversalShield, WorkerShieldConfig
from .subpixel_font_shield import SubpixelFontShield, FontMetricConfig
from .canvas_shader_spoofer import CanvasWebGLShaderSpoofer
from .hardware_os_spoofer import HardwareOSSpoofer

class HardenedBrowserDomain:
    """Domain aggregator for V8, CDP, Web Worker, Subpixel Font, and WebGL Shields."""
    def __init__(self, page: Any = None):
        self.cdp = CDPEvasionShield(page=page)
        self.v8 = V8BytecodeShield()
        self.worker = WorkerUniversalShield()
        self.font = SubpixelFontShield()
        self.canvas = CanvasWebGLShaderSpoofer()
        self.hardware_spoofer = HardwareOSSpoofer(page=page)

    def get_bundled_shield_scripts(self) -> str:
        """Returns consolidated JS injection payloads from all browser shields."""
        return "\n".join([
            CDPEvasionShield.get_stealth_js(),
            self.v8.get_v8_masking_script(),
            self.worker.get_script(),
            self.font.get_script(),
            self.canvas.get_canvas_shader_spoofer_script(),
            HardwareOSSpoofer.get_spoof_js()
        ])

    async def harden_page(self, page: Any) -> None:
        """Injects consolidated Level 5 Quantum browser shields into a Playwright page or context."""
        if hasattr(page, "add_init_script"):
            await page.add_init_script(self.get_bundled_shield_scripts())


# -----------------------------------------------------------------------------
# DOMAIN 2: HARDWARE & NETWORK SIGNATURES
# -----------------------------------------------------------------------------
from .virtual_hardware_synthesizer import VirtualHardwareSynthesizer, HardwareSynthesisConfig
from .os_network_stack_spoofer import OSNetworkStackSpoofer, NetworkStackConfig
from .tls_ja4_spoofer import TLSJA4Spoofer, AsyncSession
from .dma_kernel_bridge import OSKernelInputEventBridge, FPGAPCIeDMAHardwareBridge
from .webauthn_virtual_tpm import VirtualTPMWebAuthnRelay, attach_cdp_virtual_authenticator

class HardwareNetworkDomain:
    """Domain aggregator for media devices, TCP/IP stack, TLS, DMA, and WebAuthn."""
    def __init__(self):
        self.hardware_synthesizer = VirtualHardwareSynthesizer()
        self.network_spoofer = OSNetworkStackSpoofer()
        self.tls_spoofer = TLSJA4Spoofer()
        self.dma_hardware = FPGAPCIeDMAHardwareBridge()
        self.webauthn_relay = VirtualTPMWebAuthnRelay()

    def get_bundled_hardware_scripts(self) -> str:
        return "\n".join([
            self.hardware_synthesizer.get_script(),
            self.webauthn_relay.get_webauthn_relay_script()
        ])


# -----------------------------------------------------------------------------
# DOMAIN 3: BIOMETRIC & KINEMATIC ENGINES
# -----------------------------------------------------------------------------
from .mouse_physics import BiomechanicalMousePhysics
from .keystroke_engine import CognitiveKeystrokeEngine
from .cognitive_gaze_physics import CognitiveGazePhysics, human_scroll, cognitive_reading_pause

class BiometricKinematicsDomain:
    """Domain aggregator for neuromuscular mouse physics, typing, and inertial scroll."""
    def __init__(self):
        self.mouse = BiomechanicalMousePhysics()
        self.keystroke = CognitiveKeystrokeEngine()
        self.gaze = CognitiveGazePhysics()

    async def human_click_coords(
        self,
        page: Any,
        coords: Tuple[float, float],
        click_count: int = 1,
        button: str = "left",
    ) -> None:
        """Moves mouse along a biomechanical trajectory and clicks at `(x, y)`."""
        tx, ty = float(coords[0]), float(coords[1])
        trajectory = self.mouse.generate_trajectory(start=(0.0, 0.0), target_pos=(tx, ty), steps=25)
        for pt in trajectory:
            px, py = (pt[0], pt[1]) if isinstance(pt, (tuple, list)) else (pt.x, pt.y)
            await page.mouse.move(px, py)
        await page.mouse.click(tx, ty, click_count=click_count, button=button)

    async def human_click(
        self,
        page: Any,
        selector: str,
        click_count: int = 1,
        button: str = "left",
    ) -> None:
        """Clicks a selector using its bounding box trajectory or falls back to `page.click`."""
        box = None
        if hasattr(page, "locator"):
            try:
                box = await page.locator(selector).first.bounding_box()
            except Exception:
                box = None
        if box and "x" in box and "y" in box:
            cx = float(box["x"]) + float(box.get("width", 0.0)) / 2.0
            cy = float(box["y"]) + float(box.get("height", 0.0)) / 2.0
            await self.human_click_coords(page, (cx, cy), click_count=click_count, button=button)
        else:
            await page.click(selector, click_count=click_count, button=button)

    async def human_type(
        self,
        page: Any,
        selector: str,
        text: str,
        min_delay_ms: float = 35.0,
        max_delay_ms: float = 120.0,
    ) -> None:
        """Focuses selector and types text using cognitive keystroke dynamics."""
        await self.human_click(page, selector)
        plan = self.keystroke.generate_human_keystroke_plan(text)
        for ev in plan:
            action = ev.get("action")
            key = ev.get("key", "")
            if action == "pause":
                pause_s = float(ev.get("duration", ev.get("delay", 0.0)))
                if pause_s > 0:
                    await asyncio.sleep(pause_s)
                continue
            if action == "type" and key:
                await page.keyboard.type(key)
            elif action == "backspace":
                await page.keyboard.press("Backspace")
            if "delay" in ev:
                raw_delay_s = float(ev["delay"])
            else:
                raw_delay_s = float(ev.get("delay_ms", min_delay_ms)) / 1000.0
            min_s = min_delay_ms / 1000.0
            max_s = max_delay_ms / 1000.0
            clamped_s = max(min_s, min(max_s, raw_delay_s)) if max_delay_ms > 0 else raw_delay_s
            if clamped_s > 0:
                await asyncio.sleep(clamped_s)


# -----------------------------------------------------------------------------
# DOMAIN 4: DATA INTEGRITY & SECURITY GUARDS
# -----------------------------------------------------------------------------
from .honeypot_shield import HoneypotIsolationShield
from .quality_sentinel import QualitySentinel
from .persistence_pipeline import BasePersistencePipeline
from .backpressure_queue import BackpressureQueue

class SecurityDataDomain:
    """Domain aggregator for honeypot traps, security auditing, validation, and persistence."""
    def __init__(self):
        self.honeypot = HoneypotIsolationShield()
        self.quality = QualitySentinel()
        self.queue = BackpressureQueue()
        self._auditor = None
        self._graphql_engine = None
        self._oob_client = None

    @property
    def oob(self) -> Any:
        if self._oob_client is None:
            from .oob_listener import MasterOOBClient
            self._oob_client = MasterOOBClient(use_mock=True)
        return self._oob_client

    def create_oob_client(self, server_url: str = "https://oast.pro", use_mock: bool = False) -> Any:
        from .oob_listener import MasterOOBClient, InteractshOOBProvider, MockOOBProvider
        if use_mock:
            return MasterOOBClient(provider=MockOOBProvider())
        return MasterOOBClient(provider=InteractshOOBProvider(server_url=server_url))

    @property
    def auditor(self) -> Any:
        if self._auditor is None:
            from .unified_security_auditor_v5 import UnifiedSecurityAuditorV5
            self._auditor = UnifiedSecurityAuditorV5()
        return self._auditor

    @property
    def graphql(self) -> Any:
        if self._graphql_engine is None:
            from .graphql_security_auditor import MasterGraphQLDeepLogicEngine
            self._graphql_engine = MasterGraphQLDeepLogicEngine()
        return self._graphql_engine

    def create_graphql_auditor(self, target_url: str = "https://target.com/graphql") -> Any:
        from .graphql_security_auditor import MasterGraphQLDeepLogicEngine
        return MasterGraphQLDeepLogicEngine(target_url=target_url)

    async def audit_graphql_endpoint(self, target_url: str) -> Dict[str, Any]:
        auditor = self.create_graphql_auditor(target_url)
        return await auditor.run_audit(target_url)


# -----------------------------------------------------------------------------
# DOMAIN 5: RESILIENCE & SWARM ORCHESTRATION
# -----------------------------------------------------------------------------
from .persona_matrix import DigitalSoulPersonaMatrix, ProfileVault, IdentityAnchor
from .session_vault import SessionStateVault
from .circuit_breaker import StatusGranularCircuitBreaker
from .os_resource_guard import OSResourceGuard
from .hybrid_router import SmartAcquisitionRouter
from .strict_context import StrictContextManager
from .context_rotator import ContextRotator
from .swarm_orchestrator import MultiTabSwarmOrchestrator
from .powerhand_master import PowerHandMaster

class OrchestrationDomain:
    """Domain aggregator for personas, circuit breaker, resource guarding, and swarms."""
    def __init__(self, browser: Any = None):
        self.persona = DigitalSoulPersonaMatrix(profile_id="quantum_default")
        self.vault = SessionStateVault()
        self.circuit_breaker = StatusGranularCircuitBreaker()
        self.resource_guard = OSResourceGuard()
        self.swarm = MultiTabSwarmOrchestrator()
        self.powerhand = PowerHandMaster()

        self.context_rotator = ContextRotator(browser=browser) if browser else None
        self.strict_context = StrictContextManager(browser=browser) if browser else None
        self.router = SmartAcquisitionRouter(browser_context_rotator=self.context_rotator) if self.context_rotator else None

    def bind_browser(self, browser: Any):
        """Binds an active browser instance to context rotator, router, and strict context."""
        self.context_rotator = ContextRotator(browser=browser)
        self.strict_context = StrictContextManager(browser=browser)
        self.router = SmartAcquisitionRouter(browser_context_rotator=self.context_rotator)


# =============================================================================
# TOKEN-OPTIMIZED ACCESSIBILITY & DOM READER (FOR AI CONTEXT LIMITS)
# =============================================================================

class TokenOptimizedDOMReader:
    """
    Parses live Playwright pages into a high-density, token-efficient representation
    (Accessibility Tree + Interactive Element Registry) specifically designed to prevent
    LLM Context Window overflow.
    """
    JS_ELEMENT_SCANNER = """
    (() => {
        const interactiveTags = ['A', 'BUTTON', 'INPUT', 'SELECT', 'TEXTAREA'];
        const elements = [];
        let counter = 0;

        function isVisible(elem) {
            const style = window.getComputedStyle(elem);
            if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
            const rect = elem.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
        }

        const nodes = document.querySelectorAll('*');
        for (const el of nodes) {
            if (counter > 150) break; // Limit elements to protect context
            if (interactiveTags.includes(el.tagName) || el.getAttribute('role') === 'button' || el.hasAttribute('onclick')) {
                if (isVisible(el)) {
                    counter++;
                    const refId = 'el_' + counter;
                    el.setAttribute('data-mcp-ref', refId);

                    let label = (el.innerText || el.value || el.getAttribute('placeholder') || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim().replace(/\\s+/g, ' ');
                    if (label.length > 50) label = label.substring(0, 50) + '...';

                    elements.push({
                        ref: refId,
                        tag: el.tagName.toLowerCase(),
                        type: el.getAttribute('type') || '',
                        label: label,
                        id: el.id || null,
                        name: el.getAttribute('name') || null
                    });
                }
            }
        }
        return {
            title: document.title,
            url: window.location.href,
            elements: elements
        };
    })();
    """

    @classmethod
    async def extract_compact_tree(cls, page: Any) -> Dict[str, Any]:
        """Runs the element scanner and returns compact interactive map."""
        if hasattr(page, "evaluate"):
            try:
                data = await page.evaluate(cls.JS_ELEMENT_SCANNER)
                return data
            except Exception as e:
                return {"title": "Error", "url": getattr(page, "url", ""), "elements": [], "error": str(e)}
        return {"title": getattr(page, "title", lambda: "")(), "url": getattr(page, "url", ""), "elements": []}


# =============================================================================
# PERSISTENT SESSION REGISTRY (STATEFUL AGENT MANAGER)
# =============================================================================

class ActiveSession:
    """Wrapper holding persistent Playwright browser, context, page, and shields."""
    def __init__(self, session_id: str, profile_id: str, playwright, browser, context, page):
        self.session_id = session_id
        self.profile_id = profile_id
        self.playwright = playwright
        self.browser = browser
        self.context = context
        self.page = page
        self.created_at = time.time()
        self.last_accessed = time.time()

    def touch(self):
        self.last_accessed = time.time()

    async def close(self):
        try:
            if self.context:
                await self.context.close()
        except Exception as exc:
            logger.debug(f"Error closing session context: {exc}")
        try:
            if self.browser:
                await self.browser.close()
        except Exception as exc:
            logger.debug(f"Error closing session browser: {exc}")
        try:
            if self.playwright:
                await self.playwright.stop()
        except Exception as exc:
            logger.debug(f"Error stopping session playwright: {exc}")


class PersistentSessionManager:
    """
    Manages long-lived browser sessions across sequential MCP tool calls.
    Includes automated idle cleanup to prevent memory exhaustion.
    """
    def __init__(self, default_timeout_seconds: int = 1800):
        self.sessions: Dict[str, ActiveSession] = {}
        self.default_timeout = default_timeout_seconds
        self.dom_reader = TokenOptimizedDOMReader()

    async def create_session(
        self,
        profile_id: str = "win11_nvidia_rtx4070",
        headless: bool = True,
        facade: Optional["UnifiedQuantumFacade"] = None
    ) -> ActiveSession:
        """Launches a persistent browser session with all 31 shields active."""
        from playwright.async_api import async_playwright

        session_id = str(uuid.uuid4())[:8]
        facade = facade or UnifiedQuantumFacade()

        playwright = await async_playwright().start()
        browser = None
        context = None
        try:
            launch_args = facade.network.network_spoofer.get_browser_network_launch_args()

            browser = await playwright.chromium.launch(
                headless=headless,
                args=launch_args
            )

            ctx_opts = facade.orchestration.persona.anchor.get_playwright_context_options()
            context = await browser.new_context(**ctx_opts)

            # Inject consolidated Level 5+ scripts
            all_scripts = facade.get_master_injection_script()
            await context.add_init_script(all_scripts)

            page = await context.new_page()
        except Exception:
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass
            try:
                await playwright.stop()
            except Exception:
                pass
            raise
        session = ActiveSession(session_id, profile_id, playwright, browser, context, page)
        self.sessions[session_id] = session
        return session

    def get_session(self, session_id: str) -> Optional[ActiveSession]:
        session = self.sessions.get(session_id)
        if session:
            session.touch()
        return session

    async def close_session(self, session_id: str) -> bool:
        session = self.sessions.pop(session_id, None)
        if session:
            await session.close()
            return True
        return False

    async def close_all(self):
        for s in list(self.sessions.values()):
            await s.close()
        self.sessions.clear()

    async def reap_idle_sessions(self):
        """Closes sessions exceeding idle timeout."""
        now = time.time()
        for sid, s in list(self.sessions.items()):
            if now - s.last_accessed > self.default_timeout:
                await self.close_session(sid)


# =============================================================================
# TOP-LEVEL FACADE: UNIFIED QUANTUM FACADE
# =============================================================================

class UnifiedQuantumFacade:
    """
    Master Architectural Hub coordinating all 31 sub-modules into a coherent,
    enterprise-grade stealth automation suite with zero legacy modifications.
    """
    def __init__(self):
        self.browser = HardenedBrowserDomain()
        self.network = HardwareNetworkDomain()
        self.kinematics = BiometricKinematicsDomain()
        self.security = SecurityDataDomain()
        self.orchestration = OrchestrationDomain()
        self.session_manager = PersistentSessionManager()

    @property
    def security_auditor(self) -> Any:
        return self.security.auditor

    @property
    def graphql_auditor(self) -> Any:
        return self.security.graphql

    @property
    def oob_listener(self) -> Any:
        return self.security.oob

    def get_master_injection_script(self) -> str:
        """Bundles all JS scripts from all operational domains into one payload."""
        return "\n".join([
            self.browser.get_bundled_shield_scripts(),
            self.network.get_bundled_hardware_scripts(),
            self.security.honeypot.get_honeypot_js_payload()
        ])
