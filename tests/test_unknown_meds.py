"""Medications the PC does not know yet, named in a phone file or a spoken note.

Before, every such dose was refused with "add it under Medications first". Now
the import lists those medications and puts each on file in one click (taken
as needed), and then its doses import. The name can be corrected first; the
heard name is remembered, so the next file with the same word matches.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date

import pytest

from health.db.connection import open_db
from health.services import dictation as D
from health.services import foodpack as FP
from health.services import meds as M
from health.services import phone_sync as PS

TZ = "America/Chicago"
DAY = date(2026, 12, 14)


@pytest.fixture(scope="module")
def packed(tmp_path_factory):
    path = tmp_path_factory.mktemp("um") / "base.db"
    c = open_db(path)
    FP.ensure_pack(c)
    c.close()
    return path


@pytest.fixture
def con(packed, tmp_path):
    db = tmp_path / "u.db"
    db.write_bytes(packed.read_bytes())
    c = open_db(db)
    yield c
    c.close()


def dose(name, eid="d1", amount=None, unit=None, date_="2026-12-14", time="07:20"):
    return {"id": eid, "type": "dose", "date": date_, "time": time, "tz": TZ, "rev": 1,
            "data": {"name": name, "regimen_id": None, "status": "taken",
                     "amount": amount, "unit": unit}}


def say(text, eid="s1", time="07:20"):
    return {"id": eid, "type": "say", "date": "2026-12-14", "time": time, "tz": TZ,
            "rev": 1, "data": {"text": text}}


def doses(con):
    return con.execute("select count(*) from dose_event").fetchone()[0]


# -- the reader keeps unknown medications as doses ------------------------------
@pytest.mark.parametrize("said, name, amount", [
    ("Took my lisinopril at 8", "Lisinopril", None),
    ("took my vitamin d this morning", "Vitamin D", None),
    ("I took 500 mg of tylenol", "Tylenol", (500.0, "mg")),
    ("took my atorvastatin 20 mg with breakfast", "Atorvastatin", (20.0, "mg")),
    ("forgot my fish oil tonight", "Fish Oil", None),
])
def test_an_unknown_medication_is_kept_as_a_dose(con, said, name, amount):
    r = D.read(con, said, DAY, TZ)
    (d,) = [e for e in r.entries if e["type"] == "dose"]
    assert d["data"]["name"] == name and d["data"]["regimen_id"] is None
    if amount:
        assert (d["data"]["amount"], d["data"]["unit"]) == amount


@pytest.mark.parametrize("said", ["took a walk after lunch", "took my blood pressure",
                                  "took my pills", "took my vitamins", "took a nap"])
def test_things_that_are_not_medications_are_not_doses(con, said):
    r = D.read(con, said, DAY, TZ)
    assert not [e for e in r.entries if e["type"] == "dose"]


# -- the import lists them, and adds them in one step ---------------------------
def test_unknown_medications_are_listed_once_each(con):
    changes = PS.plan(con, {"entries": [dose("Lisinopril", "a", 10, "mg"),
                                        dose("lisinopril", "b", date_="2026-12-13"),
                                        dose("Fish oil", "c")]})
    assert all(c.action == "cannot" for c in changes)
    meds = PS.unknown_medications(changes)
    assert [m["name"] for m in meds] == ["Fish oil", "Lisinopril"]
    lis = meds[1]
    assert lis["count"] == 2 and lis["amount"] == 10 and lis["unit"] == "mg"
    assert lis["first_date"] == "2026-12-13"
    assert meds[0]["kind"] == "supplement" and lis["kind"] == "prescription"


def test_adding_a_medication_lets_its_doses_import(con):
    payload = {"entries": [dose("Lisinopril", amount=10, unit="mg")]}
    (med,) = PS.unknown_medications(PS.plan(con, payload))
    rid = PS.add_medication(con, med["name"], heard=med["name"], kind=med["kind"],
                            amount=med["amount"], unit=med["unit"],
                            starts_on=med["first_date"], tz_name=TZ)
    reg = con.execute("select * from regimen where regimen_id=?", (rid,)).fetchone()
    assert reg["schedule_kind"] == "prn" and reg["starts_on"] == "2026-12-14"
    assert reg["dose_amount"] == 10 and reg["dose_unit"] == "mg"
    (c,) = PS.plan(con, payload)
    assert c.action == "add" and c.selected
    res = PS.apply(con, [c])
    assert res["added"] == 1 and doses(con) == 1


def test_adding_a_name_already_on_file_makes_nothing_new(con):
    sid = M.add_substance(con, "Metoprolol")
    rid = M.start_regimen(con, sid, schedule_kind="prn", prn_instructions="x",
                          starts_on="2026-12-01")
    assert PS.add_medication(con, "metoprolol", starts_on="2026-12-14") == rid
    assert con.execute("select count(*) from substance").fetchone()[0] == 1


def test_a_corrected_name_is_remembered_for_the_heard_one(con):
    PS.add_medication(con, "Metoprolol", heard="Metropolol", starts_on="2026-12-14")
    (c,) = PS.plan(con, {"entries": [dose("Metropolol")]})
    assert c.action == "add"


def test_a_spoken_unknown_medication_imports_after_adding(con):
    payload = {"entries": [say("took my lisinopril, headache about a 3")]}
    changes = PS.plan(con, payload)
    assert [m["name"] for m in PS.unknown_medications(changes)] == ["Lisinopril"]
    PS.apply(con, changes)                 # imports the headache, the note is reviewed
    PS.add_medication(con, "Lisinopril", starts_on="2026-12-14")
    again = PS.plan(con, payload)
    dose_rows = [c for c in again if c.entry.get("type") == "dose"]
    assert [(c.action, c.selected) for c in dose_rows] == [("add", True)]
    sym = [c for c in again if c.entry.get("type") == "symptom"]
    assert [c.action for c in sym] == ["skip"]


def test_a_spoken_entry_left_unticked_stays_out(con):
    payload = {"entries": [say("headache about a 3, took my lisinopril")]}
    changes = PS.plan(con, payload)
    for c in changes:
        c.selected = False
    PS.apply(con, changes)
    again = PS.plan(con, payload)
    assert not [c for c in again if c.entry.get("type") == "symptom"]


def test_notes_reviewed_before_this_change_offer_new_rows_unticked(con):
    payload = {"entries": [say("took my lisinopril")]}
    PS.apply(con, PS.plan(con, payload))
    # what an older version stored: the review mark without the declined list
    import json
    row = con.execute("select settings_json from profile where profile_id=1").fetchone()
    s = json.loads(row[0]); s.pop(PS.DECLINED_KEY, None)
    con.execute("update profile set settings_json=? where profile_id=1", (json.dumps(s),))
    PS.add_medication(con, "Lisinopril", starts_on="2026-12-14")
    (c,) = [c for c in PS.plan(con, payload) if c.entry.get("type") == "dose"]
    assert c.action == "add" and not c.selected and "tick it" in c.problem


# -- on screen -------------------------------------------------------------------
def test_the_phone_screen_adds_the_medication_and_ticks_its_doses(con):
    from PySide6.QtWidgets import QApplication
    from health.ui.phone import PhoneScreen
    from health.ui import theme as th
    app = QApplication.instance() or QApplication([])
    screen = PhoneScreen(th.LIGHT, con, TZ)
    screen.payload = {"entries": [dose("Lisinopril", amount=10, unit="mg"),
                                  say("forgot my fish oil")]}
    screen.changes = PS.plan(con, screen.payload)
    screen._draw_preview()
    app.processEvents()
    card = screen.meds_card
    assert card is not None and len(card.lines) == 2
    assert screen.import_btn.text() == "Done"          # nothing to import yet
    _med, name, _kind, _btn = [x for x in card.lines if x[0]["name"] == "Lisinopril"][0]
    name.setText("Lisinopril HCTZ")
    card.add_all()
    app.processEvents()
    assert screen.meds_card is None
    ready = [c for c in screen.changes if c.entry.get("type") == "dose"]
    assert ready and all(c.action == "add" and c.selected for c in ready)
    screen.do_import()
    assert doses(con) == 2
    names = {r[0] for r in con.execute("select name from substance")}
    assert names == {"Lisinopril HCTZ", "Fish Oil"}


def test_guessing_the_kind(con):
    assert PS.guess_kind("Vitamin D3") == "vitamin_mineral"
    assert PS.guess_kind("Fish oil") == "supplement"
    assert PS.guess_kind("Tylenol") == "otc"
    assert PS.guess_kind("Lisinopril") == "prescription"


# -- a spoken medication list ------------------------------------------------------
# made up for the tests: the same shapes a real spoken list has (a unit run
# into the next name, "* 3", "as needed", names the phone misheard)
YOUR_LIST = ("My medications lipitoor 20 mgelmo 7.5 lisinopril 10 mg losartan 50 mg "
             "synthroyd 4 mg plavicks 0.075 g * 3 zorbo a 10 mg omeprazole 20 mg melatonin "
             "3 mg ibuprofen as needed quellan as needed vitamin c calcium 600 mg magnesium "
             "400 mg probiotic")


def test_a_spoken_list_becomes_medications_to_add(con):
    r = D.read(con, YOUR_LIST, DAY, TZ)
    meds = [e["data"] for e in r.entries if e["type"] == "medication"]
    names = [m["name"] for m in meds]
    assert names == ["Lipitoor", "Elmo", "Lisinopril", "Losartan", "Synthroyd", "Plavicks",
                     "Zorbo", "Omeprazole", "Melatonin", "Ibuprofen", "Quellan",
                     "Vitamin C", "Calcium", "Magnesium", "Probiotic"]
    by = {m["name"]: m for m in meds}
    assert (by["Lisinopril"]["amount"], by["Lisinopril"]["unit"]) == (10, "mg")
    assert (by["Plavicks"]["amount"], by["Plavicks"]["unit"], by["Plavicks"]["count"]) \
        == (0.075, "g", 3)
    assert by["Ibuprofen"]["as_needed"] and by["Quellan"]["as_needed"]
    assert not by["Lisinopril"]["as_needed"]
    assert r.unread == []
    assert not [e for e in r.entries if e["type"] == "dose"]     # a list, not doses


@pytest.mark.parametrize("said, first", [
    ("My medications are lisinopril 10 mg, atorvastatin 20 mg and vitamin d3 2000 iu",
     ("Lisinopril", 10, "mg")),
    ("I take these meds: Synthroid 75 mcg, Tylenol as needed", ("Synthroid", 75, "mcg")),
    ("Medications: Lipitor 20 mg", ("Lipitor", 20, "mg")),
])
def test_other_ways_of_saying_a_list(con, said, first):
    r = D.read(con, said, DAY, TZ)
    meds = [e["data"] for e in r.entries if e["type"] == "medication"]
    assert meds and (meds[0]["name"], meds[0]["amount"], meds[0]["unit"]) == first


def test_a_list_in_a_phone_note_fills_the_add_box_with_suggestions(con):
    changes = PS.plan(con, {"entries": [say(YOUR_LIST)]})
    meds = {m["name"]: m for m in PS.unknown_medications(changes)}
    assert len(meds) == 15 and all(m["listed"] for m in meds.values())
    assert meds["Lipitoor"]["suggest"] == "Lipitor"
    assert meds["Synthroyd"]["suggest"] == "Synthroid"
    assert meds["Plavicks"]["suggest"] == "Plavix"
    assert meds["Lisinopril"]["suggest"] is None         # spelled right already
    assert meds["Plavicks"]["per_dose"] == 3


def test_adding_from_a_list_keeps_strength_and_as_needed(con):
    changes = PS.plan(con, {"entries": [say(YOUR_LIST)]})
    meds = {m["name"]: m for m in PS.unknown_medications(changes)}
    m = meds["Ibuprofen"]
    PS.add_medication(con, m["name"], as_needed=m["as_needed"], starts_on="2026-12-14")
    m = meds["Lisinopril"]
    PS.add_medication(con, m["name"], amount=m["amount"], unit=m["unit"],
                      as_needed=m["as_needed"], starts_on="2026-12-14")
    rows = {r["name"]: r for r in con.execute(
        """select s.name, s.strength, r.prn_instructions from substance s
           join regimen r on r.substance_id = s.substance_id""")}
    assert rows["Lisinopril"]["strength"] == "10 mg"
    assert "set the times" in rows["Lisinopril"]["prn_instructions"]
    assert rows["Ibuprofen"]["prn_instructions"] == "as needed"
    again = PS.plan(con, {"entries": [say(YOUR_LIST)]})
    done = [c for c in again if c.entry.get("type") == "medication" and c.action == "skip"]
    assert sorted((c.entry["data"]["name"]) for c in done) == ["Ibuprofen", "Lisinopril"]
    assert len(PS.unknown_medications(again)) == 13


def test_a_corrected_list_name_counts_as_on_file(con):
    PS.add_medication(con, "Synthroid", heard="Synthroyd", amount=4, unit="mg",
                      starts_on="2026-12-14")
    again = PS.plan(con, {"entries": [say(YOUR_LIST)]})
    assert "Synthroyd" not in {m["name"] for m in PS.unknown_medications(again)}


def test_a_file_with_nothing_to_import_can_be_finished(con):
    from PySide6.QtWidgets import QApplication
    from health.ui.phone import PhoneScreen
    from health.ui import theme as th
    app = QApplication.instance() or QApplication([])
    screen = PhoneScreen(th.LIGHT, con, TZ)
    screen.payload = {"entries": [say(YOUR_LIST)]}
    screen.changes = PS.plan(con, screen.payload)
    screen._draw_preview()
    app.processEvents()
    card = screen.meds_card
    lav = [x for x in card.lines if x[0]["name"] == "Synthroyd"][0]
    lav[1].hint.click()                                   # take the suggestion
    assert lav[1].text() == "Synthroid"
    card.add_all()
    app.processEvents()
    assert screen.meds_card is None
    assert screen.import_btn.text() == "Done" and screen.import_btn.isEnabled()
    res = screen.do_import()
    assert res["added"] == 0 and res["failed"] == 0
    names = {r[0] for r in con.execute("select name from substance")}
    assert "Synthroid" in names and len(names) == 15


def test_med_name_suggestions():
    from health.domain import med_names as MN
    assert MN.suggest("synthroyd") == "Synthroid"
    assert MN.suggest("lisinopril") is None
    assert MN.suggest("zzzzqqq") is None
