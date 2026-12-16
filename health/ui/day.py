"""Screen 2 — Day. Accountability surface with explicit third states."""
from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from .chips import Chip
from .shell import pill, Inspector, card, label, rule_line
from .theme import S1, S2, S3, S4, S5, Theme

PLANNED_MEALS = 4
PRIORITY = ["sodium_mg", "potassium_mg", "phosphorus_mg", "protein_g"]
UNITS = {"sodium_mg": "mg", "potassium_mg": "mg", "phosphorus_mg": "mg",
         "protein_g": "g"}
NAMES = {"sodium_mg": "Sodium", "potassium_mg": "Potassium",
         "phosphorus_mg": "Phosphorus", "protein_g": "Protein"}


def fmt_number(value: float | None) -> str:
    if value is None:
        return "—"
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    if abs(value) >= 10:
        return f"{value:.0f}"
    return f"{value:.1f}".rstrip("0").rstrip(".")


@dataclass
class DoseRowData:
    dose_event_id: int
    regimen_id: int
    time: str
    name: str
    dose: str
    status: str
    taken_at: str | None = None
    is_prn: bool = False
    prn_note: str = ""
    event_id: int | None = None


@dataclass
class MealRowData:
    time: str
    label: str
    summary: str
    kcal: float | None
    logged: bool = True
    event_id: int | None = None


@dataclass
class DayModel:
    day: str
    weekday: str
    meals_logged: int = 0
    planned_meals: int = PLANNED_MEALS
    nutrients: dict = field(default_factory=dict)
    mismatches: int = 0
    fluid_ml: float | None = None
    doses: list = field(default_factory=list)
    symptoms: list = field(default_factory=list)
    meals: list = field(default_factory=list)
    item_count: int = 0
    measurements: int = 0
    week_logged: int = 0
    unverified: int = 0

    def doses_taken(self) -> int:
        return sum(1 for d in self.doses
                   if not d.is_prn and d.status in ("taken", "taken_late"))

    def doses_scheduled(self) -> int:
        return sum(1 for d in self.doses if not d.is_prn)


# --------------------------------------------------------------------------
def _section_head(theme: Theme, title: str, right: QWidget | None = None,
                  note: str = "") -> QWidget:
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, S4, 0, S2)
    row.setSpacing(S2)
    row.addWidget(label(title.upper(), theme, "section"))
    if note:
        row.addWidget(label(note, theme, "tiny"))
    row.addStretch(1)
    if right is not None:
        row.addWidget(right)
    return box


def _ghost(theme: Theme, text: str, name="tiny", enabled=True,
           tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(name)
    b.setEnabled(enabled)
    b.setCursor(Qt.PointingHandCursor if enabled else Qt.ForbiddenCursor)
    if tip:
        b.setToolTip(tip)
    return b


class NutrientTile(QFrame):
    def __init__(self, theme: Theme, model: DayModel, code: str):
        amount = model.nutrients.get(code, {}).get("total_amount") \
            if code in model.nutrients else None
        missing = amount is None
        super().__init__()
        self.setObjectName("dashedCard" if missing else "card")
        self.setMinimumHeight(88)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        col = QVBoxLayout(self)
        col.setContentsMargins(S4, S3, S4, S3)
        col.setSpacing(2)
        self.setToolTip("Added up from the foods you logged that list this value.")
        col.addWidget(label(NAMES[code], theme, "meta"))

        row = QHBoxLayout()
        row.setSpacing(S1)
        row.addWidget(label("—" if missing else fmt_number(amount), theme,
                            "dashvalue" if missing else "value"))
        if not missing:
            u = label(UNITS[code], theme, "tiny")
            u.setContentsMargins(0, 7, 0, 0)
            row.addWidget(u, 0, Qt.AlignBottom)
        row.addStretch(1)
        col.addLayout(row)

        note = label(
            "nothing logged yet" if missing
            else f"from {model.meals_logged} meal{'s' if model.meals_logged != 1 else ''}",
            theme, "tiny", wrap=True)
        note.setContentsMargins(0, 2, 0, 0)
        col.addWidget(note)


class DoseSlot(QFrame):
    """A dose slot. Pending slots stay dashed until an outcome is recorded."""

    status_set = Signal(int, str)

    def __init__(self, theme: Theme, d: DoseRowData, on_edit=None):
        super().__init__()
        self.theme, self.data = theme, d
        self.on_edit = on_edit
        self.edit_btn = None
        self.setObjectName("dashedCard" if d.status == "scheduled" else "card")
        row = QHBoxLayout(self)
        row.setContentsMargins(S4, S2 + 2, S3, S2 + 2)
        row.setSpacing(S2)

        tm = label("As needed" if d.is_prn else d.time, theme, "meta")
        tm.setFixedWidth(76)
        row.addWidget(tm)

        name = label(d.name, theme, "base")
        nf = name.font()
        nf.setWeight(QFont.DemiBold)
        name.setFont(nf)
        row.addWidget(name)
        row.addWidget(label(d.dose, theme, "tiny"))
        row.addStretch(1)

        if d.status == "scheduled":
            for text, status, tip in (
                    ("Taken", "taken", "I took this dose"),
                    ("Late", "taken_late", "I took it, but well after the time"),
                    ("Skipped", "skipped", "I did not take this dose"),
                    ("Unknown", "unknown", "I can't remember")):
                b = _ghost(theme, text, name="primary" if status == "taken" else "tiny",
                           tip=tip)
                b.clicked.connect(
                    lambda _=False, s=status: self.status_set.emit(
                        self.data.dose_event_id, s))
                row.addWidget(b)
        else:
            self._status_widgets(row)

    def _status_widgets(self, row):
        t, d = self.theme, self.data
        if d.status in ("taken", "taken_late"):
            text = "Taken" if d.status == "taken" else "Taken late"
            if d.taken_at:
                text = f"{text} {d.taken_at}"
            row.addWidget(pill(text, t, "ok" if d.status == "taken" else "warn"))
        elif d.status == "skipped":
            row.addWidget(pill("Skipped", t, "danger"))
        elif d.status == "unknown":
            row.addWidget(pill("Not sure", t))
        if self.on_edit is not None and d.event_id is not None:
            self.edit_btn = _ghost(t, "Edit", tip="Correct this answer or the time taken")
            self.edit_btn.clicked.connect(lambda _=False: self.on_edit(d.event_id))
            row.addWidget(self.edit_btn)

    def mark(self, status: str, when: str = ""):
        self.data.status = status
        self.data.taken_at = when or None
        row = self.layout()
        while row.count() > 4:
            item = row.takeAt(4)
            if item.widget():
                item.widget().deleteLater()
        self._status_widgets(row)
        self.setObjectName("card")
        self.style().unpolish(self)
        self.style().polish(self)


class DayView(QWidget):
    def __init__(self, theme: Theme, model: DayModel, on_dose=None, on_log=None,
                 actions: dict | None = None):
        super().__init__()
        self.theme, self.model = theme, model
        self.on_dose, self.on_log = on_dose, on_log
        #: optional callbacks: prev, today, next, fluid(ml), slot(name),
        #: record_dose, record_symptom, edit_meal(event_id), edit_entry(event_id). A control whose
        #: callback is missing is not drawn, so nothing on Day is a dead button.
        self.actions = actions or {}
        self.nav_buttons: dict[str, QPushButton] = {}
        self.fluid_buttons: dict[int, QPushButton] = {}
        self.slot_buttons: dict[str, QPushButton] = {}
        self.meal_buttons: dict[int, QPushButton] = {}
        self.symptom_buttons: dict[int, QPushButton] = {}
        self.slots: list[DoseSlot] = []

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        page = QWidget()
        scroll.setWidget(page)
        col = QVBoxLayout(page)
        col.setContentsMargins(S5, S2, S5, S5)
        col.setSpacing(S2)
        col.addWidget(self._date_row())
        col.addWidget(self._tiles())
        col.addWidget(self._fluid())
        col.addWidget(self._meals())
        col.addWidget(self._medications())
        col.addWidget(self._symptoms())
        col.addStretch(1)

    # -- header ---------------------------------------------------------
    def _date_row(self) -> QWidget:
        t, m = self.theme, self.model
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, S1)
        row.setSpacing(S2)
        for key, text, tip in (("prev", "‹", "Previous day"),
                               ("today", "Today", "Jump to today"),
                               ("next", "›", "Next day")):
            handler = self.actions.get(key)
            if handler is None:
                continue
            b = _ghost(t, text, tip=tip)
            b.clicked.connect(lambda _=False, h=handler: h())
            self.nav_buttons[key] = b
            row.addWidget(b)
        row.addStretch(1)
        note = "" if not m.meals_logged else "Totals count only what you logged"
        row.addWidget(label(note, t, "tiny"))
        return box

    # -- tiles ----------------------------------------------------------
    def _tiles(self) -> QWidget:
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(S3)
        for i, code in enumerate(PRIORITY):
            grid.addWidget(NutrientTile(self.theme, self.model, code), 0, i)
            grid.setColumnStretch(i, 1)
        w = QWidget()
        w.setLayout(grid)
        return w

    # -- fluid ----------------------------------------------------------
    def _fluid(self) -> QWidget:
        t, m = self.theme, self.model
        fr = card(t)
        row = QHBoxLayout(fr)
        row.setContentsMargins(S4, S2, S3, S2)
        row.setSpacing(S2)
        row.addWidget(label("Water", t, "meta"))
        if m.fluid_ml is None:
            row.addWidget(label("none logged yet", t, "tiny"))
        else:
            amount = label(f"{fmt_number(m.fluid_ml)} mL", t, "base")
            af = amount.font()
            af.setWeight(QFont.DemiBold)
            amount.setFont(af)
            row.addWidget(amount)
        row.addStretch(1)
        fluid = self.actions.get("fluid")
        if fluid is not None:
            for ml in (250, 500):
                b = _ghost(t, f"+{ml} mL", tip=f"Log {ml} mL of water now")
                b.clicked.connect(lambda _=False, n=ml: fluid(n))
                self.fluid_buttons[ml] = b
                row.addWidget(b)
        fr.setMinimumHeight(48)
        return fr

    # -- meals ----------------------------------------------------------
    def _meals(self) -> QWidget:
        t, m = self.theme, self.model
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(S1)
        log_btn = _ghost(t, "+ Log a meal", enabled=self.on_log is not None)
        if self.on_log is not None:
            log_btn.clicked.connect(self.on_log)
        col.addWidget(_section_head(t, "Meals", log_btn,
                                    note=f"{m.meals_logged} of {m.planned_meals}"))
        meals = m.meals if any(x.logged for x in m.meals) else [
            MealRowData(time="", label=s.title(), summary="", kcal=None, logged=False)
            for s in ("breakfast", "lunch", "dinner", "snack")]
        for meal in meals:
            fr = card(t, dashed=not meal.logged)
            row = QHBoxLayout(fr)
            row.setContentsMargins(S4, S2 + 2, S3, S2 + 2)
            row.setSpacing(S2)
            tm = label(meal.time or "", t, "meta")
            tm.setFixedWidth(76)
            row.addWidget(tm)
            name = label(meal.label, t, "base")
            nf = name.font()
            nf.setWeight(QFont.DemiBold)
            name.setFont(nf)
            row.addWidget(name)
            if meal.logged:
                row.addWidget(label(meal.summary, t, "meta"))
                row.addStretch(1)
                if meal.kcal is not None:
                    kc = label(f"{fmt_number(meal.kcal)} kcal", t, "meta")
                    kc.setToolTip("Worked out from the foods in this meal")
                    row.addWidget(kc)
                edit = self.actions.get("edit_meal")
                if edit is not None and meal.event_id is not None:
                    b = _ghost(t, "Edit", tip="Change or delete this meal")
                    b.clicked.connect(lambda _=False, e=meal.event_id: edit(e))
                    self.meal_buttons[meal.event_id] = b
                    row.addWidget(b)
            else:
                name.setStyleSheet(f"color:{t.ink3};")
                row.addWidget(label("not logged yet", t, "tiny"))
                row.addStretch(1)
                slot = self.actions.get("slot")
                if slot is not None:
                    b = _ghost(t, "Log", tip=f"Log {meal.label.lower()}")
                    b.clicked.connect(
                        lambda _=False, n=meal.label.lower(): slot(n))
                    self.slot_buttons[meal.label.lower()] = b
                    row.addWidget(b)
            col.addWidget(fr)
        return box

    # -- medications ----------------------------------------------------
    def _medications(self) -> QWidget:
        t, m = self.theme, self.model
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(S1)
        col.addWidget(_section_head(
            t, "Medications", self._action_button("record_dose", "+ Record dose",
                                                  "Open Medications"),
            note=(f"{m.doses_taken()} of {m.doses_scheduled()} taken"
                  if m.doses_scheduled() else "")))
        if not m.doses:
            fr = card(t, dashed=True)
            row = QHBoxLayout(fr)
            row.setContentsMargins(S2, S2, S2, S2)
            row.addWidget(label("No medications are scheduled for this day. "
                                "Add yours under Medications.", t, "tiny"))
            col.addWidget(fr)
            return box
        for d in m.doses:
            slot = DoseSlot(t, d, on_edit=self.actions.get("edit_entry"))
            slot.status_set.connect(self._dose_clicked)
            self.slots.append(slot)
            col.addWidget(slot)
        return box

    def _action_button(self, key: str, text: str, tip: str = ""):
        handler = self.actions.get(key)
        if handler is None:
            return None
        b = _ghost(self.theme, text, tip=tip)
        b.clicked.connect(lambda _=False: handler())
        self.nav_buttons[key] = b
        return b

    def _dose_clicked(self, dose_event_id: int, status: str):
        if self.on_dose:
            self.on_dose(dose_event_id, status)

    def mark_dose(self, dose_event_id: int, status: str, when: str = ""):
        for slot in self.slots:
            if slot.data.dose_event_id == dose_event_id:
                slot.mark(status, when)

    # -- symptoms -------------------------------------------------------
    def _symptoms(self) -> QWidget:
        t, m = self.theme, self.model
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(S1)
        col.addWidget(_section_head(t, "Symptoms",
                                    self._action_button("record_symptom", "+ Record",
                                                        "Open Symptoms"),
                                    note=f"{len(m.symptoms)} recorded"))
        if not m.symptoms:
            fr = card(t, dashed=True)
            row = QHBoxLayout(fr)
            row.setContentsMargins(S2, S2, S2, S2)
            row.addWidget(label("No symptoms recorded for this day", t, "tiny"))
            row.addStretch(1)
            col.addWidget(fr)
            return box
        for s in m.symptoms:
            fr = card(t)
            row = QHBoxLayout(fr)
            row.setContentsMargins(S4, S2 + 2, S3, S2 + 2)
            row.setSpacing(S2)
            tm = label(s["time"], t, "meta")
            tm.setFixedWidth(76)
            row.addWidget(tm)
            name = label(s["name"], t, "base")
            nf = name.font()
            nf.setWeight(QFont.DemiBold)
            name.setFont(nf)
            row.addWidget(name)
            if s.get("severity") is not None:
                row.addWidget(pill(f"{s['severity']} out of 10", t,
                                   "warn" if s["severity"] >= 7 else "neutral"))
            row.addStretch(1)
            if s.get("note"):
                row.addWidget(label(s["note"], t, "meta"))
            edit = self.actions.get("edit_entry")
            if edit is not None and s.get("event_id") is not None:
                b = _ghost(t, "Edit", tip="Change or delete this symptom")
                b.clicked.connect(lambda _=False, e=s["event_id"]: edit(e))
                self.symptom_buttons[s["event_id"]] = b
                row.addWidget(b)
            col.addWidget(fr)
        return box


def day_inspector(theme: Theme, model: DayModel) -> Inspector:
    insp = Inspector(theme)
    insp.theme = theme
    insp.theme_section = theme

    def head(text):
        lb = label(text.upper(), theme, "section")
        lb.setContentsMargins(0, S3, 0, S2)
        insp.col.addWidget(lb)

    head("This day")
    insp.dose_label = label(
        f"Meals {model.meals_logged}  ·  doses {model.doses_taken()} of "
        f"{model.doses_scheduled()}\nsymptoms {len(model.symptoms)}  ·  "
        f"measurements {model.measurements}", theme, "tiny", wrap=True)
    insp.col.addWidget(insp.dose_label)

    head("This week")
    insp.col.addWidget(label(f"Meals logged on {model.week_logged} of the last 7 days",
                             theme, "tiny"))

    head("To review")
    if model.unverified:
        insp.col.addWidget(pill(f"{model.unverified} waiting for you", theme, "warn"))
    else:
        insp.col.addWidget(label("Nothing is waiting for you", theme, "tiny"))

    insp.col.addStretch(1)
    insp.col.addWidget(rule_line(theme))
    disc = label("These are your own notes, not medical advice.",
                 theme, "tiny", wrap=True)
    disc.setContentsMargins(0, S2, 0, 0)
    insp.col.addWidget(disc)
    return insp
