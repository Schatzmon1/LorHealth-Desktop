"""Process-wide network block: the application cannot reach the internet.

Not a policy in a README — an installed guard. Every socket the process could
use to leave the machine raises `NetworkBlocked` before it is created, so a
dependency that quietly phones home fails loudly instead of succeeding silently.

What is blocked: AF_INET and AF_INET6 sockets, name resolution, and TLS
wrapping. What is allowed: AF_UNIX (local IPC — Qt's portals and D-Bus use it;
it never leaves the machine) and plain file I/O.

`install()` is idempotent, and the entry points call it, so the guard is active
for the real application and not only under pytest.
"""
from __future__ import annotations

import socket as _socket
import ssl as _ssl

_AF_INET = getattr(_socket, "AF_INET", 2)
_AF_INET6 = getattr(_socket, "AF_INET6", 10)

_real_socket = _socket.socket
_installed = False


class NetworkBlocked(RuntimeError):
    """Raised whenever anything in the process tries to reach the network."""


def _message(what: str) -> str:
    return (f"{what} blocked: this build is local-only and makes no outbound "
            "connections. See health/guard.py.")


def _deny(what: str):
    def refuse(*args, **kwargs):
        raise NetworkBlocked(_message(what))
    return refuse


class GuardedSocket(_real_socket):
    """A socket that exists only for local IPC, never for the network."""

    def __init__(self, family=-1, type=-1, proto=-1, fileno=None):
        # fileno adoption (already-open local sockets) is not egress
        if fileno is None and family in (-1, _AF_INET, _AF_INET6):
            raise NetworkBlocked(
                _message(f"socket(family={family}) for internet address family"))
        super().__init__(family, type, proto, fileno)


def install() -> bool:
    """Block outbound networking. Returns True if this call installed it."""
    global _installed
    if _installed:
        return False
    _socket.socket = GuardedSocket
    if hasattr(_socket, "SocketType"):
        _socket.SocketType = GuardedSocket
    _socket.create_connection = _deny("create_connection")
    _socket.getaddrinfo = _deny("getaddrinfo (DNS)")
    _socket.gethostbyname = _deny("gethostbyname (DNS)")
    _socket.gethostbyname_ex = _deny("gethostbyname_ex (DNS)")
    _ssl.SSLContext.wrap_socket = _deny("TLS")
    _installed = True
    return True


def is_installed() -> bool:
    return _installed


def uninstall_for_tests() -> None:
    """Only the guard's own test suite needs this."""
    global _installed
    _socket.socket = _real_socket
    if hasattr(_socket, "SocketType"):
        _socket.SocketType = _real_socket
    _installed = False
