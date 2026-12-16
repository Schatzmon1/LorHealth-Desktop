"""Dictation · read a spoken account of the day into entries, after a preview.

The person records their day on a voice recorder (a Plaud, a phone), exports
the transcript as a text or Word file, and chooses it here, or pastes the
text. Every proposed entry is shown with the exact words it came from and
every assumption made. Sentences that could not be read are listed with the
reason. Nothing is written until Import, and only the ticked rows.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QCheckBox, QDateEdit, QFileDialog, QFrame, QHBoxLayout,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from ..services import dictation as DS
from .shell import Inspector, label, pill
from .theme import S1, S2, S3, S4, S5, Theme

ACTION_TEXT = {"add": ("New", "accent"), "update": ("Changed", "warn"),
               "delete": ("Removed", "danger"), "skip": ("Already imported", "neutral"),
               "cannot": ("Cannot import", "danger")}


def _card(theme: Theme) -> QFrame:
    fr = QFrame()
    fr.setObjectName("card")
    fr.setStyleSheet(
        f"QFrame#card {{ background:{theme.panel}; border:1px solid {theme.rule2};"
        f" border-radius:{theme.radius}px; }} QLabel {{ background:transparent; }}")
    return fr


def _button(text: str, primary=False) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("primary" if primary else "ghost")
    b.setCursor(Qt.PointingHandCursor)
    return b


class EntryRow(QFrame):
    """One proposed entry: tick box, what it is, when, the words, the guesses."""

    def __init__(self, theme: Theme, change):
        super().__init__()
        self.change = change
        entry = change.entry
        row = QHBoxLayout(self)
        row.setContentsMargins(S2, S1, S2, S1)
        row.setSpacing(S2)
        self.check = QCheckBox()
        self.check.setChecked(change.selected)
        self.check.setEnabled(change.action not in ("skip", "cannot"))
        self.check.toggled.connect(self._toggled)
        row.addWidget(self.check, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(change.summary, theme, "base", wrap=True))
        sub = change.when + (f" · {change.problem}" if change.problem else "")
        col.addWidget(label(sub, theme, "tiny", wrap=True))
        self.heard_label = label(f"heard: “{entry.get('heard', '')}”", theme, "tiny",
                                 wrap=True)
        self.heard_label.setStyleSheet(f"color:{theme.ink2}; font-style:italic;")
        col.addWidget(self.heard_label)
        guesses = entry.get("assumptions") or []
        self.assumed_label = None
        if guesses:
            self.assumed_label = label("assumed: " + "; ".join(guesses), theme, "tiny",
                                       wrap=True)
            self.assumed_label.setStyleSheet(f"color:{theme.amber_ink};")
            col.addWidget(self.assumed_label)
        row.addLayout(col, 1)
        text, tone = ACTION_TEXT[change.action]
        row.addWidget(pill(text, theme, tone), 0, Qt.AlignTop)

    def _toggled(self, on: bool):
        self.change.selected = on


class UnreadRow(QFrame):
    def __init__(self, theme: Theme, item: DS.Unread):
        super().__init__()
        self.item = item
        col = QVBoxLayout(self)
        col.setContentsMargins(S2, S1, S2, S1)
        col.setSpacing(1)
        col.addWidget(label(f"“{item.heard}”", theme, "base", wrap=True))
        why = label(item.reason, theme, "tiny", wrap=True)
        why.setStyleSheet(f"color:{theme.ink3};")
        col.addWidget(why)


class DictationScreen(QWidget):
    def __init__(self, theme: Theme, con, tz_name: str, say=None, after_import=None,
                 today: date | None = None):
        super().__init__()
        self.theme, self.con, self.tz = theme, con, tz_name
        self.say = say or (lambda _t: None)
        self.after_import = after_import
        self.text = ""
        self.source_name = ""
        self.reading: DS.Reading | None = None
        self.changes = []
        self.last_changes = []
        self.rows: list[EntryRow] = []
        self.unread_rows: list[UnreadRow] = []
        self._index = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        self.col = QVBoxLayout(body)
        self.col.setContentsMargins(S5, S4, S5, S4)
        self.col.setSpacing(S3)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        t = theme
        card = _card(t)
        cc = QVBoxLayout(card)
        cc.setContentsMargins(S4, S3, S4, S3)
        cc.setSpacing(S2)
        cc.addWidget(label("Import dictated notes", t, "section"))
        cc.addWidget(label(
            "Talk through your day on a voice recorder, export the transcript as a text "
            "or Word file, and choose it here, or paste the text below. You see every "
            "entry, with the words it came from, before anything is added.",
            t, "meta", wrap=True))
        day_row = QHBoxLayout()
        day_row.setSpacing(S2)
        day_row.addWidget(label("Day these notes are about", t, "meta"))
        self.day_edit = QDateEdit()
        self.day_edit.setCalendarPopup(True)
        self.day_edit.setDisplayFormat("ddd d MMM yyyy")
        d = today or date.today()
        self.day_edit.setDate(QDate(d.year, d.month, d.day))
        self.day_edit.dateChanged.connect(self._day_changed)
        day_row.addWidget(self.day_edit)
        day_row.addStretch(1)
        self.choose_btn = _button("Choose a transcript file…", primary=True)
        self.choose_btn.clicked.connect(self.choose_file)
        day_row.addWidget(self.choose_btn)
        cc.addLayout(day_row)

        self.text_box = QPlainTextEdit()
        self.text_box.setPlaceholderText(
            "…or paste the transcript here. For example: “For breakfast I had two eggs "
            "and toast around 7:30. Took my metoprolol. Walked the dog for half an hour "
            "at 4. Headache after lunch, about a 5 out of 10.”")
        self.text_box.setMinimumHeight(110)
        self.text_box.setStyleSheet(
            f"QPlainTextEdit {{ background:{t.panel}; color:{t.ink};"
            f" border:1px solid {t.rule}; border-radius:6px; padding:6px;"
            f" font-size:{t.t_base}px; }}")
        cc.addWidget(self.text_box)
        rr = QHBoxLayout()
        rr.addWidget(label("Tip: name what each thing is and when — “for lunch”, "
                           "“at 4”, “for 30 minutes”, “a 6 out of 10”. Anything the app "
                           "can't read is listed, never guessed.", t, "tiny", wrap=True), 1)
        self.read_btn = _button("Read the text")
        self.read_btn.clicked.connect(self.read_text)
        rr.addWidget(self.read_btn)
        cc.addLayout(rr)
        self.col.addWidget(card)

        self.preview = _card(t)
        self.pv = QVBoxLayout(self.preview)
        self.pv.setContentsMargins(S4, S3, S4, S3)
        self.pv.setSpacing(S1)
        self.preview.hide()
        self.col.addWidget(self.preview)
        self.col.addStretch(1)

    # -- input ----------------------------------------------------------
    def day(self) -> date:
        return self.day_edit.date().toPython()

    def choose_file(self):
        path, _f = QFileDialog.getOpenFileName(
            self, "Choose the transcript", str(Path.home()),
            "Transcripts (*.txt *.md *.docx *.srt *.vtt);;All files (*)")
        if path:
            self.load_file(path)

    def load_file(self, path):
        try:
            text = DS.read_file(path)
        except (ValueError, OSError, KeyError) as exc:
            QMessageBox.warning(self, "Could not read the file", str(exc))
            return None
        found = DS.day_from_name(path)
        if found:
            self.day_edit.blockSignals(True)
            self.day_edit.setDate(QDate(found.year, found.month, found.day))
            self.day_edit.blockSignals(False)
        self.text_box.setPlainText(text)
        self.source_name = Path(path).name
        return self._read(text)

    def read_text(self):
        text = self.text_box.toPlainText().strip()
        if not text:
            self.say("Paste a transcript or choose a file first")
            return None
        self.source_name = self.source_name or "pasted text"
        return self._read(text)

    def _day_changed(self, _qd):
        if self.text:
            self._read(self.text)

    def _read(self, text: str):
        if self._index is None:
            from ..services import foodpack as FP
            self._index = FP.FastFoodIndex.load(self.con)
        self.text = text
        self.reading = DS.read(self.con, text, self.day(), self.tz, index=self._index)
        self.changes = DS.plan(self.con, self.reading)
        self._draw_preview()
        n_add = sum(c.action == "add" for c in self.changes)
        self.say(f"Read {self.reading.clauses} statement(s): {n_add} ready to import, "
                 f"{len(self.reading.unread)} not understood · nothing saved yet")
        return self.changes

    # -- preview --------------------------------------------------------
    def _clear_preview(self):
        while self.pv.count():
            item = self.pv.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            elif item.layout() is not None:
                lay = item.layout()
                while lay.count():
                    sub = lay.takeAt(0).widget()
                    if sub is not None:
                        sub.deleteLater()
        self.rows, self.unread_rows = [], []

    def _draw_preview(self):
        self._clear_preview()
        t = self.theme
        n = {a: sum(c.action == a for c in self.changes) for a in ACTION_TEXT}
        self.pv.addWidget(label(f"From {self.source_name or 'the transcript'}", t, "section"))
        parts = [f"{n['add']} new"]
        if n["skip"]:
            parts.append(f"{n['skip']} already imported")
        if n["cannot"]:
            parts.append(f"{n['cannot']} cannot be imported")
        parts.append(f"{len(self.reading.unread)} not understood")
        self.pv.addWidget(label(
            ", ".join(parts) + ". Check each entry against the words it came from, and "
            "untick anything that is wrong. Amber lines are guesses.", t, "meta", wrap=True))
        if not self.changes:
            self.pv.addWidget(label("No entries could be read from this text.", t, "meta"))
        from ..services import phone_sync as PS
        from .phone import UnknownMedsCard
        unknown = PS.unknown_medications(self.changes)
        self.meds_card = None
        if unknown:
            self.meds_card = UnknownMedsCard(t, self.con, unknown, self.tz,
                                             self.medications_added)
            self.pv.addWidget(self.meds_card)
        for ch in self.changes:
            r = EntryRow(t, ch)
            self.rows.append(r)
            self.pv.addWidget(r)
        if self.reading.unread:
            head = label("Not understood", t, "section")
            head.setContentsMargins(0, S3, 0, 0)
            self.pv.addWidget(head)
            self.pv.addWidget(label(
                "These sentences were not turned into entries. Log them by hand if they "
                "matter, or say them more plainly next time.", t, "tiny", wrap=True))
            for u in self.reading.unread:
                r = UnreadRow(t, u)
                self.unread_rows.append(r)
                self.pv.addWidget(r)
        bar = QHBoxLayout()
        bar.addStretch(1)
        cancel = _button("Cancel")
        cancel.clicked.connect(self.cancel)
        bar.addWidget(cancel)
        self.import_btn = _button("Import ticked entries", primary=True)
        self.import_btn.clicked.connect(self.do_import)
        self.import_btn.setEnabled(any(c.action == "add" for c in self.changes))
        bar.addWidget(self.import_btn)
        self.pv.addLayout(bar)
        self.preview.show()

    def medications_added(self, names):
        """Read the same text again now those medications are on file."""
        shown = ", ".join(real for _h, real in names)
        self._read(self.text)
        self.say(f"Added to your medications: {shown} · now import the doses")

    def cancel(self):
        self.reading, self.changes = None, []
        self._clear_preview()
        self.preview.hide()
        self.say("Nothing imported")

    def do_import(self) -> dict:
        res = DS.apply(self.con, self.changes)
        msg = f"From dictation: {res['added']} added"
        if res["failed"]:
            msg += f" · {res['failed']} could not be imported"
            QMessageBox.warning(self, "Some entries were not imported",
                                "\n".join(res["problems"][:12]))
        self.last_changes = self.changes
        self.reading, self.changes, self.text = None, [], ""
        self.text_box.clear()
        self.source_name = ""
        self._clear_preview()
        self.preview.hide()
        self.say(msg)
        if self.after_import:
            self.after_import()
        return res


def dictation_inspector(theme: Theme, con) -> Inspector:
    ins = Inspector(theme)
    ins.section("Dictation")
    n = con.execute("""select count(distinct source_ref) from provenance
                       where source_ref like 'dictation:%'""").fetchone()[0]
    ins.add_text(f"{n} entries have come from dictated notes so far." if n else
                 "Nothing has been imported from dictation yet.", "meta", wrap=True)
    ins.section("What happens here")
    ins.add_text("The transcript is read on this computer with plain rules. No AI "
                 "service is used and nothing is sent anywhere. Each imported entry "
                 "keeps the sentence it came from in its notes.", wrap=True)
    ins.section("Before the transcript gets here")
    ins.add_text("Turning speech into text happens in the recorder's own app. Some "
                 "recorders, Plaud included, do that on their company's servers, so "
                 "what you say there leaves this computer. That is outside this app's "
                 "control.", wrap=True)
    ins.col.addStretch(1)
    return ins
