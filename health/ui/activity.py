"""Activity — sessions where a missing duration stays missing."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from PySide6.QtCore import QTime, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout,
                               QHeaderView, QLineEdit, QPushButton, QSpinBox,
                               QTableView, QTimeEdit, QVBoxLayout, QWidget)

from ..services import clinical as CL
from .records import _Table
from .ribbon import DayBars
from .shell import Inspector, label
from .theme import S1, S2, S3, S4, S5, Theme

TYPES = ["Walking", "Cycling", "Running", "Swimming", "Strength", "Yoga",
         "Housework", "Physical therapy", "Other"]
#: index 0 is a placeholder, not a value: an empty combo reads as a
#: broken field, and "unspecified" must not masquerade as "light"
INTENSITIES = ["intensity…", "light", "moderate", "vigorous"]
HEADERS = ["Date", "Activity", "Minutes", "Intensity", "Distance", "Steps", "Energy"]
SOURCES = {"reported": "as you reported it", "device": "from a device",
           "calculated": "calculated by this app", "unknown": "source unknown"}


def _minutes(v) -> str:
    return "—" if v is None else f"{int(v)} min"


def _energy(row) -> str:
    if row["energy_kcal"] is None:
        return "—"
    return f"{row['energy_kcal']:g} kcal"


class ActivityScreen(QWidget):
    changed = Signal()

    def __init__(self, theme: Theme, con, day: date, tz_name="America/Chicago"):
        super().__init__()
        self.theme = theme
        self.con = con
        self.day = day
        self.tz = tz_name
        self.on_select = None

        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S4, S5, S4)
        col.setSpacing(S2)

        col.addWidget(label("MINUTES RECORDED · LAST 21 DAYS", theme, "section"))
        self.ribbon = DayBars(theme, days=21)
        col.addWidget(self.ribbon)

        self.form = self._form()
        col.addWidget(self.form)

        self.table = QTableView()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.setStyleSheet(
            f"QTableView {{ background:{theme.panel}; color:{theme.ink};"
            f" font-size:{theme.t_base}px; selection-background-color:{theme.accent_soft}; }}"
            f"QTableView::item {{ padding:5px 8px; border-bottom:1px solid {theme.rule2}; }}"
            f"QTableView::item:selected {{ background:{theme.accent_soft}; color:{theme.ink}; }}"
            f"QHeaderView::section {{ background:{theme.panel}; color:{theme.ink3};"
            f" border:none; border-bottom:1px solid {theme.rule}; padding:5px 8px;"
            f" font-size:{theme.t_chip}px; letter-spacing:0.06em; }}")
        col.addWidget(self.table, 1)
        self.reload()

    def _form(self) -> QFrame:
        t = self.theme
        box = QFrame()
        box.setObjectName("card")
        box.setStyleSheet(
            f"QFrame#card {{ background:{t.panel}; border:1px solid {t.rule2};"
            f" border-radius:{t.radius}px; }} QLabel {{ background:transparent; }}")
        row = QHBoxLayout(box)
        row.setContentsMargins(S3, S2, S3, S2)
        row.setSpacing(S2)

        self.type_box = QComboBox()
        self.type_box.addItems(TYPES)
        self.type_box.setEditable(True)
        row.addWidget(self.type_box, 2)

        row.addWidget(label("min", t, "tiny"))
        self.minutes = QSpinBox()
        self.minutes.setRange(0, 1440)
        self.minutes.setValue(30)
        self.minutes.setSpecialValueText("not recorded")
        self.minutes.setToolTip("0 means you are not recording a duration")
        row.addWidget(self.minutes)

        self.intensity = QComboBox()
        self.intensity.addItems(INTENSITIES)
        row.addWidget(self.intensity)

        self.energy = QSpinBox()
        self.energy.setRange(0, 5000)
        self.energy.setValue(0)
        self.energy.setSpecialValueText("kcal —")
        self.energy.setToolTip("Leave at 0 if you do not have an energy figure")
        row.addWidget(self.energy)

        self.save_btn = QPushButton("Log activity")
        self.save_btn.setObjectName("primary")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self._save)
        row.addWidget(self.save_btn)
        return box

    def reload(self) -> None:
        days = CL.activity_days(self.con)
        self.ribbon.set_window(self.day, days, "minutes_recorded")
        rows = CL.recent_activity(self.con)
        data = []
        for r in rows:
            dist = "—" if r["distance_m"] is None else f"{r['distance_m'] / 1000:.2f} km"
            steps = "—" if r["steps"] is None else f"{int(r['steps']):,}"
            data.append((r["local_date"], r["activity_type"],
                         _minutes(r["duration_minutes"]),
                         r["intensity"] or "—", dist, steps, _energy(r)))
        self.model = _Table(HEADERS, data, [r["activity_id"] for r in rows],
                            right_cols=(2, 4, 5, 6))
        self.table.setModel(self.model)
        hdr = self.table.horizontalHeader()
        hdr.setStretchLastSection(True)
        for c in range(self.model.columnCount()):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.selectionModel().currentRowChanged.connect(
            lambda cur, _prev: self._emit(cur))

    def _emit(self, idx):
        if idx.isValid() and getattr(self, "on_select", None):
            rid = self.model.id_at(idx.row())
            if rid is not None:
                self.on_select(rid)

    def select_first(self) -> None:
        if self.model.rowCount() and getattr(self, "on_select", None):
            self.table.setCurrentIndex(self.model.index(0, 0))
            self.on_select(self.model.id_at(0))

    def _save(self):
        minutes = self.minutes.value() or None
        kcal = self.energy.value() or None
        start = datetime.combine(self.day, time(7, 0))
        CL.log_activity(self.con, self.type_box.currentText().strip() or "Activity",
                        start, self.tz, minutes=minutes,
                        intensity=(None if self.intensity.currentIndex() == 0
                                   else self.intensity.currentText()),
                        energy_kcal=kcal,
                        energy_source="reported" if kcal else None)
        self.reload()
        self.changed.emit()

    def summary(self) -> str:
        days = CL.activity_days(self.con)
        recorded = [d for d in days if d["minutes_recorded"] is not None]
        total = sum(d["minutes_recorded"] or 0 for d in recorded)
        return (f"{self.model.rowCount()} session(s) on file · "
                f"{len(recorded)} day(s) with a duration · {total:,} min recorded")


def activity_inspector(theme: Theme, con, activity_id: int) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme
    r = CL.activity_detail(con, activity_id)
    if r is None:
        insp.add_text("Activity not found.")
        return insp

    def head(text):
        lb = label(text.upper(), theme, "section")
        lb.setContentsMargins(0, S3, 0, S2)
        insp.col.addWidget(lb)

    insp.activity_name = label(r["activity_type"], theme, "section", wrap=True)
    insp.col.addWidget(insp.activity_name)
    insp.add_text(r["local_date"])

    head("Recorded")
    insp.add_text(_minutes(r["duration_minutes"]))
    if r["intensity"]:
        insp.add_text(f"{r['intensity']} intensity")
    if r["avg_heart_rate"]:
        insp.add_text(f"average {r['avg_heart_rate']} bpm")
    if r["duration_minutes"] is None:
        insp.add_text("No duration was recorded. This session contributes "
                      "nothing to the daily minutes total — it is not a zero, "
                      "it is an absence.", "tiny", wrap=True)

    head("Energy")
    if r["energy_kcal"] is None:
        insp.add_text("Not recorded.", "tiny")
    else:
        insp.add_text(f"{r['energy_kcal']:g} kcal · "
                      f"{SOURCES.get(r['energy_source'], r['energy_source'])}",
                      "tiny", wrap=True)
    insp.col.addStretch(1)
    return insp


class SleepScreen(QWidget):
    changed = Signal()

    def __init__(self, theme: Theme, con, day: date, tz_name="America/Chicago"):
        super().__init__()
        self.theme = theme
        self.con = con
        self.day = day
        self.tz = tz_name
        self.on_select = None

        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S4, S5, S4)
        col.setSpacing(S2)

        col.addWidget(label("TIME ASLEEP · LAST 21 NIGHTS", theme, "section"))
        self.ribbon = DayBars(theme, days=21)
        col.addWidget(self.ribbon)

        self.form = self._form()
        col.addWidget(self.form)

        self.table = QTableView()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.setStyleSheet(
            f"QTableView {{ background:{theme.panel}; color:{theme.ink};"
            f" font-size:{theme.t_base}px; selection-background-color:{theme.accent_soft}; }}"
            f"QTableView::item {{ padding:5px 8px; border-bottom:1px solid {theme.rule2}; }}"
            f"QTableView::item:selected {{ background:{theme.accent_soft}; color:{theme.ink}; }}"
            f"QHeaderView::section {{ background:{theme.panel}; color:{theme.ink3};"
            f" border:none; border-bottom:1px solid {theme.rule}; padding:5px 8px;"
            f" font-size:{theme.t_chip}px; letter-spacing:0.06em; }}")
        col.addWidget(self.table, 1)
        self.reload()

    def _form(self) -> QFrame:
        t = self.theme
        box = QFrame()
        box.setObjectName("card")
        box.setStyleSheet(
            f"QFrame#card {{ background:{t.panel}; border:1px solid {t.rule2};"
            f" border-radius:{t.radius}px; }} QLabel {{ background:transparent; }}")
        row = QHBoxLayout()          # parentless: box gets its own column below
        row.setContentsMargins(S3, S2, S3, S2)
        row.setSpacing(S2)

        row.addWidget(label("bed", t, "tiny"))
        self.bed = QTimeEdit()
        self.bed.setDisplayFormat("HH:mm")
        self.bed.setTime(QTime(23, 0))
        row.addWidget(self.bed)

        row.addWidget(label("wake", t, "tiny"))
        self.wake = QTimeEdit()
        self.wake.setDisplayFormat("HH:mm")
        self.wake.setTime(QTime(6, 30))
        row.addWidget(self.wake)

        row.addWidget(label("asleep", t, "tiny"))
        self.asleep = QSpinBox()
        self.asleep.setRange(0, 1440)
        self.asleep.setValue(420)
        self.asleep.setSuffix(" min")
        row.addWidget(self.asleep)

        row.addWidget(label("in bed", t, "tiny"))
        self.in_bed = QSpinBox()
        self.in_bed.setRange(0, 1440)
        self.in_bed.setValue(450)
        self.in_bed.setSuffix(" min")
        row.addWidget(self.in_bed)

        row.addWidget(label("quality", t, "tiny"))
        self.quality = QSpinBox()
        self.quality.setRange(0, 5)
        self.quality.setValue(3)
        self.quality.setSpecialValueText("—")
        row.addWidget(self.quality)
        row.addStretch(1)

        self.save_btn = QPushButton("Log night")
        self.save_btn.setObjectName("primary")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self._save)
        row.addWidget(self.save_btn)

        self.hint = label("", t, "tiny", wrap=True)
        self.hint.setContentsMargins(S3, 0, S3, S2)
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        inner = QWidget()
        inner.setLayout(row)
        col.addWidget(inner)
        col.addWidget(self.hint)
        return box

    def reload(self) -> None:
        daily = CL.sleep_days(self.con)
        self.ribbon.set_window(self.day, daily, "minutes_asleep_recorded")
        rows = CL.sleep_nights(self.con)
        data = []
        for r in rows:
            asleep = "—" if r["minutes_asleep"] is None else f"{r['minutes_asleep'] / 60:.1f} h"
            inbed = "—" if r["minutes_in_bed"] is None else f"{r['minutes_in_bed'] / 60:.1f} h"
            eff = ""
            if r["minutes_asleep"] and r["minutes_in_bed"]:
                eff = f"{100 * r['minutes_asleep'] / r['minutes_in_bed']:.0f}%"
            data.append((r["wake_date"], asleep, inbed, eff,
                         "—" if r["quality"] is None else f"{r['quality']}/5"))
        self.model = _Table(["Wake date", "Asleep", "In bed", "Efficiency", "Quality"],
                            data, [r["sleep_id"] for r in rows],
                            right_cols=(1, 2, 3, 4))
        self.table.setModel(self.model)
        hdr = self.table.horizontalHeader()
        hdr.setStretchLastSection(True)
        for c in range(self.model.columnCount()):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.selectionModel().currentRowChanged.connect(
            lambda cur, _prev: self._emit(cur))

    def _emit(self, idx):
        if idx.isValid() and getattr(self, "on_select", None):
            rid = self.model.id_at(idx.row())
            if rid is not None:
                self.on_select(rid)

    def select_first(self) -> None:
        if self.model.rowCount() and getattr(self, "on_select", None):
            self.table.setCurrentIndex(self.model.index(0, 0))
            self.on_select(self.model.id_at(0))

    def _save(self):
        bed_t = self.bed.time().toPython()
        wake_t = self.wake.time().toPython()
        bed = datetime.combine(self.day - timedelta(days=1), bed_t)
        wake = datetime.combine(self.day, wake_t)
        if wake <= bed:
            wake = datetime.combine(self.day + timedelta(days=1), wake_t)
        CL.log_sleep(self.con, bed, wake, self.tz,
                     minutes_asleep=self.asleep.value() or None,
                     minutes_in_bed=self.in_bed.value() or None,
                     quality=self.quality.value() or None)
        self.reload()
        self.changed.emit()

    def summary(self) -> str:
        rows = CL.sleep_nights(self.con)
        with_dur = [r for r in rows if r["minutes_asleep"]]
        avg = sum(r["minutes_asleep"] for r in with_dur) / len(with_dur) if with_dur else None
        head = f"{len(rows)} night(s) on file"
        if avg:
            head += f" · {avg / 60:.1f} h average across {len(with_dur)} with a duration"
        return head


def sleep_inspector(theme: Theme, con, sleep_id: int) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme
    r = CL.sleep_detail(con, sleep_id)
    if r is None:
        insp.add_text("Night not found.")
        return insp

    def head(text):
        lb = label(text.upper(), theme, "section")
        lb.setContentsMargins(0, S3, 0, S2)
        insp.col.addWidget(lb)

    insp.night_title = label(f"Night ending {r['wake_date'] or '—'}", theme,
                             "section", wrap=True)
    insp.col.addWidget(insp.night_title)

    head("Time")
    insp.add_text(f"{r['minutes_asleep'] or 0} min asleep"
                  if r["minutes_asleep"] else "Asleep time not recorded")
    insp.add_text(f"{r['minutes_in_bed']} min in bed" if r["minutes_in_bed"]
                  else "Time in bed not recorded")
    if r["minutes_asleep"] and r["minutes_in_bed"]:
        gap = r["minutes_in_bed"] - r["minutes_asleep"]
        insp.add_text(f"{gap} min awake in bed", "tiny")

    head("Quality")
    insp.add_text("not rated" if r["quality"] is None else f"{r['quality']} / 5")

    head("Attribution")
    insp.add_text("A night is filed under the morning it ended — that is how a "
                  "night is discussed. The bedtime instant is kept too, so the "
                  "other reading stays possible.", "tiny", wrap=True)
    insp.col.addStretch(1)
    return insp
