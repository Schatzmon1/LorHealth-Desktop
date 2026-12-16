"""Reports: what is included, what is excluded, and what the PDF actually says."""
from datetime import date, datetime

import pytest

from health.db.connection import open_db
from health.reporting import pdf as PDF
from health.reporting import report as REP
from health.services import clinical as CL
from health.services import meds as M
from health.services import modules as MOD
from health.services import records as R

START, END = "2026-11-01", "2026-11-13"


@pytest.fixture()
def con(tmp_path):
    c = open_db(tmp_path / "rep.db")
    c.execute("""insert into profile (profile_id,display_name,birth_year,sex_at_birth,
                 settings_json,modules_json) values (1,'Local profile',1968,'female','{}',
                 '{"womens_health": false}')""")
    sid = M.add_substance(c, "Metoprolol", strength="25 mg")
    M.start_regimen(c, sid, dose_amount=25, dose_unit="mg", times=["08:00"],
                    starts_on="2026-11-01")
    R.add_measurement(c, "Creatinine", 1.4, "mg/dL", datetime(2026, 11, 5, 9, 0),
                      "America/Chicago", ref_low=0.6, ref_high=1.1, ref_unit="mg/dL",
                      abnormal_flag="H", flag_source="reported", lab_name="Lakeview Lab")
    R.add_measurement(c, "eGFR", 52, "mL/min/1.73m2", datetime(2026, 11, 5, 9, 0),
                      "America/Chicago", verification_status="unverified",
                      ref_low=60, ref_unit="mL/min/1.73m2")
    CL.add_condition(c, "Hypertension", onset=None, provider="Dr. Ruiz")
    CL.add_procedure(c, "Colonoscopy", datetime(2025, 4, 8, 9, 0), category="endoscopy",
                     facility="Lakeview", findings="Two 5 mm polyps removed")
    R.log_symptom(c, "bloating", datetime(2026, 11, 6, 14, 0), "America/Chicago",
                  severity=6, body_regions=["abdomen"])
    yield c
    c.close()


def _text(path) -> str:
    from pypdf import PdfReader
    return "\n".join(p.extract_text() or "" for p in PdfReader(str(path)).pages)


def test_report_includes_every_enabled_section(con, tmp_path):
    rep = REP.build(con, START, END)
    keys = [s["key"] for s in rep["sections"]]
    assert {"medications", "clinical_history", "labs", "symptoms"} <= set(keys)


def test_deselecting_a_module_removes_it_from_the_document(con, tmp_path):
    out = tmp_path / "no-labs.pdf"
    PDF.health_summary_pdf(con, out, START, END, include={"labs": False})
    text = _text(out)
    body, note = text.split("Sections not included")
    assert "Laboratory results" not in body
    # the design prints row labels in capitals
    assert "MEDICATIONS" in body and "Metoprolol" in body
    assert "Laboratory results" in note          # named, not silently dropped


def test_an_excluded_section_is_named_not_silently_dropped(con, tmp_path):
    out = tmp_path / "no-sym.pdf"
    PDF.health_summary_pdf(con, out, START, END, include={"symptoms": False})
    text = _text(out)
    body, note = text.split("Sections not included")
    assert "Symptoms" not in body
    assert "Symptoms" in note


def test_medical_history_prints_conditions_and_procedures(con, tmp_path):
    out = tmp_path / "hist.pdf"
    PDF.health_summary_pdf(con, out, START, END)
    text = _text(out)
    assert "MEDICAL HISTORY" in text and "Hypertension" in text
    assert "PROCEDURES & IMAGING" in text and "Colonoscopy" in text
    assert "Two 5 mm polyps removed" in text
    # an undocumented onset must not become a guessed date
    assert "not recorded" in text
    assert "2019" not in text


def test_labs_print_the_reported_range_and_a_flag(con, tmp_path):
    out = tmp_path / "labs.pdf"
    PDF.health_summary_pdf(con, out, START, END)
    text = _text(out)
    assert "Creatinine" in text
    assert "0.6–1.1" in text or "0.6-1.1" in text
    assert "Lakeview Lab" in text
    assert "1.4" in text


def test_an_unverified_value_is_marked_and_a_rejected_one_is_not_printed(con, tmp_path):
    out = tmp_path / "unverified.pdf"
    PDF.health_summary_pdf(con, out, START, END)
    text = _text(out)
    assert "eGFR" in text and "†" in text
    eid = con.execute("select measurement_id from measurement where analyte='eGFR'"
                      ).fetchone()[0]
    R.set_verification(con, "measurement", eid, "rejected")
    out2 = tmp_path / "rejected.pdf"
    PDF.health_summary_pdf(con, out2, START, END)
    assert "eGFR" not in _text(out2)


def test_sensitive_module_off_means_absent_from_the_report(con, tmp_path):
    assert MOD.reportable(con, "womens_health") is False
    out = tmp_path / "sensitive.pdf"
    PDF.health_summary_pdf(con, out, START, END)
    text = _text(out)
    assert "Reproductive health" not in text.split("Sections not included")[0]


def test_enabling_a_sensitive_module_opts_it_in_and_disabling_opts_it_out(con):
    MOD.set_module(con, "womens_health", True)
    assert MOD.reportable(con, "womens_health") is True
    MOD.set_module(con, "womens_health", False)
    assert MOD.enabled(con, "womens_health") is False
    assert MOD.reportable(con, "womens_health") is False


def test_report_cannot_include_a_disabled_sensitive_module(con):
    with pytest.raises(ValueError):
        MOD.set_in_reports(con, "womens_health", True)


def test_completeness_states_missing_data_rather_than_zero(con, tmp_path):
    out = tmp_path / "comp.pdf"
    PDF.health_summary_pdf(con, out, START, END)
    text = _text(out)
    assert "never zero" in text.replace("\n", " ")
    assert "confirmation" in text


def test_the_pdf_carries_no_external_references(con, tmp_path):
    out = tmp_path / "local.pdf"
    PDF.health_summary_pdf(con, out, START, END)
    from pypdf import PdfReader
    reader = PdfReader(str(out))
    raw = out.read_bytes()
    assert b"http://" not in raw and b"https://" not in raw
    assert "no data left this machine" in _text(out)
    assert len(reader.pages) >= 1


# -- association analysis ----------------------------------------------------
def _patterned(con):
    """Oatmeal on half the days, headache mostly on those days: enough to test."""
    from datetime import timedelta
    from health.domain.timeutil import parse_local
    from health.services import nutrition as ns
    oat = ns.upsert_food(con, "Oatmeal", nutrients={
        "energy_kcal": {"amt": 380, "unit": "kcal", "basis": "db"}})
    toast = ns.upsert_food(con, "Toast", nutrients={
        "energy_kcal": {"amt": 250, "unit": "kcal", "basis": "db"}})
    for i in range(12):
        iso = (date(2026, 11, 1) + timedelta(days=i)).isoformat()
        eat = i % 2 == 0
        ns.log_meal(con, parse_local(f"{iso} 08:00"), "UTC",
                    [{"food_id": oat if eat else toast, "quantity": 100, "unit": "g"}],
                    subtype="breakfast")
        if eat:
            R.log_symptom(con, "Nausea", parse_local(f"{iso} 10:00"), "UTC", severity=4)


def test_associations_are_off_unless_ticked(con):
    assert MOD.reportable(con, "associations") is False
    rep = REP.build(con, START, END)
    assert "associations" not in [s["key"] for s in rep["sections"]]
    assert "associations" in rep["excluded"]


def test_ticking_associations_prints_every_pair_tested(con, tmp_path):
    _patterned(con)
    rep = REP.build(con, START, END, include={"associations": True})
    sec = next(s for s in rep["sections"] if s["key"] == "associations")
    assert sec["rows"], "the scan found no pair to report"
    assert sec["logged_days"] == 12
    out = tmp_path / "assoc.pdf"
    PDF.health_summary_pdf(con, out, START, END, include={"associations": True})
    body = _text(out).replace("\n", " ").split("Sections not included")[0]
    assert "Association analysis" in body
    assert "Oatmeal" in body and "Nausea" in body
    assert "not what caused what" in body


def test_associations_with_too_little_data_say_so(con, tmp_path):
    out = tmp_path / "thin.pdf"
    PDF.health_summary_pdf(con, out, START, END, include={"associations": True})
    assert "too few recorded days" in _text(out).replace("\n", " ")