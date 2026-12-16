import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.ui import shortcuts as SC
from health.ui.app import make_window, seed_demo
from health.ui.help import NOT_BUILT


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path):
    db = tmp_path / "ui.db"
    con = open_db(db)
    seed_demo(con)
    con.close()
    w = make_window("light", db, backup_on_close=False)
    w.show()
    QApplication.setActiveWindow(w)
    for _ in range(4):
        app.processEvents()
    yield w
    w.close()
    w.deleteLater()
    app.processEvents()


def test_registry_is_unique_and_complete():
    actions = [b.action for b in SC.BINDINGS]
    assert len(actions) == len(set(actions))
    for b in SC.BINDINGS:
        assert b.keys and b.title
    # help sheet is generated, so its row count must equal the registry
    assert len(SC.rows()) == len(SC.BINDINGS)


def test_shortcuts_are_actually_installed(win):
    assert set(win.shortcuts) == {"quick_add", "lock", "backup"}
    assert win.shortcuts["quick_add"].key().toString() == "Ctrl+K"
    assert win.shortcuts["lock"].key().toString() == "Ctrl+L"
    assert win.shortcuts["backup"].key().toString() == "Ctrl+B"


def test_ctrl_k_opens_quick_add(app, win):
    assert win.overlay is None
    QTest.keyClick(win, Qt.Key_K, Qt.ControlModifier)
    app.processEvents()
    assert win.overlay is not None
    assert win.quick_panel is not None


def test_slash_opens_search(app, win):
    assert win.search_palette is None
    QTest.keyClick(win, Qt.Key_Slash)
    app.processEvents()
    assert win.search_palette is not None


def test_slash_is_not_stolen_while_typing(app, win):
    QTest.keyClick(win, Qt.Key_K, Qt.ControlModifier)
    app.processEvents()
    box = win.quick_panel.input
    box.clear()
    QTest.keyClicks(box, "1/2 cup")
    app.processEvents()
    assert box.text() == "1/2 cup"
    assert win.search_palette is None


def test_question_mark_opens_the_sheet_built_from_the_registry(app, win):
    QTest.keyClick(win, Qt.Key_Question)
    app.processEvents()
    assert win.help_sheet is not None
    assert len(SC.rows()) == len(SC.BINDINGS)
    assert NOT_BUILT == []          # every screen in the sheet exists


def test_ctrl_l_locks_immediately(app, win):
    QTest.keyClick(win, Qt.Key_L, Qt.ControlModifier)
    app.processEvents()
    assert win.lock.locked is True
    assert win.lock.curtain is not None


def test_search_result_navigates_to_its_day(app, win):
    QTest.keyClick(win, Qt.Key_Slash)
    app.processEvents()
    palette = win.search_palette
    palette.input.setText("oat")
    app.processEvents()
    assert palette.rows, "no rows for 'oat' — the palette searched nothing"
    palette._activate(palette._targets[0])
    app.processEvents()
    assert win.day == date(2026, 11, 13)
    assert "Oatmeal" in win.status.message.text()


def test_palette_command_backs_up_now(app, win, tmp_path, monkeypatch):
    from health.ui import app as appmod
    monkeypatch.setattr(appmod, "backup_on_quit",
                        lambda con, directory=None, **kw: {
                            "written": True, "path": "x", "pruned": [],
                            "report": {"ok": True, "events": 3,
                                       "integrity": "ok"},
                            "message": "Backup written · 3 events · integrity ok"})
    palette = appmod.open_search(win)
    palette.input.setText("")
    app.processEvents()
    labels = [r.name.text() for r in palette.rows]
    assert "Back up now" in labels
    idx = labels.index("Back up now")
    palette._activate(palette._targets[idx])
    app.processEvents()
    assert "Backup written" in win.status.message.text()


def test_rail_nav_only_builds_what_exists(win):
    assert win.rail.buttons["day"].isEnabled()
    assert win.rail.buttons["quick"].isEnabled()
    assert win.rail.buttons["timeline"].isEnabled()
    # every destination now opens a real screen — none is a dead nav item
    for key in ("records", "review"):
        assert win.rail.buttons[key].isEnabled()
        assert "not built" not in win.rail.buttons[key].toolTip().lower()


def test_close_writes_a_backup_and_refreshes_the_rail(tmp_path):
    db = tmp_path / "quit.db"
    con = open_db(db)
    seed_demo(con)
    con.close()
    d = tmp_path / "backups"
    w = make_window("dark", db, backup_directory=d, backup_on_close=True)
    w.show()
    w.close()
    assert w.last_backup is not None and w.last_backup["written"] is True
    assert list(d.glob("health-*.db"))
    # the rail reads the same directory the quit hook wrote to
    w.rail.refresh_backup()
    assert w.rail.backup_label.text() == "Backup today"


def test_close_is_idempotent(tmp_path):
    db = tmp_path / "quit2.db"
    con = open_db(db)
    seed_demo(con)
    con.close()
    d = tmp_path / "backups"
    w = make_window("light", db, backup_directory=d, backup_on_close=True)
    w.show()
    w.close()
    w.close()
    assert len(list(d.glob("health-*.db"))) == 1
