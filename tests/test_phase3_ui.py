"""Phase 3 · scheduled ≠ taken, and episodes that are not diagnoses."""
from datetime import date, datetime

import pytest

from health.db.connection import open_db
from health.services import meds as M
from health.services import records as R
from health.ui.app import make_window, open_meds, open_symptoms, seed_demo

DAY = "2026-11-13"


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def con(tmp_path):
    c = open_db(tmp_path / "p3.db")
    yield c
    c.close()


@pytest.fixture()
def medicated(con):
    sid = M.add_substance(con, "Metoprolol", kind="prescription",
                          strength="25 mg per tablet", form="tablet")
    rid = M.start_regimen(con, sid, dose_amount=25, dose_unit="mg", route="oral",
                          times=["08:00", "20:00"], tz_name="America/Chicago",
                          starts_on="2026-11-01")
    M.materialize_day(con, DAY)
    return con, sid, rid


@pytest.fixture
def win(app, tmp_path):
    db = tmp_path / "win.db"
    c = open_db(db)
    seed_demo(c)
    sid = M.add_substance(c, "Metoprolol", kind="prescription", strength="25 mg")
    M.start_regimen(c, sid, dose_amount=25, dose_unit="mg", route="oral",
                    times=["08:00", "20:00"], starts_on="2026-11-01")
    M.materialize_day(c, DAY)
    c.close()
    w = make_window("light", db, day=date(2026, 11, 13), backup_directory=None,
                    backup_on_close=False, backup_timer=False)
    yield w
    w.close()


# -- dose status is a fact, not an assumption --------------------------------
def test_materialising_a_day_creates_scheduled_slots_only(medicated):
    con, _sid, rid = medicated
    board = M.board(con, DAY)
    assert len(board) == 2
    assert {d["status"] for d in board} == {"scheduled"}
    assert M.due_counts(con, DAY)["due"] == 2
    assert M.due_counts(con, DAY)["taken"] == 0


def test_taking_a_dose_records_when_it_was_actually_taken(medicated):
    con, _sid, rid = medicated
    dose = M.board(con, DAY)[0]
    M.confirm_dose(con, dose["dose_event_id"], status="taken",
                   when=datetime(2026, 11, 13, 8, 3), tz_name="America/Chicago")
    after = [d for d in M.board(con, DAY) if d["dose_event_id"] == dose["dose_event_id"]][0]
    assert after["status"] in ("taken", "taken_late")
    assert after["taken_at_utc"]
    assert M.due_counts(con, DAY)["due"] == 1


def test_a_late_confirmation_is_not_rewritten_as_on_time(medicated):
    con, _sid, rid = medicated
    dose = M.board(con, DAY)[0]                      # the 08:00 slot
    M.confirm_dose(con, dose["dose_event_id"], status="taken",
                   when=datetime(2026, 11, 13, 11, 40), tz_name="America/Chicago")
    after = [d for d in M.board(con, DAY) if d["dose_event_id"] == dose["dose_event_id"]][0]
    assert after["status"] == "taken_late"


def test_skipping_clears_the_slot_without_a_taken_time(medicated):
    con, _sid, rid = medicated
    dose = M.board(con, DAY)[0]
    M.confirm_dose(con, dose["dose_event_id"], status="skipped",
                   reason="held before bloodwork", tz_name="America/Chicago")
    after = [d for d in M.board(con, DAY) if d["dose_event_id"] == dose["dose_event_id"]][0]
    assert after["status"] == "skipped"
    assert after["taken_at_utc"] is None
    assert after["skip_reason"] == "held before bloodwork"
    assert con.execute("select count(*) from v_dose_pending where dose_event_id=?",
                       (dose["dose_event_id"],)).fetchone()[0] == 0


def test_a_dose_change_closes_the_old_regimen_and_keeps_it_readable(medicated):
    con, sid, first = medicated
    second = M.start_regimen(con, sid, dose_amount=50, dose_unit="mg", route="oral",
                             times=["08:00", "20:00"], starts_on="2026-11-10",
                             change_reason="dose increased")
    history = M.regimen_history(con, sid)
    assert len(history) == 2
    old = [r for r in history if r["regimen_id"] == first][0]
    assert old["ends_on"] == "2026-11-09"
    assert old["superseded_by_regimen_id"] == second
    assert old["dose_amount"] == 25           # the old row is intact, not overwritten
    assert [r["dose_amount"] for r in M.active_on(con, DAY)] == [50]


def test_due_counts_separate_the_three_answers(medicated):
    con, _sid, rid = medicated
    a, b = M.board(con, DAY)
    M.confirm_dose(con, a["dose_event_id"], status="taken",
                   when=datetime(2026, 11, 13, 8, 2), tz_name="America/Chicago")
    M.confirm_dose(con, b["dose_event_id"], status="skipped", tz_name="America/Chicago")
    counts = M.due_counts(con, DAY)
    assert (counts["due"], counts["taken"], counts["skipped"]) == (0, 1, 1)


# -- the screen --------------------------------------------------------------
def test_meds_screen_answers_a_slot_and_the_count_follows(app, win):
    screen = open_meds(win)
    app.processEvents()
    before = screen.due_count()
    assert before >= 1
    row = next(r for r in screen.check_rows if r.slot is not None)
    row.check.setChecked(True)
    screen.take_btn.click()
    app.processEvents()
    assert screen.due_count() == before - 1


def test_meds_screen_never_shows_a_taken_dose_as_due(app, win):
    screen = open_meds(win)
    app.processEvents()
    row = next(r for r in screen.check_rows if r.slot is not None)
    row.check.setChecked(True)
    screen.take_btn.click()
    app.processEvents()
    assert all(r.slot["status"] == "scheduled" for r in screen.check_rows if r.slot)
    assert any(r.dose["status"] in ("taken", "taken_late") for r in screen.rows)
    assert screen.check_rows[0].time.text() in ("08:00", "20:00")


def test_regimen_history_is_on_the_screen_not_just_in_the_db(app, win):
    screen = open_meds(win)
    app.processEvents()
    model = screen.history.model()
    assert model.rowCount() >= 1
    names = {model.data(model.index(r, 0)) for r in range(model.rowCount())}
    assert "Metoprolol" in names
    # every version is a row: the closed one keeps its own dates
    assert any(model.data(model.index(r, 3)) for r in range(model.rowCount()))


# -- symptoms ----------------------------------------------------------------
def test_logging_an_episode_keeps_its_regions_and_severity(con):
    R.log_symptom(con, "bloating", datetime(2026, 11, 13, 14, 10),
                  "America/Chicago", severity=6, body_regions=["abdomen"],
                  quality="pressure", course="improving",
                  intervention="walked 20 minutes")
    row = R.symptom_list(con)[0]
    assert row["severity"] == 6
    assert "abdomen" in row["body_regions_json"]
    assert row["local_date"] == "2026-11-13"


def test_an_unrecorded_day_is_absent_from_the_series_not_zero(con):
    R.log_symptom(con, "headache", datetime(2026, 11, 13, 9, 0), "America/Chicago",
                  severity=3)
    R.log_symptom(con, "nausea", datetime(2026, 11, 10, 9, 0), "America/Chicago",
                  severity=0)
    series = {r["local_date"]: r["max_severity"]
              for r in R.symptom_series(con, 30, "2026-11-13")}
    assert series["2026-11-13"] == 3
    assert series["2026-11-10"] == 0        # recorded as none
    assert "2026-11-12" not in series       # not recorded — not zero
    assert len(series) == 2


def test_symptom_form_requires_a_name(app, win):
    screen = open_symptoms(win)
    app.processEvents()
    assert not screen.form.save_btn.isEnabled()
    screen.form.name.setText("bloating")
    app.processEvents()
    assert screen.form.save_btn.isEnabled()


def test_saving_from_the_form_adds_a_row_and_resets_the_form(app, win):
    screen = open_symptoms(win)
    before = screen.row_count()
    screen.form.name.setText("bloating")
    screen.form.severity.setValue(7)
    screen.form.region_buttons["abdomen"].setChecked(True)
    screen.form.save_btn.click()
    app.processEvents()
    assert screen.row_count() == before + 1
    assert screen.form.name.text() == ""
    assert not screen.form.region_buttons["abdomen"].isChecked()


def test_selected_episode_fills_the_inspector(app, win):
    R.log_symptom(win.con, "bloating", datetime(2026, 11, 13, 23, 30),
                  "America/Chicago", severity=6, body_regions=["abdomen"],
                  intervention="walk")
    screen = open_symptoms(win)
    app.processEvents()
    screen.select_first()
    app.processEvents()
    texts = [lb.text() for lb in win.inspector.findChildren(type(win.status.message))]
    assert any("bloating" in t for t in texts)
    assert any("Abdomen" in t for t in texts)
    assert any("6 / 10" in t for t in texts)


def test_ribbon_marks_absent_days_rather_than_drawing_zero(app, win):
    R.log_symptom(win.con, "headache", datetime(2026, 11, 13, 9, 0),
                  "America/Chicago", severity=3)
    screen = open_symptoms(win)
    app.processEvents()
    assert "2026-11-13" in screen.ribbon.series
    assert "2026-11-12" not in screen.ribbon.series
    assert screen.ribbon.days == 30
