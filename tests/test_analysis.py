import pytest

from health.analytics import exposure
from health.db.connection import open_db
from health.domain.timeutil import parse_local
from health.services import records
from health.services import nutrition as ns


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "a.db")
    yield c
    c.close()


def oat(con):
    return ns.upsert_food(con, "Oatmeal",
                          nutrients={"energy_kcal": {"amt": 380, "unit": "kcal", "basis": "db"}})


def day(con, fid, when, meal=True, symptom=False, severity=6, other=None):
    if meal:
        ns.log_meal(con, parse_local(f"{when} 08:00"), "UTC",
                    [{"food_id": fid, "quantity": 100, "unit": "g"}])
    if other is not None:
        ns.log_meal(con, parse_local(f"{when} 08:30"), "UTC",
                    [{"food_id": other, "quantity": 100, "unit": "g"}])
    if symptom:
        records.log_symptom(con, "Headache", parse_local(f"{when} 14:00"), "UTC",
                            severity=severity)


def test_insufficient_data_below_minimums(con):
    fid = oat(con)
    day(con, fid, "2026-09-01", True, True)
    day(con, fid, "2026-09-02", False, False)
    r = exposure.analyze(con, "Oatmeal", "Headache", "2026-09-01", "2026-09-02")
    assert r.level == "insufficient_data"
    assert r.warnings


def test_pattern_detected_with_correct_counts(con):
    fid = oat(con)
    toast = ns.upsert_food(con, "Toast",
                           nutrients={"energy_kcal": {"amt": 250, "unit": "kcal", "basis": "db"}})
    for i in range(16):
        when = f"2026-09-{i + 1:02d}"
        eat = i < 8
        sym = (i < 6) or (i == 12)
        day(con, fid, when, eat, sym, other=None if eat else toast)
    r = exposure.analyze(con, "Oatmeal", "Headache", "2026-09-01", "2026-09-16")
    assert (r.exposed_days, r.exposed_with) == (8, 6)
    assert (r.unexposed_days, r.unexposed_with) == (8, 1)
    assert r.ci_low > 0
    assert r.level in ("possible_association", "repeated_association")


def test_unlogged_days_do_not_enter_the_denominator(con):
    fid = oat(con)
    for i in range(20):
        day(con, fid, f"2026-10-{i + 1:02d}", True, i >= 10)
    r = exposure.analyze(con, "Oatmeal", "Headache", "2026-10-01", "2026-11-19")
    assert r.exposed_days == 20
    assert r.risk_exposed == 0.5
    assert "no_unexposed_comparison_days" in r.warnings
    assert r.level == "insufficient_data"


def test_lag_window_changes_attribution(con):
    fid = oat(con)
    # intake 20:00, symptom 02:00 next day: counts within 6h, not within 1h
    for i in range(6):
        when = f"2026-08-{i + 1:02d}"
        ns.log_meal(con, parse_local(f"{when} 20:00"), "UTC",
                    [{"food_id": fid, "quantity": 100, "unit": "g"}])
        nxt = f"2026-08-{i + 2:02d}" if i < 5 else "2026-08-07"
        records.log_symptom(con, "Heartburn", parse_local(f"{nxt} 02:00"), "UTC", severity=5)
    wide = exposure.analyze(con, "Oatmeal", "Heartburn", "2026-08-01", "2026-08-08", lag_hours=6)
    narrow = exposure.analyze(con, "Oatmeal", "Heartburn", "2026-08-01", "2026-08-08", lag_hours=1)
    assert wide.exposed_with > narrow.exposed_with


def test_statistics():
    assert 0.4 < exposure.fisher_p(3, 1, 1, 3) < 0.55
    q = exposure.bh_fdr([0.001, 0.01, 0.04, 0.5])
    assert q == sorted(q)
    assert abs(q[0] - 0.004) < 1e-9
    low, high = exposure.wilson(5, 10)
    assert low < 0.5 < high
