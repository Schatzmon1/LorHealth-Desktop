"""Timeline rows: one event stream across every domain.

Row heights are uniform on purpose. A QListView can only virtualise cheaply when
it does not have to measure every item to compute the scrollbar extent — with
100k rows and variable heights that measurement alone takes seconds. So day
headers are the same height as event rows and draw a band instead of a full row;
grouping comes from the header paint, not from a different size.
"""
from __future__ import annotations

from dataclasses import dataclass, field

TYPES = {
    "meal": "Meal",
    "dose": "Dose",
    "symptom": "Symptom",
    "measurement": "Lab",
    "document": "Document",
    "note": "Note",
    "reproductive": "Cycle",
}
#: event types that belong to a sensitive module and vanish when it is off
SENSITIVE_TYPES = {"reproductive": "womens_health"}
FILTERS = [
    ("all", "Everything", None),
    ("meal", "Meals", ("meal",)),
    ("dose", "Doses", ("dose",)),
    ("symptom", "Symptoms", ("symptom",)),
    ("measurement", "Labs", ("measurement",)),
]
RANGES = [(7, "7 days"), (30, "30 days"), (90, "90 days"), (0, "All")]


@dataclass(slots=True)
class Row:
    kind: str                 # "header" | "event"
    date: str = ""
    weekday: str = ""
    count: int = 0
    event_id: int = 0
    event_type: str = ""
    time: str = ""
    title: str = ""
    detail: str = ""
    source_type: str = ""
    verification: str = ""
    dose_status: str = ""


def hidden_types(con) -> tuple[str, ...]:
    """Types whose module is switched off: they stay stored but are not shown."""
    from . import modules as MOD
    return tuple(t for t, m in SENSITIVE_TYPES.items() if not MOD.enabled(con, m))


def _where(types, start, end, exclude=()):
    clauses = ["1=1"]
    params: list = []
    if exclude:
        clauses.append("event_type not in (%s)" % ",".join("?" * len(exclude)))
        params.extend(exclude)
    if types:
        clauses.append("event_type in (%s)" % ",".join("?" * len(types)))
        params.extend(types)
    if start:
        clauses.append("local_date >= ?")
        params.append(start)
    if end:
        clauses.append("local_date <= ?")
        params.append(end)
    return " and ".join(clauses), params


def count(con, *, types=None, start=None, end=None) -> int:
    where, params = _where(types, start, end, hidden_types(con))
    return con.execute(f"select count(*) from v_timeline where {where}",
                       params).fetchone()[0]


def _describe(row) -> tuple[str, str]:
    """(title, detail) per event type. Never invents a value that is absent."""
    kind = row["event_type"]
    if kind == "meal":
        items = con_note = ""
        return (row["event_subtype"] or "Meal").title(), f"{row['meal_item_count']} item(s)"
    if kind == "dose":
        status = (row["dose_status"] or "scheduled")
        return "Dose", status
    if kind == "symptom":
        sev = row["symptom_severity"]
        return (row["symptom_name"] or "Symptom"), (f"severity {sev}/10" if sev is not None else "")
    if kind == "measurement":
        val = row["measurement_value"]
        unit = row["measurement_unit"] or ""
        return (row["measurement_analyte"] or "Measurement"), (
            f"{val:g} {unit}".strip() if val is not None else "")
    if kind == "reproductive":
        flow = row["event_subtype"]
        return "Cycle", (f"flow: {flow}" if flow else "symptoms or a note")
    if kind == "document":
        return (row["document_title"] or "Document"), ""
    return (row["event_type"] or "Note").title(), (row["notes"] or "")[:60]


def load(con, *, types=None, start=None, end=None, limit=None) -> tuple[list[Row], dict]:
    """Events newest first, with a header row inserted at each day boundary."""
    where, params = _where(types, start, end, hidden_types(con))
    sql = (f"select * from v_timeline where {where} "
           f"order by occurred_at_utc desc, event_id desc")
    if limit:
        sql += f" limit {int(limit)}"
    rows: list[Row] = []
    per_day: dict[str, int] = {}
    last_date = None
    fetched = con.execute(sql, params).fetchall()
    for r in fetched:
        d = r["local_date"]
        per_day[d] = per_day.get(d, 0) + 1
        if d != last_date:
            from datetime import date
            wd = date.fromisoformat(d).strftime("%A")
            rows.append(Row(kind="header", date=d, weekday=wd, count=0))
            last_date = d
        title, detail = _describe(r)
        rows.append(Row(
            kind="event", date=d, event_id=r["event_id"], event_type=r["event_type"],
            time=(r["local_time"] or "")[:5], title=title, detail=detail,
            source_type=r["source_type"] or "", verification=r["verification_status"] or "",
            dose_status=r["dose_status"] or ""))
    # header counts are only known after the pass
    counts = {}
    for row in rows:
        if row.kind == "header":
            counts[row.date] = 0
    for row in rows:
        if row.kind == "event":
            counts[row.date] = counts.get(row.date, 0) + 1
    for row in rows:
        if row.kind == "header":
            row.count = counts.get(row.date, 0)
    stats = {"events": len(fetched), "rows": len(rows), "days": len(per_day)}
    return rows, stats


def event_detail(con, event_id: int) -> dict:
    """Everything the inspector shows: the fields plus their provenance."""
    row = con.execute("select * from v_timeline where event_id=?", (event_id,)).fetchone()
    if row is None:
        return {}
    # Provenance is attached to whichever record actually holds the value: a
    # meal's nutrients live on meal_item, so its source rows are there, not on
    # the event. Both are collected and labelled, never merged silently.
    prov = con.execute(
        """select record_table, record_id, field, change_type, source_type,
                  source_ref, confidence, recorded_at_utc, note
             from provenance
            where (record_table='health_event' and record_id=?)
               or (record_table='meal_item' and record_id in
                     (select meal_item_id from meal_item where event_id=?))
            order by record_table, field, provenance_id""",
        (event_id, event_id)).fetchall()
    items = con.execute(
        """select food_name_snapshot, quantity, unit, grams
             from meal_item where event_id=? and voided_at_utc is null""",
        (event_id,)).fetchall() if row["event_type"] == "meal" else []
    tz = con.execute("select tz_name from health_event where event_id=?",
                     (event_id,)).fetchone()
    return {
        "event_id": event_id,
        "date": row["local_date"],
        "time": (row["local_time"] or "")[:5],
        "type": row["event_type"],
        "subtype": row["event_subtype"],
        "source_type": row["source_type"],
        "verification": row["verification_status"],
        "tz_name": tz["tz_name"] if tz else None,
        "offset": row["tz_offset_minutes"],
        "provenance": [dict(p) for p in prov],
        "items": [dict(i) for i in items],
        "notes": row["notes"],
    }
