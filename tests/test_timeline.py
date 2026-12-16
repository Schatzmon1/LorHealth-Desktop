import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date, timedelta

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.domain.timeutil import parse_local
from health.services import records, timeline as TL
from health.services import nutrition as ns


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def seed(con, days=12, per_day=3):
    food = ns.upsert_food(con, "Oatmeal", nutrients={
        "energy_kcal": {"amt": 380, "unit": "kcal", "basis": "db"}})
    base = date(2026, 10, 1)
    for d in range(days):
        iso = (base + timedelta(days=d)).isoformat()
        for i in range(per_day):
            ns.log_meal(con, parse_local(f"{iso} {8 + i * 3:02d}:00"), "UTC",
                        [{"food_id": food, "quantity": 100, "unit": "g"}],
                        subtype="breakfast")
        if d % 2 == 0:
            records.log_symptom(con, "Headache", parse_local(f"{iso} 14:00"), "UTC",
                                severity=5)
    return food


def test_load_counts_and_headers(tmp_path):
    con = open_db(tmp_path / "t.db")
    seed(con)
    rows, stats = TL.load(con)
    assert stats["events"] == 36 + 6
    assert stats["days"] == 12
    headers = [r for r in rows if r.kind == "header"]
    assert len(headers) == 12
    assert sum(h.count for h in headers) == stats["events"]
    # newest first
    first_event = next(r for r in rows if r.kind == "event")
    assert first_event.date == "2026-10-12"


def test_filters_narrow_to_type(tmp_path):
    con = open_db(tmp_path / "t.db")
    seed(con)
    meals = TL.count(con, types=("meal",))
    syms = TL.count(con, types=("symptom",))
    assert meals == 36 and syms == 6
    rows, _ = TL.load(con, types=("symptom",))
    assert all(r.kind != "event" or r.event_type == "symptom" for r in rows)


def test_date_range_excludes_older(tmp_path):
    con = open_db(tmp_path / "t.db")
    seed(con)
    rows, stats = TL.load(con, start="2026-10-10", end="2026-10-12")
    assert stats["days"] == 3
    assert stats["events"] == 10


def test_event_detail_includes_provenance(tmp_path):
    con = open_db(tmp_path / "t.db")
    seed(con)
    eid = con.execute("select event_id from health_event where event_type='meal' "
                      "limit 1").fetchone()[0]
    d = TL.event_detail(con, eid)
    assert d["type"] == "meal"
    assert d["items"] and d["items"][0]["food_name_snapshot"] == "Oatmeal"
    assert d["provenance"], "no provenance rows surfaced for a logged meal"
    # the meal's nutrient vector is snapshot provenance, held on the meal_item
    assert any(p["record_table"] == "meal_item" and p["source_type"] == "reference_db"
               for p in d["provenance"])
    assert d["tz_name"] == "UTC"


def test_virtualisation_paints_only_the_viewport(app, tmp_path):
    """The decisive test: cost must not scale with row count."""
    from health.ui.timeline import TimelineList, TimelineModel

    def painted(n_rows):
        con = open_db(tmp_path / f"v{n_rows}.db")
        seed(con, days=max(1, n_rows // 4), per_day=4)
        theme = __import__("health.ui.theme", fromlist=["LIGHT"]).LIGHT
        model = TimelineModel(theme)
        rows, _ = TL.load(con)
        model.set_rows(rows)
        view = TimelineList(theme, model)
        view.resize(760, 600)
        view.show()
        QApplication.processEvents()
        view.itemDelegate().paints = 0
        view.viewport().repaint()
        QApplication.processEvents()
        count = view.itemDelegate().paints
        view.close()
        return count, model.rowCount()

    small, small_rows = painted(40)
    large, large_rows = painted(400)
    assert large_rows > small_rows * 5
    assert large <= small + 4, (
        f"paint count grew with the model: {small} for {small_rows} rows vs "
        f"{large} for {large_rows} rows — rows are not being virtualised")


def test_sticky_header_follows_scroll(app, tmp_path):
    from health.ui.timeline import TimelineList, TimelineModel
    from health.ui.theme import LIGHT
    con = open_db(tmp_path / "s.db")
    seed(con)
    model = TimelineModel(LIGHT)
    rows, _ = TL.load(con)
    model.set_rows(rows)
    view = TimelineList(LIGHT, model)
    view.resize(700, 500)
    view.show()
    QApplication.processEvents()
    assert view.sticky_date() == "2026-10-12"
    view.scrollTo(model.index(model.rowCount() - 1))
    QApplication.processEvents()
    assert view.sticky_date() != "2026-10-12"
    view.close()


def test_keyboard_navigation_skips_headers(app, tmp_path):
    from health.ui.timeline import TimelineModel
    from health.ui.theme import LIGHT
    con = open_db(tmp_path / "k.db")
    seed(con, days=4, per_day=2)
    model = TimelineModel(LIGHT)
    rows, _ = TL.load(con)
    model.set_rows(rows)
    # row 0 is a header; the first event is row 1
    assert model.rows[0].kind == "header"
    assert model.next_event_row(-1) == 1
    nxt = model.next_event_row(1)
    assert nxt == 2 and model.rows[2].kind == "event"
    assert model.rows[3].kind == "header"      # skipped, not landed on


def test_screen_builds_and_reports_rows(app, tmp_path):
    from health.ui.app import make_window, open_timeline, seed_demo
    db = tmp_path / "ui.db"
    con = open_db(db)
    seed_demo(con)
    con.close()
    win = make_window("light", db, backup_directory=None, backup_on_close=False,
                      backup_timer=False)
    screen = open_timeline(win)
    assert screen.model.rowCount() > 0
    assert win.rail.buttons["timeline"].isEnabled()
    win.close()
