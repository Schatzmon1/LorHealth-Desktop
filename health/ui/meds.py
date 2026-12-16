"""Phase 3 · Medications — scheduled slots, not assumed swallows.

The top of the screen is a checklist of what is still to take that day: tick
every one taken (or Select all) and press Taken once. Nothing is auto-marked
taken. Adding or changing a medication opens a small window, so the screen
does not jump; the medication list and the history fold away.
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone

from PySide6.QtCore import Qt, QTime, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFrame,
                               QHBoxLayout, QHeaderView, QLineEdit, QPushButton,
                               QScrollArea, QTableView, QTimeEdit, QVBoxLayout, QWidget)

from ..domain.timeutil import parse_utc, resolve, stamp_at
from ..services import meds as M
from .records import _Table
from .shell import Inspector, card, label, pill
from .theme import S1, S2, S3, S4, S5, Theme

STATUS_LABEL = {"scheduled": "Due", "taken": "Taken", "taken_late": "Taken late",
                "skipped": "Skipped", "unknown": "Unrecorded"}
STATUS_TONE = {"scheduled": "amber", "taken": "ink2", "taken_late": "amber",
               "skipped": "ink3", "unknown": "ink3"}
HISTORY_HEADERS = ["Medication", "Dose", "Schedule", "From", "To", "Why it changed"]


def _dose_text(amount, unit, strength=None) -> str:
    if amount is None and not strength:
        return "—"
    amt = f"{amount:g} {unit or ''}".strip() if amount is not None else ""
    return amt or (strength or "—")


def _schedule_text(reg) -> str:
    if reg["schedule_kind"] == "fixed_times":
        times = (reg["times_local_json"] or "[]").strip("[]").replace('"', "")
        return times.replace(",", " · ") if times else "—"
    if reg["schedule_kind"] == "interval":
        return f"every {reg['interval_hours']:g} h"
    return "as needed"


class DoseRow(QFrame):
    answered = Signal(int, str)
    edit_requested = Signal(int)

    def __init__(self, theme: Theme, dose, overdue: bool = False):
        super().__init__()
        self.theme = theme
        self.dose = dose
        self.setObjectName("card")
        border = theme.amber_rule if overdue else theme.rule2
        self.setStyleSheet(
            f"QFrame#card {{ background:{theme.panel}; border:1px solid {border};"
            f" border-radius:6px; }} QLabel {{ background:transparent; }}")
        row = QHBoxLayout(self)
        row.setContentsMargins(S3, S2, S3, S2)
        row.setSpacing(S3)

        when = dose["scheduled_local_time"] or \
            (dose["local_time"] if "local_time" in dose.keys() else None)
        self.time = label((when or "—")[:5], theme, "meta")
        self.time.setFixedWidth(44)
        row.addWidget(self.time)

        col = QVBoxLayout()
        col.setSpacing(0)
        name = label(dose["substance_name"], theme, "base")
        col.addWidget(name)
        detail = _dose_text(dose["dose_amount"], dose["dose_unit"], dose["strength"])
        if dose["route"]:
            detail = f"{detail} · {dose['route']}"
        col.addWidget(label(detail, theme, "tiny"))
        row.addLayout(col, 1)

        status = STATUS_LABEL.get(dose["status"], dose["status"])
        if overdue and dose["status"] == "scheduled":
            status = "Overdue"
        self.status = label(status, theme, "chip")
        self.status.setStyleSheet(
            f"color:{theme.amber_ink if overdue else theme.ink3};"
            f" background:{theme.amber_bg if overdue else theme.chip_bg};"
            f" border:1px solid {theme.amber_rule if overdue else theme.rule};"
            f" border-radius:9px; padding:1px 8px; font-size:{theme.t_chip}px;")
        row.addWidget(self.status)

        if dose["status"] == "scheduled":
            skip = QPushButton("Skip")
            skip.setObjectName("tiny")
            skip.setCursor(Qt.PointingHandCursor)
            skip.setToolTip("Record that this dose was not taken")
            skip.clicked.connect(lambda _f=False: self.answered.emit(
                dose["dose_event_id"], "skipped"))
            row.addWidget(skip)
            take = QPushButton("Taken")
            take.setObjectName("primary")
            take.setCursor(Qt.PointingHandCursor)
            take.setToolTip("Mark this dose as taken now")
            take.clicked.connect(lambda _f=False: self.answered.emit(
                dose["dose_event_id"], "taken"))
            row.addWidget(take)
            self.skip_btn, self.take_btn = skip, take
        else:
            if dose["status"] == "skipped" and dose["skip_reason"]:
                row.addWidget(label(dose["skip_reason"], theme, "tiny"))
            change = QPushButton("Change")
            change.setObjectName("tiny")
            change.setCursor(Qt.PointingHandCursor)
            change.setToolTip("Correct the answer or the time taken")
            change.clicked.connect(lambda _f=False: self.edit_requested.emit(
                dose["event_id"]))
            row.addWidget(change)
            self.change_btn = change


HOW_OFTEN = [("Once a day", ["08:00"]), ("Twice a day", ["08:00", "20:00"]),
             ("Three times a day", ["08:00", "14:00", "20:00"]),
             ("Only when needed", None)]
DOSE_UNITS = ["mg", "mcg", "g", "mL", "IU", "tablet", "capsule", "drop", "puff",
              "unit"]


def parse_times(text: str) -> list[str]:
    """'8, 20:30' -> ['08:00', '20:30']. Raises ValueError on anything else."""
    out = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        hh, _, mm = part.partition(":")
        hour, minute = int(hh), int(mm or 0)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(part)
        out.append(f"{hour:02d}:{minute:02d}")
    return sorted(set(out))


class MedForm(QFrame):
    """Add a medication, or change the dose of one already on the list."""

    submitted = Signal(dict)

    def __init__(self, theme: Theme):
        super().__init__()
        self.theme = theme
        self.setObjectName("card")
        self.editing = None          # the regimen row being changed, if any
        col = QVBoxLayout(self)
        col.setContentsMargins(S4, S3, S4, S3)
        col.setSpacing(S2)
        self.title = label("Add a medication", theme, "section")
        col.addWidget(self.title)

        row = QHBoxLayout()
        row.setSpacing(S2)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name, for example Amlodipine")
        row.addWidget(self.name, 3)
        self.amount = QLineEdit()
        self.amount.setPlaceholderText("Dose")
        self.amount.setFixedWidth(80)
        row.addWidget(self.amount)
        self.unit = QComboBox()
        self.unit.addItems(DOSE_UNITS)
        self.unit.setEditable(True)
        self.unit.setFixedWidth(96)
        row.addWidget(self.unit)
        col.addLayout(row)

        row2 = QHBoxLayout()
        row2.setSpacing(S2)
        self.often = QComboBox()
        for text, _times in HOW_OFTEN:
            self.often.addItem(text)
        self.often.currentIndexChanged.connect(self._often_changed)
        row2.addWidget(self.often)
        self.times_label = label("at", theme, "meta")
        row2.addWidget(self.times_label)
        self.times = QLineEdit("08:00")
        self.times.setToolTip("Times of day, separated by commas. 24-hour clock.")
        row2.addWidget(self.times, 1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("ghost")
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.clicked.connect(self.reset)
        self.cancel_btn.hide()
        row2.addWidget(self.cancel_btn)
        self.save_btn = QPushButton("Add medication")
        self.save_btn.setObjectName("primary")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self.submit)
        row2.addWidget(self.save_btn)
        col.addLayout(row2)

        self.note = label("", theme, "tiny", wrap=True)
        col.addWidget(self.note)
        for w in (self.name, self.amount, self.times):
            w.returnPressed.connect(self.submit)
        self.reset()

    def _often_changed(self, index: int) -> None:
        times = HOW_OFTEN[index][1]
        self.times.setVisible(times is not None)
        self.times_label.setVisible(times is not None)
        if times is not None:
            self.times.setText(", ".join(times))

    def reset(self) -> None:
        self.editing = None
        self.title.setText("Add a medication")
        self.save_btn.setText("Add medication")
        self.cancel_btn.hide()
        self.name.setEnabled(True)
        self.name.clear()
        self.amount.clear()
        self.unit.setCurrentText("mg")
        self.often.setCurrentIndex(0)
        self._often_changed(0)
        self.say("Doses start showing on My day from today.")

    def say(self, text: str, error: bool = False) -> None:
        self.note.setText(text)
        self.note.setStyleSheet(
            f"color:{self.theme.danger_ink if error else self.theme.ink3};")

    def edit(self, reg) -> None:
        """Load a current regimen so its dose or times can be changed."""
        self.editing = reg
        self.title.setText(f"Change {reg['substance_name']}")
        self.save_btn.setText("Save change")
        self.cancel_btn.show()
        self.name.setText(reg["substance_name"])
        self.name.setEnabled(False)
        self.amount.setText("" if reg["dose_amount"] is None
                            else f"{reg['dose_amount']:g}")
        self.unit.setCurrentText(reg["dose_unit"] or "mg")
        if reg["schedule_kind"] == "prn":
            self.often.setCurrentIndex(len(HOW_OFTEN) - 1)
        else:
            import json
            times = json.loads(reg["times_local_json"] or "[]")
            match = [i for i, (_t, ts) in enumerate(HOW_OFTEN)
                     if ts is not None and len(ts) == len(times)]
            self.often.setCurrentIndex(match[0] if match else 0)
            self.times.setText(", ".join(times))
        self.say("The old dose stays in your history. The new one starts today.")
        self.amount.setFocus()

    def submit(self) -> None:
        name = self.name.text().strip()
        if not name:
            self.say("Type the medication's name first.", error=True)
            return
        amount = None
        raw = self.amount.text().strip().replace(",", ".")
        if raw:
            try:
                amount = float(raw)
            except ValueError:
                amount = -1
            if amount <= 0:
                self.say("The dose must be a number, like 5 or 2.5.", error=True)
                return
        times = None
        if HOW_OFTEN[self.often.currentIndex()][1] is not None:
            try:
                times = parse_times(self.times.text())
            except ValueError:
                times = []
            if not times:
                self.say("Give at least one time of day, like 08:00 or 08:00, 20:00.",
                         error=True)
                return
        self.submitted.emit({
            "name": name, "amount": amount,
            "unit": (self.unit.currentText().strip() or None) if amount else None,
            "times": times, "editing": self.editing})


def _regular(reg) -> bool:
    """A medication taken every day whose times are not set yet (added from
    the phone or a spoken list): it belongs on the daily checklist."""
    return reg["schedule_kind"] == "prn" and \
        (reg["prn_instructions"] or "").lower().find("regularly") >= 0


class CheckRow(QFrame):
    """One thing to take on this day, with a tick box. `slot` is a scheduled
    dose waiting for an answer; otherwise `reg` is a medication with no set
    times (taken every day, or only when needed)."""

    toggled = Signal()

    def __init__(self, theme: Theme, *, slot=None, reg=None, note: str = "",
                 overdue: bool = False):
        super().__init__()
        self.slot, self.reg = slot, reg
        self.setObjectName("checkRow")
        border = theme.amber_rule if overdue else theme.rule2
        self.setStyleSheet(
            f"QFrame#checkRow {{ background:{theme.panel}; border:1px solid {border};"
            f" border-radius:6px; }} QLabel {{ background:transparent; }}")
        self.setCursor(Qt.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(S3, S1 + 2, S3, S1 + 2)
        row.setSpacing(S3)
        self.check = QCheckBox()
        self.check.toggled.connect(lambda _on: self.toggled.emit())
        row.addWidget(self.check)
        src = slot if slot is not None else reg
        when = (slot["scheduled_local_time"] or "")[:5] if slot is not None else \
            ("daily" if _regular(reg) else "if needed")
        self.time = label(when, theme, "meta")
        self.time.setFixedWidth(64)
        row.addWidget(self.time)
        name = label(src["substance_name"], theme, "base")
        name.setStyleSheet("font-weight:600;")
        row.addWidget(name)
        strength = slot["strength"] if slot is not None else None
        dose = _dose_text(src["dose_amount"], src["dose_unit"], strength)
        if dose != "—":
            row.addWidget(label(dose, theme, "meta"))
        row.addStretch(1)
        if overdue:
            row.addWidget(pill("Overdue", theme, "warn"))
        if note:
            row.addWidget(label(note, theme, "tiny"))
        self.name = src["substance_name"]

    def mousePressEvent(self, event):          # the whole row toggles the box
        if event.button() == Qt.LeftButton:
            self.check.toggle()
        super().mousePressEvent(event)


class MedRow(QFrame):
    """One medication being taken now, with what can be done to it."""

    def __init__(self, theme: Theme, reg, on_take, on_change, on_stop, on_delete=None):
        super().__init__()
        self.reg = reg
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(S4, S2, S3, S2)
        row.setSpacing(S2)
        name = label(reg["substance_name"], theme, "base")
        name.setStyleSheet("font-weight:600;")
        row.addWidget(name)
        row.addWidget(label(_dose_text(reg["dose_amount"], reg["dose_unit"]),
                            theme, "meta"))
        sched = "daily, times not set" if _regular(reg) else \
            _schedule_text(reg).replace("as needed", "when needed")
        row.addWidget(label(sched, theme, "meta"))
        row.addStretch(1)
        self.take_btn = None
        if reg["schedule_kind"] == "prn":
            self.take_btn = QPushButton("Took one now")
            self.take_btn.setObjectName("tiny")
            self.take_btn.setCursor(Qt.PointingHandCursor)
            self.take_btn.setToolTip("Record a dose taken at this moment")
            self.take_btn.clicked.connect(lambda _f=False: on_take(reg))
            row.addWidget(self.take_btn)
        self.change_btn = QPushButton("Change")
        self.change_btn.setObjectName("tiny")
        self.change_btn.setCursor(Qt.PointingHandCursor)
        self.change_btn.setToolTip("Change the dose or the times")
        self.change_btn.clicked.connect(lambda _f=False: on_change(reg))
        row.addWidget(self.change_btn)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("tiny")
        self.stop_btn.setCursor(Qt.PointingHandCursor)
        self.stop_btn.setToolTip("I no longer take this. Its history is kept.")
        self.stop_btn.clicked.connect(lambda _f=False: on_stop(reg))
        row.addWidget(self.stop_btn)
        self.delete_btn = None
        if on_delete is not None:
            self.delete_btn = QPushButton("Edit / delete")
            self.delete_btn.setObjectName("tiny")
            self.delete_btn.setCursor(Qt.PointingHandCursor)
            self.delete_btn.setToolTip("Fix the name or strength, or delete a "
                                       "medication added by mistake")
            self.delete_btn.clicked.connect(lambda _f=False: on_delete(reg))
            row.addWidget(self.delete_btn)


class MedDialog(QDialog):
    """Add a medication or change one, in a small window over the screen."""

    def __init__(self, theme: Theme, parent=None):
        super().__init__(parent)
        from .shell import build_qss
        self.setStyleSheet(build_qss(theme))
        self.setWindowTitle("Medication")
        self.setMinimumWidth(560)
        col = QVBoxLayout(self)
        col.setContentsMargins(S2, S2, S2, S2)
        self.form = MedForm(theme)
        self.form.cancel_btn.show()
        self.form.cancel_btn.clicked.disconnect()
        self.form.cancel_btn.clicked.connect(self.reject)
        col.addWidget(self.form)


class Fold(QWidget):
    """A section that folds away under its heading, so a long list does not
    push everything else down the screen."""

    def __init__(self, theme: Theme, title: str, open_: bool = True):
        super().__init__()
        self.title = title
        col = QVBoxLayout(self)
        col.setContentsMargins(0, S3, 0, 0)
        col.setSpacing(S1)
        self.head = QPushButton()
        self.head.setObjectName("ghost")
        self.head.setCursor(Qt.PointingHandCursor)
        self.head.setStyleSheet(
            f"QPushButton {{ text-align:left; border:0; background:transparent;"
            f" color:{theme.ink}; font-size:{theme.t_section}px; font-weight:600;"
            f" padding:2px 0; }}")
        self.head.clicked.connect(lambda: self.set_open(not self.is_open))
        col.addWidget(self.head)
        self.body = QWidget()
        self.inner = QVBoxLayout(self.body)
        self.inner.setContentsMargins(0, 0, 0, 0)
        self.inner.setSpacing(S1)
        col.addWidget(self.body)
        self.count = 0
        self.set_open(open_)

    def set_open(self, on: bool):
        self.is_open = on
        self.body.setVisible(on)
        n = f" · {self.count}" if self.count else ""
        self.head.setText(("▾  " if on else "▸  ") + self.title + n)

    def set_count(self, n: int):
        self.count = n
        self.set_open(self.is_open)


class MedsScreen(QWidget):
    changed = Signal()

    def __init__(self, theme: Theme, con, day: str, tz_name="America/Chicago",
                 on_select=None, on_edit=None):
        super().__init__()
        self.theme = theme
        self.con = con
        self.day = day
        self.tz = tz_name
        self.on_select = on_select
        self.on_edit = on_edit
        self.rows: list[DoseRow] = []
        self.check_rows: list[CheckRow] = []
        self.med_rows: list[MedRow] = []
        self.dialog: MedDialog | None = None
        self.form: MedForm | None = None
        self.list_open = None            # None: decide from how many there are
        self.history_open = False

        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S4, S5, S4)
        col.setSpacing(S2)

        top = QHBoxLayout()
        self.count_label = label("", theme, "numeral")
        top.addWidget(self.count_label)
        top.addStretch(1)
        self.add_btn = QPushButton("+ Add a medication")
        self.add_btn.setObjectName("ghost")
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.clicked.connect(lambda: self.open_form())
        top.addWidget(self.add_btn, 0, Qt.AlignBottom)
        col.addLayout(top)
        self.lede = label("", theme, "tiny", wrap=True)
        col.addWidget(self.lede)

        # the checklist's controls stay put above the scrolling list
        self.bar = QFrame()
        bar = QHBoxLayout(self.bar)
        bar.setContentsMargins(0, S1, 0, S1)
        bar.setSpacing(S2)
        self.all_btn = QPushButton("Select all")
        self.all_btn.setObjectName("ghost")
        self.all_btn.setCursor(Qt.PointingHandCursor)
        self.all_btn.setToolTip("Tick every medication taken daily (not the as-needed ones)")
        self.all_btn.clicked.connect(self.select_all)
        bar.addWidget(self.all_btn)
        bar.addStretch(1)
        bar.addWidget(label("taken at", theme, "meta"))
        self.when = QTimeEdit()
        self.when.setDisplayFormat("h:mm AP")
        self.when.setFixedWidth(104)
        self.when.setToolTip("When the ticked ones were taken")
        bar.addWidget(self.when)
        self.skip_btn = QPushButton("Skipped")
        self.skip_btn.setObjectName("ghost")
        self.skip_btn.setCursor(Qt.PointingHandCursor)
        self.skip_btn.setToolTip("Record that the ticked doses were not taken")
        self.skip_btn.clicked.connect(lambda: self.record_ticked("skipped"))
        bar.addWidget(self.skip_btn)
        self.take_btn = QPushButton("Taken")
        self.take_btn.setObjectName("primary")
        self.take_btn.setCursor(Qt.PointingHandCursor)
        self.take_btn.clicked.connect(lambda: self.record_ticked("taken"))
        bar.addWidget(self.take_btn)
        col.addWidget(self.bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background:transparent; }")
        self.body = QWidget()
        self.body_col = QVBoxLayout(self.body)
        self.body_col.setContentsMargins(0, S1, 0, 0)
        self.body_col.setSpacing(S1)
        self.scroll.setWidget(self.body)
        col.addWidget(self.scroll, 1)

        self.history_fold = Fold(theme, "Changes over time", open_=False)
        self.history = self._history_view()
        self.history_fold.inner.addWidget(self.history)
        self.history_fold.head.clicked.connect(
            lambda: setattr(self, "history_open", self.history_fold.is_open))
        col.addWidget(self.history_fold, 0)
        self.history_head = self.history_fold.head
        self.reload()

    def _history_view(self):
        t = self.theme
        v = QTableView()
        v.setShowGrid(False)
        v.setSelectionBehavior(QAbstractItemView.SelectRows)
        v.setEditTriggers(QAbstractItemView.NoEditTriggers)
        v.verticalHeader().setVisible(False)
        v.verticalHeader().setDefaultSectionSize(28)
        v.setFixedHeight(28 * 4 + 26)
        v.horizontalHeader().setHighlightSections(False)
        v.setStyleSheet(
            f"QTableView {{ background:{t.panel}; color:{t.ink};"
            f" font-size:{t.t_meta}px; selection-background-color:{t.accent_soft}; }}"
            f"QTableView::item {{ padding:4px 8px; border-bottom:1px solid {t.rule2}; }}"
            f"QTableView::item:selected {{ background:{t.accent_soft};"
            f" color:{t.ink}; }}"
            f"QHeaderView::section {{ background:{t.panel}; color:{t.ink3};"
            f" border:none; border-bottom:1px solid {t.rule}; padding:4px 8px;"
            f" font-size:{t.t_chip}px; letter-spacing:0.06em; }}")
        return v

    def _clear(self):
        while self.body_col.count():
            item = self.body_col.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.rows = []
        self.check_rows = []
        self.med_rows = []

    def _section(self, text: str):
        head = label(text, self.theme, "section")
        head.setContentsMargins(0, S3, 0, 0)
        self.body_col.addWidget(head)

    # -- add / change in a window -------------------------------------------
    def open_form(self, reg=None) -> MedDialog:
        """Opens without blocking; Save closes it, Cancel or Esc dismisses it."""
        if self.dialog is not None:
            self.dialog.close()
        dlg = MedDialog(self.theme, self)
        if reg is not None:
            dlg.form.edit(reg)
        dlg.form.cancel_btn.show()
        dlg.form.submitted.connect(self.save_medication)
        self.dialog, self.form = dlg, dlg.form
        dlg.finished.connect(lambda _r, d=dlg: self._dialog_closed(d))
        dlg.open()
        (dlg.form.amount if reg is not None else dlg.form.name).setFocus()
        return dlg

    def _dialog_closed(self, dlg):
        if self.dialog is dlg:
            self.dialog = None

    # -- the medication list ------------------------------------------------
    def _add_med_list(self) -> None:
        regs = M.current_regimens(self.con)
        open_ = self.list_open if self.list_open is not None else len(regs) <= 4
        fold = Fold(self.theme, "Your medications", open_=open_)
        fold.set_count(len(regs))
        fold.head.clicked.connect(lambda: setattr(self, "list_open", fold.is_open))
        self.body_col.addWidget(fold)
        self.list_fold = fold
        if not regs:
            fold.inner.addWidget(label(
                "None yet. Click “+ Add a medication” above and its doses will appear "
                "here and on My day.", self.theme, "tiny", wrap=True))
            fold.set_open(True)
        for reg in regs:
            row = MedRow(self.theme, reg, self.take_now, self.open_form,
                         self.stop_medication,
                         on_delete=(None if self.on_edit is None else
                                    lambda r: self.on_edit(("medication",
                                                            r["substance_id"]))))
            fold.inner.addWidget(row)
            self.med_rows.append(row)

    def save_medication(self, data: dict) -> None:
        today = date.today().isoformat()
        editing = data["editing"]
        try:
            if editing is not None:
                sid = editing["substance_id"]
                reason = "dose or times changed"
            else:
                existing = self.con.execute(
                    "select substance_id from substance where lower(name)=lower(?) "
                    "and status='active' and deleted_at_utc is null",
                    (data["name"],)).fetchone()
                sid = int(existing[0]) if existing else M.add_substance(
                    self.con, data["name"])
                reason = "dose or times changed" if existing else None
            if data["times"]:
                M.start_regimen(self.con, sid, dose_amount=data["amount"],
                                dose_unit=data["unit"], times=data["times"],
                                tz_name=self.tz, starts_on=today,
                                change_reason=reason)
            else:
                M.start_regimen(self.con, sid, dose_amount=data["amount"],
                                dose_unit=data["unit"], schedule_kind="prn",
                                prn_instructions="when needed", tz_name=self.tz,
                                starts_on=today, change_reason=reason)
        except Exception as exc:        # shown on the form, never swallowed
            if self.form is not None:
                self.form.say(f"Not saved: {exc}", error=True)
            return
        if self.dialog is not None:
            self.dialog.accept()
        self.reload()
        self.changed.emit()

    def stop_medication(self, reg) -> None:
        M.stop_regimen(self.con, reg["regimen_id"], date.today().isoformat(),
                       "stopped by you")
        self.reload()
        self.changed.emit()

    def take_now(self, reg) -> None:
        zone = reg["tz_name"] or self.tz
        M.log_dose(self.con, reg["regimen_id"],
                   stamp_at(datetime.now(timezone.utc), zone), zone, status="taken",
                   amount_taken=reg["dose_amount"], unit_taken=reg["dose_unit"])
        self.last_taken = reg["substance_name"]
        self.reload()
        self.changed.emit()

    # -- the checklist ------------------------------------------------------
    def _unscheduled_today(self):
        """Medications with no set times, and when each was last taken this day."""
        taken = {}
        for r in self.con.execute(
                """select d.regimen_id, max(e.local_time) as t
                   from dose_event d join health_event e on e.event_id = d.event_id
                   where d.is_prn = 1 and e.local_date = ? and e.deleted_at_utc is null
                     and d.status in ('taken', 'taken_late')
                   group by d.regimen_id""", (self.day,)):
            taken[r["regimen_id"]] = r["t"]
        regs = [r for r in M.regimen_on(self.con, self.day)
                if r["schedule_kind"] == "prn"] \
            if self.day < date.today().isoformat() else \
            [r for r in M.current_regimens(self.con) if r["schedule_kind"] == "prn"]
        return regs, taken

    def _prn_answered(self):
        return [dict(r) for r in self.con.execute(
            """select d.dose_event_id, d.event_id, d.status, d.skip_reason,
                      null as scheduled_local_time, e.local_time, d.is_prn,
                      s.name as substance_name, s.strength, r.dose_amount, r.dose_unit,
                      r.route
               from dose_event d join regimen r on r.regimen_id = d.regimen_id
               join substance s on s.substance_id = r.substance_id
               join health_event e on e.event_id = d.event_id
               where d.is_prn = 1 and e.local_date = ? and e.deleted_at_utc is null
               order by e.local_time""", (self.day,))]

    def _add_checklist(self, doses, now) -> int:
        due = [d for d in doses if d["status"] == "scheduled"]
        regs, taken = self._unscheduled_today()
        daily = [r for r in regs if _regular(r) and r["regimen_id"] not in taken]
        needed = [r for r in regs if not _regular(r)]
        n = len(due) + len(daily)
        if due or daily:
            self._section(f"To take · {n}")
        for d in due:
            overdue = False
            if d["scheduled_at_utc"]:
                try:
                    overdue = parse_utc(d["scheduled_at_utc"]) < now
                except Exception:
                    overdue = False
            self._check_row(CheckRow(self.theme, slot=d, overdue=overdue))
        for r in daily:
            self._check_row(CheckRow(self.theme, reg=r))
        if needed:
            self._section("Only when needed")
            for r in needed:
                note = f"last taken {taken[r['regimen_id']][:5]}" \
                    if r["regimen_id"] in taken else ""
                self._check_row(CheckRow(self.theme, reg=r, note=note))
        return n

    def _check_row(self, row: CheckRow):
        row.toggled.connect(self._update_bar)
        self.body_col.addWidget(row)
        self.check_rows.append(row)

    def _update_bar(self):
        ticked = [r for r in self.check_rows if r.check.isChecked()]
        n = len(ticked)
        self.take_btn.setText(f"Taken ({n})" if n else "Taken")
        self.take_btn.setEnabled(n > 0)
        self.skip_btn.setEnabled(any(r.slot is not None for r in ticked))
        daily = [r for r in self.check_rows if r.slot is not None or _regular(r.reg)]
        all_on = bool(daily) and all(r.check.isChecked() for r in daily)
        self.all_btn.setText("Select none" if all_on else "Select all")
        self.all_btn.setEnabled(bool(daily))
        self.bar.setVisible(bool(self.check_rows))

    def select_all(self):
        daily = [r for r in self.check_rows if r.slot is not None or _regular(r.reg)]
        on = not (daily and all(r.check.isChecked() for r in daily))
        for r in daily:
            r.check.setChecked(on)
        self._update_bar()

    def _taken_at(self) -> datetime:
        q = self.when.time()
        return datetime.combine(date.fromisoformat(self.day), time(q.hour(), q.minute()))

    def record_ticked(self, status: str = "taken") -> int:
        """Record every ticked row at the 'taken at' time. Skipped applies to
        scheduled doses only: a medication with no set times is just not
        recorded."""
        ticked = [r for r in self.check_rows if r.check.isChecked()]
        when = self._taken_at()
        done = 0
        for r in ticked:
            if r.slot is not None:
                M.confirm_dose(self.con, r.slot["dose_event_id"], status=status,
                               when=when, tz_name=self.tz)
                done += 1
            elif status == "taken":
                zone = r.reg["tz_name"] or self.tz
                M.log_dose(self.con, r.reg["regimen_id"], resolve(when, zone), zone,
                           status="taken", amount_taken=r.reg["dose_amount"],
                           unit_taken=r.reg["dose_unit"])
                done += 1
        self.last_recorded = (status, done)
        if done:
            self.reload()
            self.changed.emit()
        return done

    def reload(self) -> None:
        scroll_at = self.scroll.verticalScrollBar().value()
        self._clear()
        if self.day <= date.today().isoformat():
            M.materialize_day(self.con, self.day)
        doses = M.board(self.con, self.day)
        now = datetime.now().astimezone()
        is_today = self.day == date.today().isoformat()
        self.when.setTime(QTime.currentTime() if is_today else QTime(8, 0))

        n = self._add_checklist(doses, now)
        self.count_label.setText(
            f"{n} to take" if n else
            ("All done for this day" if doses or self.check_rows or self._prn_answered()
             else "No medications yet"))
        self.lede.setText(
            "Tick each one you took, or Select all, then press Taken. Nothing is "
            "counted as taken until you say so." if n else
            ("Everything due on this day has an answer." if doses else
             "Click “+ Add a medication” to get a daily checklist."))

        answered = [d for d in doses if d["status"] != "scheduled"] + self._prn_answered()
        order = [(("taken", "taken_late"), "Taken"), (("skipped",), "Skipped"),
                 (("unknown",), "Not sure")]
        for statuses, title in order:
            group = [d for d in answered if d["status"] in statuses]
            if not group:
                continue
            self._section(f"{title} · {len(group)}")
            for d in sorted(group, key=lambda d: d["scheduled_local_time"] or
                            (d["local_time"] if "local_time" in d.keys() else "") or ""):
                w = DoseRow(self.theme, d, False)
                w.answered.connect(self.answer)
                if self.on_edit is not None:
                    w.edit_requested.connect(
                        lambda eid: self.on_edit(("event", eid)))
                self.body_col.addWidget(w)
                self.rows.append(w)

        self._add_med_list()
        self.body_col.addStretch(1)
        self._update_bar()
        self._reload_history()
        self.scroll.verticalScrollBar().setValue(scroll_at)

    def _reload_history(self) -> None:
        regs = M.regimen_history(self.con)
        rows = []
        for r in regs:
            rows.append((r["substance_name"],
                         _dose_text(r["dose_amount"], r["dose_unit"]),
                         _schedule_text(r),
                         r["starts_on"],
                         r["ends_on"] or ("present" if r["status"] == "active"
                                          else "no end date"),
                         r["change_reason"] or ""))
        model = _Table(HISTORY_HEADERS, rows, [r["regimen_id"] for r in regs])
        self.history.setModel(model)
        hdr = self.history.horizontalHeader()
        hdr.setStretchLastSection(True)
        for c in range(model.columnCount()):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.history_fold.set_count(len(regs))

    def answer(self, dose_event_id: int, status: str) -> None:
        M.confirm_dose(self.con, dose_event_id, status=status,
                       when=datetime.now().astimezone(), tz_name=self.tz)
        self.reload()
        self.changed.emit()

    def due_count(self) -> int:
        return M.due_counts(self.con, self.day)["due"]

    def summary(self) -> str:
        c = M.due_counts(self.con, self.day)
        return (f"{c['due']} due · {c['taken']} taken · {c['skipped']} skipped"
                f" · {len(M.regimen_history(self.con))} regimen version(s) on file")


def meds_inspector(theme: Theme, con, day: str) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme

    def head(text):
        lb = label(text.upper(), theme, "section")
        lb.setContentsMargins(0, S3, 0, S2)
        insp.col.addWidget(lb)

    counts = M.due_counts(con, day)
    head("This date")
    insp.add_text(f"{counts['due']} due · {counts['taken']} taken · "
                  f"{counts['skipped']} skipped", "meta")

    head("What you take")
    active = M.active_on(con, day)
    if not active:
        insp.add_text("Nothing on this date.", "tiny")
    for r in active:
        dose = _dose_text(r["dose_amount"], r["dose_unit"])
        sched = "daily" if _regular(r) else _schedule_text(r)
        insp.add_text(" · ".join(x for x in (r["substance_name"], dose, sched)
                                 if x != "—"), "tiny", wrap=True)

    head("Good to know")
    insp.add_text("When a dose changes, the old one is kept, so you can always "
                  "see what you were taking on any past date.",
                  "tiny", wrap=True)
    insp.add_text("The app does not remind you to take doses and does not check "
                  "medicines against each other.", "tiny", wrap=True)
    insp.col.addStretch(1)
    return insp
