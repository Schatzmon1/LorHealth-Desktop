"""Typed meal sentences against the real built-in food list.

What a person actually types ("2 eggs, white toast, coffee with creme and orange
juice") must come back as the everyday foods, in portions a person would mean,
and in units the food can really be weighed in, so Save never fails later.
"""
from datetime import datetime

import pytest

from health.db.connection import open_db
from health.domain import nutrition as dn
from health.domain import parser as P
from health.services import foodpack as FP
from health.services import nutrition as ns


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    c = open_db(tmp_path_factory.mktemp("sentences") / "s.db")
    FP.ensure_pack(c)
    yield c
    c.close()


def parse(con, text):
    return P.parse(text, FP.FastFoodIndex.load(con))


def picked(pr):
    return [(i.food_name, i.quantity, i.unit) for i in pr.items]


def test_the_breakfast_sentence_matches_everyday_foods_and_portions(con):
    pr = parse(con, "2 eggs, white toast, coffee with creme and orange juice")
    got = picked(pr)
    assert got[0] == ("Egg, whole, cooked, scrambled", 2.0, "large")
    assert got[1][0].startswith("Bread, white") and got[1][1:] == (1.0, "slice")
    assert got[2] == ("Beverages, coffee, brewed, prepared with tap water", 1.0, "cup")
    assert got[3] == ("Cream, fluid, half and half", 1.0, "tbsp")      # not cookies
    assert got[4][0].startswith("Orange juice") and got[4][1:] == (1.0, "cup")
    assert not pr.blocking
    # every assumed amount is still shown to the user before saving
    assert sum("quantity not stated" in a for a in pr.warnings) == 4


def test_a_cup_of_and_half_and_half_and_a_glass(con):
    pr = parse(con, "a cup of coffee with half and half and a glass of orange juice")
    names = [i.food_name for i in pr.items]
    assert names[0].startswith("Beverages, coffee, brewed")
    assert names[1] == "Cream, fluid, half and half"
    assert len(pr.items) == 3                      # "half and half" stayed one food
    oj = pr.items[2]
    assert oj.food_name.startswith("Orange juice") and oj.unit == "cup"
    assert any("glass" in a and "1 cup" in a for a in oj.assumptions)


def test_slices_of_toast_can_be_saved(con):
    pr = parse(con, "2 slices of toast")
    item = pr.items[0]
    assert (item.quantity, item.unit) == (2.0, "slice") and not pr.blocking
    meal = ns.log_meal(con, datetime(2026, 11, 13, 8, 0), "UTC", pr.to_log_items())
    assert meal["item_ids"]


def test_cups_of_coffee_are_weighed_from_its_fl_oz_serving(con):
    food = con.execute("select * from food where name="
                       "'Beverages, coffee, brewed, prepared with tap water'").fetchone()
    per_fl_oz = dn.resolve_grams(food, 1, "fl oz")
    assert dn.resolve_grams(food, 1, "cup") == pytest.approx(per_fl_oz * 8, rel=1e-3)


def test_a_unit_the_food_cannot_be_weighed_in_asks_instead_of_failing_on_save(con):
    # "bowl" is now read as a cup (see below), so use a size coffee never has
    pr = parse(con, "2 slices of coffee")
    item = pr.items[0]
    assert item.needs_quantity and pr.blocking
    assert any("no weight is known" in a for a in item.assumptions)


def test_a_bowl_of_cereal_is_taken_as_a_cup_and_says_so(con):
    pr = parse(con, "a bowl of cheerios")
    item = pr.items[0]
    assert (item.quantity, item.unit) == (1.0, "cup") and not pr.blocking
    assert any("a bowl of" in a and "1 cup" in a for a in item.assumptions)


def test_the_last_portion_of_a_food_is_remembered(con):
    eggs = con.execute("select food_id from food where name="
                       "'Egg, whole, cooked, fried'").fetchone()[0]
    ns.log_meal(con, datetime(2026, 11, 12, 8, 0), "UTC",
                [{"food_id": eggs, "quantity": 3, "unit": "large"}])
    pr = parse(con, "eggs")
    item = pr.items[0]
    assert item.food_name == "Egg, whole, cooked, fried"      # the one you eat
    assert (item.quantity, item.unit) == (3.0, "large")
    assert any("same as last time" in a for a in item.assumptions)
