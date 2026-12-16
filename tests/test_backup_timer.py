import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time
from pathlib import Path

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.domain.timeutil import parse_local
from health.services import maintenance
from health.services import nutrition as ns
from health.ui.backup_timer import BackupTimer, status_line


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def seeded(tmp_path, name="t.db"):
    con = open_db(tmp_path / name)
    food = ns.upsert_food(con, "Oatmeal",
                          nutrients={"energy_kcal": {"amt": 380, "unit": "kcal",
                                                     "basis": "db"}})
    ns.log_meal(con, parse_local("2026-11-13 08:00"), "UTC",
                [{"food_id": food, "quantity": 100, "unit": "g"}])
    return con, food, tmp_path / "backups"


def add_meal(con, food):
    ns.log_meal(con, parse_local("2026-11-13 12:30"), "UTC",
                [{"food_id": food, "quantity": 150, "unit": "g"}])


def test_first_checkpoint_writes_and_verifies(app, tmp_path):
    con, _, d = seeded(tmp_path)
    t = BackupTimer(con, d)
    r = t.checkpoint()
    assert r["written"] is True
    assert r["report"]["integrity"] == "ok" and r["report"]["ok"] is True
    assert Path(r["path"]).is_file()
    assert "integrity ok" in r["message"]
    assert t.writes == 1


def test_unchanged_database_writes_nothing(app, tmp_path):
    con, _, d = seeded(tmp_path)
    t = BackupTimer(con, d, min_minutes=0)
    assert t.checkpoint()["written"] is True
    second = t.checkpoint()
    assert second["written"] is False
    assert second["reason"] == "unchanged"
    assert len(maintenance.backups(d)) == 1


def test_change_then_too_soon_then_forced(app, tmp_path):
    con, food, d = seeded(tmp_path)
    t = BackupTimer(con, d, min_minutes=60)
    assert t.checkpoint()["written"] is True

    add_meal(con, food)                      # real new write
    blocked = t.checkpoint()
    assert blocked["written"] is False and blocked["reason"] == "too_soon"
    assert len(maintenance.backups(d)) == 1

    forced = t.checkpoint(force=True)        # explicit request ignores the window
    assert forced["written"] is True
    assert len(maintenance.backups(d)) == 2


def test_empty_database_is_skipped(app, tmp_path):
    con = open_db(tmp_path / "empty.db")
    d = tmp_path / "backups"
    t = BackupTimer(con, d)
    r = t.checkpoint()
    assert r["written"] is False and r["reason"] == "empty"
    assert not d.exists()
    assert "nothing to back up" in status_line(r)


def test_open_transaction_defers_instead_of_failing(app, tmp_path):
    con, _, d = seeded(tmp_path)
    t = BackupTimer(con, d, min_minutes=0)
    con.execute("begin")
    try:
        r = t.checkpoint()
        assert r["written"] is False and r["reason"] == "transaction"
        assert "deferred" in status_line(r).lower()
    finally:
        con.rollback()
    after = t.checkpoint()                   # and it recovers by itself
    assert after["written"] is True


def test_prune_bounds_the_directory(app, tmp_path):
    con, food, d = seeded(tmp_path)
    t = BackupTimer(con, d, min_minutes=0, keep=3)
    for i in range(6):
        add_meal(con, food)
        r = t.checkpoint(force=True)
        assert r["written"] is True
    assert len(maintenance.backups(d)) == 3


def test_timer_actually_fires_and_writes(app, tmp_path):
    con, _, d = seeded(tmp_path)
    t = BackupTimer(con, d, tick_ms=50, min_minutes=0)
    seen = []
    t.written.connect(seen.append)
    t.start()
    deadline = time.time() + 3
    while not seen and time.time() < deadline:
        QTest.qWait(50)
    t.stop()
    assert seen, "the QTimer never fired — it would never back anything up"
    assert Path(seen[0]["path"]).is_file()
    assert t.running is False


def test_stop_prevents_further_writes(app, tmp_path):
    con, food, d = seeded(tmp_path)
    t = BackupTimer(con, d, tick_ms=30, min_minutes=0)
    t.start()
    QTest.qWait(120)
    t.stop()
    count = len(maintenance.backups(d))
    for i in range(3):
        add_meal(con, food)
    QTest.qWait(150)
    assert len(maintenance.backups(d)) == count


def test_failure_is_reported_not_swallowed(app, tmp_path):
    con, _, d = seeded(tmp_path)
    t = BackupTimer(con, d)
    failures = []
    t.failed.connect(failures.append)
    real = maintenance.checkpoint
    def boom(*a, **kw):
        raise OSError("disk on fire")
    maintenance.checkpoint = boom
    try:
        r = t.checkpoint()
    finally:
        maintenance.checkpoint = real
    assert r["written"] is False and r["reason"] == "failed"
    assert failures and "disk on fire" in failures[0]["error"]


def test_background_backup_never_erases_a_live_undo(app, tmp_path, monkeypatch):
    """The timer must not overwrite the only route back from a mistaken save."""
    from health.ui import app as appmod
    db = tmp_path / "ui.db"
    con = open_db(db)
    appmod.seed_demo(con)
    con.close()
    win = appmod.make_window("light", db, backup_directory=tmp_path / "backups",
                             backup_on_close=False, backup_tick_ms=1000)

    class FakeAction:
        label = "Undo breakfast"
        seconds = 10
        def run(self):
            return "Removed breakfast"

    win.status.offer_undo(FakeAction())
    win.backup_timer.written.emit({"written": True, "message": "Backup written",
                                   "reason": "timer"})
    assert win.status.pending_undo is True
    # the undo offer survives; the backup toast did not overwrite it
    assert win.status.message.text() == "breakfast saved"
    assert win.status.undo_btn.isVisible() or win.status.undo_btn.text()
    win.close()
