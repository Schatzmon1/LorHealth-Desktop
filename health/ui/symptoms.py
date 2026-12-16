"""Phase 3 · Symptoms — episodes with a place on the body and a shape in time.

The ribbon distinguishes "no entry" from "recorded as none": an empty day is
drawn as a dashed slot, never as severity zero. Rule R1 in a chart.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPushButton, QSpinBox, QTableView,
                               QVBoxLayout, QWidget)

from ..domain.timeutil import parse_local, resolve
from ..services import records as R
from .records import _Table
from .shell import Inspector, label
from .theme import S1, S2, S3, S4, S5, Theme

REGIONS = [("head", "Head"), ("neck", "Neck"), ("chest", "Chest"),
           ("abdomen", "Abdomen"), ("pelvis", "Pelvis"), ("back", "Back"),
           ("arm_l", "Left arm"), ("arm_r", "Right arm"),
           ("leg_l", "Left leg"), ("leg_r", "Right leg")]
REGION_LABEL = {k: v for k, v in REGIONS}
COURSES = ["improving", "worsening", "intermittent", "unchanged", "resolved"]
HEADERS = ["When", "Symptom", "Sev", "Where", "Course"]


def regions_of(row) -> list[str]:
    try:
        data = json.loads(row["body_regions_json"] or "[]")
    except Exception:
        return []
    out = []
    for item in data:
        out.append(item if isinstance(item, str) else str(item.get("region", "")))
    return out


def regions_text(keys) -> str:
    if not keys:
        return "not localised"
    return ", ".join(REGION_LABEL.get(k, k) for k in keys)


class SeverityRibbon(QWidget):
    """30 days of max severity. Absence of a record is drawn as absence."""

    def __init__(self, theme: Theme, days=30):
        super().__init__()
        self.theme = theme
        self.days = days
        self.series: dict[str, int] = {}
        self.setFixedHeight(64)
        self.setToolTip("Bar height is the worst severity recorded that day. "
                        "A dashed slot means nothing was recorded — not zero.")

    def set_window(self, end_date: date, rows) -> None:
        self.end_date = end_date
        self.series = {r["local_date"]: r["max_severity"] for r in rows
                       if r["max_severity"] is not None}
        self.days_present = {r["local_date"] for r in rows}
        self.update()

    def paintEvent(self, _event):
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w = self.width()
        n = self.days
        gap = 2
        bw = max(3.0, (w - gap * (n - 1)) / n)
        base = self.height() - 18
        top = 6
        span = base - top
        end = getattr(self, "end_date", date.today())
        for i in range(n):
            day = end - timedelta(days=n - 1 - i)
            key = day.isoformat()
            x = i * (bw + gap)
            if key in self.series:
                sev = int(self.series[key])
                h = max(3.0, span * (sev / 10.0))
                p.fillRect(QRectF(x, base - h, bw, h), QColor(t.accent))
            elif key in getattr(self, "days_present", set()):
                p.fillRect(QRectF(x, base - 3, bw, 3), QColor(t.accent))
            else:
                p.setPen(QPen(QColor(t.rule), 1, Qt.DashLine))
                p.drawLine(int(x), int(base - 1), int(x + bw), int(base - 1))
        p.setPen(QColor(t.ink3))
        f = p.font()
        f.setPixelSize(t.t_chip)
        p.setFont(f)
        p.drawText(0, self.height() - 4, "30 days ago")
        p.drawText(QRectF(w - 90, self.height() - 14, 90, 14),
                   int(Qt.AlignRight), "today")
        p.end()


class SymptomForm(QFrame):
    """Structured manual entry (§6.1 item 1) — the form, not a guess."""

    saved = Signal(dict)

    def __init__(self, theme: Theme, names=()):
        super().__init__()
        self.theme = theme
        self.setObjectName("card")
        self.setStyleSheet(
            f"QFrame#card {{ background:{theme.panel};"
            f" border:1px solid {theme.rule2}; border-radius:{theme.radius}px; }}"
            f" QLabel {{ background:transparent; }}")

        col = QVBoxLayout(self)
        col.setContentsMargins(S3, S3, S3, S3)
        col.setSpacing(S2)

        top = QHBoxLayout()
        top.setSpacing(S2)
        self.name = QLineEdit()
        self.name.setPlaceholderText("What did it feel like? e.g. bloating")
        self.name.setClearButtonEnabled(True)
        top.addWidget(self.name, 3)
        self.severity = QSpinBox()
        self.severity.setRange(0, 10)
        self.severity.setValue(4)
        self.severity.setToolTip("0 = recorded as none · 10 = worst imaginable")
        top.addWidget(label("sev", theme, "tiny"))
        top.addWidget(self.severity)
        self.course = QComboBox()
        self.course.addItem("course…")
        for c in COURSES:
            self.course.addItem(c)
        top.addWidget(self.course)
        col.addLayout(top)

        grid = QGridLayout()
        grid.setSpacing(S1)
        self.region_buttons: dict[str, QPushButton] = {}
        for i, (key, text) in enumerate(REGIONS):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background:transparent; color:{theme.ink2};"
                f" border:1px solid {theme.rule}; border-radius:12px;"
                f" padding:4px 10px; font-size:{theme.t_meta}px; }}"
                f"QPushButton:checked {{ background:{theme.accent_soft};"
                f" color:{theme.accent}; border:1px solid {theme.accent}; }}")
            grid.addWidget(b, i // 5, i % 5)
            self.region_buttons[key] = b
        col.addLayout(grid)

        bottom = QHBoxLayout()
        bottom.setSpacing(S2)
        self.intervention = QLineEdit()
        self.intervention.setPlaceholderText("What you did about it (optional)")
        bottom.addWidget(self.intervention, 3)
        self.names = list(names)
        self.save_btn = QPushButton("Log symptom")
        self.save_btn.setObjectName("primary")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self._save)
        bottom.addWidget(self.save_btn)
        col.addLayout(bottom)

        self.hint = label("", theme, "tiny", wrap=True)
        col.addWidget(self.hint)
        self.name.textChanged.connect(self._refresh_state)
        self._refresh_state()

    def selected_regions(self) -> list[str]:
        return [k for k, b in self.region_buttons.items() if b.isChecked()]

    def _refresh_state(self) -> None:
        ok = bool(self.name.text().strip())
        self.save_btn.setEnabled(ok)
        self.hint.setText("" if ok else
                          "A name is required — the app will not guess which "
                          "symptom you meant.")

    def _save(self):
        name = self.name.text().strip()
        if not name:
            return
        course = self.course.currentText() if self.course.currentIndex() > 0 else None
        self.saved.emit({"name": name, "severity": self.severity.value(),
                         "regions": self.selected_regions(), "course": course,
                         "intervention": self.intervention.text().strip() or None})

    def reset(self) -> None:
        self.name.clear()
        self.severity.setValue(4)
        self.course.setCurrentIndex(0)
        self.intervention.clear()
        for b in self.region_buttons.values():
            b.setChecked(False)


class SymptomsScreen(QWidget):
    changed = Signal()

    def __init__(self, theme: Theme, con, day: date, tz_name="America/Chicago"):
        super().__init__()
        self.theme = theme
        self.con = con
        self.day = day
        self.tz = tz_name

        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S4, S5, S4)
        col.setSpacing(S2)

        self.ribbon = SeverityRibbon(theme)
        col.addWidget(self.ribbon)

        self.form = SymptomForm(theme, names=R.symptom_names(con))
        self.form.saved.connect(self._save)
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
            # without this the platform paints selected rows white-on-pale:
            # the accent-soft fill is light, so the ink colour must be explicit
            f"QTableView::item:selected {{ background:{theme.accent_soft};"
            f" color:{theme.ink}; }}"
            f"QHeaderView::section {{ background:{theme.panel}; color:{theme.ink3};"
            f" border:none; border-bottom:1px solid {theme.rule}; padding:5px 8px;"
            f" font-size:{theme.t_chip}px; letter-spacing:0.06em; }}")
        col.addWidget(self.table, 1)

        self.reload()

    def reload(self) -> None:
        rows = R.symptom_list(self.con)
        series = R.symptom_series(self.con, 30, self.day.isoformat())
        self.ribbon.set_window(self.day, series)

        data = []
        for r in rows:
            when = f"{r['local_date']} {r['local_time'][:5] if r['local_time'] else ''}".strip()
            sev = "—" if r["severity"] is None else str(r["severity"])
            data.append((when, r["symptom_name"], sev, regions_text(regions_of(r)),
                         r["course"] or ""))
        self.model = _Table(HEADERS, data,
                            [r["symptom_event_id"] for r in rows],
                            right_cols=(2,))
        self.table.setModel(self.model)
        hdr = self.table.horizontalHeader()
        hdr.setStretchLastSection(True)
        for c in range(self.model.columnCount()):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.doubleClicked.connect(lambda idx: self._emit_select(idx))
        self.table.selectionModel().currentRowChanged.connect(
            lambda cur, _prev: self._emit_select(cur))

    def _emit_select(self, idx):
        if idx.isValid() and getattr(self, "on_select", None):
            rid = self.model.id_at(idx.row())
            if rid is not None:
                self.on_select(rid)

    def _save(self, payload: dict) -> None:
        when = datetime.combine(self.day, datetime.now().time())
        R.log_symptom(self.con, payload["name"], when, self.tz,
                      severity=payload["severity"], body_regions=payload["regions"],
                      course=payload["course"], intervention=payload["intervention"])
        self.form.reset()
        self.reload()
        self.changed.emit()

    def select_first(self) -> None:
        # select through the model *and* call the handler: a programmatic
        # selection is not guaranteed to emit currentRowChanged before the
        # widget is shown, and an empty inspector looks like a missing record
        if self.model.rowCount() and getattr(self, "on_select", None):
            self.table.setCurrentIndex(self.model.index(0, 0))
            self.on_select(self.model.id_at(0))

    def row_count(self) -> int:
        return self.model.rowCount()

    def summary(self) -> str:
        n = self.model.rowCount()
        days = len({r["local_date"] for r in R.symptom_series(self.con, 30,
                                                             self.day.isoformat())})
        return f"{n} episode(s) on file · {days} of 30 days have an entry"


def symptom_inspector(theme: Theme, con, symptom_event_id: int) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme
    s = R.symptom_detail(con, symptom_event_id)
    if s is None:
        insp.add_text("Episode not found.")
        return insp

    def head(text):
        lb = label(text.upper(), theme, "section")
        lb.setContentsMargins(0, S3, 0, S2)
        insp.col.addWidget(lb)

    insp.symptom_name = label(s["symptom_name"], theme, "section", wrap=True)
    insp.col.addWidget(insp.symptom_name)
    insp.add_text(f"{s['local_date']} {s['local_time'][:5] if s['local_time'] else ''}")

    head("Severity")
    sev = s["severity"]
    insp.add_text("not rated" if sev is None else f"{sev} / 10")

    head("Where")
    insp.add_text(regions_text(regions_of(s)), "tiny", wrap=True)

    if s["quality"] or s["course"]:
        head("Character")
        insp.add_text(" · ".join(x for x in (s["quality"], s["course"]) if x),
                      "tiny", wrap=True)
    if s["intervention_text"] or s["response_text"]:
        head("What was done")
        insp.add_text(s["intervention_text"] or "—", "tiny", wrap=True)
        if s["response_text"]:
            insp.add_text(f"Response: {s['response_text']}", "tiny", wrap=True)

    head("Provenance")
    insp.add_text("Recorded by you. An episode is not a diagnosis, and this "
                  "app does not infer one.", "tiny", wrap=True)
    insp.col.addStretch(1)
    return insp
