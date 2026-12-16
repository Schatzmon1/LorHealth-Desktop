"""S5 · Records and Review: the originals, the numbers, and the decisions."""
from datetime import datetime

import pytest

from health.db.connection import open_db
from health.services import records as R
from health.ui.app import open_import, open_records, open_review


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path):
    from datetime import date
    from health.ui.app import make_window, seed_demo
    db = tmp_path / "win.db"
    c = open_db(db)
    seed_demo(c)
    c.close()
    w = make_window("light", db, day=date(2026, 11, 13), backup_directory=None,
                    backup_on_close=False, backup_timer=False)
    yield w
    w.close()


@pytest.fixture()
def con(tmp_path):
    c = open_db(tmp_path / "records.db")
    yield c
    c.close()


def _doc(con, tmp, name="CT abdomen 2026-03.pdf", kind="imaging", ocr=None):
    p = tmp / name
    p.write_bytes(b"%PDF-1.4 " + name.encode())
    return R.import_document(con, p, R.documents_dir(con), kind=kind, title=name,
                            doc_date="2026-03-02", provider="Lakeview Imaging",
                            ocr_text=ocr)


def test_importing_the_same_file_twice_keeps_one_original(con, tmp_path):
    first = _doc(con, tmp_path)
    second = _doc(con, tmp_path)
    assert first["created"] is True
    assert second["created"] is False
    assert second["document_id"] == first["document_id"]
    assert R.document_count(con) == 1


def test_original_is_copied_into_the_store_not_referenced(con, tmp_path):
    res = _doc(con, tmp_path)
    stored = R.document_path(con, res["document_id"])
    assert stored.exists()
    assert stored.read_bytes().startswith(b"%PDF-1.4")
    assert stored.parent != tmp_path          # a copy, not a pointer to the source


def test_a_document_with_extracted_text_is_not_signed_off(con, tmp_path):
    res = _doc(con, tmp_path, ocr="Creatinine 1.4 mg/dL (0.60-1.10)")
    detail = R.document_detail(con, res["document_id"])
    assert detail["extraction_state"] == "extracted"
    assert detail["verified_at_utc"] is None
    assert R.review_count(con) == 1


def test_measurement_keeps_the_reported_range_and_flag(con):
    R.add_measurement(con, "Creatinine", 1.4, "mg/dL", datetime(2026, 3, 2, 9, 0),
                      "America/Chicago", verification_status="confirmed",
                      ref_low=0.6, ref_high=1.1, ref_unit="mg/dL",
                      abnormal_flag="H", flag_source="reported",
                      lab_name="Quest", facility="Lakeview")
    row = R.list_measurements(con)[0]
    assert (row["ref_low"], row["ref_high"]) == (0.6, 1.1)
    assert row["abnormal_flag"] == "H"
    assert row["flag_source"] == "reported"
    assert row["local_date"] == "2026-03-02"


def test_reference_range_in_a_different_unit_is_refused(con):
    try:
        R.add_measurement(con, "Glucose", 5.4, "mmol/L", datetime(2026, 3, 2),
                          "America/Chicago", ref_low=70, ref_high=99, ref_unit="mg/dL")
    except ValueError as exc:
        assert "reference range unit" in str(exc)
    else:                                     # pragma: no cover
        raise AssertionError("a mismatched reference range was accepted")


def test_accepting_a_value_confirms_it_and_writes_provenance(con):
    eid = R.add_measurement(con, "Creatinine", 1.4, "mg/dL", datetime(2026, 3, 2, 9, 0),
                            "America/Chicago", verification_status="unverified")
    mid = con.execute("select measurement_id from measurement where event_id=?",
                      (eid,)).fetchone()[0]
    assert R.review_count(con) == 1
    R.set_verification(con, "measurement", mid, "confirmed", note="checked the PDF")
    assert R.review_count(con) == 0
    assert con.execute("select verification_status from measurement where "
                       "measurement_id=?", (mid,)).fetchone()[0] == "confirmed"
    prov = con.execute("select change_type, value_after_json, note from provenance "
                       "where record_table='measurement' and record_id=? "
                       "order by provenance_id desc limit 1", (mid,)).fetchone()
    assert prov["change_type"] == "verification"
    assert "confirmed" in prov["value_after_json"]
    assert prov["note"] == "checked the PDF"


def test_rejecting_keeps_the_row_but_empties_the_queue(con):
    eid = R.add_measurement(con, "Potassium", 5.6, "mmol/L", datetime(2026, 3, 2),
                            "America/Chicago", verification_status="unverified")
    mid = con.execute("select measurement_id from measurement where event_id=?",
                      (eid,)).fetchone()[0]
    R.set_verification(con, "measurement", mid, "rejected")
    assert R.review_count(con) == 0
    assert con.execute("select count(*) from measurement where measurement_id=?",
                       (mid,)).fetchone()[0] == 1
    status = con.execute("select verification_status from measurement where "
                        "measurement_id=?", (mid,)).fetchone()[0]
    assert status == "rejected"


def test_review_screen_accepts_the_first_row(app, win):
    R.add_measurement(win.con, "Creatinine", 1.4, "mg/dL",
                      datetime(2026, 11, 13, 7, 30), "America/Chicago",
                      verification_status="unverified")
    screen = open_review(win)
    app.processEvents()
    assert screen.row_count() == 1
    screen.rows[0].accept()
    app.processEvents()
    assert screen.row_count() == 0
    assert R.review_count(win.con) == 0
    assert "queue is clear" in win.status.message.text()


def test_review_badge_follows_the_queue(app, win):
    R.add_measurement(win.con, "Sodium", 141, "mmol/L",
                      datetime(2026, 11, 13, 8, 0), "America/Chicago",
                      verification_status="unverified")
    screen = open_review(win)
    app.processEvents()
    badge = win.rail.buttons["review"].badge_label
    assert not badge.isHidden() and badge.text() == "1"
    screen.rows[0].accept()
    app.processEvents()
    assert badge.isHidden()


def test_records_screen_shows_the_newest_document_and_its_inspector(app, win, tmp_path):
    _doc(win.con, tmp_path, name="CT abdomen 2026-03.pdf")
    screen = open_records(win)
    app.processEvents()
    assert screen.doc_count() == 1
    assert screen.first_title() == "CT abdomen 2026-03.pdf"
    assert screen.seg_buttons["docs"].text().endswith("1")
    texts = [lb.text() for lb in win.inspector.findChildren(type(win.status.message))]
    assert any("CT abdomen" in t for t in texts)


def test_document_filter_narrows_to_one_kind(app, win, tmp_path):
    _doc(win.con, tmp_path, name="CMP panel.pdf", kind="lab")
    _doc(win.con, tmp_path, name="Discharge summary.pdf", kind="discharge")
    screen = open_records(win)
    assert screen.doc_count() == 2
    screen.set_filter("lab")
    app.processEvents()
    assert screen.doc_count() == 1
    assert screen.first_title() == "CMP panel.pdf"


def test_measurement_segment_lists_labs(app, win):
    R.add_measurement(win.con, "eGFR", 52, "mL/min/1.73m2",
                      datetime(2026, 11, 12, 9, 0), "America/Chicago",
                      verification_status="confirmed", ref_low=60, ref_high=None,
                      ref_unit="mL/min/1.73m2")
    screen = open_records(win)
    screen.set_segment("labs")
    app.processEvents()
    assert screen.lab_count() == 1
    assert screen.stack.currentWidget() is screen.lab_view


def test_import_through_the_service_moves_a_real_file(con, tmp_path):
    src = tmp_path / "colonoscopy 2025.pdf"
    src.write_bytes(b"%PDF-1.7 colonoscopy")
    res = R.import_document(con, src, R.documents_dir(con), kind="report")
    assert res["created"] is True
    row = R.list_documents(con)[0]
    assert row["title"] == "colonoscopy 2025"
    assert row["byte_size"] == len(b"%PDF-1.7 colonoscopy")
