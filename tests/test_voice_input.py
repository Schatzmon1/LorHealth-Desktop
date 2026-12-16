"""Voice typing into Log a meal.

Windows voice typing (Win+H) inserts dictated words as in-progress composition
text and commits them later, sometimes not at all before the user presses Save.
Qt leaves that text out of text() and sends no textChanged, so the app used to
ignore a second dictation after the first was deleted.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtWidgets import QApplication

from health.db.connection import open_db
from health.services import foodpack as FP
import health.ui.app as A

SENTENCE = "2 eggs, white toast, coffee with creme and orange juice"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path):
    db = tmp_path / "voice.db"
    con = open_db(db)
    FP.ensure_pack(con)
    con.close()
    w = A.make_window("light", db, day=date.today(), backup_on_close=False,
                      backup_timer=False)
    w.show()
    app.processEvents()
    yield w
    w.close()


def compose(field, text):
    """Words shown in the box but not yet committed, as dictation does."""
    QCoreApplication.sendEvent(field, QInputMethodEvent(text, []))


def commit(field, text):
    ev = QInputMethodEvent("", [])
    ev.setCommitString(text)
    QCoreApplication.sendEvent(field, ev)


def meals(win):
    return win.con.execute("select count(*) from health_event where event_type='meal'"
                           " and deleted_at_utc is null").fetchone()[0]


def test_words_still_being_dictated_are_matched(app, win):
    _ov, panel = A.show_quick_add(win, win.con, win.day)
    compose(panel.input, SENTENCE)
    app.processEvents()
    assert panel.input.text() == ""                 # Qt has not committed them
    assert len(panel.item_rows) == 5                # but the foods are shown
    assert panel.save_btn.isEnabled()


def test_dictate_delete_and_dictate_again_then_save(app, win):
    _ov, panel = A.show_quick_add(win, win.con, win.day)
    # first dictation, committed
    compose(panel.input, SENTENCE)
    commit(panel.input, SENTENCE)
    app.processEvents()
    assert len(panel.item_rows) == 5
    # the user deletes it
    panel.input.clear()
    app.processEvents()
    assert panel.proposal is None
    # second dictation is left in progress, then Save
    compose(panel.input, SENTENCE)
    app.processEvents()
    assert len(panel.item_rows) == 5
    before = meals(win)
    panel._save()
    app.processEvents()
    assert meals(win) == before + 1, "the dictated meal was not saved"
    assert win.overlay is None
