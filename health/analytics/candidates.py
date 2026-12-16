"""What is worth testing: which foods and symptoms the data can support.

Scanning all pairs multiplies false positives, so the candidate lists are
filtered *before* the tests run: a food needs enough logged days to compare,
a symptom needs enough occurrences to be an outcome at all. Both counts are
returned so the UI can say why something was excluded.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Candidates:
    foods: list[str] = field(default_factory=list)
    symptoms: list[str] = field(default_factory=list)
    food_days: dict[str, int] = field(default_factory=dict)
    symptom_counts: dict[str, int] = field(default_factory=dict)
    skipped_foods: list[tuple[str, int]] = field(default_factory=list)
    skipped_symptoms: list[tuple[str, int]] = field(default_factory=list)


def candidates(con, start: str, end: str, *, min_food_days: int = 5,
               min_symptom_events: int = 3) -> Candidates:
    food_rows = con.execute(
        """select mi.food_name_snapshot as name,
                  count(distinct e.local_date) as days
           from health_event e join meal_item mi on mi.event_id = e.event_id
           where e.event_type='meal' and e.deleted_at_utc is null
             and mi.voided_at_utc is null and e.local_date between ? and ?
           group by mi.food_name_snapshot order by days desc""",
        (start, end)).fetchall()
    sym_rows = con.execute(
        """select s.symptom_name as name, count(*) as n
           from health_event e join symptom_event s on s.event_id = e.event_id
           where e.deleted_at_utc is null and e.local_date between ? and ?
           group by s.symptom_name order by n desc""",
        (start, end)).fetchall()

    out = Candidates()
    for row in food_rows:
        name, days = row["name"], row["days"]
        if days >= min_food_days:
            out.foods.append(name)
            out.food_days[name] = days
        else:
            out.skipped_foods.append((name, days))
    for row in sym_rows:
        name, n = row["name"], row["n"]
        if n >= min_symptom_events:
            out.symptoms.append(name)
            out.symptom_counts[name] = n
        else:
            out.skipped_symptoms.append((name, n))
    return out
