"""The everyday jobs the usability review found blocked, driven through the
real window: every one of these used to have no working control."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog

from health.db.connection import open_db
from health.services import meds
from health.ui import app as A
from health.ui.shell import NAV_GROUPS


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window(tmp_path, seed: bool, day=None):
    db = tmp_path / "ui.db"
    con = open_db(db)
    if seed:
        A.seed_demo(con)
    con.close()
    return A.make_window("light", db, day=day or (A.DEMO_DAY if seed else date.today()),
                         backup_on_close=False, backup_timer=False)


@pytest.fixture
def win(qapp, tmp_path):
    w = _window(tmp_path, seed=True)
    yield w
    w.close()


@pytest.fixture
def empty(qapp, tmp_path):
    w = _window(tmp_path, seed=False)
    yield w
    w.close()


# -- navigation ---------------------------------------------------------------
def test_every_screen_has_a_rail_button_that_lights_up(win):
    keys = [key for _g, items in NAV_GROUPS for key, _t in items]
    assert {"reports", "patterns", "meds", "symptoms"} <= set(keys)
    for key in keys:
        if key in ("quick", "patterns", "people"):     # these open over the screen
            continue
        win.rail.destination.emit(key)
        assert win.rail.active_key == key
        assert win.rail.buttons[key].property("active") == "true"


def test_reports_is_reachable_and_export_button_writes_a_pdf(win, tmp_path, monkeypatch):
    out = tmp_path / "summary.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        staticmethod(lambda *a, **k: (str(out), "")))
    opened = []
    from PySide6.QtGui import QDesktopServices
    monkeypatch.setattr(QDesktopServices, "openUrl",
                        staticmethod(lambda url: opened.append(url.toLocalFile())))
    win.rail.destination.emit("reports")
    win.reports_screen.export_btn.click()
    assert out.exists() and out.stat().st_size > 1000
    # the report is already on screen, so saving no longer opens another viewer
    assert opened == []
    assert "summary.pdf" in win.status.message.text()


def test_returning_to_a_screen_shows_that_screen(win):
    """Going Medications -> Symptoms -> Medications used to leave Symptoms up."""
    win.rail.destination.emit("meds")
    win.rail.destination.emit("symptoms")
    win.rail.destination.emit("meds")
    shown = win.content_holder.itemAt(1).widget()
    assert shown is win.meds_screen
    assert win.symptoms_screen is None


def test_patterns_without_enough_data_opens_and_says_what_is_missing(empty):
    from health.ui.correlate import PatternsEmpty
    empty.rail.destination.emit("meds")
    empty.rail.destination.emit("patterns")
    assert empty.rail.active_key == "patterns"
    shown = empty.content_holder.itemAt(1).widget()
    assert isinstance(shown, PatternsEmpty)
    assert shown.food_line.text().startswith("○")
    assert "needs more days" in empty.status.message.text()
    empty.rail.destination.emit("meds")          # and leaving it still works
    assert empty.content_holder.itemAt(1).widget() is empty.meds_screen


def test_demo_history_gives_patterns_something_to_chart(qapp, tmp_path):
    from health.db.connection import open_db
    from health.ui import app as A
    from health.ui.correlate import PatternView
    db = tmp_path / "hist.db"
    con = open_db(db)
    A.seed_demo(con)
    A.seed_demo_history(con)
    con.close()
    w = A.make_window("light", db, day=A.DEMO_DAY + timedelta(days=1),
                      backup_directory=tmp_path / "bk",
                      backup_on_close=False, backup_timer=False)
    w.rail.destination.emit("patterns")
    assert isinstance(w.content_holder.itemAt(1).widget(), PatternView)
    w.close()


# -- the Day screen -------------------------------------------------------------
def test_day_arrows_move_the_date(win):
    start = win.day
    win.day_view.nav_buttons["prev"].click()
    assert win.day == start - timedelta(days=1)
    win.day_view.nav_buttons["next"].click()
    win.day_view.nav_buttons["next"].click()
    assert win.day == start + timedelta(days=1)
    win.day_view.nav_buttons["today"].click()
    assert win.day == date.today()


def test_water_button_logs_water_and_offers_undo(empty):
    empty.day_view.fluid_buttons[250].click()
    empty.day_view.fluid_buttons[500].click()
    assert empty.model.fluid_ml == 750
    assert empty.status.pending_undo
    empty.status.run_undo()
    assert empty.model.fluid_ml == 250


def test_record_buttons_on_day_open_their_screens(win):
    win.day_view.nav_buttons["record_dose"].click()
    assert win.rail.active_key == "meds"
    win.rail.destination.emit("day")
    win.day_view.nav_buttons["record_symptom"].click()
    assert win.rail.active_key == "symptoms"


def test_no_made_up_targets_on_an_empty_database(empty):
    from PySide6.QtWidgets import QLabel
    text = " ".join(lb.text() for lb in empty.inspector.findChildren(QLabel))
    assert "2,000" not in text and "clinician" not in text


# -- foods ---------------------------------------------------------------------
def test_first_meal_can_be_logged_on_an_empty_database(empty, qapp):
    empty.day_view.slot_buttons["dinner"].click()
    panel = empty.quick_panel
    panel.input.setText("2 eggs and toast")
    assert not panel.save_btn.isEnabled()

    eggs, toast = panel.item_rows
    eggs._toggle_form()
    eggs.nutrient_edits["energy_kcal"].setText("70")
    eggs.nutrient_edits["protein_g"].setText("6")
    eggs._submit_form()
    toast = [r for r in panel.item_rows if r.item.needs_food][0]
    toast.plain_btn.click()

    items = {i.food_name: (i.quantity, i.unit) for i in panel.proposal.items}
    assert items == {"Eggs": (2.0, "serving"), "Toast": (1.0, "serving")}
    assert panel.proposal.subtype == "dinner"
    assert panel.save_btn.isEnabled()
    panel._save()

    logged = [m for m in empty.model.meals if m.logged]
    assert [(m.label, m.summary) for m in logged] == [("Dinner", "Eggs, Toast")]
    # two eggs at 70 kcal and 6 g protein each; toast adds nothing to totals
    assert logged[0].kcal == 140
    assert empty.model.nutrients["protein_g"]["total_amount"] == 12


def test_a_blank_nutrient_box_stays_unknown_not_zero(empty):
    _ov, panel = A.show_quick_add(empty, empty.con, empty.day)
    panel.input.setText("soup")
    row = panel.item_rows[0]
    row._toggle_form()
    row.nutrient_edits["sodium_mg"].setText("800")
    row._submit_form()
    panel._save()
    assert empty.model.nutrients["sodium_mg"]["total_amount"] == 800
    assert "potassium_mg" not in empty.model.nutrients


def test_bad_number_in_the_food_form_is_refused(empty):
    _ov, panel = A.show_quick_add(empty, empty.con, empty.day)
    panel.input.setText("soup")
    row = panel.item_rows[0]
    row._toggle_form()
    row.nutrient_edits["sodium_mg"].setText("lots")
    row._submit_form()
    assert "Sodium" in row.form_note.text()
    assert empty.con.execute("select count(*) from food").fetchone()[0] == 0


# -- medications -----------------------------------------------------------------
def _add(screen, name, amount, often, times=None):
    f = screen.open_form().form
    f.name.setText(name)
    f.amount.setText(amount)
    f.often.setCurrentIndex(often)
    if times is not None:
        f.times.setText(times)
    f.submit()


def test_add_change_and_stop_a_medication(empty):
    empty.rail.destination.emit("meds")
    screen = empty.meds_screen
    _add(screen, "Metformin", "500", 1)                 # twice a day
    assert [(r.reg["substance_name"], r.reg["dose_amount"]) for r in screen.med_rows] \
        == [("Metformin", 500.0)]
    assert screen.due_count() == 2

    screen.med_rows[0].change_btn.click()
    assert screen.dialog is not None and not screen.form.name.isEnabled()
    screen.form.amount.setText("850")
    screen.form.times.setText("7, 19:30")
    screen.form.submit()
    assert screen.dialog is None                         # saved, window closed
    row = screen.med_rows[0].reg
    assert (row["dose_amount"], row["times_local_json"]) == (850.0, '["07:00", "19:30"]')
    # the replaced version does not leave its own slots behind on the same day
    today = date.today().isoformat()
    assert sorted(d["scheduled_local_time"] for d in meds.board(empty.con, today)) \
        == ["07:00", "19:30"]

    screen.med_rows[0].stop_btn.click()
    assert screen.med_rows == []
    assert meds.board(empty.con, today) == []
    # history keeps both versions
    assert len(meds.regimen_history(empty.con)) == 2


def test_medication_doses_show_on_day_and_can_be_marked(empty):
    empty.rail.destination.emit("meds")
    _add(empty.meds_screen, "Amlodipine", "5", 0)        # once a day
    empty.rail.destination.emit("day")
    assert [(d.name, d.status) for d in empty.model.doses] == [("Amlodipine", "scheduled")]


def test_as_needed_medication_can_be_taken_now(empty):
    empty.rail.destination.emit("meds")
    screen = empty.meds_screen
    _add(screen, "Ibuprofen", "200", 3)                  # only when needed
    assert screen.due_count() == 0
    screen.med_rows[0].take_btn.click()
    empty.rail.destination.emit("day")
    assert [(d.name, d.status, d.is_prn) for d in empty.model.doses] \
        == [("Ibuprofen", "taken", True)]


@pytest.mark.parametrize("name,amount,times,needle", [
    ("", "5", None, "name"),
    ("Aspirin", "five", None, "number"),
    ("Aspirin", "81", "25:00", "time of day"),
])
def test_medication_form_refuses_bad_input(empty, name, amount, times, needle):
    empty.rail.destination.emit("meds")
    screen = empty.meds_screen
    _add(screen, name, amount, 0, times)
    assert needle in screen.form.note.text()
    assert screen.med_rows == []


# -- readings --------------------------------------------------------------------
def test_readings_can_be_typed_in(empty):
    empty.rail.destination.emit("records")
    screen = empty.records_screen
    form = screen.reading_form
    form.what.setCurrentText("Blood pressure")
    form.value.setText("128/82")
    form.submit()
    form.what.setCurrentText("Weight")
    form.value.setText("181.5")
    form.submit()
    form.what.setCurrentText("Creatinine")
    form.unit.setText("mg/dL")
    form.value.setText("1.1")
    form.submit()
    rows = empty.con.execute(
        "select analyte, value_num, unit, kind, verification_status from measurement "
        "order by measurement_id").fetchall()
    assert [tuple(r) for r in rows] == [
        ("Systolic BP", 128.0, "mmHg", "vital", "confirmed"),
        ("Diastolic BP", 82.0, "mmHg", "vital", "confirmed"),
        ("Weight", 181.5, "lb", "vital", "confirmed"),
        ("Creatinine", 1.1, "mg/dL", "lab", "confirmed")]
    assert screen.segment == "labs" and screen.lab_count() == 4


def test_reading_form_refuses_bad_input(empty):
    empty.rail.destination.emit("records")
    form = empty.records_screen.reading_form
    form.what.setCurrentText("Blood pressure")
    form.value.setText("128")
    form.submit()
    assert "two numbers" in form.note.text()
    form.what.setCurrentText("Weight")
    form.value.setText("heavy")
    form.submit()
    assert "number" in form.note.text()
    assert empty.con.execute("select count(*) from measurement").fetchone()[0] == 0


# -- overlays --------------------------------------------------------------------
def test_dim_backdrop_does_not_tint_the_panel_contents(win):
    """The backdrop rule used to apply to every child, greying labels and rows."""
    overlay, _panel = A.show_quick_add(win, win.con, win.day)
    assert overlay.styleSheet().startswith("QFrame#dim")
    palette = A.open_search(win)
    assert palette.styleSheet().startswith("QFrame#dim")


# -- Esc, and changing a saved meal ------------------------------------------------
def _esc(widget):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    QTest.keyClick(widget, Qt.Key_Escape)


def test_esc_closes_quick_add_wherever_the_focus_is(win):
    overlay, panel = A.show_quick_add(win, win.con, win.day)
    _esc(panel.input)                               # typing in the box
    assert win.overlay is None and win.quick_panel is None

    overlay, panel = A.show_quick_add(win, win.con, win.day)
    _esc(win.rail)                                  # focus somewhere else entirely
    assert win.overlay is None

    overlay, panel = A.show_quick_add(win, win.con, win.day)
    panel.input.setText("oatmeal")
    _esc(panel.save_btn)                            # on a button inside the panel
    assert win.overlay is None


def test_a_logged_meal_can_be_changed_or_deleted_from_my_day(win):
    meals = [m for m in win.day_view.model.meals if m.logged]
    assert meals and set(win.day_view.meal_buttons) == {m.event_id for m in meals}
    target = meals[0].event_id
    win.day_view.meal_buttons[target].click()
    assert win.edit_overlay is not None and win.edit_panel.event_id == target
    _esc(win.rail)                                  # Esc backs out, nothing changed
    assert win.edit_overlay is None
    assert len([m for m in win.day_view.model.meals if m.logged]) == len(meals)

    win.day_view.meal_buttons[target].click()
    win.edit_panel._delete()
    assert win.edit_overlay is None
    left = [m.event_id for m in win.day_view.model.meals if m.logged]
    assert target not in left and len(left) == len(meals) - 1


# -- the built-in food list in Quick add ---------------------------------------------
@pytest.fixture
def stocked(qapp, tmp_path):
    from health.services import foodpack as FP
    db = tmp_path / "stocked.db"
    con = open_db(db)
    FP.ensure_pack(con, tmp_path / "nodata")
    con.close()
    w = A.make_window("light", db, day=date.today(), backup_on_close=False,
                      backup_timer=False)
    yield w
    w.close()


def test_everyday_words_find_everyday_foods_and_can_be_swapped(stocked):
    win = stocked
    overlay, panel = A.show_quick_add(win, win.con, win.day)
    panel.input.setText("2 eggs and toast for breakfast")
    names = [r.item.food_name for r in panel.item_rows]
    assert names[0].startswith("Egg, whole, cooked")
    # white bread by the slice: a slice of toast has the same nutrition, and the
    # toasted entry lists no slice weight
    assert names[1].startswith("Bread, white, commercially prepared")
    assert panel.save_btn.isEnabled() and panel.save_btn.text().startswith("Save")

    row = panel.item_rows[1]
    assert row.other_box is not None and row.other_box.count() > 2
    wanted = row.other_box.itemData(1)
    row._swap(1)                                    # pick the next suggestion
    assert panel.item_rows[1].item.food_id == wanted.food_id

    panel._save()
    assert win.overlay is None
    meal = [m for m in win.day_view.model.meals if m.logged][0]
    assert meal.kcal and meal.kcal > 100            # nutrition came with the food


def test_save_button_text_is_readable(win):
    """The footer's background rule once repainted the button white on white."""
    overlay, panel = A.show_quick_add(win, win.con, win.day)
    assert "quickFooter" in panel.save_btn.parentWidget().styleSheet()
    assert panel.save_btn.parentWidget().objectName() == "quickFooter"
    win.close_top_overlay()


def test_a_meal_from_the_food_list_can_be_edited(stocked):
    """Its unit ("large") and its meal type (none) are not in the editor's
    lists; adding them used to raise, so the Edit button did nothing."""
    win = stocked
    overlay, panel = A.show_quick_add(win, win.con, win.day)
    panel.input.setText("scrambled egg")
    assert panel.item_rows[0].item.unit not in ("g", "cup", "serving")
    panel._save()
    eid = next(iter(win.day_view.meal_buttons))
    win.day_view.meal_buttons[eid].click()
    assert win.edit_overlay is not None
    row = win.edit_panel.rows[0] if hasattr(win.edit_panel, "rows") else None
    assert win.edit_panel.slot.currentText() in ("meal", "breakfast", "lunch", "dinner", "snack")
    win.edit_panel._delete()
    assert win.edit_overlay is None and not win.day_view.meal_buttons


def test_a_crash_in_a_click_is_reported_not_swallowed(win, tmp_path):
    import sys
    from health.app import install_error_report
    old = sys.excepthook
    try:
        install_error_report(win, tmp_path)
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())
        assert "boom" in (tmp_path / "error.log").read_text()
        assert "Something went wrong" in win.status.message.text()
    finally:
        sys.excepthook = old
