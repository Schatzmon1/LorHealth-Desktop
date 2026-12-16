"""Cross-record search behind the '/' palette.

One query string, three sources: logged events (meals, doses, symptoms, labs,
documents), the food library, and — handled by the caller — the command list.
Read-only by construction: this module never writes.

Meal labels come from `meal_item.food_name_snapshot`, not from the current
`food` row, so a renamed or deleted food still searches the way it was typed.
"""
from __future__ import annotations

from dataclasses import dataclass, field

EVENT_BADGE = {
    "meal": "MEAL", "dose": "DOSE", "symptom": "SYMPTOM",
    "measurement": "LAB", "document": "DOCUMENT", "note": "NOTE",
}

_EVENT_SQL = """
with ev as (
  select e.event_id, e.event_type, e.event_subtype, e.local_date,
         substr(coalesce(e.local_time, ''), 1, 5) as local_time,
         coalesce(
           (select group_concat(mi.food_name_snapshot, ', ')
              from meal_item mi
             where mi.event_id = e.event_id and mi.voided_at_utc is null),
           (select s.name from dose_event d
              join regimen r on r.regimen_id = d.regimen_id
              join substance s on s.substance_id = r.substance_id
             where d.event_id = e.event_id),
           (select sy.symptom_name from symptom_event sy
             where sy.event_id = e.event_id),
           (select m.analyte from measurement m where m.event_id = e.event_id),
           (select doc.title from document doc where doc.event_id = e.event_id),
           e.event_subtype, e.event_type
         ) as what,
         (select coalesce(cast(m.value_num as text) || ' ' || m.unit, m.value_text)
            from measurement m where m.event_id = e.event_id limit 1) as val
    from health_event e
   where e.deleted_at_utc is null
)
select * from ev
 where lower(what) like :pat
    or lower(coalesce(event_subtype, '')) like :pat
    or lower(event_type) like :pat
    or local_date like :pat
 order by local_date desc, local_time desc, event_id desc
 limit :limit
"""

_FOOD_SQL = """
select food_id, name, brand, kind
  from food
 where lower(name) like :pat or lower(coalesce(brand, '')) like :pat
 order by name
 limit :limit
"""


@dataclass
class Hit:
    kind: str                      # meal | dose | symptom | measurement | document | food
    title: str
    detail: str
    date: str | None = None
    event_id: int | None = None
    food_id: int | None = None
    payload: dict = field(default_factory=dict)

    @property
    def badge(self) -> str:
        return EVENT_BADGE.get(self.kind, "FOOD")

    @property
    def right(self) -> str:
        """Second column: when and which slot, never a guess."""
        bits = [x for x in (self.date, self.detail) if x]
        return "  ·  ".join(bits)


def _detail(row) -> str:
    slot = (row["event_subtype"] or row["event_type"] or "").strip()
    slot = slot.replace("_", " ").title()
    if row["val"]:
        return f"{row['local_time']}  ·  {slot}  ·  {row['val']}"
    return f"{row['local_time']}  ·  {slot}".strip(" ·")


def search_events(con, text: str, limit: int = 8) -> list[Hit]:
    pat = f"%{text.strip().lower()}%"
    rows = con.execute(_EVENT_SQL, {"pat": pat, "limit": limit}).fetchall()
    out = []
    for row in rows:
        kind = row["event_type"]
        out.append(Hit(kind=kind, title=(row["what"] or kind).strip(),
                       detail=_detail(row), date=row["local_date"],
                       event_id=row["event_id"]))
    return out


def search_foods(con, text: str, limit: int = 6) -> list[Hit]:
    pat = f"%{text.strip().lower()}%"
    rows = con.execute(_FOOD_SQL, {"pat": pat, "limit": limit}).fetchall()
    out = []
    for row in rows:
        where = row["brand"] or f"{row['kind'].replace('_', ' ')} · library"
        out.append(Hit(kind="food", title=row["name"], detail=where,
                       food_id=row["food_id"],
                       payload={"kind": row["kind"]}))
    return out


def search(con, text: str, limit: int = 8) -> list[Hit]:
    """Events first (they are what the user is looking for), foods after."""
    text = (text or "").strip()
    if len(text) < 1:
        return []
    hits = search_events(con, text, limit=limit)
    if len(hits) < limit:
        hits += search_foods(con, text, limit=limit - len(hits))
    return hits[:limit]
