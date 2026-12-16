"""People: more than one person's records on one PC, kept apart.

The first person is whoever was using the app before people existed: their
records stay in the data folder itself. Others get a folder each. Settings
that belong to a person (inbox folder, phone details, off-machine copies)
follow whoever is open. Deleting asks for the name, keeps a final copy by
default, and never deletes the last person or the one whose records are open.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date

import pytest
from PySide6.QtWidgets import QApplication

from health import paths
from health.db.connection import open_db
from health.services import inbox as IN
from health.services import people as PP
from health.ui import theme as th


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_before_anyone_is_added_there_is_one_person_in_the_data_folder(_private_data_dir):
    (me,) = PP.everyone()
    assert me.id == PP.FIRST_ID and me.folder == _private_data_dir
    assert me.db_path == _private_data_dir / "health.db"
    assert PP.last_used() == me


def test_a_new_person_gets_a_folder_of_their_own(_private_data_dir):
    sam = PP.add("  Sam   Lee ")
    assert sam.name == "Sam Lee"
    assert sam.folder.parent == _private_data_dir / "people" and sam.folder.is_dir()
    assert [p.name for p in PP.everyone()] == ["Me", "Sam Lee"]


def test_names_must_be_given_and_different(_private_data_dir):
    PP.add("Sam")
    with pytest.raises(ValueError, match="already"):
        PP.add("sam")
    with pytest.raises(ValueError, match="name"):
        PP.add("   ")
    with pytest.raises(ValueError, match="already"):
        PP.rename(PP.FIRST_ID, "SAM")
    assert PP.rename(PP.FIRST_ID, "Lor").name == "Lor"


def test_settings_follow_the_person_who_is_open(_private_data_dir, tmp_path):
    sam = PP.add("Sam")
    me = PP.get(PP.FIRST_ID)
    PP.open_person(me)
    IN.set_folder(tmp_path / "mine")
    PP.open_person(sam)
    assert IN.folder() is None                    # Sam's settings are their own
    IN.set_folder(tmp_path / "sams")
    PP.open_person(me)
    assert IN.folder() == tmp_path / "mine"
    assert PP.last_used() == me
    assert (_private_data_dir / "vault").is_dir()             # first person: as before
    assert (sam.folder / "vault").is_dir()


def test_deleting_keeps_a_final_copy_and_removes_the_folder(_private_data_dir):
    sam = PP.add("Sam")
    con = open_db(sam.db_path)
    con.execute("insert or ignore into profile (profile_id) values (1)")
    con.commit()
    con.close()
    kept = PP.delete(sam.id, open_now=PP.FIRST_ID)
    assert kept is not None and kept.exists() and kept.parent.name == PP.DELETED_DIR
    assert not sam.folder.exists()
    assert [p.id for p in PP.everyone()] == [PP.FIRST_ID]


def test_deleting_without_a_copy(_private_data_dir):
    sam = PP.add("Sam")
    open_db(sam.db_path).close()
    assert PP.delete(sam.id, keep_copy=False) is None
    assert not (_private_data_dir / PP.DELETED_DIR).exists()


def test_the_last_person_and_the_open_person_cannot_be_deleted(_private_data_dir):
    with pytest.raises(ValueError, match="last"):
        PP.delete(PP.FIRST_ID)
    sam = PP.add("Sam")
    with pytest.raises(ValueError, match="switch"):
        PP.delete(sam.id, open_now=sam.id)


def test_deleting_the_first_person_leaves_the_others(_private_data_dir):
    open_db(_private_data_dir / "health.db").close()
    (_private_data_dir / "backups").mkdir()
    sam = PP.add("Sam")
    open_db(sam.db_path).close()
    PP.delete(PP.FIRST_ID, open_now=sam.id)
    assert not (_private_data_dir / "health.db").exists()
    assert not (_private_data_dir / "backups").exists()
    assert sam.db_path.exists()
    assert PP.last_used().id == sam.id


# -- start-up ----------------------------------------------------------------------
def test_check_opens_the_named_persons_records(app, _private_data_dir, capsys):
    from health.app import main
    sam = PP.add("Sam")
    assert main(["--check", "--person", "sam"]) == 0
    out = capsys.readouterr().out
    assert "person        Sam" in out and str(sam.db_path) in out
    assert paths.person_dir() == sam.folder


def test_check_without_a_name_opens_the_last_person(app, _private_data_dir, capsys):
    from health.app import main
    assert main(["--check"]) == 0
    assert "person        Me" in capsys.readouterr().out


def test_an_unknown_name_is_refused(app, _private_data_dir):
    from health.app import main
    assert main(["--check", "--person", "nobody"]) == 2


def test_with_one_person_nobody_is_asked(app, _private_data_dir):
    from health.ui.people import choose_at_start
    assert choose_at_start(th.LIGHT).id == PP.FIRST_ID


# -- the People window -------------------------------------------------------------
def test_people_are_added_renamed_and_deleted_from_the_window(app, _private_data_dir):
    from health.ui.people import PeopleDialog
    dlg = PeopleDialog(th.LIGHT, open_now=PP.FIRST_ID)
    sam = dlg.add_person("Sam")
    assert sam is not None and sam.id in dlg.rows
    assert dlg.rows[PP.FIRST_ID].delete_btn.isEnabled() is False      # open now
    assert dlg.rows[sam.id].delete_btn.isEnabled() is True
    assert dlg.add_person("sam") is None and "already" in dlg.message.text()
    dlg.rename_person(sam.id, "Samuel")
    assert PP.get(sam.id).name == "Samuel"
    assert dlg.delete_person(sam.id, typed="Sam", keep_copy=False) is None   # mismatch
    assert PP.get(sam.id) is not None and "did not match" in dlg.message.text()
    assert dlg.delete_person(sam.id, typed="samuel", keep_copy=False)
    assert PP.get(sam.id) is None and sam.id not in dlg.rows


def test_opening_someone_else_closes_this_window_for_theirs(app, _private_data_dir):
    from health.ui.app import make_window, open_people
    from health.ui.people import PeopleDialog
    me = PP.get(PP.FIRST_ID)
    sam = PP.add("Sam")
    PP.open_person(me)
    win = make_window("light", me.db_path, day=date(2026, 12, 14), backup_directory=None,
                      backup_on_close=False, backup_timer=False, person=me)
    win.show()
    app.processEvents()
    assert win.windowTitle() == "Personal Health · Me"
    dlg = PeopleDialog(th.LIGHT, open_now=me.id)
    dlg.rows[sam.id].open_btn.click()
    open_people(win, dialog=dlg)
    app.processEvents()
    assert win.switch_to == sam and not win.isVisible()


def test_a_rename_in_the_window_updates_the_title(app, _private_data_dir):
    from health.ui.app import make_window, open_people
    from health.ui.people import PeopleDialog
    me = PP.get(PP.FIRST_ID)
    win = make_window("light", me.db_path, day=date(2026, 12, 14), backup_directory=None,
                      backup_on_close=False, backup_timer=False, person=me)
    dlg = PeopleDialog(th.LIGHT, open_now=me.id)
    dlg.rename_person(me.id, "Lor")
    open_people(win, dialog=dlg)
    assert win.windowTitle() == "Personal Health · Lor" and win.switch_to is None
    win.close()


def test_people_is_in_the_menu(app, _private_data_dir):
    from health.ui.shell import BUILT_DESTINATIONS
    assert "people" in BUILT_DESTINATIONS
