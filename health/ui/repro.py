"""Reproductive health — cycle days, flow, symptoms and notes.

Off until the user turns it on, and kept out of reports until they tick it on
the Reports screen. Every figure shown is arithmetic on logged days and says
how many cycles it rests on; nothing here is a prediction of fertility.
"""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit,
                               QFrame, QGridLayout, QHBoxLayout, QHeaderView,
                               QLineEdit, QPushButton, QTableView, QVBoxLayout,
                               QWidget)

from ..services import cycle as CY
from .records import _Table
from .shell import Inspector, card, label
from .theme import S1, S2, S3, S4, S5, Theme

FLOW_CHOICES = [("Not recorded", None), ("None", "none"), ("Spotting", "spotting"),
                ("Light", "light"), ("Medium", "medium"), ("Heavy", "heavy")]
FLOW_TEXT = {value: text for text, value in FLOW_CHOICES}
HEADERS = ["Date", "Flow", "Symptoms", "Notes"]


def _d(day: date | None) -> str:
    return "—" if day is None else f"{day.day} {day.strftime('%b')}"


class ReproScreen(QWidget):
    changed = Signal()

    def __init__(self, theme: Theme, con, day: date, tz_name="America/Chicago",
                 today: date | None = None):
        super().__init__()
        self.theme, self.con, self.day, self.tz = theme, con, day, tz_name
        self.today = today or date.today()
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(S5, S4, S5, S4)
        self.col.setSpacing(S3)
        self.body: QWidget | None = None
        self.rebuild()

    # -- on / off ----------------------------------------------------------
    def rebuild(self) -> None:
        if self.body is not None:
            self.col.removeWidget(self.body)
            self.body.deleteLater()
        self.body = self._on_view() if CY.is_on(self.con) else self._off_view()
        self.col.addWidget(self.body, 1)

    def turn_on(self) -> None:
        CY.turn_on(self.con)
        self.rebuild()
        self.changed.emit()

    def turn_off(self) -> None:
        CY.turn_off(self.con)
        self.rebuild()
        self.changed.emit()

    def _off_view(self) -> QWidget:
        t = self.theme
        wrap = QWidget()
        outer = QVBoxLayout(wrap)
        outer.setContentsMargins(0, 0, 0, 0)
        box = card(t)
        col = QVBoxLayout(box)
        col.setContentsMargins(S4, S4, S4, S4)
        col.setSpacing(S2)
        col.addWidget(label("Reproductive health is turned off", t, "section"))
        kept = len(CY.entries(self.con))
        text = ("Turn it on to keep track of periods, flow, related symptoms and "
                "notes. It stays private on this computer, and it is left out of "
                "every report unless you tick it on the Reports screen.")
        if kept:
            text += (f" Your {kept} earlier entr{'y is' if kept == 1 else 'ies are'} "
                     "still saved and will come back when you turn it on.")
        col.addWidget(label(text, t, "meta", wrap=True))
        row = QHBoxLayout()
        self.on_btn = QPushButton("Turn on Reproductive health")
        self.on_btn.setObjectName("primary")
        self.on_btn.setCursor(Qt.PointingHandCursor)
        self.on_btn.clicked.connect(lambda _c=False: self.turn_on())
        row.addWidget(self.on_btn)
        row.addStretch(1)
        col.addLayout(row)
        outer.addWidget(box)
        outer.addStretch(1)
        return wrap

    # -- the working screen ----------------------------------------------------
    def _on_view(self) -> QWidget:
        t = self.theme
        wrap = QWidget()
        col = QVBoxLayout(wrap)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(S3)

        tiles = QHBoxLayout()
        tiles.setSpacing(S2)
        self.tiles: dict[str, tuple] = {}
        for key, title in (("cycle_day", "Cycle day"), ("last", "Last period started"),
                           ("avg", "Usual cycle"), ("next", "Next period, estimate")):
            box = card(t)
            c = QVBoxLayout(box)
            c.setContentsMargins(S3, S2, S3, S2)
            c.setSpacing(0)
            c.addWidget(label(title, t, "meta"))
            value = label("—", t, "numeral")
            c.addWidget(value)
            note = label("", t, "tiny", wrap=True)
            c.addWidget(note)
            tiles.addWidget(box, 1)
            self.tiles[key] = (value, note)
        col.addLayout(tiles)

        col.addWidget(self._form())

        head = QHBoxLayout()
        head.addWidget(label("Entries", t, "section"))
        head.addStretch(1)
        self.remove_btn = QPushButton("Remove selected entry")
        self.remove_btn.setObjectName("tiny")
        self.remove_btn.setCursor(Qt.PointingHandCursor)
        self.remove_btn.clicked.connect(lambda _c=False: self.remove_selected())
        head.addWidget(self.remove_btn)
        self.off_btn = QPushButton("Turn off")
        self.off_btn.setObjectName("tiny")
        self.off_btn.setCursor(Qt.PointingHandCursor)
        self.off_btn.setToolTip("Hides this section. Your entries are kept.")
        self.off_btn.clicked.connect(lambda _c=False: self.turn_off())
        head.addWidget(self.off_btn)
        col.addLayout(head)

        self.table = QTableView()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.horizontalHeader().setHighlightSections(False)
        col.addWidget(self.table, 1)
        self.empty = label("No entries yet. Add the first one above.", t, "tiny")
        col.addWidget(self.empty)
        self.reload()
        return wrap

    def _form(self) -> QFrame:
        t = self.theme
        box = card(t)
        col = QVBoxLayout(box)
        col.setContentsMargins(S3, S3, S3, S3)
        col.setSpacing(S2)
        col.addWidget(label("Add or change a day", t, "section"))

        row = QHBoxLayout()
        row.setSpacing(S2)
        row.addWidget(label("Date", t, "meta"))
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("d MMM yyyy")
        self.date_edit.setDate(QDate(self.day.year, self.day.month, self.day.day))
        self.date_edit.setMaximumDate(QDate(self.today.year, self.today.month,
                                            self.today.day))
        self.date_edit.dateChanged.connect(lambda _d: self._load_day())
        row.addWidget(self.date_edit)
        row.addSpacing(S2)
        row.addWidget(label("Flow", t, "meta"))
        self.flow = QComboBox()
        for text, value in FLOW_CHOICES:
            self.flow.addItem(text, value)
        row.addWidget(self.flow)
        row.addSpacing(S2)
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Notes (optional)")
        row.addWidget(self.notes, 1)
        col.addLayout(row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(S4)
        grid.setVerticalSpacing(S1)
        self.symptom_boxes: dict[str, QCheckBox] = {}
        for i, name in enumerate(CY.SYMPTOMS):
            cb = QCheckBox(name)
            cb.setCursor(Qt.PointingHandCursor)
            grid.addWidget(cb, i // 5, i % 5)
            self.symptom_boxes[name] = cb
        col.addLayout(grid)

        foot = QHBoxLayout()
        self.form_note = label("", t, "tiny", wrap=True)
        foot.addWidget(self.form_note, 1)
        self.save_btn = QPushButton("Save day")
        self.save_btn.setObjectName("primary")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(lambda _c=False: self.save())
        foot.addWidget(self.save_btn)
        col.addLayout(foot)
        self._load_day()
        return box

    def form_date(self) -> date:
        return self.date_edit.date().toPython()

    def _load_day(self) -> None:
        """Show what is already saved for the chosen date, so saving edits it."""
        old = CY.entry_on(self.con, self.form_date())
        chosen = set()
        if old is None:
            self.flow.setCurrentIndex(0)
            self.notes.clear()
            self.save_btn.setText("Save day")
            self.form_note.setText("")
        else:
            import json
            self.flow.setCurrentIndex(max(0, self.flow.findData(old["flow"])))
            self.notes.setText(old["notes"] or "")
            chosen = set(json.loads(old["symptoms_json"] or "[]"))
            self.save_btn.setText("Save changes")
            self.form_note.setText("This day already has an entry. Saving replaces it.")
        for name, cb in self.symptom_boxes.items():
            cb.setChecked(name in chosen)

    def save(self) -> bool:
        symptoms = [n for n, cb in self.symptom_boxes.items() if cb.isChecked()]
        try:
            CY.log_entry(self.con, self.form_date(), self.tz,
                         flow=self.flow.currentData(), symptoms=symptoms,
                         notes=self.notes.text())
        except ValueError:
            self.form_note.setText("Choose a flow, tick a symptom or write a note "
                                   "before saving.")
            return False
        self.reload()
        self._load_day()
        self.form_note.setText(f"Saved {_d(self.form_date())}.")
        self.changed.emit()
        return True

    def remove_selected(self) -> bool:
        idx = self.table.currentIndex()
        rid = self.model.id_at(idx.row()) if idx.isValid() else None
        if rid is None:
            self.form_note.setText("Click an entry in the list first, then Remove.")
            return False
        CY.remove_entry(self.con, rid)
        self.reload()
        self._load_day()
        self.form_note.setText("Entry removed.")
        self.changed.emit()
        return True

    def reload(self) -> None:
        s = CY.summary(self.con, self.today)
        value, note = self.tiles["cycle_day"]
        value.setText("—" if s["cycle_day"] is None else str(s["cycle_day"]))
        note.setText("counted from the first day of the last period"
                     if s["cycle_day"] else "log a day with flow to start counting")
        value, note = self.tiles["last"]
        value.setText(_d(s["last_start"]))
        note.setText(f"periods usually last {s['avg_period']} days"
                     if s["avg_period"] else "")
        value, note = self.tiles["avg"]
        value.setText("—" if s["avg_cycle"] is None else f"{s['avg_cycle']} days")
        if s["avg_cycle"] is None:
            note.setText("needs two period starts")
        else:
            n = s["cycles_used"]
            spread = (f", from {s['shortest']} to {s['longest']}"
                      if s["shortest"] != s["longest"] else "")
            note.setText(f"from your last {n} cycle{'' if n == 1 else 's'}{spread}")
        value, note = self.tiles["next"]
        if s["next"] is None:
            value.setText("—")
            note.setText("needs three period starts")
        else:
            value.setText(f"{_d(s['next']['earliest'])} – {_d(s['next']['latest'])}")
            note.setText(f"a rough range from {s['next']['cycles']} cycles, "
                         "not a prediction")

        rows = CY.entries(self.con, limit=400)
        data = [(r["local_date"], FLOW_TEXT.get(r["flow"], "Not recorded"),
                 ", ".join(r["symptoms"]) or "—", r["notes"] or "") for r in rows]
        self.model = _Table(HEADERS, data, [r["cycle_entry_id"] for r in rows])
        self.table.setModel(self.model)
        hdr = self.table.horizontalHeader()
        hdr.setStretchLastSection(True)
        for c in range(3):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.remove_btn.setEnabled(bool(rows))

    def summary(self) -> str:
        if not CY.is_on(self.con):
            return "Reproductive health is turned off"
        n = len(CY.entries(self.con))
        p = len(CY.periods(self.con))
        return (f"{n} day{'' if n == 1 else 's'} logged · "
                f"{p} period{'' if p == 1 else 's'} on file")


def repro_inspector(theme: Theme, con) -> Inspector:
    insp = Inspector(theme)

    def head(text):
        lb = label(text, theme, "section")
        lb.setContentsMargins(0, S3, 0, S2)
        insp.col.addWidget(lb)

    head("How the numbers work")
    insp.add_text("A period is a run of days logged with light, medium or heavy "
                  "flow. Spotting is saved but does not start a period. Flow days "
                  "up to three days apart count as the same period.", "tiny", wrap=True)
    insp.add_text("A cycle runs from the first day of one period to the first day "
                  "of the next. Gaps shorter than 15 or longer than 60 days are left "
                  "out of the average, because they usually mean days were not "
                  "logged.", "tiny", wrap=True)
    head("Privacy")
    on = CY.is_on(con)
    insp.add_text("Stored only on this computer. It appears in a report only if "
                  "you tick Reproductive health on the Reports screen."
                  if on else "Turned off. Nothing is shown or reported.",
                  "tiny", wrap=True)
    head("Not medical advice")
    insp.add_text("The estimate is simple arithmetic on your own dates. It is not "
                  "a fertility or contraception tool.", "tiny", wrap=True)
    insp.col.addStretch(1)
    return insp
