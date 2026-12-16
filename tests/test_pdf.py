from health.domain.timeutil import parse_local
from health.reporting.pdf import health_summary_pdf
from health.services import records
from health.services import nutrition as ns
from health.db.connection import open_db


def test_pdf_is_generated(tmp_path):
    con = open_db(tmp_path / "p.db")
    fid = ns.upsert_food(con, "Oatmeal",
                         nutrients={"energy_kcal": {"amt": 380, "unit": "kcal", "basis": "db"}})
    ns.log_meal(con, parse_local("2026-09-01 08:00"), "UTC",
                [{"food_id": fid, "quantity": 100, "unit": "g"}])
    records.add_measurement(con, "Creatinine", 1.24, "mg/dL",
                            parse_local("2026-09-02 09:00"), "UTC",
                            ref_low=0.6, ref_high=1.1, ref_text="0.60-1.10",
                            ref_unit="mg/dL", abnormal_flag="H", lab_name="Example Lab")
    out = health_summary_pdf(con, tmp_path / "r.pdf", "2026-09-01", "2026-09-30")
    data = out.read_bytes()
    assert data.startswith(b"%PDF")
    assert len(data) > 2000
    con.close()
