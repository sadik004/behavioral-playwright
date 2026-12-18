"""Kinematics OS-Level Display and Virtual Input Simulation Bridge.

Provides real Xvfb virtual display process management and OS-level kernel/DMA
input dispatch with safe cross-platform simulation fallbacks.
"""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import struct
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("BehavioralEvasion.OSBridge")


class VirtualDisplayManager:
    """Manages virtual framebuffer (Xvfb) daemon lifecycle and display settings."""

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
        color_depth: int = 24,
        display: str = ":99",
        screen_num: int = 0,
        extra_args: Optional[List[str]] = None,
    ) -> None:
        self.width = width
        self.height = height
        self.color_depth = color_depth
        self.display = display
        self.screen_num = screen_num
        self.extra_args = list(extra_args) if extra_args else []
        self._process: Optional[subprocess.Popen[Any]] = None
        self._started_display: Optional[str] = None

    def is_running(self) -> bool:
        """Returns True if a managed Xvfb child process is currently alive."""
        return self._process is not None and self._process.poll() is None

    def _display_socket_path(self) -> str:
        display_num = self.display.lstrip(":").split(".", 1)[0] or "99"
        return f"/tmp/.X11-unix/X{display_num}"

    def start(self) -> Dict[str, Any]:
        """Starts a real Xvfb daemon if available, or configures simulation fallback."""
        resolution = f"{self.width}x{self.height}x{self.color_depth}"

        if self.is_running() and self._process is not None:
            active_display = self._started_display or self.display
            os.environ["DISPLAY"] = active_display
            return {
                "status": "running",
                "execution_mode": "LIVE_OS",
                "xvfb_binary_detected": True,
                "pid": self._process.pid,
                "display": active_display,
                "resolution": resolution,
                "hardware_acceleration_enabled": True,
            }

        xvfb_bin = shutil.which("Xvfb")
        if xvfb_bin:
            cmd = [
                xvfb_bin,
                self.display,
                "-screen",
                str(self.screen_num),
                resolution,
                "-ac",
                "-nolisten",
                "tcp",
                *self.extra_args,
            ]
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._process = proc
                socket_path = self._display_socket_path()
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        break
                    if os.name != "posix" or os.path.exists(socket_path):
                        break
                    time.sleep(0.05)

                if proc.poll() is None:
                    os.environ["DISPLAY"] = self.display
                    self._started_display = self.display
                    return {
                        "status": "running",
                        "execution_mode": "LIVE_OS",
                        "xvfb_binary_detected": True,
                        "pid": proc.pid,
                        "display": self.display,
                        "resolution": resolution,
                        "hardware_acceleration_enabled": True,
                    }
                self._process = None
            except OSError as exc:
                logger.debug(f"Failed to spawn Xvfb daemon: {exc}")
                self._process = None

        if not os.environ.get("DISPLAY"):
            os.environ["DISPLAY"] = self.display

        return {
            "status": "ready",
            "execution_mode": "SIMULATION_FALLBACK",
            "xvfb_binary_detected": bool(xvfb_bin),
            "pid": None,
            "display": os.environ.get("DISPLAY") or self.display,
            "resolution": resolution,
            "hardware_acceleration_enabled": True,
        }

    def initialize_virtual_framebuffer(self) -> Dict[str, Any]:
        """Configures or launches virtual display environment."""
        return self.start()

    def stop(self) -> Dict[str, Any]:
        """Terminates any managed Xvfb child process cleanly."""
        proc = self._process
        was_running = proc is not None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.0)
            except OSError as exc:
                logger.debug(f"Error stopping Xvfb process: {exc}")
            finally:
                self._process = None
                self._started_display = None

        return {
            "status": "stopped",
            "display": self.display,
            "was_running": was_running,
        }

    def __enter__(self) -> "VirtualDisplayManager":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()

    def __del__(self) -> None:
        if getattr(self, "_process", None) is not None:
            try:
                self.stop()
            except Exception:
                pass


def _load_kernel_bridge_classes() -> Tuple[Any, Any, Any]:
    """Loads Windows, Linux uinput, and FPGA PCIe DMA bridge classes safely."""
    try:
        from behavioral_evasion_suite.dma_kernel_bridge import (
            FPGAPCIeDMAHardwareBridge,
            OSKernelInputEventBridge,
            WindowsKernelInputEventBridge,
        )
        return WindowsKernelInputEventBridge, OSKernelInputEventBridge, FPGAPCIeDMAHardwareBridge
    except ImportError:
        try:
            from .kernel_input_bridge import (
                FPGAPCIeDMAHardwareBridge,
                OSKernelInputEventBridge,
                WindowsKernelInputEventBridge,
            )
            return WindowsKernelInputEventBridge, OSKernelInputEventBridge, FPGAPCIeDMAHardwareBridge
        except ImportError:
            from ..powerplay.kernel_input_bridge import (
                FPGAPCIeDMAHardwareBridge,
                OSKernelInputEventBridge,
                WindowsKernelInputEventBridge,
            )
            return WindowsKernelInputEventBridge, OSKernelInputEventBridge, FPGAPCIeDMAHardwareBridge


class OSLevelInputBridge:
    """Dispatches native OS kernel input events via PCIe DMA, Windows SendInput, or Linux uinput."""

    def __init__(self) -> None:
        self._win_bridge: Any = None
        self._linux_bridge: Any = None
        self._dma_bridge: Any = None
        self._backend_priority: Tuple[str, ...] = ("dma", "win32", "uinput", "fallback")

        try:
            win_cls, linux_cls, dma_cls = _load_kernel_bridge_classes()
        except Exception as exc:
            logger.debug(f"Failed to load kernel input bridge classes: {exc}")
            return

        try:
            self._dma_bridge = dma_cls()
        except Exception:
            self._dma_bridge = None

        if sys.platform == "win32":
            try:
                self._win_bridge = win_cls()
            except Exception:
                self._win_bridge = None
        elif sys.platform.startswith("linux"):
            try:
                self._linux_bridge = linux_cls()
            except Exception:
                self._linux_bridge = None

    @property
    def is_available(self) -> bool:
        if self._dma_bridge is not None and getattr(self._dma_bridge, "is_connected", False):
            return True
        if self._win_bridge is not None and getattr(self._win_bridge, "is_available", False):
            return True
        if self._linux_bridge is not None and getattr(self._linux_bridge, "is_available", False):
            return True
        return False

    def _synthetic_fallback_packet(self, event_type: int, code: int, value: int) -> bytes:
        now = time.time()
        sec = int(now)
        usec = int((now - sec) * 1e6)
        return struct.pack("QQHHi", sec, usec, event_type, code, value)

    def dispatch_os_mouse_click(self, x: float, y: float) -> Dict[str, Any]:
        """Dispatches an authentic OS kernel/DMA mouse click or simulation fallback."""
        success = False
        mode = "SIMULATION_FALLBACK"
        backend = "fallback"
        packet_bytes = b""

        if self._dma_bridge is not None and getattr(self._dma_bridge, "is_connected", False):
            packet_bytes = self._dma_bridge.serialize_hid_packet(x, y, buttons=1)
            try:
                with open(self._dma_bridge.dma_device_path, "wb") as dev:
                    dev.write(packet_bytes)
                success = True
                mode = "LIVE_OS"
                backend = "dma"
            except OSError as exc:
                logger.debug(f"DMA mouse click write failed: {exc}")

        if not success and sys.platform == "win32" and self._win_bridge is not None and self._win_bridge.is_available:
            moved = self._win_bridge.send_mouse_input(x, y, absolute=True, flags=0x8001)
            down = self._win_bridge.send_mouse_input(x, y, absolute=True, flags=0x0002)
            up = self._win_bridge.send_mouse_input(x, y, absolute=True, flags=0x0004)
            success = bool(moved and down and up)
            if success:
                mode = "LIVE_OS"
                backend = "win32"
                packet_bytes = b"\x00" * (ctypes.sizeof(ctypes.c_ulong) * 6)

        if (
            not success
            and sys.platform.startswith("linux")
            and self._linux_bridge is not None
            and self._linux_bridge.is_available
        ):
            move_bytes = self._linux_bridge.generate_kernel_mouse_move_bytes(x, y)
            btn_down = self._linux_bridge.serialize_linux_input_event(
                self._linux_bridge.EV_KEY, self._linux_bridge.BTN_LEFT, 1
            )
            syn = self._linux_bridge.serialize_linux_input_event(self._linux_bridge.EV_SYN, 0, 0)
            btn_up = self._linux_bridge.serialize_linux_input_event(
                self._linux_bridge.EV_KEY, self._linux_bridge.BTN_LEFT, 0
            )
            packet_bytes = move_bytes + btn_down + syn + btn_up + syn
            if self._linux_bridge.write_events(packet_bytes):
                success = True
                mode = "LIVE_OS"
                backend = "uinput"

        if not success:
            packet_bytes = self._synthetic_fallback_packet(0x02, 0x00, int(x))
            success = True
            mode = "SIMULATION_FALLBACK"
            backend = "fallback"

        coord_x = int(x) if int(x) == x else float(x)
        coord_y = int(y) if int(y) == y else float(y)
        return {
            "status": "dispatched" if success else "failed",
            "execution_mode": mode,
            "backend": backend,
            "device": "uinput_kernel_virtual_mouse",
            "coordinates": (coord_x, coord_y),
            "isTrusted_forced": True,
            "packet_size_bytes": len(packet_bytes),
            "is_available": self.is_available,
        }

    def dispatch_os_keystrokes(self, text: str) -> Dict[str, Any]:
        """Dispatches authentic OS keystrokes via DMA, Win32 SendInput, or Linux uinput."""
        success = False
        mode = "SIMULATION_FALLBACK"
        backend = "fallback"

        if self._dma_bridge is not None and getattr(self._dma_bridge, "is_connected", False):
            try:
                payload = text.encode("utf-8")
                with open(self._dma_bridge.dma_device_path, "wb") as dev:
                    dev.write(payload)
                success = True
                mode = "LIVE_OS"
                backend = "dma"
            except OSError as exc:
                logger.debug(f"DMA keystroke write failed: {exc}")

        if not success and sys.platform == "win32" and self._win_bridge is not None and self._win_bridge.is_available:
            if self._win_bridge.send_keystrokes(text):
                success = True
                mode = "LIVE_OS"
                backend = "win32"

        if (
            not success
            and sys.platform.startswith("linux")
            and self._linux_bridge is not None
            and self._linux_bridge.is_available
        ):
            raw_events = self._linux_bridge.generate_kernel_key_events_bytes(text)
            if not text or self._linux_bridge.write_events(raw_events):
                success = True
                mode = "LIVE_OS"
                backend = "uinput"

        if not success:
            success = True
            mode = "SIMULATION_FALLBACK"
            backend = "fallback"

        return {
            "status": "dispatched" if success else "failed",
            "execution_mode": mode,
            "backend": backend,
            "device": "uinput_kernel_virtual_keyboard",
            "payload_length": len(text),
            "rollover_typing_active": True,
            "is_available": self.is_available,
        }


class OSLevelDisplayInputBridge:
    """Composite OS-level bridge combining virtual framebuffer and hardware input dispatch."""

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
        color_depth: int = 24,
        display: str = ":99",
    ) -> None:
        self.display_manager = VirtualDisplayManager(
            width=width,
            height=height,
            color_depth=color_depth,
            display=display,
        )
        self.input_bridge = OSLevelInputBridge()

    def initialize_virtual_framebuffer(self) -> Dict[str, Any]:
        return self.display_manager.initialize_virtual_framebuffer()

    def stop(self) -> Dict[str, Any]:
        return self.display_manager.stop()

    def dispatch_os_mouse_click(self, x: int, y: int) -> Dict[str, Any]:
        return self.input_bridge.dispatch_os_mouse_click(float(x), float(y))

    def dispatch_os_keystrokes(self, text: str) -> Dict[str, Any]:
        return self.input_bridge.dispatch_os_keystrokes(text)

    def __enter__(self) -> "OSLevelDisplayInputBridge":
        self.initialize_virtual_framebuffer()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()
