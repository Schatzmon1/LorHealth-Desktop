from health.db.connection import open_db
from health.domain.timeutil import parse_local
from health.services import meds, records, undo
from health.services import nutrition as ns


def make(tmp_path):
    con = open_db(tmp_path / "u.db")
    food = ns.upsert_food(con, "Oatmeal",
                          nutrients={"energy_kcal": {"amt": 380, "unit": "kcal",
                                                     "basis": "db"}})
    return con, food


def test_undo_meal_removes_it_from_totals(tmp_path):
    con, food = make(tmp_path)
    r = ns.log_meal(con, parse_local("2026-11-13 08:00"), "UTC",
                    [{"food_id": food, "quantity": 100, "unit": "g"}])
    assert ns.day_totals(con, "2026-11-13")["meals_logged"] == 1
    action = undo.meal_undo(con, r["event_id"], "breakfast")
    message = action.run()
    assert "Removed breakfast" in message
    assert ns.day_totals(con, "2026-11-13")["meals_logged"] == 0


def test_undo_meal_keeps_items_and_records_provenance(tmp_path):
    con, food = make(tmp_path)
    r = ns.log_meal(con, parse_local("2026-11-13 08:00"), "UTC",
                    [{"food_id": food, "quantity": 100, "unit": "g"}])
    undo.meal_undo(con, r["event_id"], "breakfast").run()
    assert con.execute("select count(*) from meal_item").fetchone()[0] == 1
    row = con.execute("""select change_type, actor, note from provenance
                         where record_table='health_event' and record_id=?""",
                      (r["event_id"],)).fetchone()
    assert row["change_type"] == "deletion" and row["note"] == "undo"


def test_undo_is_not_repeatable(tmp_path):
    con, food = make(tmp_path)
    r = ns.log_meal(con, parse_local("2026-11-13 08:00"), "UTC",
                    [{"food_id": food, "quantity": 100, "unit": "g"}])
    action = undo.meal_undo(con, r["event_id"], "breakfast")
    action.run()
    assert "already" in action.run()


def test_undo_dose_restores_prior_status(tmp_path):
    con, _ = make(tmp_path)
    sid = meds.add_substance(con, "Amlodipine")
    rid = meds.start_regimen(con, sid, dose_amount=5, dose_unit="mg",
                             times=["08:00"], starts_on="2026-01-01", tz_name="UTC")
    meds.materialize_day(con, "2026-11-13")
    dose_id = con.execute("select dose_event_id from dose_event").fetchone()[0]
    prior = undo.snapshot_dose(con, dose_id)
    assert prior["status"] == "scheduled"

    meds.log_dose(con, rid, parse_local("2026-11-13 08:05"), "UTC", status="taken",
                  scheduled_date="2026-11-13", scheduled_time="08:00")
    assert con.execute("select status from dose_event").fetchone()[0] == "taken"

    message = undo.dose_undo(con, dose_id, prior, "08:00 dose").run()
    assert con.execute("select status from dose_event").fetchone()[0] == "scheduled"
    assert con.execute("select taken_at_utc from dose_event").fetchone()[0] is None
    assert "returned to" in message


def test_undo_dose_writes_a_correction_row(tmp_path):
    con, _ = make(tmp_path)
    sid = meds.add_substance(con, "X")
    rid = meds.start_regimen(con, sid, dose_amount=5, dose_unit="mg",
                             times=["08:00"], starts_on="2026-01-01", tz_name="UTC")
    meds.materialize_day(con, "2026-11-13")
    dose_id = con.execute("select dose_event_id from dose_event").fetchone()[0]
    prior = undo.snapshot_dose(con, dose_id)
    meds.log_dose(con, rid, parse_local("2026-11-13 08:05"), "UTC", status="skipped",
                  scheduled_date="2026-11-13", scheduled_time="08:00")
    undo.dose_undo(con, dose_id, prior, "08:00 dose").run()
    rows = con.execute("""select change_type, note from provenance
                          where record_table='dose_event' and record_id=?""",
                       (dose_id,)).fetchall()
    assert any(r["change_type"] == "correction" and r["note"] == "undo" for r in rows)
