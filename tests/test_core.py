import sqlite3
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from health.db.connection import open_db
from health.domain import nutrition as dn
from health.domain.timeutil import parse_local, resolve
from health.services import maintenance, meds, records
from health.services import nutrition as ns

try:
    ZoneInfo("America/Chicago")
    HAS_TZ = True
except Exception:
    HAS_TZ = False

NUTRIENTS = {
    "energy_kcal": {"amt": 59, "unit": "kcal", "basis": "db", "ref": "FDC:170894@2026-10"},
    "protein_g": {"amt": 10.19, "unit": "g", "basis": "db", "ref": "FDC:170894@2026-10"},
    "sodium_mg": {"amt": 36, "unit": "mg", "basis": "db", "ref": "FDC:170894@2026-10"},
}


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "t.db")
    yield c
    c.close()


def yogurt(con):
    return ns.upsert_food(con, "Greek yogurt", source_code="FDC:170894",
                          source_version="2026-10", nutrients=NUTRIENTS,
                          servings=[{"label": "cup", "grams": 245}])


def sodium(con, day):
    t = ns.day_totals(con, day)
    rows = [n for n in t["nutrients"] if n["nutrient_code"] == "sodium_mg"]
    return round(rows[0]["total_amount"], 2) if rows else None


def test_schema_has_the_v2_tables(con):
    tables = {r[0] for r in con.execute(
        "select name from sqlite_master where type='table' and name not like 'sqlite_%'")}
    v1 = {"profile", "health_event", "provenance", "nutrient", "food", "meal_item",
          "substance", "regimen", "dose_event", "symptom_event", "measurement",
          "document"}
    v2 = {"condition", "procedure", "activity_session", "sleep_record"}
    assert v1 <= tables, v1 - tables
    assert v2 <= tables, v2 - tables
    assert len(tables) == 17, sorted(tables)


def test_snapshot_survives_catalog_correction(con):
    fid = yogurt(con)
    ns.log_meal(con, parse_local("2026-11-10 08:15"), "UTC",
                [{"food_id": fid, "quantity": 170, "unit": "g"}])
    assert sodium(con, "2026-11-10") == 61.2
    fixed = dict(NUTRIENTS)
    fixed["sodium_mg"] = dict(NUTRIENTS["sodium_mg"], amt=999)
    ns.upsert_food(con, "Greek yogurt", source_code="FDC:170894", source_version="2026-10",
                   nutrients=fixed, servings=[{"label": "cup", "grams": 245}], food_id=fid)
    assert sodium(con, "2026-11-10") == 61.2


def test_snapshot_is_immutable(con):
    fid = yogurt(con)
    ns.log_meal(con, parse_local("2026-11-10 08:15"), "UTC",
                [{"food_id": fid, "quantity": 100, "unit": "g"}])
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("update meal_item set quantity=250 where meal_item_id=1")


def test_unknown_portion_raises_instead_of_guessing(con):
    fid = ns.upsert_food(con, "Mystery stew", nutrients=NUTRIENTS)
    with pytest.raises(dn.IncompleteQuantity):
        ns.log_meal(con, parse_local("2026-11-10 12:00"), "UTC",
                    [{"food_id": fid, "quantity": 1, "unit": "cup"}])


def test_serving_weight_is_used(con):
    fid = yogurt(con)
    r = ns.log_meal(con, parse_local("2026-11-10 08:15"), "UTC",
                    [{"food_id": fid, "quantity": 1, "unit": "cup"}])
    grams = con.execute("select grams from meal_item where meal_item_id=?",
                        (r["item_ids"][0],)).fetchone()[0]
    assert round(grams, 1) == 245.0


def test_unit_mismatch_surfaced_not_summed(con):
    fid = ns.upsert_food(con, "Bad units",
                         nutrients={"sodium_mg": {"amt": 2, "unit": "g", "basis": "db"}})
    ns.log_meal(con, parse_local("2026-11-11 12:00"), "UTC",
                [{"food_id": fid, "quantity": 100, "unit": "g"}])
    t = ns.day_totals(con, "2026-11-11")
    assert not [n for n in t["nutrients"] if n["nutrient_code"] == "sodium_mg"]
    assert len(t["unit_mismatches"]) == 1


def test_regimen_history_is_dated(con):
    sid = meds.add_substance(con, "Lisinopril")
    meds.start_regimen(con, sid, dose_amount=10, dose_unit="mg", times=["08:00"],
                       starts_on="2026-01-01", tz_name="UTC")
    meds.start_regimen(con, sid, dose_amount=20, dose_unit="mg", times=["08:00", "20:00"],
                       starts_on="2026-06-01", change_reason="dose doubled", tz_name="UTC")
    assert meds.regimen_on(con, "2026-03-15")[0]["dose_amount"] == 10
    assert meds.regimen_on(con, "2026-09-01")[0]["dose_amount"] == 20
    assert con.execute("select count(*) from v_regimen_overlap").fetchone()[0] == 0


def test_schedule_materialisation_is_idempotent(con):
    sid = meds.add_substance(con, "X")
    meds.start_regimen(con, sid, dose_amount=5, dose_unit="mg", times=["08:00", "20:00"],
                       starts_on="2026-01-01", tz_name="UTC")
    first = meds.materialize_day(con, "2026-07-01")
    second = meds.materialize_day(con, "2026-07-01")
    assert len(first) == 2 and second == []
    assert con.execute("select count(*) from dose_event where scheduled_local_date='2026-07-01'"
                       ).fetchone()[0] == 2


def test_scheduled_is_never_inferred_as_taken(con):
    sid = meds.add_substance(con, "Y")
    rid = meds.start_regimen(con, sid, dose_amount=5, dose_unit="mg", times=["08:00"],
                             starts_on="2026-01-01", tz_name="UTC")
    meds.materialize_day(con, "2026-07-01")
    assert len(meds.pending(con)) == 1
    meds.log_dose(con, rid, parse_local("2026-07-01 08:05"), "UTC", status="taken",
                  scheduled_date="2026-07-01", scheduled_time="08:00")
    assert len(meds.pending(con)) == 0


def test_taken_without_timestamp_is_rejected(con):
    sid = meds.add_substance(con, "Z")
    rid = meds.start_regimen(con, sid, dose_amount=5, dose_unit="mg", times=["08:00"],
                             starts_on="2026-01-01", tz_name="UTC")
    con.execute("""insert into health_event (event_id,event_type,occurred_at_utc,
                   local_date,local_time) values (500,'dose','2026-07-02T08:00:00.000Z',
                   '2026-07-02','08:00')""")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("""insert into dose_event (event_id,regimen_id,scheduled_local_date,
                       scheduled_local_time,status) values (500,?,'2026-07-02','08:00','taken')""",
                    (rid,))


def test_ref_range_unit_cannot_differ(con):
    with pytest.raises(ValueError):
        records.add_measurement(con, "Creatinine", 1.24, "mg/dL",
                                parse_local("2026-11-02 09:00"), "UTC",
                                ref_low=0.6, ref_high=1.1, ref_unit="umol/L")


def test_unverified_lab_enters_review_queue(con):
    eid = records.add_measurement(con, "Creatinine", 1.24, "mg/dL",
                                  parse_local("2026-11-02 09:00"), "UTC",
                                  ref_low=0.6, ref_high=1.1, ref_text="0.60-1.10",
                                  ref_unit="mg/dL", abnormal_flag="H",
                                  verification_status="unverified")
    assert len(records.review_queue(con)) == 1
    mid = con.execute("select measurement_id from measurement where event_id=?",
                      (eid,)).fetchone()[0]
    records.set_verification(con, "measurement", mid, "confirmed")
    assert len(records.review_queue(con)) == 0
    assert con.execute("""select count(*) from provenance where record_table='measurement'
                          and change_type='verification'""").fetchone()[0] == 1


def test_document_import_is_idempotent(con, tmp_path):
    p = tmp_path / "lab.pdf"
    p.write_bytes(b"%PDF-1.4 not a real pdf")
    a = records.import_document(con, p, tmp_path / "store")
    b = records.import_document(con, p, tmp_path / "store")
    assert a["created"] is True
    assert b["created"] is False
    assert a["document_id"] == b["document_id"]


def test_backup_verifies_and_restores(con, tmp_path):
    fid = yogurt(con)
    ns.log_meal(con, parse_local("2026-11-10 08:15"), "UTC",
                [{"food_id": fid, "quantity": 100, "unit": "g"}])
    report = maintenance.backup(con, tmp_path / "b.db")
    assert report["ok"] and report["events"] == 1
    assert maintenance.restore(tmp_path / "b.db", tmp_path / "r.db")["ok"]
    # the backup is the source of a retry: restoring must not consume it
    assert (tmp_path / "b.db").exists()
    assert maintenance.verify(tmp_path / "b.db")["ok"]


def test_restore_over_an_existing_file_keeps_both(con, tmp_path):
    fid = yogurt(con)
    ns.log_meal(con, parse_local("2026-11-10 08:15"), "UTC",
                [{"food_id": fid, "quantity": 100, "unit": "g"}])
    maintenance.backup(con, tmp_path / "b.db")
    target = tmp_path / "live.db"
    target.write_bytes(b"not the backup")
    report = maintenance.restore(tmp_path / "b.db", target)
    assert report["ok"] and (tmp_path / "b.db").exists()
    assert maintenance.verify(target)["events"] == 1
    assert Path(report["previous_moved_to"]).read_bytes() == b"not the backup"


def test_hard_delete_is_blocked(con):
    con.execute("""insert into health_event (event_type,occurred_at_utc,local_date,local_time)
                   values ('note','2026-01-01T12:00:00.000Z','2026-01-01','12:00')""")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("delete from health_event where event_id=1")


@pytest.mark.skipif(not HAS_TZ, reason="tzdata unavailable")
def test_dst_edges_are_flagged():
    assert "nonexistent_local_time" in resolve(
        parse_local("2026-03-08 02:30"), "America/Chicago").warnings
    assert "ambiguous_local_time" in resolve(
        parse_local("2026-11-01 01:30"), "America/Chicago").warnings
