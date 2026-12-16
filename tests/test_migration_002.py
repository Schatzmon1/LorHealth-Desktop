"""Migration 002 — additive to the spine, a table rebuild for provenance."""
import sqlite3
from datetime import datetime, timezone

import pytest

from health.db import connection as C
from health.db.connection import TARGET_VERSION, migrate, open_db, tx
from health.domain.timeutil import parse_utc
from health.services import clinical as CL


@pytest.fixture()
def con(tmp_path):
    c = open_db(tmp_path / "case.db")
    yield c
    c.close()


def _v1_database(path):
    """A database exactly as v1 shipped: base schema only, no migrations."""
    con = sqlite3.connect(str(path), isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(C.SCHEMA_PATH.read_text(encoding="utf-8"))
    con.execute("PRAGMA user_version = 1")
    con.execute("""insert into health_event (event_type,occurred_at_utc,local_date,
                   source_type,verification_status)
                   values ('meal','2026-11-01T12:00:00Z','2026-11-01','user_entered','confirmed')""")
    con.execute("""insert into provenance (record_table,record_id,field,change_type,
                   source_type,actor) values
                   ('health_event',1,'*','origin','user_entered','local_user'),
                   ('profile',1,'*','origin','migration','migration')""")
    con.close()


def test_fresh_database_lands_on_the_target_version(tmp_path):
    con = open_db(tmp_path / "new.db")
    assert C.current_version(con) == TARGET_VERSION
    names = {r[0] for r in con.execute(
        "select name from sqlite_master where type='table'")}
    assert {"condition", "procedure", "activity_session", "sleep_record"} <= names
    con.close()


def test_upgrading_keeps_every_existing_row(tmp_path):
    db = tmp_path / "old.db"
    _v1_database(db)
    con = open_db(db)
    assert C.current_version(con) == TARGET_VERSION
    assert con.execute("select count(*) from health_event").fetchone()[0] == 1
    prov = con.execute("select record_table, actor from provenance order by provenance_id").fetchall()
    assert [tuple(r) for r in prov] == [("health_event", "local_user"),
                                        ("profile", "migration")]
    con.close()


def test_the_migration_leaves_a_pre_upgrade_copy(tmp_path):
    db = tmp_path / "old.db"
    _v1_database(db)
    con = open_db(db)
    con.close()
    copies = list(tmp_path.glob("*.pre-v1.bak"))
    assert len(copies) == 1
    old = sqlite3.connect(str(copies[0]))
    assert old.execute("pragma user_version").fetchone()[0] == 1
    assert old.execute("select count(*) from health_event").fetchone()[0] == 1
    old.close()


def test_provenance_accepts_the_new_record_tables_and_still_rejects_junk(con):
    with tx(con):
        con.execute("""insert into provenance (record_table,record_id,field,
                       change_type,source_type) values
                       ('condition',1,'*','origin','user_entered')""")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("""insert into provenance (record_table,record_id,field,
                       change_type,source_type) values
                       ('made_up_table',1,'*','origin','user_entered')""")


def test_provenance_stays_append_only_after_the_rebuild(con):
    with tx(con):
        cur = con.execute("""insert into provenance (record_table,record_id,field,
                             change_type,source_type) values
                             ('condition',1,'*','origin','user_entered')""")
        pid = int(cur.lastrowid)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        con.execute("update provenance set actor='someone' where provenance_id=?", (pid,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        con.execute("delete from provenance where provenance_id=?", (pid,))


def test_current_provenance_view_survives_the_rebuild(con):
    with tx(con):
        con.execute("""insert into provenance (record_table,record_id,field,
                       change_type,source_type,value_after_json)
                       values ('condition',1,'status','correction','user_entered','"resolved"')""")
    rows = con.execute("""select field, value_after_json from v_current_provenance
                          where record_table='condition' and record_id=1""").fetchall()
    assert len(rows) == 1
    assert rows[0]["value_after_json"] == '"resolved"'


# -- the new domains ---------------------------------------------------------
def test_a_condition_without_an_onset_date_is_allowed_and_stays_datable(con):
    cid = CL.add_condition(con, "Hypertension", onset=None, provider="Dr. Ruiz")
    row = [r for r in CL.conditions(con) if r["condition_id"] == cid][0]
    assert row["event_id"] is None
    assert row["onset_date"] is None           # absent, not invented
    assert row["onset_precision"] == "unknown"


def test_a_procedure_hangs_off_a_clinical_fact_event(con):
    pid = CL.add_procedure(con, "Colonoscopy", __import__("datetime").datetime(2025, 4, 8, 9, 0),
                           category="endoscopy", facility="Lakeview", findings="2 polyps removed")
    types = con.execute("select event_type, event_subtype from health_event where event_id="
                        "(select event_id from procedure where procedure_id=?)", (pid,)).fetchone()
    assert types["event_type"] == "clinical_fact"
    assert "Colonoscopy" in [r["name"] for r in CL.procedures(con)]
    assert CL.last_procedure(con, "endoscopy")["local_date"] == "2025-04-08"


def test_a_detail_row_cannot_attach_to_the_wrong_event_type(con):
    with tx(con):
        cur = con.execute("""insert into health_event (event_type,occurred_at_utc,
                             local_date,source_type,verification_status)
                             values ('meal','2026-11-01T12:00:00Z','2026-11-01',
                                     'user_entered','confirmed')""")
        meal_event = int(cur.lastrowid)
    with pytest.raises(sqlite3.IntegrityError, match="event_type = activity"):
        con.execute("""insert into activity_session (event_id,activity_type)
                       values (?, 'walking')""", (meal_event,))


def test_energy_without_a_source_is_refused(con):
    import datetime
    eid = CL.log_activity(con, "walking", datetime.datetime(2026, 11, 13, 7, 30),
                          minutes=30)
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("""insert into activity_session (event_id,activity_type,energy_kcal)
                       values (?, 'running', 400)""", (eid,))


def test_activity_minutes_are_summed_only_where_recorded(con):
    import datetime
    CL.log_activity(con, "walking", datetime.datetime(2026, 11, 13, 7, 30), minutes=30)
    CL.log_activity(con, "cycling", datetime.datetime(2026, 11, 13, 17, 0))   # no duration
    row = [r for r in CL.activity_days(con) if r["local_date"] == "2026-11-13"][0]
    assert row["sessions"] == 2
    assert row["sessions_with_duration"] == 1
    assert row["minutes_recorded"] == 30       # the unknown session adds nothing


def test_sleep_lands_on_the_wake_date_and_keeps_the_bed_time(con):
    import datetime
    CL.log_sleep(con, datetime.datetime(2026, 11, 12, 23, 10),
                 datetime.datetime(2026, 11, 13, 6, 40),
                 minutes_asleep=405, minutes_in_bed=450, quality=3, awakenings=2)
    night = CL.sleep_nights(con)[0]
    assert night["wake_date"] == "2026-11-13"    # the morning it belongs to
    # 23:10 CST is 05:10Z the following day — compared as instants, not as a
    # string prefix, so a formatting change cannot fake this passing
    assert parse_utc(night["bed_utc"]) == parse_utc("2026-11-13T05:10:00Z")
    assert parse_utc(night["wake_utc"]) == parse_utc("2026-11-13T12:40:00Z")
    assert night["minutes_asleep"] == 405


def test_asleep_cannot_exceed_time_in_bed(con):
    import datetime
    with pytest.raises(sqlite3.IntegrityError):
        CL.log_sleep(con, datetime.datetime(2026, 11, 12, 23, 0),
                     datetime.datetime(2026, 11, 13, 7, 0),
                     minutes_asleep=500, minutes_in_bed=400)


def test_a_sleep_record_cannot_end_before_it_starts(con):
    import datetime
    with pytest.raises(ValueError, match="wake time must be after bedtime"):
        CL.log_sleep(con, datetime.datetime(2026, 11, 13, 7, 0),
                     datetime.datetime(2026, 11, 12, 23, 0))


def test_new_domains_are_soft_deleted_only(con):
    import datetime
    pid = CL.add_procedure(con, "MRI lumbar", datetime.datetime(2026, 8, 1, 10, 0),
                           category="imaging")
    with pytest.raises(sqlite3.IntegrityError, match="deleted_at_utc"):
        con.execute("delete from procedure where procedure_id=?", (pid,))
    with tx(con):
        con.execute("update procedure set deleted_at_utc='2026-08-02T00:00:00Z' "
                    "where procedure_id=?", (pid,))
    assert CL.procedures(con) == []


def test_new_events_appear_on_the_timeline_view(con):
    import datetime
    CL.log_activity(con, "walking", datetime.datetime(2026, 11, 13, 7, 30), minutes=30)
    kinds = {r[0] for r in con.execute(
        "select distinct event_type from v_timeline where local_date='2026-11-13'")}
    assert "activity" in kinds
