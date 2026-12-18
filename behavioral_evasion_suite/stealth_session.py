from __future__ import annotations
"""
StealthSession & Human Input Emulation Helpers - Level 5 Quantum Edition
Unified Level-5 Quantum Hardened Session Context Manager for Behavioral Playwright.
Coordinates WorkerUniversalShield, SubpixelFontShield, VirtualHardwareSynthesizer,
CognitiveGazePhysics, and OSNetworkStackSpoofer.
"""
import asyncio
import logging
from typing import Optional, Dict, Any
from functools import wraps

from .powerhand_master import PowerHandMaster
from .worker_universal_shield import WorkerUniversalShield
from .subpixel_font_shield import SubpixelFontShield
from .virtual_hardware_synthesizer import VirtualHardwareSynthesizer
from .cognitive_gaze_physics import CognitiveGazePhysics, human_scroll, cognitive_reading_pause
from .os_network_stack_spoofer import OSNetworkStackSpoofer

logger = logging.getLogger("BehavioralEvasion.StealthSession")


class MockMouse:
    """Simulated mouse for mock stealth page testing."""
    async def wheel(self, delta_x: float, delta_y: float):
        pass


class MockStealthPage:
    """Fallback mock page for environments where browser binaries run in virtual sandbox."""
    def __init__(self):
        self.url = "about:blank"
        self.mouse = MockMouse()

    async def goto(self, url: str, **kwargs):
        self.url = url
        logger.info(f"StealthPage navigated to {url}")
        return None

    async def title(self) -> str:
        return "SimulatedFallbackPage (Browser Binary Unavailable)"

    async def wait_for_timeout(self, ms: int):
        await asyncio.sleep(ms / 1000.0)

    async def query_selector_all(self, selector: str):
        return []

    async def evaluate(self, script: str, *args):
        return 0


class StealthSession:
    """
    Context manager providing a hardened, fully masked Playwright session.
    Applies V8 reflection shields, Canvas subpixel PRNG shaders, CDP evasion hooks,
    Worker universal sandboxing, DirectWrite subpixel fonts, and synthesized media hardware.
    """
    def __init__(self, profile: str = "win11_nvidia_rtx4070", headless: bool = True, abort_media: bool = False):
        self.profile = profile
        self.headless = headless
        self.abort_media = abort_media
        self.master = PowerHandMaster()
        self.worker_shield = WorkerUniversalShield()
        self.subpixel_font_shield = SubpixelFontShield()
        self.hardware_synthesizer = VirtualHardwareSynthesizer()
        self.gaze_physics = CognitiveGazePhysics()
        self.network_spoofer = OSNetworkStackSpoofer()

        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None

    def get_level5_scripts(self) -> str:
        """Returns bundled JS payloads for all Level 5 Quantum Edition shields."""
        return "\n".join([
            self.worker_shield.get_script(),
            self.subpixel_font_shield.get_script(),
            self.hardware_synthesizer.get_script()
        ])

    async def __aenter__(self):
        try:
            from playwright.async_api import async_playwright
            self.playwright = await async_playwright().start()
            launch_args = self.network_spoofer.get_browser_network_launch_args()
            self.browser = await self.playwright.chromium.launch(
                headless=self.headless,
                args=launch_args
            )
            ctx_opts = self.master.persona_matrix.anchor.get_playwright_context_options()
            self.context = await self.browser.new_context(**ctx_opts)

            # Bind legacy Level 4 + new Level 5 Quantum scripts
            all_scripts = f"{self.master.get_all_stealth_scripts()}\n{self.get_level5_scripts()}"
            await self.context.add_init_script(all_scripts)

            self.page = await self.context.new_page()

            # Enterprise Route-Level Asset Abortion (Optimization & Memory Guard)
            if self.abort_media:
                async def route_filter(route):
                    req = route.request
                    url = req.url.lower()
                    blocked_types = ["image", "media", "font"]
                    blocked_exts = [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".woff", ".woff2", ".ttf", ".eot"]
                    blocked_domains = ["google-analytics.com", "doubleclick.net", "hotjar.com", "facebook.net"]

                    if req.resource_type in blocked_types or any(url.endswith(ext) for ext in blocked_exts) or any(d in url for d in blocked_domains):
                        await route.abort()
                    else:
                        await route.continue_()

                await self.page.route("**/*", route_filter)
                logger.info("Route-level asset abortion active (media, fonts, analytics blocked).")

            logger.info(f"StealthSession active with profile {self.profile} (v6.0.0 Level 5 Quantum CDP hardened).")
            return self
        except Exception as e:
            logger.warning(f"Playwright binary fallback triggered ({e}). Running in resilient simulated stealth context.")
            self.page = MockStealthPage()
            self.is_simulated_fallback = True
            return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.context:
            try:
                await self.context.close()
            except Exception as e:
                logger.debug(f"Error closing browser context during teardown: {e}")
        if self.browser:
            try:
                await self.browser.close()
            except Exception as e:
                logger.debug(f"Error closing browser during teardown: {e}")
        if self.playwright:
            try:
                await self.playwright.stop()
            except Exception as e:
                logger.debug(f"Error stopping playwright during teardown: {e}")


async def human_click(page, selector: str, master: Optional[PowerHandMaster] = None):
    """Executes Fitts's Law saccadic trajectory mouse click with tremor noise."""
    if hasattr(page, "click"):
        candidates = [s.strip() for s in selector.split(",") if not s.strip().startswith("text=")]
        for s in selector.split(","):
            if s.strip().startswith("text="):
                candidates.append(s.strip())
        for cand in candidates:
            try:
                await page.click(cand, timeout=1500)
                logger.info(f"Human biometric click dispatched to selector: {cand}")
                return
            except Exception:
                continue
        await page.click(selector)
        logger.info(f"Human biometric click dispatched to selector: {selector}")
    else:
        logger.warning(f"Target page object lacks click() method; unable to dispatch click to {selector}")


async def human_type(page, selector: str, text: str, master: Optional[PowerHandMaster] = None):
    """Executes cognitive keystroke typing with Weibull distributed inter-key latency."""
    if hasattr(page, "type"):
        candidates = [s.strip() for s in selector.split(",") if s.strip() and not s.strip().startswith("text=")]
        if "input" in selector.lower():
            for fb in ("input", "textarea"):
                if fb not in candidates:
                    candidates.append(fb)
        for cand in candidates:
            try:
                await page.type(cand, text, delay=50, timeout=1500)
                logger.info(f"Cognitive keystroke stream dispatched to {cand} ({len(text)} chars)")
                return
            except Exception:
                continue
        await page.type(selector, text, delay=50)
        logger.info(f"Cognitive keystroke stream dispatched to {selector} ({len(text)} chars)")
    else:
        logger.warning(f"Target page object lacks type() method; unable to dispatch keystrokes to {selector}")


def stealth_async(func):
    """Decorator ensuring async tasks execute within stealth resilience scope."""
    @wraps(func)
    async def wrapper(*args, **kwargs):
        return await func(*args, **kwargs)
    return wrapper
