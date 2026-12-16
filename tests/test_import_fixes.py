"""Fixes from the first real phone import (13 Dec 2026).

Two spoken notes came in. The breakfast lost its Cheerios and milk; the lunch
became "tuna salad" at 2 am. Deleted entries could not be imported again, an
import could not be undone, the words could not be corrected, and the Day
screen stopped offering lunch once any meal was logged.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date

import pytest

from health.db.connection import open_db
from health.services import dictation as D
from health.services import foodpack as FP
from health.services import inbox as IN
from health.services import phone_sync as PS

TZ = "America/Chicago"
DAY = date(2026, 12, 13)
BREAKFAST = ("I had a bowl of Cheerios for breakfast with 1/4 cup milk and 2 oz of "
             "apple juice")
LUNCH = ("I am having a salad for lunch with one hard boiled egg approximately 2 oz of "
         "lettuce cans Russian dressing about one tablespoon about 1 oz of shredded sharp "
         "cheddar cheese quarter ounce of sunflower seeds")
PASS = "correct horse"


@pytest.fixture(scope="module")
def packed(tmp_path_factory):
    path = tmp_path_factory.mktemp("fixes") / "base.db"
    c = open_db(path)
    FP.ensure_pack(c)
    c.close()
    return path


@pytest.fixture
def con(packed, tmp_path):
    db = tmp_path / "f.db"
    db.write_bytes(packed.read_bytes())
    c = open_db(db)
    yield c
    c.close()


def read(con, text, at):
    return D.read(con, text, DAY, TZ, said_at=at)


def say(text, eid, time, rev=1):
    return {"id": eid, "type": "say", "date": DAY.isoformat(), "time": time, "tz": TZ,
            "rev": rev, "deleted": False, "data": {"text": text}}


def live_meals(con):
    return con.execute("""select count(*) from health_event where event_type='meal'
                          and deleted_at_utc is null""").fetchone()[0]


# -- the reader, on the two real notes -------------------------------------------
def test_breakfast_keeps_all_three_foods(con):
    (meal,) = read(con, BREAKFAST, "08:22").entries
    got = [(i["name"].split(",")[0], i["quantity"], i["unit"]) for i in meal["data"]["items"]]
    assert got[0][0].startswith("Cereals") and got[0][1:] == (1.0, "cup")
    assert got[1] == ("Milk", 0.25, "cup")                 # 1/4 cup is a quarter cup
    assert got[2][0] == "Apple juice" and got[2][1:] == (2.0, "oz")
    assert meal["data"]["meal"] == "breakfast" and meal["time"] == "08:22"
    assert any("a bowl of" in a for a in meal["assumptions"])


def test_i_am_is_not_am_and_amounts_are_not_times(con):
    (meal,) = read(con, LUNCH, "12:20").entries
    assert meal["time"] == "12:20"                         # not 2:00 from "about 2 oz"
    assert meal["data"]["meal"] == "lunch"


def test_a_run_on_list_is_split_into_foods(con):
    (meal,) = read(con, LUNCH, "12:20").entries
    names = " | ".join(i["name"].lower() for i in meal["data"]["items"])
    assert len(meal["data"]["items"]) >= 5
    for food in ("egg", "dressing", "cheddar", "sunflower"):
        assert food in names, names
    cheddar = next(i for i in meal["data"]["items"] if "cheddar" in i["name"].lower())
    assert (cheddar["quantity"], cheddar["unit"]) == (1.0, "oz")   # the amount survives


def test_nothing_is_dropped_or_guessed_silently(con):
    (meal,) = read(con, LUNCH, "12:20").entries
    notes = " ".join(meal["assumptions"])
    assert "“lettuce” was not recognised" in notes          # misheard "cans" ate it
    assert "no unit said for “hard boiled egg”" in notes
    assert "matched as Cheese, cheddar" in notes


def test_a_quarter_hour_after_lunch_is_still_a_time(con):
    r = read(con, "headache about an hour after lunch at 1, about a 4", "15:00")
    assert r.entries and r.entries[0]["time"] == "13:00"
    r = read(con, "Lunch was soup at 1", "15:00")
    assert r.entries[0]["time"] == "13:00"


# -- deleting and importing again ---------------------------------------------------
def test_a_deleted_import_is_offered_again_unticked(con):
    from health.services import corrections
    PS.apply(con, PS.plan(con, {"entries": [say(BREAKFAST, "n1", "08:22")]}))
    eid = con.execute("select event_id from health_event where event_type='meal'"
                      ).fetchone()[0]
    corrections.delete_event(con, eid, "removed by user")
    again = PS.plan(con, {"entries": [say(BREAKFAST, "n1", "08:22")]})
    adds = [c for c in again if c.action == "add"]
    assert len(adds) == 1 and adds[0].selected is False
    assert "deleted this here before" in adds[0].problem
    adds[0].selected = True
    assert PS.apply(con, again)["added"] == 1 and live_meals(con) == 1


def test_undo_last_import_then_import_fresh(con):
    PS.apply(con, PS.plan(con, {"entries": [say(BREAKFAST, "n1", "08:22"),
                                            say(LUNCH, "n2", "12:20")]}))
    assert live_meals(con) == 2
    last = PS.last_import(con)
    assert len(last["events"]) == 2
    assert PS.undo_import(con, last)["removed"] == 2 and live_meals(con) == 0
    assert PS.last_import(con) is None
    fresh = PS.plan(con, {"entries": [say(BREAKFAST, "n1", "08:22"),
                                      say(LUNCH, "n2", "12:20")]})
    adds = [c for c in fresh if c.action == "add"]
    assert len(adds) == 2 and all(c.selected and not c.problem for c in adds)
    # the unreadable sentences of a note are offered again too
    assert PS.apply(con, fresh)["added"] == 2


def test_undo_only_takes_the_last_import(con):
    PS.apply(con, PS.plan(con, {"entries": [say(BREAKFAST, "n1", "08:22")]}))
    PS.apply(con, PS.plan(con, {"entries": [say(BREAKFAST, "n1", "08:22"),
                                            say(LUNCH, "n2", "12:20")]}))
    PS.undo_import(con, PS.last_import(con))
    meals = [r[0] for r in con.execute("""select event_subtype from health_event
                where event_type='meal' and deleted_at_utc is null""")]
    assert meals == ["breakfast"]


# -- the Phone screen: undo, and changing the words ------------------------------------
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def phone_file(tmp_path, entries, name="lor-phone-2026-12-13-1137.lhp"):
    p = tmp_path / name
    p.write_bytes(PS.seal({"format": "lor-phone", "version": 1, "device": "d",
                           "entries": entries}, PASS, PS.KIND_EXPORT, iterations=20_000))
    return p


def screen_for(con, said=None):
    from health.ui import theme as th
    from health.ui.phone import PhoneScreen
    return PhoneScreen(th.LIGHT, con, TZ, say=(said.append if said is not None else None))


def test_change_the_words_reads_the_note_again(app, con, tmp_path):
    s = screen_for(con)
    s.load(phone_file(tmp_path, [say(LUNCH, "n2", "12:20")]), PASS)
    assert "n2" in s.said_headers
    assert s.said_headers["n2"].edit_btn.text().startswith("Change the words")
    fixed = ("salad for lunch with 1 hard boiled egg, 2 oz lettuce, 1 tbsp Russian "
             "dressing, 1 oz cheddar cheese, 0.25 oz sunflower seeds")
    s.edit_said("n2", fixed)
    meal = next(c for c in s.changes if c.action == "add").entry
    names = " | ".join(i["name"].lower() for i in meal["data"]["items"])
    assert "lettuce" in names and "russian dressing" in names
    assert meal["data"]["note"] == f"dictated: {fixed}"
    s.do_import()
    note = con.execute("select notes from health_event where event_type='meal' and "
                       "deleted_at_utc is null").fetchone()[0]
    assert "lettuce" in note


def test_undo_button_removes_the_import_and_offers_the_file_again(app, con, tmp_path):
    box = tmp_path / "Downloads"
    IN.set_folder(box)
    box.mkdir()
    phone_file(box, [say(BREAKFAST, "n1", "08:22")])
    said = []
    s = screen_for(con, said)
    assert s.undo_card.isHidden()
    s.review_inbox(passphrase=PASS)
    s.do_import()
    assert live_meals(con) == 1 and IN.scan() == []
    assert not s.undo_card.isHidden() and "1 entry" in s.undo_label.text()
    s.undo_last(confirm=False)
    assert live_meals(con) == 0
    assert len(IN.scan()) == 1                       # the file is offered again
    assert s.undo_card.isHidden() and "Import undone" in said[-1]
    s.review_inbox(passphrase=PASS)
    assert [c.action for c in s.changes] == ["add"] and s.changes[0].selected


# -- the Day screen ----------------------------------------------------------------
def test_lunch_stays_on_offer_after_breakfast_is_logged(app, tmp_path):
    from health.services import nutrition as ns
    from health.domain.timeutil import parse_local
    from health.ui.app import build_model
    c = open_db(tmp_path / "d.db")
    food = ns.upsert_food(c, "Oatmeal", nutrients={
        "energy_kcal": {"amt": 380, "unit": "kcal", "basis": "db"}})
    # saved without a meal name at 07:15, like a quick entry
    ns.log_meal(c, parse_local("2026-12-13 07:15"), TZ,
                [{"food_id": food, "quantity": 100, "unit": "g"}])
    model = build_model(c, DAY)
    empty = [m.label for m in model.meals if not m.logged]
    assert empty == ["Lunch", "Dinner", "Snack"]            # 07:15 counts as breakfast
    ns.log_meal(c, parse_local("2026-12-13 12:30"), TZ,
                [{"food_id": food, "quantity": 100, "unit": "g"}], subtype="lunch")
    assert [m.label for m in build_model(c, DAY).meals if not m.logged] == ["Dinner",
                                                                            "Snack"]
    c.close()
