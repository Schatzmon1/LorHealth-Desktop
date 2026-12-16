from health.db.connection import open_db
from health.domain.timeutil import parse_local
from health.services import meds, records, search
from health.services import nutrition as ns


def build(tmp_path):
    con = open_db(tmp_path / "s.db")
    food = ns.upsert_food(con, "Oatmeal, cooked", source_code="FDC:173944",
                          nutrients={"energy_kcal": {"amt": 71, "unit": "kcal",
                                                     "basis": "db"}},
                          servings=[{"label": "cup", "grams": 234}])
    ns.upsert_food(con, "Coffee, brewed",
                   nutrients={"energy_kcal": {"amt": 1, "unit": "kcal", "basis": "db"}})
    ns.log_meal(con, parse_local("2026-11-13 08:15"), "UTC",
                [{"food_id": food, "quantity": 1, "unit": "cup"}], subtype="breakfast")
    sid = meds.add_substance(con, "Amlodipine")
    meds.start_regimen(con, sid, dose_amount=5, dose_unit="mg", times=["08:00"],
                       starts_on="2026-01-01", tz_name="UTC")
    meds.materialize_day(con, "2026-11-13")
    records.log_symptom(con, "Headache", parse_local("2026-11-13 14:00"), "UTC",
                        severity=6, category="headache")
    records.add_measurement(con, "Creatinine", 1.24, "mg/dL",
                            parse_local("2026-11-13 09:00"), "UTC",
                            ref_low=0.6, ref_high=1.1, ref_text="0.60-1.10",
                            ref_unit="mg/dL", lab_name="Example Lab",
                            verification_status="unverified")
    return con


def test_finds_meals_by_snapshot_name(tmp_path):
    con = build(tmp_path)
    hits = search.search(con, "oat")
    assert hits and hits[0].kind == "meal"
    assert "Oatmeal" in hits[0].title
    assert hits[0].date == "2026-11-13"
    assert hits[0].badge == "MEAL"


def test_finds_doses_symptoms_and_labs(tmp_path):
    con = build(tmp_path)
    assert any(h.kind == "dose" for h in search.search(con, "amlo"))
    assert any(h.kind == "symptom" for h in search.search(con, "head"))
    lab = search.search(con, "creat")
    assert lab and lab[0].kind == "measurement"
    assert "1.24" in lab[0].detail          # value shown, not implied


def test_finds_library_foods_not_yet_logged(tmp_path):
    con = build(tmp_path)
    hits = search.search(con, "coffee")
    assert any(h.kind == "food" and h.food_id for h in hits)


def test_searches_by_date(tmp_path):
    con = build(tmp_path)
    hits = search.search(con, "2026-11-13")
    assert len(hits) >= 2


def test_deleted_events_do_not_surface(tmp_path):
    con = build(tmp_path)
    before = len(search.search(con, "oat", limit=20))
    con.execute("update health_event set deleted_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ','now')"
                " where event_type='meal'")
    after = [h for h in search.search(con, "oat", limit=20) if h.kind == "meal"]
    assert before >= 1 and after == []


def test_empty_query_returns_nothing(tmp_path):
    con = build(tmp_path)
    assert search.search(con, "") == []
    assert search.search(con, "   ") == []
