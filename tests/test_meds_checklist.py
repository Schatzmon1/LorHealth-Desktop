"""The Medications screen: tick several and record them at once; add and
change in a window, so the screen does not jump."""
from datetime import date

import pytest

from health.services import meds as M
from health.services import phone_sync as PS
from health.ui import app as A
from tests.test_usability import _window, qapp  # noqa: F401  (shared fixtures)

TODAY = date.today().isoformat()


@pytest.fixture
def empty(qapp, tmp_path):
    w = _window(tmp_path, seed=False)
    yield w
    w.close()


@pytest.fixture
def app(qapp):
    return qapp


@pytest.fixture
def screen(empty):
    empty.rail.destination.emit("meds")
    return empty.meds_screen


def _add(screen, name, amount, often, times=None):
    f = screen.open_form().form
    f.name.setText(name)
    f.amount.setText(amount)
    f.often.setCurrentIndex(often)
    if times is not None:
        f.times.setText(times)
    f.submit()


def _twelve(screen):
    for i, name in enumerate(["Atorvastatin", "Calcium", "Cetirizine", "Folic acid",
                              "Lisinopril", "Losartan", "Magnesium", "Omeprazole",
                              "Probiotic", "Vitamin C", "Zinc", "Melatonin"]):
        _add(screen, name, "5", 0, "08:00")


def test_select_all_and_one_press_records_every_dose(screen):
    _twelve(screen)
    assert screen.due_count() == 12
    assert len(screen.check_rows) == 12
    assert not screen.take_btn.isEnabled()
    screen.all_btn.click()
    assert screen.take_btn.text() == "Taken (12)"
    assert screen.all_btn.text() == "Select none"
    screen.take_btn.click()
    assert screen.due_count() == 0
    assert screen.check_rows == []
    assert screen.count_label.text() == "All done for this day"
    assert len([r for r in screen.rows if r.dose["status"] in ("taken", "taken_late")]) == 12


def test_untick_one_and_skip_it_separately(screen):
    _twelve(screen)
    screen.all_btn.click()
    keep = next(r for r in screen.check_rows if r.name == "Melatonin")
    keep.check.setChecked(False)
    assert screen.take_btn.text() == "Taken (11)"
    screen.take_btn.click()
    assert [r.name for r in screen.check_rows] == ["Melatonin"]
    screen.check_rows[0].check.setChecked(True)
    screen.skip_btn.click()
    statuses = {r.dose["substance_name"]: r.dose["status"] for r in screen.rows}
    assert statuses["Melatonin"] == "skipped" and screen.due_count() == 0


def test_clicking_the_row_ticks_it(screen, app):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    _add(screen, "Amlodipine", "5", 0)
    row = screen.check_rows[0]
    QTest.mouseClick(row, Qt.LeftButton, Qt.NoModifier, QPoint(300, 10))
    assert row.check.isChecked()


def test_taken_at_time_is_used(screen):
    from PySide6.QtCore import QTime
    _add(screen, "Amlodipine", "5", 0, "08:00")
    screen.when.setTime(QTime(7, 30))
    screen.all_btn.click()
    screen.take_btn.click()
    from zoneinfo import ZoneInfo
    from health.domain.timeutil import parse_utc
    row = screen.con.execute(
        "select taken_at_utc, status from dose_event where status != 'scheduled'").fetchone()
    taken = parse_utc(row["taken_at_utc"]).astimezone(ZoneInfo("America/Chicago"))
    assert taken.strftime("%H:%M") == "07:30" and row["status"] == "taken"


def test_daily_meds_with_no_times_are_on_the_checklist(screen):
    """Medications added from the phone or a spoken list are 'taken regularly'
    with no times yet; they belong with the daily ones."""
    PS.add_medication(screen.con, "Losartan", amount=50, unit="mg", as_needed=False,
                      starts_on=TODAY, tz_name="America/Chicago")
    PS.add_medication(screen.con, "Ibuprofen", as_needed=True, starts_on=TODAY,
                      tz_name="America/Chicago")
    screen.reload()
    rows = {r.name: r for r in screen.check_rows}
    assert rows["Losartan"].time.text() == "daily"
    assert rows["Ibuprofen"].time.text() == "if needed"
    assert screen.count_label.text() == "1 to take"
    screen.all_btn.click()                       # daily ones only
    ticked = [r.name for r in screen.check_rows if r.check.isChecked()]
    assert ticked == ["Losartan"]
    screen.take_btn.click()
    assert "Losartan" not in [r.name for r in screen.check_rows]   # done for today
    assert "Ibuprofen" in [r.name for r in screen.check_rows]     # still on offer
    assert screen.count_label.text() == "All done for this day"
    # an as-needed one can be ticked and taken too, more than once a day
    sum_row = next(r for r in screen.check_rows if r.name == "Ibuprofen")
    sum_row.check.setChecked(True)
    assert not screen.skip_btn.isEnabled()
    screen.take_btn.click()
    sum_row = next(r for r in screen.check_rows if r.name == "Ibuprofen")
    assert sum_row.time.text() == "if needed"
    taken = [r.dose["substance_name"] for r in screen.rows]
    assert sorted(taken) == ["Ibuprofen", "Losartan"]


def test_add_and_change_happen_in_a_window(screen):
    dlg = screen.open_form()
    assert dlg.isVisible() and screen.form is dlg.form
    dlg.form.name.setText("Amlodipine")
    dlg.form.amount.setText("5")
    dlg.form.submit()
    assert not dlg.isVisible() and screen.dialog is None
    screen.med_rows[0].change_btn.click()
    assert screen.dialog.isVisible()
    assert screen.form.name.text() == "Amlodipine" and not screen.form.name.isEnabled()
    screen.form.cancel_btn.click()
    assert screen.dialog is None
    assert len(M.regimen_history(screen.con)) == 1      # Cancel changed nothing


def test_a_bad_entry_keeps_the_window_open(screen):
    dlg = screen.open_form()
    dlg.form.amount.setText("five")
    dlg.form.name.setText("Aspirin")
    dlg.form.submit()
    assert dlg.isVisible() and "number" in dlg.form.note.text()


def test_a_long_list_starts_folded(screen):
    _twelve(screen)
    assert screen.list_fold.is_open is False
    assert "12" in screen.list_fold.head.text()
    screen.list_fold.head.click()
    assert screen.list_fold.is_open
    screen.reload()
    assert screen.list_fold.is_open                      # remembered
    assert screen.history_fold.is_open is False


def test_a_short_list_starts_open(screen):
    _add(screen, "Amlodipine", "5", 0)
    assert screen.list_fold.is_open


def test_my_day_opens_with_a_medication_that_has_no_dose(empty):
    """A medication saved without a strength (from a spoken list) must not
    break My day, nor Quick add's refresh after saving a meal."""
    PS.add_medication(empty.con, "Vitamin D", as_needed=False, starts_on=TODAY,
                      tz_name="America/Chicago")
    PS.add_medication(empty.con, "Losartan", amount=50, unit="mg", as_needed=True,
                      starts_on=TODAY, tz_name="America/Chicago")
    reg = next(r for r in M.current_regimens(empty.con) if r["substance_name"] == "Losartan")
    from datetime import datetime, timezone
    from health.domain.timeutil import stamp_at
    M.log_dose(empty.con, reg["regimen_id"], stamp_at(datetime.now(timezone.utc),
               "America/Chicago"), "America/Chicago", status="taken")
    A.refresh_day(empty, empty.con, empty.day)
    assert [(d.name, d.dose) for d in empty.model.doses] == [("Losartan", "50 mg")]
