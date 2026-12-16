"""The local-only guarantee, enforced three ways.

1. Statically: no module may import a networking library.
2. Dynamically: the guard blocks inet sockets, DNS and TLS at runtime.
3. Behaviourally: the full workflow and the UI still work with all of it blocked.
"""
import ast
import socket
import ssl
from pathlib import Path

import pytest

from health import guard

PKG = Path(__file__).resolve().parents[1] / "health"

#: stdlib and third-party entry points that exist to reach the network
DENIED_MODULES = {
    "socket", "ssl", "http", "urllib", "urllib2", "urllib3", "ftplib",
    "smtplib", "poplib", "imaplib", "telnetlib", "xmlrpc", "requests",
    "httpx", "aiohttp", "websocket", "websockets", "paramiko", "pycurl",
}
DENIED_PREFIXES = ("PySide6.QtNetwork", "PySide6.QtWebEngine",
                   "PySide6.QtWebSockets", "PySide6.QtBluetooth",
                   "PySide6.QtNfc", "PySide6.QtRemoteObjects")
#: the guard itself is the single permitted place that touches socket/ssl
ALLOWED = {"health/guard.py"}


def modules_imported(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                found.add(a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                found.add(node.module)
                for a in node.names:
                    found.add(f"{node.module}.{a.name}")
    return found


def test_no_module_imports_a_networking_library():
    offenders = {}
    for path in PKG.rglob("*.py"):
        rel = path.relative_to(PKG.parent).as_posix()
        if rel in ALLOWED:
            continue
        for mod in modules_imported(path):
            root = mod.split(".")[0]
            if mod in DENIED_MODULES or root in DENIED_MODULES:
                offenders.setdefault(rel, set()).add(mod)
            elif mod.startswith(DENIED_PREFIXES):
                offenders.setdefault(rel, set()).add(mod)
    assert not offenders, f"network imports found: {offenders}"


def test_guard_is_installed_for_the_whole_suite(network_is_blocked):
    assert network_is_blocked is True
    assert guard.is_installed() is True


@pytest.mark.parametrize("family", [socket.AF_INET, socket.AF_INET6])
def test_internet_sockets_are_refused(family):
    with pytest.raises(guard.NetworkBlocked):
        socket.socket(family, socket.SOCK_STREAM)


def test_dns_is_refused():
    with pytest.raises(guard.NetworkBlocked):
        socket.getaddrinfo("example.com", 443)
    with pytest.raises(guard.NetworkBlocked):
        socket.gethostbyname("example.com")


def test_create_connection_is_refused():
    with pytest.raises(guard.NetworkBlocked):
        socket.create_connection(("1.1.1.1", 53), timeout=1)


def test_tls_wrapping_is_refused():
    ctx = ssl.create_default_context()
    with pytest.raises(guard.NetworkBlocked):
        ctx.wrap_socket(object())


def test_local_ipc_is_still_allowed():
    """AF_UNIX never leaves the machine; blocking it would break Qt portals."""
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("no AF_UNIX on this platform")
    a, b = socket.socketpair()
    try:
        a.send(b"local")
        assert b.recv(16) == b"local"
    finally:
        a.close()
        b.close()


def test_error_message_explains_the_policy():
    with pytest.raises(guard.NetworkBlocked) as exc:
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    assert "local-only" in str(exc.value)


def test_guard_is_idempotent():
    assert guard.install() is False      # already installed by conftest


def test_the_app_still_works_with_the_network_blocked(tmp_path):
    from health.db.connection import open_db
    from health.domain.timeutil import parse_local
    from health.reporting.pdf import health_summary_pdf
    from health.services import maintenance, search, vault
    from health.services import nutrition as ns

    con = open_db(tmp_path / "local.db")
    food = ns.upsert_food(con, "Oatmeal", nutrients={
        "energy_kcal": {"amt": 380, "unit": "kcal", "basis": "db"}})
    ns.log_meal(con, parse_local("2026-11-13 08:00"), "UTC",
                [{"food_id": food, "quantity": 100, "unit": "g"}],
                subtype="breakfast")
    assert search.search(con, "oat")
    assert maintenance.backup_on_quit(con, tmp_path / "b")["written"] is True
    key = vault.load_or_create_key(tmp_path / "id.key")
    assert vault.copy_offsite(con, tmp_path / "off", key=key)["ok"] is True
    assert Path(health_summary_pdf(con, tmp_path / "r.pdf",
                                   "2026-11-01", "2026-11-30")).stat().st_size > 0


def test_window_build_installs_the_guard(tmp_path):
    from PySide6.QtWidgets import QApplication
    from health.db.connection import open_db
    from health.ui.app import make_window, seed_demo

    app = QApplication.instance() or QApplication([])
    con = open_db(tmp_path / "ui.db")
    seed_demo(con)
    con.close()
    guard.uninstall_for_tests()
    try:
        assert guard.is_installed() is False
        win = make_window("light", tmp_path / "ui.db", backup_directory=None,
                          backup_on_close=False, backup_timer=False)
        assert guard.is_installed() is True
        app.processEvents()
        with pytest.raises(guard.NetworkBlocked):
            socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        win.close()
    finally:
        guard.install()
