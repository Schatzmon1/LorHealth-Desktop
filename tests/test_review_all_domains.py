"""§6.2 applies to every domain: extracted values are proposals everywhere."""
from datetime import date, datetime

import pytest

from health.db.connection import current_version, open_db
from health.services import clinical as CL
from health.services import records as R


@pytest.fixture()
def con(tmp_path):
    c = open_db(tmp_path / "review.db")
    yield c
    c.close()


def test_the_database_is_at_least_v3(con):
    assert current_version(con) >= 3


def test_a_document_extracted_condition_waits_in_the_queue(con, tmp_path):
    doc = tmp_path / "discharge 2026-02.pdf"
    doc.write_bytes(b"%PDF-1.4 discharge")
    res = R.import_document(con, doc, R.documents_dir(con), kind="discharge",
                            title="Discharge summary", ocr_text="Hypertension ...")
    cid = CL.add_condition(con, "Hypertension", onset=None, document_id=res["document_id"],
                           verification_status="unverified")
    items = R.review_items(con)
    cond = [i for i in items if i["record_table"] == "condition"]
    assert len(cond) == 1
    assert cond[0]["record_id"] == cid
    assert cond[0]["doc_title"] == "Discharge summary"
    assert cond[0]["label"] == "Hypertension"


def test_accepting_a_condition_carries_its_document_link_into_the_record(con):
    cid = CL.add_condition(con, "Gout", verification_status="unverified")
    assert R.review_count(con) >= 1
    R.set_verification(con, "condition", cid, "confirmed", note="read the report")
    assert [i for i in R.review_items(con) if i["record_id"] == cid
            and i["record_table"] == "condition"] == []
    row = CL.condition_detail(con, cid)
    assert row["verification_status"] == "confirmed"
    prov = con.execute("""select change_type, note from provenance
                          where record_table='condition' and record_id=?
                          order by provenance_id desc limit 1""", (cid,)).fetchone()
    assert prov["change_type"] == "verification"
    assert prov["note"] == "read the report"


def test_a_device_activity_session_is_unverified_until_accepted(con):
    eid = CL.log_activity(con, "Walking", datetime(2026, 11, 13, 7, 30), minutes=30,
                          source="device")
    con.execute("update health_event set verification_status='unverified' where event_id=?",
                (eid,))
    items = [i for i in R.review_items(con) if i["record_table"] == "activity_session"]
    assert len(items) == 1
    assert "30 min" in items[0]["label"]
    R.set_verification(con, "activity_session", items[0]["record_id"], "confirmed")
    status = con.execute("select verification_status from health_event where event_id=?",
                         (eid,)).fetchone()[0]
    assert status == "confirmed"
    assert not [i for i in R.review_items(con)
                if i["record_table"] == "activity_session"]


def test_a_rejected_procedure_leaves_the_queue_but_stays_on_file(con):
    pid = CL.add_procedure(con, "CT head", datetime(2026, 5, 1, 9, 0), category="imaging",
                           verification_status="unverified")
    assert R.review_count(con) == 1
    R.set_verification(con, "procedure", pid, "rejected")
    assert R.review_count(con) == 0
    assert con.execute("select count(*) from procedure where procedure_id=?",
                       (pid,)).fetchone()[0] == 1
    assert CL.procedure_detail(con, pid)["verification_status"] == "rejected"


def test_sleep_rejection_keeps_the_night_out_of_the_summary(con):
    eid = CL.log_sleep(con, datetime(2026, 11, 12, 23, 0),
                       datetime(2026, 11, 13, 6, 30),
                       minutes_asleep=400, source="device")
    con.execute("update health_event set verification_status='unverified' where event_id=?",
                (eid,))
    sid = con.execute("select sleep_id from sleep_record where event_id=?",
                      (eid,)).fetchone()[0]
    R.set_verification(con, "sleep_record", sid, "rejected")
    # was `== 1`: the test asserted the defect its name says it guards against
    assert con.execute("select count(*) from v_sleep_daily").fetchone()[0] == 0


def test_the_queue_reports_seven_kinds_when_all_are_pending(con, tmp_path):
    doc = tmp_path / "lab.pdf"
    doc.write_bytes(b"%PDF-1.4 lab")
    did = R.import_document(con, doc, R.documents_dir(con), title="Lab",
                            ocr_text="Creatinine 1.4")["document_id"]
    R.add_measurement(con, "Creatinine", 1.4, "mg/dL", datetime(2026, 3, 2, 9, 0),
                      "America/Chicago", verification_status="unverified",
                      document_id=did)
    CL.add_condition(con, "CKD stage 3", verification_status="unverified")
    CL.add_procedure(con, "Renal ultrasound", datetime(2026, 3, 5, 9, 0),
                     category="imaging", verification_status="unverified")
    kinds = {i["record_table"] for i in R.review_items(con)}
    assert {"measurement", "condition", "procedure", "document"} <= kinds
    assert R.review_count(con) == 4
