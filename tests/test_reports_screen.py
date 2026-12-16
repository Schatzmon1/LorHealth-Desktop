"""The export screen: selections are visible, and the file matches them."""
from datetime import date, datetime

import pytest

from health.db.connection import open_db
from health.services import meds as M
from health.services import modules as MOD
from health.services import records as R
from health.ui.app import make_window, open_reports, seed_demo


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def win(app, tmp_path):
    db = tmp_path / "rep_ui.db"
    c = open_db(db)
    seed_demo(c)
    R.add_measurement(c, "Creatinine", 1.5, "mg/dL", datetime(2026, 11, 5, 9, 0),
                      "America/Chicago", ref_low=0.6, ref_high=1.1, ref_unit="mg/dL",
                      abnormal_flag="H", flag_source="reported")
    c.close()
    w = make_window("light", db, day=date(2026, 11, 13), backup_directory=None,
                    backup_on_close=False, backup_timer=False)
    yield w
    w.close()


def test_every_selectable_module_has_a_checkbox(app, win):
    screen = open_reports(win)
    app.processEvents()
    assert set(screen.boxes) == {name for name, _t, _d in MOD.SELECTABLE}
    assert len(screen.boxes) == 9


def test_sensitive_module_is_unchecked_by_default(app, win):
    screen = open_reports(win)
    assert screen.boxes["womens_health"].isChecked() is False


def test_unticking_a_section_changes_the_built_report(app, win):
    screen = open_reports(win)
    assert "Laboratory results" in screen.section_titles()
    screen.boxes["labs"].setChecked(False)
    app.processEvents()
    assert "Laboratory results" not in screen.section_titles()


def test_ticking_a_disabled_sensitive_module_is_refused_not_enabled(app, win):
    screen = open_reports(win)
    screen.boxes["womens_health"].setChecked(True)
    app.processEvents()
    assert screen.boxes["womens_health"].isChecked() is False
    assert MOD.enabled(win.con, "womens_health") is False
    assert "cannot be included" in screen.sensitive_note.text()


def test_export_writes_a_pdf_matching_the_selection(app, win, tmp_path):
    from pypdf import PdfReader
    screen = open_reports(win)
    screen.boxes["symptoms"].setChecked(False)
    out = screen.export(tmp_path / "handoff.pdf")
    assert out.exists() and out.stat().st_size > 2000
    text = "\n".join(p.extract_text() or "" for p in PdfReader(str(out)).pages)
    body, note = text.split("Sections not included")
    assert "Symptoms" not in body
    assert "Symptoms" in note
    assert "Creatinine" in body


def test_summary_counts_what_is_selected(app, win):
    screen = open_reports(win)
    assert "7 of 9 sections" in screen.summary.text()   # reproductive and associations start off
    screen.boxes["activity"].setChecked(False)
    app.processEvents()
    assert "6 of 9 sections" in screen.summary.text()
