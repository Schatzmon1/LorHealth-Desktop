import time
from pathlib import Path

from health.db.connection import open_db
from health.domain.timeutil import parse_local
from health.services import maintenance
from health.services import nutrition as ns


def seeded(tmp_path):
    con = open_db(tmp_path / "b.db")
    food = ns.upsert_food(con, "Oatmeal",
                          nutrients={"energy_kcal": {"amt": 380, "unit": "kcal",
                                                     "basis": "db"}})
    ns.log_meal(con, parse_local("2026-11-13 08:00"), "UTC",
                [{"food_id": food, "quantity": 100, "unit": "g"}])
    return con, tmp_path / "backups"


def test_quit_writes_a_verified_snapshot(tmp_path):
    con, d = seeded(tmp_path)
    r = maintenance.backup_on_quit(con, d)
    assert r["written"] is True
    assert r["report"]["ok"] is True
    assert r["report"]["integrity"] == "ok"
    assert r["report"]["events"] >= 1
    assert Path(r["path"]).is_file() and Path(r["path"]).stat().st_size > 0
    assert "integrity ok" in r["message"]


def test_second_quit_does_not_duplicate_today(tmp_path):
    con, d = seeded(tmp_path)
    first = maintenance.backup_on_quit(con, d)
    second = maintenance.backup_on_quit(con, d)
    assert first["written"] is True
    assert second["written"] is False and second["reason"] == "recent"
    assert len(maintenance.backups(d)) == 1


def test_empty_database_writes_nothing(tmp_path):
    con = open_db(tmp_path / "empty.db")
    r = maintenance.backup_on_quit(con, tmp_path / "backups")
    assert r["written"] is False and r["reason"] == "empty"
    assert not (tmp_path / "backups").exists()


def test_stale_backup_is_replaced(tmp_path):
    con, d = seeded(tmp_path)
    old = maintenance.backup_on_quit(con, d)
    stamp = time.time() - 3 * 86400          # pretend it is three days old
    Path(old["path"]).touch()
    import os
    os.utime(old["path"], (stamp, stamp))
    fresh = maintenance.backup_on_quit(con, d)
    assert fresh["written"] is True
    assert fresh["path"] != old["path"]


def test_never_overwrites_an_existing_snapshot(tmp_path):
    con, d = seeded(tmp_path)
    r = maintenance.backup_on_quit(con, d)
    dest = Path(r["path"])
    before = dest.read_bytes()
    try:
        maintenance.backup(con, dest)
    except FileExistsError:
        pass
    else:
        raise AssertionError("backup() overwrote an existing snapshot")
    assert dest.read_bytes() == before


def test_prune_keeps_newest(tmp_path):
    d = tmp_path / "backups"
    d.mkdir()
    names = [f"health-2026-11-{i:02d}T080000.db" for i in range(1, 6)]
    for n in names:
        (d / n).write_bytes(b"x")
    removed = maintenance.prune(d, keep=2)
    left = [p.name for p in maintenance.backups(d)]
    assert left == names[-2:]
    assert len(removed) == 3


def test_age_text_reads_the_real_directory(tmp_path):
    d = tmp_path / "backups"
    assert maintenance.backup_age_text(d) == "No backup yet"
    d.mkdir()
    (d / "health-2026-11-14T071800.db").write_bytes(b"x")
    assert maintenance.backup_age_text(d) == "Backup today"
