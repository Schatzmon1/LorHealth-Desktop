"""Correcting a record that was already saved.

The database refuses to edit a logged meal in place — `trg_meal_item_snapshot_immutable`
aborts any update to quantity, unit or the nutrient vector. That is the point of
logging a snapshot: what you recorded is what your totals meant at the time.

So a correction is expressed the way the schema intends:

    void the old item           -> voided_at_utc set, reason recorded
    insert a replacement item    -> a new snapshot, new provenance row
    link them                    -> provenance note names the item it replaced

Nothing is overwritten and nothing silently disappears. Event-level fields that
are not snapshots — the time, the slot, the note — are updated directly, with a
provenance row per changed field.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from ..db.connection import tx
from ..domain import nutrition as nut
from ..domain.timeutil import parse_local, resolve

EDITABLE_EVENT_FIELDS = ("event_subtype", "notes", "local_time", "local_date")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _prov(con, table: str, record_id: int, field: str, change_type: str,
          *, before=None, after=None, source_ref=None, note=None,
          source_type="user_entered") -> None:
    con.execute(
        """insert into provenance (record_table, record_id, field, change_type,
           source_type, source_ref, value_before_json, value_after_json, note, actor)
           values (?,?,?,?,?,?,?,?,?,'local_user')""",
        (table, record_id, field, change_type, source_type, source_ref,
         json.dumps(before) if before is not None else None,
         json.dumps(after) if after is not None else None, note))


def meal_items(con, event_id: int) -> list[dict]:
    """Current (non-voided) items, with the values shown to the user."""
    rows = con.execute(
        """select meal_item_id, food_id, food_name_snapshot, brand_snapshot,
                  quantity, unit, grams
             from meal_item where event_id=? and voided_at_utc is null
             order by meal_item_id""", (event_id,)).fetchall()
    return [dict(r) for r in rows]


def void_item(con, item_id: int, reason: str = "corrected") -> None:
    row = con.execute("select event_id, quantity, unit from meal_item where meal_item_id=?",
                      (item_id,)).fetchone()
    if row is None:
        raise ValueError(f"no meal_item {item_id}")
    if con.execute("select voided_at_utc from meal_item where meal_item_id=?",
                   (item_id,)).fetchone()[0]:
        raise ValueError("that item is already voided")
    with tx(con):
        con.execute("update meal_item set voided_at_utc=? where meal_item_id=?",
                    (_now(), item_id))
        _prov(con, "meal_item", item_id, "*", "deletion",
              before={"quantity": row["quantity"], "unit": row["unit"]},
              note=f"voided: {reason}")


def replace_item(con, item_id: int, *, quantity: float, unit: str,
                 reason: str = "quantity corrected") -> dict:
    """Void one item and insert a replacement snapshot in a single transaction."""
    old = con.execute(
        """select event_id, food_id, food_name_snapshot, brand_snapshot,
                  quantity, unit, grams, nutrients_json, snapshot_source,
                  snapshot_version
             from meal_item where meal_item_id=? and voided_at_utc is null""",
        (item_id,)).fetchone()
    if old is None:
        raise ValueError("item not found or already voided")
    if quantity <= 0:
        raise ValueError("quantity must be greater than zero")
    food = con.execute("select * from food where food_id=?", (old["food_id"],)).fetchone()
    vec, grams, ref = _rescale(old, food, float(quantity), unit)

    with tx(con):
        con.execute("update meal_item set voided_at_utc=? where meal_item_id=?",
                    (_now(), item_id))
        cur = con.execute(
            """insert into meal_item (event_id, food_id, food_name_snapshot,
               brand_snapshot, quantity, unit, grams, nutrients_json,
               snapshot_source, snapshot_version, verification_status)
               values (?,?,?,?,?,?,?,?,?,?,'confirmed')""",
            (old["event_id"], old["food_id"], old["food_name_snapshot"],
             old["brand_snapshot"], float(quantity), unit, grams,
             json.dumps(vec), ref, int(old["snapshot_version"] or 1) + 1))
        new_id = int(cur.lastrowid)
        _prov(con, "meal_item", new_id, "*", "correction",
              before={"quantity": old["quantity"], "unit": old["unit"]},
              after={"quantity": quantity, "unit": unit},
              source_ref=ref, source_type="reference_db",
              note=f"{reason}; replaces meal_item {item_id}")
        con.execute("update meal_item set superseded_by_item_id=? where meal_item_id=?",
                    (new_id, item_id))
        _prov(con, "meal_item", item_id, "*", "deletion",
              before={"quantity": old["quantity"], "unit": old["unit"]},
              note=f"superseded by meal_item {new_id}")
    return {"item_id": new_id, "voided": item_id, "event_id": old["event_id"],
            "grams": grams}


def _rescale(old, food, quantity: float, unit: str):
    """New snapshot for a corrected portion of an item already logged.

    The values the item was logged with are scaled, not re-read from the
    catalog: a catalog edit made since must not leak into history through a
    quantity correction. Only when the new portion cannot be related to the old
    one (a different unit with no gram weight on either side) is the catalog
    used, and the source reference then says so.
    """
    old_vec = json.loads(old["nutrients_json"])
    factor = None
    new_grams = nut.resolve_grams(food, quantity, unit) if food is not None else None
    if unit == old["unit"]:
        factor = quantity / float(old["quantity"])
        if old["grams"] is not None:
            new_grams = float(old["grams"]) * factor
    elif old["grams"] and new_grams:
        factor = new_grams / float(old["grams"])
    if factor is not None:
        vec = {code: {**v, "amt": None if v.get("amt") is None
                      else round(float(v["amt"]) * factor, 4)}
               for code, v in old_vec.items()}
        return vec, new_grams, old["snapshot_source"]
    if food is None:
        raise ValueError("this portion can't be related to the one logged, and the "
                         "food is no longer in the catalog; enter it in the same unit")
    vec, grams = nut.snapshot(food, quantity, unit)
    ref = f"{food['source_code'] or 'custom'}@{food['source_version'] or 'n/a'}"
    return vec, grams, f"{ref} (re-read from catalog: unit changed)"


def add_item(con, event_id: int, *, food_id: int, quantity: float, unit: str) -> dict:
    food = con.execute("select * from food where food_id=?", (food_id,)).fetchone()
    if food is None:
        raise ValueError(f"unknown food_id {food_id}")
    vec, grams = nut.snapshot(food, float(quantity), unit)
    ref = f"{food['source_code'] or 'custom'}@{food['source_version'] or 'n/a'}"
    with tx(con):
        cur = con.execute(
            """insert into meal_item (event_id, food_id, food_name_snapshot,
               brand_snapshot, quantity, unit, grams, nutrients_json,
               snapshot_source, verification_status)
               values (?,?,?,?,?,?,?,?,?,'confirmed')""",
            (event_id, food_id, food["name"], food["brand"], float(quantity),
             unit, grams, json.dumps(vec), ref))
        item_id = int(cur.lastrowid)
        _prov(con, "meal_item", item_id, "*", "origin", source_ref=ref,
              source_type="reference_db",
              after={"quantity": quantity, "unit": unit},
              note="added during correction")
    return {"item_id": item_id, "event_id": event_id, "grams": grams}


def update_event(con, event_id: int, *, local_date: str | None = None,
                 local_time: str | None = None, subtype: str | None = None,
                 notes: str | None = None, tz_name: str = "UTC") -> dict:
    """Event metadata is not a snapshot, so it is corrected in place — logged."""
    row = con.execute("select * from health_event where event_id=? and "
                      "deleted_at_utc is null", (event_id,)).fetchone()
    if row is None:
        raise ValueError("event not found")
    if (local_date is not None or local_time is not None) and \
            row["event_type"] in ("dose", "sleep", "activity"):
        raise ValueError(f"a {row['event_type']} entry's time is edited from its own "
                         "screen, where its other dates move with it")
    changes = {}
    if local_date is not None and local_date != row["local_date"]:
        changes["local_date"] = (row["local_date"], local_date)
    if local_time is not None:
        want = local_time if len(local_time) > 5 else local_time + ":00"
        if want != (row["local_time"] or ""):
            changes["local_time"] = (row["local_time"], want)
    if subtype is not None and subtype != (row["event_subtype"] or ""):
        changes["event_subtype"] = (row["event_subtype"], subtype)
    if notes is not None and notes != (row["notes"] or ""):
        changes["notes"] = (row["notes"], notes)

    # a moved time changes the UTC instant too, otherwise the timeline sorts wrong
    stamp = None
    if "local_date" in changes or "local_time" in changes:
        d = changes.get("local_date", (None, row["local_date"]))[1]
        t = (changes.get("local_time", (None, row["local_time"]))[1] or "00:00")[:5]
        stamp = resolve(parse_local(f"{d} {t}"), row["tz_name"] or tz_name)
        changes["occurred_at_utc"] = (row["occurred_at_utc"], stamp.occurred_at_utc)
        if stamp.tz_offset_minutes != row["tz_offset_minutes"]:
            changes["tz_offset_minutes"] = (row["tz_offset_minutes"],
                                            stamp.tz_offset_minutes)

    if not changes:
        return {"event_id": event_id, "changed": []}

    with tx(con):
        sets = ", ".join(f"{k}=?" for k in changes)
        con.execute(f"update health_event set {sets} where event_id=?",
                    [v[1] for v in changes.values()] + [event_id])
        for field, (before, after) in changes.items():
            _prov(con, "health_event", event_id, field, "correction",
                  before=before, after=after, note="edited in the app")
    return {"event_id": event_id, "changed": sorted(changes),
            "warnings": stamp.warnings if stamp else []}


def delete_event(con, event_id: int, reason: str = "removed by user") -> None:
    """Soft delete. The row and its items stay for the audit trail."""
    row = con.execute("select deleted_at_utc from health_event where event_id=?",
                      (event_id,)).fetchone()
    if row is None:
        raise ValueError("event not found")
    if row[0]:
        raise ValueError("already deleted")
    with tx(con):
        con.execute("update health_event set deleted_at_utc=? where event_id=?",
                    (_now(), event_id))
        _prov(con, "health_event", event_id, "*", "deletion", note=reason)
