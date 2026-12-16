"""Regression tests for the November 2026 adversarial review.

Each test is one repro from health-review/repros, turned into an assertion of
the behaviour that should have held. Numbers refer to the review doc.
"""
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from health.db.connection import TARGET_VERSION, open_db, tx
from health.domain.timeutil import parse_local, resolve, stamp_at
from health.services import clinical as CL
from health.services import corrections as C
from health.services import meds as M
from health.services import nutrition as N
from health.services import records as R
from health.reporting import pdf as PDF
from health.reporting import report as REP

TZ = "America/Chicago"


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "health.db")
    c.execute("insert or ignore into profile (profile_id) values (1)")
    yield c
    c.close()


def _total(con, day, code="sodium_mg"):
    r = con.execute("select total_amount from v_daily_nutrient_totals where local_date=? "
                    "and nutrient_code=?", (day, code)).fetchone()
    return None if r is None else r[0]


def _dose_setup(con, day, times, starts="2026-01-01"):
    sid = M.add_substance(con, "Amlodipine")
    rid = M.start_regimen(con, sid, dose_amount=5, dose_unit="mg", times=times,
                          tz_name=TZ, starts_on=starts)
    M.materialize_day(con, day)
    return rid, [r[0] for r in con.execute("select dose_event_id from dose_event order by 1")]


def _dose(con, did):
    return tuple(con.execute("select status, scheduled_at_utc, taken_at_utc from dose_event "
                             "where dose_event_id=?", (did,)).fetchone())


# --- #2 DST fall-back --------------------------------------------------------
def test_instant_in_repeated_hour_keeps_its_real_offset():
    s = stamp_at(datetime(2026, 11, 1, 7, 15, tzinfo=timezone.utc), TZ)
    assert s.occurred_at_utc == "2026-11-01T07:15:00.000Z"
    assert s.tz_offset_minutes == -360
    assert "ambiguous_local_time" in s.warnings


def test_typed_wall_clock_in_repeated_hour_still_means_first_pass():
    s = resolve(parse_local("2026-11-01 01:15"), TZ)
    assert s.occurred_at_utc == "2026-11-01T06:15:00.000Z"


def test_second_pass_confirmation_is_late_and_stored_at_the_true_instant(con):
    _rid, (did,) = _dose_setup(con, "2026-11-01", ["01:30"])
    M.confirm_dose(con, did, when=datetime(2026, 11, 1, 7, 15, tzinfo=timezone.utc))
    assert _dose(con, did) == ("taken_late", "2026-11-01T06:30:00.000Z",
                               "2026-11-01T07:15:00.000Z")


@pytest.mark.skipif(not hasattr(__import__("time"), "tzset"),
                    reason="needs time.tzset to change the process time zone (POSIX only)")
def test_confirm_without_when_uses_now_not_the_machine_wall_clock(con, monkeypatch):
    import os, time
    monkeypatch.setenv("TZ", "Asia/Tokyo"); time.tzset()
    try:
        _rid, (did,) = _dose_setup(con, "2026-11-14", ["08:00"])
        before = datetime.now(timezone.utc)
        M.confirm_dose(con, did)
        taken = datetime.fromisoformat(_dose(con, did)[2].replace("Z", "+00:00"))
        assert abs((taken - before).total_seconds()) < 5
    finally:
        monkeypatch.setenv("TZ", "UTC"); time.tzset()


def test_schedule_zone_wins_over_caller_zone(con):
    sid = M.add_substance(con, "X")
    M.start_regimen(con, sid, dose_amount=1, dose_unit="mg", times=["08:00"],
                    tz_name="Asia/Tokyo", starts_on="2026-01-01")
    M.materialize_day(con, "2026-11-14")
    did = con.execute("select dose_event_id from dose_event").fetchone()[0]
    M.confirm_dose(con, did, when=datetime(2026, 11, 14, 7, 30), tz_name=TZ)  # 07:30 Tokyo
    assert _dose(con, did)[0] == "taken"


# --- #13 dose history ---------------------------------------------------------
def test_reanswering_a_dose_records_a_correction_with_the_old_value(con):
    _rid, (did,) = _dose_setup(con, "2026-11-14", ["08:00"])
    M.confirm_dose(con, did, when=datetime(2026, 11, 14, 8, 0))
    M.confirm_dose(con, did, when=datetime(2026, 11, 14, 11, 0))
    rows = con.execute("select change_type, value_before_json from provenance "
                       "where record_table='dose_event' order by provenance_id").fetchall()
    assert [r[0] for r in rows] == ["origin", "correction"]
    assert "14T14:00:00" in rows[1][1]


# --- #12 PRN by local day -------------------------------------------------------
def test_prn_dose_is_filed_under_its_local_day(con):
    sid = M.add_substance(con, "Ibuprofen", kind="otc")
    rid = M.start_regimen(con, sid, schedule_kind="prn", prn_instructions="1 tab",
                          starts_on="2026-01-01")
    M.log_dose(con, rid, parse_local("2026-11-14 20:00"), TZ, status="taken")
    assert len(M.prn_doses(con, "2026-11-14")) == 1
    assert len(M.prn_doses(con, "2026-11-15")) == 0


# --- #15 regimen changes ----------------------------------------------------------
def test_dose_change_withdraws_the_old_regimens_future_slots(con):
    sid = M.add_substance(con, "Lisinopril")
    M.start_regimen(con, sid, dose_amount=10, dose_unit="mg", times=["08:00"],
                    starts_on="2026-11-01")
    M.materialize_day(con, "2026-11-15")
    M.start_regimen(con, sid, dose_amount=20, dose_unit="mg", times=["08:00"],
                    starts_on="2026-11-15", change_reason="dose increased")
    M.materialize_day(con, "2026-11-15")
    board = [(r["dose_amount"], r["status"]) for r in M.board(con, "2026-11-15")]
    assert board == [(20.0, "scheduled")]
    assert M.due_counts(con, "2026-11-15")["due"] == 1
    assert len(M.pending(con, "2026-11-15")) == 1


def test_answered_slots_survive_a_regimen_change(con):
    sid = M.add_substance(con, "Lisinopril")
    M.start_regimen(con, sid, dose_amount=10, dose_unit="mg", times=["08:00"],
                    starts_on="2026-11-01")
    M.materialize_day(con, "2026-11-15")
    did = con.execute("select dose_event_id from dose_event").fetchone()[0]
    M.confirm_dose(con, did, when=datetime(2026, 11, 15, 8, 0))
    M.start_regimen(con, sid, dose_amount=20, dose_unit="mg", times=["08:00"],
                    starts_on="2026-11-15")
    assert any(r["status"] == "taken" for r in M.board(con, "2026-11-15"))


def test_paused_substance_does_not_materialise(con):
    sid = M.add_substance(con, "Metformin", status="paused")
    M.start_regimen(con, sid, dose_amount=500, dose_unit="mg", times=["08:00"],
                    starts_on="2026-11-01")
    assert M.materialize_day(con, "2026-11-14") == []


# --- #4 / #9 snapshot ---------------------------------------------------------------
def test_serving_basis_food_logged_in_grams_uses_the_serving_weight(con):
    fid = N.upsert_food(con, "Bar", basis_amount=1, basis_unit="serving",
                        nutrients={"sodium_mg": {"amt": 200, "unit": "mg"}},
                        servings=[{"label": "1 bar", "grams": 40}])
    N.log_meal(con, parse_local("2026-11-10 12:00"), TZ,
               [{"food_id": fid, "quantity": 40, "unit": "g"}])
    N.log_meal(con, parse_local("2026-11-11 12:00"), TZ,
               [{"food_id": fid, "quantity": 2, "unit": "serving"}])
    assert _total(con, "2026-11-10") == 200
    assert _total(con, "2026-11-11") == 400


def test_serving_basis_without_a_weight_refuses_grams(con):
    from health.domain.nutrition import IncompleteQuantity
    fid = N.upsert_food(con, "Bar", basis_amount=1, basis_unit="serving",
                        nutrients={"sodium_mg": {"amt": 200, "unit": "mg"}})
    with pytest.raises(IncompleteQuantity):
        N.log_meal(con, parse_local("2026-11-10 12:00"), TZ,
                   [{"food_id": fid, "quantity": 40, "unit": "g"}])


def test_a_nutrient_with_no_amount_stays_missing(con):
    fid = N.upsert_food(con, "Label", nutrients={"potassium_mg": {"unit": "mg"},
                                                 "sodium_mg": {"amt": 50, "unit": "mg"}})
    N.log_meal(con, parse_local("2026-11-10 12:00"), TZ,
               [{"food_id": fid, "quantity": 100, "unit": "g"}])
    assert _total(con, "2026-11-10", "potassium_mg") is None
    assert _total(con, "2026-11-10", "sodium_mg") == 50


# --- #6 corrections ----------------------------------------------------------------
def test_correction_scales_the_logged_snapshot_not_the_current_catalog(con):
    fid = N.upsert_food(con, "Soup", nutrients={"sodium_mg": {"amt": 100, "unit": "mg"}})
    m = N.log_meal(con, parse_local("2026-11-10 12:00"), TZ,
                   [{"food_id": fid, "quantity": 100, "unit": "g"}])
    N.upsert_food(con, "Soup", food_id=fid, nutrients={"sodium_mg": {"amt": 1000, "unit": "mg"}})
    C.replace_item(con, m["item_ids"][0], quantity=150, unit="g")
    assert _total(con, "2026-11-10") == 150


def test_correction_works_after_the_food_left_the_catalog(con):
    fid = N.upsert_food(con, "Soup", nutrients={"sodium_mg": {"amt": 100, "unit": "mg"}})
    m = N.log_meal(con, parse_local("2026-11-10 12:00"), TZ,
                   [{"food_id": fid, "quantity": 100, "unit": "g"}])
    con.execute("update meal_item set food_id=null")
    C.replace_item(con, m["item_ids"][0], quantity=50, unit="g")
    assert _total(con, "2026-11-10") == 50


# --- #7 atomic edit -----------------------------------------------------------------
def test_a_refused_line_saves_nothing_from_the_edit_sheet(con):
    a = N.upsert_food(con, "Rice", nutrients={"energy_kcal": {"amt": 130, "unit": "kcal"}})
    b = N.upsert_food(con, "Chicken", nutrients={"energy_kcal": {"amt": 165, "unit": "kcal"}})
    m = N.log_meal(con, parse_local("2026-11-10 12:00"), TZ,
                   [{"food_id": a, "quantity": 100, "unit": "g"},
                    {"food_id": b, "quantity": 100, "unit": "g"}])

    class Win:  # the parts of the window _apply_edit touches
        pass
    win = Win(); win.con = con
    from health.ui import app as A
    payload = {"changed": [(m["item_ids"][0], 300, "g"), (m["item_ids"][1], 1, "cup")]}
    with pytest.raises(Exception):
        A._apply_edit(win, m["event_id"], payload)
    assert _total(con, "2026-11-10", "energy_kcal") == 295


# --- #18 event edits ----------------------------------------------------------------
def test_moving_a_meal_across_dst_updates_its_offset(con):
    fid = N.upsert_food(con, "Soup", nutrients={})
    m = N.log_meal(con, parse_local("2026-11-10 09:00"), TZ,
                   [{"food_id": fid, "quantity": 1, "unit": "g"}])
    C.update_event(con, m["event_id"], local_date="2026-10-20")
    row = con.execute("select occurred_at_utc, tz_offset_minutes from health_event "
                      "where event_id=?", (m["event_id"],)).fetchone()
    assert tuple(row) == ("2026-10-20T14:00:00.000Z", -300)


def test_sleep_and_dose_dates_are_not_moved_from_the_generic_editor(con):
    eid = CL.log_sleep(con, parse_local("2026-11-09 23:00"), parse_local("2026-11-10 07:00"), TZ)
    with pytest.raises(ValueError):
        C.update_event(con, eid, local_date="2026-11-11")


def test_editing_an_event_without_a_clock_time_does_not_crash(con):
    con.execute("insert into health_event(event_type,occurred_at_utc,local_date,tz_name) "
                "values('note','2026-11-10T12:00:00.000Z','2026-11-10','America/Chicago')")
    assert "local_date" in C.update_event(con, 1, local_date="2026-11-11")["changed"]


# --- #3 nothing counts before confirmation -------------------------------------------
def test_unverified_and_rejected_meal_items_are_not_totalled(con):
    fid = N.upsert_food(con, "Soup", nutrients={"sodium_mg": {"amt": 100, "unit": "mg"}})
    m = N.log_meal(con, parse_local("2026-11-10 12:00"), TZ,
                   [{"food_id": fid, "quantity": 100, "unit": "g"}])
    con.execute("update meal_item set verification_status='unverified'")
    assert _total(con, "2026-11-10") is None
    R.set_verification(con, "meal_item", m["item_ids"][0], "confirmed")
    assert _total(con, "2026-11-10") == 100
    R.set_verification(con, "meal_item", m["item_ids"][0], "rejected")
    assert _total(con, "2026-11-10") is None


def test_rejected_records_are_not_printed(con, tmp_path):
    from pypdf import PdfReader
    cid = CL.add_condition(con, "Chronic kidney disease stage 4", onset=date(2025, 1, 1),
                           verification_status="unverified")
    pid = CL.add_procedure(con, "Nephrectomy", parse_local("2026-11-09 10:00"), TZ,
                           category="surgery", verification_status="unverified")
    CL.add_condition(con, "Hypertension pending", verification_status="unverified")
    aeid = CL.log_activity(con, "run", parse_local("2026-11-10 07:00"), TZ, minutes=300,
                           source="device")
    con.execute("update health_event set verification_status='unverified' where event_id=?",
                (aeid,))
    aid = con.execute("select activity_id from activity_session").fetchone()[0]
    for t, i in [("condition", cid), ("procedure", pid), ("activity_session", aid)]:
        R.set_verification(con, t, i, "rejected")
    out = tmp_path / "r.pdf"
    PDF.health_summary_pdf(con, out, "2026-11-01", "2026-11-14")
    text = "\n".join(p.extract_text() for p in PdfReader(out).pages)
    assert "Chronic kidney" not in text
    assert "Nephrectomy" not in text
    assert "300" not in text
    assert "Hypertension pending †" in text          # unverified: printed, marked


# --- #8 PDF text --------------------------------------------------------------------
def test_angle_brackets_in_user_text_are_printed_verbatim(con, tmp_path):
    from pypdf import PdfReader
    R.log_symptom(con, "pain <worse after meals>", parse_local("2026-11-10 09:00"), TZ,
                  severity=4)
    out = tmp_path / "s.pdf"
    PDF.health_summary_pdf(con, out, "2026-11-01", "2026-11-14")
    text = "\n".join(p.extract_text() for p in PdfReader(out).pages)
    # the symptom card capitalises the first letter, nothing else
    assert "Pain <worse after meals>" in text


# --- #11 report period ---------------------------------------------------------------
def test_activity_section_is_not_capped_at_sixty_days(con):
    for i in range(70):
        CL.log_activity(con, "walk",
                        parse_local(f"2026-0{1 + i // 28}-{1 + i % 28:02d} 07:00"), TZ,
                        minutes=30)
    rep = REP.build(con, "2026-01-01", "2026-01-31")
    act = [s for s in rep["sections"] if s["key"] == "activity"][0]
    assert len(act["rows"]) == 28


def test_a_period_ending_before_it_starts_is_refused(con):
    with pytest.raises(ValueError):
        REP.build(con, "2026-01-31", "2026-01-01")


# --- #13 provenance coverage -------------------------------------------------------------
def test_ordinary_writes_leave_an_origin_row(con, tmp_path):
    R.log_symptom(con, "headache", parse_local("2026-11-10 09:00"), TZ, severity=3)
    R.add_measurement(con, "Weight", 80, "kg", parse_local("2026-11-10 09:00"), TZ,
                      kind="vital")
    doc = tmp_path / "x.pdf"; doc.write_bytes(b"%PDF-1.4 x")
    R.import_document(con, doc, tmp_path / "documents")
    tables = {r[0] for r in con.execute(
        "select record_table from provenance where change_type='origin'")}
    assert {"symptom_event", "measurement", "document"} <= tables


# --- #5 packaging -------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[1]


def test_every_migration_is_declared_as_package_data():
    text = (ROOT / "pyproject.toml").read_text()
    assert "db/migrations/*.sql" in text
    spec = (ROOT / "packaging" / "personal_health.spec").read_text()
    assert "migrations" in spec and "launch.py" in spec


def test_runtime_dependencies_are_declared():
    text = (ROOT / "pyproject.toml").read_text()
    for dep in ("PySide6", "matplotlib", "reportlab"):
        assert dep in text


def test_launcher_imports_the_app_as_a_package():
    import runpy, sys
    src = (ROOT / "packaging" / "launch.py").read_text()
    assert "from health.app import main" in src


def test_database_reaches_the_current_version(con):
    assert con.execute("pragma user_version").fetchone()[0] == TARGET_VERSION


# --- usability review: doses only ever existed for the demo day -------------------
def test_opening_a_day_creates_its_scheduled_doses(con):
    from health.ui import app as A
    sid = M.add_substance(con, "Amlodipine")
    M.start_regimen(con, sid, dose_amount=5, dose_unit="mg", times=["08:00", "20:00"],
                    tz_name=TZ, starts_on="2026-01-01")
    model = A.build_model(con, date(2026, 11, 3))
    assert len(model.doses) == 2
    A.build_model(con, date(2026, 11, 3))          # opening it again adds nothing
    assert con.execute("select count(*) from dose_event").fetchone()[0] == 2


# --- #1 the Day screen's Taken button, driven through the real window -------------
def _day_window(tmp_path, day):
    from PySide6.QtWidgets import QApplication
    from health.ui.app import make_window
    QApplication.instance() or QApplication([])
    db = tmp_path / "day.db"
    c = open_db(db)
    c.execute("insert or ignore into profile (profile_id) values (1)")
    sid = M.add_substance(c, "Metoprolol")
    M.start_regimen(c, sid, dose_amount=25, dose_unit="mg", times=["00:00"],
                    tz_name=TZ, starts_on="2026-01-01")
    c.close()
    return make_window("light", db, day=day, backup_directory=None,
                       backup_on_close=False, backup_timer=False)


def test_day_screen_taken_records_now_and_derives_lateness(tmp_path):
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo(TZ)).date()
    w = _day_window(tmp_path, today)
    try:
        did = w.model.doses[0].dose_event_id
        before = datetime.now(timezone.utc)
        w.day_view._dose_clicked(did, "taken")
        status, _s, taken = _dose(w.con, did)
        taken = datetime.fromisoformat(taken.replace("Z", "+00:00"))
        assert abs((taken - before).total_seconds()) < 10
        assert status == "taken_late"          # a 00:00 slot answered later today
    finally:
        w.close()


def test_day_screen_backfill_uses_slot_time_and_says_so(tmp_path):
    w = _day_window(tmp_path, date(2026, 11, 3))
    try:
        did = w.model.doses[0].dose_event_id
        w.day_view._dose_clicked(did, "taken")
        assert _dose(w.con, did)[2] == "2026-11-03T06:00:00.000Z"
        note = w.con.execute("select note from provenance where record_table='dose_event' "
                             "order by provenance_id desc").fetchone()[0]
        assert "back-filled" in note
    finally:
        w.close()


def test_the_app_never_forces_an_invisible_window():
    # health/ui/app.py used to default QT_QPA_PLATFORM to "offscreen", so the real
    # app ran with no window on a desktop. Only tests may choose that.
    for path in (ROOT / "health").rglob("*.py"):
        assert "offscreen" not in path.read_text(encoding="utf-8"), path
