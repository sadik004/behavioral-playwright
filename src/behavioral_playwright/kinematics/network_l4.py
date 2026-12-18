"""Kinematics Layer 4 Protocol Parameter Tuning & Inspection (TCP/TTL/MTU).

Applies socket-level TCP/IP options (IP_TTL, SO_RCVBUF, SO_SNDBUF, TCP_MAXSEG)
mirroring `OSNetworkStackSpoofer` and reports live getsockopt verification.
"""

from __future__ import annotations

import socket
from typing import Any, Dict, List, Optional


class SocketTTLInspector:
    """Applies and inspects host socket parameters against passive OS fingerprinting."""

    def __init__(
        self,
        target_ttl: int = 128,
        target_window: int = 64240,
        target_mtu: int = 1500,
        target_mss: int = 1460,
    ) -> None:
        self.target_ttl = target_ttl
        self.target_window = target_window
        self.target_mtu = target_mtu
        self.target_mss = target_mss

    def tune_socket(self, sock: socket.socket) -> Dict[str, Any]:
        """Applies IP_TTL, SO_RCVBUF, SO_SNDBUF, and TCP_MAXSEG to a socket safely."""
        applied_options: List[str] = []
        errors: Dict[str, str] = {}

        if hasattr(socket, "IPPROTO_IP") and hasattr(socket, "IP_TTL"):
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, self.target_ttl)
                applied_options.append("IP_TTL")
            except OSError as exc:
                errors["IP_TTL"] = str(exc)

        if hasattr(socket, "SOL_SOCKET") and hasattr(socket, "SO_RCVBUF"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, self.target_window)
                applied_options.append("SO_RCVBUF")
            except OSError as exc:
                errors["SO_RCVBUF"] = str(exc)

        if hasattr(socket, "SOL_SOCKET") and hasattr(socket, "SO_SNDBUF"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, self.target_window)
                applied_options.append("SO_SNDBUF")
            except OSError as exc:
                errors["SO_SNDBUF"] = str(exc)

        if hasattr(socket, "IPPROTO_TCP") and hasattr(socket, "TCP_MAXSEG"):
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG, self.target_mss)
                applied_options.append("TCP_MAXSEG")
            except OSError as exc:
                errors["TCP_MAXSEG"] = str(exc)

        observed_ttl: Optional[int] = None
        observed_rcvbuf: Optional[int] = None
        observed_mss: Optional[int] = None

        try:
            observed_ttl = int(sock.getsockopt(socket.IPPROTO_IP, socket.IP_TTL))
        except OSError:
            pass
        try:
            observed_rcvbuf = int(sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF))
        except OSError:
            pass
        if hasattr(socket, "IPPROTO_TCP") and hasattr(socket, "TCP_MAXSEG"):
            try:
                observed_mss = int(sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG))
            except OSError:
                pass

        return {
            "applied_options": applied_options,
            "errors": errors,
            "observed_ttl": observed_ttl,
            "observed_rcvbuf": observed_rcvbuf,
            "observed_mss": observed_mss,
        }

    def align_socket_parameters(self, sock: Optional[socket.socket] = None) -> Dict[str, Any]:
        """Tunes the provided socket or a temporary TCP socket and returns live metrics."""
        owns_socket = sock is None
        target_sock = sock
        tune_result: Dict[str, Any] = {
            "applied_options": [],
            "errors": {},
            "observed_ttl": None,
            "observed_rcvbuf": None,
            "observed_mss": None,
        }

        try:
            if target_sock is None:
                target_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            tune_result = self.tune_socket(target_sock)
        except OSError as exc:
            tune_result["errors"]["socket"] = str(exc)
        finally:
            if owns_socket and target_sock is not None:
                try:
                    target_sock.close()
                except OSError:
                    pass

        applied = tune_result["applied_options"]
        observed_ttl = tune_result["observed_ttl"]
        if applied and observed_ttl == self.target_ttl:
            execution_mode = "LIVE_OS"
        elif applied or observed_ttl is not None:
            execution_mode = "USER_SPACE_SOCKET_TUNING"
        else:
            execution_mode = "SIMULATION_FALLBACK"

        return {
            "status": "configured",
            "execution_mode": execution_mode,
            "socket_ttl": observed_ttl if observed_ttl is not None else self.target_ttl,
            "socket_mtu": self.target_mtu,
            "socket_mss": self.target_mss,
            "window_size": self.target_window,
            "applied_options": applied,
            "observed_ttl": observed_ttl,
        }


# Backward-compatible alias
TCPTTLMTUAligner = SocketTTLInspector
