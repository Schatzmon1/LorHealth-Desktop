"""Exposure analysis with honest denominators.

The method is printed with every result, because the denominator is the whole
argument:

  unit of observation : local calendar day
  exposed day         : >=1 intake of the target food that day
  outcome on an exposed day : >=1 matching symptom whose onset falls in
                        [intake, intake + lag] of any intake that day (attributed
                        back to the exposure day, so overnight lag counts once)
  unexposed day       : a *logged* day (>=1 meal recorded) with no target-food
                        intake; outcome = any matching symptom that day
  denominator         : logged days only. A day with no records is NOT a
                        "no symptom" day. Treating silence as absence is the
                        easiest way to manufacture an association from
                        voluntary logging.
  statistic           : risk difference, Newcombe hybrid score interval (Wilson
                        per group); Fisher exact two-sided p in log space.
  minimums            : gated at min_exposed / min_unexposed; below that the
                        only honest output is a count, not an inference.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace
from datetime import timedelta

from ..domain.timeutil import day_range, parse_utc

METHOD = (
    "Day-level exposure analysis. Denominator = days with at least one logged meal. "
    "Exposed day = any intake of the food; outcome = symptom onset within the lag "
    "window after an intake that day. Unexposed comparison = logged days with no "
    "intake, same-day symptoms. Unlogged days are excluded from both groups."
)

LEVELS = ("insufficient_data", "possible_association", "repeated_association",
          "structured_observation", "no_clear_pattern")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def newcombe_rd(a: int, n1: int, c: int, n2: int, z: float = 1.96):
    """Risk difference with Newcombe's hybrid score interval."""
    if n1 == 0 or n2 == 0:
        return (0.0, -1.0, 1.0)
    p1, p2 = a / n1, c / n2
    l1, u1 = wilson(a, n1, z)
    l2, u2 = wilson(c, n2, z)
    rd = p1 - p2
    low = rd - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2)
    high = rd + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)
    return (rd, max(-1.0, low), min(1.0, high))


def _lchoose(n: int, k: int) -> float:
    if k < 0 or k > n:
        return -math.inf
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def fisher_p(a: int, b: int, c: int, d: int) -> float:
    """Two-sided Fisher exact test, computed in log space (stable for small n)."""
    n = a + b + c + d
    if n == 0:
        return 1.0
    r1, r2, c1 = a + b, c + d, a + c
    if r1 == 0 or r2 == 0 or c1 == 0 or c1 == n:
        return 1.0
    lden = _lchoose(n, c1)

    def lp(x: int) -> float:
        return _lchoose(r1, x) + _lchoose(r2, c1 - x) - lden

    observed = lp(a)
    lo, hi = max(0, c1 - r2), min(r1, c1)
    total = sum(math.exp(lp(x)) for x in range(lo, hi + 1) if lp(x) <= observed + 1e-9)
    return min(1.0, total)


def bh_fdr(pvals: list[float], alpha: float = 0.05) -> list[float]:
    """Benjamini-Hochberg adjusted q values."""
    m = len(pvals)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: pvals[i])
    q = [1.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        idx = order[rank - 1]
        running = min(running, pvals[idx] * m / rank)
        q[idx] = min(1.0, running)
    return q


@dataclass
class ExposureResult:
    food: str
    symptom: str
    lag_hours: float
    start: str
    end: str
    logged_days: int = 0
    total_days: int = 0
    coverage_pct: float = 0.0
    exposed_days: int = 0
    exposed_with: int = 0
    unexposed_days: int = 0
    unexposed_with: int = 0
    risk_exposed: float = 0.0
    risk_unexposed: float = 0.0
    risk_diff: float = 0.0
    ci_low: float = 0.0
    ci_high: float = 0.0
    p_value: float = 1.0
    q_value: float | None = None
    level: str = "insufficient_data"
    explanation: str = ""
    warnings: list[str] = field(default_factory=list)
    method: str = METHOD

    def as_dict(self) -> dict:
        return asdict(self)


def _logged_days(con, start: str, end: str) -> set[str]:
    return {r[0] for r in con.execute(
        """select distinct e.local_date from health_event e
           join meal_item mi on mi.event_id = e.event_id
           where e.event_type='meal' and e.deleted_at_utc is null
             and mi.voided_at_utc is null and mi.verification_status = 'confirmed'
             and e.local_date between ? and ?""",
        (start, end))}


def _intakes(con, term: str, start: str, end: str) -> dict[str, list]:
    like = f"%{term}%"
    rows = con.execute(
        """select e.local_date, e.occurred_at_utc from health_event e
           join meal_item mi on mi.event_id = e.event_id
           where e.deleted_at_utc is null and mi.voided_at_utc is null
             and mi.verification_status = 'confirmed'
             and (mi.food_name_snapshot like ? or coalesce(mi.brand_snapshot,'') like ?)
             and e.local_date between ? and ? order by e.occurred_at_utc""",
        (like, like, start, end)).fetchall()
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["local_date"], []).append(parse_utc(r["occurred_at_utc"]))
    return out


def _symptoms(con, term: str, start: str, end: str):
    like = f"%{term}%"
    return con.execute(
        """select e.local_date, e.occurred_at_utc, s.severity from health_event e
           join symptom_event s on s.event_id = e.event_id
           where e.deleted_at_utc is null and s.symptom_name like ?
             and e.local_date between ? and ? order by e.occurred_at_utc""",
        (like, start, end)).fetchall()


def _split_half_consistent(exposed_days, exposed_with_map) -> bool:
    if len(exposed_days) < 4:
        return False
    mid = len(exposed_days) // 2
    halves = (exposed_days[:mid], exposed_days[mid:])
    signs = []
    for half in halves:
        if not half:
            continue
        k = sum(1 for d in half if exposed_with_map.get(d))
        rate = k / len(half)
        signs.append(rate - 0.5)
    return len(signs) == 2 and (signs[0] > 0) == (signs[1] > 0)


def analyze(con, food: str, symptom: str, start: str, end: str, *,
            lag_hours: float = 6.0, min_exposed: int = 3,
            min_unexposed: int = 5) -> ExposureResult:
    days = day_range(start, end)
    logged = _logged_days(con, start, end)
    intakes = _intakes(con, food, start, end)
    symptom_rows = _symptoms(con, symptom, start, end)
    symptom_times = [parse_utc(r["occurred_at_utc"]) for r in symptom_rows]
    symptom_dates = {r["local_date"] for r in symptom_rows}

    exposed_days = sorted(d for d in logged if d in intakes)
    unexposed_days = sorted(d for d in logged if d not in intakes)

    window = timedelta(hours=lag_hours)
    hit: dict[str, bool] = {}
    for d in exposed_days:
        hit[d] = any(
            any(t0 <= s <= t0 + window for s in symptom_times)
            for t0 in intakes[d])

    exposed_with = sum(1 for d in exposed_days if hit[d])
    unexposed_with = sum(1 for d in unexposed_days if d in symptom_dates)

    n1, n2 = len(exposed_days), len(unexposed_days)
    rd, low, high = newcombe_rd(exposed_with, n1, unexposed_with, n2)
    p = fisher_p(exposed_with, n1 - exposed_with, unexposed_with, n2 - unexposed_with)

    result = ExposureResult(
        food=food, symptom=symptom, lag_hours=lag_hours, start=start, end=end,
        logged_days=len(logged), total_days=len(days),
        coverage_pct=round(100.0 * len(logged) / len(days), 1) if days else 0.0,
        exposed_days=n1, exposed_with=exposed_with,
        unexposed_days=n2, unexposed_with=unexposed_with,
        risk_exposed=round(exposed_with / n1, 4) if n1 else 0.0,
        risk_unexposed=round(unexposed_with / n2, 4) if n2 else 0.0,
        risk_diff=round(rd, 4), ci_low=round(low, 4), ci_high=round(high, 4),
        p_value=round(p, 6))

    if len(logged) / len(days) < 0.5:
        result.warnings.append("low_logging_coverage")
    if n2 == 0:
        result.warnings.append("no_unexposed_comparison_days")
    if n1 < min_exposed:
        result.warnings.append("few_exposures")
    result.warnings.append("unlogged_days_are_not_symptom_free")

    if n1 < min_exposed or n2 < min_unexposed:
        result.level = "insufficient_data"
        result.explanation = (
            f"Only {n1} exposed and {n2} unexposed logged day(s). Below the "
            f"{min_exposed}/{min_unexposed} minimum, no rate is reported as a finding.")
    elif low > 0 or high < 0:
        if n1 >= 2 * min_exposed and _split_half_consistent(exposed_days, hit):
            result.level = "repeated_association"
            result.explanation = (
                "The pattern holds in both halves of the period and the risk-difference "
                "interval excludes zero. Still an association in recorded data, not a cause.")
        else:
            result.level = "possible_association"
            result.explanation = (
                "Risk difference interval excludes zero, but the pattern was not shown "
                "to repeat across the period. Preliminary.")
    else:
        result.level = "no_clear_pattern"
        result.explanation = (
            "The recorded data do not distinguish exposed from unexposed days; the "
            "interval includes zero. That is not evidence of absence.")
    return result


def exposure_signature(con, food: str, start: str, end: str) -> tuple[str, ...]:
    """The set of days on which this food was eaten — its exposure pattern."""
    logged = _logged_days(con, start, end)
    intakes = _intakes(con, food, start, end)
    return tuple(sorted(d for d in logged if d in intakes))


def scan(con, foods, symptoms_list, start: str, end: str, *,
         lag_hours: float = 6.0, min_exposed: int = 3, min_unexposed: int = 5):
    """Test many pairs, correct for multiplicity, and refuse to double-count.

    Two foods eaten on exactly the same days are one exposure, not two
    independent findings. Treating them separately inflates the apparent amount
    of evidence and makes the FDR correction too lenient (BH assumes roughly
    independent tests). So foods are grouped by exposure pattern: one test per
    independent pattern, and every food in the group inherits that result,
    labelled with the foods it cannot be separated from.
    """
    groups: dict[tuple, list[str]] = {}
    for food in foods:
        groups.setdefault(exposure_signature(con, food, start, end), []).append(food)

    representatives = [members[0] for members in groups.values()]
    tested = [analyze(con, f, s, start, end, lag_hours=lag_hours,
                      min_exposed=min_exposed, min_unexposed=min_unexposed)
              for f in representatives for s in symptoms_list]
    qs = bh_fdr([r.p_value for r in tested])
    for r, q in zip(tested, qs):
        r.q_value = round(q, 6)

    results: list[ExposureResult] = []
    for rep in tested:
        members = groups[exposure_signature(con, rep.food, start, end)]
        for member in members:
            if member == rep.food:
                results.append(rep)
                continue
            clone = replace(rep, food=member)
            clone.warnings = rep.warnings + ["shared_exposure_pattern"]
            clone.explanation = (
                f"{rep.explanation} Eaten on exactly the same days as "
                f"{rep.food}, so the records cannot separate them.")
            results.append(clone)
    results.sort(key=lambda r: (r.p_value, r.food, r.symptom))
    return results
