"""Strict locality, enforced at runtime instead of promised in a README.

Every test here blocks socket creation outright. If any code path in the
package opens a connection, it raises and the test fails — including code
paths added later, which is the point: the guarantee cannot rot silently.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import socket
import ssl
import sys
from pathlib import Path

import pytest

from health.db.connection import open_db
from health.domain import parser as P
from health.domain.timeutil import parse_local
from health.services import maintenance, meds, records, search, vault
from health.services import nutrition as ns


class EgressBlocked(RuntimeError):
    pass


@pytest.fixture
def no_network(monkeypatch):
    """Any attempt to reach the network raises, loudly."""
    def deny(*a, **kw):
        raise EgressBlocked("network access attempted — this build must stay local")

    monkeypatch.setattr(socket, "socket", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)
    # ssl.wrap_socket was removed in Python 3.12; SSLContext is the live path
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", deny, raising=False)
    for name in ("http", "urllib.request", "requests", "httpx", "aiohttp"):
        monkeypatch.setitem(sys.modules, name, None)  # import of these would fail
    return True


def seeded(tmp_path):
    con = open_db(tmp_path / "local.db")
    food = ns.upsert_food(con, "Oatmeal, cooked", source_code="FDC:173944",
                          nutrients={"energy_kcal": {"amt": 71, "unit": "kcal",
                                                     "basis": "db"},
                                     "sodium_mg": {"amt": 4, "unit": "mg",
                                                   "basis": "db"}})
    ns.log_meal(con, parse_local("2026-11-13 08:15"), "UTC",
                [{"food_id": food, "quantity": 100, "unit": "g"}],
                subtype="breakfast")
    return con, food


def test_full_workflow_without_network(tmp_path, no_network):
    con, food = seeded(tmp_path)

    # parse, log, total
    index = P.FoodIndex.load(con)
    assert P.parse("oatmeal 100 g for breakfast", index).items
    ns.log_meal(con, parse_local("2026-11-13 12:30"), "UTC",
                [{"food_id": food, "quantity": 150, "unit": "g"}], subtype="lunch")
    totals = ns.day_totals(con, "2026-11-13")
    assert totals["meals_logged"] == 2

    # medications and symptoms
    sid = meds.add_substance(con, "Amlodipine")
    meds.start_regimen(con, sid, dose_amount=5, dose_unit="mg", times=["08:00"],
                       starts_on="2026-01-01", tz_name="UTC")
    meds.materialize_day(con, "2026-11-13")
    records.log_symptom(con, "Headache", parse_local("2026-11-13 14:00"), "UTC",
                        severity=5, category="headache")

    # search, backup, encrypted off-machine copy, PDF
    assert search.search(con, "oat")
    assert maintenance.backup_on_quit(con, tmp_path / "b")["written"] is True
    key = vault.load_or_create_key(tmp_path / "id.key")
    off = vault.copy_offsite(con, tmp_path / "offsite", key=key)
    assert off["written"] is True and off["ok"] is True

    from health.reporting.pdf import health_summary_pdf
    pdf = health_summary_pdf(con, tmp_path / "r.pdf", "2026-11-01", "2026-11-30")
    assert Path(pdf).stat().st_size > 0


def test_ui_builds_without_network(tmp_path, no_network):
    from PySide6.QtWidgets import QApplication
    from health.ui.app import do_backup, make_window, open_search, seed_demo
    app = QApplication.instance() or QApplication([])
    db = tmp_path / "ui.db"
    con = open_db(db)
    seed_demo(con)
    con.close()
    win = make_window("light", db, backup_directory=tmp_path / "b",
                      backup_on_close=False, backup_timer=False)
    app.processEvents()
    assert win.model.meals_logged >= 1
    do_backup(win, manual=True)
    pal = open_search(win)
    pal.input.setText("oat")
    app.processEvents()
    assert pal.rows
    win.close()


def test_the_block_actually_works(no_network):
    """Guard against a vacuous test: the blocker must reject a real attempt."""
    with pytest.raises(EgressBlocked):
        socket.create_connection(("example.com", 80))
    with pytest.raises(EgressBlocked):
        socket.socket()
