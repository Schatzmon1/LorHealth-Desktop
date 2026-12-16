"""Screen 3 — Quick add. One field in, a reviewable proposal out.

Design decisions worth naming, because they were contested:

* **One primary field, not a form.** Typing a sentence is one gesture; an
  accordion of sections costs a click before every entry and entry happens
  several times a day.
* **Nothing is hidden that affects completeness.** The gaps strip at the bottom
  always shows how much of today is logged. A collapsed section would read as
  "nothing to enter", which is the same lie as treating an unlogged day as a
  symptom-free one.
* **Dead controls are gone.** The previous build showed disabled camera,
  microphone and barcode buttons in the most prominent slot, plus an "Edit all"
  button wired to nothing. Both removed: a control that cannot act does not earn
  space next to one that can.
* **Repeat is a text prefill, not a silent copy.** Repeating yesterday's meal
  fills the input so the parser can propose it for review; nothing is written
  until Save.
"""
from __future__ import annotations

from datetime import date

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from ..domain import parser as P
from .chips import Chip
from .shell import label, rule_line
from .theme import S1, S2, S3, S4, S5, Theme

UNITS = ["cup", "g", "mL", "oz", "slice", "tbsp", "tsp", "glass", "bowl",
         "serving", "piece"]


class MealInput(QLineEdit):
    """The sentence field, aware of text that is still being composed.

    Windows voice typing (Win+H), and keyboards for some languages, insert words
    as in-progress "composition" text first and commit them later. Qt does not
    count that text as part of text() and sends no textChanged for it, so
    dictated words could sit in the box while the app ignored them. This field
    reports the text as the user sees it, and commits it before a save.
    """

    #: the full visible text, including words still being composed
    composing = Signal(str)

    def __init__(self, *args):
        super().__init__(*args)
        self._preedit = ""

    def inputMethodEvent(self, event):
        super().inputMethodEvent(event)
        was, self._preedit = self._preedit, event.preeditString()
        if self._preedit or was:
            self.composing.emit(self.visible_text())

    def visible_text(self) -> str:
        if not self._preedit:
            return self.text()
        t, c = self.text(), self.cursorPosition()
        return t[:c] + self._preedit + t[c:]

    def finish_composing(self) -> str:
        """Ask the input method to commit pending words; return the full text."""
        if self._preedit:
            from PySide6.QtGui import QGuiApplication
            QGuiApplication.inputMethod().commit()
        if self._preedit:                  # the input method did not commit: do it here
            text = self.visible_text()
            self._preedit = ""
            self.setText(text)
        return self.text()


class Overlay(QFrame):
    """Full-area overlay with a dim backdrop; the panel is anchored top-centre."""

    closed = Signal()

    def __init__(self, theme: Theme, parent: QWidget):
        super().__init__(parent)
        self.theme = theme
        self.setAttribute(Qt.WA_StyledBackground, True)
        tint = "rgba(18,24,31,0.20)" if theme.name == "light" else "rgba(0,0,0,0.45)"
        self.setObjectName("dim")
        self.setStyleSheet(f"QFrame#dim {{ background: {tint}; border: 0; }}")
        self.setGeometry(parent.rect())
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(0, 56, 0, 0)
        self.col.setSpacing(0)
        self.panel = QFrame()
        self.panel.setObjectName("card")
        self.panel.setFixedWidth(716)
        self.panel.setMinimumHeight(540)
        self.panel.setMaximumHeight(660)
        self.panel.setStyleSheet(
            f"QFrame#card {{ background:{theme.panel}; border:1px solid {theme.rule};"
            f" border-radius:{theme.radius + 2}px; }}")
        self.col.addWidget(self.panel, 0, Qt.AlignHCenter | Qt.AlignTop)
        self.col.addStretch(1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setGeometry(self.parentWidget().rect())

    def dismiss(self) -> None:
        """Close without saving. Esc and a click on the backdrop both end here,
        and whoever opened the overlay hears about it through `closed`."""
        if getattr(self, "_gone", False):
            return
        self._gone = True
        self.hide()
        self.closed.emit()
        self.deleteLater()

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.dismiss()


class Stepper(QWidget):
    """Quantity control sized for a mouse, not a spreadsheet."""

    changed = Signal(str)

    def __init__(self, theme: Theme, value: float | None):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.theme = theme

        def button(text: str, step: float) -> QPushButton:
            b = QPushButton(text)
            b.setFixedSize(24, 26)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ border:1px solid {theme.rule}; background:{theme.panel_alt};"
                f" color:{theme.ink}; font-size:14px; font-weight:bold; padding:0; }}"
                f"QPushButton:hover {{ border-color:{theme.ink2}; }}")
            b.clicked.connect(lambda _=False: self._nudge(step))
            return b

        row.addWidget(button("−", -1))
        self.field = QLineEdit(f"{value:g}" if value else "")
        self.field.setFixedSize(56, 26)
        self.field.setAlignment(Qt.AlignCenter)
        self.field.setStyleSheet(
            f"QLineEdit {{ border:1px solid {theme.rule}; border-left:0; border-right:0;"
            f" background:{theme.panel}; color:{theme.ink}; font-size:{theme.t_base}px;"
            f" font-weight:bold; }}")
        self.field.textChanged.connect(lambda t: self.changed.emit(t))
        row.addWidget(self.field)
        self.plus = button("+", 1)
        row.addWidget(self.plus)

    def _nudge(self, step: float):
        try:
            current = float(self.field.text())
        except ValueError:
            current = 0.0
        nxt = max(0.25, current + step if current else 1.0)
        self.field.setText(f"{nxt:g}")

    def text(self) -> str:
        return self.field.text()


class ItemRow(QFrame):
    """One proposed item: name, quantity, source, and the numbers it implies."""

    changed = Signal()
    remove = Signal()
    #: (name, nutrients-per-serving dict) — ask the panel to add a food and use it
    create = Signal(str, dict)

    def __init__(self, theme: Theme, item: P.ParsedItem, index: P.FoodIndex,
                 can_create: bool = False):
        super().__init__()
        self.theme, self.item, self.index = theme, item, index
        self.can_create = can_create
        self.form = None
        self.add_btn = self.plain_btn = None
        self.setObjectName("dashedCard" if item.blocking else "card")
        bg = theme.panel if not item.blocking else theme.panel_alt
        border = (f"1px solid {theme.amber_rule}" if item.blocking
                  else f"1px solid {theme.rule2}")
        self.setStyleSheet(
            f"QFrame {{ background:{bg}; border:{border};"
            f" border-radius:{theme.radius_s + 2}px; }}"
            f"QLabel {{ background:transparent; border:0px; }}"
            f"QComboBox {{ background:{theme.panel}; border:1px solid {theme.rule};"
            f" border-radius:{theme.radius_s}px; padding:2px 6px; color:{theme.ink}; }}"
            f"QPushButton {{ border:1px solid {theme.rule}; padding:4px 10px;"
            f" border-radius:{theme.radius_s}px; background:{theme.panel};"
            f" color:{theme.ink2}; font-size:{theme.t_meta}px; }}"
            f"QPushButton:hover {{ border-color:{theme.accent}; color:{theme.accent}; }}")
        col = QVBoxLayout(self)
        col.setContentsMargins(S3, S2, S2, S2)
        col.setSpacing(S1)

        top = QHBoxLayout()
        top.setSpacing(S2)
        name = item.food_name or item.text
        lb = label(name, theme, "meta")
        lb.setText(QFontMetrics(lb.font()).elidedText(name, Qt.ElideRight, 330))
        lb.setToolTip(name)
        f = lb.font()
        f.setPixelSize(14)
        f.setWeight(QFont.DemiBold)
        lb.setFont(f)
        top.addWidget(lb)
        if item.brand:
            top.addWidget(label(item.brand, theme, "tiny"))
        top.addStretch(1)

        if item.blocking:
            badge = label("New food" if item.needs_food else "Needs an amount",
                          theme, "tiny")
            badge.setStyleSheet(
                f"color:{theme.amber_ink}; background:{theme.amber_bg};"
                f"border:0px; border-radius:9px; padding:3px 10px;"
                f"font-weight:600;")
            top.addWidget(badge)
        drop = QPushButton("×")
        drop.setFixedSize(26, 26)
        drop.setStyleSheet(
            f"QPushButton {{ padding:0px; border:0px; background:transparent;"
            f" color:{theme.ink3}; font-size:18px; }}"
            f"QPushButton:hover {{ color:{theme.danger_ink}; }}")
        drop.setToolTip("Leave this item out")
        drop.setCursor(Qt.PointingHandCursor)
        drop.clicked.connect(self.remove.emit)
        top.addWidget(drop)
        col.addLayout(top)

        if item.needs_food and item.candidates:
            pick = QHBoxLayout()
            pick.setSpacing(S1)
            pick.addWidget(label("did you mean:", theme, "tiny"))
            for cand in item.candidates[:3]:
                b = QPushButton(cand.name)
                b.setObjectName("tiny")
                b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(lambda _=False, c=cand: self._pick(c))
                pick.addWidget(b)
            pick.addStretch(1)
            col.addLayout(pick)
        if item.needs_food and self.can_create:
            row = QHBoxLayout()
            row.setSpacing(S1)
            row.addWidget(label(
                "or add it:" if item.candidates else "Not in your foods yet.",
                theme, "tiny"))
            self.add_btn = QPushButton("Add with nutrition…")
            self.add_btn.setObjectName("tiny")
            self.add_btn.setCursor(Qt.PointingHandCursor)
            self.add_btn.setToolTip("Save this as one of your foods, with the "
                                    "numbers from its label")
            self.add_btn.clicked.connect(self._toggle_form)
            row.addWidget(self.add_btn)
            self.plain_btn = QPushButton("Log without nutrition")
            self.plain_btn.setObjectName("tiny")
            self.plain_btn.setCursor(Qt.PointingHandCursor)
            self.plain_btn.setToolTip("Record that you ate it. It will not add "
                                      "to the day's totals.")
            self.plain_btn.clicked.connect(
                lambda: self.create.emit(self._typed_name(), {}))
            row.addWidget(self.plain_btn)
            row.addStretch(1)
            col.addLayout(row)
            self.form = self._build_form()
            self.form.hide()
            col.addWidget(self.form)
        elif item.needs_food and not item.candidates:
            col.addWidget(label("Not in your foods yet.", theme, "tiny"))

        if item.food_id is not None:
            detail = QHBoxLayout()
            detail.setSpacing(S2)
            self.stepper = Stepper(theme, item.quantity)
            self.stepper.changed.connect(self._set_qty)
            detail.addWidget(self.stepper)
            unit = QComboBox()
            unit.setFixedHeight(30)
            unit.setFixedWidth(100)
            unit.addItems(UNITS)
            if item.unit in UNITS:
                unit.setCurrentText(item.unit)
            else:
                unit.insertItem(0, item.unit or "serving")
                unit.setCurrentText(item.unit or "serving")
            unit.currentTextChanged.connect(self._set_unit)
            detail.addWidget(unit)
            detail.addStretch(1)
            self.numbers = label("", theme, "tiny")
            detail.addWidget(self.numbers)
            col.addLayout(detail)
            self._refresh_numbers()

        self.other_box = None
        if item.food_id is not None:
            others = [c for c in self.index.match(item.text or item.food_name or "", 8)
                      if c.food_id != item.food_id]
            if others:
                swap = QHBoxLayout()
                swap.setSpacing(S1)
                swap.addWidget(label("Not the right one?", theme, "tiny"))
                self.other_box = QComboBox()
                self.other_box.setFixedHeight(28)
                self.other_box.setMinimumWidth(360)
                self.other_box.addItem(f"Choose from {len(others)} similar foods…", None)
                for c in others:
                    text = c.name if not c.brand else f"{c.name} ({c.brand})"
                    self.other_box.addItem(text[:90], c)
                self.other_box.activated.connect(self._swap)
                swap.addWidget(self.other_box)
                swap.addStretch(1)
                col.addLayout(swap)

        for assumption in item.assumptions:
            if self.other_box is not None and " matched " in assumption:
                continue                 # the chooser above says the same thing
            note = label(assumption[:1].upper() + assumption[1:], theme, "tiny")
            note.setStyleSheet(f"color:{theme.amber_ink};")
            note.setWordWrap(True)
            col.addWidget(note)

    # -- new food ---------------------------------------------------------
    FIELDS = (("energy_kcal", "Calories", "kcal"), ("protein_g", "Protein", "g"),
              ("sodium_mg", "Sodium", "mg"), ("potassium_mg", "Potassium", "mg"))

    def _typed_name(self) -> str:
        text = (self.item.text or "").strip()
        return text[:1].upper() + text[1:]

    def _build_form(self) -> QWidget:
        t = self.theme
        box = QWidget()
        box.setStyleSheet(
            f"QLineEdit {{ background:{t.panel}; border:1px solid {t.rule};"
            f" border-radius:{t.radius_s}px; padding:3px 6px; color:{t.ink}; }}"
            f"QLineEdit:focus {{ border-color:{t.accent}; }}")
        col = QVBoxLayout(box)
        col.setContentsMargins(0, S1, 0, 0)
        col.setSpacing(S1)
        top = QHBoxLayout()
        top.setSpacing(S1)
        top.addWidget(label("Name", t, "tiny"))
        self.name_edit = QLineEdit(self._typed_name())
        top.addWidget(self.name_edit, 1)
        col.addLayout(top)
        nums = QHBoxLayout()
        nums.setSpacing(S1)
        self.nutrient_edits: dict[str, QLineEdit] = {}
        for code, title, unit in self.FIELDS:
            nums.addWidget(label(title, t, "tiny"))
            e = QLineEdit()
            e.setPlaceholderText(unit)
            e.setFixedWidth(64)
            e.returnPressed.connect(self._submit_form)
            self.nutrient_edits[code] = e
            nums.addWidget(e)
        nums.addStretch(1)
        col.addLayout(nums)
        foot = QHBoxLayout()
        foot.setSpacing(S2)
        self.form_note = label("Numbers are for one serving. Leave a box empty "
                               "if you don't know it.", t, "tiny")
        foot.addWidget(self.form_note, 1)
        self.form_save = QPushButton("Add and use")
        self.form_save.setObjectName("tiny")
        self.form_save.setCursor(Qt.PointingHandCursor)
        self.form_save.clicked.connect(self._submit_form)
        foot.addWidget(self.form_save)
        col.addLayout(foot)
        self.name_edit.returnPressed.connect(self._submit_form)
        return box

    def _toggle_form(self):
        self.form.setVisible(not self.form.isVisible())
        if self.form.isVisible():
            self.nutrient_edits["energy_kcal"].setFocus()

    def _submit_form(self):
        name = self.name_edit.text().strip()
        if not name:
            self.form_note.setText("The food needs a name.")
            return
        values: dict[str, float] = {}
        for code, title, _unit in self.FIELDS:
            raw = self.nutrient_edits[code].text().strip().replace(",", "")
            if not raw:
                continue
            try:
                number = float(raw)
            except ValueError:
                number = -1.0
            if number < 0:
                self.form_note.setText(f"{title} must be a number, or left empty.")
                return
            values[code] = number
        self.create.emit(name, values)

    def _refresh_numbers(self):
        """Show what the quantity implies, using the same snapshot the save uses."""
        if not hasattr(self, "numbers"):
            return
        nut = getattr(self.item, "estimate", None)
        if isinstance(nut, dict) and nut:
            parts = []
            if nut.get("kcal") is not None:
                parts.append(f"~{nut['kcal']:.0f} kcal")
            if nut.get("sodium_mg") is not None:
                parts.append(f"{nut['sodium_mg']:.0f} mg sodium")
            if nut.get("protein_g") is not None:
                parts.append(f"{nut['protein_g']:.0f} g protein")
            self.numbers.setText("  ·  ".join(parts) if parts else "")
        else:
            self.numbers.setText("estimate at save")

    def _set_qty(self, text: str):
        try:
            self.item.quantity = float(text) if text.strip() else None
        except ValueError:
            self.item.quantity = None
        was_blocking = self.item.blocking
        if self.item.quantity is not None:      # not while the field is mid-edit
            self._recheck_amount()
        if was_blocking != self.item.blocking or not self.item.blocking:
            self.changed.emit()

    def _set_unit(self, unit: str):
        self.item.unit = unit
        self._recheck_amount()
        self.changed.emit()

    def _recheck_amount(self):
        """An item flagged for its amount is fine once the unit has a known weight."""
        it = self.item
        if it.needs_food or it.food_id is None:
            return
        can = getattr(self.index, "can_measure", None)
        ok = bool(it.quantity and it.quantity > 0 and it.unit
                  and (can is None or can(it.food_id, it.unit)))
        it.needs_quantity = not ok

    def _swap(self, i: int):
        cand = self.other_box.itemData(i)
        if cand is not None:
            self._pick(cand)

    def _pick(self, cand: P.Candidate):
        self.item.food_id = cand.food_id
        self.item.food_name = cand.name
        self.item.brand = cand.brand
        self.item.needs_food = False
        if not self.item.quantity:
            self.item.quantity = 1.0
            self.item.unit = None
        can = getattr(self.index, "can_measure", None)
        if not self.item.unit or (can and not can(cand.food_id, self.item.unit)):
            # the new food is measured differently: use its usual portion unit
            portion = getattr(self.index, "default_portion", lambda *_: None)(
                cand.food_id, self.item.text or "")
            self.item.unit = (portion[1] if portion else None) or \
                self.index.first_serving(cand.food_id)[0] or "serving"
        self._recheck_amount()
        self.changed.emit()


class GapsStrip(QFrame):
    """Always-visible completeness line. Nothing about today is hidden."""

    def __init__(self, theme: Theme, con, day: date):
        super().__init__()
        self.setObjectName("gaps")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            f"#gaps {{ background:{theme.panel_alt}; border:1px solid {theme.rule2}; }}"
            f"#gaps QLabel {{ background:transparent; }}")
        row = QHBoxLayout(self)
        row.setContentsMargins(S2, S1, S2, S1)
        row.setSpacing(S2)
        iso = day.isoformat()
        meals, planned = 0, 4
        try:
            meals = con.execute(
                """select count(distinct e.event_id) from health_event e
                   where e.event_type='meal' and e.deleted_at_utc is null
                     and e.local_date = ? and coalesce(e.event_subtype,'') <> 'water'""",
                (iso,)).fetchone()[0]
            doses = con.execute(
                """select count(*) from dose_event d join health_event e
                     on e.event_id = d.event_id
                   where e.deleted_at_utc is null and d.scheduled_local_date = ?""",
                (iso,)).fetchone()[0]
            taken = con.execute(
                """select count(*) from dose_event d join health_event e
                     on e.event_id = d.event_id
                   where e.deleted_at_utc is null and d.scheduled_local_date = ?
                     and d.status = 'taken'""",
                (iso,)).fetchone()[0]
        except Exception:
            doses = taken = 0

        tag = label("So far", theme, "meta")
        row.addWidget(tag)
        def part(text, warn=False):
            lb = label(text, theme, "tiny")
            if warn:
                lb.setStyleSheet(f"color:{theme.amber_ink};")
            row.addWidget(lb)
        part(f"{meals} of {planned} meals")
        row.addWidget(label("·", theme, "tiny"))
        part(f"{taken} of {doses} doses taken" if doses else "no doses scheduled")
        row.addStretch(1)


class QuickAddPanel(QWidget):
    """The ⌘K palette: input, proposal, confirm. Nothing is written until Save."""

    saved = Signal(object)
    dismissed = Signal()

    def __init__(self, theme: Theme, index: P.FoodIndex, on_save, con=None,
                 day: date | None = None):
        super().__init__()
        self.setFixedWidth(716)
        self.theme, self.index = theme, index
        self.on_save = on_save
        self.con, self.day = con, day
        self.proposal: P.Proposal | None = None
        self.text_at_save = ""
        self.forced_slot = ""

        col = QVBoxLayout(self)
        col.setContentsMargins(S5, S4, S5, S4)
        col.setSpacing(S2)

        head = QHBoxLayout()
        head.setSpacing(S2)
        self.title = label("What did you eat or drink?", theme, "paneltitle")
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(label("Esc to cancel", theme, "tiny"))
        col.addLayout(head)

        self.input = MealInput()
        self.input.setPlaceholderText("oatmeal and coffee for breakfast")
        self.input.setMinimumHeight(40)
        self.input.setStyleSheet(
            f"QLineEdit {{ border:2px solid {theme.accent}; padding:6px 12px;"
            f" border-radius:{theme.radius_s + 2}px;"
            f" background:{theme.panel}; color:{theme.ink}; font-size:17px; }}")
        self.input.textChanged.connect(self._on_text)
        self.input.composing.connect(self._on_text)       # voice typing, IMEs
        self.input.returnPressed.connect(self._save)
        col.addWidget(self.input)

        self.note = label(
            "One sentence is enough. You can add an amount, a meal and a time: "
            "“2 eggs and toast for breakfast at 7:30”.", theme, "tiny", wrap=True)
        self.note.setStyleSheet(f"color:{theme.ink3};")
        col.addWidget(self.note)
        col.addWidget(rule_line(theme))

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setMinimumHeight(250)
        self.scroll.setMaximumHeight(400)
        self.body = QWidget()
        self.body_col = QVBoxLayout(self.body)
        self.body_col.setContentsMargins(0, S1, 0, S1)
        self.body_col.setSpacing(S1)
        self.scroll.setStyleSheet(
            f"QScrollArea {{ border:0; background:{theme.panel}; }}"
            f"QScrollArea > QWidget > QWidget {{ background:{theme.panel}; }}")
        self.body.setStyleSheet(f"background:{theme.panel};")
        self.scroll.setWidget(self.body)
        col.addWidget(self.scroll, 1)

        if con is not None and day is not None:
            col.addWidget(GapsStrip(theme, con, day))

        footer = QWidget()
        footer.setAttribute(Qt.WA_StyledBackground, True)
        footer.setObjectName("quickFooter")      # a bare rule would repaint the button
        footer.setStyleSheet(f"QWidget#quickFooter {{ background:{theme.panel}; }}")
        frow = QHBoxLayout(footer)
        frow.setContentsMargins(0, 0, 0, 0)
        frow.setSpacing(S2)
        self.save_btn = QPushButton("Save ⏎")
        self.save_btn.setObjectName("primary")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self._save)
        frow.addWidget(self.save_btn)

        self.repeat_btn = QPushButton("Repeat last meal")
        self.repeat_btn.setObjectName("tiny")
        self.repeat_btn.setCursor(Qt.PointingHandCursor)
        self.repeat_btn.setToolTip("Fills the field from your last meal so you can "
                                   "review it — it does not save anything")
        self.repeat_btn.clicked.connect(self._repeat_last)
        if self._last_meal_text():
            frow.addWidget(self.repeat_btn)
        frow.addStretch(1)
        self.where = label("", theme, "tiny")
        frow.addWidget(self.where)
        col.addWidget(footer)
        self._render_empty()

    # -- data helpers ---------------------------------------------------
    def _recent_foods(self, limit: int = 6) -> list[tuple[str, int]]:
        if self.con is None:
            return []
        try:
            rows = self.con.execute(
                """select mi.food_name_snapshot as name, count(*) as n
                     from meal_item mi join health_event e on e.event_id = mi.event_id
                    where e.deleted_at_utc is null and mi.voided_at_utc is null
                    group by mi.food_name_snapshot order by n desc limit ?""",
                (limit,)).fetchall()
        except Exception:
            return []
        return [(r["name"], r["n"]) for r in rows]

    def _last_meal_text(self) -> str:
        if self.con is None:
            return ""
        try:
            row = self.con.execute(
                """select e.local_date, e.event_subtype from health_event e
                    where e.event_type='meal' and e.deleted_at_utc is null
                    order by e.occurred_at_utc desc limit 1""").fetchone()
            if row is None:
                return ""
            items = self.con.execute(
                """select food_name_snapshot, quantity, unit from meal_item
                    where event_id = (select event_id from health_event
                                      where event_type='meal' and deleted_at_utc is null
                                      order by occurred_at_utc desc limit 1)
                      and voided_at_utc is null""").fetchall()
        except Exception:
            return ""
        parts = [f"{r['food_name_snapshot']} {r['quantity']:g} {r['unit']}"
                 for r in items]
        return ", ".join(parts)

    # -- rendering ------------------------------------------------------
    def _clear_body(self):
        while self.body_col.count():
            item = self.body_col.takeAt(0)
            if item.widget():
                w = item.widget()
                w.setParent(None)
                w.deleteLater()

    def _render_empty(self):
        self._clear_body()
        self.item_rows = []
        recent = self._recent_foods()
        if recent:
            self.body_col.addWidget(label("Frequent foods — click to insert",
                                          self.theme, "tiny"))
            grid = QVBoxLayout()
            grid.setSpacing(S1)
            line = QHBoxLayout()
            line.setSpacing(S1)
            for i, (name, n) in enumerate(recent):
                b = QPushButton(name.split(",")[0])
                b.setObjectName("tiny")
                b.setCursor(Qt.PointingHandCursor)
                b.setToolTip(f"{name} — logged {n}×")
                b.clicked.connect(lambda _=False, nm=name: self._insert(nm))
                line.addWidget(b)
                if (i + 1) % 3 == 0:
                    grid.addLayout(line)
                    line = QHBoxLayout()
                    line.setSpacing(S1)
            line.addStretch(1)
            grid.addLayout(line)
            self.body_col.addLayout(grid)
        examples = ("“I had oatmeal and coffee for breakfast”",
                    "“chicken salad, 250 g, lunch”",
                    "“water 500 ml”")
        for ex in examples:
            lb = label(ex, self.theme, "tiny")
            self.body_col.addWidget(lb)
        note = label("Nothing is saved until you press Save. Every item stays "
                     "editable in the list above.", self.theme, "tiny")
        note.setStyleSheet(f"color:{self.theme.ink3};")
        self.body_col.addWidget(note)
        self.body_col.addStretch(1)
        self.save_btn.setEnabled(False)
        self.where.setText("")

    def _insert(self, name: str):
        text = self.input.text().strip()
        self.input.setText((text + ", " if text else "") + name)

    def _repeat_last(self):
        text = self._last_meal_text()
        if text:
            self.input.setText(text)
            self.input.setFocus()

    def set_slot(self, slot: str) -> None:
        """Opened from a meal row on Today: that meal unless the text says otherwise."""
        self.forced_slot = slot
        self.title.setText(f"What did you have for {slot}?" if slot
                           else "What did you eat or drink?")
        if self.input.text().strip():
            self._on_text(self.input.text())

    def _on_text(self, text: str):
        if not text.strip():
            self.proposal = None
            self._render_empty()
            return
        self.proposal = P.parse(text, self.index)
        if self.forced_slot and self.proposal.slot_assumed:
            self.proposal.subtype = self.forced_slot
            self.proposal.slot_assumed = False
        self._render_proposal()

    def _create_food(self, item, name: str, values: dict) -> None:
        """Add a food to the library and use it for this line. Per serving."""
        from ..services import nutrition as ns
        units = {"energy_kcal": "kcal", "protein_g": "g", "sodium_mg": "mg",
                 "potassium_mg": "mg"}
        nutrients = {code: {"amt": amt, "unit": units[code], "basis": "label",
                            "ref": "entered by you"}
                     for code, amt in values.items()}
        existing = self.con.execute(
            "select food_id from food where lower(name)=lower(?) "
            "and deleted_at_utc is null", (name,)).fetchone()
        food_id = int(existing[0]) if existing else ns.upsert_food(
            self.con, name, kind="custom", basis_amount=1.0, basis_unit="serving",
            nutrients=nutrients, servings=[{"label": "serving"}])
        from ..services import foodpack as FP
        self.index = FP.FastFoodIndex.load(self.con)
        typed = item.text
        self._on_text(self.input.text())
        for it in (self.proposal.items if self.proposal else []):
            if it.text == typed and it.food_id != food_id:
                # the typed words do not match the saved name: bind it directly
                it.food_id, it.food_name, it.brand = food_id, name, None
                it.needs_food = False
                if it.quantity is None:
                    it.quantity, it.unit = 1.0, "serving"
                    it.assumptions.append(
                        f"quantity not stated for “{typed}” — assumed 1 serving")
                it.needs_quantity = False
                self._render_proposal()
                break

    def _render_proposal(self):
        pr = self.proposal
        self._clear_body()
        if pr is None:
            self._render_empty()
            return
        if not pr.items:
            self.body_col.addWidget(label("Type at least one food.", self.theme, "tiny"))
            self.body_col.addStretch(1)
            self.save_btn.setEnabled(False)
            return
        self.body_col.addWidget(label("THIS IS WHAT WILL BE SAVED", self.theme, "section"))
        self.item_rows = []
        for item in pr.items:
            row = ItemRow(self.theme, item, self.index,
                          can_create=self.con is not None)
            row.create.connect(lambda name, values, it=item:
                               self._create_food(it, name, values))
            self.item_rows.append(row)
            row.changed.connect(self._after_edit)
            row.remove.connect(lambda it=item: self._drop(it))
            self.body_col.addWidget(row)
        slot = pr.subtype or "meal"
        stamp = ""
        if pr.time_hint:
            stamp = f"{pr.time_hint[0]:02d}:{pr.time_hint[1]:02d}"
        text = (f"→ {slot}{' · ' + stamp if stamp else ' · now'}"
                + (" · slot assumed" if pr.slot_assumed else "")
                + " · nothing saved yet")
        self.where.setText(
            QFontMetrics(self.where.font()).elidedText(text, Qt.ElideRight, 260))
        self.where.setToolTip(text)
        self.body_col.addStretch(1)
        self.save_btn.setEnabled(not pr.blocking)
        self.save_btn.setText("Finish the items above" if pr.blocking else "Save ⏎")

    def _drop(self, item):
        if self.proposal is None:
            return
        self.proposal.items = [i for i in self.proposal.items if i is not item]
        if not self.proposal.items:
            self.proposal = None
            self._render_empty()
        else:
            self._render_proposal()

    def _after_edit(self):
        self._render_proposal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.dismissed.emit()
            return
        super().keyPressEvent(event)

    # -- save -----------------------------------------------------------
    def _save(self):
        # dictated words may still be "in progress": commit them and use them
        pending = self.input._preedit
        text = self.input.finish_composing()
        if pending and (self.proposal is None or self.proposal.raw != text.strip()):
            self._on_text(text)
        pr = self.proposal
        if pr is None or pr.blocking or not pr.items:
            return
        payload = {
            "items": pr.to_log_items(),
            "subtype": pr.subtype,
            "time_hint": pr.time_hint,
            "warnings": pr.warnings,
            "raw": pr.raw,
        }
        try:
            result = self.on_save(payload)
        except Exception as exc:  # surface the domain error, never swallow it
            self.save_btn.setEnabled(False)
            self.save_btn.setText("Cannot save")
            lb = label(f"Not saved: {exc}", self.theme, "tiny")
            lb.setStyleSheet(f"color:{self.theme.danger_ink};")
            lb.setWordWrap(True)
            self.body_col.insertWidget(0, lb)
            return
        self.saved.emit(result)
