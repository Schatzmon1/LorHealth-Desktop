"""People · choose whose records to open, and add, rename or delete people.

Shown when the app starts if more than one person is set up, and from People
in the menu. Each person's records are a separate file; nothing is shared.
Deleting asks for the name to be typed, and keeps a final copy of the
records by default.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QHBoxLayout, QInputDialog,
                               QLineEdit, QMessageBox, QPushButton, QVBoxLayout)

from ..services import people as PP
from .shell import build_qss, label, pill
from .theme import S1, S2, S3, S4, Theme


def _button(text: str, primary=False) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("primary" if primary else "ghost")
    b.setCursor(Qt.PointingHandCursor)
    return b


class PeopleDialog(QDialog):
    """`open_now` is the person whose records are open (None at start-up).
    After exec(), `chosen` is the person picked to open, or None."""

    def __init__(self, theme: Theme, open_now: str | None = None, parent=None):
        super().__init__(parent)
        self.theme, self.open_now = theme, open_now
        self.chosen: PP.Person | None = None
        self.setWindowTitle("People · Personal Health")
        self.setStyleSheet(build_qss(theme))
        self.setMinimumWidth(520)
        col = QVBoxLayout(self)
        col.setContentsMargins(S4, S4, S4, S4)
        col.setSpacing(S3)
        col.addWidget(label("Who is using Personal Health?" if open_now is None
                            else "People", theme, "section"))
        col.addWidget(label(
            "Each person's records are kept in a file of their own, with their own "
            "backups, phone passphrase and inbox folder.", theme, "meta", wrap=True))
        self.list_col = QVBoxLayout()
        self.list_col.setSpacing(S1)
        col.addLayout(self.list_col)

        add = QHBoxLayout()
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("Name of a new person")
        self.new_name.returnPressed.connect(lambda: self.add_person())
        add.addWidget(self.new_name, 1)
        self.add_btn = _button("Add person")
        self.add_btn.clicked.connect(lambda: self.add_person())
        add.addWidget(self.add_btn)
        col.addLayout(add)
        self.message = label("", theme, "tiny", wrap=True)
        col.addWidget(self.message)

        foot = QHBoxLayout()
        foot.addStretch(1)
        close = _button("Quit" if open_now is None else "Close")
        close.clicked.connect(self.reject)
        foot.addWidget(close)
        col.addLayout(foot)
        self.rows: dict[str, QFrame] = {}
        self.refresh()

    # -- list -----------------------------------------------------------
    def refresh(self):
        while self.list_col.count():
            w = self.list_col.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.rows = {}
        everyone = PP.everyone()
        t = self.theme
        for person in everyone:
            fr = QFrame()
            fr.setObjectName("personRow")
            fr.setStyleSheet(f"QFrame#personRow {{ background:{t.panel};"
                             f" border:1px solid {t.rule}; border-radius:{t.radius_s}px; }}"
                             " QLabel { background:transparent; }")
            row = QHBoxLayout(fr)
            row.setContentsMargins(S3, S2, S3, S2)
            row.setSpacing(S2)
            row.addWidget(label(person.name, t, "base"), 1)
            here = person.id == self.open_now
            if here:
                row.addWidget(pill("open now", t, "accent"))
            else:
                go = _button("Open", primary=True)
                go.clicked.connect(lambda _f=False, p=person: self.choose(p))
                row.addWidget(go)
            ren = _button("Rename")
            ren.clicked.connect(lambda _f=False, p=person: self.rename_person(p.id))
            row.addWidget(ren)
            rm = _button("Delete")
            rm.setEnabled(len(everyone) > 1 and not here)
            rm.setToolTip("Switch to someone else first" if here else
                          "There must always be one person" if len(everyone) <= 1
                          else "Delete this person and their records")
            rm.clicked.connect(lambda _f=False, p=person: self.delete_person(p.id))
            row.addWidget(rm)
            rm.setVisible(rm.isEnabled())       # a greyed button reads as clickable
            fr.open_btn = None if here else go
            fr.delete_btn = rm
            self.list_col.addWidget(fr)
            self.rows[person.id] = fr

    def _say(self, text: str, bad=False):
        self.message.setText(text)
        self.message.setStyleSheet(f"color:{self.theme.danger_ink};" if bad else "")

    # -- actions --------------------------------------------------------
    def choose(self, person: PP.Person):
        self.chosen = person
        self.accept()

    def add_person(self, name: str | None = None) -> PP.Person | None:
        name = self.new_name.text() if name is None else name
        try:
            person = PP.add(name)
        except ValueError as exc:
            self._say(str(exc).capitalize(), bad=True)
            return None
        self.new_name.clear()
        self.refresh()
        self._say(f"Added {person.name}. Click Open to start their records.")
        return person

    def rename_person(self, pid: str, name: str | None = None) -> PP.Person | None:
        person = PP.get(pid)
        if person is None:
            return None
        if name is None:
            name, ok = QInputDialog.getText(self, "Rename", "New name:", text=person.name)
            if not ok:
                return None
        try:
            renamed = PP.rename(pid, name)
        except ValueError as exc:
            self._say(str(exc).capitalize(), bad=True)
            return None
        self.refresh()
        self._say(f"Renamed to {renamed.name}.")
        return renamed

    def delete_person(self, pid: str, typed: str | None = None,
                      keep_copy: bool | None = None):
        """Asks twice: the name must be typed, and a final copy is kept unless
        the box is unticked. Returns where the copy went, or None."""
        person = PP.get(pid)
        if person is None:
            return None
        if typed is None:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Delete a person")
            box.setText(f"Delete {person.name} and all of their records?")
            box.setInformativeText(
                "Their meals, medications, symptoms, readings, backups and phone "
                "settings are removed from this PC.")
            keep = QCheckBox("Keep a final copy of their records (recommended)")
            keep.setChecked(True)
            box.setCheckBox(keep)
            box.setStandardButtons(QMessageBox.Cancel | QMessageBox.Yes)
            box.button(QMessageBox.Yes).setText("Continue")
            box.setDefaultButton(QMessageBox.Cancel)
            if box.exec() != QMessageBox.Yes:
                return None
            keep_copy = keep.isChecked()
            typed, ok = QInputDialog.getText(
                self, "Delete a person", f"To confirm, type their name: {person.name}")
            if not ok:
                return None
        if typed.strip().lower() != person.name.lower():
            self._say("The name typed did not match, so nobody was deleted.", bad=True)
            return None
        try:
            kept = PP.delete(pid, keep_copy=True if keep_copy is None else keep_copy,
                             open_now=self.open_now)
        except (ValueError, OSError) as exc:
            self._say(f"Not deleted: {exc}", bad=True)
            return None
        self.refresh()
        self._say(f"Deleted {person.name}."
                  + (f" A final copy of their records is in {kept}." if kept else ""))
        return kept or True


def choose_at_start(theme: Theme) -> PP.Person | None:
    """With one person, open their records straight away. With more, ask."""
    everyone = PP.everyone()
    if len(everyone) == 1:
        return everyone[0]
    dlg = PeopleDialog(theme)
    if dlg.exec() == QDialog.Accepted and dlg.chosen is not None:
        return dlg.chosen
    return None
