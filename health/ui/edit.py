"""Edit an existing meal — the correction screen.

The rule this screen exists to honour: a logged meal is not overwritten. Editing
a quantity voids the old item and inserts a replacement snapshot, linked forward
by `superseded_by_item_id`, with both sides recorded in provenance. Removing an
item voids it. Moving the time rewrites the UTC instant so the timeline still
sorts correctly.

So the screen is an ordinary editor on the surface and an audit trail
underneath — which is what "append and correct" has to mean if it is to mean
anything.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ..services import corrections
from .quickadd import Stepper, UNITS

SLOTS = ["breakfast", "lunch", "dinner", "snack", "water", "meal"]
from .shell import label, rule_line
from .theme import S1, S2, S3, S4, Theme


class ItemEditRow(QFrame):
    """One live item: quantity stepper, unit, drop toggle."""

    changed = Signal()

    def __init__(self, theme: Theme, item: dict):
        super().__init__()
        self.theme, self.item = theme, item
        self.removed = False
        self.setObjectName("card")
        self.setStyleSheet(
            f"QFrame {{ background:{theme.panel}; border:1px solid {theme.rule2};"
            f" border-radius:{theme.radius_s + 2}px; }}"
            f"QLabel {{ background:transparent; border:0; }}"
            f"QPushButton {{ border:1px solid {theme.rule}; padding:4px 10px;"
            f" border-radius:{theme.radius_s}px;"
            f" background:{theme.panel}; color:{theme.ink2}; }}")
        col = QVBoxLayout(self)
        col.setContentsMargins(S3, S2, S2, S2)
        col.setSpacing(S1)

        top = QHBoxLayout()
        top.setSpacing(S2)
        name = item["food_name_snapshot"]
        lb = label(name, theme, "meta")
        lb.setText(QFontMetrics(lb.font()).elidedText(name, Qt.ElideRight, 330))
        lb.setToolTip(name)
        f = lb.font()
        f.setPixelSize(14)
        f.setWeight(QFont.DemiBold)
        lb.setFont(f)
        top.addWidget(lb)
        if item["brand_snapshot"]:
            top.addWidget(label(item["brand_snapshot"], theme, "tiny"))
        top.addStretch(1)
        self.drop = QPushButton("Remove")
        self.drop.setObjectName("tiny")
        self.drop.setCursor(Qt.PointingHandCursor)
        self.drop.setCheckable(True)
        self.drop.setToolTip("Voids this item — the record stays in the audit log")
        self.drop.toggled.connect(self._toggle)
        top.addWidget(self.drop)
        col.addLayout(top)

        detail = QHBoxLayout()
        detail.setSpacing(S2)
        self.stepper = Stepper(theme, item["quantity"])
        self.stepper.changed.connect(lambda _t: self.changed.emit())
        detail.addWidget(self.stepper)
        self.unit = QComboBox()
        self.unit.setFixedHeight(26)
        self.unit.setFixedWidth(88)
        self.unit.addItems(UNITS)
        # Built-in foods carry their own serving names ("large", "eggs", ...)
        # that are not in the generic list; keep the saved unit selectable.
        if item["unit"] not in UNITS:
            self.unit.insertItem(0, item["unit"])
        self.unit.setCurrentText(item["unit"])
        self.unit.currentTextChanged.connect(lambda _t: self.changed.emit())
        detail.addWidget(self.unit)
        detail.addStretch(1)
        self.was = label(f"was {item['quantity']:g} {item['unit']}", theme, "tiny")
        detail.addWidget(self.was)
        col.addLayout(detail)

    def _toggle(self, on: bool):
        self.removed = on
        self.drop.setText("Keep" if on else "Remove")
        self.stepper.setEnabled(not on)
        self.unit.setEnabled(not on)
        self.was.setStyleSheet(f"color:{self.theme.danger_ink};" if on else "")
        self.changed.emit()

    def quantity(self) -> float | None:
        try:
            return float(self.stepper.text())
        except ValueError:
            return None


class EditMealPanel(QWidget):
    """Correct one meal. Nothing is written until Save changes."""

    saved = Signal(object)
    dismissed = Signal()

    def __init__(self, theme: Theme, con, event_id: int, on_save):
        super().__init__()
        self.theme, self.con = theme, con
        self.event_id = event_id
        self.on_save = on_save
        self.setFixedWidth(716)

        head = con.execute(
            """select event_type, event_subtype, local_date, local_time
                 from health_event where event_id=? and deleted_at_utc is null""",
            (event_id,)).fetchone()
        if head is None:
            raise ValueError("event not found")
        self.head = head
        self.items = corrections.meal_items(con, event_id)
        self.rows: list[ItemEditRow] = []

        col = QVBoxLayout(self)
        col.setContentsMargins(S4, S3, S4, S2)
        col.setSpacing(S2)

        title = QHBoxLayout()
        t = label("Edit meal", theme, "section")
        t.setStyleSheet(f"color:{theme.ink}; font-size:{theme.t_section}px;"
                        f" font-weight:bold;")
        title.addWidget(t)
        title.addStretch(1)
        title.addWidget(label("Esc cancels", theme, "tiny"))
        col.addLayout(title)

        meta = QHBoxLayout()
        meta.setSpacing(S2)
        meta.addWidget(label("date", theme, "tiny"))
        self.date_field = QLineEdit((head["local_date"] or "")[:10])
        self.date_field.setFixedWidth(120)
        self.time_field = QLineEdit((head["local_time"] or "")[:5])
        self.time_field.setFixedWidth(64)
        for w in (self.date_field, self.time_field):
            w.setStyleSheet("")
        meta.addWidget(self.date_field)
        meta.addWidget(label("time", theme, "tiny"))
        meta.addWidget(self.time_field)
        meta.addWidget(label("slot", theme, "tiny"))
        self.slot = QComboBox()
        self.slot.setFixedHeight(32)
        self.slot.setFixedWidth(110)
        self.slot.addItems(SLOTS)
        current = (head["event_subtype"] or "meal")
        if current not in SLOTS:
            self.slot.insertItem(0, current)
        self.slot.setCurrentText(current)
        self.slot.setStyleSheet("")
        meta.addWidget(self.slot)
        # the date, time and slot count as changes too: without these the
        # Save button stayed on "No changes" when only the slot was changed
        self.date_field.textChanged.connect(lambda _t: self._update_footer())
        self.time_field.textChanged.connect(lambda _t: self._update_footer())
        self.slot.currentTextChanged.connect(lambda _t: self._update_footer())
        meta.addStretch(1)
        col.addLayout(meta)
        col.addWidget(rule_line(theme))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setMinimumHeight(180)
        scroll.setMaximumHeight(330)
        body = QWidget()
        self.body_col = QVBoxLayout(body)
        self.body_col.setContentsMargins(0, S1, 0, S1)
        self.body_col.setSpacing(S1)
        scroll.setStyleSheet(
            f"QScrollArea {{ border:0; background:{theme.panel}; }}"
            f"QScrollArea > QWidget > QWidget {{ background:{theme.panel}; }}")
        body.setStyleSheet(f"background:{theme.panel};")
        scroll.setWidget(body)
        col.addWidget(scroll)

        for item in self.items:
            row = ItemEditRow(theme, item)
            row.changed.connect(self._update_footer)
            self.body_col.addWidget(row)
            self.rows.append(row)
        if not self.items:
            self.body_col.addWidget(label("This meal has no live items.", theme, "tiny"))
        self.body_col.addStretch(1)

        note = label(
            "A correction voids the old item and stores a replacement. Both stay "
            "in the audit log, and today's totals are recalculated.", theme, "tiny",
            wrap=True)
        note.setStyleSheet(f"color:{theme.ink3};")
        col.addWidget(note)

        footer = QHBoxLayout()
        footer.setSpacing(S2)
        self.save_btn = QPushButton("Save changes")
        self.save_btn.setObjectName("primary")
        self.save_btn.setStyleSheet(
            f"QPushButton#primary {{ background:{theme.ink}; color:{theme.bg};"
            f" border:1px solid {theme.ink}; padding:5px 16px; font-weight:bold;"
            f" font-size:{theme.t_base}px; }}"
            f"QPushButton#primary:disabled {{ background:{theme.panel_alt};"
            f" color:{theme.ink3}; border-style:dashed; border-color:{theme.rule}; }}")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.clicked.connect(self._save)
        footer.addWidget(self.save_btn)

        self.delete_btn = QPushButton("Delete entry")
        self.delete_btn.setObjectName("tiny")
        self.delete_btn.setCursor(Qt.PointingHandCursor)
        self.delete_btn.setToolTip("Hides the meal and keeps it in the audit log")
        self.delete_btn.clicked.connect(self._delete)
        footer.addWidget(self.delete_btn)
        footer.addStretch(1)
        self.summary = label("", theme, "tiny")
        footer.addWidget(self.summary)
        col.addLayout(footer)
        self._update_footer()

    # -- state ----------------------------------------------------------
    def _pending(self) -> dict:
        changed, removed = [], []
        for row, original in zip(self.rows, self.items):
            if row.removed:
                removed.append(original["meal_item_id"])
                continue
            q = row.quantity()
            unit = row.unit.currentText()
            if q is None or q <= 0:
                continue
            if abs(q - original["quantity"]) > 1e-9 or unit != original["unit"]:
                changed.append((original["meal_item_id"], q, unit))
        meta = {
            "local_date": self.date_field.text().strip(),
            "local_time": self.time_field.text().strip(),
            # an unnamed meal shows as "meal"; leave it unnamed unless changed
            "subtype": (self.slot.currentText() if self._slot_changed() else None),
        }
        return {"changed": changed, "removed": removed, "meta": meta}

    def _update_footer(self):
        p = self._pending()
        live = len(self.rows) - len(p["removed"])
        bits = []
        if p["changed"]:
            bits.append(f"{len(p['changed'])} quantity change(s)")
        if p["removed"]:
            bits.append(f"{len(p['removed'])} removed")
        if self._meta_changed():
            bits.append("date, time or slot changed")
        self.summary.setText(" · ".join(bits) if bits else "no changes yet")
        self.save_btn.setEnabled(live > 0 and bool(bits))
        self.save_btn.setText("Save changes" if bits else "No changes")

    def _meta_changed(self) -> bool:
        return (self.date_field.text().strip() != (self.head["local_date"] or "")[:10]
                or self.time_field.text().strip() != (self.head["local_time"] or "")[:5]
                or self._slot_changed())

    def _slot_changed(self) -> bool:
        return self.slot.currentText() != (self.head["event_subtype"] or "meal")

    # -- actions --------------------------------------------------------
    def _save(self):
        p = self._pending()
        try:
            result = self.on_save(self.event_id, p)
        except Exception as exc:  # surface the refusal, never swallow it
            self.save_btn.setEnabled(False)
            self.save_btn.setText("Rejected")
            lb = label(f"Not saved: {exc}", self.theme, "tiny", wrap=True)
            lb.setStyleSheet(f"color:{self.theme.danger_ink};")
            self.body_col.insertWidget(0, lb)
            return
        self.saved.emit(result)

    def _delete(self):
        try:
            result = self.on_save(self.event_id, {"delete": True})
        except Exception as exc:
            lb = label(f"Not deleted: {exc}", self.theme, "tiny", wrap=True)
            lb.setStyleSheet(f"color:{self.theme.danger_ink};")
            self.body_col.insertWidget(0, lb)
            return
        self.saved.emit(result)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.dismissed.emit()
            return
        super().keyPressEvent(event)
