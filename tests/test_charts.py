from datetime import date
from pathlib import Path

import pytest

from health.analytics import candidates, exposure
from health.db.connection import open_db
from health.domain.timeutil import parse_local
from health.reporting import charts
from health.services import records
from health.services import nutrition as ns


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "c.db")
    yield c
    c.close()


def seed(con, days=24):
    oat = ns.upsert_food(con, "Oatmeal", nutrients={
        "energy_kcal": {"amt": 380, "unit": "kcal", "basis": "db"}})
    toast = ns.upsert_food(con, "Toast", nutrients={
        "energy_kcal": {"amt": 250, "unit": "kcal", "basis": "db"}})
    for i in range(days):
        iso = f"2026-09-{i + 1:02d}"
        if i in (4, 5, 6):                      # unlogged days
            continue
        eat = i % 2 == 0
        ns.log_meal(con, parse_local(f"{iso} 08:00"), "UTC",
                    [{"food_id": oat if eat else toast, "quantity": 100, "unit": "g"}],
                    subtype="breakfast")
        if eat and i < 12:
            records.log_symptom(con, "Headache", parse_local(f"{iso} 13:00"), "UTC",
                                severity=6)
    return oat


def test_candidates_filters_by_support(con):
    seed(con)
    c = candidates.candidates(con, "2026-09-01", "2026-09-24")
    assert "Oatmeal" in c.foods and "Toast" in c.foods
    assert c.symptoms == ["Headache"]
    c2 = candidates.candidates(con, "2026-09-01", "2026-09-24", min_food_days=100)
    assert c2.foods == [] and c2.skipped_foods


def test_forest_plot_writes_a_png(con, tmp_path):
    seed(con)
    c = candidates.candidates(con, "2026-09-01", "2026-09-24")
    results = exposure.scan(con, c.foods, c.symptoms, "2026-09-01", "2026-09-24")
    out = charts.forest_plot(results, tmp_path / "f.png", title="test")
    p = Path(out["path"])
    assert p.is_file() and p.stat().st_size > 8000
    assert p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_forest_plot_rejects_an_empty_list(tmp_path):
    with pytest.raises(ValueError):
        charts.forest_plot([], tmp_path / "x.png")


def test_ribbon_marks_unlogged_days_as_missing(con, tmp_path):
    seed(con)
    out = charts.day_ribbon(con, "Oatmeal", "Headache", "2026-09-01", "2026-09-24",
                            6.0, tmp_path / "r.png")
    assert out["days"] == 24
    assert out["unlogged"] == 3          # the gap is counted, not hidden
    assert out["logged"] == 21
    assert out["exposed"] == 10
    assert Path(out["path"]).stat().st_size > 8000


def test_charts_do_not_touch_the_network(con, tmp_path):
    from health import guard
    seed(con)
    assert guard.is_installed() is True
    c = candidates.candidates(con, "2026-09-01", "2026-09-24")
    results = exposure.scan(con, c.foods, c.symptoms, "2026-09-01", "2026-09-24")
    charts.forest_plot(results, tmp_path / "f.png")
    charts.day_ribbon(con, "Oatmeal", "Headache", "2026-09-01", "2026-09-24",
                      6.0, tmp_path / "r.png")
