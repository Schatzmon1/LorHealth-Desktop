"""Report content, assembled from the database and gated by module toggles.

One builder produces a section list; the PDF renderer and a test both read that
list, so what is asserted is what gets printed.
"""
from __future__ import annotations

import json
from datetime import date

from ..services import clinical as CL
from ..services import meds as M
from ..services import modules as MOD
from ..services import records as R


def _range(con, start: str, end: str) -> dict:
    q = lambda sql, args=(): con.execute(sql, args).fetchall()
    return {
        "medications": q("""select substance_name, dose_amount, dose_unit, schedule_kind,
                                   times_local_json, starts_on, ends_on, status
                            from v_regimen_span
                            where starts_on <= ? and coalesce(ends_on,'9999-12-31') >= ?
                              and substance_id not in (select substance_id from substance
                                                       where deleted_at_utc is not null)
                            order by substance_name""", (end, start)),
        "labs": q("""select e.local_date, m.analyte, m.value_num, m.value_text, m.unit,
                            m.ref_low, m.ref_high, m.ref_text, m.abnormal_flag,
                            m.flag_source, m.lab_name, m.verification_status
                     from measurement m join health_event e on e.event_id = m.event_id
                     where m.kind='lab' and e.deleted_at_utc is null
                       and e.local_date between ? and ?
                     order by m.analyte, e.occurred_at_utc""", (start, end)),
        "symptoms": q("""select s.symptom_name, count(*) as episodes,
                                avg(s.severity) as avg_sev, max(s.severity) as max_sev,
                                max(e.local_date) as last_seen
                         from symptom_event s join health_event e on e.event_id = s.event_id
                         where e.deleted_at_utc is null and e.local_date between ? and ?
                         group by s.symptom_name order by episodes desc""", (start, end)),
    }


def build(con, start: str, end: str, *, title="Health summary", include=None) -> dict:
    """A dict of sections, each present only if the module is reportable."""
    if date.fromisoformat(end) < date.fromisoformat(start):
        raise ValueError(f"the period ends ({end}) before it starts ({start})")
    chosen = include or {}
    want = {name: (chosen.get(name) if name in chosen else MOD.reportable(con, name))
            for name, _l, _d in MOD.SELECTABLE}
    data = _range(con, start, end)

    sections: list[dict] = []

    if want.get("medications"):
        sections.append({"key": "medications", "title": "Medications active in period",
                         "rows": data["medications"]})

    if want.get("clinical_history"):
        sections.append({"key": "clinical_history", "title": "Medical history",
                         "conditions": CL.conditions(con)})
        sections.append({"key": "clinical_history", "title": "Procedures and imaging",
                         "procedures": CL.procedures(con)})

    if want.get("labs"):
        sections.append({"key": "labs", "title": "Laboratory results",
                         "rows": data["labs"]})

    if want.get("symptoms"):
        sections.append({"key": "symptoms", "title": "Symptoms", "rows": data["symptoms"]})

    if want.get("activity"):
        sections.append({"key": "activity", "title": "Activity",
                         "rows": con.execute(
                             """select * from v_activity_daily
                                where local_date between ? and ?
                                order by local_date desc""", (start, end)).fetchall()})

    if want.get("sleep"):
        sections.append({"key": "sleep", "title": "Sleep",
                         "rows": con.execute(
                             """select * from v_sleep_daily
                                where wake_date between ? and ?
                                order by wake_date desc""", (start, end)).fetchall()})

    if want.get("womens_health") and MOD.enabled(con, "womens_health"):
        from ..services import cycle as CY
        sections.append({"key": "womens_health", "title": "Reproductive health",
                         **CY.report_rows(con, start, end)})

    if want.get("nutrition"):
        sections.append({"key": "nutrition", "title": "Nutrition",
                         "rows": con.execute(
                             """select local_date, nutrient_code, total_amount, unit
                                from v_daily_nutrient_totals
                                where local_date between ? and ?
                                  and nutrient_code in ('energy_kcal','protein_g',
                                                        'sodium_mg','potassium_mg',
                                                        'phosphorus_mg')
                                order by local_date, nutrient_code""",
                             (start, end)).fetchall()})

    if want.get("associations"):
        sections.append({"key": "associations", "title": "Association analysis",
                         **_associations(con, start, end)})

    return {
        "title": title,
        "start": start, "end": end,
        "generated": date.today().isoformat(),
        "sections": sections,
        "excluded": [name for name, _l, _d in MOD.SELECTABLE if not want.get(name)],
        "completeness": _completeness(con, start, end),
    }


def _associations(con, start: str, end: str, lag_hours: float = 6.0) -> dict:
    """The same food → symptom scan the Patterns screen runs, over the report
    period. Every pair tested is returned, including the ones that found
    nothing: the number of tests is part of the result."""
    from ..analytics import candidates as C
    from ..analytics import exposure

    cands = C.candidates(con, start, end)
    results = []
    if cands.foods and cands.symptoms:
        results = exposure.scan(con, cands.foods, cands.symptoms, start, end,
                                lag_hours=lag_hours)
    first = results[0] if results else None
    return {
        "lag_hours": lag_hours,
        "rows": [r.as_dict() for r in results],
        "logged_days": first.logged_days if first else 0,
        "total_days": first.total_days if first else 0,
        "n_foods": len(cands.foods),
        "n_symptoms": len(cands.symptoms),
        "skipped_foods": len(cands.skipped_foods),
        "skipped_symptoms": len(cands.skipped_symptoms),
    }


def _completeness(con, start: str, end: str) -> dict:
    total_days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    dates = [r[0] for r in con.execute(
        """select distinct local_date from health_event
           where event_type='meal' and deleted_at_utc is null
             and local_date between ? and ? order by local_date""", (start, end))]
    logged = len(dates)
    return {
        "days": total_days,
        "logged_days": logged,
        "logged_dates": dates,
        "coverage_pct": round(100 * logged / total_days) if total_days else 0,
        "unverified": con.execute(
            "select count(*) from v_review_queue").fetchone()[0],
        "doses_pending": con.execute("select count(*) from v_dose_pending").fetchone()[0],
        "nights_without_duration": con.execute(
            """select count(*) from sleep_record
               where minutes_asleep is null and deleted_at_utc is null""").fetchone()[0],
    }
