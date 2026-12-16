import pytest

from health.db.connection import open_db
from health.domain.timeutil import parse_local
from health.services import corrections, timeline
from health.services import nutrition as ns


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "c.db")
    yield c
    c.close()


def meal(con, when="2026-11-13 08:15", qty=100, subtype="breakfast", tz="UTC"):
    food = ns.upsert_food(con, "Oatmeal", source_code="FDC:173944",
                          source_version="2026-10",
                          nutrients={"energy_kcal": {"amt": 380, "unit": "kcal",
                                                     "basis": "db"}},
                          servings=[{"label": "cup", "grams": 234}])
    r = ns.log_meal(con, parse_local(when), tz,
                    [{"food_id": food, "quantity": qty, "unit": "g"}],
                    subtype=subtype)
    return food, r["event_id"], r["item_ids"][0]


def kcal(con, day="2026-11-13"):
    rows = con.execute("select total_amount from v_daily_nutrient_totals "
                       "where local_date=? and nutrient_code='energy_kcal'", (day,))
    row = rows.fetchone()
    return row[0] if row else None


def test_replace_item_voids_old_and_keeps_totals_correct(con):
    food, eid, iid = meal(con, qty=100)
    assert kcal(con) == pytest.approx(380)
    out = corrections.replace_item(con, iid, quantity=50, unit="g")
    assert kcal(con) == pytest.approx(190)          # only the replacement counts
    assert out["voided"] == iid and out["item_id"] != iid


def test_old_item_is_voided_not_deleted(con):
    food, eid, iid = meal(con)
    corrections.replace_item(con, iid, quantity=200, unit="g")
    rows = con.execute("select meal_item_id, voided_at_utc "
                       "from meal_item order by meal_item_id").fetchall()
    assert len(rows) == 2                            # nothing was deleted
    assert rows[0]["voided_at_utc"]                  # superseded, audited
    assert rows[1]["voided_at_utc"] is None


def test_replacement_records_both_sides_of_the_change(con):
    food, eid, iid = meal(con, qty=100)
    new = corrections.replace_item(con, iid, quantity=250, unit="g")
    rows = con.execute(
        """select record_id, change_type, value_before_json, value_after_json, note
             from provenance where record_table='meal_item' order by provenance_id"""
    ).fetchall()
    kinds = {r["change_type"] for r in rows}
    assert {"origin", "correction", "deletion"} <= kinds
    corr = next(r for r in rows if r["change_type"] == "correction")
    assert corr["record_id"] == new["item_id"]
    assert '"100' in corr["value_before_json"] or "100" in corr["value_before_json"]
    assert "250" in corr["value_after_json"]
    assert str(iid) in corr["note"]


def test_snapshot_immutability_still_blocks_a_naive_edit(con):
    """The correction path must not have weakened the trigger."""
    food, eid, iid = meal(con)
    with pytest.raises(Exception, match="immutable"):
        con.execute("update meal_item set quantity=999 where meal_item_id=?", (iid,))


def test_replacing_twice_is_a_chain(con):
    food, eid, iid = meal(con, qty=100)
    a = corrections.replace_item(con, iid, quantity=200, unit="g")
    b = corrections.replace_item(con, a["item_id"], quantity=300, unit="g")
    live = corrections.meal_items(con, eid)
    assert len(live) == 1 and live[0]["meal_item_id"] == b["item_id"]
    assert live[0]["quantity"] == 300
    assert kcal(con) == pytest.approx(1140)


def test_replacing_a_voided_item_is_refused(con):
    food, eid, iid = meal(con)
    corrections.replace_item(con, iid, quantity=200, unit="g")
    with pytest.raises(ValueError, match="already voided"):
        corrections.replace_item(con, iid, quantity=300, unit="g")


def test_quantity_must_be_positive(con):
    food, eid, iid = meal(con)
    with pytest.raises(ValueError, match="greater than zero"):
        corrections.replace_item(con, iid, quantity=0, unit="g")


def test_add_item_mid_meal(con):
    food, eid, iid = meal(con, qty=100)
    corrections.add_item(con, eid, food_id=food, quantity=50, unit="g")
    items = corrections.meal_items(con, eid)
    assert len(items) == 2
    assert kcal(con) == pytest.approx(570)


def test_moving_a_meal_time_updates_the_utc_instant(con):
    food, eid, iid = meal(con, when="2026-11-13 08:15")
    before = con.execute("select occurred_at_utc, local_time from health_event").fetchone()
    out = corrections.update_event(con, eid, local_time="09:45")
    after = con.execute("select occurred_at_utc, local_time from health_event").fetchone()
    assert after["local_time"] == "09:45:00"
    assert after["occurred_at_utc"] != before["occurred_at_utc"]
    assert "occurred_at_utc" in out["changed"]


def test_moving_a_meal_to_another_day_moves_totals(con):
    food, eid, iid = meal(con, when="2026-11-13 08:15")
    corrections.update_event(con, eid, local_date="2026-11-12")
    assert kcal(con, "2026-11-13") is None
    assert kcal(con, "2026-11-12") == pytest.approx(380)


def test_update_records_a_provenance_row_per_field(con):
    food, eid, iid = meal(con, subtype="breakfast")
    out = corrections.update_event(con, eid, subtype="lunch", notes="moved to lunch")
    assert set(out["changed"]) == {"event_subtype", "notes"}
    rows = con.execute("""select field, change_type from provenance
                          where record_table='health_event'""").fetchall()
    fields = {r["field"] for r in rows}
    assert {"event_subtype", "notes"} <= fields
    assert all(r["change_type"] == "correction" for r in rows)


def test_no_op_update_writes_nothing(con):
    food, eid, iid = meal(con, subtype="breakfast")
    out = corrections.update_event(con, eid, subtype="breakfast")
    assert out["changed"] == []
    assert con.execute("select count(*) from provenance where "
                       "record_table='health_event'").fetchone()[0] == 0


def test_delete_is_soft_and_removes_from_totals(con):
    food, eid, iid = meal(con)
    corrections.delete_event(con, eid)
    assert kcal(con) is None
    assert con.execute("select count(*) from health_event").fetchone()[0] == 1
    assert con.execute("select deleted_at_utc from health_event").fetchone()[0]


def test_deleting_twice_is_refused(con):
    food, eid, iid = meal(con)
    corrections.delete_event(con, eid)
    with pytest.raises(ValueError, match="already deleted"):
        corrections.delete_event(con, eid)


def test_corrected_event_still_appears_in_the_timeline(con):
    food, eid, iid = meal(con)
    corrections.replace_item(con, iid, quantity=250, unit="g")
    rows, stats = timeline.load(con)
    assert stats["events"] == 1
    detail = timeline.event_detail(con, eid)
    assert detail["items"][0]["quantity"] == 250
