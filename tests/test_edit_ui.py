import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.ui.app import make_window, open_edit, open_timeline, seed_demo


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def first_meal_id(con):
    return con.execute(
        """select e.event_id from health_event e where e.event_type='meal'
             and e.deleted_at_utc is null and e.local_date='2026-11-13'
           order by e.occurred_at_utc limit 1""").fetchone()[0]


def kcal(con):
    row = con.execute("""select total_amount from v_daily_nutrient_totals
                          where local_date='2026-11-13' and nutrient_code='energy_kcal'"""
                      ).fetchone()
    return row[0] if row else 0.0


@pytest.fixture
def win(app, tmp_path):
    db = tmp_path / "edit.db"
    con = open_db(db)
    seed_demo(con)
    con.close()
    w = make_window("light", db, day=date(2026, 11, 13), backup_directory=None,
                    backup_on_close=False, backup_timer=False)
    w.show()
    for _ in range(4):
        app.processEvents()
    yield w
    w.close()


def test_panel_shows_the_saved_values(app, win):
    eid = first_meal_id(win.con)
    _ov, panel = open_edit(win, eid)
    app.processEvents()
    assert panel.rows, "no item rows in the edit panel"
    row = panel.rows[0]
    assert float(row.stepper.text()) == row.item["quantity"]
    assert row.was.text().startswith("was ")
    assert panel.save_btn.isEnabled() is False      # nothing changed yet


def test_changing_a_quantity_updates_totals_on_save(app, win):
    eid = first_meal_id(win.con)
    before = kcal(win.con)
    _ov, panel = open_edit(win, eid)
    panel.rows[0].stepper.field.setText("50")
    app.processEvents()
    assert panel.save_btn.isEnabled() is True
    panel.save_btn.click()
    app.processEvents()
    after = kcal(win.con)
    assert after != before, "totals did not change after a correction"
    live = win.con.execute(
        "select quantity from meal_item where event_id=? and voided_at_utc is null",
        (eid,)).fetchall()
    assert any(abs(r[0] - 50) < 1e-9 for r in live)


def test_removing_an_item_voids_rather_than_deletes(app, win):
    eid = first_meal_id(win.con)
    total_items = win.con.execute("select count(*) from meal_item where event_id=?",
                                  (eid,)).fetchone()[0]
    _ov, panel = open_edit(win, eid)
    panel.rows[0].drop.setChecked(True)
    app.processEvents()
    panel.save_btn.click()
    app.processEvents()
    assert win.con.execute("select count(*) from meal_item where event_id=?",
                           (eid,)).fetchone()[0] == total_items + 0  # nothing deleted
    voided = win.con.execute("select count(*) from meal_item where event_id=? "
                             "and voided_at_utc is not null", (eid,)).fetchone()[0]
    assert voided >= 1


def test_delete_entry_hides_it_and_keeps_the_row(app, win):
    eid = first_meal_id(win.con)
    _ov, panel = open_edit(win, eid)
    panel.delete_btn.click()
    app.processEvents()
    assert win.con.execute("select deleted_at_utc from health_event where event_id=?",
                           (eid,)).fetchone()[0]
    assert "audit log" in win.status.message.text()


def test_edit_is_reachable_from_the_command_palette(app, win):
    """The palette command is the verified route into the editor."""
    from health.ui.app import open_search
    palette = open_search(win)
    palette.input.setText("edit")
    app.processEvents()
    labels = [r.name.text() for r in palette.rows]
    assert any("Edit last meal" in t for t in labels), labels
    idx = next(i for i, t in enumerate(labels) if "Edit last meal" in t)
    palette._activate(palette._targets[idx])
    app.processEvents()
    assert win.edit_panel is not None
    assert win.edit_panel.rows, "editor opened with no rows"


def _log_scrambled_egg(con, subtype=None):
    """A built-in food logged by its own serving name ("large"), no meal slot."""
    from datetime import datetime
    from health.services import foodpack, nutrition
    foodpack.ensure_pack(con)
    food = con.execute("""select food_id from food
                           where name='Egg, whole, cooked, scrambled'""").fetchone()
    assert food is not None, "scrambled egg missing from the built-in food list"
    return nutrition.log_meal(con, datetime(2026, 11, 13, 9, 30), "America/Chicago",
                              [{"food_id": food[0], "quantity": 2, "unit": "large"}],
                              subtype=subtype)["event_id"]


def test_edit_opens_for_a_builtin_food_with_its_own_unit(app, win):
    """Regression: units like 'large' crashed the editor, so Edit did nothing."""
    eid = _log_scrambled_egg(win.con)
    _ov, panel = open_edit(win, eid)
    app.processEvents()
    row = panel.rows[0]
    assert row.unit.currentText() == "large"
    assert panel.slot.currentText() == "meal"
    assert panel.save_btn.isEnabled() is False      # opening alone changes nothing
    row.stepper.field.setText("3")
    app.processEvents()
    panel.save_btn.click()
    app.processEvents()
    live = win.con.execute(
        "select quantity, unit from meal_item where event_id=? and voided_at_utc is null",
        (eid,)).fetchall()
    assert [(r[0], r[1]) for r in live] == [(3.0, "large")]


def test_edit_opens_for_a_slot_not_in_the_list(app, win):
    eid = _log_scrambled_egg(win.con, subtype="brunch")
    _ov, panel = open_edit(win, eid)
    app.processEvents()
    assert panel.slot.currentText() == "brunch"
    assert panel.save_btn.isEnabled() is False


def test_correction_is_logged_in_provenance(app, win):
    eid = first_meal_id(win.con)
    _ov, panel = open_edit(win, eid)
    panel.rows[0].stepper.field.setText("75")
    app.processEvents()
    panel.save_btn.click()
    app.processEvents()
    kinds = [r[0] for r in win.con.execute(
        """select change_type from provenance where record_table='meal_item'
             and record_id in (select meal_item_id from meal_item where event_id=?)""",
        (eid,)).fetchall()]
    assert "correction" in kinds and "deletion" in kinds


def test_changing_only_the_slot_can_be_saved(app, win):
    """Regression: picking 'breakfast' for an unnamed meal left Save on 'No changes'."""
    eid = _log_scrambled_egg(win.con)
    _ov, panel = open_edit(win, eid)
    app.processEvents()
    assert panel.save_btn.isEnabled() is False
    panel.slot.setCurrentText("breakfast")
    app.processEvents()
    assert panel.save_btn.isEnabled() is True
    assert panel.save_btn.text() == "Save changes"
    panel.save_btn.click()
    app.processEvents()
    sub = win.con.execute("select event_subtype from health_event where event_id=?",
                          (eid,)).fetchone()[0]
    assert sub == "breakfast"


def test_changing_only_the_time_can_be_saved(app, win):
    eid = _log_scrambled_egg(win.con, subtype="breakfast")
    _ov, panel = open_edit(win, eid)
    app.processEvents()
    panel.time_field.setText("08:05")
    app.processEvents()
    assert panel.save_btn.isEnabled() is True
    panel.save_btn.click()
    app.processEvents()
    t = win.con.execute("select local_time from health_event where event_id=?",
                        (eid,)).fetchone()[0]
    assert t.startswith("08:05")


def test_an_unnamed_meal_stays_unnamed_when_only_food_changes(app, win):
    eid = _log_scrambled_egg(win.con)
    _ov, panel = open_edit(win, eid)
    panel.rows[0].stepper.field.setText("3")
    app.processEvents()
    panel.save_btn.click()
    app.processEvents()
    sub = win.con.execute("select event_subtype from health_event where event_id=?",
                          (eid,)).fetchone()[0]
    assert sub is None


def test_putting_the_slot_back_means_no_changes(app, win):
    eid = _log_scrambled_egg(win.con)
    _ov, panel = open_edit(win, eid)
    panel.slot.setCurrentText("lunch")
    app.processEvents()
    panel.slot.setCurrentText("meal")
    app.processEvents()
    assert panel.save_btn.isEnabled() is False
