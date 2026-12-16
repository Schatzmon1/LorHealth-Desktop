import pytest

from health.db.connection import open_db
from health.domain import parser as P
from health.services import nutrition as ns


@pytest.fixture
def index(tmp_path):
    con = open_db(tmp_path / "p.db")
    ns.upsert_food(con, "Oatmeal, cooked", source_code="FDC:173944",
                   nutrients={"energy_kcal": {"amt": 71, "unit": "kcal", "basis": "db"}},
                   servings=[{"label": "cup", "grams": 234}])
    ns.upsert_food(con, "Coffee, brewed", source_code="FDC:171890",
                   nutrients={"energy_kcal": {"amt": 1, "unit": "kcal", "basis": "db"}},
                   servings=[{"label": "cup", "grams": 237}])
    ns.upsert_food(con, "Chicken salad, deli", brand="Example Deli",
                   nutrients={"energy_kcal": {"amt": 210, "unit": "kcal", "basis": "db"}})
    idx = P.FoodIndex.load(con)
    yield idx
    con.close()


def test_two_items_and_slot(index):
    pr = P.parse("I had oatmeal and coffee for breakfast", index)
    assert [i.food_name for i in pr.items] == ["Oatmeal, cooked", "Coffee, brewed"]
    assert pr.subtype == "breakfast"
    assert not pr.slot_assumed
    assert not pr.blocking


def test_quantity_is_parsed(index):
    pr = P.parse("chicken salad, 250 g, lunch", index)
    assert pr.items[0].quantity == 250
    assert pr.items[0].unit == "g"
    assert pr.subtype == "lunch"


def test_missing_quantity_is_an_assumption_not_a_guess(index):
    pr = P.parse("oatmeal for breakfast", index)
    item = pr.items[0]
    assert item.quantity == 1.0 and item.unit == "cup"
    assert any("quantity not stated" in a for a in item.assumptions)


def test_unknown_food_blocks_and_offers_candidates(index):
    pr = P.parse("pizza for dinner", index)
    assert pr.items[0].needs_food
    assert pr.blocking


def test_no_slot_is_flagged(index):
    pr = P.parse("oatmeal", index)
    assert pr.slot_assumed and "meal_slot_assumed" in pr.warnings


def test_time_hint(index):
    pr = P.parse("oatmeal at 8:15 for breakfast", index)
    assert pr.time_hint == (8, 15)


def test_proposal_blocks_save_when_blocking(index):
    pr = P.parse("pizza", index)
    assert pr.to_log_items() == [] or not pr.blocking
