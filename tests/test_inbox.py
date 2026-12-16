"""Getting the phone's file to the PC with less effort.

1. Chrome on Android shares only some file types, so the phone can send the
   same locked bytes as text. The PC must read that form exactly as the binary.
2. An inbox folder (Drive, OneDrive, Downloads) the PC watches: new phone files
   are offered once, never moved or deleted, and the newest one covers older
   ones because every phone file holds the whole history.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time

import pytest

from health.db.connection import open_db
from health.services import inbox as IN
from health.services import phone_sync as PS

PASS = "correct horse"
TZ = "America/Chicago"


def export_bytes(entries, armored=False):
    blob = PS.seal({"format": "lor-phone", "version": 1, "device": "d", "entries": entries},
                   PASS, PS.KIND_EXPORT, iterations=20_000)
    return PS.armor(blob) if armored else blob


def symptom(eid, name="Dizzy", rev=1):
    return {"id": eid, "type": "symptom", "date": "2026-12-11", "time": "09:00", "tz": TZ,
            "rev": rev, "deleted": False, "data": {"name": name, "severity": 3}}


@pytest.fixture
def con(tmp_path):
    c = open_db(tmp_path / "h.db")
    yield c
    c.close()


# -- the text form ---------------------------------------------------------------
def test_text_form_opens_like_the_binary(tmp_path):
    p = tmp_path / "lor-phone-2026-12-11-0900.lhp.txt"
    p.write_bytes(export_bytes([symptom("s1")], armored=True))
    text = p.read_text(encoding="ascii")
    assert text.startswith("Lor Health phone file") and "BEGIN LOR HEALTH FILE" in text
    data = PS.read_export(p, PASS)
    assert data["entries"][0]["id"] == "s1"


def test_text_form_survives_email_line_endings_and_wrapping(tmp_path):
    armored = export_bytes([symptom("s1")], armored=True)
    mangled = armored.replace(b"\n", b"\r\n").replace(b"-----\r\n", b"-----\r\n  ")
    p = tmp_path / "e.txt"
    p.write_bytes(mangled)
    assert PS.read_export(p, PASS)["entries"][0]["id"] == "s1"


def test_a_changed_letter_is_caught(tmp_path):
    armored = bytearray(export_bytes([symptom("s1")], armored=True))
    i = armored.index(PS.ARMOR_BEGIN) + len(PS.ARMOR_BEGIN) + 30
    armored[i] = ord("A") if armored[i] != ord("A") else ord("B")
    p = tmp_path / "e.txt"
    p.write_bytes(bytes(armored))
    with pytest.raises(PS.SyncError):
        PS.read_export(p, PASS)


def test_wrong_passphrase_on_text_form_says_so(tmp_path):
    p = tmp_path / "e.txt"
    p.write_bytes(export_bytes([symptom("s1")], armored=True))
    with pytest.raises(PS.SyncError, match="Wrong passphrase"):
        PS.read_export(p, "not it")


# -- the inbox folder -------------------------------------------------------------
def put(folder, name, entries, age_s=0, armored=False):
    p = folder / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(export_bytes(entries, armored))
    t = time.time() - age_s
    os.utime(p, (t, t))
    return p


def test_no_folder_chosen_means_nothing_to_offer():
    assert IN.folder() is None and IN.scan() == []
    assert IN.status_text([], None).startswith("No inbox folder")


def test_finds_phone_files_newest_first_and_ignores_the_rest(tmp_path):
    box = tmp_path / "Google Drive"
    IN.set_folder(box)
    old = put(box, "lor-phone-2026-12-10-0800.lhp", [symptom("a")], age_s=86400)
    new = put(box / "Health", "lor-phone-2026-12-11-0900.lhp.txt", [symptom("a"),
                                                                     symptom("b")],
              armored=True)
    (box / "holiday.jpg").write_bytes(b"jpeg")
    (box / "notes.txt").write_text("not a phone file")
    found = IN.scan()
    assert [f.path for f in found] == [new, old]
    assert "2 new files" in IN.status_text(found, box)


def test_the_plain_txt_name_android_shares_is_found_and_opens(tmp_path):
    """Phone app 1.2.1 shares the text form as lor-phone-<date>-<time>.txt."""
    box = tmp_path / "Downloads"
    IN.set_folder(box)
    p = put(box, "lor-phone-2026-12-13-0957.txt", [symptom("a")], armored=True)
    (found,) = IN.scan()
    assert found.path == p
    assert PS.read_export(p, PASS)["entries"][0]["id"] == "a"


def test_the_same_file_saved_twice_is_offered_once(tmp_path):
    box = tmp_path / "Downloads"
    IN.set_folder(box)
    p = put(box, "lor-phone-2026-12-11-0900.lhp", [symptom("a")])
    (box / "lor-phone-2026-12-11-0900 (1).lhp").write_bytes(p.read_bytes())
    assert len(IN.scan()) == 1


def test_done_files_are_not_offered_again_and_are_never_deleted(tmp_path):
    box = tmp_path / "OneDrive"
    IN.set_folder(box)
    p = put(box, "lor-phone-2026-12-11-0900.lhp", [symptom("a")])
    (f,) = IN.scan()
    IN.mark_done([f.sha])
    assert IN.scan() == [] and p.exists()
    # a renamed copy of a done file is still done: it is known by its contents
    p.rename(box / "lor-phone-renamed.lhp")
    assert IN.scan() == []


def test_a_missing_folder_is_reported_not_crashed(tmp_path):
    IN.set_folder(tmp_path / "unplugged drive")
    assert IN.scan() == []
    assert "cannot be found" in IN.status_text([], tmp_path / "unplugged drive")


def test_settings_stay_in_the_test_data_folder(_private_data_dir, tmp_path):
    IN.set_folder(tmp_path)
    assert (_private_data_dir / "vault" / "config.json").exists()


# -- the Phone screen ---------------------------------------------------------------
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def screen_for(con, said=None):
    from health.ui import theme as th
    from health.ui.phone import PhoneScreen
    return PhoneScreen(th.LIGHT, con, TZ, say=(said.append if said is not None else None))


def live(con, kind):
    return con.execute("select count(*) from health_event where event_type=? and "
                       "deleted_at_utc is null", (kind,)).fetchone()[0]


def test_screen_asks_for_a_folder_until_one_is_set(app, con, tmp_path):
    s = screen_for(con)
    assert "Choose the folder" in s.inbox_where.text()
    assert s.review_btn.isHidden()
    box = tmp_path / "Drive"
    box.mkdir()
    s.set_inbox(box)
    assert str(box) in s.inbox_where.text()
    assert "No new files" in s.inbox_status.text()


def test_review_import_and_the_file_is_done(app, con, tmp_path):
    box = tmp_path / "Drive"
    IN.set_folder(box)
    put(box, "lor-phone-2026-12-10-0800.lhp", [symptom("a")], age_s=3600)
    put(box, "lor-phone-2026-12-11-0900.lhp.txt", [symptom("a"), symptom("b", "Nausea")],
        armored=True)
    said = []
    s = screen_for(con, said)
    assert not s.review_btn.isHidden() and "2 new files" in s.inbox_status.text()
    changes = s.review_inbox(passphrase=PASS)
    assert {c.entry["id"] for c in changes} == {"a", "b"}      # the newest file's history
    s.do_import()
    assert live(con, "symptom") == 2
    assert IN.scan() == []                                     # both files are done
    assert "No new files" in s.inbox_status.text()
    assert said[-1].startswith("From the phone: 2 added")


def test_cancelling_the_preview_keeps_the_file_on_offer(app, con, tmp_path):
    box = tmp_path / "Drive"
    IN.set_folder(box)
    put(box, "lor-phone-2026-12-11-0900.lhp", [symptom("a")])
    s = screen_for(con)
    s.review_inbox(passphrase=PASS)
    s.cancel()
    assert len(IN.scan()) == 1 and live(con, "symptom") == 0


def test_a_file_with_nothing_new_is_marked_done_by_itself(app, con, tmp_path):
    box = tmp_path / "Drive"
    IN.set_folder(box)
    p = put(box, "lor-phone-2026-12-11-0900.lhp", [symptom("a")])
    PS.import_file(con, p, PASS)       # imported before, without going through the inbox
    said = []
    s = screen_for(con, said)
    s.review_inbox(passphrase=PASS)
    assert IN.scan() == [] and "Nothing new" in said[-1]


def test_wrong_passphrase_leaves_the_file_on_offer(app, con, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    box = tmp_path / "Drive"
    IN.set_folder(box)
    put(box, "lor-phone-2026-12-11-0900.lhp", [symptom("a")])
    s = screen_for(con)
    assert s.review_inbox(passphrase="nope") is None
    assert warned and "Wrong passphrase" in warned[0]
    assert len(IN.scan()) == 1


def test_not_this_one_stops_offering_it(app, con, tmp_path):
    box = tmp_path / "Drive"
    IN.set_folder(box)
    p = put(box, "lor-phone-2026-12-11-0900.lhp", [symptom("a")])
    s = screen_for(con)
    s.dismiss_inbox()
    assert IN.scan() == [] and p.exists() and live(con, "symptom") == 0


def test_a_file_imported_by_hand_from_the_inbox_is_done_too(app, con, tmp_path):
    box = tmp_path / "Drive"
    IN.set_folder(box)
    p = put(box, "lor-phone-2026-12-11-0900.lhp", [symptom("a")])
    s = screen_for(con)
    s.load(p, PASS)
    s.do_import()
    assert IN.scan() == []


# -- the window ------------------------------------------------------------------
def test_window_badges_phone_and_says_a_file_arrived(app, tmp_path):
    from health.ui.app import check_phone_inbox, make_window, seed_demo
    db = tmp_path / "w.db"
    c = open_db(db)
    seed_demo(c)
    c.close()
    box = tmp_path / "Drive"
    IN.set_folder(box)
    put(box, "lor-phone-2026-12-11-0900.lhp", [symptom("a")])
    win = make_window("light", db, backup_directory=None, backup_on_close=False,
                      backup_timer=False)
    try:
        badge = win.rail.buttons["phone"].badge_label
        assert not badge.isHidden() and badge.text() == "1"
        assert "new file from your phone" in win.status.message.text()
        IN.mark_done([f.sha for f in IN.scan()])
        assert check_phone_inbox(win) == 0 and badge.isHidden()
    finally:
        win.close()
