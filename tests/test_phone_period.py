"""Period days from the phone land on Reproductive health."""
from datetime import date

import pytest

from health.db.connection import open_db
from health.services import cycle as CY
from health.services import phone_sync as PS

TZ = "America/Chicago"


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "h.db")
    yield c
    c.close()


def period(eid, day, flow="medium", symptoms=(), note="", rev=1, deleted=False):
    return {"id": eid, "type": "period", "date": day, "time": "12:00", "tz": TZ,
            "rev": rev, "deleted": deleted,
            "data": {"flow": flow, "symptoms": list(symptoms), "note": note}}


def run(con, entries):
    changes = PS.plan(con, {"entries": entries})
    return changes, PS.apply(con, changes)


def test_a_period_day_is_imported_and_turns_tracking_on(con):
    assert not CY.is_on(con)
    changes, res = run(con, [period("p1", "2026-12-10", "heavy", ["Cramps"])])
    assert changes[0].summary == "Period: heavy flow, Cramps"
    assert res["added"] == 1 and res["failed"] == 0
    assert CY.is_on(con)
    from health.services import modules as MOD
    assert not MOD.reportable(con, CY.MODULE)              # never into reports by itself
    e = CY.entry_on(con, date(2026, 12, 10))
    assert e["flow"] == "heavy" and "Cramps" in e["symptoms_json"]
    assert CY.periods(con)[0]["start"] == date(2026, 12, 10)


def test_several_days_make_one_period_and_a_cycle(con):
    run(con, [period("a", "2026-11-12", "medium"), period("b", "2026-11-13", "light"),
              period("c", "2026-12-10", "heavy"), period("d", "2026-12-11", "medium")])
    ps = CY.periods(con)
    assert [p["start"] for p in ps] == [date(2026, 11, 12), date(2026, 12, 10)]
    assert CY.summary(con, date(2026, 12, 16))["avg_cycle"] == 28


def test_changed_and_deleted_on_the_phone(con):
    run(con, [period("p1", "2026-12-10", "medium")])
    run(con, [period("p1", "2026-12-10", "light", rev=2)])
    assert CY.entry_on(con, date(2026, 12, 10))["flow"] == "light"
    assert len(CY.entries(con)) == 1
    run(con, [period("p1", "2026-12-10", "light", rev=3, deleted=True)])
    assert CY.entries(con) == []


def test_sending_again_adds_nothing(con):
    run(con, [period("p1", "2026-12-10")])
    changes, res = run(con, [period("p1", "2026-12-10")])
    assert res["added"] == 0 and [c.action for c in changes] == ["skip"]


def test_a_day_with_nothing_in_it_is_refused(con):
    changes = PS.plan(con, {"entries": [period("p1", "2026-12-10", None)]})
    assert changes[0].action == "cannot" and "no flow" in changes[0].problem


def test_undo_last_import_removes_the_period_day(con):
    run(con, [period("p1", "2026-12-10")])
    PS.undo_import(con, PS.last_import(con))
    assert CY.entries(con) == []


def test_the_setup_file_tells_the_phone_whether_to_show_period(con):
    assert PS.setup_payload(con, TZ)["periods"] is False
    CY.turn_on(con)
    assert PS.setup_payload(con, TZ)["periods"] is True
