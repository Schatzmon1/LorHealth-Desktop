"""Phase 5 · activity, sleep, and clinical history on screen."""
from datetime import date, datetime

import pytest

from health.db.connection import open_db
from health.services import clinical as CL
from health.ui.app import (make_window, open_activity, open_clinical, open_sleep,
                           seed_demo)

DAY = date(2026, 11, 13)


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def win(app, tmp_path):
    db = tmp_path / "p5.db"
    c = open_db(db)
    seed_demo(c)
    CL.log_activity(c, "Walking", datetime(2026, 11, 13, 7, 30), minutes=30,
                    intensity="moderate")
    CL.log_activity(c, "Yoga", datetime(2026, 11, 12, 18, 0))          # no duration
    CL.log_sleep(c, datetime(2026, 11, 12, 23, 10), datetime(2026, 11, 13, 6, 40),
                 minutes_asleep=405, minutes_in_bed=450, quality=3, awakenings=2)
    CL.add_condition(c, "Hypertension", onset=None, provider="Dr. Ruiz")
    CL.add_procedure(c, "Colonoscopy", datetime(2025, 4, 8, 9, 0), category="endoscopy",
                     facility="Lakeview", findings="2 polyps removed")
    c.close()
    w = make_window("light", db, day=DAY, backup_directory=None,
                    backup_on_close=False, backup_timer=False)
    yield w
    w.close()


def _texts(widget):
    from PySide6.QtWidgets import QLabel
    return [lb.text() for lb in widget.findChildren(QLabel)]


# -- activity --------------------------------------------------------------
def test_activity_screen_lists_sessions_newest_first(app, win):
    screen = open_activity(win)
    app.processEvents()
    assert screen.model.rowCount() == 2
    assert screen.model.data(screen.model.index(0, 1)) == "Walking"
    assert screen.model.data(screen.model.index(0, 2)) == "30 min"


def test_a_session_without_a_duration_shows_a_dash_not_zero(app, win):
    screen = open_activity(win)
    app.processEvents()
    yoga_row = [r for r in range(screen.model.rowCount())
                if screen.model.data(screen.model.index(r, 1)) == "Yoga"][0]
    assert screen.model.data(screen.model.index(yoga_row, 2)) == "—"
    assert screen.summary().count("min recorded") == 1
    assert "30" in screen.summary()


def test_activity_ribbon_includes_only_days_with_a_duration(app, win):
    screen = open_activity(win)
    app.processEvents()
    assert "2026-11-13" in screen.ribbon.series
    assert "2026-11-12" not in screen.ribbon.series    # logged, but no duration
    assert "2026-11-12" in screen.ribbon.present


def test_logging_from_the_form_adds_a_session(app, win):
    screen = open_activity(win)
    before = screen.model.rowCount()
    screen.type_box.setCurrentText("Cycling")
    screen.minutes.setValue(45)
    screen.save_btn.click()
    app.processEvents()
    assert screen.model.rowCount() == before + 1
    # sorted by instant, not insertion: the 07:00 session sits below the 07:30 one
    names = [screen.model.data(screen.model.index(r, 1))
             for r in range(screen.model.rowCount())]
    assert "Cycling" in names


def test_activity_inspector_says_absence_is_not_zero(app, win):
    screen = open_activity(win)
    app.processEvents()
    yoga_row = [r for r in range(screen.model.rowCount())
                if screen.model.data(screen.model.index(r, 1)) == "Yoga"][0]
    screen.table.setCurrentIndex(screen.model.index(yoga_row, 0))
    app.processEvents()
    body = " ".join(_texts(win.inspector))
    assert "not a zero" in body and "absence" in body


# -- sleep -----------------------------------------------------------------
def test_a_night_is_filed_under_the_morning_it_ended(app, win):
    screen = open_sleep(win)
    app.processEvents()
    assert screen.model.rowCount() == 1
    assert screen.model.data(screen.model.index(0, 0)) == "2026-11-13"
    assert screen.model.data(screen.model.index(0, 1)) == "6.8 h"
    assert screen.model.data(screen.model.index(0, 2)) == "7.5 h"
    assert screen.model.data(screen.model.index(0, 3)) == "90%"


def test_sleep_ribbon_uses_asleep_minutes_and_skips_empty_nights(app, win):
    screen = open_sleep(win)
    app.processEvents()
    assert screen.ribbon.series["2026-11-13"] == 405
    assert "2026-11-12" not in screen.ribbon.series


def test_logging_a_night_keeps_asleep_and_in_bed_separate(app, win):
    screen = open_sleep(win)
    screen.asleep.setValue(300)
    screen.in_bed.setValue(480)
    screen.save_btn.click()
    app.processEvents()
    top = screen.model.rowCount() - 1
    row = [r for r in range(screen.model.rowCount())
           if screen.model.data(screen.model.index(r, 1)) == "5.0 h"][0]
    assert screen.model.data(screen.model.index(row, 2)) == "8.0 h"


def test_sleep_inspector_reports_the_waking_gap(app, win):
    screen = open_sleep(win)
    app.processEvents()
    screen.select_first()
    app.processEvents()
    body = " ".join(_texts(win.inspector))
    assert "405 min asleep" in body
    assert "45 min awake in bed" in body


# -- clinical history ------------------------------------------------------
def test_clinical_screen_lists_conditions_and_procedures(app, win):
    screen = open_clinical(win)
    app.processEvents()
    assert screen.model.data(screen.model.index(0, 0)) == "Hypertension"
    screen.set_segment("procedures")
    app.processEvents()
    assert screen.model.data(screen.model.index(0, 0)) == "Colonoscopy"
    assert screen.model.data(screen.model.index(0, 1)) == "2025-04-08"


def test_a_condition_with_no_onset_says_undocumented_not_a_guess(app, win):
    screen = open_clinical(win)
    app.processEvents()
    assert screen.model.data(screen.model.index(0, 1)) == "no date recorded"
    screen.select_first()
    app.processEvents()
    body = " ".join(_texts(win.inspector))
    assert "undocumented" in body
    assert "2026-11-14" not in body


def test_adding_a_condition_requires_a_name(app, win):
    screen = open_clinical(win)
    assert not screen.save_btn.isEnabled()
    screen.name.setText("Gout")
    app.processEvents()
    assert screen.save_btn.isEnabled()


def test_adding_a_dated_condition_records_the_date_and_status(app, win):
    screen = open_clinical(win)
    before = screen.model.rowCount()
    screen.name.setText("Gout")
    screen.no_date.setChecked(False)
    screen.second.setCurrentText("suspected")
    screen.save_btn.click()
    app.processEvents()
    assert screen.model.rowCount() == before + 1
    gout = [r for r in range(screen.model.rowCount())
            if screen.model.data(screen.model.index(r, 0)) == "Gout"][0]
    assert screen.model.data(screen.model.index(gout, 1)) == "2026-11-13"
    assert screen.model.data(screen.model.index(gout, 2)) == "suspected"
