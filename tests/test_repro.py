"""Reproductive health: off by default, real once turned on, private in reports."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta

import pytest
from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.reporting import report as REP
from health.reporting.pdf import health_summary_pdf
from health.services import cycle as CY
from health.services import modules as MOD
from health.services import timeline as T
from health.ui import app as A
from health.ui.repro import ReproScreen

TODAY = date(2026, 11, 14)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "c.db")
    A.seed_demo(c)
    yield c
    c.close()


def _period(con, start: date, days=4, flow="medium"):
    for i in range(days):
        CY.log_entry(con, start + timedelta(days=i), "UTC", flow=flow)


def _three_cycles(con):
    _period(con, date(2026, 9, 1))
    _period(con, date(2026, 9, 29), days=5)       # 28 days later
    _period(con, date(2026, 10, 29))              # 30 days later


# -- service -------------------------------------------------------------------
def test_off_by_default_and_turning_on_does_not_opt_into_reports(con):
    assert CY.is_on(con) is False
    CY.turn_on(con)
    assert CY.is_on(con) is True
    assert MOD.reportable(con, "womens_health") is False


def test_periods_group_flow_days_and_ignore_spotting(con):
    _period(con, date(2026, 9, 1), days=2)
    CY.log_entry(con, date(2026, 9, 4), "UTC", flow="light")      # one-day gap, same period
    CY.log_entry(con, date(2026, 9, 15), "UTC", flow="spotting")  # not a period
    _period(con, date(2026, 9, 29), days=3)
    ps = CY.periods(con)
    assert [(p["start"], p["end"], p["days"]) for p in ps] == [
        (date(2026, 9, 1), date(2026, 9, 4), 3),
        (date(2026, 9, 29), date(2026, 10, 1), 3)]


def test_summary_figures_and_estimate_need_enough_cycles(con):
    _period(con, date(2026, 9, 1))
    s = CY.summary(con, TODAY)
    assert s["avg_cycle"] is None and s["next"] is None
    _period(con, date(2026, 9, 29), days=5)
    s = CY.summary(con, TODAY)
    assert s["avg_cycle"] == 28 and s["next"] is None        # one cycle: no estimate
    _period(con, date(2026, 10, 29))
    s = CY.summary(con, TODAY)
    assert s["avg_cycle"] == 29 and s["cycles_used"] == 2
    assert s["last_start"] == date(2026, 10, 29) and s["cycle_day"] == 17
    assert s["avg_period"] == 4
    assert s["next"]["earliest"] <= date(2026, 11, 27) <= s["next"]["latest"]


def test_implausible_gap_is_left_out_of_the_average(con):
    _period(con, date(2026, 3, 1))
    _period(con, date(2026, 9, 1))                # 184 days: months not logged
    _period(con, date(2026, 9, 29))
    s = CY.summary(con, TODAY)
    assert s["avg_cycle"] == 28 and s["cycles_used"] == 1


def test_saving_the_same_day_replaces_and_keeps_an_audit_row(con):
    a = CY.log_entry(con, date(2026, 11, 1), "UTC", flow="light")
    b = CY.log_entry(con, date(2026, 11, 1), "UTC", flow="heavy",
                     symptoms=["Cramps"], notes="rough day")
    assert a == b
    row = CY.entry_on(con, date(2026, 11, 1))
    assert row["flow"] == "heavy" and row["notes"] == "rough day"
    assert len(CY.entries(con)) == 1
    n = con.execute("""select count(*) from provenance where record_table='health_event'
                       and record_id=? and change_type='correction'""",
                    (row["event_id"],)).fetchone()[0]
    assert n == 1


def test_an_empty_entry_is_refused_and_removal_is_soft(con):
    with pytest.raises(ValueError):
        CY.log_entry(con, date(2026, 11, 1), "UTC")
    rid = CY.log_entry(con, date(2026, 11, 1), "UTC", symptoms=["Headache"])
    CY.remove_entry(con, rid)
    assert CY.entries(con) == []
    assert con.execute("select count(*) from cycle_entry").fetchone()[0] == 1


def test_timeline_shows_entries_only_while_the_module_is_on(con):
    before = T.count(con)
    CY.turn_on(con)
    CY.log_entry(con, date(2026, 11, 12), "UTC", flow="medium")
    assert T.count(con) == before + 1
    rows, _ = T.load(con)
    mine = [r for r in rows if r.event_type == "reproductive"]
    assert mine and mine[0].title == "Cycle" and mine[0].detail == "flow: medium"
    CY.turn_off(con)
    assert T.count(con) == before
    assert not [r for r in T.load(con)[0] if r.event_type == "reproductive"]


# -- reports --------------------------------------------------------------------
def test_report_includes_it_only_when_on_and_ticked(con, tmp_path):
    CY.turn_on(con)
    _three_cycles(con)
    rep = REP.build(con, "2026-09-01", "2026-11-14")
    assert "womens_health" not in [s["key"] for s in rep["sections"]]
    rep = REP.build(con, "2026-09-01", "2026-11-14", include={"womens_health": True})
    sec = [s for s in rep["sections"] if s["key"] == "womens_health"][0]
    assert [p["start"] for p in sec["periods"]] == ["2026-09-01", "2026-09-29", "2026-10-29"]
    assert sec["periods"][1]["since_previous"] == 28
    out = health_summary_pdf(con, tmp_path / "r.pdf", "2026-09-01", "2026-11-14",
                             include={"womens_health": True})
    from pypdf import PdfReader
    text = " ".join(page.extract_text() for page in PdfReader(str(out)).pages)
    assert "Reproductive health" in text and "PERIOD STARTED" in text
    CY.turn_off(con)                               # off wins over a stale tick
    rep = REP.build(con, "2026-09-01", "2026-11-14", include={"womens_health": True})
    assert "womens_health" not in [s["key"] for s in rep["sections"]]


# -- the screen -------------------------------------------------------------------
def test_screen_turns_on_logs_edits_and_removes(qapp, con):
    screen = ReproScreen(A.th.LIGHT if hasattr(A.th, "LIGHT") else A.th.theme("light"),
                         con, date(2026, 11, 10), "UTC", today=TODAY)
    assert hasattr(screen, "on_btn") and not CY.is_on(con)
    screen.on_btn.click()
    assert CY.is_on(con) and hasattr(screen, "save_btn")

    assert screen.save() is False                  # nothing chosen yet
    screen.flow.setCurrentIndex(screen.flow.findData("medium"))
    screen.symptom_boxes["Cramps"].setChecked(True)
    assert screen.save() is True
    assert screen.model.rowCount() == 1
    assert screen.tiles["cycle_day"][0].text() == "5"
    assert screen.save_btn.text() == "Save changes"   # the form now edits that day

    screen.flow.setCurrentIndex(screen.flow.findData("heavy"))
    screen.save()
    assert CY.entry_on(con, date(2026, 11, 10))["flow"] == "heavy"
    assert screen.model.rowCount() == 1

    screen.table.setCurrentIndex(screen.model.index(0, 0))
    assert screen.remove_selected() is True
    assert screen.model.rowCount() == 0

    screen.off_btn.click()
    assert not CY.is_on(con) and "turned off" in screen.summary()


def test_menu_opens_the_screen_and_reports_note_follows_the_switch(qapp, tmp_path):
    db = tmp_path / "ui.db"
    c = open_db(db)
    A.seed_demo(c)
    c.close()
    w = A.make_window("light", db, day=A.DEMO_DAY, backup_on_close=False,
                      backup_timer=False)
    try:
        w.rail.destination.emit("repro")
        assert w.rail.active_key == "repro"
        assert w.content_holder.itemAt(1).widget() is w.repro_screen
        w.repro_screen.on_btn.click()
        w.rail.destination.emit("reports")
        box = w.reports_screen.boxes["womens_health"]
        assert box.isChecked() is False            # on, but not ticked for reports
        box.setChecked(True)
        assert box.isChecked() is True             # and now it may be ticked
        assert "only when you tick" in w.reports_screen.sensitive_note.text()
    finally:
        w.close()
