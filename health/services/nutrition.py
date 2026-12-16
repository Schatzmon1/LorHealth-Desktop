"""Meal logging and daily nutrient totals."""
from __future__ import annotations

import json
from datetime import datetime

from ..db.connection import tx
from ..domain import nutrition as nut
from ..domain.timeutil import Stamp, resolve


def upsert_food(con, name, *, kind="custom", brand=None, source_code=None,
                source_version=None, basis_amount=100.0, basis_unit="g",
                nutrients=None, servings=None, food_id=None) -> int:
    payload = json.dumps(nutrients or {})
    serv = json.dumps(servings or [])
    with tx(con):
        if food_id:
            con.execute(
                """update food set name=?, brand=?, nutrients_json=?, servings_json=?,
                   basis_amount=?, basis_unit=?, source_version=? where food_id=?""",
                (name, brand, payload, serv, basis_amount, basis_unit, source_version, food_id))
            return int(food_id)
        cur = con.execute(
            """insert into food (kind,name,brand,source_code,source_version,basis_amount,
               basis_unit,nutrients_json,servings_json) values (?,?,?,?,?,?,?,?,?)""",
            (kind, name, brand, source_code, source_version, basis_amount,
             basis_unit, payload, serv))
        return int(cur.lastrowid)


def log_meal(con, when, tz_name: str, items, *, subtype=None, notes=None,
             source_type="user_entered") -> dict:
    stamp = when if isinstance(when, Stamp) else resolve(when, tz_name)
    if not items:
        raise ValueError("a meal needs at least one item")
    with tx(con):
        cur = con.execute(
            """insert into health_event (event_type,event_subtype,occurred_at_utc,
               tz_offset_minutes,tz_name,local_date,local_time,source_type,
               verification_status,notes) values ('meal',?,?,?,?,?,?,?,?,?)""",
            (subtype, stamp.occurred_at_utc, stamp.tz_offset_minutes, stamp.tz_name,
             stamp.local_date, stamp.local_time, source_type, "confirmed", notes))
        event_id = int(cur.lastrowid)
        item_ids = []
        for item in items:
            food = con.execute("select * from food where food_id=?",
                               (item["food_id"],)).fetchone()
            if food is None:
                raise ValueError(f"unknown food_id {item['food_id']}")
            vec, grams = nut.snapshot(food, float(item["quantity"]), item["unit"])
            ref = f"{food['source_code'] or 'custom'}@{food['source_version'] or 'n/a'}"
            c2 = con.execute(
                """insert into meal_item (event_id,food_id,food_name_snapshot,
                   brand_snapshot,quantity,unit,grams,nutrients_json,snapshot_source,
                   verification_status) values (?,?,?,?,?,?,?,?,?,?)""",
                (event_id, food["food_id"], food["name"], food["brand"],
                 float(item["quantity"]), item["unit"], grams, json.dumps(vec),
                 ref, "confirmed"))
            iid = int(c2.lastrowid)
            item_ids.append(iid)
            con.execute(
                """insert into provenance (record_table,record_id,field,change_type,
                   source_type,source_ref,value_after_json,actor)
                   values ('meal_item',?,'nutrients_json','origin','reference_db',?,?,'local_user')""",
                (iid, ref, json.dumps({"quantity": item["quantity"],
                                       "unit": item["unit"], "grams": grams})))
    return {"event_id": event_id, "item_ids": item_ids, "warnings": stamp.warnings}


def repeat_meal(con, event_id: int, when, tz_name: str) -> dict:
    rows = con.execute(
        "select * from meal_item where event_id=? and voided_at_utc is null",
        (event_id,)).fetchall()
    if not rows:
        raise ValueError("no items to repeat")
    if any(r["food_id"] is None for r in rows):
        raise ValueError("a food in this meal is no longer in the catalog; log it manually")
    items = [{"food_id": r["food_id"], "quantity": r["quantity"], "unit": r["unit"]}
             for r in rows]
    subtype = con.execute("select event_subtype from health_event where event_id=?",
                          (event_id,)).fetchone()[0]
    return log_meal(con, when, tz_name, items, subtype=subtype, notes="repeated meal")


def day_totals(con, day: str) -> dict:
    totals = con.execute(
        """select nutrient_code, display_name, unit, total_amount,
                  contributing_item_values, contributing_meals
           from v_daily_nutrient_totals where local_date=? order by nutrient_code""",
        (day,)).fetchall()
    meals = con.execute(
        """select count(*) from health_event where local_date=? and event_type='meal'
           and deleted_at_utc is null""", (day,)).fetchone()[0]
    mism = con.execute("select * from v_unit_mismatch where local_date=?", (day,)).fetchall()
    return {"date": day, "meals_logged": meals,
            "nutrients": [dict(r) for r in totals],
            "unit_mismatches": [dict(r) for r in mism]}
