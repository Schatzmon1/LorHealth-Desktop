"""Dictated notes: a spoken day, read into entries the person checks first.

The transcripts below are written the way people talk into a recorder, not
the way they type: fillers, run-on sentences, times said loosely, things that
cannot be recorded. Every sentence must end up either as an entry (with its
assumptions written on it) or in the "not understood" list with a reason.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import zipfile
from datetime import date

import pytest

from health.db.connection import open_db
from health.services import dictation as D
from health.services import foodpack as FP
from health.services import meds as M

DAY = date(2026, 12, 11)
TZ = "America/Chicago"

PLAUD_DAY = """Speaker 1 00:00:02
Okay so um, for breakfast I had two eggs and white toast and coffee around 7:30.
Took my metoprolol after that.
Then around 10 I drank a glass of water.
00:00:41
Lunch was a turkey sandwich and an apple at 12:15, and then about an hour after lunch
my head started hurting, like a six out of ten.
I walked the dog for half an hour at 4 in the afternoon, kind of moderate pace.
No nausea today which is good.
Weighed myself this morning, 182 pounds, and my blood pressure was 128 over 82.
Dinner was salmon and rice at 6:30 and I felt bloated after.
I ran out of milk so I need to go to the store.
Last night I went to bed at 11 and woke up at 6:15.
"""


@pytest.fixture(scope="module")
def packed(tmp_path_factory):
    path = tmp_path_factory.mktemp("dict") / "base.db"
    c = open_db(path)
    FP.ensure_pack(c)
    sid = M.add_substance(c, "Metoprolol", strength="25 mg")
    M.start_regimen(c, sid, dose_amount=25, dose_unit="mg", times=["08:00", "20:00"],
                    starts_on="2026-11-01", tz_name=TZ)
    c.close()
    return path


@pytest.fixture
def con(packed, tmp_path):
    db = tmp_path / "d.db"
    db.write_bytes(packed.read_bytes())
    c = open_db(db)
    yield c
    c.close()


def kinds(reading):
    return [e["type"] for e in reading.entries]


def of(reading, kind):
    return [e for e in reading.entries if e["type"] == kind]


# -- the whole day -----------------------------------------------------------
def test_a_spoken_day_becomes_entries_and_reasons(con):
    r = D.read(con, PLAUD_DAY, DAY, TZ)
    assert sorted(set(kinds(r))) == ["activity", "dose", "meal", "reading", "sleep",
                                      "symptom", "water"]
    meals = {e["data"]["meal"]: e for e in of(r, "meal")}
    assert set(meals) == {"breakfast", "lunch", "dinner"}
    assert meals["breakfast"]["time"] == "07:30"
    assert len(meals["breakfast"]["data"]["items"]) == 3          # eggs, toast, coffee
    assert meals["dinner"]["time"] == "18:30"
    # the shopping remark is not a run, and not dropped silently
    assert not any(e["data"].get("activity") == "Running" for e in of(r, "activity"))
    assert any("ran out of milk" in u.heard for u in r.unread)


def test_every_entry_keeps_the_words_it_came_from(con):
    r = D.read(con, PLAUD_DAY, DAY, TZ)
    for e in r.entries:
        assert e["heard"] and e["data"]["note"].startswith("dictated: ")
        assert e["origin_note"] == "from dictation"


def test_the_headache_is_timed_from_lunch_and_rated(con):
    r = D.read(con, PLAUD_DAY, DAY, TZ)
    head = next(e for e in of(r, "symptom") if e["data"]["name"] == "headache")
    assert head["data"]["severity"] == 6
    assert head["time"] == "13:15"                  # an hour after the 12:15 lunch


def test_saying_no_nausea_records_none_not_nothing(con):
    r = D.read(con, PLAUD_DAY, DAY, TZ)
    nausea = next(e for e in of(r, "symptom") if e["data"]["name"] == "nausea")
    assert nausea["data"]["severity"] == 0
    assert any("recorded as none" in a for a in nausea["assumptions"])


def test_walk_has_its_duration_time_and_pace(con):
    r = D.read(con, PLAUD_DAY, DAY, TZ)
    (walk,) = of(r, "activity")
    assert walk["data"] == {"activity": "Walking", "minutes": 30, "intensity": "moderate",
                            "note": walk["data"]["note"]}
    assert walk["time"] == "16:00"


def test_readings_weight_and_blood_pressure(con):
    r = D.read(con, PLAUD_DAY, DAY, TZ)
    got = {e["data"]["kind"]: e["data"] for e in of(r, "reading")}
    assert got["weight"]["value"] == 182 and got["weight"]["unit"] == "lb"
    assert (got["bp"]["value"], got["bp"]["value2"]) == (128, 82)


def test_the_night_spans_two_dates(con):
    r = D.read(con, PLAUD_DAY, DAY, TZ)
    (night,) = of(r, "sleep")
    assert night["date"] == "2026-12-11" and night["time"] == "06:15"
    assert night["data"]["bed_date"] == "2026-12-10" and night["data"]["bed_time"] == "23:00"


def test_dose_after_breakfast_lands_on_the_medication(con):
    r = D.read(con, PLAUD_DAY, DAY, TZ)
    (dose,) = of(r, "dose")
    assert dose["data"]["name"] == "Metoprolol" and dose["data"]["status"] == "taken"


def test_water_glass_is_250_ml_and_says_so(con):
    r = D.read(con, PLAUD_DAY, DAY, TZ)
    (water,) = of(r, "water")
    assert water["data"]["ml"] == 250 and water["time"] == "10:00"
    assert any("250 mL" in a for a in water["assumptions"])


# -- what is refused, and why --------------------------------------------------
@pytest.mark.parametrize("said, reason", [
    ("I went for a walk with my sister", "not for how long"),
    ("Took my pills this morning", "not which one"),
    ("Slept about 7 hours", "not when you went to bed"),
    ("Drank some water", "not how much"),
    ("My blood pressure was 400 over 82", "out of range"),
])
def test_what_cannot_be_recorded_is_listed_with_a_reason(con, said, reason):
    r = D.read(con, said, DAY, TZ)
    assert r.entries == []
    assert any(reason in u.reason for u in r.unread), [u.reason for u in r.unread]


def test_an_unknown_food_is_named_but_the_rest_of_the_meal_kept(con):
    r = D.read(con, "For lunch I had a turkey sandwich and some zorblefruit at noon",
               DAY, TZ)
    (meal,) = of(r, "meal")
    assert len(meal["data"]["items"]) == 1
    assert any("zorblefruit" in u.reason for u in r.unread)


def test_a_misheard_medication_is_matched_and_flagged(con):
    r = D.read(con, "took my metropolol at 8 am", DAY, TZ)
    (dose,) = of(r, "dose")
    assert dose["data"]["name"] == "Metoprolol"
    assert any("metropolol" in a for a in dose["assumptions"])


def test_forgot_my_medication_records_a_skip(con):
    r = D.read(con, "I forgot my metoprolol tonight", DAY, TZ)
    (dose,) = of(r, "dose")
    assert dose["data"]["status"] == "skipped"


def test_times_said_without_am_or_pm_follow_the_meal(con):
    r = D.read(con, "Dinner was pasta at 7", DAY, TZ)
    assert of(r, "meal")[0]["time"] == "19:00"
    r = D.read(con, "Breakfast was oatmeal at 7", DAY, TZ)
    assert of(r, "meal")[0]["time"] == "07:00"


def test_a_time_not_said_is_an_assumption_on_the_entry(con):
    r = D.read(con, "I had a headache", DAY, TZ)
    (s,) = of(r, "symptom")
    assert s["time"] == "12:00" and any("time not said" in a for a in s["assumptions"])
    assert s["data"]["severity"] is None


def test_a_bare_list_of_known_foods_is_a_meal_but_a_remark_is_not(con):
    r = D.read(con, "Coffee and a banana at 10", DAY, TZ)
    (meal,) = of(r, "meal")
    assert len(meal["data"]["items"]) == 2
    r = D.read(con, "Feeling pretty good today", DAY, TZ)
    assert r.entries == [] and r.unread


def test_yesterday_moves_the_entry_back_a_day(con):
    r = D.read(con, "Yesterday I had heartburn at 9 pm", DAY, TZ)
    (s,) = of(r, "symptom")
    assert s["date"] == "2026-12-10" and s["time"] == "21:00"


def test_a_summary_with_headings_reads_the_same(con):
    text = ("Breakfast: oatmeal, coffee\nSymptoms:\n- headache 4/10 at 2 pm\n"
            "Exercise: walked 20 minutes at 5 pm\nSleep: went to bed at 10:30, "
            "woke up at 6")
    r = D.read(con, text, DAY, TZ)
    assert kinds(r).count("meal") == 1
    assert of(r, "symptom")[0]["data"]["severity"] == 4
    assert of(r, "activity")[0]["data"]["minutes"] == 20
    assert of(r, "sleep")[0]["data"]["bed_time"] == "22:30"


# -- files ---------------------------------------------------------------------
def test_reads_txt_srt_and_docx(tmp_path):
    (tmp_path / "a.txt").write_text("I walked for 20 minutes", encoding="utf-8")
    assert "walked" in D.read_file(tmp_path / "a.txt")
    (tmp_path / "a.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nI walked\n\n2\n"
                                    "00:00:04,000 --> 00:00:05,000\nfor 20 minutes\n",
                                    encoding="utf-8")
    text = D.read_file(tmp_path / "a.srt")
    assert "-->" not in text and "walked" in text and "20 minutes" in text
    docx = tmp_path / "a.docx"
    with zipfile.ZipFile(docx, "w") as z:
        z.writestr("word/document.xml",
                   '<w:document><w:body><w:p><w:r><w:t>Breakfast was eggs</w:t></w:r></w:p>'
                   '<w:p><w:r><w:t xml:space="preserve">Walked for </w:t></w:r><w:r><w:t>'
                   '20 minutes &amp; felt fine</w:t></w:r></w:p></w:body></w:document>')
    assert D.read_file(docx).splitlines() == ["Breakfast was eggs",
                                              "Walked for 20 minutes & felt fine"]


def test_an_audio_file_is_refused_with_what_to_do(tmp_path):
    (tmp_path / "rec.mp3").write_bytes(b"ID3")
    with pytest.raises(ValueError, match="transcript"):
        D.read_file(tmp_path / "rec.mp3")


def test_date_in_the_file_name(tmp_path):
    assert D.day_from_name(tmp_path / "Plaud 2026-12-09 morning.txt") == date(2026, 12, 9)
    assert D.day_from_name(tmp_path / "Dec 9 2026 notes.txt") == date(2026, 12, 9)
    assert D.day_from_name(tmp_path / "notes.txt") is None


# -- importing ----------------------------------------------------------------
def test_import_writes_entries_and_a_second_import_skips_them(con):
    reading = D.read(con, PLAUD_DAY, DAY, TZ)
    changes = D.plan(con, reading)
    assert all(c.action in ("add", "cannot") for c in changes)
    res = D.apply(con, changes)
    assert res["failed"] == 0, res["problems"]
    assert res["added"] == sum(c.action == "add" for c in changes)
    meals = con.execute("""select count(*) from health_event where event_type='meal'
                           and coalesce(event_subtype,'') <> 'water'
                           and local_date=? and deleted_at_utc is null""",
                        (DAY.isoformat(),)).fetchone()[0]
    assert meals == 3                       # water is stored as a 'water' meal event
    water = con.execute("""select count(*) from health_event where event_subtype='water'
                           and local_date=? and deleted_at_utc is null""",
                        (DAY.isoformat(),)).fetchone()[0]
    assert water == 1
    note = con.execute("""select notes from health_event where event_type='symptom'
                          order by event_id limit 1""").fetchone()[0]
    assert note.startswith("dictated: ")
    src = con.execute("""select count(*) from provenance
                         where source_ref like 'dictation:%'""").fetchone()[0]
    assert src == res["added"]

    again = D.plan(con, D.read(con, PLAUD_DAY, DAY, TZ))
    assert {c.action for c in again} <= {"skip", "cannot"}
    assert D.apply(con, again)["added"] == 0


def test_unticked_entries_are_not_written(con):
    changes = D.plan(con, D.read(con, "I walked for 20 minutes at 5 pm. "
                                      "I had a headache at 6 pm.", DAY, TZ))
    for c in changes:
        c.selected = c.entry["type"] == "activity"
    res = D.apply(con, changes)
    assert res["added"] == 1
    assert con.execute("select count(*) from symptom_event").fetchone()[0] == 0


def test_dictation_does_not_disturb_phone_entries(con):
    """The same entry id under the phone source is a different record."""
    from health.services import phone_sync as PS
    reading = D.read(con, "I walked for 20 minutes at 5 pm", DAY, TZ)
    D.apply(con, D.plan(con, reading))
    phone_view = PS.plan(con, {"entries": reading.entries})          # source="phone"
    assert [c.action for c in phone_view] == ["add"]


# -- the screen -----------------------------------------------------------------
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_screen_preview_then_import(app, con, tmp_path):
    from health.ui.dictation import DictationScreen
    said = []
    from health.ui import theme as th
    screen = DictationScreen(th.LIGHT, con, TZ, say=said.append, today=DAY)
    screen.text_box.setPlainText(PLAUD_DAY)
    screen.read_text()
    app.processEvents()
    assert screen.rows and screen.unread_rows
    assert screen.import_btn.isEnabled()
    # every row shows the words it came from
    assert all(r.heard_label.text().startswith("heard:") for r in screen.rows)
    first = screen.rows[0]
    first.check.setChecked(False)
    res = screen.do_import()
    assert res["added"] == sum(1 for r in screen.last_changes
                               if r.action == "add" and r.selected)
    assert said and said[-1].startswith("From dictation:")
    assert screen.preview.isHidden()


def test_screen_reads_a_file_and_takes_its_date(app, con, tmp_path):
    from health.ui import theme as th
    from health.ui.dictation import DictationScreen
    path = tmp_path / "Plaud 2026-12-09.txt"
    path.write_text("I walked for 25 minutes at 9 am", encoding="utf-8")
    screen = DictationScreen(th.LIGHT, con, TZ, today=DAY)
    screen.load_file(path)
    assert screen.day_edit.date().toPython() == date(2026, 12, 9)
    assert screen.changes[0].entry["date"] == "2026-12-09"


def test_window_has_a_dictation_destination(app, tmp_path):
    from health.ui.app import make_window, open_dictation, seed_demo
    db = tmp_path / "w.db"
    c = open_db(db)
    seed_demo(c)
    c.close()
    win = make_window("light", db, day=DAY, backup_directory=None,
                      backup_on_close=False, backup_timer=False)
    try:
        assert "dictation" in win.rail.buttons
        screen = open_dictation(win)
        assert screen is not None and win.content_holder.count() >= 2
    finally:
        win.close()
