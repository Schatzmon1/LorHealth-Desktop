"""'Say it' on the phone: free words, read into entries on the PC after a preview.

The phone sends a spoken note as one entry of type "say". The PC's phone
import reads it with the dictation reader, shows each entry with the words it
came from, and imports only what is ticked. Re-sending the phone's history must
not duplicate anything or re-offer what was already looked at; editing or
deleting the note on the phone must follow through.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from health.db.connection import open_db
from health.services import foodpack as FP
from health.services import meds as M
from health.services import phone_sync as PS

PASS = "correct horse"
TZ = "America/Chicago"
NOTE = ("Two eggs and toast for breakfast, took my metoprolol. "
        "Headache about a 4. Zorblefruit smoothie.")


@pytest.fixture(scope="module")
def packed(tmp_path_factory):
    path = tmp_path_factory.mktemp("say") / "base.db"
    c = open_db(path)
    FP.ensure_pack(c)
    sid = M.add_substance(c, "Metoprolol", strength="25 mg")
    M.start_regimen(c, sid, dose_amount=25, dose_unit="mg", times=["08:00", "20:00"],
                    starts_on="2026-11-01", tz_name=TZ)
    c.close()
    return path


@pytest.fixture
def con(packed, tmp_path):
    db = tmp_path / "s.db"
    db.write_bytes(packed.read_bytes())
    c = open_db(db)
    yield c
    c.close()


def say(text=NOTE, eid="n1", time="08:10", rev=1, deleted=False, date="2026-12-11"):
    return {"id": eid, "type": "say", "date": date, "time": time, "tz": TZ, "rev": rev,
            "deleted": deleted, "data": {"text": text}}


def live(con, kind, subtype_not="water"):
    return con.execute("""select count(*) from health_event where event_type=?
                          and coalesce(event_subtype,'') <> ? and deleted_at_utc is null""",
                       (kind, subtype_not)).fetchone()[0]


def test_a_spoken_note_becomes_entries_with_its_words(con):
    changes = PS.plan(con, {"entries": [say()]})
    adds = [c for c in changes if c.action == "add"]
    kinds = sorted(c.entry["type"] for c in adds)
    assert kinds == ["dose", "meal", "symptom"]
    for c in adds:
        assert c.entry["say_id"] == "n1" and c.entry["heard"]
    # the unknown food is listed, not invented, and cannot be ticked
    cannot = [c for c in changes if c.action == "cannot"]
    assert any("zorblefruit" in (c.summary + c.problem).lower() for c in cannot)
    assert all(not c.selected for c in cannot)


def test_times_not_said_are_when_it_was_said(con):
    changes = PS.plan(con, {"entries": [say(time="08:10")]})
    by = {c.entry["type"]: c.entry for c in changes if c.action == "add"}
    assert by["meal"]["time"] == "08:10"            # breakfast, said at breakfast time
    assert by["dose"]["time"] == "08:10"
    assert by["symptom"]["time"] == "08:10"
    assert any("when you said it" in a for a in by["symptom"]["assumptions"])


def test_breakfast_recalled_in_the_afternoon_keeps_a_breakfast_time(con):
    changes = PS.plan(con, {"entries": [say("Oatmeal for breakfast", time="15:40")]})
    (meal,) = [c.entry for c in changes if c.action == "add"]
    assert meal["time"] == "08:00"


def test_import_then_resend_adds_nothing_and_offers_nothing_new(con):
    res = PS.apply(con, PS.plan(con, {"entries": [say()]}), device="phone-1")
    assert res["added"] == 3 and res["failed"] == 0, res["problems"]
    assert live(con, "meal") == 1 and live(con, "symptom") == 1
    again = PS.plan(con, {"entries": [say()]})
    assert {c.action for c in again} == {"skip"}         # no unread rows offered again
    assert PS.apply(con, again)["added"] == 0


def test_an_unticked_entry_is_not_offered_again(con):
    changes = PS.plan(con, {"entries": [say()]})
    for c in changes:
        if c.entry.get("type") == "symptom":
            c.selected = False
    PS.apply(con, changes)
    assert live(con, "symptom") == 0
    again = PS.plan(con, {"entries": [say()]})
    assert not any(c.action == "add" for c in again)


def test_editing_the_note_on_the_phone_replaces_what_changed(con):
    PS.apply(con, PS.plan(con, {"entries": [say()]}))
    edited = say("Two eggs and toast for breakfast, took my metoprolol.", rev=2)
    changes = PS.plan(con, {"entries": [edited]})
    actions = sorted((c.action, c.entry.get("type")) for c in changes)
    # the headache is gone from the note, so its entry is removed here too
    assert ("delete", "say") in actions
    assert any(a == "update" for a, _t in actions)
    PS.apply(con, changes)
    assert live(con, "symptom") == 0 and live(con, "meal") == 1 and live(con, "dose") == 1


def test_deleting_the_note_on_the_phone_removes_its_entries(con):
    PS.apply(con, PS.plan(con, {"entries": [say()]}))
    changes = PS.plan(con, {"entries": [say(rev=2, deleted=True)]})
    assert {c.action for c in changes} == {"delete"} and len(changes) == 3
    res = PS.apply(con, changes)
    assert res["deleted"] == 3
    assert live(con, "meal") + live(con, "symptom") == 0


def test_a_note_with_nothing_readable_is_shown_once(con):
    note = say("Feeling pretty good today, nothing much to report", eid="n9")
    changes = PS.plan(con, {"entries": [note]})
    assert changes and {c.action for c in changes} == {"cannot"}
    PS.apply(con, changes)
    assert PS.plan(con, {"entries": [note]}) == []


def test_spoken_and_tapped_entries_import_together_from_a_real_file(con, tmp_path):
    tapped = {"id": "w1", "type": "water", "date": "2026-12-11", "time": "10:00",
              "tz": TZ, "rev": 1, "deleted": False, "data": {"ml": 500}}
    path = tmp_path / "e.lhp"
    path.write_bytes(PS.seal({"format": "lor-phone", "version": 1, "device": "d",
                              "entries": [say(), tapped]}, PASS, PS.KIND_EXPORT,
                             iterations=20_000))
    res = PS.import_file(con, path, PASS)
    assert res["added"] == 4 and res["failed"] == 0
    assert any("zorblefruit" in x.lower() for x in res["cannot"])
    src = [r[0] for r in con.execute(
        "select source_ref from provenance where source_ref like 'phone:%'")]
    assert "phone:w1" in src and any(s.startswith("phone:n1~") for s in src)


def test_phone_screen_shows_the_words_and_guesses(con, tmp_path):
    from PySide6.QtWidgets import QApplication
    from health.ui import theme as th
    from health.ui.phone import PhoneScreen
    QApplication.instance() or QApplication([])
    path = tmp_path / "e.lhp"
    path.write_bytes(PS.seal({"format": "lor-phone", "version": 1, "device": "d",
                              "entries": [say()]}, PASS, PS.KIND_EXPORT,
                             iterations=20_000))
    said = []
    screen = PhoneScreen(th.LIGHT, con, TZ, say=said.append)
    screen.load(path, PASS)
    spoken = [r for r in screen.rows if r.heard_label is not None]
    assert len(spoken) == 3
    assert all(r.heard_label.text().startswith("said: “") for r in spoken)
    res = screen.do_import()
    assert res["added"] == 3 and said[-1].startswith("From the phone: 3 added")
