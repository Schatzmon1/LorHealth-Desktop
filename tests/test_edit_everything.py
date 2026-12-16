"""Every kind of entry can be changed or deleted, from the screen that shows it.

Each edit leaves its old value in provenance; each delete is soft and the
entry disappears from the lists, the totals and the timeline.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, datetime

import pytest
from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.services import clinical as C
from health.services import cycle
from health.services import entries as EN
from health.services import meds as M
from health.services import records as R
import health.ui.app as A

TZ = "America/Chicago"
DAY = date(2026, 11, 13)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "e.db")
    yield c
    c.close()


def prov(con, table, field):
    return [tuple(r) for r in con.execute("select value_before_json, value_after_json from provenance "
                       "where record_table=? and field=? and change_type='correction'",
                       (table, field)).fetchall()]


# -- services ---------------------------------------------------------------
def test_symptom_edit_moves_time_and_keeps_the_old_value(con):
    eid = R.log_symptom(con, "headache", datetime(2026, 11, 13, 9, 0), TZ, severity=5)
    out = EN.save(con, ("event", eid), {"severity": "7", "time": "10:30 am"})
    assert out["changed"] == ["severity", "time"]
    row = con.execute("""select s.severity, e.local_time, e.occurred_at_utc from symptom_event s
                         join health_event e using(event_id)""").fetchone()
    assert (row[0], row[1], row[2]) == (7, "10:30:00", "2026-11-13T16:30:00.000Z")
    assert prov(con, "symptom_event", "severity") == [("5", "7")]


def test_bad_input_is_refused_with_the_field_named(con):
    eid = R.log_symptom(con, "headache", datetime(2026, 11, 13, 9, 0), TZ)
    with pytest.raises(ValueError, match="Severity"):
        EN.save(con, ("event", eid), {"severity": "11"})
    with pytest.raises(ValueError, match="Time"):
        EN.save(con, ("event", eid), {"time": "lunchtime"})
    with pytest.raises(ValueError, match="Symptom can't be empty"):
        EN.save(con, ("event", eid), {"name": " "})


def test_deleted_symptom_leaves_lists_and_suggestions(con):
    eid = R.log_symptom(con, "nausea", datetime(2026, 11, 13, 9, 0), TZ)
    EN.delete(con, ("event", eid))
    assert R.symptom_list(con) == []
    assert "nausea" not in R.symptom_names(con)
    with pytest.raises(ValueError):
        EN.load(con, ("event", eid))


def test_reading_edit_rechecks_the_normal_range(con):
    eid = R.add_measurement(con, "Glucose", 95, "mg/dL", datetime(2026, 11, 13, 8, 0), TZ,
                            kind="vital", ref_low=70, ref_high=99)
    EN.save(con, ("event", eid), {"value": "130"})
    assert tuple(con.execute("select value_num, abnormal_flag from measurement")
                 .fetchone()) == (130.0, "H")
    EN.delete(con, ("event", eid))
    assert R.list_measurements(con) == []


def test_activity_and_sleep(con):
    a = C.log_activity(con, "walk", datetime(2026, 11, 13, 7, 0), TZ, minutes=30)
    EN.save(con, ("event", a), {"minutes": "45"})
    assert C.recent_activity(con)[0]["duration_minutes"] == 45
    s = C.log_sleep(con, datetime(2026, 11, 12, 23, 0), datetime(2026, 11, 13, 7, 0), TZ,
                    minutes_asleep=420, minutes_in_bed=480)
    with pytest.raises(ValueError, match="after bedtime"):
        EN.save(con, ("event", s), {"wake_date": "2026-11-12", "wake_time": "22:00"})
    EN.save(con, ("event", s), {"wake_time": "06:30"})
    night = C.sleep_nights(con)[0]
    assert night["minutes_in_bed"] == 450
    EN.delete(con, ("event", a))
    EN.delete(con, ("event", s))
    assert C.recent_activity(con) == [] and C.sleep_nights(con) == []


def test_condition_without_a_date_and_procedure(con):
    cid = C.add_condition(con, "Asthma")
    EN.save(con, ("condition", cid), {"onset": "2020-03-01", "status": "in_remission"})
    c = C.conditions(con)[0]
    assert (c["onset_date"], c["status"]) == ("2020-03-01", "in_remission")
    assert c["event_id"] is not None          # now on the timeline
    C.add_procedure(con, "Colonoscopy", datetime(2025, 5, 1, 9, 0), TZ, category="endoscopy")
    pe = con.execute("select event_id from procedure").fetchone()[0]
    assert EN.kind_of(con, ("event", pe)) == "procedure"
    EN.save(con, ("event", pe), {"findings": "clear"})
    EN.delete(con, ("condition", cid))
    EN.delete(con, ("event", pe))
    assert C.conditions(con) == [] and C.procedures(con) == []


def test_dose_answer_can_be_changed_and_cleared(con):
    sub = M.add_substance(con, "Lisinopril")
    M.start_regimen(con, sub, dose_amount=10, dose_unit="mg", times=["08:00"],
                    starts_on="2026-11-13", tz_name=TZ)
    M.materialize_day(con, "2026-11-13")
    did, eid = con.execute("select dose_event_id, event_id from dose_event").fetchone()
    M.confirm_dose(con, did, when=datetime(2026, 11, 13, 7, 55), tz_name=TZ)
    EN.save(con, ("event", eid), {"taken_time": "09:15"})
    assert con.execute("select status from dose_event").fetchone()[0] == "taken_late"
    EN.save(con, ("event", eid), {"status": "skipped", "reason": "forgot"})
    assert con.execute("select status, taken_at_utc from dose_event").fetchone()[:] == \
        ("skipped", None)
    out = EN.delete(con, ("event", eid))           # a scheduled slot is cleared
    assert out["cleared"]
    assert con.execute("select status from dose_event").fetchone()[0] == "scheduled"


def test_medication_added_by_mistake_is_deleted_and_not_rescheduled(con):
    sub = M.add_substance(con, "Wrong pill")
    M.start_regimen(con, sub, dose_amount=1, dose_unit="tablet", times=["08:00"],
                    starts_on="2026-11-13", tz_name=TZ)
    M.materialize_day(con, "2026-11-13")
    EN.delete(con, ("medication", sub))
    assert M.current_regimens(con) == []
    assert M.board(con, "2026-11-13") == []
    assert M.materialize_day(con, "2026-11-14") == []
    assert M.regimen_history(con) == []


def test_cycle_day_and_document(con, tmp_path):
    cycle.turn_on(con)
    cycle.log_entry(con, date(2026, 11, 10), TZ, flow="light")
    ev = con.execute("select event_id from cycle_entry").fetchone()[0]
    EN.save(con, ("event", ev), {"flow": "heavy", "symptoms": "cramps, tired"})
    assert cycle.entries(con)[0]["symptoms"] == ["cramps", "tired"]
    EN.delete(con, ("event", ev))
    assert cycle.entries(con) == []

    f = tmp_path / "scan.pdf"
    f.write_bytes(b"%PDF-1.4 test")
    did = R.import_document(con, f, tmp_path / "store", title="Scan")
    did = did if isinstance(did, int) else did["document_id"]
    EN.save(con, ("document", did), {"title": "MRI knee", "kind": "imaging"})
    assert R.list_documents(con)[0]["title"] == "MRI knee"
    EN.delete(con, ("document", did))
    assert R.list_documents(con) == []


# -- screens ----------------------------------------------------------------
@pytest.fixture
def win(app, tmp_path):
    db = tmp_path / "w.db"
    c = open_db(db)
    A.seed_demo(c)
    c.close()
    w = A.make_window("light", db, day=DAY, backup_directory=None,
                      backup_on_close=False, backup_timer=False)
    w.show()
    for _ in range(3):
        app.processEvents()
    yield w
    w.close()


def test_day_symptom_has_an_edit_button_that_saves(app, win):
    R.log_symptom(win.con, "cramp", datetime(2026, 11, 13, 15, 0), TZ, severity=3)
    A.refresh_day(win, win.con, DAY)
    eid = max(win.day_view.symptom_buttons)
    win.day_view.symptom_buttons[eid].click()
    app.processEvents()
    panel = win.edit_panel
    assert panel.save_btn.isEnabled() is False
    panel.set_value("severity", "6")
    assert panel.save_btn.isEnabled() and panel.save_btn.text() == "Save changes"
    panel.save_btn.click()
    app.processEvents()
    assert win.edit_overlay is None
    assert win.con.execute("select severity from symptom_event s join health_event e "
                           "using(event_id) where e.event_id=?", (eid,)).fetchone()[0] == 6


def test_a_bad_value_shows_a_reason_and_keeps_the_sheet_open(app, win):
    eid = R.log_symptom(win.con, "cramp", datetime(2026, 11, 13, 15, 0), TZ)
    _ov, panel = A.open_entry_edit(win, ("event", eid))
    panel.set_value("time", "soon")
    assert not panel.save_btn.isEnabled()
    panel._save()
    assert "Time" in panel.message.text() and win.edit_overlay is not None


def test_delete_asks_once_more(app, win):
    eid = R.log_symptom(win.con, "cramp", datetime(2026, 11, 13, 15, 0), TZ)
    _ov, panel = A.open_entry_edit(win, ("event", eid))
    panel.delete_btn.click()
    assert win.edit_overlay is not None and panel.delete_btn.text().startswith("Yes")
    panel.delete_btn.click()
    app.processEvents()
    assert win.edit_overlay is None
    assert win.con.execute("select deleted_at_utc from health_event where event_id=?",
                           (eid,)).fetchone()[0]


def test_every_timeline_entry_gets_an_edit_button(app, win):
    screen = A.open_timeline(win)
    app.processEvents()
    seen = set()
    for row in range(min(screen.model.rowCount(), 80)):
        eid = screen.model.rows[row].event_id if hasattr(screen.model, "rows") else None
        if not eid:
            continue
        kind = screen.model.rows[row].event_type
        if kind in seen:
            continue
        seen.add(kind)
        screen._current(screen.model.index(row), None)
        insp = win.inspector if hasattr(win, "inspector") else None
        btn = getattr(insp, "edit_btn", None)
        assert btn is not None, f"no edit button for a {kind}"
        btn.click()
        app.processEvents()
        assert win.edit_overlay is not None, f"edit did not open for a {kind}"
        win.close_top_overlay()
        app.processEvents()
    assert {"meal", "symptom"} <= seen


@pytest.mark.parametrize("opener, table", [
    ("open_symptoms", "symptom_event"), ("open_activity", "activity_session"),
    ("open_sleep", "sleep_record"), ("open_clinical", None), ("open_records", None)])
def test_screen_inspectors_offer_edit(app, win, opener, table):
    con = win.con
    R.log_symptom(con, "cramp", datetime(2026, 11, 13, 15, 0), TZ)
    C.log_activity(con, "walk", datetime(2026, 11, 13, 7, 0), TZ, minutes=30)
    C.log_sleep(con, datetime(2026, 11, 12, 23, 0), datetime(2026, 11, 13, 7, 0), TZ)
    C.add_condition(con, "Asthma")
    R.add_measurement(con, "Weight", 80, "kg", datetime(2026, 11, 13, 8, 0), TZ,
                      kind="vital")
    A.forget_screens(win)
    getattr(A, opener)(win)
    if opener == "open_records":         # no documents in the demo: show readings
        win.records_screen.set_segment("labs")
        win.records_screen.select_first()
    app.processEvents()
    btn = getattr(win.inspector, "edit_btn", None)
    assert btn is not None, f"{opener}: no edit button"
    btn.click()
    app.processEvents()
    assert win.edit_overlay is not None
    win.edit_panel.delete_btn.click()
    win.edit_panel.delete_btn.click()
    app.processEvents()
    assert win.edit_overlay is None


def test_meds_screen_change_and_delete(app, win):
    con = win.con
    sub = M.add_substance(con, "Wrong pill")
    M.start_regimen(con, sub, dose_amount=1, dose_unit="tablet", times=["08:00"],
                    starts_on=date.today().isoformat(), tz_name=TZ)
    win.day = date.today()
    A.forget_screens(win)
    screen = A.open_meds(win)
    app.processEvents()
    row = next(r for r in screen.med_rows if r.reg["substance_id"] == sub)
    row.delete_btn.click()
    app.processEvents()
    win.edit_panel.delete_btn.click()
    win.edit_panel.delete_btn.click()
    app.processEvents()
    assert all(r.reg["substance_id"] != sub for r in win.meds_screen.med_rows)


def test_day_dose_answer_has_an_edit_button(app, win):
    A.refresh_day(win, win.con, DAY)
    answered = [s for s in win.day_view.slots if s.data.status != "scheduled"]
    assert answered and all(s.edit_btn is not None for s in answered)
    answered[0].edit_btn.click()
    app.processEvents()
    assert win.edit_overlay is not None
    assert win.edit_panel.entry.kind == "dose"
